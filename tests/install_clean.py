#!/usr/bin/env python3
"""Run `python3 tests/install_clean.py` on macOS with Claude Code installed.

Pipe the local installer into sh twice in an empty HOME. Only the checkout is
supplied to the installer; Claude must discover the installed plugin itself.
With --remote, prefetch the public main installer and archive instead.
"""

import argparse
from http.server import ThreadingHTTPServer
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading

sys.dont_write_bytecode = True
from smoke_claude import KEY, MARKER, ROOT, Stub


def prefetch(tools):
    # Only these two curl processes have external network access. Replay the
    # installer's exact archive request inside the sandbox on both installs.
    archive = 'https://codeload.github.com/AJSuddu15243/Optimus/tar.gz/refs/heads/main'
    script = 'https://raw.githubusercontent.com/AJSuddu15243/Optimus/main/install.sh'
    for url, name in ((script, 'install.sh'), (archive, 'main.tar.gz')):
        subprocess.run(['/usr/bin/curl', '-q', '-fsSL', '--proto', '=https', url, '-o', name],
                       cwd=tools, env={'HOME': str(tools)}, timeout=60, check=True)
    curl = tools / 'curl'
    curl.write_text(f'''#!/bin/sh
set -eu
[ "$#" = 2 ] && [ "$1" = -fsSL ] && [ "$2" = '{archive}' ] || exit 1
exec /bin/cat "${{0%/*}}/main.tar.gz"
''')
    curl.chmod(0o700)
    return (tools / 'install.sh').read_text()


def exercise(base, claude, server, remote):
    home, project, tools = base / 'home', base / 'project', base / 'bin'
    for directory in (home, project, tools):
        directory.mkdir()
    (tools / 'claude').symlink_to(claude)
    (tools / 'python3').symlink_to(sys.executable)
    env = dict(HOME=str(home), TMPDIR=str(base), PATH=f'{tools}:/usr/bin:/bin',
               CLAUDE_CONFIG_DIR=str(home / '.claude'), PYTHONDONTWRITEBYTECODE='1',
               CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC='1', ANTHROPIC_API_KEY=KEY,
               ANTHROPIC_BASE_URL=f'http://127.0.0.1:{server.server_port}')
    # Sandbox the installer and its children too, including Claude plugin setup.
    profile = f'''(version 1)(allow default)(deny network*)
        (deny file-write*)(allow file-write* (subpath (param "TEMP")) (literal "/dev/null"))
        (allow network-outbound (remote tcp "localhost:{server.server_port}"))
        (deny mach-lookup (global-name "com.apple.securityd"))'''

    def run(*args, script=None):
        child = dict(env, OPTIMUS_SOURCE=str(ROOT)) if script and not remote else env
        result = subprocess.run(['/usr/bin/sandbox-exec', '-D', f'TEMP={base}', '-p', profile, *args],
                                cwd=project, env=child, input=script or '', timeout=60,
                                capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError(f'{args} exited {result.returncode}:\n{result.stdout}\n{result.stderr}')
        return result.stdout.strip()

    state = home / '.optmem'
    memo, optimus = state / 'memo', state / 'optimus'
    log = state / 'memory/LOG.txt'
    script = prefetch(tools) if remote else (ROOT / 'install.sh').read_text()
    server.inputs = []
    for phase in ('clean install', 'reinstall'):
        run('/bin/sh', '-s', '--', '--yes', script=script)
        if 'No team destinations' not in run(optimus, 'sync'):
            raise RuntimeError(f'{phase}: expected personal-only setup')
        if phase == 'clean install':
            run(memo, 'note', MARKER)
            original = log.read_bytes()
        if log.read_bytes() != original or MARKER not in run(optimus, 'wake'):
            raise RuntimeError(f'{phase}: personal memory missing or changed')

        server.inputs = []
        output = run(str(tools / 'claude'), '--setting-sources', 'user', '--strict-mcp-config',
                     '--no-chrome', '--tools', '', '--no-session-persistence',
                     '--max-turns', '3', '--print', 'Say OK.')
        if output != 'OK' or not server.inputs or MARKER not in server.inputs[0]:
            raise RuntimeError(f'{phase}: missing Claude startup memory or unexpected output: '
                               f'{output!r}, stub requests={len(server.inputs)}')
        print(f'{phase}: installed CLIs and Claude startup memory OK', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--remote', action='store_true', help='test public GitHub main instead of checkout')
    args = parser.parse_args()
    claude = shutil.which('claude')
    if not claude or not Path('/usr/bin/sandbox-exec').exists():
        sys.exit('Requires Claude Code and macOS sandbox-exec; refusing unsandboxed execution.')
    with ThreadingHTTPServer(('127.0.0.1', 0), Stub) as server, tempfile.TemporaryDirectory() as tmp:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            exercise(Path(tmp).resolve(), claude, server, args.remote)
        finally:
            server.shutdown()


if __name__ == '__main__':
    main()
