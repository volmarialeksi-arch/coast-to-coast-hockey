-- =====================================================================================
-- Coast to Coast Hockey - erase ONE player's data  (admin/erase_account.sql)
-- For a privacy / "delete my data" request. Run it in Supabase Dashboard > SQL Editor.
--
-- HOW TO USE
--   1. Back up first (Dashboard > Database > Backups, or `supabase db dump`).
--   2. Edit the three values marked ">>>" below.
--   3. Run it once with v_execute = false. It only COUNTS what it would remove (nothing changes).
--   4. Check the numbers and the email address. Then set v_execute = true and run it again.
--
-- WHAT IT REMOVES (for the one account whose email address you typed):
--   saves, save history, the game account row, the audit lines for that account, the login itself
--   (sessions, identities, password hash).  Removed rows cannot be brought back except from a backup.
--
-- PURCHASES: if the player has purchase records or coin-ledger lines, the script STOPS, because tax and
-- accounting law in many countries requires you to keep payment records for years. Ask your accountant.
-- Only if you are sure you may delete them, set v_allow_purchases = true.
--
-- It touches exactly one player: every statement is limited to that player's id.
-- =====================================================================================
begin;

create temp table c2c_erase_log (step integer generated always as identity, what text, rows_found integer, rows_removed integer) on commit drop;

do $erase$
declare
  -- >>> 1. the player's email address (exactly as in Authentication > Users)
  v_email           text    := 'player@example.com';
  -- >>> 2. false = only count (dry run).  true = really delete.
  v_execute         boolean := false;
  -- >>> 3. leave false unless you are sure you may delete payment records
  v_allow_purchases boolean := false;

  v_uid uuid;
  n     integer;
  gone  integer;
begin
  select u.id into v_uid from auth.users u where lower(u.email) = lower(v_email);
  if v_uid is null then
    raise exception 'No account has the email address "%". Nothing was changed.', v_email;
  end if;

  -- payment records (purchases) and the coin ledger belong together: keep both unless you explicitly allow it
  select (select count(*) from c2c.purchases where user_id = v_uid) + (select count(*) from c2c.coin_ledger where user_id = v_uid) into n;
  if n > 0 and v_execute and not v_allow_purchases then
    raise exception 'This player has % purchase / coin-ledger record(s). They may have to be kept by law. Nothing was changed. See the note at the top of this file.', n;
  end if;

  -- the coin ledger can normally never be changed; this one transaction is allowed to remove this player's lines
  perform set_config('c2c.maintenance', 'on', true);

  select count(*) into n from c2c.coin_ledger where user_id = v_uid;
  gone := 0; if v_execute and v_allow_purchases then delete from c2c.coin_ledger where user_id = v_uid; get diagnostics gone = row_count; end if;
  insert into c2c_erase_log (what, rows_found, rows_removed) values ('coin ledger lines', n, gone);

  select count(*) into n from c2c.purchases where user_id = v_uid;
  gone := 0; if v_execute and v_allow_purchases then delete from c2c.purchases where user_id = v_uid; get diagnostics gone = row_count; end if;
  insert into c2c_erase_log (what, rows_found, rows_removed) values ('purchases', n, gone);

  select count(*) into n from c2c.save_history where user_id = v_uid;
  gone := 0; if v_execute then delete from c2c.save_history where user_id = v_uid; get diagnostics gone = row_count; end if;
  insert into c2c_erase_log (what, rows_found, rows_removed) values ('save history versions', n, gone);

  select count(*) into n from c2c.save_slots where user_id = v_uid;
  gone := 0; if v_execute then delete from c2c.save_slots where user_id = v_uid; get diagnostics gone = row_count; end if;
  insert into c2c_erase_log (what, rows_found, rows_removed) values ('current saves', n, gone);

  select count(*) into n from c2c.audit_log where user_id = v_uid;
  gone := 0; if v_execute then delete from c2c.audit_log where user_id = v_uid; get diagnostics gone = row_count; end if;
  insert into c2c_erase_log (what, rows_found, rows_removed) values ('audit lines', n, gone);

  if to_regclass('c2c.password_attempts') is not null then
    select count(*) into n from c2c.password_attempts where user_id = v_uid;
    gone := 0; if v_execute then delete from c2c.password_attempts where user_id = v_uid; get diagnostics gone = row_count; end if;
    insert into c2c_erase_log (what, rows_found, rows_removed) values ('password attempt counters', n, gone);
  end if;

  select count(*) into n from c2c.accounts where user_id = v_uid;
  gone := 0; if v_execute then delete from c2c.accounts where user_id = v_uid; get diagnostics gone = row_count; end if;
  insert into c2c_erase_log (what, rows_found, rows_removed) values ('game account row', n, gone);

  select count(*) into n from auth.sessions where user_id = v_uid;
  insert into c2c_erase_log (what, rows_found, rows_removed) values ('login sessions (removed with the login below)', n, 0);

  -- the login itself last: sessions, refresh tokens and identities (email, Google) go with it
  gone := 0; if v_execute then delete from auth.users where id = v_uid; get diagnostics gone = row_count; end if;
  insert into c2c_erase_log (what, rows_found, rows_removed) values ('login (auth.users row)', 1, gone);

  insert into c2c_erase_log (what, rows_found, rows_removed)
  values (case when v_execute then 'DONE: the data above was removed' else 'DRY RUN: nothing was changed. Set v_execute = true to remove it.' end, 0, 0);
end
$erase$;

select step, what, rows_found, rows_removed from c2c_erase_log order by step;
commit;
