"""Sessions, second device, guest progress, other players' data, protected values, network failures (all signed in with Google)."""
import json, re, time
from lib import *
from common import *


# ------------------------------------------------------------------------------------------------ S07
def t_refresh_session(env):
    section('G04  Session refresh and token rotation')
    env.reset(); env.mock.expires_in = 3
    email = uniq('refresh')
    ctx, p = login_ui(env, email)
    tok1 = js(p, "JSON.parse(localStorage.getItem('c2c-auth')).refresh_token")
    time.sleep(4.5)                                   # the access token is now past its end of life
    env.mock.log.clear()
    b0 = js(p, 'window.__boot')
    p.reload(); wait_game(p, b0 + 1)
    time.sleep(1.0)
    tok2 = js(p, "JSON.parse(localStorage.getItem('c2c-auth')).refresh_token")
    refreshed = [r for r in env.mock.log if r[1].startswith('/auth/v1/token?grant_type=refresh_token')]
    check('G04 an expired access token is renewed with the refresh token after a reload', len(refreshed) >= 1, env.mock.log)
    check('G04 the refresh token was rotated (a new one is stored)', bool(tok1) and bool(tok2) and tok1 != tok2, (tok1, tok2))
    check('G04 the player is still logged in without doing anything', status(p)['identity'].startswith('user:') and 'sign in again' not in (chip(p) or '').lower(), (status(p)['identity'], chip(p)))
    # the in-page timer also keeps the session alive while playing: the access token is replaced within the tick
    time.sleep(3.5)
    p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    res = js(p, "C2C._test.session() && C2C._test.session().expires_at")
    check('G04 the session object keeps a valid expiry', bool(res) and res * 1000 > 0, res)
    check('G04 no uncaught page errors', not p.errs, p.errs)
    ctx.close()
    env.mock.expires_in = 3600


# ------------------------------------------------------------------------------------------------ S08
def t_revoke_session(env):
    section('G05  A revoked login stops saving, keeps local progress, and recovers after Continue with Google')
    env.reset()
    email = uniq('revoke')
    ctx, p = login_ui(env, email)
    uid = uid_of(email)
    account_play(p, 1000, 2); sync(p)
    rev1 = server_slot(uid)[0]
    env.mock.q("delete from auth.sessions where user_id=%s", (uid,))         # the server revokes it (e.g. "sign out everywhere" from another device)
    account_play(p, 1500, 3)
    js(p, 'C2C.syncNow()')
    p.wait_for_function("C2C.status().status==='signin'", timeout=20000)
    check('G05 after revocation the chip asks to sign in again', 'sign in again' in (chip(p) or '').lower(), chip(p))
    p.wait_for_selector('#c2c-banner')
    btxt = p.text_content('#c2c-banner')
    check('G05 a banner explains the login ended, says progress is safe, and offers Continue with Google', 'safe on this device' in btxt and 'Continue with Google' in btxt, btxt)
    check('G05 the server did NOT accept anything after revocation', server_slot(uid)[0] == rev1 and server_slot(uid)[1] == 1000, server_slot(uid))
    check('G05 progress on this device is intact', profile(p)['coins'] == 1500, profile(p)['coins'])
    check('G05 the unsaved change is remembered (waiting to upload)', 'profile' in status(p)['dirty'], status(p)['dirty'])
    # sign in again from the banner: a window with the Google button (and nothing else)
    p.click('#c2c-banner .btn.go')
    p.wait_for_selector('#c2c-google-2')
    check('G05 the window offers Continue with Google only (no e-mail, no password)', p.query_selector('.c2c-card input') is None, p.text_content('.c2c-card')[:200])
    google_as(env, email)
    p.click('#c2c-google-2')
    wait_js(p, "window.C2C && C2C.status().status==='saved' && C2C.status().dirty.length===0", 40)
    check('G05 after signing in again the waiting progress is uploaded', server_slot(uid)[1] == 1500, server_slot(uid))
    check('G05 same account, no new empty account was created', status(p)['identity'] == 'user:' + uid and users_with(email) == 1, status(p)['identity'])
    ctx.close()


# ------------------------------------------------------------------------------------------------ S04 / S09
def t_second_device_and_conflict(env):
    section('S04  Another device gets the cloud progress; two devices never overwrite each other silently')
    env.reset()
    email = uniq('dev')
    ctxA, A = login_ui(env, email)
    uid = uid_of(email)
    account_play(A, 777, 4, 'Device A Club'); sync(A)
    ctxB, B = login_ui(env, email)
    pb = profile(B)
    check('S04 device B (empty browser) loads the progress saved by device A', bool(pb) and pb['coins'] == 777 and pb['team']['city'] == 'Device A Club', pb and (pb['coins'], pb['team']))
    check('S04 same account id on both devices', status(A)['identity'] == status(B)['identity'] == 'user:' + uid)
    check('S04 no second (empty) cloud save was created', dbq("select count(*) from c2c.save_slots where user_id=%s and slot='profile'", (uid,))[0][0] == 1)
    # both play on, A saves first
    account_play(A, 900, 5, 'Device A Club'); sync(A)
    rev_a = server_slot(uid)[0]
    account_play(B, 800, 5, 'Device B Club')
    js(B, 'C2C.syncNow()')
    B.wait_for_function("C2C.status().status==='conflict'", timeout=20000)
    check('S04 device B is told about the conflict instead of overwriting', 'choose a version' in (chip(B) or '').lower(), chip(B))
    check('S04 the cloud still holds device A\'s newer progress (nothing was overwritten)', server_slot(uid)[0] == rev_a and server_slot(uid)[1] == 900, server_slot(uid))
    B.wait_for_selector('#c2c-banner'); B.click('#c2c-banner .btn.go')
    B.wait_for_selector('#c2c-conflict-go')
    # default is "this device": keep device B's version, the cloud one stays in the history
    B.click('#c2c-conflict-go')
    B.wait_for_function("C2C.status().status==='saved'", timeout=25000)
    check('S04 after choosing, device B\'s version is saved', server_slot(uid)[1] == 800, server_slot(uid))
    hist = dbq("select coins, reason from c2c.save_history where user_id=%s and slot='profile' order by revision", (uid,))
    check('S04 device A\'s version is kept in the history (nothing deleted)', any(h[0] == 900 for h in hist), hist)
    ctxA.close(); ctxB.close()


def t_newer_cloud_loads_older_local_never_wins(env):
    section('S06  Newer cloud progress is loaded; an older device copy never silently replaces it')
    env.reset()
    email = uniq('newer')
    ctxA, A = login_ui(env, email)
    uid = uid_of(email)
    account_play(A, 500, 1, 'Newer FC'); sync(A)
    ctxB, B = login_ui(env, email)                       # device B is in sync at 500 coins, then A moves on
    account_play(A, 3000, 12, 'Newer FC'); sync(A)
    rev = server_slot(uid)
    check('S06 the cloud now holds the newer progress (3000 coins)', rev[1] == 3000, rev)
    # B has not changed anything: when it next opens, the newer cloud progress is loaded (it does not upload its old 500)
    b0 = js(B, 'window.__boot')
    B.reload(); wait_game(B, b0 + 1)
    B.wait_for_function("window.__game.readProfile() && window.__game.readProfile().coins === 3000", timeout=25000)
    check('S06 device B loaded the newer cloud progress by itself (3000 coins)', profile(B)['coins'] == 3000, profile(B)['coins'])
    check('S06 the cloud save was not replaced by the older copy', server_slot(uid)[1] == 3000 and server_slot(uid)[0] == rev[0], server_slot(uid))
    snaps = js(B, 'C2C._test.snapshots()')
    check('S06 the older device copy was kept as a recovery copy before it was replaced', any(s.get('kind') == 'before-cloud-download' for s in snaps), [s.get('kind') for s in snaps])
    ctxA.close(); ctxB.close()


# ------------------------------------------------------------------------------------------------ S05 / S11  guest progress
def t_guest_transfer_move(env):
    section('S05  Guest progress moved into a new Google account (with an interrupted upload)')
    env.reset()
    email = uniq('move')
    ctx, p = start_guest(env, 1234, 3)
    google_from_panel(env, p, email)
    wait_sel(p, '#c2c-move')
    check('S05 the player is asked whether to bring the guest progress', 'Bring your guest progress' in p.text_content('.c2c-card'), p.text_content('.c2c-card')[:120])
    # the connection drops right after the move: every cloud call fails until the test lets it recover
    env.mock.fail_rpc = 100000
    b0 = js(p, 'window.__boot')
    p.click('#c2c-move')
    p.wait_for_function("window.__boot>=%d && document.getElementById('menu').dataset.ready==='1'" % (b0 + 1), timeout=25000)
    uid = uid_of(email)
    check('S05 after the move this browser still holds the guest progress (coins 1234)', profile(p)['coins'] == 1234, profile(p)['coins'])
    js(p, 'C2C.syncNow()'); time.sleep(1.2)
    st = status(p)
    check('S05 with the connection down the progress is NOT lost: still on this device and marked as waiting', profile(p)['coins'] == 1234 and 'profile' in st['dirty'], (profile(p)['coins'], st['dirty']))
    ids = js(p, 'C2C._test.identities()')
    check('S05 the guest copy is still kept in the safe store while the transfer is unconfirmed', any(i['id'] == 'guest' and not i.get('transferredTo') for i in ids), [(i['id'], i.get('transferredTo')) for i in ids])
    check('S05 the transfer is recorded as in progress', status(p)['transfer'] is not None, status(p)['transfer'])
    env.mock.fail_rpc = 0
    js(p, 'C2C.syncNow()')
    p.wait_for_function("C2C.status().transfer === null && C2C.status().status==='saved'", timeout=40000)
    srv = server_slot(uid)
    check('S05 once the connection is back the server holds the guest progress (1234 coins)', bool(srv) and srv[1] == 1234, srv)
    ids = js(p, 'C2C._test.identities()')
    check('S05 only now is the guest copy marked as transferred (kept, not deleted)', any(i['id'] == 'guest' and i.get('transferredTo') == uid for i in ids), [(i['id'], i.get('transferredTo')) for i in ids])
    check('S05 no uncaught page errors', not p.errs, p.errs)
    ctx.close()


def t_guest_transfer_fresh_and_cancel(env):
    section('S05  "Start fresh" and "Cancel" never delete the guest progress')
    env.reset()
    email = uniq('fresh')
    ctx, p = start_guest(env, 4242, 8)
    google_from_panel(env, p, email)
    wait_sel(p, '#c2c-fresh')
    b0 = js(p, 'window.__boot')
    p.click('#c2c-fresh')
    p.wait_for_function("window.__boot>=%d && document.getElementById('menu').dataset.ready==='1'" % (b0 + 1), timeout=25000)
    uid = uid_of(email)
    st = status(p)
    check('S05 "Start fresh": the account starts empty, the guest progress is not uploaded', st['identity'] == 'user:' + uid and server_slot(uid) is None, (st['identity'], server_slot(uid)))
    ids = js(p, 'C2C._test.identities()')
    check('S05 "Start fresh": the guest progress is still kept on this device', any(i['id'] == 'guest' and i['slots'].get('profile') and '4242' in i['slots']['profile'] for i in ids), [(i['id']) for i in ids])
    # sign out: the guest progress comes back
    b1 = js(p, 'window.__boot')
    p.click('#c2c-chip'); p.click('#c2c-signout'); p.click('#c2c-yes')
    wait_identity(p, 'guest', min_boot=b1 + 1)
    pr = profile(p)
    check('S05 after signing out, the guest progress (4242 coins) is back', bool(pr) and pr['coins'] == 4242, pr and pr['coins'])
    ctx.close()
    # cancel
    env.reset(); email = uniq('cancel')
    ctx, p = start_guest(env, 999, 2)
    google_from_panel(env, p, email)
    wait_sel(p, '#c2c-move')
    p.click('.c2c-card .btn:has-text("Cancel")')
    time.sleep(1.0)
    check('S05 "Cancel": still the same guest, progress untouched', profile(p)['coins'] == 999 and status(p)['identity'] == 'guest', (profile(p)['coins'], status(p)['identity']))
    check('S05 "Cancel": the login that was started is ended (no session kept)', js(p, 'C2C._test.session()') is None)
    ctx.close()


def t_guest_transfer_conflict(env):
    section('S05  Existing Google account + guest progress: the player chooses, nothing is lost')
    env.reset()
    email = uniq('merge')
    ctxA, A = login_ui(env, email)
    uid = uid_of(email)
    account_play(A, 5000, 20, 'Cloud Club'); sync(A)
    ctx, p = start_guest(env, 321, 2)
    google_from_panel(env, p, email)
    wait_sel(p, '#c2c-merge-go')
    check('S05 signing in to an account that has progress never creates an empty one: the player sees both versions', 'Choose what to keep' in p.text_content('.c2c-card'), p.text_content('.c2c-card')[:100])
    check('S05 both versions are shown', 'Cloud Club' in p.text_content('.c2c-card') and 'Guest Hawks' in p.text_content('.c2c-card'), p.text_content('.c2c-card')[:400])
    check('S05 nothing was replaced before the player chose', server_slot(uid)[1] == 5000 and profile(p)['coins'] == 321, (server_slot(uid), profile(p)['coins']))
    # pick the cloud version (the default favours the one with more games = cloud)
    b0 = js(p, 'window.__boot')
    p.click('#c2c-merge-go')
    p.wait_for_function("window.__boot>=%d && document.getElementById('menu').dataset.ready==='1'" % (b0 + 1), timeout=25000)
    check('S05 choosing the account version loads the cloud progress (5000 coins)', profile(p)['coins'] == 5000, profile(p)['coins'])
    ids = js(p, 'C2C._test.identities()')
    check('S05 the guest version is kept aside (not deleted)', any(i['id'] == 'guest' for i in ids), [i['id'] for i in ids])
    check('S05 the server still holds the account progress (5000), unchanged', server_slot(uid)[1] == 5000, server_slot(uid))
    ctx.close(); ctxA.close()
    # now the other choice: the guest version wins on purpose, the cloud one is kept in history
    env.reset(); email = uniq('merge2')
    ctxA, A = login_ui(env, email); uid = uid_of(email)
    account_play(A, 5000, 20, 'Cloud Club'); sync(A)
    ctx, p = start_guest(env, 321, 2)
    google_from_panel(env, p, email)
    wait_sel(p, '#c2c-merge-go')
    p.click('#c2c-m-profile-local')
    b0 = js(p, 'window.__boot')
    p.click('#c2c-merge-go')
    p.wait_for_function("window.__boot>=%d && document.getElementById('menu').dataset.ready==='1'" % (b0 + 1), timeout=25000)
    p.wait_for_function("C2C.status().status==='saved'", timeout=25000)
    hist = dbq("select coins, reason from c2c.save_history where user_id=%s and slot='profile'", (uid,))
    check('S05 choosing the guest version replaces the cloud version on purpose, and the cloud version stays in history', server_slot(uid)[1] == 321 and any(h[0] == 5000 for h in hist), (server_slot(uid), hist))
    ctx.close(); ctxA.close()


# ------------------------------------------------------------------------------------------------ S12 / S13
def t_other_players_data(env):
    section('S08  A player cannot reach another player\'s data')
    env.reset()
    ea, eb = uniq('alice'), uniq('bob')
    ua, ub = make_verified_user(env.mock, ea), make_verified_user(env.mock, eb)
    ta, _ = bearer_for(env.mock, ua); tb, _ = bearer_for(env.mock, ub)
    body, text = slot_payload(111, 3, 'Alice FC')
    code, res = rpc_call('save_slot', ta, body)
    check('S08 Alice can save her own progress', code == 200 and res.get('ok') is True, (code, res))
    code, res = rpc_call('load_slots', tb, {'p_slots': None, 'p_include_data': True})
    check('S08 Bob\'s load_slots returns none of Alice\'s data', code == 200 and res == [], (code, res))
    code, res = rpc_call('load_slots', ta, {'p_slots': None, 'p_include_data': True})
    check('S08 Alice\'s load_slots returns her data', code == 200 and len(res) == 1 and res[0]['slot'] == 'profile', (code, str(res)[:200]))
    b2, _ = slot_payload(222, 4, 'Alice FC'); b2['p_base_revision'] = 1
    time.sleep(1.1)
    code, res = rpc_call('save_slot', ta, b2)
    check('S08 Alice\'s second save works (a history row is created)', code == 200 and res.get('ok') is True, (code, res))
    hist_id = dbq("select id from c2c.save_history where user_id=%s order by id desc limit 1", (ua,))[0][0]
    code, res = rpc_call('list_save_history', tb, {'p_slot': 'profile', 'p_limit': 20})
    check('S08 Bob cannot list Alice\'s history', code == 200 and res == [], (code, res))
    code, res = rpc_call('restore_save_from_history', tb, {'p_id': hist_id, 'p_base_revision': 0})
    check('S08 Bob cannot restore from Alice\'s history', not (isinstance(res, dict) and res.get('ok') is True), (code, res))
    check('S08 ...and Alice\'s save was not changed by that attempt', server_slot(ua)[1] == 222 and server_slot(ub) is None, (server_slot(ua), server_slot(ub)))
    code, res = rpc_call('my_purchases', tb, {})
    check('S08 Bob sees only his own purchases (none)', code == 200 and (res.get('purchases') in ([], None) if isinstance(res, dict) else res in ([], None)), (code, res))
    sig = dbq("select p.proname, pg_get_function_arguments(p.oid) from pg_proc p join pg_namespace n on n.oid=p.pronamespace where n.nspname='public' and p.proname in ('save_slot','load_slots','list_save_history','restore_save_from_history','my_purchases','touch_account','get_client_policy')")
    check('S08 none of the callable functions takes a user id argument', not [s for s in sig if re.search(r'user|uid|owner', s[1], re.I)], sig)
    # not signed in (public key only)
    for fn, args in [('load_slots', {'p_slots': None, 'p_include_data': True}), ('save_slot', body), ('my_purchases', {}), ('list_save_history', {'p_slot': 'profile', 'p_limit': 5})]:
        code, res = rpc_call(fn, None, args)
        check(f'S08 {fn} refuses a caller with only the public key', code in (401, 403) and not (isinstance(res, dict) and res.get('ok')), (code, str(res)[:150]))
    # a service-role-only function cannot be called by a signed-in player
    code, res = rpc_call('c2c_admin_record_purchase', ta, {'p_user_id': ua, 'p_product_id': 'coins_x', 'p_provider': 'test', 'p_provider_txn_id': 'x1', 'p_coins': 99999})
    check('S08 a player cannot record a purchase (admin function refused)', code in (401, 403) and not (isinstance(res, dict) and res.get('ok')), (code, str(res)[:200]))
    check('S08 ...no coin ledger line was created', dbq("select count(*) from c2c.coin_ledger where user_id=%s", (ua,))[0][0] == 0)
    code, res = rpc_call('c2c_admin_refund_purchase', ta, {'p_provider': 'test', 'p_provider_txn_id': 'x1'})
    check('S08 a player cannot refund a purchase', code in (401, 403, 400) and not (isinstance(res, dict) and res.get('ok')), (code, str(res)[:200]))


def t_server_refuses_accounts_without_google(env):
    section('G06  The save server only answers accounts that have a Google login')
    env.reset()
    em = uniq('mailonly'); um = make_verified_user(env.mock, em, provider='email')
    tm, _ = bearer_for(env.mock, um)
    body, text = slot_payload(111, 3, 'Mail FC')
    calls = [('save_slot', body), ('load_slots', {'p_slots': None, 'p_include_data': True}), ('list_save_history', {'p_slot': 'profile', 'p_limit': 5}),
             ('my_purchases', {}), ('touch_account', {'p_display_name': None, 'p_guest_linked': False}), ('get_client_policy', {}),
             ('restore_save_from_history', {'p_id': 1, 'p_base_revision': 0})]
    for fn, args in calls:
        code, res = rpc_call(fn, tm, args)
        check(f'G06 {fn}: a login with no Google account is refused, with the hint the game understands', code in (401, 403) and isinstance(res, dict) and res.get('hint') == 'google_required' and not res.get('ok'), (code, str(res)[:200]))
    check('G06 ...nothing was stored for it', server_slot(um) is None and dbq("select count(*) from c2c.accounts where user_id=%s", (um,))[0][0] == 0)
    # the same login works as soon as a Google account is linked to it (what Supabase does when the same address signs in with Google)
    env.mock.q("insert into auth.identities (user_id, provider, provider_id, identity_data) values (%s, 'google', %s, '{}'::jsonb)", (um, 'google-' + um))
    code, res = rpc_call('save_slot', tm, body)
    check('G06 after a Google account is linked, the very same login saves normally', code == 200 and res.get('ok') is True, (code, res))
    # an anonymous (guest) Supabase session is refused too, even if anonymous sign-ins were ever switched on
    ua = env.mock.create_user(uniq('anon'), None, confirmed=True, provider='anonymous')
    env.mock.q("delete from auth.identities where user_id=%s", (ua,))
    ta, _ = bearer_for(env.mock, ua)
    code, res = rpc_call('save_slot', ta, slot_payload(5, 1, 'Anon')[0])
    check('G06 a login with no identity at all (anonymous) is refused', code in (401, 403) and not (isinstance(res, dict) and res.get('ok')), (code, str(res)[:200]))


def t_protected_values(env):
    section('S08  Tampering with coins and purchases through manipulated requests')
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
        check(f'S08 {label}', ok, (code, str(res)[:200]))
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
    check('S08 nothing was stored by the refused attempts', server_slot(ua) is None, server_slot(ua))
    # a valid save, then a stale-revision overwrite
    body, text = slot_payload(100, 1)
    code, res = rpc_call('save_slot', ta, body)
    check('S08 a normal save is accepted', res.get('ok') is True, res)
    time.sleep(1.1)
    code, res = rpc_call('save_slot', ta, slot_payload(150, 2)[0])      # base revision 0 again: stale
    check('S08 a stale-revision save (a "replay") is a conflict, not an overwrite', res.get('ok') is False and res.get('reason') == 'conflict', res)
    check('S08 ...the stored save is unchanged', server_slot(ua)[1] == 100, server_slot(ua))
    # honest limit: the coin balance lives inside the save, so the server can only check it is a sane number
    time.sleep(1.1)
    b3, _ = slot_payload(5_000_000, 2); b3['p_base_revision'] = 1
    code, res = rpc_call('save_slot', ta, b3)
    flagged = dbq("select count(*) from c2c.audit_log where user_id=%s and event = 'anomaly'", (ua,))[0][0]
    sus = dbq("select suspicious_count from c2c.accounts where user_id=%s", (ua,))
    check('S08 (limit) a large coin jump inside the save is accepted by the server but flagged for review', res.get('ok') is True and flagged >= 1, (res, flagged, sus))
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
        check('S08 a signed-in player has no direct read/write access to the save, purchase or ledger tables', all(d[1] == '42501' for d in denied), denied)
    finally:
        c.close()


# ------------------------------------------------------------------------------------------------ S09  network
def t_network_failures(env):
    section('S09  Network failures: nothing is lost, everything catches up')
    env.reset()
    email = uniq('net')
    ctx, p = login_ui(env, email)
    uid = uid_of(email)
    account_play(p, 1000, 2); sync(p)
    # (a) the cloud answers 503
    env.mock.fail_rpc = 1000
    account_play(p, 1100, 3)
    js(p, 'C2C.syncNow()')
    p.wait_for_function("['retrying','offline','error'].includes(C2C.status().status)", timeout=20000)
    check('S09 server errors show a "cloud busy / retrying" state, not a crash', any(w in (chip(p) or '').lower() for w in ('retrying', 'busy', 'offline')), chip(p))
    check('S09 local progress is kept and marked as waiting', profile(p)['coins'] == 1100 and 'profile' in status(p)['dirty'], (profile(p)['coins'], status(p)['dirty']))
    check('S09 the server was not changed meanwhile', server_slot(uid)[1] == 1000, server_slot(uid))
    env.mock.fail_rpc = 0
    js(p, 'C2C.syncNow()')
    p.wait_for_function("C2C.status().status==='saved'", timeout=25000)
    check('S09 when the cloud is back, the waiting progress uploads by itself (no duplicate, no loss)', server_slot(uid)[1] == 1100, server_slot(uid))
    # (b) the browser goes offline
    ctx.set_offline(True)
    account_play(p, 1200, 4)
    js(p, 'window.dispatchEvent(new Event("offline"))')
    time.sleep(0.5)
    js(p, 'C2C.syncNow()'); time.sleep(0.8)
    check('S09 offline: the chip says offline and progress is kept on the device', 'offline' in (chip(p) or '').lower() and profile(p)['coins'] == 1200, (chip(p), profile(p)['coins']))
    ctx.set_offline(False)
    js(p, 'window.dispatchEvent(new Event("online"))')
    p.wait_for_function("C2C.status().status==='saved' && C2C.status().dirty.length===0", timeout=30000)
    check('S09 back online: the offline progress was uploaded', server_slot(uid)[1] == 1200, server_slot(uid))
    check('S09 no uncaught page errors', not p.errs, p.errs)
    ctx.close()
    # (c) Continue with Google while the device is offline: the player stays in the game, with a plain message
    env.reset()
    ctx = env.context(); p = env.page(ctx); wait_entry(p)
    ctx.set_offline(True)
    js(p, 'window.dispatchEvent(new Event("offline"))')
    env.mock.log.clear()
    p.click('#c2c-google')
    p.wait_for_selector('#c2c-entry .c2c-msg.err')
    msg = p.text_content('#c2c-entry .c2c-msg.err')
    check('S09 offline: "Continue with Google" says there is no connection and does NOT leave the game', 'no internet connection' in msg.lower() and p.query_selector('#c2c-entry') is not None and '/harness.html' in p.url, (msg, p.url))
    ctx.set_offline(False)
    p.click('#c2c-guest'); wait_game(p)
    check('S09 the player can still play as a guest', js(p, 'window.__game.started') is True)
    ctx.close()
    # (c2) online, but the sign-in service cannot be reached
    env.reset()
    ctx = env.context()
    ctx.route(SB + '/**', lambda r: r.abort())
    p = env.page(ctx); wait_entry(p)
    p.click('#c2c-google')
    p.wait_for_selector('#c2c-entry .c2c-msg.err')
    msg = p.text_content('#c2c-entry .c2c-msg.err')
    check('S09 sign-in service unreachable: a plain message, the page is not left', 'cannot be reached' in msg and '/harness.html' in p.url, (msg, p.url))
    check('S09 ...and no sign-in was started', not [r for r in env.mock.log if r[1].startswith('/auth/v1/authorize')], env.mock.log)
    ctx.unroute(SB + '/**')
    p.click('#c2c-guest'); wait_game(p)
    check('S09 guest play works', js(p, 'window.__game.started') is True)
    ctx.close()
    # (d) sign-in works but the save service is down while linking: stay signed in, nothing changed, finish later
    env.reset(); email2 = uniq('net2')
    ctx, p = start_guest(env, 888, 2)
    env.mock.fail_rpc = 3
    google_from_panel(env, p, email2)
    wait_js(p, "window.C2C && C2C._test.meta().pendingAdopt", 40)
    toasts = ' '.join(p.eval_on_selector_all('.c2c-toast', 'els => els.map(e => e.textContent)'))
    check('S09 sign-in during a cloud outage: the player is told progress moves when the cloud is back', 'cloud cannot be reached' in toasts, toasts)
    check('S09 ...the guest progress is untouched meanwhile', profile(p)['coins'] == 888 and status(p)['identity'] == 'guest', (profile(p)['coins'], status(p)['identity']))
    env.mock.fail_rpc = 0
    p.evaluate('window.dispatchEvent(new Event("online"))')
    p.wait_for_selector('#c2c-move', timeout=25000)
    check('S09 when the cloud is back, linking resumes and offers to move the progress', True if p.query_selector('#c2c-move') else False)
    ctx.close()
