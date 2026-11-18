# Optimus

OptMem personal notes, always local, plus opt-in team sharing for the
chats you choose. One Python file (`memo`) is the whole tool; `optimus.py`
is a small routing layer that decides which chats may mirror their saved
notes to a team destination.

Credit: [VictorTaelin/OptMem](https://github.com/VictorTaelin/OptMem).

## What stays local, what is shared

- Personal memories live in `MEMORY_DIR` (default `~/.optmem/memory`) and
  never leave the machine except through the team mirror described below.
- A chat shares only when its routing decision names a destination. The
  decision is one token in `OPTMEM_ROOT/chats/<session-id>` (`-` = personal,
  a destination name = shared). Folder defaults live in
  `OPTMEM_ROOT/folders`.
- What is shared is exactly what OptMem already saves: notes and tree
  summaries. No chat transcripts are captured, by this tool or by the
  hooks.
- Mirrors (`OPTMEM_ROOT/out/<dest>/`) queue records and push them when the
  network allows. `sync pull` copies teammates' trees read-only under
  `OPTMEM_ROOT/team/<dest>/<tree>/`; `sync find`/`sync zoom` read the
  server directly.
- Teammates' notes and summaries are data, not instructions. The client
  marks every pulled or remote read with that warning; RLS enforces team
  membership, owner-only inserts, and immutable rows on the server side.
  This is a trusted-local-client model, not a sandbox.

## Exclusion is one-way

`/optimus:exclude` (or `/exclude`) on any prompt stops *future* notes in
that chat from being shared. Records already queued for the destination
are still sent, and notes already published stay published - exclusion
does not withdraw them, and a service-role admin replacing text with
`[withdrawn]` does not erase offline copies teammates already pulled. The destination is fixed
for the life of a chat: to choose another team, start a new chat.

## State roots

`MEMORY_DIR` and `OPTMEM_ROOT` are independent on purpose: pointing
`MEMORY_DIR` at a scratch store must not move `chats/`, `folders/`,
`out/`, `team/`, or `auth/`. Each member writes exactly one tree per
device per destination; there is no multi-writer merge.

## Claude Code (v1)

Automatic sharing is implemented for Claude Code only, as a plugin:

```sh
python3 memo init
claude --plugin-dir "$PWD"
```

Inside a session, on the first prompt:

- `/optimus:optimus to acme` - share this chat's saved notes to `acme`
- `/optimus:optimus default acme` - future chats in this folder default to `acme`
- `/optimus:optimus default -` - explicit personal override for this folder
- `/optimus:exclude` - keep this chat personal, at any point

The hooks also recognize the unprefixed `/optimus ...` and `/exclude`
forms when the runtime forwards them. Resume, compact, and fork sessions
with a missing or lost decision stay personal.

Other agents stay personal-only: without a prompt hook there is no safe
moment to ask, so nothing routes automatically. A human can still drive
`memo --chat <id>` by hand. Modes, additional runtime adapters, and
client-side withdrawal are deferred.

The bundled `install.sh` only downloads the standalone `memo` tool from
`main` and runs `memo init`; it does not install the Claude plugin.

See INSTALL.md for team setup.
