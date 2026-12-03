"""Strategic resources (volatile motes, exotic gases, rare crystals): who consumes them, where more could be mined, which
producer buildings we could build, and what the market price is doing.

Minister 2442.05: monthly sells crashed alloy / consumer goods prices, motes cost 31 trade, crystals and motes run out in ~2
years, and economy_plan's build options were weak. This report gathers the levers in one place (read-only).
"""
from __future__ import annotations

import re

from . import actions_economy, actions_expansion, actions_planets
from .actions_core import _as_list_any, _f_float, action

STRATEGIC_RES = ('volatile_motes', 'exotic_gases', 'rare_crystals')
_VARS: dict = {}
_BLD: dict = {}


def _scripted_vars() -> dict:
    if _VARS:
        return _VARS
    from . import config
    for f in sorted((config.GAME_DIR / 'common' / 'scripted_variables').glob('*.txt')):
        for m in re.finditer(r'^\s*(@\w+)\s*=\s*(-?[\d.]+)', f.read_text(encoding='utf-8-sig', errors='replace'), re.M):
            _VARS[m.group(1)] = float(m.group(2))
    return _VARS


def _sv_num(tok: str, local: dict) -> float | None:
    if tok.startswith('@'):
        return local.get(tok, _scripted_vars().get(tok))
    try:
        return float(tok)
    except ValueError:
        return None


def building_defs() -> dict:
    """{building: {upkeep: {res: n}, produces_add: {res: per industrial job}, prerequisites: [...], building_sets: [...],
    planet_limit}} for strategic resources, parsed with regexes from common/buildings (@vars resolved)."""
    if _BLD:
        return _BLD
    from . import config
    for f in sorted((config.GAME_DIR / 'common' / 'buildings').glob('*.txt')):
        txt = f.read_text(encoding='utf-8-sig', errors='replace')
        local = {m.group(1): float(m.group(2)) for m in re.finditer(r'^(@\w+)\s*=\s*(-?[\d.]+)', txt, re.M)}
        heads = list(re.finditer(r'^(building_\w+)\s*=\s*\{', txt, re.M))
        for i, m in enumerate(heads):
            body = txt[m.end():heads[i + 1].start() if i + 1 < len(heads) else len(txt)]
            pre = re.search(r'prerequisites\s*=\s*\{([^}]*)\}', body)
            sets = re.search(r'building_sets\s*=\s*\{([^}]*)\}', body)
            lim = re.search(r'planet_limit\s*=\s*(\S+)', body)
            d = {'upkeep': {}, 'produces_add': {}, 'prerequisites': re.findall(r'(tech_\w+)', pre.group(1)) if pre else [],
                 'building_sets': re.findall(r'\w+', sets.group(1)) if sets else [],
                 'planet_limit': _sv_num(lim.group(1), local) if lim else None}
            up = re.search(r'\bupkeep\s*=\s*\{([^}]*)\}', body)
            for r in STRATEGIC_RES:
                if up:
                    mm = re.search(rf'\b{r}\s*=\s*(\S+)', up.group(1))
                    if mm and _sv_num(mm.group(1), local):
                        d['upkeep'][r] = _sv_num(mm.group(1), local)
                pm = re.search(rf'industrial_jobs_{r}_produces_add\s*=\s*(\S+)', body)
                if pm and _sv_num(pm.group(1), local):
                    d['produces_add'][r] = _sv_num(pm.group(1), local)
            _BLD[m.group(1)] = d
    return _BLD


def consumers(s) -> list:
    """Strategic upkeep of our buildings by type: [{building, count, per_month: {res}, planets, downgrade_to, downgrade_saves}]."""
    from . import config
    from .localisation import render
    defs = building_defs()
    ups = actions_planets._building_upgrades(config.GAME_DIR)  # from -> [to]
    down = {}
    for a, tos in ups.items():
        for b in tos:
            down.setdefault(b, a)
    B = s._section('buildings') or {}
    rows = {}
    for pid, p, _cid, col in actions_economy._plan_colonies(s):
        for bid in _as_list_any(col.get('buildings_cache')):
            t = (B.get(str(bid)) or {}).get('type')
            up = (defs.get(t) or {}).get('upkeep') or {}
            if not up:
                continue
            r = rows.setdefault(t, {'building': t, 'count': 0, 'per_month': {}, 'planets': []})
            r['count'] += 1
            for k, v in up.items():
                r['per_month'][k] = r['per_month'].get(k, 0.0) + v
            r['planets'].append(f'{render(p.get("name"))}({pid})')
    out = []
    for t, r in rows.items():
        lower = down.get(t)
        saves = {k: v - ((defs.get(lower) or {}).get('upkeep') or {}).get(k, 0.0) * r['count'] for k, v in r['per_month'].items()} if lower else None
        out.append({**r, 'planets': r['planets'][:10], 'downgrade_to': lower,
                    'downgrade_saves': {k: round(v, 1) for k, v in (saves or {}).items()} or None})
    out.sort(key=lambda x: -sum(x['per_month'].values()))
    return out


def deposits(ctx, s) -> dict:
    """Strategic deposits: mining stations the game would let us build now (our systems, game check), and deposits in systems we
    occupy but do not own (claimable at peace)."""
    from .localisation import render
    defs = actions_expansion._deposit_defs()

    def strat(types):
        return {r: v for t in types for r, v in ((defs.get(t) or {}).get('produces') or {}).items() if r in STRATEGIC_RES}
    now = []
    try:
        for t in actions_expansion._list_station_targets(ctx).get('targets') or []:
            y = strat(t['deposits'])
            if y:
                now.append({**t, 'yield': y})
    except Exception as e:  # noqa: BLE001
        now = [{'error': f'{type(e).__name__}: {e}'}]
    me = str(s.player_country_id())
    owned = set(s.owned_system_ids())
    P = (s._section('planets') or {}).get('planet') or {}
    G = s._section('galactic_object') or {}
    later = []
    for sid, g in G.items():
        if not isinstance(g, dict) or sid in owned:
            continue
        pl = [str(x) for x in _as_list_any(g.get('planet'))]
        star = P.get(pl[0]) if pl else None
        if not star or str(star.get('controller')) != me:
            continue  # only systems we occupy
        for pid in pl:
            p = P.get(pid) or {}
            y = strat(actions_expansion._planet_deposits(s, p))
            if y and p.get('colony') is None:
                later.append({'planet_id': int(pid), 'name': render(p.get('name')), 'system': s._system_name(sid), 'yield': y})
    return {'buildable_now': now, 'in_occupied_systems': later}


def producer_buildings(s) -> list:
    """Buildings that add strategic output per industrial job, and why we can or cannot build them (tech, zone set, limit)."""
    from .actions_government import _CountryTriggers
    techs = _CountryTriggers(s).techs
    defs = building_defs()
    B = s._section('buildings') or {}
    have = {}
    for _pid, _p, _cid, col in actions_economy._plan_colonies(s):
        for bid in _as_list_any(col.get('buildings_cache')):
            t = (B.get(str(bid)) or {}).get('type')
            have[t] = have.get(t, 0) + 1
    out = []
    for b, d in defs.items():
        if not d['produces_add']:
            continue
        missing = [t for t in d['prerequisites'] if t not in techs]
        out.append({'building': b, 'per_industrial_job': d['produces_add'], 'missing_tech': missing or None,
                    'needs_zone_sets': d['building_sets'] or None, 'planet_limit': d['planet_limit'], 'we_have': have.get(b, 0),
                    'why_not_in_build_list': ('missing tech ' + ', '.join(missing)) if missing else
                    ('only in zones of set ' + '/'.join(d['building_sets']) + ' (industrial / factory / foundry zones), '
                     f"{int(d['planet_limit'] or 0)} per planet; side cost +0.5 minerals upkeep per industrial job"
                     if d['building_sets'] else None)})
    return out


def market_state(s) -> dict:
    """Galactic / internal market price offsets (percent from base) and an estimate of the days back to base price if nobody
    trades. defines: MARKET_DAYS_TO_BASE_PRICE (1800) from MARKET_MIN (-80) or MAX (+400); internal market x
    INTERNAL_MARKET_DAYS_TO_BASE_PRICE (3). Linear decay is inferred from the define comments, not measured."""
    from . import config
    d = (config.GAME_DIR / 'common' / 'defines' / '00_defines.txt').read_text(encoding='utf-8-sig', errors='replace')

    def dv(k, default):
        m = re.search(rf'\b{k}\s*=\s*(-?[\d.]+)', d)
        return float(m.group(1)) if m else default
    days, lo, hi, imult = dv('MARKET_DAYS_TO_BASE_PRICE', 1800), dv('MARKET_MIN_FLUCTUATION_FROM_BASE_PRICE', -80), \
        dv('MARKET_MAX_FLUCTUATION_FROM_BASE_PRICE', 400), dv('INTERNAL_MARKET_DAYS_TO_BASE_PRICE', 3)
    M = s._section('market') or {}
    order = ['energy', 'minerals', 'food', 'physics_research', 'society_research', 'engineering_research', 'influence', 'unity', 'trade',
             'consumer_goods', 'alloys', 'volatile_motes', 'exotic_gases', 'rare_crystals']
    gal = [_f_float(x) for x in _as_list_any(M.get('fluctuations'))]
    on_gal = [str(x) == '1' for x in _as_list_any(M.get('galactic_market_resources'))]
    imf = M.get('internal_market_fluctuations') or {}
    me = str(s.player_country_id())
    mine = {}
    cs = [str(x) for x in _as_list_any(imf.get('country'))]
    if me in cs:
        mine = {k: _f_float(v) for k, v in (_as_list_any(imf.get('resources'))[cs.index(me)] or {}).items()}
    out = {}
    for i, r in enumerate(order):
        if r in ('physics_research', 'society_research', 'engineering_research', 'influence', 'unity', 'trade'):
            continue
        galactic = i < len(on_gal) and on_gal[i]
        f = gal[i] if galactic and i < len(gal) else mine.get(r, 0.0)
        span = (hi if f > 0 else -lo) or 1.0
        rec = abs(f) / span * days * (1 if galactic else imult)
        out[r] = {'market': 'galactic' if galactic else 'internal', 'price_offset_pct': round(f, 1),
                  'days_to_base_if_untraded': round(rec)}
    return out


@action('strategic_report', '战略资源报告（只读）：易爆微粒 / 奇异气体 / 稀有晶体——(a) 哪些建筑在吃（按建筑类型计数、每月消耗、降一级能省多少）；'
        '(b) 能修采矿站的战略资源点（我方星系，游戏校验）+ 我方占领但还不属于我方的星系里的资源点（和谈要过来）；'
        '(c) 产战略资源的建筑（化工厂 / 精炼厂 / 晶体厂）能不能建、为什么不在建造列表里；(d) 市场价格偏离和不交易时回到基准价要多久（估算）',
        params={'max_age_s': '快照最大陈旧秒数，默认 120'})
def _strategic_report(ctx, max_age_s: float = 120) -> dict:
    s = ctx.snapshot(max_age_s)
    st = actions_economy.economy_state(s)
    exp = (st['budget'].get('expenses') or {}).get('planet_buildings') or {}
    return {'snapshot_date': s.date,
            'stock_net': {r: {'stock': round(st['stock'].get(r, 0.0)), 'net': round(st['net'].get(r, 0.0) + st['monthly_trades_effect'].get(r, 0.0), 1),
                              'buildings_upkeep_budget': round(_f_float(exp.get(r)), 1)} for r in STRATEGIC_RES},
            'consumers': consumers(s), 'deposits': deposits(ctx, s), 'producer_buildings': producer_buildings(s),
            'market': market_state(s),
            'note': 'downgrade = replace with the lower tier (build {kind: building, replace_building_id}) - check the output loss first; '
                    'market recovery assumes linear decay toward base (define comments), not measured'}
