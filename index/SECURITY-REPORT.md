# Coast to Coast Hockey v44: security report

Date of work: 7 December 2026. Covers: Google-only login, accounts, cloud saves, guest move, protection of the existing player, player-data protection and the groundwork for future purchases.

## 0. The short version

- **Built:** a login screen with exactly two ways in (Continue with Google, Continue as Guest); Google sign-in through Supabase Auth with PKCE; a rule on the save server that makes a linked Google login the condition for every cloud save; a safe guest-to-account move; the existing save system kept and reused (no second one); handling for the one account that was made earlier with e-mail and password.
- **Tested:** 223 database checks on a real PostgreSQL 16 database, 15 checks on the erase tool, and 353 browser checks in a real Chrome (a small test page plus the real 37 MB game file). All of them passed in the final run, and no check failed. The tests that open the real game file ran on exactly the delivered file (SHA-256 `cb2c5935a27707b4830392c3c987ea65582b6e8f2bc4b7de704b5174fe2c16cd`).
- **Not tested, and it matters:** a complete real Google sign-in inside the game (the one real attempt, on 7 December at 09:58, reached Supabase's callback but never got back to the game), a real sign-in round trip on your published site, Supabase's real account linking, and browsers other than Chrome. The browser tests ran against a stand-in for the Supabase login service that I wrote from Supabase's documentation, with a fake Google page. It is faithful on the points tested, but it is not Supabase and it is not Google. **Part 6 of the setup guide is the checklist that closes this gap. Please do it before real players arrive.**
- **Your live Supabase project:** the Google-only rule is installed and checked there (section 5.5). Your one existing player's data is unchanged (the checksum of their save rows is the same as before the rule). **Google is switched on, and a first sign-in reached Supabase's callback, but it did not get back into the game:** the log shows that the Site URL and Redirect URLs (dashboard only; I cannot read or set them) were still at their defaults (`docs/LIVE-PROJECT-STATUS.md` section 3.6, `docs/SETUP-GUIDE.md` Part 3 rows 2 and 3). A complete real sign-in has not been seen. I have not pretended it works.
- **Nothing here is "completely secure" or "impossible to hack".** Section 6 lists what is still open.

---

## 1. What was asked, and where each point stands

| Your requirement | What was done | Status |
| --- | --- | --- |
| Replace e-mail and password registration and login with Google OAuth through Supabase Auth | The e-mail and password screens, Create Account, Forgot Password, e-mail codes, CAPTCHA and password-strength code were removed from the account layer. The Google button starts Supabase's Google OAuth flow. | Built and tested against the stand-in. **Real Google not tested.** |
| Google is the only login. No Apple, Facebook, e-mail or other | Code: one OAuth call, provider `google`; nothing else exists (a scan of the shipped file checks it). Even if Supabase has other providers on, the game shows none. Server: the save functions refuse any account without a linked Google login. | Built and tested; live server rule checked. Switching the other providers off in the dashboard is yours (Part 3). |
| A professional "Continue with Google" button with Google's recognizable branding | A white button in Google's published layout and wording, large enough for touch. I did not draw Google's logo myself: the button uses a neutral mark until you put Google's official logo file next to the game and set `googleLogoUrl`. | Partly yours: official logo file. |
| New registration and existing login through Google, no duplicate player accounts | One Google identity is one account. Signing in again returns to the same account (tested). A second sign-in never creates a second account for the same Google identity. | Tested with the stand-in. |
| Secure redirect and callback handling, PKCE | PKCE code flow; the return address is this page on the address you set; the authorize address is checked before leaving; tokens or codes placed in the address are never trusted; a return link made for another browser is refused. | Tested with the stand-in. |
| Persistent sessions, secure refresh | Sessions persist; the access token refreshes automatically and rotates; an expired or revoked session keeps local progress and asks for Google sign-in again. | Tested with the stand-in. |
| Keep Guest mode and its functions; guests can later create a Google account and bring progress | Guest mode is unchanged. A guest's progress is copied to a safe store (and read back) before anything else happens, and offered for transfer after Google sign-in. | Tested (real game file too). |
| Never erase guest progress when Google authentication starts | Starting, cancelling or failing a Google sign-in never touches guest progress. "Start fresh" and "Cancel" do not delete it either. | Tested. |
| Keep and reuse the existing save-sync system | Same module, same 7 server functions, same four save parts (profile with team, roster, collection, coins and progression; career; settings; extras). No second system. | Tested. |
| Same Google account on another device continues exactly | The second device loads the cloud copy of the same account. | Tested (real game file too). |
| RLS on all player data; players reach only their own data | Private schema, row level security on every table, no privileges for browser roles, functions that take no user id. | Tested in the database and in the browser; live permissions read. |
| Never expose the service-role key | The game file holds only the publishable key; the game refuses private keys; scans find no JWT, no Google client secret, no private key. | Tested. |
| Validate ownership and purchases server-side; never trust client coin balances | Purchases can only be recorded by the server-side role. **Coins inside a save file are still produced by the browser** (the game is single-player): the server checks shape, size, hash and range and flags big jumps, but cannot know the "true" balance. | **Partly. See 6.3.** There are no real-money purchases in this version. |
| Unauthorized save modification, account switching, session theft, as far as the platform allows | Tamper tests, stale-revision refusal, session check on every call, sign-out on all devices, identity switching that never shows or uploads another identity's progress. | Tested, with the limits in section 6. |
| Do not reset, delete, overwrite or corrupt existing player progress | The installers never delete or rewrite rows. Live check: the existing player's 4 saves and 2 history rows have the same checksum before and after. | Verified on the live project. |
| Existing guest logging in: detect local progress, ask, preserve, handle conflicts; never silently replace newer cloud progress with older local progress | The game compares per part (team, career, settings), asks, keeps the other version, and refuses an older upload as a conflict. | Tested. |
| Supabase and Google configuration; say what is missing; do not pretend it works | Listed with exact values (`docs/SETUP-GUIDE.md`, `docs/LIVE-PROJECT-STATUS.md`). The game's Google button stays disabled with a reason until Supabase reports Google as enabled. | **Yours to do.** |
| Test the 10 scenarios | Section 5.3. | Done against the stand-in; the real-service run is Part 6. |
| Do not remove or redesign unrelated features | Outside the four replaced regions every byte of the 37 MB game is identical to v42 (the build script verifies it). The real game was driven in Chrome (R-tests). | Verified. |

---

## 2. What was implemented

### 2.1 In the game (`coast-to-coast-hockey_44.html`)

| Area | What it does |
| --- | --- |
| Entry screen | In the game's own style (same logo, panels, colours, works on phone and desktop). Two buttons: **Continue with Google** and **Continue as Guest**. Shown once, remembered afterwards. |
| Google | Supabase OAuth with PKCE. The browser goes to Google's own page and comes back through Supabase. Before leaving, the address is checked (your project, `/auth/v1/authorize`, provider `google`). The Google account chooser is always shown (`prompt=select_account`), which matters on shared devices. A cancelled or failed sign-in returns to the game with a plain message. No connection or an unreachable sign-in service: a plain message, and the page is not left. The button is disabled, with a reason, until Supabase reports Google as enabled. |
| Guest | Works exactly as before. Progress stays on the device and never creates a server account. |
| Guest into account | After Google sign-in the game offers to move the guest progress (2.3). |
| Account panel | Status (Google), "Save to cloud now", Sign out, Sign out on all devices, cloud history with Restore, recovery copies on the device, purchase history (empty for now). |
| Save protection (kept from v42) | Refuses damaged saves, keeps recovery copies before a save is replaced, blocks older builds from overwriting newer-format saves. Extended, not replaced. |
| Owner self-check | `C2C.securityCheck()` in the browser console reports which protections are active, including Supabase settings it can see (Google enabled, Email provider off, other providers off, anonymous sign-ins off, open tables). |

Removed from the account layer: e-mail and password login and registration, Forgot Password, e-mail verification screens and 6-digit codes, CAPTCHA, the password-strength and breach-check code, and the matching settings (`emailCodes`, `passwordBreachCheck`, `captcha`). Kept: guest mode, the game's own save code, player ids (Supabase user ids are never touched), existing tables.

### 2.2 On the server (`supabase/`)

| File | What it does |
| --- | --- |
| `00_audit_readonly.sql` | One read-only query that reports risky settings. Changes nothing. |
| `01_install.sql` | A private schema `c2c` (nobody can reach it through the API). Tables: accounts, save slots, save history, client policy, purchases, coin ledger, audit log. Seven functions in `public` that the game calls. Two service-only functions for recording and refunding purchases later. Refuses to run if the project already has functions with these names. Never deletes anything. |
| `02_hardening.sql` | For a project that already has game tables: takes away browser privileges, turns RLS on, pins function search paths. Changes no data. |
| `03_google_only.sql` | Replaces exactly one private helper, `c2c.require_player()`. It keeps every old check (signed in, not a guest session, session still alive, e-mail verified, not banned, not locked) and adds: a Google login must be linked to the account. An account without one gets a clear refusal (`Google login required`, hint `google_required`). Never touches data. |
| `admin/rollback_google_only.sql` | Puts the previous helper back. Changes no data. |
| `admin/erase_account.sql` | Erases one player on request. Dry run by default, protects purchase records. |

### 2.3 Moving guest progress into a Google account

- A **copy** of the guest progress is written to a safe store and **read back** before anything else happens. If that fails, the move stops.
- The upload goes to the server first; the guest copy is kept (marked as transferred) until the server confirms.
- If the browser closes or the network drops mid-way, the move resumes at the next start. Repeating it cannot create duplicates.
- An empty new account gets the offer "Move it to my account / Start fresh / Cancel". Neither "Start fresh" nor "Cancel" deletes the guest progress.
- An existing account that already has progress: the game asks, **per part** (team, career, settings), which version to play. The other version is kept in the account history or the browser's recovery copies.
- Signing in to an existing account always loads its cloud progress. It never creates a new empty account.

### 2.4 The account made earlier with e-mail and password

One player exists in your project from the earlier version. The Google-only rule does not delete or change anything of theirs; it only stops them from using the cloud until they sign in with Google.

- **The server refuses them** with a clear hint. The game recognises the hint, does **not** retry in a loop, shows "Sign in with Google" on the account chip, and keeps playing from local progress.
- **Same Google address as their e-mail address:** Supabase links the Google login to the same account (its documented automatic linking for identical verified e-mail addresses), so the same player id and all cloud saves are there at once; their device's progress then uploads as usual. **This linking was not tested against the real service.**
- **A different Google address:** the game offers the progress on that device as it does for a guest ("from your earlier account"), asks first, and keeps the old cloud copy untouched. Nothing is merged or deleted automatically.
- **Between two ordinary Google accounts on one device,** nobody is ever offered the other account's progress (tested).

---

## 3. Protections that are active, and where each one lives

"Where" matters, because some protections only exist if you set them in the Supabase dashboard.

### 3.1 Sign-in and sessions

| Protection | Where it lives |
| --- | --- |
| Only Google and Guest exist | Game code (a static scan of the shipped file finds exactly one OAuth call, with provider `google`, no other sign-in API and no password code). The save server (`require_player()`) refuses accounts without a Google login, so a login made directly against your Supabase address cannot use the cloud. **Your** Supabase settings: other providers and the Email provider OFF (the self-check shows FAIL if not). |
| No passwords in the game | There is no password field, no password storage and no password check in the game. Google handles the player's password and any second step. |
| Google OAuth done properly | PKCE flow; own-page `redirect_to`; the authorize address is checked before leaving; only basic scopes (set in Google's console); tokens in an address are never trusted (an attacker's link with a forged token or code is ignored and removed from the address bar); a sign-in link opened in a different browser fails because that browser has no matching code verifier. |
| Redirect and callback validation | Supabase's Redirect URL list (you set it, exact addresses), the game's own address check (`siteUrl` must match the page), forged `code` and token values in the address refused. |
| Session handling | Short-lived access token refreshed automatically; refresh-token rotation and reuse detection (Supabase). The save functions check that the session still exists in the database on **every call**, so "Sign out on all devices" stops saving on other devices at once, not when the token finally expires. A revoked session keeps local progress and recovers after the next Google sign-in. |
| Account switching on one device | Progress belongs to one identity (the guest, or one account). A change of account reloads the game and never shows or uploads the previous identity's progress to the new one; two open tabs follow a change of account. |
| CSRF | No cookies are used for the API. Requests carry a bearer token in a header and are sent without credentials. `state` and PKCE are handled by Supabase Auth. |
| HTTPS | The game switches accounts off on an `http://` page (except localhost). Optional HSTS header in the hosting files. |
| Framing and clickjacking | Sign-in is disabled inside another site's frame; `frame-ancestors 'none'` and `X-Frame-Options: DENY` are in the hosting files. |
| Keys | The game refuses to start accounts if the key is a `service_role` or `sb_secret_` key. A scan of the shipped file finds no JWT, no Google client secret and no private key. The Google client secret lives only in Supabase. |

### 3.2 Player data, coins and purchases

| Protection | Where it lives |
| --- | --- |
| Nobody can reach the tables | All tables are in a private schema with no privileges for `anon`, `authenticated` or `service_role`, row level security on, and **no write policies**. |
| Only 7 functions can touch player data | They run with a locked search path, are executable by signed-in players only (not by `anon`, not by the public), and take no "user id" argument: the owner is always the verified `auth.uid()` from the token. |
| One player cannot see or change another's data | Tested directly in the database and in the browser, including with table rights deliberately widened by mistake: row level security still holds. |
| Coins, purchases and ledger cannot be changed through the API | The browser has no write path to `purchases` or `coin_ledger`; the ledger is append-only (a trigger refuses update, delete and truncate); purchases are recorded or refunded only by two functions that accept the service role alone (both check the role again inside). |
| Tampered saves | Each upload is checked for shape, size (8 MB for the profile and career, 512 KB for settings), SHA-256 of the content, format version and coin range (integer, 0 to 2,147,483,647). A jump of more than 1,000,000 coins in one upload is accepted but **flagged** in the audit log and counted on the account (limit 6.3). |
| Never silently overwritten | Every upload carries the revision it was based on. A stale upload is refused as a conflict and nothing changes. Parallel uploads from several devices: exactly one wins (tested with 8 at the same time). Uploads are retried safely (idempotent). Older versions are kept in history and can be restored. |
| Existing data is safe from the install | The installers and hardening script never drop, truncate, delete or rewrite rows, never touch `auth`, and stop rather than replace an existing server. |

### 3.3 Page and hosting

`hosting/make_hosting_files.py` writes the headers for Netlify, Cloudflare Pages, Vercel and nginx with your addresses: a Content-Security-Policy that allows only your own page and your Supabase project to be connected to, no framing, no plugins, no `<base>` tag; `X-Content-Type-Options`, `Referrer-Policy`, `Permissions-Policy`, `Cross-Origin-Opener-Policy`, optional HSTS. Limit: the policy has to allow inline code, see 6.5.

---

## 4. Configuration that is still yours

Complete, click by click: `docs/SETUP-GUIDE.md` Parts 2 and 3. In short:

1. **Google Cloud Console:** a project; Google Auth Platform with audience External; scopes exactly `openid`, e-mail and profile; a **Web application** OAuth client with your game origin as authorized JavaScript origin and `https://fnywotjyvklkgvqggsgi.supabase.co/auth/v1/callback` as authorized redirect URI; publish the app.
2. **Supabase:** Authentication > Providers > Google ON with the client ID and secret; Authentication > URL Configuration: Site URL and the exact Redirect URL; sign-ups ON; anonymous sign-ins OFF; every other provider OFF; the Email provider OFF after your existing player has signed in with Google once.
3. **Hosting:** https, the generated headers, `siteUrl` set in the game file.
4. **Google sign-in must not be called working before you have tested it** (guide Part 6).

---

## 5. Tests that were run

### 5.1 How the testing was done, and how far it reaches

| Layer | What was real | What was a stand-in |
| --- | --- | --- |
| Database | Real PostgreSQL 16 with the actual `00`, `01`, `02`, `03` and erase files, run through the actual roles (`anon`, `authenticated`, `service_role`, an owner role). | The `auth` schema and `auth.uid()` / `auth.role()` helper functions come from a small shim that mimics Supabase's. Supabase's own extensions and platform settings were not present. |
| Real Supabase project | The same server files installed on the real project (PostgreSQL 17, the real `auth` schema and roles) and rolled-back spot checks there (5.5). | Database level only: the Auth service and Google were not exercised. |
| Login service | Nothing of Supabase itself. | A test server that speaks the parts of the Supabase Auth and REST API that the game uses (Google OAuth redirect with PKCE, code exchange, refresh rotation, sign-out scopes, settings) and passes save calls through to the real database with real signed tokens. A **fake Google page** stood in for Google. |
| Browser | Real Chrome (headless, software rendering), the real supabase-js library inside the game, real localStorage and IndexedDB. The 37 MB game file was run for real in six groups of tests; the rest used a small test page that contains the same account code and a fake game. | Only Chrome. No Safari, Firefox or phones. |

### 5.2 Results

| Suite | Checks | Passed | Failed |
| --- | --- | --- | --- |
| Database (`supabase/tests/run_sql_tests.py`) | 223 | 223 | 0 |
| Account-erase tool (`supabase/tests/test_erase_account.py`) | 15 | 15 | 0 |
| Browser, small test page and real game (`tests/browser/run_e2e.py`) | 353 | 353 | 0 |

The result files are in `tests/results/`.

### 5.3 The 10 scenarios you asked for

| # | Scenario | Test groups | What was tried and what happened | Against |
| --- | --- | --- | --- | --- |
| 1 | A new player signs in with Google | S01 | The full round trip to the Google page and back; one new account, no password anywhere, the game's save is uploaded and the server holds it. | Stand-in + fake Google |
| 2 | An existing player signs in with Google | S02 | Same account, no duplicate account, the cloud progress loads. | Stand-in |
| 3 | Close the browser and come back later | S03 | Still signed in after a restart of the page; progress intact; no new sign-in needed. | Stand-in |
| 4 | Sign in on another device | S04, R03 | The second device gets the cloud progress; both play; the second change never overwrites the first silently (conflict choice, both versions kept). The real game file's own save was loaded on a second device with the right team. | Stand-in + real file |
| 5 | Guest progress transfers | S05 (three groups), R04 | Move including an interrupted upload; "Start fresh" and "Cancel" never delete; an existing account: per-part choice. The real game's own save was moved with the right team and coins. | Stand-in + real file |
| 6 | Existing cloud progress loads | S06, S05 | Newer cloud progress is loaded; an older device copy never silently replaces it. | Stand-in |
| 7 | Sign out and back in | S07, X12 | Sign-out ends the session on the server and removes tokens from the browser; the next person sees a fresh guest, not the account; signing in again brings the progress back; "all devices" ends the other browser's login too. | Stand-in |
| 8 | An unauthorized player cannot reach another's saves | S08, G06, X13 | A second player cannot read, list the history of, or restore from the first player's saves, and sees only their own purchases; none of the functions takes a user id; callers with only the public key and accounts without a Google login are refused; direct table access by a signed-in player is refused; coins and purchases cannot be altered through manipulated requests; even with table rights widened by mistake, row level security held. | Real PostgreSQL + stand-in |
| 9 | A temporary loss of internet does not destroy local progress | S09, X24 | Offline, a 503, the sign-in service down, a move during an outage, opening the game while the server is unreachable: nothing is lost, everything uploads when the connection returns; "Continue with Google" without a connection says so and does not leave the page. | Stand-in |
| 10 | No existing game function broken | S10, X23, R01 to R06 | Guest mode works with and without keys; the real game's menus and its own save protection run; with the Supabase address unreachable the game still plays as a guest; the real file served with the generated security headers loads, signs in and saves, refuses outside scripts and connections, and refuses to be framed. | Stand-in + real file |

Extra checks beyond the 10: Google cancelled or switched off (G01 to G03); session refresh and revocation (G04, G05); only Google and Guest exist in the code, and a Supabase with other providers on still shows none of them (X01); unsafe configuration switches accounts off instead of leaking (X02, X07); forged tokens and codes, and a sign-in link made for another browser, are ignored (X03, X04); anonymous sign-ins reported as FAIL (X05); the self-check (X13); two tabs (X08); hostile text in a team name is shown as text, never run (X22); the account made earlier with e-mail and password (L01 to L05).

### 5.4 Problems met during testing

No defect in the final account code was open at the time of the final runs. Mistakes in the tests themselves were found and corrected along the way: a test that read the signed-out state before the page had finished reloading; a test that tried to copy a sign-in return link with a method that does not see redirects; a helper that was defined in one test file and used in another. Test group names were also re-labelled so that each of your 10 scenarios maps to one clear group (S01 to S10); other groups are named G (Google edge cases), X (security), L (the earlier e-mail account) and R (the real game file).

### 5.5 Checks on the real Supabase project

The save server was installed on your Supabase project (`fnywotjyvklkgvqggsgi`, PostgreSQL 17) on 6 December and the Google-only rule on 7 December 2026. Details and the exact numbers: `docs/LIVE-PROJECT-STATUS.md` and `tests/results/live_project_checks.json`.

| Check | Result |
| --- | --- |
| Is the live server the tested one? A checksum of all 73 objects (12 functions, 7 tables, 31 constraints, 13 indexes, 2 triggers, 6 policies, the schema, the starting row), computed again on 7 December. | All 9 group checksums, including the total, equal `supabase/verify/expected.txt`. |
| Does the rule behave on the real `auth` schema and roles? A smoke test run inside a transaction that was rolled back: a Google account, an e-mail-only account and a guest session each tried all 7 player functions; the existing player tried before and after a (throw-away) Google login was linked. | 26 of 26 as intended: Google account allowed on all 7; e-mail-only account refused on all 7 with `Google login required`; guest refused on all 7; the existing player refused before linking, and with a Google login linked all 4 of their saves come back identical. Nothing was left behind. |
| Is the existing player's data unchanged? A checksum over their save rows, read as the database owner (the expression is in `docs/LIVE-PROJECT-STATUS.md` section 2). | The same value before the rule, after it, after the smoke test, and at the final read on 7 December, about 10:40 Helsinki time (4 saves; the 2 history rows have the same count, revisions and times). |
| Who may call what? | `anon`: none of the 9 functions. `authenticated`: exactly the 7 player functions. `service_role`: exactly the 2 purchase functions. No role has any permission in the `c2c` schema; row level security is on for all 7 tables; `public` holds no tables. The helper itself is callable by none of the three roles. |
| Supabase's own advisor. | 7 warnings that are intended (the 7 player functions are callable by signed-in players; each begins with the access check), 1 intended note (the audit log has no policy on purpose), 1 note about an unused index, and 1 warning about leaked-password protection, which only concerns passwords and is irrelevant once the Email provider is off. |
| Public settings of the login service. | Email on (to be switched off, see 3.3 of the guide), **Google on** (off at 09:51, on at 10:23 Helsinki time), anonymous sign-ins off, phone off, no other provider, sign-ups open. |

What this does **not** show: a complete real Google sign-in inside the game (the first attempt reached Supabase's callback, then went to Supabase's default return address instead of the game; section 3.6 of `docs/LIVE-PROJECT-STATUS.md`), a real return to your published site, Supabase's real account linking, and the settings that are only in the dashboard.

## 6. What still needs attention (most important first)

1. **Run the real-world checklist.** Everything above, except section 5.5, was proven against stand-ins. Do guide Part 6 with your own Google account(s), first on a test Supabase project if you can. Real Supabase and Google may differ from my stand-in in details (error texts, redirect behaviour, how an existing e-mail account is linked).
2. **Two dashboard settings are still open** (they could not be read or changed from here): the Site URL and Redirect URLs, which the first sign-in test showed to be still at their defaults, and, later, the Email provider switch-off. The Google Cloud client and the Google provider are done and worked in that test. The values are in `docs/LIVE-PROJECT-STATUS.md`.
3. **Until the Site URL and Redirect URLs are set, a Google sign-in cannot get back into the game, so nobody can use cloud saves with the new game, and the earlier version cannot sync any more.** The server rule is already live. If v43 is still on your site, its e-mail login can no longer reach the cloud (each device keeps its local progress); upload v44. `supabase/admin/rollback_google_only.sql` undoes the rule if you need the old behaviour back for a while.
4. **Coins live in the save file.** The server limits what an upload can contain (shape, size, hash, range) and flags suspicious jumps, but it cannot know the "true" balance because the game is a single-player game whose save the browser produces. A player who edits their own save can still give themselves coins **in their own account** (they cannot touch anyone else's, the purchase records or the ledger). Before real money is involved, coins from purchases must be credited **only** by a server-side payment webhook through `c2c_admin_record_purchase`, and any competitive or shared feature needs server-checked spending. Do not add a client-side "buy" that credits coins. Real-money purchases are not implemented in this version.
5. **Login tokens sit in the browser's storage** (the supabase-js default). A script injected into the page could read them. The game inserts all user text as text (tested), and the hosting policy blocks outside scripts and outside connections, but the policy must allow inline code because the game is a single inline file. Moving the session into protected (HttpOnly) cookies would need a small server in front of the game; that is not part of this version.
6. **Dashboard-only settings cannot be enforced from code.** The game's self-check can see some (Google, Email provider, other providers, anonymous sign-ins); it cannot see others (rate-limit values, wildcard redirect URLs, Google's publishing status). They are on the checklist, and your care is what makes them true.
7. **The account is only as safe as the Google account behind it.** There is no second factor inside the game (Google's own sign-in security applies). Automatic linking trusts that Google's verified e-mail address belongs to the player. Anyone who loses control of their Google account loses the game account with it, and the game cannot help them get it back.
8. **Players cannot delete their own account in the game.** You can erase one player with `admin/erase_account.sql`. Many privacy laws expect an easy way for players to ask; a self-service delete needs an extra server function with a fresh login check. Not included.
9. **The Google logo.** Google's official logo is something you supply (guide Part 2). Until then the button carries a neutral mark.
10. **Other browsers and devices.** Only Chrome (desktop, software-rendered) was used. Safari, Firefox and phones may differ in how long they keep local data (a guest's progress is only as safe as the device's storage; the account is the safe place, which is why the game offers it) and in how they handle the sign-in redirect. Test on the devices your players use.
11. **A real penetration test** by a third party is the right step before real money flows. This report is not an audit.
12. **Backups and the Free plan.** Make sure you can restore a backup (paid Supabase plans have daily backups; the Free plan does not). The save history inside the game helps with a player's mistakes, not with a lost database. On the Free plan a project that sees little activity for 7 days is also paused until you restore it (`docs/LIVE-PROJECT-STATUS.md` section 5).

---

## 7. Files and how to re-run the tests

| What | Where |
| --- | --- |
| Database tests | `supabase/tests/run_sql_tests.py`, `test_erase_account.py` (need a PostgreSQL 16 server; settings at the top of the file) |
| Browser tests | `tests/browser/` (see `README.txt` there) |
| Results of the final run | `tests/results/sql_results.json`, `erase_results.json`, `e2e_results.json`, `live_project_checks.json` |
| How the game file was built | `source/build_client.py` (v42 file + `source/account.js`; it verifies that nothing else changed), then the settings line with `hosting/set_config.py` and the page title and search description with `hosting/set_seo.py` |
| Is the live server still the tested one? | `supabase/verify/` (read-only check, 9 rows to compare) |
| Undo the Google-only rule | `supabase/admin/rollback_google_only.sql` |
| Change the game file's settings line | `hosting/set_config.py` |
| Change the page title or the search description | `hosting/set_seo.py` |
