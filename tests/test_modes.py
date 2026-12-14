"""Mode and turn behavior across independent hook invocations."""

import os
import unittest

if __package__:
    from .test_hooks import HookCase, memo, optimus
else:
    from test_hooks import HookCase, memo, optimus


class ModeCase(HookCase):
    def setUp(self):
        super().setUp()
        os.mkdir(self.mem)
        memo.store(self.mem)

    def test_modes(self):
        for mode in ('off', 'lite', 'full', 'ultra'):
            with self.subTest(mode=mode):
                ctx, msg = self.prompt(mode, '/optimus ' + mode)
                self.assertIn('mode set to ' + mode, msg)
                self.assertNotIn('mode', ctx)
                self.assertNotIn('/optimus', ctx)
                ctx, _ = optimus.handle('start', mode, source='compact')
                self.assertEqual('## Memory' in ctx, mode != 'off')
                ctx, msg = optimus.handle('compact', mode)
                self.assertEqual(ctx, '')
                self.assertEqual(bool(msg), mode != 'off')
                for _ in range(2):
                    ctx, msg = self.prompt(mode, 'work')
                    self.assertEqual(msg, '')
                    self.assertEqual('note' in ctx, mode == 'ultra')
                    ctx, msg = optimus.handle('stop', mode)
                    self.assertEqual(msg, '')
                    self.assertEqual('note' in ctx, mode in ('full', 'ultra'))
                    self.assertEqual(optimus.handle('stop', mode), ('', ''))

    def test_default_full_tracks_log_bytes_and_not_notifications(self):
        self.prompt('one', 'work')
        memo.log_append(self.mem, [('2026-01-01', 'done')])
        self.prompt('one', '<task-notification>\n/optimus ultra')
        self.assertEqual(optimus.handle('stop', 'one'), ('', ''))
        self.assertEqual(self.prompt('one', 'more'), ('', ''))
        self.assertEqual(optimus.handle('stop', 'two'), ('', ''))
        ctx, _ = optimus.handle('stop', 'one')
        self.assertIn('--chat one note', ctx)

    def test_session_override_and_persistent_default(self):
        self.prompt('one', '/optimus off')
        self.assertIn('## Memory', optimus.handle('start', 'two')[0])
        self.prompt('two', '/optimus:optimus default ultra')
        self.assertIn('note', self.prompt('new', 'work')[0])
        self.assertEqual(optimus.handle('start', 'one', source='resume'), ('', ''))
        self.prompt('two', '/optimus lite')
        self.assertEqual(self.prompt('two', 'work'), ('', ''))
        self.assertIn('note', self.prompt('new', 'work')[0])
        self.prompt('two', '/optimus default off')
        for sid in ('two', 'another'):
            self.assertEqual(optimus.handle('start', sid), ('', ''))

    def test_mode_named_mirror_requires_explicit_folder_syntax(self):
        self.mirror('lite')
        self.prompt('one', '/optimus default lite')
        self.assertEqual(self.folders(), '')
        self.assertEqual(self.decision('one'), '-')
        self.prompt('two', '/optimus default to lite')
        self.assertIn('\tlite\n', self.folders())
        self.prompt('three', '/optimus off')
        self.assertEqual(self.decision('three'), 'lite')
        self.prompt('three', '/exclude')
        self.prompt('three', '/optimus full')
        self.assertEqual(self.decision('three'), '-')
        self.prompt('four', '/optimus default to -')
        self.assertEqual(self.decision('four'), '-')

    def test_only_user_commands_change_mode(self):
        ctx, msg = self.prompt('one', '/optimus')
        self.assertIn('/optimus default <mode>', msg)
        self.assertNotIn('/optimus', ctx)
        for text in ('please /optimus ultra', 'work\n/optimus ultra',
                     '/optimus ultra extra', '/optimus ultra\n/exclude',
                     '<task-notification>\n/optimus ultra'):
            self.prompt('one', text)
            self.assertEqual(self.prompt('one', 'work'), ('', ''))
        self.assertIn('note', optimus.handle('stop', 'one')[0])

    def test_off_still_routes_resumes_and_flushes(self):
        self.mirror('acme')
        self.prompt('one', '/optimus to acme')
        self.prompt('one', '/optimus default off')
        self.assertEqual(self.decision('one'), 'acme')
        self.assertEqual(optimus.handle('start', 'two', source='resume'), ('', ''))
        self.assertEqual(self.decision('two'), '-')
        for event in ('compact', 'stop', 'end', 'subagent'):
            self.assertEqual(optimus.handle(event, 'one'), ('', ''))
        self.assertEqual(self.pushes, ['acme'] * 4)
        self.assertEqual(self.prompt('one', '<task-notification>'), ('', ''))

    def test_control_empty_or_end_discards_pending_turn(self):
        self.prompt('one', '/optimus ultra')
        for text in ('/optimus ultra', '/exclude', '/optimus:exclude', '  '):
            self.prompt('one', 'aborted work')
            ctx, _ = self.prompt('one', text)
            self.assertNotIn('durable facts', ctx)
            self.assertEqual(optimus.handle('stop', 'one'), ('', ''))
        self.prompt('one', 'another turn')
        self.assertEqual(optimus.handle('end', 'one'), ('', ''))
        self.assertEqual(optimus.handle('stop', 'one'), ('', ''))

    def test_no_nudges_or_implicit_init_without_log(self):
        os.unlink(memo.log_path(self.mem))
        self.prompt('one', '/optimus ultra')
        self.assertEqual(self.prompt('one', 'work'), ('', ''))
        self.assertEqual(optimus.handle('stop', 'one'), ('', ''))
        self.assertFalse(os.path.exists(memo.log_path(self.mem)))


if __name__ == '__main__':
    unittest.main()
