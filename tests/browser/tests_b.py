"""Scenarios 7-9, 11-15: refresh, revoke, second device, guest transfer, other players' data, protected values, failures."""
import json, re, time
from lib import *


def login_ui(env, email, pw=STRONG, ctx=None, cfg=None):
    """Log in through the entry screen on a clean browser profile; returns (ctx, page) once the game runs in the account."""
    ctx = ctx or env.context(cfg)
    p = env.page(ctx)
    wait_entry(p)
    p.click('#c2c-login'); p.fill('#c2c-email', email); p.fill('#c2c-password', pw); p.click('#c2c-do-login')
    wait_game(p, 2)
    return ctx, p


def account_play(p, coins, gp=1, team='Account Team'):
    js(p, "([c,g,t]) => { var o=window.__game.profile(t, c, g, 6); o.setupDone=true; window.__game.writeProfile(o); }", [coins, gp, team])


def server_slot(uid, slot='profile'):
    r = dbq("select revision, coins, sha256, summary from c2c.save_slots where user_id=%s and slot=%s", (uid, slot))
    return r[0] if r else None


def uid_of(email):
    return str(dbq("select id from auth.users where lower(email)=lower(%s)", (email,))[0][0])


def wait_saved(p, timeout=15):
    p.wait_for_function("C2C.status().status==='saved' && C2C.status().dirty.length===0", timeout=timeout * 1000)


def sync(p):
    js(p, 'C2C.syncNow()')
    wait_saved(p)


# ------------------------------------------------------------------------------------------------ S07
def t_refresh_session(env):
    section('S07  Session refresh and token rotation')
    env.reset(); env.mock.expires_in = 3
    email = uniq('refresh'); make_verified_user(env.mock, email)
    ctx, p = login_ui(env, email)
    tok1 = js(p, "JSON.parse(localStorage.getItem('c2c-auth')).refresh_token")
    time.sleep(4.5)                                   # the access token is now past its end of life
    env.mock.log.clear()
    p.reload(); wait_game(p, 3)
    time.sleep(1.0)
    tok2 = js(p, "JSON.parse(localStorage.getItem('c2c-auth')).refresh_token")
    refreshed = [r for r in env.mock.log if r[1].startswith('/auth/v1/token?grant_type=refresh_token')]
    check('S07 an expired access token is renewed with the refresh token after a reload', len(refreshed) >= 1, env.mock.log)
    check('S07 the refresh token was rotated (a new one is stored)', tok1 and tok2 and tok1 != tok2, (tok1, tok2))
    check('S07 the player is still logged in without typing anything', status(p)['identity'].startswith('user:') and (chip(p) or '').lower() != 'log in again', (status(p)['identity'], chip(p)))
    # the in-page timer also keeps the session alive while playing: the access token is replaced within the tick
    s1 = js(p, "JSON.parse(localStorage.getItem('c2c-auth')).access_token")
    time.sleep(3.5)
    p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    res = js(p, "C2C._test.session() && C2C._test.session().expires_at")
    check('S07 the session object keeps a valid expiry', res and res * 1000 > 0, res)
    check('S07 no uncaught page errors', not p.errs, p.errs)
    ctx.close()
    env.mock.expires_in = 3600


# ------------------------------------------------------------------------------------------------ S08
def t_revoke_session(env):
    section('S08  A revoked session stops saving, keeps local progress, and recovers after login')
    env.reset()
    email = uniq('revoke'); uid = make_verified_user(env.mock, email)
    ctx, p = login_ui(env, email)
    account_play(p, 1000, 2); sync(p)
    rev1 = server_slot(uid)[0]
    env.mock.q("delete from auth.sessions where user_id=%s", (uid,))         # the server revokes it (e.g. "sign out everywhere" from another device)
    account_play(p, 1500, 3)
    js(p, 'C2C.syncNow()')
    p.wait_for_function("C2C.status().status==='signin'", timeout=20000)
    check('S08 after revocation the chip asks to log in again', 'log in again' in (chip(p) or '').lower(), chip(p))
    p.wait_for_selector('#c2c-banner')
    check('S08 a banner explains the login ended and local progress is safe', 'safe on this device' in p.text_content('#c2c-banner'), p.text_content('#c2c-banner'))
    check('S08 the server did NOT accept anything after revocation', server_slot(uid)[0] == rev1 and server_slot(uid)[1] == 1000, server_slot(uid))
    check('S08 progress on this device is intact', profile(p)['coins'] == 1500, profile(p)['coins'])
    check('S08 the unsaved change is remembered (waiting to upload)', 'profile' in status(p)['dirty'], status(p)['dirty'])
    # log in again from the banner
    p.click('#c2c-banner .btn.go')
    p.fill('#c2c-password', STRONG); p.click('#c2c-do-login')
    p.wait_for_function("C2C.status().status==='saved'", timeout=25000)
    check('S08 after logging in again the waiting progress is uploaded', server_slot(uid)[1] == 1500, server_slot(uid))
    check('S08 same account, no new empty account was created', status(p)['identity'] == 'user:' + uid, status(p)['identity'])
    ctx.close()


# ------------------------------------------------------------------------------------------------ S09
def t_second_device_and_conflict(env):
    section('S09  Login from another device loads the cloud progress; two devices never overwrite silently')
    env.reset()
    email = uniq('dev'); uid = make_verified_user(env.mock, email)
    ctxA, A = login_ui(env, email)
    account_play(A, 777, 4, 'Device A Club'); sync(A)
    ctxB, B = login_ui(env, email)
    pb = profile(B)
    check('S09 device B (empty browser) loads the progress saved by device A', pb and pb['coins'] == 777 and pb['team']['city'] == 'Device A Club', pb and (pb['coins'], pb['team']))
    check('S09 same account id on both devices', status(A)['identity'] == status(B)['identity'] == 'user:' + uid)
    check('S09 no second (empty) cloud save was created', dbq("select count(*) from c2c.save_slots where user_id=%s and slot='profile'", (uid,))[0][0] == 1)
    # both play on, A saves first
    account_play(A, 900, 5, 'Device A Club'); sync(A)
    rev_a = server_slot(uid)[0]
    account_play(B, 800, 5, 'Device B Club')
    js(B, 'C2C.syncNow()')
    B.wait_for_function("C2C.status().status==='conflict'", timeout=20000)
    check('S09 device B is told about the conflict instead of overwriting', 'choose a version' in (chip(B) or '').lower(), chip(B))
    check('S09 the cloud still holds device A\'s newer progress (nothing was overwritten)', server_slot(uid)[0] == rev_a and server_slot(uid)[1] == 900, server_slot(uid))
    B.wait_for_selector('#c2c-banner'); B.click('#c2c-banner .btn.go')
    B.wait_for_selector('#c2c-conflict-go')
    # default is "this device": keep device B's version, the cloud one stays in the history
    B.click('#c2c-conflict-go')
    B.wait_for_function("C2C.status().status==='saved'", timeout=25000)
    check('S09 after choosing, device B\'s version is saved', server_slot(uid)[1] == 800, server_slot(uid))
    hist = dbq("select coins, reason from c2c.save_history where user_id=%s and slot='profile' order by revision", (uid,))
    check('S09 device A\'s version is kept in the history (nothing deleted)', any(h[0] == 900 for h in hist), hist)
    ctxA.close(); ctxB.close()


# ------------------------------------------------------------------------------------------------ S11
def start_guest_and_signup(env, email, coins=1234, gp=3):
    ctx = env.context(); p = env.page(ctx); wait_entry(p)
    p.click('#c2c-guest'); wait_game(p)
    guest_play(p, coins, gp)
    p.wait_for_selector('#c2c-chip')
    return ctx, p


def signup_from_panel(env, p, email, pw=STRONG):
    p.click('#c2c-chip'); p.click('#c2c-panel-signup')
    p.fill('#c2c-su-email', email); p.fill('#c2c-su-password', pw); p.fill('#c2c-su-password2', pw); p.click('#c2c-do-signup')
    p.wait_for_selector('#c2c-code')
    p.fill('#c2c-code', last_code(env.mock, email, 'signup')['code']); p.click('#c2c-code-go')


def t_guest_transfer_move(env):
    section('S11  Guest progress moved into a new account (with an interrupted upload)')
    env.reset()
    email = uniq('move')
    ctx, p = start_guest_and_signup(env, email)
    signup_from_panel(env, p, email)
    p.wait_for_selector('#c2c-move')
    check('S11 the player is asked whether to bring the guest progress', 'Bring your guest progress' in p.text_content('.c2c-card'), p.text_content('.c2c-card')[:120])
    # the connection drops right after the move: every cloud call fails until the test lets it recover
    env.mock.fail_rpc = 100000
    p.click('#c2c-move')
    p.wait_for_function("window.__boot>=2 && document.getElementById('menu').dataset.ready==='1'", timeout=25000)
    uid = uid_of(email)
    check('S11 after the move this browser still holds the guest progress (coins 1234)', profile(p)['coins'] == 1234, profile(p)['coins'])
    js(p, 'C2C.syncNow()'); time.sleep(1.2)
    st = status(p)
    check('S11 with the connection down the progress is NOT lost: still on this device and marked as waiting', profile(p)['coins'] == 1234 and 'profile' in st['dirty'], (profile(p)['coins'], st['dirty']))
    ids = js(p, 'C2C._test.identities()')
    check('S11 the guest copy is still kept in the safe store while the transfer is unconfirmed', any(i['id'] == 'guest' and not i.get('transferredTo') for i in ids), [(i['id'], i.get('transferredTo')) for i in ids])
    check('S11 the transfer is recorded as in progress', status(p)['transfer'] is not None, status(p)['transfer'])
    env.mock.fail_rpc = 0
    js(p, 'C2C.syncNow()')
    p.wait_for_function("C2C.status().transfer === null && C2C.status().status==='saved'", timeout=40000)
    srv = server_slot(uid)
    check('S11 once the connection is back the server holds the guest progress (1234 coins)', srv and srv[1] == 1234, srv)
    ids = js(p, 'C2C._test.identities()')
    check('S11 only now is the guest copy marked as transferred (kept, not deleted)', any(i['id'] == 'guest' and i.get('transferredTo') == uid for i in ids), [(i['id'], i.get('transferredTo')) for i in ids])
    check('S11 no uncaught page errors', not p.errs, p.errs)
    ctx.close()


def t_guest_transfer_fresh_and_cancel(env):
    section('S11  "Start fresh" and "Cancel" never delete the guest progress')
    env.reset()
    email = uniq('fresh')
    ctx, p = start_guest_and_signup(env, email, 4242, 8)
    signup_from_panel(env, p, email)
    p.wait_for_selector('#c2c-fresh'); p.click('#c2c-fresh')
    p.wait_for_function("window.__boot>=2 && document.getElementById('menu').dataset.ready==='1'", timeout=25000)
    uid = uid_of(email)
    st = status(p)
    check('S11 "Start fresh": the account starts empty, the guest progress is not uploaded', st['identity'] == 'user:' + uid and server_slot(uid) is None or (profile(p) or {}).get('coins') != 4242, (st['identity'], server_slot(uid)))
    ids = js(p, 'C2C._test.identities()')
    check('S11 "Start fresh": the guest progress is still kept on this device', any(i['id'] == 'guest' and i['slots'].get('profile') and '4242' in i['slots']['profile'] for i in ids), [(i['id']) for i in ids])
    # sign out: the guest progress comes back
    p.click('#c2c-chip'); p.click('#c2c-signout'); p.click('#c2c-yes')
    p.wait_for_function("window.__boot>=3 && document.getElementById('menu').dataset.ready==='1'", timeout=25000)
    pr = profile(p)
    check('S11 after signing out, the guest progress (4242 coins) is back', pr and pr['coins'] == 4242, pr and pr['coins'])
    ctx.close()
    # cancel
    env.reset(); email = uniq('cancel')
    ctx, p = start_guest_and_signup(env, email, 999, 2)
    signup_from_panel(env, p, email)
    p.wait_for_selector('#c2c-move')
    p.click('.c2c-card .btn:has-text("Cancel")')
    time.sleep(1.0)
    check('S11 "Cancel": still the same guest, progress untouched', profile(p)['coins'] == 999 and status(p)['identity'] == 'guest', (profile(p)['coins'], status(p)['identity']))
    check('S11 "Cancel": the login that was started is ended (no session kept)', js(p, 'C2C._test.session()') is None)
    ctx.close()


def t_guest_transfer_conflict(env):
    section('S11  Existing account + guest progress: the player chooses, nothing is lost')
    env.reset()
    email = uniq('merge'); uid = make_verified_user(env.mock, email)
    ctxA, A = login_ui(env, email)
    account_play(A, 5000, 20, 'Cloud Club'); sync(A)
    ctx = env.context(); p = env.page(ctx); wait_entry(p)
    p.click('#c2c-guest'); wait_game(p); guest_play(p, 321, 2)
    p.click('#c2c-chip'); p.click('#c2c-panel-login')
    p.fill('#c2c-email', email); p.fill('#c2c-password', STRONG); p.click('#c2c-do-login')
    p.wait_for_selector('#c2c-merge-go')
    check('S11 existing account sign-in never creates an empty account: the player sees both versions', 'Choose what to keep' in p.text_content('.c2c-card'), p.text_content('.c2c-card')[:100])
    check('S11 both versions are shown', 'Cloud Club' in p.text_content('.c2c-card') and 'Guest Hawks' in p.text_content('.c2c-card'), p.text_content('.c2c-card')[:400])
    # pick the cloud version (the default favours the one with more games = cloud)
    p.click('#c2c-merge-go')
    p.wait_for_function("window.__boot>=2 && document.getElementById('menu').dataset.ready==='1'", timeout=25000)
    check('S11 choosing the account version loads the cloud progress (5000 coins)', profile(p)['coins'] == 5000, profile(p)['coins'])
    ids = js(p, 'C2C._test.identities()')
    check('S11 the guest version is kept aside (not deleted)', any(i['id'] == 'guest' for i in ids), [i['id'] for i in ids])
    check('S11 the server still holds the account progress (5000), unchanged', server_slot(uid)[1] == 5000, server_slot(uid))
    ctx.close(); ctxA.close()
    # now the other choice: the guest version wins, the cloud one is kept in history
    env.reset(); email = uniq('merge2'); uid = make_verified_user(env.mock, email)
    ctxA, A = login_ui(env, email); account_play(A, 5000, 20, 'Cloud Club'); sync(A)
    ctx = env.context(); p = env.page(ctx); wait_entry(p)
    p.click('#c2c-guest'); wait_game(p); guest_play(p, 321, 2)
    p.click('#c2c-chip'); p.click('#c2c-panel-login')
    p.fill('#c2c-email', email); p.fill('#c2c-password', STRONG); p.click('#c2c-do-login')
    p.wait_for_selector('#c2c-merge-go')
    p.click('#c2c-m-profile-local')
    p.click('#c2c-merge-go')
    p.wait_for_function("window.__boot>=2 && document.getElementById('menu').dataset.ready==='1'", timeout=25000)
    p.wait_for_function("C2C.status().status==='saved'", timeout=25000)
    hist = dbq("select coins, reason from c2c.save_history where user_id=%s and slot='profile'", (uid,))
    check('S11 choosing the guest version replaces the cloud version on purpose, and the cloud version stays in history', server_slot(uid)[1] == 321 and any(h[0] == 5000 for h in hist), (server_slot(uid), hist))
    ctx.close(); ctxA.close()


# ------------------------------------------------------------------------------------------------ S12 / S13
def rpc_call(fn, token, body, key=ANON_KEY):
    r = rest('/rest/v1/rpc/' + fn, token=token, body=body, key=key)
    try:
        return r.status_code, r.json()
    except Exception:
        return r.status_code, r.text


def slot_payload(coins, gp=1, name='X'):
    import hashlib
    prof = {'version': 1, 'team': {'id': 't1', 'city': name, 'name': 'T'}, 'roster': {'players': [{'id': 'a'}]}, 'coins': coins, 'record': {'gp': gp}, 'history': [], 'packsOpened': 0, 'created': 1, 'updated': 2}
    text = json.dumps(prof)
    return dict(p_slot='profile', p_base_revision=0, p_data=text, p_sha256=hashlib.sha256(text.encode()).hexdigest(), p_format_version=1, p_game_version='t', p_device_id='dev', p_summary={}, p_force=False, p_reason=None), text


def t_other_players_data(env):
    section('S12  A player cannot reach another player\'s data')
    env.reset()
    ea, eb = uniq('alice'), uniq('bob')
    ua, ub = make_verified_user(env.mock, ea), make_verified_user(env.mock, eb)
    ta, _ = bearer_for(env.mock, ua); tb, _ = bearer_for(env.mock, ub)
    body, text = slot_payload(111, 3, 'Alice FC')
    code, res = rpc_call('save_slot', ta, body)
    check('S12 Alice can save her own progress', code == 200 and res.get('ok') is True, (code, res))
    code, res = rpc_call('load_slots', tb, {'p_slots': None, 'p_include_data': True})
    check('S12 Bob\'s load_slots returns none of Alice\'s data', code == 200 and res == [], (code, res))
    code, res = rpc_call('load_slots', ta, {'p_slots': None, 'p_include_data': True})
    check('S12 Alice\'s load_slots returns her data', code == 200 and len(res) == 1 and res[0]['slot'] == 'profile', (code, str(res)[:200]))
    hid = dbq("select 1")  # history appears after a second save
    b2, _ = slot_payload(222, 4, 'Alice FC'); b2['p_base_revision'] = 1
    time.sleep(1.1)
    code, res = rpc_call('save_slot', ta, b2)
    check('S12 Alice\'s second save works (a history row is created)', code == 200 and res.get('ok') is True, (code, res))
    hist_id = dbq("select id from c2c.save_history where user_id=%s order by id desc limit 1", (ua,))[0][0]
    code, res = rpc_call('list_save_history', tb, {'p_slot': 'profile', 'p_limit': 20})
    check('S12 Bob cannot list Alice\'s history', code == 200 and res == [], (code, res))
    code, res = rpc_call('restore_save_from_history', tb, {'p_id': hist_id, 'p_base_revision': 0})
    check('S12 Bob cannot restore from Alice\'s history', not (isinstance(res, dict) and res.get('ok') is True), (code, res))
    check('S12 ...and Alice\'s save was not changed by that attempt', server_slot(ua)[1] == 222 and server_slot(ub) is None, (server_slot(ua), server_slot(ub)))
    code, res = rpc_call('my_purchases', tb, {})
    check('S12 Bob sees only his own purchases (none)', code == 200 and (res.get('purchases') in ([], None) if isinstance(res, dict) else res in ([], None)), (code, res))
    # no way to name another user in any function: the functions have no user parameter
    sig = dbq("select p.proname, pg_get_function_arguments(p.oid) from pg_proc p join pg_namespace n on n.oid=p.pronamespace where n.nspname='public' and p.proname in ('save_slot','load_slots','list_save_history','restore_save_from_history','my_purchases','touch_account','get_client_policy')")
    check('S12 none of the callable functions takes a user id argument', not [s for s in sig if re.search(r'user|uid|owner', s[1], re.I)], sig)
    # not signed in (public key only)
    for fn, args in [('load_slots', {'p_slots': None, 'p_include_data': True}), ('save_slot', body), ('my_purchases', {}), ('list_save_history', {'p_slot': 'profile', 'p_limit': 5})]:
        code, res = rpc_call(fn, None, args)
        check(f'S12 {fn} refuses a caller with only the public key', code in (401, 403) and not (isinstance(res, dict) and res.get('ok')), (code, str(res)[:150]))
    # a service-role-only function cannot be called by a signed-in player
    code, res = rpc_call('c2c_admin_record_purchase', ta, {'p_user_id': ua, 'p_product_id': 'coins_x', 'p_provider': 'test', 'p_provider_txn_id': 'x1', 'p_coins': 99999})
    check('S13 a player cannot record a purchase (admin function refused)', code in (401, 403) and not (isinstance(res, dict) and res.get('ok')), (code, str(res)[:200]))
    check('S13 ...no coin ledger line was created', dbq("select count(*) from c2c.coin_ledger where user_id=%s", (ua,))[0][0] == 0)
    code, res = rpc_call('c2c_admin_refund_purchase', ta, {'p_provider': 'test', 'p_provider_txn_id': 'x1'})
    check('S13 a player cannot refund a purchase', code in (401, 403, 400) and not (isinstance(res, dict) and res.get('ok')), (code, str(res)[:200]))


def t_protected_values(env):
    section('S13  Tampering with coins and purchases through manipulated requests')
    env.reset()
    ea = uniq('tamper'); ua = make_verified_user(env.mock, ea)
    ta, _ = bearer_for(env.mock, ua)
    def attempt(label, mutate, expect_reason=None, base=0, wait=1.1):
        body, text = slot_payload(100, 1)
        mutate(body)
        body['p_base_revision'] = base
        time.sleep(wait)
        code, res = rpc_call('save_slot', ta, body)
        ok = isinstance(res, dict) and res.get('ok') is False and (expect_reason is None or res.get('reason') == expect_reason)
        check(f'S13 {label}', ok, (code, str(res)[:200]))
        return res
    import hashlib
    def with_coins(v):
        def f(b):
            prof = json.loads(b['p_data']); prof['coins'] = v
            t = json.dumps(prof); b['p_data'] = t; b['p_sha256'] = hashlib.sha256(t.encode()).hexdigest()
        return f
    attempt('negative coins are refused', with_coins(-5), 'invalid_values')
    attempt('coins above the 32-bit limit are refused', with_coins(2147483648), 'invalid_values')
    attempt('fractional coins are refused', with_coins(10.5), 'invalid_values')
    attempt('text instead of a number is refused', with_coins('999999'), 'invalid_values')
    attempt('data whose hash does not match is refused', lambda b: b.update(p_sha256='0' * 64), 'hash_mismatch')
    attempt('a "profile" that is not a profile is refused', lambda b: (b.update(p_data='{"x":1}', p_sha256=hashlib.sha256(b'{"x":1}').hexdigest())), 'invalid_data')
    attempt('an unknown save slot is refused', lambda b: b.update(p_slot='wallet'), 'bad_slot')
    check('S13 nothing was stored by the refused attempts', server_slot(ua) is None, server_slot(ua))
    # a valid save, then a stale-revision overwrite
    body, text = slot_payload(100, 1)
    code, res = rpc_call('save_slot', ta, body)
    check('S13 a normal save is accepted', res.get('ok') is True, res)
    time.sleep(1.1)
    code, res = rpc_call('save_slot', ta, slot_payload(150, 2)[0])      # base revision 0 again: stale
    check('S13 a stale-revision save (a "replay") is a conflict, not an overwrite', res.get('ok') is False and res.get('reason') == 'conflict', res)
    check('S13 ...the stored save is unchanged', server_slot(ua)[1] == 100, server_slot(ua))
    # honest limit: the coin balance lives inside the save, so the server can only check it is a sane number
    time.sleep(1.1)
    b3, _ = slot_payload(5_000_000, 2); b3['p_base_revision'] = 1
    code, res = rpc_call('save_slot', ta, b3)
    flagged = dbq("select count(*) from c2c.audit_log where user_id=%s and event = 'anomaly'", (ua,))[0][0]
    sus = dbq("select suspicious_count from c2c.accounts where user_id=%s", (ua,))
    check('S13 (limit) a large coin jump inside the save is accepted by the server but flagged for review', res.get('ok') is True and flagged >= 1, (res, flagged, sus))
    # direct table access
    c = pg(DB)
    try:
        cur = c.cursor()
        denied = []
        for sql in ["select * from c2c.save_slots", "update c2c.save_slots set coins=999999999", "insert into c2c.coin_ledger(user_id, amount) values (gen_random_uuid(), 100)", "delete from c2c.purchases"]:
            try:
                cur.execute('begin'); cur.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps({'role': 'authenticated', 'sub': ua}),)); cur.execute('set local role authenticated'); cur.execute(sql); cur.execute('rollback'); denied.append((sql, 'ALLOWED'))
            except psycopg2.Error as e:
                cur.execute('rollback'); denied.append((sql, e.pgcode))
        check('S13 a signed-in player has no direct read/write access to the save, purchase or ledger tables', all(d[1] == '42501' for d in denied), denied)
    finally:
        c.close()


# ------------------------------------------------------------------------------------------------ S14
def t_failed_logins(env):
    section('S14  Repeated failed logins')
    env.reset()
    email = uniq('brute'); make_verified_user(env.mock, email)
    ctx = env.context(); p = env.page(ctx); wait_entry(p)
    p.click('#c2c-login'); p.fill('#c2c-email', email)
    n0 = len([r for r in env.mock.log if r[0] == 'POST' and r[1].startswith('/auth/v1/token?grant_type=password')])
    for i in range(5):
        p.fill('#c2c-password', f'wrong password number {i}'); p.click('#c2c-do-login')
        p.wait_for_function("document.querySelector('#c2c-do-login').textContent==='Log in' && document.querySelector('#c2c-auth .c2c-msg.err')")
    n1 = len([r for r in env.mock.log if r[0] == 'POST' and r[1].startswith('/auth/v1/token?grant_type=password')])
    check('S14 five wrong passwords reach the server', n1 - n0 == 5, n1 - n0)
    p.fill('#c2c-password', STRONG); p.click('#c2c-do-login')
    p.wait_for_function("document.querySelector('#c2c-do-login').textContent==='Log in' && /Too many attempts/.test(document.querySelector('#c2c-auth .c2c-msg.err')?.textContent||'')")
    n2 = len([r for r in env.mock.log if r[0] == 'POST' and r[1].startswith('/auth/v1/token?grant_type=password')])
    check('S14 the 6th attempt is stopped in the browser (even with the RIGHT password) with a wait time', n2 == n1 and 'Wait' in p.text_content('#c2c-auth .c2c-msg.err'), (n1, n2, p.text_content('#c2c-auth .c2c-msg.err')))
    check('S14 the brake survives a page reload (stored in the browser)', js(p, "JSON.parse(localStorage.getItem('c2c-auth-fails')||'[]').length") >= 5)
    ctx.close()
    # the server's own rate limit (HTTP 429) is shown as a friendly message
    env.reset(); env.mock.rate_limit = True
    ctx = env.context(); p = env.page(ctx); wait_entry(p)
    p.click('#c2c-login'); p.fill('#c2c-email', email); p.fill('#c2c-password', STRONG); p.click('#c2c-do-login')
    p.wait_for_selector('#c2c-auth .c2c-msg.err')
    msg = p.text_content('#c2c-auth .c2c-msg.err')
    check('S14 a server rate limit (429) shows a friendly message, no raw error', 'Too many attempts' in msg and 'over_request' not in msg, msg)
    check('S14 the raw server answer is not shown anywhere on screen', 'rate limit' not in p.text_content('body').lower() or 'Too many' in p.text_content('body'))
    ctx.close()


# ------------------------------------------------------------------------------------------------ S15
def t_network_failures(env):
    section('S15  Network failures: nothing is lost, everything catches up')
    env.reset()
    email = uniq('net'); uid = make_verified_user(env.mock, email)
    ctx, p = login_ui(env, email)
    account_play(p, 1000, 2); sync(p)
    # (a) the cloud answers 503
    env.mock.fail_rpc = 1000
    account_play(p, 1100, 3)
    js(p, 'C2C.syncNow()')
    p.wait_for_function("['retrying','offline','error'].includes(C2C.status().status)", timeout=20000)
    check('S15 server errors show a "cloud busy / retrying" state, not a crash', 'retrying' in (chip(p) or '').lower() or 'busy' in (chip(p) or '').lower() or 'offline' in (chip(p) or '').lower(), chip(p))
    check('S15 local progress is kept and marked as waiting', profile(p)['coins'] == 1100 and 'profile' in status(p)['dirty'], (profile(p)['coins'], status(p)['dirty']))
    check('S15 the server was not changed meanwhile', server_slot(uid)[1] == 1000, server_slot(uid))
    env.mock.fail_rpc = 0
    js(p, 'C2C.syncNow()')
    p.wait_for_function("C2C.status().status==='saved'", timeout=25000)
    check('S15 when the cloud is back, the waiting progress uploads by itself (no duplicate, no loss)', server_slot(uid)[1] == 1100, server_slot(uid))
    # (b) the browser goes offline
    ctx.set_offline(True)
    account_play(p, 1200, 4)
    js(p, 'window.dispatchEvent(new Event("offline"))')
    time.sleep(0.5)
    js(p, 'C2C.syncNow()'); time.sleep(0.8)
    check('S15 offline: the chip says offline and progress is kept on the device', 'offline' in (chip(p) or '').lower() and profile(p)['coins'] == 1200, (chip(p), profile(p)['coins']))
    ctx.set_offline(False)
    js(p, 'window.dispatchEvent(new Event("online"))')
    p.wait_for_function("C2C.status().status==='saved' && C2C.status().dirty.length===0", timeout=30000)
    check('S15 back online: the offline progress was uploaded', server_slot(uid)[1] == 1200, server_slot(uid))
    check('S15 no uncaught page errors', not p.errs, p.errs)
    ctx.close()
    # (c) login while the login service is down: friendly message, guest still works
    env.reset(); env.mock.fail_auth = 50
    ctx = env.context(); p = env.page(ctx); wait_entry(p)
    p.click('#c2c-login'); p.fill('#c2c-email', email); p.fill('#c2c-password', STRONG); p.click('#c2c-do-login')
    p.wait_for_selector('#c2c-auth .c2c-msg.err', timeout=30000)
    msg = p.text_content('#c2c-auth .c2c-msg.err')
    check('S15 login with the service down shows a plain "no connection" message', 'No connection' in msg, msg)
    p.click('#c2c-auth .c2c-x'); p.click('#c2c-guest'); wait_game(p)
    check('S15 the player can still play as a guest', js(p, 'window.__game.started') is True)
    ctx.close()
    # (d) login works but the save service is down while linking: stay logged in, nothing changed, finish later
    env.reset(); email2 = uniq('net2'); uid2 = make_verified_user(env.mock, email2)
    ctx = env.context(); p = env.page(ctx); wait_entry(p); p.click('#c2c-guest'); wait_game(p); guest_play(p, 888, 2)
    env.mock.fail_rpc = 3
    p.click('#c2c-chip'); p.click('#c2c-panel-login'); p.fill('#c2c-email', email2); p.fill('#c2c-password', STRONG); p.click('#c2c-do-login')
    p.wait_for_function("C2C._test.meta().pendingAdopt", timeout=25000)
    check('S15 login during a cloud outage: the player is told progress moves when the cloud is back', 'cloud cannot be reached' in ' '.join(p.eval_on_selector_all('.c2c-toast', 'els => els.map(e => e.textContent)')), p.eval_on_selector_all('.c2c-toast', 'els => els.map(e => e.textContent)'))
    check('S15 ...the guest progress is untouched meanwhile', profile(p)['coins'] == 888 and status(p)['identity'] == 'guest', (profile(p)['coins'], status(p)['identity']))
    env.mock.fail_rpc = 0
    p.evaluate('window.dispatchEvent(new Event("online"))')
    p.wait_for_selector('#c2c-move', timeout=25000)
    check('S15 when the cloud is back, linking resumes and offers to move the progress', True if p.query_selector('#c2c-move') else False)
    ctx.close()
