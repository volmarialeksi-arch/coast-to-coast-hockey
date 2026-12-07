Is the game server in my Supabase project still exactly what was tested?
(The tested server = 01_install.sql followed by 03_google_only.sql.)

1. Open the Supabase SQL Editor for your project.
2. Paste fingerprint_rollup.sql and run it. It only reads; it changes nothing.
3. Compare the 9 rows with Part 1 of expected.txt (same folder). All 9 equal: nothing was changed.
4. If a row differs, run fingerprint.sql (73 lines) and compare with Part 2 of expected.txt to see which object
   changed. A change is not automatically a problem (you may have changed something on purpose), but you should
   know what it is and why.

What it covers: the 12 functions (their code, settings and who may run them), the 7 tables (columns, row level
security switch, who may touch them), constraints, indexes, triggers, policies, the private schema's permissions, and the starting
data row. It does not look at players' data, and it does not cover Authentication settings in the dashboard.

On 7 December 2026 the same check, run on the live project after both 01_install.sql and 03_google_only.sql were installed,
gave exactly the values in expected.txt (all 9 rows equal, 73 of 73 objects).

A project that has ONLY 01_install.sql (not yet 03_google_only.sql) differs in exactly two rows, because exactly one object differs,
the function c2c.require_player():
    function 12 aaac88b43241649c73e036193c1fdd4a      (expected.txt: 181100e3383f2a23a7f98c45cba003d9)
    TOTAL 73 28b411a145cf3021dbdba66771ddafe6         (expected.txt: 68d678cc5fe1c37228be6e972aa780f3)
The other 7 rows are the same in both cases. That is what the live project showed on 6 December 2026, before 03_google_only.sql was installed.
After supabase/admin/rollback_google_only.sql the two rows above (01-only values) are what you should see again.
