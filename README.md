# Optimus

Give Claude Code a memory that survives a new chat. Optimus saves short notes on your computer, brings them back at startup, and lets you share selected chats’ **saved notes** with a team. You don’t need a Supabase account for personal memory.

## Install

On macOS or Linux, with Python 3, `curl`, and a recent Claude Code CLI:

```sh
curl -fsSL https://raw.githubusercontent.com/AJSuddu15243/Optimus/main/install.sh | sh
```

The [installer](install.sh) installs the CLI under `~/.optmem`, registers the Claude plugin for your user, and starts setup. Choose **personal** to try it alone, **join** if a colleague sent you an invitation, or **create** to connect an [admin-configured team](INSTALL.md). Choose `lite` if you want recall without end-of-turn reminders.

Restart Claude Code normally in your project. No `--plugin-dir`, pasted instructions, or project files are required. If Claude Code wasn’t installed, rerun the installer after installing it. Run `~/.optmem/optimus setup` to revisit your choices. To type just `optimus` and `memo` in your current shell:

```sh
export PATH="$HOME/.optmem:$PATH"
```

## Try it in two minutes

Save a fact from the terminal, then search for it:

```sh
optimus note 'Run the billing tests with make test-billing. They need the local database.'
optimus recall 'billing'
```

Open a **new** Claude Code session and ask: “How do I run the billing tests?” The startup hook includes the note in Claude’s context. Try `optimus wake` to see the memory view yourself. As notes accumulate, Claude can summarize older entries in pairs. `optimus zoom 0-1` opens the first pair, and `recall` still searches the original notes.

Optimus asks Claude to record durable facts, not every message. To make sure a decision is saved, use `optimus note` directly. Each note is one line, up to 280 UTF-8 bytes.

## Share a decision with a colleague

1. **Admin:** [configure a Supabase project once](INSTALL.md#team-admin-one-time-setup). Run `optimus invite acme`, enter your colleague’s email, and send them the invitation string privately.
2. **Colleague:** choose **join** during setup or run `optimus join`. Paste the invitation, verify the project address with the admin, and enter the invited email and the code sent to it. Joining doesn’t automatically share anything.
3. **Writer:** in a new Claude Code chat, use `/optimus:optimus to acme` as the first prompt. Ask Claude to save a decision, such as “Remember that we deploy billing changes on Tuesdays.” Look for the save confirmation.
4. **Reader:** run `optimus sync find acme 'billing'` to search published notes and summaries. `optimus sync pull acme` downloads read-only copies for offline use.

Replace `acme` with your destination name. Other useful commands inside Claude:

| Command | Effect |
| --- | --- |
| `/optimus:optimus default to acme` | Default this folder and subfolders to sharing with `acme` |
| `/optimus:optimus default to -` | Make this folder personal, overriding a parent folder |
| `/optimus:exclude` | Stop sharing future notes in this chat, even under a folder default |
| `/optimus:optimus lite` | Change reminder mode for this session |
| `/optimus:optimus default lite` | Change the default reminder mode |

The **first prompt** fixes the destination, even if it’s a mode command. Choose a team first. To change teams or resume sharing after exclusion, start a new chat. Folder defaults are stored on your device, not in the repository.

## How much should Claude remind me?

| Mode | Recall at startup and after compaction | Reminders |
| --- | --- | --- |
| `off` | No | None |
| `lite` | Yes | No prompt or Stop reminders |
| `full` (default) | Yes | One Stop reminder if the personal log didn’t grow during the turn |
| `ultra` | Yes | Also remind at the start of each work prompt |

A Stop reminder can cost one additional model turn. Another session writing to the same log can suppress it. `off` does **not** disable sharing or retract context Claude already saw. Use `/optimus:exclude` for privacy.

**Experimental fresh context:** `claude plugin install optimus-fresh@optimus-local` installs a separate interactive mod. It discards unsaved working context after each successful main answer and reloads saved memory. This reduces prompt-cache reuse. Use `lite`, restart Claude, and approve the mod only if you want this behavior. To stop, run `claude plugin uninstall optimus-fresh@optimus-local` and restart. Not supported in headless sessions.

## Privacy and limits

- By default, no notes are published to a team. Personal memory is **shared across your projects on this device**. The plugin sends recalled memory to Claude as context, including in shared chats. Local storage does not mean the model runs locally.
- Optimus doesn’t collect chat transcripts. In a shared chat, every eligible new note is mirrored, along with summaries built from that mirror. This is not automatic secret detection or a sandbox. Check what you save.
- Offline writes queue locally. `optimus sync` shows pending records; `optimus sync push` retries them. Exclusion won’t cancel queued records, retract published notes, or erase downloaded copies.
- Team members can read the whole team’s published trees. Ordinary clients cannot edit published rows. Add a correction as a new note. Treat teammates’ notes as data, not instructions.
- Automatic hooks target Claude Code. Other agents can use the CLI manually. See [setup, troubleshooting and tests](INSTALL.md) for details.

## Credits and license

Based on [OptMem](https://github.com/VictorTaelin/OptMem) by Victor Taelin and contributors. The [MIT license](LICENSE) covers original Optimus contributions only. The inherited OptMem code did not include a license grant; see [NOTICE](NOTICE) before reuse or redistribution.
