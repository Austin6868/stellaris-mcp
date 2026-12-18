"""Peacetime summary: stockpiles, idle research, traditions, idle civilian ships, warnings, popups, proposals, naval cap."""
import asyncio, json
import sys as _sys_utf8; _sys_utf8.stdout.reconfigure(encoding='utf-8', errors='replace')  # cp1252 控制台遇到中文会崩（大臣 2210 报）
from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
ROOT = Path(__file__).resolve().parents[4]  # repo root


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
            e = await call(s, 'get_empire_summary', {'max_age_s': 0})
            print('DATE', e.get('date'), 'rank', e.get('victory_rank'), 'mil', round(e.get('military_power', 0)), 'tech', e.get('tech_power'), 'pops', e.get('pops_internal'), 'planets', e.get('num_planets'))
            # Printed and used for the runway: monthly_net = the budget's balance + the monthly market orders (the
            # balance alone leaves the orders out: 2207.08 energy printed +47.9 while the stock fell 16 a month).
            st, own, mt = e.get('stockpile', {}), e.get('monthly_balance', {}), e.get('monthly_trades', {})
            mb = e.get('monthly_net') or own
            for k in ['energy', 'minerals', 'food', 'consumer_goods', 'alloys', 'unity', 'influence', 'trade']:
                split = f' = own {own.get(k, 0):+} and monthly trades {mt[k]:+}' if mt.get(k) else ''
                print(f'  {k}: {round(st.get(k, 0))} ({mb.get(k, 0):+}/mo{split})')
            print('  research/mo', mb.get('physics_research'), mb.get('society_research'), mb.get('engineering_research'))
            # Runway warning for every stockpiled resource with a negative monthly balance (strategic ones included).
            low = []
            for k in sorted(set(st) | set(mb)):
                bal = mb.get(k, 0) or 0
                if bal < 0 and k not in ('physics_research', 'society_research', 'engineering_research'):
                    months = (st.get(k, 0) or 0) / -bal
                    if months < 24:
                        low.append(f'{k} {round(st.get(k, 0))} ({bal:+}) ~{months:.0f} mo')
            print('LOW RUNWAY (<24 mo, monthly trades included):', low or 'none')
            lt = await call(s, 'run_action', {'name': 'list_monthly_trades', 'params': {'max_age_s': 60}})
            print('MONTHLY ORDERS:', [(t['id'], t['side'], t['resource'], t['amount']) for t in lt.get('trades', [])])
            for u in lt.get('unfilled', []):
                print('  NOT FILLED:', u.get('text'))
            rs = await call(s, 'get_research', {'max_age_s': 60})
            idle = [k for k, v in (rs.get('current') or {}).items() if not v]
            print('RESEARCH idle:', idle)
            for k in idle:
                print('  ', k, [o['key'] for o in rs['options'][k]])
            tr = await call(s, 'run_action', {'name': 'get_traditions', 'params': {'max_age_s': 60}})
            print('TRADITION unity', round(tr.get('unity', 0)), 'next', tr.get('next_tradition_cost'), 'avail', [a['key'] for a in tr.get('available_now', [])][:12])
            fo = await call(s, 'run_action', {'name': 'fleet_orders', 'params': {}})
            idle_f = [(f['fleet_id'], f['class'][10:], f.get('warning', '')[:20]) for f in fo.get('fleets', []) if not f['order'] and f['class'] in ('shipclass_constructor', 'shipclass_science_ship')]
            print('IDLE civil ships:', idle_f)
            # Automated science ships that lost their target (automate_fleet_order with no sub-order) are
            # stalled: re-post automate_science_ship or give survey_system orders. A MANUAL survey_planet_order
            # has no sub-order while the ship works on the body (campaign 9, fleet 372): never flag it.
            stuck = [f['fleet_id'] for f in fo.get('fleets', []) if f['class'] == 'shipclass_science_ship'
                     and f['order'] == 'automate_fleet_order' and not f.get('sub_order') and not f.get('mia')]
            print('SCIENCE stuck (automated, no sub-order: re-automate):', stuck)
            # Automated constructors also stall silently (campaign 6: Ganges idle 2215-2218 with 25 unbuilt
            # station sites, likely because minerals were never in surplus). Give them manual orders.
            cstuck = [f['fleet_id'] for f in fo.get('fleets', []) if f['class'] == 'shipclass_constructor'
                      and f['order'] == 'automate_fleet_order' and not f.get('sub_order') and not f.get('mia')]
            print('CONSTRUCTOR automation stalled (give manual orders):', cstuck)
            # A ship that is missing in action (emergency FTL, retreat) takes no orders until it is back: nothing to do
            mia = [(f['fleet_id'], f['name'], f['mia']['what'], 'back', f['mia']['back_on'], 'at', f['mia']['returns_to'])
                   for f in fo.get('fleets', []) if f.get('mia')]
            print('MISSING IN ACTION (wait, orders do nothing):', mia or 'none')
            print('WARN:', [(f['fleet_id'], f['warning'][:30]) for f in fo.get('fleets', []) if f.get('warning') and not f.get('mia')])
            pp = await call(s, 'run_action', {'name': 'list_popups', 'params': {}})
            print('POPUPS', [(x['player_event_id'], x['event']) for x in pp.get('popups', [])])
            dp = await call(s, 'run_action', {'name': 'list_diplomatic_proposals', 'params': {}})
            # only the ones waiting for OUR answer; anything else in our tables is shown apart and is not answerable
            pend = dp.get('pending') or []
            print('PROPOSALS to answer', [(x.get('key'), x.get('action'), 'from', x.get('proposer_name') or x.get('proposer'))
                                          for x in pend if x.get('awaiting_us')])
            other = [(x.get('key'), x.get('action'), x.get('direction')) for x in pend if not x.get('awaiting_us')]
            if other:
                print('PROPOSALS not ours to answer', other)
            es = await call(s, 'run_action', {'name': 'empire_stats', 'params': {}})
            print('NAVAL', es.get('naval_capacity_used'), '/', es.get('naval_capacity_max'), 'wars', es.get('wars_in_progress'))

if __name__ == "__main__": asyncio.run(main())
