# Install and administer Optimus

## Personal setup

Use the [one-command installer](README.md#install) in a terminal. It needs `sh`, Python 3, and `curl` for the download. Use a current Claude Code CLI with plugin support for automatic hooks. Native Windows users can run the Python CLI from a checkout; the shell installer targets macOS and Linux.

To review before running, or install the current checkout without downloading another copy:

```sh
git clone https://github.com/AJSuddu15243/Optimus.git
cd Optimus
# Review install.sh and the code it installs first.
OPTIMUS_SOURCE="$PWD" sh install.sh
```

For unattended setup, add `--yes` to `sh install.sh` or replace `| sh` in the download command with `| sh -s -- --yes`. This still installs the plugin when Claude is available. It creates personal memory without enrolling you in a team or resetting existing defaults. The installer doesn’t change your shell profile. These examples assume `export PATH="$HOME/.optmem:$PATH"`.

- Run `optimus setup` again to change reminder defaults or join a team. Run `optimus --help` for commands.
- Run `claude plugin list` to check `optimus@optimus-local`. Restart Claude Code after installation or updates. Avoid loading a second copy with `--plugin-dir`.
- Rerun the installer to update. If it reports a modified file, compare your copy and back it up before moving it aside. **Do not delete `~/.optmem`**: it also holds your notes, credentials, decisions and unsent records.
- To stop automatic hooks, uninstall `optimus@optimus-local` with `claude plugin uninstall optimus@optimus-local`. If you installed the separate fresh mod, uninstall `optimus-fresh@optimus-local` too. Restart Claude. This doesn’t remove local notes or withdraw publications.

## Team admin: one-time setup

Use a dedicated Supabase project. The signup hook below affects **every new account in that project**, not just Optimus. Team members need neither Docker nor Supabase dashboard access.

1. **Keep new signups disabled** during setup. Enable the email provider and email confirmation; leave anonymous sign-in off. Configure SMTP for mail to your colleagues and check delivery and rate limits. Use the [code template](supabase/templates/magic_link.html) for both **Confirm signup** and **Magic Link**. Both must include `{{ .Token }}`.
2. Run [0001_team.sql](supabase/migrations/0001_team.sql) then [0002_invites.sql](supabase/migrations/0002_invites.sql) once in the SQL editor. Upgrading an existing team? Apply only missing migrations and keep existing team and member rows.
3. Before enabling the signup hook, create the first admin in Authentication → Users. Verify the address. In the SQL editor, replace the example email and team name below. This creates a team only if a confirmed account exists. Save the returned team UUID; no result means you should check the account and email first.

```sql
with owner_account as (
  select id, email from auth.users
  where lower(email) = lower('admin@example.com') and email_confirmed_at is not null
), new_team as (
  insert into public.teams (name) select 'acme' where exists (select from owner_account)
  returning id
)
insert into public.members (team_id, user_id, email, role)
select t.id, a.id, a.email, 'admin' from new_team t cross join owner_account a
returning team_id;
```

4. In Authentication → Hooks, set **Before User Created** to the Postgres function `public.optimus_before_user_created`. Only after the hook is active, allow new email signups. The hook rejects addresses without an unexpired invitation. If you cannot use the hook, leave signups disabled and provision confirmed accounts in the dashboard before inviting them. Never enable unrestricted signup as a workaround.
5. Run `optimus create` (or select **create** in setup). This connects your machine to the team created above; it does not provision a cloud project. Enter `https://<project-ref>.supabase.co`, the project’s **publishable or legacy anon key**, team UUID and a short local destination such as `acme`. Confirm the project, enter your admin email, then its one-time code. Never use a service-role key, `sb_secret_` key, or database password. Already configured and signed in as the team admin? Skip this step.

## Invite and join

**Admin:** run `optimus invite acme`. Verify the destination, enter the teammate’s email and send them the printed `optimus-team-v1:…` string through a trusted channel. This command authorizes the email; it does **not** send an email. The permission lasts seven days. Invite the address again to renew it.

**Teammate:** install Optimus and choose **join**, or run `optimus join`. Paste the string, check the project URL, team UUID and destination with the admin, and only then confirm. Enter the invited address and the code Supabase emails you. Don’t send the code to the admin. Membership requires the verified address, not just the string. The string contains connection details, not a personal token. Joining never backfills old notes.

**Start sharing:** open a new Claude Code chat and send `/optimus:optimus to acme` first. `/optimus:exclude` stops future publication for that chat. Never put credentials in a Claude prompt. For a clean invitation test use a second account and a different machine or OS user.

**Remove access:** in the SQL editor delete the matching pending invitation from `private.team_invites` and membership from `public.members`, scoped to that team and user. Removal stops new server reads and writes but doesn’t remove copies already downloaded. Don’t delete individual published rows: gaps break sequential pulls.

## Inspect and troubleshoot

```sh
optimus sync                            # local queue and last error
optimus sync push acme                  # retry now
optimus sync pull acme                  # copy teammates’ trees, read-only
optimus sync find acme 'release|deploy' # online Postgres regex
optimus sync zoom acme TREE_UUID 0-1    # expand a published pair
optimus --from acme/TREE_UUID recall 'release'  # offline search
```

Replace `TREE_UUID` with an ID from `pull` or `find`. If a destination reports `needs-login`, run `memo sync login acme you@example.com` and follow the instructions. A failed email check can mean an expired invite, a missing Auth hook, an unconfirmed address, or a mail-delivery limit. Check the project’s Auth logs without sharing codes or tokens.

`MEMORY_DIR` controls personal memory (default `~/.optmem/memory`). `OPTMEM_ROOT` independently controls `chats/`, `folders`, `modes.json`, `out/`, `team/` and `auth/` (default `~/.optmem`). Use a separate installation identity per device; do not copy an outbound tree to another machine. A fork or resumed chat with a missing decision stays personal. Claude’s pre-compaction hook can warn and retry uploads, but memory is reloaded only when the next session-start event arrives.

## Verify from a checkout

```sh
python3 -B test.py
python3 -B -m unittest discover -s tests
python3 tests/install_clean.py           # sandboxed macOS + installed Claude
python3 tests/install_clean.py --remote  # same check against GitHub main
python3 tests/smoke_claude.py            # macOS + Claude + loopback model stub
node --test tests/fresh.test.mjs         # optional mod callbacks, Node 22.18+
python3 tests/e2e_local.py               # Supabase CLI and local Docker
```

The last test uses a disposable project, Postgres, Auth, PostgREST and Mailpit. It may pull Docker images. Docker must be able to bind-mount the email template under the test’s temporary directory. If using a VM such as Colima, set `TMPDIR` to a directory shared with the VM. The local service key is for fixture setup only. It does not test hosted SMTP or touch a hosted database.
