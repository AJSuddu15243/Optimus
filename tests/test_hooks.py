#!/usr/bin/env python3
"""Tests for the Optimus hook core (optimus.py) and the Claude adapter
(hooks/claude.py): chat routing decisions, folder defaults, one-way
exclusion, event mapping, and flush stubs. No network: spawn_push is
stubbed in-process and mirrors are synthetic directories."""

import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, ROOT)
import optimus  # noqa: E402
memo = optimus.memo

ADAPTER = os.path.join(ROOT, "hooks", "claude.py")
ENV_KEYS = ("OPTMEM_ROOT", "MEMORY_DIR", "OPTIMUS_CHAT", "CLAUDE_ENV_FILE")


class HookCase(unittest.TestCase):
    """Temp OPTMEM_ROOT/MEMORY_DIR, a stubbed spawn_push, and helpers."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="optimus-hooks-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.join(self.tmp, "optmem")
        self.mem = os.path.join(self.tmp, "memory")
        self._saved = {k: os.environ.get(k) for k in ENV_KEYS}
        os.environ["OPTMEM_ROOT"] = self.root
        os.environ["MEMORY_DIR"] = self.mem
        for k in ("OPTIMUS_CHAT", "CLAUDE_ENV_FILE"):
            os.environ.pop(k, None)
        self.pushes = []
        self._spawn = memo.spawn_push
        memo.spawn_push = self.pushes.append
        self.addCleanup(self._restore)

    def _restore(self):
        memo.spawn_push = self._spawn
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    # -- helpers ---------------------------------------------------------
    def mirror(self, dest):
        m = os.path.join(self.root, "out", dest)
        os.makedirs(m, exist_ok=True)
        with open(os.path.join(m, "remote"), "w") as f:
            f.write("{}")
        return m

    def decision(self, sid):
        try:
            with open(os.path.join(self.root, "chats", sid)) as f:
                return f.read().strip()
        except FileNotFoundError:
            return None

    def raw_decision(self, sid):
        try:
            with open(os.path.join(self.root, "chats", sid), "rb") as f:
                return f.read()
        except FileNotFoundError:
            return None

    def folders(self):
        try:
            with open(os.path.join(self.root, "folders")) as f:
                return f.read()
        except FileNotFoundError:
            return ""

    def prompt(self, sid, text, cwd=None):
        return optimus.handle("prompt", sid, cwd=cwd or self.tmp, text=text)

    def mkdir(self, *parts):
        p = os.path.join(self.tmp, *parts)
        os.makedirs(p, exist_ok=True)
        return p


class CoreCase(HookCase):
    # -- prompt routing ---------------------------------------------------
    def test_first_prompt_defaults_to_personal(self):
        ctx, msg = self.prompt("s1", "hello")
        self.assertEqual(self.decision("s1"), "-")
        self.assertIn("personal only", msg)
        self.assertEqual(ctx, msg)
        self.assertEqual(self.prompt("s1", "again"), ("", ""))

    def test_to_command_routes_and_is_sticky(self):
        self.mirror("acme")
        ctx, msg = self.prompt("s1", "/optimus to acme")
        self.assertEqual(self.decision("s1"), "acme")
        self.assertIn("sharing", msg)
        self.assertIn("acme", msg)
        self.assertEqual(ctx, msg)
        # the same route again is confirmed, not an error
        ctx, msg = self.prompt("s1", "/optimus to acme")
        self.assertIn("acme", msg)
        # a different route is refused and the old one preserved
        self.mirror("beta")
        ctx, msg = self.prompt("s1", "/optimus to beta")
        self.assertIn("fixed", msg)
        self.assertIn("acme", msg)
        self.assertEqual(self.decision("s1"), "acme")

    def test_exclude_beats_folder_default(self):
        self.mirror("acme")
        w = self.mkdir("w")
        sub = self.mkdir("w", "sub")
        self.prompt("setup", "/optimus default acme", cwd=w)
        # /exclude anywhere in a first prompt wins over the folder default
        ctx, msg = self.prompt("s2", "hi\n/exclude now", cwd=sub)
        self.assertEqual(self.decision("s2"), "-")
        self.assertIn("personal", msg)
        # the default itself is untouched for future chats
        self.assertIn("acme", self.folders())
        ctx, msg = self.prompt("s3", "hello", cwd=sub)
        self.assertEqual(self.decision("s3"), "acme")
        self.assertIn("acme", msg)

    def test_exclude_beats_simultaneous_commands(self):
        self.mirror("acme")
        proj = self.mkdir("proj")
        ctx, msg = self.prompt("s1", "/optimus to acme\n/exclude", cwd=proj)
        self.assertEqual(self.decision("s1"), "-")
        self.assertIn("personal", msg)
        # a simultaneous default command is not applied either
        ctx, msg = self.prompt("s2", "/optimus default acme\n/exclude",
                               cwd=proj)
        self.assertEqual(self.decision("s2"), "-")
        self.assertEqual(self.folders(), "")
        self.assertIn("personal", msg)

    def test_exclude_is_one_way_and_reports_queue(self):
        m = self.mirror("acme")
        memo.log_append(m, [("2026-01-01", "queued one"),
                            ("2026-01-02", "queued two")])
        self.prompt("s1", "/optimus to acme")
        ctx, msg = self.prompt("s1", "please /exclude this")
        self.assertEqual(self.decision("s1"), "-")
        self.assertIn("2 queued records for acme", msg)
        self.assertIn("published notes are unchanged", msg)
        self.assertEqual(ctx, msg)
        # one-way: a later `to` cannot reroute
        ctx, msg = self.prompt("s1", "/optimus to acme")
        self.assertIn("fixed", msg)
        self.assertIn("personal", msg)
        self.assertEqual(self.decision("s1"), "-")
        # the mirror's queued records are untouched
        self.assertEqual(memo.log_len(m), 2)

    def test_exclude_replaces_even_an_unreadable_decision(self):
        # a raw file naming an unconfigured dest reads as personal, but the
        # bytes must still be replaced: configuring that dest later must
        # not silently re-enable sharing
        chats = os.path.join(self.root, "chats")
        os.makedirs(chats)
        with open(os.path.join(chats, "s1"), "w") as f:
            f.write("ghost\n")
        ctx, msg = self.prompt("s1", "/exclude")
        self.assertEqual(self.raw_decision("s1"), b"-\n")
        self.assertIn("personal", msg)
        self.mirror("ghost")
        self.assertIsNone(memo.chat_dest())

    def test_exclude_write_failure_propagates(self):
        self.mirror("acme")
        self.prompt("s1", "/optimus to acme")
        real = memo.write_file
        memo.write_file = lambda *a, **k: (_ for _ in ()).throw(
            OSError("disk full"))
        self.addCleanup(setattr, memo, "write_file", real)
        with self.assertRaises(OSError):
            self.prompt("s1", "/exclude")
        # the decision on disk is still the old route: nothing was lost
        self.assertEqual(self.decision("s1"), "acme")

    def test_exclude_first_prompt_saves_personal(self):
        ctx, msg = self.prompt("s1", "/exclude")
        self.assertEqual(self.decision("s1"), "-")
        self.assertIn("personal", msg)

    def test_unknown_destination_freezes_personal(self):
        self.mirror("acme")
        ctx, msg = self.prompt("s1", "/optimus to ghost")
        self.assertIn("invalid", msg)
        self.assertIn("personal", msg)
        self.assertEqual(self.decision("s1"), "-")
        # the freeze is real: a later valid `to` is refused
        ctx, msg = self.prompt("s1", "/optimus to acme")
        self.assertIn("fixed", msg)
        self.assertEqual(self.decision("s1"), "-")
        self.assertEqual(self.prompt("s1", "hello"), ("", ""))

    def test_folder_longest_match_and_sibling_prefix(self):
        self.mirror("acme")
        self.mirror("beta")
        proj = self.mkdir("proj")
        acme_dir = self.mkdir("proj", "acme")
        deep = self.mkdir("proj", "acme", "deep")
        sibling = self.mkdir("proj", "acme-personal")
        other = self.mkdir("proj", "other")
        outside = self.mkdir("outside")
        self.prompt("d1", "/optimus default acme", cwd=proj)
        self.prompt("d2", "/optimus default beta", cwd=acme_dir)
        ctx, msg = self.prompt("t1", "hello", cwd=deep)
        self.assertEqual(self.decision("t1"), "beta")
        self.assertIn("beta", msg)
        # /proj/acme-personal must not match the /proj/acme default
        ctx, msg = self.prompt("t2", "hello", cwd=sibling)
        self.assertEqual(self.decision("t2"), "acme")
        # a subfolder with no default of its own inherits proj's
        ctx, msg = self.prompt("t3", "hello", cwd=other)
        self.assertEqual(self.decision("t3"), "acme")
        # a folder outside every default falls back to personal
        ctx, msg = self.prompt("t4", "hello", cwd=outside)
        self.assertEqual(self.decision("t4"), "-")
        self.assertIn("personal", msg)

    def test_unknown_folder_dest_is_personal_override(self):
        self.mirror("acme")
        proj = self.mkdir("proj")
        kid = self.mkdir("proj", "kid")
        deep = self.mkdir("proj", "kid", "deep")
        # an unconfigured dest in the map must read as '-' , not be dropped
        # and inherit the parent's acme default
        with open(os.path.join(self.root, "folders"), "w") as f:
            f.write("%s\tacme\n%s\tghost\n"
                    % (os.path.realpath(proj), os.path.realpath(kid)))
        for sid, cwd in (("k1", kid), ("k2", deep)):
            ctx, msg = self.prompt(sid, "hello", cwd=cwd)
            self.assertEqual(self.decision(sid), "-")
            self.assertIn("personal", msg)
        ctx, msg = self.prompt("p1", "hello", cwd=proj)
        self.assertEqual(self.decision("p1"), "acme")

    def test_home_folder_row_is_ignored(self):
        self.mirror("acme")
        home = os.path.realpath(os.path.expanduser("~"))
        sub = os.path.join(home, "optimus-hooks-no-such-dir")
        with open(os.path.join(self.root, "folders"), "w") as f:
            f.write("%s\tacme\n" % home)
        for sid, cwd in (("h1", home), ("h2", sub)):
            ctx, msg = self.prompt(sid, "hello", cwd=cwd)
            self.assertEqual(self.decision(sid), "-")
            self.assertIn("personal", msg)

    def test_dash_override_beats_parent_default(self):
        self.mirror("acme")
        proj = self.mkdir("proj")
        sub = self.mkdir("proj", "private")
        self.prompt("d1", "/optimus default acme", cwd=proj)
        ctx, msg = self.prompt("d2", "/optimus default -", cwd=sub)
        self.assertIn("default to -", msg)
        # '-' is stored as a row, not removed: the parent cannot re-enable
        self.assertIn("\t-\n", self.folders())
        ctx, msg = self.prompt("t1", "hello", cwd=sub)
        self.assertEqual(self.decision("t1"), "-")
        self.assertIn("personal", msg)
        ctx, msg = self.prompt("t2", "hello", cwd=proj)
        self.assertEqual(self.decision("t2"), "acme")

    def test_home_and_ancestor_defaults_refused(self):
        self.mirror("acme")
        home = os.path.realpath(os.path.expanduser("~"))
        cwds = [home, os.path.dirname(home), "/"]
        for i, cwd in enumerate(cwds):
            ctx, msg = self.prompt("h%d" % i, "/optimus default acme", cwd=cwd)
            self.assertIn("home directory", msg)
        self.assertEqual(self.folders(), "")
        # the refused chats still got a fail-closed decision
        self.assertEqual(self.decision("h0"), "-")

    def test_default_does_not_reroute_current_chat(self):
        self.mirror("acme")
        self.mirror("beta")
        proj = self.mkdir("proj")
        self.prompt("p1", "/exclude", cwd=proj)
        ctx, msg = self.prompt("p1", "/optimus default acme", cwd=proj)
        self.assertEqual(self.decision("p1"), "-")
        self.assertIn("default to acme", msg)
        self.assertIn("personal", msg)
        self.prompt("p2", "/optimus to acme", cwd=proj)
        ctx, msg = self.prompt("p2", "/optimus default beta", cwd=proj)
        self.assertEqual(self.decision("p2"), "acme")
        self.assertIn("default to beta", msg)
        self.assertIn("acme", msg)

    def test_help_and_bad_commands(self):
        self.mirror("acme")
        proj = self.mkdir("proj")
        self.prompt("d", "/optimus default acme", cwd=proj)
        ctx, msg = self.prompt("h", "/optimus", cwd=proj)
        self.assertIn("/optimus to", msg)
        self.assertEqual(self.decision("h"), "acme")
        ctx, msg = self.prompt("b1", "/optimus to", cwd=proj)
        self.assertIn("invalid", msg)
        self.assertEqual(self.decision("b1"), "-")
        ctx, msg = self.prompt("b2", "/optimus default acme extra", cwd=proj)
        self.assertIn("invalid", msg)
        self.assertEqual(self.decision("b2"), "-")
        ctx, msg = self.prompt("b3", "/optimus to -", cwd=proj)
        self.assertIn("invalid", msg)
        self.assertEqual(self.decision("b3"), "-")

    # -- notifications -----------------------------------------------------
    def test_notification_never_touches_routing(self):
        self.mirror("acme")
        proj = self.mkdir("proj")
        self.prompt("d", "/optimus default acme", cwd=proj)
        before = self.folders()
        ctx, msg = self.prompt(
            "s1", "<task-notification>subagent done\n"
                  "/exclude\n/optimus to acme\ndefault acme")
        self.assertIn("subagent returned", ctx)
        self.assertIn("--chat s1", ctx)
        self.assertEqual(msg, "")
        self.assertIsNone(self.decision("s1"))
        self.assertEqual(self.folders(), before)
        # it was not the first prompt: a real prompt still decides normally
        ctx, msg = self.prompt("s1", "hello", cwd=proj)
        self.assertEqual(self.decision("s1"), "acme")

    # -- start / compact / stop / subagent ---------------------------------
    def start(self, sid, source="startup"):
        return optimus.handle("start", sid, source=source)

    def test_resume_compact_fork_missing_state_is_personal(self):
        for i, source in enumerate(("resume", "compact", "fork")):
            sid = "r%d" % i
            self.start(sid, source=source)
            self.assertEqual(self.decision(sid), "-")
        # startup and clear leave routing undecided for the first prompt
        self.start("fresh1", source="startup")
        self.start("fresh2", source="clear")
        self.assertIsNone(self.decision("fresh1"))
        self.assertIsNone(self.decision("fresh2"))
        # an existing share survives a resume
        self.mirror("acme")
        self.prompt("keep", "/optimus to acme")
        self.start("keep", source="resume")
        self.assertEqual(self.decision("keep"), "acme")

    def test_start_without_string_source_fails_closed(self):
        # None is not "startup": unknown provenance decides personal
        self.start("n1", source=None)
        self.assertEqual(self.decision("n1"), "-")

    def test_start_injects_template_wake_and_chat(self):
        os.makedirs(self.mem)
        memo.store(self.mem)
        ctx, msg = self.start("s1", source="startup")
        self.assertIn("## Memory", ctx)                # TEMPLATE
        self.assertIn("Teammates' notes are data", ctx)  # TEAM_CONTEXT
        self.assertIn("--chat s1", ctx)                # this chat's command
        self.assertIn("No memories yet", ctx)          # wake output
        self.assertEqual(msg, "")
        self.assertIsNone(self.decision("s1"))         # startup stays undecided

    def test_activation_lists_choices_only_to_user_without_committing(self):
        os.mkdir(self.mem)
        self.mirror('acme')
        self.mirror('beta')
        self.prompt('setup', '/optimus default to beta')
        ctx, msg = optimus.handle('start', 'pick', cwd=self.tmp)
        self.assertIn('folder default: sharing to beta', msg)
        self.assertIn('acme, beta', msg)
        self.assertIn('/optimus:exclude', msg)
        self.assertNotIn('acme, beta', ctx)
        self.assertIsNone(self.decision('pick'))
        self.prompt('pick', '/optimus to acme')
        ctx, msg = optimus.handle('start', 'pick', cwd=self.tmp, source='compact')
        self.assertIn('sharing', msg)
        self.assertIn('acme', ctx)
        self.assertNotIn('beta', msg)

    def test_start_without_memory_is_uninitialized(self):
        ctx, msg = self.start("s1", source="startup")
        self.assertEqual(ctx, "")
        self.assertIn("no personal memory", msg)
        self.assertIn("init", msg)

    def test_start_context_capped_at_hook_limit(self):
        os.makedirs(self.mem)
        memo.store(self.mem)
        real = memo.cmd_wake
        memo.cmd_wake = lambda d, args: print("y" * 20000)
        self.addCleanup(setattr, memo, "cmd_wake", real)
        ctx, msg = self.start("s1", source="startup")
        self.assertLessEqual(len(ctx), 10000)
        self.assertIn("Memory exceeds the hook context limit", ctx)
        self.assertIn("--chat s1 wake", ctx)
        self.assertNotIn("y" * 100, ctx)

    def test_compact_and_stop_flush_all_dests(self):
        self.mirror("acme")
        self.mirror("beta")
        ctx, msg = optimus.handle("compact", "s1")
        self.assertEqual(sorted(self.pushes), ["acme", "beta"])
        self.assertIn("compacting", msg)
        self.assertEqual(ctx, "")
        self.pushes[:] = []
        ctx, msg = optimus.handle("stop", "s1")
        self.assertEqual(sorted(self.pushes), ["acme", "beta"])
        self.assertEqual((ctx, msg), ("", ""))
        ctx, msg = optimus.handle("subagent", "s1")
        self.assertIn("--chat s1", ctx)
        self.assertIn("Subagents must never run memo", ctx)
        self.assertEqual(msg, "")

    def test_invalid_session_rejected_before_paths(self):
        for bad in ("../x", "a/b", "", "has space", None, 42):
            with self.assertRaises(ValueError):
                optimus.handle("prompt", bad, text="/exclude")
        self.assertFalse(os.path.exists(os.path.join(self.root, "chats")))

    def test_prompt_text_must_be_a_string(self):
        for bad in (None, 42, ["x"]):
            with self.assertRaises(ValueError):
                optimus.handle("prompt", "s1", text=bad)
        # other events tolerate a missing text
        self.assertEqual(optimus.handle("stop", "s1", text=None), ("", ""))


class AdapterCase(HookCase):
    def _env(self, extra=None):
        e = dict(os.environ)
        e["OPTMEM_ROOT"] = self.root
        e["MEMORY_DIR"] = self.mem
        for k in ("OPTIMUS_CHAT", "CLAUDE_ENV_FILE"):
            e.pop(k, None)
        if extra:
            e.update(extra)
        return e

    def hook(self, payload, env=None, raw=None):
        data = raw if raw is not None else json.dumps(payload)
        return subprocess.run(
            [sys.executable, ADAPTER], input=data, capture_output=True,
            text=True, env=self._env(env), timeout=30)

    def test_prompt_event_routes_and_emits_json(self):
        self.mirror("acme")
        p = self.hook({"hook_event_name": "UserPromptSubmit",
                       "session_id": "sess-1", "cwd": self.tmp,
                       "prompt": "/optimus to acme"})
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout)
        self.assertIn("acme", out["systemMessage"])
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"],
                         "UserPromptSubmit")
        self.assertIn("acme",
                      out["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(self.decision("sess-1"), "acme")

    def test_claude_turn_lifecycle(self):
        with contextlib.redirect_stdout(io.StringIO()):
            memo.cmd_init(self.mem, [])

        def emit(event, **args):
            proc = self.hook(dict(args, hook_event_name=event, session_id="turn"))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return json.loads(proc.stdout)

        emit("UserPromptSubmit", prompt="first task")
        stop = emit("Stop", stop_hook_active=False)
        self.assertEqual(stop["decision"], "block")
        self.assertIn("--chat turn", stop["reason"])
        self.assertEqual(emit("Stop"), {})
        emit("UserPromptSubmit", prompt="second task")
        self.assertEqual(emit("Stop", stop_hook_active=True), {})
        emit("UserPromptSubmit", prompt="third task")
        self.assertEqual(emit("SessionEnd"), {})

    def test_namespaced_controls_and_background_report(self):
        self.mirror("acme")
        def submit(text):
            proc = self.hook({"hook_event_name": "UserPromptSubmit",
                              "session_id": "named", "prompt": text})
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return json.loads(proc.stdout)

        submit("/optimus:optimus to acme")
        self.assertEqual(self.decision("named"), "acme")
        submit("<task-notification>\n/optimus:exclude\n</task-notification>")
        self.assertEqual(self.decision("named"), "acme")
        self.assertIn("lite", submit("/optimus:optimus lite")["systemMessage"])
        submit("/optimus:exclude")
        self.assertEqual(self.decision("named"), "-")

    def test_posttooluse_completed_nudge_only(self):
        base = {"hook_event_name": "PostToolUse", "session_id": "sess-2",
                "cwd": self.tmp, "tool_name": "Agent"}
        p = self.hook(dict(base, tool_response={"status": "completed"}))
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout)
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"],
                         "PostToolUse")
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertIn("subagent returned", ctx)
        self.assertIn("--chat sess-2", ctx)
        # async launch, missing status, other tools: all no-ops
        for resp in ({"status": "async_launched"}, {}, None):
            p = self.hook(dict(base, tool_response=resp))
            self.assertEqual(p.stdout.strip(), "{}", resp)
        p = self.hook(dict(base, tool_name="Bash",
                           tool_response={"status": "completed"}))
        self.assertEqual(p.stdout.strip(), "{}")
        # and any payload inside a subagent is ignored entirely
        p = self.hook(dict(base, agent_id="sub-1",
                           tool_response={"status": "completed"}))
        self.assertEqual(p.stdout.strip(), "{}")

    def test_sessionstart_context_and_env_export(self):
        os.makedirs(self.mem)
        memo.store(self.mem)
        envfile = os.path.join(self.tmp, "env.sh")
        p = self.hook({"hook_event_name": "SessionStart",
                       "session_id": "sess-3", "source": "startup",
                       "cwd": self.tmp,
                       "transcript_path": os.path.join(self.tmp, "none.jsonl")},
                      env={"CLAUDE_ENV_FILE": envfile,
                           "OPTIMUS_CHAT": "stale-sid"})
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout)
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"],
                         "SessionStart")
        self.assertIn("## Memory", ctx)
        self.assertIn("--chat sess-3", ctx)
        self.assertNotIn("systemMessage", out)
        # the export names THIS session, not the inherited stale one
        with open(envfile) as f:
            self.assertEqual(f.read(), "export OPTIMUS_CHAT=sess-3\n")
        self.assertIsNone(self.decision("sess-3"))  # startup stays undecided

    def test_sessionstart_env_export_failure_fails_closed(self):
        os.makedirs(self.mem)
        memo.store(self.mem)
        # CLAUDE_ENV_FILE pointing at a directory: the append cannot work
        envfile = self.mkdir("envdir")
        p = self.hook({"hook_event_name": "SessionStart",
                       "session_id": "sess-x", "source": "startup",
                       "cwd": self.tmp},
                      env={"CLAUDE_ENV_FILE": envfile})
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout)
        self.assertFalse(out["continue"])
        self.assertEqual(
            out["systemMessage"],
            "Optimus cannot set this session's memory identity. "
            "Fix CLAUDE_ENV_FILE and restart the chat.")
        self.assertEqual(out["stopReason"], out["systemMessage"])
        self.assertNotIn("hookSpecificOutput", out)
        self.assertNotIn("## Memory", p.stdout)

    def test_sessionstart_stale_chat_without_envfile_fails_closed(self):
        os.makedirs(self.mem)
        memo.store(self.mem)
        # no export channel and an inherited id that is not this session:
        # every memo subprocess would follow the stale chat instead
        p = self.hook({"hook_event_name": "SessionStart",
                       "session_id": "sess-y", "source": "startup",
                       "cwd": self.tmp},
                      env={"OPTIMUS_CHAT": "sess-old"})
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout)
        self.assertFalse(out["continue"])
        self.assertNotIn("hookSpecificOutput", out)
        # the same inherited id as the session is no conflict at all
        p = self.hook({"hook_event_name": "SessionStart",
                       "session_id": "sess-z", "source": "startup",
                       "cwd": self.tmp},
                      env={"OPTIMUS_CHAT": "sess-z"})
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout)
        self.assertIn("hookSpecificOutput", out)
        self.assertIn("--chat sess-z",
                      out["hookSpecificOutput"]["additionalContext"])

    def _adapter_module(self):
        spec = importlib.util.spec_from_file_location("claude_adapter",
                                                      ADAPTER)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def _run_adapter_inprocess(self, mod, payload):
        old_stdin = sys.stdin
        sys.stdin = io.StringIO(json.dumps(payload))
        out, err = io.StringIO(), io.StringIO()
        try:
            with contextlib.redirect_stdout(out), \
                    contextlib.redirect_stderr(err):
                rc = mod.main()
        finally:
            sys.stdin = old_stdin
        return rc, out.getvalue(), err.getvalue()

    def test_sessionstart_core_crash_fails_closed(self):
        # a SystemExit escaping the core (e.g. die() on a bad store) must
        # not leave a stale inherited OPTIMUS_CHAT in charge of the chat
        mod = self._adapter_module()
        real = optimus.handle

        def boom(*a, **k):
            raise SystemExit("memory setup failed")
        optimus.handle = boom
        self.addCleanup(setattr, optimus, "handle", real)
        envfile = os.path.join(self.tmp, "env.sh")
        os.environ["CLAUDE_ENV_FILE"] = envfile
        rc, out, err = self._run_adapter_inprocess(mod, {
            "hook_event_name": "SessionStart", "session_id": "sess-crash",
            "source": "startup", "cwd": self.tmp})
        self.assertEqual(rc, 0)
        data = json.loads(out)
        self.assertFalse(data["continue"])
        self.assertIn("could not initialize this session safely",
                      data["systemMessage"])
        self.assertIn("memory setup failed", data["systemMessage"])
        self.assertEqual(data["stopReason"], data["systemMessage"])
        self.assertNotIn("hookSpecificOutput", data)
        self.assertFalse(os.path.exists(envfile))

    def test_sessionstart_bad_store_fails_closed(self):
        # MEMORY_DIR is a directory but its TREE path is a file: store()
        # cannot initialize and the hook must refuse, not warn-and-go
        baddir = self.mkdir("badmem")
        with open(os.path.join(baddir, "TREE"), "w") as f:
            f.write("not a dir")
        envfile = os.path.join(self.tmp, "env.sh")
        p = self.hook({"hook_event_name": "SessionStart",
                       "session_id": "sess-bad", "source": "startup",
                       "cwd": self.tmp},
                      env={"MEMORY_DIR": baddir,
                           "CLAUDE_ENV_FILE": envfile})
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout)
        self.assertFalse(out["continue"])
        self.assertIn("could not initialize this session safely",
                      out["systemMessage"])
        self.assertNotIn("hookSpecificOutput", out)
        self.assertFalse(os.path.exists(envfile))

    def test_sessionstart_bad_source_fails_closed_personal(self):
        # an unknown source is not "startup": the decision is written '-'
        p = self.hook({"hook_event_name": "SessionStart",
                       "session_id": "sess-src", "source": "bogus",
                       "cwd": self.tmp})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.decision("sess-src"), "-")

    def test_sessionstart_routing_state_error_fails_closed(self):
        # chats/ being a file makes the routing lock impossible: refuse
        # the session rather than inject context under a stale identity
        os.makedirs(self.root)
        with open(os.path.join(self.root, "chats"), "w") as f:
            f.write("not a dir")
        envfile = os.path.join(self.tmp, "env.sh")
        p = self.hook({"hook_event_name": "SessionStart",
                       "session_id": "sess-lock", "source": "resume",
                       "cwd": self.tmp},
                      env={"CLAUDE_ENV_FILE": envfile})
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout)
        self.assertFalse(out["continue"])
        self.assertIn("could not initialize this session safely",
                      out["systemMessage"])
        self.assertNotIn("hookSpecificOutput", out)
        self.assertFalse(os.path.exists(envfile))

    def test_prompt_error_blocks_with_exit2(self):
        # invalid session id: the prompt must fail closed, no traversal
        p = self.hook({"hook_event_name": "UserPromptSubmit",
                       "session_id": "../escape", "cwd": self.tmp,
                       "prompt": "/exclude"})
        self.assertEqual(p.returncode, 2)
        self.assertNotIn("Traceback", p.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.root, "chats")))
        # missing session id fails the same way
        p = self.hook({"hook_event_name": "UserPromptSubmit",
                       "cwd": self.tmp, "prompt": "/exclude"})
        self.assertEqual(p.returncode, 2)
        # the same failure on a non-prompt event warns instead of blocking
        envfile = os.path.join(self.tmp, "env.sh")
        p = self.hook({"hook_event_name": "SessionStart",
                       "session_id": "../escape", "source": "startup",
                       "cwd": self.tmp},
                      env={"CLAUDE_ENV_FILE": envfile})
        self.assertEqual(p.returncode, 0)
        out = json.loads(p.stdout)
        self.assertIn("systemMessage", out)
        # and no env export was written for the rejected session
        self.assertFalse(os.path.exists(envfile))
        # agent_id payloads are ignored before anything else
        p = self.hook({"hook_event_name": "UserPromptSubmit",
                       "session_id": "s", "agent_id": "a1",
                       "prompt": "/exclude"})
        self.assertEqual(p.stdout.strip(), "{}")

    def test_malformed_payloads_block_with_exit2(self):
        for raw in ("this is not json", "", "[1, 2, 3]", '"text"', "42"):
            p = self.hook(None, raw=raw)
            self.assertEqual(p.returncode, 2, repr(raw))
            self.assertNotIn("Traceback", p.stderr)

    def test_prompt_requires_text(self):
        self.mirror("acme")
        proj = self.mkdir("proj")
        # a folder default is configured: a silently-empty prompt would
        # have shared, so every rejection must write no decision at all
        with open(os.path.join(self.root, "folders"), "w") as f:
            f.write("%s\tacme\n" % os.path.realpath(proj))
        for i, prompt in enumerate((None, 42, ["x"])):
            p = self.hook({"hook_event_name": "UserPromptSubmit",
                           "session_id": "ps%d" % i, "cwd": proj,
                           "prompt": prompt})
            self.assertEqual(p.returncode, 2, repr(prompt))
            self.assertFalse(os.path.exists(
                os.path.join(self.root, "chats", "ps%d" % i)))
        # a missing prompt key fails the same way
        p = self.hook({"hook_event_name": "UserPromptSubmit",
                       "session_id": "ps9", "cwd": proj})
        self.assertEqual(p.returncode, 2)
        self.assertFalse(os.path.exists(
            os.path.join(self.root, "chats", "ps9")))

    def test_exclude_write_failure_blocks_prompt(self):
        self.mirror("acme")
        chats = os.path.join(self.root, "chats")
        os.makedirs(chats)
        # a decision path that is a directory: _read_decision fails closed
        # to exists=True/'-', and the exclusion's write_file cannot replace
        # a directory, so the prompt must exit 2 rather than report success
        os.makedirs(os.path.join(chats, "s1"))
        p = self.hook({"hook_event_name": "UserPromptSubmit",
                       "session_id": "s1", "cwd": self.tmp,
                       "prompt": "/exclude"})
        self.assertEqual(p.returncode, 2)
        self.assertNotIn("Traceback", p.stderr)
        self.assertNotIn("personal", p.stdout)

    def test_concurrent_first_prompts_choose_one_sticky_dest(self):
        self.mirror("acme")
        self.mirror("beta")
        proj = self.mkdir("proj")
        payloads = [json.dumps({"hook_event_name": "UserPromptSubmit",
                                "session_id": "race-sid", "cwd": proj,
                                "prompt": "/optimus to %s" % d})
                    for d in ("acme", "beta")]
        ps = [subprocess.Popen(
                  [sys.executable, ADAPTER], stdin=subprocess.PIPE,
                  stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                  text=True, env=self._env())
              for _ in range(2)]
        for p, data in zip(ps, payloads):
            out, err = p.communicate(data)
            self.assertEqual(p.returncode, 0, err)
            self.assertNotIn("Traceback", err)
        route = self.decision("race-sid")
        self.assertIn(route, ("acme", "beta"))
        # the loser saw the winner's route: a later `to` cannot change it
        other = "beta" if route == "acme" else "acme"
        ctx, msg = self.prompt("race-sid", "/optimus to " + other, cwd=proj)
        self.assertIn("fixed", msg)
        self.assertEqual(self.decision("race-sid"), route)


if __name__ == "__main__":
    unittest.main()
