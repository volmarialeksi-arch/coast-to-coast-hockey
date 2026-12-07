-- =====================================================================================
-- Coast to Coast Hockey - "Google only" rule for the cloud-save server  (03_google_only.sql)
--
-- WHAT THIS DOES
--   Google is the only way into a game account. The login screen offers nothing else, and this file
--   makes the SERVER enforce the same rule. That matters because your project's public key is public
--   by design: anybody can call your Supabase login service directly, without the game, and (while the
--   Email provider is still switched on in the Dashboard) create an e-mail-and-password account.
--   With this file such an account still cannot load, save, restore or read anything in the cloud.
--
--   It replaces exactly ONE private helper, c2c.require_player(). Every save function calls it first.
--   The new version keeps every old check (signed in, not a guest session, session still alive, e-mail
--   verified, not banned, not locked) and adds one: the account must have a Google login linked to it
--   (a row in auth.identities whose provider is 'google').
--
-- WHO IS AFFECTED
--   * Players who sign in with Google: nothing changes.
--   * Guests: nothing changes (guests never use the server; their progress stays on their device).
--   * An account that was made with e-mail and password: its saved data is NOT touched. It simply cannot
--     use the cloud until the same person signs in with Google once. If the Google address is the same
--     verified address, Supabase links Google to that same account automatically, so the old cloud saves
--     are right there, with the same player id. (Linking is Supabase's behaviour, not something this file does.)
--
-- SAFETY
--   * It changes one function. It never drops, truncates, deletes or rewrites a row, never touches a table,
--     a policy, a privilege on data, or the auth schema.
--   * It is idempotent: running it twice is fine. Everything is one transaction: an error undoes everything.
--   * PREFLIGHT: it stops with a clear message, before changing anything, when this is not a Supabase project
--     or when 01_install.sql has not been run.
--   * UNDO: admin/rollback_google_only.sql puts the previous helper back.
--   * ORDER: run 01_install.sql first, then this file. If you ever run 01_install.sql again, run this file
--     again afterwards (01 puts the older helper back; the fingerprint check in /verify shows which one you have).
--   * BACK UP FIRST if your plan has backups (Dashboard > Database > Backups). Nothing is deleted by this file;
--     the backup is only the habit to keep before any change.
--
-- HOW TO RUN: Supabase Dashboard > SQL Editor > paste the whole file > Run.
-- =====================================================================================
begin;

-- ------------------------------------------------------------------ preflight checks
do $pre$
begin
  if to_regclass('auth.users') is null or to_regclass('auth.sessions') is null or to_regclass('auth.identities') is null then
    raise exception 'C2C GOOGLE-ONLY STOPPED: this does not look like a Supabase project (auth.users / auth.sessions / auth.identities not found). Nothing was changed.';
  end if;
  if to_regnamespace('c2c') is null
     or coalesce(obj_description(to_regnamespace('c2c'), 'pg_namespace'), '') not like 'c2c-managed:%'
     or to_regprocedure('c2c.require_player()') is null then
    raise exception 'C2C GOOGLE-ONLY STOPPED: the game server is not installed in this project (run 01_install.sql first). Nothing was changed.';
  end if;
end $pre$;

-- ------------------------------------------------------------------ the one changed helper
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
  -- the e-mail address must be verified, and the account must not be disabled
  if not exists (select 1 from auth.users u
                 where u.id = v_uid and u.deleted_at is null
                   and (u.banned_until is null or u.banned_until < now())
                   and u.email_confirmed_at is not null) then
    raise exception 'not signed in: account not verified or disabled' using errcode = '28000';
  end if;
  -- Google is the only login method: the account must have a Google login linked to it.
  -- (The hint lets the game tell this case apart from an ended session and explain it to the player.)
  if not exists (select 1 from auth.identities i where i.user_id = v_uid and i.provider = 'google') then
    raise exception 'not signed in: Google login required' using errcode = '28000', hint = 'google_required';
  end if;
  if exists (select 1 from c2c.accounts a where a.user_id = v_uid and a.status = 'locked') then
    raise exception 'not signed in: account locked' using errcode = '28000';
  end if;
  return v_uid;
end $$;

-- same rights as before: nobody but the owner (which is what the save functions run as) may call it
revoke all on function c2c.require_player() from public, anon, authenticated, service_role;

commit;
