# Your Supabase project: what is installed, what was checked, what is still yours to do

Status on 7 December 2026. Everything on this page was done or read through the Supabase connection in this chat. The project was read once more at about 10:40 Helsinki time (08:40 UTC), just before delivery; section 3.6 shows what changed in the project while I was finishing. Nothing here is claimed to be "completely secure".

## 1. The project

| | |
| --- | --- |
| Name, organization | `coast-to-coast-hockey`, in the organization "Coast to Coast Hockey" (Free plan) |
| Project reference | `fnywotjyvklkgvqggsgi` |
| Region, database | US East (N. Virginia), PostgreSQL 17.12 |
| Project address | `https://fnywotjyvklkgvqggsgi.supabase.co` |
| Public key in the game file | `sb_publishable_vgx73368bZ6Y9UVIrkbzbA_yHg3reFx` (public by design; the project also has an older "anon" key, which is not used) |
| Google redirect address (Google Cloud Console, guide Part 2) | `https://fnywotjyvklkgvqggsgi.supabase.co/auth/v1/callback` |

No private key (`service_role` or `sb_secret_`) was needed, asked for or written anywhere.

## 2. What is installed

| When (UTC) | Migration | What it is | What it changed |
| --- | --- | --- | --- |
| 6 December 2026, 16:49 | `c2c_01_install` | `supabase/01_install.sql` word for word, except that its first line `begin;` and last line `commit;` were left out (it still runs as one all-or-nothing step). | Created the private schema `c2c` with 7 tables (row level security on every one, no permission for any browser role), the 7 functions the game calls, and the 2 purchase functions that only a server may call. The project was empty at that time. |
| 7 December 2026, 07:07 (09:07 Helsinki time) | `c2c_02_google_only` | `supabase/03_google_only.sql` | Replaced exactly one private function, `c2c.require_player()`, so that an account needs a linked Google login to use cloud saves. No table, row, policy or permission was touched. Undo: `supabase/admin/rollback_google_only.sql`. |

The game file in this ZIP already contains the project address and the public key (set with `hosting/set_config.py`).

### Your existing player

Since the install, one player has used the project (an account made with e-mail and password, from the earlier game version). Their data was only ever counted and fingerprinted, never changed:

| | |
| --- | --- |
| Accounts / save rows / history rows | 1 / 4 (`career` revision 1, `extras` revision 2, `profile` revision 8 with 86,386 coins, `settings` revision 1) / 2 (`profile` and `extras`, revision 1 each, saved 6 December 17:39 UTC) |
| Purchases, coin-ledger rows, audit-log rows | 0 / 0 / 0 |
| Last upload | 6 December 2026, 17:41:43 UTC (nothing has been written since) |
| Checksum of the 4 save rows (md5, read as the database owner) | `d2109463b2bd683cf906d3370cf6130c` |
| Checksum of the 2 history rows (value at the final read) | `4defc521b522c327d763a3ee3ac78994` |
| Each stored save equals its own stored SHA-256 | yes, 4 of 4 |

The checksum of the 4 save rows has the same value at every reading: before the rule was installed, after it, after the smoke test in 3.2, and again at the final read on 7 December at about 10:40 Helsinki time. These are the two expressions, which you can run yourself in the SQL Editor:

```sql
select md5(string_agg(user_id || ':' || slot || ':' || revision || ':' || data, '|' order by slot)) from c2c.save_slots;
select md5(string_agg(user_id || ':' || slot || ':' || revision || ':' || data, '|' order by id)) from c2c.save_history;
```

The history checksum is the value at the final read. My earlier history checksum came from a query I did not keep, so I do not claim a match for it; for the history I compared the number of rows (2), their revisions and their save times with my earlier notes, and all are unchanged.

This player has no Google login yet, so the server refuses them for now (see section 4, step 6, and guide Part 3.3). **Nothing of theirs was deleted, reset, renamed or re-numbered.**

## 3. What was checked on the real project (7 December 2026)

### 3.1 Is it exactly what was tested? Yes.

A checksum of every object (function code and settings and who may run it; table columns, row level security switch and permissions; constraints; indexes; triggers; policies; the schema's permissions; the starting data row) was computed on the live project and compared with a PostgreSQL 16 test database built from the same files (`01_install.sql` followed by `03_google_only.sql`). All 73 objects match; so do the 8 group checksums and the total:

| Kind | Objects | Checksum (live = tested) |
| --- | --- | --- |
| constraint | 31 | `a2a949f3436d728fa503a31395f5fb6c` |
| function | 12 | `181100e3383f2a23a7f98c45cba003d9` |
| index | 13 | `1990f4c76ed6faf470bdf5566ccc0149` |
| policy | 6 | `e1cf9bb9211171b5f4cb7f3557aff121` |
| schema | 1 | `77f1b835ae72bb3c2c339dd219b2f485` |
| seed | 1 | `d35bab918ceb42267db65c2a93dda17b` |
| table | 7 | `24c1320ef766f8eac3323f316041acd6` |
| trigger | 2 | `4633ca8453f2c25ce7de45b7770810e3` |
| **TOTAL** | **73** | `68d678cc5fe1c37228be6e972aa780f3` |

Only one object differs between this and the 6 December state (function checksum `aaac88b4…`, total `28b411a1…`): the function `c2c.require_player()`. You can repeat the check at any time: `supabase/verify/README.txt`.

### 3.2 Does the Google-only rule work with the real Supabase pieces? Yes, in a spot check.

The local tests had to imitate Supabase's `auth` schema. So a test ran on the real project, inside one transaction that ended with a deliberate error, so that **everything was rolled back**. It created three throw-away accounts (one with a Google login, one with only an e-mail login, one guest session) with sessions, and had each try all 7 player functions as the database's `authenticated` role with a signed-in token, the way the Data API does. It also checked your existing player before and after a throw-away Google login was linked to them. All 26 observations came out as intended:

- **Google account (7):** all 7 player functions allowed.
- **E-mail-only account (7):** all 7 refused with `not signed in: Google login required` and the hint `google_required` (the game recognises that hint).
- **Guest session (7):** all 7 refused with `guest sessions cannot use cloud saves`.
- **Your existing player, before Google (1):** refused with the same `google_required` hint, data untouched.
- **Your existing player, with a Google login linked (1):** the 4 save rows come back identical to the 4 rows read directly.
- **The helper function (3):** callable by none of `anon`, `authenticated` and `service_role`.

Afterwards nothing was left behind: the user, identity, session, account, save and history counts and both checksums above are unchanged (the number counters of the log tables may have moved forward by a few numbers, which is harmless). On 6 December the install itself was spot-checked the same way with 30 checks (a verified player saving, reading and restoring; refusals for guests, unverified addresses, ended sessions and key-only callers; purchase and refund by the service role); the results are in `tests/results/live_project_checks.json`.

This is a spot check of the parts my local copy had to imitate (`auth.uid()`, `auth.jwt()`, `auth.sessions`, `auth.identities`, the permissions of the real roles), not a repeat of all the database tests.

### 3.3 Who can do what (read from the live permission tables on 6 December; the 7 December change touched none of them)

- The public key without a login (`anon`) can run none of the 9 game functions.
- A signed-in player (`authenticated`) can run exactly the 7 player functions, and none of the 2 purchase functions.
- The server-side key (`service_role`) can run exactly the 2 purchase functions, and none of the player functions.
- None of the three roles has any permission in the `c2c` schema: no use of the schema, no table privilege of any kind. Row level security is on for all 7 tables anyway.
- The `public` schema contains no tables or views at all, so nothing else is exposed.

### 3.4 Supabase's own checker (security and performance advisor, 7 December 2026)

- 7 warnings, "signed-in users can execute a SECURITY DEFINER function". **Intended.** They are the 7 functions the game calls. Each starts by calling `c2c.require_player()`, which refuses guests, unverified addresses, ended sessions, locked accounts and now accounts without a Google login. The public key cannot call them at all.
- 1 note, "row level security on, no policy" on `c2c.audit_log`. **Intended.** Nobody but the database owner may read the audit log.
- 1 warning, "leaked password protection disabled". It concerns passwords only; it stops mattering once the Email provider is switched off.
- 1 note, "unused index" on `c2c.audit_log`. The table has had no traffic.

### 3.5 What the project's public settings page reports

Read from the project's public settings address on 7 December 2026 (at 10:23 Helsinki time, 08:23 UTC; at 09:51 Google was still off):

| Setting | Value |
| --- | --- |
| Email sign-in | **on** (to be switched off after your existing player has signed in with Google; section 4, step 7) |
| Confirm email (auto-confirm) | confirmation required |
| Anonymous sign-ins | **off** |
| Phone sign-in | off |
| Google | **on** (switched on between 09:51 and 09:58; section 3.6) |
| Every other provider (GitHub, Apple, and so on) | off |
| New sign-ups | allowed |
| SAML single sign-on, passkeys | off |

That page does not show the Site URL, the Redirect URLs, rate limits, session settings or the exposed schemas. Those could not be read from here. (3.6 explains what the log says about the first two.)

### 3.6 Your first Google sign-in (7 December, 09:58 to 09:59 Helsinki time)

While I was finishing, the project's logs (read only, through the same connection) recorded the first Google sign-in attempt after Google had been switched on (before 09:58:38 Google was off, so no earlier attempt could have reached it). It is the nearest thing to a real test that I have, and it shows both what works and what is missing. Times are Helsinki time. The Google account's address is not repeated here.

| Time | What the log shows | What it tells us |
| --- | --- | --- |
| 09:58:38 | The login service reloaded its settings. | Google was switched on in the dashboard (my settings read at 09:51 still said off). |
| 09:58:57 | A page on `https://coast-to-coast-hockey.com/` asked the project for its public settings. | The page saw that Google is on. |
| 09:58:59 | The same page started the sign-in: `/auth/v1/authorize?provider=google` with a PKCE challenge, `prompt=select_account` and `redirect_to=https://coast-to-coast-hockey.com/`. Answer: redirect to Google. | The button and the PKCE start work. |
| 09:59:06 | Google sent the player back to the project's `/auth/v1/callback` with a code. The login service created a new user whose only login is Google (issuer `accounts.google.com`, address verified) and answered with a redirect. | **Steps 1 and 2 of section 4 are right:** your Google client, its redirect address, the Client ID and the Client secret all work. |
| after that | No request for a session (`/token`) followed. The new user has no sign-in time, no session, no game account and no saves. | The player never got back into the game. |

**Why the player did not get back.** For every one of these requests, and for my own settings read at 10:23, the login service logged `http://localhost:3000` as the return address. Supabase does that when the address that was asked for (here `https://coast-to-coast-hockey.com/`) is not on the **Redirect URLs** list: it falls back to the **Site URL**, which on a new project is the default `http://localhost:3000`. So, as far as I can read the log, both settings of section 4, step 3 were still at their defaults, and the browser was sent to `localhost:3000` on the player's own computer (usually "refused to connect"). I cannot read those two settings, so this is an inference from the log; opening Authentication > URL Configuration confirms it in seconds.

**What this does not show.** A sign-in that completes inside the game (return, session, first cloud save). That is still untested on your real project. The first test used a Gmail address that is not the one of your existing e-mail player, so Supabase created a second user instead of linking; that is correct for two different addresses and says nothing about linking (guide 3.3).

**What it left behind.** One new user in Authentication > Users (Google only). No game account, no save row, no purchase; nothing of your existing player was touched (section 2: the checksum is unchanged). It is harmless. Delete it in the dashboard if you do not want it, or keep it: that Google account will simply be a normal player later.

## 4. What is still yours to do

The connection can read and change the database, but it has no tool for the Authentication settings or for Google. These need you in two dashboards. Click by click: `docs/SETUP-GUIDE.md` Parts 2 and 3.

| # | Where | What |
| --- | --- | --- |
| 1 | [Google Cloud Console](https://console.cloud.google.com/) > Google Auth Platform | **Done; it worked in the 09:58 test (3.6).** For the record: OAuth client (Web application). Authorized redirect URI: `https://fnywotjyvklkgvqggsgi.supabase.co/auth/v1/callback`. Authorized JavaScript origin: your game's address. Scopes: `openid`, e-mail, profile only. App published. |
| 2 | [Supabase > Authentication > Sign In / Providers > Google](https://supabase.com/dashboard/project/fnywotjyvklkgvqggsgi/auth/providers) | **Done.** ON, with Client ID and Client Secret. |
| 3 | [Supabase > Authentication > URL Configuration](https://supabase.com/dashboard/project/fnywotjyvklkgvqggsgi/auth/url-configuration) | **Do this first; not done yet as far as the log shows (3.6).** Site URL = `https://coast-to-coast-hockey.com`. Redirect URLs = `https://coast-to-coast-hockey.com/` (and `https://www.coast-to-coast-hockey.com/` if players can open it). No `localhost` on the live project. Not readable from here. |
| 4 | Your web host | Upload `coast-to-coast-hockey_44.html` as `index.html` over https, with the header files in `hosting/`. |
| 5 | Your computer | `python3 hosting/set_config.py coast-to-coast-hockey_44.html --site-url https://coast-to-coast-hockey.com --out index.html` (recommended extra guard; the game also works without it if step 3 is right) |
| 6 | The game, with your own Google account | Run guide Part 6. Include your existing e-mail player: they sign in with Google once (the same address as their e-mail address). In [Authentication > Users](https://supabase.com/dashboard/project/fnywotjyvklkgvqggsgi/auth/users) the number of users should stay at 2 (your e-mail player and the Google-only user from the first test) and your e-mail player should list both Email and Google. |
| 7 | [Supabase > Authentication > Sign In / Providers > Email](https://supabase.com/dashboard/project/fnywotjyvklkgvqggsgi/auth/providers) | Switch OFF, **after step 6**. |
| 8 | Project Settings > Data API | Exposed schemas: `public` only (not readable from here). Even if `c2c` were listed, no role has any permission in it (3.3), so it is not a hole, but keep it unlisted. |

Until step 3 is done, a Google sign-in cannot find its way back into the game (3.6), guests play as before, and nobody can use cloud saves with the new game.

## 5. Free plan facts that matter for a live game

From Supabase's documentation (checked 6 December 2026): the Free plan pauses a project that shows little activity over 7 days (a paused project can be restored from the dashboard for 90 days; projects on a paid plan are not paused for inactivity), and Free plan projects have no downloadable database backups. While a project is paused, nobody can log in or load a cloud save. For a game with real players, a paid plan (or at least a regular export of the data) is worth considering. Google's consent page shows your project's address unless you add a Supabase custom domain (a paid add-on).
