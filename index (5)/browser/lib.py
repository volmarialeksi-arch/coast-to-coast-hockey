"""Shared pieces for the browser tests: database, fake Supabase, web server, browser helpers, result log."""
import functools, http.server, json, os, re, socketserver, sys, threading, time, traceback, uuid
from pathlib import Path

import psycopg2
from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from mock_supabase import MockSupabase, ANON_KEY, SERVICE_KEY, JWT_SECRET  # noqa: E402

PKG = HERE.parent.parent / 'supabase'
REAL_HTML = HERE.parent.parent / 'coast-to-coast-hockey_44.html'
SHOT_DIR = HERE.parent / 'results'      # where the entry-screen pictures are written
PG = dict(host='127.0.0.1', port=54329)
DB = 'c2c_e2e'
SITE_PORT, SB_PORT, OTHER_PORT = 8765, 54399, 8766
SITE = f'http://127.0.0.1:{SITE_PORT}'
SB = f'http://127.0.0.1:{SB_PORT}'
OTHER = f'http://127.0.0.1:{OTHER_PORT}'

BASE_CONFIG = dict(supabaseUrl=SB, supabaseKey=ANON_KEY, siteUrl='', multiplayerUrl='', paymentsEnabled=False, gameVersion='v44-test', env='test',
                   googleLogin=True, googleLogoUrl='', allowEmbeddingFrom=[])

STRONG = 'purple otter drinks cold milk'   # only used to create an old-style (e-mail) account for the "account from before" tests


# ---------------------------------------------------------------------------------- results
RESULTS = []
CURRENT = {'group': ''}


def check(name, ok, detail=''):
    RESULTS.append(dict(group=CURRENT['group'], name=name, ok=bool(ok), detail=str(detail)[:900]))
    print(('  PASS  ' if ok else '  FAIL  ') + f'{name}' + ('' if ok else f'\n          -> {str(detail)[:600]}'), flush=True)
    return bool(ok)


def section(title):
    CURRENT['group'] = title
    print(f'\n== {title}', flush=True)


# ---------------------------------------------------------------------------------- database
def pg(dbname, user='postgres'):
    c = psycopg2.connect(dbname=dbname, user=user, **PG)
    c.autocommit = True
    return c


def build_database():
    c = pg('postgres')
    cur = c.cursor()
    cur.execute(f'drop database if exists {DB} with (force)')
    cur.execute(f'create database {DB}')
    c.close()
    shim = (PKG / 'tests' / '00_supabase_shim.sql').read_text().replace('on database postgres', f'on database {DB}')
    c = pg(DB); c.cursor().execute(shim); c.close()
    c = pg(DB, 'supa_owner'); c.cursor().execute((PKG / '01_install.sql').read_text()); c.close()
    # the Google-only rule of the save functions (the same file that was applied to the live project)
    c = pg(DB, 'supa_owner'); c.cursor().execute((PKG / '03_google_only.sql').read_text()); c.close()


def dbq(sql, params=None):
    c = pg(DB)
    try:
        cur = c.cursor()
        cur.execute(sql, params)
        return cur.fetchall() if cur.description else []
    finally:
        c.close()


# ---------------------------------------------------------------------------------- web servers
class Quiet(http.server.BaseHTTPRequestHandler):
    routes = {}
    extra_headers = {}

    def log_message(self, *a):
        pass

    def do_GET(self):
        path = self.path.split('?')[0]
        f = self.routes.get(path)
        if not f:
            self.send_response(404); self.end_headers(); return
        data = f.read_bytes()
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        for k, v in self.extra_headers.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)


def make_site(port, routes, headers=None):
    h = type('H', (Quiet,), {'routes': routes, 'extra_headers': headers or {}})
    class S(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True
        allow_reuse_address = True
    srv = S(('127.0.0.1', port), h)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


# ---------------------------------------------------------------------------------- the environment
class Env:
    def __init__(self):
        build_database()
        self.mock = MockSupabase(DB, SITE, SB_PORT)
        self.mock.start()
        self.site = make_site(SITE_PORT, {'/harness.html': HERE / 'harness.html', '/game.html': REAL_HTML, '/': HERE / 'harness.html'})
        self.other = make_site(OTHER_PORT, {'/frame.html': HERE / 'frame.html'})
        self.pw = sync_playwright().start()
        self.browser = self.pw.chromium.launch(executable_path='/usr/bin/google-chrome', args=['--no-sandbox', '--disable-gpu'])
        self.ctxs = []

    def close(self):
        for c in self.ctxs:
            try: c.close()
            except Exception: pass
        try: self.browser.close()
        except Exception: pass
        try: self.pw.stop()
        except Exception: pass
        try: self.mock.stop()
        except Exception: pass
        for s in (self.site, self.other):
            try: s.shutdown()
            except Exception: pass

    def close_contexts(self):
        for c in self.ctxs:
            try: c.close()
            except Exception: pass
        self.ctxs = []

    def context(self, config=None, init=None, viewport=None, **kw):
        """A fresh browser profile (empty localStorage / IndexedDB). config=None -> the normal test config;
        config=False -> inject nothing, so the page uses the settings line of the file itself."""
        cfg = dict(BASE_CONFIG) if config is None else config
        if config and config.get('__merge'):
            cfg = dict(BASE_CONFIG); cfg.update({k: v for k, v in config.items() if k != '__merge'})
        ctx = self.browser.new_context(viewport=viewport or {'width': 1100, 'height': 800}, **kw)
        if config is not False:
            ctx.add_init_script('window.C2C_CONFIG=' + json.dumps(cfg) + ';')
        if init:
            ctx.add_init_script(init)
        self.ctxs.append(ctx)
        return ctx

    def page(self, ctx, path='/harness.html', wait=None, goto=True):
        pg_ = ctx.new_page()
        pg_.errs, pg_.logs, pg_.reqs = [], [], []
        pg_.on('pageerror', lambda e: pg_.errs.append(str(e)))
        pg_.on('console', lambda m: pg_.logs.append((m.type, m.text)))
        pg_.on('request', lambda r: pg_.reqs.append((r.method, r.url)))
        pg_.set_default_timeout(20000)
        if goto:
            pg_.goto(SITE + path)
        return pg_

    def reset(self):
        self.mock.reset_state()


def wait_entry(p):
    p.wait_for_selector('#c2c-entry', state='visible')


def wait_game(p, boot=None):
    cond = "document.getElementById('menu') && document.getElementById('menu').dataset.ready==='1'"
    if boot:
        cond += f" && window.__boot>={boot}"
    for _ in range(3):
        try:
            p.wait_for_function(cond, timeout=25000)
            return
        except Exception as e:
            if 'context' in str(e).lower() and 'destroyed' in str(e).lower():
                continue
            raise


def js(p, expr, arg=None):
    for _ in range(4):
        try:
            return p.evaluate(expr, arg) if arg is not None else p.evaluate(expr)
        except Exception as e:
            if 'context was destroyed' in str(e).lower() or 'navigation' in str(e).lower():
                time.sleep(0.4); continue
            raise


def meta(p):
    return js(p, 'C2C._test.meta()')


def status(p):
    return js(p, 'C2C.status()')


def chip(p):
    return p.text_content("#c2c-chip").strip() if p.query_selector("#c2c-chip") else None


def text_of(p, sel):
    el = p.query_selector(sel)
    return el.text_content().strip() if el else None


def uniq(prefix='player'):
    return f'{prefix}.{uuid.uuid4().hex[:10]}@example.test'


def guest_play(p, coins=1234, gp=3):
    """Pretend the guest played: the fake game writes a profile through plain localStorage like the real game."""
    js(p, "([c,g]) => { var o=window.__game.profile('Guest Hawks', c, g, 6); o.setupDone=true; window.__game.writeProfile(o); }", [coins, gp])


def profile(p):
    return js(p, 'window.__game.readProfile()')


def make_verified_user(mock, email, provider='google'):
    """An account that already exists. Default: a Google account (the only kind the game creates now).
    provider='email' makes an account from before the game became Google-only (no Google login linked)."""
    if provider == 'email':
        return mock.create_user(email, STRONG, confirmed=True, provider='email')
    return mock.create_user(email, None, confirmed=True, provider='google')


def google_as(env, email, name='Google Player'):
    """The next Google sign-in on the fake Google page is for this person."""
    env.mock.google_email = email
    env.mock.google_name = name


def sign_in_entry(env, p, email, name='Google Player'):
    """On the first screen: press "Continue with Google" as this person. The page leaves for the (fake) Google page and returns."""
    google_as(env, email, name)
    p.click('#c2c-google')


def bearer_for(mock, uid):
    """A real access token for an existing user (new session), the way a second device would hold one."""
    s = mock.new_session(uid)
    return s['access_token'], s


def rest(path, token=None, method='POST', body=None, key=ANON_KEY, headers=None):
    import requests
    h = {'apikey': key, 'Content-Type': 'application/json'}
    if token:
        h['Authorization'] = 'Bearer ' + token
    if headers:
        h.update(headers)
    return requests.request(method, SB + path, data=json.dumps(body) if body is not None else None, headers=h, timeout=15)
