#!/usr/bin/env python3
"""Run explicitly: python3 tests/e2e_local.py (local Docker + Supabase CLI).

Starts a disposable local project, not the checkout's stack. Uses synthetic
Claude payloads, the real adapter and memo CLI, and no hosted account or mail.
The CLI may pull missing Docker images. No URLs or keys are accepted as input.
"""

import contextlib
import http.client
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
SHARED = 'spike shared, (team)'
PRIVATE = 'spike excluded'


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def environment(home):
    return dict(HOME=str(home), PATH=os.environ['PATH'], NO_PROXY='*',
                PYTHONDONTWRITEBYTECODE='1', OPTMEM_ROOT=str(home / 'root'),
                MEMORY_DIR=str(home / 'memory'), CLAUDE_ENV_FILE=str(home / 'env'))


@contextlib.contextmanager
def stack(work):
    # Discover the active socket before isolating HOME (e.g. Colima). Never
    # pass through a remote Docker host, Supabase account, .env or project link.
    host = os.environ.get('DOCKER_HOST') or subprocess.check_output(
        ['docker', 'context', 'inspect', '--format', '{{.Endpoints.docker.Host}}'],
        text=True).strip()
    require(host.startswith('unix:///') and Path(host[7:]).is_socket(),
            'Start a local Docker daemon first (no local Unix socket).')
    env = dict(environment(work), DOCKER_HOST=host)
    # A stopped Colima profile can leave a socket behind.
    subprocess.run(['docker', 'info', '--format', '{{.ServerVersion}}'],
                   env=env, check=True, stdout=subprocess.DEVNULL, timeout=15)
    project = 'optimus-e2e-' + uuid.uuid4().hex[:16]
    folder = work / 'supabase'
    folder.mkdir()
    shutil.copytree(ROOT / 'supabase/migrations', folder / 'migrations')
    with contextlib.ExitStack() as sockets:
        ports = []
        for _ in range(3):
            sock = sockets.enter_context(socket.socket())
            sock.bind(('127.0.0.1', 0))
            ports.append(sock.getsockname()[1])
        api, db, shadow = ports
        (folder / 'config.toml').write_text(f'''project_id = "{project}"
[api]
port = {api}
[db]
port = {db}
shadow_port = {shadow}
major_version = 17
[db.seed]
enabled = false
[auth]
enable_signup = false
''')

    def cli(*args):
        # status/start output contains local secrets; don't stream or log it.
        result = subprocess.run(['supabase', '--workdir', str(work), *args],
                                cwd=work, env=env, capture_output=True, text=True)
        require(not result.returncode,
                f'supabase {args[0]} failed ({result.returncode}) for {project}: '
                + result.stderr[-600:])
        return result.stdout

    print('Disposable Supabase project:', project, flush=True)
    try:
        cli('start', '-x', 'realtime,storage-api,imgproxy,mailpit,postgres-meta,'
            'studio,edge-runtime,logflare,vector,supavisor')
        status = json.loads(cli('status', '-o', 'json'))
        require(status['API_URL'] == f'http://127.0.0.1:{api}',
                'Refusing unexpected Supabase endpoint')
        # Exercise the migration in real Postgres before creating Auth fixtures.
        # Use the container's psql so the host doesn't need a separate install.
        with (ROOT / 'supabase/tests/rls.sql').open('rb') as sql:
            subprocess.run(['docker', 'exec', '-i', 'supabase_db_' + project,
                            'psql', '-U', 'postgres', '-d', 'postgres', '-XqAt',
                            '-v', 'ON_ERROR_STOP=1'], stdin=sql, env=env,
                           stdout=subprocess.DEVNULL, check=True)
        yield api, status['ANON_KEY'], status['SERVICE_ROLE_KEY']
    finally:
        cli('stop', '--project-id', project, '--no-backup')


def setup(work, port, anon, admin):
    # Only fixture bootstrap uses the service key. No proxies or redirects.
    def create(path, body):
        with contextlib.closing(http.client.HTTPConnection('127.0.0.1', port, timeout=10)) as conn:
            conn.request('POST', path, json.dumps(body), {
                'Content-Type': 'application/json', 'apikey': admin,
                'Authorization': 'Bearer ' + admin})
            response = conn.getresponse()
            require(200 <= response.status < 300, f'{path}: HTTP {response.status}')
            return json.loads(response.read() or b'null')

    team = str(uuid.uuid4())
    create('/rest/v1/teams', {'id': team, 'name': 'spike'})
    for name in ('author', 'reader', 'outsider'):
        home = work / name
        home.mkdir()
        email = name + '@example.test'
        user = create('/auth/v1/admin/users', {'email': email, 'email_confirm': True})
        if name != 'outsider':
            create('/rest/v1/members', {'team_id': team, 'user_id': user['id'], 'email': email})
        link = create('/auth/v1/admin/generate_link', {'type': 'magiclink', 'email': email})
        memo(home, 'init')
        memo(home, 'sync', 'add', 'team', f'http://127.0.0.1:{port}', anon, team, name)
        memo(home, 'sync', 'login', 'team', email, link['email_otp'])


def run(home, program, *args, payload=None):
    env = environment(home)
    if program == 'memo' and (home / 'env').exists():
        env['OPTIMUS_CHAT'] = (home / 'env').read_text().strip().split('=', 1)[1]
    result = subprocess.run([sys.executable, ROOT / program, *args], cwd=home, env=env,
                            input=json.dumps(payload), capture_output=True, text=True)
    require(not result.returncode, f'{program} {args[:2]}: {result.stderr}')
    return result.stdout


def memo(home, *args):
    return run(home, 'memo', *args)


def route(home):
    sid = str(uuid.uuid4())

    def hook(event, **fields):
        data = dict(hook_event_name=event, session_id=sid, cwd=str(home), **fields)
        reply = json.loads(run(home, 'hooks/claude.py', payload=data))
        require(reply.get('continue', True), 'SessionStart blocked')
        return reply.get('systemMessage', '')

    hook('SessionStart', source='startup')
    require((home / 'env').read_text().strip() == 'export OPTIMUS_CHAT=' + sid,
            'SessionStart did not export the chat')

    def prompt(text):
        return hook('UserPromptSubmit', prompt=text)

    require('sharing' in prompt('/optimus to team'), 'First prompt did not route')
    return prompt


def push(home, expected):
    # note also spawns a detached push; a competing foreground push may exit
    # successfully while the first one is still running, even for a denial.
    deadline = time.monotonic() + 15
    status = memo(home, 'sync', 'push', 'team')
    while expected not in status and time.monotonic() < deadline:
        time.sleep(0.2)
        status = memo(home, 'sync')
    require(expected in status, f'Expected {expected}, got {status}')


def exercise(author, reader, outsider):
    prompt = route(author)
    require('shared with team' in memo(author, 'note', SHARED), 'Note not mirrored')
    push(author, 'team: all sent')
    mirror = author / 'root/out/team'
    published = (mirror / 'LOG.txt').read_bytes()
    require(SHARED.encode() in published, 'Missing shared note')
    require('personal' in prompt('/exclude'), 'Exclusion not confirmed')
    require('fixed' in prompt('/optimus to team'), 'Exclusion was reversible')
    memo(author, 'note', PRIVATE)
    push(author, 'team: all sent')
    require(PRIVATE.encode() in (author / 'memory/LOG.txt').read_bytes(), 'Private note lost')
    require((mirror / 'LOG.txt').read_bytes() == published, 'Excluded note mirrored')

    memo(reader, 'sync', 'pull', 'team')
    tree = json.loads((mirror / 'remote').read_text())['tree']
    copy = reader / 'root/team/team' / tree / 'LOG.txt'
    require(copy.read_bytes() == published, 'Pull differs from the published log')
    pattern = r'spike shared, \(team\)'
    found = memo(reader, 'sync', 'find', 'team', pattern)
    require(SHARED in found and tree in found, 'Reader search missed shared note')
    require('No match.' in memo(reader, 'sync', 'find', 'team', PRIVATE), 'Private note leaked')
    require('No match.' in memo(outsider, 'sync', 'find', 'team', pattern), 'Outsider read notes')
    require('no teammates' in memo(outsider, 'sync', 'pull', 'team'), 'Outsider read trees')
    route(outsider)
    memo(outsider, 'note', 'unauthorized')
    push(outsider, '403 new row violates row-level security policy')


def main():
    with tempfile.TemporaryDirectory(prefix='optimus-e2e-') as tmp:
        work = Path(tmp).resolve()
        with stack(work) as credentials:
            setup(work, *credentials)
            exercise(work / 'author', work / 'reader', work / 'outsider')
    print('PASS: hook routing, note, push, exclusion, pull, find, outsider read/write RLS')


if __name__ == '__main__':
    main()
