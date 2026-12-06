"""Extra checks: only three login methods, configuration safety, frames, tokens in URLs, CAPTCHA, tabs, XSS, security self-check."""
import json, re, time
from pathlib import Path
from lib import *
from tests_b import login_ui, account_play, server_slot, uid_of, sync, wait_saved


def read_html():
    return REAL_HTML.read_text(encoding='utf-8')


def module_text():
    return (Path(__file__).resolve().parent.parent.parent / 'source' / 'account.js').read_text(encoding='utf-8')


# --------------------------------------------------------------------------------------------------- static code checks
def t_only_three_methods_in_code(env):
    section('X01  Only Google, Email+Password and Guest exist in the code')
    mod = module_text()
    html = read_html()
    # everything in the built game outside the inlined supabase-js library
    s = html.index('<script id="c2c-supabase">'); e = html.index('</script>', s) + len('</script>')
    outside = html[:s] + html[e:]
    calls = re.findall(r'signInWithOAuth\s*\(', outside)
    check('exactly one OAuth call exists in the game (outside the library)', len(calls) == 1, len(calls))
    check('...and its provider is "google"', re.search(r"signInWithOAuth\(\{\s*provider:\s*'google'", mod) is not None)
    for api in ['signInWithIdToken', 'signInWithSSO', 'signInAnonymously', 'signInWithOtp', 'signInWithWeb3', 'linkIdentity', 'signInWithPhone', 'signInWithOAuth']:
        n = len(re.findall(api + r'\s*\(', outside))
        check(f'game code calls {api}: {n} time(s)', n == (1 if api == 'signInWithOAuth' else 0), n)
    prov_words = [w for w in re.findall(r"(?i)provider\s*[:=]+\s*['\"](?!google|email)(\w+)['\"]", mod) if w not in ('turnstile', 'hcaptcha')]   # turnstile/hcaptcha are the CAPTCHA choices, not login methods
    check('no other provider name is used as a provider in the account module', not prov_words, prov_words)
    brand = re.findall(r'(?i)continue with (apple|facebook|microsoft|github|twitter|discord|linkedin|amazon)', outside)
    check('no "Continue with <other provider>" text anywhere in the game', not brand, brand)
    check('the Google button text exists', 'Continue with Google' in mod)
    check('the account module defines the three entry buttons (Google, Email, Guest)', all(x in mod for x in ["'Continue with Google'", "'Continue with Email'", "'Continue as Guest'"]))
    # secrets
    check('no JWT-shaped key is hard-coded anywhere in the built file', not re.search(r'eyJ[A-Za-z0-9_-]{15,}\.eyJ[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{10,}', outside))
    check('no Google OAuth client secret (GOCSPX-...) in the built file', 'GOCSPX-' not in html)
    check('no database connection string or service key in the built file', not re.search(r'postgres(ql)?://|SUPABASE_SERVICE|service_role_key', outside, re.I) and not re.search(r"service_role['\"]?\s*[:=]\s*['\"]ey", outside))
    cfg = re.search(r'<script id="c2c-config">(.*?)</script>', html, re.S).group(1)
    import json as _json
    c0 = _json.loads(re.search(r'window\.C2C_CONFIG=window\.C2C_CONFIG\|\|(\{.*\});', cfg, re.S).group(1))
    check('the shipped config block holds no private key: the key is empty or a public sb_publishable_ key, the address is empty or a bare https Supabase address, and they come as a pair',
          (c0['supabaseKey'] == '' or c0['supabaseKey'].startswith('sb_publishable_')) and (c0['supabaseUrl'] == '' or bool(re.fullmatch(r'https://[a-z0-9]{20}\.supabase\.co', c0['supabaseUrl']))) and bool(c0['supabaseUrl']) == bool(c0['supabaseKey']), cfg[:300])
    check('the module never writes a password to storage', not re.search(r"(rawSet|setItem)\([^)]*pass(word)?", mod, re.I))


def t_non_google_provider_never_shown(env):
    section('X01  Even if Supabase has other providers switched on, the game offers none of them')
    env.reset(); env.mock.settings['extra_providers'] = ['facebook', 'apple', 'azure']
    ctx = env.context(); p = env.page(ctx); wait_entry(p)
    txt = (p.text_content('#c2c-entry') or '').lower()
    check('entry screen has no Facebook/Apple/Microsoft entry even when enabled on the server', not re.search(r'facebook|apple|microsoft|azure', txt), txt[:200])
    r = js(p, 'C2C.securityCheck()')
    bad = [x for x in r['rows'] if 'No other login provider' in x['check']]
    check('the security self-check reports the extra providers as FAIL', bad and bad[0]['status'] == 'FAIL' and 'facebook' in bad[0]['detail'], bad)
    check('...and tells the owner how to switch them off', bad and 'Authentication' in bad[0]['fix'], bad)
    ctx.close()


# --------------------------------------------------------------------------------------------------- configuration safety
def t_config_safety(env):
    section('X02  Unsafe configuration switches accounts off instead of leaking')
    env.reset()
    import jwt as pyjwt
    svc = pyjwt.encode({'role': 'service_role', 'iss': 'supabase', 'ref': 'mock'}, 'x' * 40, algorithm='HS256')
    for label, key in [('a service_role JWT key', svc), ('an sb_secret_ key', 'sb_secret_abcdefghijklmnopqrstuvwxyz0123456789')]:
        env.mock.log.clear()
        ctx = env.context({'__merge': 1, 'supabaseKey': key}); p = env.page(ctx)
        wait_game(p)          # no login screen: the game just starts as a guest
        st = status(p)
        check(f'X02 {label}: accounts are switched off and the game starts as a guest', st['accounts'] is False and 'key' in st['problems'] and js(p, 'window.__game.started') is True, st)
        check(f'X02 {label}: the key is never sent anywhere', not [r for r in env.mock.log], env.mock.log[:3])
        check(f'X02 {label}: no key text is shown to the player', key not in (p.text_content('body') or ''))
        p.wait_for_selector('#c2c-chip'); p.click('#c2c-chip'); p.wait_for_selector('#c2c-unavailable')
        t = p.text_content('#c2c-unavailable')
        check(f'X02 {label}: the account window explains why, in plain words', 'PRIVATE' in t.upper() or 'not the public key' in t.lower() or 'NOT the public key' in t, t[:200])
        ctx.close()
    # not https and not localhost: refused
    ctx = env.context({'__merge': 1, 'supabaseUrl': 'https://abc.supabase.co'})
    page_html = (HERE / 'harness.html').read_text()
    ctx.route('http://game.example.test/**', lambda r: r.fulfill(status=200, body=page_html, content_type='text/html'))
    p = env.page(ctx, goto=False); p.goto('http://game.example.test/index.html'); wait_game(p)
    st = status(p)
    check('X02 a page served over plain http (not localhost) cannot log in', st['accounts'] is False and 'http' in st['problems'], st)
    ctx.close()
    # a http:// Supabase address on a real site is refused too
    ctx = env.context({'__merge': 1, 'supabaseUrl': 'http://abc.supabase.co'})
    p = env.page(ctx); wait_game(p)
    check('X02 a non-https Supabase address is refused', status(p)['accounts'] is False and 'url' in status(p)['problems'], status(p))
    ctx.close()


def t_empty_config_guest_only(env):
    section('X02/S10  Shipped as-is (empty config): guest only, no login screen, no network')
    env.reset(); env.mock.log.clear()
    ctx = env.context({}); p = env.page(ctx)
    wait_game(p)
    check('game starts immediately with no login screen', p.query_selector('#c2c-entry') is None and js(p, 'window.__game.started') is True)
    p.wait_for_selector('#c2c-chip')
    check('chip says Guest', (chip(p) or '').lower() == 'guest', chip(p))
    p.click('#c2c-chip'); p.wait_for_selector('#c2c-unavailable')
    t = p.text_content('#c2c-unavailable')
    check('the account window says online accounts are not switched on in this copy', 'not switched on' in t, t[:200])
    check('no request was made to any Supabase address', not env.mock.log, env.mock.log[:3])
    st = status(p)
    check('status reports accounts=false', st['accounts'] is False)
    check('no uncaught page errors', not p.errs, p.errs)
    ctx.close()


def t_frame_protection(env):
    section('X07  The game inside another site\'s frame cannot be used to log in')
    env.reset(); env.mock.log.clear()
    ctx = env.context()
    p = ctx.new_page(); p.errs = []
    p.goto(OTHER + '/frame.html')
    p.wait_for_selector('#f')
    time.sleep(2.0)
    fr = [f for f in p.frames if 'harness.html' in f.url][0]
    fr.wait_for_function("document.getElementById('menu') && document.getElementById('menu').dataset.ready==='1'", timeout=25000)
    st = fr.evaluate('C2C.status()')
    check('X07 in a foreign frame the login is switched off', st['accounts'] is False and 'frame' in st['problems'], st)
    check('X07 no login screen is shown in the frame', fr.query_selector('#c2c-entry') is None)
    check('X07 no request reached the Supabase project from the frame', not env.mock.log, env.mock.log[:3])
    ctx.close()
    # the owner can allow a specific site
    env.reset()
    ctx = env.context({'__merge': 1, 'allowEmbeddingFrom': [OTHER]})
    p = ctx.new_page(); p.goto(OTHER + '/frame.html'); p.wait_for_selector('#f'); time.sleep(1.5)
    fr = [f for f in p.frames if 'harness.html' in f.url][0]
    fr.wait_for_selector('#c2c-entry', timeout=20000)
    check('X07 a site listed in allowEmbeddingFrom may show the login', True if fr.query_selector('#c2c-entry') else False)
    ctx.close()


# --------------------------------------------------------------------------------------------------- tokens and codes in the address
def t_url_tokens(env):
    section('X03/X04  Login tokens and codes placed in the address are never trusted')
    env.reset()
    ctx = env.context(); p = env.page(ctx, goto=False)
    p.goto(SITE + '/harness.html#access_token=attacker.jwt.value&refresh_token=evil&token_type=bearer&expires_in=3600&type=magiclink')
    wait_entry(p)
    check('X03 a link with ready-made tokens (implicit style) does not sign anyone in', js(p, 'C2C._test.session()') is None and status(p)['identity'] == 'guest', status(p))
    check('X03 the tokens are removed from the address bar immediately', 'access_token' not in p.url and 'refresh_token' not in p.url, p.url)
    check('X03 no session was stored from that link', js(p, "localStorage.getItem('c2c-auth')") is None)
    p.click('#c2c-guest'); wait_game(p)
    p.wait_for_selector('.c2c-toast')
    check('X03 the player is told the link is from an older version and cannot be used', 'older version' in p.text_content('.c2c-toast'), p.text_content('.c2c-toast'))
    ctx.close()
    ctx = env.context(); p = env.page(ctx, goto=False)
    p.goto(SITE + '/harness.html?code=forged-code-123&sb_flow_id=x')
    wait_entry(p)
    check('X04 a forged ?code= does not sign anyone in', js(p, 'C2C._test.session()') is None and status(p)['identity'] == 'guest')
    check('X04 the code is removed from the address bar', 'code=' not in p.url and 'sb_flow_id' not in p.url, p.url)
    p.click('#c2c-guest'); wait_game(p); p.wait_for_selector('.c2c-toast')
    check('X04 the player gets the plain "different browser" explanation', 'different browser' in p.text_content('.c2c-toast'), p.text_content('.c2c-toast'))
    ctx.close()


# --------------------------------------------------------------------------------------------------- Supabase settings that make signing up unsafe
def t_autoconfirm_blocked_in_production(env):
    section('X05  "Confirm email" switched OFF on the server: sign-up is paused, self-check says FAIL')
    env.reset(); env.mock.settings['autoconfirm'] = True
    ctx = env.context({'__merge': 1, 'env': 'production'}); p = env.page(ctx); wait_entry(p)
    p.click('#c2c-entry-signup'); time.sleep(0.8)
    t = p.text_content('#c2c-auth')
    check('X05 the sign-up form tells the player account creation is paused (not safe yet)', 'paused' in t and 'email verification is switched off' in t, t[:300])
    check('X05 the "Create account" button is disabled', p.is_disabled('#c2c-do-signup'))
    env.mock.log.clear()
    p.click('#c2c-do-signup', force=True); time.sleep(0.5)
    check('X05 nothing is sent to the server', not [r for r in env.mock.log if 'signup' in r[1]], env.mock.log)
    # the self-check needs a normal page; env=production hides the test hooks but the public check exists
    r = js(p, 'C2C.securityCheck()')
    row = [x for x in r['rows'] if x['check'].startswith('Email verification')]
    check('X05 the security self-check shows FAIL for "Email verification is required"', row and row[0]['status'] == 'FAIL', row)
    ctx.close()
    env.reset(); env.mock.settings['anonymous'] = True
    ctx = env.context(); p = env.page(ctx); wait_entry(p)
    r = js(p, 'C2C.securityCheck()')
    row = [x for x in r['rows'] if x['check'].startswith('Anonymous sign-ins')]
    check('X05 the security self-check shows FAIL when anonymous sign-ins are on', row and row[0]['status'] == 'FAIL', row)
    ctx.close()


def t_security_check_good_and_bad(env):
    section('X13  Security self-check (what a visitor with only the public key can see)')
    env.reset()
    ctx = env.context(); p = env.page(ctx); wait_entry(p)
    r = js(p, 'C2C.securityCheck()')
    fails = [x for x in r['rows'] if x['status'] == 'FAIL']
    check('X13 well-configured project: no FAIL rows (page over localhost counts as secure context)', not fails, fails)
    names = [x['check'] for x in r['rows']]
    check('X13 ...it checked: verification, providers, anonymous sign-in, anonymous RPC access, table exposure', all(any(k in n for n in names) for k in ['Email verification', 'No other login provider', 'Anonymous sign-ins', 'Not-signed-in visitors', 'No table can be READ']), names)
    check('X13 the result says it is not a guarantee', 'Not a guarantee' in r['note'])
    ctx.close()
    # a table that anyone with the public key can read
    c = pg(DB)
    try:
        cur = c.cursor()
        cur.execute("create table if not exists public.leaky_demo (id int, secret text); insert into public.leaky_demo values (1,'visible to everyone'); grant select on public.leaky_demo to anon;")
    finally:
        c.close()
    env.reset(); env.mock.leaky_tables = ['leaky_demo']
    ctx = env.context(); p = env.page(ctx); wait_entry(p)
    r = js(p, 'C2C.securityCheck()')
    row = [x for x in r['rows'] if x['check'].startswith('No table can be READ')]
    check('X13 a public table readable with the public key is reported as FAIL, by name', row and row[0]['status'] == 'FAIL' and 'leaky_demo' in row[0]['detail'], row)
    ctx.close()
    c = pg(DB); c.cursor().execute('drop table public.leaky_demo'); c.close()


# --------------------------------------------------------------------------------------------------- CAPTCHA
def t_captcha(env):
    section('X09  CAPTCHA: the token is required, sent to Supabase, and single-use')
    env.reset(); env.mock.captcha = True
    email = uniq('cap'); make_verified_user(env.mock, email)
    fake = """
    window.turnstile = { _cb: null, render(el, o) { window.__cap = o; el.setAttribute('data-fake-captcha', '1'); return 7; }, reset() {} };
    """
    ctx = env.context({'__merge': 1, 'captcha': {'provider': 'turnstile', 'siteKey': 'test-key'}}, init=fake)
    p = env.page(ctx); wait_entry(p)
    p.click('#c2c-login'); p.wait_for_selector('#c2c-captcha[data-fake-captcha="1"]')
    p.fill('#c2c-email', email); p.fill('#c2c-password', STRONG)
    env.mock.log.clear()
    p.click('#c2c-do-login')
    p.wait_for_selector('#c2c-auth .c2c-msg.err')
    check('X09 without solving the check, login is stopped in the browser', 'security check' in p.text_content('#c2c-auth .c2c-msg.err').lower() and not [r for r in env.mock.log if r[0] == 'POST'], (p.text_content('#c2c-auth .c2c-msg.err'), env.mock.log))
    js(p, "window.__cap.callback('bad-token')")
    p.click('#c2c-do-login')
    p.wait_for_function("document.querySelector('#c2c-do-login').textContent==='Log in' && /security check did not pass/.test(document.querySelector('#c2c-auth .c2c-msg.err')?.textContent||'')")
    check('X09 a rejected token gives a plain message', True if 'did not pass' in p.text_content('#c2c-auth .c2c-msg.err') else False, p.text_content('#c2c-auth .c2c-msg.err'))
    p.click('#c2c-do-login'); time.sleep(0.4)
    check('X09 the used token is not reused: the player must solve it again', 'Complete the security check first' in p.text_content('#c2c-auth .c2c-msg.err'), p.text_content('#c2c-auth .c2c-msg.err'))
    js(p, "window.__cap.callback('good-captcha-token')")
    p.click('#c2c-do-login')
    wait_game(p, 2)
    check('X09 with a good token the login succeeds', status(p)['identity'].startswith('user:'), status(p))
    ctx.close()


# --------------------------------------------------------------------------------------------------- tabs
def t_two_tabs(env):
    section('X08  Two tabs: a change of account in one tab is picked up by the other')
    env.reset()
    email = uniq('tabs'); uid = make_verified_user(env.mock, email)
    ctx = env.context(); t1 = env.page(ctx); wait_entry(t1); t1.click('#c2c-guest'); wait_game(t1); guest_play(t1, 600, 2)
    t2 = env.page(ctx); wait_game(t2)       # a second tab, same guest identity
    b2 = js(t2, 'window.__boot')
    t1.click('#c2c-chip'); t1.click('#c2c-panel-login')
    t1.fill('#c2c-email', email); t1.fill('#c2c-password', STRONG); t1.click('#c2c-do-login')
    t1.wait_for_selector('#c2c-move'); t1.click('#c2c-move')
    wait_game(t1, 2)
    t2.wait_for_function(f"window.__boot > {b2} && document.getElementById('menu').dataset.ready==='1'", timeout=20000)
    check('X08 the other tab reloaded by itself after the account changed', js(t2, 'window.__boot') > b2)
    check('X08 both tabs now show the same account identity', status(t1)['identity'] == status(t2)['identity'] == 'user:' + uid, (status(t1)['identity'], status(t2)['identity']))
    check('X08 the other tab shows the moved progress (600 coins), not its old guest copy', profile(t2)['coins'] == 600, profile(t2)['coins'])
    ctx.close()


def t_sign_out_everywhere(env):
    section('X12  "Sign out on all devices" ends the other device\'s login too')
    env.reset()
    email = uniq('all'); uid = make_verified_user(env.mock, email)
    ctxA, A = login_ui(env, email); ctxB, B = login_ui(env, email)
    check('X12 two devices are logged in (two sessions on the server)', dbq("select count(*) from auth.sessions where user_id=%s", (uid,))[0][0] == 2)
    A.click('#c2c-chip'); A.click('#c2c-signout-all'); A.click('#c2c-yes')
    wait_game(A, 3)
    check('X12 all sessions of the account were ended on the server', dbq("select count(*) from auth.sessions where user_id=%s", (uid,))[0][0] == 0)
    account_play(B, 4444, 9)
    js(B, 'C2C.syncNow()')
    B.wait_for_function("C2C.status().status==='signin'", timeout=25000)
    check('X12 the other device can no longer save to the cloud and asks to log in again', 'log in again' in (chip(B) or '').lower(), chip(B))
    check('X12 nothing from the ended session reached the server', server_slot(uid) is None or server_slot(uid)[1] != 4444, server_slot(uid))
    ctxA.close(); ctxB.close()


# --------------------------------------------------------------------------------------------------- XSS
def t_no_script_injection(env):
    section('X22  Hostile text in an email address or a team name is shown as text, never run')
    env.reset()
    evil_mail = '"<img/src=x/onerror=window.__xss=1>"@example.test'
    evil_mail = 'x<img/src=x/onerror=window.__xss=1>@example.test'
    ctx = env.context(); p = env.page(ctx); wait_entry(p)
    p.click('#c2c-entry-signup')
    p.fill('#c2c-su-email', evil_mail); p.fill('#c2c-su-password', STRONG); p.fill('#c2c-su-password2', STRONG); p.click('#c2c-do-signup')
    p.wait_for_selector('#c2c-code', timeout=8000)
    time.sleep(0.4)
    check('X22 an email address with HTML in it is shown as plain text', js(p, 'window.__xss') is None and p.query_selector('#c2c-auth img') is None, js(p, 'window.__xss'))
    ctx.close()
    # a hostile team name in the guest save shown in the "bring your progress" dialog and in the account window
    env.reset(); email = uniq('xss'); make_verified_user(env.mock, email)
    ctx = env.context(); p = env.page(ctx); wait_entry(p); p.click('#c2c-guest'); wait_game(p)
    js(p, "() => { var o=window.__game.profile('<img src=x onerror=window.__xss=2>', 10, 3, 4); o.setupDone=true; window.__game.writeProfile(o); }")
    p.click('#c2c-chip'); p.click('#c2c-panel-login')
    p.fill('#c2c-email', email); p.fill('#c2c-password', STRONG); p.click('#c2c-do-login')
    p.wait_for_selector('#c2c-move')
    check('X22 a team name with HTML is shown as plain text in the transfer dialog', js(p, 'window.__xss') is None and p.query_selector('.c2c-card img') is None)
    p.click('#c2c-move'); wait_game(p, 2)
    wait_saved(p, 25)
    p.click('#c2c-chip'); p.wait_for_selector('#c2c-panel-email'); time.sleep(0.3)
    check('X22 ...and in the account window', js(p, 'window.__xss') is None and p.query_selector('.c2c-card img') is None)
    ctx.close()


def t_save_guard_still_works(env):
    section('X23  The existing save protection still works with the new account layer')
    env.reset()
    ctx = env.context(); p = env.page(ctx); wait_entry(p); p.click('#c2c-guest'); wait_game(p); guest_play(p, 1500, 4)
    res = js(p, "(() => { try { localStorage.setItem('c2c-hockey-save-v1', '{broken json'); return 'allowed'; } catch (e) { return e.name; } })()")
    check('X23 writing a damaged profile is refused', res == 'C2CSaveRefused', res)
    check('X23 ...the good profile is still there', profile(p)['coins'] == 1500, profile(p) and profile(p)['coins'])
    res = js(p, "(() => { var o = window.__game.readProfile(); o.coins = 1600; o.updated = Date.now(); try { localStorage.setItem('c2c-hockey-save-v1', JSON.stringify(o)); return 'ok'; } catch (e) { return e.name; } })()")
    check('X23 a normal save is accepted', res == 'ok' and profile(p)['coins'] == 1600, res)
    snaps = js(p, 'C2C._test.snapshots()')
    check('X23 recovery copies are kept before a save is replaced', len(snaps) >= 1, len(snaps))
    ctx.close()


def t_boot_while_server_unreachable(env):
    section('X24  Opening the game while the server cannot be reached (token already expired)')
    env.reset(); env.mock.expires_in = 3
    email = uniq('offboot'); uid = make_verified_user(env.mock, email)
    ctx, p = login_ui(env, email)
    account_play(p, 2000, 3); sync(p)
    time.sleep(4.5)                                   # the saved access token is now expired
    ctx.route(SB + '/**', lambda r: r.abort())        # the cloud cannot be reached at all
    account_play(p, 2100, 4)
    p.reload(); wait_game(p, 3)
    time.sleep(1.5)
    st = status(p)
    banner = p.query_selector('#c2c-banner')
    btxt = banner.text_content() if banner else ''
    check('X24 still the same account, progress intact', st['identity'] == 'user:' + uid and profile(p)['coins'] == 2100, (st['identity'], profile(p)['coins']))
    check('X24 the chip says offline / waiting, NOT "log in again" (the login did not end, the network is down)', 'log in again' not in (chip(p) or '').lower(), chip(p))
    check('X24 no "your login has ended" banner is shown for a plain network outage', 'login has ended' not in btxt, btxt)
    ctx.unroute(SB + '/**')
    env.mock.expires_in = 3600
    js(p, 'window.dispatchEvent(new Event("online"))')
    p.wait_for_function("C2C.status().status==='saved' && C2C.status().dirty.length===0", timeout=60000)
    check('X24 when the network is back the session is renewed by itself and the waiting progress uploads', server_slot(uid)[1] == 2100, server_slot(uid))
    ctx.close()
