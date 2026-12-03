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

from . import actions_economy, actions_fleets, actions_planets, actions_reports, actions_war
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
        for u in bu:
            if not u.get('ok'):
                continue
            g = by_to.setdefault(u['to'], {'n': 0, 'cost': _costs(u.get('detail'))})
            g['n'] += 1
            _add(total, g['cost'])
        if poor and not by_to:
            rows.append({'category': 'building_upgrades', 'available': 0,
                         'detail': f'{poor} upgrades the game allows but we cannot pay for now', 'tool': 'list_building_upgrades'})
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
                                   f'; empty slots: {free_m} module, {free_b} building',
                         'tool': 'list_starbase_options / starbase_build'})
    except Exception as e:  # noqa: BLE001
        rows.append({'category': 'starbases', 'error': f'{type(e).__name__}: {e}'})
    # empty zone slots (save only; slots whose unlock tech we lack are not counted)
    try:
        techs = set(_as_list_any(((s.country(None)[1].get('tech_status') or {}).get('technology'))))
        need = actions_reports._zone_slot_techs()
        empty = []
        for pid, p, _cid, _col in actions_economy._plan_colonies(s):
            _, layout = actions_planets._planet_zone_layout(s, pid)
            n = sum(1 for d in layout for sl in d['slots'] if sl['zone_type'] is None and set(need.get(sl['slot_type']) or []) <= techs)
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
    founder = str(c.get('founder_species_ref'))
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
    for pid, p, _cid, col in actions_economy._plan_colonies(s):
        if str(pid) not in on_planet:
            big.append((_f_float(col.get('num_pops')), render(p.get('name')), pid))
    big.sort(reverse=True)
    if big:
        out['planets_without_governor'] = {'count': len(big), 'largest': [f'{n} ({pops:.0f} pops)' for pops, n, _ in big[:5]]}
    idle_env = [s._leader_name(lid) for lid, l in mine.items() if l.get('class') == 'envoy'
                and (not isinstance(l.get('location'), dict) or l['location'].get('type') in (None, 'none'))]
    if idle_env:
        out['idle_envoys'] = idle_env

    def cost(lvl):
        n = int(_f_float(lvl) or 1) - 1
        return 50 * n * n + 25 * n + 100
    cands = sorted(({'leader_id': int(lid), 'name': s._leader_name(lid), 'class': l.get('class'), 'level': l.get('level'),
                     'species': render(((s._section('species_db') or {}).get(str(l.get('species'))) or {}).get('name')),
                     'founder_species': str(l.get('species')) == founder, 'unity_cost': cost(l.get('level'))}
                    for lid, l in pool.items()), key=lambda x: (not x['founder_species'], x['class'] or '', -_f_float(x['level'])))
    if cands and out:
        out['pool'] = cands[:8]
    return out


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
    if v.get('idle_envoys'):
        out.append('idle envoys: ' + ', '.join(v['idle_envoys']) + ' [assign_envoy]')
    if v.get('pool'):
        out.append('recruitable (founder species first): ' + ', '.join(
            f"{p['name']} {p['class']} L{p['level']} {p['species']} {p['unity_cost']} unity" for p in v['pool'][:5]) + ' [recruit_leader]')
    return out


def hook_text(s) -> str:
    """Section for the per-turn watchlist hook."""
    lines = []
    try:
        lines += [' ' + x for x in upgrade_lines(cached_upgrade_summary(s))]
    except Exception as e:  # noqa: BLE001
        lines.append(f' upgrade check failed: {type(e).__name__}: {e}')
    up = len(lines)
    try:
        lines += [' ' + x for x in vacancy_lines(leader_vacancies(s))]
    except Exception as e:  # noqa: BLE001
        lines.append(f' leader check failed: {type(e).__name__}: {e}')
    if not lines:
        return ''
    head = []
    if up:
        head = ['【可以升级的（只提醒，自己权衡；WATCH = 会吃掉亏损资源的库存）】'] + lines[:up]
    if lines[up:]:
        head += ['【领袖空缺（只提醒）】'] + lines[up:]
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
