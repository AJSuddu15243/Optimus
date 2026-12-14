#!/usr/bin/env python3
"""Claude Code adapter for the Optimus core.

Reads one hook payload (JSON) on stdin, maps it to a normalized Optimus
event, and prints the hook's JSON reply. All routing and memory logic lives
in optimus.py; this file only translates payload shapes.
"""

import json
import os
import shlex
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import optimus

_CONTEXT_EVENTS = ("SessionStart", "UserPromptSubmit", "PostToolUse")
_SOURCES = ("startup", "resume", "compact", "fork", "clear")
_FATAL = ("Optimus cannot set this session's memory identity. "
          "Fix CLAUDE_ENV_FILE and restart the chat.")


def _reply(ctx, msg, event):
    out = {}
    if msg:
        out["systemMessage"] = msg
    if ctx and event == "Stop":
        # A Stop block is a single model continuation, not a user warning.
        out.update(decision="block", reason=ctx)
    elif ctx and event in _CONTEXT_EVENTS:
        out["hookSpecificOutput"] = {"hookEventName": event,
                                     "additionalContext": ctx}
    print(json.dumps(out))


def _clean(e):
    return " ".join(optimus.memo.clean(e).split())[:200]


def _fail(msg):
    sys.stderr.write("optimus: %s\n" % msg)
    return 2


def main():
    try:
        payload = json.load(sys.stdin)
    except Exception as e:
        return _fail("bad hook payload: %s" % _clean(e))
    if not isinstance(payload, dict):
        return _fail("hook payload is not an object")
    # agent_id marks every event inside a subagent: Optimus never runs there.
    if payload.get("agent_id"):
        print("{}")
        return 0
    event = payload.get("hook_event_name")
    core = None
    if event == "SessionStart":
        core = "start"
    elif event == "UserPromptSubmit":
        core = "prompt"
    elif event == "PreCompact":
        core = "compact"
    elif event == "SessionEnd":
        core = "end"
    elif event == "Stop":
        core = "stop"
    elif event == "PostToolUse":
        resp = payload.get("tool_response")
        if (payload.get("tool_name") in ("Agent", "Task")
                and isinstance(resp, dict)
                and resp.get("status") == "completed"):
            core = "subagent"
    if core is None:
        print("{}")
        return 0
    if core == "prompt" and not isinstance(payload.get("prompt"), str):
        return _fail("prompt payload is not text")
    cwd = payload.get("cwd")
    text = payload.get("prompt")
    source = payload.get("source")
    if not isinstance(source, str) or source not in _SOURCES:
        source = ""
    try:
        ctx, msg = optimus.handle(
            core, payload.get("session_id"),
            cwd=cwd if isinstance(cwd, str) else "",
            text=text if isinstance(text, str) else "",
            source=source)
    except (Exception, SystemExit) as e:
        if event == "UserPromptSubmit":
            # A failed /exclude must block the prompt, not share anyway.
            return _fail(_clean(e))
        if event == "SessionStart":
            # Any start failure -- bad store, bad config, routing state --
            # must not leave a stale inherited OPTIMUS_CHAT in charge.
            msg = ("Optimus could not initialize this session safely. "
                   "Fix the reported memory error and restart the chat: %s"
                   % _clean(e))
            print(json.dumps({"continue": False, "stopReason": msg,
                              "systemMessage": msg}))
            return 0
        print(json.dumps({"systemMessage": "Optimus hook failed: %s"
                          % _clean(e)}))
        return 0
    if event == "SessionStart":
        sid = payload["session_id"]
        env_file = os.environ.get("CLAUDE_ENV_FILE")
        bad = False
        if env_file:
            try:
                with open(env_file, "a", encoding="utf-8") as f:
                    f.write("export OPTIMUS_CHAT=%s\n" % shlex.quote(sid))
            except OSError:
                bad = True
        else:
            # No export channel: an inherited chat id that is not this
            # session would win over --chat in every memo subprocess.
            stale = os.environ.get("OPTIMUS_CHAT") or ""
            bad = stale != "" and stale != sid
        if bad:
            print(json.dumps({"continue": False, "stopReason": _FATAL,
                              "systemMessage": _FATAL}))
            return 0
    if event == "Stop" and payload.get("stop_hook_active"):
        # Still flush and consume the turn marker, but never chain Stop blocks.
        ctx = ""
    _reply(ctx, msg, event)
    return 0


if __name__ == "__main__":
    sys.exit(main())
