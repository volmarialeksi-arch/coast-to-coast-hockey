# Coast to Coast Hockey v44: Google-only login, setup guide

For the owner of the game. No coding. Every step says where to click and what to type.

**How long:** about 30 to 60 minutes the first time.
**What you need:**

1. Your Supabase project. **It already exists and the save server is installed** (`fnywotjyvklkgvqggsgi`; see `docs/LIVE-PROJECT-STATUS.md`).
2. A Google account to use the Google Cloud Console.
3. A web address that starts with `https://` where the game is hosted (Netlify, Cloudflare Pages, Vercel or similar).

---

## Part 0. Read this first

**Where you are.** Parts 1 and 4 are done for your project: the save server is installed with the Google-only rule and checked, and the game file holds your project's address and public key. Parts 2 and 3 are dashboard settings that only you can make (the connection I used has no tool for Google Cloud or for Supabase's Authentication settings). The Google side is done and was seen working: on 7 December at 09:58 (Helsinki time) a test sign-in went through Google and reached Supabase, which created a user. **Not done yet: Part 3, rows 2 and 3 (Site URL and Redirect URLs).** The log shows they are still at Supabase's defaults, so that first player was sent to `http://localhost:3000` instead of back to the game (`docs/LIVE-PROJECT-STATUS.md` section 3.6). Parts 5 and 6 are hosting and testing. Guests can play as before. If Supabase cannot be reached, the game still starts and plays as a guest.

**There are exactly two ways into the game, and nothing else:**

| Method | What it is |
| --- | --- |
| Continue with Google | The real Google sign-in, run by Supabase Auth (PKCE). Works only after Parts 2 and 3 are done **and** Part 6 passed. |
| Continue as Guest | Plays on this device only. Can be moved into a Google account later; nothing is lost. |

There is no e-mail and password login, no Apple, Facebook, Microsoft or other provider anywhere in the code. Even if someone switches such a provider on in Supabase, the game offers none of them, and the save server refuses any account that has no Google login (see 1.3).

**Do not tell players that Google login works until you have finished Parts 2 and 3 and passed Part 6.** I could not complete a real Google sign-in from here, and the one attempt that was made (3.6) did not get back into the game.

**What was and was not tested.** The save server rule was installed on your real Supabase project and spot-checked there. Everything else was tested against a real PostgreSQL 16 database and a stand-in for the Supabase login service with a fake Google page. **Not tested:** a complete real Google sign-in inside the game, a real sign-in round trip on your published site, and Supabase's real account linking. Part 6 closes that gap.

---

## Part 1. The database (Supabase SQL Editor)

> **Already done for your project.** `01_install.sql` was applied on 6 December 2026 (migration `c2c_01_install`) and `03_google_only.sql` on 7 December 2026 (migration `c2c_02_google_only`). Both were checked on the live project (`docs/LIVE-PROJECT-STATUS.md`). Keep this part for a test project, another project, or to see what was done.

All files are in the `supabase/` folder. In Supabase: **SQL Editor > New query**, paste the whole file, press **Run**.

### 1.1 Back up first

If the project already has players: paid plans have **Database > Backups**; on any plan you can run `supabase db dump --db-url "<your connection string>" -f backup.sql` with the Supabase CLI and keep the file somewhere private (it contains player data). A brand-new empty project needs no backup.

### 1.2 Look before you change anything: `00_audit_readonly.sql`

A single read-only query. It returns one row per finding: `severity | area | object | finding | suggested_fix`. **HIGH** rows are tables or functions that anyone with your public key could read or change; fix those before going live. Nothing is ever run for you.

### 1.3 `01_install.sql`, then `03_google_only.sql`

1. `01_install.sql` creates a private schema `c2c` with every table, plus 7 small functions in `public` that the game calls. Browsers reach player data only through those functions, and each function only sees the caller's own rows. It never drops, deletes or truncates anything, never touches the `auth` schema, and stops with `C2C INSTALL STOPPED` rather than replace an existing game server (then read the comments at the top of `02_hardening.sql` before doing anything else).
2. `03_google_only.sql` replaces exactly **one** private helper, `c2c.require_player()`. Every save function calls it first. The new version keeps every old check (signed in, not a guest session, session still alive, e-mail verified, not banned, not locked) and adds one: **the account must have a Google login linked to it**. That makes "Google only" a rule of the server, not only of the screen. Your project's public key is public by design, so anyone can call your Supabase login service without the game. This rule makes sure an account created that way cannot load, save or restore anything.
   - Players with Google: nothing changes. Guests: nothing changes (they never use the server).
   - An account made earlier with e-mail and password keeps all its data, untouched. It cannot use the cloud until the same person signs in with Google once (see Part 3.3).
3. To undo the rule: `supabase/admin/rollback_google_only.sql` (puts the previous helper back; changes no data). Run `03_google_only.sql` again to bring the rule back.

### 1.4 Check what the Data API exposes

**Project Settings > Data API > Exposed schemas** must list `public` (and `graphql_public` if shown) and **not** `c2c`. Run `00_audit_readonly.sql` again afterwards; there should be no HIGH rows.

### 1.5 Is the server still exactly what was tested?

`supabase/verify/README.txt`: paste `fingerprint_rollup.sql`, compare 9 rows with `expected.txt`. All 9 equal means nothing was changed.

---

## Part 2. Google Cloud Console (the Google side)

Google sign-in uses the official OAuth system through Supabase. The button sends the player to Google's own page and Google sends them back through Supabase. The game asks for the basic scopes only: `openid`, e-mail and profile. Menu names in Google's console move around; use its search box if you cannot find one.

1. Go to <https://console.cloud.google.com/>, sign in, and create a project (project picker at the top > **New project**), for example "Coast to Coast Hockey".
2. Open **Google Auth Platform** (search for it). If it asks, press **Get started**.
3. **Branding**: app name (players see it on Google's page), user support e-mail, developer contact e-mail. Add your game's home page and a privacy policy page if you have them, and if Google asks for "authorized domains", add the domain of those pages. A logo is optional; Google reviews a logo before it shows ("brand verification" can take a few business days), so you can skip it at first.
4. **Audience**: choose **External**.
5. **Data Access (scopes)**: make sure exactly these three are present: `openid`, `.../auth/userinfo.email`, `.../auth/userinfo.profile`. E-mail and profile are added by default; add `openid` by hand. **Do not add any other scope.**
6. **Clients > Create client**: application type **Web application**, name it for example "Supabase login":
   - **Authorized JavaScript origins**: your game's origin, for example `https://play.example.com` (no path, no trailing slash).
   - **Authorized redirect URIs**: `https://fnywotjyvklkgvqggsgi.supabase.co/auth/v1/callback`. This is the Callback URL that Supabase shows on its Google provider page (Part 3, row 1); copy it from there so there are no typing mistakes.
   - Press **Create**. Copy the **Client ID** and the **Client secret**. Treat the secret like a password.
7. **Publish the app** (**Audience > Publish app**). While it is in "Testing", only the test users you list can sign in.

**What players will see.** Google's consent page shows your project's address (`fnywotjyvklkgvqggsgi.supabase.co`), not your game's name, unless you add a Supabase **custom domain** (a paid add-on; Supabase recommends it for exactly this reason). It works without; it just looks less polished.

**The Google button logo.** The button follows Google's published layout (white button, "Continue with Google") and uses a neutral mark. I did not draw Google's logo myself. To use Google's official logo: download Google's official sign-in button assets from their branding guidelines page, put the image file next to the game (for example `google-g.svg`) and set it as described in Part 4. If the file cannot be loaded, the game falls back to the neutral mark.

---

## Part 3. Supabase dashboard

Open `https://supabase.com/dashboard/project/fnywotjyvklkgvqggsgi`. Menu names move around between dashboard versions; use the dashboard search (Ctrl+K or Cmd+K) if you cannot find one.

| # | Where | Setting | Value | Why |
| --- | --- | --- | --- | --- |
| 1 | Authentication > Sign In / Providers > **Google** | Enable, Client ID, Client Secret | **ON**; paste both from Part 2. Leave "Skip nonce checks" **OFF**. If you see "Allow users without an email", leave it **OFF**. Save. | The secret lives only here, never in the game file. |
| 2 | Authentication > **URL Configuration** | Site URL | Your exact game address. For your project that is `https://coast-to-coast-hockey.com` (the address seen in the log; use the real one if it differs). On a new project it is `http://localhost:3000`, which is where your first test player was sent. | The default place Supabase sends a player back to, and where it falls back to when the address asked for is not on the list in row 3. |
| 3 | same page | Redirect URLs | Add the **exact address players open**: `https://coast-to-coast-hockey.com/` (and `https://www.coast-to-coast-hockey.com/` if players can open that). The game sends the player back to the same page it started from (its address plus path), and Supabase refuses any address not on this list. If players can also open `https://play.example.com/index.html`, add that too. | Supabase also accepts wildcards such as `https://play.example.com/**`; exact addresses are safer. Do not add `localhost` to the live project; use a separate test project for that. |
| 4 | Authentication > Sign In / Providers > User Signups | Allow new users to sign up | **ON** | A new player's first Google login creates their account. |
| 5 | same | **Allow anonymous sign-ins** | **OFF** | Guests stay on their own device and never create a server account. |
| 6 | same | Allow manual linking | OFF | Not used. (Automatic linking by identical verified e-mail is separate; see 3.3.) |
| 7 | Authentication > Sign In / Providers | Phone, and **every provider except Google** (Apple, Facebook, Azure/Microsoft, GitHub, Discord, X and so on) | **OFF** | Only Google may exist. |
| 8 | Authentication > Sign In / Providers > **Email** | Enable Email provider | **OFF, after step 3.3** | Nothing in the game uses it. While it is ON, strangers can still create useless e-mail accounts through your public Supabase address; the save server refuses them, but you do not need them. The game's self-check shows a FAIL row while it is ON. |
| 9 | Authentication > Rate Limits | Sign-in and token limits | Keep the defaults or lower them | Built-in protection against floods. |
| 10 | Authentication > Sessions | Refresh token reuse detection | Leave **ON** (default) | A stolen refresh token that is used twice ends the session. |
| 11 | same (Pro plan and above, optional) | Time-box / inactivity timeout | Optional. Do **not** turn on "single session per user": players must be able to use two devices. | |
| 12 | Project Settings > Data API | Exposed schemas | `public` only, never `c2c` | See 1.4. |
| 13 | Project Settings > API | Keys | Use only the **publishable** key (`sb_publishable_...`) in the game. **Never** the `service_role` or `sb_secret_` key. | A private key in the game file would give every visitor the whole database. |

### 3.2 Your own copy of the secret

The Google Client Secret goes into Supabase only. It must never appear in the game file, in a chat or in a screenshot. If it ever does, create a new secret in Google Cloud Console (Clients > your client > add a secret, then delete the old one) and paste the new one into Supabase.

### 3.3 Your existing e-mail player (do this before you switch the Email provider off)

One player already has an account made with e-mail and password. Their saves are untouched (4 saves, including a profile with 86,386 coins). The server now refuses them until they sign in with Google once.

1. Ask them (or use the test below) to open the new game, press **Continue with Google**, and choose the Google account whose address is the same as their old e-mail address.
2. Supabase links a Google login to an existing user when the verified e-mail address is the same (documented Supabase behaviour: "Identity Linking", automatic linking). If so, it is the same account with the same player id, and all their cloud progress is simply there. **I could not test this against your real project.**
3. Check in **Authentication > Users**: the number of users does not grow (on 7 December it is 2: your e-mail player and the Google-only user that the first test created), and your e-mail player now lists both Email and Google.
4. Only then switch the Email provider OFF (row 8).
5. If they used a **different** Google address, a second account appears (this is what the first test on 7 December did: it used a different Gmail address than the e-mail player has). The game treats the progress on their device like guest progress and asks before bringing it along. The old cloud copy stays under the old account: nothing is deleted or merged by itself. If they have no copy left on any device, moving the cloud copy between accounts is a job for a developer, with a backup first.

---

## Part 4. Put your game address in the game file

**Already done for your project:** the game file in this ZIP has `supabaseUrl` = `https://fnywotjyvklkgvqggsgi.supabase.co` and `supabaseKey` = your project's public (publishable) key. What is left is `siteUrl` (once you know where the game is hosted) and, optionally, `googleLogoUrl`.

The tool changes only the settings line, and it refuses private keys and addresses that are not `https://`:

```
python3 hosting/set_config.py coast-to-coast-hockey_44.html --show
python3 hosting/set_config.py coast-to-coast-hockey_44.html --site-url https://play.example.com --out index.html
python3 hosting/set_config.py index.html --set 'googleLogoUrl="google-g.svg"' --in-place
```

The page title and the search-engine description (two tags near the top, already set to the final texts) have their own tool of the same kind:

```
python3 hosting/set_seo.py coast-to-coast-hockey_44.html --show
python3 hosting/set_seo.py coast-to-coast-hockey_44.html --title "Your title" --description "Your description" --out index.html
```

The settings, if you ever edit the line by hand (it is near the top of the file; change only the values in quotes):

| Setting | Put here | Notes |
| --- | --- | --- |
| `supabaseUrl` | `https://fnywotjyvklkgvqggsgi.supabase.co` (already set) | Must start with `https://`. |
| `supabaseKey` | The **publishable** key (already set) | Public by design. If it is a `service_role` or `sb_secret_` key the game refuses to start accounts and says so. |
| `siteUrl` | The exact address players use, for example `https://play.example.com` | Must be the same address you put in Supabase's Site URL. |
| `env` | `"production"` | Leave it. |
| `googleLogin` | `true` | `false` removes the Google button from this copy of the game (guest only). With `true` it also stays greyed out until Supabase reports Google as enabled. |
| `googleLogoUrl` | `""`, or the address of Google's official logo file | A file on the same site (`"google-g.svg"`), an `https://` address, or a `data:image/...` address. Anything else is ignored and the neutral mark is used. Under the supplied hosting headers only same-site files and `data:` images load. |
| `multiplayerUrl` | Leave as is | Not used by accounts. |
| `paymentsEnabled` | `false` | Nothing in this version takes payments. |
| `allowEmbeddingFrom` | `[]` | Only if another site is allowed to show the game in a frame. Logging in is switched off inside any other frame. |

A file with a wrong key or address never half-works: the game prints the reason in the browser console and leaves accounts off.

---

## Part 5. Host it

1. Upload `coast-to-coast-hockey_44.html` to your host, preferably named `index.html` so the address is just `https://play.example.com/` (one redirect URL to manage).
2. The address must be **https://**. On plain http the game switches accounts off.
3. Add the security headers. Run once, with your address:

   ```
   python3 hosting/make_hosting_files.py --supabase-url https://fnywotjyvklkgvqggsgi.supabase.co
   ```

   The files already in `hosting/` were made with exactly this command. It writes `_headers` (Netlify, Cloudflare Pages), `vercel.json` (Vercel) and `nginx-snippet.conf` (nginx); use the one that matches your host. Add `--hsts` once https works on every address of the site. Google sign-in needs nothing extra in these headers: the player's browser leaves your page, signs in on Google's page and comes back; that is an ordinary page visit, not a request from your page.
4. In the browser developer tools (Network tab) check that the page response carries `Content-Security-Policy`, `X-Content-Type-Options` and `Referrer-Policy`.

Honest limit: the whole game is one HTML file with its code inside, so the policy has to allow inline code. It still stops the page from loading scripts from other sites and from sending data to any address that is not listed. See `docs/SECURITY-REPORT.md`.

---

## Part 6. Test it before real players arrive

Use a **test Supabase project** first if you can (same files, different keys), then repeat the short version on the live one. You need one or two Google accounts you own (call them A and B) and two browsers or devices.

**A sign-in must start and finish on the same address.** The browser keeps a one-time secret (PKCE) for the address where the sign-in started, so Supabase must send the player back to that very address (Part 3, rows 2 and 3). A game opened from a file on your computer, or from an address that is not on the Redirect URLs list, cannot finish signing in. To try the game on your own computer, use a separate test Supabase project that lists `http://localhost:PORT/` in its Redirect URLs, and open the game from exactly that address.

### 6.1 The game's own self-check

Open the game at its https address, press F12, open the Console and type:

```
C2C.securityCheck()
```

It prints a table. Every row should say PASS or INFO; a FAIL row says exactly what to change. It checks, among other things: https, framing, that the key is the public one, that Google is enabled, that the Email provider, other providers and anonymous sign-ins are off, that nobody without a login can call the save functions, and that no table can be read with only the public key. Sign in and run it again to test the save functions with your own account. **It is not a guarantee of security**: it only looks at what any visitor can see.

### 6.2 The ten checks

| # | Test | Expected result |
| --- | --- | --- |
| 1 | **A new player signs in with Google.** Fresh browser or private window, press Continue with Google, pick account A. | Google's own page, then back in the game, signed in. No password asked anywhere. **Authentication > Users** lists a new user with provider Google. |
| 2 | **An existing player signs in.** Sign out, then Continue with Google with A again. | The same account: the number of users does not grow, your team and coins are there. |
| 3 | **Close the browser and come back later.** | Still signed in; progress is there. |
| 4 | **Sign in on another device.** Continue with Google with A on a second browser or a phone. | Same team and coins. Play on both; the second change never silently overwrites the first (a conflict message appears). |
| 5 | **Guest progress transfers.** Continue as Guest, earn some coins, then open the account chip and choose Continue with Google. | The game asks "Bring your guest progress with you?". Choose **Move it to my account**: the progress appears in the account, and a copy of the guest progress stays in the browser until the server has confirmed the move. |
| 6 | **Existing cloud progress loads.** Sign in with A on a device whose local progress differs. | The game asks which version to play, per part (team, career, settings). The other version is kept, not deleted. Newer cloud progress is never silently replaced by older local progress. |
| 7 | **Sign out and back in.** Account panel > Sign out, then sign in again. Also try **Sign out on all devices** with two browsers. | After sign-out the browser plays as a guest and the account progress is not shown. Signing in again brings it back. "All devices" signs the other browser out too; local progress stays on each device. |
| 8 | **Another player cannot reach your saves.** Sign in with Google account B. | B starts with its own empty progress and sees nothing of A's. Then run `C2C.securityCheck()`: no FAIL rows. |
| 9 | **A temporary loss of internet.** Switch the network off while playing, then on. | "Offline" while off, play continues, local progress is kept; saves upload by themselves afterwards. Starting the game with no internet still works (with your last local progress, or as a guest). |
| 10 | **Nothing else broke.** Play a match, Career Mode, open packs, change settings, use a controller, on desktop and phone; also as a guest. | The game behaves as before. |
| + | **Cancel on Google's page.** | Back at the game, politely, nothing changed; guest progress untouched. |
| + | **Your existing e-mail player** (Part 3.3). | See 3.3, then switch the Email provider off and run the self-check once more. |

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

Treat it as an emergency: **Project Settings > API**, create new keys and disable the exposed one, then put the new public key in the game file. If the Google Client Secret was exposed, rotate it (3.2). Check `c2c.audit_log` and **Authentication > Users** for activity you do not recognise.

### 7.6 Real-money purchases

Nothing in this version takes payments. The server already has the tables, the append-only coin ledger and two service-only functions ready (`c2c_admin_record_purchase`, `c2c_admin_refund_purchase`) so that a future payment webhook (a small server function that talks to the payment provider) can credit coins safely. **Do not add a "buy" button that credits coins from the browser.** Coins from purchases must only ever be added by that server-side webhook after the provider confirms the payment.

---

## Troubleshooting

| What you see | Likely cause and fix |
| --- | --- |
| No login screen | `supabaseUrl` or `supabaseKey` is empty, or the key is a private one (the browser Console prints the reason). |
| "This page is not served over HTTPS" | Open the https address, not http or a file. |
| Google button greyed out | The Google provider is OFF in Supabase (Part 3, row 1), or the check could not reach Supabase. |
| Google shows `redirect_uri_mismatch` | The "Authorized redirect URI" in Google does not match the Supabase callback URL exactly (`https://fnywotjyvklkgvqggsgi.supabase.co/auth/v1/callback`). Copy it again. |
| Google shows `access blocked`, or only test users can sign in | The app is still in "Testing". Publish it (Part 2, step 7). |
| After choosing the Google account the browser shows "localhost refused to connect" (or `localhost:3000` in the address bar), and Authentication > Users shows a new Google user that never signed in | The Site URL is still Supabase's default `http://localhost:3000` and the game's address is not on the Redirect URLs list (Part 3, rows 2 and 3). This is what happened in the first test on 7 December. After fixing both, press Continue with Google again: the user exists already, so Supabase simply signs it in. |
| After Google sign-in you land on a Supabase error or on the wrong page | The game address is not in **Redirect URLs**, or differs by `www.`, a trailing slash, the path, or `http` vs `https`. |
| After Google sign-in the game says the link was opened in a different browser | Expected when a sign-in link is opened in another browser than the one that started it (a property of PKCE). Press Continue with Google again in the browser you want to use. |
| The chip says "Sign in with Google" for an old account | That account was made with e-mail and password before Google-only login. Press the chip and Continue with Google; see Part 3.3. Nothing is deleted. |
| A player says "my coins are gone" | Ask them to open Account panel > In the cloud > History. Check `c2c.audit_log` and `c2c.save_history` for that account. Nothing is deleted by an upload; older versions can be restored. |
| Self-check: "E-mail and password sign-in is switched OFF" shows FAIL | The Email provider is still ON in Supabase. Switch it off after Part 3.3. |
| Self-check: "Not-signed-in visitors cannot call the save functions" shows FAIL | `01_install.sql` has not been run on this project. |
| `C2C INSTALL STOPPED` | `01_install.sql` found an older game server and stopped on purpose. Nothing was changed; read the comments at the top of `02_hardening.sql`. |

---

## Go-live checklist

- [x] `01_install.sql` and `03_google_only.sql` installed and checked (6 and 7 December 2026).
- [x] Game file has the **public** key only.
- [ ] Exposed schemas are `public` only (Project Settings > Data API).
- [ ] Google Cloud: scopes `openid`, e-mail, profile only; app published; redirect URI copied from Supabase; Client Secret only in Supabase.
- [x] Google sign-in reaches Supabase: seen in the log on 7 December at 09:59 (Google client, its redirect address, Client ID and secret all work).
- [ ] Supabase: Site URL and Redirect URLs set (exact, no `localhost`). **Not set as of 10:23 on 7 December.**
- [ ] Supabase: sign-ups ON; anonymous OFF; every other provider OFF (anonymous, phone and all other providers were off at 10:23; sign-ups open).
- [ ] Your existing e-mail player has signed in once with Google (Part 3.3), then the Email provider is OFF.
- [ ] `siteUrl` matches the real address (`hosting/set_config.py --site-url ...`).
- [ ] Hosted on https with the security headers.
- [ ] `C2C.securityCheck()` shows no FAIL.
- [ ] The ten checks (and the two extras) passed on a test project, and the short version on the live one.
- [ ] You know where the backups are and how to restore one (the Free plan has none; it also pauses a project that is idle for 7 days).
