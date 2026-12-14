#!/bin/sh
# curl -fsSL https://raw.githubusercontent.com/AJSuddu15243/Optimus/main/install.sh | sh
# For unattended local setup, pipe to: sh -s -- --yes
set -eu

install_optimus() {
    case "$#:${1-}" in
        0:) if ! ( : </dev/tty ) 2>/dev/null; then
                echo 'Interactive setup needs a terminal. For local defaults use sh -s -- --yes.' >&2
                exit 1
            fi ;;
        1:--yes) ;;
        *) echo 'Usage: install.sh [--yes]' >&2; exit 2 ;;
    esac
    command -v python3 >/dev/null || { echo 'Install Python 3 first.' >&2; exit 1; }
    : "${HOME:?HOME must be set}"
    dir="$HOME/.optmem"

    # Read only the release payload, never extract a checkout into the user's home.
    python3 -I - "$dir" <<'PY'
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile

root = Path(sys.argv[1])
runtime = ['memo', 'optimus.py', 'LICENSE', 'NOTICE']
cli = runtime + ['optimus', 'team_setup.py']
plugin = runtime + ['.claude-plugin/plugin.json',
          '.claude-plugin/marketplace.json', 'hooks/hooks.json', 'hooks/claude.py',
          'commands/optimus.md', 'commands/exclude.md',
          'extras/fresh/.claude-plugin/plugin.json', 'extras/fresh/hooks/hooks.json',
          'extras/fresh/hooks/register.ts']
wanted = set(cli + plugin)
source = os.environ.get('OPTIMUS_SOURCE')
if source:
    data = {name: (Path(source) / name).read_bytes() for name in wanted}
else:
    url = 'https://codeload.github.com/AJSuddu15243/Optimus/tar.gz/refs/heads/main'
    data = {}
    with tempfile.TemporaryFile() as archive:
        subprocess.run(['curl', '-fsSL', url], check=True, stdout=archive)
        archive.seek(0)
        with tarfile.open(fileobj=archive, mode='r:gz') as release:
            for entry in release:
                name = entry.name.partition('/')[2]
                if name in wanted and entry.isfile():
                    data[name] = release.extractfile(entry).read()
    if wanted - data.keys():
        sys.exit('Incomplete Optimus release: missing ' + ', '.join(sorted(wanted - data.keys())))

# Claude loads this directory in place. Never point it at the memory store.
files = {name: data[name] for name in cli}
files.update({'plugin/' + name: data[name] for name in plugin})
manifest = root / '.optimus-install.json'

def refuse(path):
    sys.exit('Refusing to replace an unrelated, modified or linked file: ' + str(path))

def digest(content):
    return hashlib.sha256(content).hexdigest()

if root.is_symlink() or manifest.is_symlink():
    refuse(root if root.is_symlink() else manifest)
previous = {}
if manifest.exists():
    if not manifest.is_file():
        refuse(manifest)
    record = json.loads(manifest.read_bytes())
    if not isinstance(record, dict) or not isinstance(record.get('optimus_sha256'), dict):
        refuse(manifest)
    previous = record['optimus_sha256']

# Check every destination before writing anything. An older installer placed
# just the original OptMem script here, without an ownership record.
for name, content in files.items():
    path = root / name
    parent = path.parent
    while parent != root:
        if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
            refuse(parent)
        parent = parent.parent
    if path.is_symlink() or (path.exists() and not path.is_file()):
        refuse(path)
    if path.exists():
        old = path.read_bytes()
        # Unmodified memo from origin/main 5735bd9 and upstream/main 1fb164c.
        legacy = '3dc120d01be3115ef6267eab4103e7909fc830d6227b549f20991ba999ee9ffb'
        expected = previous.get(name, legacy if name == 'memo' else None)
        if old != content and digest(old) != expected:
            refuse(path)

market = root / 'plugin'
if market.exists() and not previous and any(market.iterdir()):
    refuse(market)
for path in market.rglob('*'):
    if path.is_symlink():
        refuse(path)

# Claude's `marketplace add` silently repoints an existing same-name source.
if shutil.which('claude'):
    markets = subprocess.check_output(['claude', 'plugin', 'marketplace', 'list', '--json'],
                                      stdin=subprocess.DEVNULL)
    for item in json.loads(markets):
        if item['name'] == 'optimus-local' and item.get('path') != str(market):
            sys.exit('Claude already has an optimus-local marketplace at another location.')

root.mkdir(mode=0o700, exist_ok=True)
hashes = {key: digest(value) for key, value in files.items()}
files[manifest.name] = json.dumps({'optimus_sha256': hashes}, sort_keys=True).encode()
with tempfile.TemporaryDirectory(dir=root) as stage:
    for name, content in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = Path(stage) / 'payload'
        temp.write_bytes(content)
        temp.chmod(0o700 if target.name in ('memo', 'optimus') else 0o600)
        os.replace(temp, target)
PY

    if command -v claude >/dev/null; then
        claude plugin marketplace add "$dir/plugin" </dev/null
        claude plugin install optimus@optimus-local </dev/null
        echo 'Restart Claude Code after setup to load Optimus.'
    else
        echo 'Claude Code not found. After installing it, run:'
        echo '  claude plugin marketplace add "$HOME/.optmem/plugin"'
        echo '  claude plugin install optimus@optimus-local'
    fi
    echo 'To run setup again: ~/.optmem/optimus'
    if [ "$#" -eq 0 ]; then
        exec "$dir/optimus" setup </dev/tty
    else
        exec "$dir/optimus" setup --yes </dev/null
    fi
}

install_optimus "$@"
