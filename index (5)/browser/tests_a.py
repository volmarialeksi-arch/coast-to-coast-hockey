"""Entry screen, guest, new Google player, existing player, closing and returning, sign out and back in, Google denied / not configured."""
import re, time
from urllib.parse import quote
from lib import *
from common import *


def t_entry_screen_google_and_guest(env):
    section('S10  Entry screen: only Google and Guest')
    env.reset()
    ctx = env.context(); p = env.page(ctx)
    wait_entry(p)
    labels = [re.sub(r'\s+', ' ', b).strip() for b in p.eval_on_selector_all('#c2c-entry .fz-pick', 'els => els.map(e => e.textContent)')]
    text = p.text_content('#c2c-entry')
    check('entry screen shows "Continue with Google"', any('Continue with Google' in b for b in labels), labels)
    check('entry screen shows "Continue as Guest"', any('Continue as Guest' in b for b in labels), labels)
    check('exactly two big sign-in choices', len(labels) == 2, labels)
    check('no text box at all on the first screen (no e-mail or password field)', p.query_selector('#c2c-entry input') is None and p.query_selector('input[type=password]') is None and p.query_selector('input[type=email]') is None)
    gone = [s for s in ['#c2c-login', '#c2c-entry-login', '#c2c-entry-signup', '#c2c-entry-forgot', '#c2c-email', '#c2c-password'] if p.query_selector(s)]
    check('the old e-mail / password buttons and fields do not exist', not gone, gone)
    banned = re.findall(r'continue with email|log in|create account|forgot|password|apple|facebook|microsoft|twitter|github|discord|linkedin|amazon|yahoo|phone|sms|magic link', text, re.I)
    check('no other way to sign in is mentioned on the entry screen', not banned, banned)
    check('Google is enabled when the server says Google is on', not p.is_disabled('#c2c-google'), text_of(p, '#c2c-google'))
    look = p.eval_on_selector('#c2c-google .c2c-gface', "e => { const s = getComputedStyle(e); return { bg: s.backgroundColor, fg: s.color, h: e.getBoundingClientRect().height, mark: !!e.querySelector('.c2c-gbadge, img.c2c-gmark'), label: e.textContent.trim() }; }")
    check('the Google button is a white button with dark text, a "G" mark and the words "Continue with Google"',
          look['bg'] == 'rgb(255, 255, 255)' and look['fg'] == 'rgb(31, 31, 31)' and look['mark'] and look['label'].endswith('Continue with Google') and look['h'] >= 44, look)
    check('game has not started yet (the player chooses first)', js(p, 'window.__game.started') is False)
    try:
        p.screenshot(path=str(SHOT_DIR / 'entry_screen_harness.png'))
    except Exception:
        pass
    check('no uncaught page errors', not p.errs, p.errs)
    ctx.close()


def t_guest_works(env):
    section('S10  Guest mode keeps working')
    env.reset()
    ctx = env.context(); p = env.page(ctx)
    wait_entry(p)
    p.click('#c2c-guest')
    wait_game(p)
    check('guest: game starts', js(p, 'window.__game.started') is True)
    p.wait_for_selector('#c2c-chip')
    check('guest: chip says Guest', (chip(p) or '').lower() == 'guest', chip(p))
    check('guest: no request to any login endpoint', not [r for r in env.mock.log if r[1].startswith(('/auth/v1/token', '/auth/v1/signup', '/auth/v1/authorize'))], env.mock.log[-6:])
    guest_play(p, 4321, 5)
    p.reload(); wait_game(p, 2)
    pr = profile(p)
    check('guest: progress survives a reload', pr and pr['coins'] == 4321 and pr['record']['gp'] == 5, pr and pr.get('coins'))
    check('guest: entry screen is not shown again', p.query_selector('#c2c-entry') is None)
    st = status(p)
    check('guest: identity is "guest"', st['identity'] == 'guest', st['identity'])
    p.click('#c2c-chip'); p.wait_for_selector('#c2c-panel-google')
    check('guest: the account window offers Continue with Google and nothing else to log in with',
          p.query_selector('#c2c-panel-login') is None and p.query_selector('#c2c-panel-signup') is None and p.query_selector('.c2c-card input') is None)
    check('guest: no uncaught page errors', not p.errs, p.errs)
    ctx.close()


# ------------------------------------------------------------------------------------------------ S01
def t_google_new_player(env):
    section('S01  A new player registers with Google (no password anywhere)')
    env.reset()
    email = uniq('newgoogle')
    ctx = env.context(); p = env.page(ctx); wait_entry(p)
    check('S01 the Google button is enabled when the Supabase project says Google is on', not p.is_disabled('#c2c-google'))
    env.mock.log.clear()
    sign_in_entry(env, p, email, 'Brand New')
    wait_account(p)
    full = [u for m, u in p.reqs if '/auth/v1/authorize' in u]
    check('S01 the browser went to the Supabase authorize endpoint for provider=google', bool(full) and 'provider=google' in full[0], full[:1])
    check('S01 the request uses PKCE (code_challenge, S256)', bool(full) and 'code_challenge=' in full[0] and 'code_challenge_method=s256' in full[0].lower(), full[:1])
    check('S01 redirect_to is the game page on the approved origin', bool(full) and 'redirect_to=' + quote(SITE, safe='') in full[0], full[:1])
    check('S01 only basic sign-in data is asked for: no gmail, drive, contacts or calendar', bool(full) and not re.search(r'gmail|drive|contacts|calendar|googleapis', full[0], re.I), full[:1])
    uid = uid_of(email)
    st = status(p)
    check('S01 the game runs in the new account and the sign-in method is Google', st['identity'] == 'user:' + uid and st['method'] == 'Google', st)
    check('S01 exactly one account exists for this address', users_with(email) == 1, users_with(email))
    check('S01 the account has a Google login and nothing else (no e-mail / password login)', providers_of(uid) == ['google'], providers_of(uid))
    check('S01 the account holds no password', dbq("select encrypted_password is null from auth.users where id=%s", (uid,))[0][0] is True)
    check('S01 the address bar is clean (no ?code=, no tokens)', 'code=' not in p.url and 'access_token' not in p.url and 'refresh_token' not in p.url, p.url)
    bad = [r for r in env.mock.log if r[1].startswith(('/auth/v1/signup', '/auth/v1/recover', '/auth/v1/resend', '/auth/v1/verify', '/auth/v1/otp', '/auth/v1/token?grant_type=password')) or (r[0] == 'PUT' and r[1].startswith('/auth/v1/user'))]
    check('S01 not a single e-mail or password request was made', not bad, bad)
    account_play(p, 2468, 3, 'Brand New FC'); sync(p)
    row = server_slot(uid)
    check('S01 the new player\'s progress is saved to the cloud', bool(row) and row[1] == 2468, row)
    check('S01 only the public key was ever used (the service key never reached the server from the browser)', env.mock.apikeys_seen <= {ANON_KEY} and not env.mock.service_key_seen, (len(env.mock.apikeys_seen), env.mock.service_key_seen))
    check('S01 no uncaught page errors', not p.errs, p.errs)
    ctx.close()


# ------------------------------------------------------------------------------------------------ S02
def t_google_existing_player(env):
    section('S02  An existing player signs in with Google: same account, no duplicate, cloud progress loads')
    env.reset()
    email = uniq('existing')
    ctxA, A = login_ui(env, email)
    uid = uid_of(email)
    account_play(A, 3141, 7, 'Returning FC'); sync(A)
    rev = server_slot(uid)
    ctxA.close()
    ctx, p = login_ui(env, email)
    check('S02 the same account is used again (same id)', status(p)['identity'] == 'user:' + uid, status(p)['identity'])
    check('S02 no duplicate account for the same address', users_with(email) == 1 and dbq("select count(*) from c2c.accounts where user_id=%s", (uid,))[0][0] <= 1)
    check('S02 only one Google login is linked to it', providers_of(uid) == ['google'], providers_of(uid))
    pr = profile(p)
    check('S02 the cloud progress loaded on this clean browser (3141 coins, same team)', bool(pr) and pr['coins'] == 3141 and pr['team']['city'] == 'Returning FC', pr and (pr['coins'], pr['team']))
    now_row = server_slot(uid)
    check('S02 signing in did not touch the cloud save (same revision, same coins)', now_row[0] == rev[0] and now_row[1] == 3141 and now_row[2] == rev[2], (rev, now_row))
    check('S02 no uncaught page errors', not p.errs, p.errs)
    ctx.close()


# ------------------------------------------------------------------------------------------------ S03
def t_close_and_return_later(env):
    section('S03  Close the browser and come back later: still signed in, progress intact')
    env.reset(); env.mock.expires_in = 3
    email = uniq('later')
    ctx, p = login_ui(env, email)
    uid = uid_of(email)
    account_play(p, 5150, 9, 'Later FC'); sync(p)
    tok1 = js(p, "JSON.parse(localStorage.getItem('c2c-auth')).refresh_token")
    state = ctx.storage_state()               # what the browser keeps on disk when it is closed
    ctx.close()
    time.sleep(4.5)                           # "later": the stored access token has expired meanwhile
    env.mock.log.clear()
    ctx2 = env.context(storage_state=state)   # the browser is opened again
    p2 = env.page(ctx2)
    wait_game(p2)
    time.sleep(1.0)
    tok2 = js(p2, "JSON.parse(localStorage.getItem('c2c-auth')).refresh_token")
    refreshed = [r for r in env.mock.log if r[1].startswith('/auth/v1/token?grant_type=refresh_token')]
    check('S03 no login screen: the player is still signed in', p2.query_selector('#c2c-entry') is None and status(p2)['identity'] == 'user:' + uid, status(p2)['identity'])
    check('S03 the expired access token was renewed with the stored refresh token', len(refreshed) >= 1, env.mock.log[:6])
    check('S03 the refresh token was rotated (a new one is stored)', bool(tok1) and bool(tok2) and tok1 != tok2, (tok1, tok2))
    check('S03 the progress is intact', profile(p2)['coins'] == 5150 and profile(p2)['team']['city'] == 'Later FC', profile(p2) and profile(p2)['coins'])
    check('S03 the chip shows a cloud state, not Guest and not "Sign in again"', (chip(p2) or '').lower() not in ('guest', 'sign in again'), chip(p2))
    check('S03 no Google page was needed (nobody was sent to authorize again)', not [r for r in env.mock.log if r[1].startswith('/auth/v1/authorize')], env.mock.log[:6])
    check('S03 no uncaught page errors', not p2.errs, p2.errs)
    ctx2.close()
    env.mock.expires_in = 3600


# ------------------------------------------------------------------------------------------------ S05
def t_google_denied(env):
    section('G01  Google sign-in cancelled by the player: nothing changes, guest progress is never touched')
    env.reset()
    env.mock.google_mode = 'denied'
    ctx = env.context(); p = env.page(ctx); wait_entry(p)
    p.click('#c2c-google')
    wait_sel(p, '#c2c-entry'); time.sleep(0.6)
    check('G01 cancelling brings the player back to the first screen, NOT signed in', js(p, 'C2C._test.session()') is None and status(p)['identity'] == 'guest', status(p))
    check('G01 ...the cancellation left no tokens or ?error= in the address bar', 'error' not in p.url and 'code=' not in p.url, p.url)
    p.click('#c2c-guest'); wait_game(p)
    p.wait_for_selector('.c2c-toast')
    tt = p.text_content('.c2c-toast')
    check('G01 ...a plain message says the sign-in was cancelled and nothing changed', 'cancelled' in tt and 'nothing changed' in tt, tt)
    check('G01 ...guest play works afterwards', js(p, 'window.__game.started') is True)
    ctx.close()
    # a guest WITH progress starts Google from the account window and cancels at Google
    env.reset(); env.mock.google_mode = 'denied'
    ctx, p = start_guest(env, 4321, 5)
    p.click('#c2c-chip'); p.click('#c2c-panel-google')
    wait_game(p, 2); time.sleep(0.8)
    pr = profile(p)
    check('G01 a guest who starts Google sign-in and cancels keeps all progress (4321 coins)', bool(pr) and pr['coins'] == 4321 and pr['record']['gp'] == 5, pr and pr.get('coins'))
    check('G01 ...still the same guest, no login was kept', status(p)['identity'] == 'guest' and js(p, 'C2C._test.session()') is None, status(p)['identity'])
    ids = js(p, 'C2C._test.identities()')
    check('G01 ...nothing was deleted: no guest copy was marked as transferred', not any(i.get('transferredTo') for i in ids), [(i['id'], i.get('transferredTo')) for i in ids])
    ctx.close()


def t_google_not_configured(env):
    section('G02  Google not switched on in Supabase: the button says so, nothing pretends to work')
    env.reset(); env.mock.settings['google'] = False
    ctx = env.context(); p = env.page(ctx); wait_entry(p)
    p.wait_for_function("document.querySelector('#c2c-google').disabled")
    why = p.text_content('#c2c-google .ms')
    check('G02 Google not enabled in Supabase: the button is disabled', p.is_disabled('#c2c-google'))
    check('G02 ...and it says so plainly', 'not switched on' in why, why)
    env.mock.log.clear()
    p.click('#c2c-google', force=True)
    time.sleep(0.4)
    check('G02 ...clicking it starts no login at all', not [r for r in env.mock.log if r[1].startswith('/auth/v1/authorize')], env.mock.log)
    p.click('#c2c-guest'); wait_game(p)
    check('G02 guest still works when Google is off', js(p, 'window.__game.started') is True)
    ctx.close()


def t_google_switched_off_in_config(env):
    section('G03  googleLogin=false in the settings line: guest only, no button that cannot work')
    env.reset()
    ctx = env.context({'__merge': 1, 'googleLogin': False}); p = env.page(ctx); wait_entry(p)
    p.wait_for_function("document.querySelector('#c2c-google').disabled")
    check('G03 with googleLogin=false the Google button is disabled', p.is_disabled('#c2c-google'))
    check('G03 ...and explains that it is switched off in this copy of the game', 'switched off' in p.text_content('#c2c-google .ms'), p.text_content('#c2c-google .ms'))
    p.click('#c2c-guest'); wait_game(p)
    check('G03 the player can still play as a guest', js(p, 'window.__game.started') is True)
    ctx.close()


# ------------------------------------------------------------------------------------------------ S07
def t_signout_and_back(env):
    section('S07  Sign out, then sign in again with Google: the progress comes back')
    env.reset()
    email = uniq('out')
    ctx, p = login_ui(env, email)
    uid = uid_of(email)
    account_play(p, 777, 4, 'Out FC'); sync(p)
    n_sessions = dbq("select count(*) from auth.sessions where user_id=%s", (uid,))[0][0]
    b0 = js(p, 'window.__boot')
    p.click('#c2c-chip'); p.click('#c2c-signout')
    p.click('#c2c-yes')
    wait_identity(p, 'guest', min_boot=b0 + 1)
    st = status(p)
    check('S07 after sign out this browser plays as a guest', st['identity'] == 'guest' and (chip(p) or '').lower() == 'guest', (st['identity'], chip(p)))
    check('S07 the session was revoked on the server', dbq("select count(*) from auth.sessions where user_id=%s", (uid,))[0][0] < n_sessions)
    check('S07 no login tokens are left in this browser', js(p, "Object.keys(localStorage).filter(k => k.startsWith('c2c-auth') && /access_token|refresh_token/.test(localStorage.getItem(k)||'')).length") == 0)
    pr = profile(p)
    check('S07 the account progress is not shown to the next person (the guest profile is fresh)', pr is None or pr['team']['city'] != 'Out FC', pr and pr['team'])
    check('S07 the progress is still safe in the cloud', server_slot(uid)[1] == 777, server_slot(uid))
    # the real game starts a new guest with 2000 coins and nothing else: make the test page look the same
    js(p, "window.__game.writeProfile(window.__game.profile('Fresh', 2000, 0, 3))")
    google_from_panel(env, p, email)
    wait_account(p)
    pr = profile(p)
    check('S07 signing in again brings the progress back from the cloud (777 coins, same team)', bool(pr) and pr['coins'] == 777 and pr['team']['city'] == 'Out FC', pr and (pr['coins'], pr['team']))
    check('S07 same account, no duplicate', status(p)['identity'] == 'user:' + uid and users_with(email) == 1, status(p)['identity'])
    check('S07 no uncaught page errors', not p.errs, p.errs)
    ctx.close()
