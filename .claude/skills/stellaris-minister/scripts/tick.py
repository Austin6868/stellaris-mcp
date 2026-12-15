"""Peacetime tick: econsum + outpost targets + station targets + contacted countries."""
import asyncio, json
import sys as _sys_utf8; _sys_utf8.stdout.reconfigure(encoding='utf-8', errors='replace')  # cp1252 控制台遇到中文会崩（大臣 2210 报）
from econsum import call, ROOT
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

async def extra():
    p = StdioServerParameters(command=str(ROOT / '.venv' / 'Scripts' / 'python.exe'), args=['-m', 'stellaris_mcp.server'],
                              cwd=str(ROOT / 'mcp_server'), env={'PYTHONPATH': str(ROOT / 'mcp_server'), 'PYTHONIOENCODING': 'utf-8'})
    async with stdio_client(p) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            ot = await call(s, 'list_outpost_targets', {'max_age_s': 60})
            print('OUTPOST ready:', [(x['system_id'], x['name'], x['jumps']) for x in ot.get('targets', []) if x.get('fully_surveyed')][:8])
            st = await call(s, 'run_action', {'name': 'list_station_targets', 'params': {'max_age_s': 60}})
            # Rank unbuilt stations by deposit size (d_energy_4 -> 4); energy first. 100 minerals, 1 energy upkeep each.
            def _dep(x):
                d = (x.get('deposits') or [''])[0]
                n = int(d.rsplit('_', 1)[-1]) if d[-1:].isdigit() else 0
                return (0 if 'energy' in d else 1, -n)
            # Targets a constructor is already building / has queued are not "unbuilt": the game accepts a duplicate order.
            sts = sorted((x for x in st.get('targets', []) if not x.get('ordered')), key=_dep)
            # The count comes from the constructors' orders: the game leaves most claimed planets out of `targets`.
            so = st.get('stations_ordered') or {}
            print(f"STATIONS unbuilt ({len(sts)}, best first; on order: {so.get('building', 0)} building + {so.get('queued', 0)} queued):",
                  [(x['planet_id'], x['name'], (x.get('deposits') or ['?'])[0]) for x in sts][:10])
            ct = await call(s, 'list_countries', {'max_age_s': 60})
            print('COUNTRIES:', [(c['country_id'], c['name'][:20], c.get('military_power_vs_us')) for c in ct.get('countries', []) if not c.get('is_player')])
            vs = await call(s, 'run_action', {'name': 'victory_status', 'params': {}})
            print('VICTORY:', json.dumps({k: v for k, v in vs.items() if k not in ('note', 'formula')}, ensure_ascii=False)[:400])
            ir = await call(s, 'run_action', {'name': 'idle_report', 'params': {}})
            print('IDLE REPORT:', json.dumps(ir, ensure_ascii=False)[:600])
            print('COUNCIL VACANT (fill now, -25% each):', [(t.get('position_id'), t.get('type')) for t in ir.get('todo', []) if t.get('what') == 'council_vacant'])
            ct = await call(s, 'run_action', {'name': 'list_colony_targets', 'params': {}})
            print('COLONY TARGETS:', [(t['planet_id'], t['name'], t['planet_class']) for t in ct.get('targets', [])], 'need_outpost_first:', len(ct.get('need_outpost_first', [])))
            gr = await call(s, 'run_action', {'name': 'growth_report', 'params': {}})
            civ = [(p['name'], int(p.get('civilians') or 0), p.get('empty_zone_slots'), p.get('free_building_slots_approx')) for p in gr.get('planets', [])]
            print('UNEMPLOYED (civilians total', sum(c[1] for c in civ), '; build jobs if >200 on a planet):', [c for c in civ if c[1] > 200])
            print('STOCKPILE >12mo income (spend it):', [(x['resource'], x['stock']) for x in gr.get('empire', {}).get('stockpile_over_12_months_income', [])])
            gc = await call(s, 'run_action', {'name': 'galactic_community', 'params': {}})
            print('GALCOM voting:', [(v.get('resolution_id'), v.get('type'), 'our_vote', v.get('our_vote')) for v in (gc.get('voting') or [])], 'passed:', gc.get('passed'), 'proposed:', [(p.get('resolution_id'), p.get('type'), p.get('our_stance')) for p in (gc.get('proposed') or [])][:6])

if __name__ == '__main__':
    import econsum
    asyncio.run(econsum.main())
    asyncio.run(extra())
