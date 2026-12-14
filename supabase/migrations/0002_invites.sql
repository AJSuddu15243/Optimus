-- Team invites neither create Auth accounts nor send mail. With signups off,
-- invite new users in the Supabase dashboard as well; either step can come first.
create table private.team_invites (
  team_id uuid not null references public.teams on delete cascade,
  email text not null,
  expires_at timestamptz not null default now() + interval '7 days',
  primary key (team_id, email));
revoke all on private.team_invites from public, anon, authenticated;
alter table private.team_invites enable row level security;
create index team_invites_email_expiry on private.team_invites (email, expires_at);

-- Optional Auth hook: bootstrap the first admin before enabling this hook,
-- then enable signups ONLY after the hook is active. Joining still requires
-- a verified Auth email; creating an account does not consume the invitation.
create function public.optimus_before_user_created(event jsonb) returns jsonb
language sql stable security definer set search_path = '' as $$
  select case when exists (
    select 1 from private.team_invites
    where email = lower(event #>> '{user,email}') and expires_at > now()
  ) then '{}'::jsonb
    else '{"error":{"http_code":403,"message":"Valid team invitation required"}}'::jsonb end
$$;
revoke execute on function public.optimus_before_user_created(jsonb) from public, anon, authenticated, service_role;
grant usage on schema public to supabase_auth_admin;
grant execute on function public.optimus_before_user_created(jsonb) to supabase_auth_admin;

create function public.optimus_invite(p_team_id uuid, p_email text) returns void
language plpgsql security definer set search_path = '' as $$
declare
  address text := lower(btrim(p_email));
begin
  if not exists (select 1 from public.members
                 where team_id = p_team_id and user_id = auth.uid() and role = 'admin') then
    raise insufficient_privilege using message = 'Team admin required';
  end if;
  if address is null or octet_length(address) > 254 or address !~ '^[^@[:space:]]+@[^@[:space:]]+$' then
    raise invalid_parameter_value using message = 'Invalid email address';
  end if;
  insert into private.team_invites (team_id, email) values (p_team_id, address)
    on conflict (team_id, email) do update set expires_at = excluded.expires_at;
end $$;

create function public.optimus_join(p_team_id uuid) returns text
language plpgsql security definer set search_path = '' as $$
declare
  caller uuid := auth.uid();
  member_role text;
  address text;
begin
  select role into member_role from public.members where team_id = p_team_id and user_id = caller;
  if found then return member_role; end if;

  -- Consume exactly once, using the verified Auth address rather than a stale JWT.
  delete from private.team_invites i using auth.users u
    where u.id = caller and u.email_confirmed_at is not null and lower(u.email) = i.email
      and i.team_id = p_team_id and i.expires_at > now()
    returning i.email into address;
  if found then
    insert into public.members (team_id, user_id, email) values (p_team_id, caller, address)
      on conflict (team_id, user_id) do nothing;
  end if;

  -- A concurrent join may already have consumed the invite and added this user.
  select role into member_role from public.members where team_id = p_team_id and user_id = caller;
  if not found then
    raise insufficient_privilege using message = 'Valid invitation and verified email required';
  end if;
  return member_role;
end $$;

revoke execute on function public.optimus_invite(uuid, text), public.optimus_join(uuid) from public, anon, service_role;
grant execute on function public.optimus_invite(uuid, text), public.optimus_join(uuid) to authenticated;
