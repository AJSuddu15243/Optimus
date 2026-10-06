# Optimus design

**Jump to:** [Decisions](#decisions) · [Layers](#layers) · [One core, thin adapters](#one-core-thin-adapters) · [Events](#events) · [Hook differences](#hook-differences-per-agent) · [Modes](#modes) · [Fork](#fork-of-optmem) · [Pinned](#pinned)

## Decisions

| # | Decision |
|---|---|
| 1 | **Core is Python.** Same as `memo`, nothing new to install. |
| 2 | **Only the user switches modes.** The agent never changes its own mode. |
| 3 | **This repo is a fork of OptMem.** `memo` stays at the root; remove `wake`'s refusal in the fork. |
| 4 | **Ship the way ponytail does:** instruction files, skills/commands, hooks. No MCP (pinned). |

## Layers

Same three layers ponytail ships. Each agent gets every layer it supports;
lower layers are the fallback.

| # | Layer | Works in | Gives |
|---|---|---|---|
| 1 | **Instruction files**: `AGENTS.md`, plus each agent's rule file (`.cursor/rules/`, `.windsurf/rules/`, `.clinerules/`, …) | almost every agent | OptMem as it is today. The model must choose to run `memo` |
| 2 | **Skills + commands**: `skills/*/SKILL.md`, `commands/*.toml` | Claude Code, Codex, Gemini CLI, Grok, Qoder, … | `/optimus` (user-only) and help |
| 3 | **Hooks / plugins** | per agent, different in each | automatic wake, modes, note nudges, compaction guard |

Layers 1–2 are shared formats: write once. Layer 3 needs a thin adapter per
agent.

## One core, thin adapters

The problem: layer 4 differs per agent (event names, input JSON, output
format). The fix, proven by ponytail (which ships ~10 agents this way):

```
 agent's hook ──► adapter (per agent) ──► optimus core ──► ~/.optmem/memo
                  rename event,           decide by mode,
                  reshape output          build the text
```

- **Core:** one program. Input: an Optimus event + the active mode. Output: the
  text to inject (or nothing). Knows nothing about any agent. Also produces
  the text for layers 1–2, so every layer shares one source of truth.
- **Adapter:** a manifest that maps the agent's hook names to Optimus events,
  plus a few lines that wrap the core's text in the output shape that agent
  expects. No logic. Command-hook agents (Claude Code, Codex, Copilot, Qoder)
  call `python3 core start|prompt|…` directly. OpenCode and pi only load JS
  plugins, so theirs is a few lines of JS that call the same Python core.
- **Mode state:** one file the core reads and writes, so every layer and every
  agent sees the same mode.

## Events

The core only knows these five. Every adapter maps onto them.

| Optimus event | What the core does |
|---|---|
| **start** | run `memo wake`; inject its output + the OptMem block |
| **prompt** | catch `/optimus <mode>`; otherwise, per mode, maybe add a "note now?" nudge |
| **compact** | before context is compacted: tell the agent to note what matters first |
| **subagent** | inject the subagent rule (today: "don't run memo"; see [Pinned](#pinned)) |
| **stop** | per mode, after a turn: nudge to note if nothing was noted |

## Hook differences per agent

From ponytail's working adapters (`hooks/ponytail-runtime.js`, `docs/agent-portability.md`, v4.9.0).
`?` = not verified yet.

| Agent | start | prompt | compact | subagent | Output format | Detected by |
|---|---|---|---|---|---|---|
| **Claude Code** | `SessionStart` | `UserPromptSubmit` | `PreCompact` | `SubagentStart` | raw stdout; `SubagentStart` needs `hookSpecificOutput` JSON | default |
| **Codex** | `SessionStart` | `UserPromptSubmit` | ? | ? | JSON: `systemMessage` + `hookSpecificOutput` | `$PLUGIN_DATA` |
| **Copilot CLI** | `sessionStart` | `userPromptSubmitted` | ? | ? | `{additionalContext}`, read on start only | `$COPILOT_PLUGIN_DATA` |
| **Qoder** | none (use prompt) | `UserPromptSubmit` | ? | `PreToolUse` on `task` | `hookSpecificOutput` JSON | `$QODER_SESSION_ID` |
| **OpenCode** | JS plugin, injects every turn | JS plugin | ? | ? | system-prompt transform | own plugin file |
| **pi** | extension, injects every turn | extension command | ? | ? | extension API | own extension |

Claude Code and Codex share one hooks file (`claude-codex-hooks.json` in ponytail).

**Gaps are fine.** If an agent has no `compact` hook, that feature is missing
there and layer 1 still works. Never fake an event with a different one.

## Modes

| Mode | start: wake | compact guard | stop nudge | prompt nudge |
|---|---|---|---|---|
| **off** | – | – | – | – |
| **lite** | ✅ | ✅ | – | – |
| **full** (default) | ✅ | ✅ | ✅ if the turn wrote no note | – |
| **ultra** | ✅ | ✅ | ✅ if the turn wrote no note | ✅ every turn |

"Wrote no note" = `LOG.txt` is the same length as when the turn started. No
judging what counts as important; the user picks how pushy Optimus is.

**User-only switching.**
- The switch happens in the `prompt` hook, which only sees text the user typed.
- The `/optimus` skill is marked user-invoked only (Claude Code:
  `disable-model-invocation: true`), so the model can't call it.
- Nothing injected into the agent mentions modes or how to change them.

`/optimus default <mode>` persists across sessions; `/optimus <mode>` lasts
the session (same split as ponytail).


## Fork of OptMem

This repo is a GitHub fork of VictorTaelin/OptMem (forked at `1fb164c`,
2026-07-30), credit Victor Taelin. Non-commercial project. `memo`,
`install.sh` and `test.py` stay where upstream has them, so Victor's updates
merge with `git fetch upstream && git merge upstream/main`. The core reads
the OptMem block from `memo` (`memo init` prints it).

Planned changes to the fork:

1. **Remove `wake`'s refusal.** Today `memo wake` exits 1 when a summary it
   needs isn't built yet. The fork renders that node from its children (or
   "not compressed yet") and hands the nap work over after the read.
2. **Point the installer at this fork.** `install.sh` (lines 5, 17) and
   `README.md` (line 10) download from `VictorTaelin/OptMem`; change them to
   `AJSuddu15243/Optimus` or installs keep getting stock `memo`.

## Pinned

1. **Subagents writing to OptMem.** Stock OptMem forbids it ("A subagent …
   must never run `memo`"): it can't judge what is already known, so its
   notes come out duplicated. pi-optchat made subagents work. Until revisited,
   the `subagent` event injects stock behavior.
2. **MCP server.** Only useful for agents with no shell, and MCP can't inject
   anything every turn. Ponytail ships one only as an optional extra
   (`ponytail-mcp/`). Revisit if a no-shell agent matters.
