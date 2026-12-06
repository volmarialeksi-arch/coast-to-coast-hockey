-- Coast to Coast Hockey: fingerprint of the game server (read-only; changes nothing).
-- Run it in the Supabase SQL Editor. It prints one line per object (function, table, constraint, index, trigger, policy,
-- schema, starting data) with a short checksum of its definition and permissions.
-- Compare the lines with expected.txt (same folder). Identical = the server part is exactly what was tested.
-- Different lines = something was changed after the install (on purpose or not): look at those objects.
-- Owner-role names are left out on purpose. Nothing here is a secret.
with
fn as (
  select 'function' as kind, n.nspname || '.' || p.proname || '(' || pg_get_function_identity_arguments(p.oid) || ')' as name,
         md5(concat_ws('|', md5(p.prosrc), p.prosecdef::text, coalesce(p.proconfig::text, ''), p.provolatile::text, p.prokind::text,
             pg_get_function_result(p.oid), coalesce(obj_description(p.oid, 'pg_proc'), ''),
             (select coalesce(string_agg(coalesce(r.rolname, 'PUBLIC') || ':' || a.privilege_type, ',' order by coalesce(r.rolname, 'PUBLIC'), a.privilege_type), '')
                from aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a left join pg_roles r on r.oid = a.grantee
               where a.grantee <> p.proowner))) as digest
  from pg_proc p join pg_namespace n on n.oid = p.pronamespace
  where n.nspname = 'c2c'
     or (n.nspname = 'public' and p.proname in ('touch_account','get_client_policy','load_slots','save_slot','list_save_history',
                                                'restore_save_from_history','my_purchases','c2c_admin_record_purchase','c2c_admin_refund_purchase'))
),
tb as (
  select 'table' as kind, n.nspname || '.' || c.relname as name,
         md5(concat_ws('|', c.relkind::text, c.relrowsecurity::text, c.relforcerowsecurity::text,
             (select string_agg(a.attname || ' ' || format_type(a.atttypid, a.atttypmod) || ' ' || a.attnotnull::text || ' ' || a.attidentity::text || ' ' ||
                                coalesce(pg_get_expr(d.adbin, d.adrelid), ''), ', ' order by a.attnum)
                from pg_attribute a left join pg_attrdef d on d.adrelid = a.attrelid and d.adnum = a.attnum
               where a.attrelid = c.oid and a.attnum > 0 and not a.attisdropped),
             (select coalesce(string_agg(coalesce(r.rolname, 'PUBLIC') || ':' || x.privilege_type, ',' order by coalesce(r.rolname, 'PUBLIC'), x.privilege_type), '')
                from aclexplode(coalesce(c.relacl, acldefault('r', c.relowner))) x left join pg_roles r on r.oid = x.grantee
               where x.grantee <> c.relowner))) as digest
  from pg_class c join pg_namespace n on n.oid = c.relnamespace
  where n.nspname = 'c2c' and c.relkind in ('r', 'p')
),
con as (
  select 'constraint' as kind, n.nspname || '.' || c.relname || '.' || k.conname as name, md5(pg_get_constraintdef(k.oid)) as digest
  from pg_constraint k join pg_class c on c.oid = k.conrelid join pg_namespace n on n.oid = c.relnamespace
  where n.nspname = 'c2c'
),
idx as (
  select 'index' as kind, schemaname || '.' || indexname as name, md5(indexdef) as digest from pg_indexes where schemaname = 'c2c'
),
trg as (
  select 'trigger' as kind, n.nspname || '.' || c.relname || '.' || t.tgname as name, md5(pg_get_triggerdef(t.oid)) as digest
  from pg_trigger t join pg_class c on c.oid = t.tgrelid join pg_namespace n on n.oid = c.relnamespace
  where n.nspname = 'c2c' and not t.tgisinternal
),
pol as (
  select 'policy' as kind, schemaname || '.' || tablename || '.' || policyname as name,
         md5(concat_ws('|', cmd, permissive, roles::text, coalesce(qual, ''), coalesce(with_check, ''))) as digest
  from pg_policies where schemaname = 'c2c'
),
sch as (
  select 'schema' as kind, n.nspname as name,
         md5(concat_ws('|', coalesce(obj_description(n.oid, 'pg_namespace'), ''),
             (select coalesce(string_agg(coalesce(r.rolname, 'PUBLIC') || ':' || x.privilege_type, ',' order by coalesce(r.rolname, 'PUBLIC'), x.privilege_type), '')
                from aclexplode(coalesce(n.nspacl, acldefault('n', n.nspowner))) x left join pg_roles r on r.oid = x.grantee
               where x.grantee <> n.nspowner))) as digest
  from pg_namespace n where n.nspname = 'c2c'
),
seed as (
  select 'seed' as kind, 'c2c.client_policy' as name, md5(coalesce((select p.id::text || p.min_formats::text || p.uploads_paused::text || coalesce(p.message, '') from c2c.client_policy p), 'none')) as digest
)
select kind || ' ' || name || ' ' || digest as line from (
  select * from fn union all select * from tb union all select * from con union all select * from idx
  union all select * from trg union all select * from pol union all select * from sch union all select * from seed
) x order by kind collate "C", name collate "C";
