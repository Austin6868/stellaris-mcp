"""Planets: buildings / districts / zones / ships build queue, designation, colony ascension, jobs, growth, resettlement, terraforming.

Split out of actions_registry.py (2026-12-02); see actions_registry.py for how the parts are loaded."""
from __future__ import annotations

from collections import Counter

from . import actions_automation, actions_expansion, actions_fleets, actions_government, actions_reports, building_defs
from .actions_core import _as_list_any, _designs_of, _f_float, _f_int, _game_keys, _no_design_error, _planet_label, action


# ---------------- 星球建造 / 造船（命令层，和界面点按钮一样：游戏校验 + 扣资源） ----------------

def _top_keys(folder) -> list[str]:
    """游戏定义文件夹里的顶层键（建筑 / 区划类型名）：行首 "名字 = {"。"""
    import re
    keys = []
    for f in sorted(folder.glob('*.txt')):
        text = f.read_text(encoding='utf-8-sig', errors='ignore')
        for m in re.finditer(r'^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*\{', text, re.M):
            keys.append(m.group(1))
    return keys


_DISTRICT_SETS: dict = {}


def _district_sets(game_dir) -> dict:
    """{planet class: district_set} from common/planet_classes (top-level `district_set = X` of each class; classes without
    one - stars, asteroids, gas giants - are left out). Cached per game folder."""
    import re
    key = str(game_dir)
    if key in _DISTRICT_SETS:
        return _DISTRICT_SETS[key]
    out: dict = {}
    for f in sorted((game_dir / 'common' / 'planet_classes').glob('*.txt')):
        text = re.sub(r'#[^\n]*', '', f.read_text(encoding='utf-8-sig', errors='replace'))
        depth, cur = 0, None
        for tok in re.finditer(r'\{|\}|([A-Za-z_@][A-Za-z0-9_@.]*)\s*=\s*(\{|[A-Za-z0-9_\-."]+)', text):
            s = tok.group(0)
            if s == '{':
                depth += 1
            elif s == '}':
                depth = max(0, depth - 1)
                cur = None if depth == 0 else cur
            elif tok.group(2) == '{':
                cur = tok.group(1) if depth == 0 else cur
                depth += 1
            elif depth == 1 and cur and tok.group(1) == 'district_set':
                out[cur] = tok.group(2).strip('"')
    _DISTRICT_SETS[key] = out
    return out


def _other_district_set(msg: str, planet_set: str | None) -> str | None:
    """The district set a refused district needs when it is not the planet's own (Earth was offered district_hab_mining,
    "Mechanized Mining ... Uses district set habitat ... can only support 0", and the minister took it for the mining district,
    2201.10). None when the planet's set is unknown or the message names no other set."""
    import re
    m = re.search(r'Uses district set (\w+)', msg or '')
    if m and planet_set and m.group(1) != planet_set:
        return m.group(1)
    return None


def _classify_build(msg: str) -> str:
    if msg.startswith('game accepts'):
        return 'ok'
    if msg.startswith('not enough resources'):
        # 校验先查花费；付不起时原因文本里还带别的硬性拦截（2026-12-02 地球实测）：
        #   "Uses district set habitat" = 这种区划属于别的区划集合（栖息地区划不能建在地球上）；
        #   "This Colony can only support N Districts" = 殖民地区划总数到顶（界面每行的 3/8 是单行上限，总数另有上限）
        if 'Uses district set' in msg:
            return 'not_allowed'
        if 'can only support' in msg and 'District' in msg:
            return 'district_cap'
        return 'unaffordable'
    if 'can only support' in msg and 'District' in msg:
        return 'district_cap'  # 付得起但区划总数到顶（原因文本 2026-12-02 起透传）
    return 'not_allowed'


def _build_blockers(msg: str) -> list[str]:
    """把校验原因里能看懂的硬性拦截挑出来（中文）。"""
    import re
    out = []
    m = re.search(r'can only support (\d+) Districts', msg)
    if m:
        out.append(f'殖民地区划总数已到上限 {m.group(1)}（游戏规则；界面每行的 x/y 只是单行上限）')
    # 原因里夹的科技名（如地球发电区划带 "High-Energy Capacitors"）不是缺科技——本国已有 tech_power_plant_1（2026-12-02 核对），
    # 多半是上限明细里的来源，不当拦截报
    return out


def _district_cap_useless(info: dict, district_msgs: dict) -> str | None:
    """Warning text when a building whose only effect is raising per-type district caps (building_generator_districts_1:
    district_generator_max_add, no jobs) cannot help: the game refuses that district for the colony's TOTAL district cap
    ("This Colony can only support N Districts"). Minister 2224.05: Earth's finished building_generator_districts_1
    (400 minerals) added no district. None when the building adds jobs or no such refusal is seen."""
    import re
    dm = info.get('district_max_add')
    if not dm or info.get('adds_jobs') is not False:
        return None
    for t in dm:
        m = re.search(r'can only support (\d+) Districts', district_msgs.get(t) or '')
        if m:
            return (f'no effect now: it only raises the {", ".join(sorted(dm))} cap, but the colony is at its total district cap '
                    f'{m.group(1)} (the game refuses {t} for that). Raise the total cap first (planet_max_districts_add: '
                    'technology, more pops / colony development)')
    return None


def _our_planet(s, planet_id):
    """返回 (planet_id, planet dict, colony dict)；默认首都。"""
    _, c = s.country(None)
    planets = s.gs.section('planets')['planet']
    cols = s.gs.section('colony')
    if planet_id is None:
        cap = str(c.get('capital'))
        for pid, p in planets.items():
            if isinstance(p, dict) and str(p.get('colony')) == cap:
                return int(pid), p, cols.get(cap, {})
        raise ValueError('找不到首都星球')
    p = planets.get(str(planet_id))
    if not isinstance(p, dict):
        raise ValueError(f'没有星球 {planet_id}')
    return int(planet_id), p, cols.get(str(p.get('colony')), {})


_STD_DISTRICTS = {'district_city', 'district_mining', 'district_generator', 'district_farming', 'district_industrial',
                  'district_hab_mining', 'district_hab_energy', 'district_hab_industrial', 'district_hab_science'}


def _empire_for_jobs(s) -> dict | None:
    """Our own country's authority, ethics, origin and civics for the job triggers in the building definitions (None
    when unreadable: the triggers then stay conditional)."""
    try:
        gov = s.country(None)[1].get('government') or {}
        ethos = s.country(None)[1].get('ethos') or {}
        empire = {'authority': gov.get('authority') if isinstance(gov, dict) else None,
                  'ethics': [e for e in _as_list_any(ethos.get('ethics') if isinstance(ethos, dict) else None) if isinstance(e, str)],
                  'origin': gov.get('origin') if isinstance(gov, dict) else None}
        if isinstance(gov, dict) and 'civics' in gov:  # absent key = unknown, civic triggers then stay conditional
            empire['civics'] = [c for c in _as_list_any(gov.get('civics')) if isinstance(c, str)]
        return empire
    except Exception:  # noqa: BLE001 - leave the triggers undecided rather than fail the listing
        return None


def _replace_target(buildings: list, flags: dict, planet_id, replace_building_id, zone_id=None) -> dict:
    """The standing building a replacement order targets (its zone and position), with the UI's refusals: the game's
    validator also accepts replacing a capital building, the UI does not."""
    hit = next((b for b in buildings if b['building_id'] == int(replace_building_id)), None)
    if hit is None:
        raise ValueError(f'建筑 {replace_building_id} 不在星球 {planet_id} 上（list_planet_buildings）')
    fl = flags.get(str(hit['type']), {})
    if not fl.get('can_demolish', True) or fl.get('capital'):
        # 游戏的命令校验会放行（实测换 System Capital-Complex 也说接受），但界面不让拆 / 换这类建筑
        raise ValueError(f'{hit["type"]} 是首府 / 不可拆除建筑（can_demolish = no），界面不允许替换')
    if zone_id is not None and int(zone_id) != hit['zone_id']:
        raise ValueError(f'建筑 {replace_building_id} 在区域 {hit["zone_id"]}，不是 {zone_id}')
    return hit


def _replacement_rows(pipe, planet_id, hit: dict, keys: list, keep: tuple) -> list:
    """What the game accepts in place of one standing building: a dry run per building type on that building's own
    slot (the batch op validates new slots only; one dry run is ~2 ms of main thread, 515 types ~2 s)."""
    rows = []
    for k in keys:
        if k == hit['type']:
            continue
        r = pipe.build_building(int(planet_id), int(hit['zone_id']), str(k), dry_run=True, slot=int(hit['position']))
        msg = str(r.get('output') or '')
        st = _classify_build(msg)
        if st in keep:
            rows.append({'building': k, 'status': st, 'detail': msg})
    return rows


def _zone_summary(zones: list, buildings: list, new_rows: list, flags: dict) -> list:
    """Per zone: buildings standing and new-slot options accepted. A zone with buildings and no new option is full (or
    takes nothing else): the listing is then empty for it although a replacement can still be valid."""
    out = []
    for zid, ztype in zones:
        here = [b for b in buildings if b['zone_id'] == int(zid)]
        row = {'zone_id': int(zid), 'zone_type': ztype, 'buildings_n': len(here),
               'new_options_n': sum(1 for r in new_rows if r['zone_id'] == int(zid))}
        if here and not row['new_options_n']:
            ok = [b['building_id'] for b in here
                  if flags.get(str(b['type']), {}).get('can_demolish', True) and not flags.get(str(b['type']), {}).get('capital')]
            row['replaceable_building_ids'] = ok
            row['hint'] = ('no new building is accepted here (zone full, or nothing else allowed): replacements are listed by '
                           'list_build_options {planet_id, replace_building_id}')
        out.append(row)
    return out


@action('list_build_options', '某颗星球现在能建什么（只读，游戏自己校验）：区划、每个区划里能建的建筑，带花费；'
        'status = ok（可以建）/ unaffordable（游戏认可但付不起，给出差额）。默认首都',
        params={'planet_id': '星球 ID，默认首都', 'max_age_s': '快照最大陈旧秒数，默认 60',
                'include_unaffordable': '是否列出付不起的，默认 true',
                'replace_building_id': 'only list what the game accepts in place of this standing building '
                                       '(building_id from list_planet_buildings); a full zone has no new-slot options'})
def _list_build_options(ctx, planet_id=None, max_age_s: float = 60, include_unaffordable: bool = True,
                        replace_building_id=None) -> dict:
    s = ctx.snapshot(max_age_s)
    pid, planet, colony = _our_planet(s, planet_id)
    pipe = ctx.pipe()
    gd = ctx.config.GAME_DIR / 'common'
    keep = ('ok', 'unaffordable') if include_unaffordable else ('ok',)
    if replace_building_id is not None:
        hit = _replace_target(actions_expansion._planet_buildings(s, pid), actions_expansion._building_flags(), pid, replace_building_id)
        rows = _replacement_rows(pipe, pid, hit, _top_keys(gd / 'buildings'), keep)
        info = building_defs.describe({r['building'] for r in rows}, ctx.config.GAME_DIR, _empire_for_jobs(s))
        for r in rows:
            r.update(info.get(r['building']) or {})
        return {'planet_id': pid, 'planet': planet.get('name'),
                'replace': {k: hit.get(k) for k in ('building_id', 'type', 'zone_id', 'zone_type', 'position')},
                'replacements': rows, 'jobs_for_empire': building_defs.empire_label(_empire_for_jobs(s)),
                'jobs_note': building_defs.JOBS_UNIT_NOTE,
                'note': 'order: run_action build {kind:"building", planet_id, type, replace_building_id, dry_run}. The standing '
                        'building is lost with its jobs; the game checks the order again when it is placed'}
    dsec = s.gs.section('districts')
    dids = colony.get('districts') or []
    dids = dids if isinstance(dids, (list, tuple)) else [dids]
    # 全部区划类型交给游戏校验。【已验证 2026-11-30】付得起时游戏会拒掉这颗星球不能有的区划（147 种里拒 123 种，新殖民地
    # 放行 城市 / 农业 / 发电 / 采矿）；但校验先查花费，付不起的（多是 1000 矿物的特殊区划）分不清能不能建——
    # 这类只在"星球已有这一行"或属于标准区划时列出。
    own_types = {dsec[str(d)].get('type') for d in dids if isinstance(dsec.get(str(d)), dict)} - {None}
    all_types = _top_keys(gd / 'districts')
    dres = pipe.build_dry_batch('district', all_types, planet_id=pid).get('results', {})
    districts = []
    # The UI lists only the districts of the planet's own district set; the game's refusal of another set's district can still
    # read like a cap ("can only support 0"), so such rows are dropped here
    planet_set = _district_sets(ctx.config.GAME_DIR).get(planet.get('planet_class'))
    for k, v in dres.items():
        st = _classify_build(v['msg'])
        if st != 'ok' and k not in own_types and _other_district_set(v['msg'], planet_set):
            continue
        if st == 'ok' or (st in ('unaffordable', 'district_cap') and 'unaffordable' in keep and (k in own_types or k in _STD_DISTRICTS)):
            row = {'type': k, 'status': st, 'detail': v['msg']}
            b = _build_blockers(v['msg'])
            if b:
                row['blockers'] = b
            districts.append(row)
    bkeys = _top_keys(gd / 'buildings')
    buildings = []
    # 【2026-11-30 修正】建筑命令要的是"区域（zone）ID"，不是区划 ID——两套编号各自从小数开始，数字会撞（地球区划 171 和区域 171
    # 碰巧同号），之前把区划 ID 当区域 ID 传，结果列错 / 下到别的区域（甚至别的星球）的单。这里只遍历本星球各区划槽里真实存在的区域。
    _, layout = _planet_zone_layout(s, pid)
    zsec = s._section('zone_slots') or {}
    zone_list = []
    for d in layout:
        for sl in d['slots']:
            zid = (zsec.get(str(sl['slot_id'])) or {}).get('zone')
            if zid is None or not sl['zone_type']:
                continue
            zone_list.append((int(zid), sl['zone_type']))
            bres = pipe.build_dry_batch('building', bkeys, planet_id=pid, zone_id=int(zid)).get('results', {})
            for k, v in bres.items():
                st = _classify_build(v['msg'])
                if st in keep:
                    buildings.append({'zone_id': int(zid), 'zone_type': sl['zone_type'], 'district_id': d['district_id'],
                                      'district_type': d['district_type'], 'building': k, 'status': st, 'detail': v['msg']})
    # jobs / upkeep of each building from the game's own definition files (never raises: a row then carries job_info_unresolved)
    # the empire-type triggers are decided against our own country (government authority, civics, origin + ethos ethics;
    # not fog-filtered)
    empire = _empire_for_jobs(s)
    info = building_defs.describe({b['building'] for b in buildings}, ctx.config.GAME_DIR, empire)
    dmsgs = {k: v.get('msg') or '' for k, v in dres.items()}
    for b in buildings:
        b.update(info.get(b['building']) or {})
        w = _district_cap_useless(b, dmsgs)
        if w:
            b['no_effect_at_district_cap'] = w
    zones = _zone_summary(zone_list, actions_expansion._planet_buildings(s, pid), buildings, actions_expansion._building_flags())
    return {'planet_id': pid, 'planet': planet.get('name'), 'districts': districts, 'buildings': buildings, 'zones': zones,
            'jobs_for_empire': building_defs.empire_label(empire), 'jobs_note': building_defs.JOBS_UNIT_NOTE,
            'note': '下单：run_action build {kind:"district", planet_id, type} 或 {kind:"building", planet_id, zone_id, type}（zone_id 用这里列出的）。'
                    '没有区域的区划放不了建筑：先 build_zone。status=district_cap：殖民地区划总数到顶，付得起也建不了'}


@action('list_ship_options', '某个恒星基地现在能造哪些船（只读，游戏校验）：本国舰船设计，带舰船尺寸、花费。默认恒星基地 0（Sol）',
        params={'starbase_id': '恒星基地 ID（存档 starbase_mgr.starbases 的键），默认 0', 'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_ship_options(ctx, starbase_id=None, max_age_s: float = 60) -> dict:
    s = ctx.snapshot(max_age_s)
    _, c = s.country(None)
    sid = 0 if starbase_id is None else int(starbase_id)
    coll = c.get('ship_design_collection') or {}
    ids = coll.get('ship_design') or []
    ids = ids if isinstance(ids, (list, tuple)) else [ids]
    sd = s.gs.section('ship_design')
    res = ctx.pipe().build_dry_batch('ship', ids, starbase_id=sid).get('results', {})
    out = []
    for did in ids:
        d = sd.get(str(did))
        d = d if isinstance(d, dict) else {}
        gs = d.get('growth_stages')
        gs = gs[0] if isinstance(gs, list) and gs else (gs if isinstance(gs, dict) else {})
        name = d.get('name')
        name = name.get('key') if isinstance(name, dict) else name
        r = res.get(str(did), {})
        st = _classify_build(r.get('msg', ''))
        if st != 'not_allowed':
            out.append({'design_id': int(did), 'ship_size': gs.get('ship_size'), 'name_key': name, 'status': st,
                        'detail': r.get('msg')})
    return {'starbase_id': sid, 'designs': out,
            'note': 'ship_size：constructor 建造船 / science 科学船 / colonizer 殖民船 / corvette 护卫舰…；'
                    '下单：run_action build {kind:"ship", starbase_id, design_id}'}


@action('build', '【会改动游戏，须皇帝在本会话批准】下建造单——和界面点按钮完全一样（游戏校验、扣资源、进建造队列）。'
        'kind=district：{planet_id, type}；kind=building：{planet_id, zone_id, type}（zone_id 来自 list_build_options）；kind=ship：{starbase_id, design_id}。'
        'dry_run=true 只校验并返回花费',
        params={'kind': 'district / building / ship', 'planet_id': '星球 ID', 'zone_id': '建筑所在区域 ID（list_build_options 里的 zone_id）',
                'replace_building_id': 'kind=building：替换这座现有建筑（list_planet_buildings 里的 building_id；同界面点建筑换建）',
                'district_id': '（旧名，按区域 ID 处理）',
                'type': '区划 / 建筑类型名（list_build_options 里的）', 'starbase_id': '恒星基地 ID', 'design_id': '舰船设计 ID',
                'ship_size': '或者给舰船尺寸（constructor / science / colonizer / corvette …），自动取最新设计',
                'dry_run': '只校验，默认 false',
                'accept_district_cap': 'kind=building: build a district-cap building (building_generator_districts_1 ...) '
                                       'although the colony is at its total district cap, where it does nothing. Default false'})
def _build(ctx, kind: str, planet_id=None, district_id=None, type=None, starbase_id=None,  # noqa: A002
           design_id=None, ship_size: str | None = None, dry_run: bool = False, zone_id=None, replace_building_id=None,
           accept_district_cap: bool = False) -> dict:
    pipe = ctx.pipe()
    # 实投前后数一遍建造队列里同类的单：游戏校验通过、命令也入队了，执行时仍可能悄悄丢掉
    # （2026-11-30 大臣实测：同一区划已有建筑在排时，第二单建筑不进队列；Concord 要塞重复下单同样）
    before = None if dry_run else _queued_count(ctx.snapshot(0), kind, planet_id, district_id, type, starbase_id)
    if kind == 'district':
        # 不再限于已有区划行：游戏校验会拒掉这颗星球不能有的区划（2026-11-30 实测）
        r = pipe.build_district(int(planet_id), str(type), dry_run=bool(dry_run))
    elif kind == 'building':
        # 建筑命令要的是区域（zone）ID（区划 ID 和区域 ID 数字会撞，见 list_build_options）。只接受本星球区划槽里真实存在的区域
        zid = zone_id if zone_id is not None else district_id
        slot = -1
        if replace_building_id is not None:
            # 替换现有建筑（界面点建筑 → 换建）：从存档找它所在的区域和位置
            hit = _replace_target(actions_expansion._planet_buildings(ctx.snapshot(120), planet_id),
                                  actions_expansion._building_flags(), planet_id, replace_building_id, zid)
            zid, slot = hit['zone_id'], hit['position']
        if zid is None:
            raise ValueError('kind=building 要给 zone_id（list_build_options 里的）')
        snap = ctx.snapshot(120)
        _, layout = _planet_zone_layout(snap, planet_id)
        zsec = snap._section('zone_slots') or {}
        zones = {str((zsec.get(str(sl['slot_id'])) or {}).get('zone')): sl['zone_type'] for d in layout for sl in d['slots'] if sl['zone_type']}
        if str(int(zid)) not in zones:
            raise ValueError(f'区域 {zid} 不在星球 {planet_id} 上。本星球的区域：{zones}（区划 ID 不能当区域 ID 用；没有区域的区划先 build_zone）')
        if not accept_district_cap:
            info = building_defs.describe([str(type)], ctx.config.GAME_DIR, _empire_for_jobs(snap)).get(str(type)) or {}
            dm = info.get('district_max_add') or {}
            if dm and info.get('adds_jobs') is False:
                res = pipe.build_dry_batch('district', sorted(dm), planet_id=int(planet_id)).get('results', {})
                w = _district_cap_useless(info, {k: v.get('msg') or '' for k, v in res.items()})
                if w:
                    raise ValueError(f'{type} refused by the tool: {w}. Pass accept_district_cap=true to build it anyway')
        r = pipe.build_building(int(planet_id), int(zid), str(type), dry_run=bool(dry_run), slot=slot)
    elif kind == 'ship':
        designs = _designs_of(ctx.snapshot(60))
        if design_id is None and ship_size:
            # 按舰船尺寸下单：取本国这一尺寸最新的设计（科技升级后自动设计会换 ID）
            ds = [d for d, sz in designs if sz == ship_size]
            if not ds:
                raise _no_design_error(ship_size, designs)
            design_id = ds[-1]
        elif design_id is not None and int(design_id) not in {d for d, _ in designs}:
            cur = {}
            for d, sz in designs:
                cur[sz] = d
            raise ValueError(f'设计 {design_id} 已不在本国设计里（科技升级后游戏会换掉自动设计）。现有：{cur}；也可以改传 ship_size')
        if dict(designs).get(int(design_id)) == 'colonizer':
            # Minister 2205.11 / 2206.12: a colony ship built this way had no colonists (no colonization_data species in the
            # save, the AI's have one) and two colonize orders for it came to nothing. The build command carries no species.
            raise ValueError(f'design {design_id} is a colony ship: build kind=ship makes one without colonists (no species), '
                             'which cannot found a colony. Use colonize {planet_id, species_id} - it builds the colony ship '
                             'with colonists at a shipyard and sends it')
        r = pipe.build_ship(0 if starbase_id is None else int(starbase_id), int(design_id), dry_run=bool(dry_run))
    else:
        raise ValueError('kind 只能是 district / building / ship')
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}
    if out['ok'] and before is not None:
        import time
        after = before
        for _ in range(3):
            time.sleep(0.4)
            after = _queued_count(ctx.snapshot(0), kind, planet_id, district_id, type, starbase_id)
            if after > before:
                break
        out['queued_before'], out['queued_after'] = before, after
        if after <= before:
            out['ok'] = False
            out['output'] = ('游戏接收了命令，但执行时没有进建造队列（多半是同一区划已有建筑在排队、槽位被预占，'
                             '或同类建筑每星球限一座）。没扣资源。等前一单完工再下，或换别的区划')
    return out


def _zone_keys(game_dir) -> list[str]:
    import re
    keys = []
    for f in sorted((game_dir / 'common' / 'zones').glob('*.txt')):
        keys += re.findall(r'^(zone_[A-Za-z0-9_]+)\s*=\s*\{', f.read_text(encoding='utf-8-sig', errors='replace'), re.M)
    return list(dict.fromkeys(keys))


def _planet_zone_layout(s, planet_id) -> tuple[dict, list]:
    """(星球条目, [{district_id, district_type, level, slots:[{slot_id, slot_type, zone_type|None}]}])。"""
    P = s._section('planets')['planet'].get(str(int(planet_id)))
    if not isinstance(P, dict) or P.get('colony') is None:
        raise ValueError(f'星球 {planet_id} 不存在或没有殖民地')
    col = s._section('colony')[str(P['colony'])]
    D = s._section('districts') or {}
    ZS = s._section('zone_slots') or {}
    Z = s._section('zones') or {}
    out = []
    for did in col.get('districts') or []:
        d = D.get(str(did)) or {}
        slots = []
        for sid in d.get('zone_slots') or []:
            zs = ZS.get(str(sid)) or {}
            z = Z.get(str(zs.get('zone'))) if zs.get('zone') is not None else None
            slots.append({'slot_id': int(sid), 'slot_type': zs.get('zone_slot'),
                          'zone_type': z.get('type') if isinstance(z, dict) else None})
        out.append({'district_id': int(did), 'district_type': d.get('type'), 'level': d.get('level'), 'slots': slots})
    return P, out


def _building_upgrades(game_dir) -> dict:
    """建筑类型 → 可升级成的类型列表（common/buildings 的 upgrades = { … }）。"""
    import re
    out = {}
    for f in sorted((game_dir / 'common' / 'buildings').glob('*.txt')):
        txt = f.read_text(encoding='utf-8-sig', errors='replace')
        for m in re.finditer(r'^(building_[A-Za-z0-9_]+)\s*=\s*\{', txt, re.M):
            start = m.end()
            nxt = re.search(r'^building_[A-Za-z0-9_]+\s*=\s*\{', txt[start:], re.M)
            body = txt[start:start + (nxt.start() if nxt else len(txt))]
            u = re.search(r'\bupgrades\s*=\s*\{([^}]*)\}', body)
            if u:
                out[m.group(1)] = re.findall(r'building_[A-Za-z0-9_]+', u.group(1))
    return out


def _building_downgrades(game_dir) -> dict:
    """Building type -> what the game's DOWNGRADE turns it into: the ROOT of its upgrade chain, not the tier below
    (verified 2431.04: factory_3 -> factory_1 on two planets). Types with several lower tiers on the way (the capitals)
    are left out: which root the game picks is not verified."""
    lowers = {}
    for a, tos in _building_upgrades(game_dir).items():
        for b in tos:
            lowers.setdefault(b, set()).add(a)
    down = {}
    for t in lowers:
        cur, seen = t, {t}
        while len(lowers.get(cur, ())) == 1:
            nxt = next(iter(lowers[cur]))
            if nxt in seen:
                break
            seen.add(nxt)
            cur = nxt
        if cur != t and not lowers.get(cur):
            down[t] = cur
    return down


def _upgrade_tech(to: str, msg, techs, defs) -> dict:
    """What a refused upgrade says about technology. The game names a building's tech prerequisites in its refusal even
    when they are researched ("not enough resources: minerals 1800.00 (have 1113.32) | Lacking |1 687 |1 Galactic
    Administration", minister 2287.01: read as a missing tech), so the prerequisites are checked against our own techs:
    {missing_tech} or {tech_ok: True, note}; {} when the building has no tech prerequisite."""
    pre = (defs.get(to) or {}).get('prerequisites') or []
    if not pre:
        return {}
    missing = [x for x in pre if x not in techs]
    if missing:
        return {'missing_tech': missing}
    note = f'tech is not the blocker: {", ".join(pre)} already researched (the game names it in the refusal anyway)'
    if str(msg or '').startswith('not enough resources'):
        note += '; the resources listed first are short'
    return {'tech_ok': True, 'note': note}


@action('list_building_upgrades', '我方星球上现有建筑能升级成什么（只读，游戏逐个校验，带花费）。首府 colony shelter → Planetary Administration（2 级）'
        '才解锁城市区划第 2 个区域槽',
        params={'planet_id': '我方星球 ID（省略 = 全部星球）'})
def _list_building_upgrades(ctx, planet_id=None) -> dict:
    s = ctx.snapshot(60)
    me = str(s.player_country_id())
    P = s._section('planets')['planet']
    C = s._section('colony')
    B = s._section('buildings') or {}
    ups = _building_upgrades(ctx.config.GAME_DIR)
    pids = [str(int(planet_id))] if planet_id is not None else [k for k, v in P.items() if isinstance(v, dict)
                                                                and str(v.get('owner')) == me and v.get('colony') is not None]
    pipe = ctx.pipe()
    # Upgrades already queued (construction item buildable_planet_upgrade_building {building, planet, upgrade_building}):
    # the game's dry-run accepts a second order for the same building (minister 2240: Dis colony_shelter was listed again
    # after its upgrade was queued, then refused once it had become building_capital).
    queued = set()
    for it in (((s._section('construction') or {}).get('item_mgr') or {}).get('items') or {}).values():
        u = (it or {}).get('buildable_planet_upgrade_building') if isinstance(it, dict) else None
        if isinstance(u, dict) and u.get('upgrade_building') is not None:
            queued.add(str(u['upgrade_building']))
    # Tech prerequisites of the target building, checked here: when resources are short the game's reason lists the cost
    # first and the missing tech only as a bare name (minister 2250: bought 150 exotic gases for research_lab_2, then
    # found tech_basic_science_lab_2 was missing).
    from . import actions_strategic
    from .actions_government import _CountryTriggers
    defs = actions_strategic.building_defs()
    techs = _CountryTriggers(s).techs
    out = []
    for pid in pids:
        col = C.get(str(P[pid]['colony'])) or {}
        for bid in col.get('buildings_cache') or []:
            if str(bid) in queued:
                continue
            t = (B.get(str(bid)) or {}).get('type')
            for to in ups.get(t, []):
                row = {'planet_id': int(pid), 'planet': _planet_label(P[pid]), 'building_id': int(bid), 'from': t, 'to': to}
                missing = [x for x in (defs.get(to) or {}).get('prerequisites') or [] if x not in techs]
                if missing:
                    out.append(dict(row, ok=False, status='locked_by_tech', missing_tech=missing,
                                    detail='missing tech: ' + ', '.join(missing)))
                    continue
                r = pipe.request('upgrade_building', planet_id=int(pid), building_id=int(bid), type=to, dry_run=True)
                ok = bool(r.get('game_ok'))
                out.append(dict(row, ok=ok, detail=r.get('output'),
                                **({} if ok else _upgrade_tech(to, r.get('output'), techs, defs))))
    return {'upgrades': out, 'note': '升级：run_action upgrade_building {planet_id, building_id, to}'}


@action('upgrade_building', '【会改动游戏】升级星球上的一座建筑——和界面点建筑上的"升级"一样（游戏校验，扣资源）',
        params={'planet_id': '我方星球 ID', 'building_id': '现有建筑 ID（list_building_upgrades 里的）', 'to': '升级后的建筑类型（list_building_upgrades 里的 to）',
                'dry_run': '只校验，默认 false'})
def _upgrade_building(ctx, planet_id, building_id, to: str, dry_run: bool = False) -> dict:
    r = ctx.pipe().request('upgrade_building', planet_id=int(planet_id), building_id=int(building_id), type=str(to), dry_run=bool(dry_run))
    if r.get('game_ok') and not dry_run:
        from . import actions_advisor
        actions_advisor.invalidate_upgrade_cache()
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}
    if not out['ok']:
        from . import actions_strategic
        from .actions_government import _CountryTriggers
        try:
            out.update(_upgrade_tech(str(to), r.get('output'), _CountryTriggers(ctx.snapshot(60)).techs,
                                     actions_strategic.building_defs()))
        except Exception as e:  # noqa: BLE001  the game's refusal must reach the caller either way
            out['tech_check_error'] = f'{type(e).__name__}: {e}'
    return out


def _planet_blockers(s, pid: str) -> list[dict]:
    """The blockers on one of our colonies: [{deposit_id, type, def}] (def = the _deposit_defs row)."""
    dep = s._section('deposit') or {}
    defs = actions_expansion._deposit_defs()
    out = []
    for d in _as_list_any((s._section('planets')['planet'].get(pid) or {}).get('deposits')):
        t = (dep.get(str(d)) or {}).get('type')
        if (defs.get(t) or {}).get('blocker'):
            out.append({'deposit_id': int(d), 'type': t, 'def': defs[t]})
    return out


def _queued_blockers(s) -> set[int]:
    """Deposit ids whose clearing is already in a construction queue
    (construction.item_mgr.items.<id>.buildable_clear_deposit_blocker {deposit, planet})."""
    out = set()
    for it in (((s._section('construction') or {}).get('item_mgr') or {}).get('items') or {}).values():
        b = it.get('buildable_clear_deposit_blocker') if isinstance(it, dict) else None
        if isinstance(b, dict) and b.get('deposit') is not None:
            out.add(int(b['deposit']))
    return out


def _own_colony(s, planet_id) -> tuple[str, dict]:
    """(planet id, colony) of one of our colonies; ValueError for anything else."""
    pid = str(int(planet_id))
    p = s._section('planets')['planet'].get(pid)
    if not isinstance(p, dict) or str(p.get('owner')) != str(s.player_country_id()) or p.get('colony') is None:
        raise ValueError(f'planet {pid} is not one of our colonies (blockers can only be cleared on our own colonies)')
    return pid, s._section('colony').get(str(p['colony'])) or {}


@action('list_blockers', 'Blockers on our colonies (read-only; what the planet view shows as blocked features): deposit_id, base days, cost, '
        'districts they block, the clearing technology and whether we have it, already queued or not, and the game\'s own yes / no',
        params={'planet_id': 'one of our colonies (left out = all of them)'})
def _list_blockers(ctx, planet_id=None) -> dict:
    from .actions_government import _CountryTriggers
    from .events_db import _loc
    s = ctx.snapshot(60)
    me = str(s.player_country_id())
    P = s._section('planets')['planet']
    if planet_id is not None:
        pids = [_own_colony(s, planet_id)[0]]
    else:
        pids = [k for k, v in P.items() if isinstance(v, dict) and str(v.get('owner')) == me and v.get('colony') is not None]
    techs, queued, pipe = _CountryTriggers(s).techs, _queued_blockers(s), ctx.pipe()
    planets = []
    for pid in pids:
        found = _planet_blockers(s, pid)
        if not found:
            continue
        settling = 'colonizing_species' in (s._section('colony').get(str(P[pid]['colony'])) or {})
        rows = []
        for b in found:
            d = b['def']
            missing = [x for x in d['prerequisites'] if x not in techs]
            row = {'deposit_id': b['deposit_id'], 'type': b['type'], 'name': _loc(b['type']).strip(), 'base_days': d['days'],
                   'base_cost': d['cost'], 'districts_blocked': int(-d['planet_modifier'].get('planet_max_districts_add', 0)),
                   'clearing_tech': d['prerequisites'], 'missing_tech': missing}
            other = {k: v for k, v in d['planet_modifier'].items() if k != 'planet_max_districts_add'}
            if other:
                row['other_effects_while_present'] = other
            if b['deposit_id'] in queued:
                row.update(ok=False, status='queued')
            elif settling:
                row.update(ok=False, status='planet_under_colonization')
            elif d['never_clearable']:
                row.update(ok=False, status='cannot_be_cleared')
            elif missing:
                row.update(ok=False, status='locked_by_tech')
            else:
                r = pipe.request('clear_blocker', planet_id=int(pid), deposit_id=b['deposit_id'], dry_run=True)
                # A bridge error (a core without the op) is not the game's answer.
                status = 'can_clear' if r.get('game_ok') else 'not_checked' if r.get('error') else 'refused'
                row.update(ok=bool(r.get('game_ok')), status=status, detail=r.get('output'))
            rows.append(row)
        planets.append({'planet_id': int(pid), 'planet': _planet_label(P[pid]), 'blockers': rows})
    return {'planets': planets, 'colonies_checked': len(pids),
            'note': 'Clear one: run_action clear_blocker {planet_id, deposit_id, dry_run}. base_days / base_cost come from the game files, '
                    'before our modifiers; detail has the cost the game would charge now. status refused = the game says no (detail); '
                    'not_checked = the bridge could not ask the game.'}


@action('clear_blocker', '【会改动游戏】Clear a blocker on one of our colonies - the same as clicking it in the planet view (the game checks it, '
        'charges the cost and puts it in the planet\'s construction queue)',
        params={'planet_id': 'one of our colonies', 'deposit_id': 'from list_blockers', 'dry_run': 'only check, default false'})
def _clear_blocker(ctx, planet_id, deposit_id, dry_run: bool = False) -> dict:
    from .actions_government import _CountryTriggers
    s = ctx.snapshot(60)
    pid, col = _own_colony(s, planet_id)
    did = int(deposit_id)
    # The game's command check is looser than the planet view, so what the view would not offer is refused here.
    b = next((x for x in _planet_blockers(s, pid) if x['deposit_id'] == did), None)
    if b is None:
        raise ValueError(f'deposit {did} is not a blocker on planet {pid}; see list_blockers {{planet_id: {pid}}}')
    if did in _queued_blockers(s):
        raise ValueError(f'clearing deposit {did} is already in the construction queue')
    if 'colonizing_species' in col:
        raise ValueError(f'planet {pid} is still under colonization: blockers can be cleared once the colony is established')
    if b['def']['never_clearable']:
        raise ValueError(f"{b['type']} cannot be cleared (can_be_cleared = no in the game files)")
    missing = [x for x in b['def']['prerequisites'] if x not in _CountryTriggers(s).techs]
    if missing:
        raise ValueError(f"clearing {b['type']} needs a technology we do not have: {', '.join(missing)}")
    r = ctx.pipe().request('clear_blocker', planet_id=int(pid), deposit_id=did, dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run), 'type': b['type'],
            'base_days': b['def']['days']}


@action('list_zone_slots', '某颗我方星球的区划和区域槽（只读）：每个区划有哪些槽、槽里建了什么区域（zone，界面叫"专精"），'
        '空槽现在能建哪些区域（游戏逐个校验，带花费）；一个都不能建时 why_empty = 游戏给的最常见的三条拒绝原因。4.x 的工厂 / 铸造厂等建筑要建在对应区域里：先 build_zone，再在那个区划 build 建筑',
        params={'planet_id': '我方星球 ID'})
def _list_zone_slots(ctx, planet_id) -> dict:
    from .localisation import table
    s = ctx.snapshot(60)
    _, layout = _planet_zone_layout(s, planet_id)
    keys = _zone_keys(ctx.config.GAME_DIR)
    loc = table()
    pipe = ctx.pipe()
    for d in layout:
        for sl in d['slots']:
            if sl['zone_type'] is None:
                opts, refused = [], Counter()
                for k in keys:
                    r = pipe.request('build_zone', planet_id=int(planet_id), district_id=d['district_id'], slot_id=sl['slot_id'],
                                     type=k, dry_run=True)
                    if r.get('game_ok'):
                        opts.append({'zone': k, 'name': loc.get(k), 'detail': r.get('output')})
                    elif 'already has a queued construction' in (r.get('output') or ''):
                        sl['queued'] = True
                        break
                    else:
                        refused[(r.get('output') or '').removeprefix('game rejected the zone: ').strip() or 'no reason given'] += 1
                sl['can_build'] = opts
                if not opts and not sl.get('queued'):  # minister 2253: a bare [] hid "Requires: Planetary Capital Upgrade"
                    top = refused.most_common(3)  # the rest is other origins' and deposits' zones: 35 rows live
                    sl['why_empty'] = [{'reason': k if len(k) <= 200 else k[:200] + '...', 'zones': n} for k, n in top]
                    if len(refused) > len(top):
                        sl['why_empty_other_zones'] = sum(refused.values()) - sum(n for _, n in top)
    return {'planet_id': int(planet_id), 'districts': layout,
            'note': 'zone_factory（Civilian Industry）= 工匠岗位，矿物→消费品；zone_foundry（Heavy Industry）= 合金；zone_industrial（Mixed）= 两者。'
                    '建：run_action build_zone {planet_id, district_id, slot_id, zone}'}


@action('build_zone', '【会改动游戏】在区划的空区域槽上建区域（zone / 专精）——和星球界面点"Specialization Available"一样（游戏校验，扣矿物，约 1000）',
        params={'planet_id': '我方星球 ID', 'district_id': '区划 ID（list_zone_slots 里的）', 'slot_id': '区域槽 ID',
                'zone': '区域类型（如 zone_factory / zone_foundry / zone_industrial）', 'dry_run': '只校验，默认 false',
                'replace': '槽里已有区域时换成新的（游戏允许，约 1000 矿物；原区域里的建筑会怎样未核实），默认 false'})
def _build_zone(ctx, planet_id, district_id, slot_id, zone: str, dry_run: bool = False, replace: bool = False) -> dict:
    _, layout = _planet_zone_layout(ctx.snapshot(120), planet_id)
    cur = next((sl['zone_type'] for d in layout for sl in d['slots'] if sl['slot_id'] == int(slot_id)), None)
    if cur and not replace and not dry_run:
        raise ValueError(f'槽 {slot_id} 已有区域 {cur}。要替换就加 replace=true（原区域里的建筑会怎样未核实）')
    r = ctx.pipe().request('build_zone', planet_id=int(planet_id), district_id=int(district_id), slot_id=int(slot_id), type=str(zone),
                           dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}
    if out['ok']:
        # minister 2331: a zone_foundry stood empty for 7 years - the zone itself gives no jobs, its buildings do
        out['next_step'] = ('a zone gives no jobs by itself: once it is built, queue buildings into it (list_build_options '
                            f'{{planet_id: {planet_id}}} -> build {{kind: building, zone_id}}); game_alerts reports empty_zone until then')
    return out


def _queued_count(s, kind, planet_id, district_id, btype, starbase_id) -> int:
    """建造队列里和这一单同类的条目数（存档 construction.item_mgr.items；可建造项的 planet 字段是殖民地 ID）。"""
    items = (s._section('construction').get('item_mgr') or {}).get('items') or {}
    col = None
    if planet_id is not None:
        col = str((s._section('planets')['planet'].get(str(int(planet_id))) or {}).get('colony'))
    n = 0
    for it in items.values():
        if not isinstance(it, dict):
            continue
        if kind == 'building':
            # 新建 = buildable_planet_building；换建 = buildable_planet_replace_building {building, planet, zone, replace_building}
            # （2284 大臣实投：换建进队列、扣了 600 矿物，旧检测只认前一种，误报"没进队列"）
            b = it.get('buildable_planet_building') or it.get('buildable_planet_replace_building') or {}
            n += str(b.get('planet')) == col and b.get('building') == btype
        elif kind == 'district':
            b = it.get('buildable_district') or {}
            n += str(b.get('planet')) == col and b.get('district') == btype
        elif kind == 'ship':
            n += 'buildable_ship' in it
    return n


# ---------------- 星球规划方向（designation；命令层，和星球界面选规划方向一样） ----------------

@action('list_designations', '某颗我方星球现在能选的规划方向（只读，游戏判断：和界面列表同款 potential 过滤 + 游戏校验）',
        params={'planet_id': '我方星球 ID'})
def _list_designations(ctx, planet_id) -> dict:
    from .localisation import table
    keys = _game_keys('colony_types', 'col_')
    res = ctx.pipe().request('build_dry_batch', kind='designation', keys=','.join(keys), planet_id=int(planet_id)).get('results') or {}
    loc = table()
    ok = [{'designation': k, 'name': loc.get(k)} for k in keys if (res.get(k) or {}).get('ok')]
    sample = next(iter(res.values()), {}).get('msg') if res and not ok else None
    return {'planet_id': int(planet_id), 'available': ok, 'note': sample or
            '下令：run_action set_designation {planet_id, designation}（designation: auto = 自动）'}


@action('set_designation', '【会改动游戏】设置星球规划方向——和星球界面选规划方向一样（游戏校验）。designation=auto = 自动（留空会被拒绝）',
        params={'planet_id': '我方星球 ID', 'designation': '规划方向键（list_designations 里的，如 col_mining），auto = 自动',
                'dry_run': '只校验，默认 false'})
def _set_designation(ctx, planet_id, designation: str = '', dry_run: bool = False) -> dict:
    key = str(designation or '').strip()
    if not key:
        raise ValueError(f'no designation given, nothing was changed. Pass one from list_designations {{planet_id: {planet_id}}} '
                         '(e.g. col_mining), or "auto" to let the game choose')
    r = ctx.pipe().request('set_designation', planet_id=int(planet_id), designation='' if key == 'auto' else key,
                           dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}


# ---------------- 殖民地飞升（Colony Ascension；命令层，和星球界面规划方向旁的"飞升"按钮一样） ----------------
# 命令虚表 0x256f8f8（+0x20 殖民地 ID）；游戏校验 sub_ef7ca0 给原因（不控制星球 / 超过层数上限），付不起不写原因。
# 上限 = max(已解锁飞升天赋槽数 - 2, 0)（+4 当 8 槽全开）；花费（凝聚力）= 帝国规模 × 10 × (1 + 全国已飞升层数之和 × 0.6) × 修正。
# 效果（defines）：规划方向加成 ×(1 + 0.10 × 层数)，该星球帝国规模 −5% / 层。

def _my_colonies(s) -> list[tuple[int, dict, str]]:
    me = str(s.player_country_id())
    out = []
    for pid, p in ((s._section('planets') or {}).get('planet') or {}).items():
        if isinstance(p, dict) and str(p.get('owner')) == me and p.get('colony') is not None:
            out.append((int(pid), p, str(p.get('colony'))))
    return out


@action('list_colony_ascension', '殖民地飞升（Colony Ascension）一览（只读，游戏实时判断）：飞升天赋槽数、层数上限、每颗我方星球的当前层数、'
        '下一层凝聚力花费 / 库存、能否飞升及游戏给的原因',
        params={'planet_id': '可选：只看这颗星球'})
def _list_colony_ascension(ctx, planet_id=None) -> dict:
    from .localisation import render
    s = ctx.snapshot()
    cols_db = s._section('colony') or {}
    rows = _my_colonies(s)
    if planet_id is not None:
        rows = [r for r in rows if r[0] == int(planet_id)]
        if not rows:
            raise ValueError(f'星球 {planet_id} 不是我方殖民地')
    r = ctx.pipe().request('ascension_info', colony_ids=','.join(c for _, _, c in rows))
    info = r.get('ascension')
    if not info:
        raise RuntimeError('DLL 里殖民地飞升不可用（特征码没找到？）')
    by_col = {str(x['colony']): x for x in info.get('colonies') or []}
    out = []
    for pid, p, cid in rows:
        x = by_col.get(cid) or {}
        unity = (x.get('cost') or {}).get('unity') or {}
        out.append({'planet_id': pid, 'name': render(p.get('name')),
                    'designation': (cols_db.get(cid) or {}).get('final_designation'),
                    'tier': x.get('tier'), 'next_tier': x.get('next_tier'),
                    'unity_cost': unity.get('cost'), 'unity_have': unity.get('have'),
                    'other_cost': {k: v for k, v in (x.get('cost') or {}).items() if k != 'unity'} or None,
                    'can_ascend': bool(x.get('can')),
                    'reason': x.get('why') or (None if x.get('can') else '游戏没给原因（多半是凝聚力不够）')})
    tiers = sum(int(x.get('tier') or 0) for x in info.get('colonies') or [])
    d = info.get('defines') or [3, 0, 8, 4]
    return {'perk_slots_unlocked': info.get('perk_slots'), 'tier_cap': info.get('cap'), 'empire_tier_sum': tiers,
            'rule': f'层数上限 = max(飞升天赋槽数 - {d[0] - 1}, {d[1]})（{d[2]} 槽全开再 +{d[3]}）；'
                    '花费 = 帝国规模 × 10 × (1 + 全国已飞升层数之和 × 0.6) × 修正（planetary_ascension_cost_mult）；'
                    '每层：规划方向加成 +10%，该星球帝国规模 −5%',
            'planets': out, 'note': '下令：run_action ascend_colony {planet_id}（先 dry_run）'}


@action('ascend_colony', '【会改动游戏】殖民地飞升一层——和星球界面"飞升"按钮一样（游戏校验、扣凝聚力）。先看 list_colony_ascension',
        params={'planet_id': '我方星球 ID', 'dry_run': '只校验，默认 false'})
def _ascend_colony(ctx, planet_id, dry_run: bool = False) -> dict:
    s = ctx.snapshot()
    hit = [r for r in _my_colonies(s) if r[0] == int(planet_id)]
    if not hit:
        raise ValueError(f'星球 {planet_id} 不是我方殖民地')
    r = ctx.pipe().request('ascend_colony', colony_id=int(hit[0][2]), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run),
            'planet_id': int(planet_id), 'colony_id': int(hit[0][2])}


# ---------------- 人口迁移（resettle，2026-12-02，静态分析；大臣缺口 K） ----------------
# 命令 0x25aade0（signatures.h kResettle）：+0x20 人口组 ID、+0x24 目标殖民地 ID、+0x28 国家；校验带原因（CANNOT_AFFORD / INVALID_POP …）。
# 人口组 = 存档 pop_groups.<ID> {key: {species, category（civilian 平民 / worker / specialist / ruler）}, planet（殖民地 ID）, size}。

@action('list_resettle_options', '人口迁移（只读）：我方每颗星球的人口组（物种、阶层、数量），以及各星球的空住房、无业平民，便于把无业人口迁到有岗位的星球',
        params={'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_resettle_options(ctx, max_age_s: float = 60) -> dict:
    from .gamestate import _f
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    G = s._section('pop_groups') or {}
    C = s._section('colony') or {}
    sp_db = s._section('species_db') or {}
    rows = []
    for pid, p, cid in actions_automation._our_colonies(s):
        col = C.get(cid) or {}
        groups = []
        for gid in _as_list_any(col.get('pop_groups')):
            g = G.get(str(gid)) or {}
            k = g.get('key') or {}
            if _f(g.get('size'), 0) <= 0:
                continue
            groups.append({'pop_group_id': int(gid), 'species': render((sp_db.get(str(k.get('species'))) or {}).get('name')),
                           'species_id': k.get('species'), 'category': k.get('category'), 'size': _f(g.get('size'), 0)})
        rows.append({'planet_id': pid, 'name': render(p.get('name')), 'colony_id': int(cid), 'free_housing': _f(col.get('free_housing')),
                     'civilians': sum(x['size'] for x in groups if x['category'] == 'civilian'), 'pop_groups': groups})
    return {'planets': rows, 'note': '迁：run_action resettle_pops {pop_group_id, target_planet_id, dry_run}（一次迁一份，花费由游戏算，付不起会拒）。'
                                     '平民（civilian）= 没岗位的人口；目标星球要有空住房和岗位'}


# Preview for a resettle dry run (2026-12-18). The game's validator answers only "policy" while resettlement is not
# allowed, so the cost comes from the definition files: common/pop_categories (README "Resettlement cost"):
#   Σ resettlement_cost blocks with a true trigger × min(group size, POP_BULK_UNIT_SIZE) ÷ POP_BULK_UNIT_SIZE
#   × (1 + pop_resettlement_cost_mult + pop_organic_resettlement_cost_mult)   <- modifiers are NOT applied here
_RESETTLE_BLOCKS: dict = {}
_RESETTLE_UNIT = 100                 # NPop.POP_BULK_UNIT_SIZE
_RESETTLE_LAST_POP_INFLUENCE = 50    # NPop.RESETTLE_DESTROY_COLONY_COST
_RESETTLE_INLINE = 'pop_categories/resettlement_costs'


def _resettle_exempt_civics(trigger):
    """Civics that switch a cost block off when its trigger is exactly owner = { NOR = { has_valid_civic = ... } }
    (the only shape the base game uses); None for any other trigger."""
    if not isinstance(trigger, dict) or set(trigger) != {'owner'}:
        return None
    o = trigger['owner']
    if not isinstance(o, dict) or set(o) != {'NOR'} or not isinstance(o['NOR'], dict) or set(o['NOR']) != {'has_valid_civic'}:
        return None
    civics = _as_list_any(o['NOR']['has_valid_civic'])
    return list(civics) if civics and all(isinstance(c, str) for c in civics) else None


def _resettle_cost_blocks(category) -> list | None:
    """The resettlement_cost blocks of a pop category (amounts per 100 pops), its resettlement_costs inline scripts
    included: [{'amounts', 'unless_civics', 'conditional'}]. None when the category is not defined."""
    if not _RESETTLE_BLOCKS:
        from . import config
        from .clausewitz import parse_script
        root = config.GAME_DIR / 'common'
        for f in sorted((root / 'pop_categories').glob('*.txt')):
            try:
                d = parse_script(f.read_bytes())
            except Exception:  # noqa: BLE001 - a file we cannot parse leaves its categories unknown
                continue
            for cat, blk in (d.items() if isinstance(d, dict) else ()):
                if not isinstance(blk, dict):
                    continue
                raw = [b for b in _as_list_any(blk.get('resettlement_cost')) if isinstance(b, dict)]
                for inl in _as_list_any(blk.get('inline_script')):
                    if isinstance(inl, str) and inl.startswith(_RESETTLE_INLINE):
                        try:
                            sub = parse_script((root / 'inline_scripts' / f'{inl}.txt').read_bytes())
                        except Exception:  # noqa: BLE001
                            continue
                        raw += [b for b in _as_list_any(sub.get('resettlement_cost')) if isinstance(b, dict)]
                rows = []
                for b in raw:
                    amounts = {k: actions_fleets._svar_num(v) for k, v in b.items() if k != 'trigger'}
                    exempt = _resettle_exempt_civics(b.get('trigger')) if 'trigger' in b else None
                    rows.append({'amounts': amounts, 'unless_civics': exempt,
                                 'conditional': 'trigger' in b and exempt is None})
                _RESETTLE_BLOCKS[str(cat)] = rows
    return _RESETTLE_BLOCKS.get(str(category))


def _resettle_preview(size, blocks, civics, source_pops, target_free_housing) -> dict:
    """What one resettle order would do: how many pops move, the unmodified cost, whether the source colony empties and
    whether the target has the housing. `civics` None = unknown (civic-dependent blocks are then reported as conditional)."""
    moves = min(float(size), _RESETTLE_UNIT)
    share = moves / _RESETTLE_UNIT
    out = {'moves': int(moves) if moves == int(moves) else round(moves, 2), 'group_size': size}
    empties = source_pops is not None and float(source_pops) - moves <= 0
    if blocks is None:
        out['base_cost'] = None
        out['cost_note'] = 'pop category not found in common/pop_categories: cost unknown'
    else:
        cost: dict = {}
        cond = []
        for b in blocks:
            amt = {k: round(v * share, 2) for k, v in b['amounts'].items() if isinstance(v, (int, float))}
            if b['conditional'] or (b['unless_civics'] is not None and civics is None):
                cond.append(amt)
            elif b['unless_civics'] is not None and set(b['unless_civics']) & set(civics):
                continue
            else:
                for k, v in amt.items():
                    cost[k] = round(cost.get(k, 0) + v, 2)
        if empties:
            cost['influence'] = _RESETTLE_LAST_POP_INFLUENCE
        out['base_cost'] = cost
        if cond:
            out['conditional_cost'] = cond
        out['cost_note'] = ('from the definition files, before pop_resettlement_cost_mult / pop_organic_resettlement_cost_mult '
                            '(not applied here); one order moves at most 100 pops of the group')
    if empties:
        out['empties_source_colony'] = True
    if target_free_housing is not None:
        out['target_free_housing'] = target_free_housing
        if float(target_free_housing) < moves:
            out['housing_short_by'] = round(moves - float(target_free_housing), 2)
    return out


@action('resettle_pops', '【会改动游戏】人口迁移——和星球人口页"迁移"一样，把某人口组迁一份到我方另一颗星球（游戏校验、扣花费）。'
        'dry_run 带 preview（迁多少、基础花费、目标空住房）；政策不允许时 dry_run 仍给 preview 和改政策的后果，真迁则拒绝',
        params={'pop_group_id': '人口组 ID（list_resettle_options）', 'target_planet_id': '目标星球 ID（我方殖民地）', 'dry_run': '只校验，默认 false'})
def _resettle_pops(ctx, pop_group_id, target_planet_id, dry_run: bool = False) -> dict:
    from .gamestate import _f
    s = ctx.snapshot(60)
    cols = {pid: cid for pid, _, cid in actions_automation._our_colonies(s)}
    if int(target_planet_id) not in cols:
        raise ValueError(f'星球 {target_planet_id} 不是我方殖民地')
    G = s._section('pop_groups') or {}
    g = G.get(str(int(pop_group_id)))
    if not isinstance(g, dict) or str(g.get('planet')) not in set(cols.values()):
        raise ValueError(f'人口组 {pop_group_id} 不在我方星球上')
    if str(g.get('planet')) == cols[int(target_planet_id)]:
        raise ValueError('人口组已经在目标星球上')
    allowed = 'resettlement_allowed' in set(_as_list_any((s.country(None)[1]).get('policy_flags')))
    if not allowed and not dry_run:
        raise ValueError('现行政策不允许迁移（policy_flags 里没有 resettlement_allowed）。先用 dry_run=true 看花费预览和改政策的后果；'
                         '改政策：set_policy {policy: resettlement, option: resettlement_allowed}（10 年内不能再改）')
    tcid = str(cols[int(target_planet_id)])
    r = ctx.pipe().request('resettle', pop_group_id=int(pop_group_id), colony_id=int(tcid), dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}
    if not dry_run:
        return out
    C = s._section('colony') or {}
    src = C.get(str(g.get('planet'))) or {}
    source_pops = sum(_f((G.get(str(i)) or {}).get('size'), 0) for i in _as_list_any(src.get('pop_groups'))) or None
    empire = _empire_for_jobs(s) or {}
    out['preview'] = _resettle_preview(_f(g.get('size'), 0), _resettle_cost_blocks((g.get('key') or {}).get('category')),
                                       empire.get('civics'), source_pops, _f((C.get(tcid) or {}).get('free_housing')))
    out['snapshot_date'] = s.date
    if not allowed:
        p = ctx.pipe().request('set_policy', policy='resettlement', option='resettlement_allowed', dry_run=True)
        out['blocked_by'] = 'policy'
        out['policy'] = {'current': 'resettlement_not_allowed',
                         'set_policy': {'policy': 'resettlement', 'option': 'resettlement_allowed'},
                         'game_accepts_change_now': bool(p.get('game_ok')), 'game_says': p.get('output'),
                         'consequences': ['a changed policy cannot be changed again for 10 years (POLICY_YEARS)',
                                          'the current option carries the modifier planet_resettlement_unemployed_mult +1 (automatic '
                                          'resettlement of unemployed pops; size of the effect not measured); allowing gives it up',
                                          'the progressive faction demand PROGRESSIVE_FREE_MOVEMENT (+10 fulfilled / -10 unfulfilled) '
                                          'fails while resettlement is allowed: see list_factions']}
    return out


# ---------------- 岗位上限（2026-12-02，大臣：暂时少开铸造厂岗位） ----------------
def _colony_jobs(s, planet_id):
    from .localisation import render
    P = (s._section('planets') or {}).get('planet') or {}
    p = P.get(str(int(planet_id)))
    me = str(s.player_country_id())
    if not isinstance(p, dict) or str(p.get('owner')) != me or p.get('colony') is None:
        raise ValueError(f'星球 {planet_id} 不是我方殖民地')
    col = str(p.get('colony'))
    rows = []
    for jid, j in (s._section('pop_jobs') or {}).items():
        if not isinstance(j, dict) or str(j.get('planet')) != col:
            continue
        mx = _f_float(j.get('max_workforce'))
        if mx <= 0:
            continue  # 平民 / 仆役等没有上限的
        rows.append({'job_id': int(jid), 'type': j.get('type'), 'jobs_max': round(mx / 100, 2),
                     'jobs_limit': round(_f_float(j.get('workforce_limit')) / 100, 2), 'jobs_filled': round(_f_float(j.get('workforce')) / 100, 2)})
    rows.sort(key=lambda r: r['type'] or '')
    return render(p.get('name')), rows


@action('list_job_limits', '星球岗位上限（只读）：每类岗位的总数 / 当前上限 / 已填（单位 = 岗位；存档 100 workforce = 1 个岗位）',
        params={'planet_id': '星球 ID', 'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_job_limits(ctx, planet_id, max_age_s: float = 60) -> dict:
    s = ctx.snapshot(max_age_s)
    name, rows = _colony_jobs(s, planet_id)
    return {'snapshot_date': s.date, 'planet': name, 'jobs': rows,
            'note': '改：run_action set_job_limit {planet_id, job, jobs}（jobs 可带小数；= jobs_max 即不限）'}


@action('set_job_limit', '【会改动游戏】调星球某类岗位的上限——和星球界面岗位旁的 +/− 一样（游戏校验）。用来暂时少开某类岗位（如铸造厂吃矿物）',
        params={'planet_id': '星球 ID', 'job': '岗位类型（如 foundry）或 job_id', 'jobs': '上限几个岗位（0..总数，可带小数；给总数 = 不限）',
                'dry_run': '只校验，默认 false'})
def _set_job_limit(ctx, planet_id, job, jobs, dry_run: bool = False) -> dict:
    s = ctx.snapshot(0)
    name, rows = _colony_jobs(s, planet_id)
    hit = [r for r in rows if str(r['job_id']) == str(job) or r['type'] == str(job)]
    if len(hit) != 1:
        raise ValueError(f'{name} 上找不到唯一的岗位 {job}；有：{[(r["type"], r["job_id"]) for r in rows]}')
    h = hit[0]
    n = float(jobs)
    if not 0 <= n <= h['jobs_max']:
        raise ValueError(f'jobs 要在 0..{h["jobs_max"]} 之间（{h["type"]} 总数 {h["jobs_max"]}）')
    r = ctx.pipe().request('job_limit', job_id=h['job_id'], limit=n * 100, dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'planet': name, 'job': h, 'new_limit_jobs': n, 'dry_run': bool(dry_run)}


# ---------------- 收藏岗位（2026-12-02，大臣：Thinis 让出来的人先去填了殖民者岗位，采矿排最后） ----------------
@action('set_favorite_job', '【会改动游戏】收藏 / 取消收藏星球某类岗位——和星球界面点岗位的收藏星标一样。收藏 = 该阶层"最高优先"，'
        '新人口先填它（defines FAVORITE_JOB_WEIGHT_MULT ×10）；每个阶层一个，收藏别的会替换。游戏命令是切换，工具先读存档判断当前状态。'
        'Favourite only steers NEW / unemployed pops: employed workers stay where they are. To move workers now, cap the competing '
        'job (set_job_limit; list_job_limits shows the caps) so they are freed and refill the favourite',
        params={'planet_id': '星球 ID', 'job': '岗位类型（如 miner）或 job_id', 'on': '收藏 true / 取消 false，默认 true', 'dry_run': '只校验，默认 false'})
def _set_favorite_job(ctx, planet_id, job, on: bool = True, dry_run: bool = False) -> dict:
    s = ctx.snapshot(0)
    name, rows = _colony_jobs(s, planet_id)
    hit = [r for r in rows if str(r['job_id']) == str(job) or r['type'] == str(job)]
    if len(hit) != 1:
        raise ValueError(f'{name} 上找不到唯一的岗位 {job}；有：{[(r["type"], r["job_id"]) for r in rows]}')
    h = hit[0]
    p = ((s._section('planets') or {}).get('planet') or {}).get(str(int(planet_id))) or {}
    col_id = str(p.get('colony'))
    col = (s._section('colony') or {}).get(col_id) or {}
    fav_raw = col.get('favorite_jobs')  # {阶层: 岗位类型}
    is_fav = h['type'] is not None and isinstance(fav_raw, dict) and h['type'] in [str(v) for v in fav_raw.values()]
    if bool(on) == is_fav:
        return {'ok': True, 'output': f"{h['type']} 已经是{'收藏' if is_fav else '非收藏'}状态，没发命令", 'favorite_jobs_raw': fav_raw}
    r = ctx.pipe().request('favorite_job', colony_id=int(col_id), job_id=h['job_id'], dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'planet': name, 'job': h, 'on': bool(on), 'dry_run': bool(dry_run),
           'favorite_jobs_before': fav_raw}
    if not dry_run and out['ok']:
        # 【已核对 2216.10】存档 colony.favorite_jobs = {阶层: 岗位类型}（如 {worker: miner}）。命令要等游戏处理完才进存档：
        # 2216.09 大臣实投后立刻导出读到的是 null，下一次导出就有了——所以读回等一下、最多试 3 次
        import time as _t
        try:
            for _i in range(3):
                _t.sleep(1.0)
                c2 = (ctx.snapshot(0)._section('colony') or {}).get(col_id) or {}
                out['favorite_jobs_after'] = c2.get('favorite_jobs')
                if (h['type'] in str(c2.get('favorite_jobs'))) == bool(on):
                    break
            else:
                out['warning'] = '读回 3 次都没看到预期的收藏状态；命令可能还没执行（下次快照再看 colony.favorite_jobs）'
        except Exception as e:  # noqa: BLE001
            out['readback_error'] = str(e)
    return out


# 经济实力（2026-12-02，静态 + 读内存核对）：sub_7f62e0 = Σ 资源 国家+0x2750[资源] × market_price / market_amount（各自下限 1），
# 只算 sub_9b26f0 放行的资源；结果存国家 +0x33d8（1/32768 定点）。【已验证 2217.03】读内存：能量 176.08 + 矿物 123.12 + 食物 121.35
# + 消费品 78.99×2 + 合金 41.25×4 = 743.51 = 国家 +0x33d8 的 743.51；科研 / 凝聚力 / 影响力 / 贸易值不算。+0x2750 = 毛收入（不扣维护），
# 与存档 budget.current_month.income 各项之和一致（市场每月单不在里面；贸易政策把贸易值转成的能量算在能量里）。战略资源（×10）没实测。
# Weight = market_price / market_amount in common/strategic_resources (4.6: 100/100, CG 100/50, alloys 100/25, common
# strategic 100/10, rare strategic 100/5). The x10 strategic weight was later confirmed by saves within 25 points (2478);
# the x20 rare ones (living metal, Zro, dark matter) follow from the same formula - none produced in campaign 6.
_ECON_W = {'energy': 1, 'minerals': 1, 'food': 1, 'consumer_goods': 2, 'alloys': 4,
           'volatile_motes': 10, 'exotic_gases': 10, 'rare_crystals': 10,
           'sr_living_metal': 20, 'sr_zro': 20, 'sr_dark_matter': 20}


def _econ_month(cm: dict) -> tuple:
    """(gross income per weighted resource, executed monthly-market buys) of one budget month."""
    gross = {}
    for _cat, v in (cm.get('income') or {}).items():
        if isinstance(v, dict):
            for r, x in v.items():
                if r in _ECON_W:
                    gross[r] = gross.get(r, 0.0) + _f_float(x)
    # The game counts buys gross. trade_balance nets a buy against a sell of the same resource, so it is only the fallback
    # (minister 2274.05: energy bought 60 and sold 80, balance -20, estimate exactly 60 under the saved score).
    mt = (cm.get('trade_income') or {}).get('monthly_trades')
    if not isinstance(mt, dict):
        mt = (cm.get('trade_balance') or {}).get('monthly_trades') or {}
    return gross, {r: _f_float(x) for r, x in mt.items() if r in _ECON_W and _f_float(x) > 0}


def _econ_points(gross: dict, buys: dict) -> float:
    return round(sum(g * _ECON_W[r] for r, g in gross.items()) + sum(v * _ECON_W[r] for r, v in buys.items()), 1)


def _econ_power_parts(c: dict) -> dict:
    """Breakdown of the economy score. The saved economy_power is refreshed from the PREVIOUS month's budget (minister
    2366.10: the breakdown of the current month did not add up to the saved score; it matched last month's), so
    `computed_last_month` is the number to compare with `saved_economy_power`; `computed` is where the score is heading."""
    out = _econ_power_parts_month((c.get('budget') or {}).get('current_month') or {}, c)
    lg, lb = _econ_month((c.get('budget') or {}).get('last_month') or {})
    out['computed_last_month'] = _econ_points(lg, lb) if lg or lb else None
    if out['computed_last_month'] is not None:
        out['saved_minus_last_month'] = round(out['saved_economy_power'] - out['computed_last_month'], 1)
    out['compare'] = ('saved_economy_power lags one month: compare it with computed_last_month; computed (this month) is '
                      'what the next refresh should show')
    return out


def _econ_power_parts_month(cm: dict, c: dict) -> dict:
    # Monthly market BUYS count as gross income at the same weights; sells are not deducted. Checked on 8 saves
    # (2436-2478): saved economy_power - production points = weighted executed monthly buys (gross: see _econ_month)
    # within ~25 (2450.01: gap 957.3 vs buys 960; 2478.07: 710.6 vs 650 - economy_power is not refreshed every month).
    gross, buys = _econ_month(cm)
    pts = {r: round(g * _ECON_W[r], 1) for r, g in gross.items()}
    buy_pts = round(sum(v * _ECON_W[r] for r, v in buys.items()), 1)
    return {'gross_income': {r: round(g, 2) for r, g in gross.items()}, 'weight': _ECON_W, 'points': pts,
            'market_buys': buys, 'market_buy_points': buy_pts,
            'computed': round(sum(pts.values()) + buy_pts, 1), 'saved_economy_power': round(_f_float(c.get('economy_power')), 1),
            'note': '经济实力 = 月毛产出加权（能量 / 矿物 / 食物 ×1、消费品 ×2、合金 ×4、战略资源 ×10）+ 每月市场买入量按同样权重（卖出不扣）；'
                    '科研 / 凝聚力 / 影响力 / 贸易值不计。毛产出不扣消耗：矿物炼成合金是加分（1 合金 = 4 分），少开铸造厂会掉分。'
                    '买入每 1 贸易值换多少分看 market dry-run 单价 / 权重（2478：消费品 ~2.9、食物 ~1.6、能量 ~1.1、晶体 / 气体 ~0.8）'}


# ---------------- 人口增长杠杆（2026-12-02，大臣：人口增长是最大瓶颈） ----------------
# defines：LOGISTIC_POP_GROWTH_R = 0.0025、LOGISTIC_POP_GROWTH_FLOOR = 0.1、LOGISTIC_POP_GROWTH_MIN_POPS = 10、COLONY_POPS_REQUIRED = 100（殖民完成）、
# COLONY_MONTHLY_GROWTH = 3（殖民中每月）。存档拟合（2224.12，没逆向代码）：月增长 ≈ r × P × (1 − P / K)，K = 殖民地 total_housing——
# 地球 P 5882 / K 7800 → 3.6（实际 3）、Thinis 1101 / 3100 → 1.78（实际 2）、新殖民地 ~110 / 2500 → 0.27（零头累积，隔几个月 +1）。
# 增长与现有人口成正比：小殖民地爬得极慢；P > K/2 的星球（地球）迁走人口反而自己增长更快。
# 修正：logistic_growth_mult 乘 logistic 项（医疗岗位每个 +5%，@building_medical_2_logistic_growth_mult），bonus_pop_growth 是每月固定加
# （分给能用的人口组）；习性（habitability）是否进公式没核实。
_LOG_R = 0.0025


def _logistic(P, K):
    if K <= 0:
        return 0.0
    P2 = max(P, 10.0)
    return max(_LOG_R * P2 * (1 - P2 / K), 0.0)


def _habitability_by_species(groups: list, species_db: dict) -> list:
    """One row per species living on a colony, worst habitability first: [{species_id, species, habitability, pops}]."""
    from .localisation import render
    rows = {}
    for g in groups:
        sp = str((g.get('key') or {}).get('species'))
        if not sp.isdigit():
            continue
        r = rows.setdefault(sp, {'species_id': int(sp), 'species': render((species_db.get(sp) or {}).get('name')),
                                 'habitability': None, 'pops': 0})
        r['pops'] += round(_f_float(g.get('size')))
        if g.get('habitability') is not None:
            h = round(_f_float(g['habitability']), 3)
            r['habitability'] = h if r['habitability'] is None else min(h, r['habitability'])
    return sorted(rows.values(), key=lambda r: (r['habitability'] is None, r['habitability'] or 0, -r['pops']))


@action('growth_levers', '人口增长杠杆（只读）：各殖民地按 logistic 公式（月增长 ≈ 0.0025 × 人口 × (1 − 人口 / 住房)，存档拟合）的预测 vs 实际、'
        '离最快增长点（人口 = 住房的一半）多远；"从 A 迁 100 人到 B"每个组合让全国月增长变多少（resettle_pops 一次 100 人）；'
        '游戏文件里能加增长的来源（logistic_growth_mult / bonus_pop_growth），标出已有 / 没有',
        params={'planet_id': '只看这颗星（可选；迁人组合仍按全国算）', 'max_age_s': '快照最大陈旧秒数，默认 120'})
def _growth_levers(ctx, planet_id=None, max_age_s: float = 120) -> dict:
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    P_ = (s._section('planets') or {}).get('planet') or {}
    C_ = s._section('colony') or {}
    G_ = s._section('pop_groups') or {}
    sdb = s._section('species_db') or {}
    cols = []
    for pid, p in P_.items():
        if not (isinstance(p, dict) and str(p.get('owner')) == me and p.get('colony') is not None):
            continue
        col = C_.get(str(p['colony'])) or {}
        pops, hab, obs, cats = 0.0, [], 0, {}
        for gid in _as_list_any(col.get('pop_groups')):
            g = G_.get(str(gid)) or {}
            pops += _f_float(g.get('size'))
            if g.get('habitability') is not None:
                hab.append(_f_float(g.get('habitability')))
            obs += _f_int(g.get('last_month_growth')) or 0
            d = g.get('last_month_growth_details') or {}
            ks, vs = _as_list_any(d.get('key')), _as_list_any(d.get('value'))
            for k, v in zip(ks, vs):
                cats[str(k)] = cats.get(str(k), 0) + (_f_int(v) or 0)
        K = _f_float(col.get('total_housing'))
        colonizing = 'colonizing_species' in col
        pred = 3.0 if colonizing else _logistic(pops, K)
        cols.append({'planet_id': int(pid), 'name': render(p.get('name')), 'pops': pops, 'housing': K,
                     'fill': round(pops / K, 2) if K else None, 'habitability': min(hab) if hab else None,
                     'habitability_by_species': _habitability_by_species(
                         [G_.get(str(gid)) or {} for gid in _as_list_any(col.get('pop_groups'))], sdb),
                     'stability': round(_f_float(col.get('stability')), 1), 'colonizing': colonizing,
                     'predicted_monthly_growth': round(pred, 2), 'last_month': cats or obs,
                     'months_per_100': round(100 / pred, 1) if pred > 0 else None,
                     'fastest_at_pops': round(K / 2) if K else None,
                     # 多 500 住房（约 1 个城市区划 / 住房建筑）这颗星每月多长多少
                     'growth_gain_per_500_housing': 0 if colonizing else round(_logistic(pops, K + 500) - _logistic(pops, K), 2)})
    # 迁 100 人的效果
    moves = []
    for a in cols:
        if a['colonizing'] or a['pops'] < 300:
            continue
        for b in cols:
            if b is a or b['colonizing'] or b['housing'] - b['pops'] < 100:
                continue
            before = _logistic(a['pops'], a['housing']) + _logistic(b['pops'], b['housing'])
            after = _logistic(a['pops'] - 100, a['housing']) + _logistic(b['pops'] + 100, b['housing'])
            moves.append({'from': a['name'], 'from_planet_id': a['planet_id'], 'to': b['name'], 'to_planet_id': b['planet_id'],
                          'empire_growth_change_per_month': round(after - before, 2)})
    moves.sort(key=lambda m: -m['empire_growth_change_per_month'])
    # 增长修正来源
    _, c = s.country(None)
    ts = c.get('tech_status') or {}
    have = {str(x) for x in _as_list_any(ts.get('technology'))} | {str(x) for x in _as_list_any(c.get('traditions'))} \
        | {str(x) for x in _as_list_any(c.get('ascension_perks'))} | {str(x) for x in _as_list_any((c.get('government') or {}).get('civics'))}
    idx = actions_reports._modifier_index()
    src = []
    for mod in ('logistic_growth_mult', 'bonus_pop_growth', 'bonus_pop_growth_mult'):
        for cat, key, val in idx.get(mod, []):
            if cat not in ('technology', 'traditions', 'edicts', 'policies', 'ascension_perks', 'buildings', 'species_rights', 'council_agendas'):
                continue
            if cat == 'technology':
                td = actions_reports._tech_defs().get(key) or {}
                if td.get('potential') is not None and actions_government._CountryTriggers(s).block(td['potential'], 'AND') is False:
                    continue
            v = actions_fleets._svar_num(val)
            src.append({'source': key, 'category': cat, 'modifier': mod, 'value': v if v is not None else val,
                        'have': key in have if cat in ('technology', 'traditions', 'ascension_perks') else None})
    src.sort(key=lambda r: (r['have'] is True, r['category'], -(r['value'] if isinstance(r['value'], (int, float)) else 0)))
    # 区划满了没法加城市区划时，提示换建住宅（大臣 2225：地球 "This Colony can only support 19 Districts"，改用 building_luxury_residence）
    try:
        pipe = ctx.pipe()
        for c_ in cols:
            if c_['colonizing'] or not c_['housing'] or c_['pops'] / c_['housing'] < 0.5:
                continue
            why = str(pipe.request('build_district', planet_id=c_['planet_id'], type='district_city', dry_run=True).get('output') or '')
            if 'can only support' in why:
                import re as _re3
                m = _re3.search(r'can only support (\d+) Districts', why)
                c_['district_cap'] = int(m.group(1)) if m else True
                c_['housing_hint'] = ('区划已满：加住房只能靠建筑——把产贸易值 / 冗余的建筑换建成 building_luxury_residence（住房 + 宜居、无岗位），'
                                      'build {kind: building, replace_building_id}；list_planet_buildings 看可换的')
    except Exception as e:  # noqa: BLE001
        for c_ in cols:
            c_.setdefault('district_cap_check_error', str(e))
    if planet_id is not None:
        cols = [c for c in cols if c['planet_id'] == int(planet_id)]
        moves = [m for m in moves if int(planet_id) in (m['from_planet_id'], m['to_planet_id'])]
        if not cols:
            raise ValueError(f'星球 {planet_id} 不是我方殖民地')
    return {'snapshot_date': s.date, 'colonies': sorted(cols, key=lambda r: r['pops'], reverse=True),
            'resettle_100_best': moves[:8], 'growth_modifier_sources': src[:60],
            'note': ('公式是存档拟合（r=0.0025、K=住房），不是逆向出来的；修正（logistic_growth_mult / bonus_pop_growth）的精确叠加方式没核实。'
                     '要点：增长 ∝ 人口 × (1 − 人口/住房)——人口少的新殖民地每月零点几；地球超过住房一半以后，迁走人口地球自己也长得更快。'
                     'resettle_pops 一次迁 100 人（基础花费 100 能量 + 10 凝聚力，修正另算；dry_run 给预览），对小殖民地相当于几十个月的自然增长；目标星球要有空岗位，否则迁过去是平民。'
                     '殖民中的星球每月固定 +3（COLONY_MONTHLY_GROWTH），比殖民完成后的小殖民地（~0.3）快 10 倍——多开殖民地本身就是最大的人口来源（还 +50 分）。'
                     'growth_modifier_sources 只列定义位置，条件（potential / DLC）另查')}


# ---------------- 地形改造（只读，2026-12-02，大臣要求；改造命令本身还没逆向） ----------------
_TERRA_LINKS: list = []


def _terraform_links() -> list:
    """common/terraform/*.txt：[{from, to, energy, biomass, days, techs, needs_candidate, needs_flag_or_perk, potential_raw}]"""
    if _TERRA_LINKS:
        return _TERRA_LINKS
    import re
    from . import config
    num = re.compile(r'^(@\w+)\s*=\s*(-?[\d.]+)', re.M)
    for f in sorted((config.GAME_DIR / 'common' / 'terraform').glob('*.txt')):
        raw = f.read_bytes()
        txt = raw.decode('utf-8-sig', errors='ignore')
        local = dict(num.findall(txt))
        # 花费在 inline_script 参数里（ENERGY_COST = @x / BIOMASS_COST = @y），按块用正则抓
        for m in re.finditer(r'terraform_link\s*=\s*\{', txt):
            depth, i = 0, m.end() - 1
            while i < len(txt):
                if txt[i] == '{':
                    depth += 1
                elif txt[i] == '}':
                    depth -= 1
                    if depth == 0:
                        break
                i += 1
            blk = txt[m.start():i + 1]
            g = lambda rx, blk=blk: (re.search(rx, blk) or [None, None])[1]  # noqa: E731
            val = lambda v, local=local: actions_fleets._svar_num(local.get(v, v)) if v else None  # noqa: E731
            pot = ''
            pm = re.search(r'\bpotential\s*=\s*\{', blk)
            if pm:
                d2, j = 0, pm.end() - 1
                while j < len(blk):
                    d2 += {'{': 1, '}': -1}.get(blk[j], 0)
                    if d2 == 0:
                        break
                    j += 1
                pot = blk[pm.end():j]
            to_cls = g(r'\n\tto\s*=\s*"?(pc_\w+)') or ''
            _TERRA_LINKS.append({
                'from': (g(r'from\s*=\s*"?(pc_\w+)') or ''), 'to': (g(r'\n\tto\s*=\s*"?(pc_\w+)') or ''),
                'energy': val(g(r'ENERGY_COST\s*=\s*(@?\w+)')), 'biomass': val(g(r'BIOMASS_COST\s*=\s*(@?\w+)')),
                'days': val(g(r'duration\s*=\s*(@?\w+)')),
                'techs': re.findall(r'has_technology\s*=\s*"?(tech_\w+)', blk),
                'needs_candidate': 'terraforming_candidate' in pot,
                # 星球要带的修正（from = { has_modifier = X }，如 terraforming_candidate / previously_terraformed_planet）
                'needs_mods': re.findall(r'has_modifier\s*=\s*"?(\w+)', pot),
                'special': any(k in pot for k in ('has_planet_flag', 'has_ascension_perk', 'has_origin', 'is_machine', 'is_hive', 'has_civic',
                                                  'is_wilderness', 'has_global_flag', 'has_country_flag', 'is_country_type'))
                           or to_cls == 'pc_nuked',
                'standard': 'should_show_standard_terraforming' in pot,
                'file': f.name})
    return _TERRA_LINKS


@action('list_terraform_targets', '地形改造候选（只读）：我方星系里每颗星球能改成什么（common/terraform 的 terraform_link）、能源 / 生物质花费、工期、'
        '要的科技有没有、是不是"地形改造候选"（荒芜星球要 terraforming_candidate 修正 + tech_climate_restoration）、改完对建国物种的宜居度粗估。'
        '下令：run_action terraform {planet_id, to}',
        params={'include_colonies': '包含我方已殖民星球（改成更合适的类型），默认 true', 'max_age_s': '快照最大陈旧秒数，默认 120'})
def _list_terraform_targets(ctx, include_colonies: bool = True, max_age_s: float = 120) -> dict:
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    _, c = s.country(None)
    have = {str(x) for x in _as_list_any((c.get('tech_status') or {}).get('technology'))}
    owned = {str(x) for x in s.owned_system_ids()}
    sp = actions_expansion._founder_species_obj(s)
    links = _terraform_links()
    rows = []
    for pid, p in ((s._section('planets') or {}).get('planet') or {}).items():
        if not isinstance(p, dict):
            continue
        sid = str((p.get('coordinate') or {}).get('origin'))
        if sid not in owned:
            continue
        cls = p.get('planet_class')
        is_col = p.get('colony') is not None and str(p.get('owner')) == me
        if is_col and not include_colonies:
            continue
        if p.get('colony') is not None and not is_col:
            continue
        mods = {str(x.get('modifier')) for x in _as_list_any((p.get('timed_modifier') or {}).get('items')) if isinstance(x, dict)}
        cand = 'terraforming_candidate' in mods
        opts = []
        for L in links:
            if L['from'] != cls or L['special'] or not all(m in mods for m in L['needs_mods']):
                continue
            # 有人住的星球另要 tech_ecological_adaptation（feature_flags terraform_inhabited；2230.07 界面原话
            # "We need Ecological Adaptation to terraform inhabited planets."）
            techs = list(L['techs']) + (['tech_ecological_adaptation'] if p.get('colony') is not None else [])
            opts.append({'to': L['to'], 'link_id': links.index(L), 'habitability_guess': actions_expansion._habitability_guess(sp, L['to']), 'energy': L['energy'], 'biomass': L['biomass'],
                         'years': round((L['days'] or 0) / 360, 1), 'techs': techs, 'tech_ok': all(t in have for t in techs)})
        if not opts:
            continue
        opts.sort(key=lambda o: (not o['tech_ok'], '理想' not in o['habitability_guess'], o['energy'] or 0))
        rows.append({'planet_id': int(pid), 'name': render(p.get('name')), 'system': s._system_name(sid), 'class': cls,
                     'size': _f_int(p.get('planet_size')), 'colony': is_col, 'current_habitability_guess': actions_expansion._habitability_guess(sp, cls),
                     'terraforming_candidate': cand, 'options': opts[:8]})
    rows.sort(key=lambda r: (not any(o['tech_ok'] for o in r['options']), not r['colony'], -(r['size'] or 0)))
    return {'snapshot_date': s.date, 'targets': rows,
            'note': ('tech_terrestrial_sculpting 只能在可居住类型之间改（同气候 2000 能量 / 5 年，跨气候 5000 / 10 年）；荒芜（pc_barren*）要 terraforming_candidate '
                     '+ tech_climate_restoration（5000 能量 / 10 年起）。生物质（biomass）只对荒野帝国有用。宜居度是粗估。改造期间星球照常产出')}


@action('terraform', '【会改动游戏】地形改造——和星球界面 Terraform 窗口点目标类型一样（游戏校验、扣能量、工期见 list_terraform_targets）。'
        '有人住的星球要 tech_ecological_adaptation；荒芜候选要 tech_climate_restoration。荒野帝国才付生物质，我们只付能量',
        params={'planet_id': '星球 ID', 'to': '目标星球类型（如 pc_continental；list_terraform_targets 的 options.to）', 'dry_run': '只校验，默认 false'})
def _terraform(ctx, planet_id, to, dry_run: bool = False) -> dict:
    s = ctx.snapshot(60)
    p = ((s._section('planets') or {}).get('planet') or {}).get(str(int(planet_id)))
    if not isinstance(p, dict):
        raise ValueError(f'没有星球 {planet_id}')
    cls = p.get('planet_class')
    links = _terraform_links()
    # 链接 ID = terraform_link 按文件名顺序的序号（2282.09 录制核对：pc_alpine → pc_continental = 68）；同一对 from/to 可能有多条（特殊条件版），
    # 逐条让游戏校验，取第一条通过的
    cands = [i for i, L in enumerate(links) if L['from'] == cls and L['to'] == str(to)]
    if not cands:
        raise ValueError(f'{cls} 没有改成 {to} 的路线；可选：{sorted({L["to"] for L in links if L["from"] == cls})}')
    pipe = ctx.pipe()
    last = None
    for i in cands:
        r = pipe.request('terraform', planet_id=int(planet_id), link_id=i, dry_run=True)
        last = r
        if r.get('game_ok'):
            if dry_run:
                return {'ok': True, 'output': r.get('output'), 'link_id': i, 'cost_energy': links[i]['energy'],
                        'years': round((links[i]['days'] or 0) / 360, 1), 'dry_run': True}
            r2 = pipe.request('terraform', planet_id=int(planet_id), link_id=i, dry_run=False)
            return {'ok': bool(r2.get('game_ok')), 'output': r2.get('output'), 'link_id': i, 'cost_energy': links[i]['energy'],
                    'years': round((links[i]['days'] or 0) / 360, 1), 'dry_run': False}
    return {'ok': False, 'output': (last or {}).get('output'), 'tried_links': cands, 'dry_run': bool(dry_run)}


# ---------------- Disable / enable a building (2026-12-04; minister 2282: stop a foundry_2's volatile-mote upkeep) ----------------
@action('set_building_enabled', '【会改动游戏】停用 / 启用一座建筑——和星球界面建筑上的"停用"按钮一样（游戏命令是切换，工具先读当前状态，'
        '已经是目标状态就不发）。停用后不再付维护费、岗位也没了；游戏校验不让停的（首府、废墟等）给原因',
        params={'planet_id': '星球 ID', 'building_id': '建筑 ID（list_planet_buildings / get_planet）', 'on': 'true = 启用，false = 停用',
                'dry_run': '只校验，默认 false'},
        # the save has no field for it (no before/after diff possible): the action reads the live flag back and sets
        # 'confirmed' itself (minister 2283: confirmed=false + warning after a successful disable)
        skip_verify_if=lambda ctx, *a, **k: True)
def _set_building_enabled(ctx, planet_id, building_id, on, dry_run: bool = False) -> dict:
    s = ctx.snapshot(60)
    p = (s._section('planets') or {}).get('planet', {}).get(str(int(planet_id))) or {}
    col = p.get('colony')
    if col is None or str(p.get('owner')) != str(s.player_country_id()):
        return {'ok': False, 'output': f'planet {planet_id} is not our colony'}
    want_disabled = not bool(on)
    pipe = ctx.pipe()
    st = pipe.request('building_state', building_id=int(building_id))
    try:
        cur = int(str(st.get('output')).strip())
    except (TypeError, ValueError):
        cur = -1
    if cur == int(want_disabled):
        return {'ok': True, 'output': f"building {building_id} is already {'disabled' if want_disabled else 'enabled'} - nothing sent",
                'dry_run': bool(dry_run), 'confirmed': True}
    r = pipe.request('building_toggle', colony_id=int(col), building_id=int(building_id), dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}
    if cur == -1:
        out['warning'] = 'current state unknown (building table not resolved): the command TOGGLES - check the result'
    if out['ok'] and not dry_run:
        import time
        time.sleep(0.5)
        after = str(pipe.request('building_state', building_id=int(building_id)).get('output')).strip()
        out['disabled_now'] = after
        out['confirmed'] = after == str(int(want_disabled))
        if not out['confirmed']:
            out['warning'] = f'live flag reads {after} after the toggle (wanted {int(want_disabled)}) - check before sending again'
    elif out['ok'] is False:
        out['confirmed'] = False
    return out


# ---------------- Downgrade a building (2026-12-23; minister 2430.09: cut factory_3 / foundry_3 upkeep) ----------------
@action('downgrade_building', '【会改动游戏】Downgrade a building - the planet view\'s DOWNGRADE button. The game replaces it with the '
        'BOTTOM of its upgrade chain (factory_3 -> factory_1, not factory_2; verified 2431) as a new building id, switched on, '
        'and runs even while paused. The tool refuses a building without a lower tier, the capitals (unverified target) and '
        'one the UI offers only DESTROY for; the game checks the rest. Reads a fresh save: `confirmed`, `new_building_id`, '
        '`type_now`, `enabled_now`',
        params={'planet_id': 'our planet id', 'building_id': 'building id (get_planet / strategic_resources consumers)',
                'dry_run': 'validate only, default false'},
        skip_verify_if=lambda ctx, *a, **k: True)  # own read-back below (no 'buildings' fact group)
def _downgrade_building(ctx, planet_id, building_id, dry_run: bool = False) -> dict:
    s = ctx.snapshot(60)
    pid, bid = int(planet_id), int(building_id)
    p = (s._section('planets') or {}).get('planet', {}).get(str(pid)) or {}
    col = p.get('colony')
    if col is None or str(p.get('owner')) != str(s.player_country_id()):
        return {'ok': False, 'output': f'planet {pid} is not our colony', 'dry_run': bool(dry_run)}
    cache = [str(x) for x in _as_list_any(((s._section('colony') or {}).get(str(col)) or {}).get('buildings_cache'))]
    if str(bid) not in cache:
        return {'ok': False, 'output': f'building {bid} is not on planet {pid} (its buildings: {", ".join(cache) or "none"})',
                'dry_run': bool(dry_run)}
    old = (s._section('buildings') or {}).get(str(bid)) or {}
    t = old.get('type')
    # the UI's test (sub_4adb30): the type has an upgrade-from list; the game replaces it with the chain's root
    # (factory_3 -> factory_1, verified 2431.04)
    lowers = sorted(a for a, tos in _building_upgrades(ctx.config.GAME_DIR).items() if t in tos)
    if not lowers:
        return {'ok': False, 'output': f'{t} has no lower tier (nothing upgrades into it) - the planet view offers only destroy',
                'from': t, 'dry_run': bool(dry_run)}
    lower = _building_downgrades(ctx.config.GAME_DIR).get(t)
    if lower is None:  # only the capitals in 4.6.2; which root the game picks is not verified
        return {'ok': False, 'output': f'{t} has several lower tiers in its chain (below it: {", ".join(lowers)}); which one the '
                                       'game picks is not verified - use the planet view', 'from': t, 'dry_run': bool(dry_run)}
    pipe = ctx.pipe()
    r = pipe.request('building_downgrade', colony_id=int(col), building_id=bid, dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'from': t, 'downgrade_to': lower, 'dry_run': bool(dry_run)}
    if not out['ok']:
        out['confirmed'] = False
        return out
    if dry_run:
        return out
    import time
    # the game marks the old building killed=yes (or drops the record) and builds the root type as a NEW id in the same slot
    # (position). It runs on a later tick: one export 0.5 s after the send still showed the old building (2431.05, 4 labs)
    for _ in range(4):
        time.sleep(0.5)
        s2 = ctx.snapshot(0)
        B2 = s2._section('buildings') or {}
        rec = B2.get(str(bid)) or {}
        cache2 = [str(x) for x in _as_list_any(((s2._section('colony') or {}).get(str(col)) or {}).get('buildings_cache'))]
        fresh = [b for b in cache2 if b not in cache and (B2.get(b) or {}).get('killed') != 'yes']
        if fresh or not rec or rec.get('killed') == 'yes':
            break
    same_slot = [b for b in fresh if str((B2.get(b) or {}).get('position')) == str(old.get('position'))]
    new = (same_slot or fresh or [None])[0]
    nrec = B2.get(new) or {} if new else {}
    out['old_killed'] = rec.get('killed') == 'yes' or not rec
    out['new_building_id'] = int(new) if new else None
    out['type_now'] = nrec.get('type') if new else rec.get('type')
    out['enabled_now'] = (nrec.get('disabled') != 'yes') if new else None
    out['confirmed'] = bool(out['old_killed'] and new and nrec.get('type') == lower)
    if not out['confirmed']:
        out['warning'] = (f'fresh save: building {bid} killed={out["old_killed"]}, replacement {new} is '
                          f'{out["type_now"]!r} (expected {lower}) - the command may run on a later tick: check get_planet '
                          'before sending again')
    return out


@action('planet_queue', "A planet's build queue in build order (read only): position, item_id, what it is, progress, and estimated "
        'days until each item starts and finishes. Position 1 is built first. Default: the capital',
        params={'planet_id': 'planet id, default the capital', 'max_age_s': 'max snapshot age in seconds, default 60'})
def _planet_queue(ctx, planet_id=None, max_age_s: float = 60) -> dict:
    s = ctx.snapshot(max_age_s)
    pid, planet, _colony = _our_planet(s, planet_id)
    if str(planet.get('owner')) != str(s.player_country_id()):  # another empire's queue is not ours to see
        raise ValueError(f'planet {pid} is not ours')
    rows = s.build_queue_rows(planet, pid)
    armies = s.army_queue_rows(planet, pid)
    from .localisation import render
    return {'snapshot_date': s.date, 'planet_id': int(pid), 'name': render(planet.get('name')), 'count': len(rows),
            'queue_done_in_days_est': max((r['done_in_days_est'] for r in rows), default=0), 'queue': rows,
            'army_count': len(armies), 'army_queue_done_in_days_est': max((r['done_in_days_est'] for r in armies), default=0),
            'army_queue': armies,
            'note': 'position 1 is built first; one item at a time. *_days_est assume one progress point per day '
                    '(not verified against build-speed modifiers). Items are paid when queued (cost shown). Army recruits '
                    'have their own queue per planet (army_queue), also one at a time'}


# ---------------- Reorder / cancel a queued item (2026-12-14; minister, campaign 9: "queue_move / queue_cancel") ----------------
# The arrows and the X on a build-queue row: five game commands (signatures.h kQueueCancelTip ...), +0x20 country,
# +0x24 item id. The game validates (not our queue, already first / last); the tool adds what the UI implies: the item
# must be in the queue of the planet named, and that planet must be ours.

def _queue_move_plan(order: list, item_id, to=None, position=None) -> dict:
    """order = item ids in build order. -> {'noop': True, 'position'} or {'move', 'count', 'from_position',
    'to_position', 'expected_order'}; 'move' is the native op (top / bottom = one command, up / down = count steps)."""
    order = [str(i) for i in order]
    iid = str(item_id)
    if iid not in order:
        raise ValueError(f'item {iid} is not in this queue (queue: {order})')
    if (to is None) == (position is None):
        raise ValueError('give exactly one of: to (top | bottom | up | down) or position (1 = built first)')
    cur, n = order.index(iid), len(order)
    if position is not None:
        target = min(max(int(position), 1), n) - 1
    else:
        t = str(to).strip().lower()
        if t not in ('top', 'bottom', 'up', 'down'):
            raise ValueError(f"to must be top | bottom | up | down, not {to!r}")
        target = {'top': 0, 'bottom': n - 1, 'up': max(cur - 1, 0), 'down': min(cur + 1, n - 1)}[t]
    if target == cur:
        return {'noop': True, 'position': cur + 1}
    expected = [i for i in order if i != iid]
    expected.insert(target, iid)
    if abs(target - cur) == 1:
        move, count = ('up' if target < cur else 'down'), 1
    elif target == 0:
        move, count = 'top', 1
    elif target == n - 1:
        move, count = 'bottom', 1
    else:
        move, count = ('up' if target < cur else 'down'), abs(target - cur)
    return {'move': move, 'count': count, 'from_position': cur + 1, 'to_position': target + 1, 'expected_order': expected}


# ---- district demolish (the planet view's demolish button on a district row) ----
_NO_DEMOLISH: dict[str, set] = {}


def _no_demolish_types(folder=None) -> set[str]:
    """District types whose definition says `can_demolish = no` (common/districts): the planet view shows no demolish
    button for them, and the game's command validator does not check it."""
    import pathlib
    import re
    if folder is None:
        from . import config
        folder = config.GAME_DIR / 'common' / 'districts'
    key = str(folder)
    if key not in _NO_DEMOLISH:
        out = set()
        for f in sorted(pathlib.Path(folder).glob('*.txt')):
            text = re.sub(r'#[^\n]*', '', f.read_text(encoding='utf-8-sig', errors='replace'))
            depth, name, start = 0, None, 0
            for m in re.finditer(r'([A-Za-z0-9_]+)\s*=\s*\{|[{}]', text):
                tok = m.group(0)
                if tok == '}':
                    depth -= 1
                    if depth == 0 and name is not None:
                        if re.search(r'\bcan_demolish\s*=\s*no\b', text[start:m.start()]):
                            out.add(name)
                        name = None
                    continue
                if depth == 0 and m.group(1):
                    name, start = m.group(1), m.end()
                depth += 1
        _NO_DEMOLISH[key] = out
    return _NO_DEMOLISH[key]


def _district_levels(s, planet_id) -> tuple[int, dict, dict]:
    """(planet id, planet entry, {district type: built levels}) for a colony of ours; ValueError otherwise."""
    pid = int(planet_id)
    P = (s._section('planets') or {}).get('planet', {}).get(str(pid))
    if not isinstance(P, dict):
        raise ValueError(f'planet {pid} does not exist')
    if str(P.get('owner')) != str(s.player_country_id()) or P.get('colony') is None:
        raise ValueError(f"planet {pid} is not ours (owner {P.get('owner')}, colony {P.get('colony')}): nothing to demolish there")
    col = (s._section('colony') or {}).get(str(P['colony'])) or {}
    D = s._section('districts') or {}
    levels: dict[str, int] = {}
    for did in _as_list_any(col.get('districts')):
        d = D.get(str(did))
        if isinstance(d, dict) and d.get('type'):
            levels[str(d['type'])] = levels.get(str(d['type']), 0) + (_f_int(d.get('level')) or 0)
    return pid, P, levels


@action('demolish_district', '【会改动游戏】Demolish ONE level of a district on our planet - the same as the demolish button on a '
        'district row of the planet view plus its confirmation (the game validates that the district exists; ownership, '
        'built level and `can_demolish` are checked here because the game does not). One call = one level; nothing is '
        'queued, it happens at once and cannot be undone except by building the district again. Jobs and housing of '
        'that level go with it. dry_run=true asks the game without changing anything',
        params={'planet_id': 'our planet', 'type': 'district type, e.g. district_city (get_planet / list_build_options)',
                'dry_run': 'validate only, default false'})
def _demolish_district(ctx, planet_id, type, dry_run: bool = False) -> dict:  # noqa: A002 - `type` is the tool parameter name
    s = ctx.snapshot(30)
    dtype = str(type)
    pid, P, levels = _district_levels(s, planet_id)
    built = {k: v for k, v in sorted(levels.items()) if v > 0}
    if levels.get(dtype, 0) <= 0:
        raise ValueError(f'planet {pid} has no {dtype} to demolish (built: {built or "none"})')
    if dtype in _no_demolish_types():
        raise ValueError(f'{dtype} has can_demolish = no in common/districts: the planet view shows no demolish button for it')
    ctrl = P.get('controller')
    if ctrl is not None and str(ctrl) != str(P.get('owner')):
        # TODO(RE): whether the UI offers the button on an occupied planet is unknown; refused until verified
        raise ValueError(f'planet {pid} is occupied (controller {ctrl}): demolishing there is refused until the UI rule is verified')
    r = ctx.pipe().demolish_district(pid, dtype, bool(dry_run))
    out = {'ok': bool(r.get('ok')) and bool(r.get('game_ok')), 'output': r.get('output') or r.get('error'), 'dry_run': bool(dry_run),
           'planet_id': pid, 'district_type': dtype, 'level_before': levels[dtype],
           'note': 'one level per call; the district entry stays at level 0 when the last level goes. Not verified: '
                   'whether the game keeps the last level of a district it protects (then level_after == level_before)'}
    if out['ok'] and not dry_run:
        after = _district_levels(ctx.snapshot(0), pid)[2].get(dtype, 0)
        out['level_after'] = after
        out['demolished'] = after < levels[dtype]
        if not out['demolished']:
            out['ok'] = False
            out['output'] = (f'the game took the command but {dtype} is still at level {after} on planet {pid}: nothing was '
                             'demolished (a district the game protects, or the command has not run yet - check get_planet)')
    return out


def _our_queue(s, planet_id):
    pid, planet, _colony = _our_planet(s, planet_id)
    if str(planet.get('owner')) != str(s.player_country_id()):
        raise ValueError(f'planet {pid} is not ours')
    return pid, s.build_queue_rows(planet, pid)


@action('queue_move', '【会改动游戏】Move an item inside a planet build queue - the same as the arrows on a queue row (the game '
        'validates). Give `to` (top | bottom | up | down) or `position` (1 = built first). Nothing is paid or refunded; '
        'progress already made on an item stays with it. See planet_queue for the item ids',
        params={'planet_id': 'our planet', 'item_id': 'queue item id (planet_queue / get_planet build_queue rows)',
                'to': 'top | bottom | up | down', 'position': 'target position, 1 = built first (instead of `to`)',
                'dry_run': 'validate only, default false'})
def _queue_move(ctx, planet_id, item_id, to=None, position=None, dry_run: bool = False) -> dict:
    s = ctx.snapshot(30)
    pid, rows = _our_queue(s, planet_id)
    plan = _queue_move_plan([r['item_id'] for r in rows], item_id, to, position)
    if plan.get('noop'):
        return {'ok': True, 'already_in_state': True, 'dry_run': bool(dry_run), 'planet_id': pid, 'item_id': str(item_id),
                'output': f"item {item_id} is already at position {plan['position']} of {len(rows)} - nothing sent"}
    r = ctx.pipe().request('queue_item', item_id=int(item_id), move=plan['move'], count=int(plan['count']), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run), 'planet_id': pid,
            'item_id': str(item_id), 'from_position': plan['from_position'], 'to_position': plan['to_position'],
            'sent': {'move': plan['move'], 'count': plan['count']}, 'expected_order': plan['expected_order'],
            'note': 'the order after the command is in `changes` (queue_order) when the game is paused; planet_queue shows it too'}


@action('queue_cancel', '【会改动游戏】Cancel one item of a planet build queue - the same as the X on a queue row (the game '
        'validates). What the game gives back shows as the stockpile lines in `changes` (paused game only); progress '
        'on the item is lost. See planet_queue for the item ids',
        params={'planet_id': 'our planet', 'item_id': 'queue item id (planet_queue / get_planet build_queue rows)',
                'dry_run': 'validate only, default false'})
def _queue_cancel(ctx, planet_id, item_id, dry_run: bool = False) -> dict:
    s = ctx.snapshot(30)
    pid, rows = _our_queue(s, planet_id)
    row = next((r for r in rows if r['item_id'] == str(item_id)), None)
    if row is None:
        raise ValueError(f"item {item_id} is not in the queue of planet {pid} (queue: {[r['item_id'] for r in rows]})")
    r = ctx.pipe().request('queue_item', item_id=int(item_id), move='remove', dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run), 'planet_id': pid,
            'item_id': str(item_id),
            'cancelled': {k: row.get(k) for k in ('position', 'kind', 'key', 'name', 'zone', 'progress', 'cost')},
            'note': '`cost` is what was paid when the item was queued; the refund is the stockpile change in `changes` '
                    '(only measured while the game is paused)'}
