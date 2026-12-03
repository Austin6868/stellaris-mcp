"""Smoke test: call every read-only run_action entry that needs no required parameters, report exceptions.

Read-only = description does not contain the write marker ("会改动游戏"). Uses the cached snapshot where possible
(one dump at the start); never sends write commands. Needs the game running in a session.

Usage: .venv/Scripts/python tests/smoke_readonly_actions.py [--only name1,name2]
"""
import inspect
import os
import sys
import time
import traceback

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(ROOT, 'mcp_server'))
sys.stdout.reconfigure(encoding='utf-8', errors='replace')

from stellaris_mcp import actions_registry as A  # noqa: E402
from stellaris_mcp import server  # noqa: E402

# Read-only but slow, interactive or lifecycle-related: skip
SKIP = {'list_saves', 'ping_bridge', 'list_actions', 'batch'}
WRITE_MARK = '会改动游戏'
# Actions that only change local state files (leashes / escorts / watchlist): not game writes, but calling them with sample
# params changes what war_loop does. 2026-12-02: this test leashed fleet 3 to Sol and war_loop kept ordering it home.
LOCAL_MARK = '只记在本地文件'
SAMPLES: dict = {}  # filled in main() from the current game (our capital, Sol, 1st Fleet, a known country, our ruler)


def main():
    only = None
    if '--only' in sys.argv:
        only = set(sys.argv[sys.argv.index('--only') + 1].split(','))
    ctx = server._ActionCtx()
    snap = ctx.snapshot(0)
    me = str(snap.player_country_id())
    known = sorted(str(x) for x in snap.known_country_ids() if str(x) != me)
    _, c = snap.country(me)
    SAMPLES.update({'planet_id': 3, 'system_id': 462, 'fleet_id': 3, 'country_id': int(known[0]) if known else 1,
                    'leader_id': int(c.get('ruler') or 0), 'species_id': int(c.get('founder_species_ref') or 0),
                    'starbase_id': 0, 'pattern': 'influence', 'war_id': 0})
    ok, failed, skipped = [], [], []
    for name, a in sorted(A.REGISTRY.items()):
        if only and name not in only:
            continue
        if WRITE_MARK in a.description or LOCAL_MARK in a.description or name in SKIP:
            skipped.append(name)
            continue
        sig = inspect.signature(inspect.unwrap(a.raw or a.fn))
        required = [p for p, v in sig.parameters.items() if p != 'ctx' and v.default is inspect.Parameter.empty]
        if any(r not in SAMPLES for r in required):
            skipped.append(f'{name}(needs {",".join(required)})')
            continue
        kw = {r: SAMPLES[r] for r in required}
        t = time.time()
        try:
            (a.raw or a.fn)(ctx, **kw)
            ok.append((name + (f'{kw}' if kw else ''), round(time.time() - t, 1)))
        except ValueError:
            # Tools raise ValueError for bad / missing input on purpose (e.g. find_route needs one of several optional params)
            skipped.append(f'{name}(ValueError: needs input)')
        except Exception as e:  # noqa: BLE001
            failed.append((name, f'{type(e).__name__}: {e}', traceback.format_exc(limit=3)))
    print(f'OK {len(ok)}  FAILED {len(failed)}  SKIPPED {len(skipped)}')
    slow = sorted(ok, key=lambda x: -x[1])[:8]
    print('slowest:', slow)
    for name, err, tb in failed:
        print(f'\n--- FAIL {name}: {err}\n{tb}')
    return 1 if failed else 0


if __name__ == '__main__':
    raise SystemExit(main())
