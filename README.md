# Coast to Coast Hockey v43: login, accounts and protected cloud saves

This ZIP contains the game with the new account system, the server files for Supabase, the setup guide, the security report, and the tests that were run.

## What changed in the game

The game file is `coast-to-coast-hockey_43.html`. Compared with v42, four places in the file changed:

1. the small `<script id="c2c-config">` settings line at the top (new settings, version `v43`, with the **public address and public key of your Supabase project** filled in; nothing private),
2. the `<script id="c2c-account">` block (the accounts, cloud-save and save-protection layer, extended and hardened),
3. the page `<title>` at the top of the file, and
4. the `<meta name="description">` line right below it. Items 3 and 4 were updated on 6 December 2026 for search engines (see "Page title and search description" below). They were changed in place; there is still exactly one of each.

Every other byte of the 37 MB game is identical to v42 (the build script checks this, and `hosting/set_seo.py` checks it again for the two head lines). Compared with the first v43 file sent (no address or key in the settings line, and the old title and description), the differences are the settings line and those two head lines.

**Players get exactly three ways in:**

1. **Continue with Google** (real Google sign-in through Supabase Auth, nothing simulated)
2. **Email and password** (Create Account, Log In, Forgot Password, email verification)
3. **Continue as Guest** (plays on the device, can be moved into an account later)

There is no Apple, Facebook, Microsoft or any other login in the code.

## Where things stand

- **Your Supabase project exists and the game server is installed and checked** (`docs/LIVE-PROJECT-STATUS.md`). Project `fnywotjyvklkgvqggsgi`; the save server was installed on 6 December 2026 and is identical to the tested copy (73 of 73 objects); a rolled-back spot check on the real project passed (30 of 30).
- **The game file is connected to it.** It contains the project's public address and public key, nothing private. If Supabase cannot be reached, the game still starts and plays as a guest.
- **It is not ready for real players yet.** The Supabase dashboard settings (custom email, the email templates, password length, CAPTCHA, redirect addresses) and Google sign-in are yours to do; the connection used here cannot change them. The list with your exact values is in section 4 of `docs/LIVE-PROJECT-STATUS.md`.
- **Google sign-in is not claimed to work** until you have configured Google Cloud and Supabase and passed the test in Part 6 of the guide. Until then the Google button stays disabled and says why.

## Page title and search description

What Google and the browser tab show for the game (both are in the `<head>` at the top of the file; nothing else about the page or the game changed):

- **Title** (40 characters): `Coast to Coast Hockey | Free Hockey Game`
- **Description** (153 characters, inside the ~155-160 characters Google normally shows): `Play Coast to Coast Hockey for free! AI opponents, multiplayer vs friends and Career Mode on mobile and desktop. PlayStation and Xbox controller support.`

Before: title `Coast to Coast Hockey`; description `A 5-on-5 ice hockey game with physics-driven skating, puck and sticks, AI teams, goalies and on-ice officials.` To change them again without opening the 37 MB file: `python3 hosting/set_seo.py coast-to-coast-hockey_43.html --show` (and `--title "..." --description "..." --out index.html`). Google may still choose to show different text for some searches; it decides that itself.

## Start here

| Step | File |
| --- | --- |
| 1. See what is installed in your Supabase project, what was checked, and your exact to-do list | `docs/LIVE-PROJECT-STATUS.md` |
| 2. Do the rest of the setup: Supabase dashboard settings, Google, hosting, tests | `docs/SETUP-GUIDE.md` (Parts 2, 3, 5, 6) |
| 3. Read what was built, what is protected, what was tested and what was **not** | `docs/SECURITY-REPORT.md` |

## What is in the ZIP

```
coast-to-coast-hockey_43.html      the game (also sent as a separate file)
README.md                          this file
docs/
  LIVE-PROJECT-STATUS.md           your Supabase project: what was installed, what was checked, what is still yours to do
  SETUP-GUIDE.md                   step by step: Supabase, Google Cloud Console, game file, hosting, tests, operations
  SECURITY-REPORT.md               implemented, protections, tests passed and their limits, open items
supabase/
  00_audit_readonly.sql            read-only security audit of a project (changes nothing); use it on any project that already holds data
  01_install.sql                   the private game schema + the 7 functions the game calls (refuses to replace an existing server); already installed in your project
  02_hardening.sql                 for a project that already has game tables: removes browser privileges, turns RLS on, changes no data
  03_optional_password_attempt_hook.sql   login-attempt limiter (Supabase Teams / Enterprise plans only)
  email-templates/                 confirm-signup, reset-password, change-email (include the 6-digit code)
  admin/erase_account.sql          erase one player on request (dry run first; protects purchase records)
  verify/                          read-only check that the server part in your project is still exactly the tested one (9 rows to compare)
  tests/                           the database tests (run_sql_tests.py, test_erase_account.py) and their results
hosting/
  make_hosting_files.py            writes the security-header files with your addresses
  set_config.py                    changes the game file's settings line (siteUrl, CAPTCHA, ...) without opening the 37 MB file
  set_seo.py                       changes the page title and the search description (the two tags near the top) the same way
  _headers, vercel.json, nginx-snippet.conf    the generated examples (already made for your project address)
tests/
  browser/                         the browser tests: a stand-in Supabase server, test pages, the test scripts
  results/                         the result files of the final run (JSON)
source/
  account.js                       the readable source of the account layer
  build_client.py                  how the HTML file was assembled from v42 + account.js (then set_config.py and set_seo.py were applied)
```

## What was tested, in one paragraph

A real PostgreSQL 16 database was loaded with the server files and attacked with SQL tests (see the numbers in the security report). A real Chrome browser then ran the game (a small test page and the real 37 MB file) against a stand-in for the Supabase login API that talks to that real database, covering sign-up, email verification, login, password reset, Google (against a fake Google page), sign-out, refreshed and revoked sessions, a second device, guest to account moves, other players' data, tampered coins and purchases, repeated wrong passwords, and network failures. The same server files were then installed on your real Supabase project and spot-checked there (`docs/LIVE-PROJECT-STATUS.md`). **Not tested: sign-up and login against the real Supabase login service, the real Google sign-in, real emails, the real CAPTCHA, and browsers other than Chrome.** The guide's Part 6 is the checklist for that; please run it before real players arrive.

Nothing here is claimed to be completely secure or impossible to hack.

## Re-running the tests

You need Python 3, PostgreSQL 16 and (for the browser tests) Playwright with Chrome. Details are in `tests/browser/README.txt` and the header of `supabase/tests/run_sql_tests.py`.
