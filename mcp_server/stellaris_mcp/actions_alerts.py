"""Alerts: the in-game top alert bar, reconstructed from the save and live reads, plus leader-loss detection.

Emperor 2026-12-02 (screenshot of the alert bar): "这些都得有提醒" - every alert in that bar must reach the minister.
A leader died 2410.01.08 and nobody noticed.

How the bar works (static RE, v4.6.0): common/alerts.txt only lists keys / icons / priorities (75 alerts); the conditions are
engine code. The alert window constructor sub_aab5a0 ("alerticon_window") registers each key with a numeric id through
sub_aad500(this, id, name) (0x29 alert_unspent_leader_trait_points, 0x2a alert_unassigned_leader, ...); its vtable
(0x258d620) slot 4 sub_aad890 (~16 KB) is presumably the per-frame evaluation. TODO(RE): read the window's active list
directly so this module can return exactly the icons on screen instead of re-deriving them.

Until then each alert below is re-derived from the save / live memory; `not_covered` lists the bar alerts we cannot see.
Leader deaths: dead leaders are dropped from the save and death messages expire, so we keep a roster of our leaders and
their posts (leader_roster.json) and report anyone who disappears; dismiss_leader marks its own dismissals.
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path

from . import actions_economy, actions_events, actions_fleets, actions_reports, actions_war
from .actions_core import _as_list_any, _f_float, _system_controller, action
from .gamestate import combat_opponents, fleet_arrival, is_federation_fleet, missing_in_action

ROSTER = Path(__file__).resolve().parents[2] / '.claude' / 'skills' / 'stellaris-minister' / 'leader_roster.json'

# Alerts we re-derive (key = alerts.txt key where one exists; custom keys for messages the bar shows as icons)
IMPORTANT = {'leader_lost', 'invasion_contested', 'invasion_lost', 'colony_lost', 'planet_gained', 'fleet_stalled', 'plan_step_due', 'alert_hostile_in_system', 'planet_unemployment', 'idle_construction_ship', 'alert_resource_shortage',
             'alert_army_combat', 'alert_set_war_goal', 'alert_high_war_exhaustion', 'alert_imminent_situation',
             'planet_stability_critical', 'fleets_scattered', 'fleets_mergeable', 'monthly_sell_drains',
             'monthly_trade_not_filled', 'fleet_in_combat', 'hunt_at_risk', 'alert_capped_resources', 'over_capacity', 'gc_vote_open', 'civilian_order_dropped', 'monthly_trades_run_out', 'queued_builds_exceed_stock', 'resource_runs_out', 'trade_runs_out', 'first_contact_no_envoy', 'agenda_ready', 'idle_stockpiles', 'colony_occupied',
             'civilian_under_attack', 'planet_bombarded', 'alert_deficit_situation',
             # minister 2207.07: the engineering field sat empty and war_loop ran on; research is the campaign's bottleneck
             'alert_physics_research', 'alert_society_research', 'alert_engineering_research',
             # minister 2220.12: the Dultauri outpost brought the third fallen_empires.7
             'outpost_fallen_empire'}
COMBAT_SEEN = ROSTER.parent / 'combat_seen.json'  # war_loop: fleet engagements already reported (cleared by load_game)
# Bar alerts and how each is handled (emperor 2422: "这些乱七八糟的内政你都帮朕捋一捋"). 'derived' = collect() re-derives it from the
# save; 'not_derived' = the save does not hold what the engine checks (TODO(RE): read the alert window), with the tool to look at.
ALERT_COVERAGE = {
    'alert_election': ('derived', 'next_election within a year -> support_candidate {leader_id}'),
    'alert_council_election': ('derived', 'same as alert_election (council elections follow the empire election)'),
    'alert_available_council_agenda': ('derived', 'no agenda set -> list_agendas / set_agenda'),
    'alert_council_agenda_ready_for_activation': ('derived', 'agenda_ready (live progress / cost from the core) -> launch_agenda'),
    'alert_can_upgrade_government': ('derived', 'free civic points -> list_civics / add_civic'),
    'alert_inactive_civics': ('not_derived', 'a civic whose potential no longer holds; list_civics flags civics it cannot evaluate'),
    'alert_cannot_afford_monthly_trade': ('derived', 'monthly market trades cost more trade value than we have -> list_monthly_trades / set_monthly_trade'),
    'alert_capped_resources': ('derived', 'estimated cap (common/strategic_resources max + country_resource_max_add from our techs); '
                               'sell with market / set_monthly_trade, or spend (economy_plan)'),
    'alert_declining_pops': ('derived', "a colony's last-month growth is negative -> growth_report / growth_levers"),
    'alert_mia': ('derived', 'reported as fleet_stalled (MIA after emergency FTL / returning home)'),
    'alert_timed_project': ('derived', 'special project with a deadline (days_left) -> get_events / survey with a science ship'),
    'alert_imminent_situation': ('derived', 'our situation reaches its next stage within 12 months -> list_situations / set_situation_approach'),
    'alert_deficit_situation': ('derived', 'a situation_*_deficit is active: stage penalties (weapons, jobs, sensors ...), '
                                'progress, approach, stock / net -> list_situations / set_situation_approach / set_monthly_trade'),
    'alert_federation_low_cohesion': ('derived', 'federation cohesion < 0 (it drains federation experience) -> assign_leader {leader_id, federation: true} (an official)'),
    'alert_federation_no_representative': ('derived', 'no leader of ours holds the federation post -> assign_leader {leader_id, federation: true}'),
    'alert_federation_losing_xp': ('derived', 'reported with alert_federation_low_cohesion (negative cohesion = losing experience)'),
    'alert_federation_losing_level': ('derived', 'reported with alert_federation_low_cohesion'),
    'alert_unspent_leader_trait_points': ('not_derived', 'the save has no pending-trait field; picking leader traits has no tool yet (TODO(RE))'),
    'alert_intel_negative': ('not_derived', 'intel_report {country_id} shows current intel per country'),
    'alert_spynetwork_lacking_power': ('not_derived', 'needed power per operation not modelled; intel_report / start_operation {list:true}'),
    'alert_ai_preparing_war': ('not_derived', 'AI war preparation is engine state, not in the save (TODO(RE)); list_diplomatic_standing shows threat / CBs'),
    'alert_in_breach': ('not_derived', 'breaches of a subject agreement: how the save marks one is unknown (TODO(RE))'),
}
NOT_COVERED = [k for k, (st, _) in ALERT_COVERAGE.items() if st == 'not_derived']


def _days_between(a, b) -> int:
    return _days(b) - _days(a)


def _cap_bases() -> tuple:
    """({resource: common/strategic_resources `max`}, {resources with fixed_max_amount / special_max_amount = yes})."""
    import re
    from . import config
    txt = (config.GAME_DIR / 'common' / 'strategic_resources' / '00_strategic_resources.txt').read_text(encoding='utf-8-sig', errors='replace')
    heads = list(re.finditer(r'^(\w+)\s*=\s*\{', txt, re.M))
    base, fixed = {}, set()
    for i, m in enumerate(heads):
        body = txt[m.end():heads[i + 1].start() if i + 1 < len(heads) else len(txt)]
        mm = re.search(r'^\s*max\s*=\s*(\d+)', body, re.M)
        if mm:
            base[m.group(1)] = float(mm.group(1))
        if re.search(r'(fixed|special)_max_amount\s*=\s*yes', body):
            fixed.add(m.group(1))
    return base, fixed


# Real stockpile caps read from the game (minister 2638.02: consumer goods clipped at 45,000 while the estimate said 50,000
# and nothing learned it - the stock fell, the market buys fit). cap = strategic_resources max + country_resource_max_add +
# country_resource_max_<resource>_add (fixed_max_amount: max only), the two modifiers read with `trigger
# check_modifier_value` on our own country - read-only, the leader-capacity probe (console.py whitelist). Verified live
# 2638.02: country_resource_max_add = 30000 exactly. One probe per snapshot date when nothing changed (hint file); a changed
# modifier costs a bisection (~21 probes, 0.3 - 0.85 s each).
_GAME_CAPS: dict = {}           # {snapshot date: {resource: cap}} (the newest only)
GAME_CAP_RANGE = (-200000, 2000000)


def _res_cap_hint_path():
    from . import actions_leaders
    return actions_leaders._cap_hint_path().with_name('resource_cap_hint.json')


def _probe_cap_mods(ctx, mods: list) -> dict | None:
    """{modifier: integer value} for our country, or None when the console scope is not our country."""
    from . import actions_leaders as L
    try:
        d = json.loads(_res_cap_hint_path().read_text(encoding='utf-8'))
        hint = {m: int(d.get(m, 0)) for m in mods}
    except (OSError, ValueError, TypeError, AttributeError):
        hint = dict.fromkeys(mods, 0)

    def eq(m, v):
        return L._cap_check(m, '>', v) + ' ' + L._cap_check(m, '<', v)
    if L._cap_true(ctx, [L._cap_trigger('NOR = { ' + ' '.join(eq(m, hint[m]) for m in mods) + ' }')])[0]:
        return hint
    if not L._cap_true(ctx, [L._cap_trigger(L._cap_check(mods[0], '>', -99999999))])[0]:
        return None
    # which modifiers still equal the hint or 0, in one batch; bisect the rest
    lines, keys = [], []
    for m in mods:
        for v in dict.fromkeys([hint[m], 0]):
            lines.append(L._cap_trigger('NOR = { ' + eq(m, v) + ' }'))
            keys.append((m, v))
    out = {}
    for (m, v), ok in zip(keys, L._cap_true(ctx, lines)):
        if ok and m not in out:
            out[m] = v
    for m in mods:
        if m in out:
            continue
        lo, hi = GAME_CAP_RANGE  # value > lo, value <= hi
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if L._cap_true(ctx, [L._cap_trigger(L._cap_check(m, '>', mid))])[0]:
                lo = mid
            else:
                hi = mid
        out[m] = hi
    try:
        f = _res_cap_hint_path()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(out), encoding='utf-8')
    except OSError:
        pass
    return out


def read_game_caps(ctx, s) -> dict | None:
    """{resource: real cap} for this snapshot date (cached), or None when the probe cannot run (no pipe, scope not ours) -
    then the callers fall back to the estimate. Call it before cap_estimates / capped_resources / _resource_caps."""
    key = getattr(s, 'date', None)
    if key and key in _GAME_CAPS:
        return _GAME_CAPS[key]
    try:
        base, fixed = _cap_bases()
        common = 'country_resource_max_add'
        per = {r: f'country_resource_max_{r}_add' for r in sorted(base) if r not in fixed}
        add = _probe_cap_mods(ctx, [common] + list(per.values()))
    except Exception:  # noqa: BLE001 - no pipe / no console output: use the estimate
        return None
    if add is None:
        return None
    caps = {r: v if r in fixed else v + add[common] + add[per[r]] for r, v in base.items()}
    _GAME_CAPS.clear()
    if key:
        _GAME_CAPS[key] = caps
    return caps


def game_caps_now(s) -> dict | None:
    """The real caps read for this snapshot date by read_game_caps, or None."""
    return _GAME_CAPS.get(getattr(s, 'date', None))


def _resource_caps(s) -> dict:
    """Stockpile caps: the game's own (read_game_caps, when it ran for this snapshot date), else the estimate below."""
    game = game_caps_now(s)
    return dict(game) if game else _estimated_caps(s)


def _estimated_caps(s) -> dict:
    """Estimated stockpile caps: common/strategic_resources `max` (fixed_max_amount = no extra) + country_resource_max_add from
    techs we own (00_megastructures +20000 ...). Other sources (perks, civics) are not added - an estimate, not the game value."""
    from . import actions_government, actions_reports
    base, fixed = _cap_bases()
    techs = actions_government._CountryTriggers(s).techs
    # what we own that can carry a cap modifier: techs, colony buildings (silos ...), starbase buildings (resource silo ...)
    # (2449.01: energy sat at 40000 while the tech-only estimate said 25000)
    from . import actions_economy, actions_fleets
    owned = {('technology', t): 1 for t in techs}
    B = s._section('buildings') or {}
    for _pid, _p, _cid, col in actions_economy._plan_colonies(s):
        for bid in _as_list_any(col.get('buildings_cache')):
            k = ('buildings', (B.get(str(bid)) or {}).get('type'))
            owned[k] = owned.get(k, 0) + 1
    for sb in actions_fleets._our_starbases(s).values():
        bl = (sb['entry'] or {}).get('buildings') or {}
        for v in (bl.values() if isinstance(bl, dict) else _as_list_any(bl)):
            k = ('starbase_buildings', str(v))
            owned[k] = owned.get(k, 0) + 1
    idx = actions_reports._modifier_index()

    def extra(mod) -> float:
        tot = 0.0
        for cat, key, val in idx.get(mod, []):
            n = owned.get((cat, key), 0)
            if n:
                try:
                    tot += float(val) * n
                except ValueError:
                    pass
        return tot
    common = extra('country_resource_max_add')
    return {r: v + (0.0 if r in fixed else common + extra(f'country_resource_max_{r}_add')) for r, v in base.items()}


CAPPED_FOR_DAYS = 90
TRADE_ORDERS_SEEN = ROSTER.parent / 'trade_orders_seen.json'
TRADE_ORDER_AMOUNTS = ROSTER.parent / 'trade_order_amounts.json'  # amounts over time (actions_market.order_amounts)
NEW_ORDER_GRACE_DAYS = 45  # a new monthly order first executes on the next 1st of the month


def strategic_buy_short_text(f: dict, stock: dict, fresh: set):
    """Alert text for a monthly strategic-resource buy that executed under half the order last month while that stock is
    under 20, else None (minister 2459: ship components and buildings stall on these, so it is HIGH even when the fill
    alternates; f = one row of actions_market.monthly_trade_fills)."""
    r, ordered = f['resource'], f.get('ordered_last_month', f['ordered'])  # the amount in force when last month ran
    if (r not in actions_economy.STRATEGIC or ordered <= 0 or f['last_month'] >= 0.5 * ordered
            or stock.get(r, 0.0) >= 20 or fresh & {str(i) for i in f['ids']}):
        return None
    return (f"{r}: monthly buy {ordered:+.0f} executed only {f['last_month']:+.0f} last month (this month "
            f"{f['this_month']:+.0f}) and the stock is {stock.get(r, 0.0):.0f} - trade value {stock.get('trade', 0.0):.0f} did not "
            'cover every buy; buy one-off now (market) or shrink another order (list_monthly_trades -> unfilled)')


def new_trade_order_ids(s, grace_days=None) -> set:
    """Monthly trade order ids first seen less than NEW_ORDER_GRACE_DAYS ago (first-seen dates in trade_orders_seen.json).
    2476.09: a just re-added energy buy was reported as 'not filled' and stopped war_loop."""
    from . import actions_market
    try:
        seen = json.loads(TRADE_ORDERS_SEEN.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        seen = {}
    now = _days(s.date)
    ids = {str(t['id']) for t in actions_market._monthly_trades(s)[0]}
    # Without a record yet (first run / after a load) every existing order counts as old: no silent 45-day gap
    cur = {i: seen[i] if i in seen and _days(seen[i]) <= now else ('1.01.01' if not seen else s.date) for i in ids}
    if cur != seen:
        try:
            TRADE_ORDERS_SEEN.write_text(json.dumps(cur), encoding='utf-8')
        except OSError:
            pass
    return {i for i, d in cur.items() if now - _days(d) < (grace_days or NEW_ORDER_GRACE_DAYS)}
TRADE_ORDER_PRICES = ROSTER.parent / 'trade_order_prices.json'
ONE_OFF_ALERT = 100  # one_off_spends: a new build of ours that took more than this of one resource
PRICE_DRIFT = 0.5  # report an order whose unit price moved more than 50% from the first price we saw for it


def _month_prices(old: dict, unit: float, today: str) -> dict:
    """The month's first quote (month_unit / month_date) and the first quote of the last earlier month we looked at
    (unit_prev / prev_date): orders run once a month, so first look against first look covers the whole month. Comparing
    with the last look instead covered two weeks after a mid-month pause (minister 2286.08)."""
    def month(d):
        return tuple(int(x) for x in str(d).split('.')[:2])
    now = {'month_unit': round(unit, 4), 'month_date': today}
    prev = (old.get('unit_prev'), old.get('prev_date'))
    # a record from before month_unit existed: its latest quote is the best we have
    first = (old.get('month_unit') or old.get('unit_last'), old.get('month_date') or old.get('last_date'))
    if first[0] and first[1]:
        if month(first[1]) < month(today):
            prev = first
        elif month(first[1]) == month(today):
            now = {'month_unit': first[0], 'month_date': first[1]}
    if prev[0] and prev[1] and month(prev[1]) < month(today):
        now.update(unit_prev=prev[0], prev_date=prev[1])
    return now


def trade_order_prices(ctx, s) -> list:
    """Per standing monthly order: unit price now (one-lot market dry-run, fee included) vs the first price recorded for it
    (trade_order_prices.json), the order's monthly trade at today's price and, for buys, economy points per trade
    (weight / unit price; buys count into economy power). Minister 2492.10: our own orders pushed prices far off -
    alloys sold 5.98 -> 0.87, crystals bought 5.6 -> 18, minerals 2.5 -> 4.6, consumer goods 0.52 -> 1.92 - and trade
    value fell 22.5k -> 1.9k in 18 months. One-lot quotes are spot prices; the month's execution moves them further."""
    from . import actions_market, actions_planets
    try:
        rec = json.loads(TRADE_ORDER_PRICES.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        rec = {}
    out, keep, quotes = [], {}, {}
    for o in actions_market._monthly_trades(s)[0]:
        oid, r, side, amt = str(o['id']), o['resource'], o['side'], o['amount'] or 0.0
        if (r, side) not in quotes:  # one quote per resource + side: several orders share it
            try:
                quotes[r, side] = actions_market._market_trade(ctx, r, 1, side=side, dry_run=True)
            except Exception:  # noqa: BLE001
                quotes[r, side] = {}
        m = quotes[r, side]
        unit = m.get('trade_per_unit') if m.get('ok') else None
        if not unit:
            if oid in rec:
                keep[oid] = rec[oid]
            continue
        what, old = f'{side} {r}', rec.get(oid) or {}
        if old.get('what', what) != what:  # the order was updated to another resource / side: its old prices say nothing
            old = {}
        first = old or {'date': s.date, 'unit': unit}
        # unit / date = the first price (drift baseline); unit_last / last_date = the latest quote, which the buy budgets
        # use (minister 2370.05: consumer goods 3.45 first -> ~7 now, a budget at the first price called a short buy covered)
        keep[oid] = {'date': first['date'], 'unit': first['unit'], 'unit_last': round(unit, 4), 'last_date': s.date, 'what': what,
                     **_month_prices(old, unit, s.date)}
        w = actions_planets._ECON_W.get(r)
        row = {'id': oid, 'side': side, 'resource': r, 'amount': amt, 'unit_now': round(unit, 3), 'unit_first': first['unit'],
               'first_seen': first['date'], 'trade_per_month_now': round(amt * unit * (-1 if side == 'buy' else 1)),
               'drift': round(unit / first['unit'] - 1, 2) if first['unit'] else None}
        if side == 'buy' and w:
            row['points_per_trade'] = round(w / unit, 2)
        out.append(row)
    try:
        TRADE_ORDER_PRICES.write_text(json.dumps(keep), encoding='utf-8')
    except OSError:
        pass
    return out


CAPPED_SINCE = ROSTER.parent / 'capped_since.json'
COLONY_ROSTER = ROSTER.parent / 'colony_roster.json'  # our colonies + pops at the last check (cleared by load_game)


GAINED_SHOW_DAYS = 30  # a gained planet stays in the alerts this many game days


def _gained_row(pid: str, p: dict, name: str, our_id, date, prev_date) -> dict:
    """How a planet that was not ours at the last check became ours. Save fields: planet.original_owner (the first owner),
    planet.colonize_date. A colonize_date after the last check = we settled it; otherwise it changed hands (captured in a war /
    ceded / integrated - the save does not say which, war state does)."""
    orig = p.get('original_owner')
    col_date = str(p.get('colonize_date') or '')
    if col_date and prev_date and col_date > str(prev_date):
        how = 'colonized'
    elif orig is not None and our_id is not None and str(orig) != str(our_id):
        how = 'changed hands (captured / ceded)'
    else:
        how = 'became ours again'
    return {'planet_id': int(pid), 'name': name, 'how': how, 'original_owner': orig, 'colonize_date': col_date or None,
            'system_id': (p.get('coordinate') or {}).get('origin') if isinstance(p.get('coordinate'), dict) else None,
            'seen': str(date), 'since': str(prev_date)}


def colony_changes(s, gained_out: list | None = None) -> tuple[list, list]:
    """(lost, shrinking). lost: colonies of ours in the roster that are no longer ours (campaign 8, 2271: Al-Karak, a tomb world
    colonized in the 2250s, died out at ~100 pops and became an empty pc_nuked planet - nothing reported it).
    shrinking: small colonies (< 500 pops) whose pops fell since the last check.
    gained_out (optional list): filled with colonies that became ours since an earlier check and were seen at most
    GAINED_SHOW_DAYS ago (campaign 9, 2408: Lirchi's Nest was captured and no alert said so). The first check, a date that went
    backwards or a roster that shares under half its colonies with now (campaign switch) only records a baseline."""
    from .localisation import render
    now = {}
    for pid, p, _cid, col in actions_economy._plan_colonies(s):
        now[str(pid)] = {'name': render(p.get('name')), 'pops': _f_float(col.get('num_pops'))}
    try:
        old = json.loads(COLONY_ROSTER.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        old = {}
    lost, shrinking = [], []
    gained = [g for g in (old.get('gained') or []) if isinstance(g, dict)]
    same_campaign = bool(old.get('colonies')) and bool(old.get('date')) and str(old['date']) <= str(s.date) and \
        len(set(old['colonies']) & set(now)) * 2 >= min(len(old['colonies']), len(now) or 1)
    if not same_campaign:
        gained = []
    elif str(old['date']) < str(s.date):
        P = (s._section('planets') or {}).get('planet') or {}
        our_id = s.player_country_id() if hasattr(s, 'player_country_id') else None
        known = {str(g.get('planet_id')) for g in gained}
        for pid in now:
            if pid not in old['colonies'] and pid not in known:
                gained.append(_gained_row(pid, P.get(pid) or {}, now[pid]['name'], our_id, s.date, old['date']))
    gained = [g for g in gained if str(g.get('planet_id')) in now and g.get('seen') and
              0 <= _days_between(g['seen'], s.date) <= GAINED_SHOW_DAYS]
    if gained_out is not None:
        gained_out.extend(gained)
    if same_campaign:
        P = (s._section('planets') or {}).get('planet') or {}
        for pid, d in old['colonies'].items():
            if pid in now:
                if now[pid]['pops'] < d['pops'] - 0.5 and d['pops'] < 500:
                    shrinking.append({'planet_id': int(pid), 'name': now[pid]['name'], 'from': d['pops'], 'to': now[pid]['pops'],
                                      'since': old['date']})
                continue
            p = P.get(pid) or {}
            lost.append({'planet_id': int(pid), 'name': d['name'], 'pops_last': d['pops'], 'owner_now': p.get('owner'),
                         'controller_now': p.get('controller'), 'class_now': p.get('planet_class')})
    COLONY_ROSTER.parent.mkdir(parents=True, exist_ok=True)
    COLONY_ROSTER.write_text(json.dumps({'date': s.date, 'colonies': now, 'gained': gained}, ensure_ascii=False, indent=1),
                             encoding='utf-8')
    return lost, shrinking


def empty_zones(s) -> list:
    """[{planet_id, planet, zones: ['zone_type (zone id) in district_type', ...]}]: our colonies' specialization zones (not the
    government zone_default) with no buildings and no building queued for them. Save path: colony.districts -> districts
    .zone_slots -> zone_slots.zone -> zones {type, buildings}; queued buildings carry their zone id
    (construction.item_mgr.items.*.buildable_planet_building.zone)."""
    from .localisation import render
    D = s._section('districts') or {}
    ZS = s._section('zone_slots') or {}
    Z = s._section('zones') or {}
    items = ((s._section('construction') or {}).get('item_mgr') or {}).get('items') or {}
    queued = set()
    for it in (items.values() if isinstance(items, dict) else []):
        if isinstance(it, dict):
            for k in ('buildable_planet_building', 'buildable_planet_replace_building'):
                for b in _as_list_any(it.get(k)):
                    if isinstance(b, dict) and b.get('zone') is not None:
                        queued.add(str(b['zone']))
    out = []
    for pid, p, _cid, col in actions_economy._plan_colonies(s):
        zones = []
        for d in _as_list_any(col.get('districts')):
            dd = D.get(str(d)) or {}
            for zsid in _as_list_any(dd.get('zone_slots')):
                zid = str((ZS.get(str(zsid)) or {}).get('zone'))
                z = Z.get(zid) or {}
                if z.get('type') and z['type'] != 'zone_default' and not _as_list_any(z.get('buildings')) and zid not in queued:
                    zones.append(f"{z['type']} ({zid}) in {dd.get('type')}")
        if zones:
            out.append({'planet_id': int(pid), 'planet': render(p.get('name')) or str(pid), 'zones': zones})
    return out


def _snap_ctx(s):
    """An action context bound to snapshot s (no MCP server; never exports) for helpers that need ctx.pipe()."""
    from .actions_advisor import _SnapCtx
    return _SnapCtx(s)


def cap_expansion_hint(ctx, s) -> str:
    """'; raise the cap: ...' - storage we could still build (emperor 2212: the capped alert only said sell / spend / switch
    jobs; campaign 6 sat at the energy / alloy / trade caps for decades). 4.6 files: planet building_resource_silo (200
    minerals, 1 per planet, +5000, +5000 more with tech_construction_templates; the game allows it for a player only while
    the country is near a resource cap), starbase building resource_silo (50 alloys, one building slot, +5000 / +10000 with
    tech_construction_templates), tech_mega_engineering +20000. Counts come from the save and the starbase list (game
    dry-runs) - a candidate planet may still lack a free building slot."""
    from . import actions_fleets
    techs = {str(x) for x in _as_list_any(((s.country(None)[1].get('tech_status') or {}).get('technology')))}
    big = 'tech_construction_templates' in techs
    B = s._section('buildings') or {}
    no_silo = 0
    for _pid, _p, _cid, col in actions_economy._plan_colonies(s):
        types = {(B.get(str(b)) or {}).get('type') for b in _as_list_any(col.get('buildings_cache'))}
        no_silo += 'building_resource_silo' not in types
    parts = []
    if no_silo:
        parts.append(f"planet silo (building_resource_silo, 200 minerals, +{10000 if big else 5000} each) on up to {no_silo} colonies "
                     "without one [list_build_options / build]")
    try:
        sb = actions_fleets._list_starbase_options(ctx).get('starbases') or []
        free = sum(len(x.get('free_building_slots') or []) for x in sb)
        have = sum(1 for x in sb for b in (x.get('buildings') or {}).values() if b == 'resource_silo')
        if free:
            parts.append(f"starbase silo (resource_silo, 50 alloys, +{10000 if big else 5000} each) in {free} free starbase building "
                         f"slots, {have} built [starbase_build {{kind: building, type: resource_silo}}]")
    except Exception:  # noqa: BLE001
        pass
    if 'tech_mega_engineering' not in techs:
        parts.append('tech_mega_engineering +20000')
    if not big:
        parts.append('tech_construction_templates doubles every silo')
    return ('; raise the cap: ' + '; '.join(parts)) if parts else ''


def capped_resources(s, st=None) -> list:
    """[(resource, text)] for stockpiles at their cap while the monthly net is still positive (income wasted).
    Important since 2467 (user: the minister was never told - the alert was MEDIUM, outside the per-turn hook, and did not
    stop war_loop); also shown in the hook."""
    if st is None:
        st = actions_economy.economy_state(s)
    out = []
    game = game_caps_now(s)
    for r, cap in _resource_caps(s).items():
        have_r = st['stock'].get(r, 0.0)
        # A stock that sits exactly on a round 5000 is almost certainly the real cap (2456: energy 30000, food 20000,
        # consumer goods 20000 while the estimate said 35000 / 25000 / 30000 - some cap sources are not modelled);
        # not needed when the caps were read from the game
        at_round = not game and have_r >= 10000 and abs(have_r - round(have_r / 5000) * 5000) < 0.5
        net = st['net'].get(r, 0.0) + st['monthly_trades_effect'].get(r, 0.0)
        if cap > 0 and (have_r >= 0.95 * cap or at_round) and net > 0:
            if at_round and have_r < 0.95 * cap:
                cap = have_r
            capnote = f'~{cap:.0f} (estimated cap)' if have_r <= cap * 1.01 else                 f'more than the estimated {cap:.0f} (some cap source is not modelled)'
            if r == 'influence':
                # fixed_max_amount = yes in common/strategic_resources: no silo raises it, and it is not on the market
                # (2296.04: the alert said 'sell' and listed silos)
                out.append((r, f'influence: {have_r:.0f} of {cap:.0f} (fixed cap), still +{net:.0f}/month - that income is wasted; '
                               'spend it: claims (list_claim_targets), outposts (rank_outpost_targets), habitats (160 each, '
                               'habitat_targets), edicts (list_edicts)'))
                continue
            out.append((r, f'{r}: {have_r:.0f} of {capnote}, still +{net:.0f}/month - that income is wasted; sell (market / '
                           'set_monthly_trade), spend, or switch the jobs that make it'))
    # Selling for trade value only moves the waste when trade itself is capped (minister 2474: consumer goods and trade both
    # at cap). The victory score counts gross production, not stock, so the remaining levers are spending or moving jobs.
    if any(r == 'trade' for r, _ in out):
        out = [(r, txt.replace('sell (market / set_monthly_trade), spend, or switch the jobs that make it',
                               'trade is capped too, so selling only moves the waste - spend it or switch the jobs that make it '
                               '(list_job_limits / set_job_limit); the victory score counts production, not stock')
                if r != 'trade' else txt) for r, txt in out]
    # Remind only once a stock has stayed capped for CAPPED_FOR_DAYS (user 2470: "满了一段时间再提醒"). First-seen dates are
    # kept in capped_since.json (a reload / older date restarts them); a resource that drops below the cap is forgotten.
    try:
        since = json.loads(CAPPED_SINCE.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        since = {}
    if _days(s.date) < _days(since.get('_date')):
        since = {}
    now = {r for r, _ in out}
    since = {'_date': s.date, **{r: since.get(r, s.date) for r in now}}
    try:
        CAPPED_SINCE.parent.mkdir(parents=True, exist_ok=True)
        CAPPED_SINCE.write_text(json.dumps(since), encoding='utf-8')
    except OSError:
        pass
    return [(r, text + f' (full since {since[r]})') for r, text in out if _days(s.date) - _days(since[r]) >= CAPPED_FOR_DAYS]


CAP_STALL_SHARE = 0.8  # a stock that stopped rising above this share of the estimate is taken as capped (cap unmodelled)


CAP_PRIOR_MAX_MONTHS = 3  # a ledger record older than this says nothing about a stall now (2637.10: the newest was 2586.11)


def _prior_stock_record(s, ledger):
    """Newest stock-ledger record 1 to CAP_PRIOR_MAX_MONTHS months before the snapshot, or None (no ledger, a load to an
    earlier date, or only old records: a 50-year-old stock is no 'before')."""
    try:
        now = actions_economy._month_index(s.date)
    except (AttributeError, ValueError, TypeError):
        return None
    for rec in reversed(ledger or []):
        try:
            age = now - actions_economy._month_index(rec['date'])
        except (KeyError, ValueError, TypeError):
            continue
        if 1 <= age:
            return rec if age <= CAP_PRIOR_MAX_MONTHS else None
    return None


def ledger_for_caps(s, ledger=None) -> list:
    """The stock ledger, with a record for this month written first when it has none (stockpile_caps runs every tick; the
    ledger was only written by game_alerts, which the tick stopped calling - minister 2637.10: no record since 2586.11, so
    the stall check had no 'before' and a 45,000 consumer-goods cap read as the 50,000 estimate)."""
    if ledger is None:
        ledger = actions_economy._load_ledger()
    try:
        now = actions_economy._month_index(s.date)
        newest = actions_economy._month_index(ledger[-1]['date']) if ledger else None
    except (AttributeError, KeyError, ValueError, TypeError):
        return ledger
    if newest != now:
        try:
            return actions_economy.record_stock_ledger(s)
        except Exception:  # noqa: BLE001 - a record is a convenience, never fail the cap read on it
            return ledger
    return ledger


# Caps learned from a market trade that delivered less than it should (market post-check): {resource: {cap, date, estimate}}.
LEARNED_CAPS = actions_economy.STOCK_LEDGER.parent / 'learned_caps.json'
LEARNED_CAP_TOL = 1.0  # units: a trade gain short by more than this went over the real cap (sell gains round down)


def _load_learned_caps() -> dict:
    try:
        d = json.loads(LEARNED_CAPS.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def _save_learned_caps(d: dict) -> None:
    try:
        LEARNED_CAPS.parent.mkdir(parents=True, exist_ok=True)
        LEARNED_CAPS.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding='utf-8')
    except OSError:
        pass


def learn_cap(resource: str, cap: float, date, estimate: float) -> dict:
    """Record the real cap of `resource` (the stock after a trade that came up short) against today's estimate."""
    d = _load_learned_caps()
    rec = {'cap': round(float(cap), 1), 'date': str(date), 'estimate': round(float(estimate), 1)}
    d[str(resource)] = rec
    _save_learned_caps(d)
    return rec


def _learned_cap(rec, estimate: float, have: float, date) -> float | None:
    """A learned cap still valid now: learned against the same estimate (a new cap source re-estimates it), not dated after
    the snapshot (a load to an earlier save), below the estimate, and not passed by the stock (then the real cap rose)."""
    try:
        cap, est = float(rec['cap']), float(rec['estimate'])
        if date is not None and _days(rec['date']) > _days(date):
            return None
    except (KeyError, TypeError, ValueError):
        return None
    if abs(est - estimate) > 0.5 or cap >= estimate or have > cap + LEARNED_CAP_TOL:
        return None
    return cap


def learned_caps_now(s, base: dict | None = None, st=None) -> dict:
    """{resource: learned cap} valid for this snapshot (see _learned_cap)."""
    d = _load_learned_caps()
    if not d:
        return {}
    base = _resource_caps(s) if base is None else base
    if st is None:
        st = actions_economy.economy_state(s)
    out = {}
    for r, rec in d.items():
        if r in base:
            cap = _learned_cap(rec, base[r], _f_float(st['stock'].get(r, 0.0)), getattr(s, 'date', None))
            if cap is not None:
                out[r] = cap
    return out


def _effective_cap(have: float, cap: float, before) -> float:
    """The estimated cap, lowered to the stock when the stock shows it is the real cap: parked on a round 5000 (unless the
    ledger shows it still rising) or stopped rising above CAP_STALL_SHARE of the estimate (see cap_forecast)."""
    rising = before is not None and have > before + 1
    stalled = before is not None and abs(have - before) <= 1
    at_round = have >= 10000 and abs(have - round(have / 5000) * 5000) < 0.5 and not rising
    if (at_round or (stalled and have >= CAP_STALL_SHARE * cap)) and have < cap:
        return have
    return cap


def cap_estimates(s, st=None, ledger=None) -> dict:
    """{resource: (stock, effective cap estimate)} for every resource with a cap, whatever its monthly net (market checks:
    a one-off trade overflows a cap even when the stock is falling)."""
    if st is None:
        st = actions_economy.economy_state(s)
    game = game_caps_now(s)
    if game:  # the game's own caps: no stall / round-number / learned guesses
        return {r: (_f_float(st['stock'].get(r, 0.0)), cap) for r, cap in game.items() if cap > 0}
    if ledger is None:
        ledger = actions_economy._load_ledger()
    prior = _prior_stock_record(s, ledger)
    prior_stock = (prior or {}).get('stock') if isinstance((prior or {}).get('stock'), dict) else None
    base = _resource_caps(s)
    learned = learned_caps_now(s, base, st)
    out = {}
    for r, cap in base.items():
        if cap <= 0:
            continue
        have = _f_float(st['stock'].get(r, 0.0))
        before = None if prior_stock is None or r not in prior_stock else _f_float(prior_stock[r])
        eff = _effective_cap(have, cap, before)
        out[r] = (have, min(eff, learned[r]) if r in learned else eff)
    return out


CAP_NEAR_SHARE = 0.9  # stockpile_caps 'near_cap': stocks at or above this share of the cap (tick STOCK CAPS line)


def near_caps(caps: dict, learned: dict | None = None, game: dict | None = None) -> list:
    """[{resource, stock, cap_estimate, share, capped}] for stocks at >= CAP_NEAR_SHARE of their cap, whatever the net
    (minister 2525.09: trade sat at 70000/70000 and a 9,354-trade sale was wasted; the tick showed no cap for trade)."""
    rows = []
    for r, (have, cap) in sorted(caps.items()):
        if cap > 0 and have >= CAP_NEAR_SHARE * cap:
            row = {'resource': r, 'stock': round(have), 'cap_estimate': round(cap), 'share': round(have / cap, 3),
                   'capped': have >= cap - 0.5}
            if r in (game or {}) and abs(game[r] - cap) < 0.5:
                row['cap_source'] = 'game'
            elif r in (learned or {}) and abs(learned[r] - cap) < 0.5:
                row['cap_source'] = 'learned'
            rows.append(row)
    return sorted(rows, key=lambda x: -x['share'])


def cap_forecast(s, st=None, ledger=None) -> list:
    """Per stockpiled resource with a positive monthly net (monthly trades included): stock, estimated cap, net and months
    until the stock reaches the cap. Forward-looking twin of capped_resources, with no 'full for 90 days' delay
    (minister 2489.02: alloys sat at the 35k cap for six months during a 6-month background wait).
    at_cap means the stock is at / over the estimate, or the stock ledger shows it stopped rising (then the stock is the real
    cap); a stock that is still rising is never at_cap below the estimate (minister 2490.02: alloys 33517 -> 34524 at +335/mo
    showed AT CAP under the old 95% band)."""
    if st is None:
        st = actions_economy.economy_state(s)
    rows = []
    # a stock parked on a round 5000 is the real cap (see capped_resources) - unless the ledger shows it still rising
    for r, (have, cap) in sorted(cap_estimates(s, st, ledger).items()):
        net = _f_float(st['net'].get(r, 0.0)) + _f_float(st['monthly_trades_effect'].get(r, 0.0))
        if net <= 0:
            continue
        at_cap = have >= cap - 0.5
        rows.append({'resource': r, 'stock': round(have), 'cap_estimate': round(cap), 'net_per_month': round(net, 1),
                     'at_cap': at_cap, 'months_to_cap': 0.0 if at_cap else round(max(cap - have, 0.0) / net, 1)})
    return rows


def income_by_category(budget_month) -> dict:
    """{category: {resource: amount}} of a budget month's income, positive amounts only."""
    out: dict = {}
    for cat, res in ((budget_month or {}).get('income') or {}).items() if isinstance(budget_month, dict) else []:
        row = {str(k): round(v, 2) for k, v in ((k, _f_float(x)) for k, x in res.items()) if v and v > 0} if isinstance(res, dict) else {}
        if row:
            out[str(cat)] = row
    return out


@action('income_by_category', 'Monthly income by budget category and resource (read-only), and lost_since_last_month = the category / resource '
        'pairs that paid last month and pay nothing now (a lapsed source nobody announced)',
        params={'resource': 'only this resource (e.g. influence), default all', 'max_age_s': 'oldest snapshot accepted, seconds, default 60'})
def _income_by_category(ctx, resource: str | None = None, max_age_s: float = 60) -> dict:
    s = ctx.snapshot(max_age_s)
    _, c = s.country(None)
    b = c.get('budget') or {}
    cur, last = income_by_category(b.get('current_month')), income_by_category(b.get('last_month'))
    if resource:
        cur, last = ({k: {resource: v[resource]} for k, v in d.items() if resource in v} for d in (cur, last))
    return {'income': cur, 'snapshot_date': getattr(s, 'date', None),
            'lost_since_last_month': [{'category': k, 'resource': r, 'was': x} for k, v in last.items() for r, x in v.items()
                                      if r not in cur.get(k, {})]}


@action('stockpile_caps', 'Stockpile caps (read-only): for every stockpiled resource with a cap: stock, cap, cap_source, net/month '
        '(monthly trades included), at_cap and months_to_cap (sorted by it; None when the net is not positive), plus near_cap = every stock at >= 90% of its cap '
        'whatever the net. The cap is read from the game (cap_source game: strategic_resources max + our '
        'country_resource_max_add modifiers); when that read fails it is an estimate (techs, colony and starbase buildings).',
        params={'max_age_s': 'max snapshot age in seconds, default 60'})
def _stockpile_caps(ctx, max_age_s: float = 60) -> dict:
    s = ctx.snapshot(max_age_s)
    game = read_game_caps(ctx, s)
    st = actions_economy.economy_state(s)
    ledger = ledger_for_caps(s)
    caps = cap_estimates(s, st, ledger)
    learned = learned_caps_now(s, None, st) or {}
    rows = cap_forecast(s, st, ledger)
    # minister 2638.04: CG / food (falling) were missing from 'resources' - list every capped stock; a stock not rising
    # never reaches the cap, so months_to_cap None and at_cap False (the tick's CAP AHEAD line skips it)
    rising = {x['resource'] for x in rows}
    for r, (have, cap) in sorted(caps.items()):
        if r not in rising:
            net = _f_float(st['net'].get(r, 0.0)) + _f_float(st['monthly_trades_effect'].get(r, 0.0))
            rows.append({'resource': r, 'stock': round(have), 'cap_estimate': round(cap), 'net_per_month': round(net, 1),
                         'at_cap': False, 'months_to_cap': None})
    for x in rows:
        x['cap_source'] = 'game' if game else 'learned' if x['resource'] in learned else 'estimate'
    rows.sort(key=lambda x: (x['months_to_cap'] is None, x['months_to_cap'] or 0.0, x['resource']))
    return {'snapshot_date': s.date, 'resources': rows, 'cap_source': 'game' if game else 'estimate',
            'near_cap': near_caps(caps, learned, game),
            'note': ('caps read from the game (strategic_resources max + our country_resource_max_add modifiers), exact. '
                     if game else 'caps could not be read from the game (pipe / console scope), so they are estimates. ') +
                    'The stock is clipped to the cap at the month tick. Estimates only: at_cap = stock at / over the estimate, or stopped rising since last month '
                    '(stock ledger, written here once a month) above 80% of it or on a round 5000 - then the stock is taken '
                    'as the real cap. A market trade that delivered less than it should teaches the real cap '
                    "(cap_source 'learned', kept until the stock passes it or the estimate changes). "
                    f'near_cap = every stock at >= {CAP_NEAR_SHARE:.0%} of its cap whatever the net: a one-off market trade '
                    'into a capped stock is lost (market checks it)'}


LEADER_AGE_WARN_YEARS = 5  # warn this many years before the define age where leader death chances start rising


def _leader_age(s, l) -> int | None:
    """Leader age in years: the save keeps the birth date in `date` (`age` is 0 in 4.x saves)."""
    born = _days(l.get('date'))
    if not born:
        return None
    return int((_days(s.date) - born) / 360)


def _governance_alerts(ctx, s, add) -> None:
    """Over-capacity, uncast Galactic Community vote, old ruler / councillors (all game rules, no situation-specific thresholds)."""
    import re
    from . import config
    me = str(s.player_country_id())
    _, c = s.country(me)
    # 1) capacities: going over costs upkeep (naval) / influence (starbases); naval max is the game's live value
    try:
        r = ctx.pipe().request('empire_stats')
        used, mx = _f_float(c.get('used_naval_capacity')), _f_float(r.get('naval_capacity_max'))
        if mx and used > mx:
            # Ship upkeep is energy + alloys. When both stockpiles sit at their cap the extra upkeep only eats overflow
            # (minister 2491.05: kept 14% over on purpose) - then it is a low-cost notice, not a stop.
            st_c, caps = actions_economy.economy_state(s), _resource_caps(s)
            # at the cap = within 5% of the estimated cap, or just under a round 5000 (the real caps found so far: energy 30000,
            # alloys 20000 while the estimate said more - see capped_resources). With a monthly sell of the overflow the stock
            # hovers a little below the cap (2491.11: 29961 / 19950), hence 1% rather than an exact match.
            full = {r for r in ('energy', 'alloys') if (have := st_c['stock'].get(r, 0.0)) >= 0.95 * caps.get(r, float('inf'))
                    or (have >= 10000 and 0 <= round(have / 5000) * 5000 - have < 0.01 * have)}
            cheap = full == {'energy', 'alloys'}
            text = f'naval capacity {used:.0f} / {mx:.0f} ({(used / mx - 1) * 100:.0f}% over): every ship costs more upkeep'
            if cheap:
                add('over_capacity_cheap', text + ' - energy and alloys are both at their cap, so the extra upkeep only eats overflow '
                    '(it still shrinks what could be sold for trade)', {'kind': 'naval'}, title='Over naval capacity (low cost)', priority='LOW')
            else:
                add('over_capacity', text + ' - anchorages / disband / stop building', {'kind': 'naval'},
                    title='Over naval capacity', priority='HIGH')
    except Exception:  # noqa: BLE001
        pass
    su, sc = _f_float(c.get('starbase_capacity_used')), _f_float(c.get('starbase_capacity'))
    if sc and su > sc:
        add('over_capacity', f'starbase capacity {su:.0f} / {sc:.0f}: {actions_fleets.OVER_CAPACITY_NOTE} - '
            'downgrade spare starbases to outposts, cancel a queued upgrade (starbase_queue_cancel) or raise the cap', {'kind': 'starbase'}, title='Over starbase capacity', priority='HIGH')
    # leaders over their class cap: more unity upkeep and less XP for the whole class (minister 2226.04 / 2229.04: officials
    # over the cap twice, unity fell to -12.9 a month). The cap is the game's (class base + modifiers probed live).
    try:
        from . import actions_leaders
        from .actions_core import _leader_pool
        mine, _pool = _leader_pool(s)
        for cls, row in (actions_leaders._leader_capacity(ctx, s, mine).get('by_class') or {}).items():
            if row.get('max') is not None and row['used'] > row['max']:
                add('over_capacity', f"{cls} leaders {row['used']} / {row['max']} ({row['used'] - row['max']} over the cap): "
                    f"every {cls} costs more unity upkeep and gains XP x {row.get('xp_mult')} - dismiss_leader the least "
                    "useful one or raise the cap (list_leaders shows who is idle)",
                    {'kind': 'leader', 'class': cls}, title='Over leader capacity', priority='HIGH')
    except Exception:  # noqa: BLE001
        pass
    # 2) Galactic Community: a resolution is up for vote and we have not voted
    gc = s._section('galactic_community') or {}
    if me in [str(m) for m in _as_list_any(gc.get('members'))]:
        R = s._section('resolution') or {}
        for rid in _as_list_any(gc.get('voting')):
            res = R.get(str(rid)) or {}
            # resolution.voting = {country: date of its vote}; supporters / opponents list the sides. Not voting counts as
            # abstaining (minister 2494.03: vote_abstain on resolution 64 -> "United Nations of Earth is already abstaining").
            voted = me in {str(k) for k in (res.get('voting') or {})} if isinstance(res.get('voting'), dict) else False
            voted = voted or any(me in [str(x) for x in _as_list_any(res.get(k))] for k in ('supporters', 'opponents', 'abstain'))
            if not voted:
                add('gc_vote_open', f"Galactic Community vote on {res.get('type')} (resolution {rid}), {gc.get('days')} days left - we have "
                    "not voted, which counts as abstaining; to support or oppose: galactic_community / galactic_community_act "
                    "{what: vote_support|vote_oppose} (nothing to do if abstaining is intended)",
                    {'resolution_id': str(rid)}, title='Galactic Community vote', priority='HIGH')
    # 3) ruler and councillors close to the age where death chances start (defines LEADER_LIFESPAN_DEATH_CHANCE_AGE;
    #    species / trait lifespan modifiers are not modelled - the warning comes early rather than late)
    try:
        txt = (config.GAME_DIR / 'common' / 'defines' / '00_defines.txt').read_text(encoding='utf-8-sig', errors='replace')
        death_age = int(re.search(r'LEADER_LIFESPAN_DEATH_CHANCE_AGE\s*=\s*(\d+)', txt).group(1))
    except (OSError, AttributeError):
        death_age = 80
    L = s._section('leaders') or {}
    CP = s._section('council_positions') or {}
    CP = CP.get('council_positions', CP)
    posts = {str(c.get('ruler')): 'ruler'}
    for pos in _as_list_any((c.get('government') or {}).get('council_positions')):
        lid = (CP.get(str(pos)) or {}).get('leader')
        if lid is not None:
            posts.setdefault(str(lid), (CP.get(str(pos)) or {}).get('type') or 'council')
    for lid, l in L.items():
        if not isinstance(l, dict) or str(l.get('country')) != me:
            continue
        cl = l.get('council_location') if isinstance(l.get('council_location'), dict) else {}
        post = posts.get(str(lid)) or (f"council seat {cl.get('id')}" if cl.get('type') == 'council_position' else None)
        age = _leader_age(s, l)
        if post and age is not None and age >= death_age - LEADER_AGE_WARN_YEARS:
            add('leader_old', f"{s._leader_name(lid)} ({post}, {l.get('class')} L{l.get('level')}) is {age}: death chances start at "
                f"{death_age} and rise every year - line up a successor (leader_vacancies / list_council)",
                {'leader_id': str(lid)}, title='Leader near end of life', priority='MEDIUM')


def _domestic_alerts(s, add) -> None:
    """Bar alerts about domestic affairs re-derived from the save (see ALERT_COVERAGE)."""
    from .localisation import render
    me = str(s.player_country_id())
    _, c = s.country(me)
    gov = c.get('government') or {}
    # election
    ne = c.get('next_election')
    if ne and 0 <= _days_between(s.date, ne) <= 360:
        add('alert_election', f'election on {ne} ({_days_between(s.date, ne)} days) - support_candidate to back a candidate',
            {'date': ne}, priority='MEDIUM')
    # council agenda
    if not gov.get('council_agenda'):
        add('alert_available_council_agenda', 'no council agenda set - list_agendas / set_agenda', priority='MEDIUM')
    # civic points
    try:
        from . import actions_government
        cp = actions_government._civic_points(s)
        if cp['free'] > 0:
            add('alert_can_upgrade_government', f"{cp['free']} free civic point(s) ({cp['used']}/{cp['total']}) - list_civics / add_civic",
                priority='MEDIUM')
    except Exception:  # noqa: BLE001
        pass
    # monthly trades vs trade value, capped resources
    try:
        st = actions_economy.economy_state(s)
        cost = -st['monthly_trades_effect'].get('trade', 0.0)
        have = st['stock'].get('trade', 0.0) + st['net'].get('trade', 0.0)
        if cost > 0 and have < cost:
            add('alert_cannot_afford_monthly_trade', f'monthly trades cost {cost:.0f} trade, we will have {have:.0f} - '
                'list_monthly_trades / set_monthly_trade', priority='HIGH')
        # Standing monthly sells that make a resource's planned net negative (minister 2432.08: a food sell order planned
        # against an old surplus left food at 123, -279/month)
        for r in ('food', 'energy', 'minerals', 'alloys', 'consumer_goods') + actions_economy.STRATEGIC:
            eff = st['monthly_trades_effect'].get(r, 0.0)
            planned = st['net'].get(r, 0.0) + eff
            have_r = st['stock'].get(r, 0.0)
            if eff < 0 and planned < 0 and have_r / -planned < 24:
                add('monthly_sell_drains', f'{r}: monthly sell {-eff:.0f} turns net {st["net"].get(r, 0.0):+.0f} into {planned:+.0f}/month, '
                    f'stock {have_r:.0f} lasts ~{have_r / -planned:.0f} months - cut the sell (list_monthly_trades / set_monthly_trade)',
                    {'resource': r}, title='Monthly sell drains stock', priority='HIGH')
        # Standing monthly buys we do not need while trade value is falling (2476.09: crystals bought with 160 years of stock,
        # gases bought while self-sufficient; the cheap energy buy was cancelled instead because nothing pointed at these)
        # Buys also add economy power (weight per unit, see victory_status), so the text only says the stock does not need
        # them; resources that queued construction orders will consume are skipped (2491.04: a mineral buy covering 1400 of
        # queued stations was called unneeded).
        trade_planned = st['net'].get('trade', 0.0) + st['monthly_trades_effect'].get('trade', 0.0)
        if trade_planned < 0:
            queued = queued_build_costs(s)['cost']
            for r in ('food', 'energy', 'minerals', 'alloys', 'consumer_goods') + actions_economy.STRATEGIC:
                eff = st['monthly_trades_effect'].get(r, 0.0)
                own, have_r = st['net'].get(r, 0.0), st['stock'].get(r, 0.0)
                if eff > 0 and not queued.get(r) and (own >= 0 or have_r / -own > 120):
                    why = f'own net {own:+.1f}/month' if own >= 0 else f'stock {have_r:.0f} lasts ~{have_r / -own / 12:.0f} years without it'
                    add('monthly_buy_unneeded', f'{r}: monthly buy {eff:.0f} while trade value falls {trade_planned:+.0f}/month and {why} - '
                        'the stock does not need it; keep it only if it is bought for score (points per trade = weight / buy price), '
                        'otherwise cut it (list_monthly_trades / set_monthly_trade)', {'resource': r}, title='Monthly buy not needed', priority='MEDIUM')
        # Monthly orders the game did not execute last month (budget trade_balance.monthly_trades; minister 2436.11: volatile
        # motes buy of 42 executed in 2 of 4 months - most likely not enough trade value on the 1st for the costliest order)
        from . import actions_market
        fresh = new_trade_order_ids(s)
        fills = actions_market.monthly_trade_fills(s)
        for f in fills:
            who = {'resource': f['resource'], **({'side': 'sell'} if f['ordered'] < 0 else {})}  # a buy and a sell are two alerts
            # Strategic buy that mostly did not run while that stock is nearly empty (minister 2459): ship components and
            # buildings stall on these, so it is HIGH even when the fill alternates
            short = strategic_buy_short_text(f, st['stock'], fresh)
            if short:
                add('strategic_buy_short', short, {'resource': f['resource']}, title='Strategic buy not filled, stock low', priority='HIGH')
                continue
            if not f['filled_last_month'] and not fresh & {str(i) for i in f['ids']}:
                # Known alternating fill (motes, 2436-37): if the two-month average still keeps the resource from falling,
                # list it without stopping war_loop (minister 2437: it stopped the loop every other month)
                avg = (f['last_month'] + f['this_month']) / 2
                # Minister 2358 (campaign 8): it still stopped war_loop about every other month. Important only when the
                # two-month average is under half the order, or the stock lasts < 3 months at the structural net + average.
                r_net = st['net'].get(f['resource'], 0.0) + sum((x['last_month'] + x['this_month']) / 2 for x in fills
                                                                if x['resource'] == f['resource'])
                r_have = st['stock'].get(f['resource'], 0.0)
                short_runway = r_net < 0 and r_have / -r_net < 3
                if abs(avg) >= 0.5 * abs(f['ordered']) and not short_runway:
                    add('monthly_trade_alternating', f"{f['resource']}: order {f['ordered']:+.0f} not filled every month; two-month "
                        f"average {avg:+.0f} (>= half the order), structural net {st['net'].get(f['resource'], 0.0):+.0f}, stock "
                        f"{r_have:.0f}", who,
                        title='Monthly trade runs every other month', priority='LOW')
                    continue
                if f['ordered'] < 0:  # a sell needs its goods, not trade value (minister 2286.10)
                    add('monthly_trade_not_filled', f"{f['resource']}: monthly sell {f['ordered_last_month']:+.0f} but last month executed "
                        f"{f['last_month']:+.0f} (this month {f['this_month']:+.0f}); {f['resource']} in stock {r_have:.0f}. A sell is skipped when "
                        "the stock before the month's income is below the amount (inferred from saves; list_monthly_trades -> unfilled has "
                        'the numbers) - hold the amount when the month ends, or lower the order', who,
                        title='Monthly trade not filled', priority='HIGH')
                    continue
                add('monthly_trade_not_filled', f"{f['resource']}: monthly order {f['ordered_last_month']:+.0f} but last month executed {f['last_month']:+.0f} "
                    f"(this month {f['this_month']:+.0f}); trade value {st['stock'].get('trade', 0.0):.0f}. An order is skipped when the trade value "
                    'before the monthly income and sale proceeds does not cover every buy (inferred from saves, not confirmed in the '
                    'game code; list_monthly_trades -> unfilled has the numbers) - keep more trade value, '
                    'shrink another order, or buy the rest one-off (market)', who,
                    title='Monthly trade not filled', priority='HIGH')
        # Planetary deficit logistics (minister 2440.10: an unexplained -362 trade/month line)
        dc = actions_economy.planet_deficit_costs(s)
        tin = _f_float(st['income'].get('trade'))
        if dc['total_trade_per_month'] > max(50.0, 0.15 * tin):
            add('planet_deficit_logistics', f"colonies with local deficits cost {dc['total_trade_per_month']:.0f} trade/month "
                f"({', '.join(f'{r} {v:.0f}' for r, v in list(dc['by_resource'].items())[:4])}); worst: "
                + ', '.join(f"{x['planet']} {x['resource']} -{x['local_deficit']:.0f} = {x['trade_per_month']:.0f}" for x in dc['top'][:4])
                + ' - deficit_costs', {}, title='Planetary deficit logistics', priority='MEDIUM')
        capped = capped_resources(s, st)
        hint = cap_expansion_hint(_snap_ctx(s), s) if any(r != 'influence' for r, _ in capped) else ''
        for r, text in capped:
            add('alert_capped_resources', text + ('' if r == 'influence' else hint), {'resource': r},
                title='Resource at its cap', priority='HIGH')
    except Exception:  # noqa: BLE001
        pass
    # declining pops: one alert listing every colony that shrank last month (colony.last_month_growth_data, pop units)
    P = (s._section('planets') or {}).get('planet') or {}
    COL = s._section('colony') or {}
    shrinking, empire_change = [], 0.0
    for pid, p in P.items():
        if not (isinstance(p, dict) and str(p.get('owner')) == me and p.get('colony') is not None):
            continue
        g = ((COL.get(str(p['colony'])) or {}).get('last_month_growth_data') or {}).get('growth_and_size') or {}
        empire_change += _f_float(g.get('growth'))
        if _f_float(g.get('growth')) < 0:
            shrinking.append((_f_float(g.get('growth')), f"{render(p.get('name'))}({pid}) {_f_float(g.get('growth')):+.0f} of "
                              f"{_f_float(g.get('month_start_size')):.0f}"))
    # 2429.06: 20 colonies 'lost' 101 pops, but migration summed to 0 over our colonies - pops moving between our own planets.
    # Only a net loss for the whole empire is a real decline.
    if shrinking and empire_change < 0:
        shrinking.sort()
        add('alert_declining_pops', f"empire lost {empire_change:+.0f} pops last month; {len(shrinking)} colonies shrank (total {sum(x for x, _ in shrinking):+.0f}): "
            + ', '.join(t for _, t in shrinking[:10]) + ' - growth_report / growth_levers (emigration, purge, starvation?)',
            {'planets': len(shrinking)}, priority='MEDIUM')
    # special projects with a deadline (days_left): debris research etc.
    for sp in _as_list_any((c.get('events') or {}).get('special_project')):
        if isinstance(sp, dict) and sp.get('days_left') is not None:
            what = sp.get('special_project') or ('debris analysis (debris ' + str(sp.get('debris')) + ')' if sp.get('debris') else 'project')
            add('alert_timed_project', f"special project {sp.get('id')} {what}: {sp.get('days_left')} days left - a science ship "
                'must research it before it expires: list_special_projects / research_project {fleet_id, project_id}', {'project_id': sp.get('id')}, priority='MEDIUM')
    # situations close to their next stage
    for sid, v in ((s._section('situations') or {}).get('situations') or {}).items():
        if not isinstance(v, dict) or str(v.get('country')) != me:
            continue
        prog, rate = _f_float(v.get('progress')), _f_float(v.get('last_month_progress'))
        nxt = next((_f_float(d.get('end')) for d in _as_list_any(v.get('stage_durations'))
                    if isinstance(d, dict) and _f_float(d.get('start')) <= prog < _f_float(d.get('end'))), None)
        if nxt is not None and rate > 0 and (nxt - prog) / rate <= 12:
            tgt = v.get('target') or {}
            where = f" on planet {tgt.get('id')}" if tgt.get('type') == 'planet' else ''
            add('alert_imminent_situation', f"{v.get('type')}{where}: progress {prog:.0f}, +{rate:.1f}/month, next stage at {nxt:.0f} in "
                f"~{(nxt - prog) / rate:.0f} months (stage {v.get('stage')}, approach {v.get('approach')}) - list_situations / "
                'set_situation_approach', {'situation_id': sid}, priority='HIGH' if 'revolt' in str(v.get('type')) else 'MEDIUM')
    # resource deficit situations: their stage penalties are active now (minister 2667.10: energy weapons -70% unnoticed)
    try:
        deficits = deficit_situations(s)
    except Exception:  # noqa: BLE001 - no budget in the snapshot
        deficits = []
    for d in deficits:
        add('alert_deficit_situation', d['text'], {'situation_id': d['situation_id'], 'resource': d['resource'],
            'stage': d['stage'], 'military_penalties': d['military_penalties']}, title='Resource deficit penalties', priority='HIGH')
    # federation cohesion
    fid = c.get('federation')
    fed = (s._section('federation') or {}).get(str(fid)) if fid is not None else None
    if isinstance(fed, dict):
        fp = fed.get('federation_progression') or {}
        coh = _f_float(fp.get('cohesion'))
        if coh < 0:
            add('alert_federation_low_cohesion', f"federation cohesion {coh:.0f} (experience {fp.get('experience')}, level "
                f"{fp.get('levels')}) - negative cohesion drains experience / level; "
                f"an official as representative raises it: assign_leader {{leader_id, federation: true}}",
                {'federation_id': str(fid)}, priority='MEDIUM')
        try:
            from .actions_federation import federation_state
            fs = federation_state(s) or {}
        except Exception:  # noqa: BLE001 - no leaders in the snapshot
            fs = {}
        if fs.get('representative_vacant'):
            add('alert_federation_no_representative', 'our representative post in the federation is empty: cohesion falls without one. '
                'assign_leader {leader_id, federation: true} (an official)', {'federation_id': str(fid)},
                title='No federation representative', priority='HIGH')


def _hostile_country_types() -> set:
    """Country types whose definition says faction = { hostile = yes } (common/country_types): space amoebas, drones, pirates ...
    Placid Tiyanki say hostile = no and are not reported."""
    from . import config
    from .clausewitz import parse_script
    out = set()
    for f in sorted((config.GAME_DIR / 'common' / 'country_types').glob('*.txt')):
        try:
            d = parse_script(f.read_bytes())
        except Exception:  # noqa: BLE001
            continue
        for k, v in (d.items() if isinstance(d, dict) else ()):
            fac = v.get('faction') if isinstance(v, dict) else None
            if isinstance(fac, dict) and fac.get('hostile') == 'yes':
                out.add(k)
    return out


def _title(key: str) -> str:
    from . import localisation as L
    return L._lookup(key + '_title') or L._lookup(key) or key


def _load_roster() -> dict:
    try:
        d = json.loads(ROSTER.read_text(encoding='utf-8'))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def note_dismissed(leader_id) -> None:
    """Called by dismiss_leader so a dismissal is not reported as a death."""
    d = _load_roster()
    d.setdefault('dismissed', [])
    if str(leader_id) not in d['dismissed']:
        d['dismissed'].append(str(leader_id))
    ROSTER.parent.mkdir(parents=True, exist_ok=True)
    ROSTER.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding='utf-8')


def _post(s, l: dict, council_names: dict) -> str:
    """Human description of a leader's job: council seat / fleet / planet / envoy mission / idle."""
    from .localisation import render
    cl = l.get('council_location')
    if isinstance(cl, dict) and cl.get('type'):
        return f'council: {council_names.get(str(cl.get("id")), cl.get("id"))}'
    loc = l.get('location')
    if not isinstance(loc, dict):
        return 'idle'
    t, i = loc.get('type'), str(loc.get('id'))
    if t == 'ship':
        sh = (s._section('ships') or {}).get(i) or {}
        f = (s._section('fleet') or {}).get(str(sh.get('fleet'))) or {}
        return f'fleet {render(f.get("name")) or sh.get("fleet")} ({sh.get("fleet")})'
    if t == 'planet':
        from .actions_leaders import governed_planet
        pid = governed_planet(s, loc)
        if pid is None:
            return f'misplaced governor (post {i} is no colony of ours: governs nothing)'
        p = s._section('planets')['planet'][pid]
        return f'governor of {render(p.get("name")) or pid} ({pid})'
    return f'{t} {loc.get("assignment") or ""} {i}'.strip()


def leader_changes(s) -> list:
    """Compare our leaders with the stored roster: leaders that vanished (died, unless we dismissed them). Updates the roster."""
    me = str(s.player_country_id())
    _, c = s.country(me)
    owned = {str(x) for x in c.get('owned_leaders') or []}
    L = s._section('leaders') or {}
    council_names = {}
    CP = s._section('council_positions') or {}
    CP = CP.get('council_positions', CP)
    for pid, p in (CP.items() if isinstance(CP, dict) else ()):
        if isinstance(p, dict) and str(pid) not in council_names:
            council_names[str(pid)] = _title(str(p.get('type'))) if p.get('type') else str(pid)
    now = {}
    for lid in owned:
        l = L.get(lid)
        if isinstance(l, dict):
            ruler = str(c.get('ruler')) == lid  # a ruler has no location (2410.01.08: ruler Fran Harrington died unnoticed)
            now[lid] = {'name': s._leader_name(lid), 'class': l.get('class'), 'level': l.get('level'),
                        'post': 'ruler (head of state)' if ruler else _post(s, l, council_names), 'is_ruler': ruler,
                        'traits': [x for x in _as_list_any(l.get('traits')) if isinstance(x, str)]}
    old = _load_roster()
    out = []
    if old.get('leaders'):
        dismissed = set(old.get('dismissed') or [])
        for lid, info in old['leaders'].items():
            if lid not in now:
                if lid in dismissed:
                    continue
                out.append({'leader_id': int(lid), **info, 'last_seen': old.get('date'),
                            'what': 'leader no longer ours (died, or left without a dismiss_leader call) - refill the post'})
    ROSTER.parent.mkdir(parents=True, exist_ok=True)
    ROSTER.write_text(json.dumps({'date': s.date, 'leaders': now, 'dismissed': []}, ensure_ascii=False, indent=1), encoding='utf-8')
    return out


def collect(ctx, s) -> list:
    """All re-derived alerts for snapshot s: [{key, title, priority, objects, detail}] (important first)."""
    from .actions_core import pinned_snapshot
    with pinned_snapshot(ctx, s):  # helpers asking ctx.snapshot(0) reuse s instead of exporting again
        return _collect(ctx, s)


def _collect(ctx, s) -> list:
    from .localisation import render
    me = str(s.player_country_id())
    out = []

    def add(key, detail, objects=None, title=None, priority=None):
        out.append({'key': key, 'title': title or _title(key), 'important': key in IMPORTANT,
                    'priority': priority or ('HIGH' if key in IMPORTANT else 'LOW'), 'objects': objects or {}, 'detail': detail})

    # Plan steps whose `when` condition is met (minister 2419: the 10th Fleet reached Shuckon ~2418.11, plan 7 step 2 became due,
    # war_loop kept running two months). Important -> war_loop stops the first time; date-only steps stay plain reminders.
    try:
        from . import actions_plans
        for pl in actions_plans.load()['plans']:
            for st in pl.get('steps') or []:
                if st.get('done') or not st.get('when'):
                    continue
                stt = actions_plans.step_status(s, st)
                if stt.get('due'):
                    add('plan_step_due', f"plan #{pl['id']} ({pl['title']}) step {st['n']}: {st['do']} - {stt['why']}",
                        {'plan_id': pl['id'], 'step': st['n']}, title='Plan step due')
    except Exception:  # noqa: BLE001
        pass
    # Confirm stalls against live memory first: the dump can be days old and the fleet may have just left (minister 2420:
    # "2nd Fleet stuck at Fenni" while it was already at Dirmius heading home)
    try:
        live_sys = {str(f['id']): str(f['system']) for f in ctx.pipe().request('fleets_live', systems='').get('fleets') or []}
    except Exception:  # noqa: BLE001
        live_sys = {}
    for r in stalled_fleets(s):
        pos = (json.loads(POSITIONS.read_text(encoding='utf-8')) if POSITIONS.exists() else {}).get(str(r['fleet_id'])) or {}
        now = live_sys.get(str(r['fleet_id']))
        if r['system'] != 'MIA' and now is not None and pos.get('system') and now != pos['system']:
            continue  # moved since the dump
        if r['system'] == 'MIA':
            # an MIA fleet cannot be ordered: a notice, not a stop (minister 2343.09)
            add('fleet_mia_overdue', f"{r['name']} ({r['fleet_id']}) MIA since {r['since']} ({r['days']} days) and past its expected "
                f"arrival: {'; '.join(r['why_it_should_move'])} - it cannot be ordered while MIA; disband it if it never returns",
                {'fleet_id': r['fleet_id']}, title='Fleet MIA overdue', priority='MEDIUM')
            continue
        add('fleet_stalled', f"{r['name']} ({r['fleet_id']}) stuck at {r['system']} since {r['since']} ({r['days']} days), "
            f"order {r['order']}; should move: {'; '.join(r['why_it_should_move'])}", {'fleet_id': r['fleet_id']}, title='Fleet stalled')
    try:
        gained: list = []
        lost, shrinking = colony_changes(s, gained)
        for d in gained:
            add('planet_gained', f"planet {d['name']} ({d['planet_id']}) is ours since the check of {d['since']} "
                f"(seen {d['seen']}): {d['how']}; original owner {d['original_owner']}, colonize_date {d['colonize_date']} - "
                "check its stability / unrest and garrison (get_planet), and whether a war goal still needs it",
                {'planet_id': d['planet_id']}, title='Planet gained', priority='HIGH')
        for d in lost:
            add('colony_lost', f"colony {d['name']} ({d['planet_id']}, {d['pops_last']:.0f} pops at the last check) is no longer ours: "
                f"owner {d['owner_now']}, controller {d['controller_now']}, class {d['class_now']} (died out / ceded / destroyed) - -50 score",
                {'planet_id': d['planet_id']}, title='Colony lost', priority='HIGH')
        for d in shrinking:
            add('colony_shrinking', f"small colony {d['name']} ({d['planet_id']}) shrank {d['from']:.0f} -> {d['to']:.0f} pops since "
                f"{d['since']}: low habitability / unrest? (growth_levers {{planet_id}}, resettle_pops) - a colony at 0 pops is lost",
                {'planet_id': d['planet_id']}, title='Colony shrinking', priority='MEDIUM')
    except Exception as e:  # noqa: BLE001
        add('alerts_partial', f'colony roster check failed: {type(e).__name__}: {e}', priority='LOW')
    for d in leader_changes(s):
        add('leader_lost', f'{d["class"]} {d["name"]} (lvl {d["level"]}) is gone; post was: {d["post"]}',
            {'leader_id': d['leader_id']}, title='Leader lost')
    # hostile fleets in our systems: countries we are at war with, and country types the game marks hostile
    owned_sys = set(s.owned_system_ids())
    hostile_types = _hostile_country_types()
    enemies = actions_fleets._at_war_with(s)
    F = s._section('fleet') or {}
    C = s._section('country') or {}
    for cid, cc in (C.items() if isinstance(C, dict) else ()):
        if cid == me or not isinstance(cc, dict):
            continue
        if not (cid in enemies or cc.get('type') in hostile_types):
            continue
        for x in _as_list_any((cc.get('fleets_manager') or {}).get('owned_fleets')):
            fid = str(x.get('fleet')) if isinstance(x, dict) else None
            f = F.get(fid) or {}
            if not fid or f.get('ship_class') not in (None, 'shipclass_military') or _f_float(f.get('military_power')) <= 0:
                continue
            sid = str(((f.get('movement_manager') or {}).get('coordinate') or {}).get('origin'))
            if sid in owned_sys:
                text = (f'{render(f.get("name")) or fid} ({render(cc.get("name")) or cid}, power '
                        f'{_f_float(f.get("military_power")):.0f}) in our system {s._system_name(sid)}')
                ctrl = _system_controller(s, sid)
                if ctrl is not None and ctrl != me:
                    # the enemy already occupies the system (star controller): no new decision there; the fleet pacing
                    # between two occupied systems stopped war_loop every few months (minister 2339, Cardorth 2736)
                    add('hostile_in_occupied_system', text + ' (system occupied by the enemy)',
                        {'fleet_id': int(fid), 'system_id': int(sid), 'country_id': cid}, title='Hostile fleet in occupied system',
                        priority='MEDIUM')
                else:
                    add('alert_hostile_in_system', text, {'fleet_id': int(fid), 'system_id': int(sid), 'country_id': cid})
    # our fleets fighting
    _, mc = s.country(me)
    fighting = {}  # our fleet id -> set of opponent ids
    for x in _as_list_any((mc.get('fleets_manager') or {}).get('owned_fleets')):
        fid = str(x.get('fleet')) if isinstance(x, dict) else None
        f = F.get(fid) or {}
        opp = combat_opponents(f, F)[0]  # live opponents only (minister 2449.07: a record vs a gone fleet stayed 50 days)
        if opp and f.get('ship_class') in (None, 'shipclass_military'):
            fighting[fid] = set(opp)
    for x in _as_list_any((mc.get('fleets_manager') or {}).get('owned_fleets')):
        fid = str(x.get('fleet')) if isinstance(x, dict) else None
        f = F.get(fid) or {}
        opp = combat_opponents(f, F)[0]
        if opp and f.get('ship_class') in (None, 'shipclass_military'):
            # Minister 2437.06: 1st Fleet fought at Jolderuun for months (8207 -> 4466 power vs 4869) and nothing stopped:
            # war.battles only records finished battles. Opponents in combat with us are visible, so their power is fair.
            ids = [str(o.get('fleet') if isinstance(o, dict) else o) for o in opp]
            # Minister 2408.04: the starbase's power was added to the enemy fleets. Named apart; the 1.2x check uses the
            # fleets, the starbase only when no fleet is in the fight.
            sb_ids = [i for i in ids if (F.get(i) or {}).get('ship_class') == 'shipclass_starbase']
            fl_ids = [i for i in ids if i not in sb_ids]
            theirs_fl = sum(_f_float((F.get(i) or {}).get('military_power')) for i in fl_ids)
            theirs_sb = sum(_f_float((F.get(i) or {}).get('military_power')) for i in sb_ids)
            theirs = theirs_fl if fl_ids else theirs_sb
            # all our fleets fighting any of the same opponents count together
            ours = sum(_f_float((F.get(k) or {}).get('military_power')) for k, v in fighting.items() if v & set(ids))
            danger = theirs > 0 and ours < 1.2 * theirs
            vs = ([f'fleets {theirs_fl:.0f} ({", ".join(fl_ids)})'] if fl_ids else []) + \
                 ([f'starbase {theirs_sb:.0f} ({", ".join(sb_ids)})' + (' - not in the 1.2x check' if fl_ids else '')] if sb_ids else [])
            add('fleet_in_combat', f'{render(f.get("name")) or fid} in combat: our side {ours:.0f} vs ' + ' + '.join(vs)
                + (' - DANGER: less than 1.2x theirs (emergency_retreat / reinforce?)' if danger else ''),
                {'fleet_id': int(fid), 'against': sorted(ids)}, title='Fleet in combat', priority='HIGH')
    # a hunt follows its target: warn when it leads out of our sight or into stronger company (minister 2292.01)
    try:
        for r in actions_fleets.risky_hunts(s):
            add('hunt_at_risk', r['text'], {'fleet_id': r['fleet_id'], 'target_id': r['target_id'], 'system_id': r['system_id']},
                title='Monster hunt at risk', priority='HIGH')
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).exception('risky_hunts failed')
    # civilian ships under attack (minister 2450: science ships kept doing emergency FTL; the save keeps no attacker record
    # once the fight is over, so name it while it lasts)
    for x in _as_list_any((mc.get('fleets_manager') or {}).get('owned_fleets')):
        fid = str(x.get('fleet')) if isinstance(x, dict) else None
        f = F.get(fid) or {}
        if f.get('ship_class') in (None, 'shipclass_military', 'shipclass_starbase'):
            continue
        opp = combat_opponents(f, F)[0]
        if opp:
            sid = str(((f.get('movement_manager') or {}).get('coordinate') or {}).get('origin'))
            who = ', '.join(f"{render((F.get(o) or {}).get('name')) or o} ({o}, power {_f_float((F.get(o) or {}).get('military_power')):.0f})" for o in opp)
            add('civilian_under_attack', f"{render(f.get('name')) or fid} ({f.get('ship_class')}) attacked at {s._system_name(sid)}({sid}) by {who}",
                {'fleet_id': int(fid), 'against': sorted(opp)}, title='Civilian ship attacked', priority='HIGH')
    battles = actions_war.ground_combat_status(s)
    for g in battles:
        add('alert_army_combat', f'ground combat at {g["planet"]}: our {g["our_health"]:.0f} hp vs their {g["their_health"]:.0f} hp',
            {'planet_id': g['planet_id']})
        # Micaw 2348.05: a third party's armies on / around the planet took it after our invasion won
        tpw = actions_war.third_party_warning(s, g['planet_id']) if g.get('planet_id') is not None else None
        if tpw:
            add('invasion_contested', tpw, {'planet_id': g['planet_id']}, title='Third-party armies at our invasion', priority='HIGH')
    try:  # who ended up with the planet after an invasion we were in (invasions.json; shown for 30 game days)
        for e in actions_war.track_invasions(s, battles):
            bad = e['result'] in ('went_to_other', 'failed', 'never_landed')
            add('invasion_lost' if bad else 'invasion_result', e['text'], {'planet_id': e['planet_id']},
                title='Invasion lost' if bad else 'Invasion result')
    except Exception:  # noqa: BLE001
        pass
    # colonies: unemployment, low stability
    # Minister 2445: caps set on purpose while minerals are short made the same unemployment alert stop war_loop again and
    # again. With minerals scarce (stock < 1000 or net < +100), unemployment caused by our own caps is a LOW listing.
    try:
        _st0 = actions_economy.economy_state(s)
        minerals_tight = _st0['stock'].get('minerals', 0.0) < 1000 or             _st0['net'].get('minerals', 0.0) + _st0['monthly_trades_effect'].get('minerals', 0.0) < 100
    except Exception:  # noqa: BLE001
        minerals_tight = False
    P = (s._section('planets') or {}).get('planet') or {}
    COL = s._section('colony') or s._section('colonies') or {}
    if hasattr(P, 'keys_matching'):  # our planets only, not a parse of every planet (parsed owner checked below)
        pairs = [(k, P.get(k)) for k in P.keys_matching(re.compile(rb'\n\t\t\towner=' + me.encode() + rb'\r?\n'))]
    else:
        pairs = list(P.items())
    for pid, p in pairs:
        if not (isinstance(p, dict) and str(p.get('owner')) == me and p.get('colony') is not None):
            continue
        col = COL.get(str(p['colony'])) or {}
        civ, pops = _f_float(col.get('civilian')), _f_float(col.get('num_pops'))
        if civ >= max(100.0, 0.02 * pops):
            # Jobs we capped ourselves on the same planet (set_job_limit) while pops sit unemployed (2417: artisans capped at
            # 9 / 14 on three planets produced 270-440 unemployed each)
            capped = []
            try:
                from . import actions_planets
                _n, rows = actions_planets._colony_jobs(s, int(pid))
                cap_rows = [r for r in rows if r.get('jobs_limit') is not None and r['jobs_limit'] < r['jobs_max'] - 0.01]
                # 1 job = 100 pops. Campaign 8 (2200.05): enforcer 0.96/1 (4 pops) was blamed for 1914 unemployed on Earth -
                # only call it "our caps" when the capped jobs cover at least half of the unemployment.
                capped_pops = sum((r['jobs_max'] - r['jobs_limit']) * 100.0 for r in cap_rows)
                if capped_pops >= 0.5 * civ:
                    capped = [f"{r['type']} {r['jobs_limit']:g}/{r['jobs_max']:g}" for r in cap_rows]
            except Exception:  # noqa: BLE001
                pass
            extra = f'; jobs capped by us here: {", ".join(capped)} (set_job_limit back up?)' if capped else ''
            if capped and minerals_tight:
                add('planet_unemployment_capped', f'{render(p.get("name"))}: {civ:.0f} unemployed of {pops:.0f} pops from our caps '
                    f'({", ".join(capped)}); minerals are tight, so this is listed only', {'planet_id': int(pid)},
                    title='Unemployment (our caps)', priority='LOW')
            elif civ >= max(400.0, 0.05 * pops):
                add('planet_unemployment', f'{render(p.get("name"))}: {civ:.0f} unemployed (civilians) of {pops:.0f} pops{extra}',
                    {'planet_id': int(pid)}, title='Unemployment')
            else:
                # Minister 2470: habitats keep outgrowing their jobs by 100-200 and every one stopped war_loop; small ones are
                # listed (fixed in batches), only >= 400 or >= 5% of the planet is important
                add('planet_unemployment_small', f'{render(p.get("name"))}: {civ:.0f} unemployed of {pops:.0f} pops{extra}',
                    {'planet_id': int(pid)}, title='Unemployment (small)', priority='MEDIUM')
    # economy: deficits that run out (negative income) / run out within a month (shortage)
    st = actions_economy.economy_state(s)
    for r in actions_economy.BASIC + actions_economy.STRATEGIC + ('trade', 'influence', 'unity'):
        n = st['net'].get(r, 0.0) + st['monthly_trades_effect'].get(r, 0.0)
        have = st['stock'].get(r, 0.0)
        if n < 0:
            months = have / -n if n else None
            if months is not None and months < 1:
                add('alert_resource_shortage', f'{r}: {have:.0f} left, {n:.1f}/month (< 1 month)', {'resource': r})
            elif r == 'trade' and months is not None and months < 6 and st['monthly_trades_effect'].get('trade', 0.0) < 0:
                # 2485.11: trade 35k -> 1.7k in five years, -437/month with 1318/month of standing buys; only a MEDIUM line,
                # and when trade runs out the buys stop and the economy power they add (energy / minerals / motes) drops
                buys = {k: v for k, v in st['monthly_trades_effect'].items() if k != 'trade' and v > 0}
                add('monthly_trades_run_out', f'trade value {have:.0f} left, {n:.1f}/month (~{months:.0f} months) with standing buys '
                    f"{', '.join(f'{k} {v:.0f}' for k, v in buys.items())} costing {-st['monthly_trades_effect']['trade']:.0f}/month - "
                    'when trade runs out these buys stop (and the economy power they add); cut or resize them '
                    '(list_monthly_trades / set_monthly_trade)', {'resource': r}, title='Monthly trades will run out', priority='HIGH')
            elif r == 'trade' and months is not None and months < 6:
                # Campaign 8, 2301.01: trade 856 left at -110/month (~8 months) while the monthly trades were a net gain - the
                # drain was the local-deficit logistics (169/month); the MEDIUM line did not stop war_loop.
                add('trade_runs_out', f'trade value {have:.0f} left, {n:.1f}/month (~{months:.1f} months); the monthly trades are '
                    f"{st['monthly_trades_effect'].get('trade', 0.0):+.0f}/month, so the drain is upkeep / local-deficit logistics "
                    '(planet_deficit_logistics: fix the local deficits of the colonies) - what happens at 0 is not verified',
                    {'resource': r}, title='Trade value runs out', priority='HIGH')
            elif months is not None and months < 3 and r not in ('trade', 'influence', 'unity'):
                # 2243.08: consumer goods 46 left at -24/month (~2 months) was only a MEDIUM line and war_loop ran on; a
                # shortage hits stability / jobs, so stop while there is still time to fix it
                add('resource_runs_out', f'{r}: {have:.0f} left, {n:.1f}/month (~{months:.1f} months) - fix the deficit now '
                    '(monthly buy / jobs / trade policy; deficit_costs, resource_jobs)', {'resource': r},
                    title='Resource runs out soon', priority='HIGH')
            elif months is not None and months < 12:
                add('alert_negative_income', f'{r}: {have:.0f} left, {n:.1f}/month (~{months:.0f} months)', {'resource': r},
                    priority='MEDIUM')
    # research areas with nothing queued and no auto research (live)
    try:
        rq = ctx.pipe().request('research_queues')
        bits = int(rq.get('auto_research_bits') or 0)
        for i, area in enumerate(('physics', 'society', 'engineering')):
            a = (rq.get('areas') or {}).get(area) or {}
            if not a.get('count') and not bits & (1 << i):
                add(f'alert_{area}_research', f'{area}: no research in progress and auto research off - every day idle is lost '
                    'research (research_advice / set_research, or set_auto_research)', {'area': area}, priority='HIGH')
    except Exception:  # noqa: BLE001
        pass
    # wars: exhaustion, missing defender war goal
    try:
        for w in actions_war._wars_live(ctx).get('wars') or []:
            ours = w.get('our_exhaustion_pct')
            if ours is not None and ours >= 60:
                add('alert_high_war_exhaustion', f'war {w["war_id"]}: our war exhaustion {ours:.0f}%', {'war_id': w['war_id']})
        for wid, w in (s._section('war') or {}).items():  # snapshot, not list_wars (~4 s)
            if not isinstance(w, dict):
                continue
            dfn = [str(x.get('country')) for x in _as_list_any(w.get('defenders')) if isinstance(x, dict)]
            if dfn[:1] == [me] and w.get('have_defender_war_goal') != 'yes':
                add('alert_set_war_goal', f'war {wid}: we are the main defender without a war goal (set_war_goal)', {'war_id': wid})
    except Exception:  # noqa: BLE001
        pass
    # Stockpiles idle while every colony's build queue is empty (2234-2251: alloys 4.4k -> 7.3k, minerals 5k -> 5.6k, three
    # empty queues, colonies stuck at 3 for 30 years; told three patrols in a row). Once per game year (the year is in the id).
    try:
        st_i = actions_economy.economy_state(s)
        items = ((s._section('construction') or {}).get('item_mgr') or {}).get('items') or {}
        busy = {str(it.get('queue')) for it in (items.values() if isinstance(items, dict) else []) if isinstance(it, dict)}
        cols = list(actions_economy._plan_colonies(s))
        empty = [render(p.get('name')) for _pid, p, _cid, col in cols
                 if str(p.get('build_queue')) not in busy and 'colonizing_species' not in col]
        # only stocks that are still growing: a reserve that is being drawn down is not idle (minister 2347: alloys kept for
        # three habitat colony ships while occupied foundries had turned alloys to -4/month; it stopped war_loop 4 times)
        idle = {r: st_i['stock'].get(r, 0.0) for r in ('minerals', 'alloys')
                if st_i['stock'].get(r, 0.0) > 24 * max(_f_float(st_i['income'].get(r)), 1.0)
                and st_i['net'].get(r, 0.0) + st_i['monthly_trades_effect'].get(r, 0.0) > 0}
        if cols and len(empty) == len(cols) and idle:
            add('idle_stockpiles', 'nothing is being built on any colony while ' + ', '.join(f'{r} {v:.0f} (> 24 months of income)'
                for r, v in idle.items()) + ' sit idle - turn stock into growth: growth_report / list_build_options / '
                'list_zone_slots / upgrade_report (building, starbase upgrades) / list_colony_targets',
                {'year': str(s.date)[:4]}, title='Idle stockpiles, empty build queues', priority='HIGH')
    except Exception as e:  # noqa: BLE001
        add('alerts_partial', f'idle stockpile check failed: {type(e).__name__}: {e}', priority='LOW')
    # Specialization zones with no buildings and none queued (minister 2331: New Troy's zone_foundry, built 2324.12, had no
    # buildings and so no jobs for 7 years; a zone's jobs come from the buildings placed in it)
    try:
        for row in empty_zones(s):
            add('empty_zone', f"{row['planet']}: {', '.join(row['zones'])} - specialization zone(s) with no buildings and none queued, "
                'so no jobs from them (list_build_options {planet_id} -> build {kind: building, zone_id})',
                {'planet_id': row['planet_id']}, title='Zone without buildings', priority='MEDIUM')
    except Exception as e:  # noqa: BLE001
        add('alerts_partial', f'empty zone check failed: {type(e).__name__}: {e}', priority='LOW')
    # Our colonies controlled by someone else (occupied). 2345.05: Cardorth held 7 of our 17 colonies (New Coventry 4,570 pops,
    # New Troy 2,863) and economy power had fallen 2,758 -> 2,157, yet only the fleets moving between those systems were reported.
    try:
        names = {str(k): v.get('name') for k, v in s.countries().items() if isinstance(v, dict)}
        for pid, p, _cid, col in actions_economy._plan_colonies(s):
            ctrl = str(p.get('controller'))
            if p.get('controller') is not None and ctrl != me:
                add('colony_occupied', f"{render(p.get('name'))} ({pid}, {_f_float(col.get('num_pops')):.0f} pops) is occupied by "
                    f"{render(names.get(ctrl)) or ctrl} - its output is lost while occupied; list_invasion_targets / combat_assessment "
                    'to retake it, or list_wars / offer_peace', {'planet_id': int(pid), 'controller': ctrl},
                    title='Colony occupied', priority='HIGH')
    except Exception as e:  # noqa: BLE001
        add('alerts_partial', f'occupation check failed: {type(e).__name__}: {e}', priority='LOW')
    # Our planets under hostile orbital bombardment (minister 2421.07: Earth was bombarded and nothing said so)
    try:
        for r in hostile_bombardment(s):
            who = ', '.join(f"{x['name']} ({x['fleet_id']}, {x['owner_name'] or x['owner']}, {x['stance']}, power {x['military_power']})"
                            for x in r['hostile_fleets_in_orbit']) or 'no hostile fleet in orbit now'
            c = r['change_since_last']
            ch = f"; since {c['from']}: pops_internal {c['pops_internal']:+}, devastation {c['devastation']:+}" if c else ''
            add('planet_bombarded', f"{r['planet']} ({r['planet_id']}) is being bombarded (last {r['last_bombardment']}): {who}; "
                f"devastation {r['orbital_devastation']}{ch} - bombardment_status our_planets_bombarded, combat_assessment to drive "
                'them off, or offer_peace', {'planet_id': r['planet_id']}, title='Planet bombarded', priority='HIGH')
    except Exception as e:  # noqa: BLE001
        add('alerts_partial', f'bombardment check failed: {type(e).__name__}: {e}', priority='LOW')
    # Council agenda finished but not launched: launching is manual and the agenda stops progressing once full
    # (campaign 8: Infinite Opportunities sat finished for 26 years; 2240.01 the next one was full again, unnoticed).
    try:
        from . import actions_government
        live = actions_government.agenda_live(ctx)
        if live and live.get('ready') == 1:
            add('agenda_ready', f"council agenda is finished ({live['progress']:.0f} / {live['cost']:.0f}) and waits to be "
                'launched - it no longer progresses: run_action launch_agenda, then list_agendas -> set_agenda',
                {}, title='Agenda ready to launch', priority='HIGH')
    except Exception as e:  # noqa: BLE001
        add('alerts_partial', f'agenda check failed: {type(e).__name__}: {e}', priority='LOW')
    # First contacts in progress with no envoy working them (minister 2250: Mineral Extraction Operation since 2220 and Imari
    # Interstellar Autocracy since 2249.12 sat unworked - no contact means no diplomacy, claims or subjects)
    try:
        from . import actions_leaders
        from .actions_core import _leader_pool
        mine, _pool = _leader_pool(s)
        on_fc = {str((l.get('location') or {}).get('id')) for l in mine.values()
                 if isinstance(l.get('location'), dict) and l['location'].get('type') == 'first_contact_system'}
        C = s.countries()
        names = {str(k): v.get('name') for k, v in C.items() if isinstance(v, dict)}
        for fc in actions_leaders._my_first_contacts(s):
            if fc['status'] == 'in_progress' and fc['envoy_id'] is None and str(fc['first_contact_id']) not in on_fc:
                # Only regular empires (type default) are important. Minister 2239 (campaign 8): 'Incoming Asteroid'
                # (asteroid_faction) and 'Mineral Extraction Operation' (drone) stopped war_loop every time.
                ctype = (C.get(str(fc['country_id'])) or {}).get('type')
                regular = ctype == 'default'
                add('first_contact_no_envoy' if regular else 'first_contact_no_envoy_minor',
                    f"first contact with {render(names.get(str(fc['country_id']))) or fc['country_id']} "
                    f"(id {fc['first_contact_id']}, {ctype}, at {fc['system']}, since {fc['started']}) has no envoy - assign_envoy "
                    "{leader_id, mission: first_contact, first_contact_id} (idle envoys: leader_vacancies)",
                    {'first_contact_id': fc['first_contact_id']}, title='First contact without envoy',
                    priority='HIGH' if regular else 'LOW')
    except Exception as e:  # noqa: BLE001
        add('alerts_partial', f'first contact check failed: {type(e).__name__}: {e}', priority='LOW')
    # (user 2471: three generic reminders) 1) over capacity, 2) a Galactic Community vote we have not cast,
    # 3) ruler / councillors near the age where death chances start
    try:
        for d in dropped_civilian_orders(s):
            add('civilian_order_dropped', dropped_order_text(d),
                {'fleet_id': d['fleet_id'], 'planet_id': d['planet_id']}, title='Construction order dropped', priority='HIGH')
    except Exception as e:  # noqa: BLE001
        add('alerts_partial', f'civilian order check failed: {type(e).__name__}: {e}', priority='LOW')
    try:
        actions_reports.track_research(s)  # measures the real tech cost multiplier (record only, no alert)
    except Exception as e:  # noqa: BLE001
        add('alerts_partial', f'research tracking failed: {type(e).__name__}: {e}', priority='LOW')
    try:
        actions_reports.track_economy_power(s)  # refresh-timing record only, no alert (plan #15 end-game buys)
    except Exception as e:  # noqa: BLE001
        add('alerts_partial', f'economy power tracking failed: {type(e).__name__}: {e}', priority='LOW')
    try:
        recs = actions_economy.record_stock_ledger(s)  # one record per check date (stock_changes reads them)
        if len(recs) >= 2:
            prev, cur = recs[-2]['items'], recs[-1]['items']
            big = {i: it for i, it in cur.items() if i not in prev and max((it.get('resources') or {}).values(), default=0) > ONE_OFF_ALERT}
            auto = actions_economy._automation_by_planet(ctx) if big else {}
            for i, it in big.items():
                paid = ', '.join(f'{v:.0f} {r}' for r, v in sorted(it['resources'].items()))
                who = (' - planet automation is ON there: queued by automation unless we did it'
                       if auto.get(it.get('planet_id')) else '')
                add('one_off_spends', f"{it['kind']} {it['what']} queued (item {i}, planet {it.get('planet_id')}): paid {paid} "
                    f"from the stockpile, not in the monthly budget{who}. run_action stock_changes for the interval.", priority='LOW')
    except Exception as e:  # noqa: BLE001
        add('alerts_partial', f'stock ledger failed: {type(e).__name__}: {e}', priority='LOW')
    try:
        from . import actions_strategic
        offs = actions_strategic.market_state(s)
        for row in trade_order_prices(ctx, s):
            d = row['drift']
            # Also the market's own offset from the base price (save market.fluctuations): catches orders that were already
            # off when we first recorded them (all orders existing on 2492.12 got that date as their first price)
            base_off = (offs.get(row['resource']) or {}).get('price_offset_pct', 0.0) / 100.0
            bad_base = base_off > PRICE_DRIFT if row['side'] == 'buy' else base_off < -PRICE_DRIFT
            if (d is None or abs(d) <= PRICE_DRIFT) and not bad_base:
                continue
            worse = bad_base or (d > 0) == (row['side'] == 'buy')
            pts = f", {row['points_per_trade']} points per trade" if 'points_per_trade' in row else ''
            since = f"{row['unit_first']:.2f} on {row['first_seen']} -> " if d and abs(d) > PRICE_DRIFT else ''
            add('monthly_trade_price_drift', f"order {row['id']} ({row['side']} {row['amount']:.0f} {row['resource']}/month): unit price "
                f"{since}{row['unit_now']:.2f} now, market {base_off:+.0%} from base ({'against' if worse else 'for'} us); "
                f"{row['trade_per_month_now']:+d} trade/month at today's price{pts}. Our own monthly orders move the galactic "
                'market price - resize or pause it (list_monthly_trades / set_monthly_trade)', {'order_id': row['id']},
                title='Monthly trade price drift', priority='HIGH' if worse else 'LOW')
    except Exception as e:  # noqa: BLE001
        add('alerts_partial', f'trade price check failed: {type(e).__name__}: {e}', priority='LOW')
    try:
        for w in queued_build_shortfalls(s):
            add('queued_builds_exceed_stock', w['text'], {'resource': w['resource']},
                title='Queued builds exceed stock', priority='HIGH')
        for d in stale_build_orders(s):
            add('queued_build_cannot_be_built', d['text'], {'fleet_id': d['fleet_id'], 'planet_id': d['planet_id']},
                title='Queued build order cannot be built', priority='MEDIUM')
    except Exception as e:  # noqa: BLE001
        add('alerts_partial', f'queued build cost check failed: {type(e).__name__}: {e}', priority='LOW')
    try:
        _governance_alerts(ctx, s, add)
    except Exception as e:  # noqa: BLE001
        add('alerts_partial', f'governance checks failed: {type(e).__name__}: {e}', priority='LOW')
    # idle ships / leaders / council / traditions / perks / popups (idle_report)
    try:
        idle = actions_reports._idle_report(ctx, 600)
        for t in idle.get('todo') or []:
            w = t.get('what')
            if w == 'idle_ship':
                key = 'idle_construction_ship' if t.get('kind') == '建造船' else 'idle_science_ship'
                # science ships come home from a retreat with no orders and no automation (minister 2261 / 2264): MEDIUM, with
                # the fix in the text (idle construction ships stay important via IMPORTANT)
                add(key, f'{t.get("kind")} {t.get("name")} has no orders' + ('' if key == 'idle_construction_ship' else
                    ' - re-enable automation (automate_science_ship) or give it a survey / special project'),
                    {'fleet_id': int(t['fleet_id'])},
                    title='Idle construction ship' if key == 'idle_construction_ship' else 'Idle science ship',
                    priority=None if key == 'idle_construction_ship' else 'MEDIUM')
            elif w in ('leader_idle_paying_upkeep', 'envoy_idle'):
                add('alert_unassigned_leader', f'{t.get("class") or "envoy"} {t.get("name")} has no post', {'leader_id': t['leader_id']})
            elif w == 'council_vacant':
                add('alert_open_council_position', ((t.get('cost') + ' until filled - ') if t.get('cost') else '')
                    + json.dumps({k: v for k, v in t.items() if k not in ('what', 'cost')}, ensure_ascii=False)[:160],
                    priority='HIGH' if t.get('cost') else None)
            elif w == 'tradition_adoptable':
                add('alert_unlock_tradition', 'a tradition can be adopted', priority='MEDIUM')
            elif w == 'perk_pickable':
                add('alert_unlock_ascension_perk', 'an ascension perk can be picked', priority='MEDIUM')
    except Exception:  # noqa: BLE001
        pass
    try:
        for p in actions_events._list_popups(ctx).get('popups') or []:
            add('event_pending', f'popup {p.get("player_event_id")}: {p.get("title")}', {'player_event_id': p.get('player_event_id')},
                title='Event pending', priority='MEDIUM')
    except Exception:  # noqa: BLE001
        pass
    try:
        _domestic_alerts(s, add)
    except Exception as e:  # noqa: BLE001
        add('alerts_partial', f'domestic alert checks failed: {type(e).__name__}: {e}', priority='LOW')
    # Scattered fleets (emperor 2429): idle small fleets outside any plan / leash / escort and away from a main fleet
    try:
        for g in scattered_fleets(s):
            add('fleets_scattered', f"{g['system']}: {len(g['fleet_ids'])} idle {g['class']} fleet(s): " + ', '.join(g['fleets'][:6])
                + f" -> {g['hint']}", {'system_id': g['system_id'], 'class': g['class'], 'fleet_ids': sorted(g['fleet_ids'])},
                title='Fleets scattered', priority='MEDIUM')
    except Exception as e:  # noqa: BLE001
        add('alerts_partial', f'scattered fleet check failed: {type(e).__name__}: {e}', priority='LOW')
    # Mergeable fleets (emperor via the minister, 2026-12-20): a rule, so HIGH; exempt on purpose with merge_exempt
    try:
        for g in mergeable_fleets(s)['groups']:
            add('fleets_mergeable', f"{g['system']}: {len(g['fleet_ids'])} {g['class']} fleets can merge: " + ', '.join(g['fleets'][:6])
                + f" -> {g['call']}", {'system_id': g['system_id'], 'class': g['class'], 'fleet_ids': sorted(g['fleet_ids'])},
                title='Fleets to merge', priority='HIGH')
    except Exception as e:  # noqa: BLE001
        add('alerts_partial', f'mergeable fleet check failed: {type(e).__name__}: {e}', priority='LOW')
    # Upgrades available / empty leader posts (emperor 2425): one line per category, reminders only
    try:
        from . import actions_advisor
        for line in actions_advisor.upgrade_lines(actions_advisor.cached_upgrade_summary(s)):
            add('upgrades_available', line, {'category': line.split(':', 1)[0]}, title='Upgrades available', priority='LOW')
        # Stability (emperor 2425): below 40 listed; < 25 or falling twice in a row = important (war_loop stops once per planet)
        for r in actions_advisor.stability_rows(s)['planets']:
            add('planet_stability_critical' if r['critical'] else 'alert_low_stability',
                f"{r['planet']}: stability {r['stability']:.0f}" + (f" ({r['change']:+.1f} since {r['since']})" if r.get('change') is not None else '')
                + ': ' + ('; '.join(r['causes']) or 'no cause visible') + ' - stability_report for fixes',
                {'planet_id': r['planet_id']}, title='Stability critical' if r['critical'] else None,
                priority='HIGH' if r['critical'] else 'MEDIUM')
        for line in actions_advisor.vacancy_lines(actions_advisor.leader_vacancies(s)):
            add('leader_vacancy', line, {'what': line.split(':', 1)[0]}, title='Leader posts empty', priority='MEDIUM')
    except Exception as e:  # noqa: BLE001
        add('alerts_partial', f'upgrade / leader checks failed: {type(e).__name__}: {e}', priority='LOW')
    try:
        for row in fallen_empire_outpost_orders(s):
            add('outpost_fallen_empire', row['text'], {'system_id': row['system_id'], 'fleet_id': row['fleet_id']},
                title='Outpost order next to a fallen empire', priority='HIGH')
    except Exception as e:  # noqa: BLE001
        add('alerts_partial', f'fallen empire outpost check failed: {type(e).__name__}: {e}', priority='LOW')
    order = {'HIGH': 0, 'MEDIUM': 1, 'LOW': 2}
    out.sort(key=lambda a: (not a['important'], order.get(a['priority'], 3)))
    return out


def fallen_empire_outpost_orders(s) -> list[dict]:
    """Our outpost orders (under way or queued) in a system one hyperlane from a fallen empire that demands clear borders.
    Minister 2220.12: Dultauri, ordered before rank_outpost_targets flagged such systems, was finished and Onotach Remnant sent
    fallen_empires.7 for the third time; the order had been listed in already_ordered with the warning and was left running."""
    rows = []
    for sid, o in outpost_orders_by_system(s).items():
        fe = [x for x in s.fallen_empire_border(sid) if x['demands_clear_borders']]
        if not fe:
            continue
        rows.append({'system_id': sid, 'fleet_id': o['fleet_id'],
                     'text': f"{o['fleet']} ({o['fleet_id']}) has an outpost order {o['state']} in system {sid}: "
                             f"{s.fallen_empire_text(sid)}. An order without append (a move, or another build) drops a queued "
                             'or not-started build (orders_a_replace_drops); one already building on site was kept (seen 2203.05)'})
    return rows


def alert_id(a: dict) -> str:
    """Stable identity of one alert occurrence (key + the object it is about)."""
    return a['key'] + ':' + json.dumps(a.get('objects') or {}, sort_keys=True)


@action('game_alerts', '游戏顶栏提醒（只读）：按存档 / 实时内存重建的提醒，每条带 key（alerts.txt 的键或自定义）、标题、对象 ID、说明，重要的在前：'
        '领袖消失（死亡，带原岗位，好补人）、我方星系里有敌对舰队、舰队 / 地面交战、失业、低稳定、资源将耗尽 / 短缺、研究空转、厌战度高、'
        '防守没设战争目标、闲置建造 / 科学船、闲置领袖、议会空席、可采传统 / 天赋、待处理弹窗；内政：选举临近、没设议程、公民性空位、月度交易付不起、资源近上限（估算）、人口下降、限时特殊项目、局势临近下一阶段、联邦凝聚力为负。not_covered = 顶栏上还重建不了的提醒及该看的工具。'
        '第一次调用会建立领袖名册（leader_roster.json，只记在本地文件），之后谁不见了就报',
        params={'max_age_s': '快照最大陈旧秒数，默认 60'})
def _game_alerts(ctx, max_age_s: float = 60) -> dict:
    s = ctx.snapshot(max_age_s)
    read_game_caps(ctx, s)
    alerts = collect(ctx, s)
    return {'snapshot_date': s.date, 'count': len(alerts), 'important': sum(a['important'] for a in alerts), 'alerts': alerts,
            'not_covered': {k: ALERT_COVERAGE[k][1] for k in NOT_COVERED},
            'note': 'reconstructed from the save + live reads, not read from the alert bar itself (TODO(RE)); thresholds: '
                    'unemployment >= max(100, 2% of pops), stability < 30, negative income < 12 months of stock, shortage < 1 month'}


# war_loop: alerts already reported (kept across runs, cleared by load_game)
SEEN = ROSTER.parent / 'alerts_seen.json'


def new_alerts(ctx, s) -> tuple:
    """(new alerts since the last call, all current alerts). The seen set is persisted so a restart does not re-report."""
    try:
        seen = set(json.loads(SEEN.read_text(encoding='utf-8')))
    except (OSError, ValueError):
        seen = set()
    cur = collect(ctx, s)
    ids = {alert_id(a): a for a in cur}
    new = [a for i, a in ids.items() if i not in seen]
    SEEN.parent.mkdir(parents=True, exist_ok=True)
    SEEN.write_text(json.dumps(sorted(ids)), encoding='utf-8')  # alerts that cleared are forgotten (re-reported if they return)
    return new, cur


# ---------------- Stalled fleets (emperor 2417, hard rule: Transport Fleet 3 sat at Sol / Dirmius for 2.5 years with an escort
# and a move intent; war_loop printed "at Sol" every step and nothing alerted) ----------------
POSITIONS = ROSTER.parent / 'fleet_positions.json'
STALL_DAYS = 60


def _days(d) -> int:
    try:
        y, m, dd = (int(x) for x in str(d).split('.'))
        return y * 360 + (m - 1) * 30 + (dd - 1)
    except (TypeError, ValueError):
        return 0


_WORK_ORDER = re.compile(r'survey|research|build|colonize|excavat|archae|land_armies|special_project')


def _working_order(order) -> bool:
    """True when a fleet's current order (or a nested sub_order) is work done in place rather than movement.
    Order names seen in 4.6 saves: survey_planet_order, research_anomaly_order, build_orbital_station_order,
    colonize_planet_order, build_megastructure_fleet_order, land_armies_order (movement: move_to_system_point_order,
    orbit_planet_order, follow_order, merge_fleet_order, return_fleet_order, automate_fleet_order wrapper)."""
    stack = [order]
    while stack:  # explicit stack: orders nest through sub_order
        o = stack.pop()
        if isinstance(o, dict):
            for k, v in o.items():
                if k.endswith('_order') and _WORK_ORDER.search(k):
                    return True
                stack.append(v)
        elif isinstance(o, list):
            stack.extend(o)
    return False


def track_positions(s) -> dict:
    """Update and return {fleet_id: {system, since}} for our military / transport fleets from snapshot s (persisted).
    'since' = the first snapshot date the fleet was seen in its current system. A snapshot older than the stored data
    (a reload) restarts the tracking."""
    try:
        old = json.loads(POSITIONS.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        old = {}
    if _days(s.date) < _days(old.get('_date')):
        old = {}
    me = str(s.player_country_id())
    _, mc = s.country(me)
    F = s._section('fleet') or {}
    now = {'_date': s.date}
    for x in _as_list_any((mc.get('fleets_manager') or {}).get('owned_fleets')):
        fid = str(x.get('fleet')) if isinstance(x, dict) else None
        f = F.get(fid) or {}
        # science ships too (minister 2446: three ships on special-project orders looked stuck - they were on long routes)
        if not fid or f.get('ship_class') not in ('shipclass_military', 'shipclass_transport', 'shipclass_science_ship'):
            continue
        sysid = str(((f.get('movement_manager') or {}).get('coordinate') or {}).get('origin'))
        prev = old.get(fid) or {}
        moving = sysid in ('4294967295', 'None')  # between systems = travelling: restart the clock
        # Working in place (surveying, anomaly research, building, colonizing, landing) restarts the clock too: in 4.6 a
        # science ship surveys a 12-14 planet system for 600+ days, and the moment it set off for the next system it was
        # reported as stalled (minister 2202.07-08, war_loop stopped twice)
        # A movement state other than idle (move_system, move_wind_up, ...) is movement too, also inside the system: minister
        # 2206.11, UNS Sagan reported stalled while jumping to Aethos (state move_system) after surveying 10 planets - the
        # snapshots in between had caught it orbiting between surveys, not surveying
        mstate = (f.get('movement_manager') or {}).get('state')
        if moving or (mstate not in (None, 'move_idle')) or _working_order(f.get('current_order')):
            now[fid] = {'system': sysid, 'since': s.date}
            if missing_in_action(f):  # first date seen MIA (stalled_fleets alarms only after STALL_DAYS of it)
                now[fid]['mia_since'] = prev.get('mia_since') or s.date
            continue
        now[fid] = {'system': sysid, 'since': prev['since'] if prev.get('system') == sysid else s.date}
    POSITIONS.parent.mkdir(parents=True, exist_ok=True)
    POSITIONS.write_text(json.dumps(now), encoding='utf-8')
    return now


CIV_ORDERS = ROSTER.parent / 'civilian_orders.json'


def _build_targets(f: dict) -> list:
    """[(planet_id, station class)] of the build_orbital_station_order entries in a fleet's current and queued orders
    (outpost = class shipclass_starbase on the system's star; mining / research / observation stations on a planet)."""
    out = []
    for key in ('current_order', 'order'):
        stack = [f.get(key)]
        while stack:  # orders can be a dict, or a list of dicts when several are queued (explicit stack, no recursion)
            o = stack.pop()
            if isinstance(o, list):
                stack.extend(o)
            elif isinstance(o, dict):
                for b in _as_list_any(o.get('build_orbital_station_order')):
                    if isinstance(b, dict):
                        out.append((str((b.get('deposit_holder') or {}).get('id')), b.get('class')))
    return out


_EXPANSION_BASE: list = []
_EXPANSION_DISTANCE: list = []


def _define(cache: list, name: str) -> float | None:
    """A number from the game's common/defines/00_defines.txt, read once. Never assumed; None when not found."""
    if not cache:
        val = None
        try:
            from . import config
            txt = (config.GAME_DIR / 'common' / 'defines' / '00_defines.txt').read_text(encoding='utf-8-sig', errors='replace')
            m = re.search(r'^\s*' + name + r'\s*=\s*([0-9.]+)', txt, re.M)
            val = float(m.group(1)) if m else None
        except (OSError, ValueError):
            val = None
        cache.append(val)
    return cache[0]


def expansion_cost_base() -> float | None:
    """EXPANSION_COST_BASE: the influence an outpost costs next to our border (1 jump), before cost modifiers."""
    return _define(_EXPANSION_BASE, 'EXPANSION_COST_BASE')


def expansion_cost_distance() -> float | None:
    """EXPANSION_COST_DISTANCE: the influence each further hyperlane jump adds, before cost modifiers."""
    return _define(_EXPANSION_DISTANCE, 'EXPANSION_COST_DISTANCE')


_EMPIRE_SIZE_BASE: list = []


def empire_size_base() -> float | None:
    """EMPIRE_SIZE_BASE: the empire size up to which costs are not raised."""
    return _define(_EMPIRE_SIZE_BASE, 'EMPIRE_SIZE_BASE')


_OUTPOST_ALLOYS: list = []


def outpost_alloy_base() -> float | None:
    """@outpost_cost of the game's scripted variables: the alloys of ship size starbase_outpost before cost modifiers
    (campaign 9, 2214.03: 100 in the file, 89.9 charged). Read from the files, never assumed; None when not found."""
    if not _OUTPOST_ALLOYS:
        val = None
        try:
            from . import config
            for f in sorted((config.GAME_DIR / 'common' / 'scripted_variables').glob('*.txt')):
                m = re.search(r'^\s*@outpost_cost\s*=\s*([0-9.]+)', f.read_text(encoding='utf-8-sig', errors='replace'), re.M)
                if m:
                    val = float(m.group(1))
                    break
        except (OSError, ValueError):
            val = None
        _OUTPOST_ALLOYS.append(val)
    return _OUTPOST_ALLOYS[0]


_CIV_STATION: list = []


def civilian_station_cost() -> float | None:
    """@civilian_station_cost of the game's scripted variables: the minerals of ship sizes mining_station and
    research_station (common/ship_sizes/00_ship_sizes.txt, the branch for an empire without bio ships; with bio ships the
    game charges food instead) before cost modifiers. Read from the files, never assumed; None when not found."""
    if not _CIV_STATION:
        val = None
        try:
            from . import config
            for f in sorted((config.GAME_DIR / 'common' / 'scripted_variables').glob('*.txt')):
                m = re.search(r'^\s*@civilian_station_cost\s*=\s*([0-9.]+)', f.read_text(encoding='utf-8-sig', errors='replace'), re.M)
                if m:
                    val = float(m.group(1))
                    break
        except (OSError, ValueError):
            val = None
        _CIV_STATION.append(val)
    return _CIV_STATION[0]


_STATION_CLASSES = ('shipclass_mining_station', 'shipclass_research_station')
_STATION_PRICE_SOURCE = ('game files @civilian_station_cost (minerals, base value for an empire without bio ships; cost '
                         'modifiers change it)')


def _outpost_base_price() -> dict:
    """{'influence': EXPANSION_COST_BASE, 'alloys': @outpost_cost} from the game files; a missing value is left out."""
    return {r: v for r, v in (('influence', expansion_cost_base()), ('alloys', outpost_alloy_base())) if v}


# Not a floor: 2224.01 the game charged 60 influence (cost modifiers) where this said "at least 75".
_BASE_PRICE_SOURCE = ('game files EXPANSION_COST_BASE + @outpost_cost (base values: our cost modifiers lower or raise both, '
                      'every jump beyond the first adds influence)')


def _distance_factor(jumps) -> float:
    """Influence at `jumps` hyperlane jumps from our nearest system / influence at one jump. Paid orders in the saves of
    several campaigns fit base + distance x (jumps - 1), times the country's modifier: campaign 9, 2254: 60 at one jump, 180
    at three; others 135 = 2 x 67.5, 180 = 2 x 90. Alloys do not change. 1 when the jumps or the defines are unknown."""
    base, step = expansion_cost_base(), expansion_cost_distance()
    if not jumps or jumps <= 1 or not base or step is None:
        return 1.0
    return (base + step * (jumps - 1)) / base


def _order_system(s, b) -> str | None:
    """The system a build order's target lies in."""
    P = (s._section('planets') or {}).get('planet') or {}
    sid = ((P.get(str((b.get('deposit_holder') or {}).get('id'))) or {}).get('coordinate') or {}).get('origin')
    return None if sid is None else str(sid)


def _is_ours(s, system_id) -> bool:
    return system_id is not None and system_id in {str(x) for x in s.owned_system_ids()}


def outpost_jumps(s, system_id, also_ours=()) -> int | None:
    """Hyperlane jumps from our nearest system to `system_id`; `also_ours` = systems that will be ours by then. None when it
    cannot be reached or is ours already."""
    if system_id is None:
        return None
    ours = set(s.owned_system_ids()) | {str(x) for x in also_ours}
    return s.jumps_from(ours).get(str(system_id)) or None


def _paid_outpost_orders(s) -> list:
    """[(planet_id, resources, jumps)] of the outposts just paid in this snapshot. `jumps` is the distance it was paid at: the
    one noted when the order was first seen, because our border can move while the ship is still on its way."""
    noted = _civ_state(s).get('_outpost_jumps') or {}
    out = []
    for _fid, _f, _key, b in _constructor_orders(s):
        if (b.get('class') == 'shipclass_starbase' and isinstance(b.get('resources'), dict) and b['resources']
                and b.get('in_progress') != 'yes'):
            pid = str((b.get('deposit_holder') or {}).get('id'))
            jumps = noted[pid] if pid in noted else outpost_jumps(s, _order_system(s, b))
            out.append((pid, {r: _f_float(v) for r, v in b['resources'].items()}, jumps))
    return out


def outpost_border_price(s) -> tuple:
    """(price {resource: amount}, kind, source text) of one more outpost NEXT TO our border: the influence of a paid order
    divided by its own distance. kind: 'paid_now' (an order of this snapshot), 'last_paid' (civilian_orders.json), 'base'
    (game files). Campaign 9, 2214: the payment note of `outpost append` named influence only and the queued order was
    dropped for alloys; 2254: the price of the last order was quoted for any distance."""
    paid = _paid_outpost_orders(s)
    if paid:
        _pid, price, jumps = paid[0]
        kind, source = 'paid_now', 'an outpost order that has just been paid'
    else:
        st = _civ_state(s)
        seen = (st.get('_price') or {}).get('shipclass_starbase')
        if not (isinstance(seen, dict) and seen):
            return _outpost_base_price(), 'base', _BASE_PRICE_SOURCE
        price, jumps = {r: _f_float(v) for r, v in seen.items()}, st.get('_price_jumps')
        kind, source = 'last_paid', 'the last outpost order that was paid'
    base, inf = expansion_cost_base(), price.get('influence')
    if inf and jumps:
        price['influence'] = round(inf / _distance_factor(jumps), 2)
    elif inf and base and inf > base:  # distance not known and more than a border outpost: it says nothing about the influence
        price['influence'] = base
        source += ' (alloys only: its distance is not known, so influence is the base value of the game files)'
    return price, kind, source


def _price_at(border: dict, jumps) -> dict:
    return {r: round(v * _distance_factor(jumps), 2) if r == 'influence' else v for r, v in border.items()}


def outpost_price(s, system_id=None, also_ours=()) -> tuple:
    """(price {resource: amount}, source text) of an outpost in `system_id` that is not ordered yet; without a system, of one
    next to our border. An estimate: the save and the game's commands give no price before the order is paid."""
    border, _kind, source = outpost_border_price(s)
    if system_id is None:
        return border, source + ' (next to our border; each further jump adds influence)'
    jumps = outpost_jumps(s, system_id, also_ours)
    if jumps is None:
        return border, source + ' (estimate next to our border: no distance found for this system, each further jump adds influence)'
    return _price_at(border, jumps), f'estimate for {jumps} jump{"s" * (jumps > 1)} from our border, from ' + source


def _civ_state(s) -> dict:
    """civilian_orders.json, or {} when it is missing or from a later date than the snapshot (another campaign / a reload)."""
    try:
        old = json.loads(CIV_ORDERS.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    if not isinstance(old, dict) or _days(s.date) < _days(old.get('_date')):
        return {}
    return old


def _constructor_orders(s):
    """Yield (fleet_id, fleet, 'current_order' | 'order', build_orbital_station_order dict) for our constructors."""
    me = str(s.player_country_id())
    _, mc = s.country(me)
    F = s._section('fleet') or {}
    for x in _as_list_any((mc.get('fleets_manager') or {}).get('owned_fleets')):
        fid = str(x.get('fleet')) if isinstance(x, dict) else None
        f = F.get(fid) or {}
        if not fid or f.get('ship_class') != 'shipclass_constructor':
            continue
        for key in ('current_order', 'order'):
            stack = [f.get(key)]
            while stack:  # a dict, or a list of dicts when several are queued (explicit stack, no recursion)
                o = stack.pop()
                if isinstance(o, list):
                    stack.extend(o)
                elif isinstance(o, dict):
                    for b in _as_list_any(o.get('build_orbital_station_order')):
                        if isinstance(b, dict):
                            yield fid, f, key, b
                    # what an automated constructor is building sits one level down: automate_fleet_order.sub_order
                    stack.extend(a['sub_order'] for a in _as_list_any(o.get('automate_fleet_order'))
                                 if isinstance(a, dict) and isinstance(a.get('sub_order'), dict))


def outpost_orders_by_system(s) -> dict:
    """{system_id: {fleet_id, fleet, state: 'under way' | 'queued', order_id, building, progress, paid, can_reach}} for the
    outposts our constructors are carrying out or have queued (a starbase order targets the system's star)."""
    from .gamestate import Snapshot
    from .localisation import render
    P = (s._section('planets') or {}).get('planet') or {}
    out = {}
    for fid, f, key, b in _constructor_orders(s):
        if b.get('class') != 'shipclass_starbase':
            continue
        sid = ((P.get(str((b.get('deposit_holder') or {}).get('id'))) or {}).get('coordinate') or {}).get('origin')
        if sid is None or (key != 'current_order' and str(sid) in out):
            continue
        out[str(sid)] = {'fleet_id': fid, 'fleet': render(f.get('name')) or fid, 'order_id': b.get('order_id'),
                         'state': 'under way' if key == 'current_order' else 'queued', **Snapshot.build_order_progress(b)}
    return out


def station_orders_by_planet(s) -> dict:
    """{planet_id: {fleet_id, fleet, state: 'building' | 'queued', order_id}} for the mining / research stations our
    constructors are building or have queued. The game's build dry run does not always refuse a planet that is already in a queue
    (minister 2215.06: planet 4856 was offered as unbuilt while queued on fleet 409; on 2215.07.01 the same dry run was
    refused with "Another Ship is performing or has finished performing this order"), so target lists mark these themselves."""
    from .localisation import render
    out = {}
    for fid, f, key, b in _constructor_orders(s):
        if b.get('class') not in _STATION_CLASSES:
            continue
        pid = (b.get('deposit_holder') or {}).get('id')
        if pid is None:
            continue
        row = {'fleet_id': fid, 'fleet': render(f.get('name')) or fid, 'state': 'building' if key == 'current_order' else 'queued',
               'order_id': b.get('order_id')}
        if key == 'current_order' or str(pid) not in out:
            out[str(pid)] = row
    return out


def queued_build_costs(s) -> dict:
    """{'cost': {resource: total}, 'orders': n, 'unpriced': n, 'estimated': {class: source}, 'by_class': {class: n},
    'stale': [...], 'outposts': [{fleet_id, system_id, jumps, price}]} for our constructors' queued build orders. A queued order carries no cost in the save; the game charges it when the order
    starts (the current order then shows `resources`) and drops it without a message when the stock is short at that
    moment (campaign 9, 2205: a queued outpost vanished with influence 74 against 75). Queued ones are priced from
    1) a started order of the same class in this snapshot, 2) the last started order seen (civilian_orders.json `_price`),
    3) the game files' base values: outposts EXPANSION_COST_BASE influence + @outpost_cost alloys, mining / research stations @civilian_station_cost minerals; cost modifiers change all of them.
    Outposts are priced one by one for their distance (outpost_price), counted as if what the same ship builds before them
    were ours already: that is the border at the moment they are paid.
    2), 3) and outposts further than one jump are marked estimated. Campaign 9, 2214.12: load_game clears civilian_orders.json, so without 3) the two
    queued research stations lost their price and the warning went from minerals 800 to 600 across a reload.
    'stale' = queued orders left out of the sum because the game cannot build them: the planet already has a station
    (save: planet `shipclass_orbital_station`), or the same target is being built / queued earlier (a planet holds one
    mining or research station). Each row: fleet_id, fleet, planet_id, planet, class, order_id, reason, other_fleet.
    2491.02: dozens of 100-mineral stations took minerals from ~3400 to 404 while the monthly net looked fine."""
    from .localisation import render
    P = (s._section('planets') or {}).get('planet') or {}
    rows = list(_constructor_orders(s))
    price, pending, outposts, stale, taken = {}, [], [], [], {}

    def target(b):
        pid, cls = str((b.get('deposit_holder') or {}).get('id')), b.get('class')
        return pid, cls, (pid if cls in _STATION_CLASSES else (pid, cls))

    def fleet_name(fid, f):
        return render(f.get('name')) or fid

    for fid, f, key, b in rows:
        if isinstance(b.get('resources'), dict) and b.get('in_progress') != 'yes':
            price.setdefault(b.get('class'), {r: _f_float(v) for r, v in b['resources'].items()})
        if key == 'current_order':
            taken.setdefault(target(b)[2], (fleet_name(fid, f), 'building', fid))
    for fid, f, key, b in rows:
        if key != 'order':
            continue
        pid, cls, slot = target(b)
        p = P.get(pid) or {}
        reason = other = None
        other_row = None
        if cls in _STATION_CLASSES and p.get('shipclass_orbital_station') is not None:
            reason = 'station_exists'
        elif cls == 'shipclass_starbase' and _is_ours(s, _order_system(s, b)):
            reason = 'already_ours'
        elif slot in taken:
            other_row = taken[slot]
            reason, other = 'duplicate', other_row[0]
        if reason:
            stale.append({'fleet_id': fid, 'fleet': fleet_name(fid, f), 'planet_id': pid, 'planet': render(p.get('name')) or pid,
                          'class': cls, 'order_id': b.get('order_id'), 'reason': reason, 'other_fleet': other,
                          'other_fleet_id': other_row[2] if other_row else None,
                          'other_state': other_row[1] if other_row else None})
            continue
        taken[slot] = (fleet_name(fid, f), 'queued', fid)
        pending.append(cls)
        if cls == 'shipclass_starbase':
            outposts.append((fid, int(_f_float(b.get('order_id')) or 0), _order_system(s, b)))
    estimated = {}
    seen = _civ_state(s).get('_price') or {}
    priced_outposts = []
    if outposts:
        border, kind, source = outpost_border_price(s)
        if border:
            price['shipclass_starbase'] = border
            if kind != 'paid_now':
                estimated['shipclass_starbase'] = source
        before: dict = {}  # systems each ship will have built in by then
        for fid, _f, key, b in rows:
            if key == 'current_order' and b.get('class') == 'shipclass_starbase' and _order_system(s, b):
                before.setdefault(fid, []).append(_order_system(s, b))
        for fid, _oid, sid in sorted(outposts, key=lambda o: (o[0], o[1])):
            jumps = outpost_jumps(s, sid, before.get(fid, ()))
            if jumps and jumps > 1:
                estimated.setdefault('shipclass_starbase', source + ', times the distance of each target')
            priced_outposts.append({'fleet_id': fid, 'system_id': sid, 'jumps': jumps, 'price': _price_at(border, jumps)})
            if sid:
                before.setdefault(fid, []).append(sid)
    for cls in set(pending) - set(price):
        if isinstance(seen.get(cls), dict) and seen[cls]:
            price[cls] = {r: _f_float(v) for r, v in seen[cls].items()}
            estimated[cls] = 'last started order of this kind'
        elif cls in _STATION_CLASSES and civilian_station_cost():
            price[cls] = {'minerals': civilian_station_cost()}
            estimated[cls] = _STATION_PRICE_SOURCE
    cost, unpriced, by_class = {}, 0, {}
    for cls in pending:
        by_class[cls] = by_class.get(cls, 0) + 1
        if cls not in price:
            unpriced += 1
            continue
        if cls == 'shipclass_starbase':
            continue
        for r, v in price[cls].items():
            cost[r] = cost.get(r, 0.0) + v
    for o in priced_outposts:
        for r, v in o['price'].items():
            cost[r] = cost.get(r, 0.0) + v
    return {'cost': cost, 'orders': len(pending), 'unpriced': unpriced, 'estimated': estimated, 'by_class': by_class,
            'stale': stale, 'outposts': priced_outposts}


def stale_build_orders(s) -> list:
    """Queued build orders the game cannot carry out (see queued_build_costs 'stale'), each with a `text` line."""
    out = []
    for d in queued_build_costs(s)['stale']:
        kind = str(d['class']).replace('shipclass_', '').replace('_', ' ')
        if d['reason'] == 'station_exists':
            why = 'the planet already has a station'
        elif d['reason'] == 'already_ours':
            why = 'the system is already ours'
        elif d.get('other_state') == 'building':
            why = f"{d['other_fleet']} (fleet {d['other_fleet_id']}) is building the same target now"
        else:
            # Two ships merely hold the same target: which one the game keeps is not established (campaign 9: the text
            # named the earlier one, the game kept the other), so no survivor is predicted.
            why = (f"{d['other_fleet']} (fleet {d['other_fleet_id']}) holds the same target too; only one of the two will "
                   'build it and which one is not known - re-check with list_fleets')
        out.append(dict(d, text=(
            f"{d['fleet']} (fleet {d['fleet_id']}) has a queued {kind} order for {d['planet']} (planet {d['planet_id']}) that "
            f"cannot be built: {why}. It is left out of the queued cost. A build order the game cannot carry out has been "
            'dropped together with the orders queued behind it before, so re-issue that constructor\'s queue without it: '
            'build_station without append for the first target to keep (it replaces the queue, also when that target '
            'is already in it), then append the others')))
    return out


def queued_build_shortfalls(s) -> list:
    """[{resource, cost, stock, net, orders, outposts, estimated, text}] - resources the queued construction orders need
    more of than the stock holds. Shared by game_alerts, idle_report, the per-turn hook and the outpost action."""
    qb = queued_build_costs(s)
    if not qb['cost']:
        return []
    st = actions_economy.economy_state(s)
    out = []
    for r, v in qb['cost'].items():
        have = st['stock'].get(r, 0.0)
        if v <= have:
            continue
        net = st['net'].get(r, 0.0) + st['monthly_trades_effect'].get(r, 0.0)
        outposts = qb['by_class'].get('shipclass_starbase', 0)
        if r == 'influence':
            est = qb['estimated'].get('shipclass_starbase')
            text = (f"{outposts} queued outpost(s) need influence {'about ' if est else ''}{v:.0f}, stock {have:.0f} "
                    f"(net {net:+.1f}/month). An outpost is paid when its order starts, not when it is queued; if influence is "
                    'short at that moment the game drops the order without a message. Wait for the influence before the '
                    'constructor gets there, or cancel the order you cannot pay'
                    + (f' [estimate, the real price can be lower or higher; from: {est}. The game\'s own answer is the dry run: '
                       'outpost {dry_run: true} / rank_outpost_targets game_check say "Lacking N" when the stock is short]'
                       if est else ''))
        else:
            text = (f"{qb['orders']} queued construction orders will cost {r} {v:.0f}, stock {have:.0f} (net {net:+.0f}/month; "
                    'each order is charged when it starts and dropped if it cannot be paid'
                    + (f', {outposts} of them outpost(s): an outpost costs alloys as well as influence' if r == 'alloys' and outposts else '')
                    + ') - buy ahead (market / set_monthly_trade) or trim the queues'
                    + (f"; {qb['unpriced']} more order(s) have no known price and are not in this sum" if qb['unpriced'] else '')
                    + (f" [estimated from: {'; '.join(sorted(set(qb['estimated'].values())))}]" if qb['estimated'] else ''))
        out.append({'resource': r, 'cost': round(v, 1), 'stock': round(have, 1), 'net': round(net, 2), 'orders': qb['orders'],
                    'outposts': outposts, 'estimated': bool(qb['estimated']), 'text': text})
    return out


DROP_SHOWN_DAYS = 30  # a dropped order stays in the report this long (or until it is built / queued again)


def dropped_civilian_orders(s) -> list:
    """Build orders (outposts / stations) that vanished from a ship's queue without being built.
    Minister 2482.01: Ganges / Indus sat idle at Wenkwort - Fenni had a hostile fleet, the game cancelled that order and the
    queued Tiyun Ort one with it, and nothing reported it. Campaign 9, 2205: a queued outpost was dropped because influence
    was 74 against 75 when its turn came. Built = outpost: the star's system is ours now; station: the planet has a
    shipclass_orbital_station. State in civilian_orders.json (a reload restarts it): pending targets per constructor,
    the last price of a started order per class, and the drops still being reported. Idempotent per snapshot date, so the
    hook, idle_report and game_alerts all see the same list (it used to report once to whoever asked first)."""
    from .localisation import render
    old = _civ_state(s)
    if old.get('_date') == s.date and isinstance(old.get('_dropped'), list):
        return _with_present_owner(s, old['_dropped'])
    F = s._section('fleet') or {}
    P = (s._section('planets') or {}).get('planet') or {}
    owned = set(s.owned_system_ids())
    now, price = {}, dict(old.get('_price') or {})
    for fid, _f, _key, b in _constructor_orders(s):
        now.setdefault(fid, [])
        if isinstance(b.get('resources'), dict) and b.get('in_progress') != 'yes':
            price[str(b.get('class'))] = {r: _f_float(v) for r, v in b['resources'].items()}
    paid, price_jumps = _paid_outpost_orders(s), old.get('_price_jumps')
    if paid:
        price['shipclass_starbase'], price_jumps = paid[0][1], paid[0][2]
    me = str(s.player_country_id())
    _, mc = s.country(me)
    for x in _as_list_any((mc.get('fleets_manager') or {}).get('owned_fleets')):
        fid = str(x.get('fleet')) if isinstance(x, dict) else None
        f = F.get(fid) or {}
        if fid and f.get('ship_class') == 'shipclass_constructor':
            now[fid] = [list(t) for t in _build_targets(f)]
    queued_anywhere = {tuple(t) for ts in now.values() for t in ts}

    def built(pid, cls) -> bool:
        p = P.get(pid) or {}
        system = str((p.get('coordinate') or {}).get('origin'))
        return system in owned if cls == 'shipclass_starbase' else p.get('shipclass_orbital_station') is not None

    try:
        stock = actions_economy.economy_state(s)['stock']
        influence, alloys = stock.get('influence'), stock.get('alloys')
    except Exception:  # noqa: BLE001 - the report must not fail on the economy read
        influence = alloys = None
    dropped = [d for d in old.get('_dropped') or []
               if isinstance(d, dict) and not built(d.get('planet_id'), d.get('class'))
               and (d.get('planet_id'), d.get('class')) not in queued_anywhere
               and _days(s.date) - _days(d.get('noticed')) <= DROP_SHOWN_DAYS]
    for fid, targets in old.items():
        if fid.startswith('_') or fid not in now:  # a ship that no longer exists is reported elsewhere (lost ships)
            continue
        for pid, cls in targets:
            if (pid, cls) in queued_anywhere or built(pid, cls):
                continue
            system = str(((P.get(pid) or {}).get('coordinate') or {}).get('origin'))
            dropped.append({'fleet_id': fid, 'fleet': render((F.get(fid) or {}).get('name')) or fid, 'planet_id': pid,
                            'system': s._system_name(system), 'class': cls,
                            'kind': 'outpost' if cls == 'shipclass_starbase' else cls,
                            'last_queued': old.get('_date'), 'noticed': s.date,
                            'influence_when_noticed': round(influence, 1) if influence is not None else None,
                            'alloys_when_noticed': round(alloys, 1) if alloys is not None else None})
    state = {'_date': s.date, '_price': price, '_price_jumps': price_jumps,
             '_outpost_jumps': {pid: jumps for pid, _res, jumps in paid}, '_dropped': dropped}
    state.update(now)
    try:
        CIV_ORDERS.parent.mkdir(parents=True, exist_ok=True)
        CIV_ORDERS.write_text(json.dumps(state), encoding='utf-8')
    except OSError:
        pass
    return _with_present_owner(s, dropped)


def _with_present_owner(s, dropped: list) -> list:
    """Copies of the dropped orders with `taken_by` where another empire owns the system now, as our map shows it. Minister
    2256.03: Vhallas had been taken by somebody else and the report only guessed at influence and advised to re-issue."""
    if not dropped:
        return []
    from .localisation import render
    P = (s._section('planets') or {}).get('planet') or {}
    me, owners, known, contacts = str(s.player_country_id()), s.system_owner_map(), s.known_system_ids(), s.known_country_ids()
    out = []
    for d in dropped:
        row = {k: v for k, v in d.items() if k != 'taken_by'}
        sid = str(((P.get(str(d.get('planet_id'))) or {}).get('coordinate') or {}).get('origin'))
        owner = owners.get(sid) if sid in known else None
        if owner is not None and str(owner) != me:
            name = render((s.countries().get(str(owner)) or {}).get('name')) if str(owner) in contacts else None
            row['taken_by'] = name or 'an empire we have no communications with'
        out.append(row)
    return out


def dropped_order_text(d: dict) -> str:
    """One line for a dropped construction order (shared by game_alerts, idle_report and the per-turn hook)."""
    head = (f"{d['fleet']} lost its {d['kind']} order at {d['system']} (planet {d['planet_id']}) without building it, between "
            f"{d.get('last_queued')} and {d.get('noticed')}: ")
    if d.get('taken_by'):
        return (head + f"the system now belongs to {d['taken_by']}, so it cannot be built there. Orders queued behind it were "
                'dropped with it: check that ship with list_fleets and give it a new queue')
    why = 'the game cancels a build order it cannot carry out (hostile fleet there, no route) and every order queued behind it'
    if d.get('kind') == 'outpost':
        base, ab = expansion_cost_base(), outpost_alloy_base()
        inf, al = d.get('influence_when_noticed'), d.get('alloys_when_noticed')
        cost = ' and '.join(x for x in (f'influence about {base:.0f} per jump from our border' if base else '', f'alloys about {ab:.0f}' if ab else '') if x)
        why = ('an outpost is paid when its order starts' + (f' ({cost})' if cost else '')
               + (f'; influence was {inf:.0f}' + (f', alloys {al:.0f}' if al is not None else '') + ' when this was noticed'
                  if inf is not None else '')
               + ' - short of influence or alloys at that moment, a hostile fleet there or no route all drop it without a '
               'message, with every order queued behind it')
    return (head + f'{why}. Ignore this if you replaced or cancelled the order yourself; '
            'otherwise re-check with outpost / build_station {dry_run: true} and re-issue')


# ---------------- Resource deficit situations (minister 2667.10: a rare crystals deficit reached deficit_third, energy weapons
# -70%, job output -15%, sensors -2, and fleets lost power with no battle; no hook line said so) ----------------
# Ship / army side of a modifier: these explain a fleet-power drop without a battle.
_MILITARY_MOD = re.compile(r'^(weapon_|ship_|shipsize_|fleet_|starbase_|army_|armies_|military_)|_weapon_')


def deficit_resource(situation_type) -> str | None:
    """situation_<resource>_deficit -> resource name as the budget spells it (situation_mineral_deficit -> minerals)."""
    m = re.fullmatch(r'situation_(\w+)_deficit', str(situation_type or ''))
    if not m:
        return None
    return {'mineral': 'minerals'}.get(m.group(1), m.group(1))


def _fmt_mods(m: dict) -> str:
    def one(k, v):
        if isinstance(v, (int, float)):
            pct = k.endswith('_mult')
            return f'{k} {v * 100:+.0f}%' if pct else f'{k} {v:+g}'
        return f'{k} {v}'
    return ', '.join(one(k, v) for k, v in m.items())


def deficit_situations(s, st=None) -> list:
    """Our active situation_*_deficit situations: [{situation_id, type, resource, stage, stage_no, stages, progress,
    last_month, stage_end, months_to_next, approach, approach_modifier, penalties, military_penalties, stock, net, trend,
    text}]. penalties = the stage modifier plus each triggered_modifier whose potential holds for us (or cannot be decided
    here: marked '?'). Progress rules (common/situations/02_deficit_situations.txt): +value per month with an actual deficit
    (stock 0, negative income), -5 with a monthly income >= 0, -1 while a stock covers a negative income; at 100 the
    country defaults (deficit.190)."""
    from . import actions_government as gov
    from .actions_core import _f_int
    me = str(s.player_country_id())
    sits = [(sid, v) for sid, v in ((s._section('situations') or {}).get('situations') or {}).items()
            if isinstance(v, dict) and str(v.get('country')) == me and deficit_resource(v.get('type'))]
    if not sits:
        return []
    if st is None:
        st = actions_economy.economy_state(s)
    try:
        defs = gov._situation_defs()
    except Exception:  # noqa: BLE001 - no game files (CI): rows without stage modifiers
        defs = {}
    try:
        ct = gov._CountryTriggers(s)
    except Exception:  # noqa: BLE001
        ct = None
    out = []
    for sid, v in sits:
        t = v.get('type')
        r = deficit_resource(t)
        d = defs.get(t) or {}
        stages = d.get('stages') or []
        idx = _f_int(v.get('stage'))
        cur = stages[idx] if idx is not None and 0 <= idx < len(stages) else None
        prog, rate = _f_float(v.get('progress')), _f_float(v.get('last_month_progress'))
        end = _f_float(cur.get('end')) if cur and cur.get('end') is not None else None
        if end is None:
            end = next((_f_float(x.get('end')) for x in _as_list_any(v.get('stage_durations'))
                        if isinstance(x, dict) and _f_float(x.get('start')) <= prog < _f_float(x.get('end'))), None)
        penalties, military = [], {}
        for e in (gov._stage_effects(cur, ct) if cur else []):
            if e['applies'] is False:
                continue
            penalties.append({'modifier': e['modifier'], 'applies': e['applies'], 'when': e['when']})
            military.update({k: val for k, val in e['modifier'].items() if _MILITARY_MOD.search(k)})
        ap = next((a for a in d.get('approaches') or [] if a.get('name') == v.get('approach')), None)
        ap_mod = gov._mod_values(ap['modifier'], {}) if ap and isinstance(ap.get('modifier'), dict) else {}
        net = st['net'].get(r, 0.0) + st['monthly_trades_effect'].get(r, 0.0)
        stock = st['stock'].get(r, 0.0)
        months_to_end = months_to_lower = None
        if net >= 0:
            # minister 2667.11: give the end date, not just the rate. A stage starts where the previous one ends.
            months_to_end = round(prog / 5, 1)
            lower = _f_float(stages[idx - 1].get('end')) if idx and 0 < idx <= len(stages) else None
            if lower is not None and prog >= lower:
                months_to_lower = round((prog - lower) / 5, 1)
            trend = (f'monthly income {net:+.1f} >= 0: progress falls 5 a month, the situation ends in ~{months_to_end:.0f} '
                     f'months' + (f', back to {stages[idx - 1].get("stage")} in ~{months_to_lower:.0f}'
                                  if months_to_lower is not None else '') + ' if the income stays >= 0')
        elif stock >= 1:
            cover = stock / -net
            if prog <= cover:
                months_to_end = round(prog, 1)
            trend = (f'stock {stock:.0f} covers the {net:.1f}/month deficit for ~{cover:.0f} months: progress -1 a month '
                     + (f'- the situation ends in ~{prog:.0f} months before the stock runs out' if months_to_end is not None
                        else 'until it runs out, then it grows again'))
        else:
            trend = (f'actual deficit (stock {stock:.0f}, {net:.1f}/month): progress grows every month until the monthly '
                     f'income is >= 0; at 100 the country defaults')
        months = (end - prog) / rate if end is not None and rate > 0 else None
        stage_key = cur.get('stage') if cur else v.get('stage')
        stage_txt = f"stage {idx + 1 if idx is not None else '?'}/{len(stages) or 4} {stage_key}"
        pen_txt = '; '.join(_fmt_mods(p['modifier']) + ('' if p['applies'] is True else ' (?: condition not decided here)')
                            for p in penalties) or 'stage modifiers unknown (game files not read)'
        text = (f'{r} deficit (situation {sid}): {stage_txt}, progress {prog:.0f} ({rate:+.1f} last month'
                + (f', next stage at {end:.0f} in ~{months:.0f} months' if months is not None else
                   (f', stage ends at {end:.0f}' if end is not None else '')) + f'); penalties now: {pen_txt}'
                + (f"; FLEETS: {_fmt_mods(military)}" if military else '')
                + f"; approach {v.get('approach')}" + (f' ({_fmt_mods(ap_mod)})' if ap_mod else '')
                + f'; {trend} - list_situations / set_situation_approach, fix the income (set_monthly_trade buy, jobs)')
        out.append({'situation_id': sid, 'type': t, 'resource': r, 'stage': stage_key, 'stage_no': None if idx is None else idx + 1,
                    'stages': len(stages) or None, 'progress': prog, 'last_month': rate, 'stage_end': end,
                    'months_to_next': None if months is None else round(months, 1), 'months_to_end': months_to_end,
                    'months_to_lower_stage': months_to_lower, 'approach': v.get('approach'),
                    'approach_modifier': ap_mod, 'penalties': penalties, 'military_penalties': military,
                    'stock': round(stock, 1), 'net': round(net, 1), 'trend': trend, 'text': text})
    return out


def zero_strategic_stock(s, st=None, deficits=None) -> list:
    """Strategic resources at stock < 1 with a negative monthly net (monthly trades included) and no deficit situation yet:
    [{resource, stock, net, text}]. The game opens situation_<resource>_deficit for it (initial progress 15)."""
    if st is None:
        st = actions_economy.economy_state(s)
    have_sit = {d['resource'] for d in (deficits if deficits is not None else deficit_situations(s, st))}
    out = []
    for r in actions_economy.STRATEGIC:
        net = st['net'].get(r, 0.0) + st['monthly_trades_effect'].get(r, 0.0)
        stock = st['stock'].get(r, 0.0)
        if stock < 1 and net < 0 and r not in have_sit:
            out.append({'resource': r, 'stock': round(stock, 1), 'net': round(net, 1),
                        'text': f'{r}: stock {stock:.0f}, {net:.1f}/month - the game opens a {r} deficit situation with '
                                'penalties (e.g. rare crystals: energy weapons and job output down) until the income is >= 0; '
                                'buy monthly (set_monthly_trade) or add jobs (resource_jobs)'})
    return out


def deficit_text(s) -> str:
    """Per-turn hook block: active resource deficit situations (their penalties) and strategic resources at 0 stock."""
    try:
        st = actions_economy.economy_state(s)
    except Exception:  # noqa: BLE001 - no budget in the snapshot
        return ''
    rows = deficit_situations(s, st)
    lines = ['  ! ' + d['text'] for d in rows]
    lines += ['  ! ' + z['text'] for z in zero_strategic_stock(s, st, rows)]
    if not lines:
        return ''
    return '\n'.join([f'[Resource deficit] snapshot {s.date} (game penalties active: fleet power and output can drop '
                      'without a battle)'] + lines)


def deficit_fleet_note(s) -> str:
    """One line for war_map: ship penalties from our active deficit situations, or '' when there are none."""
    try:
        rows = [d for d in deficit_situations(s) if d['military_penalties']]
    except Exception:  # noqa: BLE001
        return ''
    if not rows:
        return ''
    return ('NOTE fleet power is cut by resource deficits (not by battle): '
            + '; '.join(f"{d['resource']} deficit {d['stage']}: {_fmt_mods(d['military_penalties'])}" for d in rows)
            + ' - see the [Resource deficit] hook block / list_situations')


def construction_text(s) -> str:
    """Per-turn hook block: construction orders that were dropped, and queued ones the stock cannot pay."""
    lines = ['  ! ' + dropped_order_text(d) for d in dropped_civilian_orders(s)]
    lines += ['  ! ' + w['text'] for w in queued_build_shortfalls(s)]
    lines += ['  ! ' + d['text'] for d in stale_build_orders(s)]
    if not lines:
        return ''
    return '\n'.join([f'[Construction orders] snapshot {s.date}'] + lines)


def stalled_fleets(s) -> list:
    """Our fleets that should be moving but have not changed system for >= STALL_DAYS game days: a destination elsewhere,
    an escort set (follower away from its escort), or a pending merge-move; plus followers with no order at all while away
    from their escort. Snapshot + local files only (cheap enough for the per-turn hook)."""
    from . import actions_fleets
    from .localisation import render
    pos = track_positions(s)
    F = s._section('fleet') or {}
    escorts = actions_fleets._load_escorts()
    merging = actions_fleets.active_merge_move_fleets(s.date)
    # Fleets named in an open plan step (fleet_ids) are intentional holds: no stall alarm (minister 2419; the wartime monitor
    # line shows the step instead). MIA after a retreat still alarms.
    try:
        from . import actions_plans
        planned = {str(k) for k in actions_plans.fleet_steps()}
    except Exception:  # noqa: BLE001
        planned = set()
    out = []
    for fid, p in pos.items():
        if fid.startswith('_'):
            continue
        f = F.get(fid) or {}
        mm = f.get('movement_manager') or {}
        dest = (mm.get('target_coordinate') or {}).get('origin')
        reasons = []
        if dest is not None and str(dest) not in ('4294967295', p['system']):  # 4294967295 = no destination
            reasons.append(f'destination {s._system_name(dest)}({dest})')
        esc = escorts.get(fid)
        esc_sys = str(((F.get(str(esc)) or {}).get('movement_manager') or {}).get('coordinate', {}).get('origin')) if esc else None
        if esc and esc_sys != p['system']:
            reasons.append(f'escort {esc} is at {s._system_name(esc_sys)}')
        if fid in merging:
            reasons.append('pending merge-move')
        gone = missing_in_action(f)
        if gone and gone['type'] in MIA_ALARM:
            # MIA is the normal state while a retreating ship travels home: alarm only after STALL_DAYS of it (minister
            # 2261 / 2264: Armstrong and Sagan reported 'stuck at MIA (0 days)' the moment they retreated)
            mia_since = p.get('mia_since') or p['since']
            mia_days = _days(s.date) - _days(mia_since)
            # alarm only once it is overdue: STALL_DAYS past the return date, or 180 days
            # MIA without one. Minister 2343.09: 1st / 2nd Fleet after emergency FTL, due 2343.08.26, stopped war_loop at 64
            # days; Armstrong (2274) was really stuck (due 2274.06, still MIA years later).
            due = gone['back_on']
            overdue = (_days(s.date) - _days(due)) >= STALL_DAYS if due else mia_days >= 180
            if overdue:
                out.append({'fleet_id': int(fid), 'name': render(f.get('name')) or fid, 'system': 'MIA', 'since': mia_since,
                            'days': mia_days, 'why_it_should_move': [f'MIA: {MIA_ALARM[gone["type"]]}'],
                            'order': next(iter(f.get('current_order') or {}), None)})
            continue
        if not reasons or fid in planned:
            continue
        stuck = _days(s.date) - _days(p['since'])
        no_order = not f.get('current_order') and esc and esc_sys != p['system']
        if (stuck >= STALL_DAYS or no_order) and f.get('ship_class') == 'shipclass_transport' and dest not in (None, '4294967295'):
            # Minister 2418: single transports stuck 60-112 days - their pathing refuses routes through hostile fleets
            # (aggressive drones at Yeedixa / Suyo) although move_fleet's dry-run accepts the order and find_route says reachable
            try:
                from . import actions_war
                path, _b, _o = actions_war._route(s, p['system'], str(dest))
                hz = actions_war._enemy_warfleets(s, set(path or []))
                if hz:
                    reasons.append('route passes hostile fleets ' + ', '.join(f"{h['name']} at {h['system']}" for h in hz[:4]) +
                                   ' - transports will not path through them: escort / clear first or route around')
            except Exception:  # noqa: BLE001
                pass
        if stuck >= STALL_DAYS or no_order:
            out.append({'fleet_id': int(fid), 'name': render(f.get('name')) or fid, 'system': s._system_name(p['system']),
                        'since': p['since'], 'days': stuck, 'why_it_should_move': reasons,
                        'order': next(iter(f.get('current_order') or {}), None)})
    return out


def stalled_text(s) -> str:
    rows = stalled_fleets(s)
    if not rows:
        return ''
    lines = [f'【舰队停滞】快照 {s.date}：{len(rows)} 支该动没动的舰队（>= {STALL_DAYS} 天没换星系，或有护航却没有指令）']
    for r in rows:
        lines.append(f"  ⚠ {r['fleet_id']} {r['name']} 停在 {r['system']} 自 {r['since']}（{r['days']} 天），指令 {r['order']}；"
                     f"应在移动：{'; '.join(r['why_it_should_move'])}")
    return '\n'.join(lines)


# ---------------- Wartime fleet status (emperor 2417: "别自己修补 军舰战时都要进工具" - every military / transport fleet watched
# automatically while at war, no per-fleet watchlist entries) ----------------
MIA_ALARM = {'mia_emergency_ftl': 'emergency FTL', 'mia_return_home': 'returning home after a retreat'}


def our_war_fleets(s) -> list:
    """Status of every military / transport fleet of ours: system, destination, order, combat, MIA, hull / armor / shield %."""
    from . import actions_combat
    from .localisation import render
    me = str(s.player_country_id())
    _, mc = s.country(me)
    F = s._section('fleet') or {}
    rows = []
    for x in _as_list_any((mc.get('fleets_manager') or {}).get('owned_fleets')):
        fid = str(x.get('fleet')) if isinstance(x, dict) else None
        f = F.get(fid) or {}
        # science ships too (minister 2446: three ships on special-project orders looked stuck - they were on long routes)
        if not fid or f.get('ship_class') not in ('shipclass_military', 'shipclass_transport', 'shipclass_science_ship'):
            continue
        mm = f.get('movement_manager') or {}
        sysid = str((mm.get('coordinate') or {}).get('origin'))
        dest = str((mm.get('target_coordinate') or {}).get('origin'))
        opp, stale = combat_opponents(f, s._section('fleet'))
        gone = missing_in_action(f)
        rows.append({'fleet_id': int(fid), 'name': render(f.get('name')) or fid, 'class': f.get('ship_class', '').replace('shipclass_', ''),
                     'ships': len(_as_list_any(f.get('ships'))),
                     'system': 'in transit' if sysid == '4294967295' else s._system_name(sysid),
                     'destination': None if dest in ('4294967295', 'None', sysid) else s._system_name(dest),
                     'arrives': gone['back_on'] if gone else fleet_arrival(s.date, mm), 'order': next(iter(f.get('current_order') or {}), None),
                     'in_combat_with': opp, 'stale_combat': stale,
                     'mia': gone['type'] if gone else None,
                     'hp': actions_combat.hp_status(s, fid) if f.get('ship_class') == 'shipclass_military' else None})
    return rows


def war_fleets_text(s) -> str:
    """Per-turn hook text while we are at war: one line per fleet + stalled / MIA alarms."""
    from . import actions_combat, actions_fleets
    if not actions_fleets._at_war_with(s):
        return ''
    lines = [f'【战时舰队】快照 {s.date}（交战中，全部军舰 / 运兵舰自动监控）']
    from . import actions_plans
    plan_of = actions_plans.fleet_steps()
    for r in our_war_fleets(s):
        bits = [f"{r['fleet_id']} {r['name']} {r['class']} x{r['ships']} @ {r['system']}"]
        if r['destination']:
            bits.append(f"→ {r['destination']}" + (f" ({r['arrives']})" if r['arrives'] and r['arrives'] != '0.01.01' else ''))
        bits.append(f"order {r['order']}")
        if r['in_combat_with']:
            bits.append(f"IN COMBAT vs {','.join(r['in_combat_with'])}")
        if r.get('stale_combat'):
            bits.append(f"STALE COMBAT vs gone {','.join(r['stale_combat'])} (not a battle)")
        if r['mia']:
            bits.append(f"MIA({r['mia']})")
        if r['hp']:
            bits.append(actions_combat.hp_text(r['hp']).strip())
        ps = plan_of.get(r['fleet_id'])
        if ps:
            bits.append(f'plan #{ps[0]} step {ps[2]}: {ps[3][:80]}')
        lines.append('  ' + ' | '.join(bits))
    it = invasion_text(s)
    if it:
        lines.append(it)
    ep = [r for r in entry_points(s) if r['sightings'] >= 2]
    if ep:
        lines.append('  敌舰常出现的入口（首次发现地，只算我方看到的）：' + '；'.join(
            f"{r['country']} {r['sightings']} 次从 {r['system']}（{r['since']} 起，最近 {r['last']}，一般 {r['ships_typical']} 艘）" for r in ep))
    return '\n'.join(lines)


# ---------------- Enemy first sightings (emperor 2418: notice patterns, e.g. SHS raiders keep coming in from Gloas) ----------------
SIGHTINGS = ROSTER.parent / 'enemy_sightings.json'


def track_sightings(s) -> dict:
    """Record where each enemy (at war) warfleet was FIRST seen inside our vision: {fleet_id: {country, system, date, ships}}.
    Only fleets we actually saw (fog-safe). A snapshot older than the stored data (a reload) restarts the record."""
    from . import actions_combat, actions_fleets
    try:
        d = json.loads(SIGHTINGS.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        d = {}
    if _days(s.date) < _days(d.get('_date')):
        d = {}
    d['_date'] = s.date
    vis = actions_combat._vision(s)
    F = s._section('fleet') or {}
    for cid in actions_fleets._at_war_with(s):
        c = s.country_or_empty(cid)
        for x in _as_list_any(((c or {}).get('fleets_manager') or {}).get('owned_fleets')):
            fid = str(x.get('fleet')) if isinstance(x, dict) else None
            f = F.get(fid) or {}
            if not fid or fid in d or f.get('ship_class') not in (None, 'shipclass_military') or _f_float(f.get('military_power')) <= 0:
                continue
            sid = str(((f.get('movement_manager') or {}).get('coordinate') or {}).get('origin'))
            if sid in vis:
                d[fid] = {'country': cid, 'system': sid, 'date': s.date, 'ships': len(_as_list_any(f.get('ships')))}
    SIGHTINGS.parent.mkdir(parents=True, exist_ok=True)
    SIGHTINGS.write_text(json.dumps(d), encoding='utf-8')
    return d


def entry_points(s, top: int = 5) -> list:
    """Recurring first-sighting systems per enemy: [{country, system, sightings, since, last, ships_typical}]."""
    from .localisation import render
    d = track_sightings(s)
    groups = {}
    for fid, r in d.items():
        if fid.startswith('_'):
            continue
        g = groups.setdefault((r['country'], r['system']), {'n': 0, 'since': r['date'], 'last': r['date'], 'ships': []})
        g['n'] += 1
        g['ships'].append(r['ships'])
        if _days(r['date']) < _days(g['since']):
            g['since'] = r['date']
        if _days(r['date']) > _days(g['last']):
            g['last'] = r['date']
    rows = [{'country': render(s.country_or_empty(c).get('name')) or c,'system': s._system_name(sy),
             'system_id': int(sy) if sy.isdigit() else sy, 'sightings': g['n'], 'since': g['since'], 'last': g['last'],
             'ships_typical': sorted(g['ships'])[len(g['ships']) // 2]}
            for (c, sy), g in groups.items()]
    rows.sort(key=lambda r: -r['sightings'])
    return rows[:top]


# ---------------- Invasion targets: defenders over time (emperor 2418: "轨道轰炸可以有效削弱守军 盯一下守军人数") ----------------
DEFENDERS = ROSTER.parent / 'defenders.json'


def bombard_stances() -> dict:
    """Bombardment stances from common/bombardment_stances: {key: {army_damage, planet_damage, default}} (triggers not evaluated)."""
    from . import config
    from .clausewitz import parse_script
    out = {}
    for f in sorted((config.GAME_DIR / 'common' / 'bombardment_stances').glob('*.txt')):
        try:
            d = parse_script(f.read_bytes())
        except Exception:  # noqa: BLE001
            continue
        for k, v in (d.items() if isinstance(d, dict) else ()):
            if isinstance(v, dict) and not k.startswith('#'):
                out[k] = {'army_damage': _f_float(v.get('army_damage', 1.0)), 'planet_damage': _f_float(v.get('planet_damage', 1.0)),
                          'default': v.get('default') == 'yes'}
    return out


def bombard_order_planets(order) -> set:
    """Planet ids a fleet's current_order bombards: orbit_planet_order.orbitable.planet anywhere in the order (orders nest
    through sub_order), plus any bombard_target that is set (4294967295 = none). Save shape (4.6 dump): current_order =
    {orbit_planet_order = {orbitable = {planet = 960} star = {planet = 957} ...}}."""
    out, stack = set(), [order]
    while stack:
        o = stack.pop()
        if isinstance(o, list):
            stack.extend(o)
            continue
        if not isinstance(o, dict):
            continue
        for k, v in o.items():
            if k == 'orbit_planet_order' and isinstance(v, dict):
                p = (v.get('orbitable') or {}).get('planet') if isinstance(v.get('orbitable'), dict) else None
                if p is not None:
                    out.add(str(p))
            elif k == 'bombard_target' and str(v) not in ('4294967295', 'None', ''):
                out.add(str(v))
            if isinstance(v, (dict, list)):
                stack.append(v)
    return out


BOMBARD_FRESH_DAYS = 5  # planet.last_bombardment this close to the snapshot date = the bombardment is running now


def fleet_orbit_planet(f):
    """Planet id (str) the fleet sits in orbit of (movement_manager.orbit.orbitable.planet), or None."""
    orb = ((f or {}).get('movement_manager') or {}).get('orbit') or {}
    p = (orb.get('orbitable') or {}).get('planet') if isinstance(orb, dict) and isinstance(orb.get('orbitable'), dict) else None
    return None if p is None or str(p) in ('4294967295', 'None', '') else str(p)


def fleet_bombards(f, P, date) -> set:
    """Planet ids this fleet bombards: an orbit_planet_order / bombard_target on the planet (bombard_order_planets), or the
    planet it orbits when that planet's last_bombardment is within BOMBARD_FRESH_DAYS of the snapshot date. Verified from the
    2662.11.01 dump (minister 2662.09): move_fleet {fleet_id, planet_id} on an enemy colony becomes
    aggressive_stance_fleet_order {return_coordinate {target {type 2 id <planet>}}} once the fleet is in orbit - no
    orbit_planet_order left - and planet.last_bombardment is the snapshot date: the stance order keeps bombarding. The order
    alone does not tell, so the planet's own record decides."""
    out = bombard_order_planets((f or {}).get('current_order'))
    pid = fleet_orbit_planet(f)
    if pid and pid not in out:
        last = str(((P or {}).get(pid) or {}).get('last_bombardment') or '')
        if last and not last.startswith('0.') and 0 <= _days(date) - _days(last) <= BOMBARD_FRESH_DAYS:
            out.add(pid)
    return out


def invasion_targets(s) -> list:
    """Enemy colonies in our vision that we bombard (a warfleet of ours orbits the planet) or that our transports are heading
    to: defenders now, change since the last record, trend per year, projected HP at our transports' latest ETA vs our
    armies aboard. History kept in defenders.json (only what we saw; a reload restarts it)."""
    from . import actions_combat, actions_fleets
    from .localisation import render
    me = str(s.player_country_id())
    enemies = actions_fleets._at_war_with(s)
    if not enemies:
        return []
    vis = actions_combat._vision(s)
    F = s._section('fleet') or {}
    P = (s._section('planets') or {}).get('planet') or {}
    A = s._section('army') or {}
    _, mc = s.country(me)
    bombarded, heading, in_orbit_only = {}, {}, {}
    for x in _as_list_any((mc.get('fleets_manager') or {}).get('owned_fleets')):
        fid = str(x.get('fleet')) if isinstance(x, dict) else None
        f = F.get(fid) or {}
        mm = f.get('movement_manager') or {}
        if f.get('ship_class') == 'shipclass_military':
            pid = fleet_orbit_planet(f)
            if pid:
                # minister 2468.01 / 2662.09: in orbit counts as bombarding with an orbit_planet_order on the planet, or under the
                # aggressive stance order when the planet's last_bombardment is fresh (fleet_bombards)
                (bombarded if pid in fleet_bombards(f, P, s.date) else in_orbit_only).setdefault(pid, []).append(fid)
        elif f.get('ship_class') == 'shipclass_transport':
            dest = str((mm.get('target_coordinate') or {}).get('origin'))
            ships = {str(sh) for sh in _as_list_any(f.get('ships'))}
            hp = sum(_f_float(a.get('health')) for a in A.values() if isinstance(a, dict) and str(a.get('ship')) in ships)
            if dest not in ('4294967295', 'None'):
                h = heading.setdefault(dest, {'hp': 0.0, 'eta': None, 'fleets': []})
                h['hp'] += hp
                h['fleets'].append(fid)
                eta = (mm.get('path') or {}).get('date')
                if eta and (h['eta'] is None or _days(eta) > _days(h['eta'])):
                    h['eta'] = eta
    try:
        hist = json.loads(DEFENDERS.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        hist = {}
    if _days(s.date) < _days(hist.get('_date')):
        hist = {}
    hist['_date'] = s.date
    out = []
    for pid, p in P.items():
        if not isinstance(p, dict) or str(p.get('owner')) not in enemies or p.get('colony') is None:
            continue
        sysid = str((p.get('coordinate') or {}).get('origin'))
        if sysid not in vis or (pid not in bombarded and pid not in in_orbit_only and sysid not in heading):
            continue
        defs = [a for a in A.values() if isinstance(a, dict) and str(a.get('colony')) == str(p['colony']) and str(a.get('owner')) == str(p.get('owner'))]
        n, hp = len(defs), sum(_f_float(a.get('health')) for a in defs)
        rec = hist.setdefault(pid, [])
        if not rec or rec[-1][0] != s.date:
            rec.append([s.date, n, round(hp)])
        prev = rec[-2] if len(rec) >= 2 else None
        first = rec[0]
        years = (_days(s.date) - _days(first[0])) / 360
        slope = (hp - first[2]) / years if years >= 0.25 else None
        row = {'planet_id': int(pid), 'planet': render(p.get('name')), 'system': s._system_name(sysid), 'defenders': n, 'hp': round(hp),
               'bombarded_by': [int(x) for x in bombarded.get(pid, [])],
               'in_orbit_not_bombarding': [int(x) for x in in_orbit_only.get(pid, [])],
               'change_since_last': {'from': prev[0], 'armies': n - prev[1], 'hp': round(hp - prev[2])} if prev else None,
               'trend_hp_per_year': round(slope) if slope is not None else None, 'history_since': first[0]}
        from . import actions_war
        held = actions_war.third_party_controller(s, pid)  # Gozam II 2666.12: an ally held it; we landed 21 armies for nothing
        if held:
            row['held_by_third_party'] = held
        h = heading.get(sysid)
        if h:
            ahead = (_days(h['eta']) - _days(s.date)) / 360 if h['eta'] else None
            proj = max(0.0, hp + slope * ahead) if slope is not None and ahead is not None else hp
            row.update(our_transports=[int(x) for x in h['fleets']], our_army_hp=round(h['hp']), latest_eta=h['eta'],
                       projected_hp_at_eta=round(proj), ratio_at_eta=round(h['hp'] / proj, 2) if proj else None)
        out.append(row)
    DEFENDERS.parent.mkdir(parents=True, exist_ok=True)
    DEFENDERS.write_text(json.dumps(hist), encoding='utf-8')
    return out


def invasion_text(s) -> str:
    rows = invasion_targets(s)
    if not rows:
        return ''
    lines = ['  入侵目标守军（只算视野内；轰炸 = 我方军舰有对该星球的 orbit_planet_order，只停在轨道不算）：']
    for r in rows:
        bits = [f"{r['planet']}({r['planet_id']}) 守军 {r['defenders']} 支 {r['hp']} HP"]
        if r.get('held_by_third_party'):
            bits.append('HELD BY THIRD PARTY: ' + r['held_by_third_party']['text'])
        if r['bombarded_by']:
            bits.append('被我方轰炸中')
        if r.get('in_orbit_not_bombarding'):
            fl = ', '.join(str(x) for x in r['in_orbit_not_bombarding'])
            bits.append(f"NOT bombarding: fleet(s) {fl} in orbit without orbit_planet_order and no "
                        f"bombardment in the last {BOMBARD_FRESH_DAYS} days - "
                        f"move_fleet {{fleet_id, planet_id: {r['planet_id']}}} to bombard")
        c = r['change_since_last']
        if c and (c['armies'] or c['hp']):
            bits.append(f"较 {c['from']} {c['armies']:+d} 支 {c['hp']:+d} HP")
        if r['trend_hp_per_year'] is not None:
            bits.append(f"趋势 {r['trend_hp_per_year']:+d} HP/年（自 {r['history_since']}）")
        if r.get('latest_eta'):
            bits.append(f"我方运兵 {r['our_army_hp']} HP 最晚 {r['latest_eta']} 到，届时守军约 {r['projected_hp_at_eta']} HP，比 {r['ratio_at_eta']}")
        lines.append('    ' + '，'.join(bits))
    return '\n'.join(lines)


# ---------------- Our planets under hostile bombardment (minister 2421.07: Earth was bombarded and no tool said so) ----------------
BOMBARDED = ROSTER.parent / 'bombarded_planets.json'
BOMBARD_RECENT_DAYS = 30  # last_bombardment within this many days counts as "being bombarded" even with no fleet in orbit now
_NEVER = '0.01.01'


def hostile_bombardment(s) -> list:
    """Our colonies with a hostile warfleet in orbit, or bombarded within BOMBARD_RECENT_DAYS (planet.last_bombardment).
    Per planet: the hostile fleets in orbit (owner, ground_support_stance, military_power), the save's bombardment fields
    (orbital_devastation, bombardment_damage, orbital_bombardment_damage_armies / _pops; colony.pop_to_kill_from_devastation is a
    pop group ID, not a count, so it is left out),
    pops now and the change since the last record (bombarded_planets.json). Our own planets are always in vision."""
    from .localisation import render
    me = str(s.player_country_id())
    hostile = actions_war.hostile_to_us(s)
    F = s._section('fleet') or {}
    names = {str(k): v.get('name') for k, v in s.countries().items() if isinstance(v, dict)}
    owner_of = {}
    for cid, c in s.countries().items():
        if str(cid) in hostile and isinstance(c, dict):
            for x in _as_list_any((c.get('fleets_manager') or {}).get('owned_fleets')):
                if isinstance(x, dict) and x.get('fleet') is not None:
                    owner_of[str(x['fleet'])] = str(cid)
    orbiting: dict = {}
    for fid, cid in owner_of.items():
        f = F.get(fid) or {}
        if not isinstance(f, dict) or f.get('ship_class') not in (None, 'shipclass_military'):
            continue
        orb = (f.get('movement_manager') or {}).get('orbit') or {}
        pid = (orb.get('orbitable') or {}).get('planet') if isinstance(orb, dict) else None
        if pid is not None:
            orbiting.setdefault(str(pid), []).append({
                'fleet_id': int(fid), 'name': render(f.get('name')), 'owner': int(cid), 'owner_name': render(names.get(cid)),
                'stance': f.get('ground_support_stance') or 'selective', 'military_power': round(_f_float(f.get('military_power')))})
    try:
        hist = json.loads(BOMBARDED.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        hist = {}
    if not isinstance(hist, dict) or _days(s.date) < _days(hist.get('_date')):
        hist = {}
    hist['_date'] = s.date
    out = []
    for pid, p, _cid, col in actions_economy._plan_colonies(s):
        pid = str(pid)
        last = str(p.get('last_bombardment') or _NEVER)
        recent = last != _NEVER and 0 <= _days(s.date) - _days(last) <= BOMBARD_RECENT_DAYS
        fleets = orbiting.get(pid) or []
        if not fleets and not recent:
            continue
        pops = _f_float(col.get('num_pops'))
        rec = hist.setdefault(pid, [])
        if not rec or rec[-1][0] != s.date:
            rec.append([s.date, round(pops, 1), round(_f_float(p.get('orbital_devastation')), 2)])
        prev = rec[-2] if len(rec) >= 2 else None
        ctrl = p.get('controller')
        out.append({
            'planet_id': int(pid), 'planet': render(p.get('name')), 'system': s._system_name(str((p.get('coordinate') or {}).get('origin'))),
            'hostile_fleets_in_orbit': fleets, 'enemy_power_in_orbit': sum(x['military_power'] for x in fleets),
            'last_bombardment': None if last == _NEVER else last,
            'orbital_devastation': round(_f_float(p.get('orbital_devastation')), 2),
            'bombardment_damage': round(_f_float(p.get('bombardment_damage')), 2),
            'damage_armies': round(_f_float(p.get('orbital_bombardment_damage_armies')), 2),
            'damage_pops': round(_f_float(p.get('orbital_bombardment_damage_pops')), 2),
            'pops_internal': round(pops, 1),
            'change_since_last': {'from': prev[0], 'pops_internal': round(pops - prev[1], 1),
                                  'devastation': round(_f_float(p.get('orbital_devastation')) - prev[2], 2)} if prev else None,
            'occupied_by': int(ctrl) if ctrl is not None and str(ctrl) != me else None,
            'note': 'pops_internal is the save number (not the UI pop count); devastation raises with every bombardment day and '
                    'cuts output - drive the fleets off (combat_assessment / move_fleet) or end the war (offer_peace)'})
    for k in [k for k in hist if k != '_date' and k not in {str(r['planet_id']) for r in out}]:
        if hist[k] and _days(s.date) - _days(hist[k][-1][0]) > 360:
            del hist[k]  # a planet no longer bombarded for a year: drop its history
    BOMBARDED.parent.mkdir(parents=True, exist_ok=True)
    BOMBARDED.write_text(json.dumps(hist), encoding='utf-8')
    return out


@action('bombardment_status', '轨道轰炸（只读）：4.x 的轰炸姿态是帝国政策 orbital_bombardment（selective / indiscriminate / …），'
        '不是舰队按钮——改用 set_policy {policy: "orbital_bombardment", option: "orbital_bombardment_indiscriminate"}（list_policies 看能选哪些）。'
        '这里给：当前政策选项、各姿态对陆军 / 星球的伤害倍率（common/bombardment_stances）、我方每支军舰正在环绕的星球、入侵目标守军趋势',
        params={})
def _bombardment_status(ctx) -> dict:
    from .localisation import render
    s = ctx.snapshot(60)
    me = str(s.player_country_id())
    _, mc = s.country(me)
    F = s._section('fleet') or {}
    P = (s._section('planets') or {}).get('planet') or {}
    rows = []
    for x in _as_list_any((mc.get('fleets_manager') or {}).get('owned_fleets')):
        fid = str(x.get('fleet')) if isinstance(x, dict) else None
        f = F.get(fid) or {}
        if f.get('ship_class') != 'shipclass_military':
            continue
        orb = (f.get('movement_manager') or {}).get('orbit') or {}
        pid = str((orb.get('orbitable') or {}).get('planet')) if isinstance(orb, dict) else None
        # minister 2457.09 asked for a per-fleet bombardment stance: the save field below has no fleet button in 4.x and is
        # not what decides the bombardment (the empire policy does), so it is shown under its save name only.
        rows.append({'fleet_id': int(fid), 'name': render(f.get('name')), 'fleet_stance': f.get('fleet_stance') or 'passive',
                     'save_ground_support_stance': f.get('ground_support_stance'),
                     'orbiting': render((P.get(pid) or {}).get('name')) if pid else None})
    pol = next((x.get('selected') for x in _as_list_any(mc.get('active_policies'))
                if isinstance(x, dict) and x.get('policy') == 'orbital_bombardment'), None)
    return {'snapshot_date': s.date, 'policy_orbital_bombardment': pol,
            'change_with': 'set_policy {policy: orbital_bombardment, option: orbital_bombardment_<stance>} (empire policy, not per fleet)',
            'fleets_note': 'there is no per-fleet bombardment stance to set: policy_orbital_bombardment applies to every fleet. '
                           'save_ground_support_stance is a raw save field with no fleet button; fleet_stance (set_fleet_stance) '
                           'is engagement (passive / evasive / aggressive); a warfleet orbiting an enemy colony bombards it '
                           '(move_fleet to the planet)',
            'fleets': rows, 'stances': bombard_stances(), 'targets': invasion_targets(s),
            'our_planets_bombarded': hostile_bombardment(s)}


# ---------------- Scattered fleets (emperor 2429: eight one-ship fleets sat at Barnard's Star for years, nothing alerted) ----------------
SCATTER_SMALL_SHARE = 0.25  # a military fleet below this share of our strongest fleet's power counts as small


def scattered_fleets(s) -> list:
    """Idle military / transport fleets that are not part of a plan step, a pursuit leash, an escort or a pending merge-move,
    grouped by system, where no big fleet of ours sits in the same system: [{system, system_id, class, fleets: [...], hint}].
    Idle = no current order and no destination. 'Big' = military power >= SCATTER_SMALL_SHARE of our strongest fleet."""
    from . import actions_fleets, actions_plans
    from .localisation import render
    me = str(s.player_country_id())
    _, c = s.country(me)
    F = s._section('fleet') or {}
    ships_sec, designs = s._section('ships') or {}, s._section('ship_design') or {}
    plan_of = actions_plans.fleet_steps()
    intentional = {str(k) for k in actions_fleets._load_leashes()} | {str(k) for k in actions_fleets._load_escorts()} | \
        {str(v) for v in actions_fleets._load_escorts().values()}
    intentional |= actions_fleets.active_merge_move_fleets(s.date)  # a stale merge-move (never landed) exempts nothing
    fleets = []
    for x in _as_list_any((c.get('fleets_manager') or {}).get('owned_fleets')):
        fid = str(x.get('fleet')) if isinstance(x, dict) else None
        f = F.get(fid) or {}
        cls = f.get('ship_class')
        if cls not in ('shipclass_military', 'shipclass_transport'):
            continue
        mm = f.get('movement_manager') or {}
        sid = str((mm.get('coordinate') or {}).get('origin'))
        fleets.append({'fid': fid, 'f': f, 'cls': cls, 'sid': sid, 'power': _f_float(f.get('military_power')),
                       'fed': is_federation_fleet(f, ships_sec, designs),
                       'ships': len(_as_list_any(f.get('ships'))),
                       'idle': not f.get('current_order') and str((mm.get('target_coordinate') or {}).get('origin')) in ('4294967295', 'None')})
    top = max((r['power'] for r in fleets if r['cls'] == 'shipclass_military'), default=0.0)
    big_in = {r['sid'] for r in fleets if r['cls'] == 'shipclass_military' and top and r['power'] >= SCATTER_SMALL_SHARE * top}
    groups = {}
    for r in fleets:
        if not r['idle'] or r['sid'] in ('4294967295', 'None') or r['fid'] in intentional or int(r['fid']) in plan_of:
            continue
        if r['cls'] == 'shipclass_military' and (r['sid'] in big_in or (top and r['power'] >= SCATTER_SMALL_SHARE * top)):
            continue  # a big fleet, or small ones parked with a big fleet
        # minister 2454: the game refuses to merge our own fleets with federation fleets - never one hint for both
        groups.setdefault((r['sid'], r['cls'], r['fed']), []).append(r)
    out = []
    for (sid, cls, fed), rs in groups.items():
        if cls == 'shipclass_transport' and len(rs) < 2:
            continue  # one idle transport fleet is a normal parking state; several small ones are the clutter
        kind = 'military' if cls == 'shipclass_military' else 'transport'
        ids = [int(r['fid']) for r in rs]
        out.append({'system': s._system_name(sid), 'system_id': int(sid) if sid.isdigit() else sid, 'class': kind,
                    'federation': fed,
                    'fleets': [f"{render(r['f'].get('name')) or r['fid']} ({r['fid']}, {r['ships']} ships, power {r['power']:.0f})" for r in rs],
                    'fleet_ids': ids,
                    'hint': (f'merge_fleets {{fleet_ids: {ids}}}' if len(ids) > 1 else 'join it to a main fleet (move_fleet, then merge_fleets)')
                            + (' then move to the main fleet / a shipyard' if kind == 'military' else '')})
    out.sort(key=lambda g: -len(g['fleet_ids']))
    return out


def scattered_text(s) -> str:
    rows = scattered_fleets(s)
    try:  # fleets with a merge line already get the louder rule; do not say it twice
        merged = {i for g in mergeable_fleets(s)['groups'] for i in g['fleet_ids']}
    except Exception:  # noqa: BLE001
        merged = set()
    if merged:
        kept = []
        for g in rows:
            ids = [i for i in g['fleet_ids'] if i not in merged]
            if ids == g['fleet_ids']:
                kept.append(g)
            elif ids and (g['class'] != 'transport' or len(ids) >= 2):
                kept.append({**g, 'fleet_ids': ids, 'fleets': [t for t in g['fleets'] if any(f'({i},' in t for i in ids)],
                             'hint': f'merge_fleets {{fleet_ids: {ids}}}' if len(ids) > 1 else 'join it to a main fleet (move_fleet, then merge_fleets)'})
        rows = kept
    if not rows:
        return ''
    return '\n'.join(['【散落舰队（无指令、不在计划 / 拴绳 / 护航里，且同星系没有我方主力）】'] + [
        f"  {g['system']}({g['system_id']}) {g['class']} x{len(g['fleet_ids'])}: " + ', '.join(g['fleets'][:6]) + f" -> {g['hint']}"
        for g in rows])


# ---------------- Mergeable fleets (minister for the emperor, 2026-12-20: "merge fleets that can be merged" is a rule the hook
# enforces on every prompt, not a reminder). Same system + same class + same orders + not fighting -> one loud line with the call.
MERGE_HEADER = '【⚠ 可合并舰队 / MERGE FLEETS】'
_NOWHERE = ('4294967295', 'None', '')


def _order_kind(f: dict) -> str:
    """The kind of the fleet's current order (first key of current_order), '' when it has none."""
    o = f.get('current_order')
    return next(iter(o), '') if isinstance(o, dict) and o else ''


def mergeable_fleets(s) -> dict:
    """{'groups': [...], 'in_transit': [...], 'exempt': {...}}.
    groups: our military / transport fleets in the same system with the same class, the same move target, the same order kind
    (and, for transports, the same set_escort leader), none in combat, none exempt (merge_exempt) and none in a pending
    merge-move. Military groups carry the combined command size against the fleet command limit (estimate): when all of them do
    not fit, fleet_ids is the biggest set that fits and the rest is in 'left_out'. A group where fewer than two fit is not a group.
    in_transit: transport fleets in different systems moving to the same target system (merge them when they are all there)."""
    from . import actions_fleets, actions_plans
    from .localisation import render
    me = str(s.player_country_id())
    _, c = s.country(me)
    F = s._section('fleet') or {}
    ships_sec, designs = s._section('ships') or {}, s._section('ship_design') or {}
    exempt = actions_fleets._load_merge_exempt()
    escorts = {str(k): str(v) for k, v in actions_fleets._load_escorts().items()}
    pending = actions_fleets.active_merge_move_fleets(s.date)
    keep_first = {str(k) for k in actions_fleets._load_leashes()} | set(escorts.values()) | \
        {str(k) for k in actions_plans.fleet_steps()}  # fleets other records name: put them first so the merge keeps them
    rows = []
    for x in _as_list_any((c.get('fleets_manager') or {}).get('owned_fleets')):
        fid = str(x.get('fleet')) if isinstance(x, dict) else str(x)
        f = F.get(fid) or {}
        cls = f.get('ship_class')
        if cls not in ('shipclass_military', 'shipclass_transport') or not _as_list_any(f.get('ships')):
            continue
        if fid in exempt or fid in pending or combat_opponents(f, F)[0]:
            continue
        mm = f.get('movement_manager') or {}
        sid = str((mm.get('coordinate') or {}).get('origin'))
        if sid in _NOWHERE:
            continue  # missing in action
        tgt = str((mm.get('target_coordinate') or {}).get('origin'))
        tgt = None if tgt in _NOWHERE or tgt == sid and not f.get('current_order') else tgt
        rows.append({'fid': fid, 'f': f, 'cls': cls, 'sid': sid, 'tgt': tgt, 'order': _order_kind(f),
                     'escort': escorts.get(fid) if cls == 'shipclass_transport' else None,
                     'fed': is_federation_fleet(f, ships_sec, designs),
                     'power': _f_float(f.get('military_power')), 'ships': len(_as_list_any(f.get('ships')))})
    by = {}
    for r in rows:
        # minister 2454: "You cannot merge your own fleets with Federation fleets" - federation fleets are their own group
        by.setdefault((r['sid'], r['cls'], r['tgt'], r['order'], r['escort'], r['fed']), []).append(r)
    sizes = None
    groups, transit = [], []

    def label(r):
        return f"{render(r['f'].get('name')) or r['fid']} ({r['fid']}, {r['ships']} ships" + \
            (f", power {r['power']:.0f})" if r['cls'] == 'shipclass_military' else ')')

    for (sid, cls, tgt, _order, _esc, fed), rs in by.items():
        if len(rs) < 2:
            continue
        rs.sort(key=lambda r: (r['fid'] not in keep_first, -r['power'], -r['ships']))
        kind = 'military' if cls == 'shipclass_military' else 'transport'
        g = {'system': s._system_name(sid), 'system_id': int(sid) if sid.isdigit() else sid, 'class': kind, 'federation': fed,
             'moving_to': s._system_name(tgt) if tgt else None, 'moving_to_id': int(tgt) if tgt and tgt.isdigit() else None}
        if kind == 'military':
            if sizes is None:
                from .actions_core import _designs_of
                sizes = dict(_designs_of(s))
            for r in rs:
                r['size'] = actions_fleets._fleet_command_size(s, r['fid'], sizes)
            lim = actions_fleets._command_limit_estimate(s, rs[0]['fid'])['limit']
            fit, out, used = [], [], 0.0
            for r in rs:  # rs[0] (the fleet the merge should keep) always goes in; then the biggest that still fit
                if not fit or used + r['size'] <= lim:
                    fit.append(r)
                    used += r['size']
                else:
                    out.append(r)
            if len(fit) < 2:
                continue
            g.update(command_size=used, command_limit_est=lim, combined_size_all=sum(r['size'] for r in rs),
                     left_out=[int(r['fid']) for r in out], left_out_labels=[label(r) for r in out])
            rs = fit
        ids = [int(r['fid']) for r in rs]
        call = {'fleet_ids': ids}
        if g['moving_to_id'] is not None:
            call['then_move_to_system'] = g['moving_to_id']
        g.update(fleet_ids=ids, fleets=[label(r) for r in rs],
                 call='run_action merge_fleets ' + json.dumps(call),
                 exempt_with=f'run_action merge_exempt {{"fleet_ids": {ids}, "note": "<why they stay apart>"}}')
        groups.append(g)
    # Transports heading to one target from different systems: merge when they are all there
    heading = {}
    for r in rows:
        if r['cls'] == 'shipclass_transport' and r['tgt'] and r['tgt'] != r['sid']:
            heading.setdefault((r['tgt'], r['fed']), []).append(r)
    for (tgt, _fed), rs in heading.items():
        if len({r['sid'] for r in rs}) < 2:
            continue  # all in one system: already a group above (or one fleet)
        ids = [int(r['fid']) for r in rs]
        transit.append({'moving_to': s._system_name(tgt), 'moving_to_id': int(tgt) if tgt.isdigit() else tgt, 'fleet_ids': ids,
                        'fleets': [f"{label(r)} now at {s._system_name(r['sid'])}" for r in rs],
                        'call_on_arrival': 'run_action merge_fleets ' + json.dumps({'fleet_ids': ids})})
    groups.sort(key=lambda g: -len(g['fleet_ids']))
    return {'groups': groups, 'in_transit': transit, 'exempt': exempt}


def mergeable_text(s) -> str:
    m = mergeable_fleets(s)
    if not m['groups'] and not m['in_transit']:
        return ''
    lines = [MERGE_HEADER + ' rule: own fleets in one system with the same class and orders are merged; this line repeats every '
             'prompt until they are merged or exempted']
    for g in m['groups']:
        where = f"{g['system']}({g['system_id']})"
        move = f" moving to {g['moving_to']}({g['moving_to_id']})" if g['moving_to'] else ''
        size = ''
        if g['class'] == 'military':
            size = f" | command size {g['command_size']:.0f} / limit {g['command_limit_est']:.0f} (estimate)"
            if g['left_out']:
                size += f"; all together {g['combined_size_all']:.0f} is over it, left out: {', '.join(g['left_out_labels'][:4])}"
        lines.append(f"  {where} {g['class']} x{len(g['fleet_ids'])}{move}: " + ', '.join(g['fleets'][:6])
                     + f" -> {g['call']}{size} | keep apart: {g['exempt_with']}")
    for t in m['in_transit']:
        lines.append(f"  en route to {t['moving_to']}({t['moving_to_id']}) transport x{len(t['fleet_ids'])}: "
                     + ', '.join(t['fleets'][:6]) + f" -> when all are there: {t['call_on_arrival']}")
    return '\n'.join(lines)
