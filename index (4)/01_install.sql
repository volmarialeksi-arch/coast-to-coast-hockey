-- =====================================================================================
-- Coast to Coast Hockey - cloud save server  (01_install.sql)
--
-- WHAT THIS DOES
--   Creates the server side the game needs for accounts + cloud saves + (future) purchases:
--     * a PRIVATE schema "c2c" that holds every table. The Supabase Data API never exposes it,
--       and anon / authenticated have no privileges on it at all.
--     * 7 small functions in "public" (the names the game calls). They are the ONLY way a
--       browser can touch player data, and each one only ever sees the caller's own rows.
--     * 2 service-only functions for recording / refunding real-money purchases later.
--
-- SAFETY
--   * It never drops, truncates or deletes anything, and it never touches the "auth" schema.
--   * It is idempotent: running it twice is fine.
--   * PREFLIGHT: if this project ALREADY has functions with the game's names (an earlier
--     server for this game), the script stops with an error before changing anything, because
--     replacing them could hide existing saves. In that case run 00_audit_readonly.sql and then
--     02_hardening.sql instead. Everything is one transaction: an error undoes everything.
--   * BACK UP FIRST (Dashboard > Database > Backups, or `supabase db dump`).
--
-- HOW TO RUN: Supabase Dashboard > SQL Editor > paste the whole file > Run.
-- =====================================================================================
begin;

-- ------------------------------------------------------------------ preflight checks
do $pre$
declare v_existing text;
begin
  if to_regclass('auth.users') is null or to_regclass('auth.sessions') is null then
    raise exception 'C2C INSTALL STOPPED: this does not look like a Supabase project (auth.users / auth.sessions not found). Nothing was changed.';
  end if;

  select string_agg(p.proname, ', ' order by p.proname) into v_existing
  from pg_proc p join pg_namespace n on n.oid = p.pronamespace
  where n.nspname = 'public'
    and p.proname in ('save_slot','load_slots','touch_account','get_client_policy','list_save_history',
                      'restore_save_from_history','my_purchases')
    and coalesce(obj_description(p.oid, 'pg_proc'), '') not like 'c2c-managed:%';
  if v_existing is not null then
    raise exception 'C2C INSTALL STOPPED: this project already has game functions (%). Nothing was changed. Run 00_audit_readonly.sql, then 02_hardening.sql instead of this file.', v_existing;
  end if;

  if exists (select 1 from pg_namespace ns
             where ns.nspname = 'c2c'
               and coalesce(obj_description(ns.oid, 'pg_namespace'), '') not like 'c2c-managed:%') then
    raise exception 'C2C INSTALL STOPPED: a schema named "c2c" already exists and was not created by this script. Nothing was changed.';
  end if;
end $pre$;

-- ------------------------------------------------------------------ private schema
create schema if not exists c2c;
comment on schema c2c is 'c2c-managed:v1 Coast to Coast Hockey private data. Not exposed to the Data API.';
revoke all on schema c2c from public;
revoke all on schema c2c from anon, authenticated, service_role;

-- ------------------------------------------------------------------ tables
create table if not exists c2c.accounts (
  user_id          uuid primary key references auth.users (id) on delete restrict,
  display_name     text check (display_name is null or char_length(display_name) <= 40),
  status           text not null default 'active' check (status in ('active', 'locked')),
  created_at       timestamptz not null default now(),
  last_seen_at     timestamptz not null default now(),
  guest_linked_at  timestamptz,
  suspicious_count integer not null default 0
);

create table if not exists c2c.save_slots (
  user_id         uuid not null references auth.users (id) on delete restrict,
  slot            text not null check (slot in ('profile', 'career', 'settings', 'extras')),
  revision        integer not null default 1 check (revision >= 1),
  data            text not null,
  sha256          text not null check (sha256 ~ '^[0-9a-f]{64}$'),
  format_version  integer not null default 1 check (format_version >= 1),
  game_version    text check (game_version is null or char_length(game_version) <= 40),
  device_id       text check (device_id is null or char_length(device_id) <= 80),
  summary         jsonb not null default '{}'::jsonb,
  coins           bigint,
  flags           jsonb not null default '{}'::jsonb,
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now(),
  primary key (user_id, slot)
);

create table if not exists c2c.save_history (
  id              bigint generated always as identity primary key,
  user_id         uuid not null references auth.users (id) on delete restrict,
  slot            text not null check (slot in ('profile', 'career', 'settings', 'extras')),
  revision        integer not null,
  data            text not null,
  sha256          text not null,
  format_version  integer not null default 1,
  game_version    text,
  device_id       text,
  summary         jsonb not null default '{}'::jsonb,
  coins           bigint,
  flags           jsonb not null default '{}'::jsonb,
  reason          text not null default 'replaced' check (reason in ('replaced', 'forced', 'transfer', 'restore')),
  daily           boolean not null default false,
  saved_at        timestamptz not null,
  archived_at     timestamptz not null default now()
);
create index if not exists save_history_lookup on c2c.save_history (user_id, slot, saved_at desc, id desc);

create table if not exists c2c.client_policy (
  id              integer primary key default 1 check (id = 1),
  min_formats     jsonb not null default '{}'::jsonb,
  uploads_paused  boolean not null default false,
  message         text,
  updated_at      timestamptz not null default now()
);
insert into c2c.client_policy (id) values (1) on conflict (id) do nothing;

create table if not exists c2c.purchases (
  id               uuid primary key default gen_random_uuid(),
  user_id          uuid not null references auth.users (id) on delete restrict,
  product_id       text not null check (char_length(product_id) between 1 and 80),
  provider         text not null check (char_length(provider) between 1 and 40),
  provider_txn_id  text not null check (char_length(provider_txn_id) between 1 and 200),
  status           text not null default 'completed' check (status in ('pending', 'completed', 'refunded', 'failed')),
  amount_minor     integer,
  currency_code    text,
  created_at       timestamptz not null default now(),
  updated_at       timestamptz not null default now(),
  unique (provider, provider_txn_id)
);
create index if not exists purchases_user on c2c.purchases (user_id, created_at desc);

create table if not exists c2c.coin_ledger (
  id           uuid primary key default gen_random_uuid(),
  user_id      uuid not null references auth.users (id) on delete restrict,
  purchase_id  uuid references c2c.purchases (id) on delete restrict,
  currency     text not null default 'coins',
  amount       bigint not null check (amount <> 0),
  reason       text not null default 'purchase' check (reason in ('purchase', 'refund', 'adjustment')),
  created_at   timestamptz not null default now()
);
create unique index if not exists coin_ledger_once on c2c.coin_ledger (purchase_id, reason) where purchase_id is not null;
create index if not exists coin_ledger_user on c2c.coin_ledger (user_id, created_at);

create table if not exists c2c.audit_log (
  id       bigint generated always as identity primary key,
  at       timestamptz not null default now(),
  user_id  uuid,
  event    text not null,
  detail   jsonb not null default '{}'::jsonb
);
create index if not exists audit_log_user on c2c.audit_log (user_id, at desc);

-- ------------------------------------------------------------------ row level security
-- All access is through the functions below (which run with the owner's rights). RLS is still
-- switched on for every table, with owner-only read policies and no write policies, so that
-- even if someone later grants table privileges by mistake, a player can only ever read their own
-- rows and can never write to any of them.
do $rls$
declare t text;
begin
  foreach t in array array['accounts','save_slots','save_history','client_policy','purchases','coin_ledger','audit_log'] loop
    execute format('alter table c2c.%I enable row level security', t);
    execute format('revoke all on table c2c.%I from public, anon, authenticated, service_role', t);
  end loop;
end $rls$;

drop policy if exists accounts_owner_read     on c2c.accounts;
drop policy if exists save_slots_owner_read   on c2c.save_slots;
drop policy if exists save_history_owner_read on c2c.save_history;
drop policy if exists client_policy_read      on c2c.client_policy;
drop policy if exists purchases_owner_read    on c2c.purchases;
drop policy if exists coin_ledger_owner_read  on c2c.coin_ledger;
create policy accounts_owner_read     on c2c.accounts     for select to authenticated using (user_id = (select auth.uid()));
create policy save_slots_owner_read   on c2c.save_slots   for select to authenticated using (user_id = (select auth.uid()));
create policy save_history_owner_read on c2c.save_history for select to authenticated using (user_id = (select auth.uid()));
create policy client_policy_read      on c2c.client_policy for select to authenticated using (true);
create policy purchases_owner_read    on c2c.purchases    for select to authenticated using (user_id = (select auth.uid()));
create policy coin_ledger_owner_read  on c2c.coin_ledger  for select to authenticated using (user_id = (select auth.uid()));
-- audit_log: no policy at all = nobody but the owner can read it.

-- ------------------------------------------------------------------ the ledger can only grow
create or replace function c2c.ledger_append_only() returns trigger
language plpgsql set search_path = '' as $$
begin
  if coalesce(current_setting('c2c.maintenance', true), '') = 'on' then
    return coalesce(new, old);
  end if;
  raise exception 'the coin ledger is append-only (% is not allowed)', tg_op using errcode = '42501';
end $$;
drop trigger if exists coin_ledger_no_change on c2c.coin_ledger;
create trigger coin_ledger_no_change before update or delete on c2c.coin_ledger
  for each row execute function c2c.ledger_append_only();
drop trigger if exists coin_ledger_no_truncate on c2c.coin_ledger;
create trigger coin_ledger_no_truncate before truncate on c2c.coin_ledger
  for each statement execute function c2c.ledger_append_only();

-- ------------------------------------------------------------------ helpers (private)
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

create or replace function c2c.valid_slot_shape(p_slot text, p jsonb) returns boolean
language sql immutable parallel safe set search_path = '' as $$
  select coalesce(case p_slot
    when 'profile'  then jsonb_typeof(p) = 'object' and jsonb_typeof(p -> 'team') = 'object'
                         and jsonb_typeof(p -> 'roster' -> 'players') = 'array'
    when 'career'   then jsonb_typeof(p) = 'object'
                         and ((p ->> 'c2cDeleted') = 'true' or (jsonb_typeof(p -> 'v') = 'number' and jsonb_typeof(p -> 'player') = 'object'))
    when 'settings' then jsonb_typeof(p) = 'object'
    when 'extras'   then jsonb_typeof(p) = 'object'
    else false end, false) $$;

-- ------------------------------------------------------------------ public functions (what the game calls)
create or replace function public.touch_account(p_display_name text default null, p_guest_linked boolean default false)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  v_uid  uuid := c2c.require_player();
  v_name text := nullif(left(btrim(regexp_replace(coalesce(p_display_name, ''), '[[:cntrl:]]', '', 'g')), 40), '');
begin
  insert into c2c.accounts (user_id, display_name, guest_linked_at)
  values (v_uid, v_name, case when coalesce(p_guest_linked, false) then now() end)
  on conflict (user_id) do update
    set last_seen_at = now(),
        display_name = coalesce(excluded.display_name, c2c.accounts.display_name),
        guest_linked_at = coalesce(c2c.accounts.guest_linked_at, excluded.guest_linked_at);
  return jsonb_build_object('ok', true);
end $$;

create or replace function public.get_client_policy() returns jsonb
language plpgsql security definer set search_path = '' as $$
declare v_uid uuid := c2c.require_player();
begin
  return coalesce((select jsonb_build_object('min_formats', p.min_formats, 'uploads_paused', p.uploads_paused, 'message', p.message)
                   from c2c.client_policy p where p.id = 1), '{}'::jsonb);
end $$;

create or replace function public.load_slots(p_slots text[] default null, p_include_data boolean default false)
returns table (slot text, revision integer, sha256 text, format_version integer, summary jsonb, updated_at timestamptz, data text)
language plpgsql security definer set search_path = '' as $$
#variable_conflict use_column
declare v_uid uuid := c2c.require_player();
begin
  if p_slots is not null and cardinality(p_slots) > 8 then raise exception 'too many slots'; end if;
  return query
    select s.slot, s.revision, s.sha256, s.format_version, s.summary, s.updated_at,
           case when coalesce(p_include_data, false) then s.data end
    from c2c.save_slots s
    where s.user_id = v_uid and (p_slots is null or s.slot = any (p_slots))
    order by s.slot;
end $$;

create or replace function public.save_slot(
  p_slot text, p_base_revision integer, p_data text, p_sha256 text, p_format_version integer,
  p_game_version text default null, p_device_id text default null, p_summary jsonb default '{}'::jsonb,
  p_force boolean default false, p_reason text default null)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  v_uid     uuid := c2c.require_player();
  v_pol     c2c.client_policy%rowtype;
  v_cur     c2c.save_slots%rowtype;
  v_have    boolean;
  v_json    jsonb;
  v_hash    text;
  v_max     integer;
  v_fmt     integer := greatest(1, coalesce(p_format_version, 1));
  v_force   boolean := coalesce(p_force, false);
  v_base    integer := coalesce(p_base_revision, 0);
  v_coins   numeric;
  v_flags   jsonb := '{}'::jsonb;
  v_reason  text;
  v_new_rev integer;
  v_summary jsonb;
  v_daily   boolean;
begin
  -- ---- 1. what was sent must be well formed (the browser is never trusted)
  if p_slot is null or p_slot not in ('profile', 'career', 'settings', 'extras') then
    return jsonb_build_object('ok', false, 'reason', 'bad_slot');
  end if;
  if p_data is null or p_sha256 is null then
    return jsonb_build_object('ok', false, 'reason', 'invalid_data');
  end if;
  v_max := case when p_slot in ('profile', 'career') then 8 * 1024 * 1024 else 512 * 1024 end;
  if octet_length(p_data) > v_max then
    return jsonb_build_object('ok', false, 'reason', 'too_large');
  end if;
  v_hash := encode(sha256(convert_to(p_data, 'UTF8')), 'hex');
  if v_hash <> lower(p_sha256) then
    return jsonb_build_object('ok', false, 'reason', 'hash_mismatch');
  end if;
  begin v_json := p_data::jsonb; exception when others then
    return jsonb_build_object('ok', false, 'reason', 'invalid_data');
  end;
  if not c2c.valid_slot_shape(p_slot, v_json) then
    return jsonb_build_object('ok', false, 'reason', 'invalid_data');
  end if;
  v_summary := case when jsonb_typeof(p_summary) = 'object' and octet_length(p_summary::text) <= 4096 then p_summary else '{}'::jsonb end;

  -- ---- 2. maintenance switches
  select * into v_pol from c2c.client_policy where id = 1;
  if v_pol.uploads_paused then
    return jsonb_build_object('ok', false, 'reason', 'paused', 'message', coalesce(v_pol.message, 'Cloud saving is paused for maintenance. Your progress is kept on this device.'));
  end if;
  if coalesce((v_pol.min_formats ->> p_slot)::integer, 0) > v_fmt then
    return jsonb_build_object('ok', false, 'reason', 'client_outdated', 'message', coalesce(v_pol.message, 'A new version of the game is available. Reload the page to keep saving to the cloud.'));
  end if;

  -- ---- 3. one writer at a time per (player, slot), also for the very first save
  perform pg_advisory_xact_lock(hashtextextended(v_uid::text || ':' || p_slot, 0));
  select * into v_cur from c2c.save_slots where user_id = v_uid and slot = p_slot for update;
  v_have := found;

  -- an older build must never overwrite what a newer build saved
  if v_have and v_cur.format_version > v_fmt then
    return jsonb_build_object('ok', false, 'reason', 'newer_format');
  end if;

  -- the same bytes again (a retry, or a duplicate request): already saved, nothing to do
  if v_have and v_cur.sha256 = v_hash then
    return jsonb_build_object('ok', true, 'revision', v_cur.revision, 'sha256', v_hash, 'updated_at', v_cur.updated_at, 'unchanged', true);
  end if;

  -- more than one write a second to the same slot is not the game
  if v_have and not v_force and v_cur.updated_at > now() - interval '1 second' then
    return jsonb_build_object('ok', false, 'reason', 'too_fast', 'retry_ms', 1500);
  end if;

  -- ---- 4. conflicts: the cloud moved on since this device last synced
  if (v_have and v_base <> v_cur.revision and not v_force) or (not v_have and v_base <> 0 and not v_force) then
    return jsonb_build_object('ok', false, 'reason', 'conflict',
      'current', case when v_have then jsonb_build_object('slot', p_slot, 'revision', v_cur.revision, 'sha256', v_cur.sha256,
                          'format_version', v_cur.format_version, 'summary', v_cur.summary, 'updated_at', v_cur.updated_at) end);
  end if;

  -- ---- 5. values the game itself can never produce
  if p_slot = 'profile' and v_json ? 'coins' then
    if jsonb_typeof(v_json -> 'coins') <> 'number' then
      return jsonb_build_object('ok', false, 'reason', 'invalid_values');
    end if;
    v_coins := (v_json ->> 'coins')::numeric;
    if v_coins < 0 or v_coins > 2147483647 or v_coins <> trunc(v_coins) then
      return jsonb_build_object('ok', false, 'reason', 'invalid_values');
    end if;
    -- a very large jump between two saves is accepted (it may be legitimate) but recorded for review
    if v_have and v_cur.coins is not null and v_coins - v_cur.coins > 1000000 then
      v_flags := v_flags || jsonb_build_object('coins_jump', v_coins - v_cur.coins);
    end if;
  end if;

  -- ---- 6. keep the version that is being replaced
  v_new_rev := case when v_have then v_cur.revision + 1 else 1 end;
  if v_have then
    v_reason := case when v_force and p_reason = 'transfer' then 'transfer' when v_force then 'forced' else 'replaced' end;
    if v_force or not exists (select 1 from c2c.save_history h where h.user_id = v_uid and h.slot = p_slot and h.archived_at > now() - interval '10 minutes') then
      v_daily := not exists (select 1 from c2c.save_history h where h.user_id = v_uid and h.slot = p_slot and h.daily and h.archived_at >= date_trunc('day', now()));
      insert into c2c.save_history (user_id, slot, revision, data, sha256, format_version, game_version, device_id, summary, coins, flags, reason, daily, saved_at)
      values (v_uid, p_slot, v_cur.revision, v_cur.data, v_cur.sha256, v_cur.format_version, v_cur.game_version, v_cur.device_id, v_cur.summary, v_cur.coins, v_cur.flags, v_reason, v_daily, v_cur.updated_at);
      -- keep the newest 30 rolling versions, one per day for 45 days, and every transfer/restore/forced one (newest 60)
      delete from c2c.save_history h
       where h.user_id = v_uid and h.slot = p_slot
         and ( (h.reason in ('replaced') and not h.daily
                and h.id not in (select x.id from c2c.save_history x where x.user_id = v_uid and x.slot = p_slot and x.reason = 'replaced' and not x.daily order by x.archived_at desc, x.id desc limit 30))
            or (h.reason in ('replaced') and h.daily and h.archived_at < now() - interval '45 days')
            or (h.reason in ('transfer', 'restore', 'forced')
                and h.id not in (select x.id from c2c.save_history x where x.user_id = v_uid and x.slot = p_slot and x.reason in ('transfer', 'restore', 'forced') order by x.archived_at desc, x.id desc limit 60)) );
    end if;
  end if;

  -- ---- 7. write the new version
  insert into c2c.save_slots (user_id, slot, revision, data, sha256, format_version, game_version, device_id, summary, coins, flags, updated_at)
  values (v_uid, p_slot, v_new_rev, p_data, v_hash, v_fmt, left(p_game_version, 40), left(p_device_id, 80), v_summary, v_coins::bigint, v_flags, now())
  on conflict (user_id, slot) do update
    set revision = excluded.revision, data = excluded.data, sha256 = excluded.sha256, format_version = excluded.format_version,
        game_version = excluded.game_version, device_id = excluded.device_id, summary = excluded.summary,
        coins = excluded.coins, flags = excluded.flags, updated_at = excluded.updated_at;

  insert into c2c.accounts (user_id) values (v_uid)
  on conflict (user_id) do update set last_seen_at = now() where c2c.accounts.last_seen_at < now() - interval '5 minutes';

  if v_force and p_reason = 'transfer' then
    insert into c2c.audit_log (user_id, event, detail) values (v_uid, 'guest_transfer', jsonb_build_object('slot', p_slot, 'revision', v_new_rev));
  end if;
  if v_flags <> '{}'::jsonb then
    insert into c2c.audit_log (user_id, event, detail) values (v_uid, 'anomaly', v_flags || jsonb_build_object('slot', p_slot, 'revision', v_new_rev));
    update c2c.accounts set suspicious_count = suspicious_count + 1 where user_id = v_uid;
  end if;

  return jsonb_build_object('ok', true, 'revision', v_new_rev, 'sha256', v_hash, 'updated_at', now());
end $$;

create or replace function public.list_save_history(p_slot text, p_limit integer default 20)
returns table (id bigint, revision integer, saved_at timestamptz, summary jsonb, reason text)
language plpgsql security definer set search_path = '' as $$
#variable_conflict use_column
declare v_uid uuid := c2c.require_player();
begin
  return query
    select h.id, h.revision, h.saved_at, h.summary, h.reason
    from c2c.save_history h
    where h.user_id = v_uid and h.slot = p_slot
    order by h.saved_at desc, h.id desc
    limit least(greatest(coalesce(p_limit, 20), 1), 100);
end $$;

create or replace function public.restore_save_from_history(p_id bigint, p_base_revision integer)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  v_uid uuid := c2c.require_player();
  v_h   c2c.save_history%rowtype;
  v_cur c2c.save_slots%rowtype;
  v_new integer;
begin
  select * into v_h from c2c.save_history where id = p_id and user_id = v_uid;
  if not found then return jsonb_build_object('ok', false, 'reason', 'not_found'); end if;

  perform pg_advisory_xact_lock(hashtextextended(v_uid::text || ':' || v_h.slot, 0));
  select * into v_cur from c2c.save_slots where user_id = v_uid and slot = v_h.slot for update;
  if not found or coalesce(p_base_revision, 0) <> v_cur.revision then
    return jsonb_build_object('ok', false, 'reason', 'conflict');
  end if;

  insert into c2c.save_history (user_id, slot, revision, data, sha256, format_version, game_version, device_id, summary, coins, flags, reason, daily, saved_at)
  values (v_uid, v_cur.slot, v_cur.revision, v_cur.data, v_cur.sha256, v_cur.format_version, v_cur.game_version, v_cur.device_id, v_cur.summary, v_cur.coins, v_cur.flags, 'restore', false, v_cur.updated_at);

  v_new := v_cur.revision + 1;
  update c2c.save_slots
     set revision = v_new, data = v_h.data, sha256 = v_h.sha256, format_version = v_h.format_version,
         summary = v_h.summary, coins = v_h.coins, flags = v_h.flags, updated_at = now()
   where user_id = v_uid and slot = v_h.slot;
  insert into c2c.audit_log (user_id, event, detail) values (v_uid, 'restore', jsonb_build_object('slot', v_h.slot, 'from_history', p_id, 'revision', v_new));
  return jsonb_build_object('ok', true, 'revision', v_new);
end $$;

create or replace function public.my_purchases() returns jsonb
language plpgsql security definer set search_path = '' as $$
declare v_uid uuid := c2c.require_player();
begin
  return jsonb_build_object(
    'purchases', coalesce((select jsonb_agg(jsonb_build_object('id', p.id, 'product_id', p.product_id, 'status', p.status, 'created_at', p.created_at) order by p.created_at desc)
                           from (select * from c2c.purchases where user_id = v_uid order by created_at desc limit 500) p), '[]'::jsonb),
    'ledger',    coalesce((select jsonb_agg(jsonb_build_object('id', l.id, 'currency', l.currency, 'amount', l.amount, 'created_at', l.created_at) order by l.created_at)
                           from (select * from c2c.coin_ledger where user_id = v_uid order by created_at desc limit 1000) l), '[]'::jsonb));
end $$;

-- ------------------------------------------------------------------ service-only functions (future purchases)
-- Only the server (a payment webhook using the service-role key) can call these. A player's
-- browser cannot: EXECUTE is not granted to anon or authenticated, and the body refuses any
-- caller whose token says it is not the service role.
create or replace function public.c2c_admin_record_purchase(
  p_user_id uuid, p_provider text, p_provider_txn_id text, p_product_id text, p_coins bigint,
  p_amount_minor integer default null, p_currency_code text default null)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare v_id uuid; v_new boolean := false;
begin
  if coalesce(auth.role(), 'service_role') <> 'service_role' then raise exception 'service role only' using errcode = '42501'; end if;
  if p_coins is null or p_coins <= 0 or p_coins > 100000000 then raise exception 'invalid coin amount'; end if;
  if not exists (select 1 from auth.users u where u.id = p_user_id) then raise exception 'unknown user'; end if;

  insert into c2c.purchases (user_id, product_id, provider, provider_txn_id, status, amount_minor, currency_code)
  values (p_user_id, p_product_id, p_provider, p_provider_txn_id, 'completed', p_amount_minor, p_currency_code)
  on conflict (provider, provider_txn_id) do nothing returning id into v_id;
  if v_id is not null then v_new := true;
  else select id into v_id from c2c.purchases where provider = p_provider and provider_txn_id = p_provider_txn_id; end if;

  insert into c2c.coin_ledger (user_id, purchase_id, currency, amount, reason)
  select p_user_id, v_id, 'coins', p_coins, 'purchase'
  where not exists (select 1 from c2c.purchases pp where pp.id = v_id and pp.user_id <> p_user_id)
  on conflict (purchase_id, reason) where purchase_id is not null do nothing;

  insert into c2c.audit_log (user_id, event, detail) values (p_user_id, 'purchase', jsonb_build_object('purchase_id', v_id, 'new', v_new, 'coins', p_coins));
  return jsonb_build_object('ok', true, 'purchase_id', v_id, 'duplicate', not v_new);
end $$;

create or replace function public.c2c_admin_refund_purchase(p_provider text, p_provider_txn_id text)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare v_p c2c.purchases%rowtype; v_coins bigint;
begin
  if coalesce(auth.role(), 'service_role') <> 'service_role' then raise exception 'service role only' using errcode = '42501'; end if;
  select * into v_p from c2c.purchases where provider = p_provider and provider_txn_id = p_provider_txn_id for update;
  if not found then return jsonb_build_object('ok', false, 'reason', 'not_found'); end if;
  select l.amount into v_coins from c2c.coin_ledger l where l.purchase_id = v_p.id and l.reason = 'purchase';
  update c2c.purchases set status = 'refunded', updated_at = now() where id = v_p.id;
  if v_coins is not null then
    insert into c2c.coin_ledger (user_id, purchase_id, currency, amount, reason)
    values (v_p.user_id, v_p.id, 'coins', -v_coins, 'refund')
    on conflict (purchase_id, reason) where purchase_id is not null do nothing;
  end if;
  insert into c2c.audit_log (user_id, event, detail) values (v_p.user_id, 'refund', jsonb_build_object('purchase_id', v_p.id));
  return jsonb_build_object('ok', true, 'purchase_id', v_p.id);
end $$;

-- ------------------------------------------------------------------ who may call what
do $grants$
declare r record;
begin
  for r in
    select p.oid::regprocedure as sig, p.proname
    from pg_proc p join pg_namespace n on n.oid = p.pronamespace
    where n.nspname = 'public'
      and p.proname in ('touch_account','get_client_policy','load_slots','save_slot','list_save_history',
                        'restore_save_from_history','my_purchases','c2c_admin_record_purchase','c2c_admin_refund_purchase')
  loop
    execute format('revoke all on function %s from public, anon, authenticated, service_role', r.sig);
    if r.proname like 'c2c_admin_%' then
      execute format('grant execute on function %s to service_role', r.sig);
    else
      execute format('grant execute on function %s to authenticated', r.sig);
    end if;
    execute format('comment on function %s is %L', r.sig, 'c2c-managed:v1');
  end loop;
end $grants$;
revoke all on function c2c.require_player() from public, anon, authenticated, service_role;
revoke all on function c2c.valid_slot_shape(text, jsonb) from public, anon, authenticated, service_role;
revoke all on function c2c.ledger_append_only() from public, anon, authenticated, service_role;
-- the public functions run with the owner's rights, so the owner needs to call the private helpers
-- (the owner always can). Nobody else can.

commit;
