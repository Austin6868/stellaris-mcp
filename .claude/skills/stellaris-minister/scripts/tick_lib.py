"""Quarter tick, one collection path and pure renderers.

collect() asks the MCP server for the data of the requested domains (one server for the whole tick); render_domain /
alerts / render_brief / facts / diff_facts are pure functions over the collected dict (no I/O, unit-tested with plain
dicts). tick.py is the CLI, econsum.py a thin wrapper. State helpers (floors, per-reader last-seen pointer, history) sit
at the bottom: they only read / write the state file they are given.

Call -> domain map (every call the old econsum.main() / tick.extra() made is here, none dropped):
  header       get_empire_summary, lifecycle_status, empire_stats, war_status
  economy      list_monthly_trades, growth_report, income_by_category
  science      get_research, get_traditions, fleet_orders, idle_report
  constructors fleet_orders, list_outpost_targets, list_station_targets, idle_report
  colonies     idle_report, list_colony_targets, growth_report
  fleet        fleet_orders, list_leaders
  diplomacy    list_countries, victory_status, list_diplomatic_proposals, galactic_community, federation_status
  events       list_popups
A call shared by several domains is made once.
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]  # repo root
STATE_FILE = Path(__file__).resolve().parents[1] / 'tick_state.json'  # skill dir of this checkout
DOMAINS = ['economy', 'science', 'constructors', 'colonies', 'fleet', 'diplomacy', 'events']
RESEARCH_KEYS = ('physics_research', 'society_research', 'engineering_research')
HISTORY_CAP = 16
RUNWAY_MONTHS = 24
UNEMPLOYED_LIMIT = 200
CAP_AHEAD_MONTHS = 6  # a stock reaching its cap within one 6-month wait (minister 2489.02: alloys sat at the cap for six months)
DEFICIT_ALERT = 150   # trade/mo on the planet_resource_deficit budget line (minister 2366.10: 456 went unnoticed)

# name -> (tool, args)
CALLS = {
    'summary': ('get_empire_summary', {'max_age_s': 0}),
    'lifecycle': ('run_action', {'name': 'lifecycle_status', 'params': {}}),
    'stats': ('run_action', {'name': 'empire_stats', 'params': {}}),
    'war': ('run_action', {'name': 'war_status', 'params': {'max_age_s': 60}}),
    'trades': ('run_action', {'name': 'list_monthly_trades', 'params': {'max_age_s': 60}}),
    'growth': ('run_action', {'name': 'growth_report', 'params': {}}),
    'deficits': ('run_action', {'name': 'deficit_costs', 'params': {}}),
    'situations': ('run_action', {'name': 'list_situations', 'params': {'approaches': False}}),
    'research': ('get_research', {'max_age_s': 60}),
    'traditions': ('run_action', {'name': 'get_traditions', 'params': {'max_age_s': 60}}),
    'fleet_orders': ('run_action', {'name': 'fleet_orders', 'params': {}}),
    'leaders': ('run_action', {'name': 'list_leaders', 'params': {}}),
    'idle_report': ('run_action', {'name': 'idle_report', 'params': {}}),
    'outposts': ('list_outpost_targets', {'max_age_s': 60}),
    'stations': ('run_action', {'name': 'list_station_targets', 'params': {'max_age_s': 60}}),
    'colony_targets': ('run_action', {'name': 'list_colony_targets', 'params': {}}),
    'countries': ('list_countries', {'max_age_s': 60}),
    'victory': ('run_action', {'name': 'victory_status', 'params': {}}),
    'proposals': ('run_action', {'name': 'list_diplomatic_proposals', 'params': {}}),
    'galcom': ('run_action', {'name': 'galactic_community', 'params': {}}),
    'federation': ('run_action', {'name': 'federation_status', 'params': {}}),
    'income': ('run_action', {'name': 'income_by_category', 'params': {}}),
    'popups': ('run_action', {'name': 'list_popups', 'params': {}}),
    'caps': ('run_action', {'name': 'stockpile_caps', 'params': {'max_age_s': 60}}),
    'monsters': ('run_action', {'name': 'beatable_monsters', 'params': {}}),
}
DOMAIN_CALLS = {
    'header': ['summary', 'lifecycle', 'stats', 'war'],
    'economy': ['trades', 'growth', 'deficits', 'situations', 'caps', 'income'],
    'science': ['research', 'traditions', 'fleet_orders', 'idle_report'],
    'constructors': ['fleet_orders', 'outposts', 'stations', 'idle_report'],
    'colonies': ['idle_report', 'colony_targets', 'growth'],
    'fleet': ['fleet_orders', 'leaders', 'monsters'],
    'diplomacy': ['countries', 'victory', 'proposals', 'galcom', 'federation'],
    'events': ['popups'],
}
# idle_report `what` kinds by domain (a kind we do not know is shown with the colonies)
IDLE_KIND_DOMAIN = {
    'research_idle': 'science', 'tradition_adoptable': 'science', 'perk_pickable': 'science', 'science_ship_no_scientist': 'science',
    'anomalies_waiting': 'science', 'dig_sites_waiting': 'science',
    'idle_ship': 'constructors', 'automation_stalled': 'constructors', 'construction_order_dropped': 'constructors',
    'colony_build_queue_empty': 'colonies', 'queued_build_cannot_be_built': 'colonies', 'queued_builds_exceed_stock': 'colonies',
    'leader_idle_paying_upkeep': 'colonies', 'council_vacant': 'colonies', 'envoy_idle': 'colonies',
    'agenda_ready': 'colonies', 'agenda_not_set': 'colonies',
    'popups_pending': 'events',
}
# `what` kinds the alerts already cover through their own rule (popups, research, tradition, idle ships, council)
IDLE_COVERED = {'popups_pending', 'research_idle', 'tradition_adoptable', 'idle_ship', 'council_vacant'}
IDLE_DRILL = {
    'colony_build_queue_empty': 'run_action growth_report', 'leader_idle_paying_upkeep': 'run_action list_leaders',
    'envoy_idle': 'run_action list_leaders', 'perk_pickable': 'run_action pick_ascension_perk',
    'science_ship_no_scientist': 'run_action fleet_orders', 'automation_stalled': 'run_action fleet_orders',
    'anomalies_waiting': 'run_action list_anomalies -> research_anomaly',
    'dig_sites_waiting': 'run_action list_dig_sites -> excavate_site',
    'agenda_ready': 'run_action launch_agenda, then list_agendas -> set_agenda', 'agenda_not_set': 'run_action list_agendas -> set_agenda',
}
CIVIL = ('shipclass_constructor', 'shipclass_science_ship')
UNDER_WAY_SHOWN = 8
STALL_DAYS = 30   # two snapshots closer than this prove nothing about a ship that has not moved


async def call(s, name, args):
    r = await s.call_tool(name, args)
    t = '\n'.join(getattr(c, 'text', '') for c in r.content)
    try:
        return json.loads(t)
    except Exception:
        return {'_raw': t[:300]}


def server_params():
    from mcp import StdioServerParameters
    return StdioServerParameters(command=sys.executable, args=['-m', 'stellaris_mcp.server'], cwd=str(ROOT / 'mcp_server'),
                                 env={'PYTHONPATH': str(ROOT / 'mcp_server'), 'PYTHONIOENCODING': 'utf-8'})


def calls_for(domains=None) -> list[str]:
    """Names of the calls needed for these domains (header always), each once, in a stable order."""
    want = ['header'] + [d for d in DOMAINS if domains is None or d in domains]
    out: list[str] = []
    for d in want:
        for c in DOMAIN_CALLS[d]:
            if c not in out:
                out.append(c)
    return out


async def collect(s, domains=None, call_fn=None) -> dict:
    """data = {call name: result}. Only the calls of the requested domains (None = all); a failing call is stored as
    {'_error': text} so one broken read does not hide the rest."""
    fn = call_fn or call
    data: dict = {}
    for c in calls_for(domains):
        tool, args = CALLS[c]
        try:
            data[c] = await fn(s, tool, args)
        except Exception as e:  # noqa: BLE001 - keep the tick going
            data[c] = {'_error': f'{type(e).__name__}: {e}'[:200]}
    return data


# ---------------------------------------------------------------- helpers over the collected dict
def _g(data, key) -> dict:
    v = data.get(key)
    return v if isinstance(v, dict) else {}


def _fleets(data) -> list[dict]:
    return [f for f in _g(data, 'fleet_orders').get('fleets', []) if isinstance(f, dict)]


def _under_way(data) -> list[dict]:
    """Fleets the save shows moving (flying or charging a jump), longest trip first."""
    return sorted((f for f in _fleets(data) if f.get('movement')), key=lambda f: -(f.get('arrives_in_days') or 0))


def _day_no(date) -> int | None:
    """Game date 'Y.M.D' as a day count (12 months of 30 days); None when it is not a date."""
    try:
        y, m, d = (int(x) for x in str(date).split('.'))
    except ValueError:
        return None
    return y * 360 + (m - 1) * 30 + d - 1


def _idle_items(data, domain) -> list[dict]:
    return [t for t in _g(data, 'idle_report').get('todo', []) if IDLE_KIND_DOMAIN.get(t.get('what'), 'colonies') == domain]


def _net(e) -> dict:
    # monthly_net = the budget's balance + the monthly market orders (the balance alone leaves the orders out:
    # 2207.08 energy printed +47.9 while the stock fell 16 a month).
    return e.get('monthly_net') or e.get('monthly_balance') or {}


def runway(summary) -> list[tuple[str, float, float, float]]:
    """(resource, stock, monthly net, months) for every stockpiled resource with a negative net and under RUNWAY_MONTHS."""
    st, mb = summary.get('stockpile', {}) or {}, _net(summary)
    out = []
    for k in sorted(set(st) | set(mb)):
        bal = mb.get(k, 0) or 0
        if bal < 0 and k not in RESEARCH_KEYS:
            months = (st.get(k, 0) or 0) / -bal
            if months < RUNWAY_MONTHS:
                out.append((k, st.get(k, 0) or 0, bal, months))
    return out


def _idle_civil(data, cls) -> list[dict]:
    return [f for f in _fleets(data) if not f.get('order') and f.get('class') == cls]


def _stuck(data, cls) -> list[str]:
    # Automated ships that lost their target (automate_fleet_order with no sub-order) are stalled. A MANUAL
    # survey_planet_order has no sub-order while the ship works on the body (campaign 9, fleet 372): never flag it.
    return [f['fleet_id'] for f in _fleets(data) if f.get('class') == cls
            and f.get('order') == 'automate_fleet_order' and not f.get('sub_order') and not f.get('mia')]


def _mia(data) -> list[dict]:
    return [f for f in _fleets(data) if f.get('mia')]


def _warned(data) -> list[dict]:
    return [f for f in _fleets(data) if f.get('warning') and not f.get('mia')]


def _no_commander(data) -> list[dict]:
    """Real combat fleets without a commander: class military (stations, civilians, transports have other classes) and the
    game's own "没有指挥官" warning (same notion as fleet_orders); a fleet missing in action is waiting, not neglected."""
    return [f for f in _fleets(data) if f.get('class') == 'shipclass_military' and '没有指挥官' in (f.get('warning') or '')
            and not f.get('mia')]


def _outpost_orders(data) -> list[dict]:
    """Outpost build orders of our constructors (target class shipclass_starbase): the current order and the queued ones.
    The target's `system_id` comes from fleet_orders when the server adds it; without it the system name is the key."""
    out = []
    for f in _fleets(data):
        cur = f.get('order_target')
        for state, o in [('current', cur)] + [('queued', q) for q in (f.get('queued_orders') or [])]:
            if isinstance(o, dict) and o.get('class') == 'shipclass_starbase':
                name = o.get('system') or o.get('planet') or '?'
                sid = o.get('system_id')
                out.append({'key': str(sid) if sid is not None else f'name:{name}', 'sid': sid, 'system': name,
                            'fleet_id': f.get('fleet_id'), 'ship': f.get('name'), 'state': state, 'price': o.get('price'),
                            'jumps': o.get('jumps'), 'building': bool(o.get('building')), 'progress': o.get('progress'),
                            'paid': o.get('paid')})
    return out


def _outpost_cost(data, stock, order) -> tuple[str, str]:
    """(cost label, affordable no/unknown) of one queued outpost. fleet_orders puts an estimate for its distance on the order
    (`price`, `jumps`); an older server only has one price next to our border (kind base = game files, last_paid = the last
    order that was paid, paid_now). The game prices per jump and cost modifiers change it, so the figure is never called
    exact; `no` only when the stock does not even cover that figure."""
    pr = _g(data, 'fleet_orders').get('outpost_price')
    own = order.get('price')
    res = own or (pr.get('resources') if isinstance(pr, dict) else None)
    if not res:
        return 'cost unknown (no price read)', 'unknown'
    bits = ', '.join(f'{k} {v:g}' for k, v in sorted(res.items()))
    kind = pr.get('kind') if isinstance(pr, dict) else None
    what = {'base': 'base from the game files', 'last_paid': 'last paid', 'paid_now': 'just paid'}.get(kind, str(kind))
    where = (f"estimate for {order['jumps']} jump{'s' * (order['jumps'] > 1)}" if own and order.get('jumps')
             else 'distance adds influence')
    lab = f'cost ~ {{{bits}}} ({what}; {where}, modifiers change it)'
    short = [f'{k} {round(stock.get(k) or 0)} < {v:g}' for k, v in sorted(res.items()) if k in stock and (stock.get(k) or 0) < v]
    return lab, ('no (' + ', '.join(short) + ')') if short else 'unknown'


def _ready_outposts(data) -> list[dict]:
    return [x for x in _g(data, 'outposts').get('targets', []) if x.get('fully_surveyed')]


def _next_cost(tr) -> float | None:
    c = tr.get('next_tradition_cost')
    if isinstance(c, dict):
        c = c.get('unity')
    return float(c) if isinstance(c, (int, float)) else None


def _awaiting(data) -> list[dict]:
    return [x for x in (_g(data, 'proposals').get('pending') or []) if x.get('awaiting_us')]


def _unvoted(data) -> list[dict]:
    return [v for v in (_g(data, 'galcom').get('voting') or []) if not v.get('our_vote')]


def _unemployed(data) -> list[tuple]:
    gr = _g(data, 'growth')
    return [(p.get('planet_id'), p.get('name'), int(p.get('civilians') or 0)) for p in gr.get('planets', [])
            if int(p.get('civilians') or 0) > UNEMPLOYED_LIMIT]


def caps_ahead(data) -> list[dict]:
    """stockpile_caps rows at the cap or reaching it within CAP_AHEAD_MONTHS."""
    return [x for x in _g(data, 'caps').get('resources', []) or []
            if x.get('at_cap') or (x.get('months_to_cap') is not None and x['months_to_cap'] <= CAP_AHEAD_MONTHS)]


def _cap_text(x) -> str:
    head = f"{x['resource']} {x['stock']} of ~{x['cap_estimate']} (+{x['net_per_month']}/mo)"
    return head + (' AT CAP - income wasted' if x.get('at_cap') else f" reaches the cap in ~{x['months_to_cap']:g} months")


def near_cap_text(data) -> str:
    """'trade: 70000/70000 CAPPED; alloys: 33000/35000' from stockpile_caps near_cap (stocks at >= 90% of the cap)."""
    return '; '.join(f"{x['resource']}: {x['stock']}/{x['cap_estimate']}" + (' CAPPED' if x.get('capped') else '')
                     for x in _g(data, 'caps').get('near_cap', []) or [])


def _stock12(data) -> list[dict]:
    return _g(data, 'growth').get('empire', {}).get('stockpile_over_12_months_income', []) or []


def _wars(data):
    return _g(data, 'stats').get('wars_in_progress')


def war_lines(ws: dict | None) -> list[str]:
    """WAR line per war we are in and one OCCUPIED line (minister gap 2442.12); nothing at peace with nothing held.
    `ws` = the war_status action's result."""
    if not ws:
        return []
    if not isinstance(ws, dict) or '_error' in ws or '_raw' in ws:
        why = (ws.get('_error') or ws.get('_raw')) if isinstance(ws, dict) else ws
        return [f"WAR ? (war_status failed: {str(why)[:120]})"]
    L = []
    for w in ws.get('wars') or []:
        al = ', '.join(str(a.get('name') or a.get('country_id')) for a in w.get('allies') or [])
        en = ', '.join(str(x.get('name') or x.get('country_id')) for x in w.get('enemies') or [])
        L.append(f"WAR {w.get('name')} ({w.get('our_side')}" + (f", allies {al}" if al else '') + f") vs {en}: "
                 f"exhaustion us {w.get('our_exhaustion_pct')}% / them {w.get('their_exhaustion_pct')}%")
    occ, cols, arm = ws.get('occupied_systems') or [], ws.get('occupied_colonies') or [], ws.get('enemy_armies_landed') or []
    if occ or cols or arm:
        bits = []
        if occ:
            bits.append('systems ' + ', '.join(f"{o.get('system')} ({o.get('controller_name')})" for o in occ))
        if cols:
            bits.append('colonies ' + ', '.join(f"{c.get('planet')} ({c.get('controller_name')})" for c in cols))
        if arm:
            bits.append('armies landed ' + ', '.join(f"{a.get('planet')}: {a.get('armies')} {a.get('owner_name')} ({a.get('health')} hp)"
                                                      for a in arm))
        L.append('OCCUPIED ' + ' | '.join(bits) + ' -> run_action list_occupied_colonies')
    return L


def war_state(ws: dict | None) -> dict | None:
    """What a loop compares to notice a war / occupation change; None when war_status could not be read."""
    if not isinstance(ws, dict) or 'wars' not in ws:
        return None
    return {'wars': sorted(str(w.get('war_id')) for w in ws.get('wars') or []),
            'occupied_systems': sorted(str(o.get('system_id')) for o in ws.get('occupied_systems') or []),
            'occupied_colonies': sorted(str(c.get('planet_id')) for c in ws.get('occupied_colonies') or []),
            'armies_landed_on': sorted({str(a.get('planet_id')) for a in ws.get('enemy_armies_landed') or []})}


def war_names(ws: dict | None) -> dict:
    """{war_id: war name} of the wars in a war_status result ({} when unreadable)."""
    if not isinstance(ws, dict) or 'wars' not in ws:
        return {}
    return {str(w.get('war_id')): str(w.get('name') or w.get('war_id')) for w in ws.get('wars') or []}


# the game's message types for a war ending (common/message_types/00_message_types.txt)
PEACE_MESSAGE_TYPES = ('WAR_ENDED', 'DIPLO_ACTION_OFFER_PEACE')


def peace_lines(prev_names: dict, ws: dict | None, messages=None, date=None, days: int = 90) -> list[str]:
    """'PEACE: war <name> ended (<outcome>)' per war in prev_names that war_status no longer lists (minister 2470.08: a
    status-quo peace was only noticed 20 days later, through a false 'invasion FAILED'). Outcome = the text of our
    WAR_ENDED / DIPLO_ACTION_OFFER_PEACE messages of the last `days` days; [] when war_status is unreadable."""
    if not isinstance(ws, dict) or 'wars' not in ws:
        return []
    now = war_names(ws)
    gone = [(wid, name) for wid, name in (prev_names or {}).items() if wid not in now]
    if not gone:
        return []
    today = _day_no(date) if date else None
    texts = []
    for m in messages or []:
        if not isinstance(m, dict) or str(m.get('type')) not in PEACE_MESSAGE_TYPES or not m.get('text'):
            continue
        md = _day_no(m.get('date')) if m.get('date') else None
        if today is not None and md is not None and not (0 <= today - md <= days):
            continue
        t = f"{m.get('date')}: {' '.join(str(m.get('text')).split())[:160]}"
        if t not in texts:
            texts.append(t)
    outcome = '; '.join(texts[-3:]) if texts else 'outcome not in our messages - get_events'
    return [f"PEACE: war {name} ({wid}) ended ({outcome})" for wid, name in gone]


def fleet_side(owner_id, ws: dict | None) -> str:
    """warsum label for a foreign empire's fleet: EN = enemy in one of our wars, AL = ally in one, NB = empire not in
    a war with us (or the war status is unknown), ?? = owner unknown (minister 2442.12: allies were all shown as EN)."""
    if owner_id in (None, ''):
        return '??'
    o = str(owner_id)
    ws = ws if isinstance(ws, dict) else {}
    if o in {str(x) for x in ws.get('enemy_ids') or []}:
        return 'EN'
    if o in {str(x) for x in ws.get('ally_ids') or []}:
        return 'AL'
    return 'NB'


WAR_STATE_LABELS = {'wars': 'wars', 'occupied_systems': 'our systems held by others',
                    'occupied_colonies': 'our colonies held by others', 'armies_landed_on': 'our planets with foreign armies'}


def war_state_changes(old: dict | None, new: dict | None) -> list[str]:
    """'<label>: +a -b' per key that changed; [] when either side is unknown."""
    if old is None or new is None:
        return []
    out = []
    for k, label in WAR_STATE_LABELS.items():
        a, b = set(old.get(k) or []), set(new.get(k) or [])
        if a != b:
            out.append(f"{label}: " + ' '.join([f'+{x}' for x in sorted(b - a)] + [f'-{x}' for x in sorted(a - b)]))
    return out


# ---------------------------------------------------------------- full renderers (the old tick's lines, by domain)
def _economy(data) -> list[str]:
    e, L = _g(data, 'summary'), []
    L.append(f"DATE {e.get('date')} rank {e.get('victory_rank')} mil {round(e.get('military_power', 0) or 0)} tech {e.get('tech_power')} "
             f"pops {e.get('pops_internal')} planets {e.get('num_planets')}")
    L += war_lines(data.get('war'))
    st, own, mt = e.get('stockpile', {}) or {}, e.get('monthly_balance', {}) or {}, e.get('monthly_trades', {}) or {}
    mb = _net(e)
    basic = ['energy', 'minerals', 'food', 'consumer_goods', 'alloys', 'unity', 'influence', 'trade']
    # strategic and any other resource we hold or make (minister 2382.09: they were missing), zero rows left out
    extra = sorted(k for k in set(st) | set(mb) if k not in basic and k not in RESEARCH_KEYS
                   and isinstance(st.get(k, 0), (int, float)) and isinstance(mb.get(k, 0), (int, float))
                   and (st.get(k) or mb.get(k)))
    for k in basic + extra:
        split = f' = own {own.get(k, 0):+} and monthly trades {mt[k]:+}' if mt.get(k) else ''
        L.append(f'  {k}: {round(st.get(k, 0))} ({mb.get(k, 0):+}/mo{split})')
    L.append(f"  research/mo {mb.get('physics_research')} {mb.get('society_research')} {mb.get('engineering_research')}")
    low = [f'{k} {round(stock)} ({bal:+}) ~{months:.0f} mo' for k, stock, bal, months in runway(e)]
    L.append(f'LOW RUNWAY (<{RUNWAY_MONTHS} mo, monthly trades included): {low or "none"}')
    lt = _g(data, 'trades')
    L.append(f"MONTHLY ORDERS: {[(t['id'], t['side'], t['resource'], t['amount']) for t in lt.get('trades', [])]}")
    for t in lt.get('trades', []):
        if t.get('would_run_at_price_now') is False:
            L.append(f"  PRICE LIMIT: order {t['id']} ({t['side']} {t['resource']}) would not run at today's price {t['unit_price_now']} "
                     f"(limit {t['price']:g})")
    pc = lt.get('price_changes') or {}
    moved = [x for x in pc.get('orders', []) if abs(x['trade_per_month_change']) >= 1]
    if moved:
        L.append(f"  ORDER PRICES vs last month (trade value/mo, same amounts): total {pc['total_trade_per_month_change']:+}; " + '; '.join(
            f"{x['side']} {x['resource']} {x['trade_per_month_change']:+} ({x['unit_prev']} on {x['prev_date']} -> {x['unit_now']})"
            for x in moved))
    for u in lt.get('unfilled', []):
        L.append(f"  NOT FILLED: {u.get('text')}")
    for u in lt.get('skipped_last_month', []):
        L.append(f"  SKIPPED LAST MONTH: {u.get('text')}")
    bb = lt.get('buy_budget') or {}
    if bb.get('short'):
        L.append(f"  TRADE SHORT: {_trade_short_text(bb)}")
    elif bb.get('short') is None and bb.get('unpriced_ids'):
        L.append(f"  TRADE UNKNOWN: order(s) {bb['unpriced_ids']} unpriced - budget incomplete: trade value {_n(bb.get('trade_stock'))} "
                 f"vs buys at least ~{_n(bb.get('buys_cost_est'))}; short is unknown (market dry run the order, run_action list_monthly_trades)")
    elif bb.get('tight'):
        L.append(f"  TRADE TIGHT: trade value {_n(bb.get('trade_stock'))} covers the monthly buys ~{_n(bb.get('buys_cost_est'))} "
                 f"only at stale prices (orders {bb.get('stale_price_ids')}): prices may have risen - check with a market dry run")
    L.append(f"STOCKPILE >12mo income (spend it): {[(x['resource'], x['stock']) for x in _stock12(data)]}")
    if 'caps' in data:
        ca = caps_ahead(data)
        L.append(f"CAP AHEAD (<= {CAP_AHEAD_MONTHS} mo, sell / spend before the wait): {'; '.join(_cap_text(x) for x in ca) or 'none'}")
        nc = near_cap_text(data)
        if nc:
            L.append(f"STOCK CAPS (a market trade into a capped stock is lost): {nc}")
    d = _g(data, 'deficits')
    if d.get('total_trade_per_month'):
        top = [(q['planet'], q['trade_per_month'], max(q['resources'], key=q['resources'].get)) for q in d.get('by_planet', [])[:4]]
        L.append(f"PLANET DEFICITS {d['total_trade_per_month']} trade/mo on {d.get('planets_paying')} planets "
                 f"(produce it where it is consumed; run_action deficit_costs): {top}")
    ds = _deficit_situations(data)
    if ds:
        L.append('DEFICIT SITUATIONS: ' + ' | '.join(_deficit_text(x) for x in ds))
    return L


def _sell(u: dict) -> str:
    """Key suffix for a skipped sell: a resource can have a buy and a sell, and both can be skipped."""
    return ':sell' if (u.get('ordered') or 0) < 0 else ''


def _trade_short_text(bb: dict) -> str:
    unp = f" (order(s) {bb['unpriced_ids']} unpriced - budget incomplete: at least this month's spend)" if bb.get('unpriced_ids') else ''
    return (f"trade value {_n(bb.get('trade_stock'))} is under the monthly buys ~{_n(bb.get('buys_cost_est'))}{unp}: on the "
            f"1st the game skips an order - raise trade value, shrink / drop a buy, or add a sell")


def _mod_label(k: str, v) -> str:
    m = re.fullmatch(r'pop_(\w+?)_bonus_workforce_mult', k)
    if m and isinstance(v, (int, float)):
        return f"{m.group(1).split('_')[-1]} workforce {v * 100:+.0f}%"
    if k.endswith('_mult') and isinstance(v, (int, float)):
        return f'{k} {v * 100:+.0f}%'
    return f'{k} {_n(v)}'


def _deficit_situations(data) -> list[dict]:
    return [x for x in _g(data, 'situations').get('situations', []) or [] if 'deficit' in str(x.get('type') or '')]


def _deficit_text(x: dict) -> str:
    on, maybe = [], []
    for e in x.get('stage_effects') or []:
        labels = [_mod_label(k, v) for k, v in (e.get('modifier') or {}).items()]
        (on if e.get('applies') else maybe if e.get('applies') is None else []).extend(labels)
    eff = ', '.join(on) or 'no penalty that applies to us'
    if maybe:
        eff += f" (unknown whether it applies: {', '.join(maybe)})"
    name = str(x.get('type') or '').removeprefix('situation_').replace('_', ' ')
    ch = x.get('last_month_change')
    return (f"{name} progress {_n(x.get('progress'))}" + (f" ({ch:+g} last month)" if isinstance(ch, (int, float)) else '')
            + f", stage {x.get('stage_key') or x.get('stage')}" + (f" until {_n(x['stage_ends_at'])}" if x.get('stage_ends_at') is not None else '')
            + f": now {eff}. Progress falls 5/mo only with income >= 0, 1/mo with a stock and negative income")


def _civil_line(data, cls) -> str:
    return f"IDLE civil ships: {[(f['fleet_id'], f['class'][10:], f.get('warning', '')[:20]) for f in _idle_civil(data, cls)]}"


def _idle_report_line(data, domain, always=False) -> list[str]:
    items = _idle_items(data, domain)
    if not items and not always:
        return []
    return [f"IDLE REPORT: {json.dumps({'count': len(items), 'todo': items}, ensure_ascii=False)[:600]}"]


def _dangerous_research(rs) -> list[dict]:
    """get_research dangerous_now (servers before it: the dangerous flag on the queue rows)."""
    if isinstance(rs.get('dangerous_now'), list):
        return [x for x in rs['dangerous_now'] if isinstance(x, dict)]
    auto = rs.get('auto_research') or {}
    return [{'area': a, 'tech': r.get('key'), 'position': i, 'auto_research': bool(auto.get(a)), 'progress_pct': r.get('progress_pct')}
            for a, rows in (rs.get('current') or {}).items() for i, r in enumerate(rows or [])
            if isinstance(r, dict) and r.get('dangerous')]


def _dangerous_text(x) -> str:
    where = 'being researched' if not x.get('position') else f"queued #{x['position'] + 1}"
    pct = f", {x['progress_pct']}%" if x.get('progress_pct') is not None else ''
    auto = 'auto-research ON (it picked this by AI weight)' if x.get('auto_research') else 'auto-research off'
    return f"DANGEROUS research in {x['area']}: {x['tech']} ({where}{pct}); {auto}"


def _science(data) -> list[str]:
    L = []
    rs = _g(data, 'research')
    idle = [k for k, v in (rs.get('current') or {}).items() if not v]
    L.append(f'RESEARCH idle: {idle}')
    for x in _dangerous_research(rs):
        L.append('WARN ' + _dangerous_text(x))
    for k in idle:
        L.append(f"   {k} {[o['key'] for o in (rs.get('options') or {}).get(k, [])]}")
    tr = _g(data, 'traditions')
    L.append(f"TRADITION unity {round(tr.get('unity', 0))} next {tr.get('next_tradition_cost')} avail "
             f"{[a['key'] for a in tr.get('available_now', [])][:12]}")
    L.append(_civil_line(data, 'shipclass_science_ship'))
    # Automated with no sub-order = the game's auto-survey found nothing in reach (minister 2366: 5 ships flagged right
    # after re-automating). Re-automating does not help; give a survey_system order or move / reassign the ship.
    L.append(f"SCIENCE stuck (automated, no target: auto-survey has nothing in reach, re-automating does not help - "
             f"survey_system a specific system, move or reassign): {_stuck(data, 'shipclass_science_ship')}")
    return L + _idle_report_line(data, 'science')


def _constructors(data) -> list[str]:
    L = [_civil_line(data, 'shipclass_constructor')]
    # Automated constructors also stall silently (campaign 6: Ganges idle 2215-2218 with 25 unbuilt
    # station sites, likely because minerals were never in surplus). Give them manual orders.
    L.append(f"CONSTRUCTOR automation stalled (give manual orders): {_stuck(data, 'shipclass_constructor')}")
    L.append(f"OUTPOST ready: {[(x['system_id'], x['name'], x['jumps']) for x in _ready_outposts(data)][:8]}")
    oo = _outpost_orders(data)
    L.append(f'OUTPOSTS on order ({len(oo)}); the price is paid when an order starts, a queued one that cannot be paid then vanishes silently:')
    stock = _g(data, 'summary').get('stockpile', {}) or {}
    for o in oo:
        head = f"  outpost {o['sid'] if o['sid'] is not None else '?'} {o['system']}: fleet {o['fleet_id']} {o['ship']}"
        if o['state'] == 'current' and (o['building'] or o['paid']):
            # fleet_orders 2217.02: Stratal at progress 83, paid influence 67 + alloys 90, was shown as "paid when it starts"
            paid = ', '.join(f'{k} {v:g}' for k, v in sorted((o['paid'] or {}).items()))
            L.append(f"{head}, under way" + (f", progress {o['progress']:g}" if o.get('progress') else '')
                     + (f', paid {{{paid}}}' if paid else ''))
        elif o['state'] == 'current':
            L.append(f'{head}, current order, not started yet (paid when work starts)')
        else:
            lab, aff = _outpost_cost(data, stock, o)
            L.append(f'{head}, queued; {lab}; affordable now: {aff}')
    st = _g(data, 'stations')

    # Rank unbuilt stations by deposit size (d_energy_4 -> 4); energy first. 100 minerals, 1 energy upkeep each.
    def _dep(x):
        d = (x.get('deposits') or [''])[0]
        n = int(d.rsplit('_', 1)[-1]) if d[-1:].isdigit() else 0
        return (0 if 'energy' in d else 1, -n)
    # Targets a constructor is already building / has queued are not "unbuilt": the game accepts a duplicate order.
    sts = sorted((x for x in st.get('targets', []) if not x.get('ordered')), key=_dep)
    # The count comes from the constructors' orders: the game leaves most claimed planets out of `targets`.
    so = st.get('stations_ordered') or {}
    L.append(f"STATIONS unbuilt ({len(sts)}, best first; on order: {so.get('building', 0)} building + {so.get('queued', 0)} queued): "
             f"{[(x['planet_id'], x['name'], (x.get('deposits') or ['?'])[0]) + ((f"short {x['short_by']}",) if x.get('affordable') is False else ()) for x in sts][:10]}")
    return L + _idle_report_line(data, 'constructors')


def _fleet(data) -> list[str]:
    # A ship that is missing in action (emergency FTL, retreat) takes no orders until it is back: nothing to do
    mia = [(f['fleet_id'], f['name'], f['mia']['what'], f"return date {f['mia']['back_on']} has passed, still missing")
           if f['mia'].get('overdue') else
           (f['fleet_id'], f['name'], f['mia']['what'], 'back', f['mia']['back_on'], 'at', f['mia']['returns_to']) for f in _mia(data)]
    st = _g(data, 'stats')
    # Under way is not stalled: a long route shows the same order for years (colony ship 1924, 2.5 years). The stall
    # check is in diff_facts, between two snapshots.
    way = [(f['fleet_id'], f.get('name'), str(f.get('class'))[10:], f['movement'], 'to', f.get('heading_to'), 'arrives', f.get('arrives'))
           for f in _under_way(data)]
    more = f' (+{len(way) - UNDER_WAY_SHOWN} more)' if len(way) > UNDER_WAY_SHOWN else ''
    return [f'MISSING IN ACTION (wait, orders do nothing): {mia or "none"}',
            f'UNDER WAY (moving, leave alone): {way[:UNDER_WAY_SHOWN] or "none"}{more}',
            f"NO COMMANDER (military fleets): {[(f['fleet_id'], f.get('name')) for f in _no_commander(data)] or 'none'}",
            f"WARN: {[(f['fleet_id'], f['warning'][:30]) for f in _warned(data)]}",
            f"NAVAL {st.get('naval_capacity_used')} / {st.get('naval_capacity_max')}{_naval_seat_note(st)} wars {st.get('wars_in_progress')}",
            _monsters_line(data)]


def _monsters_line(data) -> str:
    """Space monsters our strongest fleet beats 2:1, inside our borders or 1 jump out (minister 2258.11)."""
    rows = [(m['fleet_id'], m.get('name'), m.get('type'), m.get('power'), m.get('system')) for m in _g(data, 'monsters').get('beatable', [])]
    return (f'MONSTERS beatable (run_action hunt_monsters, dry run first): {rows[:6]}' + (f' (+{len(rows) - 6} more)' if len(rows) > 6 else '')
            if rows else 'MONSTERS beatable: none')


def _naval_seat_note(st) -> str:
    ds = st.get('naval_defense_seat') if isinstance(st.get('naval_defense_seat'), dict) else {}
    if not ds.get('vacant'):
        return ''
    return (f" (commander seat EMPTY: cap -25%, ~{ds.get('max_if_filled_est')} when filled - assign_council "
            f"position {ds.get('position_id')}; naval_capacity_breakdown for the parts)")


def _events(data) -> list[str]:
    return [f"POPUPS {[(x['player_event_id'], x['event']) for x in _g(data, 'popups').get('popups', [])]}"]


def _n(v):
    return f'{v:.1f}'.rstrip('0').rstrip('.') if isinstance(v, (int, float)) and not isinstance(v, bool) else v


def _victory_line(vs: dict) -> str:
    """Our own numbers first and in full (minister 2382.09: the 400-character cut dropped computed_last_month /
    saved_minus_last_month and years_left), then the rest of victory_status, cut."""
    us = vs.get('us') or {}
    eb = us.get('economy_breakdown') or {}
    pts = {k: round(v) if isinstance(v, (int, float)) else v for k, v in (us.get('points') or {}).items()}
    parts = [f"rank {us.get('rank')}"]
    if us.get('rank_among_regular_empires') is not None:
        parts.append(f"rank_among_regular_empires {us['rank_among_regular_empires']}")
    parts.append(f"score {_n(us.get('score'))}")
    if vs.get('years_left') is not None:
        parts.append(f"years_left {_n(vs['years_left'])}")
    elif vs.get('past_victory_year'):
        parts.append(f"past victory year +{_n(vs.get('years_past_victory_year'))}y (game runs on)")
    parts.append(f'points {pts}')
    eco = [f'{k} {_n(eb[k])}' for k in ('saved_economy_power', 'computed', 'computed_last_month', 'saved_minus_last_month')
           if k in eb]
    if eco:
        parts.append('economy ' + ' '.join(eco))
    since = (us.get('history') or {}).get('since_previous')
    if since:
        parts.append(f'since_previous {since}')
    rest = {k: v for k, v in vs.items() if k not in ('note', 'formula', 'us', 'years_left',
                                                   'years_past_victory_year', 'past_victory_year')}
    return f"VICTORY: {', '.join(parts)} | {json.dumps(rest, ensure_ascii=False)[:300]}"


def _income_facts(data) -> dict | None:
    """{'category/resource': amount}; None when the report failed (never read as "all income gone")."""
    inc = _g(data, 'income').get('income')
    return {f'{c}/{r}': v for c, row in inc.items() for r, v in row.items()} if isinstance(inc, dict) and inc else None


def lost_income(data, old: dict | None) -> list[str]:
    """Income sources (category / resource) that paid at the last look, or last month, and pay nothing now."""
    now = _income_facts(data)
    if now is None:
        return []
    gone = {f"{x['category']}/{x['resource']}": x['was'] for x in _g(data, 'income').get('lost_since_last_month') or []}
    gone.update({k: v for k, v in ((old or {}).get('income') or {}).items() if k not in now})
    return [f"{k.split('/')[1]} {v:+g} from {k.split('/')[0]}" for k, v in sorted(gone.items())]


def _capped(xs: list[str], n: int = 6) -> str:
    return '; '.join(xs[:n]) + (f'; and {len(xs) - n} more' if len(xs) > n else '')


def _cohesion_text(fd: dict, old: dict | None) -> str:
    """'cohesion -100 (-12 since 2325.07.01), experience 3500: 100 to level 3'"""
    o = (old or {}).get('federation') or {}
    ch = ''
    if o.get('id') == fd.get('federation_id') and isinstance(o.get('cohesion'), (int, float)):
        ch = f" ({fd['cohesion'] - o['cohesion']:+.0f} since {(old or {}).get('date') or 'the last look'})"
    t = f"cohesion {fd['cohesion']:.0f}{ch}, level {fd.get('level')}, experience {fd.get('experience')}"
    if fd.get('experience_above_level_loss') is not None:
        t += f", {fd['experience_above_level_loss']:g} above losing level {fd.get('level')}"
    if fd.get('experience_to_next_level') is not None:
        t += f", {fd['experience_to_next_level']:g} to level {int(fd['level']) + 1}"
    return t


def _diplomacy(data) -> list[str]:
    pend = _g(data, 'proposals').get('pending') or []
    # only the ones waiting for OUR answer; anything else in our tables is shown apart and is not answerable
    L = [f"PROPOSALS to answer {[(x.get('key'), x.get('action'), 'from', x.get('proposer_name') or x.get('proposer')) for x in pend if x.get('awaiting_us')]}"]
    other = [(x.get('key'), x.get('action'), x.get('direction')) for x in pend if not x.get('awaiting_us')]
    if other:
        L.append(f'PROPOSALS not ours to answer {other}')
    ct = _g(data, 'countries')
    L.append(f"COUNTRIES: {[(c['country_id'], c['name'][:20], c.get('military_power_vs_us')) for c in ct.get('countries', []) if not c.get('is_player')]}")
    vs = _g(data, 'victory')
    L.append(_victory_line(vs))
    gc = _g(data, 'galcom')
    L.append(f"GALCOM voting: {[(v.get('resolution_id'), v.get('type'), 'our_vote', v.get('our_vote')) for v in (gc.get('voting') or [])]} "
             f"passed: {gc.get('passed')} proposed: {[(p.get('resolution_id'), p.get('type'), p.get('our_stance')) for p in (gc.get('proposed') or [])][:6]}")
    fd = _g(data, 'federation')
    if fd.get('in_federation') and isinstance(fd.get('cohesion'), (int, float)):
        rep = 'none (EMPTY POST)' if fd.get('representative_vacant') else (fd.get('representative') or {}).get('name')
        L.append(f"FEDERATION: {_cohesion_text(fd, None)}; our representative: {rep}")
    return L


def _colonies(data) -> list[str]:
    L = _idle_report_line(data, 'colonies', always=True)
    L.append(f"COUNCIL VACANT (fill now): {[(t.get('position_id'), t.get('type'), t.get('cost') or 'no known penalty') for t in _g(data, 'idle_report').get('todo', []) if t.get('what') == 'council_vacant']}")
    ct = _g(data, 'colony_targets')
    L.append(f"COLONY TARGETS: {[(t['planet_id'], t['name'], t['planet_class']) for t in ct.get('targets', [])]} need_outpost_first: {len(ct.get('need_outpost_first', []))}")
    gr = _g(data, 'growth')
    civ = [(p['name'], int(p.get('civilians') or 0), p.get('empty_zone_slots'), p.get('free_building_slots_approx')) for p in gr.get('planets', [])]
    L.append(f'UNEMPLOYED (civilians total {sum(c[1] for c in civ)}; build jobs if >{UNEMPLOYED_LIMIT} on a planet): {[c for c in civ if c[1] > UNEMPLOYED_LIMIT]}')
    return L


_RENDER = {'economy': _economy, 'science': _science, 'constructors': _constructors, 'fleet': _fleet, 'events': _events,
           'diplomacy': _diplomacy, 'colonies': _colonies}


def render_domain(data: dict, domain: str) -> list[str]:
    return _RENDER[domain](data)


def render_full(data: dict, domains=None) -> list[str]:
    out: list[str] = []
    for d in DOMAINS:
        if domains is None or d in domains:
            out += render_domain(data, d)
    return out


# ---------------------------------------------------------------- alerts
def _a(domain, key, text, drill):
    return {'domain': domain, 'key': key, 'text': text, 'drill': drill}


def alerts(data: dict, floors: dict | None = None, steward_line: str | None = None, old: dict | None = None) -> list[dict]:
    """One entry per actionable condition. Only the domains present in `data` are looked at. `old` = the facts of this
    reader's last look: lost income and the cohesion change are measured against it."""
    floors = floors or {}
    out: list[dict] = []
    e = _g(data, 'summary')
    if 'summary' in data:
        for k, stock, bal, months in runway(e):
            out.append(_a('economy', f'runway:{k}', f'low runway: {k} {round(stock)} ({bal:+.1f}/mo) ~{months:.0f} months', 'get_empire_summary'))
        st = e.get('stockpile', {}) or {}
        for k, fl in sorted(floors.items()):
            if fl is not None and k in st and (st.get(k) or 0) < fl:
                out.append(_a('economy', f'floor:{k}', f'{k} {round(st[k])} under its floor {fl:g}', 'get_empire_summary'))
    if 'trades' in data:
        for u in _g(data, 'trades').get('unfilled', []):
            out.append(_a('economy', f"order_unfilled:{u.get('resource') or u.get('text')}{_sell(u)}", f"monthly order not filled: {u.get('text')}",
                          'run_action list_monthly_trades'))
        st = e.get('stockpile', {}) or {}
        for u in _g(data, 'trades').get('skipped_last_month', []):
            r = u.get('resource')
            have = f' (stock now: {r} {round(st[r])})' if r in st and isinstance(st[r], (int, float)) else ''
            out.append(_a('economy', f"order_skipped_last_month:{r or u.get('text')}{_sell(u)}",
                          f"monthly order skipped last month: {u.get('text')}{have}", 'run_action list_monthly_trades'))
        bb = _g(data, 'trades').get('buy_budget') or {}
        if bb.get('short'):
            out.append(_a('economy', 'trade_short_for_buys', _trade_short_text(bb), 'run_action list_monthly_trades'))
    for x in _deficit_situations(data) if 'situations' in data else []:
        out.append(_a('economy', f"deficit_situation:{x.get('type')}", _deficit_text(x), 'run_action list_situations'))
    d = _g(data, 'deficits') if 'deficits' in data else {}
    if (d.get('total_trade_per_month') or 0) >= DEFICIT_ALERT:
        top = ', '.join(f"{q['planet']} {q['trade_per_month']}" for q in d.get('by_planet', [])[:3])
        out.append(_a('economy', 'planet_deficits', f"planet deficits cost {d['total_trade_per_month']} trade/mo (top: {top})",
                      'run_action deficit_costs'))
    for x in caps_ahead(data) if 'caps' in data else []:
        out.append(_a('economy', f"cap_ahead:{x['resource']}", _cap_text(x) + ' - sell (market / set_monthly_trade) or spend it',
                      'run_action stockpile_caps'))
    if 'growth' in data:
        s12 = _stock12(data)
        if s12:
            out.append(_a('economy', 'stockpile12', 'stockpile over 12 months of income: ' + ', '.join(f"{x['resource']} {x['stock']}" for x in s12),
                          'run_action growth_report'))
        for pid, name, civ in _unemployed(data):
            out.append(_a('colonies', f'unemployed:{pid}', f'{name}: {civ} unemployed (build jobs)', 'run_action growth_report'))
    if 'research' in data:
        rs = _g(data, 'research')
        for k, v in (rs.get('current') or {}).items():
            if not v:
                out.append(_a('science', f'research_idle:{k}', f'research slot {k} idle ({len((rs.get("options") or {}).get(k, []))} options)', 'get_research'))
        for x in _dangerous_research(rs):
            out.append(_a('science', f"dangerous_research:{x['area']}:{x['tech']}", _dangerous_text(x),
                          'run_action switch_research (and set_auto_research on:false)'))
    if 'traditions' in data:
        tr = _g(data, 'traditions')
        cost = _next_cost(tr)
        if cost is not None and (tr.get('unity') or 0) >= cost and tr.get('available_now'):
            out.append(_a('science', 'tradition', f"tradition affordable: unity {round(tr['unity'])} >= {round(cost)}, "
                          f"{len(tr['available_now'])} available", 'run_action adopt_tradition'))
    if 'fleet_orders' in data:
        for f in _idle_civil(data, 'shipclass_constructor'):
            out.append(_a('constructors', f"idle_ship:{f['fleet_id']}", f"constructor {f['fleet_id']} idle", 'run_action fleet_orders'))
        for f in _idle_civil(data, 'shipclass_science_ship'):
            out.append(_a('science', f"idle_ship:{f['fleet_id']}", f"science ship {f['fleet_id']} idle", 'run_action fleet_orders'))
        st = sorted(_stuck(data, 'shipclass_science_ship'))
        if st:
            out.append(_a('science', 'science_no_target:' + ','.join(str(i) for i in st),
                          f'{len(st)} automated science ship(s) {st} have no target: auto-survey found nothing in reach, '
                          're-automating does not help - survey_system a specific system, move or reassign', 'run_action survey_system'))
        for i in _stuck(data, 'shipclass_constructor'):
            out.append(_a('constructors', f'constructor_stalled:{i}', f'constructor {i} automation stalled (give manual orders)', 'run_action fleet_orders'))
        # a ship missing in action takes no orders until it is back: no alert
        for f in _no_commander(data):
            out.append(_a('fleet', f"no_commander:{f['fleet_id']}", f"military fleet {f['fleet_id']} {f.get('name')} has no commander",
                          'run_action list_leaders'))
        if 'summary' in data:
            stock = _g(data, 'summary').get('stockpile', {}) or {}
            for o in _outpost_orders(data):
                if o['state'] == 'queued':
                    lab, aff = _outpost_cost(data, stock, o)
                    if aff.startswith('no'):
                        out.append(_a('constructors', f"outpost_unaffordable:{o['key']}",
                                      f"queued outpost at {o['system']} cannot be paid now: {aff[4:-1]} (price {lab.split('(')[0].strip()}); "
                                      f"the order vanishes without a message when it starts", 'run_action fleet_orders'))
        for f in _warned(data):
            if '没有指挥官' in f['warning']:
                continue  # reported by the no_commander alert above (military) or a standing condition (others)
            out.append(_a('fleet', f"fleet_warn:{f['fleet_id']}", f"fleet {f['fleet_id']}: {f['warning'][:60]}", 'run_action fleet_orders'))
    if 'outposts' in data:
        ready = _ready_outposts(data)
        if ready:
            inf = (e.get('stockpile') or {}).get('influence')
            out.append(_a('constructors', 'outposts_ready', f"{len(ready)} outpost targets ready"
                          + (f', influence {round(inf)}' if inf is not None else ''), 'run_action rank_outpost_targets'))
    if 'idle_report' in data:
        kinds: dict[str, list] = {}
        for t in _g(data, 'idle_report').get('todo', []):
            if t.get('what') not in IDLE_COVERED:
                kinds.setdefault(t.get('what'), []).append(t)
        for what, items in kinds.items():
            names = ', '.join(str(t.get('name') or t.get('planet') or t.get('leader_id') or t.get('fleet_id')) for t in items)
            out.append(_a(IDLE_KIND_DOMAIN.get(what, 'colonies'), f'idle:{what}', f'{what} x{len(items)}: {names}'[:160],
                          IDLE_DRILL.get(what, 'run_action idle_report')))
        errs = _g(data, 'idle_report').get('errors') or []
        if errs:  # a check that failed is not a calm empire
            out.append(_a('colonies', 'idle_report_errors', f"{len(errs)} idle checks failed: {'; '.join(map(str, errs))}"[:200],
                          'run_action idle_report'))
        for t in _g(data, 'idle_report').get('todo', []):
            if t.get('what') == 'council_vacant':
                out.append(_a('colonies', f"council:{t.get('position_id')}", f"council seat {t.get('type')} vacant: {t.get('cost') or 'no known penalty'}",
                              'run_action assign_council'))
    for x in (_g(data, 'popups').get('popups', []) if 'popups' in data else []):
        out.append(_a('events', f"popup:{x.get('player_event_id')}", f"popup {x.get('player_event_id')} {x.get('event')}", 'run_action list_popups'))
    for x in (_awaiting(data) if 'proposals' in data else []):
        out.append(_a('diplomacy', f"proposal:{x.get('key')}", f"proposal {x.get('key')} {x.get('action')} from {x.get('proposer_name') or x.get('proposer')} awaits our answer",
                      'run_action list_diplomatic_proposals'))
    gone = lost_income(data, old) if 'income' in data else []
    if gone:
        out.append(_a('economy', 'income_lost', f'income that stopped since the last look: {_capped(gone)}', 'run_action income_by_category'))
    fd = _g(data, 'federation') if 'federation' in data else {}
    if fd.get('representative_vacant'):
        out.append(_a('diplomacy', 'federation_no_representative', 'our federation representative post is empty (cohesion falls without one)',
                      'run_action assign_leader {leader_id, federation: true} (an official)'))
    if isinstance(fd.get('cohesion'), (int, float)) and fd['cohesion'] < 0:
        out.append(_a('diplomacy', 'federation_cohesion', f'federation losing experience: {_cohesion_text(fd, old)}', 'run_action federation_status'))
    for v in (_unvoted(data) if 'galcom' in data else []):
        out.append(_a('diplomacy', f"galcom_vote:{v.get('resolution_id')}", f"galactic community vote open: {v.get('type')}, we have not voted",
                      'run_action galactic_community'))
    if 'stats' in data:
        st = _g(data, 'stats')
        if (st.get('wars_in_progress') or 0) > 0:
            out.append(_a('fleet', 'war', f"war in progress ({st.get('wars_in_progress')})", 'warsum.py'))
        used, mx = st.get('naval_capacity_used'), st.get('naval_capacity_max')
        if st.get('naval_over_cap') or (isinstance(used, (int, float)) and isinstance(mx, (int, float)) and used > mx):
            out.append(_a('fleet', 'naval_over', f'naval capacity {used} over the cap {mx}', 'run_action empire_stats'))
        ds = st.get('naval_defense_seat') if isinstance(st.get('naval_defense_seat'), dict) else {}
        if ds.get('vacant'):
            out.append(_a('fleet', 'naval_seat_penalty', f"naval cap {mx} carries -25%: the defence council seat (commander) is empty, "
                          f"~{ds.get('max_if_filled_est')} when filled", 'run_action list_council'))
    if steward_line:
        out.append(_a('steward', 'steward_unread', steward_line, 'steward_report.py show'))
    return out


def stocks_line(data: dict, floors: dict | None = None) -> str:
    """Only resources that fall per month or sit under a floor; 'STOCKS ok' when none."""
    floors = floors or {}
    e = _g(data, 'summary')
    st, mb = e.get('stockpile', {}) or {}, _net(e)
    bits = []
    for k in sorted(set(st) | set(mb)):
        if k in RESEARCH_KEYS:
            continue
        bal, fl = mb.get(k, 0) or 0, floors.get(k)
        under = fl is not None and (st.get(k, 0) or 0) < fl
        if bal < 0 or under:
            bits.append(f'{k} {round(st.get(k, 0) or 0)} ({bal:+.0f}/mo' + (f', floor {fl:g}' if fl is not None else '') + ')')
    return 'STOCKS ' + (' | '.join(bits) if bits else 'ok')


def header_line(data: dict) -> str:
    e, st, lc = _g(data, 'summary'), _g(data, 'stats'), _g(data, 'lifecycle')
    wars = st.get('wars_in_progress')
    war = 'war' if (wars or 0) > 0 else ('peace' if wars is not None else 'war?')
    state = lc.get('state')
    # lifecycle_status reads the game's own paused flag (None from a core without it: then the header says so).
    if state in (None, 'in_game'):
        mode = {True: 'paused', False: 'running'}.get(lc.get('paused'), 'pause=?')
    else:
        mode = str(state)
    age = e.get('snapshot_age_s')
    return f"TICK {e.get('date')} {mode} {war} rank {e.get('victory_rank')} (snapshot {age}s old)" if age is not None \
        else f"TICK {e.get('date')} {mode} {war} rank {e.get('victory_rank')}"


def render_brief(data: dict, alert_list: list[dict], floors: dict | None, changes_n: int, since_date: str | None,
                 steward_line: str | None = None) -> list[str]:
    shown = [a for a in alert_list if a['domain'] != 'steward']
    L = [header_line(data) + ('' if shown else ' alerts 0'), *war_lines(data.get('war')), stocks_line(data, floors)]
    if shown:
        L.append(f'ALERTS {len(shown)}:')
        L += [f"- [{a['domain']}] {a['text']} -> {a['drill']}" for a in shown]
    if steward_line:
        L.append(steward_line)
    if changes_n:
        L.append(f'CHANGES since {since_date}: {changes_n} -> tick.py --since last')
    return L


# ---------------------------------------------------------------- facts and delta
def facts(data: dict) -> dict:
    """What the delta compares. Sections of a call that was not made are left out (and so never diffed)."""
    f: dict = {}
    e = _g(data, 'summary')
    if 'summary' in data:
        f['date'], f['rank'] = e.get('date'), e.get('victory_rank')
    if 'stats' in data and 'wars_in_progress' in _g(data, 'stats'):
        f['wars'] = _g(data, 'stats').get('wars_in_progress') or 0
    if war_state(data.get('war')) is not None:
        f['war_state'] = war_state(data.get('war'))
    if 'stats' in data and isinstance(_g(data, 'stats').get('naval_capacity_max'), (int, float)):
        ds = _g(data, 'stats').get('naval_defense_seat')
        f['naval_max'] = {'max': _g(data, 'stats')['naval_capacity_max'],
                          'seat_vacant': ds.get('vacant') if isinstance(ds, dict) else None}
    if 'countries' in data:
        cs = [c for c in _g(data, 'countries').get('countries', []) if not c.get('is_player')]
        f['countries'] = {str(c['country_id']): c.get('name') for c in cs}
        f['tiers'] = {str(c['country_id']): c.get('military_power_vs_us') for c in cs}
    if 'popups' in data:
        f['popups'] = {str(x.get('player_event_id')): x.get('event') for x in _g(data, 'popups').get('popups', [])}
    if 'proposals' in data:
        f['proposals'] = {str(x.get('key')): x.get('action') for x in _awaiting(data)}
    if 'research' in data:
        f['research'] = {k: ((v or [{}])[0].get('key') if isinstance(v, list) and v else None)
                         for k, v in (_g(data, 'research').get('current') or {}).items()}
    if 'traditions' in data:
        f['traditions'] = sorted(a['key'] for t in _g(data, 'traditions').get('adopted_trees', []) for a in t.get('adopted', []))
    if 'fleet_orders' in data:
        f['civil'] = {str(x['fleet_id']): {'name': x.get('name'), 'class': x.get('class'), 'ordered': bool(x.get('order'))}
                      for x in _fleets(data) if x.get('class') in CIVIL}
        # position + movement text (the text carries the jump charge): identical a month apart = not moving
        f['under_way'] = {str(x['fleet_id']): {'name': x.get('name'), 'movement': x['movement'],
                                               'at': ':'.join(str(v) for v in x['position']) + ':' + str(x['movement'])}
                          for x in _fleets(data) if x.get('movement') and isinstance(x.get('position'), list)}
        f['outposts_q'] = {o['key']: {'sid': o['sid'], 'system': o['system'], 'state': o['state']} for o in _outpost_orders(data)}
        if isinstance(_g(data, 'fleet_orders').get('owned_system_ids'), list):
            f['owned_systems'] = sorted(str(x) for x in _g(data, 'fleet_orders')['owned_system_ids'])
        f['commanders'] = {str(x['fleet_id']): {'name': x.get('name'), 'leader': None if x.get('leader_id') in (None, '') else str(x['leader_id'])}
                           for x in _fleets(data) if x.get('class') == 'shipclass_military'}
    if 'leaders' in data and isinstance(_g(data, 'leaders').get('our_leaders'), list):
        f['leaders'] = {}
        for x in _g(data, 'leaders')['our_leaders']:
            a = x.get('assigned_to') if isinstance(x.get('assigned_to'), dict) else None
            at = None if not a else ('envoy' if x.get('class') == 'envoy' else f"{a.get('type')}:{a.get('id')}")
            f['leaders'][str(x.get('leader_id'))] = {'name': x.get('name'), 'class': x.get('class'), 'at': at,
                                                      'seat': x.get('council_seat') not in (None, '', False)}
    if 'growth' in data:
        f['colonies'] = {str(p.get('planet_id')): p.get('name') for p in _g(data, 'growth').get('planets', [])}
    if 'idle_report' in data:
        f['council_vacant'] = sorted(f"{t.get('position_id')}:{t.get('type')}" for t in _g(data, 'idle_report').get('todo', [])
                                     if t.get('what') == 'council_vacant')
    if 'trades' in data:
        f['trades'] = sorted(f"{t.get('side')} {t.get('resource')} {t.get('amount'):g}" if isinstance(t.get('amount'), (int, float))
                             else f"{t.get('side')} {t.get('resource')} {t.get('amount')}" for t in _g(data, 'trades').get('trades', []))
        f['trade_skips'] = sorted(f"{u.get('resource')}{_sell(u)}" for u in _g(data, 'trades').get('skipped_last_month', []) or [])
        f['trade_short'] = bool((_g(data, 'trades').get('buy_budget') or {}).get('short'))
    if 'galcom' in data:
        gc = _g(data, 'galcom')
        f['galcom_voting'] = sorted(str(v.get('resolution_id')) for v in (gc.get('voting') or []))
        passed = gc.get('passed') if isinstance(gc.get('passed'), list) else []
        f['galcom_passed'] = sorted(p if isinstance(p, str) else json.dumps(p, ensure_ascii=False, sort_keys=True) for p in passed)
    if 'income' in data and _income_facts(data) is not None:
        f['income'] = _income_facts(data)
    if 'federation' in data and 'in_federation' in _g(data, 'federation'):
        fd = _g(data, 'federation')
        f['federation'] = {'id': fd.get('federation_id'), 'cohesion': fd.get('cohesion'), 'level': fd.get('level'),
                           'vacant': fd.get('representative_vacant')}
    if 'stations' in data:
        f['stations_ordered'] = (_g(data, 'stations').get('stations_ordered') or {}).get('total', 0)
    return f


def _tier_name(t):
    return t if t else '?'


NAVAL_DROP_FLAG = 0.05   # a cap drop above this share is flagged in the delta (minister 2390.04)


def diff_facts(old: dict, new: dict) -> list[str]:
    """Short change lines between two facts dicts; a section missing on either side is not compared."""
    L: list[str] = []
    both = lambda k: k in old and k in new  # noqa: E731
    if both('naval_max') and old['naval_max']['max'] and new['naval_max']['max'] < old['naval_max']['max'] * (1 - NAVAL_DROP_FLAG):
        a, b = old['naval_max'], new['naval_max']
        why = (' - the defence council seat (commander) went empty: -25%, refill it (assign_council)'
               if b.get('seat_vacant') and a.get('seat_vacant') is False else ' - cause: run_action naval_capacity_breakdown')
        L.append(f"naval capacity cap fell {a['max']:g} -> {b['max']:g} ({(b['max'] / a['max'] - 1) * 100:.0f}%){why}")
    if both('rank') and old['rank'] != new['rank']:
        L.append(f"rank {old['rank']} -> {new['rank']}")
    if both('wars'):
        if not old['wars'] and new['wars']:
            L.append(f"war started ({new['wars']} in progress)")
        elif old['wars'] and not new['wars']:
            L.append('war ended')
        elif old['wars'] != new['wars']:
            L.append(f"wars {old['wars']} -> {new['wars']}")
    if both('war_state'):
        L += [f'war / occupation: {x}' for x in war_state_changes(old['war_state'], new['war_state'])]
    if both('countries'):
        for i, n in new['countries'].items():
            if i not in old['countries']:
                L.append(f'new country: {i} {n}')
        for i, n in old['countries'].items():
            if i not in new['countries']:
                L.append(f'country gone: {i} {n}')
    if both('tiers'):
        for i, t in new['tiers'].items():
            if i in old['tiers'] and old['tiers'][i] != t:
                L.append(f"power vs us, country {i} {new.get('countries', {}).get(i, '')}: {_tier_name(old['tiers'][i])} -> {_tier_name(t)}".replace('  ', ' '))
    for key, label, fmt in (('popups', 'popup', lambda i, v: f'{i} {v}'), ('proposals', 'proposal to answer', lambda i, v: f'{i} {v}')):
        if both(key):
            for i, v in new[key].items():
                if i not in old[key]:
                    L.append(f'new {label}: {fmt(i, v)}')
    if both('research'):
        for a, v in new['research'].items():
            if a in old['research'] and old['research'][a] != v:
                L.append(f"research {a}: {old['research'][a]} -> {v}")
    if both('traditions'):
        for t in sorted(set(new['traditions']) - set(old['traditions'])):
            L.append(f'tradition adopted: {t}')
    if both('under_way') and both('date'):
        d0, d1 = _day_no(old['date']), _day_no(new['date'])
        if d0 is not None and d1 is not None and d1 - d0 >= STALL_DAYS:
            for i, s in new['under_way'].items():
                o = old['under_way'].get(i)
                if o and o['at'] == s['at']:
                    L.append(f"fleet {i} {s['name']} has not moved since {old['date']} although under way ({s['movement']}): "
                             f"check it and re-issue its order")
    if both('civil'):
        for i, s in new['civil'].items():
            o = old['civil'].get(i)
            if o is None:
                L.append(f"new ship: {i} {s['name']} ({str(s['class'])[10:]})")
            elif o['ordered'] and not s['ordered']:
                L.append(f"civil ship order dropped: {i} {s['name']}")
        for i, s in old['civil'].items():
            if i not in new['civil']:
                L.append(f"ship lost: {i} {s['name']}")
    if both('outposts_q') and both('owned_systems'):
        for k, o in old['outposts_q'].items():
            if k in new['outposts_q'] or o.get('sid') is None:
                continue
            if o['sid'] in new['owned_systems'] and o['sid'] not in old['owned_systems']:
                L.append(f"outpost built at {o['system']} ({o['sid']})")
            elif o['state'] == 'queued' and o['sid'] not in new['owned_systems']:
                L.append(f"queued outpost at {o['system']} ({o['sid']}) gone, system not ours (order dropped)")
    if both('leaders'):
        for i, x in new['leaders'].items():
            if i not in old['leaders']:
                L.append(f"new leader: {x['name']} ({x['class']})")
        for i, x in old['leaders'].items():
            if i not in new['leaders']:
                L.append(f"leader gone: {x['name']} ({x['class']})")
        for i, x in new['leaders'].items():
            o = old['leaders'].get(i)
            if not o:
                continue
            if o['at'] != x['at'] and not (x['class'] == 'commander' and str(o['at']).startswith('ship:') and str(x['at']).startswith('ship:')):
                L.append(f"leader {x['name']} ({x['class']}): {o['at'] or 'unassigned'} -> {x['at'] or 'unassigned'}")
            if o['seat'] != x['seat']:
                L.append(f"{x['name']} {'joined' if x['seat'] else 'left'} the council")
    if both('commanders'):
        def who(facts, lid):
            return (facts.get('leaders', {}).get(lid) or {}).get('name') or f'#{lid}'
        for i, c in new['commanders'].items():
            o = old['commanders'].get(i)
            if o is None or o['leader'] == c['leader']:
                continue
            if o['leader'] and not c['leader']:
                L.append(f"fleet {i} {c['name']} lost its commander ({who(old, o['leader'])})")
            elif c['leader'] and not o['leader']:
                L.append(f"fleet {i} {c['name']} now commanded by {who(new, c['leader'])}")
            else:
                L.append(f"fleet {i} {c['name']} commander {who(old, o['leader'])} -> {who(new, c['leader'])}")
    if both('colonies'):
        for i, n in new['colonies'].items():
            if i not in old['colonies']:
                L.append(f'colony added: {i} {n}')
        for i, n in old['colonies'].items():
            if i not in new['colonies']:
                L.append(f'colony lost: {i} {n}')
    if both('council_vacant'):
        for s in sorted(set(new['council_vacant']) - set(old['council_vacant'])):
            L.append(f'council seat vacated: {s}')
    if both('trades') and old['trades'] != new['trades']:
        gone, added = sorted(set(old['trades']) - set(new['trades'])), sorted(set(new['trades']) - set(old['trades']))
        L.append('monthly trades changed: ' + '; '.join([f'-{x}' for x in gone] + [f'+{x}' for x in added]))
    if both('trade_skips'):
        for r in sorted(set(new['trade_skips']) - set(old['trade_skips'])):
            L.append(f'monthly order skipped last month: {r}')
    if both('trade_short') and old['trade_short'] != new['trade_short']:
        L.append('trade value under the monthly buys' if new['trade_short'] else 'trade value covers the monthly buys again')
    if both('income'):
        gone = [f"{k.split('/')[1]} {v:+g} from {k.split('/')[0]}" for k, v in sorted(old['income'].items()) if k not in new['income']]
        if gone:
            L.append(f'income stopped: {_capped(gone)}')
    if both('federation') and old['federation']['id'] == new['federation']['id'] and new['federation']['id'] is not None:
        a, b = old['federation'], new['federation']
        if a['level'] != b['level']:
            L.append(f"federation level {a['level']} -> {b['level']}")
        if b['vacant'] and a['vacant'] is False:
            L.append('our federation representative post went empty')
    if both('galcom_voting'):
        for r in sorted(set(new['galcom_voting']) - set(old['galcom_voting'])):
            L.append(f'galactic community: new vote {r}')
    if both('galcom_passed'):
        for r in sorted(set(new['galcom_passed']) - set(old['galcom_passed'])):
            L.append(f'galactic community: resolution passed {r[:80]}')
    if both('stations_ordered') and old['stations_ordered'] != new['stations_ordered']:
        L.append(f"stations on order {old['stations_ordered']} -> {new['stations_ordered']}")
    return L


# ---------------------------------------------------------------- state file (floors, reader pointers, history)
def empty_state() -> dict:
    return {'floors': {}, 'readers': {}, 'seen': {}, 'history': []}


def load_state(path: Path = STATE_FILE) -> tuple[dict, str | None]:
    """(state, note). A missing file is a fresh start with no note; a corrupt one is a fresh start and a one-line note."""
    path = Path(path)
    if not path.exists():
        return empty_state(), None
    try:
        st = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(st, dict):
            raise ValueError('not an object')
    except Exception as e:  # noqa: BLE001
        return empty_state(), f'tick_state.json unreadable ({type(e).__name__}); started empty'
    base = empty_state()
    base.update({k: v for k, v in st.items() if k in base and isinstance(v, type(base[k]))})
    return base, None


def atomic_write_json(path: Path, obj) -> None:
    path = Path(path)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + '.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def save_state(state: dict, path: Path = STATE_FILE) -> None:
    atomic_write_json(path, state)


def record_snapshot(state: dict, date: str, fcts: dict) -> None:
    """Store the facts under their date: the same date replaces, history keeps the newest HISTORY_CAP."""
    if not date:
        return
    h = [x for x in state['history'] if x.get('date') != date] + [{'date': date, 'facts': fcts}]
    h.sort(key=lambda x: x['date'])
    state['history'] = h[-HISTORY_CAP:]


def snapshot_at(state: dict, date: str) -> dict | None:
    """The stored snapshot at `date` or the nearest one before it."""
    best = None
    for x in state['history']:
        if x['date'] <= date and (best is None or x['date'] > best['date']):
            best = x
    return best


def baseline(state: dict, reader: str, since: str) -> tuple[str | None, dict | None, str | None]:
    """(date, facts, why-not). since = 'last' (the reader's own last-seen facts) or a date."""
    if since == 'last':
        seen = state['seen'].get(reader)
        if isinstance(seen, dict) and seen.get('facts') is not None:
            return seen.get('date'), seen['facts'], None
        d = state['readers'].get(reader)
        snap = snapshot_at(state, d) if d else None
        if snap:
            return snap['date'], snap['facts'], None
        return None, None, f'no stored snapshot for reader {reader!r} yet (this run stores one)'
    snap = snapshot_at(state, since)
    if snap:
        return snap['date'], snap['facts'], None
    return None, None, f'no stored snapshot at or before {since}'


def mark_seen(state: dict, reader: str, date: str, fcts: dict) -> None:
    """Move this reader's pointer to the snapshot it has just seen (the facts are kept per reader so a same-date
    snapshot that is replaced later does not change what this reader has seen)."""
    state['readers'][reader] = date
    state['seen'][reader] = {'date': date, 'facts': fcts}


def parse_floors(items) -> dict:
    """['energy=1200', 'food=none'] -> {'energy': 1200.0, 'food': None}; ValueError on a malformed item."""
    out = {}
    for it in items or []:
        k, sep, v = it.partition('=')
        if not sep or not k.strip():
            raise ValueError(f'bad floor {it!r} (use resource=number or resource=none)')
        out[k.strip()] = None if v.strip().lower() == 'none' else float(v)
    return out


def apply_floors(state: dict, upd: dict) -> None:
    for k, v in upd.items():
        if v is None:
            state['floors'].pop(k, None)
        else:
            state['floors'][k] = v
