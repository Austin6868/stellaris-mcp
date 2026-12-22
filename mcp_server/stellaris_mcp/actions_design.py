"""Ship design choices and refit logistics (read-only).

Minister 2392 (campaign 9): our energy weapons do x0.28 against shields, the Othari fleet is 60% shields, and
combat_assessment saw no decision in 600 days. There was no way to see which weapons our techs allow and how they rank against
a target, nor how far each shipyard is from the front (refitting at Sol was 478-663 days away).

Game files (4.6.2, checked):
- component templates: prerequisites = { tech_... } (every one needed), upgrades_to = the next tier, tags *_slot = slot size.
  Templates without prerequisites are monster / event / starbase parts and are left out.
- common/policies/06_policies_fleets_and_starbases.txt: weapon_preference (weapon_preference_energy / _kinetic / _explosive /
  _strike_craft) and defense_preference (shields_preference / balanced_defenses / armor_preference). Every option sets the AI
  designer's ratios (set_ai_armor_ratio ...) and runs refresh_auto_generated_ship_designs = yes, so auto-generated designs
  follow it; then list_fleet_upgrades / upgrade_fleet refit to them.
- potential = { from = { ... } } is the empire check of a part (the designer hides it otherwise): 473 parts need
  country_uses_bio_ships (scripted trigger: uses_ship_category = bio_ship, i.e. bio_ship in the ship_kinds of the country's
  graphical_culture, common/graphical_culture), 32 need is_galvanic_empire (a *galvanic_symbiosis civic), 1 has_origin.
  The other potential keys (is_arkship_ship, ship_uses_*, is_ship_size ...) pick the hull, not the empire.
- A custom (hand-made) design needs the ship designer's command (docs/command_catalog.md: commands_designers.cpp,
  DESIGN_ALREADY_EXISTS / CANT_MAKE_CHANGES_AUTO_GEN). Not recorded yet: TODO(RE).
"""
from __future__ import annotations

from statistics import median

from . import actions_combat
from .actions_core import _as_list_any, _f_float, _system_owners, action
from .actions_government import _CountryTriggers

_SLOT_TAGS = {'s_slot': 'S', 'm_slot': 'M', 'l_slot': 'L', 'x_slot': 'X', 't_slot': 'T', 'g_slot': 'G', 'p_slot': 'P'}
WEAPON_POLICY = {'energy': 'weapon_preference_energy', 'kinetic': 'weapon_preference_kinetic',
                 'explosive': 'weapon_preference_explosive', 'strike_craft': 'weapon_preference_strike_craft'}
CUSTOM_DESIGNS = ('custom designs: TODO(RE) - the ship designer command (commands_designers.cpp) is not recorded yet; '
                  'switch the fleet policies so the game re-issues its auto-generated designs')


def weapon_vs_mix(row: dict, mix: dict) -> float:
    """Damage multiplier of a weapon against a target whose hit points are `mix` (shields / armor / hull, any scale).
    Layers go shields -> armor -> hull; while a layer stands, the penetrating share hits the next one. Estimate: the
    damage needed is the sum of each layer's hit points over the rate it is removed at."""
    sh, ar, hu = (max(0.0, _f_float(mix.get(k))) for k in ('shields', 'armor', 'hull'))
    total = sh + ar + hu
    if total <= 0:
        return 0.0
    mh = row.get('hull_damage', 1)
    pa = min(1.0, row.get('armor_penetration', 0))
    ma = (1 - pa) * row.get('armor_damage', 1) + pa * mh
    ps = min(1.0, row.get('shield_penetration', 0))
    ms = (1 - ps) * row.get('shield_damage', 1) + ps * (ma if ar > 0 else mh)
    need = 0.0
    for hp, m in ((sh, ms), (ar, ma), (hu, mh)):
        if hp > 0:
            if m <= 0:
                return 0.0
            need += hp / m
    return round(total / need, 3)


def slot_of(key: str) -> str | None:
    for t in (actions_combat.components().get(key) or {}).get('tags') or []:
        if t in _SLOT_TAGS:
            return _SLOT_TAGS[t]
    return None


def available_components(techs: set) -> set:
    """Components our researched techs allow (every prerequisite researched; templates without any are left out)."""
    out = set()
    for k, c in actions_combat.components().items():
        pre = c.get('prerequisites') or []
        if pre and all(t in techs for t in pre):
            out.add(k)
    return out


def culture_ship_kinds() -> dict:
    """graphical culture -> ship kinds (common/graphical_culture)."""
    C = actions_combat._CACHE
    if 'culture_ship_kinds' not in C:
        out = {}
        for k, b in actions_combat._game_file_blocks('graphical_culture'):
            sk = b.get('ship_kinds')
            out[k] = [str(x) for x in (sk.keys() if isinstance(sk, dict) else _as_list_any(sk))]
        C['culture_ship_kinds'] = out
    return C['culture_ship_kinds']


class _PartTriggers(_CountryTriggers):
    def __init__(self, s):
        super().__init__(s)
        self.culture = str(self.c.get('graphical_culture') or '')

    def atom(self, k, v):
        yes = str(v) == 'yes'
        k0 = k.rstrip('?')
        if k0 == 'country_uses_bio_ships':
            kinds = culture_ship_kinds().get(self.culture)
            return None if kinds is None else (('bio_ship' in kinds) == yes)
        if k0 == 'is_galvanic_empire':
            return any('galvanic_symbiosis' in str(x) for x in self.civics) == yes
        return super().atom(k, v)


def part_allowed(potential, trig) -> bool | None:
    """The empire part of a component's potential: its from = { ... } blocks (True / False / None = not understood)."""
    out = True
    for blk in (potential if isinstance(potential, list) else [potential]):
        if not isinstance(blk, dict):
            continue
        for f in _as_list_any(blk.get('from')):
            r = trig.block(f) if isinstance(f, dict) else None
            if r is False:
                return False
            if r is None:
                out = None
    return out


def usable_components(s, keys: set, unchecked: set | None = None) -> set:
    """Drop the parts the designer hides from our empire (potential from = {...} false). Parts whose check is not
    understood stay and go into `unchecked`."""
    trig = _PartTriggers(s)
    C = actions_combat.components()
    out = set()
    for k in keys:
        r = part_allowed((C.get(k) or {}).get('potential'), trig)
        if r is False:
            continue
        if r is None and unchecked is not None:
            unchecked.add(k)
        out.add(k)
    return out


def top_tier(keys: set) -> set:
    """Drop the components whose upgrade is also available."""
    C = actions_combat.components()
    return {k for k in keys if (C.get(k) or {}).get('upgrades_to') not in keys}


def path_length(s, systems: list) -> float | None:
    """Sum of the hyperlane lengths along consecutive systems; None when two of them are not linked."""
    G = s._section('galactic_object') or {}
    total = 0.0
    for a, b in zip(systems, systems[1:]):
        lane = next((h for h in _as_list_any((G.get(str(a)) or {}).get('hyperlane'))
                     if isinstance(h, dict) and str(h.get('to')) == str(b)), None)
        if lane is None:
            return None
        total += _f_float(lane.get('length'))
    return total


def days_per_length(s) -> dict:
    """fleet id -> days per hyperlane length unit, from each moving fleet of ours (game path date vs the lanes left on its
    path). Includes wind-up and in-system travel, so it is an estimate."""
    return {f: r for f, (r, _j) in _journeys(s).items()}


def _journeys(s, stalled: dict | None = None, skipped: dict | None = None) -> dict:
    """fleet id -> (days per length unit, jumps of the journey it was measured on). A fleet whose move has stalled
    (gamestate.move_stall) is no sample: minister 2408.04, two stuck fleets made every days_est ~100x too slow; they go
    into `stalled` {fid: why} when given. Partial stored paths and implausible rates go into `skipped` {fid: why}."""
    from . import actions_war
    from .gamestate import _days_until, fleet_arrival, move_stall
    me = str(s.player_country_id())
    _, c = s.country(me)
    F = s._section('fleet') or {}
    out = {}
    for x in _as_list_any((c.get('fleets_manager') or {}).get('owned_fleets')):
        fid = str(x.get('fleet')) if isinstance(x, dict) else None
        mm = (F.get(fid) or {}).get('movement_manager')
        if not fid or not fleet_arrival(s.date, mm):
            continue
        st = move_stall(s, fid)
        if st:
            if stalled is not None:
                stalled[fid] = st['why']
            continue
        r = actions_war._fleet_route(s, fid)
        length = path_length(s, r['path_systems'])
        days = _days_until(s.date, r['eta'])
        if not (length and days):
            continue
        # Minister 2409.11: days_est ~10x too slow. The game may store only the first chunk of a long path, so the lanes
        # summed here can be a fraction of the trip path.date counts to: no sample unless the path reaches the target.
        if r['path_systems'][-1:] != [r['target']]:
            if skipped is not None:
                skipped[fid] = 'stored path stops short of the target (the game keeps a long path in chunks)'
            continue
        if not plausible_rate(days / length):
            if skipped is not None:
                skipped[fid] = f'implausible: {days} days for {round(length)} lane length ({len(r["path_systems"]) - 1} jumps)'
            continue
        out[fid] = (days / length, len(r['path_systems']) - 1)
    return out


# Sanity bound for a measured rate. Healthy journeys in campaign 9's autosaves 2410.07 / 2411.07 measured 1.6-1.8 days per
# lane length unit (lanes 10-63, median 28); gamestate.move_stall only calls a fleet stalled above 10 and with >= 120 days
# left, so a slow-but-not-stalled sample could still slip in. The calibration stored on 2408.11 (two stuck fleets, before
# move_stall existed) said 65.8 and made days_est ~1800 days per jump (minister 2409.11).
MAX_DAYS_PER_LENGTH = 4.0


def plausible_rate(days_per_length) -> bool:
    try:
        return 0 < float(days_per_length) <= MAX_DAYS_PER_LENGTH
    except (TypeError, ValueError):
        return False


def _calibration_path():
    import os
    import tempfile
    from pathlib import Path
    return Path(os.environ.get('LOCALAPPDATA') or tempfile.gettempdir()) / 'stellaris_mcp' / 'fleet_speed_calibration.json'


def _fleet_speed(s, fid) -> float | None:
    """Slowest ship's speed in the save (the fleet moves at it); None when the save gives none."""
    SH = s._section('ships') or {}
    sp = [_f_float((SH.get(str(x)) or {}).get('speed')) for x in _as_list_any(((s._section('fleet') or {}).get(str(fid)) or {}).get('ships'))]
    sp = [v for v in sp if v > 0]
    return min(sp) if sp else None


def _calibration(s, rates: dict) -> dict | None:
    """Days per length unit measured now (rates non-empty: also stored locally) or the last stored measurement (minister
    2394.06: days_est was null while our only moving fleet sat in a battle). k = days x speed / length, so a slower fleet
    gets more days."""
    import json
    f = _calibration_path()
    if rates:
        ks = [r * sp for fid, r in rates.items() if (sp := _fleet_speed(s, fid))]
        cal = {'date': s.date, 'days_per_length_median': median(rates.values()), 'n': len(rates),
               'days_speed_per_length_median': median(ks) if ks else None}
        try:
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps(cal), encoding='utf-8')
        except OSError:
            pass
        return cal
    try:
        cal = json.loads(f.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    # a measurement stored before the plausibility check (2408.11: 65.8 days per unit) is no calibration
    return cal if isinstance(cal, dict) and plausible_rate(cal.get('days_per_length_median')) else None


def travel_calibration(s) -> dict:
    """Days-per-length measurements for route_estimate: our moving fleets now, else the stored calibration."""
    stalled, skipped = {}, {}
    trips = _journeys(s, stalled, skipped)
    rates = {f: r for f, (r, _j) in trips.items()}
    return {'trips': trips, 'rates': rates, 'med': median(rates.values()) if rates else None, 'stalled': stalled,
            'skipped': skipped,
            'short': {f for f, (_r, j) in trips.items() if j <= 2},
            'cal': _calibration(s, rates)}  # stores the current one; read back when no fleet of ours is moving


def route_estimate(s, f, path: list, tc: dict) -> dict:
    """{jumps, length, days_est, days_basis} for fleet f along path (systems), using travel_calibration's tc."""
    trips, rates, med, short, cal = tc['trips'], tc['rates'], tc['med'], tc['short'], tc['cal']
    length = path_length(s, path)
    row = {'jumps': len(path) - 1, 'length': round(length, 1) if length is not None else None}
    if length is not None and f in rates:
        row.update(days_est=round(length * rates[f]), days_basis="this fleet's current journey")
        if f in short:
            row['days_basis'] += (f' - rough: measured on a {trips[f][1]}-jump trip, where wind-up weighs heavily, so long '
                                  'routes come out too slow; move_fleet gives the game ETA')
    elif length is not None and med is not None:
        row.update(days_est=round(length * med), days_basis=f'median of our {len(rates)} moving fleet(s)')
        if rates and all(f2 in short for f2 in rates):
            row['days_basis'] += ' - rough: every calibrating trip is 1-2 jumps (wind-up weighs heavily)'
    elif length is not None and cal and cal.get('days_speed_per_length_median') and _fleet_speed(s, f):
        row.update(days_est=round(length * cal['days_speed_per_length_median'] / _fleet_speed(s, f)),
                   days_basis=f"no fleet of ours is moving now: scaled by this fleet's speed from {cal.get('n')} "
                              f"fleet(s) measured on {cal.get('date')} - rough")
    elif length is not None and cal and cal.get('days_per_length_median'):
        row.update(days_est=round(length * cal['days_per_length_median']),
                   days_basis=f"no fleet of ours is moving now: median of {cal.get('n')} fleet(s) measured on "
                              f"{cal.get('date')}, not scaled by speed - rough")
    else:
        why = ('no usable measurement: ' + '; '.join(f'fleet {k} {v}' for k, v in tc['skipped'].items())
               if tc.get('skipped') else 'no fleet of ours is moving and no plausible earlier measurement')
        row.update(days_est=None, days_basis=why + ' - no calibration; move_fleet gives the game ETA')
    if f in (tc.get('stalled') or {}):
        row['move_stalled'] = tc['stalled'][f] + ' - re-issue the move (move_fleet), the days here assume it moves'
    return row


def stalled_note(tc: dict) -> dict | None:
    """{fleet id: why} of our fleets whose move order stalled (left out of the days calibration), for an action's answer."""
    return {int(k): v for k, v in (tc.get('stalled') or {}).items()} or None


def _our_techs(c: dict) -> set:
    return {str(t) for t in _as_list_any((c.get('tech_status') or {}).get('technology'))}


def _target_mix(s, enemy_fleet_id, shields_pct, armor_pct, hull_pct) -> tuple:
    """(mix, source, enemy weapon types or None)."""
    if enemy_fleet_id is not None:
        fid = str(int(enemy_fleet_id))
        owner = actions_combat._fleet_owner(s, fid)
        if owner is None:
            raise ValueError(f'fleet {fid} is unknown')
        if actions_combat._combat_fleet_system(s, fid) not in actions_combat._vision(s):
            raise ValueError(f'fleet {fid} is not in our vision: its hit points are unknown (give shields_pct / armor_pct / hull_pct)')
        ok, why = actions_combat._can_see_details(s, owner)
        if not ok:
            raise ValueError(f'fleet {fid}: composition unknown ({why}); give shields_pct / armor_pct / hull_pct')
        g = actions_combat.group_profile(s, actions_combat._fleet_ships(s, fid), fid)
        mix = {'shields': g['shields_max'], 'armor': g['armor_max'], 'hull': g['hull_max']}
        return mix, f'enemy fleet {fid} max hit points ({why})', {k: v['count'] for k, v in g['weapons_by_type'].items()}
    if any(v is not None for v in (shields_pct, armor_pct, hull_pct)):
        mix = {'shields': _f_float(shields_pct), 'armor': _f_float(armor_pct), 'hull': _f_float(hull_pct)}
        return mix, 'given numbers', None
    return {'shields': 1.0, 'armor': 1.0, 'hull': 1.0}, 'no target given: equal thirds', None


def _defense_advice(enemy_types: dict | None) -> tuple:
    """(recommended defense_preference option or None, reason)."""
    if not enemy_types:
        return None, ('enemy weapons unknown: shields stop energy weapons best, armor stops kinetic and explosive ones '
                      '(look at the enemy with combat_assessment, then pick)')
    energy = enemy_types.get('energy', 0)
    rest = sum(v for k, v in enemy_types.items() if k in ('kinetic', 'explosive', 'strike_craft'))
    if energy > rest:
        return 'shields_preference', f'enemy weapons mostly energy ({enemy_types}): shields stop them best'
    return 'armor_preference', f'enemy weapons mostly kinetic / explosive / strike craft ({enemy_types}): armor stops them best'


@action('design_options', '舰船设计选项（只读）：我方科技现在能装的武器（每种槽位只给最高级），按对目标的实际伤害排序'
        '（护盾 / 装甲 / 船体倍率和穿透，目标 = 一支看得见的敌方舰队的血量构成，或自己给百分比）；能装的装甲 / 护盾组件；'
        '现行武器 / 防御偏好政策和改成什么的 set_policy 调用（改后游戏重新生成自动设计，再 list_fleet_upgrades / upgrade_fleet 改装）。'
        '自定义设计还没有（TODO(RE)）',
        params={'enemy_fleet_id': '按这支敌方舰队的护盾 / 装甲 / 船体排名（要在视野内且情报够）', 'shields_pct': '或者自己给：护盾占比',
                'armor_pct': '装甲占比', 'hull_pct': '船体占比', 'slot': '只看这个槽位（S / M / L / X / G / T / P）'})
def _design_options(ctx, enemy_fleet_id=None, shields_pct=None, armor_pct=None, hull_pct=None, slot=None) -> dict:
    from .localisation import table
    s = ctx.snapshot(60)
    me = str(s.player_country_id())
    _, c = s.country(me)
    mix, source, enemy_types = _target_mix(s, enemy_fleet_id, shields_pct, armor_pct, hull_pct)
    try:
        loc = table()
    except Exception:  # noqa: BLE001
        loc = {}
    unchecked: set = set()
    have = top_tier(usable_components(s, available_components(_our_techs(c)), unchecked))
    C = actions_combat.components()
    by_slot: dict = {}
    defenses = []
    for k in sorted(have):
        r = actions_combat._weapon_row(k)
        sl = slot_of(k)
        if r and sl:
            if slot and sl != str(slot).upper():
                continue
            eff = weapon_vs_mix(r, mix)
            by_slot.setdefault(sl, []).append({
                'component': k, 'name': loc.get(k), 'type': r['type'], 'per_day': round(r['per_day'], 1),
                'vs_target_mult': eff, 'vs_target_per_day': round(r['per_day'] * eff, 1), 'range': r['range'],
                'tracking': r['tracking'], **({'potential': 'unchecked'} if k in unchecked else {}), 'vs_shields': f"x{r['shield_damage']} pen {r['shield_penetration']:.0%}",
                'vs_armor': f"x{r['armor_damage']} pen {r['armor_penetration']:.0%}", 'vs_hull': f"x{r['hull_damage']}"})
            continue
        mod = (C.get(k) or {}).get('modifier') or {}
        if (C.get(k) or {}).get('size') not in ('small', 'medium', 'large'):
            continue   # extra_large utility parts (Grand Archive mutations) fit tamed space fauna only
        for m, what in (('ship_armor_add', 'armor'), ('ship_shield_add', 'shields')):
            if m in mod:
                defenses.append({'component': k, 'name': loc.get(k), 'size': (C.get(k) or {}).get('size'), 'adds': what,
                                 'value': mod[m]})
    for rows in by_slot.values():
        rows.sort(key=lambda w: -w['vs_target_per_day'])
    best_def: dict = {}
    for d in defenses:   # the strongest part per (adds, size)
        key = (d['adds'], str(d['size']))
        if key not in best_def or d['value'] > best_def[key]['value']:
            best_def[key] = d
    defenses = sorted(best_def.values(), key=lambda d: (d['adds'], str(d['size'])))

    cur = {str(p.get('policy')): (str(p.get('selected')), p.get('date')) for p in _as_list_any(c.get('active_policies'))
           if isinstance(p, dict)}
    # best damage type = the largest sum, over the S / M / L slots, of that type's best weapon damage per day against the
    # target (X / G / T slots are on few hulls; one titan-size lance must not pick the type for every ship)
    best_type: dict = {}
    for sl, rows in by_slot.items():
        if sl not in ('S', 'M', 'L'):
            continue
        top: dict = {}
        for w in rows:
            if w['type'] in WEAPON_POLICY:
                top[w['type']] = max(top.get(w['type'], 0), w['vs_target_per_day'])
        for ty, v in top.items():
            best_type[ty] = best_type.get(ty, 0) + v
    want_w = WEAPON_POLICY.get(max(best_type, key=best_type.get)) if best_type else None
    want_d, d_reason = _defense_advice(enemy_types)
    calls = []
    if want_w and want_w != (cur.get('weapon_preference') or (None,))[0]:
        calls.append(f'set_policy {{"policy": "weapon_preference", "option": "{want_w}", "dry_run": true}}')
    for opt in ([want_d] if want_d else ['armor_preference', 'shields_preference']):
        if opt != (cur.get('defense_preference') or (None,))[0]:
            calls.append(f'set_policy {{"policy": "defense_preference", "option": "{opt}", "dry_run": true}}')
    pol = {p: {'current': (cur.get(p) or (None,))[0], 'changed': (cur.get(p) or (None, None))[1]}
           for p in ('weapon_preference', 'defense_preference')}
    pol.update({'recommended_weapon_option': want_w, 'weapon_type_scores_sml': {k: round(v, 1) for k, v in best_type.items()}, 'recommended_defense_option': want_d, 'defense_reason': d_reason,
                'switch_calls': calls,
                'after_switching': ('the game re-issues its auto-generated designs (each option runs refresh_auto_generated_ship_designs);'
                                    ' check ship_design_details, then list_shipyards -> list_fleet_upgrades {starbase_id} -> '
                                    'upgrade_fleet. A changed policy is locked for a while (list_policies shows the date)')})
    return {'snapshot_date': s.date, 'target': {'mix': mix, 'source': source, 'enemy_weapon_types': enemy_types},
            'weapons_by_slot': by_slot, 'defenses': defenses, 'policies': pol, 'custom_designs': CUSTOM_DESIGNS,
            'not_modelled': ['tech / tradition / commander damage bonuses (CSV base values)', 'shield / armor regeneration',
                             'point defense / flak against missiles and strike craft', 'evasion vs tracking (see combat_assessment)',
                             'extra-large utility parts (Grand Archive mutations, tamed space fauna only) are left out']}


@action('list_shipyards', '我方有船坞的恒星基地（只读）：在哪个星系、有几个船坞模块、星系有没有被占，以及每支舰队开过去要几跳、'
        '航道总长、大约几天（按我方正在航行的舰队标定的估算）。去最近的船坞改装：list_fleet_upgrades {starbase_id}',
        params={'fleet_ids': '舰队 ID 列表（默认 = 我方全部军事舰队）'})
def _list_shipyards(ctx, fleet_ids=None) -> dict:
    from . import actions_alerts, actions_fleets, actions_war
    s = ctx.snapshot(60)
    me = str(s.player_country_id())
    if fleet_ids is None:
        fleets = [str(f['fleet_id']) for f in s.fleets_of(me) if f.get('class') == 'shipclass_military']
    else:
        fleets = [str(int(x)) for x in (fleet_ids.split(',') if isinstance(fleet_ids, str) else _as_list_any(fleet_ids))]
    tc = travel_calibration(s)
    at = {f: actions_combat._combat_fleet_system(s, f) for f in fleets}
    yards = []
    # starbases we hold now plus our own ones an enemy occupies (flagged occupied)
    held = dict(actions_fleets._our_starbases(s))
    go = s._section('galactic_object') or {}
    sm = (s._section('starbase_mgr') or {}).get('starbases') or {}
    for sysid in s.owned_system_ids():
        for sb in _as_list_any((go.get(sysid) or {}).get('starbases')):
            if str(sb) in sm and str(sb) not in held:
                held[str(sb)] = {'system_id': sysid, 'entry': sm[str(sb)]}
    for sb_id, e in held.items():
        if not actions_war.has_shipyard(e['entry']):
            continue
        sysid = str(e.get('system_id'))
        ctrl = actions_alerts._system_controller(s, sysid)
        mods = (e['entry'] or {}).get('modules') or {}
        n = sum(1 for v in (mods.values() if isinstance(mods, dict) else _as_list_any(mods)) if v == 'shipyard')
        routes = {}
        for f in fleets:
            src = at.get(f)
            if src in (None, '4294967295'):
                routes[f] = {'error': 'fleet not in a system (moving between systems or missing)'}
                continue
            path, blocked, _ = actions_war._route(s, src, sysid)
            if path is None:
                routes[f] = {'error': 'no route', 'blocked_by': blocked}
                continue
            routes[f] = route_estimate(s, f, path, tc)
        yards.append({'starbase_id': int(sb_id), 'system_id': int(sysid), 'system': s._system_name(sysid),
                      'shipyard_modules': n, 'occupied': ctrl not in (None, me),
                      **({'occupied_by_us': True} if str(_system_owners(s).get(sysid, me)) != me else {}), 'routes': routes})

    def key(y):
        j = [r['jumps'] for r in y['routes'].values() if 'jumps' in r]
        return (y['occupied'], min(j) if j else 10 ** 6, y['starbase_id'])
    yards.sort(key=key)
    nearest = {}
    for f in fleets:
        best = min((y for y in yards if not y['occupied'] and 'jumps' in y['routes'].get(f, {})),
                   key=lambda y: (y['routes'][f]['jumps'], y['routes'][f]['length'] or 0), default=None)
        if best:
            nearest[f] = {'starbase_id': best['starbase_id'], 'system': best['system'], **best['routes'][f]}
    out = {'snapshot_date': s.date, 'shipyards': yards, 'nearest': nearest}
    if stalled_note(tc):
        out['stalled_moves'] = stalled_note(tc)
    return {**out,
            'next': 'list_fleet_upgrades {starbase_id} (dry run per fleet), then upgrade_fleet; a refit happens at that starbase',
            'note': ('fewest-jumps route (the game routes by travel time); days_est = hyperlane length x days per length unit '
                     'measured on our moving fleets (includes wind-up), an estimate - move_fleet reports the game ETA')}


def size_max_speed() -> dict:
    """ship size -> max_speed from common/ship_sizes (@speed_* resolved), plus its own ship_speed_mult /
    ship_base_speed_mult (e.g. federation hulls)."""
    if 'size_speed' in actions_combat._CACHE:
        return actions_combat._CACHE['size_speed']
    out = {}
    for k, b in actions_combat._game_file_blocks('ship_sizes'):
        if 'max_speed' not in b:
            continue
        mod = b.get('modifier') if isinstance(b.get('modifier'), dict) else {}
        out[k] = {'max_speed': actions_combat._num(b.get('max_speed')),
                  'base_mult': actions_combat._num(mod.get('ship_base_speed_mult', 0)),
                  'speed_mult': actions_combat._num(mod.get('ship_speed_mult', 0))}
    actions_combat._CACHE['size_speed'] = out
    return out


_SPEED_KEYS = ('ship_base_speed_mult', 'ship_speed_mult')


def design_speed(s, did) -> dict:
    """Speed estimate of one design from game files: ship size max_speed x (1 + base mults) x (1 + speed mults).
    Only the design's own parts and hull count; empire-wide modifiers (techs, traditions, auras) are left out."""
    comps, size = actions_combat._design_components(actions_combat._design(s, did))
    sz = size_max_speed().get(size) or {}
    base = sz.get('max_speed')
    parts = {}
    bm, sm = sz.get('base_mult', 0.0), sz.get('speed_mult', 0.0)
    for c in comps:
        mod = (actions_combat.components().get(c) or {}).get('modifier') or {}
        hit = {k: mod[k] for k in _SPEED_KEYS if mod.get(k)}
        if hit:
            p = parts.setdefault(c, {**hit, 'count': 0})
            p['count'] += 1
            bm += hit.get('ship_base_speed_mult', 0.0)
            sm += hit.get('ship_speed_mult', 0.0)
    est = round(base * (1 + bm) * (1 + sm), 1) if base is not None else None
    return {'ship_size': size, 'size_max_speed': base, 'speed_parts': parts, 'base_speed_mult': round(bm, 3),
            'speed_mult': round(sm, 3), 'speed_est': est}


def fleet_speed_breakdown(s, fid) -> dict:
    from .localisation import render
    fl = (s._section('fleet') or {}).get(str(fid)) or {}
    SH = s._section('ships') or {}
    groups: dict = {}
    for sid in _as_list_any(fl.get('ships')):
        sh = SH.get(str(sid))
        if not isinstance(sh, dict):
            continue
        impl = sh.get('ship_design_implementation') or {}
        did = impl.get('design')
        up = impl.get('upgrade')
        if up is not None and str(up) not in ('4294967295', 'None') and actions_combat._design(s, up):
            did = up
        g = groups.get(str(did))
        if g is None:
            d = actions_combat._design(s, did)
            g = groups[str(did)] = {'design_id': int(did) if str(did).isdigit() else did, 'design': render(d.get('name')),
                                    **design_speed(s, did), 'count': 0, 'ship_ids': [], 'save_speeds': []}
        g['count'] += 1
        g['ship_ids'].append(int(sid))
        if _f_float(sh.get('speed')) > 0:
            g['save_speeds'].append(round(_f_float(sh.get('speed')), 3))
    rows = sorted(groups.values(), key=lambda g: (g['speed_est'] is None, g['speed_est'] or 0))
    for g in rows:
        g['save_speeds'] = sorted(set(g['save_speeds']))[:5]
        if not g['save_speeds']:
            del g['save_speeds']
    known = [g for g in rows if g['speed_est'] is not None]
    out = {'fleet_id': int(fid), 'name': render(fl.get('name')), 'ships': sum(g['count'] for g in rows), 'groups': rows}
    from .gamestate import missing_in_action
    gone = missing_in_action(fl)
    if gone:
        from .actions_alerts import MIA_ALARM
        out['mia'] = {'type': gone['type'], 'what': MIA_ALARM.get(gone['type'], gone['type']), 'return_date': gone['back_on'],
                      'note': ('the save marks this fleet missing in action: the game moves it home by itself until '
                               'return_date; its pace does not follow the design speeds (MIA travel speed TODO(RE)), and '
                               'split_fleet / refit wait until it is back')}
    if known:
        cap = known[0]['speed_est']
        slow = [g for g in known if g['speed_est'] == cap]
        rest = [g for g in known if g['speed_est'] > cap]
        out['speed_est'] = cap
        out['slowest'] = [{'design': g['design'], 'design_id': g['design_id'], 'ship_size': g['ship_size'],
                           'count': g['count'], 'speed_est': cap} for g in slow]
        if rest:
            nxt = rest[0]['speed_est']
            fb = round(nxt / cap, 2) if cap else None
            n = sum(g['count'] for g in slow)
            ids = [i for g in slow for i in g['ship_ids']]
            out['without_slowest'] = {'speed_est': nxt, 'faster_by': fb, 'ships_left': sum(g['count'] for g in rest)}
            if fb is not None and fb < 1.1:
                out['verdict'] = (f'no design holds this fleet back: removing the slowest {n} ship(s) gains only x{fb}; '
                                  'the cause of slow travel is elsewhere' + (' (see mia)' if gone else
                                                                            ' (fleet_travel: sublight crossings, jumps, current speed)'))
            else:
                out['verdict'] = f'{n} ship(s) cap the fleet; without them it moves ~x{fb}'
                out['levers'] = [f"split_fleet: move ship_ids {ids[:12]}{' ...' if len(ids) > 12 else ''} into their own fleet",
                                 'refit (list_fleet_upgrades / upgrade_fleet) to a design with a better thruster, if design_options shows one']
        else:
            out['verdict'] = 'every design in this fleet has the same speed estimate: no design holds it back'
    return out


@action('fleet_speed', 'Fleet speed breakdown (read-only): why a fleet is slow. Per fleet of ours, ships grouped by design with ship '
        'size, base max speed (game files), thruster / afterburner speed modifiers and a relative speed estimate; the slowest '
        'group caps the fleet (a fleet moves at its slowest ship), with the speed without it and the levers (split_fleet, refit). '
        '舰队航速分解：哪种船拖慢了舰队',
        params={'fleet_id': 'one fleet (default = all our military fleets)'})
def _fleet_speed_action(ctx, fleet_id=None) -> dict:
    s = ctx.snapshot(60)
    me = str(s.player_country_id())
    if fleet_id is None:
        fleets = [str(f['fleet_id']) for f in s.fleets_of(me) if f.get('class') == 'shipclass_military']
    else:
        fleets = [str(int(fleet_id))]
        if fleets[0] not in {str(f['fleet_id']) for f in s.fleets_of(me)}:
            return {'error': f'fleet {fleet_id} is not one of ours'}
    rows = [fleet_speed_breakdown(s, f) for f in fleets]
    rows.sort(key=lambda r: ('without_slowest' not in r, -(r.get('without_slowest') or {}).get('faster_by', 0)))
    return {'snapshot_date': s.date, 'fleets': rows,
            'note': ('speed_est = ship size max_speed x (1 + ship_base_speed_mult) x (1 + ship_speed_mult) from the design\'s '
                     'own parts and hull - a relative estimate: empire-wide speed modifiers (techs, traditions, edicts, auras, '
                     'size-specific modifiers) are not counted and apply to every ship; how the game stacks the two mults is '
                     'TODO(RE), unverified. save_speeds = the save\'s current sublight speed while moving (ramps up after wind-up), '
                     'not the top speed. A fleet moves at its slowest ship.')}


def _game_define(name: str) -> float | None:
    """A number from common/defines/00_defines.txt (cached with the other game-file reads). Never assumed: None when
    the file or the name is missing."""
    key = 'define:' + name
    if key not in actions_combat._CACHE:
        import re

        from . import config
        val = None
        try:
            txt = (config.GAME_DIR / 'common' / 'defines' / '00_defines.txt').read_text(encoding='utf-8-sig', errors='replace')
            m = re.search(r'^\s*' + name + r'\s*=\s*([0-9.]+)', txt, re.M)
            val = float(m.group(1)) if m else None
        except (OSError, ValueError):
            val = None
        actions_combat._CACHE[key] = val
    return actions_combat._CACHE[key]


def _xy(c) -> tuple | None:
    if not isinstance(c, dict):
        return None
    try:
        return str(c.get('origin')), float(c.get('x')), float(c.get('y'))
    except (TypeError, ValueError):
        return None


def fleet_travel(s, fid) -> dict:
    """Where a moving fleet's travel time goes, from its stored path: in-system sublight distance per system, the
    hyperlane jumps, the ships' current speed (save `speed` = units/day) against the game's SHIP_SPEED_SCALE, and the
    base jump windup (HYPERLANE_WINDUP micro updates, 10 a day)."""
    from math import hypot

    from .localisation import render
    fl = (s._section('fleet') or {}).get(str(fid)) or {}
    mm = fl.get('movement_manager') if isinstance(fl.get('movement_manager'), dict) else {}
    name = lambda sid: s._system_name(sid) or f'system {sid}'  # noqa: E731
    out = {'fleet_id': int(fid), 'name': render(fl.get('name')), 'state': mm.get('state')}
    lj = mm.get('last_ftl_jump')
    if isinstance(lj, dict) and lj.get('to') is not None:
        fr = _xy(lj.get('from'))
        out['last_jump'] = {'from': name(fr[0]) if fr else None, 'to': name(lj.get('to')), 'method': lj.get('jump_method')}
    nodes = [n for n in _as_list_any((mm.get('path') or {}).get('node')) if isinstance(n, dict)]
    here = _xy(mm.get('coordinate'))
    if not nodes or here is None or mm.get('state') in (None, 'move_idle'):
        out['verdict'] = 'not moving (no stored path in the save)'
        return out
    pts = [here] + [p for p in (_xy(n.get('coordinate')) for n in nodes) if p]
    ftl: dict = {}
    crossings: list = []
    jumps = 0
    for a, b in zip(pts, pts[1:]):
        if a[0] == b[0]:
            if not crossings or crossings[-1]['system_id'] != int(a[0]) or crossings[-1].get('_closed'):
                crossings.append({'system_id': int(a[0]), 'system': name(a[0]), 'units': 0.0})
            crossings[-1]['units'] += hypot(a[1] - b[1], a[2] - b[2])
        else:
            jumps += 1
            if crossings:
                crossings[-1]['_closed'] = True
    # jump types: the node a jump leaves from carries the method
    for i, (a, b) in enumerate(zip(pts, pts[1:])):
        if a[0] != b[0] and i >= 1:
            m = nodes[i - 1].get('ftl') or 'unknown'
            ftl[m] = ftl.get(m, 0) + 1
    ftl = {k: v for k, v in ftl.items() if v}
    for c in crossings:
        c.pop('_closed', None)
        c['units'] = round(c['units'])
    sub = sum(c['units'] for c in crossings)
    out.update(jumps_left=jumps, ftl_types=ftl, sublight_units_left=sub)
    seen: dict = {}
    for c in crossings:
        seen[c['system_id']] = seen.get(c['system_id'], 0) + 1
    twice = [{'system': name(k), 'system_id': k, 'times': v} for k, v in seen.items() if v > 1]
    if twice:
        out['revisits'] = twice
    SH = s._section('ships') or {}
    speeds = [_f_float(SH[str(i)].get('speed')) for i in _as_list_any(fl.get('ships'))
              if isinstance(SH.get(str(i)), dict) and _f_float(SH[str(i)].get('speed')) > 0]
    scale = _game_define('SHIP_SPEED_SCALE')
    windup = _game_define('HYPERLANE_WINDUP')
    sp: dict = {'units_per_day': round(min(speeds), 3) if speeds else None, 'speed_scale': scale}
    try:
        top = fleet_speed_breakdown(s, fid).get('speed_est')
    except Exception:  # noqa: BLE001 - a design the files do not describe must not hide the route
        top = None
    sp['design_speed_est'] = top
    if speeds and scale:
        sp['effective_speed'] = round(min(speeds) / scale, 1)
        if top:
            sp['below_top_speed'] = min(speeds) < 0.8 * top * scale
    out['speed'] = sp
    longest = sorted(crossings, key=lambda c: -c['units'])[:3]
    out['crossings'] = crossings if len(crossings) <= 20 else crossings[:20]
    out['longest_crossings'] = longest
    if not speeds:
        out['verdict'] = ('no ship has a current speed in the save (winding up or between updates): sublight days unknown; '
                          f'{sub} units of in-system travel and {jumps} jumps left')
        return out
    v = min(speeds)
    est = {'sublight_days': round(sub / v)}
    if windup is not None:
        est['windup_days_per_jump'] = windup / 10
        est['jump_days'] = round(jumps * windup / 10)
        est['eta_days'] = est['sublight_days'] + est['jump_days']
        est['sublight_share'] = round(est['sublight_days'] / est['eta_days'], 2) if est['eta_days'] else None
    else:
        est['eta_days'] = None
    out['estimate'] = est
    n = len(crossings) or 1
    parts = [f'{sub} units of in-system sublight across {len(crossings)} system(s) (avg {sub // n}) at {v:.2f} units/day'
             f' = ~{est["sublight_days"]} days']
    if windup is not None:
        parts.append(f'{jumps} jump(s) x {windup / 10:g} days base windup = ~{est["jump_days"]} days; '
                     f'~{round(100 * (est["sublight_share"] or 0))}% of the trip is sublight inside systems')
    if sp.get('below_top_speed'):
        parts.append(f'ships are below their top speed ({v:.2f} < 0.8 x {top} x {scale}): accelerating after a jump, '
                     'or slowed by a modifier')
    if twice:
        parts.append('the path crosses ' + ', '.join(t['system'] for t in twice) + ' twice: re-issue move_fleet and compare')
    out['verdict'] = '; '.join(parts)
    return out


@action('fleet_travel', 'Fleet travel time breakdown (read-only): where a moving fleet\'s days go. From the save\'s stored '
        'path: in-system sublight distance per system, jumps left and FTL type, the ships\' current speed (units/day) '
        'against the game\'s SHIP_SPEED_SCALE, base hyperlane windup per jump, an ETA estimate, systems the path crosses '
        'twice. 舰队航程时间分解',
        params={'fleet_id': 'one fleet (default = all our fleets that are moving)'})
def _fleet_travel_action(ctx, fleet_id=None) -> dict:
    s = ctx.snapshot(60)
    me = str(s.player_country_id())
    ours = [str(f['fleet_id']) for f in s.fleets_of(me)]
    if fleet_id is not None:
        if str(int(fleet_id)) not in ours:
            return {'error': f'fleet {fleet_id} is not one of ours'}
        rows = [fleet_travel(s, int(fleet_id))]
    else:
        rows = [r for r in (fleet_travel(s, f) for f in ours) if 'jumps_left' in r]
    return {'snapshot_date': s.date, 'fleets': rows,
            'note': ('save speed = units/day now (SHIP_SPEED_SCALE x speed; empire modifiers included); effective_speed = the '
                     'speed the UI would show. design_speed_est leaves empire modifiers out, so effective above it is normal. '
                     'Jump time = HYPERLANE_WINDUP base: windup modifiers and the in-lane travel are TODO(RE). The game\'s '
                     'own ETA is fleet_orders arrives_in_days; the save is the last autosave / dump.')}
