-- =====================================================================================
-- Coast to Coast Hockey - READ-ONLY security audit  (00_audit_readonly.sql)
--
-- Run this FIRST, on the project that holds your players' data. It is ONE select statement: it
-- changes nothing. It returns one row per finding, most serious first:
--     severity | area | object | finding | suggested_fix
-- "suggested_fix" is text for you to review. Nothing is ever executed for you.
--
-- HOW: Supabase Dashboard > SQL Editor > paste the whole file > Run. Send me (or keep) the result.
-- It cannot see the Dashboard-only settings (Google provider, Site URL and redirect URLs, whether the
-- Email provider is switched off ...). For those, open the game in a browser and run  C2C.securityCheck()  in the console.
-- =====================================================================================
with
reachable_schemas as (
  -- schemas the browser roles can use at all (a table in a schema nobody can use is not reachable)
  select n.nspname as sch
  from pg_namespace n
  where n.nspname not in ('pg_catalog', 'information_schema', 'auth', 'storage', 'extensions', 'realtime', 'vault',
                          'graphql', 'graphql_public', 'pgsodium', 'pgsodium_masks', 'supabase_functions',
                          'supabase_migrations', 'net', 'cron', '_realtime', '_analytics', 'pgbouncer')
    and n.nspname not like 'pg\_temp%' and n.nspname not like 'pg\_toast%'
    and (has_schema_privilege('anon', n.oid, 'USAGE') or has_schema_privilege('authenticated', n.oid, 'USAGE'))
),
tbl as (
  select n.nspname as sch, c.relname as rel, c.oid, c.relrowsecurity as rls, c.relkind, c.reloptions
  from pg_class c join pg_namespace n on n.oid = c.relnamespace
  join reachable_schemas rs on rs.sch = n.nspname
  where c.relkind in ('r', 'p', 'v', 'm', 'f')
    and not exists (select 1 from pg_depend d where d.objid = c.oid and d.deptype = 'e')
),
tables_only as (select * from tbl where relkind in ('r', 'p')),
sensitive_name as (select '(coin|purchase|ledger|payment|wallet|balance|order|entitle|inventor|credit|gem|transaction|save|progress|account|profile|card|roster|career|player|reward)'::text as rx),
findings(sev, area, obj, finding, fix) as (

  -- 1. row level security off on a table the browser roles can reach
  select 'HIGH', 'RLS', t.sch || '.' || t.rel,
         'Row level security is OFF on a table the API roles can reach. With RLS off, anyone holding your public (anon) key can read it' ||
         case when has_table_privilege('anon', t.oid, 'INSERT') or has_table_privilege('anon', t.oid, 'UPDATE') or has_table_privilege('anon', t.oid, 'DELETE')
              then ' AND WRITE to it.' else '.' end,
         format('alter table %I.%I enable row level security;  -- then add policies, e.g. using (user_id = (select auth.uid()))', t.sch, t.rel)
  from tables_only t
  where not t.rls and (has_table_privilege('anon', t.oid, 'SELECT') or has_table_privilege('authenticated', t.oid, 'SELECT')
                       or has_table_privilege('anon', t.oid, 'INSERT') or has_table_privilege('authenticated', t.oid, 'INSERT'))

  union all
  -- 2. the not-signed-in role can write
  select 'HIGH', 'Privileges', t.sch || '.' || t.rel,
         'The anonymous role (anyone with your public key, signed in or not) holds a write privilege on this table: ' ||
         concat_ws(', ', case when has_table_privilege('anon', t.oid, 'INSERT') then 'INSERT' end, case when has_table_privilege('anon', t.oid, 'UPDATE') then 'UPDATE' end,
                         case when has_table_privilege('anon', t.oid, 'DELETE') then 'DELETE' end, case when has_table_privilege('anon', t.oid, 'TRUNCATE') then 'TRUNCATE' end),
         format('revoke insert, update, delete, truncate on %I.%I from anon;', t.sch, t.rel)
  from tables_only t
  where has_table_privilege('anon', t.oid, 'INSERT') or has_table_privilege('anon', t.oid, 'UPDATE')
     or has_table_privilege('anon', t.oid, 'DELETE') or has_table_privilege('anon', t.oid, 'TRUNCATE')

  union all
  -- 3. signed-in players can write directly (the game never does: it only calls functions)
  select case when t.rel ~* (select rx from sensitive_name) then 'HIGH' else 'MEDIUM' end, 'Privileges', t.sch || '.' || t.rel,
         'Signed-in players hold direct write privileges on this table' ||
         case when t.rel ~* (select rx from sensitive_name) then ' and its name suggests protected game data (coins, purchases, saves ...). A player can then edit it with their own browser, whatever your game code does.' else '.' end,
         format('revoke insert, update, delete, truncate on %I.%I from authenticated;  -- the game only calls functions, so this is safe for the game', t.sch, t.rel)
  from tables_only t
  where has_table_privilege('authenticated', t.oid, 'INSERT') or has_table_privilege('authenticated', t.oid, 'UPDATE')
     or has_table_privilege('authenticated', t.oid, 'DELETE') or has_table_privilege('authenticated', t.oid, 'TRUNCATE')

  union all
  -- 4. policies that let everyone in, or that trust data the player can edit themselves
  select case when p.cmd = 'SELECT' then 'MEDIUM' else 'HIGH' end, 'Policy', p.schemaname || '.' || p.tablename || ' / ' || p.policyname,
         'Policy for ' || p.cmd || ' has no real condition (true / empty): every row is open to ' || array_to_string(p.roles, ', '),
         'Replace the condition with an ownership test, e.g. using (user_id = (select auth.uid()))'
  from pg_policies p
  where p.schemaname in (select sch from reachable_schemas)
    and ((coalesce(p.qual, 'true') in ('true', '(true)') and p.cmd in ('SELECT', 'ALL', 'UPDATE', 'DELETE'))
      or (coalesce(p.with_check, 'true') in ('true', '(true)') and p.cmd in ('INSERT', 'ALL', 'UPDATE') and p.with_check is not null))
  union all
  select 'HIGH', 'Policy', p.schemaname || '.' || p.tablename || ' / ' || p.policyname,
         'Policy decides access from user_metadata, which the signed-in player can change themselves (supabase.auth.updateUser). That is a way to read or write other players'' rows.',
         'Use app_metadata (only the server can change it) or a table only the server writes'
  from pg_policies p
  where p.schemaname in (select sch from reachable_schemas)
    and coalesce(p.qual, '') || coalesce(p.with_check, '') ~* '(user_metadata|raw_user_meta_data)'

  union all
  -- 5. RLS on but no policy at all
  select 'INFO', 'RLS', t.sch || '.' || t.rel, 'RLS is on and there is no policy: browsers can read nothing and write nothing. Correct for tables that only functions touch; wrong if the game reads this table directly.', null
  from tables_only t
  where t.rls and not exists (select 1 from pg_policies p where p.schemaname = t.sch and p.tablename = t.rel)

  union all
  -- 6. functions in schemas the API can reach
  select case when p.prosecdef and has_function_privilege('anon', p.oid, 'EXECUTE') then 'HIGH' else 'MEDIUM' end, 'Function', p.oid::regprocedure::text,
         concat_ws(' ',
           case when p.prosecdef then 'SECURITY DEFINER (runs with the owner''s rights, ignoring RLS).' end,
           case when p.prosecdef and not exists (select 1 from unnest(coalesce(p.proconfig, '{}')) c where c like 'search_path=%') then 'No fixed search_path.' end,
           case when has_function_privilege('anon', p.oid, 'EXECUTE') then 'Callable by anyone with the public key, signed in or not.' end),
         format('alter function %s set search_path = public, extensions, pg_temp;  revoke execute on function %s from public, anon;  -- check the function first; grant execute to authenticated if the game needs it', p.oid::regprocedure, p.oid::regprocedure)
  from pg_proc p join reachable_schemas rs on rs.sch = (select nspname from pg_namespace where oid = p.pronamespace)
  where p.prokind = 'f' and p.prosecdef
    and not exists (select 1 from pg_depend d where d.objid = p.oid and d.deptype = 'e')
    and (has_function_privilege('anon', p.oid, 'EXECUTE')
         or not exists (select 1 from unnest(coalesce(p.proconfig, '{}')) c where c like 'search_path=%'))

  union all
  -- 7. views run with their owner's rights unless told otherwise
  select 'HIGH', 'View', t.sch || '.' || t.rel,
         case when t.relkind = 'm' then 'Materialized views cannot have RLS and are readable through the API.'
              else 'View runs with its owner''s rights and ignores RLS on the tables under it, so it can show every player''s rows.' end,
         case when t.relkind = 'v' then format('alter view %I.%I set (security_invoker = true);  -- PostgreSQL 15+', t.sch, t.rel)
              else format('revoke all on %I.%I from anon, authenticated;', t.sch, t.rel) end
  from tbl t
  where t.relkind in ('v', 'm')
    and (has_table_privilege('anon', t.oid, 'SELECT') or has_table_privilege('authenticated', t.oid, 'SELECT'))
    and not coalesce('security_invoker=true' = any (t.reloptions) or 'security_invoker=on' = any (t.reloptions), false)

  union all
  -- 8. the game's own functions
  select 'INFO', 'Game server', 'public.' || c.name || '()',
         case when not c.found then 'Not present. If you expect cloud saves to work, run 01_install.sql (fresh project) - or this project uses other names.'
              when c.managed then 'Present, installed by 01_install.sql (c2c-managed).'
              else 'Present, but NOT installed by this pack: it is your earlier server. 01_install.sql will refuse to replace it. 02_hardening.sql locks it down without replacing it.' end,
         null
  from (select n.name, exists (select 1 from pg_proc p join pg_namespace s on s.oid = p.pronamespace where s.nspname = 'public' and p.proname = n.name) as found,
               exists (select 1 from pg_proc p join pg_namespace s on s.oid = p.pronamespace where s.nspname = 'public' and p.proname = n.name and coalesce(obj_description(p.oid, 'pg_proc'), '') like 'c2c-managed:%') as managed
        from unnest(array['save_slot','load_slots','touch_account','get_client_policy','list_save_history','restore_save_from_history','my_purchases']) as n(name)) c

  union all
  -- 9. the private schema from 01_install.sql must be closed to browsers
  select 'HIGH', 'Privileges', 'schema c2c', 'Browsers can use the private game schema (USAGE granted to ' ||
         concat_ws(', ', case when has_schema_privilege('anon', 'c2c', 'USAGE') then 'anon' end, case when has_schema_privilege('authenticated', 'c2c', 'USAGE') then 'authenticated' end) || ').',
         'revoke all on schema c2c from anon, authenticated;  -- and make sure "c2c" is NOT listed under Settings > API > Exposed schemas'
  where exists (select 1 from pg_namespace where nspname = 'c2c')
    and (has_schema_privilege('anon', 'c2c', 'USAGE') or has_schema_privilege('authenticated', 'c2c', 'USAGE'))

  union all
  -- 10. new tables are exposed by default
  select 'INFO', 'Defaults', 'default privileges in public',
         'New objects created in schema public are automatically granted to API roles (' || coalesce(string_agg(distinct pg_get_userbyid(d.defaclrole), ', '), '') || '). A forgotten "enable row level security" would expose a new table.',
         'Optional, only if this project is just this game: see the commented lines at the end of 02_hardening.sql'
  from pg_default_acl d join pg_namespace n on n.oid = d.defaclnamespace and n.nspname = 'public'
  where d.defaclobjtype = 'r' and (d.defaclacl::text like '%anon=%' or d.defaclacl::text like '%authenticated=%')
  having count(*) > 0

  union all
  -- 11. what is in the auth system (counts only: no emails, no ids)
  select case when s.flag then 'MEDIUM' else 'INFO' end, 'Accounts', s.label,
         coalesce((xpath('/row/c/text()', query_to_xml(s.q, false, true, '')))[1]::text, '?') || case when s.flag then '  <-- look at this' else '' end,
         s.hint
  from (
    select v.label, v.q, v.hint,
           (v.warn and coalesce((xpath('/row/c/text()', query_to_xml(v.q, false, true, '')))[1]::text::int, 0) > 0) as flag
    from (values
      ('players: total accounts', 'select count(*) as c from auth.users', false, null::text),
      ('players: sign-ups still waiting to verify their email (older than 1 day)',
       'select count(*) as c from auth.users where email_confirmed_at is null and created_at < now() - interval ''1 day''', false, 'Normal in small numbers.'),
      ('players: accounts created with a login method other than email or Google',
       'select count(*) as c from auth.users where coalesce(raw_app_meta_data->>''provider'', ''email'') not in (''email'', ''google'')', true,
       'Do NOT delete these accounts. Just turn the provider off in Authentication > Providers so nobody new can use it.'),
      ('players: accounts WITHOUT a Google login (under the Google-only rule of 03_google_only.sql they cannot use cloud saves)',
       case when to_regclass('auth.identities') is not null
            then 'select count(*) as c from auth.users u where not coalesce(u.is_anonymous, false) and not exists (select 1 from auth.identities i where i.user_id = u.id and i.provider = ''google'')'
            else 'select 0 as c' end, true,
       'Do NOT delete these accounts: their saved data is safe. The same person gets it back by signing in with Google once (the same verified e-mail address is linked to the same account).'),
      ('players: accounts that have an e-mail-and-password login',
       case when to_regclass('auth.identities') is not null then 'select count(*) as c from auth.identities where provider = ''email''' else 'select 0 as c' end, true,
       'Google is the only login for this game. Turn the Email provider off in Authentication > Providers (existing accounts and their data stay), once the players above have signed in with Google.'),
      ('players: anonymous (guest) users in the auth system',
       case when exists (select 1 from information_schema.columns where table_schema = 'auth' and table_name = 'users' and column_name = 'is_anonymous')
            then 'select count(*) as c from auth.users where is_anonymous' else 'select 0 as c' end, true,
       'The game keeps guests on the device and never creates anonymous users. Turn "Allow anonymous sign-ins" off.')
    ) as v(label, q, warn, hint)
    where to_regclass('auth.users') is not null
  ) s

  union all
  select 'INFO', 'Storage', 'storage.buckets (public)',
         coalesce((xpath('/row/c/text()', query_to_xml('select count(*) as c from storage.buckets where public', false, true, '')))[1]::text, '0') || ' public bucket(s). Public buckets are readable by anyone with the link.',
         null
  where to_regclass('storage.buckets') is not null
)
select sev as severity, area, obj as object, finding, fix as suggested_fix
from findings
order by case sev when 'HIGH' then 1 when 'MEDIUM' then 2 when 'LOW' then 3 else 4 end, area, obj;
