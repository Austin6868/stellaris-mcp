"""Advisor reminders: what can be upgraded and which leader posts are empty (emperor 2425: "一直要自己权衡该不该升级 还有空的
领袖席位时不时提醒一下 该补就补 自己权衡 / 可以有提醒工具").

Reminders only - the minister decides. Both summaries are one line per category (not one per building) and go into
game_alerts and the per-turn watchlist hook (tools/watchlist.py).

Upgrade summary: game dry-runs (building upgrades, fleet upgrades, starbase upgrades, colony ascension) plus empty slots from
the save. Each category carries the total cost and flags resources whose net income is negative and whose stock the
upgrades would eat (minister 2425: one burst of building upgrades took minerals from 3000 to 600). The dry-runs take a few
seconds, so the hook reuses a cached result for up to UPGRADE_CACHE_DAYS game days (upgrades_cache.json, only kept locally).
"""
from __future__ import annotations

import json
import re

from . import actions_economy, actions_fleets, actions_leaders, actions_planets, actions_reports, actions_war, building_defs
from .actions_core import _as_list_any, _f_float, _leader_pool, action
from .actions_alerts import ROSTER, _days

UPGRADE_CACHE = ROSTER.parent / 'upgrades_cache.json'
UPGRADE_CACHE_DAYS = 30


class _SnapCtx:
    """Action context bound to one snapshot (the hook has no MCP server; never triggers a dump)."""

    def __init__(self, s):
        self._s = s
        from . import config
        self.config = config

    def snapshot(self, max_age_s=None):
        return self._s

    def pipe(self):
        from .pipe import PipeClient
        return PipeClient()


_COST_RX = re.compile(r'([a-z_]+) ([0-9.]+) \(have')


def _costs(msg: str) -> dict:
    """'cost: minerals 640.00 (have 1085.78), exotic_gases 80.00 (have 530.97)' -> {minerals: 640, exotic_gases: 80}."""
    return {k: float(v) for k, v in _COST_RX.findall(str(msg or ''))}


def _add(total: dict, cost: dict, n: float = 1.0) -> None:
    for k, v in cost.items():
        total[k] = total.get(k, 0.0) + v * n


def _affordability(total: dict, st: dict) -> dict:
    """{resource: note} for resources the category would take more than half the stock of, or that already run a deficit."""
    out = {}
    for r, need in total.items():
        have = st['stock'].get(r, 0.0)
        net = st['net'].get(r, 0.0) + st['monthly_trades_effect'].get(r, 0.0)
        if need <= 0:
            continue
        if net < 0 and need >= 0.25 * have:
            out[r] = f'{need:.0f} of {have:.0f} in stock while {r} runs {net:+.0f}/month'
        elif need > have:
            out[r] = f'{need:.0f} needed, {have:.0f} in stock'
        elif need >= 0.5 * have:
            out[r] = f'{need:.0f} = {need / have:.0%} of the {have:.0f} stock'
    return out


def upgrade_summary(ctx, s) -> dict:
    """One row per category: {category, available, blocked, cost_all, eats_stock, detail}."""
    st = actions_economy.economy_state(s)
    rows = []
    # building upgrades (game dry-run per building), grouped by target type
    try:
        bu = actions_planets._list_building_upgrades(ctx).get('upgrades') or []
        by_to, total = {}, {}
        poor = sum(1 for u in bu if not u.get('ok') and str(u.get('detail', '')).startswith('not enough resources'))
        locked = sum(1 for u in bu if u.get('status') == 'locked_by_tech')
        for u in bu:
            if not u.get('ok'):
                continue
            g = by_to.setdefault(u['to'], {'n': 0, 'cost': _costs(u.get('detail'))})
            g['n'] += 1
            _add(total, g['cost'])
        lock_note = f'; {locked} more need a tech first' if locked else ''
        if poor and not by_to:
            rows.append({'category': 'building_upgrades', 'available': 0,
                         'detail': f'{poor} upgrades we have the tech for but cannot pay for now{lock_note}',
                         'tool': 'list_building_upgrades'})
        if by_to:
            parts = [f"{k} x{v['n']} ({', '.join(f'{r} {c:.0f}' for r, c in v['cost'].items())} each)" for k, v in
                     sorted(by_to.items(), key=lambda x: -x[1]['n'])]
            rows.append({'category': 'building_upgrades', 'available': sum(v['n'] for v in by_to.values()), 'cost_all': total,
                         'eats_stock': _affordability(total, st),
                         'detail': '; '.join(parts[:8]) + (f'; {poor} more once affordable' if poor else ''),
                         'tool': 'list_building_upgrades / upgrade_building'})
    except Exception as e:  # noqa: BLE001
        rows.append({'category': 'building_upgrades', 'error': f'{type(e).__name__}: {e}'})
    # fleet upgrades at the capital shipyard (starbase 0)
    try:
        fu = actions_war._list_fleet_upgrades(ctx, 0).get('fleets') or []
        ok = [f['name'] for f in fu if f.get('can_upgrade')]
        if ok:
            rows.append({'category': 'fleet_upgrades', 'available': len(ok), 'detail': ', '.join(ok[:8]),
                         'note': 'alloy cost is charged by the game per ship refit (not shown by the dry-run)',
                         'tool': 'list_fleet_upgrades / upgrade_fleet'})
    except Exception as e:  # noqa: BLE001
        rows.append({'category': 'fleet_upgrades', 'error': f'{type(e).__name__}: {e}'})
    # starbases: level upgrades the game accepts now + empty module / building slots (save)
    try:
        sb = actions_fleets._list_starbase_options(ctx).get('starbases') or []
        ups = [x for x in sb if (x.get('upgrade') or {}).get('ok_now')]
        # Outpost -> starport upgrades only within the starbase capacity (campaign 8, 2227: capacity 6/4 and this line still
        # said 'starbase_level_starport x13').
        cap = actions_fleets.starbase_capacity(ctx.snapshot(300))
        room = int(cap['limit'] - cap['used'] - cap['queued_from_outpost'])
        over_cap = [x for x in ups if x['upgrade'].get('to') == 'starbase_level_starport']
        if len(over_cap) > max(0, room):
            drop = {id(x) for x in over_cap[max(0, room):]}
            ups = [x for x in ups if id(x) not in drop]
        total = {}
        for x in ups:
            _add(total, _costs(x['upgrade'].get('msg')))
        free_m = sum(len(x.get('free_module_slots') or []) for x in sb)
        free_b = sum(len(x.get('free_building_slots') or []) for x in sb)
        if ups or free_m or free_b:
            lv = {}
            for x in ups:
                lv[x['upgrade']['to']] = lv.get(x['upgrade']['to'], 0) + 1
            rows.append({'category': 'starbases', 'available': len(ups), 'cost_all': total, 'eats_stock': _affordability(total, st),
                         'detail': (', '.join(f'{k} x{n}' for k, n in lv.items()) or 'no level upgrade affordable now') +
                                   f'; empty slots: {free_m} module, {free_b} building' +
                                   (f"; starbase capacity {cap['used']:g}/{cap['limit']:g}: no outpost upgrades" if room <= 0 else ''),
                         'tool': 'list_starbase_options / starbase_build'})
    except Exception as e:  # noqa: BLE001
        rows.append({'category': 'starbases', 'error': f'{type(e).__name__}: {e}'})
    # empty zone slots (save only; slots still locked by a tech or by the colony's capital level are not counted)
    try:
        techs = set(_as_list_any(((s.country(None)[1].get('tech_status') or {}).get('technology'))))
        bdefs = building_defs._load(ctx.config.GAME_DIR)['defs']
        empty = []
        for pid, p, _cid, col in actions_economy._plan_colonies(s):
            _, layout = actions_planets._planet_zone_layout(s, pid)
            btypes = actions_reports._colony_building_types(s, col)
            n = sum(1 for d in layout for sl in d['slots'] if sl['zone_type'] is None
                    and not actions_reports._zone_slot_lock(sl['slot_type'], techs, btypes, bdefs))
            if n:
                from .localisation import render
                empty.append(f'{render(p.get("name"))} {n}')
        if empty:
            rows.append({'category': 'empty_zone_slots', 'available': len(empty), 'detail': ', '.join(empty[:10]),
                         'note': 'a zone costs about 1000 minerals', 'tool': 'list_zone_slots / build_zone'})
    except Exception as e:  # noqa: BLE001
        rows.append({'category': 'empty_zone_slots', 'error': f'{type(e).__name__}: {e}'})
    # colony ascension (game check)
    try:
        ca = actions_planets._list_colony_ascension(ctx)
        ok = [p for p in ca.get('planets') or [] if p.get('can_ascend')]
        if ok:
            cost = ok[0].get('unity_cost') or 0
            rows.append({'category': 'colony_ascension', 'available': len(ok), 'cost_all': {'unity': float(cost)},
                         'eats_stock': _affordability({'unity': float(cost)}, st),
                         'detail': f"{', '.join(p['name'] for p in ok[:6])} (next tier {cost} unity, one at a time - cost rises per tier)",
                         'tool': 'list_colony_ascension / ascend_colony'})
    except Exception as e:  # noqa: BLE001
        rows.append({'category': 'colony_ascension', 'error': f'{type(e).__name__}: {e}'})
    return {'date': s.date, 'rows': rows}


def invalidate_upgrade_cache() -> None:
    """Drop the cached upgrade summary after an upgrade order (it was reused for up to 30 game days and kept listing the
    building just upgraded - minister 2240)."""
    try:
        UPGRADE_CACHE.unlink()
    except OSError:
        pass


def cached_upgrade_summary(s, max_days: int = UPGRADE_CACHE_DAYS) -> dict:
    """upgrade_summary for the hook: recomputed at most every max_days game days (a reload / older date recomputes)."""
    try:
        c = json.loads(UPGRADE_CACHE.read_text(encoding='utf-8'))
        age = _days(s.date) - _days(c.get('date'))
        if 0 <= age < max_days:
            return c
    except (OSError, ValueError):
        pass
    out = upgrade_summary(_SnapCtx(s), s)
    UPGRADE_CACHE.parent.mkdir(parents=True, exist_ok=True)
    UPGRADE_CACHE.write_text(json.dumps(out, ensure_ascii=False), encoding='utf-8')
    return out


def leader_vacancies(s) -> dict:
    """Empty leader posts and who in the recruitment pool could fill them (founder species first - emperor: humans only rule)."""
    from .localisation import render
    me = str(s.player_country_id())
    _, c = s.country(me)
    gov = c.get('government') or {}
    mine, pool = _leader_pool(s)
    same = _same_kind_as_founder(s)
    CP = s._section('council_positions') or {}
    CP = CP.get('council_positions', CP)
    seated, on_ship, on_planet = {}, {}, set()
    for lid, l in mine.items():
        cl = l.get('council_location') if isinstance(l.get('council_location'), dict) else {}
        if cl.get('type') == 'council_position':
            seated[str(cl.get('id'))] = lid
        loc = l.get('location') if isinstance(l.get('location'), dict) else {}
        if loc.get('type') == 'ship':
            on_ship[str(loc.get('id'))] = l.get('class')
        elif loc.get('type') == 'planet':
            on_planet.add(str(loc.get('id')))
    out = {}
    council = []
    for pos in _as_list_any(gov.get('council_positions')):
        cp = CP.get(str(pos)) or {}
        if cp.get('leader') is None and str(pos) not in seated:
            council.append({'position_id': int(pos), 'type': cp.get('type')})
    if council:
        out['council'] = council
    F = s._section('fleet') or {}
    no_cmd, no_sci = [], []
    for f in s.fleets_of(me):
        ships = [str(x) for x in _as_list_any((F.get(str(f['fleet_id'])) or {}).get('ships'))]
        classes = {on_ship.get(x) for x in ships}
        if f['class'] == 'shipclass_military' and 'commander' not in classes:
            no_cmd.append((_f_float(f.get('military_power')), f"{f['name']} ({len(ships)} ships, power {_f_float(f.get('military_power')):.0f})"))
        elif f['class'] == 'shipclass_science_ship' and 'scientist' not in classes:
            no_sci.append(f['name'])
    if no_cmd:
        out['fleets_without_commander'] = [x for _, x in sorted(no_cmd, reverse=True)]
    if no_sci:
        out['science_ships_without_scientist'] = no_sci
    big = []
    for pid, p, cid, col in actions_economy._plan_colonies(s):
        # a governor's location id is the COLONY id (minister 2201.02: Felix Billings on Earth = colony 2231369728, planet 3)
        if str(cid) not in on_planet:
            big.append((_f_float(col.get('num_pops')), render(p.get('name')), pid))
    big.sort(reverse=True)
    if big:
        out['planets_without_governor'] = {'count': len(big), 'largest': [f'{n} #{pid} ({pops:.0f} pops)' for pops, n, pid in big[:5]]}  # id: two colonies can share a name (minister 2474)
    lost = [f'{s._leader_name(lid)} #{lid}' for lid, l in mine.items() if actions_leaders.governs_nothing(s, lid, l)]
    if lost:
        out['governors_governing_nothing'] = lost
    idle_env = [s._leader_name(lid) for lid, l in mine.items() if l.get('class') == 'envoy'
                and (not isinstance(l.get('location'), dict) or l['location'].get('type') in (None, 'none')
                     or actions_leaders._stale_first_contact_post(s, l['location']))]
    if idle_env and envoy_has_work(s):
        out['idle_envoys'] = idle_env

    def cost(lvl):
        n = int(_f_float(lvl) or 1) - 1
        return 50 * n * n + 25 * n + 100
    cands = sorted(({'leader_id': int(lid), 'name': s._leader_name(lid), 'class': l.get('class'), 'level': l.get('level'),
                     'species': render(((s._section('species_db') or {}).get(str(l.get('species'))) or {}).get('name')),
                     'founder_species': same(l.get('species')), 'unity_cost': cost(l.get('level'))}
                    for lid, l in pool.items()), key=lambda x: (not x['founder_species'], x['class'] or '', -_f_float(x['level'])))
    # A founder-species official in the pool while a council seat or a governorship is empty (minister 2459: an empty post
    # and a recruitable human official sat side by side in two separate lines for months)
    if out.get('council') or out.get('planets_without_governor'):
        offs = [x for x in cands if x['founder_species'] and x['class'] == 'official']
        if offs:
            out['founder_official_recruitable'] = max(offs, key=lambda x: (_f_float(x['level']), -x['unity_cost']))
    if cands and out:
        out['pool'] = cands[:8]
    return out


def _same_kind_as_founder(s):
    """Predicate species_id -> bool: same species name as the founder species. Pool leaders are often of a sub-species with
    another ID (2425: pool officials 'Human' had species 704643074, founder_species_ref differs)."""
    from .localisation import render
    sdb = s._section('species_db') or {}
    founder = str(s.country(None)[1].get('founder_species_ref'))
    fname = render((sdb.get(founder) or {}).get('name'))

    def ok(sp) -> bool:
        return str(sp) == founder or (fname is not None and render((sdb.get(str(sp)) or {}).get('name')) == fname)
    return ok


def upgrade_lines(summary: dict) -> list:
    out = []
    for r in summary.get('rows') or []:
        if r.get('error'):
            out.append(f"{r['category']}: check failed ({r['error']})")
            continue
        line = f"{r['category']}: {r.get('available')} - {r.get('detail')}"
        if r.get('cost_all'):
            line += ' | all: ' + ', '.join(f'{k} {v:.0f}' for k, v in r['cost_all'].items())
        if r.get('eats_stock'):
            line += ' | WATCH: ' + '; '.join(r['eats_stock'].values())
        out.append(line + f" [{r.get('tool')}]")
    return out



def envoy_has_work(s) -> bool:
    """True when an envoy could be sent anywhere: a contacted regular empire (improve / harm / spy network) or a first
    contact of ours in progress. Campaign 8 (2200-2206): the only contact was pirates, yet 'idle envoys' was listed every turn."""
    me = str(s.player_country_id())
    C = s._section('country') or {}
    rel = ((C.get(me) or {}).get('relations_manager') or {}).get('relation')
    for r in _as_list_any(rel):
        if isinstance(r, dict) and r.get('contact') == 'yes' and (C.get(str(r.get('country'))) or {}).get('type') == 'default':
            return True
    for fc in ((s._section('first_contacts') or {}).get('contacts') or {}).values():
        if isinstance(fc, dict) and str(fc.get('owner')) == me and fc.get('status') == 'in_progress':
            return True
    return False

def vacancy_lines(v: dict) -> list:
    out = []
    if v.get('council'):
        out.append('council seats empty: ' + ', '.join(str(x['type']) for x in v['council']) + ' [list_council / assign_council]')
    if v.get('fleets_without_commander'):
        out.append('fleets without commander: ' + ', '.join(v['fleets_without_commander'][:8]) + ' [assign_leader {leader_id, fleet_id}]')
    if v.get('science_ships_without_scientist'):
        out.append('science ships without scientist: ' + ', '.join(v['science_ships_without_scientist'][:8]))
    if v.get('planets_without_governor'):
        g = v['planets_without_governor']
        out.append(f"planets without governor: {g['count']} (largest {', '.join(g['largest'])}) [assign_leader {{leader_id, planet_id}}]")
    if v.get('governors_governing_nothing'):
        out.append('governors whose post is no colony of ours (they govern nothing): ' + ', '.join(v['governors_governing_nothing'])
                   + ' [assign_leader {leader_id, planet_id} again]')
    if v.get('idle_envoys'):
        out.append('idle envoys: ' + ', '.join(v['idle_envoys']) + ' [assign_envoy]')
    if v.get('founder_official_recruitable'):
        o = v['founder_official_recruitable']
        posts = ' / '.join(x for x, k in (('council seat', 'council'), ('governorship', 'planets_without_governor')) if v.get(k))
        out.append(f"founder-species official recruitable for the empty {posts}: {o['name']} #{o['leader_id']} L{o['level']} "
                   f"{o['species']}, {o['unity_cost']} unity [recruit_leader {{leader_id: {o['leader_id']}}}, then assign]")
    if v.get('pool'):
        out.append('recruitable (founder species first): ' + ', '.join(
            f"{p['name']} {p['class']} L{p['level']} {p['species']} {p['unity_cost']} unity" for p in v['pool'][:5]) + ' [recruit_leader]')
    return out


_POPS_RE = re.compile(r' \(\d+ pops\)')


def stable_governor_line(v: dict) -> dict:
    """Per-prompt hook only (minister 2466/2467: 'planets without governor: 11 (largest New Jamestown #320 (6892 pops) ...)'
    came back on every prompt while the pool held no founder-species official: the pop figures change with every snapshot, so
    the watchlist never saw the line as unchanged). With no founder official recruitable the pop figures are dropped, so the
    watchlist's per-session dedupe rolls the line into 'not repeated' until the count, the planets or the pool change.
    The leader_vacancies action keeps the figures."""
    g = v.get('planets_without_governor')
    if not g or v.get('founder_official_recruitable'):
        return v
    return {**v, 'planets_without_governor': {**g, 'largest': [_POPS_RE.sub('', x) for x in g.get('largest') or []]}}


def hook_text(s) -> str:
    """Section for the per-turn watchlist hook."""
    lines = []
    try:
        lines += [' ' + x for x in upgrade_lines(cached_upgrade_summary(s))]
    except Exception as e:  # noqa: BLE001
        lines.append(f' upgrade check failed: {type(e).__name__}: {e}')
    up = len(lines)
    try:
        lines += [' ' + x for x in vacancy_lines(stable_governor_line(leader_vacancies(s)))]
    except Exception as e:  # noqa: BLE001
        lines.append(f' leader check failed: {type(e).__name__}: {e}')
    head = []
    if up:
        head = ['【可以升级的（只提醒，自己权衡；WATCH = 会吃掉亏损资源的库存）】'] + lines[:up]
    if lines[up:]:
        head += ['【领袖空缺（只提醒）】'] + lines[up:]
    try:
        sl = stability_lines(stability_rows(s))
        if sl:
            head += ['【稳定度（低于 40，!! = 跌破 25 或连续下滑）】'] + [' ' + x for x in sl]
    except Exception as e:  # noqa: BLE001
        head.append(f' stability check failed: {type(e).__name__}: {e}')
    return '\n'.join(head)


@action('upgrade_report', '可以升级的（只读，一类一行）：建筑升级（按目标类型计数 + 单价）、舰队升级、恒星基地升级 / 空槽、空区域槽、殖民地飞升；'
        '每类带全部做完的总花费，WATCH 标出会吃掉亏损资源库存的（只提醒，决定自己做）。结果缓存进 upgrades_cache.json（只记在本地文件，给每轮提醒钩子用）',
        params={'max_age_s': '快照最大陈旧秒数，默认 120'})
def _upgrade_report(ctx, max_age_s: float = 120) -> dict:
    s = ctx.snapshot(max_age_s)
    out = upgrade_summary(ctx, s)
    UPGRADE_CACHE.parent.mkdir(parents=True, exist_ok=True)
    UPGRADE_CACHE.write_text(json.dumps(out, ensure_ascii=False), encoding='utf-8')
    out['lines'] = upgrade_lines(out)
    return out


@action('leader_vacancies', '领袖空缺（只读）：议会空席、没有指挥官的军事舰队、没有科学家的科学船、没有总督的星球（按人口列最大的）、闲置使节，'
        '以及领袖池里能补的人选（创始物种优先，带招募凝聚力）',
        params={'max_age_s': '快照最大陈旧秒数，默认 120'})
def _leader_vacancies(ctx, max_age_s: float = 120) -> dict:
    s = ctx.snapshot(max_age_s)
    v = leader_vacancies(s)
    return {'snapshot_date': s.date, **v, 'lines': vacancy_lines(v)}


# ---------------- Stability (emperor 2425: "有些星球不大稳定，有没有提醒工具") ----------------
STABILITY_HISTORY = ROSTER.parent / 'stability_history.json'
STABILITY_LIST_BELOW = 40.0
STABILITY_CRITICAL = 25.0
_STAB_BUILDINGS: set = set()


def _stability_buildings() -> set:
    """Building keys that help stability: everything in 07_amenity_buildings.txt (entertainers / amenities / housing), the precinct
    house (enforcers vs crime), and government buildings carrying planet_stability_add. Other files only add stability inside
    conditional triggered_planet_modifier blocks (robot assembly plant with synth_safe_updates), so they are left out."""
    if _STAB_BUILDINGS:
        return _STAB_BUILDINGS
    from . import config
    for f in sorted((config.GAME_DIR / 'common' / 'buildings').glob('*.txt')):
        txt = f.read_text(encoding='utf-8-sig', errors='replace')
        heads = list(re.finditer(r'^(building_\w+)\s*=\s*\{', txt, re.M))
        for i, m in enumerate(heads):
            body = txt[m.end():heads[i + 1].start() if i + 1 < len(heads) else len(txt)]
            if 'amenity' in f.name or m.group(1) == 'building_precinct_house' or ('government' in f.name and 'planet_stability_add' in body):
                _STAB_BUILDINGS.add(m.group(1))
    return _STAB_BUILDINGS


def _empire_happiness_modifiers(s) -> list:
    """Country timed modifiers that change pop happiness / stability, from common/static_modifiers: ['humiliated: pop_happiness
    -0.1 (2586 days left)']."""
    idx = actions_reports._modifier_index()
    by_key = {}
    for mod in ('pop_happiness', 'planet_stability_add'):
        for cat, key, val in idx.get(mod, []):
            if cat == 'static_modifiers':
                by_key.setdefault(key, []).append(f'{mod} {val}')
    _, c = s.country(None)
    out = []
    for it in _as_list_any((c.get('timed_modifier') or {}).get('items')):
        if isinstance(it, dict) and it.get('modifier') in by_key:
            out.append(f"{it['modifier']}: {', '.join(by_key[it['modifier']])} ({it.get('days')} days left)")
    return out


def _stability_trend(s, now: dict) -> dict:
    """Keep stability per colony over time (stability_history.json, last 6 records >= 25 days apart; a reload restarts it).
    Returns {colony_id: {'change': since the previous record, 'from': date, 'falling_twice': bool}}."""
    try:
        h = json.loads(STABILITY_HISTORY.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        h = {}
    if _days(s.date) < _days(h.get('_date')):
        h = {}
    out = {}
    for cid, v in now.items():
        rec = h.setdefault(cid, [])
        if rec and _days(s.date) - _days(rec[-1][0]) < 25:
            base = rec[:-1]  # same month: compare with the record before
        else:
            base = rec
        if base:
            out[cid] = {'change': round(v - base[-1][1], 1), 'from': base[-1][0],
                        # 2426.08: drifts of -0.1 marked Thinis / Unity critical; a fall must be at least 0.5 each time
                        'falling_twice': len(base) >= 2 and v <= base[-1][1] - 0.5 and base[-1][1] <= base[-2][1] - 0.5}
        if rec and _days(s.date) - _days(rec[-1][0]) < 25:
            rec[-1] = [s.date, v]
        else:
            rec.append([s.date, v])
        del rec[:-6]
    h['_date'] = s.date
    STABILITY_HISTORY.parent.mkdir(parents=True, exist_ok=True)
    STABILITY_HISTORY.write_text(json.dumps(h), encoding='utf-8')
    return out


def stability_rows(s) -> dict:
    """Colonies below STABILITY_LIST_BELOW, lowest first, with causes the save shows. No game calls (fast; used by the hook)."""
    from .localisation import render
    mine, pool = _leader_pool(s)
    governors = {}
    for lid, l in mine.items():
        loc = l.get('location') if isinstance(l.get('location'), dict) else {}
        if loc.get('type') == 'planet':
            governors[str(loc.get('id'))] = s._leader_name(lid)
    revolts = {}
    for v in ((s._section('situations') or {}).get('situations') or {}).values():
        tgt = v.get('target') if isinstance(v, dict) else None
        if isinstance(tgt, dict) and tgt.get('type') == 'planet' and str(v.get('country')) == str(s.player_country_id()):
            revolts[str(tgt.get('id'))] = f"{v.get('type')} progress {_f_float(v.get('progress')):.0f} (+{_f_float(v.get('last_month_progress')):.1f}/month, approach {v.get('approach')})"
    cols = list(actions_economy._plan_colonies(s))
    trend = _stability_trend(s, {cid: round(_f_float(col.get('stability')), 1) for _pid, _p, cid, col in cols})
    rows = []
    for pid, p, cid, col in cols:
        stab = _f_float(col.get('stability'))
        if stab >= STABILITY_LIST_BELOW:
            continue
        causes = []
        am = _f_float(col.get('free_amenities'))
        if am < 0:
            causes.append(f"amenities short {-am:.0f} ({_f_float(col.get('amenities')):.0f} vs {_f_float(col.get('amenities_usage')):.0f} used)")
        civ = _f_float(col.get('civilian'))
        if civ >= 100:
            causes.append(f'{civ:.0f} unemployed')
        fh = _f_float(col.get('free_housing'))
        if fh < 0:
            causes.append(f'housing short {-fh:.0f}')
        crime = _f_float(col.get('crime'))
        if crime >= 20:
            causes.append(f'crime {crime:.0f}')
        if str(cid) not in governors:
            causes.append('no governor')
        if str(pid) in revolts:
            causes.append('situation: ' + revolts[str(pid)])
        t = trend.get(cid) or {}
        rows.append({'planet_id': pid, 'planet': render(p.get('name')), 'stability': round(stab, 1), 'pops': round(_f_float(col.get('num_pops'))),
                     'change': t.get('change'), 'since': t.get('from'), 'falling_twice': t.get('falling_twice', False),
                     'critical': stab < STABILITY_CRITICAL or bool(t.get('falling_twice')), 'causes': causes,
                     'governor': governors.get(str(cid))})  # location id = colony id
    rows.sort(key=lambda r: r['stability'])
    same = _same_kind_as_founder(s)
    officials = [{'leader_id': int(lid), 'name': s._leader_name(lid), 'level': l.get('level')}
                 for lid, l in pool.items() if l.get('class') == 'official' and same(l.get('species'))]
    return {'date': s.date, 'planets': rows, 'empire_modifiers': _empire_happiness_modifiers(s), 'human_officials_in_pool': officials}


def stability_lines(d: dict) -> list:
    out = []
    if d.get('empire_modifiers'):
        out.append('empire-wide: ' + '; '.join(d['empire_modifiers']))
    for r in d.get('planets') or []:
        ch = f" ({r['change']:+.1f} since {r['since']})" if r.get('change') is not None else ''
        mark = '!! ' if r['critical'] else ''
        out.append(f"{mark}{r['planet']}({r['planet_id']}) {r['stability']:.0f}{ch}: " + ('; '.join(r['causes']) or 'no cause visible in the save'))
    if d.get('planets') and d.get('human_officials_in_pool'):
        out.append('human officials in the pool (governor candidates): ' +
                   ', '.join(f"{o['name']} L{o['level']}" for o in d['human_officials_in_pool'][:4]) + ' [recruit_leader + assign_leader {planet_id}]')
    if d.get('planets'):
        out.append('fixes per planet (buildings, cost, affordable now): run_action stability_report')
    return out


@action('stability_report', '稳定度（只读）：稳定度低于 40 的星球从低到高，带上次以来的变化、看得到的原因（宜居度缺口、失业、住房、犯罪、'
        '有无总督、叛乱局势）、全国性的幸福度修正（受辱等），以及每颗能建的稳定度建筑（治安所、全息剧院 / 娱乐类……游戏逐个校验，带花费、付不付得起）'
        '和领袖池里的人类官员（补总督）。跌破 25 或连续两次下滑标 critical。历史存在 stability_history.json（只记在本地文件）',
        params={'max_age_s': '快照最大陈旧秒数，默认 120', 'fixes_for': '给最低的几颗星查建筑选项（每颗约 1.6 秒），默认 6'})
def _stability_report(ctx, max_age_s: float = 120, fixes_for: int = 6) -> dict:
    s = ctx.snapshot(max_age_s)
    d = stability_rows(s)
    keys = _stability_buildings()
    for r in d['planets'][:max(0, int(fixes_for))]:
        try:
            bo = actions_planets._list_build_options(ctx, planet_id=r['planet_id']).get('buildings') or []
        except Exception as e:  # noqa: BLE001
            r['fixes'] = f'(check failed: {e})'
            continue
        seen = {}
        for b in bo:
            if b.get('building') in keys and b['building'] not in seen:
                seen[b['building']] = {'building': b['building'], 'zone_id': b.get('zone_id'), 'status': b.get('status'),
                                       'cost': _costs(b.get('detail')), 'affordable_now': b.get('status') == 'ok'}
        r['fixes'] = list(seen.values())
    d['lines'] = stability_lines(d)
    d['note'] = ('build: run_action build {kind: building, planet_id, zone_id, type}; governor: recruit_leader then assign_leader '
                 '{leader_id, planet_id}; other levers: edicts / policies / council agenda (list_edicts, list_agendas), resettle_pops for '
                 'unemployed, set_job_limit back up where we capped jobs')
    return d
