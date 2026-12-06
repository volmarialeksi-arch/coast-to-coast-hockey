-- =====================================================================================
-- OPTIONAL - Password attempt limiter  (03_optional_password_attempt_hook.sql)
--
-- Supabase calls a "Password Verification Attempt" hook on every password sign-in. This one
-- counts failed attempts per account and, after 10 failures in 15 minutes, refuses even a
-- CORRECT password for 5 minutes, so a guessing attack cannot succeed during the lock.
--
-- READ BEFORE USING
--   * Per Supabase's Auth Hooks page this hook type is available on the Teams and Enterprise plans only.
--     On Free/Pro use Cloudflare Turnstile / hCaptcha (Attack Protection) plus the built-in rate limits.
--   * It runs on unauthenticated requests, so anyone can trigger failed attempts for someone else's
--     email: an attacker can lock a player out for 5 minutes at a time. Supabase also documents that a
--     "reject" decision signs the user out of all sessions. That is why failed attempts are never
--     rejected here (they fail normally); only a correct password during a lock is refused.
--   * Needs 01_install.sql first (it lives in the private c2c schema).
--
-- Turn it on: Dashboard > Authentication > Hooks > Password Verification Attempt >
--             Postgres function > public.c2c_hook_password_attempt
-- =====================================================================================
begin;

create table if not exists c2c.password_attempts (
  user_id        uuid primary key references auth.users (id) on delete cascade,
  failures       integer not null default 0,
  window_started timestamptz not null default now(),
  locked_until   timestamptz
);
alter table c2c.password_attempts enable row level security;
revoke all on table c2c.password_attempts from public, anon, authenticated, service_role;

create or replace function public.c2c_hook_password_attempt(event jsonb) returns jsonb
language plpgsql security definer set search_path = '' as $$
declare
  v_uid   uuid := nullif(event ->> 'user_id', '')::uuid;
  v_valid boolean := coalesce((event ->> 'valid')::boolean, false);
  v_row   c2c.password_attempts%rowtype;
begin
  if v_uid is null then return jsonb_build_object('decision', 'continue'); end if;
  insert into c2c.password_attempts (user_id) values (v_uid) on conflict (user_id) do nothing;
  select * into v_row from c2c.password_attempts where user_id = v_uid for update;

  if v_row.locked_until is not null and v_row.locked_until > now() then
    if v_valid then
      return jsonb_build_object('decision', 'reject', 'message', 'Too many failed attempts. Try again in a few minutes, or reset your password.');
    end if;
    return jsonb_build_object('decision', 'continue');
  end if;

  if v_valid then
    update c2c.password_attempts set failures = 0, window_started = now(), locked_until = null where user_id = v_uid;
    return jsonb_build_object('decision', 'continue');
  end if;

  if v_row.window_started < now() - interval '15 minutes' then
    v_row.failures := 0; v_row.window_started := now();
  end if;
  v_row.failures := v_row.failures + 1;
  update c2c.password_attempts
     set failures = case when v_row.failures >= 10 then 0 else v_row.failures end,
         window_started = case when v_row.failures >= 10 then now() else v_row.window_started end,
         locked_until = case when v_row.failures >= 10 then now() + interval '5 minutes' else null end
   where user_id = v_uid;
  if v_row.failures >= 10 then
    insert into c2c.audit_log (user_id, event, detail) values (v_uid, 'password_lock', jsonb_build_object('minutes', 5));
  end if;
  return jsonb_build_object('decision', 'continue');
end $$;

revoke all on function public.c2c_hook_password_attempt(jsonb) from public, anon, authenticated, service_role;
grant execute on function public.c2c_hook_password_attempt(jsonb) to supabase_auth_admin;
comment on function public.c2c_hook_password_attempt(jsonb) is 'c2c-managed:v1';

commit;
