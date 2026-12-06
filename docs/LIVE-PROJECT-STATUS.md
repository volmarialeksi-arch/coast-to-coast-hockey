# Your Supabase project: what is installed, what was checked, what is still yours to do

Status on 6 December 2026. Everything on this page was done or read through the Supabase connection in this chat. Nothing here is claimed to be "completely secure".

## 1. The project

| | |
| --- | --- |
| Name, organization | `coast-to-coast-hockey`, in the organization "Coast to Coast Hockey" (Free plan) |
| Project reference | `fnywotjyvklkgvqggsgi` |
| Region, database | US East (N. Virginia), PostgreSQL 17.12 |
| Project address | `https://fnywotjyvklkgvqggsgi.supabase.co` |
| Public key in the game file | `sb_publishable_vgx73368bZ6Y9UVIrkbzbA_yHg3reFx` (public by design; the project also has an older "anon" key, which is not used) |
| Google redirect address (Google Cloud Console, guide Part 3) | `https://fnywotjyvklkgvqggsgi.supabase.co/auth/v1/callback` |

The project was created for this work and was empty: no tables, no players, no functions, no earlier migrations. So there was no existing data to back up or to put at risk, and nothing that existed was changed. No private key (`service_role` or `sb_secret_`) was needed, asked for or written anywhere.

## 2. What was installed

`supabase/01_install.sql` was applied as the migration `c2c_01_install` on 6 December 2026 at 16:49 UTC (18:49 Helsinki time). It is the file in this ZIP, word for word, except that its first line `begin;` and its last line `commit;` were left out (it still runs as one all-or-nothing step).

It created the private schema `c2c` with 7 tables (row level security on every one, no permission for any browser role), the 7 functions the game calls, and the 2 purchase functions that only a server may call. The game file in this ZIP already contains the project address and the public key (set with `hosting/set_config.py`; that is the only change compared with the file sent earlier).

## 3. What was checked on the real project

### 3.1 Is it exactly what was tested? Yes.

A checksum of every object (function code and settings and who may run it; table columns, row level security switch and permissions; constraints; indexes; triggers; policies; the schema's permissions; the starting data row) was computed on the live project and on a PostgreSQL 16 test database built from the same files as the one that ran the 187 database tests. All 73 objects match; so do the 8 group checksums and the total:

| Kind | Objects | Checksum (live = tested) |
| --- | --- | --- |
| constraint | 31 | `a2a949f3436d728fa503a31395f5fb6c` |
| function | 12 | `aaac88b43241649c73e036193c1fdd4a` |
| index | 13 | `1990f4c76ed6faf470bdf5566ccc0149` |
| policy | 6 | `e1cf9bb9211171b5f4cb7f3557aff121` |
| schema | 1 | `77f1b835ae72bb3c2c339dd219b2f485` |
| seed | 1 | `d35bab918ceb42267db65c2a93dda17b` |
| table | 7 | `24c1320ef766f8eac3323f316041acd6` |
| trigger | 2 | `4633ca8453f2c25ce7de45b7770810e3` |
| **TOTAL** | **73** | `28b411a145cf3021dbdba66771ddafe6` |

You can repeat this check at any time: `supabase/verify/README.txt`.

### 3.2 Does it work with the real Supabase pieces? Yes, in a spot check.

The local tests had to imitate Supabase's `auth` schema. So a test ran on the real project, inside one transaction that ended with a deliberate error, so that **everything was rolled back**. It created three fake players (verified, unverified, guest) and their sessions, then tried 30 things. All 30 came out as intended:

- **A verified player (17 checks):** register in the account table; read the policy; first save (revision 1); the same bytes again ("unchanged"); a wrong hash (refused); a wrong shape (refused); a second write within one second (slowed down); a forced save (revision 2, the old version kept in history); negative coins (refused); coins above 2,147,483,647 (refused); an unknown slot (refused); read the saves back (identical); the history list; restore an earlier version (revision 3); restore with an out-of-date revision (conflict, nothing changed); the restored data equals the earlier version.
- **Things that must be refused (8 checks):** a guest (anonymous) session; an unverified email address; a session that no longer exists; the public key without any login; reading, writing and calling the private schema from the browser role; a signed-in player calling a purchase function.
- **Server side (5 checks):** a purchase credited by the service role; the same purchase sent again is recognised as a duplicate; the service role cannot call the player functions; a refund; the player then sees the purchase as refunded and a ledger of +500 and -500.

Afterwards the project held 0 players, 0 sessions and no rows in any `c2c` table except the one starting row. One harmless trace: the number counters of the two log tables moved forward by a few numbers, so the first real log entries will not be numbered 1.

This is a spot check of the parts my local copy had to imitate (`auth.uid()`, `auth.jwt()`, `auth.sessions`, the permissions of the real roles), not a repeat of all 187 database tests.

### 3.3 Who can do what (read from the live permission tables)

- The public key without a login (`anon`) can run none of the 9 game functions.
- A signed-in player (`authenticated`) can run exactly the 7 player functions, and none of the 2 purchase functions.
- The server-side key (`service_role`) can run exactly the 2 purchase functions, and none of the player functions.
- None of the three browser or server roles has any permission in the `c2c` schema: no use of the schema, no table privilege of any kind. Row level security is on for all 7 tables anyway.
- The `public` schema contains no tables or views at all, so nothing else is exposed.

### 3.4 Supabase's own checker (security and performance advisor)

- 7 warnings, "signed-in users can execute a SECURITY DEFINER function". **Intended.** They are the 7 functions the game calls. Each starts by calling `c2c.require_player()`, which refuses guests, unverified addresses, ended sessions and locked accounts. The public key cannot call them at all (checked above).
- 1 note, "row level security on, no policy" on `c2c.audit_log`. **Intended.** Nobody but the database owner may read the audit log.
- 4 notes, "unused index". The tables are new; there has been no traffic yet.

### 3.5 What the project's public settings page reports

Read from the project's public settings address (6 December 2026):

| Setting | Value |
| --- | --- |
| Email sign-in | on |
| Confirm email (auto-confirm) | confirmation **required** |
| Anonymous sign-ins | **off** |
| Phone sign-in | off |
| Google | **off** (not set up yet) |
| Every other provider (GitHub, Apple, and so on) | off |
| New sign-ups | allowed |
| SAML single sign-on | off |

That page does not show the minimum password length, CAPTCHA, SMTP, templates, redirect URLs or the exposed schemas. Those could not be read from here.

## 4. What is still yours to do

The connection can read and change the database, but it has no tool for the Authentication settings, Google, email or CAPTCHA. These need you in the dashboard (`https://supabase.com/dashboard/project/fnywotjyvklkgvqggsgi`). The row numbers are those of the table in `docs/SETUP-GUIDE.md` Part 2.

| Row | Setting | State now | What to do |
| --- | --- | --- | --- |
| 3, 4, 8, 9, 11, 12 | Email on, Confirm email, sign-ups, anonymous off, phone off, other providers off | Already right (read above) | Nothing. Look again after your other changes. |
| 22 | Public key only in the game | Done | Nothing. |
| 1, 2 | Site URL and Redirect URLs ([Authentication > URL Configuration](https://supabase.com/dashboard/project/fnywotjyvklkgvqggsgi/auth/url-configuration)) | Not readable from here; a new project starts with Supabase's defaults | Set them to your exact game address once you know it. No `**`. |
| 5, 6 | Secure email change on; minimum password length 10 ([Sign In / Providers](https://supabase.com/dashboard/project/fnywotjyvklkgvqggsgi/auth/providers)) | Not readable. New projects usually start with a lower length. | Set 10. |
| 13 | Google | **Off** | Guide Part 3 (Google Cloud Console, then the Google provider in Supabase). Do not call it working until Part 6 item 7 passed. |
| 14 | CAPTCHA (Attack Protection) | Not readable | Switch it on; put the site key in the game file (command below) and re-run `hosting/make_hosting_files.py` with `--captcha`. |
| 15, 17, 21 | Rate limits, refresh token reuse detection, OTP expiry ([Rate Limits](https://supabase.com/dashboard/project/fnywotjyvklkgvqggsgi/auth/rate-limits)) | Not readable | Keep the defaults or tighten. |
| 18, 19 | Custom SMTP ([SMTP settings](https://supabase.com/dashboard/project/fnywotjyvklkgvqggsgi/auth/smtp)) and SPF, DKIM, DMARC | Not set | **Required for real players.** Until then Supabase's built-in sender only delivers to people in your own Supabase team, a couple of mails an hour. |
| 20 | The three email templates ([Templates](https://supabase.com/dashboard/project/fnywotjyvklkgvqggsgi/auth/templates)) | Not set | Paste the three files from `supabase/email-templates/`. |
| (Data API) | Exposed schemas | Not readable by SQL | Project Settings > Data API: `public` only. Even if `c2c` were listed, no role has any permission in it (3.3), so it is not a hole, but keep it unlisted. |

Then:

1. **Host the game over https** (guide Part 5). The header files in `hosting/` are already made for your project address. If you use CAPTCHA, re-run `python3 hosting/make_hosting_files.py --supabase-url https://fnywotjyvklkgvqggsgi.supabase.co --captcha turnstile`.
2. **Tell the game its own address** (it is empty now, and the self-check warns about it):
   `python3 hosting/set_config.py coast-to-coast-hockey_43.html --site-url https://play.example.com --out index.html`
   Add the same address to the Redirect URLs (row 2).
3. **Run guide Part 6** with a few real test accounts. This is the first time real sign-up, real email and real Google are tried.

## 5. Free plan facts that matter for a live game

From Supabase's documentation (checked 6 December 2026): the Free plan pauses a project that shows little activity over 7 days (a paused project can be restored from the dashboard for 90 days; projects on a paid plan are not paused for inactivity), and Free plan projects have no downloadable database backups. While a project is paused, nobody can log in or load a cloud save. For a game with real players, a paid plan (or at least a regular export of the data) is worth considering. With a custom SMTP service, Supabase's default limit is 30 new users per hour (it can be changed under Rate Limits).
