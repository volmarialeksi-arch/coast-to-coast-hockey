-- =====================================================================================
-- Coast to Coast Hockey - UNDO for 03_google_only.sql  (admin/rollback_google_only.sql)
--
-- WHAT THIS DOES
--   Puts the previous version of the private helper c2c.require_player() back, exactly as 01_install.sql
--   creates it. After this, an account that has no Google login (for example an old e-mail-and-password
--   account) can use the cloud saves again, as before 03_google_only.sql.
--
--   Use it only if you must. The Google-only rule is the server-side half of "Google is the only login".
--   Without it, anybody who can reach your Supabase login service (the public key is public by design)
--   can make an e-mail account while the Email provider is still on, and then use cloud saves with it.
--
-- SAFETY
--   * Changes one function. Never drops, truncates, deletes or rewrites a row. Never touches the auth schema.
--   * Idempotent. One transaction. Preflight stops it (changing nothing) when the game server is not installed.
--   * Run 03_google_only.sql again to bring the rule back.
--
-- HOW TO RUN: Supabase Dashboard > SQL Editor > paste the whole file > Run.
-- =====================================================================================
begin;

do $pre$
begin
  if to_regnamespace('c2c') is null
     or coalesce(obj_description(to_regnamespace('c2c'), 'pg_namespace'), '') not like 'c2c-managed:%'
     or to_regprocedure('c2c.require_player()') is null then
    raise exception 'C2C ROLLBACK STOPPED: the game server is not installed in this project. Nothing was changed.';
  end if;
end $pre$;

-- Who is calling, and are they allowed to use cloud saves at all?
create or replace function c2c.require_player() returns uuid
language plpgsql stable security definer set search_path = '' as $$
declare
  v_uid    uuid := auth.uid();
  v_claims jsonb := coalesce(auth.jwt(), '{}'::jsonb);
  v_sid    uuid;
begin
  if v_uid is null or coalesce(v_claims ->> 'role', '') <> 'authenticated' then
    raise exception 'not signed in' using errcode = '28000';
  end if;
  if coalesce((v_claims ->> 'is_anonymous')::boolean, false) then
    raise exception 'not signed in: guest sessions cannot use cloud saves' using errcode = '28000';
  end if;
  -- the session behind this token must still exist: "sign out everywhere" and revoked sessions
  -- stop working here at once, not only when the short-lived token runs out.
  begin v_sid := nullif(v_claims ->> 'session_id', '')::uuid; exception when others then v_sid := null; end;
  if v_sid is not null and not exists (select 1 from auth.sessions s
                                       where s.id = v_sid and s.user_id = v_uid
                                         and (s.not_after is null or s.not_after > now())) then
    raise exception 'not signed in: session ended' using errcode = '28000';
  end if;
  -- the email address must be verified, and the account must not be disabled
  if not exists (select 1 from auth.users u
                 where u.id = v_uid and u.deleted_at is null
                   and (u.banned_until is null or u.banned_until < now())
                   and u.email_confirmed_at is not null) then
    raise exception 'not signed in: account not verified or disabled' using errcode = '28000';
  end if;
  if exists (select 1 from c2c.accounts a where a.user_id = v_uid and a.status = 'locked') then
    raise exception 'not signed in: account locked' using errcode = '28000';
  end if;
  return v_uid;
end $$;

revoke all on function c2c.require_player() from public, anon, authenticated, service_role;

commit;
