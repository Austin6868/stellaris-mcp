"""可热加载的"操作注册表"：新增能力写在这里，经固定的 MCP 工具 list_actions / run_action 暴露。

为什么：桌面应用不理会 tools/list_changed（2026-11-29 实测），已开着的会话要拿到新工具只能由用户关开一次 MCP 开关。
把新能力放进这个注册表，工具清单本身就不用变；本模块会被 server.py 的 _guard 按修改时间自动热加载。

写法：
    @action('名字', '一句话说明（给大臣看）', params={'参数名': '说明'})
    def _impl(ctx, **params) -> dict: ...
ctx 提供：ctx.snapshot(max_age_s=None) 取快照、ctx.pipe() 取管道客户端、ctx.console 控制台执行器、ctx.config。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class Action:
    name: str
    description: str
    params: dict[str, str] = field(default_factory=dict)
    fn: Callable[..., Any] | None = None


REGISTRY: dict[str, Action] = {}


def action(name: str, description: str, params: dict[str, str] | None = None):
    def deco(fn):
        REGISTRY[name] = Action(name, description, params or {}, fn)
        return fn
    return deco


# ---------------- 示例 / 已有能力的别名 ----------------

@action('ping_bridge', '检查注入 DLL 的管道是否在线（返回 DLL 版本和主线程 ID）')
def _ping(ctx) -> dict:
    return ctx.pipe().ping()


@action('events_since', '自上次查询以来的新事件弹窗 / 新消息（带游标，轮询时用它，只返回新东西）',
        params={'cursor': '上次返回的 next_cursor；第一次不传，返回当前全部', 'max_age_s': '快照最大陈旧秒数，默认 0（现导出）'})
def _events_since(ctx, cursor: str | None = None, max_age_s: float = 0) -> dict:
    """游标是无状态的字符串："<日期>|<已见过的键,…>"。同一日期内靠键去重，跨日期靠日期比较。
    键：弹窗 = "p:<popup_id>:<event>"，消息 = "m:<type>:<event_popup_id>:<text 前 40 字>"。"""
    from .gamestate import date_key
    s = ctx.snapshot(max_age_s)
    ev = s.events()
    since_date, seen = '0.01.01', set()
    if cursor and '|' in cursor:
        since_date, keys = cursor.split('|', 1)
        seen = {k for k in keys.split(',') if k}

    def is_new(date, key):
        dk, sk = date_key(date), date_key(since_date)
        return dk > sk or (dk == sk and key not in seen)

    new_popups = [p for p in ev['open_popups']
                  if is_new(p['fired_on'], f"p:{p['popup_id']}:{p['event']}")]
    new_msgs = [m for m in ev['messages']
                if is_new(m['date'], f"m:{m['type']}:{m['event_popup_id']}:{(m['text'] or '')[:40]}")]
    # 下一个游标：取本次看到的最新日期，记下该日期的所有键
    all_items = [(p['fired_on'], f"p:{p['popup_id']}:{p['event']}") for p in ev['open_popups']] + \
                [(m['date'], f"m:{m['type']}:{m['event_popup_id']}:{(m['text'] or '')[:40]}") for m in ev['messages']]
    latest = max([d for d, _ in all_items] + [since_date], key=date_key)
    keys = {k for d, k in all_items if date_key(d) == date_key(latest)}
    if date_key(latest) == date_key(since_date):
        keys |= seen
    return {'snapshot_date': s.date, 'new_popups': new_popups, 'new_messages': new_msgs,
            'still_open_popups': len(ev['open_popups']),
            'next_cursor': f"{latest}|{','.join(sorted(k.replace(',', ';') for k in keys))}"}


@action('check_outpost', '修前哨前的预检：为什么能 / 不能修（船型、归属、勘测、已有基地、资源）',
        params={'fleet_id': '建造船舰队 ID', 'system_id': '目标星系 ID'})
def _check_outpost(ctx, fleet_id: str, system_id: str) -> dict:
    return ctx.snapshot().outpost_precheck(str(fleet_id), str(system_id))


@action('fleet_orders', '我方所有舰队（含空间站）当前在执行什么指令', params={'include_stations': '是否包含空间站，默认 false'})
def _fleet_orders(ctx, include_stations: bool = False) -> dict:
    s = ctx.snapshot()
    return {'snapshot_date': s.date,
            'fleets': [{k: f[k] for k in ('fleet_id', 'name', 'class', 'order', 'sub_order', 'heading_to')}
                       for f in s.fleets_of(s.player_country_id(), include_stations=bool(include_stations))]}


# ---------------- 事件弹窗：列出 / 替皇帝选选项（DLL 读游戏内存 + 调游戏自己的"点选项"函数） ----------------

def _popup_view(p: dict) -> dict:
    from . import events_db
    d = None
    try:
        d = events_db.get(p['key']) if p.get('key') else None
    except Exception:  # noqa: BLE001
        d = None
    texts = [o.get('text') for o in d['options']] if d and len(d.get('options', [])) == p['n_options'] else []
    shown = p.get('shown_options')
    prefix = f"{p['key']}.option."
    opts = []
    for i, k in enumerate(p.get('option_keys', [])):
        opts.append({'index': i, 'key': k[len(prefix):] if k.startswith(prefix) else k,
                     'text': texts[i] if i < len(texts) else None,
                     'shown': (i in shown) if isinstance(shown, list) else None})
    return {'player_event_id': p['player_event_id'], 'event': p['key'],
            'title': d.get('title') if d else None, 'kind': d.get('kind') if d else None,
            'shown_known': isinstance(shown, list),
            'options': [o for o in opts if o['shown']] if isinstance(shown, list) else opts}


@action('list_popups', '当前开着的事件弹窗（直接读游戏内存，不导出存档，只读）。每个选项带 index（answer_event 用）、内部名、文本；'
        'shown_known=true 时只列游戏界面实际显示的选项，false 时列全部（含各思潮变体，界面只显示其中一部分）')
def _list_popups(ctx) -> dict:
    r = ctx.pipe().list_popups()
    if not r.get('ok'):
        raise RuntimeError(r.get('error') or r)
    return {'popups': [_popup_view(p) for p in r.get('popups', [])]}


@action('answer_event', '【会改动游戏，须皇帝在本会话批准】替皇帝点事件弹窗的选项——调用游戏自己的"点选项"函数，和在界面上点按钮完全一样'
        '（游戏照常校验、弹窗随之关闭）。默认只允许选界面实际显示的选项；弹窗是在本核心加载前就开着的（shown_known=false），'
        '须先由皇帝确认界面上显示的是哪个选项，再传 force=true。',
        params={'player_event_id': 'list_popups 返回的 player_event_id',
                'option': '选项 index（整数），或选项内部名 / 文本里的一段（必须唯一匹配）',
                'force': '跳过"界面是否显示"检查（游戏自己的校验照样生效），默认 false'})
def _answer_event(ctx, player_event_id: int, option, force: bool = False) -> dict:
    pipe = ctx.pipe()
    pops = {p['player_event_id']: p for p in pipe.list_popups().get('popups', [])}
    pid = int(player_event_id)
    if pid not in pops:
        raise ValueError(f'没有开着的弹窗 player_event_id={pid}（当前：{sorted(pops)}）')
    view = _popup_view(pops[pid])
    all_opts = _popup_view({**pops[pid], 'shown_options': None})['options']
    if isinstance(option, int) or (isinstance(option, str) and option.strip().lstrip('-').isdigit()):
        idx = int(option)
    else:
        q = str(option).strip().lower()
        hits = [o for o in all_opts if q in (o['key'] or '').lower() or q in (o['text'] or '').lower()]
        if view['shown_known']:
            hits = [o for o in hits if o['shown']] or hits
        if len(hits) != 1:
            raise ValueError(f'选项 "{option}" 匹配到 {len(hits)} 个：{[(o["index"], o["key"]) for o in hits]}；请用 index')
        idx = hits[0]['index']
    r = pipe.answer_event(pid, idx, force=bool(force))
    chosen = next((o for o in all_opts if o['index'] == idx), None)
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'event': view['event'], 'option': chosen}


# ---------------- 传统：查询 / 采纳（命令层，和界面点"采纳"一样：游戏检查 + 扣凝聚力） ----------------

def _tradition_categories(game_dir) -> list[dict]:
    """读游戏定义 common/tradition_categories/*.txt：类别 → 采纳项 / 完成奖励 / 单项列表（按文件顺序）。"""
    from .clausewitz import parse_bytes
    out = []
    for f in sorted((game_dir / 'common' / 'tradition_categories').glob('*.txt')):
        try:
            d = parse_bytes(f.read_bytes())
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(d, dict):
            continue
        for key, body in d.items():
            if not isinstance(body, dict) or 'adoption_bonus' not in body:
                continue
            trs = body.get('traditions')
            trs = list(trs) if isinstance(trs, (list, tuple)) else ([trs] if isinstance(trs, str) else [])
            out.append({'category': key, 'adopt': body.get('adoption_bonus'), 'finish': body.get('finish_bonus'),
                        'traditions': [t for t in trs if isinstance(t, str)]})
    return out


def _tr_name(key: str | None) -> str | None:
    from .events_db import _loc
    return _loc(key) if key else None


@action('get_traditions', '传统概况（只读）：当前凝聚力、已采纳的传统树和单项、现在能采纳的（游戏自己判断，含是否付得起）。'
        'next_tradition_cost = 下一项的花费（同一时刻所有传统相同；unity 为游戏内存里的实时值）',
        params={'max_age_s': '快照最大陈旧秒数，默认 0（现导出）', 'all': '是否列出所有类别（含不能采纳的），默认 false'})
def _get_traditions(ctx, max_age_s: float = 0, all: bool = False) -> dict:  # noqa: A002
    s = ctx.snapshot(max_age_s)
    _, c = s.country(None)
    adopted = c.get('traditions')
    adopted = list(adopted) if isinstance(adopted, (list, tuple)) else ([adopted] if isinstance(adopted, str) else [])
    res = c.get('modules', {}).get('standard_economy_module', {}).get('resources', {})
    cats = _tradition_categories(ctx.config.GAME_DIR)
    candidates = []
    for cat in cats:
        if cat['adopt'] in adopted:
            candidates += [t for t in cat['traditions'] if t not in adopted]
        else:
            candidates.append(cat['adopt'])
    can = ctx.pipe().can_adopt_traditions(candidates).get('results', {}) if candidates else {}
    trees, available = [], []
    for cat in cats:
        in_tree = cat['adopt'] in adopted
        if in_tree:
            done = [t for t in cat['traditions'] if t in adopted]
            nxt = [{'key': t, 'name': _tr_name(t), 'can_adopt': can.get(t, {}).get('can')}
                   for t in cat['traditions'] if t not in adopted]
            trees.append({'category': cat['category'], 'name': _tr_name(cat['category']),
                          'adopted': [{'key': t, 'name': _tr_name(t)} for t in done],
                          'remaining': nxt, 'finished': cat['finish'] in adopted})
            available += [x for x in nxt if x['can_adopt']]
        else:
            r = can.get(cat['adopt'], {})
            if r.get('can') or all:
                available.append({'key': cat['adopt'], 'name': _tr_name(cat['category']), 'kind': 'adopt_tree',
                                  'can_adopt': r.get('can'), 'reason': None if r.get('can') else r.get('reason')})
    try:
        cost = ctx.pipe().tradition_cost().get('cost', {})
    except Exception:  # noqa: BLE001 —— 读花费失败不影响其余信息
        cost = {}
    unity_now = cost.get('unity', {}).get('have')
    return {'date': s.date if hasattr(s, 'date') else None,
            'unity': unity_now if unity_now is not None else float(res.get('unity', 0) or 0),
            'next_tradition_cost': {k: v.get('cost') for k, v in cost.items()},
            'adopted_trees': trees, 'available_now': available,
            'note': '采纳整棵树 = adopt_tradition 传 tree 的 key（tr_xxx_adopt）；树里单项传各自的 key。'}


@action('adopt_tradition', '【会改动游戏，须皇帝在本会话批准】采纳传统——和界面点"采纳"完全一样（游戏检查、扣凝聚力）。'
        'tradition = tr_xxx_adopt（采纳整棵树）或树里单项（如 tr_discovery_to_boldly_go）；dry_run=true 只问能不能采纳',
        params={'tradition': '传统内部名（get_traditions 里的 key）', 'dry_run': '只检查不执行，默认 false'})
def _adopt_tradition(ctx, tradition: str, dry_run: bool = False) -> dict:
    r = ctx.pipe().adopt_tradition(str(tradition).strip(), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'tradition': tradition,
            'name': _tr_name(str(tradition).strip()), 'dry_run': bool(dry_run)}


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


def _classify_build(msg: str) -> str:
    if msg.startswith('game accepts'):
        return 'ok'
    if msg.startswith('not enough resources'):
        return 'unaffordable'
    return 'not_allowed'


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


@action('list_build_options', '某颗星球现在能建什么（只读，游戏自己校验）：区划、每个区划里能建的建筑，带花费；'
        'status = ok（可以建）/ unaffordable（游戏认可但付不起，给出差额）。默认首都',
        params={'planet_id': '星球 ID，默认首都', 'max_age_s': '快照最大陈旧秒数，默认 60',
                'include_unaffordable': '是否列出付不起的，默认 true'})
def _list_build_options(ctx, planet_id=None, max_age_s: float = 60, include_unaffordable: bool = True) -> dict:
    s = ctx.snapshot(max_age_s)
    pid, planet, colony = _our_planet(s, planet_id)
    pipe = ctx.pipe()
    gd = ctx.config.GAME_DIR / 'common'
    keep = ('ok', 'unaffordable') if include_unaffordable else ('ok',)
    dsec = s.gs.section('districts')
    dids = colony.get('districts') or []
    dids = dids if isinstance(dids, (list, tuple)) else [dids]
    # 区划只列这颗星球已有的区划行（4.x 每颗星球的区划行固定）。TODO(RE)：游戏的校验先查花费，没确认它是否检查
    # "这颗星球能不能有这种区划"，所以不拿全部 147 种去试。
    own_types = sorted({dsec[str(d)].get('type') for d in dids if isinstance(dsec.get(str(d)), dict)} - {None})
    dres = pipe.build_dry_batch('district', own_types, planet_id=pid).get('results', {}) if own_types else {}
    districts = [{'type': k, 'status': _classify_build(v['msg']), 'detail': v['msg']}
                 for k, v in dres.items() if _classify_build(v['msg']) in keep]
    bkeys = _top_keys(gd / 'buildings')
    buildings = []
    for did in dids:
        dd = dsec.get(str(did))
        dtype = dd.get('type') if isinstance(dd, dict) else None
        bres = pipe.build_dry_batch('building', bkeys, planet_id=pid, zone_id=int(did)).get('results', {})
        for k, v in bres.items():
            st = _classify_build(v['msg'])
            if st in keep:
                buildings.append({'district_id': int(did), 'district_type': dtype, 'building': k, 'status': st,
                                  'detail': v['msg']})
    return {'planet_id': pid, 'planet': planet.get('name'), 'districts': districts, 'buildings': buildings,
            'note': '下单：run_action build {kind:"district", planet_id, type} 或 {kind:"building", planet_id, district_id, type}'}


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
        'kind=district：{planet_id, type}；kind=building：{planet_id, district_id, type}；kind=ship：{starbase_id, design_id}。'
        'dry_run=true 只校验并返回花费',
        params={'kind': 'district / building / ship', 'planet_id': '星球 ID', 'district_id': '建筑所在区划 ID',
                'type': '区划 / 建筑类型名（list_build_options 里的）', 'starbase_id': '恒星基地 ID', 'design_id': '舰船设计 ID',
                'dry_run': '只校验，默认 false'})
def _build(ctx, kind: str, planet_id=None, district_id=None, type=None, starbase_id=None,  # noqa: A002
           design_id=None, dry_run: bool = False) -> dict:
    pipe = ctx.pipe()
    if kind == 'district':
        s = ctx.snapshot(300)
        _, _, colony = _our_planet(s, int(planet_id))
        dsec = s.gs.section('districts')
        dids = colony.get('districts') or []
        dids = dids if isinstance(dids, (list, tuple)) else [dids]
        own = {dsec[str(d)].get('type') for d in dids if isinstance(dsec.get(str(d)), dict)}
        if str(type) not in own:
            raise ValueError(f'这颗星球没有 {type} 区划行（只能建：{sorted(own - {None})}）')
        r = pipe.build_district(int(planet_id), str(type), dry_run=bool(dry_run))
    elif kind == 'building':
        r = pipe.build_building(int(planet_id), int(district_id), str(type), dry_run=bool(dry_run))
    elif kind == 'ship':
        r = pipe.build_ship(0 if starbase_id is None else int(starbase_id), int(design_id), dry_run=bool(dry_run))
    else:
        raise ValueError('kind 只能是 district / building / ship')
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}


# ---------------- 市场（命令层，和市场界面点 +100 / -100 一样：花 / 得贸易值，价格随买卖浮动） ----------------

@action('market', '【dry_run=false 时会改动游戏，须皇帝在本会话批准】在内部市场买卖资源，货币是贸易值（trade）。'
        'lots = 手数：矿物 / 食物 / 能量 / 消费品每手 100，合金每手 25。dry_run=true 只问游戏能不能成交（不花钱）。'
        '返回 trade_cost / trade_gain（含 30% 手续费，卖出实得可能向下取整）和 trade_per_unit；价格随每次买卖浮动',
        params={'resource': 'minerals / food / energy / alloys / consumer_goods …', 'lots': '手数（1～1000）',
                'side': 'buy 或 sell', 'dry_run': '只检查，默认 false'})
def _market(ctx, resource: str, lots, side: str = 'buy', dry_run: bool = False) -> dict:
    side = str(side).lower()
    if side not in ('buy', 'sell'):
        raise ValueError('side 只能是 buy / sell')
    import re
    r = ctx.pipe().market_trade(str(resource), int(lots), sell=(side == 'sell'), dry_run=bool(dry_run))
    out = r.get('output') or ''
    res = {'ok': bool(r.get('game_ok')), 'output': out, 'dry_run': bool(dry_run)}
    m = re.search(r'\((\d+) units\)', out)
    if m:
        res['units'] = int(m.group(1))
    m = re.search(r'(cost|gain) ([0-9.]+) trade', out)
    if m:
        res['trade_' + m.group(1)] = float(m.group(2))  # 含 30% 市场手续费；卖出实得可能向下取整
    m = re.search(r'\(([0-9.]+) per unit', out)
    if m:
        res['trade_per_unit'] = float(m.group(1))
    return res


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


def _planet_label(p: dict) -> str:
    from .localisation import render
    try:
        return render(p.get('name'))
    except Exception:  # noqa: BLE001
        return str(p.get('name'))


@action('list_colony_targets', '现在能殖民的星球（只读，游戏校验 + 界面把关）：已勘测、本国能殖民、不在扩张计划里、可达。'
        '用创始物种和本国殖民船设计逐个 dry-run。宜居度游戏界面里有，这里暂未读出（TODO）',
        params={'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_colony_targets(ctx, max_age_s: float = 60) -> dict:
    s = ctx.snapshot(max_age_s)
    _, c = s.country(None)
    species = int(c.get('founder_species_ref') or 0)
    designs = _colonizer_designs(s)
    if not designs:
        return {'targets': [], 'note': '本国没有殖民船设计'}
    planets = s.gs.section('planets')['planet']
    cands = [pid for pid, p in planets.items() if isinstance(p, dict) and str(p.get('planet_class', '')).startswith('pc_')
             and p.get('owner') is None and p.get('colony') is None]
    res = ctx.pipe().build_dry_batch('colonize', cands, species_id=species, design_id=designs[0], starbase_id=0).get('results', {})
    out = []
    for pid in cands:
        if (res.get(str(pid)) or {}).get('ok'):
            p = planets[pid]
            out.append({'planet_id': int(pid), 'name': _planet_label(p), 'planet_class': p.get('planet_class'),
                        'size': p.get('planet_size')})
    return {'species_id': species, 'colony_ship_design': designs[0], 'targets': out,
            'note': '下令：run_action colonize {planet_id}（默认创始物种、本国殖民船设计、恒星基地 0，规划方向自动）'}


@action('colonize', '【会改动游戏，须皇帝在本会话批准】殖民——和扩张规划界面点 Colonize 一样：在恒星基地船坞排一艘殖民船'
        '（扣 150 食物 + 150 消费品 + 150 合金），造好后自动飞去殖民。dry_run=true 只校验',
        params={'planet_id': '目标星球 ID（list_colony_targets 里的）', 'designation': '规划方向（col_mining / col_city / … ，默认自动）',
                'starbase_id': '造殖民船的恒星基地，默认 0', 'species_id': '殖民物种 ID，默认创始物种',
                'design_id': '殖民船设计 ID，默认本国 colonizer 设计', 'dry_run': '只校验，默认 false'})
def _colonize(ctx, planet_id, designation: str = '', starbase_id=0, species_id=None, design_id=None,
              dry_run: bool = False) -> dict:
    s = ctx.snapshot(300)
    _, c = s.country(None)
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
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}
