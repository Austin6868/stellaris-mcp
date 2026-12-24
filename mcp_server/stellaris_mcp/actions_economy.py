"""Economy: the yearly economic review (structural balance, monthly trade plan, build options ranked by payback).

Minister 2026-12-02 (emperor: "why is there no economic plan, only patching?"): one call that reads the budget, stockpiles,
current monthly trades and live market prices and returns a plan, instead of re-deriving it by hand every year.

Data (checked on the 2410.01 save):
- country.budget.current_month.income / expenses {category: {resource: amount}} do NOT contain monthly market trades;
  those are in budget.current_month.trade_income / trade_expenses['monthly_trades'] (the game's own monthly trade cost).
- stockpiles: country.modules.standard_economy_module.resources.
- market prices: the market action's dry-run quote for one lot (includes the 30% market fee; prices move with volume).
- districts: section districts {type, level}; colony.districts lists a colony's districts; jobs: pop_jobs {type, workforce,
  planet}, 100 workforce = 1 job; job -> category (planet_metallurgists ...) from common/pop_jobs.
- strategic resource buildings (common/buildings/04_manufacturing_buildings.txt): crystal plant / chemical plant /
  refinery give +0.1 resource per industrial job (metallurgists + artisans) on the planet and cost 3 energy plus
  0.5 minerals per industrial job in upkeep - not a fixed output.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import actions_market
from .actions_core import _f_float, action

BASIC = ('energy', 'minerals', 'food', 'consumer_goods', 'alloys')
STRATEGIC = ('rare_crystals', 'volatile_motes', 'exotic_gases')
HORIZON = 24  # months the plan must hold for
DEFAULT_FLOORS = {'alloys': 3000, 'consumer_goods': 3000, 'trade': 3000}
FLOOR_MONTHS = 3  # default floor for other resources: this many months of gross expenses (at least 300)

# District type -> (resource, budget income category of its jobs)
DISTRICT_YIELD = {'energy': (('district_generator', 'district_hab_energy'), 'planet_technician'),
                  'minerals': (('district_mining', 'district_hab_mining'), 'planet_miners'),
                  'food': (('district_farming',), 'planet_farmers')}
STRATEGIC_BUILDING = {'rare_crystals': 'building_crystal_plant', 'volatile_motes': 'building_chemical_plant',
                      'exotic_gases': 'building_refinery'}
INDUSTRIAL_CATEGORIES = ('planet_metallurgists', 'planet_artisans')


def _sum_budget(block) -> dict:
    out = {}
    for cat in (block or {}).values():
        if isinstance(cat, dict):
            for r, v in cat.items():
                out[r] = out.get(r, 0.0) + _f_float(v)
    return out


def economy_state(s) -> dict:
    """Structural monthly income / expenses (no monthly trades), the monthly trades' effect, stockpiles."""
    _, c = s.country(str(s.player_country_id()))
    b = (c.get('budget') or {}).get('current_month') or {}
    inc, exp = _sum_budget(b.get('income')), _sum_budget(b.get('expenses'))
    trades = {r: _f_float(v) for r, v in ((b.get('trade_balance') or {}).get('monthly_trades') or {}).items()}
    # The budget holds what executed on the 1st of THIS month; an order cancelled since then still shows up (minister
    # 2487.10: 'monthly sell drains consumer goods 480' after that order had been removed earlier that month). Keep only
    # resources that still have a standing order; trade value stays as executed (its per-order split is not in the save).
    try:
        from . import actions_market
        standing = {t['resource'] for t in actions_market._monthly_trades(s)[0]}
        stale = {r: v for r, v in trades.items() if r != 'trade' and r not in standing}
        trades = {r: v for r, v in trades.items() if r not in stale}
    except Exception:  # noqa: BLE001
        stale = {}
    stock = {r: _f_float(v) for r, v in (((c.get('modules') or {}).get('standard_economy_module') or {}).get('resources') or {}).items()}
    res = sorted(set(inc) | set(exp) | set(stock) | set(trades))
    return {'income': inc, 'expenses': exp, 'net': {r: inc.get(r, 0.0) - exp.get(r, 0.0) for r in res},
            'monthly_trades_effect': trades, 'monthly_trades_cancelled': stale, 'stock': stock, 'budget': b}


def _quotes(ctx, resources) -> dict:
    """{resource: {'buy': trade per unit, 'sell': trade per unit}} from one-lot market dry-runs (None when refused)."""
    out = {}
    for r in resources:
        q = {}
        for side in ('buy', 'sell'):
            try:
                m = actions_market._market_trade(ctx, r, 1, side=side, dry_run=True)
                q[side] = m.get('trade_per_unit') if m.get('ok') else None
            except Exception:  # noqa: BLE001
                q[side] = None
        out[r] = q
    return out


def price_calibration(st: dict, current: list, quotes: dict) -> dict:
    """Scale the one-lot spot quotes by what the game charged on the 1st for the standing orders (minister 2409.11: the plan
    priced buys at quotes, planned net -0.0, but the game's budget charged -1040/month against +717 income: execution
    moves the price beyond the spot quote). buy factor = budget trade_expenses.monthly_trades.trade / sum(buy amount x buy
    quote); sell factor = trade_income.monthly_trades.trade / sum(sell amount x sell quote). Conservative: a buy never
    cheaper, a sale never dearer than the spot quote. The game's price-impact rule is TODO(RE): one factor per side, measured
    at the current volume, so a much bigger order still costs more than this."""
    b = st.get('budget') or {}

    def spent(key):
        return _f_float(((b.get(key) or {}).get('monthly_trades') or {}).get('trade', 0))

    def est(side):
        return sum((t['amount'] or 0) * ((quotes.get(t['resource']) or {}).get(side) or 0)
                   for t in current if t['side'] == side)
    out = {}
    for side, key, clamp in (('buy', 'trade_expenses', max), ('sell', 'trade_income', min)):
        e, a = est(side), spent(key)
        if e > 1 and a > 1:
            out[side] = {'factor': round(clamp(1.0, a / e), 3), 'game_charged': round(a), 'at_spot_quotes': round(e)}
        else:
            out[side] = {'factor': 1.0, 'game_charged': round(a), 'at_spot_quotes': round(e),
                         'note': f'no executed {side} orders to measure: spot quotes (first month will differ)'}
    adj = {r: {'buy': q['buy'] * out['buy']['factor'] if q.get('buy') is not None else None,
               'sell': q['sell'] * out['sell']['factor'] if q.get('sell') is not None else None}
           for r, q in quotes.items() if q}
    return {'factors': out, 'quotes': adj}


def _floor(r, exp, floors) -> float:
    if r in floors:
        return float(floors[r])
    if r in DEFAULT_FLOORS:
        return float(DEFAULT_FLOORS[r])
    return max(300.0, FLOOR_MONTHS * exp.get(r, 0.0))


def plan_trades(st: dict, quotes: dict, months_target: float, floors: dict) -> dict:
    """Monthly trade set: buy what structural deficits need beyond the allowed drawdown, finance it by selling the most
    valuable true surplus first, keep trade value above its floor over HORIZON months. Pure function (testable)."""
    net, stock, exp = st['net'], st['stock'], st['expenses']
    buys, sells, notes = {}, {}, []
    tradeable = [r for r in BASIC + STRATEGIC if quotes.get(r)]
    for r in tradeable:
        n, have, fl = net.get(r, 0.0), stock.get(r, 0.0), _floor(r, exp, floors)
        if n >= 0:
            continue
        # allowed monthly drawdown: stay above the floor for HORIZON months and keep >= months_target of runway
        allowed = max(0.0, min((have - fl) / HORIZON, have / months_target if months_target else 1e18))
        need = -n - allowed + max(0.0, (fl - have) / 12)  # below the floor already: also refill it within a year
        if need > 0.5:
            if quotes[r].get('buy') is None:
                notes.append(f'{r}: deficit {n:.1f}/month but the market refuses to sell it to us - build production')
            else:
                buys[r] = need
    cost = sum(a * quotes[r]['buy'] for r, a in buys.items())
    t_have, t_floor = stock.get('trade', 0.0), _floor('trade', exp, floors)
    t_room = net.get('trade', 0.0) + max(0.0, (t_have - t_floor) / HORIZON)  # trade we may spend per month
    gap = cost - t_room
    # Surplus we could sell every month: the structural net beyond a 10% margin only. A standing monthly sell must never
    # turn a resource's planned net negative (minister 2429.04: the plan sold 353 food/month against +83 net by also
    # spreading the 11.7k stock over HORIZON; the order outlived the plan, net fell, and by 2432.08 food was at 123,
    # -279/month). Stock above 2x the floor is reported as a one-off market sale instead.
    pool = []
    for r in tradeable:
        sp = quotes[r].get('sell')
        if sp is None or r in buys:
            continue
        fl = _floor(r, exp, floors)
        cap = max(0.0, 0.9 * net.get(r, 0.0))
        if cap > 0.5:
            pool.append((sp, r, cap))
        extra = stock.get(r, 0.0) - 2 * fl
        if extra > 100 and net.get(r, 0.0) >= 0:
            notes.append(f'{r}: {extra:.0f} above 2x its floor - sell once if trade is needed (market {{resource: {r}, side: sell}}), '
                         'not as a monthly order')
    for sp, r, cap in sorted(pool, reverse=True):  # most trade per unit first
        if gap <= 0:
            break
        amt = min(cap, gap / sp)
        sells[r] = amt
        gap -= amt * sp
    if gap > 0:
        # The buys cannot be financed: cut them instead of recommending a plan that drains trade value (2413: the applied
        # plan took trade from ~20k to 2k). Cut first where the stock lasts longest: (1) let that stock run down to zero over
        # HORIZON instead of holding its floor, (2) if still short, cut further - that resource will then run out.
        notes.append(f'cannot finance all buys: short {gap:.0f} trade/month even after selling the surplus - buys cut to what '
                     'trade can pay; the deficits need production (build_options)')

        def runway(r):
            n = net.get(r, 0.0)
            return stock.get(r, 0.0) / -n if n < 0 else float('inf')
        order = sorted(buys, key=runway, reverse=True)
        for stage in (1, 2):
            for r in order:
                if gap <= 0:
                    break
                price = quotes[r]['buy']
                keep = max(0.0, -net.get(r, 0.0) - stock.get(r, 0.0) / HORIZON) if stage == 1 else 0.0
                cut = min(max(0.0, buys[r] - keep), gap / price)
                if cut <= 0:
                    continue
                buys[r] -= cut
                gap -= cut * price
                n_after = net.get(r, 0.0) + buys[r]
                months = stock.get(r, 0.0) / -n_after if n_after < 0 else None
                notes.append(f'{r}: buy cut by {cut:.0f}/month' + (f' -> stock runs out in ~{months:.0f} months' if months else '')
                             + (' (below its floor)' if stage == 1 else ' (WILL RUN OUT: build production)'))
        cost = sum(a * quotes[r]['buy'] for r, a in buys.items())
    unused = {r: round(cap - sells.get(r, 0.0), 1) for _, r, cap in pool if cap - sells.get(r, 0.0) > 1}
    if unused:
        notes.append('surplus not needed for financing (kept, not dumped): ' +
                     ', '.join(f'{r} {a}/month' for r, a in unused.items()))
    flows = dict(net)
    for r, a in buys.items():
        flows[r] = flows.get(r, 0.0) + a
    for r, a in sells.items():
        flows[r] = flows.get(r, 0.0) - a
    flows['trade'] = net.get('trade', 0.0) - cost + sum(a * quotes[r]['sell'] for r, a in sells.items())
    proj = {}
    for r in sorted(set(tradeable) | {'trade'}):
        have, f = stock.get(r, 0.0), flows.get(r, 0.0)
        runway = None if f >= 0 else round(have / -f, 1)
        proj[r] = {'stock': round(have), 'structural_net': round(net.get(r, 0.0), 1), 'planned_net': round(f, 1),
                   'in_12_months': round(have + 12 * f), 'in_24_months': round(have + 24 * f),
                   'floor': round(_floor(r, exp, floors)), 'runway_months': runway,
                   'ok': have + HORIZON * f >= _floor(r, exp, floors) - 1 and (runway is None or runway >= months_target)}
    return {'buy': {r: round(a) for r, a in buys.items() if round(a) > 0},
            'sell': {r: round(a) for r, a in sells.items() if round(a) > 0},
            'trade_cost_per_month': round(cost), 'projection': proj, 'notes': notes}


def _job_categories() -> dict:
    """job type -> budget category (planet_artisans ...): the job's own resources = { category = ... } block.
    (A job file has other nested category keys, e.g. artisan's requisitioned variant; only the direct one counts.)"""
    from . import config
    from .clausewitz import parse_script
    out = {}
    for f in sorted((config.GAME_DIR / 'common' / 'pop_jobs').glob('*.txt')):
        try:
            d = parse_script(f.read_bytes())
        except Exception:  # noqa: BLE001
            continue
        for job, body in (d.items() if isinstance(d, dict) else ()):
            if not isinstance(body, dict):
                continue
            res = body.get('resources')
            if isinstance(res, list):  # repeated resources blocks: the first one that names a category
                res = next((x for x in res if isinstance(x, dict) and isinstance(x.get('category'), str)), None)
            cat = res.get('category') if isinstance(res, dict) else None
            if isinstance(cat, str):
                out[job] = cat
    return out


def _plan_colonies(s):
    me = str(s.player_country_id())
    P = (s._section('planets') or {}).get('planet') or {}
    C = s._section('colony') or s._section('colonies') or {}
    if hasattr(P, 'keys_matching'):  # lazily parsed: pre-filter on the raw owner line (parsed owner still checked)
        import re
        pairs = ((pid, P.get(pid)) for pid in P.keys_matching(re.compile(rb'\n\t\t\towner=' + me.encode() + rb'\r?\n')))
    else:
        pairs = P.items()
    for pid, p in pairs:
        if isinstance(p, dict) and str(p.get('owner')) == me and p.get('colony') is not None:
            col = C.get(str(p['colony'])) or {}
            if not col.get('colonizing_species'):
                yield int(pid), p, str(p['colony']), col


def build_options(ctx, s, st, quotes, resources, validate_buildings: int = 3) -> list:
    """Build options that add production of `resources`, with estimated monthly yield and payback (months)."""
    from .localisation import render
    D = s._section('districts') or {}
    inc_cat = (st['budget'].get('income') or {})
    exp_cat = (st['budget'].get('expenses') or {})
    mval = (quotes.get('minerals') or {}).get('buy') or 4.0  # value of a mineral spent on construction
    out = []
    pipe = ctx.pipe()
    cols = list(_plan_colonies(s))
    for r in resources:
        if r in DISTRICT_YIELD:
            types, job_cat = DISTRICT_YIELD[r]
            levels = sum(_f_float(d.get('level')) or 1 for d in D.values() if isinstance(d, dict) and d.get('type') in types)
            prod = _f_float((inc_cat.get(job_cat) or {}).get(r))
            upkeep = sum(sum(_f_float(v) for v in (exp_cat.get(f'planet_districts_{t[9:]}') or {}).values()) for t in types)
            if not levels or not prod:
                continue
            # staffed yield = output per filled job x jobs per district level (the plain empire average would also
            # count unstaffed jobs); the fill rate says how likely a new district gets staffed
            cats = _job_categories()
            filled = cap = 0.0
            for j in (s._section('pop_jobs') or {}).values():
                if isinstance(j, dict) and cats.get(j.get('type')) == job_cat:
                    filled += max(0.0, _f_float(j.get('workforce'))) / 100.0
                    cap += max(0.0, _f_float(j.get('max_workforce'))) / 100.0
            per = prod / filled * cap / levels if filled and cap else prod / levels
            fill = round(filled / cap, 2) if cap else None
            up = upkeep / levels
            val = (quotes.get(r) or {}).get('buy') or 1.0
            for pid, p, _cid, _col in cols:
                civ = _f_float(_col.get('civilian'))  # unemployed, pop units (100 = one job)
                res = pipe.build_dry_batch('district', list(types), planet_id=pid).get('results') or {}
                for t, rr in res.items():
                    msg = rr.get('msg') or ''
                    if not msg.startswith('game accepts'):
                        continue
                    import re
                    m = re.search(r'minerals ([0-9.]+)', msg)
                    cost = float(m.group(1)) if m else None
                    gain = per * val - up  # trade-equivalent per month (district upkeep in energy ~ 1:1)
                    out.append({'resource': r, 'planet_id': pid, 'planet': render(p.get('name')), 'kind': 'district', 'type': t,
                                'cost_minerals': cost, 'est_yield_per_month': round(per, 1), 'est_upkeep_energy': round(up, 1),
                                'payback_months': round(cost * mval / gain, 1) if cost and gain > 0 else None,
                                'order': {'name': 'build', 'params': {'kind': 'district', 'planet_id': pid, 'type': t}},
                                'jobs_filled_empire_wide': fill, 'planet_unemployed': round(civ),
                                'likely_staffed': civ >= 100,
                                'basis': f'{job_cat}: {prod:.0f} {r} from {filled:.0f} filled of {cap:.0f} jobs over {levels:.0f} district levels; '
                                         'yield assumes the new jobs get staffed (see jobs_filled_empire_wide / unemployed civilians)'})
                    break  # one district type per planet is enough
        elif r in STRATEGIC_BUILDING:
            cats = _job_categories()
            J = s._section('pop_jobs') or {}
            ind = {}
            for j in J.values():
                if isinstance(j, dict) and cats.get(j.get('type')) in INDUSTRIAL_CATEGORIES and _f_float(j.get('workforce')) > 0:
                    ind[str(j.get('planet'))] = ind.get(str(j.get('planet')), 0.0) + _f_float(j['workforce']) / 100.0
            rv = (quotes.get(r) or {}).get('buy') or 0.0
            ev = (quotes.get('energy') or {}).get('buy') or 1.0
            cands = []
            for pid, p, cid, _col in cols:
                jobs = ind.get(str(pid)) or ind.get(cid) or 0.0
                if jobs < 1:
                    continue
                gain = 0.1 * jobs * rv - 0.5 * jobs * mval - 3 * ev
                cands.append((gain, pid, p, jobs))
            cands.sort(key=lambda x: x[0], reverse=True)
            for gain, pid, p, jobs in cands[:max(validate_buildings, 0) or 3]:
                row = {'resource': r, 'planet_id': pid, 'planet': render(p.get('name')), 'kind': 'building', 'type': STRATEGIC_BUILDING[r],
                       'industrial_jobs': round(jobs, 1), 'est_yield_per_month': round(0.1 * jobs, 2),
                       'est_upkeep': {'energy': 3, 'minerals': round(0.5 * jobs, 1)},
                       'net_trade_value_per_month': round(gain, 1),
                       'verdict': 'worth it' if gain > 0 else 'buying is cheaper than producing (upkeep minerals cost more than the output)',
                       'basis': '+0.1 per industrial job on the planet, 3 energy + 0.5 minerals per industrial job upkeep (building file)'}
                if validate_buildings:
                    try:
                        from . import actions_planets
                        lbo = actions_planets._list_build_options(ctx, planet_id=pid)
                        hit = next((b for b in lbo.get('buildings') or [] if b.get('building') == STRATEGIC_BUILDING[r]), None)
                        row['game_check'] = hit.get('detail') if hit else 'not in the build list (no slot / tech / already built)'
                        if hit and hit.get('status') == 'ok':
                            row['order'] = {'name': 'build', 'params': {'kind': 'building', 'planet_id': pid, 'zone_id': hit['zone_id'],
                                                                         'type': STRATEGIC_BUILDING[r]}}
                    except Exception as e:  # noqa: BLE001
                        row['game_check'] = f'(check failed: {e})'
                out.append(row)
    # Minister 2422.12: mining districts were suggested on planets whose miners were full and nobody was unemployed - the new
    # jobs would only pull workers off other jobs. Planets with unemployed pops first.
    out.sort(key=lambda x: (x.get('likely_staffed') is False, x.get('payback_months') is None, x.get('payback_months') or 0,
                            -(x.get('net_trade_value_per_month') or 0)))
    return out


# Economy-power weight per unit of gross income (= victory score economy part; verified 2217 / 2413 against the save)
SCORE_WEIGHT = {'energy': 1, 'minerals': 1, 'food': 1, 'consumer_goods': 2, 'alloys': 4,
                'volatile_motes': 10, 'exotic_gases': 10, 'rare_crystals': 10}


def job_conversions(st: dict, quotes: dict) -> list:
    """Job categories that consume resources to make others (artisans: minerals -> CG, metallurgists: minerals -> alloys ...):
    market value in vs out and the victory-score points of the output. Minister 2415.10: artisans ate 931 minerals/month for CG
    that sold at 0.45 trade. Inputs are valued at the buy price when we are short of them (that is what replacing them costs),
    outputs at the sell price when we have a surplus of them, else the buy price. Score: economy power counts gross output,
    so consumed inputs do not lower it - converting minerals to CG / alloys raises the score even when it loses market value."""
    inc, exp = st['budget'].get('income') or {}, st['budget'].get('expenses') or {}
    net = st['net']

    def price(r, side):
        q = quotes.get(r) or {}
        return q.get(side) or q.get('buy') or q.get('sell') or 0.0
    out = []
    for cat in sorted(set(inc) & set(exp)):
        if not cat.startswith('planet_') or cat.startswith('planet_pop'):
            continue
        ins = {r: _f_float(v) for r, v in (exp.get(cat) or {}).items() if r in SCORE_WEIGHT and _f_float(v) > 0}
        outs = {r: _f_float(v) for r, v in (inc.get(cat) or {}).items() if r in SCORE_WEIGHT and _f_float(v) > 0}
        if not ins or not outs:
            continue
        v_in = sum(a * price(r, 'buy' if net.get(r, 0) < 0 else 'sell') for r, a in ins.items())
        v_out = sum(a * price(r, 'sell' if net.get(r, 0) > 0 else 'buy') for r, a in outs.items())
        score = sum(a * SCORE_WEIGHT[r] for r, a in outs.items())
        out.append({'jobs': cat, 'consumes': {r: round(a) for r, a in ins.items()}, 'produces': {r: round(a, 1) for r, a in outs.items()},
                    'market_value_in': round(v_in), 'market_value_out': round(v_out), 'market_net': round(v_out - v_in),
                    'score_points_from_output': round(score),
                    'verdict': ('loses market value' if v_out < v_in else 'gains market value') +
                               f'; output is worth {score:.0f} economy-power points (victory score)',
                    'lever': 'set_job_limit {planet_id, job, jobs} per planet (list_job_limits) - cutting it frees the inputs '
                             'but also removes those score points'})
    out.sort(key=lambda x: x['market_net'])
    return out


def unfilled_jobs(s, st: dict, resources) -> list:
    """Unfilled jobs that would produce the deficit resources (often cheaper than building districts). Minister 2415.10:
    farmer jobs half empty (Avalon 1.67/9, Serendipity 5.18/11, Thinis 4.71/9) while food was short."""
    from .localisation import render
    cats_of = {r: {c for c, v in (st['budget'].get('income') or {}).items() if isinstance(v, dict) and _f_float(v.get(r)) > 0}
               for r in resources}
    jc = _job_categories()
    # pop_jobs.planet is the COLONY id (2422.12: it was compared with planet ids, so no mineral vacancy was ever reported)
    ours = {cid: (pid, render(p.get('name'))) for pid, p, cid, _col in _plan_colonies(s)}
    rows = []
    for j in (s._section('pop_jobs') or {}).values():
        if not isinstance(j, dict):
            continue
        cat = jc.get(j.get('type'))
        hit = [r for r in resources if cat in cats_of[r]]
        if not hit or str(j.get('planet')) not in ours:
            continue
        filled, cap = _f_float(j.get('workforce')) / 100, _f_float(j.get('max_workforce')) / 100
        # filled > 0: our pops can work this job (empty drone / robot jobs on Earth were listed, 0 of 21, nobody can take them)
        if cap - filled >= 1 and filled > 0:
            pid, name = ours[str(j['planet'])]
            rows.append({'planet_id': pid, 'planet': name, 'job': j.get('type'), 'for': hit,
                         'filled': round(filled, 2), 'jobs': round(cap, 2), 'free': round(cap - filled, 2)})
    rows.sort(key=lambda r: -r['free'])
    return rows


def resource_jobs(s, st: dict, resource: str = 'minerals') -> dict:
    """Per colony: jobs that produce `resource` and jobs that consume it (budget categories with income / expense of it), filled /
    total / our cap, plus unemployed civilians. Minister 2422.12: minerals -213/month, artisans 1059 + metallurgists 731, mining
    jobs 87% filled empire-wide, and economy_plan suggested mining districts on planets whose miners were already full."""
    inc, exp = st['budget'].get('income') or {}, st['budget'].get('expenses') or {}
    prod_cats = {c for c, v in inc.items() if c.startswith('planet_') and isinstance(v, dict) and _f_float(v.get(resource)) > 0}
    cons_cats = {c for c, v in exp.items() if c.startswith('planet_') and isinstance(v, dict) and _f_float(v.get(resource)) > 0
                 and not c.startswith('planet_districts') and not c.startswith('planet_buildings')}
    jc = _job_categories()
    ours = {cid: (pid, p, col) for pid, p, cid, col in _plan_colonies(s)}
    per_cat = {}
    by_col = {}
    for jid, j in (s._section('pop_jobs') or {}).items():
        if not isinstance(j, dict) or str(j.get('planet')) not in ours:
            continue
        cat = jc.get(j.get('type'))
        if cat not in prod_cats and cat not in cons_cats:
            continue
        filled, cap = _f_float(j.get('workforce')) / 100, _f_float(j.get('max_workforce')) / 100
        lim = _f_float(j.get('workforce_limit')) / 100 if j.get('workforce_limit') is not None else cap
        if cap <= 0:
            continue
        a = per_cat.setdefault(cat, [0.0, 0.0])
        a[0] += filled
        a[1] += cap
        by_col.setdefault(str(j['planet']), []).append({'job': j.get('type'), 'job_id': int(jid), 'side': 'produces' if cat in prod_cats else 'consumes',
                                                       'filled': round(filled, 2), 'jobs': round(cap, 2), 'our_cap': round(lim, 2)})
    rate = {}
    for cat, (filled, _cap) in per_cat.items():
        amt = _f_float((inc if cat in prod_cats else exp).get(cat, {}).get(resource))
        rate[cat] = amt / filled if filled else None
    rows = []
    from .localisation import render
    for cid, jobs in by_col.items():
        pid, p, col = ours[cid]
        civ = _f_float(col.get('civilian'))
        prod = [x for x in jobs if x['side'] == 'produces']
        cons = [x for x in jobs if x['side'] == 'consumes']
        free_prod = sum(max(0.0, min(x['jobs'], x['our_cap']) - x['filled']) for x in prod)
        hints = []
        if free_prod >= 1 and civ >= 100:
            hints.append(f'{free_prod:.1f} producer jobs free and {civ:.0f} unemployed - they should fill; if not, the free jobs may need '
                         'another species / stratum')
        elif free_prod >= 1:
            hints.append(f'{free_prod:.1f} producer jobs free, unemployed {civ:.0f} (< 1 job = 100): set_favorite_job {{planet_id, job}} on the producer, or cap a '
                         'consumer job here (set_job_limit) so its workers move over')
        elif prod and civ >= 100:
            hints.append(f'producers full and {civ:.0f} unemployed: a new producer district / building here would be staffed')
        elif prod:
            hints.append(f'producers full, unemployed {civ:.0f} (< 1 job = 100): new producer districts here would stay empty unless pops move in or other jobs are capped')
        for x in cons:
            r = rate.get(jc.get(x['job']))
            if r and x['filled'] >= 1:
                x[f'{resource}_per_month'] = round(r * x['filled'], 1)
        rows.append({'planet_id': pid, 'planet': render(p.get('name')), 'unemployed': round(civ), 'pops': round(_f_float(col.get('num_pops'))),
                     'producers': prod, 'consumers': cons, 'hints': hints})
    rows.sort(key=lambda r: (-sum(max(0.0, x['jobs'] - x['filled']) for x in r['producers']), -r['unemployed']))
    # per filled job (budget category amount / filled jobs; 1 job = 100 workforce, the unit set_job_limit uses). For consumers
    # also what one job produces, so a cap can be weighed (minister 2445 had guessed 22 minerals per foundry job; the budget
    # says ~7.3)
    summary = {}
    for cat, (f, c) in per_cat.items():
        row = {'filled': round(f, 1), 'jobs': round(c, 1), 'fill': round(f / c, 2) if c else None,
               f'{resource}_per_filled_job': round(rate[cat], 2) if rate.get(cat) else None,
               'side': 'produces' if cat in prod_cats else 'consumes'}
        if cat in cons_cats and f:
            outs = {r: round(_f_float(v) / f, 2) for r, v in (inc.get(cat) or {}).items() if _f_float(v) > 0}
            row['produces_per_filled_job'] = outs
            row['score_points_per_filled_job'] = round(sum(v * SCORE_WEIGHT.get(r, 0) for r, v in outs.items()), 1)
        summary[cat] = row
    return {'resource': resource, 'empire': summary, 'planets': rows}


def _trade_changes(current: list, plan: dict) -> list:
    """Orders turning the current monthly trades into the plan: [(action, params)]."""
    want = {(r, 'buy'): a for r, a in plan['buy'].items()}
    want.update({(r, 'sell'): a for r, a in plan['sell'].items()})
    changes, seen = [], set()
    for t in current:
        key = (t['resource'], t['side'])
        if key in seen:  # duplicates of the same resource / side: drop the extras
            changes.append(('remove', {'action': 'remove', 'item_id': t['id']}))
            continue
        seen.add(key)
        a = want.get(key)
        if not a:
            changes.append(('remove', {'action': 'remove', 'item_id': t['id']}))
        elif abs(a - (t['amount'] or 0)) >= max(1, 0.05 * a):
            changes.append(('update', {'action': 'update', 'item_id': t['id'], 'amount': int(a), 'side': t['side']}))
    for (r, side), a in want.items():
        if (r, side) not in seen:
            changes.append(('add', {'action': 'add', 'resource': r, 'side': side, 'amount': int(a)}))
    return changes


@action('economy_plan', '年度经济规划（只读；apply=true 时会改动游戏：按规划改每月市场交易）。读预算各资源结构性收支（不含每月交易）、库存、现有每月交易、'
        '实时市场单价（一手 dry-run，含 30% 手续费），给出：(a) 每种资源结构性盈亏；(b) 推荐的每月交易：只买缺口里超出"允许消耗"的部分'
        '（库存 24 个月内不低于下限、跑道 >= months_target），用最值钱的真盈余卖出来付钱，贸易值也不低于下限，附 12 / 24 个月预测库存；'
        '(c) 消除缺口的建造选项（区划 / 战略资源建筑，带估算产量、花费、回本月数，战略资源建筑会算"自己产还是直接买"划算）。'
        '价格随成交量浮动，预测是估算；每年复查一次',
        params={'months_target': '每种资源至少撑多少个月（默认 12）',
                'floors': '库存下限覆盖，如 {"alloys": 5000}（默认 合金 / 消费品 / 贸易值 3000，其余 = 3 个月支出且至少 300）',
                'apply': 'true = 按推荐增删改每月交易（会改动游戏）', 'validate_buildings': '战略资源建筑用游戏校验前几颗星球（默认 3，0 = 不校验，较快）'},
        skip_verify_if=lambda ctx, *a, **k: not k.get('apply'))
def _economy_plan(ctx, months_target: float = 12, floors: dict | None = None, apply: bool = False, validate_buildings: int = 3) -> dict:
    s = ctx.snapshot(60)
    st = economy_state(s)
    q = _quotes(ctx, BASIC + STRATEGIC)
    current, _ = actions_market._monthly_trades(s)
    cal = price_calibration(st, current, q)
    plan = plan_trades(st, cal['quotes'], float(months_target), floors or {})
    plan['priced_at'] = ('spot quotes x what the game charged for the standing orders on the 1st (price_calibration); '
                         'rerun after the next 1st - a changed volume moves prices again')
    # calibration: what our quotes say the current trades cost vs what the game's budget says they cost
    est = sum((t['amount'] or 0) * ((q.get(t['resource']) or {}).get('buy' if t['side'] == 'buy' else 'sell') or 0) *
              (-1 if t['side'] == 'buy' else 1) for t in current)
    actual = st['monthly_trades_effect'].get('trade')
    deficits = [r for r, v in st['net'].items() if v < -0.5 and r in BASIC + STRATEGIC]
    out = {'snapshot_date': s.date,
           'structural': {r: {'income': round(st['income'].get(r, 0.0), 1), 'expenses': round(st['expenses'].get(r, 0.0), 1),
                              'net': round(st['net'].get(r, 0.0), 1), 'stock': round(st['stock'].get(r, 0.0))}
                          for r in BASIC + STRATEGIC + ('trade',)},
           'prices_trade_per_unit': q,
           'price_calibration': cal['factors'],
           'current_monthly_trades': current,
           'current_trades_trade_per_month': {'game_budget': actual, 'estimated_from_quotes': round(est),
                                              'note': 'game_budget = what executed on the 1st; quotes are one-lot spot prices now, after the orders of this month already moved the market (2492.10: -2626 vs -950). Per-order prices: game_alerts monthly_trade_price_drift'},
           'plan': plan,
           'trade_changes': [p for _, p in _trade_changes(current, plan)],
           'job_conversions': job_conversions(st, q),
           'unfilled_jobs_for_deficits': unfilled_jobs(s, st, deficits)[:20] if deficits else [],
           'build_options': build_options(ctx, s, st, q, deficits, int(validate_buildings)) if deficits else [],
           'note': 'structural = budget without monthly trades. Buys only cover what the stock cannot absorb; sells are the most valuable '
                   'surplus first and only as much as the buys need. Economy score counts gross income, so selling surplus does not cost score. '
                   'job_conversions: jobs that turn one resource into another, market value vs score points (cutting them is a trade-off). '
                   'unfilled_jobs_for_deficits: staff these (favorite job / resettle) before building new districts.'}
    if apply:
        done = []
        for _, p in _trade_changes(current, plan):
            try:
                r = actions_market._set_monthly_trade(ctx, **p)
                done.append({'params': p, 'ok': r.get('ok'), 'output': r.get('output')})
            except Exception as e:  # noqa: BLE001
                done.append({'params': p, 'ok': False, 'error': str(e)})
        out['applied'] = done
        out['ok'] = all(d.get('ok') for d in done)
    return out


@action('resource_jobs', '资源岗位报告（只读）：按星球列出产出某资源的岗位（矿工等）和消耗它的岗位（工匠 / 冶金等）——已填 / 总数 / 我方上限、'
        '每月消耗估算、失业人数，并说每颗星该怎么调（空岗位 + 失业 = 应该会填；空岗位无失业 = 收藏岗位或给消耗岗位封顶；'
        '岗位满 + 有失业 = 在这里新建产出区划会有人干；岗位满无失业 = 新建区划没人干）。全国汇总带每个已填岗位的产 / 耗量',
        params={'resource': '资源，默认 minerals', 'max_age_s': '快照最大陈旧秒数，默认 120'})
def _resource_jobs(ctx, resource: str = 'minerals', max_age_s: float = 120) -> dict:
    s = ctx.snapshot(max_age_s)
    st = economy_state(s)
    out = resource_jobs(s, st, str(resource))
    out.update(snapshot_date=s.date, net_per_month=round(st['net'].get(str(resource), 0.0), 1),
               monthly_trades=round(st['monthly_trades_effect'].get(str(resource), 0.0), 1), stock=round(st['stock'].get(str(resource), 0.0)),
               note='unemployed = colony civilians in pop units (100 = one job). Levers: set_job_limit / set_favorite_job / build '
                    '{kind: district} where producers are full and unemployed >= 100 / resettle_pops toward free producer jobs')
    return out


# ---------------- Planetary deficit logistics (budget category planet_resource_deficit) ----------------
_DEFICIT_RATE: dict = {}


def _deficit_rates() -> dict:
    """common/strategic_resources deficit_trade_conversion_mult per resource (energy / minerals / food 0.125, consumer goods
    0.25, alloys 0.5, motes / gases / crystals 1.25 ...), as positive trade per unit."""
    if _DEFICIT_RATE:
        return _DEFICIT_RATE
    import re
    from . import config
    txt = (config.GAME_DIR / 'common' / 'strategic_resources' / '00_strategic_resources.txt').read_text(encoding='utf-8-sig', errors='replace')
    heads = list(re.finditer(r'^(\w+)\s*=\s*\{', txt, re.M))
    for i, m in enumerate(heads):
        body = txt[m.end():heads[i + 1].start() if i + 1 < len(heads) else len(txt)]
        mm = re.search(r'deficit_trade_conversion_mult\s*=\s*(-?[\d.]+)', body)
        if mm:
            _DEFICIT_RATE[m.group(1)] = -float(mm.group(1))
    return _DEFICIT_RATE


def planet_deficit_costs(s) -> dict:
    """Trade paid each month to supply colonies whose local output of a resource is below their local upkeep (galaxy setting
    "Planetary Deficit Logistics Costs", default 1.0): sum over colonies and resources of -colony.profits[r] x rate[r].
    [verified 2440.11: 362.7 computed vs budget planet_resource_deficit 362.6]. Minister 2440.10 asked what this line was."""
    from .localisation import render
    rate = _deficit_rates()
    by_res, rows = {}, []
    for pid, p, _cid, col in _plan_colonies(s):
        for r, v in (col.get('profits') or {}).items():
            v = _f_float(v)
            if v < 0 and r in rate:
                cost = -v * rate[r]
                by_res[r] = by_res.get(r, 0.0) + cost
                rows.append({'planet_id': pid, 'planet': render(p.get('name')), 'resource': r, 'local_deficit': round(-v, 1),
                             'trade_per_month': round(cost, 1)})
    rows.sort(key=lambda x: -x['trade_per_month'])
    # Per planet (minister 2366.10: 456 trade/mo on this line and no idea which colonies to fix first)
    per = {}
    for x in rows:
        q = per.setdefault(x['planet_id'], {'planet_id': x['planet_id'], 'planet': x['planet'], 'trade_per_month': 0.0, 'resources': {}})
        q['trade_per_month'] += x['trade_per_month']
        q['resources'][x['resource']] = x['trade_per_month']
    by_planet = sorted(per.values(), key=lambda q: -q['trade_per_month'])
    for q in by_planet:
        q['trade_per_month'] = round(q['trade_per_month'], 1)
    _, c = s.country(None)
    budget = _f_float((((c.get('budget') or {}).get('current_month') or {}).get('expenses') or {}).get('planet_resource_deficit', {}).get('trade'))
    return {'total_trade_per_month': round(sum(by_res.values()), 1), 'budget_line': round(budget, 1),
            'by_resource': {r: round(v, 1) for r, v in sorted(by_res.items(), key=lambda x: -x[1])},
            'rate_per_unit': {r: rate[r] for r in by_res}, 'by_planet': by_planet[:12], 'planets_paying': len(by_planet),
            'top': rows[:12],
            'levers': 'produce the resource on the planet that consumes it (strategic resources cost 1.25 trade per unit short - '
                      'refineries / mining stations feed the empire stock, not the planet), or move the consuming buildings / jobs to '
                      'planets that produce it; the rate is a galaxy setting'}


@action('deficit_costs', 'Planetary Deficits budget line broken down per planet and resource (read-only): which colonies cause the '
        'trade-value "Planetary Deficits" cost and how much each. 行星缺口物流费（只读）：预算里的 planet_resource_deficit（每月贸易值）按星球 / 资源拆开——某殖民地本地某资源产出 < 本地消耗，'
        '缺口要从帝国其他地方运来，每单位按资源收贸易值（能量 / 矿物 / 食物 0.125，消费品 0.25，合金 0.5，战略资源 1.25）',
        params={'max_age_s': '快照最大陈旧秒数，默认 120'})
def _deficit_costs(ctx, max_age_s: float = 120) -> dict:
    s = ctx.snapshot(max_age_s)
    return {'snapshot_date': s.date, **planet_deficit_costs(s)}


# ---- one-off stockpile spends (minister gap 2371.04) ------------------------------------------------------------------
# Minister 2371.04: food 386 -> 65 and minerals 350 -> 123 in one month with a ledger net of +26 / +124 and no order of its
# own. The budget (current_month / last_month) has only the regular monthly categories: one-off costs are not in it. What
# the game charged for a queued build is in the save: construction.item_mgr.items.<id> = {queue, paying_country, progress,
# progress_needed, resources = {what was paid}, buildable_<kind> = {building | district | starbase_upgrade |
# ship_design_implementation | deposit, planet | starbase | orbitable}} (checked on the 2371.07 dump: building_clone_vats =
# 350 minerals + 350 food). Items stay until finished, so an item id that is new since the last record is a new charge.
STOCK_LEDGER = Path(__file__).resolve().parents[2] / '.claude' / 'skills' / 'stellaris-minister' / 'stock_ledger.json'
STOCK_LEDGER_KEEP = 240      # records kept (one per check date; the alerts check writes one every tick, ~2 game years)
UNEXPLAINED_ABS = 25.0       # a residual below this is forecast noise (mid-month changes to the budget)
UNEXPLAINED_REL = 0.05       # ... or below this share of the stock


def _month_index(d) -> int:
    y, m = str(d).split('.')[:2]
    return int(y) * 12 + int(m)


def paid_items(s, me=None) -> dict:
    """{item_id: {kind, what, planet_id, starbase_id, resources, progress, progress_needed, queue}}: construction items we pay for."""
    items = ((s._section('construction') or {}).get('item_mgr') or {}).get('items') or {}
    me = str(s.player_country_id() if me is None else me)
    out = {}
    for iid, it in (items.items() if isinstance(items, dict) else []):
        if not isinstance(it, dict) or str(it.get('paying_country')) != me:
            continue
        kind, b = next(((k[len('buildable_'):], v) for k, v in it.items() if k.startswith('buildable_')), (None, None))
        b = b if isinstance(b, dict) else {}
        orb = b.get('orbitable') if isinstance(b.get('orbitable'), dict) else {}
        sdi = b.get('ship_design_implementation') if isinstance(b.get('ship_design_implementation'), dict) else {}
        what = b.get('building') or b.get('district') or b.get('starbase_upgrade') or b.get('starbase_building') or \
            b.get('starbase_module') or b.get('megastructure') or (f"design {sdi['design']}" if sdi.get('design') is not None else None) or \
            (f"deposit {b['deposit']}" if b.get('deposit') is not None else None)
        planet, sb = b.get('planet', orb.get('planet')), b.get('starbase', orb.get('starbase'))
        res = {r: round(_f_float(v), 2) for r, v in (it.get('resources') or {}).items() if _f_float(v)}
        out[str(iid)] = {'kind': kind, 'what': what, 'planet_id': None if planet is None else int(planet),
                         'starbase_id': None if sb is None else int(sb), 'resources': res,
                         'progress': round(_f_float(it.get('progress')), 1), 'progress_needed': round(_f_float(it.get('progress_needed')), 1),
                         'queue': it.get('queue')}
    return out


def _load_ledger() -> list:
    try:
        d = json.loads(STOCK_LEDGER.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return []
    recs = d.get('records') if isinstance(d, dict) else None  # load_game resets the file to {}
    return [r for r in recs if isinstance(r, dict) and r.get('date')] if isinstance(recs, list) else []


def record_stock_ledger(s) -> list:
    """Append (or refresh) today's record {date, stock, net (this month's budget forecast incl. monthly trades), items (paid_items)}
    and return all records, oldest first. Records dated after today (a load to an earlier date) are dropped."""
    st = economy_state(s)
    net = {r: round(st['net'].get(r, 0.0) + st['monthly_trades_effect'].get(r, 0.0), 2)
           for r in set(st['net']) | set(st['monthly_trades_effect']) if not r.endswith('_research')}
    rec = {'date': s.date, 'stock': {r: round(v, 1) for r, v in st['stock'].items()}, 'net': net, 'items': paid_items(s)}
    recs = [r for r in _load_ledger() if str(r['date']) < str(s.date)] + [rec]
    recs = recs[-STOCK_LEDGER_KEEP:]
    try:
        STOCK_LEDGER.parent.mkdir(parents=True, exist_ok=True)
        STOCK_LEDGER.write_text(json.dumps({'records': recs}, ensure_ascii=False), encoding='utf-8')
    except OSError:
        pass
    return recs


def _item_row(iid, it, names, auto) -> dict:
    row = {'item_id': int(iid) if str(iid).isdigit() else iid, 'kind': it.get('kind'), 'what': it.get('what'), 'paid': it.get('resources') or {}}
    if it.get('planet_id') is not None:
        row['planet_id'] = it['planet_id']
        row['planet'] = names.get(str(it['planet_id']))
        if auto and it['planet_id'] in auto:
            row['planet_automation'] = auto[it['planet_id']]
    if it.get('starbase_id') is not None:
        row['starbase_id'] = it['starbase_id']
    return row


def stock_interval(a: dict, b: dict, names=None, auto=None) -> dict:
    """What moved the stock between two ledger records a (older) and b: stock change, the budget forecast at a times the
    month starts passed, build items new since a (charged in between), items gone (finished, or cancelled = refund), and the
    residual nothing here explains."""
    names, auto = names or {}, auto or {}
    months = max(0, _month_index(b['date']) - _month_index(a['date']))
    # research is not stockpiled (it flows into the projects): stock only
    res = sorted(r for r in set(a.get('stock') or {}) | set(b.get('stock') or {}) if not r.endswith('_research'))
    change = {r: round((b['stock'].get(r) or 0.0) - (a['stock'].get(r) or 0.0), 1) for r in res}
    ledger = {r: round((a.get('net') or {}).get(r, 0.0) * months, 1) for r in res}
    ia, ib = a.get('items') or {}, b.get('items') or {}
    new = [_item_row(i, ib[i], names, auto) for i in ib if i not in ia]
    gone = [{**_item_row(i, ia[i], names, auto), 'progress_then': f"{ia[i].get('progress')}/{ia[i].get('progress_needed')}"}
            for i in ia if i not in ib]
    charged = {}
    for row in new:
        for r, v in row['paid'].items():
            charged[r] = round(charged.get(r, 0.0) - v, 1)
    unexplained = {}
    for r in res:
        resid = change[r] - ledger[r] - charged.get(r, 0.0)
        if abs(resid) >= max(UNEXPLAINED_ABS, UNEXPLAINED_REL * abs(a['stock'].get(r) or 0.0)):
            unexplained[r] = round(resid, 1)
    moved = [r for r in res if abs(change[r] - ledger[r]) >= UNEXPLAINED_ABS]
    return {'from': a['date'], 'to': b['date'], 'month_starts': months,
            'stock_change': {r: change[r] for r in moved}, 'ledger_forecast': {r: ledger[r] for r in moved},
            'build_charges': charged, 'new_builds': new, 'builds_gone': gone, 'unexplained': unexplained}


def _automation_by_planet(ctx) -> dict:
    """{planet_id: bool} from the live game (list_planet_automation); {} without a pipe."""
    try:
        from . import actions_automation
        rows = actions_automation._list_planet_automation(ctx).get('colonies') or []
        return {r['planet_id']: r['automation'] for r in rows if r.get('automation') is not None}
    except Exception:  # noqa: BLE001
        return {}


@action('stock_changes', 'One-off stockpile spends between checks (read-only): per interval between two ledger records, the stock '
        'change vs the budget forecast (this month\'s net incl. monthly trades x month starts passed), every build we paid for that '
        'was queued in between (building / district / upgrade / blocker / ship / starbase, with the game\'s own charge from the save '
        'and whether planet automation is on for that planet), builds gone (finished or cancelled), and the residual nothing explains '
        '(left over: outposts, decisions, event options, one-off market trades, edict activation, resettlement). Also every build '
        'in our queues now with what was paid. Records are written by every alerts check (war_loop / tick) and by this call. '
        '一次性库存支出（只读）：两次记录之间库存变化 vs 预算预测、期间新排的建造及游戏实际扣的资源、是否开了星球自动化、无法解释的余额',
        params={'last': 'how many recent intervals with a stock move / charge to show (quiet ones are skipped), default 12', 'since': "optional date 'YYYY.MM.DD': one interval from the "
                'newest record on or before it to now', 'max_age_s': '快照最大陈旧秒数，默认 120'})
def _stock_changes(ctx, last: int = 12, since: str | None = None, max_age_s: float = 120) -> dict:
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    recs = record_stock_ledger(s)
    P = (s._section('planets') or {}).get('planet') or {}
    pids = {str(it['planet_id']) for r in recs for it in (r.get('items') or {}).values() if it.get('planet_id') is not None}
    names = {pid: render((P.get(pid) or {}).get('name')) for pid in pids}
    auto = _automation_by_planet(ctx)
    out = {'snapshot_date': s.date, 'records': len(recs), 'first_record': recs[0]['date']}
    if since:
        base = [r for r in recs if str(r['date']) <= str(since)]
        if not base:
            out['refused'] = f"no ledger record on or before {since}; the oldest is {recs[0]['date']}"
        else:
            out['intervals'] = [stock_interval(base[-1], recs[-1], names, auto)]
    else:
        rows = [stock_interval(a, b, names, auto) for a, b in zip(recs, recs[1:])]
        busy = [r for r in rows if r['stock_change'] or r['new_builds'] or r['builds_gone'] or r['unexplained']]
        out['intervals'] = busy[::-1][:max(1, int(last))]
        out['quiet_intervals_skipped'] = len(rows) - len(busy)
    out['in_queue_now'] = [{**_item_row(i, it, names, auto), 'progress': f"{it['progress']}/{it['progress_needed']}"}
                           for i, it in sorted(recs[-1]['items'].items(), key=lambda kv: -sum((kv[1].get('resources') or {}).values()))]
    out['note'] = ('build_charges = what the game took when the item was queued (save construction items, paying_country = us); a '
                   'cancel refunds it. A new build on a planet with planet_automation true was queued by automation unless you '
                   'queued it yourself (set_planet_automation turns it off). unexplained = stock change - forecast - build charges, '
                   f'shown when >= {UNEXPLAINED_ABS:.0f} or {UNEXPLAINED_REL:.0%} of the stock: not a queued build. '
                   + ('Only one record yet: intervals start with the next check.' if len(recs) < 2 else ''))
    return out
