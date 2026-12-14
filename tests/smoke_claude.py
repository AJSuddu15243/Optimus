#!/usr/bin/env python3
"""Exercise installed Claude Code + this plugin against a fake Messages API.

Run `python3 tests/smoke_claude.py` on macOS. Fail closed without sandbox-exec;
never fall back to a live model. The stub inspects input, not model behavior.
"""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading

ROOT = Path(__file__).resolve().parents[1]
KEY = 'sk-ant-dummy-smoke-only'
MARKER = 'OPTIMUS-SMOKE-SUNFLOWER-42'
CASES = [
    # A matching folder default would mask a missed explicit command.
    ('explicit_team', '/optimus:optimus to acme', None, 'acme'),
    ('bare_team', '/optimus to acme', None, 'acme'),
    ('set_default', '/optimus:optimus default to acme', None, 'acme'),
    ('exclude_default', '/optimus:exclude', 'acme', '-'),
    ('bare_exclude', '/exclude', 'acme', '-'),
    ('startup_memory', 'Say OK.', 'acme', 'acme'),
    ('default_full', 'Say OK.', None, '-'),
    ('mode_only', '/optimus:optimus ultra', None, '-'),
    ('ultra', '/optimus:optimus ultra\nSay OK.', None, '-'),
]


class Stub(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        if self.headers.get('x-api-key') != KEY or 'Authorization' in self.headers:
            self.send_error(403)
            return
        if self.path.split('?')[0] != '/v1/messages':
            self.send_error(404)
            return
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.inputs.append(json.dumps(body['messages']))
        usage = dict(input_tokens=1, output_tokens=1)
        message = dict(type='message', id='msg_smoke', role='assistant',
                       model=body['model'], content=[], stop_reason=None,
                       stop_sequence=None, usage=usage)
        events = [
            ('message_start', dict(message=message)),
            ('content_block_start', dict(index=0, content_block=dict(type='text', text=''))),
            ('content_block_delta', dict(index=0, delta=dict(type='text_delta', text='OK'))),
            ('content_block_stop', dict(index=0)),
            ('message_delta', dict(delta=dict(stop_reason='end_turn', stop_sequence=None), usage=usage)),
            ('message_stop', {}),
        ]
        if body.get('stream'):
            mime = 'text/event-stream'
            data = ''.join(f'event: {name}\ndata: {json.dumps(dict(type=name, **fields))}\n\n'
                           for name, fields in events)
        else:
            mime = 'application/json'
            message.update(content=[dict(type='text', text='OK')], stop_reason='end_turn')
            data = json.dumps(message)
        self.send_response(200)
        self.send_header('Content-Type', mime)
        self.end_headers()
        self.wfile.write(data.encode())


def interactive_fresh(server, command, project, env):
    # session.compact is unavailable in -p. Use a real terminal with an
    # isolated, pre-onboarded config and a copy of the mod (Claude emits types).
    import fcntl
    import pty
    import select
    import struct
    import termios
    import time

    config = Path(env['CLAUDE_CONFIG_DIR'])
    config.mkdir()
    (config / '.claude.json').write_text(json.dumps(dict(
        hasCompletedOnboarding=True, theme='dark',
        projects={str(project.resolve()): {'hasTrustDialogAccepted': True}},
        customApiKeyResponses={'approved': [KEY[-20:]]})))
    fresh = project.parent / 'fresh'
    shutil.copytree(ROOT / 'extras/fresh', fresh)
    env.update(TERM='xterm-256color', LANG='en_US.UTF-8')
    master, slave = pty.openpty()
    try:
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', 42, 122, 0, 0))
        proc = subprocess.Popen(command + ['--plugin-dir', str(fresh)], cwd=project,
                                env=env, stdin=slave, stdout=slave, stderr=slave)
        def wait_for(ready):
            output = b''
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline and proc.poll() is None:
                if select.select([master], [], [], 0.2)[0]:
                    output += os.read(master, 65536)
                if ready(output):
                    return True
            return False

        try:
            if not wait_for(lambda text: '❯'.encode() in text or b'shift+tab' in text):
                return False
            os.write(master, b'PINEAPPLE say OK\r')
            if not wait_for(lambda text: b'Context cleared.' in text):
                return False
            if not any(MARKER in t and 'PINEAPPLE' in t for t in server.inputs):
                return False
            os.write(master, b'NEXTTEST say OK\r')
            return wait_for(lambda _: any(MARKER in t and 'NEXTTEST' in t and
                            'Context cleared.' in t and 'PINEAPPLE' not in t
                            for t in server.inputs))
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
    finally:
        os.close(slave)
        os.close(master)


def run_case(server, command, base, prompt, default, expected):
    project, state = base / 'project', base / 'state'
    project.mkdir(parents=True)
    # Whitelist rather than inherit credentials, proxies, shell setup or Claude settings.
    env = dict(HOME=str(base), TMPDIR=str(base), PATH=f'{Path(sys.executable).parent}:/usr/bin:/bin',
               CLAUDE_CONFIG_DIR=str(base / 'config'), CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC='1',
               ANTHROPIC_BASE_URL=f'http://127.0.0.1:{server.server_port}', ANTHROPIC_API_KEY=KEY,
               OPTMEM_ROOT=str(state), MEMORY_DIR=str(base / 'memory'), PYTHONDONTWRITEBYTECODE='1')
    for args in (['init'], ['note', MARKER]):
        subprocess.run([sys.executable, str(ROOT / 'memo'), *args], env=env, cwd=project,
                       check=True, stdout=subprocess.DEVNULL)
    mirror = state / 'out' / 'acme'
    mirror.mkdir(parents=True)
    if base.name != 'default_full':
        (state / 'modes.json').write_text(json.dumps({'default': 'lite', 'sessions': {}}))
    (mirror / 'remote').write_text('{}')  # synthetic mirror, no sync endpoint
    if default:
        (state / 'folders').write_text(f'{project.resolve()}\t{default}\n')
    server.inputs = []
    if base.name == 'fresh':
        ok = interactive_fresh(server, command, project, env)
        print(f'fresh: interactive clear and wake reload={ok}', flush=True)
        return ok
    proc = subprocess.run(command + ['--no-session-persistence', '--max-turns', '3', '--print', prompt], env=env, cwd=project, timeout=45,
                          stdin=subprocess.DEVNULL, capture_output=True, text=True)
    routes = [p.read_text().strip() for p in (state / 'chats').glob('*')
              if p.is_file() and not p.name.startswith('.')]
    first = server.inputs[0] if server.inputs else ''
    wake = MARKER in first
    ultra = 'If this turn reveals new, durable facts' in first
    stop = [i for i, text in enumerate(server.inputs) if 'No note was saved this turn.' in text]
    continuation = base.name in ('default_full', 'ultra')
    print(f'{base.name}: exit={proc.returncode} routes={routes} expected={expected} '
          f'stub_requests={len(server.inputs)} wake={wake} ultra={ultra} stop={stop}', flush=True)
    if base.name == 'set_default':
        folders = state / 'folders'
        if not folders.exists() or folders.read_text().strip() != f'{project.resolve()}\tacme':
            print('Missing or incorrect persisted folder default', file=sys.stderr)
            return False
    if (proc.returncode or routes != [expected] or not wake or proc.stdout.strip() != 'OK'
            or ultra != (base.name == 'ultra') or len(server.inputs) != (2 if continuation else 1)
            or stop != ([1] if continuation else [])):
        print(proc.stderr[-1000:], proc.stdout[-500:], file=sys.stderr)
        return False
    return True


def main():
    claude = shutil.which('claude')
    if not claude or not Path('/usr/bin/sandbox-exec').exists():
        sys.exit('Requires installed Claude Code and macOS sandbox-exec; refusing unsandboxed execution.')
    with ThreadingHTTPServer(('127.0.0.1', 0), Stub) as server, tempfile.TemporaryDirectory() as tmp:
        profile = f'''(version 1)(allow default)(deny network*)
            (allow network-outbound (remote tcp "localhost:{server.server_port}"))
            (deny mach-lookup (global-name "com.apple.securityd"))'''
        command = ['/usr/bin/sandbox-exec', '-p', profile, claude, '--plugin-dir', str(ROOT),
                   '--setting-sources', 'project', '--strict-mcp-config',
                   '--no-chrome', '--tools', '']
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            checks = [run_case(server, command, Path(tmp).resolve() / name, *args) for name, *args in CASES]
            checks.append(run_case(server, command, Path(tmp).resolve() / 'fresh', '', None, '-'))
        finally:
            server.shutdown()
    return 0 if all(checks) else 1


if __name__ == '__main__':
    sys.exit(main())
