"""Scenarios 1-6 and the guest scenario: register, verify, log in, reset, Google, sign out."""
import re, time
from lib import *


def t_entry_screen_three_methods(env):
    """The first screen offers exactly: Google, Email (log in / create account / forgot password) and Guest."""
    section('S10  Entry screen: only Google, Email and Guest')
    env.reset()
    ctx = env.context(); p = env.page(ctx)
    wait_entry(p)
    btns = [b.strip() for b in p.eval_on_selector_all('#c2c-entry button', 'els => els.map(e => e.textContent.replace(/\\s+/g," "))')]
    text = p.text_content('#c2c-entry')
    check('entry screen shows "Continue with Google"', any('Continue with Google' in b for b in btns), btns)
    check('entry screen shows "Continue with Email"', any('Continue with Email' in b for b in btns), btns)
    check('entry screen shows "Continue as Guest"', any('Continue as Guest' in b for b in btns), btns)
    check('entry screen shows Log In, Create Account, Forgot Password', all(any(w == b for b in btns) for w in ['Log In', 'Create Account', 'Forgot Password']), btns)
    banned = re.findall(r'apple|facebook|microsoft|twitter|github|discord|linkedin|amazon|yahoo|phone|sms|magic link', text, re.I)
    check('no other provider is mentioned on the entry screen', not banned, banned)
    n_pick = p.eval_on_selector_all('#c2c-entry .fz-pick', 'els => els.length')
    check('exactly three big sign-in choices', n_pick == 3, n_pick)
    check('Google is enabled when the server says Google is on', not p.is_disabled('#c2c-google'), text_of(p, '#c2c-google'))
    check('game has not started yet (the player chooses first)', js(p, 'window.__game.started') is False)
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
    check('guest: no request to /auth/v1/token or /signup', not [r for r in env.mock.log if r[1].startswith(('/auth/v1/token', '/auth/v1/signup'))], env.mock.log[-6:])
    guest_play(p, 4321, 5)
    p.reload(); wait_game(p, 2)
    pr = profile(p)
    check('guest: progress survives a reload', pr and pr['coins'] == 4321 and pr['record']['gp'] == 5, pr and pr.get('coins'))
    check('guest: entry screen is not shown again', p.query_selector('#c2c-entry') is None)
    st = status(p)
    check('guest: identity is "guest"', st['identity'] == 'guest', st['identity'])
    check('guest: no uncaught page errors', not p.errs, p.errs)
    ctx.close()


def t_register_verify_login(env):
    section('S01-S03  Register, verify the email, log in')
    env.reset()
    email = uniq('reg')
    ctx = env.context(); p = env.page(ctx)
    wait_entry(p)
    # the player first plays as a guest, so we can also see that guest progress is offered for transfer later
    sign_up_through_screen(p, email)
    p.wait_for_selector('#c2c-code')
    check('S01 sign-up shows "Check your email"', 'Check your email' in p.text_content('#c2c-auth'), p.text_content('#c2c-auth')[:200])
    check('S01 an email with a code was "sent" by the server', last_code(env.mock, email, 'signup') is not None)
    row = dbq("select email_confirmed_at is null from auth.users where lower(email)=lower(%s)", (email,))
    check('S01 the new account is NOT confirmed yet', row and row[0][0] is True, row)
    check('S01 the password is not stored in plain text', dbq("select encrypted_password from auth.users where lower(email)=lower(%s)", (email,))[0][0] != STRONG)
    # trying to log in before verifying
    p.click('#c2c-sent-login')
    p.fill('#c2c-email', email); p.fill('#c2c-password', STRONG); p.click('#c2c-do-login')
    p.wait_for_selector('#c2c-auth .c2c-msg.err')
    msg = p.text_content('#c2c-auth .c2c-msg.err')
    check('S02 login before verification is refused with a clear message', 'not verified' in msg.lower(), msg)
    check('S02 no game access without verification', js(p, 'window.__game.started') is False)
    # now verify with the code from the email (the tab was switched to login: go back through "forgot"? use the resend path)
    p.click('#c2c-auth .c2c-msg.err .c2c-link')            # "Send it again"
    p.wait_for_selector('#c2c-code')
    code = last_code(env.mock, email, 'signup')['code']
    p.fill('#c2c-code', code); p.click('#c2c-code-go')
    wait_game(p, 2)           # the module signs in and reloads into the account
    st = status(p)
    check('S02 verifying with the 6-digit code signs the player in', st['identity'].startswith('user:'), st)
    check('S02 account email is verified on the server', dbq("select email_confirmed_at is not null from auth.users where lower(email)=lower(%s)", (email,))[0][0] is True)
    check('S03 chip shows a cloud state, not Guest', (chip(p) or '').lower() != 'guest', chip(p))
    check('S03 method is Email and password', st['method'] == 'Email and password', st['method'])
    check('S03 no uncaught page errors', not p.errs, p.errs)
    ctx.close()
    # ---- log in on a clean browser
    ctx = env.context(); p = env.page(ctx)
    wait_entry(p)
    p.click('#c2c-login')
    p.fill('#c2c-email', email); p.fill('#c2c-password', STRONG); p.click('#c2c-do-login')
    wait_game(p, 2)
    st = status(p)
    check('S03 log in with email + password works on a clean browser', st['identity'].startswith('user:'), st)
    check('S03 the page URL carries no tokens or codes', not re.search(r'access_token|refresh_token|code=', p.url), p.url)
    ctx.close()


def t_wrong_password_and_enumeration(env):
    section('S14/X11  Wrong password, unknown address, account enumeration')
    env.reset()
    email = uniq('enum'); make_verified_user(env.mock, email)
    ctx = env.context(); p = env.page(ctx)
    wait_entry(p)
    p.click('#c2c-login')
    p.fill('#c2c-email', email); p.fill('#c2c-password', 'wrong password here'); p.click('#c2c-do-login')
    p.wait_for_selector('#c2c-auth .c2c-msg.err')
    m1 = p.text_content('#c2c-auth .c2c-msg.err')
    p.fill('#c2c-email', uniq('nobody')); p.fill('#c2c-password', 'wrong password here'); p.click('#c2c-do-login')
    p.wait_for_function("document.querySelector('#c2c-auth .c2c-msg.err') && document.querySelector('#c2c-do-login').textContent==='Log in'")
    m2 = p.text_content('#c2c-auth .c2c-msg.err')
    check('wrong password and unknown email give the same message', m1 == m2 and 'not right' in m1, (m1, m2))
    # sign-up with an existing address looks the same as a new address
    p.click('#c2c-tab-signup')
    p.fill('#c2c-su-email', email); p.fill('#c2c-su-password', STRONG); p.fill('#c2c-su-password2', STRONG); p.click('#c2c-do-signup')
    p.wait_for_selector('#c2c-code')
    t1 = p.text_content('#c2c-auth')
    check('sign-up with an address that already has an account shows the normal "Check your email" page', 'Check your email' in t1, t1[:150])
    n_before = len(env.mock.outbox)
    check('...and no email is sent to the real owner of the existing account', not [m for m in env.mock.outbox if m['to'].lower() == email.lower() and m['type'] == 'signup'], env.mock.outbox)
    # forgot password: same message for known and unknown addresses
    p.click('#c2c-sent-login'); p.click('#c2c-forgot')
    p.fill('#c2c-fg-email', email); p.click('#c2c-do-forgot')
    p.wait_for_selector('#c2c-auth .c2c-msg.ok'); f1 = p.text_content('#c2c-auth .c2c-msg.ok')
    p.fill('#c2c-fg-email', uniq('ghost')); p.click('#c2c-do-forgot')
    p.wait_for_function("document.querySelector('#c2c-do-forgot').textContent==='Send it again'")
    f2 = p.text_content('#c2c-auth .c2c-msg.ok')
    f1n, f2n = re.sub(r'for \S+,', 'for X,', f1), re.sub(r'for \S+,', 'for X,', f2)
    check('forgot-password gives the same answer for a known and an unknown address', f1n == f2n and 'If there is an account' in f1, (f1, f2))
    check('forgot-password sends a mail only for the real account', len([m for m in env.mock.outbox if m['type'] == 'recovery']) == 1, env.mock.outbox)
    ctx.close()


def t_password_rules(env):
    section('X10  Password rules on sign-up')
    env.reset()
    email = uniq('pw')
    ctx = env.context({'__merge': 1, 'passwordBreachCheck': True}); p = env.page(ctx)
    # the breached-password service is mocked: "hunter2hunter2" is reported as breached, everything else is not
    import hashlib
    def hibp(route):
        url = route.request.url
        bad = hashlib.sha1(b'correct horse battery staple 1').hexdigest().upper()
        if url.endswith(bad[:5]):
            route.fulfill(status=200, body=bad[5:] + ':5000\r\n' + '0' * 35 + ':0\r\n', headers={'access-control-allow-origin': '*'})
        else:
            route.fulfill(status=200, body='0' * 35 + ':0\r\n', headers={'access-control-allow-origin': '*'})
    ctx.route('https://api.pwnedpasswords.com/**', hibp)
    wait_entry(p)
    p.click('#c2c-entry-signup')
    def attempt(pw, pw2=None):
        p.fill('#c2c-su-email', email); p.fill('#c2c-su-password', pw); p.fill('#c2c-su-password2', pw2 if pw2 is not None else pw); p.click('#c2c-do-signup')
        p.wait_for_function("(document.querySelector('#c2c-auth .c2c-msg.err') && document.querySelector('#c2c-do-signup') && document.querySelector('#c2c-do-signup').textContent==='Create account') || document.querySelector('#c2c-code')")
        e = p.query_selector('#c2c-auth .c2c-msg.err')
        return e.text_content() if e else None
    check('too short password is refused', 'at least 10' in (attempt('short1') or ''))
    check('common password is refused', 'too easy' in (attempt('password123') or ''))
    check('password containing the email name is refused', 'first part of your email' in (attempt(email.split('@')[0] + 'xx') or ''), '')
    check('different repeat is refused', 'not the same' in (attempt(STRONG, STRONG + 'x') or ''))
    check('password found in a (mocked) breach list is refused', 'data breaches' in (attempt('correct horse battery staple 1') or ''))
    check('none of the refused passwords reached the server', not [r for r in env.mock.log if r[1].startswith('/auth/v1/signup')], [r for r in env.mock.log if 'signup' in r[1]])
    check('the breach check sends only a 5-character hash prefix, never the password', all(re.search(r'/range/[0-9A-F]{5}$', u) for m, u in p.reqs if 'pwnedpasswords' in u) and any('pwnedpasswords' in u for m, u in p.reqs), [u for m, u in p.reqs if 'pwned' in u])
    ctx.close()


def t_password_reset(env):
    section('S04  Password reset')
    env.reset()
    email = uniq('reset'); old = 'old purple otter drinks milk'; new = 'brand new blue walrus sings loud'
    make_verified_user(env.mock, email, old)
    ctx = env.context(); p = env.page(ctx)
    wait_entry(p)
    p.click('#c2c-entry-forgot')
    p.fill('#c2c-fg-email', email); p.click('#c2c-do-forgot')
    p.wait_for_selector('#c2c-auth .c2c-msg.ok')
    mail = last_code(env.mock, email, 'recovery')
    check('S04 a reset email (link + code) was sent', mail is not None and re.fullmatch(r'\d{6}', mail['code']), mail)
    check('S04 the reset email link points to the Supabase verify endpoint with a PKCE token', mail and '/auth/v1/verify' in mail['link'] and 'type=recovery' in mail['link'], mail and mail['link'])
    # wrong code first
    p.fill('#c2c-code', '000000'); p.click('#c2c-code-go')
    p.wait_for_selector('#c2c-auth .c2c-msg.err')
    check('S04 a wrong code is refused with a clear message', 'expired or was already used' in p.text_content('#c2c-auth .c2c-msg.err'), p.text_content('#c2c-auth .c2c-msg.err'))
    p.fill('#c2c-code', mail['code']); p.click('#c2c-code-go')
    p.wait_for_selector('#c2c-rs-password')
    check('S04 the right code opens "Choose a new password"', 'Choose a new password' in p.text_content('#c2c-auth'))
    p.fill('#c2c-rs-password', 'short'); p.fill('#c2c-rs-password2', 'short'); p.click('#c2c-do-reset')
    p.wait_for_selector('#c2c-auth .c2c-msg.err')
    check('S04 a weak new password is refused', 'at least 10' in p.text_content('#c2c-auth .c2c-msg.err'))
    p.fill('#c2c-rs-password', new); p.fill('#c2c-rs-password2', new); p.click('#c2c-do-reset')
    wait_game(p, 2)
    check('S04 after the new password is saved the player is in their account', status(p)['identity'].startswith('user:'), status(p))
    ctx.close()
    # old password fails, new works
    ctx = env.context(); p = env.page(ctx); wait_entry(p)
    p.click('#c2c-login'); p.fill('#c2c-email', email); p.fill('#c2c-password', old); p.click('#c2c-do-login')
    p.wait_for_selector('#c2c-auth .c2c-msg.err')
    check('S04 the OLD password no longer works', 'not right' in p.text_content('#c2c-auth .c2c-msg.err'))
    p.fill('#c2c-password', new); p.click('#c2c-do-login')
    wait_game(p, 2)
    check('S04 the NEW password works', status(p)['identity'].startswith('user:'))
    ctx.close()
    # the code can be used only once
    ctx = env.context(); p = env.page(ctx); wait_entry(p)
    p.click('#c2c-entry-forgot'); p.fill('#c2c-fg-email', email); p.click('#c2c-do-forgot'); p.wait_for_selector('#c2c-auth .c2c-msg.ok')
    c1 = last_code(env.mock, email, 'recovery')['code']
    p.fill('#c2c-code', c1); p.click('#c2c-code-go'); p.wait_for_selector('#c2c-rs-password')
    p.click('#c2c-auth .c2c-x')        # leave without saving
    ctx.close()
    ctx = env.context(); p = env.page(ctx); wait_entry(p)
    p.click('#c2c-entry-forgot'); p.fill('#c2c-fg-email', email)
    p.fill('#c2c-code', c1); p.click('#c2c-code-go'); p.wait_for_selector('#c2c-auth .c2c-msg.err')
    check('S04 a reset code cannot be used a second time', 'expired or was already used' in p.text_content('#c2c-auth .c2c-msg.err'))
    ctx.close()


def t_email_link_same_browser(env):
    section('S02  Email link (PKCE) in the same browser, and in another browser')
    env.reset()
    email = uniq('link')
    ctx = env.context(); p = env.page(ctx); wait_entry(p)
    sign_up_through_screen(p, email); p.wait_for_selector('#c2c-code')
    mail = last_code(env.mock, email, 'signup')
    # open the link in the SAME browser (a new tab of the same profile): the code verifier is there
    p2 = env.page(ctx, goto=False)
    p2.goto(mail['link'])
    wait_game(p2)
    st = status(p2)
    check('S02 email link opened in the same browser verifies and signs in', st['identity'].startswith('user:') or st['status'] != 'guest', st)
    check('S02 the address bar is cleaned of ?code= after sign-in', 'code=' not in p2.url, p2.url)
    ctx.close()
    # a different browser: link must NOT sign in, and the page says what to do
    env.reset(); email2 = uniq('link2')
    ctx = env.context(); p = env.page(ctx); wait_entry(p)
    sign_up_through_screen(p, email2); p.wait_for_selector('#c2c-code')
    mail = last_code(env.mock, email2, 'signup')
    ctx_b = env.context(); pb = env.page(ctx_b, goto=False)
    pb.goto(mail['link'])
    pb.wait_for_selector('#c2c-entry', timeout=25000)
    check('S02 link opened in ANOTHER browser does not sign anyone in (login screen is shown)', js(pb, 'C2C._test.session()') is None and status(pb)['identity'] == 'guest', status(pb))
    check('S02 ...no session was stored in that other browser', js(pb, "Object.keys(localStorage).filter(k => k.startsWith('c2c-auth') && /access_token/.test(localStorage.getItem(k)||'')).length") == 0)
    check('S02 ...the ?code= was removed from the address bar', 'code=' not in pb.url, pb.url)
    pb.click('#c2c-guest'); wait_game(pb)
    pb.wait_for_selector('.c2c-toast')
    tt = pb.text_content('.c2c-toast')
    check('S02 ...the player gets a plain explanation (use the code, or start again in this browser)', 'different browser' in tt and '6-digit code' in tt, tt)
    ctx.close(); ctx_b.close()


def t_google_flow(env):
    section('S05  Continue with Google (official Supabase OAuth, fake Google page)')
    env.reset()
    ctx = env.context(); p = env.page(ctx); wait_entry(p)
    check('S05 Google button is enabled when the Supabase project says Google is on', not p.is_disabled('#c2c-google'))
    env.mock.log.clear()
    p.click('#c2c-google')
    wait_game(p, 1)
    time.sleep(0.4)
    auth_reqs = [r for r in env.mock.log if r[1].startswith('/auth/v1/authorize')]
    check('S05 the browser went to the Supabase authorize endpoint for provider=google', auth_reqs and 'provider=google' in auth_reqs[0][1], auth_reqs)
    # look at the full authorize URL that the browser requested
    full = [u for m, u in p.reqs if '/auth/v1/authorize' in u]
    check('S05 the OAuth request uses PKCE (code_challenge, S256)', full and 'code_challenge=' in full[0] and 'code_challenge_method=s256' in full[0].lower(), full[:1])
    check('S05 redirect_to is this page on the approved origin', full and 'redirect_to=' + SITE.replace(':', '%3A').replace('/', '%2F') in full[0], full[:1])
    check('S05 only basic scopes: no gmail, drive, contacts, calendar in the request', full and not re.search(r'gmail|drive|contacts|calendar|googleapis', full[0], re.I), full[:1])
    st = status(p)
    check('S05 after Google the player is signed in', st['identity'].startswith('user:') and st['method'] == 'Google', st)
    check('S05 the address bar is clean (no ?code=)', 'code=' not in p.url and 'access_token' not in p.url, p.url)
    check('S05 the account row exists with a verified email', dbq("select email_confirmed_at is not null from auth.users where lower(email)=lower(%s)", (env.mock.google_email,))[0][0] is True)
    check('S05 no uncaught page errors', not p.errs, p.errs)
    ctx.close()


def t_google_denied_and_disabled(env):
    section('S05  Google denied by the player / not configured in Supabase')
    env.reset()
    env.mock.google_mode = 'denied'
    ctx = env.context(); p = env.page(ctx); wait_entry(p)
    p.click('#c2c-google')
    p.wait_for_selector('#c2c-entry'); time.sleep(0.6)
    check('S05 denying Google brings the player back to the login screen, NOT signed in', js(p, 'C2C._test.session()') is None and status(p)['identity'] == 'guest', status(p))
    check('S05 ...the denial left no tokens or ?error= in the address bar', 'error' not in p.url and 'code=' not in p.url, p.url)
    p.click('#c2c-guest'); wait_game(p)
    p.wait_for_selector('.c2c-toast')
    tt = p.text_content('.c2c-toast')
    check('S05 ...a plain message says the sign-in was cancelled and nothing changed', 'cancelled' in tt and 'nothing changed' in tt, tt)
    check('S05 ...guest play works afterwards', js(p, 'window.__game.started') is True)
    ctx.close()
    # not configured in Supabase: the button is disabled with an explanation, nothing pretends to work
    env.reset(); env.mock.settings['google'] = False
    ctx = env.context(); p = env.page(ctx); wait_entry(p)
    p.wait_for_function("document.querySelector('#c2c-google').disabled")
    why = p.text_content('#c2c-google .ms')
    check('S05 Google not enabled in Supabase: the button is disabled', p.is_disabled('#c2c-google'))
    check('S05 ...and it says so plainly', 'not switched on' in why, why)
    env.mock.log.clear()
    p.click('#c2c-google', force=True)
    time.sleep(0.4)
    check('S05 ...clicking it starts no login at all', not [r for r in env.mock.log if r[1].startswith('/auth/v1/authorize')], env.mock.log)
    p.click('#c2c-guest'); wait_game(p)
    check('S05 guest still works when Google is off', js(p, 'window.__game.started') is True)
    ctx.close()


def t_signout(env):
    section('S06  Sign out (this device) and sign out everywhere')
    env.reset()
    email = uniq('out'); uid = make_verified_user(env.mock, email)
    ctx = env.context(); p = env.page(ctx); wait_entry(p)
    p.click('#c2c-login'); p.fill('#c2c-email', email); p.fill('#c2c-password', STRONG); p.click('#c2c-do-login')
    wait_game(p, 2)
    check('S06 signed in', status(p)['identity'].startswith('user:'))
    n_sessions = dbq("select count(*) from auth.sessions where user_id=%s", (uid,))[0][0]
    p.click('#c2c-chip'); p.click('#c2c-signout')
    p.click('#c2c-yes')
    wait_game(p, 3)
    st = status(p)
    check('S06 after sign out this browser plays as a guest', st['identity'] == 'guest' and (chip(p) or '').lower() == 'guest', (st['identity'], chip(p)))
    check('S06 the session was revoked on the server', dbq("select count(*) from auth.sessions where user_id=%s", (uid,))[0][0] < n_sessions)
    check('S06 no login tokens are left in this browser', js(p, "Object.keys(localStorage).filter(k => k.startsWith('c2c-auth') && /access_token|refresh_token/.test(localStorage.getItem(k)||'')).length") == 0)
    # the account's progress is not left in the guest browser for the next person on this computer
    pr = profile(p)
    check('S06 the account progress is not shown to the next person (guest profile is fresh)', pr is None or pr['team']['city'] != 'Account Team', pr and pr['team'])
    ctx.close()
