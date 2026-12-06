#!/usr/bin/env python3
"""Tests admin/erase_account.sql on a throwaway database: dry run changes nothing, the purchase guard works,
only the named player is erased, and nobody else's rows are touched."""
import json, sys
from pathlib import Path
sys.argv = sys.argv[:1]
import run_sql_tests as T

ERASE = (T.SQLDIR / 'admin' / 'erase_account.sql').read_text()


def script(email, execute, allow):
    s = ERASE.replace("v_email           text    := 'player@example.com';", f"v_email           text    := '{email}';")
    s = s.replace("v_execute         boolean := false;", f"v_execute         boolean := {str(execute).lower()};")
    s = s.replace("v_allow_purchases boolean := false;", f"v_allow_purchases boolean := {str(allow).lower()};")
    assert email in s
    return s


def run_script(db, email, execute, allow):
    c = T.connect(db, 'supa_owner')
    try:
        cur = c.cursor()
        sql = script(email, execute, allow).rstrip()
        assert sql.endswith('commit;')
        # psycopg2 only keeps the result of the LAST statement, so run the final COMMIT separately
        cur.execute(sql[:-len('commit;')])
        rows = cur.fetchall() if cur.description else []
        cur.execute('commit')
        return True, rows
    except Exception as e:  # noqa
        return False, str(e)
    finally:
        c.close()


def counts(db, uid):
    return {t: T.q1(db, f'select count(*) from c2c.{t} where user_id = %s', (uid,)) for t in ['save_slots', 'save_history', 'accounts', 'purchases', 'coin_ledger', 'audit_log']}


def main():
    db = T.new_db('erase'); assert T.install(db) is None
    svc = lambda sql, params=(): T.as_user(db, None, sql, params, role='service_role', claims={'role': 'service_role', 'sub': None})  # noqa
    A, B, C = T.make_user(db, 'erase-a@test.dev'), T.make_user(db, 'erase-b@test.dev'), T.make_user(db, 'erase-c@test.dev')
    for u in (A, B, C):
        T.S(db, u, 'profile', T.profile('p1', 100), 0); T.age(db, u); T.age_hist(db, u)
        T.S(db, u, 'profile', T.profile('p2', 200), 1); T.as_user(db, u, 'select public.touch_account(null, false)')
    svc("select public.c2c_admin_record_purchase(%s, 'stripe', 'pi_erase_a', 'coins_1000', 1000, 499, 'USD')", (A.id,))
    svc("select public.c2c_admin_record_purchase(%s, 'stripe', 'pi_erase_b', 'coins_1000', 1000, 499, 'USD')", (B.id,))
    before = {u.email: counts(db, u.id) for u in (A, B, C)}
    T.check('E', 'test data exists for 3 players (saves, history, purchases for A and B)', before[A.email]['save_slots'] == 1 and before[A.email]['save_history'] >= 1 and before[A.email]['purchases'] == 1 and before[C.email]['purchases'] == 0, before)

    ok, rows = run_script(db, 'ERASE-A@test.dev', False, False)
    T.check('E', 'dry run works (email match is not case sensitive) and reports what it would remove', ok and any(r[1] == 'purchases' and r[2] == 1 for r in rows) and any('DRY RUN' in r[1] for r in rows), rows)
    T.check('E', 'dry run changed nothing', counts(db, A.id) == before[A.email] and T.q1(db, 'select count(*) from auth.users where id=%s', (A.id,)) == 1)

    ok, rows = run_script(db, 'erase-a@test.dev', True, False)
    T.check('E', 'real run is REFUSED while the player has purchase records (unless explicitly allowed)', not ok and 'coin-ledger record' in rows, rows)
    T.check('E', '... and the refusal changed nothing (transaction rolled back)', counts(db, A.id) == before[A.email])

    ok, rows = run_script(db, 'erase-c@test.dev', True, False)
    T.check('E', 'a player WITHOUT purchases is erased with the default settings', ok and any('DONE' in r[1] for r in rows), rows)
    T.check('E', '... all their game data and their login are gone', all(v == 0 for v in counts(db, C.id).values()) and T.q1(db, 'select count(*) from auth.users where id=%s', (C.id,)) == 0 and T.q1(db, 'select count(*) from auth.sessions where user_id=%s', (C.id,)) == 0)
    T.check('E', '... other players were not touched', counts(db, A.id) == before[A.email] and counts(db, B.id) == before[B.email])

    ok, rows = run_script(db, 'erase-a@test.dev', True, True)
    T.check('E', 'with v_allow_purchases = true the player WITH purchases is erased including the ledger', ok and all(v == 0 for v in counts(db, A.id).values()) and T.q1(db, 'select count(*) from auth.users where id=%s', (A.id,)) == 0, (ok, rows))
    T.check('E', '... player B (who also has purchases) is completely untouched', counts(db, B.id) == before[B.email] and T.q1(db, 'select count(*) from auth.users where id=%s', (B.id,)) == 1)
    T.check('E', '... and the ledger is still append-only for everybody else afterwards (the maintenance switch ended with the transaction)',
            T.try_run(db, 'supa_owner', f"delete from c2c.coin_ledger where user_id = '{B.id}'") is not None)

    # a ledger line without any purchase (for example a manual coin adjustment) is protected in the same way
    D = T.make_user(db, 'erase-d@test.dev')
    T.S(db, D, 'profile', T.profile('pd', 50), 0)
    T.run(db, 'supa_owner', f"insert into c2c.coin_ledger (user_id, currency, amount, reason) values ('{D.id}', 'coins', 50, 'adjustment')")
    dbefore = counts(db, D.id)
    ok, rows = run_script(db, 'erase-d@test.dev', True, False)
    T.check('E', 'a player with a coin-ledger line (no purchase) is refused too, with a readable message and nothing changed', not ok and 'coin-ledger record' in rows and counts(db, D.id) == dbefore and T.q1(db, 'select count(*) from auth.users where id=%s', (D.id,)) == 1, (ok, rows))
    ok, rows = run_script(db, 'erase-d@test.dev', True, True)
    T.check('E', '... and with v_allow_purchases = true the ledger line is removed with the player', ok and all(v == 0 for v in counts(db, D.id).values()) and T.q1(db, 'select count(*) from c2c.coin_ledger where user_id=%s', (D.id,)) == 0, (ok, rows))
    T.check('E', '... player B still untouched afterwards', counts(db, B.id) == before[B.email])

    ok, rows = run_script(db, 'nobody@test.dev', True, True)
    T.check('E', 'an unknown email address stops with a clear message', not ok and 'No account has the email address' in rows, rows)
    return T.RESULTS


if __name__ == '__main__':
    res = main()
    bad = [r for r in res if not r['ok']]
    print(f'\n{len(res) - len(bad)} passed, {len(bad)} failed')
    Path(T.HERE / 'erase_run.json').write_text(json.dumps(res, indent=1))
    sys.exit(1 if bad else 0)
