# Coast to Coast Hockey v43: security report

Date of work: 6 December 2026. Covers: login, accounts, cloud saves, guest move, player-data protection and the groundwork for future purchases.

## 0. The short version

- **Built:** a login screen with exactly three ways in (Google, email and password, guest), a hardened save server for Supabase, a safe guest-to-account move, permanent cloud saves with history and recovery copies, and the files and checklists to switch it all on.
- **Tested:** 187 database checks on a real PostgreSQL 16 database, 15 checks on the erase tool, and 285 browser checks in a real Chrome (small test page plus the real 37 MB game file). Everything listed in section 5 passed. In the last full run of the browser tests one check failed: it expected the game file to carry no Supabase address or key, but the file is now connected to your project, so it carries the public address and the public key. The check was updated and run again on its own against the final file; that run passed (19 of 19). All other checks passed in the full run. The page title and search description (two lines in the head of the game file) were updated after that run. The 62 checks that load or read the real game file (R01 to R06 and X01) were run again on the final file: 62 of 62 passed (`tests/results/seo_rerun.json`). The checks on the small test page do not load the game file and are not affected by that edit.
- **Not tested, and it matters:** sign-up and login against the real Supabase login service, the real Google sign-in, real emails, the real CAPTCHA, and browsers other than Chrome. The browser tests ran against a stand-in for the Supabase login service that I wrote from Supabase's documentation. It is faithful on the points tested, but it is not Supabase. **Part 6 of the setup guide is the checklist that closes this gap. Please do it before real players arrive.**
- **Your live Supabase project:** a new, empty project (`fnywotjyvklkgvqggsgi`) was created for this work. The save server was installed on it and checked there (section 5.5): all 73 objects identical to the tested copy, and a rolled-back spot check of 30 things passed. The dashboard-only settings could not be read or changed from here; `docs/LIVE-PROJECT-STATUS.md` lists them with your exact values.
- **Nothing here is "completely secure" or "impossible to hack".** Section 6 lists what is still open.

---

## 1. What was implemented

### 1.1 In the game (`coast-to-coast-hockey_43.html`)

| Area | What it does |
| --- | --- |
| Entry screen | In the game's own style (same logo, panels, colours, works on phone and desktop). Buttons: **Continue with Google**, **Continue with Email** (opens Log In / Create Account / Forgot Password), **Continue as Guest**. Shown once, remembered afterwards. |
| Google | The real Supabase OAuth flow with PKCE. The browser goes to Google's own page and comes back through Supabase. The address it is sent to is checked before leaving (must be your project, `/auth/v1/authorize`, provider `google`). Only basic scopes. A cancelled or failed sign-in returns to the login screen with a plain message. The button is disabled, with a reason, until Supabase reports Google as enabled. |
| Email and password | Create Account (email verification required), Log In, Forgot Password. Verification and reset work by link in the same browser, or by typing the 6-digit code from the email on any device. |
| Guest | Works exactly as before. Progress stays on the device, never creates a server account. |
| Guest into account | After a login or sign-up the game offers to move the guest progress (see 1.3). |
| Account panel | Status, "Save to cloud now", Sign out, Sign out on all devices, cloud history with Restore, recovery copies on the device, purchase history (empty for now). |
| Save protection (kept from v42) | Refuses damaged saves, keeps recovery copies before a save is replaced, blocks older builds from overwriting newer-format saves. Extended, not replaced. |
| Owner self-check | Typing `C2C.securityCheck()` in the browser console reports which protections are active, including Supabase settings it can see (email confirmation, anonymous sign-ins, other providers, open tables). |

Existing things that were deliberately **kept**: guest mode, existing email authentication, the game's own save code, player IDs (Supabase user IDs are never touched or changed), existing tables (the installer never drops, truncates or deletes), and any already-configured Google login (nothing in the files changes Supabase's provider settings).

### 1.2 On the server (`supabase/`)

| File | What it does |
| --- | --- |
| `00_audit_readonly.sql` | One read-only query that reports risky settings: RLS off, tables or functions the public key can use, writable money tables, missing function locks and more. Changes nothing. |
| `01_install.sql` | A private schema `c2c` (nobody can reach it through the API). Tables: accounts, save slots, save history, client policy, purchases, coin ledger, audit log. Seven functions in `public` that the game calls. Two service-only functions for recording and refunding purchases later. Refuses to run if the project already has functions with these names. Never deletes anything. |
| `02_hardening.sql` | For a project that already has game tables: takes away browser privileges, turns RLS on, pins function search paths. Changes no data. |
| `03_optional_password_attempt_hook.sql` | Login-attempt limiter. Only on Supabase Teams and Enterprise plans. |
| `admin/erase_account.sql` | Erases one player on request. Dry run by default, protects purchase records. |
| `email-templates/` | Three templates containing the verification link and the 6-digit code. |

### 1.3 Moving guest progress into an account

- A **copy** of the guest progress is written to a safe store and **read back** before anything else happens. If that fails the move stops.
- The upload goes to the server first; the guest copy is kept (marked as transferred) until the server confirms.
- If the browser closes or the network drops mid-way, the move resumes at the next start. Repeating it cannot create duplicates.
- An empty new account gets the offer "Move it to my account / Start fresh / Cancel". Neither "Start fresh" nor "Cancel" deletes the guest progress.
- An existing account that already has progress: the game asks, **per part** (team, career, settings), which version to play. The other version is kept in the account history or the browser's recovery copies.
- Logging in to an existing account always loads its cloud progress. It never creates a new empty account.

---

## 2. Protections that are active, and where each one lives

"Where" matters, because some protections only exist if you set them in the Supabase dashboard.

### 2.1 Sign-in and sessions

| Protection | Where it lives |
| --- | --- |
| Only Google, email and password, guest exist | Game code (a static scan of the shipped file finds exactly one OAuth call, with provider `google`, and no other sign-in API). Plus **your** Supabase settings: other providers must be OFF (the self-check shows FAIL if one is on, because someone could call Supabase directly). |
| Email verification before anything can be saved | Supabase "Confirm email" ON (game refuses to create accounts in production while it is OFF) **and** the database refuses every save function for an unverified email, banned or deleted account, an anonymous session or an expired session. |
| Google OAuth done properly | PKCE flow, own-page `redirect_to`, address checked before leaving, only basic scopes, tokens in an address are never trusted (an attacker's link with a forged token or code is ignored and removed from the address bar). |
| Redirect and callback validation | Supabase's exact-match Redirect URL list (you set it; no `**`), the game's own address check (`siteUrl` must match the page), forged `code` / token values in the address are refused. |
| Passwords | Never stored or logged by the game; Supabase stores only salted hashes. The game requires 10 characters or more, rejects common passwords and ones that contain the email name, and checks a breach list using only the first 5 characters of a hash (k-anonymity). Optional server-side leaked-password protection on paid plans. |
| Password reset | One-time code or link; after the reset the old password stops working; the answer never says whether the email exists. |
| Account enumeration | The same neutral message for wrong password and unknown email, for sign-up, and for reset. |
| Brute-force and bots | Supabase rate limits + optional CAPTCHA (Turnstile or hCaptcha, single-use token) + optional password-attempt hook (paid) + a courtesy delay in the browser (20 s, doubling, up to 15 min, after 5 wrong tries). **The browser delay can be bypassed by an attacker; the real protection is on the Supabase side.** |
| Session handling | Short-lived access token refreshed automatically, refresh-token rotation and reuse detection (Supabase). The save functions check that the session still exists in the database on **every call**, so "Sign out on all devices" stops saving on other devices at once, not when the token finally expires. A revoked session keeps local progress and recovers after login. |
| CSRF | No cookies are used for the API. Requests carry a bearer token in a header and are sent without credentials. OAuth `state` and PKCE are handled by Supabase Auth. |
| HTTPS | The game switches accounts off on an `http://` page (except localhost). Optional HSTS header in the hosting files. |
| Framing and clickjacking | Login is disabled inside another site's frame; `frame-ancestors 'none'` and `X-Frame-Options: DENY` are in the hosting files. |
| Keys | The game refuses to start accounts if the key is a `service_role` or `sb_secret_` key. A scan of the shipped file finds no JWT, no Google client secret and no private key; the shipped keys are empty. The Google client secret lives only in Supabase. |

### 2.2 Player data, coins and purchases

| Protection | Where it lives |
| --- | --- |
| Nobody can reach the tables | All tables are in a private schema with no privileges for `anon`, `authenticated` or `service_role`, row level security on, and **no write policies**. |
| Only 7 functions can touch player data | They run with a locked search path, are executable by signed-in players only (not by `anon`, not by the public), and take no "user id" argument: the owner is always the verified `auth.uid()` from the token. |
| One player cannot see or change another's data | Tested directly (database groups C and H, browser S12), including with table rights deliberately widened by mistake: RLS still holds. |
| Coins, purchases and ledger cannot be changed through the API | The browser has no write path to `purchases` or `coin_ledger`; the ledger is append-only (a trigger refuses update, delete and truncate); purchases are recorded or refunded only by two functions that accept the service role alone (both check the role again inside). |
| Tampered saves | Each upload is checked for shape, size (8 MB for the profile and career, 512 KB for settings), SHA-256 of the content, format version and coin range (integer, 0 to 2,147,483,647). A jump of more than 1,000,000 coins in one upload is accepted but **flagged** in the audit log and counted on the account (see limit 6.3). |
| Never silently overwritten | Every upload carries the revision it was based on. A stale upload is refused as a conflict and nothing changes. Parallel uploads from several devices: exactly one wins (tested with 8 at the same time). Uploads are retried safely (idempotent). Older versions are kept in history and can be restored. |
| Existing data is safe from the install | The installer and hardening script never drop, truncate, delete or rewrite rows, never touch `auth`, and stop rather than replace an existing server. |

### 2.3 Page and hosting

`hosting/make_hosting_files.py` writes the headers for Netlify, Cloudflare Pages, Vercel and nginx with your addresses: a Content-Security-Policy that allows only your own page, your Supabase project and the breach-check service to be connected to, no framing, no plugins, no `<base>` tag; `X-Content-Type-Options`, `Referrer-Policy`, `Permissions-Policy`, `Cross-Origin-Opener-Policy`, optional HSTS. Limit: the policy has to allow inline code, see 6.4.

---

## 3. Supabase configuration needed

Complete, click by click: `docs/SETUP-GUIDE.md` Parts 1, 2 and 4. In short:

1. **Done for your project:** `01_install.sql` is installed and verified (section 5.5). For a project that already holds data: `00_audit_readonly.sql` first, then `01_install.sql` (or `02_hardening.sql` if it already has a game server).
2. URL Configuration: Site URL and **exact** Redirect URLs (no `**`, no `localhost` on the live project).
3. Email provider: **Confirm email ON**, secure email change ON, minimum password length 10.
4. **Anonymous sign-ins OFF.** Phone OFF. **Every provider except Email and Google OFF.**
5. CAPTCHA ON (Turnstile or hCaptcha).
6. **Custom SMTP** (required for real players), with SPF, DKIM and DMARC on the sending domain.
7. The three email templates pasted in (they carry the 6-digit code).
8. Data API exposed schemas: `public` only, never `c2c`.
9. Only the public (anon / publishable) key goes into the game file.
10. Paid-plan extras, optional: leaked-password protection, session time-box and inactivity timeout, the password-attempt hook. Do **not** enable "single session per user" (players use several devices).

## 4. Google Cloud Console configuration needed

Complete: `docs/SETUP-GUIDE.md` Part 3. In short: a Google Cloud project; Google Auth Platform with audience External; scopes exactly `openid`, email and profile; a **Web application** OAuth client with your game origin as authorized JavaScript origin and the Supabase callback URL (`https://<project-ref>.supabase.co/auth/v1/callback`) as authorized redirect URI; publish the app so that every player can sign in; paste the client ID and secret into Supabase (Authentication > Sign In / Providers > Google). **Google sign-in must not be called working before you have tested it** (guide Part 6, item 7).

---

## 5. Tests that were run

### 5.1 How the testing was done, and how far it reaches

| Layer | What was real | What was a stand-in |
| --- | --- | --- |
| Database | Real PostgreSQL 16 with the actual `00`, `01`, `02`, `03` and erase files, run through the actual roles (`anon`, `authenticated`, `service_role`, an owner role). | The `auth` schema and `auth.uid()` / `auth.role()` helper functions come from a small shim that mimics Supabase's. Supabase's own extensions and platform settings were not present. |
| Real Supabase project | The same server files installed on the real project (PostgreSQL 17, the real `auth` schema and roles) and a rolled-back spot check there (5.5). | Database level only: the Auth service, Google, email and CAPTCHA were not exercised. |
| Login service | Nothing of Supabase itself. | A test server that speaks the parts of the Supabase Auth and REST API that the game uses (sign-up, verification, login, refresh rotation, recover, sign-out scopes, OAuth redirect, settings, rate limits, CAPTCHA) and passes save calls through to the real database with real signed tokens. A **fake Google page** stood in for Google. |
| Browser | Real Chrome (headless, software rendering), the real supabase-js library inside the game, real localStorage and IndexedDB. The 37 MB game file was run for real in 6 tests; the rest used a small test page that contains the same account code and a fake game. | Only Chrome. No Safari, Firefox or phones. |
| Emails and CAPTCHA | Nothing real. | Emails were read from the test server; CAPTCHA was a fake widget. |

### 5.2 Results

| Suite | Checks | Passed | Failed |
| --- | --- | --- | --- |
| Database (`supabase/tests/run_sql_tests.py`) | 187 | 187 | 0 |
| Account-erase tool (`supabase/tests/test_erase_account.py`) | 15 | 15 | 0 |
| Browser, small test page and real game (`tests/browser/run_e2e.py`) | 285 | 285 | 0 |

The result files are in `tests/results/`.

### 5.3 The 15 scenarios you asked for

| # | Scenario | Tests | What was tried and what happened | Against |
| --- | --- | --- | --- | --- |
| 1 | Register a new account | S01-S03, X10 | Sign-up with a strong password works and asks for verification; weak, common, short and email-derived passwords are refused with clear messages; breach-check sends only a 5-character prefix. | Stand-in Supabase |
| 2 | Verify the email | S01-S03, S02 | By link in the same browser, and by typing the 6-digit code. A link opened in a **different** browser is refused gracefully with instructions (a PKCE property); the code works anywhere. | Stand-in |
| 3 | Log in | S01-S03, R03 | Correct password signs in and loads the cloud progress; a verified account on the real game file loads and saves. | Stand-in + real file |
| 4 | Reset the password | S04 | Reset mail, code works once, the old password stops working, a second use of the code fails, unknown emails get the same answer. | Stand-in |
| 5 | Continue with Google | S05 (two groups), X01 | The redirect address, PKCE, `redirect_to` and scopes are as intended; the player returns signed in; a cancelled sign-in returns politely; a Supabase with Google off disables the button. | **Fake Google page. Real Google was NOT tested.** |
| 6 | Sign out | S06, X12 | This device and all devices; other devices lose their session; local progress stays. | Stand-in |
| 7 | Refresh the session | S07 | Tokens refresh before expiry and rotate; saving continues. | Stand-in |
| 8 | Revoke a session | S08, X24 | A revoked session stops saving, keeps local progress, asks for login, and recovers; opening the game while the server is unreachable does not wrongly log the player out. | Stand-in |
| 9 | Log in from another device | S09, R03 | The second device gets the cloud progress; both devices play; the second change never overwrites the first silently (conflict choice, both versions kept). | Stand-in + real file |
| 10 | Guest mode | S10, X02, R01, R02, R06 | Works with no keys and with keys; no login screen when no keys; no network requests without keys; choice remembered after reload; with the real Supabase address unreachable the game still plays as a guest (R06). | Stand-in + real file |
| 11 | Guest progress into an account | S11 (three groups), R04 | Move including an interrupted upload; start fresh and cancel never delete; existing account: per-part choice. The real game's own save was moved with the right team and coins. | Stand-in + real file |
| 12 | Reach another player's data | S12, DB groups B, C and H | A second player cannot read, list the history of, or restore from the first player's saves, and sees only their own purchases; none of the callable functions takes a user id (checked in the database catalogue); callers with only the public key are refused by every function; direct table access by a signed-in player is refused; unverified, banned, deleted, anonymous and expired sessions are refused; even with table rights widened by mistake, row level security held. | Real PostgreSQL + stand-in |
| 13 | Change coins, purchases, payment history | S13, DB group G | Direct writes to the ledger and purchases are impossible; fake purchase RPCs refused for players; the ledger refuses update, delete and truncate. Coins uploaded outside range or in the wrong format are refused. A large jump is **accepted but flagged** (6.3). | Real PostgreSQL + stand-in |
| 14 | Repeated failed logins | S14, S14/X11 | Neutral messages, growing delay in the browser, HTTP 429 from the server is handled. | Stand-in. **Supabase's real rate limits were not exercised.** |
| 15 | Network failure | S15, X24 | Offline, a 503, the auth service down, and a move during an outage: nothing lost, everything uploads when the network returns. | Stand-in |

Extra checks beyond the 15: a token that only claims to be the service role is refused on a player call, and a token cannot borrow another player's live session (database group B); SQL-looking text in slot names and metadata is rejected or stored as plain text (group C); only three methods exist in the code and a Supabase with other providers on still shows none of them (X01); unsafe configuration switches accounts off instead of leaking (private key, `http://`, framing) (X02, X07); forged tokens and codes in the address are ignored (X03, X04); "Confirm email" or anonymous sign-ins being ON is reported as FAIL (X05); the self-check (X13); CAPTCHA tokens are required and single-use (X09); two tabs (X08); hostile text in an email or team name is shown as text, never run (X22); the existing save protection still works (X23); the real game file served with the hosting generator's security headers loads and saves, refuses outside scripts and outside connections, and refuses to be framed (R05).

### 5.4 Problems the testing found, and what was done

These were found by the tests and fixed before delivery: a Google button that stayed enabled when Supabase had Google off; a cancelled Google sign-in showing a generic message; a password typed into the email field because of autofocus; a false "your login has ended" banner when the server was briefly unreachable at start; stale messages shown during a new submit; an installer check that failed on a brand-new project. Several test mistakes were found and corrected as well (for example, the real game does not show its "Play Now" screen again after the account already made that choice, which is the original v42 behaviour). Nothing known and unfixed is left in this list; section 6 has the open items.

---

### 5.5 Checks on the real Supabase project (6 December 2026)

The save server (`supabase/01_install.sql`) was installed on a new, empty Supabase project (`fnywotjyvklkgvqggsgi`, PostgreSQL 17) and checked there. Details and the exact numbers: `docs/LIVE-PROJECT-STATUS.md` section 3.

| Check | Result |
| --- | --- |
| Is the live server the tested one? A checksum of all 73 objects (12 functions, 7 tables, 31 constraints, 13 indexes, 2 triggers, 6 policies, the schema, the starting row) compared with the tested copy. | All 73 identical (also the 8 group checksums and the total). |
| Does it work with the real `auth` schema and roles? A spot check of 30 things, run inside a transaction that was rolled back (a verified player saving, reading, restoring; guest, unverified, ended-session and key-only callers refused; the private schema unreachable from the browser roles; purchase and refund by the service role). | 30 of 30 as intended. Nothing was left behind. |
| Who may call what (read from the live permission tables). | `anon`: none of the 9 functions. `authenticated`: exactly the 7 player functions. `service_role`: exactly the 2 purchase functions. No role has any permission in the `c2c` schema; row level security is on for all 7 tables; `public` holds no tables. |
| Supabase's own advisor. | 7 warnings that are intended (the 7 player functions are callable by signed-in players; each begins with the access check), 1 intended note (audit log has no policy on purpose), 4 notes about unused indexes on new tables. |
| Public settings of the project's login service. | Email on, confirmation required, anonymous sign-ins off, phone off, Google off (not set up yet), no other provider, sign-ups open. |

What this does **not** show: sign-up and login through the real Supabase Auth service, real email delivery, real Google sign-in, CAPTCHA, the settings that are only in the dashboard (password length, redirect addresses, SMTP, templates, exposed schemas), and anything about players' data (there is none yet). It repeats none of the 187 database tests; it checks the parts my local copy had to imitate.

## 6. What still needs attention (most important first)

1. **Run the real-world checklist.** Everything above, except section 5.5, was proven against stand-ins. Do guide Part 6 on a test Supabase project with your real Google client, real SMTP and real CAPTCHA, then the short version on the live project. Real Supabase may differ from my stand-in in details (error texts, rate-limit behaviour, how identities with the same email are linked).
2. **Your project's dashboard settings are not done yet** (and could not be read from here): custom email, the templates, password length, CAPTCHA, redirect addresses, Google. They are listed with your values in `docs/LIVE-PROJECT-STATUS.md` section 4. For another project that already holds data, run `00_audit_readonly.sql` and fix every HIGH row before launch; if that project already has a game server, `01_install.sql` will stop; compare the old and new functions with a person before replacing anything (guide Part 1.3).
3. **Coins live in the save file.** The server limits what an upload can contain (shape, size, hash, range) and flags suspicious jumps, but it cannot know the "true" balance because the game is a single-player game whose save the browser produces. A player who edits their own save can still give themselves coins **in their own account** (they cannot touch anyone else's, the purchase records or the ledger). Before real money is involved, coins from purchases must be credited **only** by a server-side payment webhook through `c2c_admin_record_purchase`, and any competitive or shared feature needs server-checked spending. Do not add a client-side "buy" that credits coins. Real-money purchases are not implemented in this version.
4. **Login tokens sit in the browser's storage** (the supabase-js default). A script injected into the page could read them. The game inserts all user text as text (tested), and the hosting policy blocks outside scripts and outside connections, but the policy must allow inline code because the game is a single inline file (the CSP cannot block injected inline script). Moving the session into protected (HttpOnly) cookies would need a small server in front of the game; that is not part of this version.
5. **Dashboard-only settings cannot be enforced from code.** The game's self-check can see some (email confirmation, anonymous sign-ins, other providers); it cannot see others (rate-limit values, SMTP and DMARC, wildcard redirect URLs, Google's publishing status). They are on the checklist, and your care is what makes them true.
6. **Players cannot delete their own account in the game.** You can erase one player with `admin/erase_account.sql`. Many privacy laws expect an easy way for players to ask; a self-service delete needs an extra server function with a fresh login check. Not included.
7. **The Google button uses a plain "G" badge**, not Google's official logo. Google's branding guidelines ask for their official button assets; use them before launch if you want to follow the guidelines to the letter.
8. **Other browsers and devices.** Only Chrome (desktop, software-rendered) was used. Safari, Firefox and phones may differ in how long they keep local data (a guest's progress is only as safe as the device's storage; the account is the safe place, which is why the game offers it) and in how they handle the sign-in redirect. Test on the devices your players use.
9. **No second factor and no email-change screen** in this version (Supabase offers both; not requested).
10. **Same email through Google and through a password** (identity linking) behaves as Supabase is configured. Test it on your test project (guide Part 6, item 15) and decide.
11. **A real penetration test** by a third party is the right step before real money flows. This report is not an audit.
12. **Backups.** Make sure you can restore one (paid Supabase plans have daily backups; the free plan does not). The save history inside the game helps with a player's mistakes, not with a lost database. On the Free plan a project that sees little activity for 7 days is also paused until you restore it (`docs/LIVE-PROJECT-STATUS.md` section 5).

---

## 7. Files and how to re-run the tests

| What | Where |
| --- | --- |
| Database tests | `supabase/tests/run_sql_tests.py`, `test_erase_account.py` (need a PostgreSQL 16 server; settings at the top of the file) |
| Browser tests | `tests/browser/` (see `README.txt` there) |
| Results of the final run | `tests/results/sql_results.json`, `erase_results.json`, `e2e_results.json` |
| How the game file was built | `source/build_client.py` (v42 file + `source/account.js`; it verifies that nothing else changed), then the settings line with `hosting/set_config.py` and the page title and search description with `hosting/set_seo.py` |
| Is the live server still the tested one? | `supabase/verify/` (read-only check, 9 rows to compare) |
| Change the game file's settings line (address, key, `siteUrl`, CAPTCHA) | `hosting/set_config.py` |
| Change the page title or the search description | `hosting/set_seo.py` |
