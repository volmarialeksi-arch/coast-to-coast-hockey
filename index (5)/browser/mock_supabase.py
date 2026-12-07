"""
A small imitation of a Supabase project for browser tests.

  * "GoTrue" (login service): refresh, PKCE code exchange, logout (local / global), settings, Google OAuth with a
    fake Google page that links a Google identity to an existing account with the same e-mail (Supabase's documented
    "automatic linking"). The old e-mail / password endpoints are still answered, only so that a test can prove the
    game never calls them and so that an account "from before" (e-mail login only) can be created.
  * "PostgREST": POST /rest/v1/rpc/<function> runs the REAL SQL functions from 01_install.sql + 03_google_only.sql on a
    real PostgreSQL database, with the caller's JWT claims set exactly like Supabase does (role + claims).

It is a test double. It does NOT prove anything about real Supabase, real Google or real e-mail delivery.
"""
import base64, hashlib, json, secrets, sys, threading, time, urllib.parse, uuid
from pathlib import Path

import logging
import jwt
import psycopg2
from psycopg2.extras import Json
from flask import Flask, Response, jsonify, make_response, redirect, request
from werkzeug.serving import make_server

logging.getLogger('werkzeug').setLevel(logging.ERROR)
PG = dict(host='127.0.0.1', port=54329)
JWT_SECRET = 'e2e-secret-e2e-secret-e2e-secret-e2e-secret'
ANON_KEY = jwt.encode({'role': 'anon', 'iss': 'supabase', 'ref': 'mock'}, JWT_SECRET, algorithm='HS256')
SERVICE_KEY = jwt.encode({'role': 'service_role', 'iss': 'supabase', 'ref': 'mock'}, JWT_SECRET, algorithm='HS256')

SCALAR_FUNCS = {'save_slot', 'touch_account', 'get_client_policy', 'restore_save_from_history', 'my_purchases',
                'c2c_admin_record_purchase', 'c2c_admin_refund_purchase'}
TABLE_FUNCS = {'load_slots', 'list_save_history'}


def b64url(b):
    return base64.urlsafe_b64encode(b).decode().rstrip('=')


class MockSupabase:
    def __init__(self, db, site_origin, sb_port):
        self.db, self.site_origin, self.sb_port = db, site_origin, sb_port
        self.sb_origin = f'http://127.0.0.1:{sb_port}'
        self.lock = threading.RLock()
        self.reset_state()
        self.app = self._build()
        self.server = make_server('127.0.0.1', sb_port, self.app, threaded=True)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    # ------------------------------------------------------------------ state
    def reset_state(self):
        with self.lock:
            # a project set up the way the guide says: Google on, the E-mail provider off, nothing else on
            self.settings = {'google': True, 'email': False, 'autoconfirm': False, 'disable_signup': False, 'extra_providers': [], 'anonymous': False}
            self.apikeys_seen = set()    # every distinct apikey header that reached this server
            self.service_key_seen = False
            self.outbox, self.codes, self.otps, self.flows = [], {}, {}, {}
            self.fail_rpc = 0            # next N rpc calls answer 503
            self.fail_auth = 0           # next N token/signup calls answer 503
            self.rate_limit = False      # login/signup answer 429
            self.captcha = False         # token calls need a captcha token
            self.google_mode = 'ok'      # ok | denied
            self.google_email = 'player.google@example.test'
            self.google_name = 'Google Player'
            self.expires_in = 3600
            self.log = []                # (method, path) of every request
            self.allowed_redirects = [self.site_origin]
            self.leaky_tables = []       # public tables readable by anon (to test the exposure scan)
            self.login_fail_count = 0

    def start(self):
        self.thread.start()

    def stop(self):
        self.server.shutdown()

    # ------------------------------------------------------------------ database helpers
    def conn(self):
        c = psycopg2.connect(dbname=self.db, user='postgres', **PG)
        c.autocommit = True
        return c

    def q(self, sql, params=None):
        c = self.conn()
        try:
            cur = c.cursor()
            cur.execute(sql, params)
            return cur.fetchall() if cur.description else []
        finally:
            c.close()

    # ------------------------------------------------------------------ users and sessions
    def pw_hash(self, pw):
        return hashlib.sha256(('salt:' + pw).encode()).hexdigest()

    def find_user(self, email):
        r = self.q("select id, encrypted_password, email_confirmed_at is not null from auth.users where lower(email) = lower(%s) and deleted_at is null", (email,))
        return r[0] if r else None

    def create_user(self, email, password=None, confirmed=False, provider='email', meta=None):
        uid = str(uuid.uuid4())
        self.q("""insert into auth.users (id, email, encrypted_password, email_confirmed_at, raw_app_meta_data, raw_user_meta_data, last_sign_in_at)
                  values (%s, %s, %s, case when %s then now() end, %s::jsonb, %s::jsonb, now())""",
               (uid, email, self.pw_hash(password) if password else None, confirmed,
                json.dumps({'provider': provider, 'providers': [provider]}), json.dumps(meta or {})))
        self.q("insert into auth.identities (user_id, provider, provider_id, identity_data) values (%s, %s, %s, %s::jsonb)",
               (uid, provider, email if provider == 'email' else 'google-' + uid, json.dumps({'email': email, 'sub': uid})))
        return uid

    def user_json(self, uid):
        r = self.q("""select id, email, email_confirmed_at, created_at, updated_at, last_sign_in_at, raw_app_meta_data, raw_user_meta_data
                      from auth.users where id = %s""", (uid,))[0]
        ids = self.q("select id, provider, provider_id, identity_data, created_at from auth.identities where user_id = %s", (uid,))
        iso = lambda d: d.isoformat() if d else None  # noqa
        return {'id': str(r[0]), 'aud': 'authenticated', 'role': 'authenticated', 'email': r[1], 'email_confirmed_at': iso(r[2]),
                'phone': '', 'confirmed_at': iso(r[2]), 'last_sign_in_at': iso(r[5]), 'app_metadata': r[6], 'user_metadata': r[7],
                'identities': [{'identity_id': str(i[0]), 'id': i[2], 'user_id': str(uid), 'identity_data': i[3], 'provider': i[1], 'created_at': iso(i[4])} for i in ids],
                'created_at': iso(r[3]), 'updated_at': iso(r[4]), 'is_anonymous': False}

    def new_session(self, uid, method='password'):
        sid = str(uuid.uuid4())
        self.q("insert into auth.sessions (id, user_id) values (%s, %s)", (sid, uid))
        return self.issue(uid, sid, method)

    def issue(self, uid, sid, method='password'):
        now = int(time.time())
        row = self.q("select email, raw_app_meta_data from auth.users where id = %s", (uid,))[0]
        tok = jwt.encode({'aud': 'authenticated', 'exp': now + self.expires_in, 'iat': now, 'iss': self.sb_origin + '/auth/v1', 'sub': uid, 'email': row[0],
                          'phone': '', 'app_metadata': row[1], 'user_metadata': {}, 'role': 'authenticated', 'aal': 'aal1',
                          'amr': [{'method': method, 'timestamp': now}], 'session_id': sid, 'is_anonymous': False}, JWT_SECRET, algorithm='HS256')
        rt = secrets.token_urlsafe(12)
        self.q("insert into auth.refresh_tokens (token, user_id, session_id) values (%s, %s, %s)", (rt, uid, sid))
        return {'access_token': tok, 'token_type': 'bearer', 'expires_in': self.expires_in, 'expires_at': now + self.expires_in, 'refresh_token': rt, 'user': self.user_json(uid)}

    def bearer_claims(self):
        h = request.headers.get('Authorization', '')
        if not h.lower().startswith('bearer '):
            return None
        try:
            c = jwt.decode(h[7:], JWT_SECRET, algorithms=['HS256'], audience='authenticated', options={'verify_aud': False})
        except Exception:
            return None
        return c if c.get('role') == 'authenticated' else None

    # ------------------------------------------------------------------ mail
    def send_mail(self, to, kind, uid_token_link, code):
        self.outbox.append({'to': to, 'type': kind, 'link': uid_token_link, 'code': code, 'at': time.time()})

    def make_flow(self, kind, email, challenge, redirect_to):
        tok = secrets.token_urlsafe(10)
        code = ''.join(secrets.choice('0123456789') for _ in range(6))
        self.flows[tok] = {'kind': kind, 'email': email, 'challenge': challenge, 'redirect_to': redirect_to}
        self.otps[(email.lower(), kind)] = code
        link = f"{self.sb_origin}/auth/v1/verify?token=pkce_{tok}&type={kind}&redirect_to={urllib.parse.quote(redirect_to or self.site_origin, safe='')}"
        return link, code

    def redirect_ok(self, url):
        try:
            u = urllib.parse.urlparse(url)
            return f'{u.scheme}://{u.netloc}' in self.allowed_redirects
        except Exception:
            return False

    # ------------------------------------------------------------------ the web app
    def _build(self):
        app = Flask('mock-supabase')
        m = self

        @app.before_request
        def _log():
            m.log.append((request.method, request.path + ('?' + request.query_string.decode()[:80] if request.query_string else '')))
            k = request.headers.get('apikey')
            if k:
                m.apikeys_seen.add(k)
                if k == SERVICE_KEY:
                    m.service_key_seen = True
            c = m.bearer_claims() if request.headers.get('Authorization') else None
            if c and c.get('role') == 'service_role':
                m.service_key_seen = True
            if request.method == 'OPTIONS':
                return Response('', 204)

        @app.after_request
        def _cors(r):
            r.headers['Access-Control-Allow-Origin'] = '*'
            r.headers['Access-Control-Allow-Headers'] = 'authorization, apikey, content-type, x-client-info, x-supabase-api-version, prefer, accept-profile, content-profile, range, accept'
            r.headers['Access-Control-Allow-Methods'] = 'GET, POST, PUT, DELETE, OPTIONS'
            return r

        def err(status, code, msg):
            return make_response(jsonify({'code': status, 'error_code': code, 'msg': msg}), status)

        def need_key():
            return None if request.headers.get('apikey') else err(401, 'no_api_key', 'No API key found in request')

        # ---- settings
        @app.get('/auth/v1/settings')
        def settings():
            k = need_key()
            if k:
                return k
            s = m.settings
            ext = {p: False for p in ['apple', 'azure', 'bitbucket', 'discord', 'facebook', 'figma', 'fly', 'github', 'gitlab', 'keycloak', 'kakao', 'linkedin', 'notion', 'phone', 'slack', 'spotify', 'twitch', 'twitter', 'workos', 'zoom']}
            ext.update({'email': s['email'], 'google': s['google'], 'anonymous_users': s['anonymous']})
            for p in s['extra_providers']:
                ext[p] = True
            return jsonify({'external': ext, 'disable_signup': s['disable_signup'], 'mailer_autoconfirm': s['autoconfirm'], 'phone_autoconfirm': False, 'sms_provider': '', 'saml_enabled': False})

        def check_captcha(body):
            if m.captcha and not ((body.get('gotrue_meta_security') or {}).get('captcha_token') == 'good-captcha-token'):
                return err(400, 'captcha_failed', 'captcha verification process failed')
            return None

        # ---- sign up
        @app.post('/auth/v1/signup')
        def signup():
            k = need_key()
            if k:
                return k
            if m.fail_auth > 0:
                m.fail_auth -= 1
                return Response('upstream down', 503)
            if m.rate_limit:
                return err(429, 'over_request_rate_limit', 'Request rate limit reached')
            b = request.get_json(force=True, silent=True) or {}
            c = check_captcha(b)
            if c:
                return c
            if m.settings['disable_signup']:
                return err(422, 'signup_disabled', 'Signups not allowed for this instance')
            email, pw = (b.get('email') or '').strip(), b.get('password') or ''
            if len(pw) < 6:
                return err(422, 'weak_password', 'Password should be at least 6 characters.')
            existing = m.find_user(email)
            redirect_to = request.args.get('redirect_to') or ''
            if existing:
                # same answer as for a brand new address, but with no identities: the caller cannot tell the difference
                return jsonify({'id': str(uuid.uuid4()), 'aud': 'authenticated', 'role': '', 'email': email, 'phone': '', 'confirmation_sent_at': None, 'app_metadata': {'provider': 'email', 'providers': ['email']}, 'user_metadata': {}, 'identities': [], 'created_at': None, 'updated_at': None, 'is_anonymous': False})
            uid = m.create_user(email, pw, confirmed=m.settings['autoconfirm'])
            if m.settings['autoconfirm']:
                s = m.new_session(uid)
                return jsonify(s)
            link, code = m.make_flow('signup', email, b.get('code_challenge'), redirect_to)
            m.send_mail(email, 'signup', link, code)
            u = m.user_json(uid)
            u['email_confirmed_at'] = None
            u['confirmed_at'] = None
            return jsonify(u)

        @app.post('/auth/v1/resend')
        def resend():
            b = request.get_json(force=True, silent=True) or {}
            email = (b.get('email') or '').strip()
            u = m.find_user(email)
            if u and not u[2]:
                link, code = m.make_flow('signup', email, None, request.args.get('redirect_to') or '')
                m.send_mail(email, 'signup', link, code)
            return jsonify({})

        # ---- token endpoint: password, refresh, pkce
        @app.post('/auth/v1/token')
        def token():
            k = need_key()
            if k:
                return k
            if m.fail_auth > 0:
                m.fail_auth -= 1
                return Response('upstream down', 503)
            grant = request.args.get('grant_type')
            b = request.get_json(force=True, silent=True) or {}
            if grant == 'password':
                if m.rate_limit:
                    return err(429, 'over_request_rate_limit', 'Request rate limit reached')
                c = check_captcha(b)
                if c:
                    return c
                email, pw = (b.get('email') or '').strip(), b.get('password') or ''
                u = m.find_user(email)
                if not u or u[1] != m.pw_hash(pw):
                    m.login_fail_count += 1
                    return err(400, 'invalid_credentials', 'Invalid login credentials')
                if not u[2]:
                    return err(400, 'email_not_confirmed', 'Email not confirmed')
                m.q("update auth.users set last_sign_in_at = now() where id = %s", (str(u[0]),))
                return jsonify(m.new_session(str(u[0])))
            if grant == 'refresh_token':
                rt = b.get('refresh_token')
                r = m.q("select id, user_id, session_id, revoked from auth.refresh_tokens where token = %s", (rt,))
                if not r or r[0][3] or not m.q("select 1 from auth.sessions where id = %s", (str(r[0][2]),)):
                    return err(400, 'refresh_token_not_found', 'Invalid Refresh Token: Refresh Token Not Found')
                m.q("update auth.refresh_tokens set revoked = true where token = %s", (rt,))
                return jsonify(m.issue(str(r[0][1]), str(r[0][2]), 'token_refresh'))
            if grant == 'pkce':
                code = b.get('auth_code')
                f = m.codes.pop(code, None)
                if not f:
                    return err(400, 'flow_state_not_found', 'invalid flow state, no valid flow state found')
                if b64url(hashlib.sha256((b.get('code_verifier') or '').encode()).digest()) != f['challenge']:
                    return err(400, 'bad_code_verifier', 'code challenge does not match previously saved code verifier')
                return jsonify(m.new_session(f['uid'], f.get('method', 'pkce')))
            return err(400, 'validation_failed', 'unsupported grant type')

        # ---- one-time code typed by the player
        @app.post('/auth/v1/verify')
        def verify_post():
            k = need_key()
            if k:
                return k
            if m.rate_limit:
                return err(429, 'over_request_rate_limit', 'Request rate limit reached')
            b = request.get_json(force=True, silent=True) or {}
            email, kind, tok = (b.get('email') or '').strip(), b.get('type'), str(b.get('token') or '')
            exp = m.otps.get((email.lower(), kind))
            if not exp or exp != tok:
                return err(403, 'otp_expired', 'Token has expired or is invalid')
            m.otps.pop((email.lower(), kind), None)
            u = m.find_user(email)
            if not u:
                return err(403, 'otp_expired', 'Token has expired or is invalid')
            m.q("update auth.users set email_confirmed_at = coalesce(email_confirmed_at, now()) where id = %s", (str(u[0]),))
            return jsonify(m.new_session(str(u[0]), 'otp'))

        # ---- the link in the e-mail
        @app.get('/auth/v1/verify')
        def verify_get():
            tok = (request.args.get('token') or '').replace('pkce_', '', 1)
            f = m.flows.get(tok)
            if not f:
                return redirect((request.args.get('redirect_to') or m.site_origin) + '?error=access_denied&error_code=otp_expired&error_description=Email+link+is+invalid+or+has+expired', 302)
            u = m.find_user(f['email'])
            m.q("update auth.users set email_confirmed_at = coalesce(email_confirmed_at, now()) where id = %s", (str(u[0]),))
            code = secrets.token_urlsafe(10)
            m.codes[code] = {'uid': str(u[0]), 'challenge': f['challenge'], 'method': 'email'}
            dest = f['redirect_to'] if m.redirect_ok(f['redirect_to'] or '') else m.site_origin
            sep = '&' if '?' in dest else '?'
            return redirect(f'{dest}{sep}code={code}', 302)

        @app.post('/auth/v1/recover')
        def recover():
            k = need_key()
            if k:
                return k
            if m.rate_limit:
                return err(429, 'over_request_rate_limit', 'Request rate limit reached')
            b = request.get_json(force=True, silent=True) or {}
            c = check_captcha(b)
            if c:
                return c
            email = (b.get('email') or '').strip()
            u = m.find_user(email)
            if u:
                link, code = m.make_flow('recovery', email, b.get('code_challenge'), request.args.get('redirect_to') or '')
                m.send_mail(email, 'recovery', link, code)
            return jsonify({})

        # ---- user
        @app.get('/auth/v1/user')
        def get_user():
            c = m.bearer_claims()
            if not c or not m.q("select 1 from auth.sessions where id = %s", (c.get('session_id'),)):
                return err(401, 'session_not_found', 'Session from session_id claim in JWT does not exist')
            return jsonify(m.user_json(c['sub']))

        @app.put('/auth/v1/user')
        def put_user():
            c = m.bearer_claims()
            if not c or not m.q("select 1 from auth.sessions where id = %s", (c.get('session_id'),)):
                return err(401, 'session_not_found', 'Session from session_id claim in JWT does not exist')
            b = request.get_json(force=True, silent=True) or {}
            if b.get('password'):
                if len(b['password']) < 6:
                    return err(422, 'weak_password', 'Password should be at least 6 characters.')
                m.q("update auth.users set encrypted_password = %s where id = %s", (m.pw_hash(b['password']), c['sub']))
            return jsonify(m.user_json(c['sub']))

        @app.post('/auth/v1/logout')
        def logout():
            c = m.bearer_claims()
            if not c:
                return err(401, 'bad_jwt', 'invalid JWT')
            scope = request.args.get('scope', 'global')
            if scope == 'global':
                m.q("delete from auth.sessions where user_id = %s", (c['sub'],))
            elif scope == 'others':
                m.q("delete from auth.sessions where user_id = %s and id <> %s", (c['sub'], c.get('session_id')))
            else:
                m.q("delete from auth.sessions where id = %s", (c.get('session_id'),))
            return Response('', 204)

        # ---- Google (fake)
        @app.get('/auth/v1/authorize')
        def authorize():
            if request.args.get('provider') != 'google':
                return err(400, 'provider_disabled', 'Unsupported provider: provider is not enabled')
            if not m.settings['google']:
                return err(400, 'provider_disabled', 'Unsupported provider: provider is not enabled')
            sid = secrets.token_urlsafe(8)
            m.flows['g_' + sid] = {'challenge': request.args.get('code_challenge'), 'redirect_to': request.args.get('redirect_to') or '', 'query': request.query_string.decode()}
            return redirect(f'{m.sb_origin}/mock-google?state={sid}', 302)

        @app.get('/mock-google')
        def mock_google():
            sid = request.args.get('state')
            f = m.flows.get('g_' + sid)
            return Response(f'<!doctype html><title>Fake Google</title><h1 id="g">Fake Google sign-in</h1><p>mode: {m.google_mode}</p>'
                            f'<script>setTimeout(()=>location.replace("/auth/v1/callback?state={sid}"),50)</script>', mimetype='text/html')

        @app.get('/auth/v1/callback')
        def callback():
            sid = request.args.get('state')
            f = m.flows.pop('g_' + sid, None)
            if not f:
                return err(400, 'bad_oauth_state', 'OAuth state is invalid')
            dest = f['redirect_to'] if m.redirect_ok(f['redirect_to']) else m.site_origin
            sep = '&' if '?' in dest else '?'
            if m.google_mode == 'denied':
                return redirect(f'{dest}{sep}error=access_denied&error_code=server_error&error_description=Access+denied', 302)
            email = m.google_email
            u = m.find_user(email)
            if u:
                uid = str(u[0])
                if not m.q("select 1 from auth.identities where user_id = %s and provider = 'google'", (uid,)):
                    m.q("insert into auth.identities (user_id, provider, provider_id, identity_data) values (%s, 'google', %s, %s::jsonb)", (uid, 'google-' + uid, json.dumps({'email': email})))
                    m.q("update auth.users set email_confirmed_at = coalesce(email_confirmed_at, now()), raw_app_meta_data = jsonb_set(raw_app_meta_data, '{providers}', '[\"email\",\"google\"]') where id = %s", (uid,))
            else:
                uid = m.create_user(email, None, confirmed=True, provider='google', meta={'full_name': m.google_name})
            code = secrets.token_urlsafe(10)
            m.codes[code] = {'uid': uid, 'challenge': f['challenge'], 'method': 'oauth'}
            return redirect(f'{dest}{sep}code={code}', 302)

        # ---- PostgREST
        @app.get('/rest/v1/')
        def rest_root():
            paths = {'/': {}}
            for fn in sorted(SCALAR_FUNCS | TABLE_FUNCS):
                paths['/rpc/' + fn] = {}
            for t in m.leaky_tables:
                paths['/' + t] = {}
            return jsonify({'swagger': '2.0', 'paths': paths})

        @app.get('/rest/v1/<table>')
        def rest_table(table):
            if table not in m.leaky_tables:
                return make_response(jsonify({'code': 'PGRST205', 'message': 'Could not find the table', 'details': None, 'hint': None}), 404)
            c = m.conn()
            try:
                cur = c.cursor()
                cur.execute('begin')
                cur.execute('set local role anon')
                cur.execute(f'select row_to_json(t) from public."{table}" t limit 1')
                rows = [r[0] for r in cur.fetchall()]
                cur.execute('commit')
                return jsonify(rows)
            except psycopg2.Error as e:
                return make_response(jsonify({'code': e.pgcode, 'message': str(e).split('\n')[0], 'details': None, 'hint': None}), 401)
            finally:
                c.close()

        @app.post('/rest/v1/rpc/<fn>')
        def rpc(fn):
            k = need_key()
            if k:
                return k
            if m.fail_rpc > 0:
                m.fail_rpc -= 1
                return Response('upstream down', 503)
            if fn not in SCALAR_FUNCS and fn not in TABLE_FUNCS:
                return make_response(jsonify({'code': 'PGRST202', 'message': f'Could not find the function public.{fn}', 'details': None, 'hint': None}), 404)
            body = request.get_json(force=True, silent=True) or {}
            claims = m.bearer_claims()
            role = 'authenticated' if claims else 'anon'
            if request.headers.get('apikey') == SERVICE_KEY and not claims:
                role, claims = 'service_role', {'role': 'service_role'}
            args = ', '.join(f'{k} => %s' for k in body)
            vals = [Json(v) if isinstance(v, dict) else v for v in body.values()]
            sql = (f'select public.{fn}({args}) as r' if fn in SCALAR_FUNCS else f'select row_to_json(t) from public.{fn}({args}) t')
            c = m.conn()
            try:
                cur = c.cursor()
                cur.execute('begin')
                cur.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(claims or {'role': 'anon'}),))
                cur.execute(f'set local role {role}')
                cur.execute(sql, vals)
                rows = [r[0] for r in cur.fetchall()]
                cur.execute('commit')
                return jsonify(rows[0] if fn in SCALAR_FUNCS else rows)
            except psycopg2.Error as e:
                try:
                    c.cursor().execute('rollback')
                except Exception:
                    pass
                status = 401 if (e.pgcode == '42501' and role == 'anon') else 403 if e.pgcode in ('42501', '28000') else 400
                # PostgREST passes the message and the hint of the database error on to the caller
                return make_response(jsonify({'code': e.pgcode, 'message': (e.diag.message_primary or str(e)), 'details': e.diag.message_detail, 'hint': e.diag.message_hint}), status)
            finally:
                c.close()

        # ---- test controls
        @app.post('/__mock/<what>')
        def ctl(what):
            b = request.get_json(force=True, silent=True) or {}
            if what == 'set':
                for k, v in b.items():
                    if k in m.settings:
                        m.settings[k] = v
                    else:
                        setattr(m, k, v)
            elif what == 'revoke_all':
                m.q("delete from auth.sessions where user_id in (select id from auth.users where lower(email) = lower(%s))", (b['email'],))
            elif what == 'reset':
                m.reset_state()
            return jsonify({'ok': True})

        @app.get('/__mock/outbox')
        def outbox():
            return jsonify(m.outbox)

        @app.get('/__mock/log')
        def logq():
            return jsonify(m.log)

        return app
