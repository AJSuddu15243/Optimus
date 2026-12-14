"""Exercise the interactive wizard with real memo storage and fake HTTP."""

import base64
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import team_setup as wizard  # noqa: E402
from optimus import memo  # noqa: E402

URL = 'https://example.supabase.co'
TEAM = 'eb2b4aa7-854a-4264-b436-4edee79c2207'
KEY = 'sb_publishable_example'
EMAIL = 'admin@example.org'
PROJECT = dict(url=URL, key=KEY, team=TEAM, dest='dev')
SESSION = dict(access_token='access', refresh_token='refresh')
CREATE = [URL, KEY, TEAM, 'dev', 'yes', EMAIL, '123456']


def invitation(**changes):
    payload = json.dumps(dict(PROJECT, **changes)).encode()
    return wizard.PREFIX + base64.urlsafe_b64encode(payload).decode()


class SetupTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, OPTMEM_ROOT=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        api = patch.object(memo, 'api')
        self.api = api.start()
        self.addCleanup(api.stop)
        self.auth = Path(memo.auth_file(PROJECT))
        self.mirror = self.root / 'out' / 'dev'
        self.out = io.StringIO()

    def ask(self, function, answers, *args):
        with patch('builtins.input', side_effect=answers), patch.object(sys.stdin, 'isatty', return_value=False), \
                contextlib.redirect_stdout(self.out), contextlib.redirect_stderr(io.StringIO()):
            return function(*args)

    def create(self):
        self.api.side_effect = [(200, {}), (200, SESSION), (200, 'admin')]
        self.assertEqual('dev', self.ask(wizard.create, CREATE))
        self.assertEqual(self.api.call_args_list[0].args[3], {'email': EMAIL, 'create_user': False})
        self.assertEqual(json.loads(self.auth.read_text()), dict(SESSION, email=EMAIL))
        self.assertEqual(memo.dests(), ['dev'])
        self.api.reset_mock()

    def test_admin_invitation_and_join(self):
        self.create()
        self.api.side_effect = [(204, None)]
        member = 'member@example.org'
        self.ask(wizard.invite, ['yes', member], 'dev')
        self.api.assert_called_once_with(memo.remote_of('dev')[1], 'POST', '/rest/v1/rpc/optimus_invite',
                                         {'p_team_id': TEAM, 'p_email': member}, 'access', None)
        text = self.out.getvalue().splitlines()[-1]
        self.assertTrue(text.startswith(wizard.PREFIX))
        self.assertEqual(json.loads(base64.urlsafe_b64decode(text[len(wizard.PREFIX):])), PROJECT)
        with patch.dict(os.environ, OPTMEM_ROOT=str(self.root / 'member')):
            self.api.reset_mock()
            self.api.side_effect = [(200, {}), (200, SESSION), (200, 'member')]
            self.assertEqual('dev', self.ask(wizard.join, [text, 'y', member, '111111']))
            self.assertEqual([call.args[1:] for call in self.api.call_args_list], [
                ('POST', '/auth/v1/otp', {'email': member, 'create_user': True}),
                ('POST', '/auth/v1/verify', {'type': 'email', 'email': member, 'token': '111111'}),
                ('POST', '/rest/v1/rpc/optimus_join', {'p_team_id': TEAM}, 'access')])
            remote = memo.remote_of('dev')[1]
            self.assertEqual(remote['team'], TEAM)
            self.assertEqual(memo.read_auth(memo.auth_file(remote))['email'], member)
            self.assertNotEqual(remote['tree'], json.loads((self.mirror / 'remote').read_text())['tree'])

    def test_decline_before_network(self):
        for fn, answers in [(wizard.create, CREATE[:4] + ['no']), (wizard.join, [invitation(), ''])]:
            with self.assertRaises(SystemExit):
                self.ask(fn, answers)
        self.api.assert_not_called()
        self.create()
        with self.assertRaises(SystemExit):
            self.ask(wizard.invite, ['no'], 'dev')
        self.api.assert_not_called()

    def test_untrusted_payloads(self):
        for text in ['garbage', wizard.PREFIX + '!bad', invitation(url='https://a.supabase.co.evil.org'),
                     invitation(url=URL + '/path'), invitation(url='http://a.supabase.co'),
                     invitation(url='https://evil@a.supabase.co'), invitation(url='http://127.0.0.1:65536'),
                     invitation(key='sb_secret_bad'), invitation(key='x.eyJyb2xlIjoic2VydmljZV9yb2xlIn0.y'),
                     invitation(team='bad'), invitation(dest='../bad'), invitation(token='bad')]:
            with self.subTest(text=text), self.assertRaises(SystemExit):
                self.ask(wizard.join, [text])
        self.api.assert_not_called()

    def test_denials_leave_nothing(self):
        for replies in [[(403, {})], [(200, {}), (200, {})], [(200, {}), (200, SESSION), (403, {})],
                        [(200, {}), (200, SESSION), (200, None)], [memo.Offline()]]:
            self.api.side_effect = replies
            with self.assertRaises(SystemExit):
                self.ask(wizard.join, [invitation(), 'yes', EMAIL, '123'])
            self.assertEqual(list(self.root.iterdir()), [])
        self.api.side_effect = [(200, {}), (200, SESSION), (200, 'member')]
        with self.assertRaises(SystemExit):
            self.ask(wizard.create, CREATE)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_existing_files_untouched(self):
        for path in (self.mirror, self.auth):
            path.parent.mkdir()
            path.write_text('sentinel')
            with self.assertRaises(SystemExit):
                self.ask(wizard.join, [invitation()])
            self.assertEqual(path.read_text(), 'sentinel')
            path.unlink()
        self.api.assert_not_called()

    def test_existing_session_requires_same_account_and_no_otp(self):
        self.create()
        before = self.auth.read_bytes()
        team = '12345678' + TEAM[8:]
        text = invitation(team=team, dest='another')
        with self.assertRaises(SystemExit):
            self.ask(wizard.join, [text, 'yes', 'other@example.org'])
        self.api.assert_not_called()
        self.api.side_effect = [(200, 'member')]
        self.ask(wizard.join, [text, 'yes', EMAIL.upper()])
        self.api.assert_called_once_with(dict(PROJECT, team=team, dest='another'), 'POST',
                                         '/rest/v1/rpc/optimus_join', {'p_team_id': team}, 'access', None)
        self.assertEqual(memo.dests(), ['another', 'dev'])
        self.assertEqual(self.auth.read_bytes(), before)

    def test_local_anon_and_hidden_terminal_code(self):
        anon = 'x.eyJyb2xlIjoiYW5vbiJ9.y'
        text = invitation(url='http://127.0.0.1:54321', key=anon)
        self.api.side_effect = [(200, {}), (200, SESSION), (200, 'member')]
        with patch('builtins.input', side_effect=[text, 'yes', EMAIL]), \
                patch.object(sys.stdin, 'isatty', return_value=True), \
                patch('getpass.getpass', return_value='000011') as hidden, \
                contextlib.redirect_stdout(self.out):
            wizard.join()
        hidden.assert_called_once()
        self.assertEqual(self.api.call_args_list[1].args[3]['token'], '000011')

    def test_failed_invite_does_not_print_invitation(self):
        self.create()
        self.api.side_effect = [(403, {})]
        with self.assertRaises(SystemExit):
            self.ask(wizard.invite, ['yes', EMAIL], 'dev')
        self.assertNotIn(wizard.PREFIX, self.out.getvalue())

    def test_publish_failure_rolls_back_credentials(self):
        self.api.side_effect = [(200, {}), (200, SESSION), (200, 'admin')]
        rename = os.rename

        def fail_publish(source, dest):
            if Path(dest) == self.mirror:
                raise OSError('simulated failure')
            return rename(source, dest)

        with patch.object(os, 'rename', fail_publish), self.assertRaises(OSError):
            self.ask(wizard.create, CREATE)
        self.assertFalse(self.auth.exists())
        self.assertFalse(self.mirror.exists())
        self.assertEqual(Path(memo.home()), self.root)
        self.assertEqual({p.name for p in self.root.iterdir()}, {'out', 'auth'})


if __name__ == '__main__':
    unittest.main()
