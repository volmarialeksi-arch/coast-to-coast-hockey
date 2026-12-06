/* =====================================================================================
 * Coast to Coast Hockey · accounts, cloud saves and save protection (browser side)
 *
 * Sits between the game and browser storage. The game's own save code is unchanged.
 *   1. Save guard: refuses to write damaged saves, keeps recovery copies before a save is
 *      replaced, and never lets an older build overwrite a save written by a newer one.
 *   2. Accounts (optional, Supabase Auth): play as a guest, or log in / create an account.
 *   3. Cloud saves: each save slot is uploaded with the revision it was based on; the server
 *      refuses stale writes, so two devices can never silently overwrite each other.
 *   4. Identity switching: guest and account progress are kept apart on a shared device.
 * Nothing here can take payments. Setup: docs/SETUP-GUIDE.md. What was tested and what was not: docs/SECURITY-REPORT.md.
 * ===================================================================================== */
(function () {
  'use strict';
  if (window.C2C) return;

  // ------------------------------------------------------------------ configuration
  const CFG = Object.assign({
    supabaseUrl: '', supabaseKey: '', siteUrl: '', multiplayerUrl: '',
    paymentsEnabled: false, gameVersion: 'dev', env: 'local',
    // sign-in options: Google, e-mail + password and guest are the only ones that exist
    googleLogin: true,            // show "Continue with Google" (it only works once Google is set up in Supabase)
    emailCodes: true,             // offer "type the 6-digit code" next to e-mail links (needs {{ .Token }} in the e-mail templates)
    passwordBreachCheck: true,    // refuse passwords found in known breaches (only 5 characters of a hash leave the device)
    captcha: null,                // { provider: 'turnstile' | 'hcaptcha', siteKey: '...' } when CAPTCHA is on in Supabase
    allowEmbeddingFrom: []        // origins that may show the game in a frame (login is switched off in any other frame)
  }, window.C2C_CONFIG || {});
  const HTTP_PAGE = /^https?:$/.test(location.protocol);
  const LOCAL_HOST = /^(localhost|127\.0\.0\.1|\[::1\])$/.test(location.hostname);

  // ---- configuration safety: what must be true before any account feature is allowed to run
  // A browser may only ever hold the PUBLIC key. A copy-and-paste mistake with a private key would
  // hand the whole database to every visitor, so such a key is refused and nothing connects.
  const b64json = s => { s = String(s || '').replace(/-/g, '+').replace(/_/g, '/'); while (s.length % 4) s += '='; return JSON.parse(atob(s)); };
  function keyProblem(key) {
    key = String(key || '');
    if (/^sb_secret_/i.test(key)) return 'The key in this game is a PRIVATE key (sb_secret_...). It was NOT used. Replace it with the public key (sb_publishable_... or the "anon" key) and rotate the private key in Supabase now, because it has been exposed.';
    const parts = key.split('.');
    if (parts.length === 3) {
      try {
        const claims = b64json(parts[1]);
        if (claims && claims.role && claims.role !== 'anon') return 'The key in this game has the role "' + claims.role + '", which is NOT the public key. It was NOT used. Replace it with the public (anon / publishable) key and rotate the exposed key in Supabase now.';
      } catch (e) { /* an opaque key: nothing to check */ }
    }
    return null;
  }
  const urlOk = (u, siteOnly) => { try { const x = new URL(u); return x.protocol === 'https:' || (x.protocol === 'http:' && /^(localhost|127\.0\.0\.1|\[::1\])$/.test(x.hostname)) || (siteOnly && x.protocol === 'file:'); } catch (e) { return false; } };
  const FRAMED = (() => { try { return window.top !== window.self; } catch (e) { return true; } })();
  const frameAllowed = () => { try { return !FRAMED || (CFG.allowEmbeddingFrom || []).some(o => document.referrer.startsWith(o)); } catch (e) { return false; } };
  const CONFIG_PROBLEMS = [];
  if (CFG.supabaseUrl || CFG.supabaseKey) {
    const kp = keyProblem(CFG.supabaseKey);
    if (kp) CONFIG_PROBLEMS.push({ id: 'key', fatal: true, text: kp });
    if (CFG.supabaseUrl && !urlOk(CFG.supabaseUrl)) CONFIG_PROBLEMS.push({ id: 'url', fatal: true, text: 'The Supabase address must start with https://. Accounts are switched off until it does.' });
    if (CFG.siteUrl && !urlOk(CFG.siteUrl)) CONFIG_PROBLEMS.push({ id: 'site', fatal: true, text: 'The siteUrl must start with https://. Accounts are switched off until it does.' });
    if (/^http:$/.test(location.protocol) && !LOCAL_HOST) CONFIG_PROBLEMS.push({ id: 'http', fatal: true, text: 'This page is not served over HTTPS, so accounts are switched off to protect passwords and login tokens. Use the https:// address.' });
    if (FRAMED && !frameAllowed()) CONFIG_PROBLEMS.push({ id: 'frame', fatal: true, text: 'The game is shown inside another page, so logging in is switched off here (a page that frames a login can trick people into clicking). Open the game in its own tab to log in.' });
  }
  const CLOUD_CONFIGURED = !!(CFG.supabaseUrl && CFG.supabaseKey) && !CONFIG_PROBLEMS.some(p => p.fatal);
  for (const p of CONFIG_PROBLEMS) console.error('[C2C] ' + p.text);

  const KEYS = {
    profile: 'c2c-hockey-save-v1', point: 'c2c-hockey-save-v1-savepoint', safety: 'c2c-hockey-save-v1-safety',
    career: 'c2c-hockey-career', settings: 'c2c-hockey-settings', setup: 'c2c-hockey-setup', name: 'c2c-hockey-name'
  };
  const GUARDED = {
    'c2c-hockey-save-v1': 'profile', 'c2c-hockey-save-v1-savepoint': 'profile', 'c2c-hockey-save-v1-safety': 'profile',
    'c2c-hockey-career': 'career', 'c2c-hockey-settings': 'settings'
  };
  const SYNCED = {
    'c2c-hockey-save-v1': 'profile', 'c2c-hockey-career': 'career', 'c2c-hockey-settings': 'settings',
    'c2c-hockey-setup': 'extras', 'c2c-hockey-name': 'extras'
  };
  const SLOTS = ['profile', 'career', 'settings', 'extras'];
  const SLOT_LABEL = { profile: 'Your team and collection', career: 'My Career', settings: 'Settings', extras: 'Other preferences' };
  const META_KEY = 'c2c-account-v1';
  const AUTH_KEY = 'c2c-auth';
  const BACKUP_PREFIX = 'c2c-safe-copy:';      // second place for a copy of someone's progress when IndexedDB is unavailable
  const SWITCH_LOCK = 'c2c-switch-lock';       // set while one tab rewrites storage for another account
  const SLOT_MAX = { profile: 8 * 1024 * 1024, career: 8 * 1024 * 1024, settings: 512 * 1024, extras: 512 * 1024 };   // same limits as the server
  const TAB_ID = (crypto.randomUUID ? crypto.randomUUID() : String(Math.random()).slice(2)) + '';
  const CAREER_TOMBSTONE = '{"c2cDeleted":true}';
  const FMT = { profile: 1, career: 1, settings: 9 };   // replaced at boot by the game's own constants

  // ------------------------------------------------------------------ raw storage
  const LS = window.localStorage;
  const RAW = { get: Storage.prototype.getItem, set: Storage.prototype.setItem, del: Storage.prototype.removeItem };
  const rawGet = k => { try { return RAW.get.call(LS, k); } catch (e) { return null; } };
  const rawSet = (k, v) => { try { RAW.set.call(LS, k, v); return RAW.get.call(LS, k) === v; } catch (e) { return false; } };
  const rawDel = k => { try { RAW.del.call(LS, k); } catch (e) { /* ignore */ } };

  const parse = v => { if (v == null) return undefined; try { return JSON.parse(v); } catch (e) { return undefined; } };
  const valid = {
    profile: o => !!o && typeof o === 'object' && !!o.team && typeof o.team === 'object' && !!o.roster && Array.isArray(o.roster.players),
    career: o => !!o && typeof o === 'object' && (o.c2cDeleted === true || (typeof o.v === 'number' && !!o.player && typeof o.player === 'object')),
    settings: o => !!o && typeof o === 'object' && !Array.isArray(o),
    extras: o => !!o && typeof o === 'object' && !Array.isArray(o)
  };
  const formatOf = (slot, o) => {
    if (!o) return 1;
    if (slot === 'profile') return Math.max(1, +o.version || 1);
    if (slot === 'career') return o.c2cDeleted ? 1 : Math.max(1, +o.v || 1);
    if (slot === 'settings') return Math.max(1, +o.v || 1);
    return 1;
  };
  const supported = slot => slot === 'extras' ? 1 : FMT[slot];

  // ------------------------------------------------------------------ small helpers
  const now = () => Date.now();
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const withTimeout = (p, ms, label) => Promise.race([p, new Promise((_, rej) => setTimeout(() => rej(Object.assign(new Error((label || 'request') + ' timed out'), { c2cTimeout: true })), ms))]);
  const uuid4 = () => (crypto.randomUUID ? crypto.randomUUID() : 'd' + Math.random().toString(36).slice(2) + now().toString(36));
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const fmtNum = n => (Number(n) || 0).toLocaleString('en-US');
  const fmtWhen = t => {
    if (!t) return 'never';
    const d = new Date(typeof t === 'string' ? Date.parse(t) : t), s = (now() - d.getTime()) / 1000;
    if (s < 60) return 'just now';
    if (s < 3600) return Math.round(s / 60) + ' min ago';
    if (s < 86400) return Math.round(s / 3600) + ' h ago';
    return d.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' }) + ' ' + d.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
  };

  // SHA-256 (Web Crypto, with a small fallback for pages where it is unavailable)
  function sha256Fallback(str) {
    const bytes = new TextEncoder().encode(str), K = [], H = [1779033703, 3144134277, 1013904242, 2773480762, 1359893119, 2600822924, 528734635, 1541459225];
    let n = 2, c = 0;
    while (c < 64) { let p = true; for (let i = 2; i * i <= n; i++) if (n % i === 0) { p = false; break; } if (p) K[c++] = (Math.pow(n, 1 / 3) % 1) * 4294967296 | 0; n++; }
    const l = bytes.length, words = new Uint32Array(((l + 9 + 63) >> 6) << 4);
    for (let i = 0; i < l; i++) words[i >> 2] |= bytes[i] << (24 - (i % 4) * 8);
    words[l >> 2] |= 0x80 << (24 - (l % 4) * 8);
    words[words.length - 1] = l * 8; words[words.length - 2] = Math.floor(l * 8 / 4294967296);
    const w = new Uint32Array(64), r = (x, y) => (x >>> y) | (x << (32 - y));
    for (let j = 0; j < words.length; j += 16) {
      let [a, b, cc, d, e, f, g, h] = H;
      for (let i = 0; i < 64; i++) {
        if (i < 16) w[i] = words[j + i];
        else w[i] = (r(w[i - 15], 7) ^ r(w[i - 15], 18) ^ (w[i - 15] >>> 3)) + w[i - 16] + (r(w[i - 2], 17) ^ r(w[i - 2], 19) ^ (w[i - 2] >>> 10)) + w[i - 7] | 0;
        const t1 = h + (r(e, 6) ^ r(e, 11) ^ r(e, 25)) + ((e & f) ^ (~e & g)) + K[i] + w[i] | 0;
        const t2 = (r(a, 2) ^ r(a, 13) ^ r(a, 22)) + ((a & b) ^ (a & cc) ^ (b & cc)) | 0;
        h = g; g = f; f = e; e = d + t1 | 0; d = cc; cc = b; b = a; a = t1 + t2 | 0;
      }
      H[0] = H[0] + a | 0; H[1] = H[1] + b | 0; H[2] = H[2] + cc | 0; H[3] = H[3] + d | 0;
      H[4] = H[4] + e | 0; H[5] = H[5] + f | 0; H[6] = H[6] + g | 0; H[7] = H[7] + h | 0;
    }
    return H.map(x => (x >>> 0).toString(16).padStart(8, '0')).join('');
  }
  async function sha256(str) {
    try {
      if (crypto && crypto.subtle) {
        const buf = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(str));
        return [...new Uint8Array(buf)].map(b => b.toString(16).padStart(2, '0')).join('');
      }
    } catch (e) { /* fall through */ }
    return sha256Fallback(str);
  }

  // ------------------------------------------------------------------ account metadata
  function loadMeta() {
    const m = parse(rawGet(META_KEY));
    const base = { v: 1, deviceId: uuid4(), entry: null, identity: 'guest', email: null, slots: {}, dirty: {}, force: {}, conflict: {}, transfer: null, lastSync: 0, notices: [] };
    if (!m || typeof m !== 'object') return base;
    return Object.assign(base, m, { slots: m.slots || {}, dirty: m.dirty || {}, force: m.force || {}, conflict: m.conflict || {}, notices: m.notices || [] });
  }
  let meta = loadMeta();
  let frozen = false;   // true once another tab has switched account: this tab must not write anything any more
  const saveMeta = () => frozen ? false : rawSet(META_KEY, JSON.stringify(meta));
  saveMeta();
  const signedInId = () => (meta.identity || '').startsWith('user:') ? meta.identity.slice(5) : null;
  const byteLen = s => { try { return new TextEncoder().encode(s).length; } catch (e) { return String(s).length * 3; } };

  // ---- two tabs, two accounts: only one tab at a time may rewrite the browser's storage for an account switch
  function lockHeldByOtherTab() {
    const l = parse(rawGet(SWITCH_LOCK));
    return !!(l && l.tab !== TAB_ID && now() - (l.at || 0) < 90000);
  }
  const takeSwitchLock = () => { if (lockHeldByOtherTab()) return false; rawSet(SWITCH_LOCK, JSON.stringify({ tab: TAB_ID, at: now() })); return true; };
  const releaseSwitchLock = () => { const l = parse(rawGet(SWITCH_LOCK)); if (l && l.tab === TAB_ID) rawDel(SWITCH_LOCK); };
  window.addEventListener('pagehide', releaseSwitchLock);
  // another tab changed whose progress this browser holds: stop writing here and reload
  window.addEventListener('storage', e => {
    if (e.key !== META_KEY || !e.newValue || frozen) return;
    const m = parse(e.newValue);
    if (m && typeof m === 'object' && m.identity && m.identity !== meta.identity) {
      frozen = true; switching = true;
      try { UI.toast('Your account was changed in another tab. Reloading this tab so nothing gets mixed up…', 4); } catch (x) { /* ignore */ }
      setTimeout(() => location.reload(), 1500);
    }
  });

  // ------------------------------------------------------------------ the vault (IndexedDB)
  // c2c-vault: recovery snapshots, per-identity copies, quarantined (damaged) saves.
  const Vault = {
    db: null, opening: null,
    open() {
      if (this.db) return Promise.resolve(this.db);
      if (this.opening) return this.opening;
      this.opening = new Promise(res => {
        try {
          const rq = indexedDB.open('c2c-vault', 1);
          rq.onupgradeneeded = () => {
            const db = rq.result;
            if (!db.objectStoreNames.contains('snapshots')) db.createObjectStore('snapshots', { keyPath: 'id', autoIncrement: true }).createIndex('key', 'key');
            if (!db.objectStoreNames.contains('identities')) db.createObjectStore('identities', { keyPath: 'id' });
            if (!db.objectStoreNames.contains('quarantine')) db.createObjectStore('quarantine', { keyPath: 'id', autoIncrement: true });
          };
          rq.onsuccess = () => { this.db = rq.result; res(this.db); };
          rq.onerror = rq.onblocked = () => res(null);
        } catch (e) { res(null); }
      });
      return this.opening;
    },
    async tx(store, mode, fn) {
      const db = await this.open();
      if (!db) return null;
      return new Promise(res => {
        try {
          const t = db.transaction(store, mode), s = t.objectStore(store);
          let out = null;
          const rq = fn(s);
          if (rq) rq.onsuccess = () => { out = rq.result; };
          t.oncomplete = () => res(out);
          t.onerror = t.onabort = () => res(null);
        } catch (e) { res(null); }
      });
    },
    put(store, v) { return this.tx(store, 'readwrite', s => s.put(v)); },
    get(store, id) { return this.tx(store, 'readonly', s => s.get(id)); },
    all(store) { return this.tx(store, 'readonly', s => s.getAll()); },
    del(store, id) { return this.tx(store, 'readwrite', s => s.delete(id)); }
  };

  // The game's own IndexedDB mirror of the profile (c2c-hockey / saves): kept in step when an
  // identity switch or a cloud download replaces the profile, so start-up never adopts a stale copy.
  const GameIdb = {
    open() {
      return new Promise(res => {
        try {
          const rq = indexedDB.open('c2c-hockey', 1);
          rq.onupgradeneeded = () => { try { rq.result.createObjectStore('saves'); } catch (e) { /* exists */ } };
          rq.onsuccess = () => res(rq.result);
          rq.onerror = rq.onblocked = () => res(null);
        } catch (e) { res(null); }
      });
    },
    async read(key) {
      const db = await this.open(); if (!db) return null;
      return new Promise(res => { try { const rq = db.transaction('saves', 'readonly').objectStore('saves').get(key); rq.onsuccess = () => { res(typeof rq.result === 'string' ? rq.result : null); db.close(); }; rq.onerror = () => { res(null); db.close(); }; } catch (e) { res(null); } });
    },
    async write(map) {   // { key: string | null } (null deletes)
      const db = await this.open(); if (!db) return false;
      return new Promise(res => {
        try {
          const t = db.transaction('saves', 'readwrite'), s = t.objectStore('saves');
          idbBypass = true;   // the layer's own writes (identity switch, download, repair)
          try { for (const [k, v] of Object.entries(map)) v == null ? s.delete(k) : s.put(v, k); } finally { idbBypass = false; }
          t.oncomplete = () => { db.close(); res(true); };
          t.onerror = t.onabort = () => { db.close(); res(false); };
        } catch (e) { res(false); }
      });
    }
  };

  function summarize(slot, o) {
    try {
      if (!o) return {};
      if (slot === 'profile') return {
        team: [o.team.city, o.team.name].filter(Boolean).join(' '), coins: o.coins | 0,
        gp: (o.record && o.record.gp) | 0, seasons: (o.history || []).length, players: o.roster.players.length,
        packs: o.packsOpened | 0, updated: o.updated || 0, created: o.created || 0
      };
      if (slot === 'career') {
        if (o.c2cDeleted) return { deleted: true };
        const p = o.player || {}, st = (o.stats && o.stats.career) || {};
        return { name: [p.first || p.firstName, p.last || p.lastName].filter(Boolean).join(' ') || p.name || 'Your player', stage: o.stage || '', gp: st.gp | 0, pts: st.pts | 0, money: o.money | 0, id: o.id || o.created || '' };
      }
    } catch (e) { /* summary is informational only */ }
    return {};
  }
  const identityOf = (slot, o) => slot === 'profile' ? String(o.created || '') + '|' + String((o.team && o.team.id) || '')
    : slot === 'career' ? String(o.id || o.created || '') : slot;

  async function snapshot(key, value, kind, obj) {
    if (!value) return;
    const slot = GUARDED[key] || SYNCED[key] || 'other';
    const o = obj || parse(value);
    await Vault.put('snapshots', { key, slot, at: now(), kind, size: value.length, owner: meta.identity, summary: summarize(slot, o), game: CFG.gameVersion, value });
    // keep the newest 10 per key and owner (older ones are pruned)
    const all = (await Vault.all('snapshots')) || [];
    const mine = all.filter(s => s.key === key && s.owner === meta.identity).sort((a, b) => b.at - a.at);
    for (const s of mine.slice(10)) await Vault.del('snapshots', s.id);
  }
  function quarantine(key, value, why) {
    Vault.put('quarantine', { key, at: now(), why, owner: meta.identity, size: (value || '').length, value }).then(() => {});
  }
  function notice(type, slot, extra) {
    if (meta.notices.some(n => n.type === type && n.slot === slot)) return;
    meta.notices.push(Object.assign({ type, slot, at: now() }, extra || {}));
    saveMeta();
    UI.queueNotice && UI.queueNotice();
  }

  // ------------------------------------------------------------------ the save guard
  const blockedSlots = {};          // slot -> 'newer' (an older build must not overwrite)
  let switching = false;            // true while an identity switch rewrites storage
  const lastRolling = {};
  const blockedError = why => Object.assign(new Error('Save refused: ' + why), { name: 'C2CSaveRefused' });

  function guardWrite(key, value) {
    const slot = GUARDED[key];
    if (switching) throw blockedError('switching account');
    const o = parse(value);
    if (o === undefined || !valid[slot](o)) {
      quarantine(key, value, 'refused-invalid-write');
      notice('refused', slot);
      throw blockedError('damaged data');
    }
    if (blockedSlots[slot]) throw blockedError('saved by a newer version');
    if (formatOf(slot, o) > supported(slot)) {
      // the running build writes something newer than it understands: should never happen
      throw blockedError('unknown format');
    }
    const old = rawGet(key);
    if (old && old !== value && key !== KEYS.point && key !== KEYS.safety) {
      const oo = parse(old);
      if (oo === undefined || !valid[slot](oo)) quarantine(key, old, 'replaced-damaged');
      else if (identityOf(slot, oo) !== identityOf(slot, o)) snapshot(key, old, 'replaced', oo);
      else if (!lastRolling[key] || now() - lastRolling[key] > 20 * 60 * 1000) { lastRolling[key] = now(); snapshot(key, old, 'rolling', oo); }
    }
  }

  Storage.prototype.setItem = function (k, v) {
    if (this !== LS) return RAW.set.call(this, k, v);
    if (k in GUARDED) guardWrite(k, String(v));
    RAW.set.call(this, k, v);
    if (k in SYNCED && !switching) Sync.markDirty(SYNCED[k]);
  };
  Storage.prototype.removeItem = function (k) {
    if (this !== LS) return RAW.del.call(this, k);
    if (k in GUARDED) {
      if (switching) throw blockedError('switching account');
      const old = rawGet(k);
      if (old) snapshot(k, old, 'deleted');
    }
    RAW.del.call(this, k);
    if (k in SYNCED && !switching) Sync.markDirty(SYNCED[k]);
  };

  // The game mirrors the team save into IndexedDB (c2c-hockey / saves) right after writing it to
  // localStorage, even when that write was refused. The same rules apply there, or an older tab
  // could still overwrite a newer save through the mirror.
  let idbBypass = false;
  const IDB_RAW = (typeof IDBObjectStore !== 'undefined') ? { put: IDBObjectStore.prototype.put, del: IDBObjectStore.prototype.delete } : null;
  const isGameStore = st => { try { return st.name === 'saves' && st.transaction.db.name === 'c2c-hockey'; } catch (e) { return false; } };
  if (IDB_RAW) {
    IDBObjectStore.prototype.put = function (value, key) {
      if (!idbBypass && typeof key === 'string' && GUARDED[key] && isGameStore(this)) {
        const slot = GUARDED[key];
        if (switching) throw blockedError('switching account');
        if (blockedSlots[slot]) throw blockedError('saved by a newer version');
        const o = typeof value === 'string' ? parse(value) : undefined;
        if (o === undefined || !valid[slot](o) || formatOf(slot, o) > supported(slot)) throw blockedError('damaged data');
      }
      return IDB_RAW.put.apply(this, arguments);
    };
    IDBObjectStore.prototype.delete = function (key) {
      if (!idbBypass && typeof key === 'string' && GUARDED[key] && isGameStore(this) && (switching || blockedSlots[GUARDED[key]])) throw blockedError('protected save');
      return IDB_RAW.del.apply(this, arguments);
    };
  }

  // Start-up integrity check: damaged saves are copied aside before the game falls back to
  // its other copies; saves from a newer build are protected from being overwritten.
  function checkLocal() {
    const damaged = [];
    for (const [key, slot] of [[KEYS.profile, 'profile'], [KEYS.career, 'career'], [KEYS.settings, 'settings']]) {
      const v = rawGet(key);
      if (!v) continue;
      const o = parse(v);
      if (o === undefined || !valid[slot](o)) {
        quarantine(key, v, 'damaged-at-start');
        damaged.push([key, slot]);
      } else if (formatOf(slot, o) > supported(slot)) {
        blockedSlots[slot] = 'newer';
        notice('newer', slot);
      }
    }
    return damaged;
  }
  // A damaged save is replaced by the newest good copy this device has: for the team, the game's
  // own IndexedDB mirror, save point and safety copy; for every save, the recovery copies.
  async function repairLocal(damaged) {
    for (const [key, slot] of damaged) {
      const cands = [];
      const consider = (text, at) => {
        const o = parse(text);
        if (o && valid[slot](o) && !o.c2cDeleted && formatOf(slot, o) <= supported(slot)) cands.push({ text, at: slot === 'profile' ? (+o.updated || at || 0) : (at || 0) });
      };
      if (slot === 'profile') {
        consider(await GameIdb.read(KEYS.profile), 0);
        consider(rawGet(KEYS.point), 0);
        consider(rawGet(KEYS.safety), 0);
      }
      for (const sn of ((await Vault.all('snapshots')) || [])) if (sn.key === key && sn.owner === meta.identity) consider(sn.value, sn.at);
      cands.sort((a, b) => b.at - a.at);
      if (cands.length && rawSet(key, cands[0].text)) {
        if (slot === 'profile') await GameIdb.write({ [KEYS.profile]: cands[0].text });
        notice('damaged', slot);
      } else notice('damaged-lost', slot);
    }
  }

  // ------------------------------------------------------------------ slot values
  function readSlot(slot) {
    if (slot === 'profile') return rawGet(KEYS.profile);
    if (slot === 'career') return rawGet(KEYS.career) || ((meta.slots.career && meta.slots.career.rev) ? CAREER_TOMBSTONE : null);
    if (slot === 'settings') return rawGet(KEYS.settings);
    if (slot === 'extras') {
      const s = rawGet(KEYS.setup), n = rawGet(KEYS.name);
      return (s == null && n == null) ? null : JSON.stringify({ setup: s, name: n });
    }
    return null;
  }
  // Write a slot into this browser's storage (cloud download or identity switch).
  async function applySlot(slot, text) {
    if (slot === 'profile') {
      if (text == null) { rawDel(KEYS.profile); await GameIdb.write({ [KEYS.profile]: null }); return; }
      rawSet(KEYS.profile, text);
      await GameIdb.write({ [KEYS.profile]: text });
    } else if (slot === 'career') {
      if (text == null || text === CAREER_TOMBSTONE) rawDel(KEYS.career); else rawSet(KEYS.career, text);
    } else if (slot === 'settings') {
      text == null ? rawDel(KEYS.settings) : rawSet(KEYS.settings, text);
    } else if (slot === 'extras') {
      const o = parse(text) || {};
      o.setup == null ? rawDel(KEYS.setup) : rawSet(KEYS.setup, o.setup);
      o.name == null ? rawDel(KEYS.name) : rawSet(KEYS.name, o.name);
    }
  }
  async function captureIdentity() {
    const out = { savedAt: now(), slots: {} };
    for (const s of SLOTS) out.slots[s] = s === 'career' ? rawGet(KEYS.career) : readSlot(s);
    out.point = rawGet(KEYS.point);
    out.safety = rawGet(KEYS.safety);
    return out;
  }
  async function restoreIdentity(copy) {
    for (const s of SLOTS) await applySlot(s, copy && copy.slots ? copy.slots[s] : null);
    copy && copy.point ? rawSet(KEYS.point, copy.point) : rawDel(KEYS.point);
    copy && copy.safety ? rawSet(KEYS.safety, copy.safety) : rawDel(KEYS.safety);
    await GameIdb.write({ [KEYS.point]: (copy && copy.point) || null, [KEYS.safety]: (copy && copy.safety) || null });
  }
  function meaningful(copyOrLocal) {
    const p = parse(copyOrLocal && copyOrLocal.slots ? copyOrLocal.slots.profile : rawGet(KEYS.profile));
    const c = copyOrLocal && copyOrLocal.slots ? copyOrLocal.slots.career : rawGet(KEYS.career);
    if (c && c !== CAREER_TOMBSTONE) return true;
    if (!valid.profile(p)) return false;
    return !!(p.setupDone || (p.record && p.record.gp) || p.packsOpened || (p.history || []).length || p.season || (p.coins | 0) !== 2000);
  }

  // ------------------------------------------------------------------ Supabase client
  let sb = null, session = null, authEvent = null;
  // How the page was opened. Google sign-in and e-mail links come back here with a one-time "code"
  // (PKCE flow): the browser that started the sign-in is the only one that can finish it. Login
  // tokens placed directly in the address (the old "implicit" style) are never accepted: that is how
  // a crafted link could sign someone into the attacker's account.
  const AUTH_HASH_KEYS = /(^|&)(access_token|refresh_token|provider_token|provider_refresh_token|token_type|expires_in|expires_at|error|error_code|error_description|type|sb)=/;
  const urlArrival = (() => {
    const out = {};
    try {
      const q = new URLSearchParams(location.search), hs = new URLSearchParams(location.hash.replace(/^#/, ''));
      const err = q.get('error_description') || hs.get('error_description') || q.get('error') || hs.get('error');
      if (err) { out.error = String(err).slice(0, 300); out.code = q.get('error_code') || hs.get('error_code') || null; out.kind = String(q.get('error') || hs.get('error') || '').slice(0, 60); }
      if (q.get('code')) out.hasCode = true;
      if (hs.get('access_token') || hs.get('refresh_token')) out.legacyToken = true;
      if (hs.get('type')) out.type = hs.get('type');
    } catch (e) { /* ignore */ }
    return Object.keys(out).length ? out : null;
  })();
  // Remove one-time sign-in values from the address bar (and so from history and screenshots).
  function cleanUrl(includingCode) {
    if (!HTTP_PAGE) return;
    try {
      const u = new URL(location.href);
      let changed = false;
      for (const k of ['error', 'error_code', 'error_description'].concat(includingCode ? ['code', 'sb_flow_id'] : [])) if (u.searchParams.has(k)) { u.searchParams.delete(k); changed = true; }
      if (AUTH_HASH_KEYS.test(u.hash.replace(/^#/, ''))) { u.hash = ''; changed = true; }
      if (changed) history.replaceState(history.state, '', u.pathname + u.search + u.hash);
    } catch (e) { /* ignore */ }
  }
  cleanUrl(false);   // before the sign-in library starts: it must never see login tokens in the address
  const storedLogin = () => { const v = parse(rawGet(AUTH_KEY)); return !!(v && typeof v === 'object' && v.refresh_token); };
  function client() {
    if (sb || !CLOUD_CONFIGURED || !window.supabase || !window.supabase.createClient) return sb;
    sb = window.supabase.createClient(CFG.supabaseUrl, CFG.supabaseKey, {
      auth: { persistSession: true, autoRefreshToken: true, detectSessionInUrl: HTTP_PAGE, flowType: 'pkce', storageKey: AUTH_KEY }
    });
    sb.auth.onAuthStateChange((ev, s) => {
      authEvent = ev;
      const prev = session;
      session = s;
      if (ev === 'SIGNED_OUT' && prev && !Account.signingOut) Account.sessionLost();
      if (s && (ev === 'TOKEN_REFRESHED' || ev === 'SIGNED_IN')) Account.sessionUnknown = false;
      if (ev === 'TOKEN_REFRESHED') { Sync.authOk(); if (['offline', 'signin', 'retrying', 'waiting'].includes(Sync.status) && signedInId()) Sync.schedule(500); }
      if (ev === 'PASSWORD_RECOVERY') Account.recovery = true;
    });
    return sb;
  }

  // What the Supabase project says about itself (public information; it needs only the public key).
  // Used to hide a Google button that cannot work, and to warn about unsafe project settings.
  const Server = {
    settings: null, pending: null, lastTry: 0,
    load() {
      if (this.settings || !CLOUD_CONFIGURED) return Promise.resolve(this.settings);
      if (this.pending) return this.pending;
      if (this.lastTry && now() - this.lastTry < 30000) return Promise.resolve(null);   // it just failed: do not hammer the server
      this.lastTry = now();
      this.pending = (async () => {
        try {
          const ctl = new AbortController(), t = setTimeout(() => ctl.abort(), 6000);
          const r = await fetch(CFG.supabaseUrl.replace(/\/+$/, '') + '/auth/v1/settings', { headers: { apikey: CFG.supabaseKey }, signal: ctl.signal, credentials: 'omit', cache: 'no-store' });
          clearTimeout(t);
          if (r.ok) this.settings = await r.json();
        } catch (e) { /* offline or blocked: unknown */ }
        finally { this.pending = null; }
        return this.settings;
      })();
      return this.pending;
    },
    // true / false when the server says so, null when unknown
    googleOn() { const s = this.settings; return s && s.external ? !!s.external.google : null; },
    autoconfirm() { const s = this.settings; return s ? !!s.mailer_autoconfirm : null; },
    signupsClosed() { const s = this.settings; return s ? !!s.disable_signup : null; },
    otherProviders() {
      const s = this.settings, out = [];
      if (s && s.external) for (const [k, v] of Object.entries(s.external)) if (v && k !== 'email' && k !== 'google') out.push(k);
      return out;
    }
  };
  const isNetErr = e => !!e && (e.c2cTimeout || /fetch|network|Failed to fetch|NetworkError|Load failed|timed out/i.test(String(e.message || e)) || e.status === 0 || e.status >= 500 || e.code === '503');
  const isAuthErr = e => !!e && (e.status === 401 || /JWT|jwt|not signed in|permission denied/i.test(String(e.message || '')) || e.code === 'PGRST301' || e.code === '28000');
  async function rpc(fn, args, ms) {
    const c = client();
    if (!c) throw new Error('Cloud saves are not configured');
    const r = await withTimeout(c.rpc(fn, args || {}), ms || 20000, fn);
    if (r.error) { const e = new Error(r.error.message || 'request failed'); e.status = r.status; e.code = r.error.code; throw e; }
    return r.data;
  }

  // ------------------------------------------------------------------ sync engine
  const Sync = {
    timer: null, busy: false, backoff: 0, status: 'guest', detail: '', listeners: new Set(), lastOk: 0, authBroken: false,
    setStatus(st, detail) { this.status = st; this.detail = detail || ''; for (const f of this.listeners) try { f(st, detail); } catch (e) { /* ignore */ } },
    markDirty(slot) {
      if (!signedInId()) return;
      meta.dirty[slot] = true; saveMeta();
      if (this.status === 'saved' || this.status === 'idle') this.setStatus('pending');
      this.schedule(2500);
    },
    schedule(ms) { clearTimeout(this.timer); this.timer = setTimeout(() => this.run(), ms); },
    authOk() { if (this.authBroken) { this.authBroken = false; this.schedule(500); } },
    pending() { return SLOTS.filter(s => meta.dirty[s]); },
    async run(opts) {
      opts = opts || {};
      if (!signedInId() || !client()) return { ok: false, why: 'signed-out' };
      if (this.busy) { this.schedule(1500); return { ok: false, why: 'busy' }; }
      if (Account.policyBlock) { this.setStatus('update', Account.policyBlock); return { ok: false, why: 'update' }; }
      const todo = SLOTS.filter(s => (meta.dirty[s] || meta.force[s]) && !meta.conflict[s]);
      if (!todo.length) { this.setStatus(Object.keys(meta.conflict).length ? 'conflict' : 'saved'); if (meta.transfer) setTimeout(() => Account.verifyTransfer(), 0); return { ok: true }; }
      if (navigator.onLine === false) { this.setStatus('offline'); return { ok: false, why: 'offline' }; }
      if (!session) {
        if (storedLogin()) { this.setStatus('offline'); Account.recheckLogin(); return { ok: false, why: 'checking-login' }; }
        this.setStatus('signin'); return { ok: false, why: 'signin' };
      }
      this.busy = true; this.setStatus('saving');
      try {
        let hard = false, soon = 0;
        for (const slot of todo) {
          const r = await uploadSlot(slot);
          if (r === 'conflict') UI.conflictBanner && UI.conflictBanner();
          if (r === 'retry') soon = Math.max(soon, this.nextDelay || 1500);
          if (r === 'blocked') { hard = true; break; }
        }
        this.backoff = 0; this.lastOk = now(); meta.lastSync = now(); saveMeta();
        if (Account.policyBlock) this.setStatus('update', Account.policyBlock);
        else if (!hard) this.setStatus(Object.keys(meta.conflict).length ? 'conflict' : SLOTS.some(s => meta.dirty[s]) ? 'pending' : 'saved');
        if (SLOTS.some(s => meta.dirty[s] && !meta.conflict[s])) this.schedule(hard ? 60000 : soon || 4000);
        if (meta.transfer) setTimeout(() => Account.verifyTransfer(), 0);   // after this run has released the lock
        return { ok: true };
      } catch (e) {
        if (isAuthErr(e)) { this.authBroken = true; this.setStatus('signin'); setTimeout(() => Account.recheckLogin(), 0); }
        else { this.setStatus(navigator.onLine === false ? 'offline' : 'retrying'); }
        this.backoff = Math.min(300000, this.backoff ? this.backoff * 2 : 5000);
        this.schedule(this.backoff);
        return { ok: false, why: String(e.message || e) };
      } finally { this.busy = false; }
    }
  };

  async function uploadSlot(slot) {
    let text = readSlot(slot);
    if (text == null) { delete meta.dirty[slot]; delete meta.force[slot]; saveMeta(); return 'empty'; }
    const o = parse(text);
    if (!valid[slot](o)) { delete meta.dirty[slot]; saveMeta(); return 'invalid'; }
    const hash = await sha256(text);
    const m = meta.slots[slot] || (meta.slots[slot] = { rev: 0, hash: null });
    if (hash === m.hash && !meta.force[slot]) { delete meta.dirty[slot]; saveMeta(); return 'clean'; }
    if (byteLen(text) > SLOT_MAX[slot]) { Sync.setStatus('error', 'This save is too large to upload. It is safe on this device.'); return 'blocked'; }
    // the server refused exactly this content a moment ago: do not ask again until it changes (or a while passes)
    const rf = meta.refused && meta.refused[slot];
    if (rf && rf.hash === hash && !meta.force[slot] && now() - rf.at < 10 * 60 * 1000) return 'blocked';
    const res = await rpc('save_slot', {
      p_slot: slot, p_base_revision: m.rev || 0, p_data: text, p_sha256: hash,
      p_format_version: formatOf(slot, o), p_game_version: CFG.gameVersion, p_device_id: meta.deviceId,
      p_summary: summarize(slot, o), p_force: !!meta.force[slot], p_reason: meta.force[slot] === 'transfer' ? 'transfer' : null
    }, 30000);
    if (res && res.ok) {
      m.rev = res.revision; m.hash = hash; m.at = now();
      if (meta.refused) delete meta.refused[slot];
      delete meta.force[slot];
      if (readSlot(slot) === text) delete meta.dirty[slot];
      saveMeta();
      return 'ok';
    }
    const why = res && res.reason;
    if (why === 'conflict') {
      const cur = res.current;
      if (cur && cur.sha256 === hash) { m.rev = cur.revision; m.hash = hash; delete meta.dirty[slot]; saveMeta(); return 'ok'; }
      meta.conflict[slot] = { remote: cur || null, local: summarize(slot, o), at: now() };
      saveMeta();
      return 'conflict';
    }
    if (why === 'newer_format' || why === 'client_outdated') {
      Account.policyBlock = why === 'newer_format'
        ? 'Your account was saved by a newer version of the game. Reload the page to update before playing on.'
        : (res.message || 'A new version of the game is available. Reload the page to keep saving to the cloud.');
      return 'blocked';
    }
    if (why === 'paused') { Account.policyBlock = res.message || 'Cloud saving is paused for maintenance. Your progress is kept on this device.'; return 'blocked'; }
    if (why === 'too_fast') { Sync.nextDelay = Math.max(1500, +res.retry_ms || 1500); return 'retry'; }   // saving more than once a second: just wait a moment
    const REFUSAL = { hash_mismatch: 'the copy was damaged on the way', invalid_data: 'it does not look like a valid save', invalid_values: 'it contains a value the game cannot produce', too_large: 'it is too large', bad_slot: 'unknown save type' };
    if (REFUSAL[why]) {
      meta.refused = meta.refused || {}; meta.refused[slot] = { hash, why, at: now() }; saveMeta();
      Sync.setStatus('error', 'The cloud did not accept this save (' + REFUSAL[why] + '). It is safe on this device.');
      return 'blocked';
    }
    Sync.setStatus('error', 'The cloud refused this save (' + why + ')');
    return 'blocked';
  }

  // Compare this device with the cloud. Returns { download: [slots], conflicts: [...], remote: {slot: meta} }
  async function compareWithCloud() {
    const list = await rpc('load_slots', { p_slots: null, p_include_data: false }, 8000);
    const remote = {};
    for (const r of list || []) remote[r.slot] = r;
    const plan = { download: [], conflicts: [], remote };
    for (const slot of SLOTS) {
      const r = remote[slot], m = meta.slots[slot] || { rev: 0, hash: null };
      if (r && slot !== 'extras' && (r.format_version | 0) > supported(slot)) {
        Account.policyBlock = 'Your account was saved by a newer version of the game. Reload the page to update.';
        continue;
      }
      const text = readSlot(slot), lh = text != null ? await sha256(text) : null;
      if (r && text != null && !valid[slot](parse(text))) { plan.download.push(slot); continue; }   // damaged here, good in the cloud
      const localChanged = text != null && lh !== m.hash;
      if (!r) { if (text != null && lh !== m.hash) { meta.dirty[slot] = true; } continue; }
      if (lh && r.sha256 === lh) { meta.slots[slot] = { rev: r.revision, hash: lh, at: now() }; delete meta.dirty[slot]; continue; }
      if (r.revision === m.rev) { if (localChanged) meta.dirty[slot] = true; continue; }
      if (!localChanged) plan.download.push(slot);
      else plan.conflicts.push({ slot, remote: r, local: summarize(slot, parse(text)), localAt: (parse(text) || {}).updated || 0 });
    }
    saveMeta();
    return plan;
  }
  async function downloadSlots(slots) {
    if (!slots.length) return [];
    const list = await rpc('load_slots', { p_slots: slots, p_include_data: true }, 30000);
    const done = [];
    for (const r of list || []) {
      const h = await sha256(r.data);
      if (h !== r.sha256) throw new Error('A cloud save failed its integrity check; nothing was changed');
      const o = parse(r.data);
      if (!valid[r.slot](o)) throw new Error('A cloud save could not be read; nothing was changed');
      if (r.slot !== 'extras' && formatOf(r.slot, o) > supported(r.slot)) {
        Account.policyBlock = 'Your account was saved by a newer version of the game. Reload the page to update.';
        continue;
      }
      done.push(r);
    }
    for (const r of done) {
      const key = r.slot === 'profile' ? KEYS.profile : r.slot === 'career' ? KEYS.career : r.slot === 'settings' ? KEYS.settings : null;
      const old = key && rawGet(key);
      if (old && old !== r.data) await snapshot(key, old, 'before-cloud-download');
      await applySlot(r.slot, r.data);
      meta.slots[r.slot] = { rev: r.revision, hash: r.sha256, at: now() };
      delete meta.dirty[r.slot]; delete meta.conflict[r.slot]; delete meta.force[r.slot];
    }
    saveMeta();
    return done.map(r => r.slot);
  }

  // ------------------------------------------------------------------ accounts
  // Where Google and e-mail links send the player back to. It is always this page, on an address the
  // owner has approved (siteUrl), and Supabase must also have it in its list of allowed redirect URLs.
  const originOk = () => {
    if (!HTTP_PAGE) return false;
    if (!CFG.siteUrl || LOCAL_HOST) return true;
    try { return new URL(CFG.siteUrl).origin === location.origin; } catch (e) { return false; }
  };
  const redirectUrl = () => originOk() ? location.origin + location.pathname : undefined;
  async function purgeSnapshots(owner) {
    const all = (await Vault.all('snapshots')) || [];
    for (const s of all) if (s.owner === owner) await Vault.del('snapshots', s.id);
  }
  function reloadSoon() { releaseSwitchLock(); setTimeout(() => location.reload(), 60); }

  // A copy of someone's progress that must not be lost: written to IndexedDB and READ BACK; if that is
  // not possible (private mode, full disk) it is kept in localStorage instead. Returns where it is, or null.
  async function keepSafeCopy(id, obj) {
    const rec = Object.assign({ id }, obj);
    try {
      const out = await Vault.put('identities', rec);
      if (out != null) {
        const back = await Vault.get('identities', id);
        if (back && back.savedAt === rec.savedAt && JSON.stringify(back.slots) === JSON.stringify(rec.slots)) return 'vault';
      }
    } catch (e) { /* fall through to the second place */ }
    try {
      const text = JSON.stringify(rec);
      if (text.length < 4 * 1024 * 1024 && rawSet(BACKUP_PREFIX + id, text) ) return 'local';
    } catch (e) { /* nothing more to try */ }
    return null;
  }
  async function getSafeCopy(id) {
    let v = null;
    try { v = await Vault.get('identities', id); } catch (e) { v = null; }
    const l = parse(rawGet(BACKUP_PREFIX + id));
    if (v && l) return (l.savedAt || 0) > (v.savedAt || 0) ? l : v;
    return v || l || null;
  }
  async function patchSafeCopy(id, patch) {
    const c = await getSafeCopy(id);
    if (!c) return false;
    Object.assign(c, patch);
    return !!(await keepSafeCopy(id, c));
  }
  async function dropSafeCopy(id) { try { await Vault.del('identities', id); } catch (e) { /* ignore */ } rawDel(BACKUP_PREFIX + id); }

  // ---- password rules (advice for the player; the real minimum is set in Supabase too)
  const WEAK_PASSWORDS = new Set(['password', 'password1', 'password12', 'password123', 'passw0rd', 'qwertyuiop', 'qwerty123', 'qwerty1234', '1234567890', '12345678910', '0123456789', 'iloveyou1', 'letmein123', 'welcome123', 'abc1234567', 'hockey1234', 'hockey2024', 'hockey2025', 'hockey2026', 'coasttocoast', 'icehockey1', 'changeme123', 'administrator']);
  function passwordProblem(pw, email) {
    pw = String(pw || '');
    if (pw.length < 10) return 'Use at least 10 characters. Three or four words in a row make a strong password that is easy to remember.';
    if (byteLen(pw) > 72) return 'Use at most 72 characters.';
    const low = pw.toLowerCase();
    if (WEAK_PASSWORDS.has(low) || /^(.)\1+$/.test(pw) || /^(0123456789|1234567890|abcdefghij)/.test(low)) return 'That password is too easy to guess. Choose another one.';
    const local = String(email || '').split('@')[0].toLowerCase();
    if (local.length >= 4 && low.includes(local)) return 'The password should not contain the first part of your email address.';
    return null;
  }
  // "Has this password appeared in a data breach?" Only the first 5 characters of its SHA-1 hash are sent
  // (k-anonymity); the answer is checked here. If the check cannot run, the password is accepted.
  async function passwordBreached(pw) {
    if (!CFG.passwordBreachCheck || !crypto || !crypto.subtle) return false;
    try {
      const buf = await crypto.subtle.digest('SHA-1', new TextEncoder().encode(pw));
      const hex = [...new Uint8Array(buf)].map(b => b.toString(16).padStart(2, '0')).join('').toUpperCase();
      const ctl = new AbortController(), t = setTimeout(() => ctl.abort(), 4000);
      const r = await fetch('https://api.pwnedpasswords.com/range/' + hex.slice(0, 5), { headers: { 'Add-Padding': 'true' }, signal: ctl.signal, credentials: 'omit', referrerPolicy: 'no-referrer' });
      clearTimeout(t);
      if (!r.ok) return false;
      const rest = hex.slice(5);
      return (await r.text()).split('\n').some(line => { const [h, n] = line.trim().split(':'); return h === rest && (+n || 0) > 0; });
    } catch (e) { return false; }
  }

  // ---- a brake on repeated wrong passwords from this browser (a convenience: the real limits are Supabase's)
  const Throttle = {
    key: 'c2c-auth-fails',
    list() { const a = parse(rawGet(this.key)); return (Array.isArray(a) ? a : []).filter(t => now() - t < 15 * 60 * 1000); },
    fail() { const a = this.list(); a.push(now()); rawSet(this.key, JSON.stringify(a.slice(-30))); },
    ok() { rawDel(this.key); },
    waitMs() {
      const a = this.list();
      if (a.length < 5) return 0;
      const wait = Math.min(15 * 60 * 1000, 20000 * Math.pow(2, a.length - 5));
      return Math.max(0, a[a.length - 1] + wait - now());
    }
  };

  // ---- CAPTCHA (optional): Cloudflare Turnstile or hCaptcha, when it is switched on in Supabase too
  const Captcha = {
    widget: null, tok: null, loading: null,
    cfg() { const c = CFG.captcha; return c && c.siteKey && (c.provider === 'turnstile' || c.provider === 'hcaptcha') ? c : null; },
    api() { const c = this.cfg(); return c ? (c.provider === 'turnstile' ? window.turnstile : window.hcaptcha) : null; },
    load() {
      const c = this.cfg();
      if (!c) return Promise.resolve(false);
      if (this.api()) return Promise.resolve(true);
      if (this.loading) return this.loading;
      this.loading = new Promise(res => {
        const s = document.createElement('script');
        s.src = c.provider === 'turnstile' ? 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit' : 'https://js.hcaptcha.com/1/api.js?render=explicit';
        s.async = true; s.referrerPolicy = 'no-referrer';
        s.onload = () => res(!!this.api()); s.onerror = () => { this.loading = null; res(false); };
        document.head.append(s);
        setTimeout(() => res(!!this.api()), 12000);
      });
      return this.loading;
    },
    async mount(el) {
      const c = this.cfg();
      if (!c) return false;
      this.tok = null;
      if (!(await this.load())) { el.textContent = 'The security check could not be loaded. Check your connection and reload the page.'; return false; }
      this.widget = this.api().render(el, { sitekey: c.siteKey, callback: t => { this.tok = t; }, 'expired-callback': () => { this.tok = null; }, 'error-callback': () => { this.tok = null; } });
      return true;
    },
    token() { return this.tok || undefined; },
    needed() { return !!this.cfg(); },
    reset() { this.tok = null; try { if (this.widget != null && this.api()) this.api().reset(this.widget); } catch (e) { /* ignore */ } }
  };

  const Account = {
    signingOut: false, recovery: false, policyBlock: null, adopting: false,
    sessionUnknown: false,   // a login is stored but the server could not be reached to renew it (not the same as logged out)
    available() { return CLOUD_CONFIGURED && !!(window.supabase && window.supabase.createClient); },
    unavailableReason() {
      const fatal = CONFIG_PROBLEMS.find(p => p.fatal);
      if (fatal) return fatal.text;
      if (!(CFG.supabaseUrl && CFG.supabaseKey)) return 'Online accounts are not switched on in this copy of the game.';
      return 'Online accounts could not be loaded. Check your connection and reload the page.';
    },
    email() { return meta.email || (session && session.user && session.user.email) || null; },
    signedIn() { return !!signedInId(); },

    // Why Google sign-in is not usable right now (null = it can be used). The server is asked, so the
    // button never promises something that is not set up.
    googleProblem() {
      if (!this.available()) return this.unavailableReason();
      if (CFG.googleLogin === false) return 'Google sign-in is switched off in this copy of the game.';
      if (!HTTP_PAGE) return 'Google sign-in needs the game to be opened from its web address (https://), not from a file on this computer.';
      if (!originOk()) return 'Open the game at its official web address to sign in with Google.';
      if (Server.googleOn() === false) return 'Google sign-in is not switched on for this game yet. Use your email, or play as a guest.';
      return null;
    },
    // "Continue with Google": the official Supabase OAuth flow. The browser goes to Google's own page; only
    // your name, email address and picture are shared (no Gmail, Drive, contacts or anything else is requested).
    async googleLogin() {
      await Server.load();
      const why = this.googleProblem();
      if (why) throw Object.assign(new Error(why), { c2cMessage: true });
      meta.oauth = { provider: 'google', at: now() }; saveMeta();
      const { data, error } = await withTimeout(client().auth.signInWithOAuth({
        provider: 'google',
        options: { redirectTo: redirectUrl(), skipBrowserRedirect: true, queryParams: { prompt: 'select_account' } }
      }), 20000, 'Opening Google');
      if (error) throw error;
      // never follow a sign-in address that is not our own Supabase project's authorize endpoint
      let u;
      try { u = new URL(data && data.url); } catch (e) { u = null; }
      if (!u || u.origin !== new URL(CFG.supabaseUrl).origin || u.pathname !== '/auth/v1/authorize' || u.searchParams.get('provider') !== 'google') {
        throw Object.assign(new Error('The Google sign-in address did not look right, so nothing was opened.'), { c2cMessage: true });
      }
      location.assign(u.toString());
      return new Promise(() => { /* the page is leaving */ });
    },
    // Rules for a NEW password: advice here, enforced again by Supabase.
    async checkNewPassword(pw, email) {
      const p = passwordProblem(pw, email);
      if (p) return p;
      if (await passwordBreached(pw)) return 'That password has appeared in known data breaches, so it is not safe to use. Choose another one.';
      return null;
    },
    signupBlock() {
      if (Server.signupsClosed() === true) return 'New accounts are closed right now.';
      if (Server.autoconfirm() === true && CFG.env === 'production') return 'Creating accounts is paused: email verification is switched off on the server, so it is not safe yet. (Owner: turn on "Confirm email" in Supabase, see the setup guide.)';
      return null;
    },
    async signUp(email, password) {
      const block = this.signupBlock();
      if (block) throw Object.assign(new Error(block), { c2cMessage: true });
      const wait = Throttle.waitMs();
      if (wait) throw Object.assign(new Error('Too many attempts. Wait ' + Math.ceil(wait / 1000) + ' seconds and try again.'), { c2cMessage: true });
      const { data, error } = await withTimeout(client().auth.signUp({ email, password, options: { emailRedirectTo: redirectUrl(), captchaToken: Captcha.token() } }), 20000, 'Creating the account');
      Captcha.reset();
      if (error) throw error;
      if (data && data.session) { session = data.session; return { signedIn: true }; }
      // an address that already has an account gets the very same answer: nobody can use this form to find out who has an account
      return { checkEmail: true };
    },
    async resend(email) {
      const { error } = await withTimeout(client().auth.resend({ type: 'signup', email, options: { emailRedirectTo: redirectUrl(), captchaToken: Captcha.token() } }), 20000, 'Sending the email');
      Captcha.reset();
      if (error) throw error;
    },
    async logIn(email, password) {
      const wait = Throttle.waitMs();
      if (wait) throw Object.assign(new Error('Too many attempts. Wait ' + Math.ceil(wait / 1000) + ' seconds and try again.'), { c2cMessage: true });
      const { data, error } = await withTimeout(client().auth.signInWithPassword({ email, password, options: { captchaToken: Captcha.token() } }), 20000, 'Logging in');
      Captcha.reset();
      if (error) { if (error.code === 'invalid_credentials' || /Invalid login credentials/i.test(error.message || '')) Throttle.fail(); throw error; }
      Throttle.ok();
      session = data.session;
      return data.session;
    },
    async forgot(email) {
      const { error } = await withTimeout(client().auth.resetPasswordForEmail(email, { redirectTo: redirectUrl(), captchaToken: Captcha.token() }), 20000, 'Sending the email');
      Captcha.reset();
      if (error) throw error;
    },
    // The 6-digit code from the email: works on any device (an email link only works in the browser that asked for it).
    async verifyCode(email, code, type) {
      const wait = Throttle.waitMs();
      if (wait) throw Object.assign(new Error('Too many attempts. Wait ' + Math.ceil(wait / 1000) + ' seconds and try again.'), { c2cMessage: true });
      const token = String(code || '').replace(/\s+/g, '');
      if (!/^\d{6,8}$/.test(token)) throw Object.assign(new Error('Enter the 6-digit code from the email.'), { c2cMessage: true });
      const { data, error } = await withTimeout(client().auth.verifyOtp({ email, token, type, options: { captchaToken: Captcha.token() } }), 20000, 'Checking the code');
      Captcha.reset();
      if (error) { Throttle.fail(); throw error; }
      Throttle.ok();
      if (type === 'recovery') this.recovery = true;
      session = data.session;
      return data.session;
    },
    async setPassword(pw) {
      const { error } = await withTimeout(client().auth.updateUser({ password: pw }), 20000, 'Saving the password');
      if (error) throw error;
    },
    // How this account signs in, for the account panel
    method() {
      const u = session && session.user;
      if (!u) return null;
      const provs = (u.identities || []).map(i => i.provider);
      const p = (u.app_metadata && u.app_metadata.provider) || provs[0] || 'email';
      return provs.includes('google') && provs.includes('email') ? 'Google and email' : p === 'google' ? 'Google' : 'Email and password';
    },

    // A signed-in account that is not the one whose progress is in this browser right now.
    // Keeps a copy of the current progress, decides with the player what goes where, then reloads.
    async adopt(sess) {
      if (this.adopting) return false;
      if (!takeSwitchLock()) { UI.toast('Another tab of the game is switching accounts right now. Wait a moment and try again.', 5); return false; }
      this.adopting = true;
      const uid = sess.user.id, email = sess.user.email, from = meta.identity, fromGuest = from === 'guest';
      try {
        const here = await captureIdentity();
        const fromUnsynced = !fromGuest && (SLOTS.some(s => meta.dirty[s] || meta.force[s]) || Object.keys(meta.conflict).length > 0);
        // guest progress is always kept; another account's only if part of it never reached the cloud.
        // The copy is read back to prove it is really stored: if it cannot be kept safely, nothing is changed.
        if (fromGuest || fromUnsynced) {
          const where = await keepSafeCopy(from, Object.assign({ email: meta.email, savedAt: now() }, here,
            fromGuest ? {} : { unsynced: true, meta: { slots: meta.slots, dirty: meta.dirty, force: meta.force } }));
          if (!where && (fromUnsynced || meaningful(here))) {
            await this.cancelLogin();
            UI.toast('Your progress on this device could not be copied to a safe place first (the browser refused to store it), so nothing was changed and you are still playing as before.', 9);
            return false;
          }
        }
        UI.busy('Checking your account…');
        let list;
        try { list = await rpc('load_slots', { p_slots: null, p_include_data: false }, 15000); }
        catch (e) {
          UI.busy(null);
          if (isNetErr(e)) {
            meta.pendingAdopt = uid; meta.email = email; saveMeta();
            Sync.setStatus('waiting');
            UI.toast('You are logged in, but the cloud cannot be reached right now. Keep playing: your progress moves to your account as soon as the connection is back.', 7);
            return false;
          }
          throw e;
        }
        UI.busy(null);
        const remote = {};
        for (const r of list || []) remote[r.slot] = r;
        if (SLOTS.some(s => s !== 'extras' && remote[s] && (remote[s].format_version | 0) > supported(s))) {
          // this tab runs an older copy of the game than the one that saved the account: change nothing
          await this.cancelLogin();
          UI.updateNeeded();
          return false;
        }
        const cloudHas = Object.keys(remote).length > 0;
        const own = await getSafeCopy('user:' + uid);
        const localHas = fromGuest && meaningful(here);
        let choices = {};
        if (own && own.unsynced) {
          // this account's own progress that never reached the cloud (kept at an earlier sign-out)
          const om = (own.meta && own.meta.slots) || {}, od = (own.meta && own.meta.dirty) || {};
          const conflicts = [];
          for (const s of SLOTS) {
            const r = remote[s];
            if (own.slots[s] == null) { if (r) choices[s] = 'cloud'; continue; }
            if (!od[s]) { choices[s] = r ? 'cloud' : 'own'; continue; }
            if (!r || r.revision === (om[s] && om[s].rev)) { choices[s] = 'own'; continue; }
            conflicts.push({ slot: s, remote: r, local: summarize(s, parse(own.slots[s])), localAt: (parse(own.slots[s]) || {}).updated || 0, ownCopy: true });
          }
          if (conflicts.length) {
            const ch = await UI.askConflicts(conflicts, true);
            for (const c of conflicts) choices[c.slot] = ch[c.slot] === 'local' ? 'own' : 'cloud';
          }
        } else if (localHas && !cloudHas) {
          const pick = await UI.askTransfer(here);
          if (pick === 'cancel') { await this.cancelLogin(); return false; }
          if (pick === 'move') for (const s of SLOTS) if (here.slots[s] != null) choices[s] = 'local';
        } else if (localHas && cloudHas) {
          const pick = await UI.askMerge(here, remote);
          if (!pick) { await this.cancelLogin(); return false; }
          choices = pick;
        } else {
          for (const s of SLOTS) if (remote[s]) choices[s] = 'cloud';
        }

        UI.busy('Getting your progress ready…');
        const down = SLOTS.filter(s => choices[s] === 'cloud');
        let downloaded = [];
        if (down.length) {
          const data = await rpc('load_slots', { p_slots: down, p_include_data: true }, 30000);
          for (const r of data || []) {
            if (await sha256(r.data) !== r.sha256 || !valid[r.slot](parse(r.data))) throw new Error('A cloud save failed its integrity check. Nothing was changed.');
          }
          downloaded = data || [];
        }
        // from here on the running game must not write: we rewrite storage for the account
        switching = true;
        const slotsMeta = {}, dirty = {}, force = {}, moved = [];
        for (const s of SLOTS) {
          const c = choices[s];
          if (c === 'cloud') {
            const r = downloaded.find(x => x.slot === s);
            if (r) { await applySlot(s, r.data); slotsMeta[s] = { rev: r.revision, hash: r.sha256, at: now() }; }
          } else if (c === 'local') {
            await applySlot(s, here.slots[s]);
            dirty[s] = true; moved.push(s);
            slotsMeta[s] = { rev: remote[s] ? remote[s].revision : 0, hash: null };
            if (remote[s]) force[s] = 'transfer';
          } else if (c === 'own') {
            await applySlot(s, own.slots[s]);
            const om = (own.meta && own.meta.slots && own.meta.slots[s]) || { rev: 0, hash: null };
            slotsMeta[s] = { rev: remote[s] ? remote[s].revision : om.rev || 0, hash: om.hash || null };
            dirty[s] = true;
            if (remote[s] && remote[s].revision !== om.rev) force[s] = true;
          } else {
            await applySlot(s, null);
          }
        }
        if (choices.profile === 'local') {
          here.point ? rawSet(KEYS.point, here.point) : rawDel(KEYS.point);
          here.safety ? rawSet(KEYS.safety, here.safety) : rawDel(KEYS.safety);
        } else if (choices.profile === 'own') {
          own.point ? rawSet(KEYS.point, own.point) : rawDel(KEYS.point);
          own.safety ? rawSet(KEYS.safety, own.safety) : rawDel(KEYS.safety);
        } else { rawDel(KEYS.point); rawDel(KEYS.safety); }
        await GameIdb.write({ [KEYS.point]: rawGet(KEYS.point), [KEYS.safety]: rawGet(KEYS.safety) });
        if (own && own.unsynced) await dropSafeCopy('user:' + uid);
        Object.assign(meta, {
          identity: 'user:' + uid, email, entry: 'account', slots: slotsMeta, dirty, force, conflict: {},
          pendingAdopt: null, transfer: moved.length && fromGuest ? { uid, slots: moved, startedAt: now() } : null
        });
        saveMeta();
        UI.busy('Loading your progress…');
        reloadSoon();
        return true;
      } catch (e) {
        switching = false;
        UI.busy(null);
        UI.toast('Could not open your account: ' + friendly(e) + ' Your progress on this device is unchanged.', 7);
        console.warn('[C2C] adopt', e);
        return false;
      } finally { this.adopting = false; releaseSwitchLock(); }
    },

    async cancelLogin() {
      this.signingOut = true;
      try { await client().auth.signOut({ scope: 'local' }); } catch (e) { /* ignore */ }
      this.signingOut = false;
      session = null;
      meta.pendingAdopt = null; saveMeta();
      UI.busy(null);
    },

    // After moving guest progress: confirm the cloud really holds exactly what was sent.
    async verifyTransfer() {
      const t = meta.transfer;
      if (!t || Sync.busy || SLOTS.some(s => t.slots.includes(s) && (meta.dirty[s] || meta.force[s]))) return false;
      try {
        const list = await rpc('load_slots', { p_slots: t.slots, p_include_data: false }, 15000);
        const ok = t.slots.every(s => { const r = (list || []).find(x => x.slot === s); return r && meta.slots[s] && r.sha256 === meta.slots[s].hash; });
        if (!ok) return false;
        await rpc('touch_account', { p_display_name: null, p_guest_linked: true }, 10000).catch(() => null);
        await patchSafeCopy('guest', { transferredTo: t.uid, transferredAt: now() });
        meta.transfer = null; saveMeta();
        UI.toast('Your guest progress is now saved in your account.', 5);
        UI.refresh && UI.refresh();
        return true;
      } catch (e) { return false; }
    },

    // scope 'local' = this browser only; 'global' = every device where this account is logged in
    async signOut(scope) {
      scope = scope === 'global' ? 'global' : 'local';
      if (!signedInId()) {
        this.signingOut = true;
        try { await client().auth.signOut({ scope }); } catch (e) { /* ignore */ }
        this.signingOut = false; session = null; meta.pendingAdopt = null; saveMeta();
        UI.refresh && UI.refresh();
        return;
      }
      UI.busy('Saving your progress to the cloud…');
      try { await withTimeout(Sync.run(), 30000); } catch (e) { /* checked below */ }
      UI.busy(null);
      const unsynced = SLOTS.some(s => meta.dirty[s] || meta.force[s]) || Object.keys(meta.conflict).length > 0;
      if (unsynced) {
        const go = await UI.confirm('Some progress is not in the cloud yet',
          'Your latest progress could not be uploaded (no connection, or a choice is waiting). If you sign out now it stays safely on this device and is uploaded the next time you log in here.',
          'Sign out and keep it here', 'Stay logged in');
        if (!go) return;
      } else {
        const go = await UI.confirm(scope === 'global' ? 'Sign out on every device?' : 'Sign out?',
          scope === 'global'
            ? 'This logs your account out everywhere: on this device and on every other phone, tablet and computer where you are logged in. Your progress is safe in your account. After signing out, this browser plays as a guest.'
            : 'Your progress is safe in your account. Log in again on any device to continue. After signing out, this browser plays as a guest.',
          'Sign out', 'Cancel');
        if (!go) return;
      }
      if (!takeSwitchLock()) { UI.toast('Another tab of the game is busy switching accounts. Wait a moment and try again.', 5); return; }
      const uid = signedInId();
      UI.busy('Signing out…');
      const here = await captureIdentity();
      if (unsynced) {
        const where = await keepSafeCopy('user:' + uid, Object.assign({ email: meta.email, savedAt: now(), unsynced: true, meta: { slots: meta.slots, dirty: meta.dirty, force: meta.force } }, here));
        if (!where) {
          UI.busy(null); releaseSwitchLock();
          UI.toast('Your newest progress is not in the cloud yet and could not be copied to a safe place, so you stay logged in. Try "Save to cloud now" first.', 9);
          return;
        }
      } else { await dropSafeCopy('user:' + uid); await purgeSnapshots('user:' + uid); }
      this.signingOut = true;
      try { await withTimeout(client().auth.signOut({ scope }), 8000); } catch (e) { /* local sign-out still happens */ }
      switching = true;
      const guest = await getSafeCopy('guest');
      await restoreIdentity(guest && !guest.transferredTo ? guest : null);
      Object.assign(meta, { identity: 'guest', email: null, slots: {}, dirty: {}, force: {}, conflict: {}, transfer: null, pendingAdopt: null, oauth: null });
      saveMeta();
      reloadSoon();
    },

    sessionLost() {
      if (!signedInId()) return;
      this.needLogin();
    },
    // The cloud refused the login: refresh it once; only if that fails, ask the player to log in.
    async recheckLogin() {
      if (this.rechecking || !signedInId()) return;
      this.rechecking = true;
      try {
        const { data, error } = await withTimeout(client().auth.refreshSession(), 10000, 'Checking the login');
        if (!error && data && data.session) { session = data.session; this.sessionUnknown = false; Sync.authBroken = false; Sync.schedule(300); UI.refresh && UI.refresh(); return; }
        if (error && isNetErr(error)) { Sync.setStatus('offline'); Sync.schedule(30000); return; }
        this.needLogin();
      } catch (e) {
        if (isNetErr(e)) { Sync.setStatus('offline'); Sync.schedule(30000); } else this.needLogin();
      } finally { this.rechecking = false; }
    },
    needLogin() {
      Sync.setStatus('signin');
      if (!UI.booted) return;   // afterBoot shows the same banner
      UI.showBanner('Your login has ended. Log in again to keep saving to the cloud (your progress is safe on this device).', 'Log in', () => this.loginAgain());
    },
    async loginAgain() {
      const s = await UI.auth('login');
      if (!s) return;
      if (s.user.id === signedInId()) { session = s; Sync.authBroken = true; Sync.authOk(); Sync.schedule(200); UI.refresh(); }
      else await this.adopt(s);
    },

    async policyCheck() {
      const p = await rpc('get_client_policy', {}, 6000);
      if (!p) return;
      const mins = (p.min_formats && typeof p.min_formats === 'object') ? p.min_formats : {};
      if (['profile', 'career', 'settings'].some(s => Number(mins[s]) > FMT[s])) this.policyBlock = p.message || 'A new version of the game is available. Reload the page to keep saving to the cloud.';
      else if (p.uploads_paused) this.policyBlock = p.message || 'Cloud saving is paused for maintenance. Your progress is kept on this device.';
    },

    async preBoot() {
      let plan;
      try { plan = await withTimeout(compareWithCloud(), 9000, 'Checking the cloud'); }
      catch (e) { Sync.setStatus(isAuthErr(e) ? 'signin' : 'offline'); return; }
      if (plan.conflicts.length) {
        const ch = await UI.askConflicts(plan.conflicts, false);
        for (const c of plan.conflicts) {
          if (ch[c.slot] === 'cloud') plan.download.push(c.slot);
          else { meta.force[c.slot] = true; meta.dirty[c.slot] = true; }
        }
        saveMeta();
      }
      if (plan.download.length) {
        try { await downloadSlots(plan.download); }
        catch (e) { UI.toast('Could not load your newest cloud progress (' + friendly(e) + '). You are playing the copy on this device.', 7); }
      }
    },

    // During play: settle a conflict reported by an upload.
    async resolveConflicts() {
      const list = Object.keys(meta.conflict).map(slot => ({ slot, remote: meta.conflict[slot].remote, local: summarize(slot, parse(readSlot(slot))), localAt: (parse(readSlot(slot)) || {}).updated || 0 }));
      if (!list.length) return;
      const ch = await UI.askConflicts(list, false);
      const toCloud = list.filter(c => ch[c.slot] === 'cloud').map(c => c.slot);
      for (const c of list) if (ch[c.slot] !== 'cloud') { meta.force[c.slot] = true; meta.dirty[c.slot] = true; delete meta.conflict[c.slot]; }
      saveMeta();
      if (toCloud.length) {
        UI.busy('Loading the cloud progress…');
        try {
          switching = true;
          for (const s of toCloud) delete meta.conflict[s];
          const list2 = await rpc('load_slots', { p_slots: toCloud, p_include_data: true }, 30000);
          for (const r of list2 || []) if (await sha256(r.data) !== r.sha256 || !valid[r.slot](parse(r.data))) throw new Error('integrity check failed');
          for (const r of list2 || []) {
            const key = r.slot === 'profile' ? KEYS.profile : r.slot === 'career' ? KEYS.career : r.slot === 'settings' ? KEYS.settings : null;
            const old = key && rawGet(key);
            if (old) await snapshot(key, old, 'before-cloud-download');
            await applySlot(r.slot, r.data);
            meta.slots[r.slot] = { rev: r.revision, hash: r.sha256, at: now() };
            delete meta.dirty[r.slot];
          }
          saveMeta();
          reloadSoon();
          return;
        } catch (e) {
          switching = false; UI.busy(null);
          for (const s of toCloud) meta.conflict[s] = meta.conflict[s] || { remote: null, at: now() };
          saveMeta();
          UI.toast('Could not load the cloud progress: ' + friendly(e), 6);
        }
      }
      Sync.schedule(300);
    },

    async checkForNewer() {
      if (!signedInId() || !session || Sync.busy || navigator.onLine === false) return;
      try {
        const plan = await compareWithCloud();
        if (plan.download.length && !SLOTS.some(s => meta.dirty[s])) UI.newerAvailable(plan.download);
        if (plan.conflicts.length) { for (const c of plan.conflicts) meta.conflict[c.slot] = { remote: c.remote, at: now() }; saveMeta(); UI.conflictBanner(); }
      } catch (e) { /* next time */ }
    },

    async loadNewer(slots) {
      UI.busy('Loading your newest progress…');
      try { switching = true; await downloadSlots(slots); reloadSoon(); }
      catch (e) { switching = false; UI.busy(null); UI.toast('Could not load it: ' + friendly(e), 6); }
    },

    async history(slot) { return rpc('list_save_history', { p_slot: slot, p_limit: 20 }, 15000); },
    async restoreCloudVersion(id, slot) {
      const m = meta.slots[slot] || { rev: 0 };
      if (meta.dirty[slot]) await Sync.run();
      const r = await rpc('restore_save_from_history', { p_id: id, p_base_revision: (meta.slots[slot] || m).rev || 0 }, 30000);
      if (!r || !r.ok) throw new Error(r && r.reason === 'conflict' ? 'your progress changed in the meantime, try again' : (r && r.reason) || 'not restored');
      await this.loadNewer([slot]);
    },
    async purchases() { return rpc('my_purchases', {}, 15000); }
  };

  // Purchased coins (future): every coin line in the server ledger is applied to the save once.
  // The save remembers which ledger lines it already contains, so nothing is counted twice, and a
  // lost or reset save gets its purchases back automatically ("restore purchases").
  async function applyGrants() {
    if (!signedInId() || !session) return 0;
    const mp = await rpc('my_purchases', {}, 8000);
    const lines = ((mp && mp.ledger) || []).filter(l => l.currency === 'coins');
    if (!lines.length) return 0;
    const text = rawGet(KEYS.profile), p = parse(text);
    if (!valid.profile(p)) return 0;
    const applied = new Set(Array.isArray(p.c2cLedger) ? p.c2cLedger : []);
    let delta = 0;
    const add = [];
    for (const l of lines) if (!applied.has(l.id)) { delta += Number(l.amount) || 0; add.push(l.id); }
    if (!add.length) return 0;
    p.coins = Math.max(0, (p.coins | 0) + delta);
    p.c2cLedger = [...applied, ...add];
    p.updated = now();
    const out = JSON.stringify(p);
    rawSet(KEYS.profile, out);
    await GameIdb.write({ [KEYS.profile]: out });
    meta.dirty.profile = true; saveMeta();
    UI.toast(delta >= 0 ? `Purchased coins added to your club: +${fmtNum(delta)}` : `A refunded purchase was removed: ${fmtNum(delta)} coins`, 6);
    return delta;
  }

  // what to tell the player when a sign-in link or Google sign-in comes back with an error
  const arrivalText = a => {
    const e = String((a && a.error) || ''), c = String((a && a.code) || ''), k = String((a && a.kind) || '');
    if (/otp_expired|expired|already used|invalid/i.test(e + ' ' + c)) return 'That link has expired or was already used. Ask for a new one from the login screen.';
    if (/identity_already_exists|already linked/i.test(e + ' ' + c)) return 'That Google account is already linked to a different account.';
    if (/access_denied|denied|cancel/i.test(e + ' ' + c + ' ' + k)) return 'The sign-in was cancelled, so nothing changed.';
    return 'That sign-in did not finish. Please try again.';
  };

  function friendly(e) {
    if (e && e.c2cMessage) return e.message;     // our own, already written for players
    const m = String((e && (e.message || e.error_description)) || e || '');
    const code = e && (e.code || e.error_code);
    if (code === 'invalid_credentials' || /Invalid login credentials/i.test(m)) return 'The email or password is not right.';
    if (code === 'email_not_confirmed' || /Email not confirmed/i.test(m)) return 'This email address is not verified yet. Open the link we emailed you (or type the code from the email), or send it again.';
    if (code === 'weak_password' || /Password should|weak password|password is known to be weak/i.test(m)) return 'Choose a stronger password: at least 10 characters, not a common word and not one from a known breach.';
    if (code === 'same_password' || /should be different from the old password/i.test(m)) return 'Choose a password that is different from the old one.';
    if (code === 'over_email_send_rate_limit' || code === 'over_request_rate_limit' || code === 'over_sms_send_rate_limit' || /rate limit|too many/i.test(m) || (e && e.status === 429)) return 'Too many attempts. Wait a few minutes and try again.';
    if (code === 'captcha_failed' || /captcha/i.test(m)) return 'The security check did not pass. Complete it again and retry.';
    if (code === 'otp_expired' || /token has expired|otp.*expired|invalid or has expired|expired or is invalid/i.test(m)) return 'That code or link has expired or was already used. Ask for a new one.';
    if (code === 'signup_disabled' || /signups not allowed|signup is disabled|signups are disabled/i.test(m)) return 'New accounts are closed right now.';
    if (code === 'user_banned' || /user is banned/i.test(m)) return 'This account is not available. Contact support.';
    if (code === 'provider_disabled' || /provider is not enabled|unsupported provider/i.test(m)) return 'This way of signing in is not switched on.';
    if (code === 'flow_state_not_found' || code === 'flow_state_expired' || /code verifier|flow state|PKCE/i.test(m)) return 'That sign-in link was opened in a different browser than the one that asked for it (or it expired). Start again here, or use the 6-digit code from the email.';
    if (code === 'session_not_found' || code === 'refresh_token_not_found' || /session.*(not found|expired)|refresh token/i.test(m)) return 'Your login has ended. Log in again.';
    if (/valid email|invalid format|unable to validate email/i.test(m)) return 'Enter a valid email address.';
    if (isNetErr(e)) return 'No connection to the server. Check your internet connection and try again.';
    if (/expired|invalid JWT/i.test(m)) return 'Your login has expired. Log in again.';
    // messages written by this game's own code (for example "A cloud save failed its integrity check") are fine to show
    if (e instanceof Error && m && !e.status && !e.code && !e.__isAuthError && e.name !== 'AuthRetryableFetchError') return m.replace(/\.$/, '') + '.';
    // anything else: never show raw technical text to a player (it is in the console for support)
    if (m) console.warn('[C2C] error shown to the player as generic:', m, code || '');
    return 'Something went wrong. Please try again in a moment.';
  }

  // ------------------------------------------------------------------ interface
  const CSS = `
.c2c-ov{position:fixed;inset:0;z-index:9700;display:flex;align-items:center;justify-content:center;padding:20px 14px;background:rgba(3,5,9,.74);backdrop-filter:blur(4px);-webkit-backdrop-filter:blur(4px);overflow:auto;font-family:var(--body);color:var(--ice)}
.c2c-card{position:relative;width:min(520px,100%);margin:auto;display:flex;flex-direction:column;gap:14px;padding:24px 26px 22px;border-radius:12px;border:1px solid rgba(190,210,232,.22);background:radial-gradient(90% 60% at 50% 0%,rgba(245,196,0,.08),transparent 70%),linear-gradient(180deg,rgba(16,23,34,.98),rgba(7,10,16,.98));box-shadow:0 30px 80px -20px rgba(0,0,0,.85)}
.c2c-card.wide{width:min(720px,100%)}
.c2c-card h2{margin:0;font:900 clamp(26px,3.4vw,34px)/.95 var(--display);text-transform:uppercase;letter-spacing:.01em}
.c2c-card p{margin:0;color:var(--muted);line-height:1.45;font-size:15.5px}
.c2c-card p b{color:var(--ice)}
.c2c-card .eyebrow{justify-content:flex-start;padding-right:0}
.c2c-x{position:absolute;top:10px;right:10px;width:36px;height:36px;border-radius:6px;border:1px solid var(--line-2);background:rgba(255,255,255,.03);color:var(--muted);cursor:pointer;font:700 20px/1 var(--body)}
.c2c-x:hover{color:var(--ice);border-color:rgba(238,243,247,.5)}
.c2c-row{display:flex;flex-wrap:wrap;gap:10px;align-items:center}
.c2c-row.end{justify-content:flex-end}
.c2c-card .btn{display:inline-flex;align-items:center;justify-content:center;gap:8px;width:auto;margin-top:0;font-size:19px;padding:11px 20px;min-height:46px}
.c2c-card .btn.small{font-size:15px;padding:8px 12px;min-height:36px}
.c2c-card .btn.ghost{color:var(--ice);border-color:var(--line-2);background:rgba(255,255,255,.02)}
.c2c-card .btn.ghost:hover:not([disabled]){background:rgba(238,243,247,.08)}
.c2c-card .btn.danger{border-color:rgba(215,38,61,.6);color:#ff9aa6;background:rgba(215,38,61,.08)}
.c2c-card .btn[disabled]{opacity:.5;cursor:progress}
.c2c-card .btn.full{width:100%}
.c2c-link{background:none;border:0;padding:0;color:#ffd36b;font:600 14.5px var(--body);cursor:pointer;text-decoration:underline;text-underline-offset:3px}
.c2c-link:hover{color:#ffe9a8}
.c2c-tabs{display:grid;grid-template-columns:1fr 1fr;border:1px solid var(--line-2);border-radius:8px;overflow:hidden}
.c2c-tabs button{padding:10px 8px;background:rgba(255,255,255,.02);border:0;color:var(--muted);cursor:pointer;font:800 17px var(--display);text-transform:uppercase;letter-spacing:.04em}
.c2c-tabs button.on{background:var(--gold);color:var(--gold-ink)}
.c2c-form{display:flex;flex-direction:column;gap:12px}
.c2c-field{display:flex;flex-direction:column;gap:5px}
.c2c-field span{font:700 12px var(--body);letter-spacing:.16em;text-transform:uppercase;color:var(--muted)}
.c2c-field input{width:100%;padding:11px 12px;border-radius:6px;border:1px solid var(--line-2);background:rgba(255,255,255,.05);color:var(--ice);font:600 16px var(--body)}
.c2c-field input:focus{outline:2px solid var(--gold);outline-offset:1px;border-color:transparent}
.c2c-field small{color:var(--dim);font-size:13px}
.c2c-msg{padding:10px 12px;border-radius:6px;font-size:14.5px;line-height:1.4;border:1px solid}
.c2c-msg.err{color:#ffb3bc;border-color:rgba(215,38,61,.5);background:rgba(215,38,61,.1)}
.c2c-msg.ok{color:#9de6c3;border-color:rgba(95,211,159,.45);background:rgba(95,211,159,.08)}
.c2c-msg.info{color:var(--ice);border-color:var(--line-2);background:rgba(255,255,255,.04)}
.c2c-note{display:flex;gap:10px;align-items:flex-start;padding:10px 12px;border-radius:8px;background:rgba(255,255,255,.04);border:1px solid var(--line);color:var(--muted);font-size:14px;line-height:1.45}
.c2c-note svg{flex:none;margin-top:1px}
.c2c-sum{display:grid;gap:10px}
.c2c-opt{display:grid;grid-template-columns:auto 1fr;gap:4px 12px;align-items:start;padding:12px 14px;border-radius:10px;border:1px solid var(--line-2);background:rgba(255,255,255,.03);cursor:pointer;text-align:left;color:var(--ice);font-family:var(--body)}
.c2c-opt input{margin:4px 0 0;accent-color:#f5c400;width:18px;height:18px}
.c2c-opt b{font:800 18px/1.1 var(--display);text-transform:uppercase;letter-spacing:.02em}
.c2c-opt small{grid-column:2;color:var(--muted);font-size:14px;line-height:1.4}
.c2c-opt.on{border-color:#f5c400;background:rgba(245,196,0,.08)}
.c2c-slot{display:flex;flex-direction:column;gap:8px;padding:12px;border-radius:10px;border:1px solid var(--line);background:rgba(255,255,255,.02)}
.c2c-slot h4{margin:0;font:800 16px var(--display);letter-spacing:.08em;text-transform:uppercase;color:#ffd36b}
.c2c-slot .c2c-pair{display:grid;grid-template-columns:1fr 1fr;gap:8px}
@media (max-width:560px){.c2c-slot .c2c-pair{grid-template-columns:1fr}}
.c2c-busy{position:fixed;inset:0;z-index:9800;display:flex;align-items:center;justify-content:center;background:rgba(3,5,9,.6);backdrop-filter:blur(2px)}
.c2c-busy div{display:flex;align-items:center;gap:12px;padding:14px 20px;border-radius:10px;border:1px solid var(--line-2);background:rgba(10,15,22,.96);font:700 16px var(--body)}
.c2c-spin{width:20px;height:20px;border-radius:50%;border:3px solid rgba(255,255,255,.18);border-top-color:#f5c400;animation:c2cspin .8s linear infinite}
@keyframes c2cspin{to{transform:rotate(360deg)}}
.c2c-toast{position:fixed;left:50%;bottom:max(22px,calc(env(safe-area-inset-bottom,0px) + 14px));transform:translateX(-50%);z-index:9900;max-width:min(560px,calc(100% - 28px));padding:10px 14px;border-radius:8px;border:1px solid var(--line-2);background:rgba(9,13,20,.96);font:600 15px/1.4 var(--body);color:var(--ice);box-shadow:0 12px 30px rgba(0,0,0,.5)}
.c2c-banner{position:fixed;left:50%;top:max(70px,calc(env(safe-area-inset-top,0px) + 64px));transform:translateX(-50%);z-index:9650;display:flex;align-items:center;gap:12px;max-width:min(640px,calc(100% - 24px));padding:10px 12px 10px 14px;border-radius:10px;border:1px solid rgba(245,196,0,.55);background:rgba(20,16,4,.96);font:600 15px/1.35 var(--body);color:var(--ice);box-shadow:0 14px 34px rgba(0,0,0,.55)}
.c2c-banner .btn{width:auto;margin:0;font-size:15px;padding:7px 12px;min-height:34px;display:inline-flex}
.c2c-chip{display:inline-flex;align-items:center;gap:7px;height:40px;padding:0 12px 0 10px;border-radius:var(--r);border:1px solid var(--line-2);background:rgba(238,243,247,.04);color:var(--ice);cursor:pointer;font:700 13.5px var(--body);letter-spacing:.04em;text-transform:uppercase;white-space:nowrap}
.c2c-chip:hover,.c2c-chip:focus-visible{background:rgba(238,243,247,.12);border-color:rgba(238,243,247,.4)}
.c2c-chip i{width:9px;height:9px;border-radius:50%;background:#8e9db0;flex:none}
.c2c-chip[data-s=saved] i{background:#5fd39f}.c2c-chip[data-s=saving] i,.c2c-chip[data-s=pending] i{background:#f5c400}
.c2c-chip[data-s=offline] i,.c2c-chip[data-s=retrying] i,.c2c-chip[data-s=waiting] i{background:#ff9f43}
.c2c-chip[data-s=error] i,.c2c-chip[data-s=conflict] i,.c2c-chip[data-s=signin] i,.c2c-chip[data-s=update] i{background:#ff5c6c}
.c2c-chip[data-s=saving] i{animation:c2cpulse 1s ease-in-out infinite}
@keyframes c2cpulse{50%{opacity:.35}}
@media (max-width:720px){.c2c-chip span{display:none}.c2c-chip{padding:0 10px}}
.c2c-acct-sec{display:flex;flex-direction:column;gap:8px;padding-top:12px;border-top:1px solid var(--line)}
.c2c-acct-sec h3{margin:0;font:800 15px var(--display);letter-spacing:.14em;text-transform:uppercase;color:#ffd36b}
.c2c-kv{display:grid;grid-template-columns:auto 1fr;gap:4px 14px;font-size:14.5px}
.c2c-kv span{color:var(--muted)}
.c2c-list{display:flex;flex-direction:column;gap:6px;max-height:260px;overflow:auto}
.c2c-item{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:8px 10px;border-radius:8px;border:1px solid var(--line);background:rgba(255,255,255,.02);font-size:14px}
.c2c-item small{display:block;color:var(--muted);font-size:12.5px}
.c2c-first-acct{display:flex;flex-direction:column;align-items:center;gap:8px;max-width:640px;text-align:center}
.c2c-first-acct p{margin:0;color:rgba(238,243,247,.86);font:600 14.5px/1.45 var(--body);text-shadow:0 2px 8px #000}
.c2c-first-acct .c2c-badges{display:flex;flex-wrap:wrap;gap:8px;justify-content:center}
.c2c-first-acct .c2c-badges span{padding:4px 10px;border-radius:99px;border:1px solid var(--line-2);background:rgba(10,15,22,.7);font:700 12.5px var(--body);letter-spacing:.06em;color:var(--muted)}
.c2c-gbadge{display:inline-grid;place-items:center;width:22px;height:22px;margin-right:10px;border-radius:50%;background:#e8edf3;color:#3c4043;font:800 14px/1 var(--body);font-style:normal;vertical-align:middle}
.c2c-google-btn{display:inline-flex;align-items:center;justify-content:center}
.c2c-google-btn .c2c-gbadge{margin:0 10px 0 0}
.fz-pick.off,.fz-pick[disabled],.c2c-google-btn[disabled]{opacity:.55;cursor:not-allowed}
.c2c-or{display:flex;align-items:center;gap:12px;color:var(--dim);font:700 12px var(--body);letter-spacing:.16em;text-transform:uppercase}
.c2c-or:before,.c2c-or:after{content:"";height:1px;flex:1;background:var(--line-2)}
.c2c-entry-links{display:flex;flex-wrap:wrap;gap:6px 12px;justify-content:center;align-items:center;color:var(--dim)}
.c2c-entry-msg{max-width:560px;width:100%}
.c2c-codebox{display:flex;flex-direction:column;gap:8px;padding:12px;border-radius:8px;border:1px dashed var(--line-2)}
.c2c-codebox p{font-size:14px}
.c2c-codebox input{flex:1;min-width:120px;padding:10px 12px;border-radius:6px;border:1px solid var(--line-2);background:rgba(255,255,255,.05);color:var(--ice);font:700 20px/1 var(--body);letter-spacing:.3em;text-align:center}
.c2c-captcha{min-height:65px;display:flex;justify-content:center}
.c2c-warnbox{display:flex;flex-direction:column;gap:6px;padding:10px 12px;border-radius:8px;border:1px solid rgba(245,196,0,.5);background:rgba(245,196,0,.07);font-size:14px;line-height:1.4}
`;
  const ICON_INFO = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><circle cx="12" cy="12" r="10"/><path d="M12 11v6M12 7.5v.5"/></svg>';
  const h = (tag, attrs, ...kids) => {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
      else if (k === 'html') el.innerHTML = v;
      else if (k === 'class') el.className = v;
      else el.setAttribute(k, v === true ? '' : v);
    }
    for (const c of kids.flat()) if (c != null && c !== false) el.append(c.nodeType ? c : document.createTextNode(String(c)));
    return el;
  };

  // Focus a field shortly after a window opens, but never pull the cursor out of a field the player is already typing in.
  const focusSoon = (root, el) => setTimeout(() => { const a = document.activeElement; if (el && !(a && a.tagName === 'INPUT' && root.contains(a))) el.focus(); }, 30);
  const UI = {
    styled: false, busyEl: null, chip: null, banner: null, panelOpen: false,
    css() { if (this.styled) return; this.styled = true; document.head.append(h('style', { id: 'c2c-css' }, CSS)); },
    busy(text) {
      this.css();
      if (!text) { if (this.busyEl) this.busyEl.remove(); this.busyEl = null; return; }
      if (!this.busyEl) { this.busyEl = h('div', { class: 'c2c-busy', role: 'status' }, h('div', {}, h('i', { class: 'c2c-spin' }), h('span', {}))); document.body.append(this.busyEl); }
      this.busyEl.querySelector('span').textContent = text;
    },
    toast(text, sec) {
      this.css();
      const t = h('div', { class: 'c2c-toast', role: 'status' }, text);
      document.body.append(t);
      setTimeout(() => t.remove(), (sec || 3.5) * 1000);
    },
    // A modal card. buttons: [{label, kind, value}]; resolves with the clicked value (or null on close).
    modal({ eyebrow, title, body, buttons, wide, closable, onOpen }) {
      this.css();
      return new Promise(res => {
        let done = false;
        const finish = v => { if (done) return; done = true; ov.remove(); document.removeEventListener('keydown', key, true); res(v); };
        const card = h('div', { class: 'c2c-card' + (wide ? ' wide' : ''), role: 'dialog', 'aria-modal': 'true', 'aria-label': title },
          closable ? h('button', { type: 'button', class: 'c2c-x', 'aria-label': 'Close', onclick: () => finish(null) }, '×') : null,
          eyebrow ? h('div', { class: 'eyebrow' }, eyebrow) : null,
          title ? h('h2', {}, title) : null,
          body || null,
          buttons && buttons.length ? h('div', { class: 'c2c-row end' }, ...buttons.map(b => h('button', { type: 'button', class: 'btn ' + (b.kind || 'ghost'), id: b.id || null, onclick: () => finish(typeof b.value === 'function' ? b.value() : b.value) }, b.label))) : null);
        const ov = h('div', { class: 'c2c-ov' }, card);
        const key = e => { if (e.key === 'Escape' && closable) { e.stopPropagation(); finish(null); } };
        document.addEventListener('keydown', key, true);
        document.body.append(ov);
        const first = card.querySelector('input') || card.querySelector('.btn.go') || card.querySelector('.btn');
        focusSoon(ov, first);
        onOpen && onOpen({ card, finish });
      });
    },
    confirm(title, text, yes, no) {
      return this.modal({ title, body: h('p', {}, text), buttons: [{ label: no || 'Cancel', value: false }, { label: yes || 'OK', kind: 'go', value: true, id: 'c2c-yes' }] }).then(v => !!v);
    },

    // The login screen, shown once on a new device: Google, email, or guest.
    entry() {
      this.css();
      return new Promise(res => {
        const bgUrl = (window.__LOADING_BG__ || [])[0];
        let logoSrc = null;
        try { logoSrc = typeof gameInfo.logo === 'function' ? gameInfo.logo() : gameInfo.logo; } catch (e) { logoSrc = null; }
        if (!logoSrc) { const im = document.querySelector('#loading img, .loading img, img[alt*="Coast"]'); logoSrc = im && im.src; }
        const msg = h('div', { 'aria-live': 'polite', class: 'c2c-entry-msg' });
        const google = h('button', { type: 'button', class: 'fz-pick c2c-google-pick', id: 'c2c-google' }, h('span', { class: 'mk' }, h('i', { class: 'c2c-gbadge', 'aria-hidden': 'true' }, 'G'), 'Continue with Google'), h('span', { class: 'ms' }, 'The quickest way. Google only tells us your name and email address.'));
        const email = h('button', { type: 'button', class: 'fz-pick', id: 'c2c-login' }, h('span', { class: 'mk' }, 'Continue with Email'), h('span', { class: 'ms' }, 'Log in, or create an account with your email address and a password.'));
        const guest = h('button', { type: 'button', class: 'fz-pick go', id: 'c2c-guest' }, h('span', { class: 'mk' }, 'Continue as Guest'), h('span', { class: 'ms' }, 'Play straight away. Your progress is saved in this browser.'));
        const links = h('div', { class: 'c2c-entry-links' },
          h('button', { type: 'button', class: 'c2c-link', id: 'c2c-entry-login' }, 'Log In'), h('span', { 'aria-hidden': 'true' }, '·'),
          h('button', { type: 'button', class: 'c2c-link', id: 'c2c-entry-signup' }, 'Create Account'), h('span', { 'aria-hidden': 'true' }, '·'),
          h('button', { type: 'button', class: 'c2c-link', id: 'c2c-entry-forgot' }, 'Forgot Password'));
        const bg = h('div', { class: 'fz-bg' });
        if (bgUrl) bg.style.backgroundImage = "url('" + bgUrl + "')";
        const scr = h('div', { class: 'fz-first', id: 'c2c-entry', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'How do you want to play?', style: 'z-index:9690' }, bg,
          h('div', { class: 'fz-box' },
            logoSrc ? h('img', { class: 'fz-logo', src: logoSrc, alt: 'Coast to Coast Hockey', draggable: 'false' }) : null,
            h('div', { class: 'fz-picks' }, google, email, guest),
            links, msg,
            h('div', { class: 'c2c-first-acct' },
              h('div', { class: 'c2c-badges' }, h('span', {}, 'No account needed to play'), h('span', {}, 'Create one any time'), h('span', {}, 'Your guest progress comes with you')),
              h('p', {}, 'Guest progress is kept in this browser on this device. Clearing the browser\'s data, or playing on another device, does not bring it along. With an account it is saved in the cloud.'))));
        document.body.append(scr);
        guest.focus();
        const paint = () => {
          const why = Account.googleProblem();
          google.disabled = !!why;
          google.classList.toggle('off', !!why);
          google.querySelector('.ms').textContent = why || 'The quickest way. Google only tells us your name and email address.';
        };
        paint();
        Server.load().then(paint);
        guest.onclick = () => { meta.entry = 'guest'; saveMeta(); scr.remove(); res('guest'); };
        google.onclick = async () => {
          msg.innerHTML = '';
          UI.busy('Opening Google…');
          try { await Account.googleLogin(); }
          catch (err) { UI.busy(null); msg.append(h('div', { class: 'c2c-msg err' }, friendly(err))); paint(); }
        };
        const openAuth = async tab => {
          const s = await UI.auth(tab);
          if (s) { scr.remove(); const switched = await Account.adopt(s); if (switched) return; res('guest'); return; }
          guest.focus();
        };
        email.onclick = () => openAuth('login');
        links.querySelector('#c2c-entry-login').onclick = () => openAuth('login');
        links.querySelector('#c2c-entry-signup').onclick = () => openAuth('signup');
        links.querySelector('#c2c-entry-forgot').onclick = () => openAuth('forgot');
      });
    },

    // The "Continue with Google" button, for the account window
    googleButton(onError) {
      const b = h('button', { type: 'button', class: 'btn ghost full c2c-google-btn', id: 'c2c-google-2' }, h('i', { class: 'c2c-gbadge', 'aria-hidden': 'true' }, 'G'), 'Continue with Google');
      const paint = () => { const why = Account.googleProblem(); b.disabled = !!why; b.title = why || ''; b.dataset.why = why || ''; };
      paint();
      Server.load().then(paint);
      b.onclick = async () => {
        UI.busy('Opening Google…');
        try { await Account.googleLogin(); } catch (err) { UI.busy(null); onError && onError(err); paint(); }
      };
      return b;
    },

    // Log in / create account / forgot password. Resolves with a session (or null when closed).
    auth(mode) {
      this.css();
      return new Promise(res => {
        let tab = mode || 'login', finished = false;
        const close = v => { if (finished) return; finished = true; ov.remove(); res(v || null); };
        const msgBox = h('div', { 'aria-live': 'polite' });
        const say = (kind, text, extra) => { msgBox.innerHTML = ''; if (text) msgBox.append(h('div', { class: 'c2c-msg ' + kind }, text, extra || null)); };
        const tabs = h('div', { class: 'c2c-tabs', role: 'tablist' },
          h('button', { type: 'button', id: 'c2c-tab-login', onclick: () => show('login') }, 'Log in'),
          h('button', { type: 'button', id: 'c2c-tab-signup', onclick: () => show('signup') }, 'Create account'));
        const body = h('div', {});
        const gbox = h('div', { class: 'c2c-form' }, this.googleButton(err => say('err', friendly(err))), h('div', { class: 'c2c-or' }, h('span', {}, 'or with your email')));
        const card = h('div', { class: 'c2c-card', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Your account' },
          h('button', { type: 'button', class: 'c2c-x', 'aria-label': 'Close', onclick: () => close(null) }, '×'),
          h('div', { class: 'eyebrow' }, 'Your account'), gbox, tabs, body, msgBox);
        const ov = h('div', { class: 'c2c-ov', id: 'c2c-auth' }, card);
        document.body.append(ov);
        const field = (label, attrs, hint) => h('label', { class: 'c2c-field' }, h('span', {}, label), h('input', attrs), hint ? h('small', {}, hint) : null);
        const busyBtn = (b, on, text) => { b.disabled = on; if (text) b.textContent = text; };
        const val = f => f.querySelector('input').value;
        const emailOk = em => /^\S+@\S+\.\S+$/.test(em) && em.length <= 254;
        // the security check (CAPTCHA) when it is switched on
        const guard = () => {
          if (!Captcha.needed()) return { el: null, ok: () => true };
          const el = h('div', { class: 'c2c-captcha', id: 'c2c-captcha' });
          Captcha.mount(el);
          return { el, ok: () => { if (Captcha.token()) return true; say('err', 'Complete the security check first.'); return false; } };
        };
        const codeBox = (em, type, onDone) => {
          if (!CFG.emailCodes) return null;
          const code = h('input', { type: 'text', inputmode: 'numeric', autocomplete: 'one-time-code', maxlength: '8', id: 'c2c-code', placeholder: '123456', 'aria-label': 'Code from the email' });
          const go = h('button', { type: 'button', class: 'btn ghost', id: 'c2c-code-go' }, 'Use this code');
          go.onclick = async () => {
            say('', '');
            busyBtn(go, true, 'Checking…');
            try { const s = await Account.verifyCode(typeof em === 'function' ? em() : em, code.value, type); onDone(s); }
            catch (err) { busyBtn(go, false, 'Use this code'); say('err', friendly(err)); }
          };
          return h('div', { class: 'c2c-codebox' }, h('p', {}, 'Opened the email on another device? Type the 6-digit code from the email here instead of using the link.'), h('div', { class: 'c2c-row' }, code, go));
        };
        function show(t) {
          tab = t; say('', ''); body.innerHTML = '';
          tabs.hidden = t === 'forgot' || t === 'sent' || t === 'reset';
          gbox.hidden = t === 'forgot' || t === 'sent' || t === 'reset';
          for (const b of tabs.children) b.classList.toggle('on', b.id === 'c2c-tab-' + t);
          if (t === 'login') {
            const email = field('Email', { type: 'email', id: 'c2c-email', autocomplete: 'email', required: true, value: meta.lastEmail || '' });
            const pw = field('Password', { type: 'password', id: 'c2c-password', autocomplete: 'current-password', required: true });
            const g = guard();
            const go = h('button', { type: 'submit', class: 'btn go full', id: 'c2c-do-login' }, 'Log in');
            const form = h('form', { class: 'c2c-form', novalidate: true }, email, pw, g.el, go,
              h('div', { class: 'c2c-row' }, h('button', { type: 'button', class: 'c2c-link', id: 'c2c-forgot', onclick: () => show('forgot') }, 'Forgot your password?')));
            form.onsubmit = async e => {
              e.preventDefault(); say('', '');
              const em = val(email).trim(), p = val(pw);
              if (!emailOk(em)) return say('err', 'Enter a valid email address.');
              if (!p) return say('err', 'Enter your password.');
              if (!g.ok()) return;
              busyBtn(go, true, 'Logging in…');
              try { const s = await Account.logIn(em, p); meta.lastEmail = em; saveMeta(); close(s); }
              catch (err) {
                busyBtn(go, false, 'Log in');
                const unconfirmed = (err && (err.code === 'email_not_confirmed' || /not confirmed/i.test(err.message || '')));
                say('err', friendly(err) + ' ', unconfirmed ? h('button', { type: 'button', class: 'c2c-link', onclick: async () => { try { await Account.resend(em); say('ok', 'We sent it again to ' + em + '.'); sentTo(em); } catch (x) { say('err', friendly(x)); } } }, 'Send it again') : null);
              }
            };
            body.append(form);
            focusSoon(ov, (meta.lastEmail ? pw : email).querySelector('input'));
          } else if (t === 'signup') {
            const block = Account.signupBlock();
            const email = field('Email', { type: 'email', id: 'c2c-su-email', autocomplete: 'email', required: true });
            const pw = field('Password', { type: 'password', id: 'c2c-su-password', autocomplete: 'new-password', required: true, minlength: '10' }, 'At least 10 characters. Three or four words in a row make a strong password.');
            const pw2 = field('Repeat the password', { type: 'password', id: 'c2c-su-password2', autocomplete: 'new-password', required: true });
            const g = guard();
            const go = h('button', { type: 'submit', class: 'btn go full', id: 'c2c-do-signup', disabled: !!block }, 'Create account');
            const form = h('form', { class: 'c2c-form', novalidate: true }, block ? h('div', { class: 'c2c-msg err' }, block) : null, email, pw, pw2,
              h('div', { class: 'c2c-note', html: ICON_INFO + '<span>We email you a link and a code to verify the address. Your guest progress on this device is kept, and you can move it into the account when you log in.</span>' }), g.el, go);
            form.onsubmit = async e => {
              e.preventDefault(); say('', '');
              const em = val(email).trim(), p = val(pw), p2 = val(pw2);
              if (!emailOk(em)) return say('err', 'Enter a valid email address.');
              if (p !== p2) return say('err', 'The two passwords are not the same.');
              if (!g.ok()) return;
              busyBtn(go, true, 'Checking the password…');
              const bad = await Account.checkNewPassword(p, em);
              if (bad) { busyBtn(go, false, 'Create account'); return say('err', bad); }
              busyBtn(go, true, 'Creating your account…');
              try {
                const r = await Account.signUp(em, p);
                meta.lastEmail = em; saveMeta();
                if (r.signedIn) { close(session); return; }
                show('sent'); sentTo(em);
              } catch (err) { busyBtn(go, false, 'Create account'); say('err', friendly(err)); }
            };
            body.append(form);
            focusSoon(ov, email.querySelector('input'));
          } else if (t === 'forgot') {
            const email = field('Email', { type: 'email', id: 'c2c-fg-email', autocomplete: 'email', required: true, value: meta.lastEmail || '' });
            const g = guard();
            const go = h('button', { type: 'submit', class: 'btn go full', id: 'c2c-do-forgot' }, 'Send me a reset link');
            const form = h('form', { class: 'c2c-form', novalidate: true }, h('p', {}, 'Enter the email of your account. We send you a link and a code to choose a new password.'), email, g.el, go,
              h('div', { class: 'c2c-row' }, h('button', { type: 'button', class: 'c2c-link', onclick: () => show('login') }, 'Back to log in')));
            const code = codeBox(() => val(email).trim(), 'recovery', s => { show('reset'); body.dataset.session = '1'; });
            form.onsubmit = async e => {
              e.preventDefault(); say('', '');
              const em = val(email).trim();
              if (!emailOk(em)) return say('err', 'Enter a valid email address.');
              if (!g.ok()) return;
              busyBtn(go, true, 'Sending…');
              try { await Account.forgot(em); busyBtn(go, false, 'Send it again'); meta.lastEmail = em; saveMeta(); say('ok', 'If there is an account for ' + em + ', a link and a code to reset the password are on their way. It can take a minute, so check the spam folder too.'); }
              catch (err) { busyBtn(go, false, 'Send me a reset link'); say('err', friendly(err)); }
            };
            body.append(form);
            if (code) body.append(code);
          } else if (t === 'reset') {
            // a valid code was typed: choose the new password right here
            const em = (session && session.user && session.user.email) || '';
            const pw = field('New password', { type: 'password', id: 'c2c-rs-password', autocomplete: 'new-password', required: true, minlength: '10' }, 'At least 10 characters.');
            const pw2 = field('Repeat it', { type: 'password', id: 'c2c-rs-password2', autocomplete: 'new-password', required: true });
            const go = h('button', { type: 'submit', class: 'btn go full', id: 'c2c-do-reset' }, 'Save the new password');
            const form = h('form', { class: 'c2c-form', novalidate: true }, h('h2', {}, 'Choose a new password'), pw, pw2, go);
            form.onsubmit = async e => {
              e.preventDefault(); say('', '');
              const p = val(pw);
              if (p !== val(pw2)) return say('err', 'The two passwords are not the same.');
              busyBtn(go, true, 'Checking the password…');
              const bad = await Account.checkNewPassword(p, em);
              if (bad) { busyBtn(go, false, 'Save the new password'); return say('err', bad); }
              busyBtn(go, true, 'Saving…');
              try { await Account.setPassword(p); Account.recovery = false; UI.toast('Your new password is saved.', 4); close(session); }
              catch (err) { busyBtn(go, false, 'Save the new password'); say('err', friendly(err)); }
            };
            body.append(form);
            focusSoon(ov, pw.querySelector('input'));
          }
        }
        function sentTo(em) {
          body.innerHTML = ''; tabs.hidden = true; gbox.hidden = true;
          const code = codeBox(em, 'signup', s => close(s));
          body.append(h('div', { class: 'c2c-form' },
            h('h2', {}, 'Check your email'),
            h('p', {}, 'We sent a link to ', h('b', {}, em), '. Open it to verify your address, then log in here. It can take a minute to arrive, so check the spam folder too.'),
            code,
            h('div', { class: 'c2c-row' },
              h('button', { type: 'button', class: 'btn go', id: 'c2c-sent-login', onclick: () => show('login') }, 'I verified it: log in'),
              h('button', { type: 'button', class: 'btn ghost', onclick: async () => { try { await Account.resend(em); say('ok', 'Sent again.'); } catch (x) { say('err', friendly(x)); } } }, 'Send it again'))));
        }
        show(tab);
      });
    },

    // Opened from an email link: choose the new password
    newPassword() {
      return new Promise(res => {
        const pw = h('input', { type: 'password', id: 'c2c-new-pw', autocomplete: 'new-password', minlength: '10' }), pw2 = h('input', { type: 'password', id: 'c2c-new-pw2', autocomplete: 'new-password' });
        const msg = h('div', { 'aria-live': 'polite' });
        const go = h('button', { type: 'submit', class: 'btn go full', id: 'c2c-do-newpw' }, 'Save the new password');
        const form = h('form', { class: 'c2c-form', novalidate: true },
          h('label', { class: 'c2c-field' }, h('span', {}, 'New password'), pw, h('small', {}, 'At least 10 characters.')),
          h('label', { class: 'c2c-field' }, h('span', {}, 'Repeat it'), pw2), go, msg);
        this.modal({ eyebrow: 'Your account', title: 'Choose a new password', body: form, onOpen: ({ finish }) => {
          form.onsubmit = async e => {
            e.preventDefault(); msg.innerHTML = '';
            if (pw.value !== pw2.value) return msg.append(h('div', { class: 'c2c-msg err' }, 'The two passwords are not the same.'));
            go.disabled = true; go.textContent = 'Checking the password…';
            const bad = await Account.checkNewPassword(pw.value, meta.email || (session && session.user && session.user.email));
            if (bad) { go.disabled = false; go.textContent = 'Save the new password'; return msg.append(h('div', { class: 'c2c-msg err' }, bad)); }
            go.textContent = 'Saving…';
            try { await Account.setPassword(pw.value); Account.recovery = false; finish(true); UI.toast('Your new password is saved.', 4); }
            catch (err) { go.disabled = false; go.textContent = 'Save the new password'; msg.append(h('div', { class: 'c2c-msg err' }, friendly(err))); }
          };
        } }).then(res);
      });
    },

    sumLine(slot, s, at) {
      if (!s || !Object.keys(s).length) return slot === 'settings' ? 'Game settings' : slot === 'extras' ? 'Small preferences' : 'Saved data';
      if (slot === 'profile') return `${s.team || 'Your club'} · ${fmtNum(s.coins)} coins · ${fmtNum(s.gp)} games · ${fmtNum(s.players)} players`;
      if (slot === 'career') return s.deleted ? 'No career (deleted)' : `${s.name || 'Your player'} · ${s.stage || ''} · ${fmtNum(s.gp)} games · $${fmtNum(s.money)}`;
      return 'Saved data';
    },

    askTransfer(here) {
      const p = summarize('profile', parse(here.slots.profile)), c = here.slots.career ? summarize('career', parse(here.slots.career)) : null;
      const list = h('div', { class: 'c2c-sum' },
        h('div', { class: 'c2c-slot' }, h('h4', {}, 'On this device (guest)'),
          h('div', {}, this.sumLine('profile', p)),
          c && !c.deleted ? h('div', {}, 'My Career: ' + this.sumLine('career', c)) : null));
      return this.modal({
        wide: true, eyebrow: 'Welcome to your account', title: 'Bring your guest progress with you?',
        body: h('div', { class: 'c2c-form' }, h('p', {}, 'Your account is empty. Move the progress you played as a guest into it, so it is saved in the cloud and you can play it on any device.'), list,
          h('div', { class: 'c2c-note', html: ICON_INFO + '<span>A copy of the guest progress also stays in this browser until the move is confirmed by the server.</span>' })),
        buttons: [{ label: 'Cancel', value: 'cancel' }, { label: 'Start fresh', value: 'fresh', id: 'c2c-fresh' }, { label: 'Move it to my account', kind: 'go', value: 'move', id: 'c2c-move' }]
      }).then(v => v || 'cancel');
    },

    // Guest progress here and progress in the account: pick per save what to keep. Nothing is deleted:
    // the version not picked stays in the account's history (cloud) or in this browser's recovery copies.
    askMerge(here, remote) {
      const choices = {};
      const rows = [];
      for (const s of SLOTS) {
        const loc = here.slots[s], rem = remote[s];
        if (loc == null && !rem) continue;
        if (s === 'extras' || s === 'settings') { choices[s] = rem ? 'cloud' : 'local'; continue; }
        if (loc == null) { choices[s] = 'cloud'; continue; }
        if (!rem) { choices[s] = 'local'; continue; }
        const ls = summarize(s, parse(loc)), rs = rem.summary || {};
        const pickDefault = s === 'profile' ? ((ls.gp | 0) + (ls.packs | 0) > (rs.gp | 0) + (rs.packs | 0) ? 'local' : 'cloud') : ((ls.gp | 0) > (rs.gp | 0) ? 'local' : 'cloud');
        choices[s] = pickDefault;
        const opt = (val, title, line) => {
          const inp = h('input', { type: 'radio', name: 'c2c-m-' + s, value: val, checked: choices[s] === val });
          const lab = h('label', { class: 'c2c-opt' + (choices[s] === val ? ' on' : ''), id: `c2c-m-${s}-${val}` }, inp, h('b', {}, title), h('small', {}, line));
          inp.onchange = () => { choices[s] = val; for (const x of lab.parentNode.children) x.classList.toggle('on', x === lab); };
          return lab;
        };
        rows.push(h('div', { class: 'c2c-slot' }, h('h4', {}, SLOT_LABEL[s]),
          h('div', { class: 'c2c-pair' },
            opt('local', 'This device (guest)', this.sumLine(s, ls)),
            opt('cloud', 'Your account', this.sumLine(s, rs) + ' · saved ' + fmtWhen(rem.updated_at)))));
      }
      return this.modal({
        wide: true, eyebrow: 'Your account already has progress', title: 'Choose what to keep',
        body: h('div', { class: 'c2c-form' }, h('p', {}, 'Both this device and your account have progress. Pick which one to play for each part. The other one is not deleted: it is kept in your account\'s history or in this browser\'s recovery copies.'), ...rows),
        buttons: [{ label: 'Cancel', value: null }, { label: 'Continue', kind: 'go', id: 'c2c-merge-go', value: () => Object.assign({}, choices) }]
      });
    },

    askConflicts(list, ownCopy) {
      const choices = {};
      const rows = list.map(c => {
        const s = c.slot, rs = (c.remote && c.remote.summary) || {};
        choices[s] = 'local';
        const opt = (val, title, line) => {
          const inp = h('input', { type: 'radio', name: 'c2c-c-' + s, value: val, checked: choices[s] === val });
          const lab = h('label', { class: 'c2c-opt' + (choices[s] === val ? ' on' : ''), id: `c2c-c-${s}-${val}` }, inp, h('b', {}, title), h('small', {}, line));
          inp.onchange = () => { choices[s] = val; for (const x of lab.parentNode.children) x.classList.toggle('on', x === lab); };
          return lab;
        };
        return h('div', { class: 'c2c-slot' }, h('h4', {}, SLOT_LABEL[s]),
          h('div', { class: 'c2c-pair' },
            opt('local', ownCopy ? 'This device (not uploaded yet)' : 'This device', this.sumLine(s, c.local) + (c.localAt ? ' · played ' + fmtWhen(c.localAt) : '')),
            opt('cloud', 'Other device (cloud)', c.remote ? this.sumLine(s, rs) + ' · saved ' + fmtWhen(c.remote.updated_at) : 'Removed from the cloud')));
      });
      return this.modal({
        wide: true, eyebrow: 'Two versions of your progress', title: 'Which progress do you want to keep?',
        body: h('div', { class: 'c2c-form' }, h('p', {}, 'Your account was played on another device since this device last saved to the cloud. Pick the version to continue with. The other one is kept: in your account\'s history if you keep this device, or in this browser\'s recovery copies if you take the cloud version.'), ...rows),
        buttons: [{ label: 'Keep the choices', kind: 'go', id: 'c2c-conflict-go', value: () => Object.assign({}, choices) }]
      }).then(v => v || choices);
    },

    updateNeeded() {
      return this.modal({
        eyebrow: 'Update needed', title: 'Reload to update the game',
        body: h('p', {}, 'Your account was saved by a newer version of the game than the one open in this tab. Reload the page to get the update, then log in again. Nothing was changed.'),
        buttons: [{ label: 'Later', value: false }, { label: 'Reload now', kind: 'go', value: true, id: 'c2c-update-needed' }]
      }).then(v => { if (v) location.reload(); });
    },
    newerAvailable(slots) {
      this.showBanner('Newer progress from another device is in your account.', 'Load it', () => Account.loadNewer(slots));
    },
    conflictBanner() {
      this.showBanner('Your account was also played on another device. Choose which progress to keep.', 'Choose', () => Account.resolveConflicts());
      this.refresh();
    },
    showBanner(text, label, act) {
      this.css();
      if (this.banner) this.banner.remove();
      const b = h('div', { class: 'c2c-banner', role: 'alert', id: 'c2c-banner' }, h('span', {}, text),
        h('button', { type: 'button', class: 'btn go', onclick: () => { b.remove(); this.banner = null; act(); } }, label),
        h('button', { type: 'button', class: 'c2c-x', style: 'position:static', 'aria-label': 'Later', onclick: () => { b.remove(); this.banner = null; } }, '×'));
      this.banner = b;
      document.body.append(b);
    },

    statusText() {
      const st = Sync.status;
      if (!signedInId()) return meta.pendingAdopt ? ['waiting', 'Linking…'] : ['guest', 'Guest'];
      return ({
        saved: ['saved', 'Saved to cloud'], pending: ['pending', 'Saving soon'], saving: ['saving', 'Saving…'],
        offline: ['offline', 'Offline · saved here'], retrying: ['retrying', 'Cloud busy · retrying'], error: ['error', 'Cloud save problem'],
        conflict: ['conflict', 'Choose a version'], signin: ['signin', 'Log in again'], update: ['update', 'Update needed'],
        waiting: ['waiting', 'Waiting for connection'], idle: ['saved', 'Cloud save on']
      })[st] || ['saved', 'Cloud save on'];
    },
    mount() {
      this.css();
      const place = () => {
        const right = document.querySelector('#menu .topbar .tb-right');
        if (!right) return;
        if (!this.chip) this.chip = h('button', { type: 'button', class: 'c2c-chip', id: 'c2c-chip', title: 'Account and cloud save', onclick: () => this.panel() }, h('i', {}), h('span', {}, ''));
        if (this.chip.parentNode !== right) right.insertBefore(this.chip, right.firstChild);
        this.refresh();
      };
      // the game builds (and rebuilds) its menu after start-up: put the chip back whenever it is missing
      place();
      setInterval(() => { if (!this.chip || !this.chip.isConnected) place(); }, 1000);
      Sync.listeners.add(() => this.refresh());
    },
    refresh() {
      if (!this.chip) return;
      const [s, label] = this.statusText();
      this.chip.dataset.s = s;
      this.chip.querySelector('span').textContent = label;
      this.chip.title = signedInId() ? 'Account: ' + (meta.email || '') + ' · ' + label : 'Playing as a guest: progress is saved in this browser';
      if (this.panelOpen && this.panelRefresh) this.panelRefresh();
    },
    queueNotice(extra) {
      if (extra) { meta.notices.push(Object.assign({ at: now() }, extra)); saveMeta(); }
      if (!UI.booted) return;
      const list = meta.notices.splice(0); saveMeta();
      for (const n of list) {
        const where = SLOT_LABEL[n.slot] || 'A save';
        if (n.type === 'damaged') this.toast(`${where} in this browser was damaged, so your latest good copy was loaded instead. The damaged data was kept aside.`, 9);
        else if (n.type === 'damaged-lost') this.toast(`${where} in this browser was damaged and there was no good copy on this device. The damaged data was kept aside.` + (signedInId() ? ' Your cloud copy is used if there is one.' : ''), 10);
        else if (n.type === 'newer') this.showBanner(`${where} was saved by a newer version of the game. It is protected until you reload the page to update.`, 'Reload', () => location.reload());
        else if (n.type === 'refused') this.toast(`A damaged save was refused, so your good save was kept. (${where})`, 6);
        else if (n.type === 'link-error') this.toast(n.text, 9);
      }
    },

    // The account panel: status, actions, cloud history, recovery copies, purchases.
    async panel() {
      this.css();
      if (this.panelOpen) return;
      this.panelOpen = true;
      const body = h('div', { class: 'c2c-form', id: 'c2c-panel-body' });
      const render = async () => {
        body.innerHTML = '';
        const uid = signedInId();
        if (!uid) {
          body.append(h('p', {}, meta.pendingAdopt ? 'You are logged in. As soon as the cloud can be reached, your progress is moved into your account.' : 'You are playing as a guest. Your progress is saved in this browser on this device. Create an account to keep it safe in the cloud and play it on any device: your progress comes with you.'));
          if (Account.available()) body.append(h('div', { class: 'c2c-row' },
            h('button', { type: 'button', class: 'btn go', id: 'c2c-panel-login', onclick: async () => { const s = await UI.auth('login'); if (s) { close(); await Account.adopt(s); } } }, 'Log in'),
            h('button', { type: 'button', class: 'btn ghost', id: 'c2c-panel-signup', onclick: async () => { const s = await UI.auth('signup'); if (s) { close(); await Account.adopt(s); } } }, 'Create account')));
          else body.append(h('div', { class: 'c2c-warnbox', id: 'c2c-unavailable' }, h('b', {}, 'Online accounts are not available'), h('span', {}, Account.unavailableReason()), h('span', {}, 'You can keep playing as a guest. Your progress is saved in this browser.')));
        } else {
          const [, label] = this.statusText();
          const kv = h('div', { class: 'c2c-kv' },
            h('span', {}, 'Account'), h('b', { id: 'c2c-panel-email' }, meta.email || ''),
            h('span', {}, 'Signs in with'), h('b', { id: 'c2c-panel-method' }, Account.method() || '—'),
            h('span', {}, 'Cloud save'), h('b', { id: 'c2c-panel-status' }, label + (Sync.detail ? ' · ' + Sync.detail : '')),
            h('span', {}, 'Last upload'), h('b', {}, fmtWhen(meta.lastSync)));
          body.append(kv);
          if (Account.policyBlock) body.append(h('div', { class: 'c2c-msg err' }, Account.policyBlock));
          if (Object.keys(meta.conflict).length) body.append(h('div', { class: 'c2c-row' }, h('button', { type: 'button', class: 'btn go', onclick: () => { close(); Account.resolveConflicts(); } }, 'Choose which progress to keep')));
          body.append(h('div', { class: 'c2c-row' },
            h('button', { type: 'button', class: 'btn go', id: 'c2c-sync-now', onclick: async e => { e.currentTarget.disabled = true; await Sync.run(); render(); } }, 'Save to cloud now'),
            h('button', { type: 'button', class: 'btn ghost', id: 'c2c-signout', onclick: async () => { close(); await Account.signOut(); } }, 'Sign out'),
            h('button', { type: 'button', class: 'btn ghost small', id: 'c2c-signout-all', title: 'Log this account out on every device', onclick: async () => { close(); await Account.signOut('global'); } }, 'Sign out on all devices')));
          const slotList = h('div', { class: 'c2c-list' });
          for (const s of ['profile', 'career', 'settings']) {
            const m = meta.slots[s];
            slotList.append(h('div', { class: 'c2c-item' }, h('div', {}, SLOT_LABEL[s], h('small', {}, m && m.rev ? `Version ${m.rev} · ${fmtWhen(m.at)}` : meta.dirty[s] ? 'Waiting to upload' : 'Nothing saved yet')),
              m && m.rev ? h('button', { type: 'button', class: 'btn ghost small', onclick: () => this.historyView(s) }, 'History') : null));
          }
          body.append(h('div', { class: 'c2c-acct-sec' }, h('h3', {}, 'In the cloud'), slotList));
          body.append(h('div', { class: 'c2c-acct-sec' }, h('h3', {}, 'Purchases'),
            h('p', {}, 'No real-money purchases are available yet. When they are, every purchase is tied to this account and restored on any device.'),
            h('div', { class: 'c2c-row' }, h('button', { type: 'button', class: 'btn ghost small', id: 'c2c-purchases', onclick: () => this.purchasesView() }, 'Purchase history'))));
        }
        const rec = (await Vault.all('snapshots') || []).filter(s => s.owner === meta.identity).sort((a, b) => b.at - a.at);
        const rl = h('div', { class: 'c2c-list', id: 'c2c-recovery' });
        if (!rec.length) rl.append(h('div', { class: 'c2c-item' }, h('div', {}, 'No recovery copies yet', h('small', {}, 'They are made automatically while you play.'))));
        for (const r of rec.slice(0, 12)) {
          rl.append(h('div', { class: 'c2c-item' }, h('div', {}, (SLOT_LABEL[r.slot] || r.key) + ' · ' + fmtWhen(r.at), h('small', {}, this.sumLine(r.slot, r.summary) + ' · ' + ({ rolling: 'regular copy', replaced: 'before it was replaced', deleted: 'before it was deleted', 'before-cloud-download': 'before a cloud download' }[r.kind] || r.kind))),
            h('button', { type: 'button', class: 'btn ghost small', onclick: () => this.restoreLocal(r) }, 'Restore')));
        }
        body.append(h('div', { class: 'c2c-acct-sec' }, h('h3', {}, 'Recovery copies on this device'), rl));
      };
      let closeFn = null;
      const close = () => { closeFn && closeFn(null); };
      this.panelRefresh = () => { const st = document.getElementById('c2c-panel-status'); if (st) st.textContent = this.statusText()[1] + (Sync.detail ? ' · ' + Sync.detail : ''); };
      await render();
      await this.modal({ eyebrow: signedInId() ? 'Account and cloud save' : 'Account', title: signedInId() ? 'Your account' : 'Playing as a guest', body, closable: true, wide: true, onOpen: ({ finish }) => { closeFn = finish; } });
      this.panelOpen = false;
    },
    async historyView(slot) {
      let list = [];
      try { list = await Account.history(slot); } catch (e) { return this.toast('Could not load the history: ' + friendly(e), 5); }
      const box = h('div', { class: 'c2c-list' });
      if (!list.length) box.append(h('div', { class: 'c2c-item' }, 'No earlier versions yet.'));
      for (const it of list) box.append(h('div', { class: 'c2c-item' }, h('div', {}, `Version ${it.revision} · ${fmtWhen(it.saved_at)}`, h('small', {}, this.sumLine(slot, it.summary) + (it.reason !== 'replaced' ? ' · ' + it.reason.replace('-', ' ') : ''))),
        h('button', { type: 'button', class: 'btn ghost small', onclick: async () => {
          if (!await this.confirm('Go back to this version?', 'Your current progress becomes an earlier version in the history, so you can come back to it.', 'Restore', 'Cancel')) return;
          this.busy('Restoring…');
          try { await Account.restoreCloudVersion(it.id, slot); } catch (e) { this.busy(null); this.toast('Could not restore: ' + friendly(e), 6); }
        } }, 'Restore')));
      return this.modal({ eyebrow: 'Cloud history', title: SLOT_LABEL[slot], body: box, closable: true, wide: true });
    },
    async restoreLocal(snap) {
      if (!await this.confirm('Restore this copy?', 'It replaces the current ' + (SLOT_LABEL[snap.slot] || 'save').toLowerCase() + ' in this browser. The current one is kept as a recovery copy first. The game reloads.', 'Restore', 'Cancel')) return;
      const key = snap.key, old = rawGet(key);
      if (old) await snapshot(key, old, 'replaced');
      switching = true;
      if (snap.slot === 'profile') { rawSet(KEYS.profile, snap.value); await GameIdb.write({ [KEYS.profile]: snap.value }); }
      else rawSet(key, snap.value);
      if (signedInId() && SYNCED[key]) { meta.dirty[SYNCED[key]] = true; saveMeta(); }
      reloadSoon();
    },
    async purchasesView() {
      let data = null;
      try { data = await Account.purchases(); } catch (e) { return this.toast('Could not load the purchase history: ' + friendly(e), 5); }
      const box = h('div', { class: 'c2c-list' });
      const ps = (data && data.purchases) || [];
      if (!ps.length) box.append(h('div', { class: 'c2c-item' }, h('div', {}, 'No purchases', h('small', {}, 'Purchases made with this account will be listed here.'))));
      for (const p of ps) box.append(h('div', { class: 'c2c-item' }, h('div', {}, p.product_id, h('small', {}, `${p.status} · ${fmtWhen(p.created_at)}`))));
      return this.modal({ eyebrow: 'Your account', title: 'Purchase history', body: box, closable: true });
    }
  };

  // ------------------------------------------------------------------ start-up
  let booted = false, gameInfo = {};
  async function boot(start, fmt, info) {
    gameInfo = info || {};
    if (fmt) for (const k of Object.keys(fmt)) if (Number.isFinite(+fmt[k]) && +fmt[k] > 0) FMT[k] = +fmt[k];
    let started = false;
    const go = () => { if (started) return; started = true; try { start(); } finally { setTimeout(afterBoot, 0); } };
    let damaged = [];
    try { damaged = checkLocal(); } catch (e) { console.warn('[C2C] check', e); }
    try {
      await withTimeout(Vault.open(), 3000).catch(() => null);
      if (damaged.length) await withTimeout(repairLocal(damaged), 5000).catch(e => console.warn('[C2C] repair', e));
      if (!Account.available()) return go();
      client();
      Server.load();   // in the background: tells the login screen whether Google is switched on
      let s = null, sessErr = null;
      try { const r = await withTimeout(sb.auth.getSession(), 7000, 'session'); s = r.data.session; sessErr = r.error || null; } catch (e) { sessErr = e; /* offline: keep going */ }
      session = s;
      // a stored login that could not be renewed only because the server was not reachable is NOT a logged-out player
      Account.sessionUnknown = !s && !!sessErr && isNetErr(sessErr) && storedLogin();
      // a link or Google sign-in just brought the player back: let the sign-in library finish and report which kind it was
      if (s && urlArrival && urlArrival.hasCode) for (let i = 0; i < 12 && authEvent !== 'SIGNED_IN' && authEvent !== 'PASSWORD_RECOVERY'; i++) await sleep(50);
      if (urlArrival && urlArrival.hasCode && !s) meta.notices.push({ type: 'link-error', text: friendly({ code: 'flow_state_not_found' }), at: now() });
      if (urlArrival && urlArrival.error) meta.notices.push({ type: 'link-error', text: arrivalText(urlArrival), at: now() });
      if (urlArrival && urlArrival.legacyToken) meta.notices.push({ type: 'link-error', text: 'That link is from an older version of the game and cannot be used. Ask for a new one from the login screen.', at: now() });
      cleanUrl(true);
      if (meta.oauth) {
        if (s && meta.oauth.at && now() - meta.oauth.at < 15 * 60 * 1000 && !signedInId()) UI.toast('Signed in with Google.', 3);
        meta.oauth = null; saveMeta();
      }
      if (s && (Account.recovery || (urlArrival && urlArrival.type === 'recovery'))) await UI.newPassword();
      if (s) {
        const uid = s.user.id;
        if (meta.identity !== 'user:' + uid) {
          if (await Account.adopt(s)) return;   // reloads
        } else {
          meta.email = s.user.email; meta.entry = 'account'; saveMeta();
          try { await Account.policyCheck(); } catch (e) { /* offline */ }
          await Account.preBoot();
          try { await applyGrants(); } catch (e) { /* offline */ }
          if (Sync.status === 'guest') Sync.setStatus(Account.policyBlock ? 'update' : Object.keys(meta.conflict).length ? 'conflict' : SLOTS.some(x => meta.dirty[x]) ? 'pending' : 'saved', Account.policyBlock || '');
        }
      } else if (signedInId()) {
        Sync.setStatus(Account.sessionUnknown ? 'offline' : 'signin');
      } else if (!meta.entry) {
        await UI.entry();
        if (Account.adopting) return;
      }
    } catch (e) { console.warn('[C2C] boot', e); }
    go();
  }
  function afterBoot() {
    booted = true; UI.booted = true;
    try { UI.mount(); } catch (e) { console.warn('[C2C] ui', e); }
    UI.queueNotice();
    if (!Account.available()) return;
    window.addEventListener('online', () => { if (meta.pendingAdopt && session) Account.adopt(session); else Sync.schedule(300); });
    window.addEventListener('offline', () => { if (signedInId()) Sync.setStatus('offline'); });
    document.addEventListener('visibilitychange', () => {
      if (!signedInId()) return;
      if (document.hidden) Sync.run();
      else { Sync.schedule(500); Account.checkForNewer(); }
    });
    setInterval(() => { if (signedInId() && SLOTS.some(s => meta.dirty[s])) Sync.run(); }, 60000);
    setInterval(() => Account.checkForNewer(), 180000);
    if (signedInId()) {
      if (Object.keys(meta.conflict).length) UI.conflictBanner();
      if (!session) { if (Account.sessionUnknown) setTimeout(() => Account.recheckLogin(), 2500); else Account.needLogin(); }
      else Sync.schedule(1500);
    } else if (meta.pendingAdopt && session && navigator.onLine !== false) setTimeout(() => Account.adopt(session), 1500);
  }

  // ------------------------------------------------------------------ security self-check (for the owner)
  // Open the game, open the browser console and run:  C2C.securityCheck()
  // It only READS (what any visitor with the public key could read anyway) and never writes anything.
  async function securityCheck() {
    const rows = [], PASS = 'PASS', FAIL = 'FAIL', WARN = 'WARN', INFO = 'INFO';
    const add = (area, check, status, detail, fix) => rows.push({ area, check, status, detail: detail || '', fix: fix || '' });
    const get = async (path, opt) => {
      const ctl = new AbortController(), t = setTimeout(() => ctl.abort(), 8000);
      try { return await fetch(CFG.supabaseUrl.replace(/\/+$/, '') + path, Object.assign({ headers: { apikey: CFG.supabaseKey }, signal: ctl.signal, credentials: 'omit', cache: 'no-store' }, opt || {})); }
      catch (e) { return null; } finally { clearTimeout(t); }
    };
    add('Page', 'Served over HTTPS (or localhost)', location.protocol === 'https:' || LOCAL_HOST ? PASS : location.protocol === 'file:' ? WARN : FAIL, location.origin, 'Host the game on an https:// address.');
    add('Page', "Not shown inside another site's frame", !FRAMED ? PASS : frameAllowed() ? WARN : FAIL, FRAMED ? 'inside a frame' : 'top-level page', 'Open the game in its own tab. Set frame-ancestors in the host headers (see hosting/).');
    add('Page', 'Security headers come from the web host', INFO, 'A page cannot read its own response headers. In the browser network tab, check the response has Content-Security-Policy, X-Content-Type-Options, Referrer-Policy.', 'Use the files in hosting/.');
    add('Config', 'Supabase address and public key are set', CFG.supabaseUrl && CFG.supabaseKey ? PASS : FAIL, CFG.supabaseUrl || '(empty)', 'Fill in the c2c-config block at the top of the HTML file (public key only).');
    const kp = keyProblem(CFG.supabaseKey);
    add('Config', 'The key in the page is the PUBLIC key', kp ? FAIL : CFG.supabaseKey ? PASS : INFO, kp || (CFG.supabaseKey ? 'role: anon / publishable' : ''), 'Never put a private (service_role / secret) key in this file. If one was exposed, rotate it in Supabase now.');
    if (CFG.siteUrl) add('Config', 'siteUrl matches this page', originOk() ? PASS : FAIL, CFG.siteUrl + ' vs ' + location.origin, 'Set siteUrl to the exact address players use, and add it to Supabase > Authentication > URL Configuration.');
    else add('Config', 'siteUrl is set', WARN, 'not set: this page\'s own address is used for sign-in links', 'Set siteUrl in the c2c-config block to your official https:// address.');
    if (CLOUD_CONFIGURED) {
      await Server.load();
      const st = Server.settings;
      add('Supabase', 'The project answers (auth settings readable)', st ? PASS : WARN, st ? 'ok' : 'no answer: offline, or a wrong address', 'Check supabaseUrl and the internet connection.');
      if (st) {
        add('Supabase', 'Email verification is required for new accounts', st.mailer_autoconfirm ? FAIL : PASS, st.mailer_autoconfirm ? '"Confirm email" is OFF' : 'on', 'Supabase > Authentication > Providers > Email > turn ON "Confirm email".');
        const g = Server.googleOn();
        add('Supabase', 'Google sign-in', !CFG.googleLogin ? INFO : g ? PASS : WARN, g ? 'enabled in Supabase' : 'NOT enabled: the Google button stays disabled', 'Follow SETUP-GUIDE.md: Google Cloud Console + Supabase > Authentication > Providers > Google.');
        const other = Server.otherProviders();
        add('Supabase', 'No other login provider is switched on (no Apple, Facebook, Microsoft ...)', other.length ? FAIL : PASS, other.length ? 'ON: ' + other.join(', ') : 'only email and Google', 'Switch these providers OFF in Supabase > Authentication > Providers.');
        add('Supabase', 'Anonymous sign-ins are off (guests stay on the device)', st.external && st.external.anonymous_users ? FAIL : PASS, st.external && st.external.anonymous_users ? 'ON' : 'off', 'Supabase > Authentication > Sign In / Providers > turn OFF "Allow anonymous sign-ins".');
        if (st.external && st.external.phone) add('Supabase', 'Phone login is off', WARN, 'ON', 'The game does not use phone login: switch it off.');
        add('Supabase', 'New sign-ups', INFO, st.disable_signup ? 'closed' : 'open');
      }
      // what can a visitor with ONLY the public key do?
      const rpcAnon = await get('/rest/v1/rpc/load_slots', { method: 'POST', headers: { apikey: CFG.supabaseKey, 'Content-Type': 'application/json' }, body: '{}' });
      if (rpcAnon) add('Server', 'Not-signed-in visitors cannot call the save functions', rpcAnon.ok ? FAIL : PASS, 'HTTP ' + rpcAnon.status, 'Run supabase/01_install.sql (or 02_hardening.sql) so only signed-in players can call them.');
      const root = await get('/rest/v1/', { headers: { apikey: CFG.supabaseKey, Accept: 'application/openapi+json' } });
      let spec = null; try { spec = root && root.ok ? await root.json() : null; } catch (e) { spec = null; }
      if (spec && spec.paths) {
        const tables = Object.keys(spec.paths).filter(k => !k.startsWith('/rpc/') && k !== '/').map(k => k.slice(1)).slice(0, 40);
        const open = [];
        for (const t of tables) { const r = await get('/rest/v1/' + encodeURIComponent(t) + '?select=*&limit=1'); if (r && r.ok) { try { const rowsJson = await r.json(); if (Array.isArray(rowsJson) && rowsJson.length) open.push(t); } catch (e) { /* ignore */ } } }
        add('Server', 'No table can be READ by someone who only has the public key', open.length ? FAIL : PASS, open.length ? 'readable by anyone: ' + open.join(', ') : tables.length + ' exposed table(s) checked, none returned rows', 'Run supabase/00_audit_readonly.sql, then 02_hardening.sql: turn Row Level Security on for these tables.');
        add('Server', 'Tables visible to the public key', INFO, tables.length ? tables.join(', ') : 'none');
      } else add('Server', 'Table exposure scan', INFO, 'the project does not list its tables to the public key (good), or the check could not run', 'Run supabase/00_audit_readonly.sql in the SQL editor for the full picture.');
      if (session) {
        let ok = false, why = '';
        try { await rpc('get_client_policy', {}, 8000); ok = true; } catch (e) { why = String(e.message || e); }
        add('Session', 'Signed in: the save functions answer for this account', ok ? PASS : FAIL, ok ? Account.method() + ' · ' + (session.user.email || '') : why, 'Run supabase/01_install.sql, and check that the email is verified.');
        add('Session', 'Session lifetime', INFO, session.expires_at ? 'access token valid until ' + new Date(session.expires_at * 1000).toLocaleTimeString() + ' (refreshed automatically)' : 'unknown');
      } else add('Session', 'Signed-in checks', INFO, 'log in first, then run this again to test the save functions with your own account');
    }
    const pass = rows.filter(r => r.status === PASS).length, fail = rows.filter(r => r.status === FAIL).length, warn = rows.filter(r => r.status === WARN).length;
    try { console.table(rows.map(r => ({ area: r.area, check: r.check, status: r.status, detail: r.detail }))); console.log('[C2C] security check: ' + pass + ' pass, ' + warn + ' warn, ' + fail + ' FAIL. This check cannot prove the system is secure: it only looks at what a visitor can see.'); } catch (e) { /* ignore */ }
    return { summary: { pass, warn, fail }, rows, note: 'Not a guarantee of security. It checks what a visitor with the public key can see.' };
  }

  // ------------------------------------------------------------------ public interface
  window.C2C = {
    boot, config: CFG, version: 2,
    status: () => ({ identity: meta.identity, email: meta.email, status: Sync.status, dirty: Object.keys(meta.dirty), conflict: Object.keys(meta.conflict), slots: meta.slots, transfer: meta.transfer, method: Account.method(), accounts: Account.available(), problems: CONFIG_PROBLEMS.map(p => p.id) }),
    openAccount: () => UI.panel(),
    syncNow: () => Sync.run(),
    securityCheck,
    signOutEverywhere: () => Account.signOut('global'),
    _test: (CFG.env === 'test' && (LOCAL_HOST || location.protocol === 'file:')) ? { meta: () => meta, Vault, Sync, Account, Server, Captcha, Throttle, UI, sha256, readSlot, passwordProblem, keyProblem, cleanUrl, urlArrival, snapshots: () => Vault.all('snapshots'), quarantine: () => Vault.all('quarantine'), identities: () => Vault.all('identities'), session: () => session } : undefined
  };
})();

