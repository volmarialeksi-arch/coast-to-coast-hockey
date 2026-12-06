#!/usr/bin/env python3
"""
Writes the security-header files for the web host that serves the game, with YOUR addresses filled in.

  python3 make_hosting_files.py --supabase-url https://abcdefgh.supabase.co
  python3 make_hosting_files.py --supabase-url https://abcdefgh.supabase.co --multiplayer wss://my-rooms.example.com --captcha turnstile

It writes (next to this script):  _headers   (Netlify, Cloudflare Pages)
                                  vercel.json (Vercel)
                                  nginx-snippet.conf (nginx)
Use the one that matches where the game is hosted. Nothing here is a secret: these are public addresses.

Why the policy contains 'unsafe-inline': the whole game is one HTML file with its code inline, so the
browser cannot be told to refuse inline code. The policy still stops the page from loading scripts from
other websites and from sending data to any website that is not listed. See docs/SECURITY-REPORT.md.
"""
import argparse, json, re, sys
from pathlib import Path
from urllib.parse import urlparse

ap = argparse.ArgumentParser()
ap.add_argument('--supabase-url', default='https://YOUR-PROJECT-REF.supabase.co', help='your project address (Supabase > Project Settings > API > Project URL)')
ap.add_argument('--multiplayer', default='', help='optional: the wss:// address of the friend-games server, if you run one')
ap.add_argument('--captcha', choices=['', 'turnstile', 'hcaptcha'], default='', help='only if CAPTCHA is switched on')
ap.add_argument('--hsts', action='store_true', help='add Strict-Transport-Security (only once https works on every address of the site)')
a = ap.parse_args()

sb = a.supabase_url.rstrip('/')
if not re.match(r'^https://[A-Za-z0-9.-]+$', sb):
    sys.exit('The Supabase address must look like https://abcdefgh.supabase.co')
connect = ["'self'", 'data:', 'blob:', sb, 'https://api.pwnedpasswords.com']
script = ["'self'", "'unsafe-inline'"]
frame = []
style = ["'self'", "'unsafe-inline'", 'https://fonts.googleapis.com']
if a.multiplayer:
    u = urlparse(a.multiplayer)
    if u.scheme not in ('wss', 'https') or not u.netloc:
        sys.exit('The multiplayer address must start with wss:// (or https://)')
    connect += ['wss://' + u.netloc, 'https://' + u.netloc]
if a.captcha == 'turnstile':
    script.append('https://challenges.cloudflare.com'); frame.append('https://challenges.cloudflare.com'); connect.append('https://challenges.cloudflare.com')
if a.captcha == 'hcaptcha':
    for l in (script, frame, connect, style):
        l.append('https://*.hcaptcha.com')
    script.append('https://hcaptcha.com'); frame.append('https://hcaptcha.com')

csp_parts = [
    "default-src 'self'",
    'script-src ' + ' '.join(script),
    'style-src ' + ' '.join(style),
    "font-src 'self' data: https://fonts.gstatic.com",
    "img-src 'self' data: blob:",
    "media-src 'self' data: blob:",
    'connect-src ' + ' '.join(connect),
    ('frame-src ' + ' '.join(frame)) if frame else "frame-src 'none'",
    "frame-ancestors 'none'",
    "base-uri 'none'",
    "form-action 'self'",
    "object-src 'none'",
    'upgrade-insecure-requests',
]
CSP = '; '.join(csp_parts)
H = {
    'Content-Security-Policy': CSP,
    'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'strict-origin-when-cross-origin',
    'Permissions-Policy': 'camera=(), microphone=(), geolocation=(), payment=(), usb=(), interest-cohort=()',
    'Cross-Origin-Opener-Policy': 'same-origin',
    'X-Frame-Options': 'DENY',
}
if a.hsts:
    H['Strict-Transport-Security'] = 'max-age=31536000; includeSubDomains'
NOCACHE = 'no-cache'
here = Path(__file__).resolve().parent

# Netlify / Cloudflare Pages
lines = ['# Security headers for the whole site (Netlify and Cloudflare Pages read this file name).', '/*']
lines += [f'  {k}: {v}' for k, v in H.items()]
lines += ['', '# The game page is one big file: always re-check for a new version so updates reach players.', '/', f'  Cache-Control: {NOCACHE}', '/*.html', f'  Cache-Control: {NOCACHE}', '']
(here / '_headers').write_text('\n'.join(lines))

# Vercel
vercel = {'headers': [
    {'source': '/(.*)', 'headers': [{'key': k, 'value': v} for k, v in H.items()]},
    {'source': '/(|.*\\.html)', 'headers': [{'key': 'Cache-Control', 'value': NOCACHE}]},
]}
(here / 'vercel.json').write_text(json.dumps(vercel, indent=2) + '\n')

# nginx
ng = ['# Put these lines inside the server { } block that serves the game (the https one).']
for k, v in H.items():
    ng.append(f'add_header {k} "{v}" always;')
ng.append(f'add_header Cache-Control "{NOCACHE}" always;   # for the html page; give hashed assets their own location block if you add any')
ng.append('')
(here / 'nginx-snippet.conf').write_text('\n'.join(ng))
print('wrote _headers, vercel.json, nginx-snippet.conf for', sb)
print('Content-Security-Policy:', CSP)
