#!/usr/bin/env python3
"""Run the browser tests: python3 run_e2e.py [name-filter ...]"""
import importlib, json, sys, time, traceback
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import lib
from lib import Env, RESULTS

MODULES = ['tests_a', 'tests_b', 'tests_c', 'tests_d']

def main():
    flt = sys.argv[1:]
    env = Env()
    t0 = time.time()
    crashed = []
    try:
        for m in MODULES:
            try:
                mod = importlib.import_module(m)
            except ModuleNotFoundError:
                continue
            for name in [n for n in dir(mod) if n.startswith('t_')]:
                if flt and not any(f in name or f in m for f in flt):
                    continue
                print(f'\n##### {m}.{name}', flush=True)
                try:
                    getattr(mod, name)(env)
                except Exception as e:
                    tb = traceback.format_exc()
                    print('  CRASH', name, '\n', tb[-1500:], flush=True)
                    crashed.append(dict(test=f'{m}.{name}', error=tb[-2500:]))
                    RESULTS.append(dict(group=lib.CURRENT['group'], name=f'(test crashed) {name}', ok=False, detail=str(e)[:500]))
                finally:
                    env.close_contexts()
    finally:
        env.close()
    passed = sum(1 for r in RESULTS if r['ok']); failed = len(RESULTS) - passed
    import hashlib
    html = Path(lib.REAL_HTML)
    out = dict(finished=time.strftime('%Y-%m-%d %H:%M:%S'), seconds=round(time.time() - t0, 1), passed=passed, failed=failed, crashed=crashed,
               real_game_file=dict(name=html.name, bytes=html.stat().st_size, sha256=hashlib.sha256(html.read_bytes()).hexdigest()) if html.exists() else None,
               results=RESULTS)
    outp = (HERE.parent / 'results') / ('e2e_partial.json' if flt else 'e2e_results.json')
    outp.write_text(json.dumps(out, indent=1))
    print(f'\n==== {passed} passed, {failed} failed, {len(crashed)} crashed  ({out["seconds"]} s)  -> {outp}')
    sys.exit(1 if failed or crashed else 0)

if __name__ == '__main__':
    main()
