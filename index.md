# Coast to Coast Hockey v44: Google-only login and protected cloud saves

This ZIP contains the game with Google as its only account login, the server files for Supabase, the setup guide, the security report, and the tests that were run.

## What changed in the game

The game file is `coast-to-coast-hockey_44.html`. Compared with v42, four places in the file are different (v43 had the same four):

1. the small `<script id="c2c-config">` settings line at the top (version `v44`, with the **public address and public key of your Supabase project**; nothing private),
2. the `<script id="c2c-account">` block (the account, cloud-save and save-protection layer; this is where e-mail and password login was removed and Google-only login was built),
3. the page `<title>`, and
4. the `<meta name="description">` line right below it (3 and 4 are the search-engine texts from 6 December 2026; unchanged in v44).

Every other byte of the 37 MB game is identical to v42. The build script checks this, and `hosting/set_seo.py` checks it again for the two head lines.

**Players get exactly two ways in:**

1. **Continue with Google** (Supabase Auth, Google provider, PKCE flow)
2. **Continue as Guest** (plays on the device; can be moved into a Google account later, nothing is lost)

There is no e-mail and password login, no Create Account, no Forgot Password, and no Apple, Facebook, Microsoft or other login anywhere in the code. The game's own save system is the one that syncs; there is no second one.

## Where things stand (7 December 2026)

- **The save server in your Supabase project enforces "Google only".** Migration `c2c_02_google_only` was applied on 7 December 2026 (09:07 Helsinki time). It changed exactly one private function. An account without a linked Google login can no longer use cloud saves, even if someone calls your Supabase login service directly with the public key. Checked on the live project: all 9 checksums equal the tested copy; a smoke test that rolled itself back behaved as intended (`docs/LIVE-PROJECT-STATUS.md`).
- **Your one existing player's data was not touched.** One player (e-mail account) had used the project. Their 4 saves (including a profile with 86,386 coins) and 2 history rows are unchanged: the checksum of the 4 save rows, read again at the final check (7 December, about 10:40 Helsinki time), is exactly the one I took before the Google-only rule was installed. Nothing was deleted, reset or renamed; the player id is unchanged.
- **The game file is connected** to your project (public address and public key only).
- **Google is switched on now, and your first test got as far as Supabase, but not back into the game.** While I was finishing, Google was switched on in your Supabase dashboard (the project's public settings said "off" at 09:51 and "on" at 10:23 Helsinki time), and at 09:58 someone pressed Continue with Google on `https://coast-to-coast-hockey.com/`. Your project's log shows that Google accepted the sign-in and that Supabase created a user whose only login is Google, so your Google Cloud client and the Client ID and secret in Supabase work. But no session was issued afterwards. For every request, the log shows Supabase falling back to its default Site URL `http://localhost:3000`, which is what it does when the page's address is not on the **Redirect URLs** list. The player was most likely sent to `localhost:3000` instead of back to the game. I cannot read those two settings from here, so this is my reading of the log; the fix is to-do step 3 below (details: `docs/LIVE-PROJECT-STATUS.md` section 3.6).
- **A complete real sign-in (return to the game, session, first cloud save) has still not been seen.** I could not do one from here, so I cannot say it works. Part 6 of the setup guide is the checklist for that, and it comes before you tell players. The first test left one extra user in Authentication > Users (Google only, no game account, no saves). It is harmless; delete it if you like.

### Heads-up about the earlier version (v43)

The Google-only rule is already live on the server. If v43 is still on your website (the log suggests it is), its e-mail login can no longer use cloud saves: it may keep asking to sign in again, but each device keeps its local progress. Upload v44 to fix that.

## Your to-do list (about 30 minutes; click by click in `docs/SETUP-GUIDE.md`)

| # | Where | What |
| --- | --- | --- |
| 1 | Google Cloud Console | **Done, and it worked in the 09:58 test.** For the record: OAuth client of type **Web application**; authorized redirect URI `https://fnywotjyvklkgvqggsgi.supabase.co/auth/v1/callback`; authorized JavaScript origin = the address where the game is hosted; scopes `openid`, email, profile only; app published (while it is in "Testing", only the test users you list can sign in). |
| 2 | Supabase > Authentication > Sign In / Providers > Google | **Done** (Supabase reports Google as on, and its callback worked with your Client ID and secret). The secret stays only here. Check that "Skip nonce checks" is OFF. |
| 3 | Supabase > Authentication > URL Configuration | **Do this first. It is not done yet, as far as the log shows.** **Site URL** = `https://coast-to-coast-hockey.com`. **Redirect URLs** = `https://coast-to-coast-hockey.com/` (add `https://www.coast-to-coast-hockey.com/` too if players can open that). These are the addresses seen in your log; use the real ones if they differ. The game sends the player back to the exact page it started from; a bare `*` is never right; no `localhost` on the live project. |
| 4 | Your web host | Upload `coast-to-coast-hockey_44.html` (as `index.html`) over **https**; use the header files in `hosting/`. |
| 5 | Your computer | `python3 hosting/set_config.py coast-to-coast-hockey_44.html --site-url https://coast-to-coast-hockey.com --out index.html` (tells the game its own address; recommended as an extra guard, the game also works without it if step 3 is right). |
| 6 | The browser, with your own Google account | Run Part 6 of the guide (10 checks). Then, and only then, tell players Google login works. |
| 7 | Supabase > Authentication > Providers > Email | Switch **OFF**, but only after your existing e-mail player has signed in once with Google (see below). |

### Your existing e-mail player

The server refuses them until they sign in with Google once. Their address is a Gmail address (I looked at the domain only). If they press Continue with Google and choose **the Google account with that exact address**, Supabase links the Google login to the existing account (documented Supabase behaviour; **not yet seen on your project**), and the same account, with all its cloud progress, simply continues; the number of users in the dashboard does not grow. If they choose a different Google account, a second user appears instead. That is what the 09:58 test did: it used a different Gmail address, so Supabase created a new user, which is correct for two different addresses. In that case the game treats the progress on that device like guest progress and asks before bringing it along; the old cloud copy stays where it is (nothing is deleted or merged by itself). If you would rather have the old progress under another Google account, moving it is a small database job that has to be prepared as a dry run, with a backup first; it is not part of this package. Step 7 should wait until this player has been through step 6.

### About the Google logo

The button uses Google's published layout (white button, "Continue with Google") with a neutral mark. I did not draw Google's logo myself. To show Google's official logo, download the official sign-in button assets from Google's branding guidelines, put the file next to the game and set it with `python3 hosting/set_config.py … --set 'googleLogoUrl="google-g.svg"'` (guide Part 4). If the file is missing or the address is unsafe, the game falls back to the neutral mark.

## Page title and search description

Unchanged from the 6 December update (both are in the `<head>`):

- **Title** (40 characters): `Coast to Coast Hockey | Free Hockey Game`
- **Description** (153 characters): `Play Coast to Coast Hockey for free! AI opponents, multiplayer vs friends and Career Mode on mobile and desktop. PlayStation and Xbox controller support.`

To change them without opening the 37 MB file: `python3 hosting/set_seo.py coast-to-coast-hockey_44.html --show` (and `--title "..." --description "..." --out index.html`).

## Start here

| Step | File |
| --- | --- |
| 1. See what is installed in your Supabase project, what was checked, and what is left to you | `docs/LIVE-PROJECT-STATUS.md` |
| 2. Do the setup: Google Cloud, Supabase dashboard, hosting, the 10 checks | `docs/SETUP-GUIDE.md` |
| 3. Read what was built, what is protected, what was tested and what was **not** | `docs/SECURITY-REPORT.md` |

## What is in the ZIP

```
coast-to-coast-hockey_44.html      the game (also sent as a separate file)
README.md                          this file
docs/
  LIVE-PROJECT-STATUS.md           your Supabase project: what is installed, what was checked, what is still yours to do
  SETUP-GUIDE.md                   step by step: Google Cloud Console, Supabase, game file, hosting, tests, operations
  SECURITY-REPORT.md               implemented, protections, tests passed and their limits, open items
supabase/
  00_audit_readonly.sql            read-only security audit of a project (changes nothing)
  01_install.sql                   the private game schema + the 7 functions the game calls (already installed in your project)
  02_hardening.sql                 for a project that already has game tables: removes browser privileges, turns RLS on, changes no data
  03_google_only.sql               the "Google only" rule for the save server (already installed in your project)
  admin/erase_account.sql          erase one player on request (dry run first; protects purchase records)
  admin/rollback_google_only.sql   undo 03_google_only.sql (puts the previous helper back; changes no data)
  verify/                          read-only check that the server part in your project is still exactly the tested one (9 rows to compare)
  tests/                           the database tests (run_sql_tests.py, test_erase_account.py)
hosting/
  make_hosting_files.py            writes the security-header files with your addresses
  set_config.py                    changes the game file's settings line (siteUrl, googleLogoUrl, ...) without opening the 37 MB file
  set_seo.py                       changes the page title and the search description the same way
  _headers, vercel.json, nginx-snippet.conf    the generated examples (already made for your project address)
tests/
  browser/                         the browser tests: a stand-in Supabase server, test pages, the test scripts
  results/                         the result files of the final run (JSON)
source/
  account.js                       the readable source of the account layer
  build_client.py                  how the HTML file was assembled from v42 + account.js
```

## What was tested, in one paragraph

A real PostgreSQL 16 database was loaded with the server files and attacked with SQL tests (numbers in the security report). A real Chrome browser then ran the game (a small test page and the real 37 MB file) against a stand-in for the Supabase login service that talks to that real database, with a fake Google page. It covered a new player, an existing player, returning later, a second device, guest progress moved into a Google account, existing cloud progress loading, sign-out and back in, another player's data, tampered coins and purchases, an old e-mail account, and network failures. The same server rule was then installed on your real Supabase project and spot-checked there (`docs/LIVE-PROJECT-STATUS.md`). **Not tested: a complete real Google sign-in inside the game (the first attempt reached Supabase's callback but never got back to the game), a real PKCE round trip on your published site, Supabase's real account linking, and browsers other than Chrome.** Part 6 of the guide is the checklist for that; please run it before real players arrive.

Nothing here is claimed to be completely secure or impossible to hack.

## Re-running the tests

You need Python 3, PostgreSQL 16 and (for the browser tests) Playwright with Chrome. Details are in `tests/browser/README.txt` and the header of `supabase/tests/run_sql_tests.py`.
