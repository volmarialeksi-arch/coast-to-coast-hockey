Is the game server in my Supabase project still exactly what was tested?

1. Open the Supabase SQL Editor for your project.
2. Paste fingerprint_rollup.sql and run it. It only reads; it changes nothing.
3. Compare the 9 rows with Part 1 of expected.txt (same folder). All 9 equal: nothing was changed.
4. If a row differs, run fingerprint.sql (73 lines) and compare with Part 2 of expected.txt to see which object
   changed. A change is not automatically a problem (you may have changed something on purpose), but you should
   know what it is and why.

What it covers: the 12 functions (their code, settings and who may run them), the 7 tables (columns, row level
security switch, who may touch them), constraints, indexes, triggers, policies, the private schema's permissions, and the starting
data row. It does not look at players' data, and it does not cover Authentication settings in the dashboard.

On 6 December 2026 the same check, run on the live project right after the install, gave exactly these values.
