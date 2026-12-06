#!/usr/bin/env python3
"""Build coast-to-coast-hockey_43.html from the untouched v42 file.

Only two regions of the original are replaced:
  1. the <script id="c2c-config"> line (new settings, version v43; keys stay EMPTY)
  2. the whole <script id="c2c-account"> block (the account / cloud-save module)
Every other byte of the 37 MB file is copied unchanged; the script verifies that.
"""
import hashlib, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
# usage: python3 build_client.py path/to/your/coast-to-coast-hockey_42.html [output.html]
ORIG = Path(sys.argv[1])
MODULE = HERE / 'account.js'
OUT = Path(sys.argv[2] if len(sys.argv) > 2 else HERE / 'coast-to-coast-hockey_43.rebuilt.html')

CONFIG_LINE = ('<script id="c2c-config">window.C2C_CONFIG=window.C2C_CONFIG||{"supabaseUrl":"","supabaseKey":"","siteUrl":"",'
               '"multiplayerUrl":"","paymentsEnabled":false,"gameVersion":"v43","env":"production",'
               '"googleLogin":true,"emailCodes":true,"passwordBreachCheck":true,"captcha":null,"allowEmbeddingFrom":[]};</script>')

raw = ORIG.read_bytes().decode('utf-8')
lines = raw.split('\n')

cfg_idx = [i for i, l in enumerate(lines) if l.startswith('<script id="c2c-config">')]
assert len(cfg_idx) == 1, cfg_idx
start = [i for i, l in enumerate(lines) if l.startswith('<script id="c2c-account">')]
assert len(start) == 1, start
s = start[0]
e = next(j for j in range(s + 1, len(lines)) if lines[j].strip() == '</script>')

module = MODULE.read_text(encoding='utf-8').rstrip('\n')
assert '</script' not in module.lower(), 'the module must not contain a closing script tag'

new_lines = list(lines[:cfg_idx[0]]) + [CONFIG_LINE] + lines[cfg_idx[0] + 1:s] + ['<script id="c2c-account">'] + module.split('\n') + [lines[e]] + lines[e + 1:]
out = '\n'.join(new_lines)

# verification: everything outside the two replaced regions is byte-identical
kept_orig = lines[:cfg_idx[0]] + lines[cfg_idx[0] + 1:s] + lines[e + 1:]
n_head = len(lines[:cfg_idx[0]]) ; 
out_lines = out.split('\n')
mod_len = len(module.split('\n'))
kept_new = out_lines[:cfg_idx[0]] + out_lines[cfg_idx[0] + 1:s] + out_lines[s + 1 + mod_len + 1:]
assert kept_orig == kept_new, 'unexpected difference outside the replaced regions'

OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_bytes(out.encode('utf-8'))
h = hashlib.sha256(out.encode('utf-8')).hexdigest()
print('wrote', OUT, len(out), 'bytes; module lines', mod_len, '; sha256', h[:16])
print('replaced config line', cfg_idx[0] + 1, 'and module lines', s + 1, '-', e + 1, '; all', len(kept_orig), 'other lines identical')
