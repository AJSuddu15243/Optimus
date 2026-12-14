"""Exercise a standalone Optimus installation without a user store or network."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class OnboardCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.bin = self.home / 'install dir'
        self.bin.mkdir()
        for name in ('optimus', 'optimus.py', 'memo'):
            shutil.copy(ROOT / name, self.bin)
        (self.bin / 'team_setup.py').write_text('''
def join(): print('called join')
def create(): print('called create')
def invite(dest): print('called invite', dest)
''')
        self.memory = self.home / 'personal'
        self.root = self.home / 'state'
        self.modes = self.root / 'modes.json'

    def cli(self, *args, stdin='', status=0):
        env = dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home),
                   OPTMEM_ROOT=str(self.root), MEMORY_DIR=str(self.memory))
        for key in ('OPTIMUS_CHAT', 'PYTHONPATH'):
            env.pop(key, None)
        result = subprocess.run([sys.executable, str(self.bin / 'optimus'), *args],
                                cwd=self.home, env=env, text=True, input=stdin,
                                capture_output=True, timeout=10)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def test_yes_initializes_and_preserves_existing_state(self):
        output = self.cli('setup', '--yes')
        self.assertNotIn('Paste this', output)
        self.assertTrue((self.memory / 'TREE').is_dir())
        self.assertTrue((self.memory / 'config').is_file())
        log = self.memory / 'LOG.txt'
        self.assertEqual(log.read_bytes(), b'')
        self.cli('note', 'a memory with spaces')
        self.root.mkdir(exist_ok=True)
        self.modes.write_text('{"default":"lite","sessions":{"existing":"ultra"}}')
        (self.memory / 'config').write_text('WAKE_LINES=25\n')
        settings = [log, self.modes, self.memory / 'config']
        saved = [p.read_bytes() for p in settings]
        self.cli('setup', '--yes')
        self.assertEqual([p.read_bytes() for p in settings], saved)
        self.assertIn('a memory with spaces', self.cli('wake'))
        self.assertIn('No such command', self.cli('bogus', status=1))

    def test_interactive_defaults_and_modes_preserve_session_overrides(self):
        self.assertIn('Default mode: full', self.cli(stdin='\n\n'))
        self.root.mkdir(exist_ok=True)
        self.modes.write_text('{"default":"full","sessions":{"existing":"ultra"}}')
        for mode in ('off', 'lite', 'full', 'ultra'):
            output = self.cli('setup', stdin=f'invalid\npersonal\ninvalid\n{mode}\n')
            self.assertNotIn('called', output)
            self.assertEqual(json.loads(self.modes.read_text()),
                             {'default': mode, 'sessions': {'existing': 'ultra'}})
        self.assertIn('Default mode: ultra', self.cli(stdin='\n\n'))

    def test_team_choices_and_subcommands(self):
        for action in ('join', 'create'):
            self.assertIn('called ' + action, self.cli(action))
            self.assertIn('called ' + action, self.cli('setup', stdin=action + '\nlite\n'))
        self.assertIn('called invite acme', self.cli('invite', 'acme'))
        self.assertIn('bootstrapped', self.cli('--help'))

    def test_bad_arguments_and_cancellation(self):
        for args in [('invite',), ('create', 'extra'), ('join', 'extra'), ('setup', '--bad')]:
            self.assertIn('usage:', self.cli(*args, status=1))
        self.assertFalse(self.memory.exists())
        self.assertIn('cancelled', self.cli('setup', status=1))
        self.assertFalse(self.modes.exists())


if __name__ == '__main__':
    unittest.main()
