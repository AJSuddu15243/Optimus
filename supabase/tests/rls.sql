-- Spec §5 checks 2 and 4, against the real policies. Run: psql "$DB_URL" -q -t -A -v ON_ERROR_STOP=1 -f supabase/tests/rls.sql
-- Everything runs in one transaction and is rolled back. Any failed check raises, so psql exits nonzero.
begin;

create function pg_temp.become(u uuid, e text) returns void language sql as $$
  select set_config('role', 'authenticated', true),
         set_config('request.jwt.claims', json_build_object('sub', u, 'email', e, 'role', 'authenticated')::text, true) $$;
create function pg_temp.try(q text) returns text language plpgsql as $$
  begin execute q; return 'ok'; exception when others then return sqlstate; end $$;
create function pg_temp.rows(q text) returns bigint language plpgsql as $$
  declare n bigint; begin execute 'select count(*) from (' || q || ') s' into n; return n; end $$;
create function pg_temp.want(got anyelement, expected anyelement, what text) returns void language plpgsql as $$
  begin if got is distinct from expected then raise exception 'FAIL %: got %, want %', what, got, expected; end if;
        raise notice 'ok  %', what; end $$;

insert into auth.users (id, email) values
  ('00000000-0000-0000-0000-00000000000a', 'a@acme.test'),
  ('00000000-0000-0000-0000-00000000000b', 'b@acme.test'),
  ('00000000-0000-0000-0000-00000000000c', 'x@outside.test');
insert into public.teams (id, name) values ('00000000-0000-0000-0000-0000000000f1', 'acme-rls-test');
insert into public.members values
  ('00000000-0000-0000-0000-0000000000f1', '00000000-0000-0000-0000-00000000000a', 'a@acme.test', 'admin'),
  ('00000000-0000-0000-0000-0000000000f1', '00000000-0000-0000-0000-00000000000b', 'b@acme.test', 'member');

-- A registers a tree and publishes one leaf.
select pg_temp.become('00000000-0000-0000-0000-00000000000a', 'a@acme.test');
select pg_temp.want(pg_temp.try($$insert into public.trees (id, team_id, device) values
  ('00000000-0000-0000-0000-0000000000a1', '00000000-0000-0000-0000-0000000000f1', 'laptop')$$), 'ok', 'member registers a tree');
select pg_temp.want(pg_temp.try($$insert into public.nodes (tree_id, size, lo, date, text) values
  ('00000000-0000-0000-0000-0000000000a1', 1, 0, '2026-11-13', 'first shared note')$$), 'ok', 'owner inserts a leaf');
select pg_temp.want((select owner_email from public.trees where id = '00000000-0000-0000-0000-0000000000a1'),
  'a@acme.test', 'owner_email comes from the JWT');

-- push_once retries tree registration on every push, with return=minimal.
select pg_temp.want(pg_temp.try($$insert into public.trees (id, team_id, device) values
  ('00000000-0000-0000-0000-0000000000a1', '00000000-0000-0000-0000-0000000000f1', 'changed')
  on conflict (id) do nothing$$), 'ok', 'tree registration is retryable');
select pg_temp.want((select device from public.trees where id = '00000000-0000-0000-0000-0000000000a1'),
  'laptop', 'retry cannot change the device');
select pg_temp.want(pg_temp.try($$insert into public.trees (id, team_id, device, owner) values
  (gen_random_uuid(), '00000000-0000-0000-0000-0000000000f1', 'x', auth.uid())$$), '42501', 'owner not settable');
select pg_temp.want(pg_temp.try($$insert into public.members (team_id, user_id, email) values
  ('00000000-0000-0000-0000-0000000000f1', '00000000-0000-0000-0000-00000000000c', 'x@outside.test')$$),
  '42501', 'even an admin cannot add members through the client');

-- §5.2: published rows are immutable; a resend is ignored, not an error.
select pg_temp.want(pg_temp.try($$update public.nodes set text = 'rewritten'$$), '42501', 'update denied');
select pg_temp.want(pg_temp.try($$delete from public.nodes$$), '42501', 'delete denied');
select pg_temp.want(pg_temp.try($$truncate public.nodes$$), '42501', 'truncate denied');
-- send requests resolution=ignore-duplicates,return=representation and uses
-- the returned offsets to decide which records need to be read back.
with sent as (
  insert into public.nodes (tree_id, size, lo, date, text) values
    ('00000000-0000-0000-0000-0000000000a1', 1, 0, '2026-11-13', 'other text'),
    ('00000000-0000-0000-0000-0000000000a1', 1, 1, '2026-11-13', 'second shared note')
  on conflict (tree_id, size, lo) do nothing returning *
)
select pg_temp.want(array_agg(lo), array[1::bigint], 'batch returns only new offsets') from sent;
select pg_temp.want(pg_temp.try($$insert into public.nodes (tree_id, size, lo, date, text) values
  ('00000000-0000-0000-0000-0000000000a1', 2, 0, null, 'summary')
  on conflict (tree_id, size, lo) do nothing returning *$$), 'ok', 'owner publishes a summary');
select pg_temp.want((select text from public.nodes where tree_id = '00000000-0000-0000-0000-0000000000a1' and lo = 0 and size = 1), 'first shared note', 'duplicate did not overwrite');

-- §5.4: column grants and row checks.
select pg_temp.want(pg_temp.try($$insert into public.trees (id, team_id, device, owner_email) values
  (gen_random_uuid(), '00000000-0000-0000-0000-0000000000f1', 'x', 'forged@acme.test')$$), '42501', 'owner_email not settable');
select pg_temp.want(pg_temp.try($$insert into public.nodes (tree_id, size, lo, date, text, created_at) values
  ('00000000-0000-0000-0000-0000000000a1', 1, 2, '2026-11-13', 'x', now())$$), '42501', 'created_at not settable');
select pg_temp.want(pg_temp.try($$insert into public.nodes (tree_id, size, lo, date, text) values
  ('00000000-0000-0000-0000-0000000000a1', 1, 2, '2026-11-13', E'two\nlines')$$), '23514', 'newline rejected');
select pg_temp.want(pg_temp.try($$insert into public.nodes (tree_id, size, lo, date, text) values
  ('00000000-0000-0000-0000-0000000000a1', 1, 2, '2026-11-13', repeat('x', 281))$$), '23514', '281 bytes rejected');
select pg_temp.want(pg_temp.try($$insert into public.nodes (tree_id, size, lo, date, text) values
  ('00000000-0000-0000-0000-0000000000a1', 4, 2, null, 'unaligned')$$), '23514', 'unaligned lo rejected');
select pg_temp.want(pg_temp.try($$insert into public.nodes (tree_id, size, lo, date, text) values
  ('00000000-0000-0000-0000-0000000000a1', 1, 2, null, 'leaf without a date')$$), '23514', 'leaf without date rejected');
select pg_temp.want(pg_temp.try($$insert into public.nodes (tree_id, size, lo, date, text) values
  ('00000000-0000-0000-0000-0000000000a1', 2, 0, '2026-11-13', 'summary with a date')$$), '23514', 'summary with date rejected');
reset role;

-- B, a teammate: reads A's tree, cannot write into it.
select pg_temp.become('00000000-0000-0000-0000-00000000000b', 'b@acme.test');
select pg_temp.want(pg_temp.rows('select * from public.nodes'), 3::bigint, 'teammate reads both leaves and summary');
select pg_temp.want(pg_temp.try($$insert into public.nodes (tree_id, size, lo, date, text) values
  ('00000000-0000-0000-0000-0000000000a1', 1, 2, '2026-11-13', 'B writes into A')$$), '42501', 'teammate cannot write into another tree');
select pg_temp.want(pg_temp.try($$insert into public.trees (id, team_id, device) values
  ('00000000-0000-0000-0000-0000000000b1', '00000000-0000-0000-0000-0000000000f1', 'desktop')$$), 'ok', 'teammate registers own tree');
reset role;

-- X, an outsider: sees nothing, cannot join a tree to the team.
select pg_temp.become('00000000-0000-0000-0000-00000000000c', 'x@outside.test');
select pg_temp.want(pg_temp.rows('select * from public.nodes'), 0::bigint, 'outsider reads no nodes');
select pg_temp.want(pg_temp.rows('select * from public.trees'), 0::bigint, 'outsider reads no trees');
select pg_temp.want(pg_temp.rows('select * from public.members'), 0::bigint, 'outsider reads no members');
select pg_temp.want(pg_temp.rows('select * from public.teams'), 0::bigint, 'outsider reads no teams');
select pg_temp.want(pg_temp.try($$insert into public.nodes (tree_id, size, lo, date, text) values
  ('00000000-0000-0000-0000-0000000000a1', 1, 2, '2026-11-13', 'intruder')
  on conflict (tree_id, size, lo) do nothing returning *$$), '42501', 'outsider cannot append by tree id');
select pg_temp.want(pg_temp.try($$insert into public.trees (id, team_id, device) values
  (gen_random_uuid(), '00000000-0000-0000-0000-0000000000f1', 'intruder')$$), '42501', 'outsider cannot add a tree to the team');
reset role;

-- anon (no login): no privilege at all.
set local role anon;
select pg_temp.want(pg_temp.try('select * from public.nodes'), '42501', 'anon cannot read');
reset role;

-- private.is_member is not callable by anon.
set local role anon;
select pg_temp.want(pg_temp.try($$select private.is_member('00000000-0000-0000-0000-0000000000f1')$$), '42501', 'anon cannot call is_member');
reset role;

-- A removed member's next insert fails.
delete from public.members where user_id = '00000000-0000-0000-0000-00000000000b';
select pg_temp.become('00000000-0000-0000-0000-00000000000b', 'b@acme.test');
select pg_temp.want(pg_temp.try($$insert into public.nodes (tree_id, size, lo, date, text) values
  ('00000000-0000-0000-0000-0000000000b1', 1, 0, '2026-11-13', 'after removal')$$), '42501', 'removed member cannot insert');
select pg_temp.want(pg_temp.rows('select * from public.nodes'), 0::bigint, 'removed member reads nothing');
reset role;

-- Invitation RPCs and optional before-user-created signup gate.
set local role anon;
select pg_temp.want(pg_temp.try($$select public.optimus_invite('00000000-0000-0000-0000-0000000000f1', 'x@outside.test')$$),
  '42501', 'anon cannot invite');
select pg_temp.want(pg_temp.try($$select public.optimus_join('00000000-0000-0000-0000-0000000000f1')$$),
  '42501', 'anon cannot join');
select pg_temp.want(pg_temp.try($$select public.optimus_before_user_created('{}')$$), '42501', 'anon cannot probe signup gate');
reset role;

select pg_temp.become('00000000-0000-0000-0000-00000000000a', 'a@acme.test');
select pg_temp.want(public.optimus_join('00000000-0000-0000-0000-0000000000f1'), 'admin', 'existing admin retains role');
select pg_temp.want(pg_temp.try($$select public.optimus_invite('00000000-0000-0000-0000-0000000000f2', 'x@outside.test')$$),
  '42501', 'admin authority is team specific');
select pg_temp.want(pg_temp.try($$select public.optimus_invite('00000000-0000-0000-0000-0000000000f1', ' ')$$),
  '22023', 'blank invite rejected');
select public.optimus_invite('00000000-0000-0000-0000-0000000000f1', ' X@Outside.Test ');
select pg_temp.want(pg_temp.try('select * from private.team_invites'), '42501', 'admin cannot list invitations');
select pg_temp.want(pg_temp.try('delete from private.team_invites'), '42501', 'admin cannot directly modify invitations');
select pg_temp.want(pg_temp.try($$select public.optimus_before_user_created('{}')$$), '42501', 'clients cannot probe signup gate');
reset role;

-- Supabase's postgres role cannot SET ROLE to the Auth service. Check the
-- grant here and exercise the real service via tests/e2e_local.py.
select pg_temp.want(has_function_privilege('supabase_auth_admin',
  'public.optimus_before_user_created(jsonb)', 'EXECUTE'), true, 'Auth can invoke signup gate');
select pg_temp.want(public.optimus_before_user_created('{"user":{"email":"X@outside.test"}}'), '{}'::jsonb, 'invited signup allowed');
select pg_temp.want(public.optimus_before_user_created('{"user":{"email":"other@outside.test"}}') #>> '{error,http_code}',
  '403'::text, 'uninvited signup rejected');
select pg_temp.want(public.optimus_before_user_created('{"user":{}}') #>> '{error,http_code}', '403'::text, 'no email rejected');
reset role;

update auth.users set email_confirmed_at = now() where id = '00000000-0000-0000-0000-00000000000b';
select pg_temp.become('00000000-0000-0000-0000-00000000000b', 'x@outside.test');
select pg_temp.want(pg_temp.try($$select public.optimus_join('00000000-0000-0000-0000-0000000000f1')$$),
  '42501', 'matching JWT cannot substitute for a matching verified Auth address');
reset role;
select pg_temp.become('00000000-0000-0000-0000-00000000000c', 'x@outside.test');
select pg_temp.want(pg_temp.try($$select public.optimus_join('00000000-0000-0000-0000-0000000000f1')$$),
  '42501', 'unverified address rejected');
reset role;

update auth.users set email_confirmed_at = now() where id = '00000000-0000-0000-0000-00000000000c';
update private.team_invites set expires_at = now() where team_id = '00000000-0000-0000-0000-0000000000f1';
select pg_temp.want(public.optimus_before_user_created('{"user":{"email":"x@outside.test"}}') #>> '{error,http_code}',
  '403'::text, 'expired invitation cannot authorize signup');
reset role;
select pg_temp.become('00000000-0000-0000-0000-00000000000c', 'x@outside.test');
select pg_temp.want(pg_temp.try($$select public.optimus_join('00000000-0000-0000-0000-0000000000f1')$$),
  '42501', 'expired invitation rejected');
reset role;

select pg_temp.become('00000000-0000-0000-0000-00000000000a', 'a@acme.test');
select public.optimus_invite('00000000-0000-0000-0000-0000000000f1', 'x@outside.test');
reset role;
select pg_temp.become('00000000-0000-0000-0000-00000000000c', 'stale@outside.test');
select pg_temp.want(pg_temp.try($$select public.optimus_join('00000000-0000-0000-0000-0000000000f2')$$),
  '42501', 'invitation is team specific');
select pg_temp.want(public.optimus_join('00000000-0000-0000-0000-0000000000f1'), 'member', 'renewed invite grants membership');
select pg_temp.want(public.optimus_join('00000000-0000-0000-0000-0000000000f1'), 'member', 'join is retryable');
select pg_temp.want((select email from public.members where user_id = auth.uid()), 'x@outside.test', 'member email from Auth');
select pg_temp.want(pg_temp.rows('select * from public.nodes'), 3::bigint, 'joined member can read team data');
select pg_temp.want(pg_temp.try($$select public.optimus_invite('00000000-0000-0000-0000-0000000000f1', 'other@outside.test')$$),
  '42501', 'ordinary member cannot invite');
reset role;

delete from public.members where user_id = '00000000-0000-0000-0000-00000000000c';
select pg_temp.become('00000000-0000-0000-0000-00000000000c', 'x@outside.test');
select pg_temp.want(pg_temp.try($$select public.optimus_join('00000000-0000-0000-0000-0000000000f1')$$),
  '42501', 'consumed invitation cannot be replayed after removal');
reset role;

rollback;
