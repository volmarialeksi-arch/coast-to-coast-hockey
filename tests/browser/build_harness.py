#!/usr/bin/env python3
"""Build e2e/harness.html: a small page that loads the SAME supabase-js library and the SAME account module
that go into the game, plus a tiny fake game (menu bar, a profile save in localStorage).
It exists only so the login screens can be driven in a browser quickly; the real 37 MB file gets its own smoke test."""
from pathlib import Path

import sys
HERE = Path(__file__).resolve().parent
# usage: python3 build_harness.py path/to/your/coast-to-coast-hockey_42.html   (the supabase-js library is taken from it)
ORIG = Path(sys.argv[1])
MODULE = HERE.parent.parent / 'source' / 'account.js'
OUT = HERE / 'harness.html'

lines = ORIG.read_text(encoding='utf-8').split('\n')
s = next(i for i, l in enumerate(lines) if l.startswith('<script id="c2c-supabase">'))
e = next(j for j in range(s + 1, len(lines)) if lines[j].strip() == '</script>')
lib = '\n'.join(lines[s:e + 1])
module = MODULE.read_text(encoding='utf-8')
assert '</script' not in module.lower()

CSS = """
:root{--body:system-ui,Arial,sans-serif;--display:Impact,Arial Black,sans-serif;--ice:#eef3f7;--muted:#9fb0c3;--dim:#6f8196;
--line:rgba(190,210,232,.14);--line-2:rgba(190,210,232,.26);--gold:#f5c400;--gold-ink:#1a1400;--r:6px}
html,body{margin:0;background:#070a10;color:var(--ice);font-family:var(--body);min-height:100%}
.topbar{display:flex;justify-content:space-between;align-items:center;padding:10px 14px;border-bottom:1px solid var(--line)}
.tb-right{display:flex;gap:8px;align-items:center}
.fz-first{position:fixed;inset:0;display:flex;align-items:center;justify-content:center;background:#070a10;overflow:auto}
.fz-box{display:flex;flex-direction:column;gap:14px;align-items:center;padding:20px;max-width:680px}
.fz-picks{display:flex;flex-direction:column;gap:10px;width:100%}
.fz-pick{display:flex;flex-direction:column;gap:2px;padding:12px 16px;border:1px solid var(--line-2);border-radius:8px;background:rgba(255,255,255,.04);color:var(--ice);text-align:left;cursor:pointer}
.fz-pick .mk{font:800 22px var(--display);text-transform:uppercase}.fz-pick .ms{color:var(--muted);font-size:14px}
.fz-pick.go{border-color:var(--gold)}
.btn{font:800 18px var(--display);text-transform:uppercase;border:1px solid var(--line-2);background:rgba(255,255,255,.05);color:var(--ice);border-radius:6px;cursor:pointer}
.btn.go{background:var(--gold);color:var(--gold-ink);border-color:var(--gold)}
.eyebrow{display:flex;font:700 12px var(--body);letter-spacing:.16em;text-transform:uppercase;color:var(--muted)}
"""

GAME = r"""
(function(){
  var n=(+sessionStorage.getItem('__boots')||0)+1; sessionStorage.setItem('__boots',String(n)); window.__boot=n;
  var KEY='c2c-hockey-save-v1', CK='c2c-hockey-career', SK='c2c-hockey-settings';
  function profile(team, coins, gp, players){
    var ps=[]; for(var i=0;i<(players||5);i++) ps.push({id:'p'+i,name:'Player '+i});
    return {version:1,team:{id:'t-'+team,city:team,name:'Team'},roster:{players:ps},coins:coins,record:{gp:gp||0},history:[],packsOpened:0,created:1700000000000,updated:Date.now()};
  }
  window.__game={
    started:false,
    profile:profile,
    // what the real game does: a plain localStorage write (the account module guards it)
    writeProfile:function(o){ localStorage.setItem(KEY, JSON.stringify(o)); },
    readProfile:function(){ try{return JSON.parse(localStorage.getItem(KEY));}catch(e){return null;} },
    writeCareer:function(o){ localStorage.setItem(CK, JSON.stringify(o)); },
    readCareer:function(){ try{return JSON.parse(localStorage.getItem(CK));}catch(e){return null;} },
    setCoins:function(n){ var p=this.readProfile(); p.coins=n; p.updated=Date.now(); this.writeProfile(p); }
  };
  C2C.boot(function(){
    window.__game.started=true;
    document.getElementById('menu').setAttribute('data-ready','1');
    if(!localStorage.getItem(KEY)) window.__game.writeProfile(profile('Fresh',500,0,3));
  },{profile:1,career:1,settings:9},{logo:function(){return '';}});
})();
"""

html = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>C2C test harness</title><style>{CSS}</style></head>
<body>
<div id="menu"><div class="topbar"><div class="brand">Coast to Coast Hockey (test page)</div><div class="tb-right"></div></div></div>
{lib}
<script id="c2c-account">
{module}
</script>
<script>{GAME}</script>
</body></html>
"""
OUT.write_text(html, encoding='utf-8')
print('wrote', OUT, len(html), 'bytes')
