# Installing Optimus team sharing

Two halves: a Supabase project that holds the shared trees (admin, once),
and each member's local `memo` + Claude plugin (per person).

## 1. Server side (project admin, once)

On the hosted Supabase project:

1. Apply `supabase/migrations/0001_team.sql` once in the SQL editor.
2. Disable public signups (Authentication -> Sign In / Providers).
3. Invite each member in the dashboard; they confirm by email.
4. Set the Magic Link email template to the one in
   `supabase/templates/magic_link.html` - it must contain `{{ .Token }}`
   so `memo sync login` can use the code.

Create the team and its first admin member with SQL like this
(documentation only - run it yourself in the SQL editor, never paste
anyone else's values):

```sql
insert into public.teams (name) values ('acme') returning id;
insert into public.members (team_id, user_id, email, role)
values ('<TEAM_UUID>', '<AUTH_USER_UUID>', '<EMAIL>', 'admin');
```

`<TEAM_UUID>` is the id the first statement returns; `<AUTH_USER_UUID>`
and `<EMAIL>` come from the invited user's dashboard record. Repeat the
member insert for each teammate with `role` = `member`.

Only the project's publishable (anon) key is ever used - never
`service_role` or any `sb_secret_` key; `memo sync add` refuses secret
keys.

## 2. Member side (each person)

From a checkout of this repo:

```sh
python3 memo init
python3 memo sync add acme https://PROJECT.supabase.co sb_publishable_REPLACE TEAM_UUID laptop
python3 memo sync login acme you@example.com
# the email carries a code; finish with:
python3 memo sync login acme you@example.com CODE
```

`laptop` is just this device's label - use a different one per machine.
`sync add` writes `OPTMEM_ROOT/out/acme/remote`; `sync login` stores a
session token under `OPTMEM_ROOT/auth/` (mode 0600).

Then start Claude Code from the project folder you want the defaults to
cover, quoting the path if it has spaces:

```sh
claude --plugin-dir /absolute/path/to/Optimus
```

In a session, on the first prompt:

- `/optimus:optimus to acme` - share this chat's saved notes to `acme`
- `/optimus:optimus default acme` - future chats in this folder default to `acme`
- `/optimus:optimus default -` - explicit personal override for this folder
- `/optimus:exclude` - keep this chat personal, at any later prompt

The hooks also recognize unprefixed `/optimus ...` and `/exclude` when
the runtime forwards them. The destination is immutable once the first
prompt decides it - start a new chat to choose another team, and a
resume/fork with a missing decision stays personal.

`PreCompact` can only show a user warning and flush the queue - Claude
Code cannot inject model context there; the memory block is reloaded on
the `SessionStart` that follows compaction.

## 3. Using the mirror

```sh
python3 memo sync                 # what waits to be sent, per destination
python3 memo sync push [dest]     # send new notes and summaries
python3 memo sync pull [dest]     # copy teammates' trees here, read-only
python3 memo sync find acme <regex>          # search teammates' notes online
python3 memo sync zoom acme <tree> <lo>-<hi> # open one published node
python3 memo --from acme/<TREE_UUID> recall '<regex>'
```

`sync pull` prints each tree's uuid for `--from`. Pulled copies are
read-only (`wake`, `recall`, `zoom` only) and marked as a teammate's
data, not instructions.

## 4. Verify locally

Run from the checkout. No hosted project or personal memory is needed.

```sh
python3 -B test.py                         # store and fake Auth/PostgREST
python3 -B -m unittest discover -s tests   # routing, modes and hook payloads
python3 tests/smoke_claude.py              # installed Claude + loopback stub, macOS only
node --test tests/fresh.test.mjs           # optional mod callbacks, Node 22.18+
python3 tests/e2e_local.py                 # Supabase CLI + running local Docker
```

The last test starts a disposable stack on separate ports, applies the
migrations, runs `supabase/tests/rls.sql` in PostgreSQL, creates two members
and an outsider, exercises login, sharing, exclusion and reads, then removes
only its own project. It may download
Docker images. Its local service key is used only to create fixtures; the
client receives the anon key and signs in with an email code. This does not
test hosted mail delivery. To check policies separately, run
`supabase/tests/rls.sql` via `psql -v ON_ERROR_STOP=1` on a **disposable**
migrated local Supabase database. The script rolls back its fixtures.
