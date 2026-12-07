#!/usr/bin/env python3
"""
Change the settings line of the game file (the <script id="c2c-config"> line near the top) without opening
the 37 MB file in an editor. Only that one line changes; every other byte of the file stays exactly as it is.

  python3 set_config.py coast-to-coast-hockey_44.html --show
  python3 set_config.py coast-to-coast-hockey_44.html --site-url https://play.example.com
  python3 set_config.py coast-to-coast-hockey_44.html --supabase-url https://abcdefgh.supabase.co --supabase-key sb_publishable_xxxxxxxx
  python3 set_config.py coast-to-coast-hockey_44.html --set 'googleLogoUrl="google-g.svg"'
  python3 set_config.py coast-to-coast-hockey_44.html --site-url https://play.example.com --out index.html

By default the result is written next to the input as <name>.configured.html and the input is not touched.
Use --out to choose the name, or --in-place to overwrite the input.

Safety checks (the game makes the same ones when it starts):
  * the Supabase key must be the PUBLIC one (sb_publishable_... or an "anon" key). A private key
    (sb_secret_..., or a key whose role is service_role) is refused and nothing is written.
  * addresses must start with https:// (http://localhost and http://127.0.0.1 are allowed for testing on your own computer).
  * --set only changes settings that already exist in the line.
Nothing here is a secret. Never put a Google client secret, a service_role key or an sb_secret_ key in the game file.
"""
import argparse, base64, json, re, sys
from pathlib import Path
from urllib.parse import urlparse

PREFIX = b'<script id="c2c-config">window.C2C_CONFIG=window.C2C_CONFIG||'
SUFFIX = b';</script>'


def die(msg):
    sys.exit('STOPPED: ' + msg + '\nNothing was written.')


def split(raw):
    i = raw.find(PREFIX)
    if i < 0:
        die('the settings line (<script id="c2c-config">) was not found. Is this the Coast to Coast Hockey v44 file?')
    if raw.find(PREFIX, i + 1) >= 0:
        die('the settings line appears more than once.')
    start = i + len(PREFIX)
    j = raw.find(SUFFIX, start)
    if j < 0 or j - start > 20000:
        die('the settings line does not end where expected.')
    return raw[:start], raw[start:j], raw[j:]


def jwt_role(key):
    parts = key.split('.')
    if len(parts) != 3:
        return None
    try:
        pad = '=' * (-len(parts[1]) % 4)
        return json.loads(base64.urlsafe_b64decode(parts[1] + pad)).get('role')
    except Exception:
        return None


def check_key(key):
    if not key:
        return
    if re.match(r'(?i)^sb_secret_', key):
        die('that is a PRIVATE key (sb_secret_...). Use the public key: sb_publishable_... or the "anon" key.')
    if key.count('.') == 2:
        role = jwt_role(key)
        if role != 'anon':
            die(f'that key has the role "{role}". Only the public "anon" key (or an sb_publishable_ key) may be put in the game file.')
    elif not re.match(r'^sb_publishable_[A-Za-z0-9_-]{16,}$', key):
        die('the key must look like sb_publishable_... (or be the "anon" key, which starts with eyJ).')


def check_https(name, value, allow_wss=False):
    if value == '':
        return
    u = urlparse(value)
    local = u.scheme == 'http' and u.hostname in ('localhost', '127.0.0.1')
    ok_scheme = u.scheme == 'https' or local or (allow_wss and u.scheme == 'wss')
    if not ok_scheme or not u.netloc or u.username or u.password:
        die(f'{name} must start with https:// (got "{value}").')
    if name == '--supabase-url' and (u.path not in ('', '/') or u.query or u.fragment):
        die('--supabase-url must be the bare project address, for example https://abcdefgh.supabase.co')


def main():
    ap = argparse.ArgumentParser(description='Change the settings line of the game file.', formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument('html', help='the game file')
    ap.add_argument('--show', action='store_true', help='print the current settings and exit')
    ap.add_argument('--supabase-url')
    ap.add_argument('--supabase-key', help='the PUBLIC key (sb_publishable_... or anon)')
    ap.add_argument('--site-url', help='the exact address players use, for example https://play.example.com')
    ap.add_argument('--multiplayer-url')
    ap.add_argument('--set', action='append', default=[], metavar='NAME=JSON', help='change another existing setting, for example googleLogin=false or googleLogoUrl="google-g.svg"')
    ap.add_argument('--out', help='where to write the result')
    ap.add_argument('--in-place', action='store_true', help='overwrite the input file')
    a = ap.parse_args()

    src = Path(a.html)
    if not src.is_file():
        die(f'{src} does not exist.')
    raw = src.read_bytes()
    head, body, tail = split(raw)
    try:
        cfg = json.loads(body.decode('utf-8'))
        assert isinstance(cfg, dict)
    except Exception:
        die('the settings line could not be read as settings.')

    if a.show:
        for k, v in cfg.items():
            print(f'  {k}: {json.dumps(v)}')
        return

    new = dict(cfg)
    if a.supabase_url is not None:
        check_https('--supabase-url', a.supabase_url); new['supabaseUrl'] = a.supabase_url.rstrip('/')
    if a.supabase_key is not None:
        check_key(a.supabase_key); new['supabaseKey'] = a.supabase_key
    if a.site_url is not None:
        check_https('--site-url', a.site_url); new['siteUrl'] = a.site_url.rstrip('/')
    if a.multiplayer_url is not None:
        check_https('--multiplayer-url', a.multiplayer_url, allow_wss=True); new['multiplayerUrl'] = a.multiplayer_url
    for item in a.set:
        if '=' not in item:
            die(f'--set needs NAME=JSON, got "{item}".')
        name, val = item.split('=', 1)
        if name not in new:
            die(f'there is no setting called "{name}". Existing settings: {", ".join(new)}')
        try:
            new[name] = json.loads(val)
        except Exception:
            die(f'the value for {name} must be JSON (true, false, null, a number, "text" in double quotes, or an object).')
    check_key(new.get('supabaseKey', ''))
    check_https('--supabase-url', new.get('supabaseUrl', ''))
    check_https('--site-url', new.get('siteUrl', ''))
    if bool(new.get('supabaseUrl')) != bool(new.get('supabaseKey')):
        die('set the Supabase address and the public key together (or leave both empty).')

    new_body = json.dumps(new, separators=(',', ':')).encode('utf-8')
    out_raw = head + new_body + tail
    if a.in_place:
        dst = src
    elif a.out:
        dst = Path(a.out)
    else:
        dst = src.with_name(src.stem + '.configured' + src.suffix)
    if dst.resolve() == src.resolve() and not a.in_place:
        die('the output would overwrite the input; use --in-place if that is what you want.')
    # the rest of the file must be untouched
    h2, b2, t2 = split(out_raw)
    assert h2 == head and t2 == tail and len(out_raw) - len(new_body) == len(raw) - len(body)
    dst.write_bytes(out_raw)
    changed = [k for k in new if new[k] != cfg.get(k)]
    print(f'wrote {dst}  ({len(out_raw):,} bytes)')
    print('changed settings:', ', '.join(changed) if changed else '(none)')


if __name__ == '__main__':
    main()
