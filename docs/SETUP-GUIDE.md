# Coast to Coast Hockey v43: accounts and cloud saves, setup guide

For the owner of the game. No coding. Every step says where to click and what to type.

**How long:** about 1 to 2 hours the first time.
**What you need:**

1. A Supabase project. **One has already been created and set up for you** (`fnywotjyvklkgvqggsgi`; see `docs/LIVE-PROJECT-STATUS.md`). The free plan is enough to test; see "Plans" in Part 2, and section 5 of that status page, for what a paid plan adds.
2. A Google account to use the Google Cloud Console.
3. A web address that starts with `https://` where the game is hosted (Netlify, Cloudflare Pages, Vercel or similar).
4. An email sending service (SMTP) for the sign-up and password-reset emails. Supabase's built-in sender is for testing only.

---

## Part 0. Read this first

**Where you are.** Parts 1 and 4 are already done for your project: the save server is installed and checked, and the game file holds your project's address and public key (see `docs/LIVE-PROJECT-STATUS.md`). Parts 2 and 3 are dashboard settings that only you can make. Parts 5 and 6 are hosting and testing. Until the dashboard settings are done, confirmation emails cannot reach real players and the Google button stays greyed out. If Supabase cannot be reached, the game still starts and plays as a guest.

**There are exactly three ways to get into the game, and nothing else:**

| Method | What it is |
| --- | --- |
| Continue with Google | The real Google sign-in, run by Supabase Auth. Works only after Part 3 is done and tested. |
| Email and password | Create Account / Log In / Forgot Password. Email must be verified. |
| Continue as Guest | Plays on this device only. Can be moved into an account later. |

There is no Apple, Facebook, Microsoft or other provider anywhere in the code. If someone switches one on in Supabase, the game's self-check shows a red FAIL (see Part 6).

**Do not tell players Google login works until you have finished Part 3 and passed the Google test in Part 6.** Until then the Google button stays greyed out with a note, on purpose.

**What was and was not tested.** The save server was installed on your real Supabase project and spot-checked there (`docs/LIVE-PROJECT-STATUS.md`). Everything else was tested against a real PostgreSQL 16 database and a faithful stand-in for the Supabase login service. Sign-up and login against the real Supabase Auth, real email, real Google and a real CAPTCHA were **not** tried. Part 6 is the checklist that closes that gap. Please do it before real players arrive.

---

## Part 1. The database (Supabase SQL Editor)

> **Already done for your project.** Parts 1.1 to 1.3 are finished for `fnywotjyvklkgvqggsgi`: the project was new and empty (nothing to back up), and `01_install.sql` was applied on 6 December 2026 and checked (`docs/LIVE-PROJECT-STATUS.md`). Keep this part for a test project, another project, or to see what was done.

All files are in the `supabase/` folder. In Supabase: **SQL Editor > New query**, paste the whole file, press **Run**.

### 1.1 Back up first

If the project already has players:

- Paid plans: **Database > Backups**, make sure a recent daily backup exists (or use a point-in-time backup if you have it).
- Free plan, or to keep your own copy: install the Supabase CLI and run `supabase db dump --db-url "<your connection string>" -f backup.sql`. Store the file somewhere private (it contains player data).

If the project is brand new and empty, you can skip this.

### 1.2 Look before you change anything: `00_audit_readonly.sql`

Paste and run it. It is a single read-only query: it changes nothing.

It returns one row per finding: `severity | area | object | finding | suggested_fix`.

- No rows: nothing found.
- **HIGH** rows: a table or function that anyone with your public key could read or change. Fix these before going live. The `suggested_fix` column says what to run. Nothing is ever run for you.
- Keep the result. If you ask someone for help, this is the first thing they will want.

It cannot see settings that only exist in the dashboard (Google, email confirmation, redirect URLs, CAPTCHA). The game checks those itself in Part 6.

### 1.3 New project, or one with no game server yet: `01_install.sql`

**Already done for your project** (migration `c2c_01_install`, 6 December 2026; it matches the tested copy object for object, see `docs/LIVE-PROJECT-STATUS.md` section 3). The rest of this section is for another project.

Paste and run it. Expected result: **Success. No rows returned.**

What it does: creates a private schema called `c2c` that holds every table, plus 7 small functions in `public` that the game calls. Browsers can only reach player data through those functions, and each function only ever sees the caller's own rows. It never drops, deletes or truncates anything and never touches the `auth` schema. Running it twice is fine.

**If it stops with `C2C INSTALL STOPPED ... already has game functions`:** your project already has an older server for this game. This is a safety stop, nothing was changed. Do **not** delete the old functions to get past it. Instead:

1. Make the backup from 1.1.
2. Run `00_audit_readonly.sql` and keep the result.
3. Open `02_hardening.sql`, put the names of the game's existing tables in the `v_tables` list near the top, and run it. It only removes browser privileges that should not exist, switches Row Level Security on and pins function search paths. It never rewrites a row or replaces a function.
4. Have the old and new functions compared by a person before one replaces the other. Replacing them blindly could hide existing saves, which is exactly what the installer refuses to do.

### 1.4 Optional: `03_optional_password_attempt_hook.sql` (Teams or Enterprise plan only)

Counts failed password attempts per account and refuses even a correct password for 5 minutes after 10 failures in 15 minutes. Supabase offers this hook type only on the Teams and Enterprise plans. On other plans skip it and rely on CAPTCHA plus the built-in rate limits (Part 2). To switch it on after running the file: **Authentication > Hooks > Password Verification Attempt > Postgres function > `public.c2c_hook_password_attempt`**.

Trade-off you should know about: anyone can trigger failed attempts for someone else's email, so an attacker can lock a player out for 5 minutes at a time. The hook never rejects wrong passwords (they fail normally), it only refuses a correct password during a lock.

### 1.5 Check what the Data API exposes

**Project Settings > Data API > Exposed schemas** must list `public` (and `graphql_public` if shown) and **not** `c2c`. Run `00_audit_readonly.sql` again afterwards. There should be no HIGH rows.

---

## Part 2. Supabase Authentication settings

Menu names move around between dashboard versions. If you cannot find one, use the dashboard search (Ctrl+K or Cmd+K). Do the settings in this table, one by one.

| # | Where | Setting | Value | Why |
| --- | --- | --- | --- | --- |
| 1 | Authentication > URL Configuration (`/dashboard/project/_/auth/url-configuration`) | Site URL | Your exact game address, for example `https://play.example.com` | Used for links in emails. |
| 2 | same page | Redirect URLs | Add **only** the exact address players open, for example `https://play.example.com/` | The game sends its own address (origin plus path) when it asks for a sign-in or email link. Supabase refuses any address not on this list. If the game lives at `https://example.com/game/` add that exact URL. **Avoid `**` wildcards in production.** Do not add `localhost` to the live project; use a separate test project for that. |
| 3 | Authentication > Sign In / Providers > Email | Enable Email provider | ON | Email and password sign-in. |
| 4 | same | **Confirm email** | **ON** | Players must prove they own the address. The game refuses to create accounts while this is OFF in production. |
| 5 | same | Secure email change | ON | Changing an email needs confirmation from both addresses. |
| 6 | same | Minimum password length | **10** | The game itself also enforces 10, a common-password list, and a breach check. Do **not** require "uppercase, number, symbol": long passphrases are safer and easier. |
| 7 | same (Pro plan and above) | Prevent use of leaked passwords | ON | Server-side breach check on top of the game's own. |
| 8 | Authentication > Sign In / Providers > User Signups | Allow new users to sign up | ON | So players can register. |
| 9 | same | **Allow anonymous sign-ins** | **OFF** | Guests stay on their own device and never create a server account. |
| 10 | same | Allow manual linking | OFF | Not used. |
| 11 | Authentication > Sign In / Providers | Phone | OFF | Not used. |
| 12 | Authentication > Sign In / Providers | **Every provider except Email and Google** (Apple, Facebook, Azure/Microsoft, GitHub, Discord, Twitter/X and so on) | **OFF** | Only the three login methods may exist. |
| 13 | Authentication > Sign In / Providers > Google | Enabled, client ID, client secret | See Part 3 | The secret lives only here, never in the game file. |
| 14 | Authentication > Attack Protection (newer dashboards: Bot and Abuse Protection) | CAPTCHA | **ON**, Cloudflare Turnstile (free) or hCaptcha | Stops automated sign-up and password guessing. Paste the **secret key** here. The **site key** goes into the game file in Part 4. |
| 15 | Authentication > Rate Limits | Sign-up/sign-in and token verification limits | Keep the defaults (30 per 5 minutes per IP) or lower them | Built-in brute-force protection. |
| 16 | Authentication > Rate Limits and SMTP | Emails per hour | Set it to what your mail service allows | See row 18. |
| 17 | Authentication > Sessions | Refresh token reuse detection | Leave **ON** (default) | A stolen refresh token that is used twice ends the session. |
| 18 | Project Settings > Authentication > SMTP Settings (newer: Authentication > Emails > SMTP) | **Custom SMTP** | **Required for real players** | Supabase's built-in sender only delivers to your own team and only 2 emails an hour. Add your provider's host, port, user and password, and a "from" address on a domain you own. |
| 19 | Your DNS provider | SPF, DKIM, DMARC records for the sending domain | Add what your mail provider tells you | Without them verification emails land in spam. |
| 20 | Authentication > Emails > Templates (`/dashboard/project/_/auth/templates`) | Confirm signup, Reset password, Change email | Paste the three files from `supabase/email-templates/` | They contain `{{ .Token }}` (a 6-digit code). That lets a player finish on a different device, which a plain link cannot do (see the box below). |
| 21 | Authentication > Emails | Email OTP expiry | 3600 seconds or less (the default) | Codes and links should not live long. |
| 22 | Project Settings > API | Keys | Use only the **anon / publishable** key in the game. Never the `service_role` or `sb_secret_` key. | A private key in the game file would give every visitor the whole database. |
| 23 | Authentication > Sessions (Pro plan and above, optional) | Time-box / inactivity timeout | Optional, for example 30 days | Forces a fresh login after a period. Do **not** turn on "single session per user": players must be able to use two devices. |

**Why the six-digit code?** The game signs in with the PKCE method: the sign-in link only works in the same browser that asked for it. A player who asks for a verification email on a computer and opens it on a phone would otherwise see an error. With `{{ .Token }}` in the template they can type the six digits into the game on the original device instead. Both work; the link is the quick path, the code is the fallback.

**Plans.** The free plan can run everything above except rows 7 and 23 and the optional hook in 1.4. Backups, leaked-password protection and session controls come with paid plans. You decide whether to go live on Free; the game does not require a paid plan to work safely.

---

## Part 3. Google sign-in (Google Cloud Console and Supabase)

Google sign-in uses the official OAuth system through Supabase. There is no fake button: the button sends the player to Google's own page and Google sends them back through Supabase. The game asks for the basic scopes only: `openid`, email and profile.

### 3.1 Google Cloud Console

1. Go to <https://console.cloud.google.com/>, sign in, and create a project (project picker at the top > **New project**), for example "Coast to Coast Hockey".
2. Open **Google Auth Platform** (menu > APIs and Services > OAuth consent screen, or search "Google Auth Platform"). Press **Get started** if it asks.
3. **Branding**: app name, user support email, developer contact email. Add your game's home page and a privacy policy page if you have them. If Google asks you to list "authorized domains", add the domain of those pages. A logo is optional; Google reviews a logo before it shows ("brand verification", it can take a few business days), so you can skip it at first.
4. **Audience**: choose **External**.
5. **Data Access (scopes)**: make sure exactly these three are present: `openid`, `.../auth/userinfo.email`, `.../auth/userinfo.profile`. Email and profile are added by default; add `openid` by hand. **Do not add any other scope.** Basic scopes need no sensitive-scope review.
6. **Publishing status**: while the app is in "Testing", only the test users you list can sign in and sessions expire after 7 days. When you are ready, publish the app (**Audience > Publish app**) so every player can sign in.
7. **Clients > Create client**, application type **Web application**, name it for example "Supabase login":
   - **Authorized JavaScript origins**: your game's origin, for example `https://play.example.com` (no path, no trailing slash).
   - **Authorized redirect URIs**: the callback URL shown on the Supabase Google provider page. For your project it is `https://fnywotjyvklkgvqggsgi.supabase.co/auth/v1/callback`. Copy it from Supabase (step 3.2) so there are no typing mistakes.
   - Press **Create**. Copy the **Client ID** and the **Client secret**. Treat the secret like a password.
8. Optional, but players will see your project address on Google's page unless you do it: a Supabase **custom domain** (paid add-on) makes the consent screen show your own domain.

### 3.2 Supabase

1. **Authentication > Sign In / Providers > Google**.
2. Turn it **ON**.
3. Paste the **Client ID** and the **Client Secret**.
4. Leave **Skip nonce checks** OFF and **Allow users without an email** OFF.
5. Copy the **Callback URL (for OAuth)** shown on this page into Google (3.1, step 7) if you have not yet.
6. Save.

### 3.3 Your own copy of the secret

The Client Secret goes into Supabase only. It must never appear in the game file, in a chat, or in a screenshot. If it ever does, create a new secret in Google Cloud Console (Clients > your client > add secret, then delete the old one) and paste the new one into Supabase.

---

## Part 4. Put the public address and key in the game file

**Already done for your project:** the game file in this ZIP has `supabaseUrl` = `https://fnywotjyvklkgvqggsgi.supabase.co` and `supabaseKey` = your project's public (publishable) key. What is left is `siteUrl` (once you know where the game is hosted) and, later, `captcha`.

The easy way does not need an editor for the 37 MB file. The tool changes only the settings line, and it refuses private keys and addresses that are not https://:

```
python3 hosting/set_config.py coast-to-coast-hockey_43.html --show
python3 hosting/set_config.py coast-to-coast-hockey_43.html --site-url https://play.example.com --out index.html
python3 hosting/set_config.py index.html --set 'captcha={"provider":"turnstile","siteKey":"0x4AAAA..."}' --in-place
```

The page title and the search-engine description (the two tags near the top of the file, already set to the final texts) have their own tool of the same kind. It never adds a second tag; it only replaces the text inside the existing two:

```
python3 hosting/set_seo.py coast-to-coast-hockey_43.html --show
python3 hosting/set_seo.py coast-to-coast-hockey_43.html --title "Your title" --description "Your description" --out index.html
```

By hand instead: open the file in a text editor that can handle a large file (VS Code, Notepad++, Sublime) and use search to find this line (it is near the top; in your copy the first two values are already filled in):

```
<script id="c2c-config">window.C2C_CONFIG=window.C2C_CONFIG||{"supabaseUrl":"https://fnywotjyvklkgvqggsgi.supabase.co","supabaseKey":"sb_publishable_...","siteUrl":"", ...
```

Change only the values in quotes:

| Setting | Put here | Notes |
| --- | --- | --- |
| `supabaseUrl` | Your project URL. Yours is `https://fnywotjyvklkgvqggsgi.supabase.co` (already set). | Project Settings > API > Project URL. Must start with `https://`. |
| `supabaseKey` | The **anon** or **publishable** key (`eyJ...` or `sb_publishable_...`) | Public by design. If it is a `service_role` or `sb_secret_` key, the game refuses to start accounts and says so. |
| `siteUrl` | The exact address players use, for example `https://play.example.com` | Must be the same address you put in Supabase's Site URL. |
| `env` | `"production"` | Leave it. In production the game refuses sign-ups while "Confirm email" is off. |
| `captcha` | `null`, or `{"provider":"turnstile","siteKey":"0x4AAAA..."}` (or `"hcaptcha"`) | Only if you switched CAPTCHA on in Part 2, row 14. Site key only, never the secret. |
| `multiplayerUrl` | Leave as is unless you run a friend-games server | Not used by accounts. |
| `googleLogin` | `true` | Set `false` to switch the Google button off in this copy of the game. It stays on the screen, greyed out, with a note that it is switched off. (With `true` it also stays greyed out until Supabase reports Google as enabled.) |
| `emailCodes` | `true` | Keep on if you pasted the templates. |
| `passwordBreachCheck` | `true` | Sends only the first 5 characters of a hash to a breach-check service. |
| `allowEmbeddingFrom` | `[]` | Only if another site is allowed to show the game in a frame. Logging in is switched off inside any other frame. |

Keep the rest of the file exactly as it is. Save it. A file with a wrong key or address never half-works: the game prints the reason in the browser console and leaves accounts off.

---

## Part 5. Host it

1. Upload `coast-to-coast-hockey_43.html` to your host, preferably named `index.html` so the address is just `https://play.example.com/` (one redirect URL to manage).
2. The address must be **https://**. On plain http the game switches accounts off to protect passwords.
3. Add the security headers. Run once, with your own addresses:

   ```
   python3 hosting/make_hosting_files.py --supabase-url https://fnywotjyvklkgvqggsgi.supabase.co
   ```

   The files already in `hosting/` were made with exactly this command for your project address. Run it again only to add `--captcha`, `--hsts` or a game-server address.

   Add `--captcha turnstile` (or `hcaptcha`) if you use it, and `--hsts` once https works on every address of the site. It writes `_headers` (Netlify, Cloudflare Pages), `vercel.json` (Vercel) and `nginx-snippet.conf` (nginx). Use the one that matches your host.
4. In the browser developer tools (Network tab) check that the page response carries `Content-Security-Policy`, `X-Content-Type-Options` and `Referrer-Policy`.

Honest limit: the whole game is one HTML file with its code inside, so the policy has to allow inline code. It still stops the page from loading scripts from other sites and from sending data to any address that is not listed. See `docs/SECURITY-REPORT.md`.

---

## Part 6. Test it before real players arrive

Use a **test Supabase project** first if you can (same files, different keys), then repeat the short version on the live one.

### 6.1 The game's own self-check

Open the game at its https address, press F12, open the Console, and type:

```
C2C.securityCheck()
```

It prints a table. Every row should say PASS, or INFO. Anything marked FAIL says exactly what to change. It checks, among other things: HTTPS, framing, that the key is the public one, that email confirmation is on, that anonymous sign-ins and other providers are off, that nobody without a login can call the save functions, and that no table can be read with only the public key. Log in and run it again to test the save functions with your own account. **It is not a guarantee of security**: it only looks at what any visitor can see.

### 6.2 The 15-point manual checklist

Use two different browsers (or one normal and one private window), and two real email addresses you own.

| # | Test | Expected result |
| --- | --- | --- |
| 1 | Create an account with email and a strong password | A verification email arrives (check spam). No game access before verifying. |
| 2 | Verify with the link, in the same browser | You are signed in. |
| 3 | Create another account and verify with the **6-digit code** typed into the game | Works, also from another device. |
| 4 | Log out, log in with email and password | Your team and coins load from the cloud. |
| 5 | Wrong password 6 times in a row | The same neutral message every time (it never says whether the email exists). From the 5th wrong try the game makes you wait: 20 seconds, doubling with each further try, up to 15 minutes. That wait is only a courtesy in the browser; the real limits are Supabase's rate limits and CAPTCHA (Part 2). |
| 6 | Forgot Password | A reset email arrives. The code or link works once; the old password stops working afterwards. |
| 7 | Continue with Google (only after Part 3) | Google's own page, back to the game, signed in. The account list in Supabase shows a Google user. Cancelling on Google's page returns you to the login screen politely. |
| 8 | Close the browser, reopen the game | Still signed in; progress is there. |
| 9 | Log in on a second browser | Same team and coins. Play on both; the second change never silently overwrites the first (a conflict message appears). |
| 10 | Account panel (the account chip in the menu) > **Sign out on all devices** | Both browsers are signed out; local progress stays on each device. |
| 11 | Continue as Guest, play a little, then create an account | The game asks "Bring your guest progress with you?". Choose **Move it to my account**. The progress appears in the account, and a copy of the guest progress stays in the browser until the server has confirmed the move. |
| 12 | Log in to an account that already has progress, on a device that also has guest progress | The game asks, for each part (team, career, settings), which version to play. The other one is not deleted: it stays in the account history or the browser's recovery copies. It never creates a new empty account instead of using yours. |
| 13 | Switch the network off during play, then on | "Offline" while off; saves upload by themselves afterwards. |
| 14 | Run `00_audit_readonly.sql` once more | No HIGH rows. The game tables live in the private `c2c` schema, so **Table Editor > public** shows no game tables. |
| 15 | Google test number two: sign in with Google using the **same email** as a password account | Read the behaviour carefully and decide (see Troubleshooting). Do not go live before you understand what your project does. |

When all rows pass, you may tell players that Google login works. Not before.

### 6.3 Removing test accounts

Use `supabase/admin/erase_account.sql` (Part 7.4) or **Authentication > Users** in the dashboard.

---

## Part 7. Running it

### 7.1 Where things are

| What | Where |
| --- | --- |
| Players and sign-in methods | Authentication > Users |
| Game data (read it in the SQL Editor, or switch the Table Editor to the `c2c` schema) | schema `c2c`: `accounts`, `save_slots`, `save_history`, `purchases`, `coin_ledger`, `audit_log` |
| Suspicious events | `select * from c2c.audit_log where event = 'anomaly' order by created_at desc;` and `c2c.accounts.suspicious_count` |

### 7.2 Pause saving or retire old game versions

One row controls this, `c2c.client_policy`:

```sql
-- pause all uploads and show a message to players
update c2c.client_policy set uploads_paused = true, message = 'Saving is paused for maintenance. Your progress is kept on this device.', updated_at = now() where id = 1;
-- resume
update c2c.client_policy set uploads_paused = false, message = null, updated_at = now() where id = 1;
```

While uploads are paused the game keeps saving locally and uploads later.

### 7.3 Restoring a player's earlier progress

Players can do it themselves: Account panel > **In the cloud** > **History** > Restore. Every upload keeps a history version, and the current progress becomes a history version before a restore, so a restore can itself be undone. **Recovery copies on this device** in the same panel work the same way. As the owner you can see the same versions in `c2c.save_history`.

### 7.4 Erasing one player (privacy request)

1. Back up.
2. Open `supabase/admin/erase_account.sql`, set `v_email`, keep `v_execute = false`, run it. It only counts.
3. Check the numbers and the address, set `v_execute = true`, run it again.
4. If the player has purchase or coin-ledger records the script stops, because accounting law in many countries requires keeping payment records. Ask your accountant. Only then set `v_allow_purchases = true`.

It touches exactly one player. Removed rows cannot come back except from a backup.

### 7.5 If a private key was exposed

Treat it as an emergency: **Project Settings > API**, create new keys and disable the exposed one (or reset the JWT secret on older projects), then put the new public key in the game file. If the Google Client Secret was exposed, rotate it (Part 3.3). Check `c2c.audit_log` and **Authentication > Users** for activity you do not recognise.

### 7.6 Real-money purchases

Nothing in this version takes payments. The server already has the tables, the append-only coin ledger and two service-only functions ready (`c2c_admin_record_purchase`, `c2c_admin_refund_purchase`) so that a future payment webhook (a small server function that talks to the payment provider) can credit coins safely. **Do not add a "buy" button that credits coins from the browser.** Coins from purchases must only ever be added by that server-side webhook after the provider confirms the payment.

---

## Troubleshooting

| What you see | Likely cause and fix |
| --- | --- |
| No login screen | `supabaseUrl` or `supabaseKey` is empty, or the key is a private one (open the browser Console: the reason is printed). |
| "This page is not served over HTTPS" | Open the https address, not http or a file. |
| Google button greyed out | Google provider is OFF in Supabase, or the check could not reach Supabase. Do Part 3.2. |
| Google shows `redirect_uri_mismatch` | The "Authorized redirect URI" in Google does not match the Supabase callback URL exactly. Copy it again. |
| Google shows `access blocked` or only test users can sign in | The app is still in "Testing". Publish it (3.1, step 6). |
| After Google sign-in you land on a Supabase error or the wrong page | The game address is not in **Redirect URLs**, or differs by `www.`, a trailing slash or `http` vs `https`. |
| "Creating accounts is paused" | "Confirm email" is OFF in Supabase. Turn it ON (Part 2, row 4). |
| Verification email never arrives | No custom SMTP yet (row 18), missing SPF/DKIM/DMARC (row 19), or the hourly email limit (row 16). Check spam. |
| Email link says it must be opened in the same browser | Expected with PKCE. Type the 6-digit code instead (row 20). |
| "Your login has ended" | The refresh token was revoked (sign-out everywhere, password change) or expired. Log in again; local progress is kept. |
| Self-check shows "Not-signed-in visitors cannot call the save functions: FAIL" | `01_install.sql` (or `02_hardening.sql`) has not been run on this project. |
| `C2C INSTALL STOPPED` | See Part 1.3. |
| A player says "my coins are gone" | Ask them to open Account panel > In the cloud > History. Check `c2c.audit_log` and `c2c.save_history` for that account. Nothing is deleted by an upload; older versions can be restored. |
| Same person signs in with Google and with a password account on the same email | Supabase decides how identities with the same verified email are linked. Test this on your test project (checklist 15) and read Supabase's "identity linking" documentation before you go live. Do not assume. |

---

## Go-live checklist

- [x] Database: your project is new and empty, so there was nothing to back up. (For any project that holds data: backup taken, `00_audit_readonly.sql` shows no HIGH rows.)
- [x] `01_install.sql` installed and checked on 6 December 2026.
- [ ] Exposed schemas are `public` only (Project Settings > Data API).
- [ ] Part 2 table done: Confirm email ON, anonymous OFF, no other providers, minimum length 10, CAPTCHA ON, custom SMTP with SPF/DKIM/DMARC, three templates pasted.
- [ ] Redirect URLs contain only your real address, no `**`, no `localhost`.
- [ ] Google: three scopes only, app published, redirect URI copied from Supabase, secret only in Supabase.
- [x] Game file has the **public** key only.
- [ ] `siteUrl` matches the real address (`hosting/set_config.py --site-url ...`).
- [ ] Hosted on https with the security headers.
- [ ] `C2C.securityCheck()` shows no FAIL.
- [ ] The 15-point checklist passed on a test project and the short version on the live one.
- [ ] You know where the backups are and how to restore one.
