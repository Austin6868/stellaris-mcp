"""Combat assessment: what each side fights with (weapons by damage type, hull / armor / shields, evasion, range, speed)
and how they match up, instead of a bare power ratio.

Minister 2026-12-02 (emperor: "别设置硬规则 你可以看看他们用的什么武器 装甲 克制关系 ... 防御工事也是一样").

Game data (4.6, checked):
- weapon numbers: common/component_templates/weapon_components.csv (min/max damage, hull_damage / shield_damage /
  armor_damage multipliers, shield_penetration / armor_penetration, windup, cooldown, range, accuracy, tracking);
  the .txt templates give size, type (instant / missile / point_defence ...) and tags (weapon_type_energy / kinetic /
  explosive / strike_craft / point_defense ...). 000_documentation.txt: penetration = fraction that bypasses the layer
  before the layer's multiplier applies.
- ships in the save: hitpoints / max_hitpoints, shield_hitpoints / max_shield_hitpoints, armor_hitpoints (absent = 0) /
  max_armor_hitpoints - these already include every modifier. section[].weapon[].template = the ship's actual weapons.
- evasion: ship size modifier ship_evasion_add (@variables) + utility components' ship_evasion_add; hit chance =
  accuracy - max(0, evasion - tracking).
Not modelled (said in the output): weapon damage / fire-rate bonuses from techs, traditions, commanders and doctrines
(the CSV is base values), shield regeneration, missile / strike craft interception by point defense and flak, formation /
range closing. Weapon timing is in combat ticks; 10 ticks per day is assumed for the "days" figures.

Fog of war: enemy fleets / starbases only inside our approximate vision (our systems + 1 jump + where our fleets are);
ship composition and weapons only with military intel tier >= 2 on that empire (intel_report's rule); otherwise ship
count and power only, and the output says what is unknown. Non-empire hostiles (monsters, pirates) have no intel system
and are shown when in sight.
"""
from __future__ import annotations

import math

from . import actions_diplomacy
from .actions_core import _as_list_any, _designs_of, _f_float, _system_controller, _visible_systems, action

_CACHE: dict = {}
TICKS_PER_DAY = 10.0
DAMAGE_TYPES = ('energy', 'kinetic', 'explosive', 'strike_craft', 'point_defense', 'psionic', 'space_fauna', 'mandible')


def _game_file_blocks(folder: str):
    """(key, block) for every top-level block of common/<folder>/*.txt, repeated keys expanded (iterative)."""
    from . import config
    from .clausewitz import parse_script
    for f in sorted((config.GAME_DIR / 'common' / folder).glob('*.txt')):
        try:
            d = parse_script(f.read_bytes())
        except Exception:  # noqa: BLE001
            continue
        for k, v in (d.items() if isinstance(d, dict) else ()):
            for b in (v if isinstance(v, list) else [v]):
                if isinstance(b, dict):
                    yield k, b


def _variables() -> dict:
    """@variables from common/scripted_variables and the ship_sizes files."""
    if 'vars' in _CACHE:
        return _CACHE['vars']
    out = {}
    for folder in ('scripted_variables', 'ship_sizes', 'component_templates'):
        from . import config
        from .clausewitz import parse_script
        for f in sorted((config.GAME_DIR / 'common' / folder).glob('*.txt')):
            try:
                d = parse_script(f.read_bytes())
            except Exception:  # noqa: BLE001
                continue
            for k, v in (d.items() if isinstance(d, dict) else ()):
                if k.startswith('@') and not isinstance(v, (dict, list)):
                    out[k] = _f_float(v)
    _CACHE['vars'] = out
    return out


def _num(v) -> float:
    if isinstance(v, str) and v.startswith('@'):
        return _variables().get(v, 0.0)
    return _f_float(v)


def weapon_stats() -> dict:
    """weapon key -> numbers from weapon_components.csv."""
    if 'weapons' in _CACHE:
        return _CACHE['weapons']
    from . import config
    out, cols = {}, None
    path = config.GAME_DIR / 'common' / 'component_templates' / 'weapon_components.csv'
    for line in path.read_text(encoding='utf-8', errors='replace').splitlines():
        cells = line.split(';')
        if cells[0] == 'key':
            cols = cells
            continue
        if not cols or not cells[0] or cells[0].startswith('#'):
            continue
        row = {}
        for c, v in zip(cols[1:], cells[1:]):
            try:
                row[c] = float(v)
            except ValueError:
                pass
        out[cells[0]] = row
    _CACHE['weapons'] = out
    return out


def components() -> dict:
    """component key -> {size, type, tags, modifier} from the component templates."""
    if 'components' in _CACHE:
        return _CACHE['components']
    out = {}
    for kind, b in _game_file_blocks('component_templates'):
        key = b.get('key')
        if not isinstance(key, str):
            continue
        tags = [t for t in _as_list_any(b.get('tags')) if isinstance(t, str)]
        mod = b.get('modifier') if isinstance(b.get('modifier'), dict) else {}
        out[key] = {'kind': kind, 'size': b.get('size'), 'type': b.get('type'), 'tags': tags,
                    'modifier': {k: _num(v) for k, v in mod.items() if not isinstance(v, (dict, list))},
                    'prerequisites': [t for t in _as_list_any(b.get('prerequisites')) if isinstance(t, str)],
                    'upgrades_to': b.get('upgrades_to') if isinstance(b.get('upgrades_to'), str) else None,
                    'potential': b.get('potential') if isinstance(b.get('potential'), (dict, list)) else None}
    _CACHE['components'] = out
    return out


def part_costs() -> dict:
    """{'section': {key: {resource: cost}}, 'component': {...}} from resources.cost of the section / component
    templates. @variables resolve file-local first (each section file has its own @section_cost: cruiser 240,
    battleship 640), then global; a value that does not resolve to a number (scripted 'value:...') is left out and
    the key listed in 'unresolved'. `mult` inside a cost block is a factor on that block's resources, not a resource
    (bio ship parts: food x alloy_to_food_cost_ratio). A block for bio-ship empires or space fauna designs
    (trigger ... = yes) is an alternative to the ordinary block, not an extra: it is left out and the key is listed in
    'conditional'. Base costs only: the game's cost modifiers are not applied."""
    if 'part_costs' in _CACHE:
        return _CACHE['part_costs']
    import re

    from . import config
    from .clausewitz import parse_script
    var_re = re.compile(r'^(@\w+)\s*=\s*(-?[\d.]+)', re.M)
    out = {'section': {}, 'component': {}, 'unresolved': [], 'conditional': []}

    def number(x, local):
        if isinstance(x, str) and x.startswith('@'):
            return local.get(x, _variables().get(x))
        try:
            return float(x)
        except (TypeError, ValueError):
            return None

    def other_kind(trigger) -> bool:
        t = trigger.get('from', trigger) if isinstance(trigger, dict) else {}
        return isinstance(t, dict) and 'yes' in (t.get('country_uses_bio_ships'), t.get('is_design_space_fauna'))
    for folder, kind in (('section_templates', 'section'), ('component_templates', 'component')):
        for f in sorted((config.GAME_DIR / 'common' / folder).glob('*.txt')):
            raw = f.read_bytes()
            local = {k: float(v) for k, v in var_re.findall(raw.decode('utf-8-sig', 'ignore'))}
            try:
                d = parse_script(raw)
            except Exception:  # noqa: BLE001
                continue
            for _k, v in (d.items() if isinstance(d, dict) else ()):
                for b in (v if isinstance(v, list) else [v]):
                    if not isinstance(b, dict) or not isinstance(b.get('key'), str):
                        continue
                    cost = {}
                    for rb in _as_list_any(b.get('resources')):
                        for cb in (_as_list_any(rb.get('cost')) if isinstance(rb, dict) else ()):
                            if not isinstance(cb, dict):
                                continue
                            if other_kind(cb.get('trigger')):
                                out['conditional'].append(b['key'])
                                continue
                            mult = number(cb.get('mult', 1), local)
                            for res, x in cb.items():
                                if res == 'mult' or isinstance(x, (dict, list)):
                                    continue
                                val = number(x, local)
                                if val is None or mult is None:
                                    out['unresolved'].append(b['key'])
                                    continue
                                cost[res] = cost.get(res, 0.0) + val * mult
                    out[kind][b['key']] = cost
    _CACHE['part_costs'] = out
    return out


def size_evasion() -> dict:
    if 'size_evasion' in _CACHE:
        return _CACHE['size_evasion']
    out = {}
    for k, b in _game_file_blocks('ship_sizes'):
        mod = b.get('modifier') if isinstance(b.get('modifier'), dict) else {}
        out[k] = _num(mod.get('ship_evasion_add', 0))
    _CACHE['size_evasion'] = out
    return out


def size_regen() -> dict:
    """{ship size: {'shield'/'armor'/'hull': points per day}} the hull itself regenerates (space fauna: a void cloud's 20
    shield points per day come from its ship size, not from a component; minister 2361.04)."""
    if 'size_regen' in _CACHE:
        return _CACHE['size_regen']
    out = {}
    for k, b in _game_file_blocks('ship_sizes'):
        mod = b.get('modifier') if isinstance(b.get('modifier'), dict) else {}
        out[k] = {x: _num(mod.get(f'ship_{x}_regen_add_static', 0)) for x in ('shield', 'armor', 'hull')}
    _CACHE['size_regen'] = out
    return out


def damage_type(key: str) -> str:
    c = components().get(key) or {}
    if key.upper().startswith('FLAK') or 'FLAK' in key.upper():
        return 'flak'
    for t in c.get('tags') or []:
        if t.startswith('weapon_type_') and t[12:] in DAMAGE_TYPES:
            return t[12:]
    if c.get('type') == 'point_defence':
        return 'point_defense'
    return 'other'


def _weapon_row(key: str) -> dict | None:
    w = weapon_stats().get(key)
    if not w:
        return None
    period = (w.get('cooldown', 0) + (w.get('min_windup', 0) + w.get('max_windup', 0)) / 2) / TICKS_PER_DAY
    avg = (w.get('min_damage', 0) + w.get('max_damage', 0)) / 2
    return {'key': key, 'type': damage_type(key), 'avg_damage': avg, 'period_days': period or 1.0,
            'per_day': avg / (period or 1.0), 'range': w.get('range', 0), 'accuracy': w.get('accuracy', 1),
            'tracking': w.get('tracking', 0), 'hull_damage': w.get('hull_damage', 1), 'shield_damage': w.get('shield_damage', 1),
            'armor_damage': w.get('armor_damage', 1), 'shield_penetration': w.get('shield_penetration', 0),
            'armor_penetration': w.get('armor_penetration', 0), 'missile': (components().get(key) or {}).get('type') == 'missile'}


def _design(s, did) -> dict:
    return (s._section('ship_design') or {}).get(str(did)) or {}


def design_build_cost(design: dict) -> dict:
    """{'build_cost_estimate': {resource: cost}}: every section and component at its game-file cost. The hull itself has no
    build cost in ship_sizes (checked for the battleship, 4.6), so the sum is complete before the empire's modifiers."""
    stages = _as_list_any(design.get('growth_stages')) or [design]
    st = stages[0] if stages and isinstance(stages[0], dict) else {}
    sections = [x.get('template') for x in _as_list_any(st.get('section')) if isinstance(x, dict) and x.get('template')]
    try:
        costs = part_costs()
    except Exception as e:  # noqa: BLE001 - no game files: the rest of the design still shows
        return {'build_cost_note': f'no estimate: {type(e).__name__}'}
    total: dict = {}
    unknown = []
    for kind, keys in (('section', sections), ('component', _design_components(design)[0])):
        for k in keys:
            if k not in costs[kind]:
                unknown.append(k)
            for res, v in (costs[kind].get(k) or {}).items():
                total[res] = round(total.get(res, 0) + v, 2)
    used = set(sections) | set(_design_components(design)[0])
    cond = sorted(used & set(costs.get('conditional') or ()))
    return {'build_cost_estimate': total, **({'build_cost_parts_unknown': sorted(set(unknown))} if unknown else {}),
            **({'build_cost_note': 'counted at the price for ordinary ships; bio-ship empires and space fauna designs pay '
                                   'food for: ' + ', '.join(cond)} if cond else {})}


def _design_components(design: dict) -> list:
    stages = _as_list_any(design.get('growth_stages')) or [design]
    st = stages[0] if stages and isinstance(stages[0], dict) else {}
    comps = []
    for sec in _as_list_any(st.get('section')):
        if isinstance(sec, dict):
            comps += [c.get('template') for c in _as_list_any(sec.get('component')) if isinstance(c, dict)]
    comps += [c for c in _as_list_any(st.get('required_component')) if isinstance(c, str)]
    return [c for c in comps if c], st.get('ship_size')


def ship_profile(s, sid: str) -> dict | None:
    sh = (s._section('ships') or {}).get(str(sid))
    if not isinstance(sh, dict):
        return None
    impl = sh.get('ship_design_implementation') or {}
    design = _design(s, impl.get('design'))
    comps, size = _design_components(design)
    weapons = []
    for sec in _as_list_any(sh.get('section')):
        if isinstance(sec, dict):
            weapons += [w.get('template') for w in _as_list_any(sec.get('weapon')) if isinstance(w, dict) and w.get('template')]
    if not weapons:
        weapons = [c for c in comps if c in weapon_stats()]
    ev = size_evasion().get(size, 0.0) + sum((components().get(c) or {}).get('modifier', {}).get('ship_evasion_add', 0) for c in comps)

    def regen(layer):  # "Daily Regen" from the hull and components (ship_<layer>_regen_add_static), works in combat too
        return (size_regen().get(size) or {}).get(layer, 0.0) + sum((components().get(c) or {}).get('modifier', {}).get(f'ship_{layer}_regen_add_static', 0) for c in comps)
    return {'ship_id': int(sid), 'size': size, 'design_id': impl.get('design'), 'weapons': weapons,
            'hull': _f_float(sh.get('hitpoints')), 'hull_max': _f_float(sh.get('max_hitpoints')),
            'armor': _f_float(sh.get('armor_hitpoints')), 'armor_max': _f_float(sh.get('max_armor_hitpoints')),
            'shields': _f_float(sh.get('shield_hitpoints')), 'shields_max': _f_float(sh.get('max_shield_hitpoints')),
            'evasion': min(ev, 90.0), 'speed': _f_float(sh.get('speed')),
            'shield_regen': regen('shield'), 'armor_regen': regen('armor'), 'hull_regen': regen('hull')}


def group_profile(s, ship_ids: list, label: str) -> dict:
    """Aggregate of a group of ships (a fleet, or a starbase + its platforms)."""
    from collections import Counter
    ships = [p for p in (ship_profile(s, x) for x in ship_ids) if p]
    by_type, sizes = {}, Counter(p['size'] for p in ships)
    wrows = []
    for p in ships:
        for k in p['weapons']:
            r = _weapon_row(k)
            if r:
                wrows.append(r)
                t = by_type.setdefault(r['type'], {'count': 0, 'per_day': 0.0, 'ranges': []})
                t['count'] += 1
                t['per_day'] += r['per_day']
                t['ranges'].append(r['range'])
    for t in by_type.values():
        t['avg_range'] = round(sum(t.pop('ranges')) / t['count'], 1)
        t['per_day'] = round(t['per_day'], 1)
    hp = lambda k: round(sum(p[k] for p in ships))  # noqa: E731
    tot = sum(p['hull'] + p['armor'] + p['shields'] for p in ships) or 1.0
    return {'label': label, 'ships': len(ships), 'sizes': dict(sizes),
            'hull': hp('hull'), 'hull_max': hp('hull_max'), 'armor': hp('armor'), 'armor_max': hp('armor_max'),
            'shields': hp('shields'), 'shields_max': hp('shields_max'),
            'evasion_avg': round(sum(p['evasion'] * (p['hull'] + p['armor'] + p['shields']) for p in ships) / tot, 1) if ships else 0,
            'speed_min': round(min((p['speed'] for p in ships if p['speed']), default=0), 1),
            'regen_per_day': {k: round(sum(p[f'{k}_regen'] for p in ships), 1) for k in ('shield', 'armor', 'hull')},
            'weapons_by_type': by_type, '_weapons': wrows}


def _layered_fight(att: dict, dfn: dict, days: int = 600, retreat: dict | None = None) -> dict:
    """Day-by-day exchange: each side's weapons hit the other's pooled shields -> armor -> hull with penetration and
    layer multipliers; firepower shrinks with the side's remaining share of its hit points (Lanchester-like).
    retreat = {'health': SHIP_DISENGAGE_HEALTH_THRESHOLD, 'min_days': COMBAT_BASE_DAYS_UNTIL_EMERGENCY_FTL} (from the
    defines; None = not modelled): a side that can retreat (group 'can_retreat', default True; starbases cannot) gets
    'disengage_from_day' when its pooled armor + hull falls below that share of max (proxy for "most ships below 50%
    health": the game checks each ship) and 'retreat_day' = that day, but not before min_days, with both sides' left_pct
    then. Minister 2421.03: fleets that started at 63% lost ships and went mia_emergency_ftl by themselves ~34 days in,
    while this simulation said "we win, keep ~80%"."""
    def pools(g):
        return {'s': float(g['shields']), 'a': float(g['armor']), 'h': float(g['hull'])}
    P = {'A': pools(att), 'D': pools(dfn)}
    # Daily regen from components (shield components' ship_shield_regen_add_static, 118 uses in 4.6); defines
    # SHIELD_RECHARGE_TICKS = 20: a fully depleted shield waits ~2 days before recharging. Minister 2418: our corvettes (plasma,
    # x0.25 vs shields) never got the Firam starhold's shields below ~49% in 5 months; the old model said "gone day 62".
    MAX = {k: {'s': float(g.get('shields_max') or g['shields']), 'a': float(g.get('armor_max') or g['armor']),
               'h': float(g.get('hull_max') or g['hull'])} for k, g in (('A', att), ('D', dfn))}
    RG = {k: {'s': (g.get('regen_per_day') or {}).get('shield', 0.0), 'a': (g.get('regen_per_day') or {}).get('armor', 0.0),
              'h': (g.get('regen_per_day') or {}).get('hull', 0.0)} for k, g in (('A', att), ('D', dfn))}
    shield_wait = {'A': 0, 'D': 0}
    start = {k: sum(v.values()) or 1.0 for k, v in P.items()}
    ev = {'A': att['evasion_avg'], 'D': dfn['evasion_avg']}
    W = {'A': att['_weapons'], 'D': dfn['_weapons']}
    strip = {'A': {}, 'D': {}}
    for day in range(1, days + 1):
        dealt = {}
        for side, foe in (('A', 'D'), ('D', 'A')):
            frac = sum(P[side].values()) / start[side]  # firepower shrinks with the side's remaining hit points
            hits = []
            for w in W[side]:
                if w['type'] in ('point_defense', 'flak'):
                    continue  # anti-missile / anti-strike-craft only
                hit = max(0.0, min(1.0, w['accuracy'] - max(0.0, ev[foe] / 100.0 - w['tracking'])))
                hits.append((w['per_day'] * hit * frac, w))
            dealt[foe] = hits
        for foe, hits in dealt.items():
            p = P[foe]
            for d, w in hits:
                x = d
                if p['s'] > 0:
                    to_s = x * (1 - w['shield_penetration']) * w['shield_damage']
                    used = min(p['s'], to_s)
                    p['s'] -= used
                    x = x * w['shield_penetration'] + (to_s - used) / max(w['shield_damage'], 1e-9)
                if p['a'] > 0 and x > 0:
                    to_a = x * (1 - w['armor_penetration']) * w['armor_damage']
                    used = min(p['a'], to_a)
                    p['a'] -= used
                    x = x * w['armor_penetration'] + (to_a - used) / max(w['armor_damage'], 1e-9)
                if x > 0:
                    p['h'] = max(0.0, p['h'] - x * w['hull_damage'])
            for layer, name in (('s', 'shields_gone_day'), ('a', 'armor_gone_day'), ('h', 'destroyed_day')):
                if p[layer] <= 0 and name not in strip[foe]:
                    strip[foe][name] = day
        for side in ('A', 'D'):  # daily regen, capped at max
            p = P[side]
            if p['h'] <= 0:
                continue
            if p['s'] <= 0 and shield_wait[side] == 0:
                shield_wait[side] = 2
            if shield_wait[side] > 0:
                shield_wait[side] -= 1
            else:
                p['s'] = min(MAX[side]['s'], p['s'] + RG[side]['s'])
            p['a'] = min(MAX[side]['a'], p['a'] + RG[side]['a'])
            p['h'] = min(MAX[side]['h'], p['h'] + RG[side]['h'])
        if retreat:
            for side, g in (('A', att), ('D', dfn)):
                st = strip[side]
                if not g.get('can_retreat', True) or 'retreat_day' in st or P[side]['h'] <= 0:
                    continue
                ah_max = (MAX[side]['a'] + MAX[side]['h']) or 1.0
                if 'disengage_from_day' not in st and (P[side]['a'] + P[side]['h']) / ah_max < retreat['health']:
                    st['disengage_from_day'] = day
                if 'disengage_from_day' in st and day >= retreat['min_days']:
                    st['retreat_day'] = day
                    st['left_pct_at_retreat'] = {k: round(100 * sum(P[s].values()) / start[s]) for k, s in (('ours', 'A'), ('enemy', 'D'))}
        if P['A']['h'] <= 0 or P['D']['h'] <= 0:
            break
    left = {k: round(100 * sum(v.values()) / start[k]) for k, v in P.items()}
    return {'days_simulated': day, 'retreat_modelled': bool(retreat),
            'attacker': {'left_pct': left['A'], **strip['A']}, 'defender': {'left_pct': left['D'], **strip['D']}}


SLOW_FIGHT_DAYS = 30      # a decision later than this: reinforcements, repairs and disengagement usually come first
UNREALISTIC_FIGHT_DAYS = 100


def _sim_verdict(sim: dict) -> str:
    """The earliest event wins: our forced retreat, the enemy's retreat, either side destroyed. A decision after
    SLOW_FIGHT_DAYS is flagged as not decisive (minister 2421.03: 'enemy destroyed ~day 103' read as a clear win)."""
    a, d = sim['attacker'], sim['defender']
    big = 10 ** 9
    a_ret, d_ret = a.get('retreat_day', big), d.get('retreat_day', big)
    a_die, d_die = a.get('destroyed_day', big), d.get('destroyed_day', big)
    first = min(a_ret, d_ret, a_die, d_die)
    if first == big:
        return (f"no decision in {sim['days_simulated']} days: we keep ~{a['left_pct']}%, the enemy ~{d['left_pct']}% "
                "(retreat / disengage likely)")
    if first == a_ret and a_ret < d_die:
        at = a['left_pct_at_retreat']
        txt = (f"forced retreat: our ships fall below 50% health around day {a['disengage_from_day']} and start disengaging; "
               f"expect the fleet to break off by emergency FTL (missing in action) around day {a_ret}, "
               f"keeping ~{at['ours']}% while the enemy keeps ~{at['enemy']}%")
        txt += (f" - the enemy would only be destroyed around day {d_die} if we stayed" if d_die != big
                else f" - the enemy is not destroyed in {sim['days_simulated']} days")
    elif first == d_ret and d_ret < a_die:
        at = d['left_pct_at_retreat']
        txt = (f"enemy breaks off: its ships fall below 50% health around day {d['disengage_from_day']}; expect it to "
               f"withdraw (emergency FTL) around day {d_ret} rather than be destroyed, keeping ~{at['enemy']}%; we keep ~{at['ours']}%")
    elif d_die <= a_die:
        txt = f"we win: the enemy is destroyed around day {d_die}, we keep ~{a['left_pct']}% of our hit points"
    else:
        txt = f"we lose: our fleet is destroyed around day {a_die}, the enemy keeps ~{d['left_pct']}%"
    if first > UNREALISTIC_FIGHT_DAYS:
        txt += (f" - UNREALISTIC: day {first} is far beyond one battle; damage spreads unevenly, ships disengage, "
                "reinforcements and repairs arrive first - treat this as a stalemate, not a result")
    elif first > SLOW_FIGHT_DAYS:
        txt += (f" - SLOW: no decision before day {first}; treat it as not decisive (disengagement, reinforcements and "
                "repairs usually come first)")
    return txt


def _retreat_rules() -> dict | None:
    """The disengage / emergency-FTL defines the simulation uses; None when the game files cannot be read (never assumed)."""
    from .actions_design import _game_define
    h, m = _game_define('SHIP_DISENGAGE_HEALTH_THRESHOLD'), _game_define('COMBAT_BASE_DAYS_UNTIL_EMERGENCY_FTL')
    if h is None or m is None:
        return None
    return {'health': h, 'min_days': m}


def _condition(g: dict) -> dict:
    """Current / max hit points of a group as percentages per layer (layers with no max left out) and in total."""
    out = {}
    for k in ('hull', 'armor', 'shields'):
        if g.get(k + '_max'):
            out[k + '_pct'] = round(100 * g[k] / g[k + '_max'])
    mx = sum(g.get(k + '_max') or 0 for k in ('hull', 'armor', 'shields'))
    if mx:
        out['total_pct'] = round(100 * sum(g.get(k) or 0 for k in ('hull', 'armor', 'shields')) / mx)
    return out


def _condition_text(c: dict) -> str:
    return ', '.join(f"{k[:-4]} {c[k]}%" for k in ('hull_pct', 'armor_pct', 'shields_pct') if k in c)


def _repair_compare(ours: dict, enemy: dict, retreat: dict | None = None) -> dict | None:
    """For a damaged fleet (total < 90% or a layer < 75% of max): the same fight with our side at full hit points."""
    c = _condition(ours)
    if not c or (c.get('total_pct', 100) >= 90 and all(c[k] >= 75 for k in ('hull_pct', 'armor_pct', 'shields_pct') if k in c)):
        return None
    now = _sim_verdict(_layered_fight(ours, enemy, retreat=retreat))
    full = {**ours, **{k: ours.get(k + '_max') or ours.get(k) for k in ('hull', 'armor', 'shields')}}
    sim = _layered_fight(full, enemy, retreat=retreat)
    rv = _sim_verdict(sim)
    note = (f"we start damaged: {_condition_text(c)} of max - the simulation uses these current values; "
            f"now: {now}; at full repair: {rv}")
    if rv.split(':')[0] != now.split(':')[0]:
        note += ' - repair first (repair_status shows where and how fast)'
    return {'note': note, 'verdict_now': now, 'if_repaired': {'simulation': sim, 'verdict': rv}}


def _matchup_notes(a: dict, b: dict) -> list:
    """Why one side's weapons suit the other's defenses (from the CSV multipliers, not hard rules)."""
    notes = []
    for side, foe, name in ((a, b, a['label']), (b, a, b['label'])):
        if not side['_weapons']:
            continue
        lay = foe['shields'] + foe['armor'] + foe['hull'] or 1.0
        sh, ar = foe['shields'] / lay, foe['armor'] / lay
        avg = lambda k, ws=side['_weapons']: sum(w[k] * w['per_day'] for w in ws) / (sum(w['per_day'] for w in ws) or 1)  # noqa: E731
        sd, ad, sp, ap = avg('shield_damage'), avg('armor_damage'), avg('shield_penetration'), avg('armor_penetration')
        notes.append(f"{name}: weapons average x{sd:.2f} vs shields (penetrate {sp:.0%}), x{ad:.2f} vs armor (penetrate {ap:.0%}); "
                     f"target is {sh:.0%} shields / {ar:.0%} armor of its hit points")
        if sh > 0.35 and sd < 0.9 and sp < 0.3:
            notes.append(f"{name}: poor match - the target is shield-heavy and these weapons are weak against shields")
        if ar > 0.35 and ad < 0.9 and ap < 0.3:
            notes.append(f"{name}: poor match - the target is armor-heavy and these weapons are weak against armor")
        missiles = sum(1 for w in side['_weapons'] if w['missile'] or w['type'] == 'strike_craft')
        pd = foe['weapons_by_type'].get('point_defense', {}).get('count', 0) + foe['weapons_by_type'].get('flak', {}).get('count', 0)
        if missiles and pd:
            notes.append(f"{name}: {missiles} missile / strike craft weapons vs {pd} enemy point defense / flak - part will be shot down (not modelled)")
    rng = lambda g: max((t['avg_range'] for t in g['weapons_by_type'].values()), default=0)  # noqa: E731
    if a['weapons_by_type'] and b['weapons_by_type']:
        notes.append(f"longest average weapon range: {a['label']} {rng(a)} vs {b['label']} {rng(b)}")
    return notes


def _strip(g: dict) -> dict:
    return {k: v for k, v in g.items() if not k.startswith('_')}


def _fleet_entry(s, fid) -> dict:
    """The fleet's save entry, {} when absent or deleted (the save keeps a destroyed fleet as `<id> = none`; minister 2663.07:
    combat_log crashed on an enemy fleet of the last battle that no longer exists)."""
    f = (s._section('fleet') or {}).get(str(fid))
    return f if isinstance(f, dict) else {}


def _fleet_ships(s, fid) -> list:
    f = _fleet_entry(s, fid)
    return [str(x) for x in _as_list_any(f.get('ships'))]


def _combat_fleet_system(s, fid) -> str | None:
    f = _fleet_entry(s, fid)
    o = ((f.get('movement_manager') or {}).get('coordinate') or {}).get('origin')
    return str(o) if o is not None else None


def _fleet_owner(s, fid) -> str | None:
    for cid, c in (s._section('country') or {}).items():
        if isinstance(c, dict):
            for x in _as_list_any((c.get('fleets_manager') or {}).get('owned_fleets')):
                if isinstance(x, dict) and str(x.get('fleet')) == str(fid):
                    return cid
    return None


def _vision(s) -> set:
    """Approximate vision, the same rule as actions_fleets.fleets_live / war_watch: our systems + 1 jump, plus the systems our
    fleets are in and their neighbours (minister 2438.05: Annawan next to our fleets at Jolderuun was 'not in our vision' here
    while list_fleets_live and war_loop showed it)."""
    me = str(s.player_country_id())
    _, c = s.country(me)
    G = s._section('galactic_object') or {}
    ours = [str(x.get('fleet')) for x in _as_list_any((c.get('fleets_manager') or {}).get('owned_fleets')) if isinstance(x, dict)]
    out = set(_visible_systems(s, 1))
    for f in ours:
        sid = _combat_fleet_system(s, f)
        if sid in (None, '4294967295'):
            continue
        out.add(sid)
        out |= {str(h.get('to')) for h in _as_list_any((G.get(sid) or {}).get('hyperlane')) if isinstance(h, dict) and h.get('to') is not None}
    return out


def _can_see_details(s, owner: str) -> tuple:
    """(composition visible?, reason). Empires: military intel tier >= 2; other country types have no intel system."""
    c = s.country_or_empty(owner)
    if (c or {}).get('type') not in ('default', 'fallen_empire', 'awakened_fallen_empire'):
        return True, 'non-empire (no intel system): visible when in sight'
    val = actions_diplomacy._intel_on(s, owner)
    lv = next((x for x in actions_diplomacy._intel_levels() if x['min'] <= val <= x['max']), None) or {}
    tier = lv.get('military', 0)
    return tier >= 2, f'military intel tier {tier} (intel {val}); composition needs tier 2'


def _commander(s, ship_ids) -> dict | None:
    from .localisation import render
    ids = set(ship_ids)
    for lid, l in (s._section('leaders') or {}).items():
        loc = l.get('location') if isinstance(l, dict) else None
        if isinstance(loc, dict) and loc.get('type') == 'ship' and str(loc.get('id')) in ids:
            return {'leader_id': int(lid), 'name': s._leader_name(lid) or render(l.get('name')), 'level': l.get('level'),
                    'traits': [t for t in _as_list_any(l.get('traits')) if isinstance(t, str)]}
    return None


def system_defenses(s, sid: str, owner_hint: str | None = None) -> dict:
    """Starbase (+ modules / buildings) and defense platforms in a system, and the colonies' ground defenses."""
    from .localisation import render
    sid = str(sid)
    sbs = ((s._section('starbase_mgr') or {}).get('starbases') or {})
    S = s._section('ships') or {}
    out = {'system_id': int(sid), 'system': s._system_name(sid)}
    station_fleets = []
    for k, b in sbs.items():
        if not isinstance(b, dict):
            continue
        st = S.get(str(b.get('station')))
        st = st if isinstance(st, dict) else {}
        if _combat_fleet_system(s, st.get('fleet')) == sid:
            save_owner = _fleet_owner(s, st.get('fleet'))
            ctrl = _system_controller(s, sid) or save_owner
            stf = _fleet_entry(s, st.get('fleet'))
            out['starbase'] = {'starbase_id': int(k), 'level': b.get('level'), 'owner': ctrl,
                               'modules': [m for m in (b.get('modules') or {}).values()] if isinstance(b.get('modules'), dict) else [],
                               'buildings': [m for m in (b.get('buildings') or {}).values()] if isinstance(b.get('buildings'), dict) else [],
                               # minister 2663.07 (Tendor siege): the station's own health and the disabled flag (the station
                               # ship's `disabled = yes`, the same flag our repair check reads). combat_assessment fog-filters them.
                               'station_ship_id': int(b['station']) if str(b.get('station', '')).isdigit() else None,
                               'station_fleet_id': int(st['fleet']) if str(st.get('fleet', '')).isdigit() else None,
                               'station_disabled': st.get('disabled') == 'yes',
                               'station_hp': _ship_hp(s, b.get('station')),
                               'station_in_combat_with': [int(x['fleet']) for x in _as_list_any((stf.get('combat') or {}).get('in_combat_with'))
                                                          if isinstance(x, dict) and str(x.get('fleet', '')).isdigit()
                                                          and str(x['fleet']) != '4294967295']}
            if save_owner is not None and str(save_owner) != str(ctrl):
                # wartime occupation: the save's owned_fleets keeps the de-jure owner (minister 2394.06)
                out['starbase'].update({'save_owner': save_owner, 'occupied': True})
            station_fleets.append(str(st.get('fleet')))
    owner = (out.get('starbase') or {}).get('owner') or owner_hint
    ships = []
    for fid in station_fleets:
        ships += _fleet_ships(s, fid)
    for o in dict.fromkeys(x for x in (owner, (out.get('starbase') or {}).get('save_owner')) if x):
        oc = s.country_or_empty(o)
        for x in _as_list_any(((oc or {}).get('fleets_manager') or {}).get('owned_fleets')):
            fid = str(x.get('fleet')) if isinstance(x, dict) else None
            f = _fleet_entry(s, fid)
            if fid and fid not in station_fleets and f.get('ship_class') == 'shipclass_starbase' and _combat_fleet_system(s, fid) == sid:
                ships += _fleet_ships(s, fid)
                station_fleets.append(fid)
    if ships:
        g = group_profile(s, ships, f'defenses of {out["system"]}')
        out['platforms_and_station'] = g
    # colonies: armies standing on them, fortification-type buildings
    P = (s._section('planets') or {}).get('planet') or {}
    G = (s._section('galactic_object') or {}).get(sid) or {}
    cols = []
    armies = [a for a in (s._section('army') or {}).values() if isinstance(a, dict) and a.get('colony') is not None]
    COL = s._section('colony') or s._section('colonies') or {}
    B = s._section('buildings') or {}
    for pid in _as_list_any(G.get('planet')):
        p = P.get(str(pid)) or {}
        if not p.get('colony'):
            continue
        cid = str(p['colony'])
        mine = [a for a in armies if str(a.get('colony')) == cid and str(a.get('owner')) == str(p.get('owner'))]
        col = COL.get(cid) or {}
        btypes = []
        for bid in _as_list_any((col.get('buildings_cache') or {}).get('buildings') if isinstance(col.get('buildings_cache'), dict) else col.get('buildings_cache')):
            bt = (B.get(str(bid)) or {}).get('type')
            if bt:
                btypes.append(bt)
        fort = [b for b in btypes if any(x in b for x in ('fortress', 'stronghold', 'military', 'planetary_shield', 'defense'))]
        cols.append({'planet_id': int(pid), 'planet': render(p.get('name')), 'owner': p.get('owner'), 'controller': p.get('controller'),
                     'armies': len(mine), 'army_health': round(sum(_f_float(a.get('health')) for a in mine)),
                     'army_types': sorted({a.get('type') for a in mine}), 'fortification_buildings': fort})
    if cols:
        out['colonies'] = cols
    return out


@action('combat_assessment', '战力评估（只读，守战争迷雾）：双方用什么武器（按伤害类型分组：能量 / 动能 / 爆炸 / 舰载机 / 点防 / 防空）、'
        '船体 / 装甲 / 护盾总量、闪避、射程、航速、姿态、指挥官特质；目标星系的恒星基地（等级、模块、建筑）、防御平台、星球驻军和要塞类建筑；'
        '对位：各自武器对对方防御层的倍率 / 穿透（取自游戏 weapon_components.csv）、逐日模拟谁先把谁打穿（护盾 / 装甲 / 船体哪天没）、结论和理由。'
        '敌方只给视野内的；舰船构成和武器要对该国军事情报档 >= 2，不够时只给数量和战力并说明未知项。'
        '未计入：科技 / 指挥官 / 学说的伤害和射速加成、护盾回复、点防拦截、接敌过程',
        params={'our_fleet_id': '我方舰队 ID；几支一起打就用逗号分隔或列表（"3,167775333"），按一支合并舰队算',
                'enemy_fleet_id': '敌方舰队 ID（可选；几支同样用逗号分隔，和星系防御合在一起算）',
                'system_id': '或：评估这个星系的防御（恒星基地 / 平台 / 星球），可和 enemy_fleet_id 同时给', 'max_age_s': '快照最大陈旧秒数，默认 60'})
def _combat_assessment(ctx, our_fleet_id, enemy_fleet_id=None, system_id=None, max_age_s: float = 60) -> dict:
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    raw = our_fleet_id if isinstance(our_fleet_id, (list, tuple)) else str(our_fleet_id).replace(' ', '').split(',')
    ofids = [str(int(x)) for x in raw if str(x).strip()]
    for ofid in ofids:
        if _fleet_owner(s, ofid) != me:
            raise ValueError(f'舰队 {ofid} 不是我方舰队')
    F = s._section('fleet') or {}
    ships = [sh for ofid in ofids for sh in _fleet_ships(s, ofid)]
    label = 'our ' + ' + '.join(render(_fleet_entry(s, ofid).get('name')) or ofid for ofid in ofids)
    ours = group_profile(s, ships, label)
    ofid = ofids[0]
    out = {'snapshot_date': s.date, 'ours': {**_strip(ours), 'condition': _condition(ours), 'fleet_ids': [int(x) for x in ofids],
                                             'stance': {int(x): _fleet_entry(s, x).get('fleet_stance') or 'passive' for x in ofids},
                                             'commander': _commander(s, _fleet_ships(s, ofid))}}
    vis = _vision(s)
    enemy_groups = []
    unknown = []
    eraw = [] if enemy_fleet_id is None else (enemy_fleet_id if isinstance(enemy_fleet_id, (list, tuple))
                                            else str(enemy_fleet_id).replace(' ', '').split(','))
    def add_enemy_fleet(efid, extra=None):
        owner = _fleet_owner(s, efid)
        esys = _combat_fleet_system(s, efid)
        ok, why = _can_see_details(s, owner) if owner else (False, 'unknown owner')
        f = _fleet_entry(s, efid)
        base = {'fleet_id': int(efid), 'owner': owner, 'owner_name': render(s.country_or_empty(owner).get('name')) if owner else None,
                'system': s._system_name(esys), 'ships': len(_fleet_ships(s, efid)), 'military_power': round(_f_float(f.get('military_power'))),
                **(extra or {})}
        if ok:
            g = group_profile(s, _fleet_ships(s, efid), f'enemy fleet {efid}')
            out.setdefault('enemy_fleets', []).append({**base, **_strip(g), 'stance': f.get('fleet_stance') or 'passive', 'visibility': why})
            enemy_groups.append(g)
        else:
            out.setdefault('enemy_fleets', []).append({**base, 'composition': 'unknown', 'visibility': why})
            unknown.append(f'enemy fleet {efid} composition / weapons ({why})')

    given = [str(int(x)) for x in eraw if str(x).strip()]
    for efid in given:
        if _combat_fleet_system(s, efid) not in vis:
            raise ValueError(f'舰队 {efid} 不在我方视野内（视野规则同 list_fleets_live：我方星系 +1 跳、我方舰队所在星系及相邻星系）。'
                             '这是视野问题，不是情报档；情报档不够时只会把构成标 unknown')
        add_enemy_fleet(efid)
    if system_id is None and given:
        # Minister 2421.03: enemy fleets at Sol were simulated without the captured starfortress next to them. When all the
        # given fleets sit in one system with a hostile starbase, that system's defenses join the fight (as system_id would).
        esys = {_combat_fleet_system(s, x) for x in given}
        if len(esys) == 1 and None not in esys and '4294967295' not in esys:
            from .actions_war import hostile_to_us
            only = next(iter(esys))
            sb_owner = (system_defenses(s, only).get('starbase') or {}).get('owner')
            if sb_owner is not None and str(sb_owner) in {str(x) for x in hostile_to_us(s)}:
                system_id = only
                out['system_auto_included'] = (f'the enemy fleets are in {s._system_name(only)} ({only}) with a hostile starbase: '
                                               'its starbase, platforms and any other hostile warfleets there are in the fight')
    if system_id is not None:
        ssid = str(int(system_id))
        if ssid not in vis:
            raise ValueError(f'星系 {ssid} 不在我方视野内（视野规则同 list_fleets_live：我方星系 +1 跳、我方舰队所在星系及相邻星系）')
        # Minister 2408.04: system_id simulated the starbase alone while enemy fleets sat in the system. Hostile warfleets
        # there (in sight: the system is) join the fight; the starbase stays a separate group in system_defenses.
        from .actions_war import hostile_to_us
        hostile = {str(x) for x in hostile_to_us(s)}
        for efid, f in (F.items() if isinstance(F, dict) else ()):
            if efid in given or not isinstance(f, dict) or f.get('ship_class') not in (None, 'shipclass_military'):
                continue
            if _combat_fleet_system(s, efid) == ssid and _f_float(f.get('military_power')) > 0 and _fleet_owner(s, efid) in hostile:
                add_enemy_fleet(efid, {'found_in_system': True})
        d = system_defenses(s, ssid)
        owner = (d.get('starbase') or {}).get('owner')
        ok, why = _can_see_details(s, owner) if owner and owner != me else (True, 'ours')
        g = d.pop('platforms_and_station', None)
        if g and ok:
            d['platforms_and_station'] = _strip(g)
            g['can_retreat'] = False  # a starbase and its platforms never leave the system
            enemy_groups.append(g)
        elif g:
            d['platforms_and_station'] = {'ships': g['ships'], 'composition': 'unknown', 'visibility': why}
            unknown.append(f'defenses of {d["system"]} ({why})')
        if not ok:
            for c in d.get('colonies') or []:
                c.pop('army_types', None)
                c['armies_note'] = 'counts visible in sight; types need intel'
        sb = d.get('starbase')
        if sb:
            # Station health: like combat_log, visible while it fights one of our fleets (the battle shows its health bars)
            # or with military intel >= 2; the disabled state shows on the map, so it stays whenever the system is in sight.
            ours_set = {str(x.get('fleet')) for x in _as_list_any((s.country_or_empty(me).get('fleets_manager') or {}).get('owned_fleets'))
                        if isinstance(x, dict)}
            fighting_us = bool(ours_set & {str(x) for x in sb.get('station_in_combat_with') or []})
            if str(owner) == me or ok or fighting_us:
                sb['station_hp_visibility'] = 'ours' if str(owner) == me else ('in combat with our fleet' if fighting_us else why)
                sb['station_fighting_our_fleets'] = fighting_us
            else:
                sb['station_hp'] = 'unknown'
                # minister 2666.04: our ships' last_combat_date moved while this said "not fighting" - both were right:
                # contacts can last a tick, and this reads the station's combat list at the snapshot only.
                sb['station_hp_visibility'] = f'not in combat with our fleets at this snapshot and {why}'
                sb['station_hp_note'] = ('a recent last_combat_date on our ships can be a one-tick contact; the save keeps no '
                                         'damage-dealt counter for our weapons, so run_action starbase_engagement '
                                         '(shots_since_last_call, weapon targets) is the own-side evidence of firing')
                sb.pop('station_in_combat_with', None)
                unknown.append(f'starbase health of {d["system"]} ({why})')
        out['system_defenses'] = d
    if enemy_groups:
        merged = {'label': 'enemy', '_weapons': [], 'weapons_by_type': {}, 'shields': 0, 'armor': 0, 'hull': 0, 'evasion_avg': 0.0}
        tot = 0.0
        for g in enemy_groups:
            merged['_weapons'] += g['_weapons']
            for k in ('shields', 'armor', 'hull', 'shields_max', 'armor_max', 'hull_max'):
                merged[k] = merged.get(k, 0) + g.get(k, 0)
            rg = merged.setdefault('regen_per_day', {'shield': 0.0, 'armor': 0.0, 'hull': 0.0})
            for k in rg:
                rg[k] += (g.get('regen_per_day') or {}).get(k, 0.0)
            w = g['shields'] + g['armor'] + g['hull']
            merged['evasion_avg'] += g['evasion_avg'] * w
            tot += w
            for t, v in g['weapons_by_type'].items():
                m = merged['weapons_by_type'].setdefault(t, {'count': 0, 'per_day': 0.0, 'avg_range': v['avg_range']})
                m['count'] += v['count']
                m['per_day'] += v['per_day']
        merged['evasion_avg'] = merged['evasion_avg'] / tot if tot else 0.0
        # pooled: with a starbase in the group the enemy side stays (its fleets may still withdraw - not split out)
        merged['can_retreat'] = all(g.get('can_retreat', True) for g in enemy_groups)
        retreat = _retreat_rules()
        sim = _layered_fight(ours, merged, retreat=retreat)
        notes = _matchup_notes(ours, merged)
        verdict = _sim_verdict(sim)
        out['matchup'] = {'simulation': sim, 'verdict': verdict, 'why': notes}
        if retreat:
            out['matchup']['retreat_rules'] = {
                'disengage_below_health': retreat['health'], 'emergency_ftl_after_days': retreat['min_days'],
                'source': 'common/defines/00_defines.txt SHIP_DISENGAGE_HEALTH_THRESHOLD, COMBAT_BASE_DAYS_UNTIL_EMERGENCY_FTL',
                'note': ('the game checks each ship: below 50% hull it may disengage each time it is hit (chance scales with the '
                         'damage, SHIP_DISENGAGE_*; ship size combat_disengage_chance: corvettes / frigates more, battleships '
                         'and titans less). A fleet whose ships have disengaged breaks off by emergency FTL (minister '
                         '2421.03: two fleets went mia_emergency_ftl with no order). The simulation uses the pooled armor + hull '
                         'share, so focused fire makes the first disengagements come earlier than retreat_day says.')}
            if not merged['can_retreat']:
                notes.append('enemy side includes a starbase / platforms: they never retreat; enemy fleets beside them may '
                             'still withdraw (not modelled separately)')
        # Minister 2418: the simulation always started from current HP, but nothing said so, and military_power (below)
        # does not drop with damage. A damaged fleet gets the same fight at full repair next to it.
        rep = _repair_compare(ours, merged, retreat)
        if rep:
            notes.insert(0, rep['note'])
            out['matchup']['if_repaired'] = rep['if_repaired']
        if _condition(merged).get('total_pct', 100) < 90:
            notes.insert(0, 'the enemy starts damaged: ' + _condition_text(_condition(merged)))
        # Cross-check with the game's own military power (it includes tech / tradition / crisis modifiers the simulation
        # leaves out). 2453.02: the sim said we beat a 72k Contingency fleet with 25k power and keep 97%.
        our_pw = sum(_f_float(F.get(x, {}).get('military_power')) for x in ofids)
        en_pw = sum(_f_float(e.get('military_power')) for e in out.get('enemy_fleets') or [])
        if our_pw and en_pw:
            ratio = en_pw / our_pw
            check = {'our_military_power': round(our_pw), 'enemy_military_power': round(en_pw), 'enemy_to_us': round(ratio, 2),
                     'note': 'military_power does not drop with damage: a damaged fleet is weaker than this ratio says'}
            if (ratio >= 1.5 and verdict.startswith('we win')) or (ratio <= 0.67 and verdict.startswith('we lose')):
                check['WARNING'] = ('the simulation disagrees with the game military power, which includes damage / fire-rate / '
                                    'crisis modifiers the simulation ignores - trust the power ratio over the simulated verdict')
            out['matchup']['power_check'] = check
    out['unknown'] = unknown
    out['not_modelled'] = ['tech / tradition / commander / doctrine damage and fire-rate bonuses (CSV base values for both sides)',
                           "regen RATING (percent) modifiers - only the components' Daily Regen is simulated",
                           'point defense / flak interception of missiles and strike craft',
                           'approach / range closing and formation', 'combat timing assumes 10 ticks per day']
    if enemy_groups and not out['matchup'].get('retreat_rules'):
        out['not_modelled'].append('disengagement / forced retreat (the game defines could not be read)')
    elif enemy_groups:
        out['not_modelled'].append('per-ship disengage chances, friendly-territory x1.25, no-retreat doctrines / traits, '
                                   'ships lost or damaged in the emergency jump (COMBAT_EMERGENCY_FTL_*)')
    return out


_STATION_SIZES = ('starbase_', 'mining_station', 'research_station', 'observation_station')


@action('ship_design_details', '我方舰船设计详情（只读）：每个设计的尺寸、全部组件（武器带伤害类型 / 平均伤害 / 射程 / 对护盾 / 装甲倍率和穿透，'
        '工具组件带护甲 / 护盾 / 闪避等修正）、用这个设计的现役船数和实际船体 / 装甲 / 护盾。改装前看。'
        'Includes designs with no ship built yet; current_design = new ships are built from it. Starbases and mining / '
        'research stations only when design_id or ship_size asks for them',
        params={'design_id': '只看这个设计（可选）', 'ship_size': '只看这个尺寸（可选，如 cruiser）'})
def _ship_design_details(ctx, design_id=None, ship_size=None) -> dict:
    from collections import Counter
    from .localisation import render
    s = ctx.snapshot(60)
    me = str(s.player_country_id())
    _, c = s.country(me)
    S = s._section('ships') or {}
    used = Counter()
    sample = {}
    for x in _as_list_any((c.get('fleets_manager') or {}).get('owned_fleets')):
        fid = str(x.get('fleet')) if isinstance(x, dict) else None
        for shid in _fleet_ships(s, fid):
            d = str(((S.get(shid) or {}).get('ship_design_implementation') or {}).get('design'))
            used[d] += 1
            sample.setdefault(d, shid)
    # Minister 2306.01: a new hull has no ship in service yet, and its design is the one to check before the first order.
    current = {str(did) for did, _ in _designs_of(s)}
    out, sizes, stations = [], set(), Counter()
    for did in sorted(current | set(used)):
        design = _design(s, did)
        if not isinstance(design, dict) or not design:
            continue
        comps, size = _design_components(design)
        sizes.add(str(size))
        if design_id is not None and did != str(int(design_id)):
            continue
        if ship_size and size != ship_size:
            continue
        if design_id is None and not ship_size and str(size).startswith(_STATION_SIZES):
            stations[size] += 1
            continue
        rows = []
        for k in comps:
            r = _weapon_row(k)
            if r:
                rows.append({'component': k, 'type': r['type'], 'avg_damage': round(r['avg_damage'], 1), 'per_day': round(r['per_day'], 1),
                             'range': r['range'], 'accuracy': r['accuracy'], 'tracking': r['tracking'],
                             'vs_shields': f"x{r['shield_damage']} pen {r['shield_penetration']:.0%}",
                             'vs_armor': f"x{r['armor_damage']} pen {r['armor_penetration']:.0%}", 'vs_hull': f"x{r['hull_damage']}"})
            else:
                mod = (components().get(k) or {}).get('modifier') or {}
                rows.append({'component': k, 'modifier': {m: v for m, v in mod.items() if any(x in m for x in ('armor', 'shield', 'evasion', 'hull', 'speed', 'regen'))}})
        p = ship_profile(s, sample[did]) if did in sample else None
        out.append({'design_id': int(did) if did.isdigit() else did, 'name': render(design.get('name')), 'ship_size': size, 'ships_in_service': used[did],
                    'current_design': did in current, 'auto_design': design.get('auto_gen_design') == 'yes', **design_build_cost(design), 'components': rows,
                    'sample_ship': {k: p[k] for k in ('hull_max', 'armor_max', 'shields_max', 'evasion', 'speed')} if p else None})
    res = {'snapshot_date': s.date, 'designs': out,
           'note': 'weapon numbers are base values from weapon_components.csv (tech bonuses not included); sample_ship = an actual '
                   'ship of that design (null: none built yet); current_design false = only older ships still use it; '
                   'build_cost_estimate = sections + components from the game files, before our cost modifiers'}
    if stations:
        res['station_designs_left_out'] = dict(stations)
    if not out:
        asked = ', '.join(f'{k} {v}' for k, v in (('design_id', design_id), ('ship_size', ship_size)) if v is not None)
        res['no_match'] = f'no design of ours matches {asked or "the request"}; our ship sizes: {", ".join(sorted(sizes))}'
    return res


# ---------------- Siege progress / combat log (2026-12-02, minister 2416: Deneb fortress showed power 4421 for 3 months while
# its armor and shields were at 0 - military_power does not drop with damage; and 8 ships were lost without knowing to what) ----
def hp_status(s, fid) -> dict | None:
    """Current / max hull, armor, shields of a fleet (sum over its ships) and the percentages. From the save."""
    ships = _fleet_ships(s, fid)
    if not ships:
        return None
    g = group_profile(s, ships, str(fid))

    def pct(cur, mx):
        return round(100 * cur / mx) if mx else None
    return {'ships': g['ships'], 'hull_pct': pct(g['hull'], g['hull_max']), 'armor_pct': pct(g['armor'], g['armor_max']),
            'shields_pct': pct(g['shields'], g['shields_max']), 'hull': g['hull'], 'hull_max': g['hull_max'],
            'armor': g['armor'], 'armor_max': g['armor_max'], 'shields': g['shields'], 'shields_max': g['shields_max']}


def _ship_hp(s, ship_id) -> dict | None:
    """hp_status for a single ship (a starbase's station): current / max and % of hull, armor, shields."""
    if ship_id is None or not isinstance((s._section('ships') or {}).get(str(ship_id)), dict):
        return None
    g = group_profile(s, [str(ship_id)], str(ship_id))

    def pct(cur, mx):
        return round(100 * cur / mx) if mx else None
    return {k: v for x in ('hull', 'armor', 'shields')
            for k, v in ((x, g[x]), (x + '_max', g[x + '_max']), (x + '_pct', pct(g[x], g[x + '_max'])))}


def hp_text(h: dict | None) -> str:
    if not h:
        return ''
    parts = [f"{k[0].upper()} {h[k + '_pct']}%" for k in ('hull', 'armor', 'shields') if h.get(k + '_pct') is not None]
    return ' [' + ' '.join(parts) + ']' if parts else ''


def hp_visible(s, fid, our_fighting: set) -> bool:
    """Our fleets always; another empire's fleet / starbase only while it fights one of ours (the battle shows its health
    bars) or with military intel tier >= 2; non-empire hostiles when in sight."""
    owner = _fleet_owner(s, fid)
    me = str(s.player_country_id())
    if owner == me:
        return True
    f = _fleet_entry(s, fid)
    opp = {str(x.get('fleet')) for x in _as_list_any((f.get('combat') or {}).get('in_combat_with')) if isinstance(x, dict)}
    if opp & our_fighting or str(fid) in {o for o in our_fighting}:
        return True
    ok, _ = _can_see_details(s, owner) if owner else (False, '')
    return ok and _combat_fleet_system(s, fid) in _vision(s)


@action('combat_log', '我方舰队的战斗记录（只读，游戏自己记的最近一场战斗，等同舰队界面的战斗统计）：对手（舰队名、船型、数量）、'
        '谁打了我们多少（按对手和武器分：船体 / 装甲 / 护盾伤害）、我们打出去多少、命中率；外加我方和对手当前的船体 / 装甲 / 护盾百分比'
        '（对手只在正和我方交战、或军事情报 >= 2 时给）。围攻时看进度、看是谁在掉我们的船',
        params={'fleet_id': '我方舰队 ID', 'max_age_s': '快照最大陈旧秒数，默认 30'})
def _combat_log(ctx, fleet_id, max_age_s: float = 30) -> dict:
    s = ctx.snapshot(max_age_s)
    fid = str(int(fleet_id))
    if _fleet_owner(s, fid) != str(s.player_country_id()):
        raise ValueError(f'舰队 {fid} 不是我方舰队')
    f = _fleet_entry(s, fid)
    cs = (f.get('fleet_stats') or {}).get('combat_stats') or {}
    enemies = [{'index': i, 'fleet_id': e.get('fleet'), 'name': e.get('fleet_name'), 'country': e.get('country_name'),
                'ship_sizes': dict(zip(_as_list_any(e.get('ship_size_key')), [int(x) for x in _as_list_any(e.get('ship_size_count'))])),
                'lost': dict(zip(_as_list_any(e.get('ship_size_key')), [int(x) for x in _as_list_any(e.get('ship_size_count_lost'))]))}
               for i, e in enumerate(_as_list_any(cs.get('enemy'))) if isinstance(e, dict)]

    def dmg(rows):
        out = {}
        for r in _as_list_any(rows):
            if not isinstance(r, dict):
                continue
            k = (int(r.get('fleet_index') or 0), r.get('template'))
            d = out.setdefault(k, {'hull': 0.0, 'armor': 0.0, 'shields': 0.0})
            d['hull'] += _f_float(r.get('damage_hitpoints'))
            d['armor'] += _f_float(r.get('damage_armor'))
            d['shields'] += _f_float(r.get('damage_shields'))
        rows = [{'enemy_index': k[0], 'weapon': k[1], 'type': damage_type(k[1] or ''), **{x: round(v) for x, v in d.items()}}
                for k, d in out.items()]
        rows.sort(key=lambda r: -(r['hull'] + r['armor'] + r['shields']))
        return rows
    inc = dmg(cs.get('damage_incoming'))
    by_enemy = {}
    for r in inc:
        by_enemy[r['enemy_index']] = by_enemy.get(r['enemy_index'], 0) + r['hull'] + r['armor'] + r['shields']
    our_fighting = {fid}
    opp_hp = {}
    for e in enemies:
        if e['fleet_id'] and hp_visible(s, e['fleet_id'], our_fighting | {str(x.get('fleet')) for x in _as_list_any((f.get('combat') or {}).get('in_combat_with')) if isinstance(x, dict)}):
            opp_hp[str(e['fleet_id'])] = hp_status(s, e['fleet_id'])
    me = hp_status(s, fid)
    # minister 2665.08: fleet_stats.combat_stats.date (and fleet combat.start_date) read 0.01.01 for every fleet in 4.6.2 dumps
    # while the ships' last_combat_activity keeps the real date; report the ships' date, and the stats date only as a field
    stats_date = cs.get('date')
    ship_date = ships_last_combat(s, fid)
    stats_ok = bool(stats_date) and (_repair_date_days(stats_date) or 0) > 366
    out_date = ship_date if ship_date else (stats_date if stats_ok else None)
    note = ('the game keeps the latest combat of this fleet; enemy_index ties weapons to the enemies list. '
            'military_power does not drop with damage - watch hull / armor / shield %. last_combat_date is the latest '
            "last_combat_activity of the fleet's ships")
    if not stats_ok and (enemies or cs.get('damage_incoming') or cs.get('damage_outgoing')):
        note += f'; the fleet combat record carries no usable date ({stats_date!r}), so its enemies / damage may be older'
    if not (enemies or cs.get('damage_incoming') or cs.get('damage_outgoing')):
        note = ('NO COMBAT RECORD: the save holds no enemies or damage for this fleet. That does not mean it never fought'
                + (f' (its remaining ships last fought on {ship_date})' if ship_date else '')
                + ': ships lost in a battle leave no trace here')
    return {'snapshot_date': s.date, 'fleet_id': int(fid), 'last_combat_date': out_date, 'combat_record_date': stats_date,
            'our_now': me, 'enemies': enemies,
            'damage_taken_by_enemy': [{**e, 'total_damage_to_us': round(by_enemy.get(e['index'], 0))} for e in enemies if by_enemy.get(e['index'])],
            'damage_taken_by_weapon': inc[:15], 'damage_dealt_by_weapon': dmg(cs.get('damage_outgoing'))[:15],
            'enemy_hp_now': opp_hp, 'note': note}


def ships_last_combat(s, fid) -> str | None:
    """Latest last_combat_activity over the fleet's ships (the per-ship date the game keeps up to date)."""
    S = s._section('ships') or {}
    ds = [x.get('last_combat_activity') for x in (S.get(str(i)) for i in _fleet_ships(s, str(fid)))
          if isinstance(x, dict) and x.get('last_combat_activity')]
    ds = [d for d in ds if (_repair_date_days(d) or 0) > 366]
    return max(ds, key=lambda d: _repair_date_days(d) or 0, default=None)


# Starbase engagement (minister 2666.03: three aggressive fleets of ours in Gozam 554 beside the NEX citadel, no combat for
# weeks; "can a tool tell us WHY?"). Dump 2666.04.01 (fog off, RE): no fleet had combat.in_combat_with, the citadel at full
# health; every weapon of our three fleets held a target (targeting_module.target, type 0 = ship id) that was a destroyed
# ship (`<id> = none`) or a ship in another system, none the citadel; the citadel's own guns aimed at destroyed ships too.
# So the fight is stalled on stale targets, not out of range (2nd Fleet sat ~14 units from the station). What makes the
# game pick a new target is engine code: TODO(RE). Weapon shots_fired is cumulative; a rise between two calls = firing.
ENGAGEMENT_HISTORY_KEEP = 6
NO_TARGET_ID = '4294967295'


def _engagement_history_path():
    return _repair_history_path().with_name('starbase_engagement_history.json')


def _engagement_history(update: dict | None = None) -> dict:
    """{fleet id: [[date, shots_fired total, x, y, orbit planet, order_id], ...]} (entries written before 2666.07 hold only date
    and shots); with update {fleet id: (date, shots, x, y, orbit, order_id)} append and write back."""
    import json
    p = _engagement_history_path()
    try:
        h = json.loads(p.read_text(encoding='utf-8'))
        h = h if isinstance(h, dict) else {}
    except Exception:  # noqa: BLE001
        h = {}
    if update:
        for fid, entry in update.items():
            date = entry[0]
            lst = [x for x in h.get(str(fid)) or [] if isinstance(x, list) and len(x) >= 2 and x[0] != date]
            lst.append(list(entry))
            h[str(fid)] = lst[-ENGAGEMENT_HISTORY_KEEP:]
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(h), encoding='utf-8')
        except OSError:
            pass
    return h


def _coord_xy(f):
    c = ((f or {}).get('movement_manager') or {}).get('coordinate') or {}
    try:
        return float(c['x']), float(c['y'])
    except (KeyError, TypeError, ValueError):
        return None


def fleet_movement(f) -> dict:
    """Own fleet's movement facts from the save: movement_manager.state (move_idle / moving ...), the date its path was last
    computed, the current order's kind and target (4294967295 = none), and order_id (the game raises it with every order)."""
    mm = (f or {}).get('movement_manager') or {}
    co = (f or {}).get('current_order')
    kind, tgt, ret = None, None, None
    if isinstance(co, dict) and co:
        kind = next(iter(co))
        body = co.get(kind)
        t = body.get('target') if isinstance(body, dict) else None
        tgt = None if t in (None, NO_TARGET_ID) or isinstance(t, dict) else str(t)
        rc = body.get('return_coordinate') if isinstance(body, dict) else None
        rt = (rc.get('target') or {}) if isinstance(rc, dict) else {}
        if isinstance(rt, dict) and rt.get('id') not in (None, NO_TARGET_ID):
            ret = f"{'planet' if str(rt.get('type')) == '2' else 'object'} {rt.get('id')}"
    try:
        oid = int((f or {}).get('order_id'))
    except (TypeError, ValueError):
        oid = None
    lj = mm.get('last_ftl_jump') if isinstance(mm.get('last_ftl_jump'), dict) else {}
    frm = lj.get('from') if isinstance(lj.get('from'), dict) else {}
    jump_from = str(frm['origin']) if frm.get('origin') not in (None, NO_TARGET_ID) else None
    jump_to = str(lj['to']) if lj.get('to') not in (None, NO_TARGET_ID) else None
    return {'state': mm.get('state'), 'path_date': (mm.get('path') or {}).get('date') if isinstance(mm.get('path'), dict)
            else None, 'current_order': kind, 'order_target': tgt, 'returns_to': ret, 'order_id': oid,
            'last_jump_from_system': jump_from, 'last_jump_to_system': jump_to,
            # the save stores no date for the jump; its departure point identifies it between two calls
            'last_jump_key': f"{jump_from}:{frm.get('x')}:{frm.get('y')}:{jump_to}" if jump_from or jump_to else None}


def movement_since(prev, pos, orbit, order_id, date, mv: dict | None = None) -> dict | None:
    """Compare a history entry [date, shots, x, y, orbit, order_id, last_jump_key] with now (minister 2666.07: 3rd Fleet
    ordered to another body on 06.02 showed orbit null and the same distance on 07.01 - did it move at all?). With mv
    (fleet_movement now): journey_ended_after = an idle fleet's path date (the end of its last journey) falls after the
    previous call, jumped = its last FTL jump differs from the one stored then (minister 2667.04: 1st Fleet went to another
    system and back between two calls, position equal at both)."""
    if not prev or len(prev) < 6:
        return None
    out = {'since': prev[0]}
    if pos and prev[2] is not None and prev[3] is not None:
        out['moved'] = round(math.dist(pos, (float(prev[2]), float(prev[3]))), 1)
    out['orbit_before'], out['orbit_now'] = prev[4], orbit
    if order_id is not None and prev[5] is not None:
        out['orders_given'] = max(0, order_id - int(prev[5]))
    if mv:
        pd = mv.get('path_date')
        if mv.get('state') == 'move_idle' and pd:
            out['journey_ended_after'] = str(pd) > str(prev[0])
            if out['journey_ended_after']:
                out['journey_ended'] = pd
        if len(prev) >= 7 and prev[6] is not None and mv.get('last_jump_key') is not None:
            out['jumped'] = mv['last_jump_key'] != prev[6]
        if out.get('jumped') or out.get('journey_ended_after'):
            out['last_jump_from_system'] = mv.get('last_jump_from_system')
    return out


def fleet_weapon_targets(s, fid, station_ships: set, sid: str) -> dict:
    """What our fleet's weapons aim at (the save's targeting_module.target per weapon): counts of station / hostile ship in
    this system / ship elsewhere / gone (destroyed) / no target / other type, plus the cumulative shots_fired."""
    S = s._section('ships') or {}
    out = {'weapons': 0, 'at_station': 0, 'at_ship_here': 0, 'at_ship_elsewhere': 0, 'at_gone_ship': 0, 'no_target': 0,
           'other_target': 0, 'shots_fired_total': 0}
    for shid in _fleet_ships(s, fid):
        sh = S.get(str(shid))
        if not isinstance(sh, dict):
            continue
        for sec in _as_list_any(sh.get('section')):
            for w in _as_list_any(sec.get('weapon') if isinstance(sec, dict) else None):
                if not isinstance(w, dict):
                    continue
                out['weapons'] += 1
                try:
                    out['shots_fired_total'] += int(float(w.get('shots_fired') or 0))
                except ValueError:
                    pass
                t = (w.get('targeting_module') or {}).get('target') if isinstance(w.get('targeting_module'), dict) else None
                tid = str((t or {}).get('id')) if isinstance(t, dict) and t.get('id') is not None else None
                if tid is None or tid == NO_TARGET_ID:
                    out['no_target'] += 1
                elif str((t or {}).get('type')) != '0':
                    out['other_target'] += 1
                elif tid in station_ships:
                    out['at_station'] += 1
                else:
                    tgt = S.get(tid)
                    if not isinstance(tgt, dict):
                        out['at_gone_ship'] += 1
                    elif _combat_fleet_system(s, tgt.get('fleet')) == sid:
                        out['at_ship_here'] += 1
                    else:
                        out['at_ship_elsewhere'] += 1
    return out


def _fleet_weapon_ranges(s, fid):
    rs = [r['range'] for p in (ship_profile(s, x) for x in _fleet_ships(s, fid)) if p
          for r in (_weapon_row(k) for k in p['weapons']) if r and r.get('range')]
    return (min(rs), max(rs)) if rs else (None, None)


@action('starbase_engagement', 'Why a hostile starbase is not fighting our fleets (read-only, fog-respecting; minister 2666.03). '
        'Per system with our warfleets beside a hostile armed starbase that is not disabled: the station (country, level, '
        'power, orbit body, disabled), whether we are at war with its controller, and per fleet of ours: stance, orbit body, '
        'distance to the station vs our weapon ranges, in combat or not, last ship combat, what our weapons aim at (station / '
        'hostile ship here / ship elsewhere / destroyed ship / none: the game keeps each weapon\'s last target) and shots fired '
        'since the previous call of this action (the save\'s cumulative shots_fired; call again a few days later). Verdict lines '
        'name the likely stall, including NOT MOVED (orders given since the previous call, position unchanged). '
        'distance_to_station uses the map position (movement_manager.coordinate); whether its units equal weapon range is '
        'TODO(RE). fleet.combat.coordinate is not a position: it is where the fleet\'s last battle took place',
        params={'system_id': 'optional: only this system (default: every system where a warfleet of ours sits beside one)',
                'max_age_s': 'snapshot max age in seconds, default 60'})
def _starbase_engagement(ctx, system_id=None, max_age_s: float = 60) -> dict:
    from .actions_war import _fleet_orbit_planet, _hostile_starbases, hostile_to_us
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    _, c = s.country(me)
    F = s._section('fleet') or {}
    S = s._section('ships') or {}
    ours = [str(x.get('fleet')) for x in _as_list_any(((c or {}).get('fleets_manager') or {}).get('owned_fleets'))
            if isinstance(x, dict)]
    ours = [f for f in ours if isinstance(F.get(f), dict) and F[f].get('ship_class') in (None, 'shipclass_military')
            and _f_float(F[f].get('military_power')) > 0]
    by_sys = {}
    for fid in ours:
        sid = _combat_fleet_system(s, fid)
        if sid not in (None, NO_TARGET_ID):
            by_sys.setdefault(sid, []).append(fid)
    if system_id is not None:
        by_sys = {str(int(system_id)): by_sys.get(str(int(system_id)), [])}
    hostile = {str(x) for x in hostile_to_us(s)}
    hist = _engagement_history()
    upd, systems = {}, []
    for sb in _hostile_starbases(s, set(by_sys)):
        sid = str(sb['system_id'])
        sf = F.get(str(sb['fleet_id'])) or {}
        station_ships = {str(x) for x in _as_list_any(sf.get('ships'))}
        disabled = any(isinstance(S.get(x), dict) and S[x].get('disabled') == 'yes' for x in station_ships)
        spos = _coord_xy(sf)
        in_combat_with = {str(x.get('fleet')) for x in _as_list_any((sf.get('combat') or {}).get('in_combat_with'))
                          if isinstance(x, dict)}
        row = {'system_id': int(sid), 'system': s._system_name(sid),
               'starbase': {'fleet_id': sb['fleet_id'], 'country': sb['country'], 'country_id': sb['country_id'],
                            'level': sb.get('level'), 'power': sb['power'], 'orbit_planet': _fleet_orbit_planet(sf),
                            'disabled': disabled},
               'hostile_to_us': str(sb['country_id']) in hostile, 'fleets': [], 'verdict': []}
        for fid in by_sys.get(sid, []):
            f = F[fid]
            pos = _coord_xy(f)
            dist = round(math.dist(pos, spos), 1) if pos and spos else None
            lo, hi = _fleet_weapon_ranges(s, fid)
            tg = fleet_weapon_targets(s, fid, station_ships, sid)
            prev = next((x for x in reversed(hist.get(fid) or []) if x[0] != s.date), None)
            mv = fleet_movement(f)
            orbit = _fleet_orbit_planet(f)
            fr = {'fleet_id': int(fid), 'name': render(f.get('name')) or fid, 'stance': f.get('fleet_stance') or 'passive',
                  'orbit_planet': orbit, 'distance_to_station': dist,
                  'movement': mv,
                  'weapon_range_min': lo, 'weapon_range_max': hi,
                  'in_combat_with_station': fid in in_combat_with or any(
                      str(x.get('fleet')) == str(sb['fleet_id']) for x in _as_list_any((f.get('combat') or {}).get('in_combat_with'))
                      if isinstance(x, dict)),
                  'last_ship_combat': ships_last_combat(s, fid), 'weapon_targets': tg}
            if prev:
                fr['shots_since_last_call'] = {'since': prev[0], 'shots': tg['shots_fired_total'] - int(prev[1])}
            ms = movement_since(prev, pos, orbit, mv['order_id'], s.date, mv)
            if ms:
                fr['movement_since_last_call'] = ms
            upd[fid] = (s.date, tg['shots_fired_total'], pos[0] if pos else None, pos[1] if pos else None, orbit,
                        mv['order_id'], mv['last_jump_key'])
            row['fleets'].append(fr)
            w = tg['weapons']
            stale = tg['at_gone_ship'] + tg['at_ship_elsewhere']
            if w and not tg['at_station'] and not tg['at_ship_here'] and not fr['in_combat_with_station']:
                row['verdict'].append(
                    f"{fr['name']} ({fid}): STALE TARGETS - none of its {w} weapons aims at the station or a hostile ship "
                    f"here ({tg['at_gone_ship']} at destroyed ships, {tg['at_ship_elsewhere']} at ships in other systems, "
                    f"{tg['no_target']} without a target); the game is not fighting the station with this fleet")
            elif stale and tg['at_station']:
                row['verdict'].append(f"{fr['name']} ({fid}): {tg['at_station']} of {w} weapons aim at the station, {stale} "
                                      f"still hold stale targets")
            if dist is not None and hi and dist > hi:
                row['verdict'].append(f"{fr['name']} ({fid}): {dist} from the station, beyond its longest weapon range {hi}")
            travelled = ms and (ms.get('jumped') or ms.get('journey_ended_after'))
            if ms and ms.get('moved') == 0 and travelled:
                via = (f"last FTL jump from system {ms['last_jump_from_system']}" if ms.get('jumped')
                       and ms.get('last_jump_from_system') else
                       f"journey ended {ms['journey_ended']}" if ms.get('journey_ended') else 'a new journey')
                row['verdict'].append(
                    f"{fr['name']} ({fid}): WENT AND CAME BACK - same position as on {ms['since']}, but it travelled since "
                    f"({via}"
                    + (f"; journey ended {ms['journey_ended']}" if ms.get('jumped') and ms.get('journey_ended') else '')
                    + "); the moves happened")
            elif ms and ms.get('orders_given') and ms.get('moved') == 0:
                ruled_out = ms.get('journey_ended_after') is False and ms.get('jumped') is not True
                row['verdict'].append(
                    f"{fr['name']} ({fid}): NOT MOVED - {ms['orders_given']} order(s) given since {ms['since']} but its "
                    f"position is unchanged (orbit {ms['orbit_before']} -> {ms['orbit_now']}; now {mv['state']}, "
                    f"{mv['current_order']}"
                    + (f", returns to {mv['returns_to']}" if mv['returns_to'] else '')
                    + (f") - no journey ended since {ms['since']} (its last ended {mv['path_date']}), so it did not go "
                       "and come back: the move did not happen, or the orders were stance changes" if ruled_out else
                       ") - the move did not happen, or the fleet went and came back (the save does not show which)")
                    + ". A stance change also raises the order count and moves nothing (2666.11: 2nd Fleet passive -> "
                      "aggressive); the save does not say which kind of order it was")
            elif ms and ms.get('moved') == 0 and ms['orbit_before'] != ms['orbit_now']:
                row['verdict'].append(f"{fr['name']} ({fid}): orbit {ms['orbit_before']} -> {ms['orbit_now']} but its "
                                      f"position is unchanged since {ms['since']}: it has not moved yet")
            sl = fr.get('shots_since_last_call')
            if sl and sl['shots'] == 0:
                row['verdict'].append(f"{fr['name']} ({fid}): fired no shot since {sl['since']}")
        if disabled:
            row['verdict'].append('the station is disabled: it does not fight until it recovers')
        if any('STALE TARGETS' in v for v in row['verdict']):
            row['what_to_try'] = ('the game picks targets itself; a new move order reopened contact once (2665.12) and failed once '
                                  '(2666.03): move the fleet to another body here and back, then call this again a few days '
                                  'later and see whether at_station / shots_since_last_call rise (not verified)')
        if not row['fleets']:
            row['verdict'].append('no warfleet of ours in this system')
        systems.append(row)
    _engagement_history(upd)
    out = {'snapshot_date': s.date, 'systems': systems}
    if not systems:
        out['note'] = ('no visible hostile armed starbase in a system with a warfleet of ours'
                       + (f' (system {system_id})' if system_id is not None else ''))
    return out


# Repair (minister gap 2408.04: fleet 1514 at Saphiban, starbase 28, H70% / A59% did not repair).
# Game files 4.6.2: static modifier ship_orbit_repair (hull / armor regen +40%) is "Applied when the ship is orbiting a planet
# where repairs are possible"; starbase buildings give orbit_modifier ship_repair_hull_mult / armor_mult. Which orbits count
# as "repairs possible" is engine code: TODO(RE). The history kept here shows whether hp actually rises.
REPAIR_HISTORY_KEEP = 8
# localisation concept_shipyard_repairs (4.6.2): ships "in orbit of, or docked with, allied starbases and shipyards" get hull /
# armor regen +40, out of combat only, so always with the x5 out-of-combat bonus (defines OUT_OF_COMBAT_*_REGEN_MULT = 5).
# concept_regeneration: 1 regen point = 0.01% of max per day -> 40 * 0.01% * 5 = 2% of max per day, before building mults.
ORBIT_REPAIR_PCT_PER_DAY = 2.0


def _repair_history_path():
    import os
    import tempfile
    from pathlib import Path
    return Path(os.environ.get('LOCALAPPDATA') or tempfile.gettempdir()) / 'stellaris_mcp' / 'repair_history.json'


def _repair_history_update(rows: list, date: str) -> dict:
    import json
    p = _repair_history_path()
    try:
        h = json.loads(p.read_text(encoding='utf-8'))
        h = h if isinstance(h, dict) else {}
    except Exception:  # noqa: BLE001
        h = {}
    for r in rows:
        lst = [x for x in h.get(str(r['fleet_id'])) or [] if isinstance(x, list) and len(x) == 3 and x[0] != date]
        lst.append([date, r['hull_pct'], r['armor_pct']])
        h[str(r['fleet_id'])] = lst[-REPAIR_HISTORY_KEEP:]
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(h), encoding='utf-8')
    except OSError:
        pass
    return h


def _repair_expectation(row: dict) -> dict:
    """What the game's own repair rule predicts for this fleet, and a warning when the HP contradicts it."""
    low = min(x for x in (row.get('hull_pct'), row.get('armor_pct'), 100.0) if x is not None)
    if low >= 99.5:
        return {}
    if row.get('moving') and not row.get('stuck_combat_record'):
        return {'repair_expected': False, 'repair_reason': 'moving: shipyard repairs need the fleet in orbit'
                + ('' if row.get('heading_to_repair_dock') else '; the destination is not a repairing starbase of ours')}
    fix = 'run_action send_to_repair {"fleet_id": %s}' % row.get('fleet_id', '<fleet_id>')
    if not row.get('our_starbase_here') and not row.get('stuck_combat_record'):
        return {'repair_expected': False, 'fix': fix,
                'repair_reason': 'no starbase of ours in this system (component Daily Regen only)'}
    stuck = row.get('stuck_combat_record')
    if stuck:
        return {'repair_expected': False, 'fix': fix,
                'repair_reason': f"the fleet's combat record never closed (combat started {stuck['start_date']}, {stuck['days']} "
                                 'days ago, no opponent left). Campaign 9 fleets with such a record did not repair, but none of '
                                 'them was docked either (correlation, TODO(RE)): send_to_repair (the Repair button) docks it'}
    sb = row['our_starbase_here']
    if not sb.get('can_repair', True):  # rows without the field (older callers) keep the old answer
        why = ('its station is disabled' if sb.get('station_disabled') else
               f"{sb.get('level')} does not repair: the game repairs at starport level or above, or with a waystation repair bay")
        return {'repair_expected': False, 'fix': fix, 'repair_reason': f'our starbase here does not repair ships ({why})'}
    if not row.get('at_our_starbase'):
        return {'repair_expected': False, 'fix': fix,
                'repair_reason': 'not docked at our starbase (orbiting its planet is not docking and does not repair): '
                                 'send_to_repair presses the Repair button, which docks the fleet'}
    days = math.ceil((100 - low) / ORBIT_REPAIR_PCT_PER_DAY)
    out = {'repair_expected': True, 'repair_reason': f'docked at our starbase: at least {ORBIT_REPAIR_PCT_PER_DAY:g}% of max '
                                                       'hull / armor per day out of combat', 'expected_full_in_days': days}
    since = row.get('days_since_damage')
    if since is not None and since > days + 30:
        out['warning'] = (f'by the game rule this fleet should have been fully repaired about {since - days} days ago (damaged '
                          f'{since} days ago, ~{days} days of repair needed) but it is still at hull {row.get("hull_pct")}% / armor '
                          f'{row.get("armor_pct")}%: something stops repairs here. Check repairing in the history after a few days; '
                          'try another starbase or a shipyard. Why: engine code, TODO(RE)')
        if row.get('possible_blockers'):  # only listed when the HP already contradicts the rule
            out['warning'] += ('. Conditions here that the documented rule does not mention (candidates, none verified): '
                               + '; '.join(b['kind'] for b in row['possible_blockers'])
                               + '. To tell them apart change one at a time and recheck a few days later: '
                               + ' / '.join(b['test'] for b in row['possible_blockers']))
    return out


def _possible_repair_blockers(f: dict, sysid: str, me: str, GO: dict, P: dict, render) -> list[dict]:
    """Conditions at a fleet that the documented repair rule does not mention, seen around fleets that did not repair
    (campaign 9, Procyon 2418: both damaged fleets had both; the undamaged one there gives no contrast). Unverified."""
    from .gamestate import stale_mia_record
    out = []
    mia = stale_mia_record(f)
    if mia:
        out.append({'kind': 'stale_mia_record', 'record': mia,
                    'detail': f'the fleet is back on the map but still carries the retreat record {mia} (common and '
                              'normally harmless; some fleets with it did repair elsewhere)',
                    'test': 'merge_fleets the ships into a fleet without the record, or split_fleet them into a new one'})
    pl = (GO.get(sysid) or {}).get('planet')
    pl = pl if isinstance(pl, list) else ([pl] if pl is not None else [])
    occ = [(str(q), str((P.get(str(q)) or {}).get('controller'))) for q in pl
           if str((P.get(str(q)) or {}).get('owner')) == me and (P.get(str(q)) or {}).get('controller') is not None
           and str((P.get(str(q)) or {}).get('controller')) != me]
    if occ:
        out.append({'kind': 'enemy_occupied_colony_in_system',
                    'planets': [{'planet_id': int(q), 'name': render((P.get(q) or {}).get('name')), 'controller': c} for q, c in occ],
                    'detail': 'a planet of ours in this system is controlled by another country (the starbase itself '
                              'still repaired at Procyon 2418.07 - 2419.01)',
                    'test': 'retake the planet with armies, or move the fleet to a starbase with no occupied planet'})
    return out


def _repair_date_days(d) -> int | None:
    try:
        y, m, dd = (int(x) for x in str(d).split('.'))
        return y * 360 + (m - 1) * 30 + (dd - 1)
    except (TypeError, ValueError):
        return None


# common/game_rules/00_rules.txt can_orbitable_repair_ships (4.6.2): a starbase repairs ships at starport size or above (or as
# a deep space citadel / juggernaut / mercenary enclave / arkship, or with the module waystation_repair_bay), and only while its
# station is not disabled. Outposts never repair. Mega shipyards also repair (not modelled here).
_NO_REPAIR_LEVELS = {'starbase_level_outpost'}
_REPAIR_MODULES = {'waystation_repair_bay'}


def _starbase_docks(s) -> dict:
    """{system_id: {starbase_id, level, modules, buildings, station_orbits_planet, station_disabled, can_repair}} for our
    starbases. can_repair applies the game rule above."""
    from .actions_fleets import _our_starbases
    F = s._section('fleet') or {}
    S = s._section('ships') or {}
    SBB = s._section('starbase_buildings') or {}
    out = {}
    for sbid, d in _our_starbases(s).items():
        e = d['entry'] if isinstance(d.get('entry'), dict) else {}
        st_ship = S.get(str(e.get('station'))) or {}
        st_orbit = (((F.get(str(st_ship.get('fleet'))) or {}).get('movement_manager') or {}).get('orbit') or {})
        st_planet = (st_orbit.get('orbitable') or {}).get('planet') if isinstance(st_orbit, dict) else None
        blds = []
        for b in (e.get('buildings') or {}).values() if isinstance(e.get('buildings'), dict) else _as_list_any(e.get('buildings')):
            blds.append((SBB.get(str(b)) or {}).get('type') if str(b).isdigit() and SBB else b)
        mods = list((e.get('modules') or {}).values()) if isinstance(e.get('modules'), dict) else _as_list_any(e.get('modules'))
        disabled = st_ship.get('disabled') == 'yes'
        sized = e.get('level') is not None and e.get('level') not in _NO_REPAIR_LEVELS
        out[d['system_id']] = {'starbase_id': int(sbid), 'level': e.get('level'), 'modules': [m for m in mods if m],
                               'buildings': [b for b in blds if b],
                               'station_orbits_planet': str(st_planet) if st_planet is not None else None,
                               'station_disabled': disabled,
                               'can_repair': bool((sized or _REPAIR_MODULES & set(mods)) and not disabled)}
    return out


def _nearest_repair_dock(s, sysid, docks: dict, avoid: set | None = None) -> dict | None:
    """The nearest of our repairing starbases from a system, by hyperlane jumps: {system_id, system, jumps, planet_id, ...}."""
    from .localisation import render
    if not sysid or not str(sysid).isdigit() or str(sysid) == '4294967295':
        return None
    ok = {k: v for k, v in docks.items() if v.get('can_repair') and v.get('station_orbits_planet') and k not in (avoid or set())}
    if not ok:
        return None
    J = s.jumps_from([str(sysid)])
    best = min((k for k in ok if k in J), key=lambda k: (J[k], int(k)), default=None)
    if best is None:
        return None
    GO = s._section('galactic_object') or {}
    d = ok[best]
    return {'system_id': int(best), 'system': render((GO.get(best) or {}).get('name')), 'jumps': J[best],
            'planet_id': int(d['station_orbits_planet']), 'starbase_id': d['starbase_id'], 'level': d['level']}


def game_repair_order(f: dict) -> dict | None:
    """The game's own Repair order on a fleet (current_order.repair_fleet_order, what send_to_repair / the Repair button
    issue), else None. The game picks the dock itself, allied ones included (exclude_allied = no): live 2454, the 2nd 727
    docked at starbase 468 in Sanach, not ours (fog hides its level), under such an order. {can_reach, exclude_allied}."""
    o = f.get('current_order')
    r = o.get('repair_fleet_order') if isinstance(o, dict) else None
    if not isinstance(r, dict):
        return None
    return {'can_reach': r.get('can_reach') != 'no', 'exclude_allied': r.get('exclude_allied') == 'yes'}


def repair_gap(s, f: dict, fleets: dict, docks: dict) -> dict | None:
    """Why a (damaged) fleet of ours is not repairing by the game rule, or None when it is docked at / heads to a repairing
    starbase of ours, or is under the game's own Repair order that can reach its dock (the game's dock may be an ally's):
    {why, stuck, dock (nearest repairing starbase or None), as_of (snapshot date)}."""
    from .gamestate import stuck_combat_record
    mm = f.get('movement_manager') or {}
    sysid = str((mm.get('coordinate') or {}).get('origin'))
    stuck = stuck_combat_record(f, fleets, s.date)
    order = game_repair_order(f)
    if order and order['can_reach']:
        return None
    if order:
        why = "under the game's Repair order, but the game says it cannot reach its dock"
    elif mm.get('state') not in (None, 'move_idle'):
        dest = str((mm.get('target_coordinate') or {}).get('origin'))
        if (docks.get(dest) or {}).get('can_repair'):
            return None
        why = f"moving to {s._system_name(dest) or dest}, which has no repairing starbase of ours"
    else:
        d = docks.get(sysid)
        if d and d.get('can_repair') and _orbit_starbase(f) == str(d.get('starbase_id')):
            return None
        why = ('idle, no starbase of ours here' if not d else
               'idle, our starbase here does not repair (' + ('station disabled' if d.get('station_disabled') else str(d.get('level'))) + ')'
               if not d.get('can_repair') else "idle in the starbase's system but not docked (orbiting the planet does not repair)")
    if stuck:
        why += f"; combat record open since {stuck['start_date']}"
    return {'why': why, 'stuck': stuck, 'dock': _nearest_repair_dock(s, sysid, docks), 'as_of': s.date}


@action('repair_status', 'Fleet repair (read-only): per military fleet of ours, hull / armor / shields % of max, damaged ships, days since '
        'the last damage and the last combat, where it is (moving or orbiting what), whether that system has a starbase of ours '
        '(level, repair-type buildings) and whether the fleet orbits the starbase, plus the hull / armor % history of earlier '
        'calls (repairing = rising). The exact rule for when the game repairs is not known (TODO(RE)); the history is the evidence',
        params={'fleet_id': 'optional: one fleet of ours; default all damaged military fleets',
                'include_full': 'also list undamaged fleets (default false)', 'max_age_s': 'max snapshot age in seconds, default 30'})
def _repair_status(ctx, fleet_id=None, include_full: bool = False, max_age_s: float = 30) -> dict:
    from .gamestate import stuck_combat_record
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    F = s._section('fleet') or {}
    S = s._section('ships') or {}
    P = (s._section('planets') or {}).get('planet') or {}
    GO = s._section('galactic_object') or {}
    _, mc = s.country(me)
    ours = [str(x.get('fleet')) for x in _as_list_any(((mc or {}).get('fleets_manager') or {}).get('owned_fleets')) if isinstance(x, dict)]
    if fleet_id is not None:
        fid = str(int(fleet_id))
        if fid not in ours:
            raise ValueError(f'fleet {fid} is not one of ours')
        ours = [fid]
    today = _repair_date_days(s.date)
    sb_by_sys = _starbase_docks(s)
    rows = []
    for fid in ours:
        f = F.get(fid) or {}
        if f.get('ship_class') != 'shipclass_military':
            continue
        ships = [S.get(x) for x in _fleet_ships(s, fid)]
        ships = [x for x in ships if isinstance(x, dict)]
        if not ships:
            continue
        tot = {k: sum(_f_float(x.get(k)) for x in ships) for k in ('hitpoints', 'max_hitpoints', 'armor_hitpoints', 'max_armor_hitpoints',
                                                                    'shield_hitpoints', 'max_shield_hitpoints')}
        pct = lambda a, b, tot=tot: round(100 * tot[a] / tot[b], 1) if tot[b] else None  # noqa: E731
        damaged = sum(1 for x in ships if _f_float(x.get('hitpoints')) < _f_float(x.get('max_hitpoints')) - 0.5
                      or _f_float(x.get('armor_hitpoints')) < _f_float(x.get('max_armor_hitpoints')) - 0.5)
        if not damaged and not include_full and fleet_id is None:
            continue
        last_dmg = max((x.get('last_damage') for x in ships if x.get('last_damage')), default=None, key=lambda d: _repair_date_days(d) or 0)
        last_cmb = max((x.get('last_combat_activity') for x in ships if x.get('last_combat_activity')), default=None,
                       key=lambda d: _repair_date_days(d) or 0)
        mm = f.get('movement_manager') or {}
        sysid = str((mm.get('coordinate') or {}).get('origin'))
        orb = mm.get('orbit') or {}
        opid = (orb.get('orbitable') or {}).get('planet') if isinstance(orb, dict) else None
        opid = str(opid) if opid is not None else None
        sb = sb_by_sys.get(sysid)
        moving = mm.get('state') not in (None, 'move_idle')
        row = {'fleet_id': int(fid), 'name': render(f.get('name')), 'ships': len(ships), 'damaged_ships': damaged,
               'hull_pct': pct('hitpoints', 'max_hitpoints'), 'armor_pct': pct('armor_hitpoints', 'max_armor_hitpoints'),
               'shields_pct': pct('shield_hitpoints', 'max_shield_hitpoints'),
               'last_damage': last_dmg, 'days_since_damage': (today - _repair_date_days(last_dmg)) if today is not None and _repair_date_days(last_dmg) is not None else None,
               'last_combat': last_cmb, 'days_since_combat': (today - _repair_date_days(last_cmb)) if today is not None and _repair_date_days(last_cmb) is not None else None,
               'system_id': int(sysid) if sysid.isdigit() and sysid != '4294967295' else None,
               'system': render((GO.get(sysid) or {}).get('name')) if sysid in GO else None,
               'movement': mm.get('state'), 'moving': moving,
               'orbiting_planet_id': int(opid) if opid and opid.isdigit() else None,
               'orbiting': render((P.get(opid) or {}).get('name')) if opid and opid in P else None,
               'our_starbase_here': sb}
        if sb:
            row['at_our_starbase'] = (_orbit_starbase(f) == str(sb.get('starbase_id'))) if not moving else False
            if row['at_our_starbase'] and (damaged or fleet_id is not None):
                row['possible_blockers'] = _possible_repair_blockers(f, sysid, me, GO, P, render)
        stuck = stuck_combat_record(f, F, s.date)
        if stuck:
            row['stuck_combat_record'] = stuck
        order = game_repair_order(f)
        if order:
            row['game_repair_order'] = order
            docked = _orbit_starbase(f)
            if docked and not (sb and docked == str(sb.get('starbase_id'))):
                row['docked_at_other_starbase'] = int(docked)  # an ally's dock the game picked; fog hides its level
        if damaged:
            dest = str(((mm.get('target_coordinate') or {}).get('origin'))) if moving else sysid
            if (order and order['can_reach']) or (moving and dest in sb_by_sys and sb_by_sys[dest].get('can_repair')):
                row['heading_to_repair_dock'] = True
            elif not (sb and sb.get('can_repair') and row.get('at_our_starbase')):
                row['nearest_repair_dock'] = _nearest_repair_dock(s, sysid, sb_by_sys)
        row.update(_repair_expectation(row))
        rows.append(row)
    hist = _repair_history_update(rows, s.date)
    for r in rows:
        h = hist.get(str(r['fleet_id'])) or []
        r['history'] = h
        prev = h[-2] if len(h) >= 2 else None
        if prev:
            r['trend_since'] = prev[0]
            r['hull_change'] = round((r['hull_pct'] or 0) - (prev[1] or 0), 1)
            r['armor_change'] = round((r['armor_pct'] or 0) - (prev[2] or 0), 1)
            r['repairing'] = (r['hull_change'] > 0 or r['armor_change'] > 0) if (r['hull_pct'] or 0) < 100 or (r['armor_pct'] or 0) < 100 else None
    rows.sort(key=lambda r: (r['hull_pct'] if r['hull_pct'] is not None else 100))
    return {'snapshot_date': s.date, 'fleets': rows,
            'note': 'game rule (localisation concept_shipyard_repairs / concept_regeneration, 4.6.2): ships in orbit of, or docked '
                    'with, allied starbases and shipyards get hull / armor regen +40 out of combat, x5 out-of-combat bonus = about '
                    f'{ORBIT_REPAIR_PCT_PER_DAY:g}% of max per day; starbase buildings add ship_repair_hull_mult / armor_mult. '
                    'repair_expected / expected_full_in_days apply that rule; a warning means the HP contradicts it. Engine details '
                    '(which orbits count, any delay after damage) are TODO(RE). repairing / hull_change compare with the previous '
                    'call of this tool (history kept locally); call it again a few days later to see whether hp rises'}


def _orbit_starbase(f: dict) -> str | None:
    """The starbase id a fleet is docked at (movement_manager.orbit.orbitable = {starbase=X}), else None. A fleet that was
    moved to the starbase's planet orbits {planet=P} instead and is not docked (campaign 9, 2451: such fleets never repaired)."""
    orb = (f.get('movement_manager') or {}).get('orbit') or {}
    sb = (orb.get('orbitable') or {}).get('starbase') if isinstance(orb, dict) else None
    return str(sb) if sb is not None and str(sb).isdigit() and str(sb) != '4294967295' else None


@action('send_to_repair', '【会改动游戏】The fleet view "Repair" button (same command as clicking it): the game picks its repair dock '
        '(a repairing starbase / shipyard it can reach), paths there and DOCKS the fleet at the starbase, where it repairs. A plain '
        'move to the starbase planet does not do this (the fleet then orbits the planet, undocked, and does not repair). Refuses '
        'fleets that are not ours, starbases, undamaged fleets and fleets in a live battle; the game\'s own refusal text comes back '
        'in output. nearest_repair_dock is only our estimate from the snapshot of snapshot_date',
        params={'fleet_id': 'fleet of ours', 'dry_run': 'only ask the game whether it accepts the order (default false)'})
def _send_to_repair(ctx, fleet_id, dry_run: bool = False, dock_system_id=None) -> dict:
    from .gamestate import combat_opponents, stuck_combat_record
    if dock_system_id is not None:
        raise ValueError('dock_system_id is gone: the Repair button lets the game pick the dock. To repair at one starbase, '
                         'move_fleet into its system, then send_to_repair')
    s = ctx.snapshot(30)
    me = str(s.player_country_id())
    F = s._section('fleet') or {}
    S = s._section('ships') or {}
    fid = str(int(fleet_id))
    _, mc = s.country(me)
    ours = {str(x.get('fleet')) for x in _as_list_any(((mc or {}).get('fleets_manager') or {}).get('owned_fleets')) if isinstance(x, dict)}
    f = F.get(fid) or {}
    if fid not in ours or not f:
        raise ValueError(f'fleet {fid} is not one of ours')
    if f.get('station') == 'yes' or f.get('ship_class') == 'shipclass_starbase':
        raise ValueError(f'fleet {fid} is a starbase')
    out = {'dry_run': bool(dry_run), 'fleet_id': int(fid), 'snapshot_date': s.date}
    ships = [S.get(x) for x in _fleet_ships(s, fid)]
    ships = [x for x in ships if isinstance(x, dict)]
    if not any(_f_float(x.get('hitpoints')) < _f_float(x.get('max_hitpoints')) - 0.5
               or _f_float(x.get('armor_hitpoints')) < _f_float(x.get('max_armor_hitpoints')) - 0.5 for x in ships):
        out.update(ok=False, output=f'no damaged ship in fleet {fid} (hull and armor full on {s.date}): nothing to repair')
        return out
    live, _gone = combat_opponents(f, F)
    if live:
        out.update(ok=False, output=f'the fleet is in a live battle (opponent fleets {live}): it cannot leave before the battle '
                   'ends or it retreats')
        return out
    mm = f.get('movement_manager') or {}
    sysid = str((mm.get('coordinate') or {}).get('origin'))
    docks = _starbase_docks(s)
    here = docks.get(sysid)
    docked = _orbit_starbase(f)
    if here:
        out['starbase_here'] = {'starbase_id': here['starbase_id'], 'level': here['level'], 'can_repair': here['can_repair'],
                                'station_disabled': bool(here.get('station_disabled')), 'as_of': s.date}
    if here and here.get('can_repair') and docked == str(here['starbase_id']) and mm.get('state') in (None, 'move_idle'):
        out.update(ok=True, output=f'already docked at our repairing starbase here (as of {s.date}): nothing to do '
                   '(repair_status shows whether hp rises)')
        return out
    out['nearest_repair_dock'] = _nearest_repair_dock(s, sysid, docks)
    stuck = stuck_combat_record(f, F, s.date)
    if stuck:
        out['stuck_combat_record'] = stuck
    r = ctx.pipe().request('fleet_repair', fleet_id=int(fid), dry_run=bool(dry_run))
    out.update(ok=bool(r.get('game_ok')), output=r.get('output') or r.get('error'))
    if out['ok'] and not dry_run:
        out['next'] = 'the game paths the fleet to its dock: repair_status a few days after arrival (orbit {starbase=..}, hp rising)'
    return out

