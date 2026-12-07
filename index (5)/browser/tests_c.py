"""Only Google and Guest in the code, configuration safety, frames, tokens in the address, security self-check, tabs, hostile text,
and the account "from before" (e-mail login, no Google linked yet)."""
import json, re, time
from pathlib import Path
from lib import *
from common import *


def read_html():
    return REAL_HTML.read_text(encoding='utf-8')


def module_text():
    return (Path(__file__).resolve().parent.parent.parent / 'source' / 'account.js').read_text(encoding='utf-8')


# --------------------------------------------------------------------------------------------------- static code checks
def t_only_google_and_guest_in_code(env):
    section('X01  Only Google and Guest exist in the code (no e-mail, password or other login)')
    mod = module_text()
    html = read_html()
    # everything in the built game outside the inlined supabase-js library
    s = html.index('<script id="c2c-supabase">'); e = html.index('</script>', s) + len('</script>')
    outside = html[:s] + html[e:]
    calls = re.findall(r'signInWithOAuth\s*\(', outside)
    check('exactly one OAuth call exists in the game (outside the library)', len(calls) == 1, len(calls))
    check('...and its provider is "google"', re.search(r"signInWithOAuth\(\{\s*provider:\s*'google'", mod) is not None)
    for api in ['signInWithPassword', 'signUp', 'resetPasswordForEmail', 'verifyOtp', 'updateUser', 'resend', 'signInWithIdToken', 'signInWithSSO', 'signInAnonymously',
                'signInWithOtp', 'signInWithWeb3', 'linkIdentity', 'signInWithPhone']:
        n = len(re.findall(r'\b' + api + r'\s*\(', outside))
        check(f'game code calls {api}: {n} time(s)', n == 0, n)
    check('no password or e-mail input exists in the account module', not re.search(r"type:\s*'(password|email)'", mod), re.findall(r"type:\s*'(?:password|email)'", mod))
    for word in ['Continue with Email', 'Create account', 'Forgot your password', 'Forgot Password', 'Log in</', "'Log in'", 'emailCodes', 'passwordBreachCheck', 'Captcha', 'Throttle', 'passwordProblem', 'signInWithPassword']:
        check(f'the module no longer contains "{word}"', word not in mod, word)
    prov_words = re.findall(r"(?i)provider\s*[:=]+\s*['\"](?!google|email)(\w+)['\"]", mod)
    check('no other provider name is used as a provider in the account module', not prov_words, prov_words)
    brand = re.findall(r'(?i)continue with (apple|facebook|microsoft|github|twitter|discord|linkedin|amazon)', outside)
    check('no "Continue with <other provider>" text anywhere in the game', not brand, brand)
    check('the Google button text exists', 'Continue with Google' in mod)
    check('the account module defines the two entry buttons (Google, Guest)', all(x in mod for x in ["'Continue with Google'", "'Continue as Guest'"]))
    # secrets
    check('no JWT-shaped key is hard-coded anywhere in the built file', not re.search(r'eyJ[A-Za-z0-9_-]{15,}\.eyJ[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{10,}', outside))
    check('no Google OAuth client secret (GOCSPX-...) in the built file', 'GOCSPX-' not in html)
    check('no database connection string or service key in the built file', not re.search(r'postgres(ql)?://|SUPABASE_SERVICE|service_role_key', outside, re.I) and not re.search(r"service_role['\"]?\s*[:=]\s*['\"]ey", outside))
    cfg = re.search(r'<script id="c2c-config">(.*?)</script>', html, re.S).group(1)
    c0 = json.loads(re.search(r'window\.C2C_CONFIG=window\.C2C_CONFIG\|\|(\{.*\});', cfg, re.S).group(1))
    check('the shipped settings line holds no private key: the key is empty or a public sb_publishable_ key, the address is empty or a bare https Supabase address, and they come as a pair',
          (c0['supabaseKey'] == '' or c0['supabaseKey'].startswith('sb_publishable_')) and (c0['supabaseUrl'] == '' or bool(re.fullmatch(r'https://[a-z0-9]{20}\.supabase\.co', c0['supabaseUrl']))) and bool(c0['supabaseUrl']) == bool(c0['supabaseKey']), cfg[:300])
    check('the settings line has exactly the keys of the Google-only version', set(c0) == {'supabaseUrl', 'supabaseKey', 'siteUrl', 'multiplayerUrl', 'paymentsEnabled', 'gameVersion', 'env', 'googleLogin', 'googleLogoUrl', 'allowEmbeddingFrom'}, sorted(c0))
    check('the module never writes a password to storage', not re.search(r"(rawSet|setItem)\([^)]*pass(word)?", mod, re.I))


def t_google_logo_setting(env):
    section('X01  The Google logo setting: only a safe address is accepted, otherwise a plain "G"')
    env.reset()
    ctx = env.context(); p = env.page(ctx); wait_entry(p)
    ok = js(p, "['', 'google-g.svg', '/img/google-g.svg', 'https://example.test/g.svg', 'data:image/svg+xml;base64,PHN2Zz48L3N2Zz4='].map(u => C2C._test.logoUrlOk(u))")
    bad = js(p, "['javascript:alert(1)', '//evil.test/g.svg', 'http://example.test/g.svg', 'data:text/html;base64,PGgxPg==', 'file:///etc/passwd', 'blob:abc', ' google.svg', 'x\" onerror=\"alert(1)'].map(u => C2C._test.logoUrlOk(u))")
    check('safe addresses are accepted (a file on the site, https, an inline image) and the empty value means "plain G mark"', ok == [False, True, True, True, True], ok)
    check('javascript:, protocol-relative, http:, html data:, file:, blob:, spaces and quotes are all refused', not any(bad), bad)
    ctx.close()
    # with a logo address that does not load, the plain mark is shown instead (nothing breaks)
    env.reset()
    ctx = env.context({'__merge': 1, 'googleLogoUrl': 'missing-google-logo.svg'}); p = env.page(ctx); wait_entry(p)
    p.wait_for_function("document.querySelector('#c2c-google .c2c-gbadge')", timeout=10000)
    check('a logo file that cannot be loaded falls back to the plain "G" mark', p.query_selector('#c2c-google .c2c-gbadge') is not None and p.query_selector('#c2c-google img.c2c-gmark') is None)
    check('...the button still works and says Continue with Google', 'Continue with Google' in p.text_content('#c2c-google') and not p.is_disabled('#c2c-google'))
    ctx.close()
    env.reset()
    ctx = env.context({'__merge': 1, 'googleLogoUrl': 'javascript:alert(1)'}); p = env.page(ctx); wait_entry(p)
    check('an unsafe logo address is never used (plain mark, no <img>)', p.query_selector('#c2c-google img') is None and p.query_selector('#c2c-google .c2c-gbadge') is not None)
    ctx.close()


def t_non_google_provider_never_shown(env):
    section('X01  Even if Supabase has other providers switched on, the game offers none of them')
    env.reset(); env.mock.settings['extra_providers'] = ['facebook', 'apple', 'azure']; env.mock.settings['email'] = True
    ctx = env.context(); p = env.page(ctx); wait_entry(p)
    txt = (p.text_content('#c2c-entry') or '').lower()
    check('entry screen has no Facebook/Apple/Microsoft/e-mail entry even when enabled on the server', not re.search(r'facebook|apple|microsoft|azure|e-mail login|password', txt), txt[:200])
    r = js(p, 'C2C.securityCheck()')
    bad = [x for x in r['rows'] if 'No other login provider' in x['check']]
    check('the security self-check reports the extra providers as FAIL', bool(bad) and bad[0]['status'] == 'FAIL' and 'facebook' in bad[0]['detail'], bad)
    check('...and tells the owner how to switch them off', bool(bad) and 'Authentication' in bad[0]['fix'], bad)
    em = [x for x in r['rows'] if x['check'].startswith('E-mail and password sign-in')]
    check('the security self-check reports a still-switched-on Email provider as FAIL', bool(em) and em[0]['status'] == 'FAIL', em)
    check('...and tells the owner where to switch it off (and when)', bool(em) and 'Email' in em[0]['fix'] and 'Google' in em[0]['fix'], em)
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
        check(f'X02 {label}: the account window explains why, in plain words', 'PRIVATE' in t.upper() or 'not the public key' in t.lower(), t[:200])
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
    section('X07  The game inside another site\'s frame cannot be used to sign in')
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
    # a code that was really issued for ANOTHER browser (stolen link): this browser has no matching code verifier
    env.reset()
    email = uniq('stolen')
    ctxV, V = start_guest(env, 100, 1)                               # the victim's browser starts a Google sign-in ...
    google_as(env, email)
    grabbed = []

    def grab(route, request):                                        # the answer from Google's side is copied for the attacker; the victim's page never gets it
        r = route.fetch(max_redirects=0)
        loc = r.headers.get('location')
        if loc:
            grabbed.append(loc)
        route.abort()
    V.route(re.compile(r'/auth/v1/callback\?'), grab)
    V.click('#c2c-chip'); V.click('#c2c-panel-google')
    for _ in range(100):
        if grabbed:
            break
        V.wait_for_timeout(100)                                      # (pumps the browser events; time.sleep would not)
    code_url = grabbed[0] if grabbed else None
    ctxV.close()
    if code_url:
        ctxA = env.context(); A = env.page(ctxA, goto=False)             # ... and the attacker opens the victim's return link in another browser
        A.goto(code_url)
        wait_entry(A)
        check('X04 a return link made for another browser (no matching code verifier) signs nobody in', js(A, 'C2C._test.session()') is None and status(A)['identity'] == 'guest', status(A))
        check('X04 ...and leaves nothing in the address bar', 'code=' not in A.url, A.url)
        ctxA.close()
    else:
        check('X04 (could not capture the return link in this run)', False, grabbed[:3])


# --------------------------------------------------------------------------------------------------- Supabase settings that make signing in unsafe
def t_anonymous_signins_flagged(env):
    section('X05  Anonymous sign-ins switched on in Supabase: the self-check says FAIL')
    env.reset(); env.mock.settings['anonymous'] = True
    ctx = env.context(); p = env.page(ctx); wait_entry(p)
    r = js(p, 'C2C.securityCheck()')
    row = [x for x in r['rows'] if x['check'].startswith('Anonymous sign-ins')]
    check('X05 the security self-check shows FAIL when anonymous sign-ins are on', bool(row) and row[0]['status'] == 'FAIL', row)
    ctx.close()


def t_security_check_good_and_bad(env):
    section('X13  Security self-check (what a visitor with only the public key can see)')
    env.reset()
    ctx = env.context(); p = env.page(ctx); wait_entry(p)
    r = js(p, 'C2C.securityCheck()')
    fails = [x for x in r['rows'] if x['status'] == 'FAIL']
    check('X13 well-configured project (Google on, E-mail off): no FAIL rows', not fails, fails)
    names = [x['check'] for x in r['rows']]
    check('X13 ...it checked: e-mail provider off, other providers, anonymous sign-in, anonymous RPC access, table exposure',
          all(any(k in n for n in names) for k in ['E-mail and password sign-in', 'No other login provider', 'Anonymous sign-ins', 'Not-signed-in visitors', 'No table can be READ']), names)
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
    check('X13 a public table readable with the public key is reported as FAIL, by name', bool(row) and row[0]['status'] == 'FAIL' and 'leaky_demo' in row[0]['detail'], row)
    ctx.close()
    c = pg(DB); c.cursor().execute('drop table public.leaky_demo'); c.close()


def t_security_check_signed_in(env):
    section('X13  Security self-check when signed in with Google')
    env.reset()
    email = uniq('selfcheck')
    ctx, p = login_ui(env, email)
    r = js(p, 'C2C.securityCheck()')
    sess = [x for x in r['rows'] if x['area'] == 'Session' and x['check'].startswith('Signed in:')]
    check('X13 signed in with Google: the save functions answer for this account', bool(sess) and sess[0]['status'] == 'PASS', sess)
    check('X13 ...and it names the sign-in method Google', bool(sess) and 'Google' in sess[0]['detail'], sess)
    ctx.close()


# --------------------------------------------------------------------------------------------------- tabs
def t_two_tabs(env):
    section('X08  Two tabs: a change of account in one tab is picked up by the other')
    env.reset()
    email = uniq('tabs')
    ctx = env.context(); t1 = env.page(ctx); wait_entry(t1); t1.click('#c2c-guest'); wait_game(t1); guest_play(t1, 600, 2)
    t2 = env.page(ctx); wait_game(t2)       # a second tab, same guest identity
    b2 = js(t2, 'window.__boot')
    google_from_panel(env, t1, email)
    wait_sel(t1, '#c2c-move'); t1.click('#c2c-move')
    wait_account(t1)
    uid = uid_of(email)
    t2.wait_for_function(f"window.__boot > {b2} && document.getElementById('menu').dataset.ready==='1'", timeout=25000)
    check('X08 the other tab reloaded by itself after the account changed', js(t2, 'window.__boot') > b2)
    check('X08 both tabs now show the same account identity', status(t1)['identity'] == status(t2)['identity'] == 'user:' + uid, (status(t1)['identity'], status(t2)['identity']))
    check('X08 the other tab shows the moved progress (600 coins), not its old guest copy', profile(t2)['coins'] == 600, profile(t2)['coins'])
    ctx.close()


def t_sign_out_everywhere(env):
    section('X12  "Sign out on all devices" ends the other device\'s login too')
    env.reset()
    email = uniq('all')
    ctxA, A = login_ui(env, email); ctxB, B = login_ui(env, email)
    uid = uid_of(email)
    check('X12 two devices are logged in (two sessions on the server)', dbq("select count(*) from auth.sessions where user_id=%s", (uid,))[0][0] == 2)
    b0 = js(A, 'window.__boot')
    A.click('#c2c-chip'); A.click('#c2c-signout-all'); A.click('#c2c-yes')
    wait_identity(A, 'guest', min_boot=b0 + 1)
    check('X12 all sessions of the account were ended on the server', dbq("select count(*) from auth.sessions where user_id=%s", (uid,))[0][0] == 0)
    account_play(B, 4444, 9)
    js(B, 'C2C.syncNow()')
    B.wait_for_function("C2C.status().status==='signin'", timeout=25000)
    check('X12 the other device can no longer save to the cloud and asks to sign in again', 'sign in again' in (chip(B) or '').lower(), chip(B))
    check('X12 nothing from the ended session reached the server', server_slot(uid) is None or server_slot(uid)[1] != 4444, server_slot(uid))
    ctxA.close(); ctxB.close()


# --------------------------------------------------------------------------------------------------- hostile text
def t_no_script_injection(env):
    section('X22  Hostile text in an email address or a team name is shown as text, never run')
    env.reset()
    evil_mail = 'x<img/src=x/onerror=window.__xss=1>@example.test'
    ctx, p = login_ui(env, evil_mail, name='<b>Evil</b>')
    p.click('#c2c-chip'); p.wait_for_selector('#c2c-panel-email'); time.sleep(0.3)
    check('X22 an email address with HTML in it is shown as plain text in the account window', js(p, 'window.__xss') is None and p.query_selector('.c2c-card img') is None, js(p, 'window.__xss'))
    check('X22 ...the text itself is there, unchanged', '<img' in (p.text_content('#c2c-panel-email') or ''), p.text_content('#c2c-panel-email'))
    ctx.close()
    # a hostile team name in the guest save shown in the "bring your progress" dialog and in the account window
    env.reset(); email = uniq('xss')
    ctx = env.context(); p = env.page(ctx); wait_entry(p); p.click('#c2c-guest'); wait_game(p)
    js(p, "() => { var o=window.__game.profile('<img src=x onerror=window.__xss=2>', 10, 3, 4); o.setupDone=true; window.__game.writeProfile(o); }")
    google_from_panel(env, p, email)
    wait_sel(p, '#c2c-move')
    check('X22 a team name with HTML is shown as plain text in the transfer dialog', js(p, 'window.__xss') is None and p.query_selector('.c2c-card img') is None)
    p.click('#c2c-move'); wait_account(p)
    wait_saved(p, 25)
    p.click('#c2c-chip'); p.wait_for_selector('#c2c-panel-email'); time.sleep(0.3)
    check('X22 ...and in the account window', js(p, 'window.__xss') is None and p.query_selector('.c2c-card img') is None)
    ctx.close()


def t_save_guard_still_works(env):
    section('X23  The existing save protection still works with the account layer')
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
    email = uniq('offboot')
    ctx, p = login_ui(env, email)
    uid = uid_of(email)
    account_play(p, 2000, 3); sync(p)
    time.sleep(4.5)                                   # the saved access token is now expired
    ctx.route(SB + '/**', lambda r: r.abort())        # the cloud cannot be reached at all
    account_play(p, 2100, 4)
    b0 = js(p, 'window.__boot')
    p.reload(); wait_game(p, b0 + 1)
    time.sleep(1.5)
    st = status(p)
    banner = p.query_selector('#c2c-banner')
    btxt = banner.text_content() if banner else ''
    check('X24 still the same account, progress intact', st['identity'] == 'user:' + uid and profile(p)['coins'] == 2100, (st['identity'], profile(p)['coins']))
    check('X24 the chip says offline / waiting, NOT "sign in again" (the login did not end, the network is down)', 'sign in' not in (chip(p) or '').lower(), chip(p))
    check('X24 no "your login has ended" banner is shown for a plain network outage', 'login has ended' not in btxt, btxt)
    ctx.unroute(SB + '/**')
    env.mock.expires_in = 3600
    js(p, 'window.dispatchEvent(new Event("online"))')
    p.wait_for_function("C2C.status().status==='saved' && C2C.status().dirty.length===0", timeout=60000)
    check('X24 when the network is back the session is renewed by itself and the waiting progress uploads', server_slot(uid)[1] == 2100, server_slot(uid))
    ctx.close()


# --------------------------------------------------------------------------------------------------- the account "from before"
def t_legacy_account_is_protected(env):
    section('L01  An account from before (e-mail login, no Google yet): nothing is deleted, nothing loops, the player is told what to do')
    env.reset()
    email = uniq('legacy')
    ctx, p, uid = make_legacy_player(env, email, 1000, 2, 'Old Club')
    before = dbq("select revision, coins, sha256 from c2c.save_slots where user_id=%s and slot='profile'", (uid,))
    hist0 = dbq("select count(*) from c2c.save_history where user_id=%s", (uid,))[0][0]
    check('L01 the game starts and runs for this player (not blocked)', js(p, 'window.__game.started') is True)
    check('L01 the chip says "Sign in with Google"', 'sign in with google' in (chip(p) or '').lower(), chip(p))
    p.wait_for_selector('#c2c-banner')
    btxt = p.text_content('#c2c-banner')
    check('L01 a banner explains it: Google only now, same address, progress safe on this device', 'Google' in btxt and 'same email address' in btxt and 'safe on this device' in btxt, btxt)
    check('L01 the banner offers Continue with Google', 'Continue with Google' in btxt)
    check('L01 the progress on this device is intact (1000 coins)', profile(p)['coins'] == 1000, profile(p)['coins'])
    check('L01 the module remembers that this account has no Google login yet', js(p, 'C2C._test.meta().legacy') is not None and js(p, 'C2C._test.meta().legacy.uid') == uid, js(p, 'C2C._test.meta().legacy'))
    # the player keeps playing: nothing is uploaded, nothing is lost, and the browser does not hammer the server
    account_play(p, 1300, 3, 'Old Club')
    js(p, 'C2C.syncNow()'); time.sleep(1.0)
    n0 = len([r for r in env.mock.log if r[1].startswith('/rest/v1/rpc/')])
    time.sleep(6)
    n1 = len([r for r in env.mock.log if r[1].startswith('/rest/v1/rpc/')])
    check('L01 no retry loop: no further save-server calls while waiting for Google', n1 == n0, (n0, n1))
    check('L01 the new progress stays on this device and is marked as waiting', profile(p)['coins'] == 1300 and 'profile' in status(p)['dirty'], (profile(p)['coins'], status(p)['dirty']))
    after = dbq("select revision, coins, sha256 from c2c.save_slots where user_id=%s and slot='profile'", (uid,))
    check('L01 the cloud progress of the old account was not changed', after == before, (before, after))
    check('L01 no history row was added or removed', dbq("select count(*) from c2c.save_history where user_id=%s", (uid,))[0][0] == hist0)
    check('L01 the old account still exists with its e-mail login', users_with(email) == 1 and providers_of(uid) == ['email'], providers_of(uid))
    p.click('#c2c-chip'); p.wait_for_selector('#c2c-google-needed')
    check('L01 the account window shows the Google needed box with a Google button', p.query_selector('#c2c-panel-google') is not None and 'Not Google yet' in p.text_content('.c2c-card'), p.text_content('.c2c-card')[:300])
    check('L01 ...and no "Save to cloud now" button that could only fail', p.query_selector('#c2c-sync-now') is None)
    check('L01 no uncaught page errors', not p.errs, p.errs)
    ctx.close()


def t_legacy_same_gmail_resumes(env):
    section('L02  The old account signs in with Google using the same address: same account, progress uploaded, nothing lost')
    env.reset()
    email = uniq('legacyok')
    ctx, p, uid = make_legacy_player(env, email, 1000, 2, 'Old Club')
    account_play(p, 1500, 4, 'Old Club')
    p.wait_for_selector('#c2c-banner'); p.click('#c2c-banner .btn.go')
    p.wait_for_selector('#c2c-google-2')
    google_as(env, email)
    p.click('#c2c-google-2')
    wait_js(p, "window.C2C && C2C.status().status==='saved' && C2C.status().dirty.length===0", 45)
    check('L02 the very same account is used (same id, no new account)', status(p)['identity'] == 'user:' + uid and users_with(email) == 1, status(p)['identity'])
    check('L02 a Google login is now linked to it', providers_of(uid) == ['email', 'google'], providers_of(uid))
    check('L02 the progress made while waiting (1500 coins) was uploaded', server_slot(uid)[1] == 1500, server_slot(uid))
    hist = dbq("select coins from c2c.save_history where user_id=%s and slot='profile'", (uid,))
    check('L02 the earlier cloud version (1000 coins) is kept in the history', any(h[0] == 1000 for h in hist), hist)
    check('L02 the sign-in method is now Google', status(p)['method'] == 'Google', status(p)['method'])
    check('L02 the "Google needed" state is gone', js(p, 'C2C._test.meta().legacy') is None and 'sign in with google' not in (chip(p) or '').lower(), (js(p, 'C2C._test.meta().legacy'), chip(p)))
    check('L02 no uncaught page errors', not p.errs, p.errs)
    ctx.close()


def t_legacy_different_gmail_offers_transfer(env):
    section('L03  The old account\'s player signs in with a DIFFERENT Google address: the progress on this device is offered, nothing is deleted')
    env.reset()
    email = uniq('legacyold'); other = uniq('legacynew')
    ctx, p, uid1 = make_legacy_player(env, email, 1000, 2, 'Old Club')
    before = dbq("select revision, coins, sha256 from c2c.save_slots where user_id=%s and slot='profile'", (uid1,))
    p.wait_for_selector('#c2c-banner'); p.click('#c2c-banner .btn.go')
    p.wait_for_selector('#c2c-google-2')
    google_as(env, other)
    p.click('#c2c-google-2')
    wait_sel(p, '#c2c-move')
    card = p.text_content('.c2c-card')
    check('L03 the player is offered to bring the earlier progress along', 'Bring your earlier progress' in card and 'earlier account' in card, card[:300])
    check('L03 the dialog names the old team and the coins', 'Old Club' in card, card[:300])
    check('L03 the old account\'s cloud progress is untouched at this point', dbq("select revision, coins, sha256 from c2c.save_slots where user_id=%s and slot='profile'", (uid1,)) == before)
    b0 = js(p, 'window.__boot')
    p.click('#c2c-move')
    p.wait_for_function("window.__boot>=%d && document.getElementById('menu').dataset.ready==='1'" % (b0 + 1), timeout=30000)
    uid2 = uid_of(other)
    check('L03 a new account for the new Google address was created', uid2 != uid1 and users_with(other) == 1, (uid1, uid2))
    wait_js(p, "C2C.status().transfer === null && C2C.status().status==='saved'", 45)
    check('L03 the progress was moved into the new account (1000 coins, same team)', server_slot(uid2)[1] == 1000, server_slot(uid2))
    check('L03 the old account is untouched in the cloud (same revision, coins and hash)', dbq("select revision, coins, sha256 from c2c.save_slots where user_id=%s and slot='profile'", (uid1,)) == before)
    check('L03 the old account still exists', users_with(email) == 1 and providers_of(uid1) == ['email'], providers_of(uid1))
    ids = js(p, 'C2C._test.identities()')
    check('L03 a copy of the earlier progress is kept on this device and marked as transferred (kept, not deleted)', any(i['id'] == 'user:' + uid1 and i.get('transferredTo') == uid2 for i in ids), [(i['id'], i.get('transferredTo')) for i in ids])
    check('L03 no uncaught page errors', not p.errs, p.errs)
    ctx.close()
    # "Start fresh" keeps the earlier progress too
    env.reset()
    email = uniq('legacyold2'); other = uniq('legacynew2')
    ctx, p, uid1 = make_legacy_player(env, email, 2222, 5, 'Keep Me FC')
    p.wait_for_selector('#c2c-banner'); p.click('#c2c-banner .btn.go')
    p.wait_for_selector('#c2c-google-2')
    google_as(env, other)
    p.click('#c2c-google-2')
    wait_sel(p, '#c2c-fresh')
    b0 = js(p, 'window.__boot')
    p.click('#c2c-fresh')
    p.wait_for_function("window.__boot>=%d && document.getElementById('menu').dataset.ready==='1'" % (b0 + 1), timeout=30000)
    ids = js(p, 'C2C._test.identities()')
    kept = [i for i in ids if i['id'] == 'user:' + uid1]
    check('L03 "Start fresh": the earlier progress is still kept on this device (2222 coins)', bool(kept) and '2222' in (kept[0]['slots'].get('profile') or ''), [(i['id']) for i in ids])
    check('L03 "Start fresh": the old account\'s cloud progress is untouched', server_slot(uid1)[1] == 2222, server_slot(uid1))
    ctx.close()


def t_legacy_session_lost_different_gmail(env):
    section('L04  The old account\'s login on this device is gone: a different Google address is still offered the progress')
    env.reset()
    email = uniq('legacylost'); other = uniq('legacylost2')
    ctx, p, uid1 = make_legacy_player(env, email, 1000, 2, 'Lost Login FC', keep_login=False)
    p.wait_for_selector('#c2c-banner')
    btxt = p.text_content('#c2c-banner')
    check('L04 the player is told the login has ended and offered Continue with Google', 'login has ended' in btxt and 'Continue with Google' in btxt, btxt)
    check('L04 the progress on this device is intact', profile(p)['coins'] == 1000, profile(p)['coins'])
    p.click('#c2c-banner .btn.go')
    p.wait_for_selector('#c2c-google-2')
    google_as(env, other)
    p.click('#c2c-google-2')
    wait_sel(p, '#c2c-move')
    check('L04 the earlier progress is offered to the new Google account', 'Bring your earlier progress' in p.text_content('.c2c-card'), p.text_content('.c2c-card')[:200])
    check('L04 the old account is untouched in the cloud', server_slot(uid1)[1] == 1000, server_slot(uid1))
    ctx.close()


def t_other_google_account_is_not_offered_progress(env):
    section('L05  Between two ordinary Google accounts on one device, nobody is offered the other\'s progress')
    env.reset()
    ea, eb = uniq('alice'), uniq('bob')
    ctx, p = login_ui(env, ea)
    ua = uid_of(ea)
    account_play(p, 7777, 9, 'Alice FC'); sync(p)
    js(p, "localStorage.removeItem('c2c-auth')")                 # Alice's login on this device ends (for example the browser was cleaned)
    b0 = js(p, 'window.__boot')
    p.reload(); wait_game(p, b0 + 1)
    p.wait_for_selector('#c2c-banner'); p.click('#c2c-banner .btn.go')
    p.wait_for_selector('#c2c-google-2')
    google_as(env, eb)
    p.click('#c2c-google-2')
    wait_account(p)
    check('L05 Bob is signed in as himself', status(p)['identity'] == 'user:' + uid_of(eb), status(p)['identity'])
    check('L05 Bob was NOT offered Alice\'s progress, and does not have it', p.query_selector('#c2c-move') is None and profile(p)['coins'] != 7777 and 'Alice' not in json.dumps(profile(p)), profile(p) and profile(p).get('coins'))
    check('L05 Alice\'s cloud progress is untouched', server_slot(ua)[1] == 7777, server_slot(ua))
    ctx.close()
