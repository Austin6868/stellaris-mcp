"""War summary: foreign / own military fleets, wars, occupation, ground forces, proposals, idle research.
Usage: python warsum.py

Foreign empire fleets are labelled EN (enemy in one of our wars), AL (ally in one), NB (empire not at war with us)
or ?? (owner unknown). At war it also prints war_guard's ALERT / threat / guard lines (the ones war_loop.py stops on)."""
import asyncio, json
import sys as _sys_utf8; _sys_utf8.stdout.reconfigure(encoding='utf-8', errors='replace')  # cp1252 控制台遇到中文会崩（大臣 2210 报）
import os
import sys
from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
ROOT = Path(__file__).resolve().parents[4]  # repo root
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tick_lib import fleet_side, war_lines  # noqa: E402


async def call(s, name, args):
    r = await s.call_tool(name, args)
    t = '\n'.join(getattr(c, 'text', '') for c in r.content)
    try:
        return json.loads(t)
    except Exception:
        return {'_raw': t[:300]}


async def main():
    p = StdioServerParameters(command=str(ROOT / '.venv' / 'Scripts' / 'python.exe'), args=['-m', 'stellaris_mcp.server'],
                              cwd=str(ROOT / 'mcp_server'), env={'PYTHONPATH': str(ROOT / 'mcp_server'), 'PYTHONIOENCODING': 'utf-8'})
    async with stdio_client(p) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            nb = await call(s, 'run_action', {'name': 'nearby_fleets', 'params': {'sensor_jumps': 1, 'max_age_s': 0}})
            print('DATE', nb.get('snapshot_date'))
            ws = await call(s, 'run_action', {'name': 'war_status', 'params': {'max_age_s': 60}})
            for line in war_lines(ws):
                print(' ' + line)
            for f in nb.get('fleets', []):
                if f.get('kind') == '帝国' and f['class'] in ('shipclass_military', 'shipclass_transport'):
                    print('', fleet_side(f.get('owner_id'), ws), f['owner'][:12], f['fleet_id'], f['class'][10:], f['ships'], round(f['military_power']), f['system'])
            lf = await call(s, 'list_fleets', {'max_age_s': 60})
            for f in lf.get('fleets', []):
                if f['class'] in ('shipclass_military', 'shipclass_transport'):
                    print(' MY', f['fleet_id'], f['ships'], round(f['military_power']), f['system'], f['order'])
            wr = await call(s, 'run_action', {'name': 'list_wars', 'params': {'max_age_s': 60}})
            for wa in wr.get('wars', []):
                print(' WAR', wa['name'], 'exh', wa['attacker_war_exhaustion_pct'], wa['defender_war_exhaustion_pct'], 'battles', wa['battles'])
                for b in wa['last_battles'][-2:]:
                    print('   ', b)
            if not wr.get('wars'):
                print(' NO WARS')
            wg = await call(s, 'run_action', {'name': 'war_guard', 'params': {'max_age_s': 60}})
            for line in wg.get('lines') or ([] if 'lines' in wg else [f"war_guard: {wg.get('error') or wg.get('_raw')}"]):
                print(' ' + line)
            g = await call(s, 'run_action', {'name': 'list_ground_forces', 'params': {'max_age_s': 60}})
            print(' GROUND', [(x['name'], x['armies'], x['health']) for x in g.get('our_planets', [])], 'landed', g.get('enemy_landed_on_our_planets'))
            dp = await call(s, 'run_action', {'name': 'list_diplomatic_proposals', 'params': {}})
            print(' PROPOSALS to answer', [(x.get('key'), x.get('action'), 'from', x.get('proposer_name') or x.get('proposer'))
                                           for x in dp.get('pending') or [] if x.get('awaiting_us')])
            rs = await call(s, 'get_research', {'max_age_s': 60})
            print(' RESEARCH idle:', [k for k, v in (rs.get('current') or {}).items() if not v])

asyncio.run(main())
