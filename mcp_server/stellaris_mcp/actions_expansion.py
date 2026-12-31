"""Expansion: colonization, outposts, mining / research / observation stations, surveys, border map, habitats, megastructures, primitives.

Split out of actions_registry.py (2026-12-02); see actions_registry.py for how the parts are loaded."""
from __future__ import annotations

import re
import time

from . import actions_diplomacy, actions_government, actions_planets
from .actions_core import _as_list_any, _dlc_requirements, _f_int, _planet_label, _strip_fmt_any, _system_owners, _visible_systems, action


@action('check_outpost', '修前哨前的预检：为什么能 / 不能修（船型、归属、勘测、已有基地、资源）',
        params={'fleet_id': '建造船舰队 ID（可省略：省略时只答星系层面的问题 + 价格，并说明哪些要建造船才能查）', 'system_id': '目标星系 ID'})
def _check_outpost(ctx, fleet_id: str | None = None, system_id: str | None = None) -> dict:
    if system_id is None:
        raise ValueError('system_id is required')
    s = ctx.snapshot()
    out = s.outpost_precheck(None if fleet_id is None else str(fleet_id), str(system_id))
    # the save names only the first surveyor of a body: ask the game whether the system is surveyed for us (Lothandra, 2256.11)
    sid = str(system_id)
    done = out['surveyed_per_game'] = _game_survey_status(ctx, s, [sid])[sid]
    if done is False:
        out['likely_ok'] = False
        out['blockers'].append('the system is not fully surveyed for us: the game would still accept a survey order there and refuses '
                               'the outpost until it is done (survey_system first)')
    elif done is None:
        out['warnings'].append('could not ask the game whether the system is fully surveyed for us (no science ship of ours can check '
                               'it); the save alone cannot tell when another empire surveyed it first')
    if fleet_id is None:
        return out
    # 存档推断之外再让游戏自己校验一次（dry_run，不下令）：能查出"没有路线"（关闭的边境等）、"已经在执行"之类存档看不出的情况
    r = ctx.pipe().build_outpost(int(fleet_id), int(system_id), dry_run=True)
    out['game_check'] = {'ok': bool(r.get('game_ok')), 'output': r.get('output')}
    if not r.get('game_ok'):
        out['likely_ok'] = False
    return out


@action('outpost', '【dry_run=false 时会改动游戏】修前哨（同 MCP 工具 build_outpost，但带 dry_run，且未知参数直接报错）。'
        'append=true = 按住 Shift 追加到这艘船的指令队列（一艘建造船连排几个前哨；影响力在轮到那一单时才扣）',
        params={'fleet_id': '建造船舰队 ID', 'system_id': '目标星系 ID', 'append': '追加到指令队列（Shift），默认 false = 替换当前指令',
                'dry_run': '只让游戏校验，默认 false',
                'accept_fallen_empire_risk': '目标挨着会要求清边境的堕落帝国时，默认拒绝下令；true = 明知风险仍修',
                'replace_queue': 'default false: without append, an order that would drop this ship\'s queued station / outpost '
                                 'builds is refused and the builds are listed; true = drop them (as a plain right-click does)',
                'allow_duplicate': 'default false: an order for a system another of our construction ships already has an outpost '
                                   'order for is refused and that ship is named; true = send this ship as well'})
def _outpost(ctx, fleet_id, system_id, append: bool = False, dry_run: bool = False, accept_fallen_empire_risk: bool = False,
             replace_queue: bool = False, allow_duplicate: bool = False) -> dict:
    s = ctx.snapshot(120)
    fe = s.fallen_empire_border(str(system_id))
    fe_text = s.fallen_empire_text(str(system_id))
    if any(x['demands_clear_borders'] for x in fe) and not dry_run and not accept_fallen_empire_risk:
        return {'ok': False, 'refused_by_tool': True, 'output': fe_text, 'dry_run': False,
                'hint': 'pick another system, or pass accept_fallen_empire_risk=true if the emperor accepts the risk'}
    twins = other_outpost_orders(s, fleet_id, system_id)
    if twins and not dry_run and not allow_duplicate:
        return {'ok': False, 'refused_by_tool': True, 'dry_run': False, 'duplicate_of': twins, 'output': duplicate_outpost_text(twins),
                'hint': 'leave it to that ship, or pass allow_duplicate=true to send this one too and then take the order away from '
                        'the other ship (see output)'}
    dropped = [] if append else orders_a_replace_drops(s, fleet_id)
    if dropped and not dry_run and not replace_queue:
        return {'ok': False, 'refused_by_tool': True, 'dry_run': False, 'would_drop': dropped,
                'output': replace_drop_text(fleet_id, dropped),
                'hint': 'pass append=true to build it after them, or replace_queue=true to drop them'}
    blocked = _appended_behind_automation(s, fleet_id, append, dry_run)
    if blocked:
        return blocked
    if append:
        # 同一条前哨命令（0x259add0），走通用的 fleet_target_order：目标 {3, -1, 星系}、种类 0x0a、+0x3d 追加
        # 【已验证 dry-run 2212】和 build_outpost 对同样的目标给出逐字相同的游戏原因（"already performing"、"not fully surveyed. Lacking …"）
        r = ctx.pipe().request('fleet_target_order', order='build', fleet_id=int(fleet_id), target_type=3, target_id=-1,
                               system_id=int(system_id), kind=0x0a, append=True, dry_run=bool(dry_run))
    else:
        r = ctx.pipe().build_outpost(int(fleet_id), int(system_id), dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'append': bool(append), 'dry_run': bool(dry_run)}
    if fe_text:
        out['fallen_empire_border'] = fe_text
    warn = [fe_text] if fe_text else []
    if twins:
        out['duplicate_of'] = twins
        warn.append(duplicate_outpost_text(twins))
    if dropped:
        out['would_drop' if dry_run else 'dropped'] = dropped
        warn.append(replace_drop_text(fleet_id, dropped, done=not dry_run))
    auto_warn = _automation_warning(s, fleet_id, append)
    if auto_warn:
        out['automation_warning'] = auto_warn
        warn.append(auto_warn)
    if warn:
        out['warning'] = '; '.join(warn)
    if append and out['ok']:
        out.update(_queued_outpost_payment(s, str(fleet_id), str(system_id)))
    return out


def _automation_warning(s, fleet_id, append: bool) -> str | None:
    """Text when an order appended (Shift) to `fleet_id` would sit behind its fleet automation, which never ends on its own
    (minister 2247.10.11: constructor 1636 on automate_fleet_order / build_orbital_station_order; appended outposts never ran)."""
    if not append:
        return None
    from .actions_fleets import automation_block_text, automation_of
    auto = automation_of(s, fleet_id)
    return automation_block_text(fleet_id, auto) if auto else None


def _appended_behind_automation(s, fleet_id, append: bool, dry_run: bool) -> dict | None:
    """Refusal for a real appended order behind fleet automation (a dry run goes through and carries the warning)."""
    text = _automation_warning(s, fleet_id, append)
    if not text or dry_run:
        return None
    return {'ok': False, 'refused_by_tool': True, 'dry_run': False, 'automated': True, 'output': text,
            'hint': 'give the order without append (replace_queue=true if queued builds would be dropped): it replaces '
                    'the automation; or run stop_fleet on this fleet first'}


def orders_a_replace_drops(s, fleet_id) -> list[dict]:
    """The build orders of construction ship `fleet_id` that an order without append (no Shift) takes away: every queued
    one, and the current one unless it is already being built. Campaign 10, 2203.05.15 (seen once, two ships): fleet 2
    kept Proxima Centauri (in progress, progress 31) and lost the queued Alpha Centauri B; fleet 383 lost its current
    order (paid, not started: the 100 minerals came back) and its queued one. Both orders answered ok with no message."""
    from . import actions_alerts
    P = (s._section('planets') or {}).get('planet') or {}
    rows = []
    for fid, _f, key, b in actions_alerts._constructor_orders(s):
        if fid != str(fleet_id) or (key == 'current_order' and b.get('in_progress') == 'yes'):
            continue
        pid = str((b.get('deposit_holder') or {}).get('id'))
        p = P.get(pid) or {}
        rows.append({'state': 'queued' if key == 'order' else 'current, not started', 'order_id': b.get('order_id'),
                     'build': str(b.get('class') or '?').removeprefix('shipclass_'), 'planet_id': pid,
                     'planet': _planet_label(p) if p else pid,
                     'system_id': (p.get('coordinate') or {}).get('origin')})
    rows.sort(key=lambda r: (r['state'] == 'queued', _f_int(r['order_id']) or 0))
    return rows


def other_outpost_orders(s, fleet_id, system_id) -> list[dict]:
    """The outpost orders our OTHER construction ships have for `system_id`, current ones first. The game accepts a second ship
    for the same system. Minister 2271.05 -> 2273.07: Maaz 539 was queued on fleet 2091 behind a habitat, fleet 1636 was sent
    there too on the belief that the queued copy would lapse; 2091 started its copy and paid 67 influence + 90 alloys for it."""
    from . import actions_alerts
    from .localisation import render
    P = (s._section('planets') or {}).get('planet') or {}
    rows = []
    for fid, f, key, b in actions_alerts._constructor_orders(s):
        if fid == str(fleet_id) or b.get('class') != 'shipclass_starbase':
            continue
        origin = ((P.get(str((b.get('deposit_holder') or {}).get('id'))) or {}).get('coordinate') or {}).get('origin')
        if origin is not None and str(origin) == str(system_id):
            rows.append({'fleet_id': fid, 'fleet': render(f.get('name')) or fid, 'order_id': b.get('order_id'),
                         'state': 'under way' if key == 'current_order' else 'queued'})
    rows.sort(key=lambda r: r['state'] == 'queued')
    return rows


def duplicate_outpost_text(twins: list[dict]) -> str:
    who = ', '.join(f"fleet {r['fleet_id']} {r['fleet']} ({r['state']})" for r in twins)
    return (f'another construction ship already has an outpost order for this system: {who}. The game accepts a second one, and a '
            'queued copy does not lapse while the system is free: that ship pays influence and alloys for it when it starts the '
            'order. To take it away, give that ship another order without append (replace_queue=true drops its whole queue; a paid '
            'order that has not started is refunded)')


def replace_drop_text(fleet_id, dropped: list[dict], done: bool = False) -> str:
    what = ', '.join(f"{r['build']} at {r['planet']} ({r['state']})" for r in dropped)
    if done:
        return f'fleet {fleet_id}: this order replaced {len(dropped)} build order(s): {what}'
    return (f'fleet {fleet_id} has {len(dropped)} build order(s) that an order without append would drop: {what}; the game '
            'answers ok and gives no message (a paid order that has not started is refunded)')


def _queued_outpost_payment(s, fleet_id=None, system_id=None) -> dict:
    """What an appended outpost order will have to pay, from the snapshot taken before the order (campaign 9, 2205: a queued
    outpost was dropped without a message, influence 74 against 75 when its turn came; 2214: another one was dropped for
    alloys while this note named influence only). An outpost costs influence and alloys; the price comes from
    actions_alerts.outpost_price (a paid order, else the game files' base values) for the target's distance, with what this ship
    builds before it counted as ours already. Every resource of the whole construction queue plus this order is compared with the stock."""
    try:
        from . import actions_alerts, actions_economy
        st = actions_economy.economy_state(s)
        qb = actions_alerts.queued_build_costs(s)
        first = [sid for sid, o in actions_alerts.outpost_orders_by_system(s).items() if o['fleet_id'] == str(fleet_id)]
        price, source = actions_alerts.outpost_price(s, system_id, first)
        before = qb['by_class'].get('shipclass_starbase', 0)
        need = dict(qb['cost'])
        for r, v in price.items():
            need[r] = need.get(r, 0.0) + v
        stock = {r: st['stock'].get(r, 0.0) for r in need}
        net = {r: st['net'].get(r, 0.0) + st['monthly_trades_effect'].get(r, 0.0) for r in need}
        pay = {'this_outpost_cost': {r: round(v, 1) for r, v in price.items()}, 'priced_from': source,
               'queued_orders_before': qb['orders'], 'outposts_already_queued': before,
               'queue_total_cost': {r: round(v, 1) for r, v in need.items()},
               'stock': {r: round(v, 1) for r, v in stock.items()},
               'net_per_month': {r: round(v, 2) for r, v in net.items()},
               'influence_now': round(st['stock'].get('influence', 0.0), 1),
               'outpost_cost_base': actions_alerts.expansion_cost_base(), 'as_of': s.date,
               'note': 'a queued outpost is paid (influence and alloys) when the constructor starts that order, not now; if '
                       'either is short at that moment the game drops the order without a message (idle_report / the turn '
                       'reminder report it). Alloys spent elsewhere in the meantime count against it'}
        out = {'payment': pay}
        short = []
        for r in sorted(need):
            if stock[r] < need[r]:
                months = (need[r] - stock[r]) / net[r] if net[r] > 0 else None
                short.append(f'{r} {need[r]:.0f} needed, stock {stock[r]:.0f}, net {net[r]:+.1f}/month'
                             + (f' = about {months:.0f} month(s) of income away' if months is not None else ' and it is not growing'))
        if short:
            out['queue_payment_warning'] = (
                f'the construction queue with this order ({qb["orders"] + 1} order(s), {before + 1} outpost(s)) needs more than '
                'the stock holds: ' + '; '.join(short) + '. An order is dropped silently if a resource is short when the '
                'constructor starts it: make sure it is there by then, or cancel the order')
        return out
    except Exception as e:  # noqa: BLE001 - the order is already issued; never fail the action on the note
        return {'payment': {'error': f'{type(e).__name__}: {e}'}}


# ---------------- 殖民（扩张规划界面同款命令；游戏校验 + 界面把关的三项检查） ----------------

def _colonizer_designs(s) -> list[int]:
    _, c = s.country(None)
    ids = (c.get('ship_design_collection') or {}).get('ship_design') or []
    ids = ids if isinstance(ids, (list, tuple)) else [ids]
    sd = s.gs.section('ship_design')
    out = []
    for did in ids:
        d = sd.get(str(did))
        gs = d.get('growth_stages') if isinstance(d, dict) else None
        gs = gs[0] if isinstance(gs, list) and gs else (gs if isinstance(gs, dict) else {})
        if gs.get('ship_size') == 'colonizer':
            out.append(int(did))
    return out


_CLIMATE_CACHE: dict = {}


def _planet_climates() -> dict:
    """读游戏定义 common/planet_classes/*.txt：星球类型 → climate（wet / dry / cold / …）。"""
    if _CLIMATE_CACHE:
        return _CLIMATE_CACHE
    from . import config
    from .clausewitz import parse_script
    for f in sorted((config.GAME_DIR / 'common' / 'planet_classes').glob('*.txt')):
        try:
            d = parse_script(f.read_bytes())
        except Exception:  # noqa: BLE001
            continue
        if isinstance(d, dict):
            for k, body in d.items():
                if isinstance(body, dict) and body.get('climate'):
                    _CLIMATE_CACHE[k] = str(body.get('climate')).strip('"')
    return _CLIMATE_CACHE


def _habitability_guess(species: dict, planet_class: str) -> str:
    """粗估（只看物种偏好类型和气候组；不含科技 / 特质 / 修正）：理想 / 同气候 / 其他气候 / 盖亚。以游戏界面为准。"""
    if planet_class == 'pc_gaia':
        return '盖亚（理想）'
    traits = (species.get('traits') or {}).get('trait') or []
    traits = traits if isinstance(traits, (list, tuple)) else [traits]
    pref = next((t[len('trait_'):-len('_preference')] for t in traits
                 if isinstance(t, str) and t.startswith('trait_pc_') and t.endswith('_preference')), None)
    if not pref:
        return '未知（物种无类型偏好）'
    if planet_class == pref:
        return '理想类型'
    cl = _planet_climates()
    if cl.get(planet_class) == 'artificial':
        # 栖息地 / 环世界等人造星球：不分物种偏好（pc_habitat 修正 pop_environment_tolerance +0.40；2287 界面 Sol 栖息地 55%）
        return '人造星球（不看物种偏好；栖息地约 55%）'
    if cl.get(planet_class) and cl.get(planet_class) == cl.get(pref):
        return '同气候组（次优）'
    return '不同气候（差）'


def _our_species(s) -> dict:
    """我方星球上有人口的物种 {物种 ID: 人口内部数}（pop_groups 的 key.species）。"""
    P = s._section('planets')['planet']
    C = s._section('colony') or {}
    G = s._section('pop_groups') or {}
    me = str(s.player_country_id())
    out = {}
    for p in P.values():
        if isinstance(p, dict) and str(p.get('owner')) == me and p.get('colony') is not None:
            col = C.get(str(p['colony'])) or {}
            gids = col.get('pop_groups') or []
            for gid in (gids if isinstance(gids, list) else [gids]):
                g = G.get(str(gid)) or {}
                sp = str((g.get('key') or {}).get('species'))
                out[sp] = out.get(sp, 0) + float(g.get('size') or 0)
    return out


def _game_habitability(ctx, pairs: list) -> dict:
    """{(planet_id, species_id): 0.0-1.0} as the planet view shows it. Pairs the game does not answer are left out; an older
    core without the op answers none. Ask only for bodies we surveyed (_habitability_visible)."""
    pairs = sorted({(int(p), int(sp)) for p, sp in pairs})
    if not pairs:
        return {}
    res = ctx.pipe().habitability(pairs).get('results') or {}
    return {k: round(res[f'{k[0]}:{k[1]}']['raw'] / 100000, 3) for k in pairs if (res.get(f'{k[0]}:{k[1]}') or {}).get('ok')}


def _habitability_visible(s, p: dict, game_surveyed: bool | None) -> bool:
    """Whether we may read the exact number: we surveyed the body (save), or the game calls its whole system surveyed. A body
    another empire surveyed first may still be unsurveyed for us, so the save alone does not settle that one."""
    return game_surveyed is True or (s.planet_surveyed_hint(p) and not s.planet_first_surveyed_by_other(p))


def _add_exact_habitability(ctx, s, intels: list) -> None:
    """Put `habitability` (founder species, null = not known) beside each `habitability_guess` of _system_intel results."""
    _, c = s.country(None)
    sp = int(c.get('founder_species_ref') or 0)
    pl = s._section('planets').get('planet') or {}
    rows = [(r, _habitability_visible(s, pl.get(str(r['planet_id'])) or {}, sv.get('surveyed_per_game')))
            for sv in intels for r in sv.get('planets') or [] if 'habitability_guess' in r]
    exact = _game_habitability(ctx, [(r['planet_id'], sp) for r, visible in rows if visible])
    for r, visible in rows:
        r['habitability'] = exact.get((r['planet_id'], sp)) if visible else None


@action('list_colony_targets', '现在能殖民的星球（只读，游戏校验 + 界面把关）：已勘测、本国能殖民、不在扩张计划里、可达。'
        '按物种逐个 dry-run（默认创始物种；species=all 把我方所有有人口的物种都过一遍）。带离我方星系的跳数、'
        'Planets already in the plan are listed apart (already_in_expansion_plan). 每个物种的宜居度：habitability = 游戏界面显示的数（0.8 = 80%，null = 问不到），habitability_guess = 按气候组的粗估',
        params={'species': '物种 ID，或 all（我方所有有人口的物种），默认创始物种', 'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_colony_targets(ctx, species=None, max_age_s: float = 60) -> dict:
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    _, c = s.country(None)
    founder = str(c.get('founder_species_ref') or 0)
    ours = _our_species(s)
    if species is None:
        sp_ids = [founder]
    elif str(species).lower() == 'all':
        sp_ids = sorted(ours, key=lambda k: -ours[k]) or [founder]
    else:
        sp_ids = [str(int(species))]
    designs = _colonizer_designs(s)
    if not designs:
        return {'targets': [], 'note': '本国没有殖民船设计'}
    planets = s.gs.section('planets')['planet']
    cands = [pid for pid, p in planets.items() if isinstance(p, dict) and str(p.get('planet_class', '')).startswith('pc_')
             and p.get('owner') is None and p.get('colony') is None]
    sdb = s._section('species_db')
    dist = _visible_systems(s, 30)
    by_planet, planned = {}, set()
    for sp in sp_ids:
        # 管道批量 op 一次最多 2000 个键（超出的静默丢掉——2026-12-01 大星系 5972 个候选，栖息地 6084 因此漏列），分块发
        res = {}
        for i in range(0, len(cands), 1500):
            res.update(ctx.pipe().build_dry_batch('colonize', cands[i:i + 1500], species_id=int(sp), design_id=designs[0],
                                                  starbase_id=0).get('results', {}))
        spd = sdb.get(sp) or {}
        for pid in cands:
            # The bridge asks this only after the game said we can colonize it, so the planet is a valid target of ours
            if 'already in our expansion plan' in str(res.get(str(pid))):
                planned.add(pid)
            if (res.get(str(pid)) or {}).get('ok'):
                p = planets[pid]
                row = by_planet.get(pid)
                if row is None:
                    sysid = str((p.get('coordinate') or {}).get('origin'))
                    row = by_planet[pid] = {'planet_id': int(pid), 'name': _planet_label(p), 'planet_class': p.get('planet_class'),
                                            'size': p.get('planet_size'), 'system_id': sysid, 'system': s._system_name(sysid),
                                            'jumps_from_our_systems': dist.get(sysid), 'species_options': []}
                row['species_options'].append({'species_id': int(sp), 'species': render(spd.get('name')),
                                               'habitability': None,
                                               'habitability_guess': _habitability_guess(spd, p.get('planet_class'))})
    # The game accepted these planets, so we surveyed them (its colonize check wants that)
    exact = _game_habitability(ctx, [(pid, o['species_id']) for pid, row in by_planet.items() for o in row['species_options']])
    for pid, row in by_planet.items():
        for o in row['species_options']:
            o['habitability'] = exact.get((int(pid), o['species_id']))
    out = sorted(by_planet.values(), key=lambda x: (x['jumps_from_our_systems'] if isinstance(x['jumps_from_our_systems'], int) else 99,
                                                    -int(x['size'] or 0)))
    # 先修前哨才能殖民的好星球（2026-12-02，第 6 局 2210：游戏全拒、targets 为 0，但扩张规划界面里 Sirius III 大陆 90% 就在无主星系——
    # 殖民要先拥有星系）。条件：我方勘测过、可居住气候、无主星系、在视野距离内。宜居度问游戏；问不到的按创始物种粗估。
    # Dropped: "other climate" by the guess, unless the game's number for one of the species checked is as good as a same-climate one.
    owners = _system_owners(s)
    cl = _planet_climates()
    fsp = sdb.get(founder) or {}
    open_planets = []
    for pid in cands:
        if pid in by_planet:
            continue
        p = planets[pid]
        pcl = p.get('planet_class')
        if not cl.get(pcl) or cl.get(pcl) == 'artificial':
            continue
        if not s.planet_surveyed_hint(p):
            continue
        sysid = str((p.get('coordinate') or {}).get('origin'))
        if owners.get(sysid) is not None or not isinstance(dist.get(sysid), int):
            continue
        open_planets.append((pid, p, pcl, sysid))
    # Only systems holding a body another empire surveyed first need the game's answer (one dry-run per ship and system)
    doubt = {sysid for _pid, p, _pcl, sysid in open_planets if s.planet_first_surveyed_by_other(p)}
    gs = _game_survey_status(ctx, s, sorted(doubt)) if doubt else {}
    near = _game_habitability(ctx, [(pid, sp) for pid, p, _pcl, sysid in open_planets
                                    if _habitability_visible(s, p, gs.get(sysid)) for sp in sp_ids])
    exact.update(near)
    need_outpost, rank = [], {}
    for pid, p, pcl, sysid in open_planets:
        g = _habitability_guess(fsp, pcl)
        options = [{'species_id': int(sp), 'species': render((sdb.get(sp) or {}).get('name')),
                    'habitability': near.get((int(pid), int(sp))),
                    'habitability_guess': _habitability_guess(sdb.get(sp) or {}, pcl)} for sp in sp_ids]
        best = max((o['habitability'] for o in options if o['habitability'] is not None), default=None)
        if (g.startswith('不同气候') or g.startswith('未知')) and (best is None or best < 0.6):
            continue
        rank[int(pid)] = 0 if (best >= 0.8 if best is not None else g.startswith(('理想', '盖亚'))) else 1
        need_outpost.append({'planet_id': int(pid), 'name': _planet_label(p), 'planet_class': pcl, 'size': p.get('planet_size'),
                             'system_id': int(sysid) if sysid.isdigit() else sysid, 'system': s._system_name(sysid),
                             'jumps_from_our_systems': dist.get(sysid), 'habitability_guess': g,
                             'species_options': options})
    need_outpost.sort(key=lambda x: (rank[x['planet_id']], x['jumps_from_our_systems'],
                                     -int(x['size'] or 0)))
    # Fallen-empire border (minister 2423.06, fallen_empires.7): mark targets whose system touches a fallen empire's system
    for row in out + need_outpost:
        fe = s.fallen_empire_text(str(row.get('system_id')))
        if fe:
            row['fallen_empire_border'] = fe
    already = []
    for pid in sorted(planned - set(by_planet), key=int):
        sysid = str((planets[pid].get('coordinate') or {}).get('origin'))
        already.append({'planet_id': int(pid), 'name': _planet_label(planets[pid]), 'planet_class': planets[pid].get('planet_class'),
                        'size': planets[pid].get('planet_size'), 'system_id': sysid, 'system': s._system_name(sysid)})
    return {'species_checked': [{'species_id': int(sp), 'species': render((sdb.get(sp) or {}).get('name')),
                                 'pops_internal': ours.get(sp)} for sp in sp_ids],
            'colony_ship_design': designs[0], 'targets': out,
            **({'already_in_expansion_plan': already,
                'already_in_expansion_plan_note': 'we can colonize these, but they are already in our expansion plan (a colony ship is '
                                                  'ordered or on its way), so colonize refuses a second order'} if already else {}),
            'need_outpost_first': need_outpost[:15],
            'habitability_source': 'game' if exact or not (out or need_outpost) else
            'guess only (the game gave no number: an older core, or bodies we may not have surveyed ourselves)',
            'note': '下令：run_action colonize {planet_id, species_id}（宜居度最好的物种去；规划方向默认自动）；'
                    'a colony ship we already have: colonize {planet_id, fleet_id}。'
                    'need_outpost_first = 好星球在无主星系里，先 build_outpost 拿下星系再殖民'}


@action('colonize', '【会改动游戏，须皇帝在本会话批准】殖民——和扩张规划界面点 Colonize 一样：在恒星基地船坞排一艘殖民船'
        '（扣的资源 = 殖民船设计的造价，随帝国和设计变，`changes` 里有实际扣的数），造好后自动飞去殖民。dry_run=true 只校验',
        params={'planet_id': '目标星球 ID（list_colony_targets 里的）', 'designation': '规划方向（col_mining / col_city / … ，默认自动）',
                'starbase_id': 'shipyard starbase that builds the colony ship; default = our shipyard (in a system we control) '
                               'whose colony ship would LAND first (build queue + parallel builds + flight over the lanes); the '
                               'result gives ship_ready_in_days, route_jumps, flight_days, arrival_in_days / arrival_date',
                'species_id': '殖民物种 ID，默认创始物种',
                'design_id': '殖民船设计 ID，默认本国 colonizer 设计', 'dry_run': '只校验，默认 false',
                'allow_after_end': 'a real order whose colony ship would land after the game end (victory year) is refused '
                                   'unless this is true; default false (dry_run only warns)',
                'fleet_id': 'send a colony ship we already have instead of building one (right-click Colonize with the ship '
                            'selected); starbase_id / design_id / species_id / designation do not apply then (the ship '
                            'carries its own colonists)',
                'append': 'with fleet_id: queue the colonization behind the ship\'s current orders; default false = replace them'})
def _colonize(ctx, planet_id, designation: str = '', starbase_id=None, species_id=None, design_id=None,
              dry_run: bool = False, allow_after_end: bool = False, fleet_id=None, append: bool = False) -> dict:
    s = ctx.snapshot(300)
    _, c = s.country(None)
    # Colonization needs the planet's system inside our borders (minister 2203.02: the dry run did not say so).
    p = ((s._section('planets') or {}).get('planet') or {}).get(str(int(planet_id)))
    if p is None:
        raise ValueError(f'no planet {planet_id} known to us')
    sysid = str((p.get('coordinate') or {}).get('origin'))
    if sysid not in s.owned_system_ids():
        return {'ok': False, 'refused_by_tool': True, 'dry_run': bool(dry_run),
                'output': f'planet {planet_id} ({_planet_label(p)}, {s._system_name(sysid)}) is not in our borders: build an '
                          'outpost in that system first (list_outpost_targets / build_outpost)'}
    oc = s.ownerless_colony(planet_id)  # minister campaign 10, 2235.01: San Lucas 401, a colony with no owner
    if oc:
        return {'ok': False, 'refused_by_tool': True, 'dry_run': bool(dry_run), 'ownerless_colony': oc,
                'output': 'refused: ' + oc['text']}
    if fleet_id is not None:
        if starbase_id is not None or design_id is not None or species_id is not None or designation:
            raise ValueError('fleet_id sends a colony ship we already have: starbase_id, design_id, species_id and '
                             'designation do not apply (the ship carries its own colonists)')
        return _colonize_with_fleet(ctx, s, int(planet_id), p, int(fleet_id), bool(append), bool(dry_run),
                                    bool(allow_after_end))
    # The colony ship is built at a shipyard. Minister 2349: every refusal came back generic - the only shipyard (Sol) was
    # occupied and all other starbases have none (shipyard_build_queue 4294967295).
    from . import actions_fleets, actions_war
    from .gamestate import _date_days
    picked = starbase_id is None
    rate, basis = actions_fleets.colony_flight_rate(s)
    if picked:
        # The yard whose colony ship queued now lands first (raises with a hint when there is no free shipyard)
        starbase_id, eta, flight = actions_fleets.soonest_landing_shipyard(s, planet_id, _COLONY_SHIP_DAYS, rate)
    else:
        e = actions_fleets._our_starbases(s).get(str(int(starbase_id)))
        if not e or not actions_war.has_shipyard(e['entry']):
            raise ValueError(f'starbase {starbase_id} has no shipyard (colony ships are built at a shipyard); '
                             'build a shipyard module first (list_starbase_options / starbase_build)')
        eta = actions_fleets.new_item_eta_days(s, e['entry'], _COLONY_SHIP_DAYS)
        flight = actions_fleets.colony_flight(s, e.get('system_id'), planet_id, rate=rate)
    today, end = _date_days(live_game_date() or s.date), actions_fleets.game_end_days(s)  # end None past the victory year
    arrive = eta + flight['flight_days'] if eta is not None and flight.get('flight_days') is not None else None
    late = today is not None and end is not None and (
        (arrive is not None and today + arrive >= end) or (eta is not None and today + eta >= end))
    if late and not dry_run and not allow_after_end:
        when = f'land in ~{round(arrive)} days' if arrive is not None else f'be ready in ~{round(eta)} days'
        raise ValueError(f'the colony ship from starbase {starbase_id} would {when}, after the game end '
                         f'({actions_war._days_to_date(end)}); ' + (
                             f"build {round(eta)} + flight {flight['flight_days']} days over {flight['route_jumps']} jumps. "
                             if arrive is not None else '') +
                         'Pick a closer / emptier shipyard (shipyard_queue empty_shipyards) or a closer planet, or pass '
                         'allow_after_end=true to order it anyway')
    designs = _colonizer_designs(s)
    if design_id is None:
        if not designs:
            raise ValueError('本国没有殖民船设计')
        design_id = designs[0]
    elif int(design_id) not in designs:
        # 游戏的殖民命令校验不查这一点（实测用建造船设计也"通过"），这里拦住
        raise ValueError(f'设计 {design_id} 不是殖民船（本国殖民船设计：{designs}）')
    if species_id is None:
        species_id = int(c.get('founder_species_ref') or 0)
    r = ctx.pipe().colonize(int(planet_id), int(species_id), int(design_id), int(starbase_id), str(designation or ''),
                            dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run), 'starbase_id': int(starbase_id),
           'shipyard': 'picked: the one whose colony ship lands first' if picked else 'given'}
    warn = []
    if eta is not None:
        out['ship_ready_in_days'] = round(eta)
    out.update({k: v for k, v in flight.items() if k != 'flight_basis'})
    out['flight_basis'] = basis if flight.get('flight_days') is not None else flight.get('flight_basis')
    if arrive is not None:
        out['arrival_in_days'] = round(arrive)
        if today is not None:
            out['arrival_date'] = actions_war._days_to_date(int(round(today + arrive)))
    if late:
        when = f'land in ~{round(arrive)} days' if arrive is not None else f'be ready in ~{round(eta)} days'
        out['after_game_end'] = True
        warn.append(f'the colony ship would {when}, after the game end ({actions_war._days_to_date(end)}): pick a '
                    'closer / emptier shipyard (shipyard_queue empty_shipyards), a closer planet, or skip it' +
                    (' (ordered anyway: allow_after_end)' if not dry_run else ''))
    fe = s.fallen_empire_text(sysid)
    if fe:
        warn.append(fe + ' - a colony here would be destroyed if we accept such a demand')
    if warn:
        out['warning'] = '; '.join(warn)
    return out


def _colonize_with_fleet(ctx, s, planet_id: int, p: dict, fleet_id: int, append: bool, dry_run: bool,
                         allow_after_end: bool) -> dict:
    """Minister 2203.02: a colony ship built with plain `build kind=ship ship_size=colonizer` had no way to be sent. Same
    command as the right-click Colonize (signatures.h kColonizeFleetCmd); the game checks the planet, the tool checks that
    the fleet is our colony ship (the game's validator refuses others without a reason text)."""
    from . import actions_fleets, actions_map, actions_war
    from .gamestate import _date_days
    me = s.player_country_id()
    row = next((f for f in s.fleets_of(me) if int(f['fleet_id']) == fleet_id), None)
    if row is None:
        raise ValueError(f'fleet {fleet_id} is not one of ours')
    if row.get('class') != 'shipclass_colonizer':
        cols = [int(f['fleet_id']) for f in s.fleets_of(me) if f.get('class') == 'shipclass_colonizer']
        raise ValueError(f"fleet {fleet_id} is not a colony ship ({row.get('class')}); our colony ships: {cols or 'none'}")
    empty = colonists_missing(s, fleet_id)
    if empty:
        return {'ok': False, 'refused_by_tool': True, 'dry_run': dry_run, 'fleet_id': fleet_id, 'ships_without_colonists': empty,
                'output': f'fleet {fleet_id}: colony ship {empty} carries no colonists (no species: built with plain build '
                          'kind=ship, which never picks one). The game takes a colonize order for it and nothing happens on '
                          'arrival (minister 2205.11 and 2206.12). Disband it (disband_fleet) and order the colony with '
                          'colonize {planet_id, species_id}, which builds a colony ship with colonists at a shipyard.'}
    sysid = str((p.get('coordinate') or {}).get('origin'))
    src = actions_map._fleet_sys_id((s._section('fleet') or {}).get(str(fleet_id)) or {})
    rate, basis = actions_fleets.colony_flight_rate(s)
    flight = actions_fleets.colony_flight(s, src, planet_id, rate=rate)
    today, end = _date_days(live_game_date() or s.date), actions_fleets.game_end_days(s)
    days = flight.get('flight_days')
    late = today is not None and end is not None and days is not None and today + days >= end
    if late and not dry_run and not allow_after_end:
        raise ValueError(f'fleet {fleet_id} would land in ~{days} days, after the game end ({actions_war._days_to_date(end)}); '
                         'pick a closer planet or pass allow_after_end=true')
    r = ctx.pipe().request('fleet_colonize', fleet_id=fleet_id, planet_id=planet_id, append=append, dry_run=dry_run)
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': dry_run, 'fleet_id': fleet_id,
           'append': append}
    if out['ok'] and not dry_run:
        # The save comparison looks at queues for 'colonize', not fleet orders (minister 2205.11: confirmed false, changes [])
        out['post_check'] = {'check': 'colonize_fleet', 'fleet_id': fleet_id, 'planet_id': planet_id}
    out.update({k: v for k, v in flight.items() if k != 'flight_basis'})
    out['flight_basis'] = basis if days is not None else flight.get('flight_basis')
    if days is not None and today is not None:
        out['arrival_date'] = actions_war._days_to_date(int(round(today + days)))
    warn = []
    if late:
        out['after_game_end'] = True
        warn.append(f'the colony ship would land after the game end ({actions_war._days_to_date(end)})')
    fe = s.fallen_empire_text(sysid)
    if fe:
        warn.append(fe + ' - a colony here would be destroyed if we accept such a demand')
    if warn:
        out['warning'] = '; '.join(warn)
    return out


def colonists_missing(s, fleet_id) -> list[int]:
    """Ships of fleet_id without colonists. A colony ship with colonists has colonization_data = {species = <id>} (dump
    2207.05: the AI's colony ships); ours built with build kind=ship ship_size=colonizer had no colonization_data and two
    colonize orders came to nothing. A ship missing from the ships section is not counted (unknown, not empty)."""
    f = (s._section('fleet') or {}).get(str(int(fleet_id))) or {}
    ships = s._section('ships') or {}
    out = []
    for sid in _as_list_any(f.get('ships')):
        e = ships.get(str(sid))
        if isinstance(e, dict) and not ((e.get('colonization_data') or {}).get('species') if isinstance(
                e.get('colonization_data'), dict) else None):
            out.append(int(sid))
    return out


def colonize_fleet_post_check(s, fleet_id, planet_id, **_) -> dict:
    """Read a fleet colonize order back from the save (run by actions_core._with_confirmation after the order): the fleet
    holds a colonize_planet_order, or its auto_movement targets the planet. Otherwise order_dropped_warning."""
    f = (s._section('fleet') or {}).get(str(int(fleet_id))) or {}
    am = f.get('auto_movement') if isinstance(f.get('auto_movement'), dict) else {}
    stack, held = [f.get('current_order'), f.get('order')], False
    while stack and not held:  # explicit stack: orders nest through sub_order
        o = stack.pop()
        if isinstance(o, dict):
            held = any(k == 'colonize_planet_order' for k in o)
            stack.extend(o.values())
        elif isinstance(o, list):
            stack.extend(o)
    if held or str(am.get('auto_move_target')) == str(int(planet_id)):
        return {'read_back_confirmed': f'fleet {int(fleet_id)} holds the colonize order (read back from the save)'}
    return {'order_dropped_warning': f'fleet {int(fleet_id)} has no colonize order for planet {int(planet_id)} in the save '
                                     'taken after the order: the game dropped it'}


def live_game_date() -> str | None:
    """Today's game date from an `effect log` receipt (one console command). A snapshot can be minutes old, which is months
    of game time at speed 5 (minister 2205.11: a colonize dry run gave an arrival date in the past). None when the bridge
    does not answer."""
    from . import game_speed
    from .console import GameConsole
    try:
        return game_speed.normalize_date(GameConsole().exec_lines(['effect log = "mcp_date_probe"'], timeout=10).game_date)
    except Exception:  # noqa: BLE001 - no live date: the caller falls back to the snapshot's
        return None


# progress_needed of a colony ship item (dump 2497.06: 360 for the colonizer design, ~1 progress a day). Build speed
# modifiers and other designs are not read: a rough figure for picking a shipyard.
_COLONY_SHIP_DAYS = 360


# ---------------- 采矿站 / 研究站、手动勘测（命令层，和地图右键"建空间站" / "勘测"一样） ----------------
# 建造命令同前哨（虚表 0x259add0）：目标 = {类型 0, 星球 ID, -1}，+0x3c 种类：5 = 采矿站（能量 / 矿物等资源点）、
# 6 = 研究站（物理 / 社会 / 工程资源点）——2026-11-30 dry-run 试出来的；勘测命令（虚表 0x259a5e8）目标 = {3, -1, 星系 ID}。

_RESEARCH_DEPOSIT = ('d_physics', 'd_society', 'd_engineering')


def _planet_deposits(s, planet: dict) -> list[str]:
    dep = s._section('deposit')
    ds = planet.get('deposits') or []
    ds = ds if isinstance(ds, (list, tuple)) else [ds]
    return [t for t in ((dep.get(str(d)) or {}).get('type') for d in ds) if t]


def _station_kind(types: list[str]) -> int:
    return 6 if any(t.startswith(_RESEARCH_DEPOSIT) for t in types) else 5


def _constructors(s) -> list[dict]:
    return [f for f in s.fleets_of(s.player_country_id()) if f['class'] == 'shipclass_constructor']


def _nearest_constructor(s, system_id, max_hops: int = 12):
    """(fleet_id, jumps) of our construction ship closest to system_id by hyperlanes, or (None, None). Minister 2429.12:
    rank_outpost_targets tested Deneb's neighbours with the home constructor (fleet 2) and got "no route" while UNS Africa sat at
    Deneb (an exclave)."""
    from . import actions_map
    F = s._section('fleet') or {}
    dist = actions_map.hops_from(s, str(system_id), max_hops)
    best = (None, None)
    for f in _constructors(s):
        sid = actions_map._fleet_sys_id(F.get(str(f['fleet_id'])) or {})
        d = dist.get(sid) if sid else None
        if d is not None and (best[1] is None or d < best[1]):
            best = (f['fleet_id'], d)
    return best


def _station_candidates(s) -> list:
    """[(row, kind)] of the uncolonised planets with deposits in our systems. Planets that have their
    station are left out (save: shipclass_orbital_station; the game refused all 129 of them on 2252.10.04). Not checked with
    the game: one with an anomaly, or that needs a technology we lack, is in here."""
    pl = s._section('planets')['planet']
    go = s._section('galactic_object')
    out = []
    for sid in sorted(s.owned_system_ids(), key=int):
        for pid in _as_list_any(go.get(sid, {}).get('planet')):
            p = pl.get(str(pid)) or {}
            free = p.get('colony') is None and p.get('shipclass_orbital_station') is None
            types = _planet_deposits(s, p) if free else None
            if types:
                kind = _station_kind(types)
                out.append(({'planet_id': int(pid), 'name': _planet_label(p), 'system_id': sid, 'system': s._system_name(sid),
                             'deposits': types, 'station': 'research' if kind == 6 else 'mining'}, kind))
    return out


@action('list_station_targets', '我方星系里还能修采矿站 / 研究站的星球（只读，游戏校验）：带资源点类型、站种、离哪艘建造船最近不算，'
        '用第一艘建造船 dry-run',
        params={'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_station_targets(ctx, max_age_s: float = 60) -> dict:
    s = ctx.snapshot(max_age_s)
    cons = _constructors(s)
    if not cons:
        return {'targets': [], 'note': '没有建造船'}
    fid = int(cons[0]['fleet_id'])
    pl = s._section('planets')['planet']
    pipe = ctx.pipe()
    out = []
    ordered = _station_orders(s)
    for row, kind in _station_candidates(s):
        pid = row['planet_id']
        r = pipe.request('fleet_target_order', order='build', fleet_id=fid, target_type=0, target_id=pid, system_id=-1,
                         kind=kind, dry_run=True)
        short = None if r.get('game_ok') else station_shortfall(r.get('output'))
        if r.get('game_ok') or short is not None:
            if str(pid) in ordered:
                row['ordered'] = ordered[str(pid)]
            if short is not None:  # the game's only objection is the price (minister 2212.02: such sites were hidden)
                row['affordable'] = False
                row['short_by'] = short
            out.append(row)
    # Every station a constructor is building or has queued, from the fleets' own orders: the game's dry run usually
    # refuses a claimed planet, so counting the ordered rows of `targets` said 0 with 8 on order (minister 2215.09.01).
    rows = []
    def _queue_pos(kv):  # building first, then each constructor's queue in the order it will be worked
        oid = str(kv[1].get('order_id') or '')
        return (kv[1].get('state') != 'building', str(kv[1].get('fleet_id')), int(oid) if oid.isdigit() else 1 << 30, int(kv[0]))
    for pid, o in sorted(ordered.items(), key=_queue_pos):
        p = pl.get(str(pid)) or {}
        rows.append({'planet_id': int(pid), 'name': _planet_label(p) if p else None, **o})
    n_build = sum(1 for x in rows if x.get('state') == 'building')
    free = [t for t in out if not t.get('ordered')]
    return {'snapshot_date': s.date, 'checked_with_fleet': fid, 'constructors': [c['fleet_id'] for c in cons], 'targets': out,
            'free_targets': len(free), 'free_affordable': sum(1 for t in free if t.get('affordable') is not False),
            'unaffordable': sum(1 for t in out if t.get('affordable') is False), 'station_cost': _safe_station_price(s),
            'already_ordered': len(rows),
            'stations_ordered': {'building': n_build, 'queued': len(rows) - n_build, 'total': len(rows), 'planets': rows},
            'note': '下令：run_action build_station {fleet_id, planet_id}（站种按资源点自动选），several at once: queue_stations {fleet_id}。被拒的（已有站、缺科技如 Zro）不列。'
                    'affordable false + short_by N = the game refuses only for the price: N more of the station '
                    'resource (station_cost each) and it can be ordered. '
                    'ordered = a constructor is already building it or has it queued (the game does not always '
                    'refuse a second order for the same planet): do not order those again. stations_ordered = every '
                    'station on order (building / queued, by planet and fleet), also the ones the game leaves out of '
                    'targets; already_ordered = its total'}


_LACKING = re.compile(r'\s*Lacking\s+(?:\|\S*\s+)?(\d+(?:\.\d+)?)\s*$')


def station_shortfall(output) -> float | None:
    """N when the game's refusal of a build order is the price alone ("game rejected the build order: Lacking |1 37",
    the resource icon stripped to |1), else None: a refusal with another reason in front ("... has not been discovered.
    Lacking |1 210") is not a site to save up for."""
    msg = str(output or '')
    m = _LACKING.search(msg)
    if not m:
        return None
    rest = msg[:m.start()].strip()
    rest = re.sub(r'^game rejected the [\w ]*order\s*:?', '', rest).strip()
    if rest:
        return None
    n = float(m.group(1))
    return int(n) if n.is_integer() else n


def _station_orders(s) -> dict:
    from . import actions_alerts  # lazy: actions_alerts sits above this module
    try:
        return actions_alerts.station_orders_by_planet(s)
    except Exception:  # noqa: BLE001
        return {}


_ALREADY_HELD = 'already performing this order'  # the game's refusal for a target this very ship holds (current or queued)
_REISSUE_WAIT_S = 0.25  # a posted command runs on the game's next frame: the build right behind the move can still see the old queue
_REISSUE_TRIES = 8


@action('build_station', '【会改动游戏】派建造船在星球上修采矿站 / 研究站——和地图右键"建空间站"一样（游戏校验、扣资源）。'
        'Without append on a planet this ship already has queued, the game refuses the identical order: the tool then '
        'does what the UI needs - a plain move to the planet (replaces the queue), then the build queued behind it',
        params={'fleet_id': '建造船舰队 ID', 'planet_id': '目标星球（list_station_targets 里的）',
                'station': 'auto（默认，按资源点）/ mining / research', 'append': '追加到这艘船的指令队列（相当于按住 Shift），默认 false',
                'dry_run': '只校验，默认 false',
                'replace_current': 'default false: when the ship is already carrying out this very build, restart it '
                                   'to clear the queue behind it'})
def _build_station(ctx, fleet_id, planet_id, station: str = 'auto', append: bool = False, dry_run: bool = False,
                   replace_current: bool = False) -> dict:
    s = ctx.snapshot(300)
    p = (s._section('planets')['planet']).get(str(planet_id))
    if not isinstance(p, dict):
        raise ValueError(f'没有星球 {planet_id}')
    kind = {'mining': 5, 'research': 6}.get(station) or _station_kind(_planet_deposits(s, p))
    blocked = _appended_behind_automation(s, fleet_id, append, dry_run)
    if blocked:
        return blocked

    def build(app, dry):
        return ctx.pipe().request('fleet_target_order', order='build', fleet_id=int(fleet_id), target_type=0,
                                  target_id=int(planet_id), system_id=-1, kind=kind, append=bool(app), dry_run=bool(dry))

    r = build(append, dry_run)
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'station': 'research' if kind == 6 else 'mining',
           'dry_run': bool(dry_run)}
    auto_warn = _automation_warning(s, fleet_id, append)
    if auto_warn:
        out['automation_warning'] = auto_warn
    o = _station_orders(s).get(str(planet_id))
    if o and (append or str(o['fleet_id']) != str(fleet_id)):  # without append the same ship's old queue is replaced
        out['duplicate_warning'] = (f'{o["fleet"]} (fleet {o["fleet_id"]}) is already {"building" if o["state"] == "building" else "queued to build"} '
                                    f'a station on planet {planet_id} (snapshot {s.date}); a planet holds one station, a second '
                                    'order cannot be built')
    # without append the ship's other build orders go (2203.05 seen for outposts; a plain call is how the queue is cleared,
    # so it is a warning here, not a refusal)
    dropped = [] if append else [x for x in orders_a_replace_drops(s, fleet_id) if x['planet_id'] != str(planet_id)]
    if dropped:
        out['would_drop' if dry_run else 'dropped'] = dropped
        out['queue_warning'] = replace_drop_text(fleet_id, dropped, done=not dry_run and out['ok'])
    if out['ok'] or _ALREADY_HELD not in str(r.get('output') or '').lower():
        return out
    # The ship holds this target already (minister 2224.10.03: a queue could not be rebuilt starting from one of its own targets)
    if append:
        out['hint'] = ('this ship already has this station in its orders, nothing to add. To make it the ship\'s only '
                       'order (dropping the rest of its queue) call build_station without append')
        return out
    building = bool(o) and str(o['fleet_id']) == str(fleet_id) and o['state'] == 'building'
    if building and not replace_current:
        out['hint'] = ('this ship is carrying out exactly this build right now (snapshot ' + str(s.date) + '). Replacing '
                       'the queue clears the orders behind it; seen once (2254.04), the game kept the running build and '
                       'refused a second order for it. To clear the queue behind it anyway pass replace_current=true, or start the new queue from another target')
        return out
    mv = ctx.pipe().request('fleet_move', fleet_id=int(fleet_id), target_id=int(planet_id), target_type=1, append=False,
                            dry_run=bool(dry_run))
    how = ('the game refuses an identical order for a target the ship already holds, so the queue is replaced with a '
           'plain move to the planet and the build is queued behind it (two UI commands)')
    if not mv.get('game_ok'):
        out.update(output=f're-issue not possible, the game refused the move to planet {planet_id}: {mv.get("output")}',
                   hint=how + '. Nothing was changed')
        return out
    if dry_run:
        out.update(ok=True, output=f'game accepts the move to planet {planet_id} that replaces the queue',
                   reissue=how + '. Only the move can be checked ahead: the build is refused until the old queue is gone'
                   + ('. The ship is building this station now: the orders behind it go, the running build may stay' if building else ''))
        return out
    b = {}
    for i in range(_REISSUE_TRIES):
        b = build(True, False)
        if b.get('game_ok') or _ALREADY_HELD not in str(b.get('output') or '').lower():
            break
        if i + 1 < _REISSUE_TRIES:
            time.sleep(_REISSUE_WAIT_S)
    out.update(ok=bool(b.get('game_ok')), output=b.get('output'), reissued=True, queue_replaced=True)
    out['note'] = how + ('. The ship was building this station: whether that build goes on or starts again is in fleet_orders' if building else '')
    if not out['ok'] and building and _ALREADY_HELD in str(out['output'] or '').lower():
        out['hint'] = ('the game still holds the running build of this station and takes no second order for it; the orders that '
                       'were queued behind it are gone. Check fleet_orders, then queue the next targets with append: true')
    elif not out['ok']:
        out['hint'] = ('the queue was replaced (the ship is moving to the planet) but the build was not accepted: '
                       'call build_station {append: true} for this planet again')
    return out


def _safe_station_price(s) -> float | None:
    try:
        return _station_price(s)
    except Exception:  # noqa: BLE001 - an informational figure; the list must not fail for it
        return None


def _station_price(s) -> float | None:
    """Minerals of one mining / research station: the dearer of the last started orders of the two kinds, else the game
    files' base value; None when it is not a minerals price we know (bio ships pay food)."""
    from . import actions_alerts
    seen = actions_alerts._civ_state(s).get('_price') or {}
    paid = [seen[k] for k in actions_alerts._STATION_CLASSES if isinstance(seen.get(k), dict) and seen[k]]
    if paid:
        return max((float(p['minerals']) for p in paid if p.get('minerals')), default=None)
    return actions_alerts.civilian_station_cost()


def _orders_end_system(s, fleet_id) -> str | None:
    """The system where the ship's build orders end (last queued one, else the current one), else where it is now."""
    from . import actions_alerts, actions_map
    P = s._section('planets')['planet']
    last = None
    for fid, _f, key, b in actions_alerts._constructor_orders(s):
        sid = ((P.get(str((b.get('deposit_holder') or {}).get('id'))) or {}).get('coordinate') or {}).get('origin')
        if fid == str(fleet_id) and sid is not None:
            rank = (key == 'order', _f_int(b.get('order_id')) or 0)
            last = max(last, (rank, str(sid))) if last else (rank, str(sid))
    return last[1] if last else actions_map._fleet_sys_id((s._section('fleet') or {}).get(str(fleet_id)) or {})


@action('queue_stations', '【会改动游戏】Queue several mining / research stations on one construction ship in one call: the free '
        'station targets of our systems, nearest first from where the ship\'s orders end, each an ordinary Shift-queued build '
        '(game-checked, normal cost). Stops where the minerals end, because the game drops a queued build without a message '
        'when the stock is short at its start',
        params={'fleet_id': 'our construction ship', 'max_stations': 'at most this many, default 6',
                'keep_minerals': 'minerals to leave untouched, default 0 (negative = count on that much income meanwhile)',
                'dry_run': 'only show the plan, default false',
                'replace_automation': 'default false: when the ship\'s automation is carrying out an order right now, drop that '
                                      'order (automation without an order is always replaced)'})
def _queue_stations(ctx, fleet_id, max_stations: int = 6, keep_minerals: float = 0, dry_run: bool = False,
                    replace_automation: bool = False) -> dict:
    from . import actions_alerts, actions_map
    s = ctx.snapshot(30)
    fid = int(fleet_id)
    if str(fid) not in {str(f['fleet_id']) for f in _constructors(s)}:
        raise ValueError(f'fleet {fid} is not one of our construction ships: {[f["fleet_id"] for f in _constructors(s)]}')
    cur = ((s._section('fleet') or {}).get(str(fid)) or {}).get('current_order')
    auto = cur.get('automate_fleet_order') if isinstance(cur, dict) else None
    automated = auto is not None
    if automated and isinstance(auto, dict) and auto.get('sub_order') and not replace_automation:
        return {'ok': False, 'refused_by_tool': True, 'queued': [], 'dry_run': bool(dry_run),
                'output': f'the automation of fleet {fid} is carrying out an order right now ({", ".join(auto["sub_order"])}); orders '
                          'of ours would replace it. Use another ship, wait, or pass replace_automation=true'}
    ordered = _station_orders(s)
    if automated:  # its own automated build goes away with the automation
        ordered = {p: o for p, o in ordered.items() if str(o['fleet_id']) != str(fid)}
    _, c = s.country(None)
    res = ((c.get('modules') or {}).get('standard_economy_module') or {}).get('resources') or {}
    stock, price = float(res.get('minerals') or 0), _station_price(s)
    queued_cost = float(actions_alerts.queued_build_costs(s)['cost'].get('minerals') or 0)
    room = max(0, int((stock - queued_cost - float(keep_minerals)) // price)) if price else None
    limit = max(0, int(max_stations))
    todo = [(row, kind) for row, kind in _station_candidates(s) if str(row['planet_id']) not in ordered]
    at = _orders_end_system(s, fid)
    pipe = ctx.pipe()
    queued, left = [], []
    while todo and len(queued) < limit and (room is None or len(queued) < room):
        dist = actions_map.hops_from(s, at, 1000) if at else {}
        # no hyperlane way there (gateway, wormhole or none at all): last, and the game's check decides
        todo.sort(key=lambda x: (dist.get(x[0]['system_id'], 1 << 30), x[0]['planet_id']))
        row, kind = todo.pop(0)
        req = dict(order='build', fleet_id=fid, target_type=0, target_id=row['planet_id'], system_id=-1, kind=kind,
                   append=bool(queued) or not automated)  # behind an automation order nothing would ever start
        r = pipe.request('fleet_target_order', dry_run=True, **req)
        if r.get('game_ok') and not dry_run:
            r = pipe.request('fleet_target_order', dry_run=False, **req)
        if not r.get('game_ok'):
            left.append({**row, 'reason': str(r.get('output'))})
            continue
        queued.append({**row, 'jumps': dist.get(row['system_id'])})
        at = row['system_id']
    if todo:
        out_of_minerals = room is not None and len(queued) >= room
        why = 'not enough minerals for another station' if out_of_minerals else f'max_stations ({limit}) reached'
        left += [{**row, 'reason': why + ' (not checked with the game)'} for row, _ in todo]
    out = {'ok': bool(queued), 'dry_run': bool(dry_run), 'snapshot_date': s.date, 'queued': queued, 'left_out': left,
           'already_ordered': len(ordered),
           'minerals': {'stock': stock, 'already_queued': queued_cost, 'kept': float(keep_minerals), 'per_station': price,
                        'affordable_now': room}}
    if price is None:
        out['price_unknown'] = 'the price of a station is not known here: no limit by minerals was applied'
    if automated and queued:
        out['automation_replaced'] = True
        out['note'] = 'the first order replaces the automation of this ship; switch it on again with automate_fleet when the queue is done'
    if not queued:
        out['output'] = ('nothing queued: ' + ('not enough minerals for a station' if room == 0 and todo else
                                               'see left_out' if left else 'no free station target in our systems'))
    return out


@action('survey_system', '【会改动游戏】派科学船勘测某个星系——和地图右键"勘测"一样（游戏校验）。'
        '默认替换这艘船的全部指令（含自动化）；append=true 排在现有队列之后。'
        'A system can look surveyed and still need our own survey: the save names one surveyor per body (the first one, often '
        'another empire), so an accepted order there is right, not a wasted trip',
        params={'fleet_id': '科学船舰队 ID', 'system_id': '目标星系 ID', 'append': '追加到指令队列，默认 false',
                'dry_run': '只校验，默认 false'})
def _survey_system(ctx, fleet_id, system_id, append: bool = False, dry_run: bool = False) -> dict:
    r = ctx.pipe().request('fleet_target_order', order='survey', fleet_id=int(fleet_id), target_type=3, target_id=-1,
                           system_id=int(system_id), kind=0, append=bool(append), dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'append': bool(append), 'dry_run': bool(dry_run)}
    if out['ok']:
        return out
    # The refusal is about this ship as much as about the system: a ship cut off from Cervantes was told "Already surveyed!"
    # while three others were accepted (2261.08). Ask the other science ships (dry run, no order).
    try:
        s = ctx.snapshot(600)
        pipe = ctx.pipe()
        out['ships_the_game_would_accept'] = [
            {'fleet_id': str(f['fleet_id']), 'name': f.get('name')} for f in _science_fleets(s)
            if str(f['fleet_id']) != str(int(fleet_id)) and _ask_survey(pipe, f['fleet_id'], system_id).get('game_ok')]
    except Exception:  # noqa: BLE001 - the game's refusal stands on its own
        return out
    if out['ships_the_game_would_accept']:
        out['note'] = ('the system is not finished: the game accepts this survey from the ships listed. A ship with no route there can be '
                       'told "Already surveyed!" as well as "no route", so do not read the refusal as a fact about the system')
    return out


# ---------------- 边境地图（只读） ----------------
# 公平性：只用界面星图上看得到的东西——我方探索过的星系（galactic_object.<id>.discovery 含我方）的主人和航道；
# 没探索过的邻居只给"有一条航道通向它"（星图上也画得出来），不给主人、不从它再往外走。
def _known_systems(s) -> set:
    """Systems on our map (Snapshot.known_system_ids): owned, `discovery` contains us, or in our `visited_objects` (minister
    2422.12: Firam 569 / Sheliak 487 have discovery = [12] only, yet our ships were there and claim_system accepted them)."""
    return s.known_system_ids()


def _science_fleets(s) -> list:
    return [f for f in s.fleets_of(str(s.player_country_id())) if 'science' in str(f.get('class'))]


def _science_fleet_ids(s) -> list:
    return [f['fleet_id'] for f in _science_fleets(s)]


def _ask_survey(pipe, fleet_id, system_id) -> dict:
    """The game's answer to a survey order, without giving it."""
    return pipe.request('fleet_target_order', order='survey', fleet_id=int(fleet_id), target_type=3, target_id=-1,
                        system_id=int(system_id), kind=0, append=False, dry_run=True)


def _game_survey_status(ctx, s, sids) -> dict:
    """{system_id: True (game: "Already surveyed!") / False (game would accept a survey) / None (cannot tell)} via a survey
    dry-run with our science ships, until one is accepted. One ship's "Already surveyed!" is not enough: a ship without a route
    gets it for an open system too (Cervantes, 2261.08), so True needs that answer from every ship. The save's planet
    `surveyed_by` holds ONE country (5872 planets with 1 value, 0 with more, 2422.12), so it cannot say whether we surveyed a
    planet another empire surveyed first; the game's own check can."""
    sci = _science_fleet_ids(s)
    out = {str(x): None for x in sids}
    if not sci:
        return out
    pipe = ctx.pipe()
    for sid in out:
        done = []
        for fid in sci:
            r = _ask_survey(pipe, fid, sid)
            if r.get('game_ok'):
                out[sid] = False
                break
            done.append('Already surveyed' in str(r.get('output') or ''))
        else:
            out[sid] = True if all(done) else None
    return out


def settle_outpost_surveys(ctx, s, rows: list) -> list:
    """Correct `fully_surveyed` of outpost target rows with the game's own answer (survey_complete_per_game: true / false / null =
    could not be asked). Only rows the save calls complete are asked: a body with no surveyor at all is certainly open. tick.py
    listed Lothandra as "OUTPOST ready" (2256.11) because another empire had surveyed it first."""
    ask = [str(r['system_id']) for r in rows if r.get('fully_surveyed')]
    try:
        game = _game_survey_status(ctx, s, ask) if ask else {}
    except Exception:  # noqa: BLE001 - the list itself comes from the save and stays useful without the game's answer
        game = {}
    for r in rows:
        if r.get('fully_surveyed'):
            r['survey_complete_per_game'] = game.get(str(r['system_id']))
            if r['survey_complete_per_game'] is False:
                r['fully_surveyed'] = False
    return rows


def _survey_order(node):
    """(planet id, progress) of a survey_planet_order node, or None. Save layout (4.6.2, verified on a manual and an
    automated ship): survey_planet_order = { deposit_holder = { type=0 id=<planet> } progress=<float> ... }."""
    if not isinstance(node, dict) or not isinstance(node.get('survey_planet_order'), dict):
        return None
    o = node['survey_planet_order']
    dh = o.get('deposit_holder')
    pid = dh.get('id') if isinstance(dh, dict) else None
    try:
        prog = round(float(o.get('progress') or 0), 2)
    except (TypeError, ValueError):
        prog = None
    return (str(pid) if pid is not None else None, prog)


def _survey_activity(s) -> dict:
    """{system_id: [row]} for our science ships that hold a survey order: which body, the save's progress number, how many
    more survey orders are queued, whether the ship is already in that system. Our own fleets only (no fog issue)."""
    from .localisation import render
    G = s._section('galactic_object') or {}
    planet_system = {}
    for sid, g in G.items():
        if isinstance(g, dict):
            for pid in _as_list_any(g.get('planet')):
                planet_system[str(pid)] = str(sid)
    PL = (s._section('planets') or {}).get('planet') or {}
    fleets = s._section('fleet') or {}
    out = {}
    for fid in _science_fleet_ids(s):
        f = fleets.get(str(fid))
        if not isinstance(f, dict):
            continue
        cur = f.get('current_order')
        automated = isinstance(cur, dict) and 'automate_fleet_order' in cur
        node = (cur.get('automate_fleet_order') or {}).get('sub_order') if automated else cur
        so = _survey_order(node)
        if not so or so[0] is None:
            continue
        pid, prog = so
        # queue: order = { survey_planet_order = {..} survey_planet_order = {..} } (repeated key -> list)
        queue = f.get('order')
        queued = len(_as_list_any(queue.get('survey_planet_order'))) if isinstance(queue, dict) else 0
        here = str(((f.get('movement_manager') or {}).get('coordinate') or {}).get('origin'))
        sid = planet_system.get(pid)
        if sid is None:
            continue
        out.setdefault(sid, []).append({
            'fleet_id': int(fid), 'ship': render(f.get('name')), 'automated': automated,
            'planet_id': int(pid), 'planet': render((PL.get(pid) or {}).get('name')),
            'progress': prog, 'queued_survey_orders': queued,
            'ship_location': 'in this system' if here == sid else f'en route (now in {s._system_name(here)})'})
    return out


_SURVEY_NOTE = ('survey_in_progress: our science ships with a survey order on a body of this system. progress is the '
                "save's raw number for the current body (it grows while the ship works and restarts at 0 on the next "
                'body; compare two snapshots to see the pace). Growing progress or "en route" = working, not stalled')


def _lanes(G, sid) -> list:
    return [h for h in _as_list_any((G.get(str(sid)) or {}).get('hyperlane')) if isinstance(h, dict) and h.get('to') is not None]


@action('border_map', '边境地图（只读，按星图上看得见的算）：我方边境星系和它们的航道邻居（主人、是否已探索）；'
        '给 country_id 时再算从我方领土到该国最近已知星系的跳数和路径（不管边境开关，只看航道），'
        '以及路径离开我方领土的出口星系（适合修防御的咽喉）',
        params={'country_id': '对方国家 ID（可选）', 'top': '列出该国最近的几个星系的路径，默认 5', 'max_age_s': '快照最大陈旧秒数，默认 60'})
def _border_map(ctx, country_id=None, top: int = 5, max_age_s: float = 60) -> dict:
    from collections import deque
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    G = s._section('galactic_object')
    owners = _system_owners(s)
    known = _known_systems(s)
    mine = {k for k, v in owners.items() if v == me} | set(s.owned_system_ids())
    names = {str(k): render(v.get('name')) for k, v in s.countries().items() if isinstance(v, dict)}

    def sysinfo(sid):
        sid = str(sid)
        disc = sid in known
        o = owners.get(sid) if disc else None
        return {'system_id': int(sid), 'system': s._system_name(sid), 'discovered': disc,
                'owner_id': int(o) if o is not None else None,
                'owner': ('us' if o == me else names.get(o)) if o is not None else ('unclaimed' if disc else 'unknown (unexplored)')}

    border = []
    for sid in sorted(mine, key=int):
        nbrs = []
        for h in _lanes(G, sid):
            t = str(h.get('to'))
            if t in mine:
                continue
            row = sysinfo(t)
            if h.get('bridge') == 'yes':
                row['lane'] = 'bridge'
            nbrs.append(row)
        if nbrs:
            border.append({**sysinfo(sid), 'outside_neighbours': nbrs})
    out = {'our_systems': len(mine), 'known_systems': len(known), 'border_systems': border}

    if country_id is not None:
        target = str(int(country_id))
        tsys = {k for k, v in owners.items() if v == target and k in known}
        out['target'] = {'country_id': int(target), 'country': names.get(target), 'known_systems': len(tsys)}
        if not tsys:
            out['target']['note'] = '我方没探索过该国任何星系，算不出路径（先派科研船 / 拿星图）'
            return out
        # 多源 BFS：从我方全部星系出发，只走已探索星系（未探索的星系看不到它的航道）
        prev = {sid: None for sid in mine}
        dist = {sid: 0 for sid in mine}
        q = deque(mine)
        while q:
            cur = q.popleft()
            if cur in tsys:
                continue  # 到对方领土就停，不穿过
            for h in _lanes(G, cur):
                t = str(h.get('to'))
                if t in dist or t not in known:
                    continue
                dist[t] = dist[cur] + 1
                prev[t] = cur
                q.append(t)
        reach = sorted((t for t in tsys if t in dist), key=lambda t: (dist[t], int(t)))
        paths, exits = [], {}
        for t in reach[:max(1, int(top))]:
            path, cur = [], t
            while cur is not None:
                path.append(cur)
                cur = prev[cur]
            path.reverse()
            exit_sys = path[0]
            for x in path:
                if x in mine:
                    exit_sys = x
            exits.setdefault(exit_sys, []).append(int(t))
            paths.append({'to': sysinfo(t), 'jumps': dist[t], 'path': [sysinfo(x) for x in path]})
        out['target']['reachable_known_systems'] = len(reach)
        out['target']['nearest'] = paths
        out['target']['our_exit_systems'] = [{**sysinfo(e), 'leads_to': v} for e, v in exits.items()]
        if not reach:
            out['target']['note'] = '已探索的航道里没有连到该国的路（中间有没探索的星系）；先探索 border_systems 里 discovered=false 的邻居'
    return out


# ---------------- 轨道栖息地（只读：可建位置） ----------------
# common/megastructures/habitats.txt 的 habitat_central_complex（4.6，无 DLC 门槛，potential = tech_habitat_1）：
# 花费 200 影响力 + 1500 合金（生物船国家另算），工期 1800 天；星系：我方境内、有恒星基地、星系里还没有栖息地、无毁坏环世界、无轨道残骸；
# 星球：我方已勘测、无异常、无巨构、不是小行星 / 卫星、不是星界伤痕。
# 建造命令（虚表 0x259a2e8，0x50 字节，界面 sub_1168600）：+0x20 排队方式（sub_1152bb0：0/1/2）、+0x28 舰队 ID 向量、+0x40 国家、
# +0x48 新建的巨构实体（0x5d8，sub_e117f0(内存, 巨构类型) 后写入位置字段 +0x5b8 坐标 / +0x5c4.. 三个整数，来自界面 +0x598 / +0x5a4..）。
# 位置字段含义未逆向，TODO(RE)——打算录一次界面建造来确定。
_HAB_BAD_CLASSES = ('pc_habitat', 'pc_ringworld_habitable', 'pc_ringworld_habitable_damaged', 'pc_ringworld_tech',
                    'pc_ringworld_tech_damaged', 'pc_ringworld_seam', 'pc_ringworld_seam_damaged', 'pc_cosmogenesis_world')


def _constructor_reach(s, c) -> set | None:
    """Systems our construction ships can reach by hyperlane (from the capital when none has a position); None = unknown."""
    from . import actions_war
    F = s._section('fleet') or {}

    def at(x):
        return str(((x or {}).get('coordinate') or {}).get('origin'))
    src = [at((F.get(str(f.get('fleet_id'))) or {}).get('movement_manager')) for f in s.fleets_of(s.player_country_id())
           if f.get('class') == 'shipclass_constructor']
    src = [x for x in src if x not in ('None', '4294967295')]
    if not src:
        cap = at(((s._section('planets') or {}).get('planet') or {}).get(str((c or {}).get('capital'))))
        src = [cap] if cap not in ('None', '4294967295') else []
    return actions_war.lane_reach(s, src) if src else None


@action('habitat_targets', '轨道栖息地可建位置（只读，按游戏文件 habitats.txt 的条件近似；最终以游戏校验为准）：我方星系、每个星系可放的星球、'
        'each planet\'s deposits and the system total, 花费与我方库存',
        params={'max_age_s': '快照最大陈旧秒数，默认 60'})
def _habitat_targets(ctx, max_age_s: float = 60) -> dict:
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    _, c = s.country(me)
    techs = (c.get('tech_status') or {}).get('technology') or []
    G = s._section('galactic_object')
    pl = s._section('planets').get('planet') or {}
    ms = s._section('megastructures') or {}
    ruined_ring = {str((m.get('coordinate') or {}).get('origin')) for m in ms.values()
                   if isinstance(m, dict) and str(m.get('type', '')).startswith('ring_world_ruined')}
    defs = _deposit_defs()
    rows = []
    for sid in sorted(s.owned_system_ids(), key=int):
        g = G.get(sid) or {}
        pids = [str(x) for x in _as_list_any(g.get('planet'))]
        if any((pl.get(p) or {}).get('planet_class') == 'pc_habitat' for p in pids):
            continue
        if sid in ruined_ring:
            continue
        ok, total = [], {}
        for p in pids:
            x = pl.get(p) or {}
            cls = str(x.get('planet_class') or '')
            deps = [{'deposit': t, 'produces': defs[t]['produces']} for t in _planet_deposits(s, x)
                    if (defs.get(t) or {}).get('produces')] if s.planet_surveyed_hint(x) else []  # planet features yield nothing
            for d in deps:
                for rk, rv in d['produces'].items():
                    total[rk] = round(total.get(rk, 0) + rv, 2)
            if cls in _HAB_BAD_CLASSES or 'asteroid' in cls or x.get('anomaly') or x.get('megastructures'):
                continue
            mo = x.get('moon_of')
            if mo is not None and not str((pl.get(str(mo)) or {}).get('planet_class', '')).endswith('_star'):
                continue  # 卫星（绕恒星的伴星行星不算）
            if not s.planet_surveyed_hint(x):
                continue
            ok.append({'planet_id': int(p), 'name': render(x.get('name')), 'class': cls,
                       'colonized': x.get('owner') is not None, 'deposits': deps})
        if ok:
            rows.append({'system_id': int(sid), 'system': s._system_name(sid), 'system_deposits': total, 'planets': ok})
    stock = s.empire_summary(me).get('stockpile') or {}
    cost = {'influence': 200, 'alloys': 1500}
    reach = _constructor_reach(s, c)
    for r in rows:
        if reach is not None and str(r['system_id']) not in reach:
            r['reachable'] = False
    rows.sort(key=lambda r: r.get('reachable') is False)  # what we cannot reach goes last
    return {'has_tech_habitat_1': 'tech_habitat_1' in techs, 'base_cost': cost, 'build_days': 1800,
            'stockpile': {k: stock.get(k) for k in cost}, 'can_afford_base_cost': all((stock.get(k) or 0) >= v for k, v in cost.items()),
            'under_construction': _megastructure_builds(s), 'systems': rows,
            'note': '每个星系只能有一个栖息地。下令：run_action build_habitat {fleet_id, planet_id, dry_run}。'
                    '近似：轨道残骸 / 星界伤痕没查. base_cost is before our modifiers: the real cost can be lower (160 / 1200 seen in 2361), '
                    'build_habitat dry_run asks the game. reachable false = no hyperlane route from our construction ships '
                    '(wormholes and gateways not counted). system_deposits = monthly base yield of the deposits on every '
                    'surveyed body of the system (stars, moons and asteroids included), before any bonus; planet features that yield nothing '
                    'are left out (system_survey shows them)'}


# ---------------- 星系勘测情报（只读；只给我方已勘测 / 已探索的，等同界面星系视图） ----------------
_DEPOSIT_DEFS: dict = {}
_RES_WEIGHT = {'energy': 1, 'minerals': 1, 'food': 1, 'trade': 1, 'physics_research': 2, 'society_research': 2,
               'engineering_research': 2, 'alloys': 3, 'consumer_goods': 2, 'unity': 2, 'influence': 4}


def _deposit_defs() -> dict:
    """common/deposits: {key: {produces, station, category, is_for_colonizable}}, and for a planet blocker (category with
    blocker = yes in common/deposit_categories) also {blocker, days, cost, prerequisites, planet_modifier, never_clearable}:
    days / cost are the values of the definition, before the empire's modifiers; prerequisites = the clearing technology."""
    if _DEPOSIT_DEFS:
        return _DEPOSIT_DEFS
    import re
    from . import config
    from .clausewitz import parse_script
    num = re.compile(r'^(@\w+)\s*=\s*(-?[\d.]+)', re.M)
    blocker_cats = set()
    for f in sorted((config.GAME_DIR / 'common' / 'deposit_categories').glob('*.txt')):
        cats = parse_script(f.read_bytes())
        blocker_cats |= {k for k, v in cats.items() if isinstance(v, dict) and v.get('blocker') == 'yes'}

    def numbers(blk, local) -> dict:
        out = {}
        for rk, rv in (blk.items() if isinstance(blk, dict) else ()):
            try:
                out[rk] = float(local.get(rv, rv) if isinstance(rv, str) else rv)
            except (TypeError, ValueError):
                pass
        return out

    for f in sorted((config.GAME_DIR / 'common' / 'deposits').glob('*.txt')):
        raw = f.read_bytes()
        local = dict(num.findall(raw.decode('utf-8-sig', errors='ignore')))
        try:
            d = parse_script(raw)
        except Exception:  # noqa: BLE001
            continue
        for k, v in (d.items() if isinstance(d, dict) else []):
            if not (isinstance(v, dict) and k.startswith('d_')):
                continue
            res = v.get('resources') if isinstance(v.get('resources'), dict) else {}
            prod = {}
            for blk in _as_list_any(res.get('produces')):
                if isinstance(blk, dict):
                    for rk, rv in blk.items():
                        if rk in ('trigger', 'mult'):
                            continue
                        try:
                            prod[rk] = prod.get(rk, 0) + float(local.get(rv, rv) if isinstance(rv, str) else rv)
                        except (TypeError, ValueError):
                            pass
            _DEPOSIT_DEFS[k] = {'produces': prod or None, 'station': v.get('station'), 'category': v.get('category') or res.get('category'),
                                'is_for_colonizable': v.get('is_for_colonizable') == 'yes'}
            if v.get('category') not in blocker_cats:
                continue
            cost: dict = {}
            for blk in _as_list_any(res.get('cost')):
                if isinstance(blk, dict) and 'trigger' not in blk:
                    cost.update(numbers(blk, local))
            can = v.get('can_be_cleared')
            _DEPOSIT_DEFS[k].update(
                blocker=True, days=numbers({'time': v.get('time')}, local).get('time'), cost=cost,
                prerequisites=[str(x) for x in _as_list_any(v.get('prerequisites'))],
                planet_modifier=numbers(v.get('planet_modifier'), local),
                never_clearable=isinstance(can, dict) and can.get('always') == 'no')
    return _DEPOSIT_DEFS


def _survey_counts(s, planet_ids, game_surveyed: bool | None) -> dict:
    """How many bodies are still unsurveyed for us. unsurveyed_planets = bodies with no surveyor in the save. The save keeps
    only the FIRST surveyor, so a body first surveyed by another empire is neither surveyed nor unsurveyed for us as far as the
    save can tell (first_surveyed_by_other_empire). The game's per-system answer settles the rest: game_surveyed False = the
    game would still accept a survey order = at least one body is open, so a count of 0 is raised to 1 and flagged as a
    minimum (rank_outpost_targets showed 0 for Uzun while the game refused its outpost as not fully surveyed)."""
    if game_surveyed is True:
        return {'unsurveyed_planets': 0, 'first_surveyed_by_other_empire': 0, 'unsurveyed_is_minimum': False}
    pl = s._section('planets').get('planet') or {}
    n_open = n_other = 0
    for pid in planet_ids:
        p = pl.get(str(pid)) or {}
        if not s.planet_surveyed_hint(p):
            n_open += 1
        elif s.planet_first_surveyed_by_other(p):
            n_other += 1
    minimum = game_surveyed is False and n_open == 0
    return {'unsurveyed_planets': 1 if minimum else n_open, 'first_surveyed_by_other_empire': n_other,
            'unsurveyed_is_minimum': minimum}


def _system_intel(s, sid: str, species: dict | None = None, game_surveyed: bool | None = None) -> dict:
    """单个星系的勘测情报（只含我方已勘测的星球）。species = 用来估宜居度的物种（默认建国物种）。
    game_surveyed = _game_survey_status for this system: True -> every planet counts as surveyed (the game says so);
    False / None -> per planet from the save (planet_surveyed_hint)."""
    from .localisation import render, table
    me = str(s.player_country_id())
    G = s._section('galactic_object')
    pl = s._section('planets').get('planet') or {}
    g = G.get(sid) or {}
    known = _known_systems(s)
    if sid not in known:
        return {'system_id': int(sid), 'discovered': False}
    owners = _system_owners(s)
    names = {str(k): render(v.get('name')) for k, v in s.countries().items() if isinstance(v, dict)}
    defs = _deposit_defs()
    loc = table()
    planets, yields, score = [], {}, 0.0
    for pid in [str(x) for x in _as_list_any(g.get('planet'))]:
        p = pl.get(pid) or {}
        # game_surveyed is per SYSTEM: False only means "some body is still unsurveyed", never "this planet is"
        surveyed = game_surveyed is True or s.planet_surveyed_hint(p)
        if not surveyed:
            planets.append({'planet_id': int(pid), 'name': render(p.get('name')), 'surveyed': False})
            continue
        cls = str(p.get('planet_class') or '')
        deps = []
        for t in _planet_deposits(s, p):
            d = defs.get(t, {})
            nm = (_strip_fmt_any(loc.get(t)) or '').strip()
            deps.append({'deposit': t, 'name': nm if nm and not nm.startswith(('+', '-')) else None, 'produces': d.get('produces'),
                         'station': {'shipclass_mining_station': 'mining', 'shipclass_research_station': 'research'}.get(d.get('station')),
                         'blocker': 'blocker' in str(d.get('category') or ''), 'colony_deposit': d.get('is_for_colonizable')})
            if d.get('station') and p.get('colony') is None:
                for rk, rv in (d.get('produces') or {}).items():
                    yields[rk] = yields.get(rk, 0) + rv
                    score += rv * _RES_WEIGHT.get(rk, 4)  # 其余（稀有 / 战略资源）权重 4
        row = {'planet_id': int(pid), 'name': render(p.get('name')), 'class': cls, 'size': _f_int(p.get('planet_size')),
               'deposits': deps, 'colonized_by': names.get(str(p.get('owner'))) if p.get('owner') is not None else None,
               'anomaly': bool(p.get('anomaly'))}
        if species is not None and not cls.endswith('_star') and 'asteroid' not in cls and cls != 'pc_gas_giant' \
                and p.get('colony') is None and cls in _planet_climates():
            hab = _habitability_guess(species, cls)
            row['habitability_guess'] = hab
            if hab in ('理想类型', '盖亚（理想）'):
                score += 5
            elif hab.startswith('同气候'):
                score += 2
        planets.append(row)
    nbr = []
    for h in _as_list_any(g.get('hyperlane')):
        t = str(h.get('to')) if isinstance(h, dict) else None
        if not t:
            continue
        o = owners.get(t) if t in known else None
        nbr.append({'system_id': int(t), 'system': s._system_name(t), 'owner': ('us' if o == me else names.get(o)) if o else
                    ('unclaimed' if t in known else 'unknown (unexplored)')})
    o = owners.get(sid)
    return {'system_id': int(sid), 'system': s._system_name(sid), 'discovered': True,
            'owner': ('us' if o == me else names.get(o)) if o else 'unclaimed', 'star_class': g.get('star_class'),
            'hyperlanes': len(nbr), 'neighbours': nbr, 'planets': planets,
            'surveyed_per_game': game_surveyed,
            'survey_counts': _survey_counts(s, [str(x) for x in _as_list_any(g.get('planet'))], game_surveyed),
            'station_yield_per_month': {k: round(v, 2) for k, v in yields.items()}, 'value_score': round(score, 1)}


def _founder_species_obj(s) -> dict:
    _, c = s.country(None)
    return s._section('species_db').get(str(c.get('founder_species_ref'))) or {}


@action('system_survey', '星系勘测情报（只读，等同界面星系视图；只给我方已勘测的星球，没勘测的标 surveyed=false）：每颗星球类型 / 大小 / 资源点'
        '（产出、可建采矿站 / 研究站、是否障碍）/ 建国物种宜居度（游戏的数 + 粗估）/ 异常；星系汇总：前哨 + 建站后每月产出、超空间航道数、邻居归属、价值分',
        params={'system_id': '星系 ID', 'max_age_s': '快照最大陈旧秒数，默认 60'})
def _system_survey(ctx, system_id, max_age_s: float = 60) -> dict:
    s = ctx.snapshot(max_age_s)
    sid = str(int(system_id))
    out = _system_intel(s, sid, _founder_species_obj(s), _game_survey_status(ctx, s, [sid])[sid])
    _add_exact_habitability(ctx, s, [out])
    out['survey_in_progress'] = _survey_activity(s).get(sid) or []
    out['survey_note'] = _SURVEY_NOTE
    out['note'] = ('value_score = 站点每月产出加权（能量 / 矿物 / 食物 1、科研 2、合金 3、稀有资源 4）+ 可殖民理想星球 5 / 同气候 2；'
                   'habitability = founder species, as the planet view shows it (0.8 = 80%, null = not known: the body may be '
                   'unsurveyed for us); habitability_guess = climate guess, the one value_score uses. 产出不含科技 / 修正')
    return out


def _survey_blocked(r: dict) -> bool:
    """The save or the game's survey check says a body of this system is still unsurveyed for us: outposts are refused there."""
    return r.get('unsurveyed_planets', 0) > 0 or r.get('survey_complete_per_game') is False


def _needs_survey_row(r: dict, reason: str) -> dict:
    keep = ('system_id', 'system', 'jumps', 'value_score', 'unsurveyed_planets', 'unsurveyed_is_minimum',
            'first_surveyed_by_other_empire', 'survey_complete_per_game', 'survey_in_progress')
    return {**{k: r[k] for k in keep if k in r}, 'surveyed': False, 'why': reason}


def split_unsurveyed_targets(pipe, s, rows: list, top: int, fleet_id=None) -> tuple[list, list]:
    """(targets, needs_survey) from value-sorted rows. A system with a body still unsurveyed for us is refused by the game ("The
    Dultauri system is not fully surveyed", minister 2216.04: it was ranked 2nd, reachable true), so it goes to needs_survey;
    the rest get the game's dry run with a construction ship until `top` rows pass it. A dry run that names the survey moves the
    row too and the next one fills its place. Rows with no constructor to check with stay in targets unchecked."""
    targets, needs = [], []
    for r in rows:
        if _survey_blocked(r):
            needs.append(_needs_survey_row(r, 'a body is still unsurveyed for us (save / survey check)'))
            continue
        if len(targets) >= top:
            continue
        # fleet_id given: check with it; otherwise with the construction ship nearest to each target
        fid, jumps = (fleet_id, None) if fleet_id is not None else _nearest_constructor(s, r['system_id'])
        if fid is not None:
            g = pipe.build_outpost(int(fid), int(r['system_id']), dry_run=True)
            text = str(g.get('output') or '')
            if 'not fully surveyed' in text.lower():
                needs.append(_needs_survey_row(r, f'game dry run: {text}'))
                continue
            r['checked_with_fleet'] = int(fid)
            if jumps is not None:
                r['constructor_jumps'] = jumps
            r['game_check'] = g.get('output')
            r['game_ok'] = bool(g.get('game_ok'))
            r['reachable'] = 'no route' not in text.lower()
        r['surveyed'] = True if r.get('survey_complete_per_game') is True else None
        targets.append(r)
    return targets, needs


@action('rank_outpost_targets','前哨候选按价值排序（只读）：list_outpost_targets 的星系逐个算 system_survey 的价值分、站点产出、邻居归属；'
        '再用一艘建造船让游戏 dry-run 一次（game_check：能否到达等，不下令）',
        params={'max_jumps': '离我方星系几跳以内，默认 3', 'top': '列前几个，默认 15', 'fleet_id': '用哪艘建造船做 game_check，默认每个目标用离它最近的那艘',
                'max_age_s': '快照最大陈旧秒数，默认 60'})
def _rank_outpost_targets(ctx, max_jumps: int = 3, top: int = 15, fleet_id=None, max_age_s: float = 60) -> dict:
    s = ctx.snapshot(max_age_s)
    sp = _founder_species_obj(s)
    rows = []
    targets = s.outpost_targets(max(1, min(int(max_jumps), 5)))
    gs = _game_survey_status(ctx, s, [str(t['system_id']) for t in targets])
    activity = _survey_activity(s)
    intels = [_system_intel(s, str(t['system_id']), sp, gs.get(str(t['system_id']))) for t in targets]
    _add_exact_habitability(ctx, s, intels)
    for t, sv in zip(targets, intels):
        if not sv.get('discovered'):
            continue
        sc = sv['survey_counts']
        unsurveyed = sc['unsurveyed_planets']
        colonizable = [p['name'] for p in sv['planets'] if str(p.get('habitability_guess', '')).startswith(('理想', '盖亚', '同气候'))]
        rows.append({'system_id': sv['system_id'], 'system': sv['system'], 'jumps': t['jumps'], 'value_score': sv['value_score'],
                     'station_yield_per_month': sv['station_yield_per_month'], 'colonizable_guess': colonizable,
                     'habitability': {p['name']: p['habitability'] for p in sv['planets'] if p.get('habitability') is not None},
                     'unsurveyed_planets': unsurveyed, 'unsurveyed_is_minimum': sc['unsurveyed_is_minimum'],
                     'first_surveyed_by_other_empire': sc['first_surveyed_by_other_empire'],
                     'survey_complete_per_game': sv['surveyed_per_game'], 'hyperlanes': sv['hyperlanes'],
                     'survey_in_progress': activity.get(str(sv['system_id'])) or [],
                     'bordering': sorted({n['owner'] for n in sv['neighbours'] if n['owner'] not in ('us', 'unclaimed', 'unknown (unexplored)')})})
        if t.get('influence_estimate') is not None:
            rows[-1]['influence_estimate'] = t['influence_estimate']
        if t.get('outpost_ordered'):
            rows[-1]['outpost_ordered'] = t['outpost_ordered']
    rows.sort(key=lambda r: (-r['value_score'], r['jumps']))
    fallen_empire_risk = split_fallen_empire_risk(s, rows)
    # minister 2217.02: systems with an outpost already under way took top places (game_ok false, "already performing this order")
    already_ordered = [r for r in rows if r.get('outpost_ordered')]
    rows = [r for r in rows if not r.get('outpost_ordered') and not r.get('fallen_empire_demands_clear_borders')]
    targets, needs_survey = split_unsurveyed_targets(ctx.pipe(), s, rows, max(1, int(top)), fleet_id)
    return {'snapshot_date': s.date, 'targets': targets, 'needs_survey': needs_survey, 'survey_note': _SURVEY_NOTE,
            'already_ordered': [{'system_id': r['system_id'], 'system': r['system'], 'jumps': r['jumps'],
                                 'value_score': r['value_score'], 'outpost_ordered': r['outpost_ordered'],
                                 **({'fallen_empire_border': r['fallen_empire_border']} if r.get('fallen_empire_border') else {})}
                                for r in already_ordered],
            'fallen_empire_risk': fallen_empire_risk,
            'fallen_empire_note': 'fallen_empire_risk = systems one hyperlane from a fallen empire that demands clear borders '
                                  '(xenophobe): an outpost there brings fallen_empires.7 once its opinion of us is < -99 (accept = '
                                  'lose the non-capital colonies and starbases in every system next to it + 10 years humiliated). '
                                  'They are not in targets; the outpost action refuses them unless accept_fallen_empire_risk=true. '
                                  'fallen_empire_border on a row (targets / already_ordered) names a fallen empire next door',
            'already_ordered_note': 'already_ordered = systems one of our construction ships already has an outpost order for '
                                    '(under way or queued); they are not in targets and take no place in top',
            'needs_survey_note': 'needs_survey = systems the game refuses an outpost in until our science ships finish surveying '
                                 'them (the save or the game says a body is still unsurveyed for us, or the dry run said "not fully '
                                 'surveyed"); they are not in targets. Survey first (survey_system), then rank again',
            'note': '价值分见 system_survey 说明；unsurveyed_planets > 0 的分数偏低（没勘测的不计）。'
                    'The save keeps only the FIRST surveyor of a body: bodies first surveyed by another empire '
                    '(first_surveyed_by_other_empire) may still be unsurveyed for us. survey_complete_per_game=false means the game '
                    'would accept a survey order there, i.e. the outpost is refused as not fully surveyed; then unsurveyed_planets '
                    'is at least 1 (unsurveyed_is_minimum=true) - send a science ship (survey_system) first. '
                    'game_check = 用 checked_with_fleet（默认离该星系最近的建造船，constructor_jumps 跳）让游戏 dry-run 的结果'
                    '（"This Ship is already performing this order" = 这艘船正在修）. '
                    'outpost_ordered = one of our construction ships has this outpost as its current order (under way; building / '
                    'progress say whether work on site has begun) or queued: do not order it again. '
                    'influence_estimate = what the outpost would cost from the border of today (grows with every jump; alloys do not)'}


def split_fallen_empire_risk(s, rows: list[dict]) -> list[dict]:
    """Mark every row next to a fallen empire (fallen_empire_border text; fallen_empire_demands_clear_borders when it is a
    xenophobe that demands clear borders) and return the unordered clear-borders rows: those leave targets. Minister 2219.05:
    the Bintu 306 outpost (ordered 2217.02 through rank_outpost_targets) brought Onotach Remnant's fallen_empires.7 again,
    and the ranking had said nothing about the fallen empire one jump away (Wezen 274)."""
    risk = []
    for r in rows:
        fe = s.fallen_empire_border(str(r['system_id']))
        if not fe:
            continue
        r['fallen_empire_border'] = s.fallen_empire_text(str(r['system_id']))
        if any(x['demands_clear_borders'] for x in fe):
            r['fallen_empire_demands_clear_borders'] = True
            if not r.get('outpost_ordered'):
                risk.append({'system_id': r['system_id'], 'system': r['system'], 'jumps': r['jumps'],
                             'value_score': r['value_score'], 'fallen_empire_border': r['fallen_empire_border']})
    return risk


def _planet_buildings(s, planet_id) -> list:
    """星球上的建筑：区划 → 区域槽 → 区域（zones.<id>.buildings）→ 建筑（buildings.<id> = {type, position}）。"""
    _, layout = actions_planets._planet_zone_layout(s, planet_id)
    ZS = s._section('zone_slots') or {}
    Z = s._section('zones') or {}
    B = s._section('buildings') or {}
    out = []
    for d in layout:
        for sl in d['slots']:
            zid = (ZS.get(str(sl['slot_id'])) or {}).get('zone')
            z = Z.get(str(zid)) if zid is not None else None
            if not isinstance(z, dict):
                continue
            for bid in _as_list_any(z.get('buildings')):
                b = B.get(str(bid)) or {}
                out.append({'building_id': int(bid), 'type': b.get('type'), 'position': _f_int(b.get('position')),
                            'zone_id': int(zid), 'zone_type': z.get('type'), 'zone_slot': sl['slot_type'],
                            'district_id': d['district_id'], 'district_type': d['district_type'], 'ruined': b.get('ruined') == 'yes'})
    return out


@action('list_planet_buildings', '星球上的现有建筑（只读）：建筑 ID、类型、所在区域 zone_id / 区域类型 / 槽位 position、所在区划。'
        '要换建：run_action build {kind: "building", planet_id, type, replace_building_id, dry_run}（同界面点建筑换建，游戏校验并给原因）',
        params={'planet_id': '我方星球 ID', 'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_planet_buildings(ctx, planet_id, max_age_s: float = 60) -> dict:
    from .localisation import table
    s = ctx.snapshot(max_age_s)
    loc = table()
    rows = _planet_buildings(s, planet_id)
    flags = _building_flags()
    for r in rows:
        r['name'] = loc.get(str(r['type']))
        fl = flags.get(str(r['type']), {})
        r['replaceable'] = fl.get('can_demolish', True) and not fl.get('capital', False)
    return {'planet_id': int(planet_id), 'buildings': rows,
            'note': 'replace：build {kind: building, planet_id, type, replace_building_id, dry_run: true} 先校验。首府建筑 building_system_capital 一类游戏不让换'}


_BUILDING_FLAGS: dict = {}


def _building_flags() -> dict:
    """common/buildings：{键: {'can_demolish': bool, 'capital': bool}}（界面不让拆 / 换的建筑）"""
    if _BUILDING_FLAGS:
        return _BUILDING_FLAGS
    import re
    from . import config
    for f in sorted((config.GAME_DIR / 'common' / 'buildings').glob('*.txt')):
        txt = f.read_text(encoding='utf-8-sig', errors='replace')
        heads = list(re.finditer(r'^(building_[A-Za-z0-9_]+)\s*=\s*\{', txt, re.M))
        for i, m in enumerate(heads):
            body = txt[m.end():heads[i + 1].start() if i + 1 < len(heads) else len(txt)]
            _BUILDING_FLAGS[m.group(1)] = {'can_demolish': not re.search(r'^\s*can_demolish\s*=\s*no', body, re.M),
                                           'capital': bool(re.search(r'^\s*capital\s*=\s*yes', body, re.M))}
    return _BUILDING_FLAGS


# ---------------- 巨构（只读；2026-12-02，大臣缺口 B） ----------------
_MEGA_DEFS: dict = {}


def _mega_defs() -> dict:
    """common/megastructures：{键: {upgrade_from, prerequisites, cost, build_time, tech_in_possible, dlc, placement}}"""
    if _MEGA_DEFS:
        return _MEGA_DEFS
    import re
    from . import config
    from .clausewitz import parse_script
    gd = config.GAME_DIR / 'common'
    num = re.compile(r'^(@\w+)\s*=\s*(-?[\d.]+)', re.M)
    gvars = {}
    for f in sorted((gd / 'scripted_variables').glob('*.txt')):
        gvars.update(dict(num.findall(f.read_bytes().decode('utf-8-sig', errors='ignore'))))
    for f in sorted((gd / 'megastructures').glob('*.txt')):
        raw = f.read_bytes()
        local = {**gvars, **dict(num.findall(raw.decode('utf-8-sig', errors='ignore')))}
        try:
            d = parse_script(raw)
        except Exception:  # noqa: BLE001
            continue
        for k, v in (d.items() if isinstance(d, dict) else []):
            if not isinstance(v, dict) or k.startswith('@'):
                continue
            cost = {}
            for blk in _as_list_any((v.get('resources') or {}).get('cost') if isinstance(v.get('resources'), dict) else None):
                if not isinstance(blk, dict):
                    continue
                trig = str(blk.get('trigger') or '')
                if 'yes' in trig and ('bio_ships' in trig or 'nomad' in trig):
                    continue  # 生物舰船 / 游牧专用的那份
                for rk, rv in blk.items():
                    if rk in ('trigger', 'mult'):
                        continue
                    try:
                        cost[rk] = float(local.get(rv, rv) if isinstance(rv, str) else rv)
                    except (TypeError, ValueError):
                        cost[rk] = rv
                break
            possible = str(v.get('possible'))
            techs = sorted(set(re.findall(r"'has_technology': '(\w+)'", possible)))
            req = _dlc_requirements(v.get('potential')) + _dlc_requirements(v.get('possible'))
            req += re.findall(r"'host_has_dlc': '([^']+)'", str(v.get('potential')) + possible)
            ok = True
            for t in req:
                ok = ok and (actions_diplomacy._dlc_trigger_installed(t) if t.startswith('has_') else
                             any(w in ' '.join(actions_diplomacy._installed_dlc_folders()) for w in t.lower().replace("'", '').split()[:1]))
            bt = v.get('build_time')
            _MEGA_DEFS[k] = {'upgrade_from': [str(x) for x in _as_list_any(v.get('upgrade_from'))] or None,
                             'prerequisites': [str(x) for x in _as_list_any(v.get('prerequisites'))] or None,
                             'possible_techs': techs or None, 'cost': cost or None,
                             'build_days': float(local.get(bt, bt)) if bt is not None and str(local.get(bt, bt)).replace('.', '').isdigit() else bt,
                             'potential_never': str(v.get('potential')) == "{'always': 'no'}",
                             'placement': v.get('placement_rules') is not None, 'requires_dlc': req or None, 'dlc_ok': ok,
                             'file': f.name}
    return _MEGA_DEFS


_TECH_DLC: dict = {}


def _tech_dlc() -> dict:
    """common/technology：{科技: [potential 里要求的 DLC 触发器]}（巨构的 DLC 门槛挂在前置科技上，如 tech_matter_decompressor 要 has_megacorp_dlc）"""
    if _TECH_DLC:
        return _TECH_DLC
    import re
    from . import config
    for f in sorted((config.GAME_DIR / 'common' / 'technology').glob('*.txt')):
        txt = f.read_text(encoding='utf-8-sig', errors='replace')
        heads = list(re.finditer(r'^(tech_\w+)\s*=\s*\{', txt, re.M))
        for i, m in enumerate(heads):
            body = txt[m.end():heads[i + 1].start() if i + 1 < len(heads) else len(txt)]
            pm = re.search(r'potential\s*=\s*\{(.*?)\n[ \t]*\}', body, re.S)  # 有的文件用 tab、有的用 4 空格缩进
            req = sorted(set(re.findall(r'(has_\w+_dlc)\s*=\s*yes', pm.group(1)))) if pm else []
            if pm and re.search(r'is_nomadic\s*=\s*yes', pm.group(1)):
                req.append('is_nomadic')  # 游牧专用（本局不是游牧）
            _TECH_DLC[m.group(1)] = req
    return _TECH_DLC


def _megastructure_builds(s) -> list[dict]:
    """Habitats / megastructures our construction ships are building or have queued. The save keeps an unfinished one only in the
    ship's order (no megastructure entry yet); its progress counts days, one per day (see gamestate._order_row)."""
    defs = _mega_defs()
    F = s._section('fleet') or {}
    rows = []
    for f in _constructors(s):
        raw = F.get(str(f['fleet_id'])) or {}
        for blk in (raw.get('current_order'), raw.get('order')):
            for node in _as_list_any((blk or {}).get('build_megastructure_fleet_order') if isinstance(blk, dict) else None):
                if not isinstance(node, dict):
                    continue
                o = s._order_row('build_megastructure_fleet_order', node)
                done, days = o.get('progress') or 0, (defs.get(str(o.get('type'))) or {}).get('build_days')
                row = {'fleet_id': f['fleet_id'], 'fleet': f.get('name'), 'type': o.get('type'), 'planet_id': o.get('planet_id'),
                       'planet': o.get('planet'), 'system': o.get('system'),
                       'state': 'building' if o['building'] else ('queued' if blk is raw.get('order') else 'on its way'),
                       'progress_days': done, 'base_build_days': days}
                if isinstance(days, float) and o['building']:
                    row['days_left_without_speed_bonus'] = max(days - done, 0)
                rows.append(row)
    return rows


@action('list_megastructures', 'Habitats and megastructures being built (under_construction: progress, days left); '
        '巨构（只读）：我方现有巨构（含破损的环世界等）及其下一阶段 / 修复（花费、工期、需要的科技、有没有）；'
        '以及新建各类巨构需要的科技和 DLC。建 / 修目前只有 build_habitat（栖息地）能下单',
        params={'max_age_s': '快照最大陈旧秒数，默认 300'})
def _list_megastructures(ctx, max_age_s: float = 300) -> dict:
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    defs = _mega_defs()
    techs = actions_government._CountryTriggers(s).techs
    G = s._section('galactic_object') or {}
    ours = []
    for mid, m in (s._section('megastructures') or {}).items():
        if not isinstance(m, dict) or str(m.get('owner')) != me:
            continue
        t = str(m.get('type'))
        sid = str((m.get('coordinate') or {}).get('origin'))
        nxt = []
        for k, d in defs.items():
            if d['upgrade_from'] and t in d['upgrade_from']:
                need = sorted(set((d['prerequisites'] or []) + (d['possible_techs'] or [])))
                nxt.append({'next': k, 'cost': d['cost'], 'build_days': d['build_days'], 'needs_tech': need,
                            'missing_tech': [x for x in need if x not in techs], 'dlc_ok': d['dlc_ok']})
        ours.append({'megastructure_id': int(mid), 'type': t, 'system_id': int(sid) if sid.isdigit() else sid,
                     'system': render((G.get(sid) or {}).get('name')), 'planet_id': None if str(m.get('planet')) == '4294967295' else m.get('planet'),
                     'next_stages': nxt})
    starts = []
    for k, d in defs.items():
        if d['upgrade_from'] or d['potential_never'] or not d['prerequisites']:
            continue
        need = sorted(set(d['prerequisites'] + (d['possible_techs'] or [])))
        tdlc = sorted({x for t in need for x in _tech_dlc().get(t, [])})
        ok = d['dlc_ok'] and all(x != 'is_nomadic' and actions_diplomacy._dlc_trigger_installed(x) for x in tdlc)
        starts.append({'type': k, 'name': render({'key': k}) or k, 'cost': d['cost'], 'build_days': d['build_days'],
                       'needs_tech': need, 'missing_tech': [x for x in need if x not in techs],
                       'dlc_ok': ok, 'requires_dlc': sorted(set((d['requires_dlc'] or []) + tdlc)) or None})
    starts.sort(key=lambda r: (not r['dlc_ok'], len(r['missing_tech']), r['type']))
    return {'under_construction': _megastructure_builds(s), 'ours': ours, 'new_builds': starts,
            'has_mega_engineering': 'tech_mega_engineering' in techs,
            'note': '修复破损环世界 = 巨构"升级"（ring_world_ruined → ring_world_restored，10000 合金、3600 天，要 tech_mega_engineering、'
                    '星系内全部星球已勘测）。升级 / 新建非栖息地巨构的下单命令还没做（等有 Mega-Engineering 再录）'}


# ---------------- 前超光速文明（2026-12-02，大臣缺口 F 的基础部分） ----------------
# 观察站 = 建造命令（同前哨 / 采矿站，fleet_target_order build）目标 {0, 星球, -1}、种类 **9**。
# 【已验证 dry-run 2209.06】建造船 2 对 Jibru 母星 Ijax II（919）：种类 9 接受；5 / 6 报"不能建在有人居住的星球上"，其他种类无原因拒。
# 观察站任务（common/observation_station_missions：no_observation / passive_observation / specimen_collection，后者要
# interference_active / aggressive 政策）的设置命令还没录（要先有一座观察站）。

@action('list_primitives', '前超光速文明（只读，只列接触过的）：文明名、母星、所在星系、是不是在我方边境内、我方有没有观察站',
        params={'max_age_s': '快照最大陈旧秒数，默认 120'})
def _list_primitives(ctx, max_age_s: float = 120) -> dict:
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    known = s.known_country_ids()
    P = s._section('planets')['planet']
    owners = _system_owners(s)
    # 观察站 = 我方 fleet，ship_class=shipclass_observation_station，movement_manager.orbit.orbitable.planet = 母星，
    # mission.mission = 当前任务（2211 核对：Ijax II 919 上的 fleet 792，passive_observation，预算 station_observer_missions 社会研究 +4）
    obs_at = {}
    _, _mc = s.country(me)
    _flt = s._section('fleet') or {}
    for _ref in _as_list_any((_mc.get('fleets_manager') or {}).get('owned_fleets')):
        fid = str(_ref.get('fleet') if isinstance(_ref, dict) else _ref)
        f = _flt.get(fid)
        if not isinstance(f, dict) or 'observation' not in str(f.get('ship_class')):
            continue
        pl = str((((f.get('movement_manager') or {}).get('orbit') or {}).get('orbitable') or {}).get('planet'))
        obs_at[pl] = {'fleet_id': int(fid), 'mission': (f.get('mission') or {}).get('mission')}
    rows = []
    for cid, c in s.countries().items():
        if not isinstance(c, dict) or c.get('type') != 'primitive' or str(cid) not in known:
            continue
        for pid, p in P.items():
            if isinstance(p, dict) and str(p.get('owner')) == str(cid):
                sid = str((p.get('coordinate') or {}).get('origin'))
                rows.append({'country_id': int(cid), 'name': render(c.get('name')), 'planet_id': int(pid), 'planet': render(p.get('name')),
                             'planet_class': p.get('planet_class'), 'system_id': int(sid) if sid.isdigit() else sid,
                             'system_owner': owners.get(sid), 'inside_our_borders': str(owners.get(sid)) == me,
                             'our_observation_post_here': str(pid) in obs_at, 'observation_post': obs_at.get(str(pid))})
    return {'primitives': rows, 'note': '建观察站：run_action build_observation_post {fleet_id(建造船), planet_id}（或给建造船开 automate_fleet observation_posts）。'
                                        '观察站任务（被动观察 = 社会研究）的设置工具等有了第一座观察站再录'}


@action('build_observation_post', '【会改动游戏】派建造船在前超光速文明的母星上空建观察站——和右键"建观察站"一样（游戏校验、扣资源）',
        params={'fleet_id': '建造船舰队 ID', 'planet_id': '前超光速文明母星（list_primitives）', 'append': '追加到指令队列，默认 false',
                'dry_run': '只校验，默认 false'})
def _build_observation_post(ctx, fleet_id, planet_id, append: bool = False, dry_run: bool = False) -> dict:
    s = ctx.snapshot(120)
    p = (s._section('planets')['planet']).get(str(planet_id))
    if not isinstance(p, dict):
        raise ValueError(f'没有星球 {planet_id}')
    _, c = s.country(str(p.get('owner'))) if p.get('owner') is not None else (None, {})
    if (c or {}).get('type') != 'primitive':
        raise ValueError(f'星球 {planet_id} 不是前超光速文明的星球')
    r = ctx.pipe().request('fleet_target_order', order='build', fleet_id=int(fleet_id), target_type=0, target_id=int(planet_id),
                           system_id=-1, kind=9, append=bool(append), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}


@action('upgrade_defense_platforms', '【会改动游戏】把某恒星基地的全部防御平台升级到最新设计——和 Defenses 页"Upgrade All"一样（游戏校验、扣合金）',
        params={'starbase_id': '我方恒星基地 ID', 'dry_run': '只校验，默认 false'})
def _upgrade_defense_platforms(ctx, starbase_id, dry_run: bool = False) -> dict:
    # 命令 0x25ab0c0（signatures.h kPlatformUpgradeAll）；校验带原因（"This Starbase has no Defense Platforms" 等，2209 dry-run 核对）
    r = ctx.pipe().request('upgrade_platforms', starbase_id=int(starbase_id), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}


# ---------------- Megastructure builds beyond habitats (2026-12-02) ----------------
# Same command as build_habitat (0x259a2e8 via pipe op build_megastructure, entity built with the megastructure type at a planet/star).
# Guard here instead of trusting the game: block types whose required tech we lack or whose DLC is not installed
# (list_megastructures.new_builds carries needs_tech / missing_tech / dlc_ok). Only the habitat path has been exercised in game.
@action('build_megastructure', '【dry_run=false 时会改动游戏】让建造船在某星球 / 恒星处开工一种巨构（戴森球、环世界、哨站阵列、科学枢纽…，'
        '和界面"建造巨构"同一条命令，游戏校验位置 / 花费）。先查本工具的科技 / DLC 门槛：缺科技或缺 DLC 直接拒。栖息地用 build_habitat',
        params={'fleet_id': '建造船舰队 ID', 'planet_id': '星球 / 恒星的星球 ID', 'type': '巨构键（list_megastructures.new_builds 的 type，如 dyson_sphere_0）',
                'dry_run': '只校验，默认 false'})
def _build_megastructure(ctx, fleet_id, planet_id, type, dry_run: bool = False) -> dict:  # noqa: A002
    info = _list_megastructures(ctx)
    nb = {x['type']: x for x in info.get('new_builds') or []}
    t = str(type)
    if t.startswith('habitat_'):
        raise ValueError('栖息地用 build_habitat')
    if t not in nb:
        raise ValueError(f'{t} 不是可新建的巨构；可选：{sorted(nb)}')
    x = nb[t]
    if not x.get('dlc_ok', True):
        return {'ok': False, 'refused_by_tool': True, 'output': f'{t} 需要 DLC {x.get("requires_dlc")}（本机没装）'}
    if x.get('missing_tech'):
        return {'ok': False, 'refused_by_tool': True, 'output': f'{t} 还缺科技 {x["missing_tech"]}'}
    r = ctx.pipe().request('build_megastructure', fleet_id=int(fleet_id), planet_id=int(planet_id), type=t, dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run), 'cost': x.get('cost'),
            'build_days': x.get('build_days')}


# ---------------- Special projects (debris research etc.; recorded 2443.12 from the Situation Log) ----------------
_PROJECT_DEFS: dict = {}


def _triggered_requirement(tr) -> str:
    """What a `triggered_requirement` block asks for: the ship classes its trigger names, else its text key. Arkship fleets
    (nomads) are accepted next to the class and are not listed."""
    classes, todo = [], [tr.get('trigger')] if isinstance(tr, dict) else []
    while todo:
        node = todo.pop(0)
        if isinstance(node, list):
            todo.extend(node)
        elif isinstance(node, dict):
            for k, v in node.items():
                if k == 'is_ship_class':
                    classes.extend(str(x) for x in _as_list_any(v))
                elif k not in ('NOT', 'NOR', 'NAND'):
                    todo.append(v)
    return ' or '.join(dict.fromkeys(classes)) or str(tr.get('text') if isinstance(tr, dict) else tr)


def _project_defs() -> dict:
    """common/special_projects: {key: {cost, department, days_to_research, needs_ship, requirements}}. needs_ship = the
    definition has a non-empty `requirements` block (science ship / leader / transport / military fleet / handled by an event)
    or a `triggered_requirement` (fleet-scope trigger: construction ships, some military and science ones);
    the game's start command does not check them, the situation log does."""
    if _PROJECT_DEFS:
        return _PROJECT_DEFS
    import re
    from . import config
    from .clausewitz import parse_script
    gd = config.GAME_DIR / 'common'
    num = re.compile(r'^(@\w+)\s*=\s*(-?[\d.]+)', re.M)
    gvars = {}
    for f in sorted((gd / 'scripted_variables').glob('*.txt')):
        gvars.update(dict(num.findall(f.read_bytes().decode('utf-8-sig', errors='ignore'))))

    def _num(v, local):
        if isinstance(v, dict):
            v = v.get('base')
        try:
            return float(local.get(v, v)) if v is not None else None
        except (TypeError, ValueError):
            return None

    for f in sorted((gd / 'special_projects').glob('*.txt')):
        raw = f.read_bytes()
        local = {**gvars, **dict(num.findall(raw.decode('utf-8-sig', errors='ignore')))}
        try:
            d = parse_script(raw)
        except Exception:  # noqa: BLE001
            continue
        for v in _as_list_any(d.get('special_project') if isinstance(d, dict) else None):
            if not isinstance(v, dict) or not v.get('key'):
                continue
            req = v.get('requirements')
            keys = list(req.keys()) if isinstance(req, dict) else ([str(req)] if req not in (None, '', [], {}) else [])
            keys += [_triggered_requirement(t) for t in _as_list_any(v.get('triggered_requirement'))]
            _PROJECT_DEFS[str(v['key'])] = {
                'cost': _num(v.get('cost'), local), 'department': v.get('tech_department'),
                'days_to_research': _num(v.get('days_to_research'), local), 'needs_ship': bool(keys), 'requirements': keys}
            group = [str(x) for x in _as_list_any(v.get('same_option_group_as')) if isinstance(x, (str, int))]
            if group:
                _PROJECT_DEFS[str(v['key'])]['same_option_group_as'] = group
    return _PROJECT_DEFS


def _project_text(key: str, planet: dict | None) -> dict:
    """{title, description} of a project as the situation log words them: localisation <KEY> and <KEY>_DESC. Only the
    project's own planet is filled in ([From.GetName], [From.GetPlanetMoon]); any other scope stays as written."""
    import re
    from .localisation import _follow, table
    out = {}
    for field, k in (('title', key), ('description', key + '_DESC')):
        t = table().get(k)
        for _ in range(4):  # $KEY$ references may point at further references
            if not t or '$' not in t:
                break
            t = re.sub(r'\$([^$\s]+)\$', _follow, t)
        if not t:
            continue
        if planet:
            name, body = _planet_label(planet), 'moon' if planet.get('moon_of') is not None else 'planet'
            t = re.sub(r'\[from\.(?:planet\.)?getname\]', lambda _m, v=name: v, t, flags=re.I)
            t = re.sub(r'\[from\.(?:planet\.)?getplanetmoon\]', lambda _m, v=body: v, t, flags=re.I)
        out[field] = ' '.join(_strip_fmt_any(t).replace('\\n', ' ').split())
    return out


def _special_projects(s) -> list:
    """Our open special projects (country events.special_project): id, what, system, days_left (timed ones), needs_ship
    (None = definition not found), in_research when a research field is working on it. Finished ones stay in the save with
    status=completed and are left out."""
    from .gamestate import research_queue
    from .localisation import render
    _, c = s.country(None)
    queued = {x['special_project_id']: {'area': a, 'progress': x.get('progress'), 'since': x.get('since')}
              for a, q in research_queue(c).items() for x in (q or []) if x.get('kind') == 'special_project'}
    D = s._section('debris') or {}
    P = (s._section('planets') or {}).get('planet') or {}
    out = []
    choice = {}  # project id -> (definition key, where it is, keys of its option group)
    for sp in _as_list_any((c.get('events') or {}).get('special_project')):
        if not isinstance(sp, dict) or str(sp.get('status')) == 'completed':
            continue
        coord = sp.get('coordinate') or {}
        sysid = None
        df = planet = None
        if sp.get('debris') is not None:
            d = D.get(str(sp['debris'])) or {}
            sysid = str((d.get('coordinate') or {}).get('origin'))
            what = 'debris from ' + (render((s.country(str(d.get('from_country')))[1] or {}).get('name')) if d.get('from_country') in s.countries() else '?') \
                + (f" (resources {d.get('resources')})" if d.get('resources') else '')
        else:
            what = sp.get('special_project')
            if str(coord.get('type')) == '2':
                planet = P.get(str(coord.get('id'))) or None
                sysid = str(((planet or {}).get('coordinate') or {}).get('origin'))
            df = _project_defs().get(str(what))
            choice[int(sp['id'])] = (str(what), (str(coord.get('type')), str(coord.get('id'))), (df or {}).get('same_option_group_as') or [])
        row = {'project_id': int(sp['id']), 'what': what, 'system_id': int(sysid) if sysid and sysid.isdigit() else None,
               'system': s._system_name(sysid) if sysid else None, 'days_left': _f_int(sp.get('days_left')) if sp.get('days_left') else None,
               'needs_ship': True if sp.get('debris') is not None else (df['needs_ship'] if df else None)}
        if sp.get('debris') is None:
            row.update(_project_text(str(what), planet))
        if planet:
            row.update(planet_id=int(coord['id']), planet=_planet_label(planet))
        if df:
            if df['requirements']:
                row['requirements'] = df['requirements']
            row.update({k: df[k] for k in ('cost', 'department', 'days_to_research') if df.get(k) is not None})
        if row['project_id'] in queued:
            row['in_research'] = queued[row['project_id']]
        out.append(row)
    for row in out:
        key, where, group = choice.get(row['project_id'], (None, None, []))
        alt = sorted(i for i, (k2, w2, g2) in choice.items() if i != row['project_id'] and w2 == where and (k2 in group or key in g2))
        if alt:
            row['alternative_to'] = alt
    return out


@action('list_special_projects', '特殊项目（只读）：我方待研究的特殊项目（含战斗残骸，限时的带剩余天数）、所在星系，以及我方每艘科学船能不能去研究'
        '（游戏逐个校验，带原因，如 "We have no way to reach this project"）',
        params={'max_age_s': '快照最大陈旧秒数，默认 120'})
def _list_special_projects(ctx, max_age_s: float = 120) -> dict:
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    sci = [f for f in s.fleets_of(me) if 'science' in str(f.get('class'))]
    pipe = ctx.pipe()
    rows = _special_projects(s)
    F = s._section('fleet') or {}
    on_it = {}  # project id -> [ship on a collect_data order for it, with ETA (movement_manager.path.date)]
    for f in sci:
        raw = F.get(str(f['fleet_id'])) or {}
        cd = (raw.get('current_order') or {}).get('collect_data_fleet_order') or {}
        if cd.get('special_project') is not None:
            mm = raw.get('movement_manager') or {}
            on_it.setdefault(int(cd['special_project']), []).append(
                {'fleet': f"{f['name']} ({f['fleet_id']})", 'now_at': f.get('system'), 'state': mm.get('state'),
                 'eta': (mm.get('path') or {}).get('date')})
    for r in rows:
        if on_it.get(r['project_id']):
            r['assigned'] = on_it[r['project_id']]
        ok, why = [], {}
        for f in sci:
            g = pipe.request('fleet_research_project', fleet_id=int(f['fleet_id']), project_id=r['project_id'], dry_run=True)
            if g.get('game_ok'):
                ok.append(f"{f['name']} ({f['fleet_id']})")
            else:
                why.setdefault(str(g.get('output', '')).replace('game rejected the research order: ', ''), []).append(f['fleet_id'])
        r['science_ships_that_can'] = ok
        r['others_rejected'] = {k: len(v) for k, v in why.items()}
        far = next((v[0] for k, v in why.items() if _out_of_reach(k)), None)
        if far is not None:  # one diagnosis per project (the first out-of-reach ship), our inference
            try:
                lr = _reach_reason(s, int(far), r['project_id'])
                r['out_of_reach_check'] = {'fleet_id': int(far), 'check': lr.get('check'), 'verdict': lr.get('verdict'),
                                           **({'try': lr['try']} if lr.get('try') else {})}
            except Exception as e:
                r['out_of_reach_check'] = {'error': f'{type(e).__name__}: {e}'}
    rows.sort(key=lambda r: (r['days_left'] is None, r['days_left'] or 0))
    return {'snapshot_date': s.date, 'projects': rows,
            'note': 'order: run_action research_project {fleet_id, project_id, append} (the ship flies there and researches; debris give tech '
                    'progress on the components seen). A ship must be able to reach it (access / borders). needs_ship=false: no '
                    'ship can take it; start it with run_action start_special_project {project_id} (research points of `department`). '
                    'title / description = the situation log\'s text ([...] left in it = a scope this tool does not know). '
                    'alternative_to = open projects in the same option group at the same place (same_option_group_as in the '
                    'game files): presumably only one of them can be done, so choose before starting'}


@action('research_project', '【会改动游戏】派科学船研究一个特殊项目（含战斗残骸）——和局势日志 / 右键残骸点 "Research Project" 一样（游戏校验，带原因）。'
        '不加 append 会替换这艘船的当前指令（含自动化）；append=true 排在现有指令之后',
        params={'fleet_id': '我方科学船舰队 ID', 'project_id': '特殊项目 ID（list_special_projects）',
                'append': 'true = 排在现有指令之后，默认 false（替换）', 'dry_run': '只校验，默认 false'})
def _research_project(ctx, fleet_id, project_id, append: bool = False, dry_run: bool = False) -> dict:
    r = ctx.pipe().request('fleet_research_project', fleet_id=int(fleet_id), project_id=int(project_id), append=bool(append),
                           dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'append': bool(append), 'dry_run': bool(dry_run)}
    if not out['ok'] and _out_of_reach(out['output']):
        try:
            out['likely_reason'] = _reach_reason(ctx.snapshot(300), int(fleet_id), int(project_id))
        except Exception as e:  # the diagnosis is advisory: never hide the game's own answer behind it
            out['likely_reason'] = {'error': f'{type(e).__name__}: {e}'}
    return out


_OUT_OF_REACH = ('no way to reach this project', 'SPECIAL_PROJECT_OUT_OF_REACH')


def _out_of_reach(text) -> bool:
    return any(k in str(text or '') for k in _OUT_OF_REACH)


def _reach_reason(s, fleet_id: int, project_id: int) -> dict:
    """Why the game says SPECIAL_PROJECT_OUT_OF_REACH, as far as we can tell (our inference, not the game's words).
    Static reading of the 4.6.2 check (re_notes 2026-12-24): the refusal comes from two tests - (a) the project's location
    must resolve for the fleet owner's country, through an entry the country keeps for that project; if that entry says no
    (what it tests is TODO(RE)) the location counts as 'no system'; (b) the fleet's own pathing to that system. (b) we can
    check with our route search; (a) we cannot see."""
    from .actions_war import _route
    from .localisation import render
    row = next((r for r in _special_projects(s) if r['project_id'] == project_id), None)
    if row is None:
        return {'check': 'project', 'verdict': f'{project_id} is not an open special project of ours on {s.date}'}
    raw = (s._section('fleet') or {}).get(str(fleet_id)) or {}
    at = str(((raw.get('movement_manager') or {}).get('coordinate') or {}).get('origin'))
    if at == '4294967295':  # on a hyperlane: no system
        at = 'None'
    dst = str(row.get('system_id')) if row.get('system_id') is not None else None
    _, c = s.country(None)
    sp = next((x for x in _as_list_any((c.get('events') or {}).get('special_project'))
               if isinstance(x, dict) and str(x.get('id')) == str(project_id)), {})
    scope = (sp.get('scope') or {}).get('type')
    base = {'project': row.get('what'), 'project_system': row.get('system'), 'project_system_id': row.get('system_id'),
            'planet': row.get('planet'), 'project_scope': scope, 'fleet_system_id': int(at) if at.isdigit() else None,
            'source': f'our inference from the snapshot of {s.date}, not the game\'s words'}
    if dst is None:
        return {**base, 'check': 'unknown', 'coordinate_type': (sp.get('coordinate') or {}).get('type'),
                'verdict': 'this tool cannot place the project in a system (not a planet coordinate), so it cannot check the route'}
    if not at.isdigit():
        return {**base, 'check': 'fleet_position',
                'verdict': 'the ship is on a hyperlane; retry when it stands in a system'}
    path, blocked_by, _owners = _route(s, at, dst)
    if path is None:
        names = {cid: render((s.country(cid)[1] or {}).get('name')) for cid in blocked_by}
        return {**base, 'check': 'path', 'blocked_by': {f'{names.get(k)} ({k})': v for k, v in blocked_by.items()},
                'verdict': 'no hyperlane route for this ship: closed borders on every way there (find_route shows the same)'}
    mm = raw.get('movement_manager') or {}
    return {**base, 'check': 'not_borders', 'route_jumps': len(path) - 1, 'fleet_move_state': mm.get('state'),
            'verdict': ('a route exists, so it is not borders. The game\'s other two tests cannot be seen from here: its own '
                        'pathing for this ship at this moment, and whether it can place the project for our empire. Seen once: '
                        'project 41 (planet scope) refused at 2476.05 for UNS Darwin, then accepted for the same ship at '
                        '2476.11 from 5 jumps away with no order - probably the ship was moving or mid-order at .05'),
            'try': ('give the ship no other order, wait until it stands idle in a system (list_fleets: no order), then retry '
                    'with dry_run=true; it does not need to be in the project\'s system. If an idle ship is still refused, '
                    'report it to the tool maker with the project id and the ship\'s list_fleets row')}


def _project_research_effect(s, row: dict) -> dict:
    """What starting a shipless project costs the research field named by its `department`. From the saves (92 scanned, and
    campaign 9's autosaves followed 2240.01 - 2242.06): the project becomes the first item of that field's queue, the
    technology behind it keeps its progress but does not advance, and it advances again once the project is gone."""
    from .actions_reports import _research_rates
    from .gamestate import research_queue
    _, c = s.country(None)
    area = str(row.get('department') or '').replace('_technology', '') or None
    tech = next((x for x in (research_queue(c).get(area) or []) if x.get('kind') != 'special_project'), None)
    rate = (_research_rates(c) or {}).get(area)
    cost = row.get('cost')
    return {
        'area': area,
        'suspends': {'technology': tech['key'], 'progress': tech.get('progress')} if tech else None,
        'points_per_month_now': round(rate, 1) if rate else None,
        'months_at_current_output': round(cost / rate, 1) if cost and rate else None,
        'note': (f'the project goes to the front of the {area} queue and takes the whole {area} output while it runs; '
                 + (f'{tech["key"]} waits behind it with its {tech.get("progress")} points kept and resumes when the project '
                    'ends' if tech else f'no {area} technology is in research now, so nothing is suspended')
                 + ' (seen in saves, not yet started live by us). months_at_current_output = file cost / current monthly '
                   'output; whether the game scales a project cost the way it scales technology cost is not known'),
        'switch_back': 'not verified: nobody has tried set_research on a field while a special project is at the front of its '
                       'queue, so do not count on pausing the project that way',
    }


@action('start_special_project', '【会改动游戏】开始研究一个不需要舰船的特殊项目——和局势日志里点 "Research" 一样（消耗对应学科的研究点数）。'
        '需要科学船 / 舰队的项目（含战斗残骸）会被拒绝，改用 research_project',
        params={'project_id': '特殊项目 ID（list_special_projects，needs_ship=false 的）', 'dry_run': '只校验，默认 false'})
def _start_special_project(ctx, project_id, dry_run: bool = False) -> dict:
    pid = int(project_id)
    snap = ctx.snapshot(120)
    rows = _special_projects(snap)
    row = next((r for r in rows if r['project_id'] == pid), None)
    if row is None:
        return {'ok': False, 'refused_by_tool': True,
                'output': f'{pid} is not an open special project of ours; open: {[(r["project_id"], r["what"]) for r in rows]}'}
    if row['needs_ship'] is None:
        return {'ok': False, 'refused_by_tool': True,
                'output': f'no definition found for {row["what"]}: cannot tell whether it needs a ship, so it is not started blind'}
    if row['needs_ship']:
        return {'ok': False, 'refused_by_tool': True,
                'output': f'{row["what"]} needs a ship or fleet on site ({row.get("requirements") or "debris: science ship"}): '
                          'use research_project {fleet_id, project_id}'}
    if row.get('in_research'):
        ir = row['in_research']
        return {'ok': False, 'refused_by_tool': True,
                'output': f'{row["what"]} is already being researched by {ir["area"]} since {ir["since"]} '
                          f'({ir["progress"]} of {row.get("cost")} points)'}
    effect = _project_research_effect(snap, row)
    r = ctx.pipe().request('start_special_project', project_id=pid, dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run), 'project': row['what'],
           'cost': row.get('cost'), 'department': row.get('department'), 'research_effect': effect}
    txt = str(r.get('output', ''))
    if not out['ok'] and txt.startswith('game rejected') and ':' not in txt:
        out['hint'] = ('the game gives no reason for this refusal; from reading its check (not yet seen live) it fails when the '
                       'project is already being researched or is no longer open - look at the situation log')
    return out
