"""Helpers shared by the browser tests: sign in with Google through the real screens, quick "play", reads from the server."""
import hashlib, json, time
from lib import *


# ------------------------------------------------------------------------------------------------ waiting
def wait_js(p, expr, timeout=40):
    """Poll a page expression until it is truthy; the page may be navigating (to Google and back) meanwhile."""
    t0, last = time.time(), None
    while time.time() - t0 < timeout:
        try:
            v = p.evaluate(expr)
            if v:
                return v
        except Exception as e:
            last = e
        time.sleep(0.3)
    raise TimeoutError('condition never became true: ' + expr + ' ' + str(last or ''))


def wait_account(p, timeout=45):
    """After "Continue with Google" the page leaves, comes back with a one-time code, the module signs the player in and
    reloads into the account. Done when the game runs and the module says it is an account."""
    cond = ("window.C2C && C2C.status().identity.indexOf('user:') === 0 && document.getElementById('menu') "
            "&& document.getElementById('menu').dataset.ready === '1'")
    t0, last = time.time(), None
    while time.time() - t0 < timeout:
        try:
            p.wait_for_function(cond, timeout=3000)
            return
        except Exception as e:      # the page is navigating: look again
            last = e
            time.sleep(0.3)
    raise last or TimeoutError('the account never became ready')


def wait_sel(p, sel, timeout=45, state='visible'):
    """wait_for_selector that keeps waiting while the page is going to Google and back (several navigations in a row)."""
    t0, last = time.time(), None
    while time.time() - t0 < timeout:
        try:
            return p.wait_for_selector(sel, state=state, timeout=3000)
        except Exception as e:
            last = e
            time.sleep(0.3)
    raise last or TimeoutError('no element: ' + sel)


def wait_identity(p, ident, timeout=45, min_boot=0):
    """The game runs and the module says the browser is this identity ('guest' or 'user:<id>').
    min_boot: the page must also have been (re)loaded this many times in this tab (the account module changes its
    identity first and reloads a moment later)."""
    cond = ("window.C2C && C2C.status().identity === %s && window.__boot >= %d && document.getElementById('menu') && document.getElementById('menu').dataset.ready === '1'" % (json.dumps(ident), min_boot))
    t0, last = time.time(), None
    while time.time() - t0 < timeout:
        try:
            p.wait_for_function(cond, timeout=3000)
            return
        except Exception as e:
            last = e
            time.sleep(0.3)
    raise last or TimeoutError('identity never became ' + ident)


def wait_saved(p, timeout=15):
    p.wait_for_function("C2C.status().status==='saved' && C2C.status().dirty.length===0", timeout=timeout * 1000)


def sync(p):
    js(p, 'C2C.syncNow()')
    wait_saved(p)


# ------------------------------------------------------------------------------------------------ signing in
def login_ui(env, email, ctx=None, cfg=None, name='Google Player'):
    """A clean browser profile: first screen -> Continue with Google as this person. Returns (ctx, page) once the game runs in the account."""
    ctx = ctx or env.context(cfg)
    p = env.page(ctx)
    wait_entry(p)
    sign_in_entry(env, p, email, name)
    wait_account(p)
    return ctx, p


def google_from_panel(env, p, email, name='Google Player'):
    """A guest opens the account window and presses Continue with Google."""
    google_as(env, email, name)
    p.click('#c2c-chip')
    p.click('#c2c-panel-google')


def start_guest(env, coins=1234, gp=3, cfg=None):
    ctx = env.context(cfg); p = env.page(ctx); wait_entry(p)
    p.click('#c2c-guest'); wait_game(p)
    guest_play(p, coins, gp)
    p.wait_for_selector('#c2c-chip')
    return ctx, p


# ------------------------------------------------------------------------------------------------ playing
def account_play(p, coins, gp=1, team='Account Team'):
    js(p, "([c,g,t]) => { var o=window.__game.profile(t, c, g, 6); o.setupDone=true; window.__game.writeProfile(o); }", [coins, gp, team])


# ------------------------------------------------------------------------------------------------ the server's view
def server_slot(uid, slot='profile'):
    r = dbq("select revision, coins, sha256, summary from c2c.save_slots where user_id=%s and slot=%s", (uid, slot))
    return r[0] if r else None


def uid_of(email):
    return str(dbq("select id from auth.users where lower(email)=lower(%s)", (email,))[0][0])


def users_with(email):
    return dbq("select count(*) from auth.users where lower(email)=lower(%s)", (email,))[0][0]


def providers_of(uid):
    return sorted(r[0] for r in dbq("select provider from auth.identities where user_id=%s", (uid,)))


def rpc_call(fn, token, body, key=ANON_KEY):
    r = rest('/rest/v1/rpc/' + fn, token=token, body=body, key=key)
    try:
        return r.status_code, r.json()
    except Exception:
        return r.status_code, r.text


def slot_payload(coins, gp=1, name='X'):
    prof = {'version': 1, 'team': {'id': 't1', 'city': name, 'name': 'T'}, 'roster': {'players': [{'id': 'a'}]}, 'coins': coins, 'record': {'gp': gp}, 'history': [], 'packsOpened': 0, 'created': 1, 'updated': 2}
    text = json.dumps(prof)
    return dict(p_slot='profile', p_base_revision=0, p_data=text, p_sha256=hashlib.sha256(text.encode()).hexdigest(), p_format_version=1, p_game_version='t', p_device_id='dev', p_summary={}, p_force=False, p_reason=None), text


# ------------------------------------------------------------------------------------------------ an account "from before"
def make_legacy_player(env, email, coins=1000, gp=2, team='Old Club', keep_login=True):
    """The situation of a player who made an account with e-mail and password before the game became Google-only, and
    whose progress is already in the cloud: the account has NO Google login linked, but the browser still holds a valid login.

    How it is built: the account is created with an e-mail identity only; the player signs in with Google once (the fake
    Supabase links the Google login to the account with the same address, as Supabase does) just to put real progress in the
    cloud through the real screens and the real save functions; then the Google link is taken away again and the browser's
    stored login and account data are rewritten the way the older version left them (no mention of Google).
    keep_login=False: the browser has also lost its stored login (an expired or cleaned session), so the game starts
    with "your login has ended" and has never had the chance to learn from the server that this account has no Google login.
    Returns (ctx, page, uid): the page has been reloaded and is running in the 'Google needed' (or 'login ended') state."""
    uid = make_verified_user(env.mock, email, provider='email')
    ctx, p = login_ui(env, email)
    account_play(p, coins, gp, team); sync(p)
    env.mock.q("delete from auth.identities where user_id=%s and provider='google'", (uid,))
    env.mock.q("update auth.users set raw_app_meta_data = %s::jsonb where id=%s", (json.dumps({'provider': 'email', 'providers': ['email']}), uid))
    js(p, """() => {
        const a = JSON.parse(localStorage.getItem('c2c-auth'));
        a.user.identities = (a.user.identities || []).filter(i => i.provider === 'email');
        a.user.app_metadata = { provider: 'email', providers: ['email'] };
        localStorage.setItem('c2c-auth', JSON.stringify(a));
        const m = JSON.parse(localStorage.getItem('c2c-account-v1'));
        delete m.google; delete m.legacy;
        localStorage.setItem('c2c-account-v1', JSON.stringify(m));
    }""")
    if not keep_login:
        js(p, "localStorage.removeItem('c2c-auth')")
    b0 = js(p, 'window.__boot')
    p.reload()
    wait_game(p, b0 + 1)
    p.wait_for_function("C2C.status().status === '%s'" % ('google' if keep_login else 'signin'), timeout=30000)
    return ctx, p, uid
