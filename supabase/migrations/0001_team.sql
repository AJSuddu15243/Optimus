-- Optimus team layer. Turn OFF public signups (config.toml [auth] enable_signup = false;
-- on a hosted project: Authentication > Sign In / Providers > Allow new users to sign up).
create schema if not exists private;  -- not exposed over the API, so its functions cannot be called over /rpc

create table public.teams (id uuid primary key default gen_random_uuid(), name text not null unique);
create table public.members (
  team_id uuid not null references public.teams on delete cascade,
  user_id uuid not null references auth.users on delete cascade,
  email   text not null,
  role    text not null default 'member' check (role in ('member','admin')),
  primary key (team_id, user_id));
create table public.trees (            -- one tree = one (member, device, dest); id is minted by `sync add`
  id          uuid primary key,
  team_id     uuid not null references public.teams,
  owner       uuid not null default auth.uid(),                      -- no FK: deleting the user must stay possible
  owner_email text not null default (auth.jwt() ->> 'email'),        -- attribution that outlives membership
  device      text not null check (device ~ '^[A-Za-z0-9._@-]{1,64}$'),
  created_at  timestamptz not null default now());
create table public.nodes (            -- size 1 = LOG.txt record #lo; size s = TREE/<s> record lo/s
  tree_id    uuid   not null references public.trees,
  size       int    not null check (size >= 1 and size & (size - 1) = 0),
  lo         bigint not null check (lo >= 0 and lo % size = 0),
  date       date,
  text       text   not null check (octet_length(text) between 1 and 280
                                    and btrim(text) <> '' and text !~ '[[:cntrl:]]'),
  created_at timestamptz not null default now(),
  primary key (tree_id, size, lo),
  check ((size = 1) = (date is not null)));

create function private.is_member(t uuid) returns boolean language sql stable security definer
  set search_path = '' as $$
  select exists (select 1 from public.members m where m.team_id = t and m.user_id = (select auth.uid())) $$;
revoke all on schema private from public, anon;
grant usage on schema private to authenticated;
revoke execute on function private.is_member(uuid) from public, anon;
grant execute on function private.is_member(uuid) to authenticated;

-- Supabase grants ALL (TRUNCATE included, which RLS does not cover). Revoke it, then grant the minimum.
-- Column-level INSERT: clients cannot set owner, owner_email or created_at.
revoke all on public.teams, public.members, public.trees, public.nodes from anon, authenticated;
grant select on public.teams, public.members, public.trees, public.nodes to authenticated;
grant insert (id, team_id, device)            on public.trees to authenticated;
grant insert (tree_id, size, lo, date, text)  on public.nodes to authenticated;
-- No UPDATE or DELETE grant: published rows are immutable for clients. ON CONFLICT DO NOTHING needs only INSERT.

alter table public.teams   enable row level security;
alter table public.members enable row level security;
alter table public.trees   enable row level security;
alter table public.nodes   enable row level security;
create policy teams_read   on public.teams   for select to authenticated using (private.is_member(id));
create policy members_read on public.members for select to authenticated using (private.is_member(team_id));
create policy trees_read   on public.trees   for select to authenticated using (private.is_member(team_id));
create policy trees_add    on public.trees   for insert to authenticated
  with check (owner = (select auth.uid()) and private.is_member(team_id));
create policy nodes_read   on public.nodes   for select to authenticated
  using (exists (select 1 from public.trees t where t.id = tree_id and private.is_member(t.team_id)));
create policy nodes_add    on public.nodes   for insert to authenticated
  with check (exists (select 1 from public.trees t where t.id = tree_id
                      and t.owner = (select auth.uid()) and private.is_member(t.team_id)));

-- Admin bootstrap (SQL editor, not clients). Invite the user from the dashboard first:
--   insert into public.teams(name) values ('acme') returning id;
--   insert into public.members values ('<team>', '<auth.users.id>', 'a@acme.com', 'admin');
