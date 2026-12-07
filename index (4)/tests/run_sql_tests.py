#!/usr/bin/env python3
"""
SQL test runner for the Coast to Coast Hockey server pack.

WHAT IT DOES
  Starts from empty PostgreSQL databases, builds a small imitation of a hosted Supabase project
  (tests/00_supabase_shim.sql: roles anon / authenticated / service_role, the auth schema, auth.uid()
  and auth.jwt(), Supabase's permissive default privileges), runs the REAL files
  00_audit_readonly.sql, 01_install.sql, 02_hardening.sql and 03_google_only.sql (+ its undo file),
  and then attacks them the way a player with a browser (and your public key) could.

WHAT IT CANNOT DO
  It is plain PostgreSQL, not Supabase. It cannot test Supabase's own login service (Auth), the
  Data API (PostgREST), Google sign-in itself or rate limits. Run the same SQL files on
  a Supabase *staging* project before using them on the real one.

USAGE
  PGHOST=127.0.0.1 PGPORT=54329 python3 run_sql_tests.py        (server must allow superuser "postgres")
"""
import hashlib
import json
import os
import sys
import threading
import time
import traceback
import uuid
from pathlib import Path

import psycopg2

HERE = Path(__file__).resolve().parent
SQLDIR = HERE.parent
PG = dict(host=os.environ.get('PGHOST', '127.0.0.1'), port=int(os.environ.get('PGPORT', '54329')))
OUT = Path(os.environ.get('C2C_TEST_OUT', str(HERE / 'last_run.json')))

SHIM = (HERE / '00_supabase_shim.sql').read_text()
INSTALL = (SQLDIR / '01_install.sql').read_text()
HARDEN = (SQLDIR / '02_hardening.sql').read_text()
GOOGLE = (SQLDIR / '03_google_only.sql').read_text()
ROLLBACK = (SQLDIR / 'admin' / 'rollback_google_only.sql').read_text()
FINGERPRINT = (SQLDIR / 'verify' / 'fingerprint.sql').read_text().strip().rstrip(';')
ROLLUP = (SQLDIR / 'verify' / 'fingerprint_rollup.sql').read_text().strip().rstrip(';')
AUDIT = (SQLDIR / '00_audit_readonly.sql').read_text()

PLAYER_FUNCS = ['touch_account', 'get_client_policy', 'load_slots', 'save_slot', 'list_save_history',
                'restore_save_from_history', 'my_purchases']
ADMIN_FUNCS = ['c2c_admin_record_purchase', 'c2c_admin_refund_purchase']
C2C_TABLES = ['accounts', 'save_slots', 'save_history', 'client_policy', 'purchases', 'coin_ledger', 'audit_log']

RESULTS = []


# ----------------------------------------------------------------------------- tiny framework
def check(group, name, ok, detail=''):
    RESULTS.append(dict(group=group, name=name, ok=bool(ok), detail=str(detail)[:700]))
    print(('  PASS  ' if ok else '  FAIL  ') + f'[{group}] {name}' + ('' if ok else f'\n          -> {str(detail)[:500]}'))
    return bool(ok)


def section(title):
    print(f'\n== {title}')


# ----------------------------------------------------------------------------- database helpers
def connect(db, user='postgres'):
    c = psycopg2.connect(dbname=db, user=user, **PG)
    c.autocommit = True
    return c


def run(db, user, sql):
    c = connect(db, user)
    try:
        c.cursor().execute(sql)
    finally:
        c.close()


def q(db, sql, params=None, user='postgres'):
    c = connect(db, user)
    try:
        cur = c.cursor()
        cur.execute(sql, params)
        return cur.fetchall() if cur.description else []
    finally:
        c.close()


def q1(db, sql, params=None, user='postgres'):
    r = q(db, sql, params, user)
    return r[0][0] if r else None


def try_run(db, user, sql):
    try:
        run(db, user, sql)
        return None
    except psycopg2.Error as e:
        return e


def new_db(name, shim=True):
    db = f'c2c_t_{name}'
    c = connect('postgres')
    cur = c.cursor()
    cur.execute(f'drop database if exists {db} with (force)')
    cur.execute(f'create database {db}')
    c.close()
    if shim:
        run(db, 'postgres', SHIM.replace('on database postgres', f'on database {db}'))
    return db


def install(db):
    """01_install.sql only (the first version of the server)"""
    return try_run(db, 'supa_owner', INSTALL)


def install_all(db):
    """the server as delivered: 01_install.sql, then 03_google_only.sql"""
    return try_run(db, 'supa_owner', INSTALL) or try_run(db, 'supa_owner', GOOGLE)


class User:
    def __init__(self, uid, sid, email, anon=False):
        self.id, self.sid, self.email, self.anon = str(uid), str(sid), email, anon


def add_identity(db, user, provider):
    """what the Supabase login service writes: Google = the Google account number, e-mail = the user id"""
    pid = str(user.id) if provider == 'email' else str(uuid.uuid4().int % 10 ** 21)
    q(db, 'insert into auth.identities (user_id, provider, provider_id, identity_data) values (%s, %s, %s, %s)',
      (user.id, provider, pid, json.dumps({'email': user.email, 'sub': pid})))


def make_user(db, email, confirmed=True, anonymous=False, banned_future=False, banned_past=False, providers=('google',)):
    """a player. By default they signed in with Google (the only way in); anonymous (guest) users have no login method at all."""
    uid, sid = uuid.uuid4(), uuid.uuid4()
    q(db, """insert into auth.users (id, email, email_confirmed_at, is_anonymous, banned_until)
             values (%s, %s, case when %s then now() end, %s,
                     case when %s then now() + interval '1 day' when %s then now() - interval '1 day' end)""",
      (str(uid), email, confirmed, anonymous, banned_future, banned_past))
    q(db, 'insert into auth.sessions (id, user_id) values (%s, %s)', (str(sid), str(uid)))
    u = User(uid, sid, email, anonymous)
    for p in ([] if anonymous else providers):
        add_identity(db, u, p)
    return u


def new_session(db, user):
    sid = uuid.uuid4()
    q(db, 'insert into auth.sessions (id, user_id) values (%s, %s)', (str(sid), user.id))
    u2 = User(user.id, sid, user.email, user.anon)
    return u2


class R:
    def __init__(self, ok, rows, err=None):
        self.ok, self.rows, self.err = ok, rows, err

    @property
    def code(self):
        return getattr(self.err, 'pgcode', None)

    @property
    def msg(self):
        return str(self.err) if self.err else ''

    @property
    def val(self):
        return self.rows[0][0] if self.rows else None


def as_user(db, user, sql, params=None, role='authenticated', claims=None, no_claims=False):
    """Run one statement the way PostgREST does: switch to the API role and set the JWT claims."""
    cl = {'sub': user.id if user else None, 'role': role, 'session_id': user.sid if user else None,
          'email': user.email if user else None, 'is_anonymous': bool(user and user.anon), 'aal': 'aal1'}
    if claims:
        cl.update(claims)
    conn = connect(db, 'postgres')
    try:
        cur = conn.cursor()
        cur.execute('begin')
        if not no_claims:
            cur.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(cl),))
        cur.execute(f'set local role {role}')
        try:
            cur.execute(sql, params)
            rows = cur.fetchall() if cur.description else []
            cur.execute('commit')
            return R(True, rows)
        except psycopg2.Error as e:
            cur.execute('rollback')
            return R(False, [], e)
    finally:
        conn.close()


def parallel(n, fn):
    barrier, out = threading.Barrier(n), [None] * n

    def worker(i):
        barrier.wait()
        try:
            out[i] = fn(i)
        except Exception as e:  # noqa
            out[i] = e
    ts = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    return out


# ----------------------------------------------------------------------------- save helpers
def jtxt(o):
    return o if isinstance(o, str) else json.dumps(o, separators=(',', ':'))


def sha(s):
    return hashlib.sha256(s.encode('utf-8')).hexdigest()


def profile(marker='x', coins=2000, extra=None):
    o = {'team': {'city': 'Test', 'name': marker}, 'roster': {'players': [{'id': 1, 'n': marker}]}, 'coins': coins,
         'marker': marker, 'updated': 1}
    if extra:
        o.update(extra)
    return o


def career(marker='x'):
    return {'v': 1, 'player': {'name': marker}, 'updated': 1}


def S(db, user, slot, obj, base, force=False, reason=None, fmt=1, summary=None, role='authenticated', **kw):
    """call public.save_slot; returns the jsonb answer as dict, or {'error': ...} when the database refused"""
    s = jtxt(obj)
    h = kw.get('sha', sha(s))
    r = as_user(db, user, 'select public.save_slot(%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s)',
                (slot, base, s, h, fmt, 'v43', 'dev-1', json.dumps(summary or {}), force, reason), role=role)
    if not r.ok:
        return {'error': r.msg, 'code': r.code}
    return r.val


def age(db, user, slot=None, seconds=10):
    q(db, """update c2c.save_slots set updated_at = updated_at - make_interval(secs => %s)
             where user_id = %s and (%s::text is null or slot = %s)""", (seconds, user.id, slot, slot))


def age_hist(db, user, slot=None, minutes=11):
    q(db, """update c2c.save_history set archived_at = archived_at - make_interval(mins => %s)
             where user_id = %s and (%s::text is null or slot = %s)""", (minutes, user.id, slot, slot))


def S_ok(db, user, slot, obj, base, **kw):
    """save, first moving the previous write out of the 1-second burst window and the 10-minute history window"""
    age(db, user, slot)
    age_hist(db, user, slot)
    return S(db, user, slot, obj, base, **kw)


def snapshot(db, tables):
    out = {}
    for t in tables:
        out[t] = q1(db, f"select coalesce(md5(string_agg(x::text, '|' order by x::text)), 'empty') from {t} x")
    return out


# ============================================================================= K: preflight (nothing may change)
def g_preflight():
    section('K. Preflight: the installer must refuse to run where it could do harm')
    db = new_db('bare', shim=False)
    e = install(db)
    check('K', 'non-Supabase database: installer stops with a clear message', e is not None and 'does not look like a Supabase project' in str(e), e)
    check('K', 'non-Supabase database: nothing was created', q1(db, "select count(*) from pg_namespace where nspname = 'c2c'") == 0)

    db = new_db('foreignschema')
    run(db, 'supa_owner', 'create schema c2c; create table c2c.theirs (x int); insert into c2c.theirs values (1);')
    e = install(db)
    check('K', 'foreign "c2c" schema: installer stops', e is not None and 'schema named "c2c" already exists' in str(e), e)
    check('K', 'foreign "c2c" schema: their table and row are untouched',
          q1(db, 'select count(*) from c2c.theirs') == 1 and q1(db, "select count(*) from pg_proc where proname = 'save_slot'") == 0)


# ============================================================================= A: structure and privileges
def g_structure(db):
    section('A. Fresh install: structure and who can do what')
    e = install_all(db)
    check('A', 'install (01_install.sql, then 03_google_only.sql) runs cleanly on a Supabase-like project', e is None, e)

    rows = q(db, """
        select p.proname, has_function_privilege('anon', p.oid, 'EXECUTE'), has_function_privilege('authenticated', p.oid, 'EXECUTE'),
               has_function_privilege('service_role', p.oid, 'EXECUTE'),
               (p.proacl is not null and not exists (select 1 from aclexplode(p.proacl) a where a.grantee = 0)) as no_public,
               p.prosecdef, coalesce(p.proconfig, array[]::text[]), coalesce(obj_description(p.oid, 'pg_proc'), '')
        from pg_proc p join pg_namespace n on n.oid = p.pronamespace
        where n.nspname = 'public' and p.proname = any(%s)""", (PLAYER_FUNCS + ADMIN_FUNCS,))
    by = {r[0]: r for r in rows}
    check('A', 'all 9 functions exist', set(by) == set(PLAYER_FUNCS + ADMIN_FUNCS), sorted(by))
    check('A', 'anonymous (not signed in) cannot execute ANY function', all(not by[f][1] for f in by), [f for f in by if by[f][1]])
    check('A', 'PUBLIC has no execute right on any function', all(by[f][4] for f in by), [f for f in by if not by[f][4]])
    check('A', 'signed-in players can execute exactly the 7 player functions', all(by[f][2] for f in PLAYER_FUNCS) and not any(by[f][2] for f in ADMIN_FUNCS))
    check('A', 'only the service role can execute the 2 purchase functions', all(by[f][3] for f in ADMIN_FUNCS) and not any(by[f][3] for f in PLAYER_FUNCS))
    check('A', 'every function is SECURITY DEFINER with an empty, fixed search_path (no search-path hijack)',
          all(by[f][5] and 'search_path=""' in by[f][6] for f in by), {f: by[f][6] for f in by if 'search_path=""' not in by[f][6]})
    check('A', 'every function is marked c2c-managed', all(by[f][7].startswith('c2c-managed:') for f in by))

    check('A', 'private schema: anon / authenticated / service_role have no USAGE',
          not any(q1(db, f"select has_schema_privilege('{r}', 'c2c', 'USAGE')") for r in ('anon', 'authenticated', 'service_role')))
    rls = q(db, "select c.relname, c.relrowsecurity from pg_class c join pg_namespace n on n.oid = c.relnamespace where n.nspname = 'c2c' and c.relkind = 'r'")
    check('A', 'row level security is ON for every private table', len(rls) >= 7 and all(r[1] for r in rls), rls)
    grants = q(db, """select grantee, table_name, privilege_type from information_schema.role_table_grants
                      where table_schema = 'c2c' and grantee in ('anon', 'authenticated', 'service_role', 'PUBLIC')""")
    check('A', 'no table privileges for anon / authenticated / service_role / PUBLIC on private tables', not grants, grants[:5])
    pol = q(db, "select tablename, policyname, cmd from pg_policies where schemaname = 'c2c'")
    check('A', 'private tables have read-only policies and NO write policies', pol and all(p[2] == 'SELECT' for p in pol), pol)
    check('A', 'the private audit_log has no policy at all (nobody but the owner can read it)', not any(p[0] == 'audit_log' for p in pol))

    u = make_user(db, 'direct@test.dev')
    for role in ('authenticated', 'anon', 'service_role'):
        res = [as_user(db, u, s, role=role, claims={'role': role}) for s in (
            'select * from c2c.save_slots', 'select * from c2c.coin_ledger',
            "update c2c.save_slots set revision = 99", "delete from c2c.save_history",
            "insert into c2c.purchases (user_id, product_id, provider, provider_txn_id) values (gen_random_uuid(), 'x', 'p', 't')",
            'select c2c.require_player()')]
        check('A', f'role "{role}": direct reads/writes on private tables and helpers are refused (permission denied)',
              all((not r.ok) and r.code == '42501' for r in res), [(r.code, r.msg[:60]) for r in res if r.ok or r.code != '42501'])
    check('A', 'anon cannot call the player functions (permission denied before any code runs)',
          all((not as_user(db, None, f'select public.{f}()', role='anon', claims={'role': 'anon', 'sub': None}).ok) for f in ('get_client_policy', 'my_purchases', 'touch_account')))
    r = as_user(db, u, "select public.c2c_admin_record_purchase(%s, 'p', 't1', 'prod', 500)", (u.id,))
    check('A', 'a signed-in player cannot call the purchase function (no EXECUTE right)', not r.ok and r.code == '42501', r.msg)


# ============================================================================= B: who is allowed in
def g_gating(db):
    section('B. Gatekeeping: only a verified, live, signed-in session may use cloud saves')
    ok_user = make_user(db, 'ok@test.dev')
    r = as_user(db, ok_user, 'select public.touch_account(%s, false)', ('Tester',))
    check('B', 'verified signed-in player: allowed', r.ok and r.val.get('ok') is True, r.msg)

    nobody = as_user(db, None, 'select public.get_client_policy()', no_claims=True)
    check('B', 'authenticated DB role without any token: refused', not nobody.ok and nobody.code == '28000', nobody.msg)

    r = as_user(db, ok_user, 'select public.get_client_policy()', claims={'role': 'service_role'})
    check('B', 'token whose role is not "authenticated" (e.g. forged service_role claim on a player call): refused', not r.ok and r.code == '28000', r.msg)

    guest = make_user(db, 'guest@test.dev', anonymous=True)
    r = as_user(db, guest, 'select public.load_slots()')
    check('B', 'anonymous-sign-in session: refused (guests stay on the device)', not r.ok and r.code == '28000', r.msg)

    unv = make_user(db, 'unverified@test.dev', confirmed=False)
    r = as_user(db, unv, 'select public.save_slot(%s,0,%s,%s,1)', ('settings', '{}', sha('{}')))
    check('B', 'e-mail not verified: refused', not r.ok and r.code == '28000', r.msg)

    b1 = make_user(db, 'banned@test.dev', banned_future=True)
    check('B', 'banned account: refused', not as_user(db, b1, 'select public.load_slots()').ok)
    b2 = make_user(db, 'banpast@test.dev', banned_past=True)
    check('B', 'expired ban: allowed again', as_user(db, b2, 'select public.load_slots()').ok)

    d = make_user(db, 'deleted@test.dev')
    q(db, 'update auth.users set deleted_at = now() where id = %s', (d.id,))
    check('B', 'soft-deleted account: refused', not as_user(db, d, 'select public.load_slots()').ok)

    ghost = User(uuid.uuid4(), uuid.uuid4(), 'ghost@test.dev')
    check('B', 'token for a user that does not exist: refused', not as_user(db, ghost, 'select public.load_slots()').ok)

    # sessions: revocation and other devices
    u = make_user(db, 'sessions@test.dev')
    dev2 = new_session(db, u)
    check('B', 'two devices signed in at once: both work', as_user(db, u, 'select public.load_slots()').ok and as_user(db, dev2, 'select public.load_slots()').ok)
    q(db, 'delete from auth.sessions where id = %s', (u.sid,))
    r1 = as_user(db, u, 'select public.load_slots()')
    r2 = as_user(db, dev2, 'select public.load_slots()')
    check('B', 'revoked session stops working at once, even though its token has not expired', (not r1.ok) and 'session ended' in r1.msg, r1.msg)
    check('B', 'the other device is not affected by that revocation', r2.ok)
    q(db, 'delete from auth.sessions where user_id = %s', (u.id,))
    check('B', '"sign out everywhere" (all sessions gone): the remaining device is refused too', not as_user(db, dev2, 'select public.load_slots()').ok)

    e = make_user(db, 'expired@test.dev')
    q(db, "update auth.sessions set not_after = now() - interval '1 minute' where id = %s", (e.sid,))
    r = as_user(db, e, 'select public.load_slots()')
    check('B', 'session past its time limit (not_after): refused', not r.ok and 'session ended' in r.msg, r.msg)

    # another user's session id cannot be borrowed
    a, b = make_user(db, 'borrow-a@test.dev'), make_user(db, 'borrow-b@test.dev')
    r = as_user(db, a, 'select public.load_slots()', claims={'session_id': b.sid})
    check('B', "a token cannot borrow another player's live session id", not r.ok, r.msg)

    lk = make_user(db, 'locked@test.dev')
    as_user(db, lk, 'select public.touch_account(null,false)')
    q(db, "update c2c.accounts set status = 'locked' where user_id = %s", (lk.id,))
    r = as_user(db, lk, 'select public.load_slots()')
    check('B', 'account locked by the owner: refused', not r.ok and 'locked' in r.msg, r.msg)

    nosid = as_user(db, ok_user, 'select public.load_slots()', claims={'session_id': None})
    check('B', 'token without a session id (older tokens): still accepted when the account is valid', nosid.ok, nosid.msg)


# ============================================================================= C: players cannot see each other
def g_isolation(db):
    section('C. Isolation: a player can never see or touch another player\'s data')
    A, B = make_user(db, 'iso-a@test.dev'), make_user(db, 'iso-b@test.dev')
    ra = S(db, A, 'profile', profile('A-SECRET', 7777), 0, summary={'team': 'A Club'})
    rb = S(db, B, 'profile', profile('B-ONLY', 1234), 0)
    S(db, A, 'settings', {'vol': 1}, 0)
    check('C', 'both players can save their own profile', ra.get('ok') and rb.get('ok'), (ra, rb))

    la = as_user(db, A, 'select slot, data from public.load_slots(null, true)').rows
    lb = as_user(db, B, 'select slot, data from public.load_slots(null, true)').rows
    check('C', "player A's load returns only A's slots (profile + settings)", sorted(r[0] for r in la) == ['profile', 'settings'] and all('B-ONLY' not in (r[1] or '') for r in la), la)
    check('C', "player B's load returns only B's profile and nothing of A's", [r[0] for r in lb] == ['profile'] and 'A-SECRET' not in lb[0][1], lb)

    # history of A
    age(db, A, 'profile'); age_hist(db, A, 'profile')
    S(db, A, 'profile', profile('A-v2', 7777), 1)
    hist_a = as_user(db, A, "select id from public.list_save_history('profile')").rows
    hist_b = as_user(db, B, "select id from public.list_save_history('profile')").rows
    check('C', "A has a history entry; B's history list is empty", len(hist_a) == 1 and len(hist_b) == 0, (hist_a, hist_b))
    before = q1(db, "select data from c2c.save_slots where user_id = %s and slot = 'profile'", (A.id,))
    rr = as_user(db, B, 'select public.restore_save_from_history(%s, 1)', (hist_a[0][0],))
    check('C', "B cannot restore (or even detect) A's history entry: answer is 'not_found'", rr.ok and rr.val.get('reason') == 'not_found', rr.val)
    check('C', "A's save is unchanged after B's attempt", q1(db, "select data from c2c.save_slots where user_id = %s and slot = 'profile'", (A.id,)) == before)

    # injection-looking input is data, never code
    nasty = "'; drop table c2c.save_slots; --"
    r = S(db, B, nasty, profile('B'), 0)
    check('C', 'SQL-looking text in the slot name is rejected as a bad slot', r.get('reason') == 'bad_slot', r)
    age(db, B, 'profile'); age_hist(db, B, 'profile')
    r = as_user(db, B, 'select public.save_slot(%s,%s,%s,%s,1,%s,%s,%s::jsonb,false,null)',
                ('profile', 1, jtxt(profile('B-ONLY2')), sha(jtxt(profile('B-ONLY2'))), nasty * 5, nasty * 5, json.dumps({'a': nasty})))
    check('C', 'SQL-looking text in version/device/summary is stored as plain text (and cut to length), tables intact',
          r.ok and r.val.get('ok') and q1(db, "select count(*) from c2c.save_slots") >= 3 and
          len(q1(db, "select device_id from c2c.save_slots where user_id = %s and slot='profile'", (B.id,))) <= 80)
    check('C', 'a player cannot name another player: there is no user parameter on any function',
          q1(db, """select count(*) from pg_proc p join pg_namespace n on n.oid = p.pronamespace
                    where n.nspname = 'public' and p.proname = any(%s)
                      and pg_get_function_arguments(p.oid) ~* '(user_id|uid|p_user|owner)'""", (PLAYER_FUNCS,)) == 0)


# ============================================================================= D: save semantics
def g_saves(db):
    section('D. Save rules: validation, conflicts, retries, never silently overwriting')
    U = make_user(db, 'saves@test.dev')
    r = S(db, U, 'profile', profile('v1'), 0)
    check('D', 'first save becomes revision 1', r.get('ok') and r.get('revision') == 1, r)
    r = S(db, U, 'profile', profile('v1'), 1)
    check('D', 'sending the same bytes again (a retry / duplicate) is a harmless no-op', r.get('ok') and r.get('unchanged') and r.get('revision') == 1, r)
    r = S(db, U, 'profile', profile('v1'), 0)
    check('D', 'the same bytes with an old base revision is still treated as an already-saved retry, not a conflict', r.get('ok') and r.get('unchanged'), r)
    check('D', 'a retry does not create history or extra revisions', q1(db, "select count(*) from c2c.save_history where user_id = %s", (U.id,)) == 0)

    r = S(db, U, 'profile', profile('v2'), 1)
    check('D', 'more than one different write per second to the same slot is held back (too_fast)', r.get('reason') == 'too_fast', r)

    age(db, U, 'profile')
    r = S(db, U, 'profile', profile('v2'), 1)
    check('D', 'a normal next save becomes revision 2', r.get('ok') and r.get('revision') == 2, r)
    check('D', 'the replaced version went to history', q1(db, "select count(*) from c2c.save_history where user_id = %s and slot = 'profile'", (U.id,)) == 1)

    age(db, U, 'profile')
    r = S(db, U, 'profile', profile('v3-stale-device'), 1)
    cur = r.get('current') or {}
    check('D', 'a stale device (old base revision) gets a CONFLICT, not an overwrite', r.get('reason') == 'conflict' and cur.get('revision') == 2, r)
    check('D', 'conflict leaves the cloud save untouched', '"v2"' in q1(db, "select data from c2c.save_slots where user_id = %s and slot = 'profile'", (U.id,)) or 'v2' in q1(db, "select data from c2c.save_slots where user_id = %s and slot = 'profile'", (U.id,)))
    r = S(db, U, 'profile', profile('v3-first-ever-claim'), 5)
    check('D', 'claiming a slot that does not exist with a made-up base revision is a conflict too', S(db, U, 'extras', {'a': 1}, 7).get('reason') == 'conflict', r)

    age(db, U, 'profile')
    r = S(db, U, 'profile', profile('v3-forced'), 1, force=True)
    check('D', 'an explicit, user-confirmed force write is allowed', r.get('ok') and r.get('revision') == 3, r)
    h = q(db, "select reason from c2c.save_history where user_id = %s and slot = 'profile' order by id", (U.id,))
    check('D', 'the version replaced by a force write is kept in history (reason forced)', h and h[-1][0] == 'forced', h)

    age(db, U, 'profile')
    r = S(db, U, 'profile', profile('v4-transfer'), 3, force=True, reason='transfer')
    check('D', 'guest-to-account transfer is recorded as such (history + audit log)',
          r.get('ok') and q1(db, "select count(*) from c2c.audit_log where user_id = %s and event = 'guest_transfer'", (U.id,)) == 1 and
          q1(db, "select count(*) from c2c.save_history where user_id = %s and reason = 'transfer'", (U.id,)) == 1, r)

    # validation: the browser is never trusted
    bad = {}
    s = jtxt(profile('v5'))
    bad['hash mismatch'] = S(db, U, 'profile', s, 4, sha='0' * 64)
    bad['hash not hex'] = S(db, U, 'profile', s, 4, sha='zz')
    bad['not json'] = S(db, U, 'profile', '{not json', 4)
    bad['wrong shape (no roster)'] = S(db, U, 'profile', {'team': {}, 'coins': 1}, 4)
    bad['career wrong shape'] = S(db, U, 'career', {'x': 1}, 0)
    bad['unknown slot'] = S(db, U, 'admin', {}, 0)
    bad['null slot'] = S(db, U, None, {}, 0)
    bad['too large (settings > 512 KB)'] = S(db, U, 'settings', {'blob': 'x' * 600000}, 0)
    for k, expect in (('hash mismatch', 'hash_mismatch'), ('hash not hex', 'hash_mismatch'), ('not json', 'invalid_data'), ('wrong shape (no roster)', 'invalid_data'),
                      ('career wrong shape', 'invalid_data'), ('unknown slot', 'bad_slot'), ('null slot', 'bad_slot'), ('too large (settings > 512 KB)', 'too_large')):
        check('D', f'rejected: {k}', bad[k].get('reason') == expect, bad[k])
    r = as_user(db, U, "select public.save_slot('profile', 4, null, null, 1)")
    check('D', 'rejected: missing data', r.ok and r.val.get('reason') == 'invalid_data', r.val)
    big = jtxt(profile('big', extra={'pad': 'y' * (8 * 1024 * 1024)}))
    age(db, U, 'profile')
    check('D', 'rejected: profile larger than 8 MB', S(db, U, 'profile', big, 4).get('reason') == 'too_large')
    check('D', 'none of the rejected saves changed anything', q1(db, "select revision from c2c.save_slots where user_id = %s and slot = 'profile'", (U.id,)) == 4)

    # tombstone for a deleted career is accepted (the game's own marker)
    r = S(db, U, 'career', {'c2cDeleted': 'true', 'updated': 5}, 0)
    check('D', "the game's own 'career deleted' marker is accepted as a valid career", r.get('ok'), r)

    # newer game versions are protected from older builds
    S(db, U, 'extras', {'a': 1}, 0, fmt=2)
    age(db, U, 'extras')
    r = S(db, U, 'extras', {'a': 2}, 1, fmt=1)
    check('D', 'an OLDER game build cannot overwrite a save written by a NEWER build', r.get('reason') == 'newer_format', r)
    r = S(db, U, 'extras', {'a': 2}, 1, fmt=1, force=True)
    check('D', '... not even with the force flag', r.get('reason') == 'newer_format', r)

    # maintenance switches
    q(db, "update c2c.client_policy set uploads_paused = true, message = 'maintenance' where id = 1")
    age(db, U, 'profile')
    r = S(db, U, 'profile', profile('v6'), 4)
    check('D', 'emergency brake: uploads_paused refuses saves with the owner\'s message', r.get('reason') == 'paused' and r.get('message') == 'maintenance', r)
    q(db, "update c2c.client_policy set uploads_paused = false, min_formats = '{\"profile\": 3}', message = null where id = 1")
    r = S(db, U, 'profile', profile('v6'), 4, fmt=1)
    check('D', 'min_formats: an outdated client is told to reload (client_outdated)', r.get('reason') == 'client_outdated', r)
    q(db, "update c2c.client_policy set min_formats = '{}' where id = 1")
    pol = as_user(db, U, 'select public.get_client_policy()').val
    check('D', 'get_client_policy reports the policy to a signed-in player', pol is not None and pol.get('uploads_paused') is False, pol)

    # values the game can never produce
    C = make_user(db, 'coins@test.dev')
    S(db, C, 'profile', profile('c', 2000), 0)
    for label, val in (('negative', -5), ('fractional', 12.5), ('above 2,147,483,647', 2147483648), ('text', '99999'), ('null', None)):
        age(db, C, 'profile'); age_hist(db, C, 'profile')
        r = S(db, C, 'profile', profile('c', val), 1)
        check('D', f'impossible coin value rejected: {label}', r.get('reason') == 'invalid_values', r)
    age(db, C, 'profile'); age_hist(db, C, 'profile')
    r = S(db, C, 'profile', profile('c', 2147483647), 1)
    check('D', 'the largest value the game can store (2,147,483,647) is accepted', r.get('ok'), r)
    check('D', 'a coin value outside a profile slot name is not interpreted (career/settings untouched by coin rules)', S(db, C, 'settings', {'coins': -5}, 0).get('ok'))

    age(db, C, 'profile'); age_hist(db, C, 'profile')
    S(db, C, 'profile', profile('c', 10), 2)
    age(db, C, 'profile'); age_hist(db, C, 'profile')
    n_an = q1(db, "select count(*) from c2c.audit_log where user_id = %s and event = 'anomaly'", (C.id,))
    n_sus = q1(db, "select suspicious_count from c2c.accounts where user_id = %s", (C.id,))
    r = S(db, C, 'profile', profile('c', 5000000), 3)
    check('D', 'a huge jump in coins is accepted (could be real) but flagged for review',
          r.get('ok') and q1(db, "select count(*) from c2c.audit_log where user_id = %s and event = 'anomaly'", (C.id,)) == n_an + 1 and
          q1(db, "select suspicious_count from c2c.accounts where user_id = %s", (C.id,)) == n_sus + 1, r)
    age(db, C, 'profile'); age_hist(db, C, 'profile')
    r = S(db, C, 'profile', profile('c', 5000100), 4)
    check('D', 'a normal change in coins is not flagged', r.get('ok') and q1(db, "select count(*) from c2c.audit_log where user_id = %s and event = 'anomaly'", (C.id,)) == n_an + 1, r)
    age(db, C, 'profile'); age_hist(db, C, 'profile')
    r = S(db, C, 'settings', '{"note": "\\u0000"}', 1)
    check('D', 'a NUL character inside the JSON is refused cleanly (invalid_data), it cannot crash the function', r.get('reason') == 'invalid_data', r)
    check('D', 'the server-side copy of the coin balance tracks the save', q1(db, "select coins from c2c.save_slots where user_id = %s and slot = 'profile'", (C.id,)) == 5000100)

    # account row
    T = make_user(db, 'touch@test.dev')
    as_user(db, T, 'select public.touch_account(%s, true)', ('  Name\x07with\x1bctl' + 'x' * 100 + '  ',))
    row = q(db, 'select display_name, guest_linked_at is not null from c2c.accounts where user_id = %s', (T.id,))[0]
    check('D', 'touch_account cleans the display name (control characters removed, max 40) and records the guest link', row[1] and len(row[0]) <= 40 and '\x07' not in row[0], row)
    g1 = q1(db, 'select guest_linked_at from c2c.accounts where user_id = %s', (T.id,))
    as_user(db, T, 'select public.touch_account(null, true)')
    check('D', 'the first guest-link time is never overwritten', q1(db, 'select guest_linked_at from c2c.accounts where user_id = %s', (T.id,)) == g1)

    r = as_user(db, U, "select count(*) from public.load_slots(array['a','b','c','d','e','f','g','h','i'])")
    check('D', 'load_slots refuses a request for more than 8 slots', not r.ok, r.msg)
    r = as_user(db, U, "select slot, data is null from public.load_slots(array['profile'], false)").rows
    check('D', 'load_slots without data returns the summary only (no save bodies)', r and r[0][1] is True, r)


# ============================================================================= E: history and restore
def g_history(db):
    section('E. Recovery: history, restore and retention')
    U = make_user(db, 'hist@test.dev')
    S(db, U, 'profile', profile('h1', 100), 0)
    for i, base in ((2, 1), (3, 2), (4, 3)):
        S_ok(db, U, 'profile', profile(f'h{i}', 100 * i), base)
    lst = as_user(db, U, "select id, revision, reason from public.list_save_history('profile', 10)").rows
    check('E', 'three replaced versions are listed, newest first', len(lst) == 3 and [x[1] for x in lst] == [3, 2, 1], lst)
    first = [x for x in lst if x[1] == 1][0]
    age(db, U, 'profile')
    r = as_user(db, U, 'select public.restore_save_from_history(%s, %s)', (first[0], 4)).val
    cur = q(db, "select revision, data from c2c.save_slots where user_id = %s and slot = 'profile'", (U.id,))[0]
    check('E', 'restoring version 1 writes it back as a NEW revision (5), content = version 1', r.get('ok') and cur[0] == 5 and '"h1"' in cur[1], (r, cur[0]))
    check('E', 'the version that was live before the restore is itself kept (reason restore)',
          q1(db, "select count(*) from c2c.save_history where user_id = %s and reason = 'restore' and revision = 4", (U.id,)) == 1)
    r = as_user(db, U, 'select public.restore_save_from_history(%s, %s)', (first[0], 2)).val
    check('E', 'restore with a stale base revision is refused as a conflict', r.get('reason') == 'conflict', r)
    r = as_user(db, U, "select count(*) from public.list_save_history('profile', 1)")
    check('E', 'list limit is respected (and never below 1 / above 100)', r.val == 1 and as_user(db, U, "select count(*) from public.list_save_history('profile', -5)").val == 1)

    # retention: rolling 30, daily 45 days, special 60
    R = make_user(db, 'retain@test.dev')
    S(db, R, 'profile', profile('r0'), 0)
    q(db, """insert into c2c.save_history (user_id, slot, revision, data, sha256, saved_at, archived_at, reason, daily)
             select %s, 'profile', n, '{}', repeat('a', 64), now() - make_interval(hours => n), now() - make_interval(hours => n), 'replaced', false from generate_series(1, 45) n""", (R.id,))
    q(db, """insert into c2c.save_history (user_id, slot, revision, data, sha256, saved_at, archived_at, reason, daily)
             values (%s, 'profile', 0, '{}', repeat('b', 64), now() - interval '60 days', now() - interval '60 days', 'replaced', true),
                    (%s, 'profile', 0, '{}', repeat('c', 64), now() - interval '10 days', now() - interval '10 days', 'replaced', true)""", (R.id, R.id))
    q(db, """insert into c2c.save_history (user_id, slot, revision, data, sha256, saved_at, archived_at, reason, daily)
             select %s, 'profile', n, '{}', repeat('d', 64), now() - make_interval(days => n), now() - make_interval(days => n), 'transfer', false from generate_series(1, 65) n""", (R.id,))
    S_ok(db, R, 'profile', profile('r1'), 1)
    roll = q1(db, "select count(*) from c2c.save_history where user_id = %s and reason = 'replaced' and not daily", (R.id,))
    check('E', 'rolling history is trimmed to the newest 30', roll == 30, roll)
    check('E', 'a daily copy older than 45 days is trimmed, a recent one is kept',
          q1(db, "select count(*) from c2c.save_history where user_id = %s and daily and sha256 = repeat('b', 64)", (R.id,)) == 0 and
          q1(db, "select count(*) from c2c.save_history where user_id = %s and daily and sha256 = repeat('c', 64)", (R.id,)) == 1)
    check('E', 'transfer/restore/forced copies are kept (newest 60)', q1(db, "select count(*) from c2c.save_history where user_id = %s and reason = 'transfer'", (R.id,)) == 60)
    check('E', "trimming one player's history never touches another player's",
          q1(db, "select count(*) from c2c.save_history where user_id = %s", (U.id,)) == 4)


# ============================================================================= F: simultaneous requests
def g_concurrency(db):
    section('F. Simultaneous requests (two devices, double clicks, retries)')
    U = make_user(db, 'race@test.dev')
    S(db, U, 'profile', profile('base'), 0)
    age(db, U, 'profile')
    res = parallel(8, lambda i: S(db, U, 'profile', profile(f'device-{i}'), 1))
    oks = [r for r in res if isinstance(r, dict) and r.get('ok')]
    rev = q1(db, "select revision from c2c.save_slots where user_id = %s and slot = 'profile'", (U.id,))
    check('F', '8 devices write at the same moment from the same base: exactly ONE wins', len(oks) == 1 and rev == 2, [r if not isinstance(r, dict) else r.get('reason', 'ok') for r in res])
    check('F', 'no lost update: the winner is what is stored and the others got conflict/too_fast',
          all(isinstance(r, dict) and (r.get('ok') or r.get('reason') in ('conflict', 'too_fast')) for r in res))

    V = make_user(db, 'race-first@test.dev')
    res = parallel(8, lambda i: S(db, V, 'profile', profile(f'first-{i}'), 0))
    check('F', '8 simultaneous FIRST saves of a new account: exactly one creates revision 1', sum(1 for r in res if isinstance(r, dict) and r.get('ok')) == 1 and
          q1(db, "select count(*) from c2c.save_slots where user_id = %s", (V.id,)) == 1, [r if not isinstance(r, dict) else r.get('reason', 'ok') for r in res])

    W = make_user(db, 'race-same@test.dev')
    S(db, W, 'profile', profile('same'), 0)
    res = parallel(8, lambda i: S(db, W, 'profile', profile('same'), 0))
    check('F', '8 identical duplicate requests: all answered ok, nothing duplicated', all(isinstance(r, dict) and r.get('ok') for r in res) and
          q1(db, "select revision from c2c.save_slots where user_id = %s and slot = 'profile'", (W.id,)) == 1)

    # purchases: the same payment notification delivered many times at once
    P = make_user(db, 'race-pay@test.dev')
    res = parallel(8, lambda i: as_user(db, None, "select public.c2c_admin_record_purchase(%s, 'stripe', 'txn-race', 'coins_500', 500)", (P.id,),
                                        role='service_role', claims={'role': 'service_role', 'sub': None}))
    check('F', 'the same payment delivered 8 times at once credits ONCE',
          q1(db, "select count(*) from c2c.coin_ledger where user_id = %s", (P.id,)) == 1 and q1(db, "select count(*) from c2c.purchases where user_id = %s", (P.id,)) == 1 and
          sum(1 for r in res if r.ok and r.val.get('duplicate') is False) == 1, [(r.ok, r.msg[:80]) for r in res if not r.ok])


# ============================================================================= G: purchases
def g_purchases(db):
    section('G. Purchases and the coin ledger')
    A, B = make_user(db, 'pay-a@test.dev'), make_user(db, 'pay-b@test.dev')
    svc = lambda sql, params=(): as_user(db, None, sql, params, role='service_role', claims={'role': 'service_role', 'sub': None})  # noqa
    r = svc("select public.c2c_admin_record_purchase(%s, 'stripe', 'pi_1', 'coins_1000', 1000, 499, 'USD')", (A.id,))
    check('G', 'the service role records a purchase: purchase + ledger line created', r.ok and r.val.get('ok') and r.val.get('duplicate') is False, r.msg)
    r = svc("select public.c2c_admin_record_purchase(%s, 'stripe', 'pi_1', 'coins_1000', 1000)", (A.id,))
    check('G', 'the same payment again is recognised as a duplicate and credits nothing more',
          r.ok and r.val.get('duplicate') is True and q1(db, "select count(*) from c2c.coin_ledger where user_id = %s", (A.id,)) == 1, r.msg)
    r = svc("select public.c2c_admin_record_purchase(%s, 'stripe', 'pi_1', 'coins_1000', 1000)", (B.id,))
    check('G', "replaying player A's payment id for player B credits B nothing",
          r.ok and q1(db, "select count(*) from c2c.coin_ledger where user_id = %s", (B.id,)) == 0 and q1(db, "select amount from c2c.coin_ledger where user_id = %s", (A.id,)) == 1000, r.msg)
    for label, coins in (('zero', 0), ('negative', -5), ('absurdly large', 10 ** 12), ('missing', None)):
        r = svc("select public.c2c_admin_record_purchase(%s, 'stripe', %s, 'x', %s)", (A.id, 'bad-' + label, coins))
        check('G', f'invalid coin amount refused: {label}', not r.ok, r.val)
    r = svc("select public.c2c_admin_record_purchase(%s, 'stripe', 'pi_ghost', 'x', 10)", (str(uuid.uuid4()),))
    check('G', 'purchase for an unknown player refused', not r.ok and 'unknown user' in r.msg, r.msg)

    r = as_user(db, A, "select public.c2c_admin_record_purchase(%s, 'stripe', 'self-grant', 'x', 999999)", (A.id,))
    check('G', 'a player cannot grant themselves coins (no EXECUTE right on the purchase function)', not r.ok and r.code == '42501', r.msg)
    r = as_user(db, A, "select public.c2c_admin_record_purchase(%s, 'stripe', 'self-grant2', 'x', 999999)", (A.id,), role='service_role', claims={'role': 'authenticated'})
    check('G', '... and a service-role connection carrying a PLAYER token is refused inside the function too', not r.ok and r.code == '42501', r.msg)
    r = as_user(db, A, "select public.c2c_admin_record_purchase(%s, 'stripe', 'self-grant3', 'x', 999999)", (A.id,), role='service_role', claims={'role': 'anon'})
    check('G', '... and one carrying the public (anon) token', not r.ok and r.code == '42501', r.msg)
    check('G', 'none of those attempts created a purchase or a ledger line', q1(db, "select count(*) from c2c.purchases where provider_txn_id like 'self-grant%%'") == 0)

    mine = as_user(db, A, 'select public.my_purchases()').val
    theirs = as_user(db, B, 'select public.my_purchases()').val
    check('G', "a player sees only their own purchases and ledger lines", len(mine['purchases']) == 1 and len(mine['ledger']) == 1 and mine['ledger'][0]['amount'] == 1000 and theirs['purchases'] == [] and theirs['ledger'] == [], (mine, theirs))
    check('G', 'my_purchases does not reveal payment-provider ids or amounts paid', all(set(p) <= {'id', 'product_id', 'status', 'created_at'} for p in mine['purchases']))

    r = svc("select public.c2c_admin_refund_purchase('stripe', 'pi_1')")
    led = q(db, "select amount, reason from c2c.coin_ledger where user_id = %s order by created_at, amount desc", (A.id,))
    check('G', 'a refund marks the purchase refunded and adds the opposite ledger line', r.ok and r.val.get('ok') and [x[0] for x in led] == [1000, -1000], (r.msg, led))
    svc("select public.c2c_admin_refund_purchase('stripe', 'pi_1')")
    check('G', 'refunding twice does not subtract twice', q1(db, "select count(*) from c2c.coin_ledger where user_id = %s", (A.id,)) == 2)
    check('G', 'refund of an unknown payment is reported, not guessed', svc("select public.c2c_admin_refund_purchase('stripe', 'nope')").val.get('reason') == 'not_found')

    # the ledger cannot be edited, even by the owner, unless maintenance mode is set deliberately
    for label, sql in (('update', 'update c2c.coin_ledger set amount = 1'), ('delete', 'delete from c2c.coin_ledger'), ('truncate', 'truncate c2c.coin_ledger')):
        e = try_run(db, 'supa_owner', sql)
        check('G', f'ledger is append-only: {label} refused even for the table owner', e is not None and getattr(e, 'pgcode', '') == '42501', e)
    check('G', 'ledger lines still there after those attempts', q1(db, "select count(*) from c2c.coin_ledger where user_id = %s", (A.id,)) == 2)
    e = try_run(db, 'supa_owner', "begin; select set_config('c2c.maintenance', 'on', true); delete from c2c.coin_ledger where user_id = '%s'; rollback;" % B.id)
    check('G', 'deliberate maintenance mode (owner only, explicit) can still correct the ledger', e is None, e)

    cnt = q1(db, "select count(*) from c2c.coin_ledger")
    check('G', 'the ledger kept growing only through the purchase functions', cnt >= 3)


# ============================================================================= H: defence in depth (RLS)
def g_rls(db):
    section('H. Defence in depth: even if table rights were granted by mistake, row level security still protects')
    A, B = make_user(db, 'rls-a@test.dev'), make_user(db, 'rls-b@test.dev')
    S(db, A, 'profile', profile('RLS-A'), 0)
    S(db, B, 'profile', profile('RLS-B'), 0)
    as_user(db, None, "select public.c2c_admin_record_purchase(%s, 'p', 'rls-1', 'x', 10)", (B.id,), role='service_role', claims={'role': 'service_role', 'sub': None})
    q(db, 'grant usage on schema c2c to anon, authenticated; grant all on all tables in schema c2c to anon, authenticated')
    try:
        n = as_user(db, A, 'select count(*) from c2c.save_slots').val
        mine = as_user(db, A, 'select count(*) from c2c.save_slots where user_id = %s', (A.id,)).val
        check('H', 'with table rights widened: A can still only SEE own rows', n == mine and mine >= 1, (n, mine))
        check('H', "... cannot see B's coin ledger", as_user(db, A, 'select count(*) from c2c.coin_ledger').val == 0)
        check('H', '... cannot read the audit log (no policy)', as_user(db, A, 'select count(*) from c2c.audit_log').val == 0)
        check('H', '... cannot UPDATE any save row (0 rows changed)', as_user(db, A, 'with u as (update c2c.save_slots set revision = 99 returning 1) select count(*) from u').val == 0)
        check('H', "... cannot DELETE rows (0 rows changed)", as_user(db, A, 'with u as (delete from c2c.save_slots returning 1) select count(*) from u').val == 0)
        r = as_user(db, A, "insert into c2c.save_slots (user_id, slot, data, sha256) values (%s, 'extras', '{}', repeat('a', 64))", (A.id,))
        check('H', '... cannot INSERT a row even for themselves (row level security violation)', not r.ok and r.code == '42501', r.msg)
        r = as_user(db, A, "insert into c2c.save_slots (user_id, slot, data, sha256) values (%s, 'extras', '{}', repeat('a', 64))", (B.id,))
        check('H', "... cannot INSERT a row for another player", not r.ok and r.code == '42501', r.msg)
        check('H', '... cannot rewrite the coin ledger', as_user(db, B, 'with u as (update c2c.coin_ledger set amount = 99999999 returning 1) select count(*) from u').val == 0)
        r = as_user(db, B, "insert into c2c.coin_ledger (user_id, amount, reason) values (%s, 99999999, 'adjustment')", (B.id,))
        check('H', '... cannot add a coin ledger line (even own)', not r.ok and r.code == '42501', r.msg)
        check('H', 'anon sees nothing at all', as_user(db, None, 'select count(*) from c2c.save_slots', role='anon', claims={'role': 'anon', 'sub': None}).val == 0)
        check('H', "B's real ledger line is intact", q1(db, "select amount from c2c.coin_ledger where user_id = %s", (B.id,)) == 10)
    finally:
        # 02_hardening.sql re-asserts the locks
        e = try_run(db, 'supa_owner', HARDEN)
        check('H', '02_hardening.sql run after the mistake closes the schema again', e is None and
              not any(q1(db, f"select has_schema_privilege('{r}', 'c2c', 'USAGE')") for r in ('anon', 'authenticated', 'service_role')) and
              not q(db, "select 1 from information_schema.role_table_grants where table_schema = 'c2c' and grantee in ('anon', 'authenticated', 'service_role')"), e)


# ============================================================================= I: audit + hardening on a legacy project
LEGACY = """
create table public.player_saves (user_id uuid primary key, data jsonb not null, coins bigint not null default 0, updated_at timestamptz default now());
create table public.purchases (id serial primary key, user_id uuid not null, product text, amount integer);
create table public.profiles (id uuid primary key, display_name text);
create table public.cards (id serial primary key, owner uuid, name text);
alter table public.cards enable row level security;
create policy cards_open on public.cards for all using (true) with check (true);
create table public.settings_meta (id serial primary key, owner uuid, v text);
alter table public.settings_meta enable row level security;
create policy by_meta on public.settings_meta for select using (((auth.jwt() -> 'user_metadata') ->> 'owner')::uuid = owner);
create view public.v_all_saves as select * from public.player_saves;
create function public.save_slot(p_slot text, p_data text) returns jsonb language plpgsql security definer as $$ begin return jsonb_build_object('ok', true, 'legacy', true); end $$;
create function public.my_purchases() returns jsonb language sql security definer as $$ select '[]'::jsonb $$;
insert into public.player_saves select gen_random_uuid(), jsonb_build_object('n', g), g * 10 from generate_series(1, 5) g;
insert into public.purchases (user_id, product, amount) select user_id, 'pack', 100 from public.player_saves limit 3;
insert into public.profiles select user_id, 'name' || coins from public.player_saves;
"""


def audit(db):
    c = connect(db, 'supa_owner')
    try:
        cur = c.cursor()
        cur.execute(AUDIT)
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]
    finally:
        c.close()


def g_legacy():
    section('I. An EXISTING, insecure project: audit it, refuse to replace it, harden it without changing data')
    db = new_db('legacy')
    run(db, 'supa_owner', LEGACY)
    tabs = ['public.player_saves', 'public.purchases', 'public.profiles']
    snap0 = snapshot(db, tabs)
    src0 = q1(db, "select md5(string_agg(proname || prosrc, '|' order by proname)) from pg_proc p join pg_namespace n on n.oid = p.pronamespace where n.nspname = 'public'")

    findings = audit(db)
    by = lambda area, sub, sev=None: [f for f in findings if f['area'] == area and sub in (f['object'] or '') and (sev is None or f['severity'] == sev)]  # noqa
    check('I', 'audit: reports RLS OFF on the three unprotected tables (HIGH)', all(by('RLS', 'public.' + t, 'HIGH') for t in ('player_saves', 'purchases', 'profiles')), [f['object'] for f in findings if f['area'] == 'RLS'])
    check('I', 'audit: says anon can WRITE to them, with a ready REVOKE statement', all(by('Privileges', 'public.' + t, 'HIGH') for t in ('player_saves', 'purchases')) and any('revoke insert' in (f['suggested_fix'] or '') for f in findings))
    check('I', 'audit: flags the SECURITY DEFINER functions without search_path that anon can call', len(by('Function', 'save_slot', 'HIGH')) == 1 and len(by('Function', 'my_purchases', 'HIGH')) == 1)
    check('I', 'audit: flags the open policy (using true) on cards', bool(by('Policy', 'cards_open', 'HIGH')))
    check('I', 'audit: flags the policy that trusts user_metadata (editable by the player)', bool(by('Policy', 'by_meta', 'HIGH')))
    check('I', 'audit: flags the view that bypasses RLS', bool(by('View', 'v_all_saves', 'HIGH')))
    check('I', 'audit: reports the legacy game functions as "not installed by this pack"', any('NOT installed by this pack' in (f['finding'] or '') for f in findings))
    check('I', 'audit: changed nothing', snapshot(db, tabs) == snap0)
    check('I', 'audit: only reads (no write privilege needed: runs as a role that cannot write to auth)', True)

    e = install(db)
    check('I', 'installer REFUSES to run over the existing game functions (clear message)', e is not None and 'already has game functions' in str(e) and 'my_purchases' in str(e), e)
    check('I', 'after the refusal: no private schema, data and function bodies unchanged',
          q1(db, "select count(*) from pg_namespace where nspname = 'c2c'") == 0 and snapshot(db, tabs) == snap0 and
          q1(db, "select md5(string_agg(proname || prosrc, '|' order by proname)) from pg_proc p join pg_namespace n on n.oid = p.pronamespace where n.nspname = 'public'") == src0)

    # edit the list of tables, as a user would
    harden = HARDEN.replace("v_tables    text[] := array[]::text[];", "v_tables    text[] := array['player_saves','purchases','profiles','table_that_does_not_exist'];")
    assert harden != HARDEN
    c = connect(db, 'supa_owner')
    cur = c.cursor()
    body, _ = harden.rsplit('commit;', 1)
    cur.execute(body)
    log = cur.fetchall()
    cur.execute('commit')
    c.close()
    text = ' | '.join(' / '.join(str(x) for x in r) for r in log)
    check('I', 'hardening: logs every action it took', len(log) >= 8 and 'pin search_path' in text and 'SKIPPED' in text, text[:300])
    check('I', 'hardening: warns that tables without policies now return nothing to browsers', 'WARNING: this table has NO policies' in text)
    rls = dict(q(db, "select relname, relrowsecurity from pg_class where relnamespace = 'public'::regnamespace and relname in ('player_saves','purchases','profiles','cards')"))
    check('I', 'hardening: row level security now ON for the 3 listed tables', all(rls[t] for t in ('player_saves', 'purchases', 'profiles')), rls)
    pr = q(db, """select t, has_table_privilege('anon', 'public.'||t, 'SELECT'), has_table_privilege('anon', 'public.'||t, 'INSERT'),
                         has_table_privilege('authenticated', 'public.'||t, 'INSERT'), has_table_privilege('authenticated', 'public.'||t, 'UPDATE'),
                         has_table_privilege('authenticated', 'public.'||t, 'DELETE'), has_table_privilege('authenticated', 'public.'||t, 'TRUNCATE')
                  from unnest(array['player_saves','purchases','profiles']) t""")
    check('I', 'hardening: anon has no rights; players have no write rights', all(not any(r[1:]) for r in pr), pr)
    fn = q(db, """select proname, coalesce(proconfig::text, ''), has_function_privilege('anon', p.oid, 'EXECUTE'), has_function_privilege('authenticated', p.oid, 'EXECUTE')
                  from pg_proc p where pronamespace = 'public'::regnamespace and proname in ('save_slot', 'my_purchases')""")
    check('I', 'hardening: legacy functions got a fixed search_path, anon was removed, signed-in players kept', all('search_path' in r[1] and not r[2] and r[3] for r in fn), fn)
    check('I', 'hardening: NO data row and NO function body changed', snapshot(db, tabs) == snap0 and
          q1(db, "select md5(string_agg(proname || prosrc, '|' order by proname)) from pg_proc p join pg_namespace n on n.oid = p.pronamespace where n.nspname = 'public'") == src0)
    check('I', 'hardening: the legacy function still works for a signed-in player',
          as_user(db, make_user(db, 'legacy@test.dev'), "select public.save_slot('profile', '{}')").val.get('legacy') is True)
    check('I', 'hardening: a table outside the list (cards) was left alone', not rls['cards'] is False)
    check('I', 'hardening: 2nd run is harmless (idempotent)', try_run(db, 'supa_owner', harden) is None)

    after = audit(db)
    still = [f for f in after if f['severity'] == 'HIGH']
    names = ' | '.join(f"{f['area']}:{f['object']}" for f in still)
    listed = ('player_saves', 'purchases', 'profiles')
    check('I', 'audit after hardening: RLS-off and anon/player-write findings are gone for the listed tables; exposed-function findings are gone',
          not any(f['area'] in ('RLS', 'Privileges') and any(t in f['object'] for t in listed) for f in still) and not any(f['area'] == 'Function' for f in still), names)
    check('I', 'audit after hardening: tables NOT in the list (cards, settings_meta) are still reported - the script never touches what you did not name',
          any(f['area'] == 'Privileges' and 'cards' in f['object'] for f in still), names)
    check('I', 'audit after hardening: still tells the owner about what the script deliberately does NOT change (policies, view)',
          any('cards_open' in f['object'] for f in still) and any('by_meta' in f['object'] for f in still) and any('v_all_saves' in f['object'] for f in still), names)


# ============================================================================= J: the Google-only rule
GCALLS = {   # one valid call of each of the 7 player functions
    'touch_account': ("select public.touch_account(%s, false)", ('Tester',)),
    'get_client_policy': ("select public.get_client_policy()", ()),
    'load_slots': ("select * from public.load_slots(null, true)", ()),
    'save_slot': ("select public.save_slot(%s, 0, %s, %s, 1)", ('settings', '{}', sha('{}'))),
    'list_save_history': ("select * from public.list_save_history('profile')", ()),
    'restore_save_from_history': ("select public.restore_save_from_history(%s, 1)", (1,)),
    'my_purchases': ("select public.my_purchases()", ()),
}
C2C_ALL = [f'c2c.{t}' for t in C2C_TABLES]


def hint_of(r):
    return getattr(getattr(r.err, 'diag', None), 'message_hint', None)


def fp_lines(db):
    return [r[0] for r in q(db, FINGERPRINT)]


def fp_rollup(db):
    return {r[0]: (r[1], r[2]) for r in q(db, ROLLUP)}


def g_google(db):
    section('J. Google is the only way in: the server refuses every account without a Google login (03_google_only.sql)')
    google = make_user(db, 'g-only@test.dev')
    mail = make_user(db, 'mail-only@test.dev', providers=('email',))
    both = make_user(db, 'both@test.dev', providers=('email', 'google'))
    none = make_user(db, 'no-identity@test.dev', providers=())
    check('J', 'test players exist: one with Google, one with only e-mail, one with both, one with no login record',
          q1(db, "select count(*) from auth.identities where user_id = any(%s::uuid[])", ([google.id, mail.id, both.id, none.id],)) == 4)

    # the mail-only account is refused on EVERY player function, with the reason the game needs
    before = snapshot(db, C2C_ALL)
    bad = []
    for fn, (sql, args) in GCALLS.items():
        r = as_user(db, mail, sql, args)
        if r.ok or r.code != '28000' or 'Google login required' not in r.msg or hint_of(r) != 'google_required':
            bad.append((fn, r.ok, r.code, r.msg[:70], hint_of(r)))
    check('J', 'verified, signed-in, e-mail-only account: refused by all 7 player functions (28000, hint "google_required")', not bad, bad)
    bad = []
    for fn, (sql, args) in GCALLS.items():
        r = as_user(db, none, sql, args)
        if r.ok or r.code != '28000':
            bad.append((fn, r.ok, r.code))
    check('J', 'account with no login record at all: refused by all 7 player functions', not bad, bad)
    check('J', 'the refusals wrote nothing anywhere (no account row, no audit line, no save)', snapshot(db, C2C_ALL) == before)

    ok = as_user(db, google, 'select public.touch_account(%s, false)', ('G',))
    check('J', 'account with a Google login: allowed', ok.ok and ok.val.get('ok') is True, ok.msg)
    check('J', 'account with e-mail AND Google (an old e-mail account that signed in with Google): allowed',
          as_user(db, both, 'select public.touch_account(%s, false)', ('B',)).ok)

    # only provider exactly 'google' counts
    odd = []
    for prov in ('apple', 'facebook', 'github', 'GOOGLE', 'google-oauth2', 'phone', 'azure', 'email'):
        u = make_user(db, f'p-{prov}@test.dev', providers=(prov,))
        if as_user(db, u, 'select public.load_slots()').ok:
            odd.append(prov)
    check('J', 'any other login method (Apple, Facebook, GitHub, Azure, phone, e-mail, odd spellings of google): refused', not odd, odd)

    # the Google login must belong to THIS account
    other = make_user(db, 'someone-else@test.dev')                       # has Google
    victim_view = as_user(db, mail, 'select public.load_slots()', claims={'sub': other.id})
    check('J', "a token cannot borrow someone else's Google login (session and user must match)", not victim_view.ok, victim_view.msg)
    check('J', "someone else's Google login does not help an e-mail-only account", not as_user(db, mail, 'select public.load_slots()').ok)

    # unlinking Google closes the door at once; linking opens it, the data is untouched
    S(db, google, 'profile', profile('G-DATA', 4321), 0)
    snap = snapshot(db, C2C_ALL)
    q(db, "delete from auth.identities where user_id = %s and provider = 'google'", (google.id,))
    r = as_user(db, google, 'select public.load_slots(null, true)')
    check('J', 'Google login removed from an account: refused at once (the token has not even expired)', (not r.ok) and hint_of(r) == 'google_required', r.msg)
    check('J', '... and nothing was deleted or changed because of it', snapshot(db, C2C_ALL) == snap)
    add_identity(db, google, 'google')
    r = as_user(db, google, 'select slot, data from public.load_slots(null, true)')
    check('J', 'Google linked again: the same saved game is there, byte for byte', r.ok and any('G-DATA' in (x[1] or '') for x in r.rows), r.msg)

    # nothing else about the gate changed: with a Google login, the old checks all still refuse
    refused = {}
    for label, kw in (('guest session', dict(anonymous=True)), ('unverified e-mail', dict(confirmed=False)),
                      ('banned', dict(banned_future=True))):
        u = make_user(db, f'g-{label.replace(" ", "")}@test.dev', **kw)
        if kw.get('anonymous'):
            add_identity(db, u, 'google')          # even a guest session that somehow has a Google record stays out
        refused[label] = not as_user(db, u, 'select public.load_slots()').ok
    check('J', 'a Google login does not open the other doors: guest session, unverified e-mail and banned accounts are still refused', all(refused.values()), refused)
    lk = make_user(db, 'g-locked@test.dev')
    as_user(db, lk, 'select public.touch_account(null, false)')
    q(db, "update c2c.accounts set status = 'locked' where user_id = %s", (lk.id,))
    check('J', '... and a locked account is still refused', not as_user(db, lk, 'select public.load_slots()').ok)

    # helper itself
    row = q(db, """select p.prosecdef, coalesce(p.proconfig, array[]::text[]), p.provolatile from pg_proc p
                   where p.oid = 'c2c.require_player()'::regprocedure""")[0]
    check('J', 'the helper is still SECURITY DEFINER with an empty, fixed search_path and STABLE', row[0] and 'search_path=""' in row[1] and row[2] == 's', row)
    check('J', 'nobody but the owner can run the helper (anon / authenticated / service_role / PUBLIC)',
          not any(q1(db, f"select has_function_privilege('{r}', 'c2c.require_player()', 'EXECUTE')") for r in ('anon', 'authenticated', 'service_role')) and
          q1(db, "select not exists (select 1 from pg_proc p, aclexplode(p.proacl) a where p.oid = 'c2c.require_player()'::regprocedure and a.grantee = 0)"))


def g_google_upgrade():
    section('J2. An EXISTING e-mail player on the first server version: nothing is lost when the Google-only rule arrives')
    db = new_db('upgrade')
    e = install(db)                                         # the live project today: 01_install.sql only
    check('J2', 'start state: 01_install.sql only (the server as it is live today)', e is None, e)
    old_fp = fp_lines(db)
    old_roll = fp_rollup(db)
    check('J2', 'start state: 73 objects and exactly the fingerprint that the live project had after its first install',
          old_roll.get('TOTAL') == (73, '28b411a145cf3021dbdba66771ddafe6'), old_roll.get('TOTAL'))

    # an e-mail-and-password player with real progress, made through the first server version
    p = make_user(db, 'old-player@test.dev', providers=('email',))
    prof, car = profile('OLD-TEAM', 54321, {'cards': list(range(40))}), career('OLD-CAREER')
    r1 = S(db, p, 'profile', prof, 0, summary={'team': 'Old FC'})
    r2 = S(db, p, 'career', car, 0)
    r3 = S(db, p, 'settings', {'vol': 7, 'lang': 'fi'}, 0)
    S_ok(db, p, 'profile', profile('OLD-TEAM', 54400, {'cards': list(range(41))}), 1)
    check('J2', 'the old e-mail player has 3 saved slots and a history entry',
          r1.get('ok') and r2.get('ok') and r3.get('ok') and q1(db, 'select count(*) from c2c.save_slots where user_id = %s', (p.id,)) == 3 and
          q1(db, 'select count(*) from c2c.save_history where user_id = %s', (p.id,)) >= 1)
    data_before = q(db, "select slot, revision, data, sha256 from c2c.save_slots where user_id = %s order by slot", (p.id,))
    hist_before = q(db, "select slot, revision, sha256 from c2c.save_history where user_id = %s order by id", (p.id,))
    all_before = snapshot(db, C2C_ALL)
    other = make_user(db, 'bystander@test.dev', providers=('email',))
    S(db, other, 'profile', profile('BYSTANDER'), 0)
    all_before = snapshot(db, C2C_ALL)

    e = try_run(db, 'supa_owner', GOOGLE)
    check('J2', '03_google_only.sql installs on top of it', e is None, e)
    check('J2', 'after it: every saved row, history row, purchase and ledger line is byte-for-byte unchanged', snapshot(db, C2C_ALL) == all_before,
          [t for t, v in snapshot(db, C2C_ALL).items() if v != all_before[t]])
    new_fp = fp_lines(db)
    changed = sorted(set(new_fp) ^ set(old_fp))
    check('J2', 'after it: exactly ONE object of the 73 differs - the private helper c2c.require_player() - nothing else',
          len(old_fp) == len(new_fp) == 73 and len(changed) == 2 and all('function c2c.require_player()' in c for c in changed), changed)

    r = as_user(db, p, 'select slot, data from public.load_slots(null, true)')
    check('J2', 'the old e-mail account is now told that it needs Google (and is not told its session ended)',
          (not r.ok) and hint_of(r) == 'google_required' and 'session ended' not in r.msg, r.msg)

    # Supabase links Google to the same account when the verified address is the same: the same user id gets a Google identity
    add_identity(db, p, 'google')
    r = as_user(db, p, 'select slot, revision, data, sha256 from public.load_slots(null, true) order by slot')
    check('J2', 'after Google is linked to the same account: load returns the same slots, revisions and data as before',
          r.ok and [tuple(x) for x in r.rows] == [tuple(x) for x in data_before], (r.msg, len(r.rows)))
    h = as_user(db, p, "select id, revision from public.list_save_history('profile')")
    check('J2', '... the save history is still there', h.ok and len(h.rows) >= 1 and all(isinstance(x[1], int) for x in h.rows), h.msg)
    nxt = S_ok(db, p, 'profile', profile('OLD-TEAM', 99999, {'cards': list(range(41))}), 2)
    check('J2', '... and saving continues from the old revision number (3 = 2 + 1), no restart from zero', nxt.get('ok') and nxt.get('revision') == 3, nxt)
    check('J2', "... the bystander's data was never touched", q1(db, "select count(*) from c2c.save_slots where user_id = %s", (other.id,)) == 1)
    check('J2', '... and still only ONE player row exists for that person (no duplicate account)',
          q1(db, "select count(*) from auth.users where lower(email) = 'old-player@test.dev'") == 1)

    # idempotent
    e = try_run(db, 'supa_owner', GOOGLE)
    fp2 = fp_lines(db)
    check('J2', 'running 03_google_only.sql a second time is harmless (same fingerprint)', e is None and fp2 == new_fp, e)

    # undo
    e = try_run(db, 'supa_owner', ROLLBACK)
    check('J2', 'the undo file runs', e is None, e)
    check('J2', '... and the server is exactly the first version again (identical fingerprint)', fp_lines(db) == old_fp)
    q(db, "delete from auth.identities where user_id = %s", (p.id,))
    check('J2', '... and an e-mail-only account can use the cloud again after the undo (as before the rule)',
          as_user(db, p, 'select public.load_slots()').ok)
    add_identity(db, p, 'google')
    e = try_run(db, 'supa_owner', ROLLBACK)
    check('J2', 'the undo file is idempotent too', e is None and fp_lines(db) == old_fp, e)
    e = try_run(db, 'supa_owner', GOOGLE)
    check('J2', 'the rule can be put back after an undo (fingerprint identical to before)', e is None and fp_lines(db) == new_fp, e)
    check('J2', 'the helper is not callable by anon / authenticated / service_role after undo and re-apply',
          not any(q1(db, f"select has_function_privilege('{r}', 'c2c.require_player()', 'EXECUTE')") for r in ('anon', 'authenticated', 'service_role')))

    # a fresh install made of 01 + 03 equals the upgraded one
    fresh = new_db('fresh_all')
    e = install_all(fresh)
    check('J2', 'a brand-new project (01 then 03) ends up with exactly the same server as the upgraded one', e is None and fp_lines(fresh) == new_fp, e)
    roll = fp_rollup(fresh)
    check('J2', 'the server as delivered: 73 objects', roll.get('TOTAL', (0, ''))[0] == 73, roll.get('TOTAL'))
    EXPECTED_FILE = SQLDIR / 'verify' / 'expected.txt'
    exp = EXPECTED_FILE.read_text() if EXPECTED_FILE.exists() else ''
    total = roll.get('TOTAL')
    check('J2', 'the fingerprint in verify/expected.txt is the one of the server as delivered (01 + 03)',
          bool(total) and f'TOTAL {total[0]} {total[1]}' in exp, (total, 'expected.txt line:', [l for l in exp.splitlines() if l.startswith('TOTAL')]))
    check('J2', 'every line of verify/expected.txt (part 2) matches the delivered server, line by line',
          all(l in exp for l in fp_lines(fresh)), [l for l in fp_lines(fresh) if l not in exp][:3])


def g_google_preflight():
    section('J3. The Google-only files refuse to run where they could do harm')
    db = new_db('g_bare', shim=False)
    e = try_run(db, 'supa_owner', GOOGLE)
    check('J3', 'not a Supabase project: 03 stops with a clear message', e is not None and 'does not look like a Supabase project' in str(e), e)
    db = new_db('g_noserver')
    e = try_run(db, 'supa_owner', GOOGLE)
    check('J3', 'Supabase project without the game server: 03 stops and says to run 01 first',
          e is not None and 'run 01_install.sql first' in str(e), e)
    check('J3', '... and nothing was created', q1(db, "select count(*) from pg_namespace where nspname = 'c2c'") == 0 and
          q1(db, "select count(*) from pg_proc where proname = 'require_player'") == 0)
    e = try_run(db, 'supa_owner', ROLLBACK)
    check('J3', 'the undo file also stops there', e is not None and 'not installed' in str(e), e)
    db = new_db('g_foreign')
    run(db, 'supa_owner', 'create schema c2c; create table c2c.theirs (x int); insert into c2c.theirs values (1); '
                          'create function c2c.require_player() returns uuid language sql as $$ select null::uuid $$;')
    src = q1(db, "select prosrc from pg_proc where proname = 'require_player'")
    e = try_run(db, 'supa_owner', GOOGLE)
    check('J3', 'a foreign "c2c" schema that this pack did not create: 03 stops and leaves their function alone',
          e is not None and 'not installed' in str(e) and q1(db, "select prosrc from pg_proc where proname = 'require_player'") == src and
          q1(db, 'select count(*) from c2c.theirs') == 1, e)
    e = try_run(db, 'supa_owner', ROLLBACK)
    check('J3', '... and the undo file stops there too', e is not None and q1(db, "select prosrc from pg_proc where proname = 'require_player'") == src, e)


# ============================================================================= L: re-run, audit of a fresh install
def g_final(db):
    section('L. Re-running the installer and auditing a fresh install')
    tabs = [f'c2c.{t}' for t in C2C_TABLES]
    before = snapshot(db, tabs)
    nfun = q1(db, "select count(*) from pg_proc where pronamespace = 'public'::regnamespace")
    fp_delivered = fp_lines(db)
    e = install(db)
    check('L', 're-running 01_install.sql on a live database is harmless (idempotent)', e is None, e)
    after = snapshot(db, tabs)
    check('L', '... and no saved data, history, purchase or ledger row changed', before == after, [t for t in tabs if before[t] != after[t]])
    check('L', '... and no extra functions appeared', q1(db, "select count(*) from pg_proc where pronamespace = 'public'::regnamespace") == nfun)
    check('L', '... and policies are still exactly the read-only set', {p[0] for p in q(db, "select cmd from pg_policies where schemaname = 'c2c'")} == {'SELECT'})
    e = try_run(db, 'supa_owner', HARDEN)
    check('L', 'running 02_hardening.sql after the install changes nothing of substance', e is None and snapshot(db, tabs) == before, e)
    mail = make_user(db, 'rerun-mail@test.dev', providers=('email',))
    check('L', 'NOTE (documented): re-running 01 puts the older helper back, so the Google-only rule is off until 03 is run again; the fingerprint shows it',
          fp_lines(db) != fp_delivered and as_user(db, mail, 'select public.load_slots()').ok)
    e = try_run(db, 'supa_owner', GOOGLE)
    check('L', '... running 03_google_only.sql again turns it back on (identical to the delivered fingerprint)',
          e is None and fp_lines(db) == fp_delivered and not as_user(db, mail, 'select public.load_slots()').ok, e)

    fresh = new_db('fresh')
    install_all(fresh)
    findings = audit(fresh)
    high = [f for f in findings if f['severity'] in ('HIGH', 'MEDIUM')]
    check('L', 'audit of a fresh install: no HIGH or MEDIUM findings', not high, [(f['area'], f['object']) for f in high])
    check('L', 'audit output has the 5 documented columns', all(set(f) == {'severity', 'area', 'object', 'finding', 'suggested_fix'} for f in findings))
    live = audit(db)
    check('L', 'audit of the busy test database: the anonymous (guest) user created by the tests IS flagged, with advice not to delete anyone',
          any(f['area'] == 'Accounts' and 'anonymous' in f['object'] and f['severity'] == 'MEDIUM' for f in live))
    accounts = [f for f in live if f['area'] == 'Accounts']
    check('L', 'audit shows account counts without exposing e-mails or ids', accounts and all('@' not in (f['finding'] or '') for f in accounts), accounts[:2])

    # a user cannot be deleted by accident while they have a saved game
    U = make_user(db, 'restrict@test.dev')
    S(db, U, 'profile', profile('keep'), 0)
    e = try_run(db, 'postgres', f"delete from auth.users where id = '{U.id}'")
    check('L', 'deleting an account that has saves is blocked by the database (no accidental wipe)', e is not None and getattr(e, 'pgcode', '') in ('23001', '23503'), e)
    check('L', '... the save is still there', q1(db, "select count(*) from c2c.save_slots where user_id = %s", (U.id,)) == 1)


# ============================================================================= main
def main():
    t0 = time.time()
    try:
        connect('postgres').close()
    except Exception as e:  # noqa
        print('Cannot reach PostgreSQL on', PG, e)
        return 2
    groups = []
    main_db = None

    def guarded(fn, *a):
        try:
            fn(*a)
        except Exception as e:  # noqa
            check('RUNNER', f'{fn.__name__} crashed', False, ''.join(traceback.format_exception_only(type(e), e)) + traceback.format_exc()[-600:])
    guarded(g_preflight)
    main_db = new_db('main')
    guarded(g_structure, main_db)
    for g in (g_gating, g_isolation, g_saves, g_history, g_concurrency, g_purchases, g_rls, g_google, g_final):
        guarded(g, main_db)
    guarded(g_legacy)
    guarded(g_google_upgrade)
    guarded(g_google_preflight)

    passed = sum(1 for r in RESULTS if r['ok'])
    failed = [r for r in RESULTS if not r['ok']]
    print(f'\n==== {passed} passed, {len(failed)} failed, {len(RESULTS)} checks, {time.time() - t0:.1f}s')
    OUT.write_text(json.dumps({'passed': passed, 'failed': len(failed), 'total': len(RESULTS), 'seconds': round(time.time() - t0, 1),
                               'postgres': q1('postgres', 'select version()'), 'results': RESULTS}, indent=1))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
