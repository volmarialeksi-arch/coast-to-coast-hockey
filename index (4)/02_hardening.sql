-- =====================================================================================
-- Coast to Coast Hockey - hardening for an EXISTING Supabase project  (02_hardening.sql)
--
-- Use this when the project already has a server for the game (so 01_install.sql refused to run),
-- or after 01_install.sql to re-assert the locks. It is safe to run more than once.
--
-- IT NEVER: drops or truncates anything, deletes or rewrites a row, replaces a function body,
-- changes a column, or touches the auth schema.
-- IT ONLY: removes privileges that a browser must never have, turns row level security ON, and
-- pins the search_path of the game's functions. All of that can be undone with GRANT / ALTER.
-- Everything runs in one transaction: an error changes nothing.
--
-- BEFORE YOU RUN IT
--   1. Back up (Dashboard > Database > Backups, or `supabase db dump`).
--   2. Run 00_audit_readonly.sql and read the result.
--   3. Fill in v_tables below with the names of the game's tables in schema public
--      (player saves, history, purchases, ledger, accounts ...). Leave it empty to skip that part.
--   4. The result of this script is a table that lists every action it took.
-- =====================================================================================
begin;

create temp table c2c_hardening_log (step integer generated always as identity, action text, object text, detail text) on commit drop;

do $h$
declare
  -- >>> EDIT THIS LIST: tables in schema public that belong to the game <<<
  v_tables    text[] := array[]::text[];
  -- tables a browser must only ever READ (own rows, through a policy) and never write:
  -- everything in v_tables is treated that way, because the game only talks to the server
  -- through functions (rpc). Nothing in the game's code writes to a table directly.
  v_contract  text[] := array['save_slot','load_slots','touch_account','get_client_policy',
                              'list_save_history','restore_save_from_history','my_purchases'];
  r record;
  t text;
  n_pol integer;
begin
  -- ---- 1. the game's functions: callable by signed-in players only, never by anon / PUBLIC
  for r in
    select p.oid::regprocedure as sig, p.proname, p.prosecdef, p.proconfig
    from pg_proc p join pg_namespace n on n.oid = p.pronamespace
    where n.nspname = 'public' and p.proname = any (v_contract)
  loop
    execute format('revoke all on function %s from public, anon', r.sig);
    execute format('grant execute on function %s to authenticated', r.sig);
    insert into c2c_hardening_log (action, object, detail) values ('revoke execute from public/anon, grant to authenticated', r.sig::text, 'game function');
    if r.prosecdef and not exists (select 1 from unnest(coalesce(r.proconfig, array[]::text[])) c where c like 'search_path=%') then
      execute format('alter function %s set search_path = public, extensions, pg_temp', r.sig);
      insert into c2c_hardening_log (action, object, detail) values ('pin search_path', r.sig::text, 'security definer function had no fixed search_path');
    end if;
  end loop;

  -- ---- 2. the game's tables: row level security on, no browser writes
  foreach t in array v_tables loop
    if to_regclass(format('public.%I', t)) is null then
      insert into c2c_hardening_log (action, object, detail) values ('SKIPPED', 'public.' || t, 'table does not exist');
      continue;
    end if;
    execute format('alter table public.%I enable row level security', t);
    execute format('revoke all on table public.%I from anon', t);
    execute format('revoke insert, update, delete, truncate, references, trigger on table public.%I from authenticated', t);
    select count(*) into n_pol from pg_policies p where p.schemaname = 'public' and p.tablename = t;
    insert into c2c_hardening_log (action, object, detail) values ('enable RLS, revoke browser writes', 'public.' || t,
      case when n_pol = 0
           then 'WARNING: this table has NO policies, so browsers can now read nothing from it. Functions that run as SECURITY DEFINER (and you, in the SQL editor) are not affected. If one of your functions is SECURITY INVOKER and reads this table, add a policy such as: create policy own_rows on public.' || t || ' for select to authenticated using (user_id = (select auth.uid()));'
           else 'anon: no access; authenticated: read only, limited by the ' || n_pol || ' existing policy(ies) - review them with 00_audit_readonly.sql' end);
  end loop;

  -- ---- 3. the private schema from 01_install.sql, if present: re-assert that browsers cannot reach it
  if exists (select 1 from pg_namespace where nspname = 'c2c') then
    execute 'revoke all on schema c2c from public, anon, authenticated, service_role';
    for r in select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace where n.nspname = 'c2c' and c.relkind = 'r' loop
      execute format('alter table c2c.%I enable row level security', r.relname);
      execute format('revoke all on table c2c.%I from public, anon, authenticated, service_role', r.relname);
    end loop;
    insert into c2c_hardening_log (action, object, detail) values ('re-assert', 'schema c2c', 'no privileges for public/anon/authenticated/service_role; RLS on for every table');
  end if;
end $h$;

-- The new objects of the future: by default Supabase grants every new table in "public" to the API
-- roles. If this project is ONLY this game, you can switch that off so a forgotten ENABLE RLS can never
-- expose a table. It affects only tables created later. If other apps share this project, leave it.
--   alter default privileges for role postgres in schema public revoke all on tables from anon, authenticated;
--   alter default privileges for role postgres in schema public revoke all on functions from anon;

select * from c2c_hardening_log order by step;
commit;
