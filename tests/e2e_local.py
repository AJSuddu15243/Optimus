#!/usr/bin/env python3
"""Run explicitly: python3 tests/e2e_local.py (local Docker + Supabase CLI).

Starts a disposable local project, not the checkout's stack. Uses synthetic
Claude payloads, the real adapter and memo CLI, and Mailpit for local-only OTPs.
The CLI may pull missing Docker images. No URLs or keys are accepted as input.
"""

import base64
import contextlib
import http.client
import json
import os
from pathlib import Path
import re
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
    shutil.copytree(ROOT / 'supabase/templates', folder / 'templates')
    require(any('optimus_before_user_created' in p.read_text()
                for p in (folder / 'migrations').glob('*.sql')),
            'Missing invite-only signup gate migration')
    with contextlib.ExitStack() as sockets:
        ports = []
        for _ in range(4):
            sock = sockets.enter_context(socket.socket())
            sock.bind(('127.0.0.1', 0))
            ports.append(sock.getsockname()[1])
        api, db, shadow, mailpit = ports
        (folder / 'config.toml').write_text(f'''project_id = "{project}"
[api]
port = {api}
[db]
port = {db}
shadow_port = {shadow}
major_version = 17
[db.seed]
enabled = false
[local_smtp]
enabled = true
port = {mailpit}
[auth]
enable_signup = true
[auth.hook.before_user_created]
enabled = true
uri = "pg-functions://postgres/public/optimus_before_user_created"
[auth.email]
enable_confirmations = true
otp_length = 6
[auth.email.template.confirmation]
subject = "Your Optimus sign-in code"
content_path = "./supabase/templates/magic_link.html"
[auth.email.template.magic_link]
subject = "Your Optimus sign-in code"
content_path = "./supabase/templates/magic_link.html"
''')

    def cli(*args):
        # status/start output contains local secrets; don't stream or log it.
        result = subprocess.run(['supabase', '--workdir', str(work), *args],
                                cwd=work, env=env, capture_output=True, text=True)
        require(not result.returncode,
                f'supabase {args[0]} failed ({result.returncode}) for {project}: '
                + result.stderr[-600:])
        return result.stdout

    def sql(statement):
        subprocess.run(['docker', 'exec', '-i', 'supabase_db_' + project,
                        'psql', '-U', 'postgres', '-d', 'postgres', '-XqAt',
                        '-v', 'ON_ERROR_STOP=1'], input=statement, text=True, env=env,
                       stdout=subprocess.DEVNULL, check=True)

    print('Disposable Supabase project:', project, flush=True)
    try:
        cli('start', '-x', 'realtime,storage-api,imgproxy,postgres-meta,'
            'studio,edge-runtime,logflare,vector,supavisor')
        status = json.loads(cli('status', '-o', 'json'))
        require(status['API_URL'] == f'http://127.0.0.1:{api}',
                'Refusing unexpected Supabase endpoint')
        # Exercise the migration in real Postgres before creating Auth fixtures.
        # Use the container's psql so the host doesn't need a separate install.
        sql((ROOT / 'supabase/tests/rls.sql').read_text())
        # GoTrue caches the built-in link template if its first request to
        # Kong races gateway startup. Reload after the stack is healthy.
        subprocess.run(['docker', 'restart', 'supabase_auth_' + project], env=env,
                       check=True, stdout=subprocess.DEVNULL, timeout=45)
        for _ in range(60):
            with contextlib.closing(http.client.HTTPConnection('127.0.0.1', api, timeout=3)) as conn:
                conn.request('GET', '/auth/v1/health', headers={'apikey': status['ANON_KEY']})
                if conn.getresponse().status == 200:
                    break
            time.sleep(0.25)
        else:
            raise RuntimeError('Supabase Auth did not become healthy')
        yield api, status['ANON_KEY'], status['SERVICE_ROLE_KEY'], sql, mailpit
    finally:
        cli('stop', '--project-id', project, '--no-backup')


def setup(work, port, anon, admin, sql, mailpit):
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
    # Allow bootstrap even if GoTrue applies the signup hook to admin creates.
    # Remove these temporary invitations before any client can claim them.
    sql(f"""insert into private.team_invites(team_id, email) values
        ('{team}', 'author@example.test'), ('{team}', 'reader@example.test'),
        ('{team}', 'outsider@example.test');""")
    for name in ('author', 'reader', 'outsider'):
        home = work / name
        home.mkdir()
        email = name + '@example.test'
        user = create('/auth/v1/admin/users', {'email': email, 'email_confirm': True})
        if name != 'outsider':
            create('/rest/v1/members', {'team_id': team, 'user_id': user['id'], 'email': email,
                                        'role': 'admin' if name == 'author' else 'member'})
        if name == 'author':
            output = wizard(home, mailpit, email, ['setup'],
                            ['create', f'http://127.0.0.1:{port}', anon, team, 'team', 'yes'],
                            after_code='lite\n')
            require('as admin' in output and 'Default mode: lite' in output,
                    'Setup did not confirm admin role and mode')
            continue
        link = create('/auth/v1/admin/generate_link', {'type': 'magiclink', 'email': email})
        memo(home, 'init')
        memo(home, 'sync', 'add', 'team', f'http://127.0.0.1:{port}', anon, team, name)
        memo(home, 'sync', 'login', 'team', email, link['email_otp'])
    sql(f"delete from private.team_invites where team_id = '{team}';")
    return team


def mail_code(port, email, child):
    def get(path):
        with contextlib.closing(http.client.HTTPConnection('127.0.0.1', port, timeout=5)) as conn:
            conn.request('GET', '/api/v1/' + path)
            response = conn.getresponse()
            require(response.status == 200, f'Mailpit: HTTP {response.status}')
            return json.load(response)

    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if child.poll() is not None:
            raise RuntimeError('Wizard exited before receiving OTP: ' + child.stderr.read())
        for message in get('messages')['messages']:
            if any(to['Address'] == email for to in message['To']):
                body = get('message/' + message['ID'])
                content = (body.get('Text') or '') + '\n' + (body.get('HTML') or '')
                code = re.search(r'Your code:\s*([0-9]{6,10})\b', content)
                require(code, 'Mailpit message missing sign-in code. Check that Docker can '
                              'mount templates under TMPDIR and Auth can read them from Kong.')
                return code.group(1)
        time.sleep(0.2)
    raise RuntimeError('Timed out waiting for Mailpit OTP')


def wizard(home, mailpit, email, args, answers, after_code=''):
    with subprocess.Popen([sys.executable, ROOT / 'optimus', *args],
                          cwd=home, env=environment(home), text=True,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
        try:
            child.stdin.write('\n'.join(answers + [email, '']))
            child.stdin.flush()
            code = mail_code(mailpit, email, child)
            out, err = child.communicate(code + '\n' + after_code, timeout=30)
            require(child.returncode == 0, 'Wizard failed: ' + err)
            return out
        finally:
            if child.poll() is None:
                child.kill()

def exercise_join(work, port, anon, team, mailpit):
    # A rejected signup must be the actual Auth hook, not an outage or rate limit.
    with contextlib.closing(http.client.HTTPConnection('127.0.0.1', port, timeout=10)) as conn:
        conn.request('POST', '/auth/v1/otp', json.dumps({
            'email': 'uninvited@example.test', 'create_user': True}),
            {'Content-Type': 'application/json', 'apikey': anon})
        response = conn.getresponse()
        require(response.status == 403 and b'Valid team invitation required' in response.read(),
                f'Expected invite-only signup denial, got HTTP {response.status}')

    author = work / 'author'
    email = 'new-member@example.test'
    invite = subprocess.run([sys.executable, ROOT / 'optimus', 'invite', 'team'],
                            env=environment(author), cwd=author, text=True, capture_output=True,
                            input=f'yes\n{email}\n', timeout=30)
    require(invite.returncode == 0, 'Admin invitation failed: ' + invite.stderr)
    match = re.search(r'optimus-team-v1:([A-Za-z0-9_-]+=*)', invite.stdout)
    require(match, 'Missing printable team invitation')
    payload = json.loads(base64.urlsafe_b64decode(match[1]))
    require(payload == dict(url=f'http://127.0.0.1:{port}', key=anon, team=team, dest='team'),
            'Refusing unexpected invitation details')

    member = work / 'new-member'
    member.mkdir()
    memo(member, 'init')
    wizard(member, mailpit, email, ['join'], [match[0], 'yes'])

    memo(member, 'sync', 'pull', 'team')
    mirror = author / 'root/out/team'
    tree = json.loads((mirror / 'remote').read_text())['tree']
    copy = member / 'root/team/team' / tree / 'LOG.txt'
    require(copy.read_bytes() == (mirror / 'LOG.txt').read_bytes(), 'New member pull differs')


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
        with stack(work) as (port, anon, admin, sql, mailpit):
            team = setup(work, port, anon, admin, sql, mailpit)
            exercise(work / 'author', work / 'reader', work / 'outsider')
            exercise_join(work, port, anon, team, mailpit)
    print('PASS: hook routing, note, push, exclusion, pull, find, outsider read/write RLS, '
          'admin setup, uninvited signup denial, invite, Mailpit OTP join and new member pull')


if __name__ == '__main__':
    main()
