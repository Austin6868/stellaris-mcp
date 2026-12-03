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
    raw: Callable[..., Any] | None = None  # arg check only, no before/after save comparison (used by batch)


REGISTRY: dict[str, Action] = {}


def action(name: str, description: str, params: dict[str, str] | None = None):
    def deco(fn):
        f = fn
        # 会改动游戏的操作（说明里带"会改动游戏"）：实投时前后各取一次存档，对比关键事实，返回 confirmed + changes。
        # 起因（2026-12-01 第 4 局复盘）：build_outpost 吞掉 dry_run 真下了令、换建报失败其实成功、驱逐舰单因涨价执行失败没人发现——
        # 光看 output 不可靠。生命周期操作（读档 / 新局 / 回主菜单）不包。
        if '会改动游戏' in description and name not in ('exit_to_menu', 'new_game', 'load_game'):
            f = _with_confirmation(fn, name)
        f = _with_arg_check(fn, f, name)
        REGISTRY[name] = Action(name, description, params or {}, f, _with_arg_check(fn, fn, name))
        return fn
    return deco


def _with_arg_check(orig, f, name):
    """未知参数 / 缺必填参数 → ValueError（服务端 _guard 会把 ValueError 原文转给模型）。
    起因（2026-12-02 大臣）：run_action growth_levers {planet_id: 3} 只报 "Error executing tool run_action"——TypeError 的原文被 mcp 藏掉了。"""
    import functools
    import inspect
    sig = inspect.signature(orig)
    names = [p for p in sig.parameters if p != 'ctx']

    @functools.wraps(orig)
    def w(ctx, *a, **kw):
        bad = [k for k in kw if k not in sig.parameters or k == 'ctx']
        if bad:
            raise ValueError(f'{name} 不认识参数 {bad}；可用参数：{names}')
        try:
            sig.bind(ctx, *a, **kw)
        except TypeError as e:
            raise ValueError(f'{name} 参数不对：{e}；可用参数：{names}') from None
        return f(ctx, *a, **kw)
    return w


def _facts(s) -> dict:
    """写操作前后对比用的关键事实（我方）：库存、建造队列、舰队指令、领袖岗位、法令、政策、传统 / 天赋、谍报行动、局势做法、
    物种公民身份、协定、战争目标、宣称、巨构、研究队列。每项都是可比较的扁平 dict / set。"""
    from collections import Counter
    me = str(s.player_country_id())
    _, c = s.country(me)
    out = {}
    try:
        out['stockpile'] = {k: round(float(v), 1) for k, v in (s.empire_summary(me).get('stockpile') or {}).items()}
    except Exception:  # noqa: BLE001
        out['stockpile'] = {}
    q = Counter()
    for it in ((s._section('construction').get('item_mgr') or {}).get('items') or {}).values():
        if not isinstance(it, dict) or str(it.get('paying_country')) not in (me, 'None') and it.get('paying_country') is not None:
            continue
        for k, v in it.items():
            if k.startswith('buildable_') and isinstance(v, dict):
                what = next((str(v[x]) for x in ('building', 'district', 'zone', 'starbase_module', 'starbase_building', 'army',
                                                 'ship_design', 'design', 'level') if v.get(x) is not None), '')
                where = next((str(v[x]) for x in ('planet', 'starbase', 'colony') if v.get(x) is not None), '')
                q[f'{k}:{what}@{where}'] += 1
    out['queue'] = dict(q)
    fl = {}
    fsec = s._section('fleet') or {}
    for f in s.fleets_of(me, include_stations=False, _skip_fog=True):
        raw = fsec.get(str(f['fleet_id'])) or {}
        stance = raw.get('fleet_stance') or 'passive'  # 存档省略默认值
        # 排队的后续指令在 fleet.order（按住 Shift 追加的），当前指令里看不到；order_id 每下一单 +1（2026-12-01 大臣报追加建站被误判未确认）
        queued = sum(len(_as_list_any(v)) for v in (raw.get('order') or {}).values()) if isinstance(raw.get('order'), dict) else 0
        fl[str(f['fleet_id'])] = (f"{f.get('order')}/{f.get('sub_order')}->{f.get('heading_to')} [{stance}] "
                                  f"queued={queued} order_id={raw.get('order_id')}")
    out['fleets'] = fl
    out['leaders'] = {}
    for lid, l in (s._section('leaders') or {}).items():
        if isinstance(l, dict) and str(l.get('country')) == me:
            loc = l.get('location') if isinstance(l.get('location'), dict) else {}
            out['leaders'][str(lid)] = f"{loc.get('assignment') or loc.get('type')}:{loc.get('id')}"
    out['edicts'] = sorted(str(e.get('edict')) for e in _as_list_any(c.get('edicts')) if isinstance(e, dict))
    out['policies'] = {str(p.get('policy')): str(p.get('selected')) for p in _as_list_any(c.get('active_policies')) if isinstance(p, dict)}
    out['traditions'] = sorted(_as_list_any(c.get('traditions')))
    out['perks'] = sorted(_as_list_any(c.get('ascension_perks')))
    out['research_queue'] = {k: str(v) for k, v in (c.get('tech_status') or {}).items() if str(k).endswith('_queue')}
    out['operations'] = sorted(f"{k}:{v.get('type')}" for k, v in ((s._section('espionage_operations') or {}).get('operations') or {}).items()
                               if isinstance(v, dict) and str(v.get('spy_network')) in
                               {str(n) for n, x in (s._section('spy_networks') or {}).items() if isinstance(x, dict) and str(x.get('owner')) == me})
    out['situations'] = {str(k): str(v.get('approach')) for k, v in ((s._section('situations') or {}).get('situations') or {}).items()
                         if isinstance(v, dict) and str(v.get('country')) == me}
    rights = ((c.get('modules') or {}).get('standard_species_rights_module') or {})
    out['citizenship'] = {str(e.get('species_index')): str(e.get('citizenship')) for e in
                          [rights.get('primary'), rights.get('built_species'), rights.get('default')] + _as_list_any(rights.get('species_rights'))
                          if isinstance(e, dict)}
    pacts = {}
    for r in s._relations(me):
        keys = sorted(k for k in ('defensive_pact', 'research_agreement', 'commercial_pact', 'non_aggression_pledge', 'embassy',
                                  'migration_access', 'guarantee', 'alliance', 'closed_borders') if r.get(k) not in (None, 'no'))
        if keys:
            pacts[str(r.get('country'))] = ','.join(keys)
    out['pacts'] = pacts
    out['wars'] = {}
    for wid, w in (s._section('war') or {}).items():
        if not isinstance(w, dict):
            continue
        att = [str(x.get('country')) for x in _as_list_any(w.get('attackers')) if isinstance(x, dict)]
        dfn = [str(x.get('country')) for x in _as_list_any(w.get('defenders')) if isinstance(x, dict)]
        if me in att or me in dfn:
            out['wars'][str(wid)] = f"att={w.get('attacker_war_goal')} def={w.get('defender_war_goal')}"
    out['claims'] = sorted(str(sid) for sid, g in (s._section('galactic_object') or {}).items() if isinstance(g, dict)
                           and any(isinstance(x, dict) and str(x.get('owner')) == me for x in _as_list_any(g.get('claims'))))
    out['megastructures'] = sorted(str(x) for x in _as_list_any(c.get('owned_megastructures')))
    # 人口组规模（迁移 / 人口控制核对用；只在月结算时自然变化）
    _pg = s._section('pop_groups') or {}
    out['pops'] = {}
    _cols = s._section('colony') or {}
    _P = (s._section('planets') or {}).get('planet') or {}
    for _p in _P.values():
        if not isinstance(_p, dict) or str(_p.get('owner')) != me or _p.get('colony') is None:
            continue
        for _gid in _as_list_any((_cols.get(str(_p['colony'])) or {}).get('pop_groups')):
            _g = _pg.get(str(_gid)) or {}
            if _g.get('size') is not None:
                out['pops'][str(_gid)] = str(round(float(_g.get('size') or 0)))
    # 舰队模板（大臣 2211 报：加船后 confirmed=false，模板不在对比范围里）
    out['fleet_templates'] = {}
    for _tid in [str(x) for x in _as_list_any((c.get('fleet_template_manager') or {}).get('fleet_template'))]:
        _t = (s._section('fleet_template') or {}).get(_tid) or {}
        out['fleet_templates'][_tid] = ','.join(
            f"{((e.get('ship_design_implementation') or {}).get('design'))}"
            f"{'' if str((e.get('ship_design_implementation') or {}).get('upgrade')) in ('4294967295', 'None') else '>' + str((e.get('ship_design_implementation') or {}).get('upgrade'))}"
            f"x{e.get('count')}"
            for e in _as_list_any(_t.get('fleet_template_design')) if isinstance(e, dict))
    # 岗位上限（set_job_limit 核对用）：我方殖民地每个有上限的岗位 → workforce_limit / max_workforce
    _mycols = {str(p.get('colony')) for p in ((s._section('planets') or {}).get('planet') or {}).values()
               if isinstance(p, dict) and str(p.get('owner')) == me and p.get('colony') is not None}
    out['job_limits'] = {str(jid): f"{j.get('workforce_limit')}/{j.get('max_workforce')}"
                         for jid, j in (s._section('pop_jobs') or {}).items()
                         if isinstance(j, dict) and str(j.get('planet')) in _mycols and str(j.get('max_workforce')) not in ('-1', 'None')}
    out['monthly_trades'] = sorted(
        f"{(t.get('trade_data') or {}).get('trade_type')}:{(t.get('trade_data') or {}).get('resource')}:{t.get('amount')}@{t.get('price')}#{t.get('id')}"
        for t in _as_list_any((s._section('market') or {}).get('monthly_trades'))
        if isinstance(t, dict) and str((t.get('trade_data') or {}).get('country')) == me)
    cols = s._section('colony') or {}
    out['ascension'] = {str(pid): str((cols.get(str(p.get('colony'))) or {}).get('ascension_tier'))
                        for pid, p in ((s._section('planets') or {}).get('planet') or {}).items()
                        if isinstance(p, dict) and str(p.get('owner')) == me and p.get('colony') is not None}
    return out


def _diff_facts(a: dict, b: dict) -> list[str]:
    ch = []
    for key in sorted(set(a) | set(b)):
        x, y = a.get(key), b.get(key)
        if x == y:
            continue
        if key == 'stockpile':
            for r in sorted(set(x or {}) | set(y or {})):
                d = (y or {}).get(r, 0) - (x or {}).get(r, 0)
                if abs(d) >= 0.05:
                    ch.append(f'stockpile {r} {d:+.1f}')
        elif isinstance(x, dict) or isinstance(y, dict):
            x, y = x or {}, y or {}
            for k in sorted(set(x) | set(y)):
                if x.get(k) != y.get(k):
                    ch.append(f'{key} {k}: {x.get(k)} -> {y.get(k)}')
        else:
            xs, ys = set(x or []), set(y or [])
            ch += [f'{key} +{v}' for v in sorted(ys - xs)] + [f'{key} -{v}' for v in sorted(xs - ys)]
    return ch


def _with_confirmation(fn, name):
    import functools

    @functools.wraps(fn)
    def run(ctx, *args, **kwargs):
        if kwargs.get('dry_run') or kwargs.get('list'):
            return fn(ctx, *args, **kwargs)
        try:
            before = _facts(ctx.snapshot(0))
        except Exception:  # noqa: BLE001
            before = None
        res = fn(ctx, *args, **kwargs)
        if not isinstance(res, dict) or before is None:
            return res
        import time
        changes = []
        for i in range(3):  # 命令在下一帧执行；【已验证 2026-12-01】暂停时也执行（舰队姿态改了、日期没动）
            if i:
                time.sleep(0.5)
            try:
                changes = _diff_facts(before, _facts(ctx.snapshot(0)))
            except Exception as e:  # noqa: BLE001
                changes = [f'(对比失败：{type(e).__name__}: {e})']
                break
            if changes:
                break
        res['changes'] = changes
        res['confirmed'] = bool(changes)
        already = res.pop('already_in_state', False)
        if not changes and already:
            res['confirmed'] = True
            res['note'] = '本来就是这个状态，存档没有变化是正常的'
            return res
        ok = res.get('ok')
        if ok is None and isinstance(res.get('results'), list):
            ok = all(bool(r.get('ok')) for r in res['results'] if isinstance(r, dict))
        if ok and not changes:
            res['warning'] = ('游戏接收了命令，但存档里看不到任何变化（库存 / 队列 / 舰队指令 / 领袖 / 法令 / 政策 / 协定等都没变）。'
                              '可能执行时被游戏拒了（如涨价后付不起），也可能这类变化不在对比范围内——用相关只读工具核对，别直接重下')
        elif ok is False and changes:
            res['warning'] = '工具报失败，但存档里有变化（见 changes）——多半其实成功了，别重下，先核对'
        return res
    return run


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
    out = ctx.snapshot().outpost_precheck(str(fleet_id), str(system_id))
    # 存档推断之外再让游戏自己校验一次（dry_run，不下令）：能查出"没有路线"（关闭的边境等）、"已经在执行"之类存档看不出的情况
    r = ctx.pipe().build_outpost(int(fleet_id), int(system_id), dry_run=True)
    out['game_check'] = {'ok': bool(r.get('game_ok')), 'output': r.get('output')}
    if not r.get('game_ok'):
        out['likely_ok'] = False
    return out


@action('outpost', '【dry_run=false 时会改动游戏】修前哨（同 MCP 工具 build_outpost，但带 dry_run，且未知参数直接报错）。'
        'append=true = 按住 Shift 追加到这艘船的指令队列（一艘建造船连排几个前哨；影响力在轮到那一单时才扣）',
        params={'fleet_id': '建造船舰队 ID', 'system_id': '目标星系 ID', 'append': '追加到指令队列（Shift），默认 false = 替换当前指令',
                'dry_run': '只让游戏校验，默认 false'})
def _outpost(ctx, fleet_id, system_id, append: bool = False, dry_run: bool = False) -> dict:
    if append:
        # 同一条前哨命令（0x259add0），走通用的 fleet_target_order：目标 {3, -1, 星系}、种类 0x0a、+0x3d 追加
        # 【已验证 dry-run 2212】和 build_outpost 对同样的目标给出逐字相同的游戏原因（"already performing"、"not fully surveyed. Lacking …"）
        r = ctx.pipe().request('fleet_target_order', order='build', fleet_id=int(fleet_id), target_type=3, target_id=-1,
                               system_id=int(system_id), kind=0x0a, append=True, dry_run=bool(dry_run))
    else:
        r = ctx.pipe().build_outpost(int(fleet_id), int(system_id), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'append': bool(append), 'dry_run': bool(dry_run)}


@action('fleet_orders', '我方所有舰队（含空间站）当前在执行什么指令；带领袖。科学船没有科学家时标 warning（不会勘测 / 自动化不动）',
        params={'include_stations': '是否包含空间站，默认 false'})
def _fleet_orders(ctx, include_stations: bool = False) -> dict:
    s = ctx.snapshot()
    me = s.player_country_id()
    fleets_sec = s._section('fleet')
    # 领袖岗位：location {type: ship, id: 船 ID}（指挥官挂旗舰、科学家挂科学船）
    by_ship = {}
    for lid, l in (s._section('leaders') or {}).items():
        loc = l.get('location') if isinstance(l, dict) else None
        if isinstance(loc, dict) and loc.get('type') == 'ship' and str(l.get('country')) == str(me):
            by_ship[str(loc.get('id'))] = (int(lid), l.get('class'))
    out = []
    for f in s.fleets_of(me, include_stations=bool(include_stations)):
        row = {k: f[k] for k in ('fleet_id', 'name', 'class', 'order', 'sub_order', 'heading_to')}
        ships = (fleets_sec.get(str(f['fleet_id'])) or {}).get('ships') or []
        ships = ships if isinstance(ships, (list, tuple)) else [ships]
        lead = next((by_ship[str(x)] for x in ships if str(x) in by_ship), None)
        row['leader_id'] = lead[0] if lead else None
        if f['class'] == 'shipclass_science_ship' and not lead:
            row['warning'] = '没有科学家：不会勘测，自动化也不动。list_leaders 找科学家 → assign_leader'
        elif f['class'] == 'shipclass_military' and not lead:
            row['warning'] = '没有指挥官（不影响行动，只是少了加成）'
        out.append(row)
    return {'snapshot_date': s.date, 'fleets': out}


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
    # 全部区划类型交给游戏校验。【已验证 2026-11-30】付得起时游戏会拒掉这颗星球不能有的区划（147 种里拒 123 种，新殖民地
    # 放行 城市 / 农业 / 发电 / 采矿）；但校验先查花费，付不起的（多是 1000 矿物的特殊区划）分不清能不能建——
    # 这类只在"星球已有这一行"或属于标准区划时列出。
    own_types = {dsec[str(d)].get('type') for d in dids if isinstance(dsec.get(str(d)), dict)} - {None}
    all_types = _top_keys(gd / 'districts')
    dres = pipe.build_dry_batch('district', all_types, planet_id=pid).get('results', {})
    districts = []
    for k, v in dres.items():
        st = _classify_build(v['msg'])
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
    for d in layout:
        for sl in d['slots']:
            zid = (zsec.get(str(sl['slot_id'])) or {}).get('zone')
            if zid is None or not sl['zone_type']:
                continue
            bres = pipe.build_dry_batch('building', bkeys, planet_id=pid, zone_id=int(zid)).get('results', {})
            for k, v in bres.items():
                st = _classify_build(v['msg'])
                if st in keep:
                    buildings.append({'zone_id': int(zid), 'zone_type': sl['zone_type'], 'district_id': d['district_id'],
                                      'district_type': d['district_type'], 'building': k, 'status': st, 'detail': v['msg']})
    return {'planet_id': pid, 'planet': planet.get('name'), 'districts': districts, 'buildings': buildings,
            'note': '下单：run_action build {kind:"district", planet_id, type} 或 {kind:"building", planet_id, zone_id, type}（zone_id 用这里列出的）。'
                    '没有区域的区划放不了建筑：先 build_zone。status=district_cap：殖民地区划总数到顶，付得起也建不了'}


def _designs_of(s) -> list[tuple[int, str]]:
    """本国当前舰船设计 [(设计 ID, ship_size)]，按存档顺序（新的在后）。科技升级后游戏会换掉自动设计、旧 ID 失效。"""
    _, c = s.country(None)
    ids = (c.get('ship_design_collection') or {}).get('ship_design') or []
    ids = ids if isinstance(ids, (list, tuple)) else [ids]
    sd = s.gs.section('ship_design')
    out = []
    for did in ids:
        d = sd.get(str(did))
        gs = d.get('growth_stages') if isinstance(d, dict) else None
        gs = gs[0] if isinstance(gs, list) and gs else (gs if isinstance(gs, dict) else {})
        out.append((int(did), gs.get('ship_size')))
    return out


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
                'dry_run': '只校验，默认 false'})
def _build(ctx, kind: str, planet_id=None, district_id=None, type=None, starbase_id=None,  # noqa: A002
           design_id=None, ship_size: str | None = None, dry_run: bool = False, zone_id=None, replace_building_id=None) -> dict:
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
            hit = next((b for b in _planet_buildings(ctx.snapshot(120), planet_id) if b['building_id'] == int(replace_building_id)), None)
            if hit is None:
                raise ValueError(f'建筑 {replace_building_id} 不在星球 {planet_id} 上（list_planet_buildings）')
            fl = _building_flags().get(str(hit['type']), {})
            if not fl.get('can_demolish', True) or fl.get('capital'):
                # 游戏的命令校验会放行（实测换 System Capital-Complex 也说接受），但界面不让拆 / 换这类建筑
                raise ValueError(f'{hit["type"]} 是首府 / 不可拆除建筑（can_demolish = no），界面不允许替换')
            if zid is not None and int(zid) != hit['zone_id']:
                raise ValueError(f'建筑 {replace_building_id} 在区域 {hit["zone_id"]}，不是 {zid}')
            zid, slot = hit['zone_id'], hit['position']
        if zid is None:
            raise ValueError('kind=building 要给 zone_id（list_build_options 里的）')
        snap = ctx.snapshot(120)
        _, layout = _planet_zone_layout(snap, planet_id)
        zsec = snap._section('zone_slots') or {}
        zones = {str((zsec.get(str(sl['slot_id'])) or {}).get('zone')): sl['zone_type'] for d in layout for sl in d['slots'] if sl['zone_type']}
        if str(int(zid)) not in zones:
            raise ValueError(f'区域 {zid} 不在星球 {planet_id} 上。本星球的区域：{zones}（区划 ID 不能当区域 ID 用；没有区域的区划先 build_zone）')
        r = pipe.build_building(int(planet_id), int(zid), str(type), dry_run=bool(dry_run), slot=slot)
    elif kind == 'ship':
        designs = _designs_of(ctx.snapshot(60))
        if design_id is None and ship_size:
            # 按舰船尺寸下单：取本国这一尺寸最新的设计（科技升级后自动设计会换 ID）
            ds = [d for d, sz in designs if sz == ship_size]
            if not ds:
                raise ValueError(f'本国没有 {ship_size} 的设计')
            design_id = ds[-1]
        elif design_id is not None and int(design_id) not in {d for d, _ in designs}:
            cur = {}
            for d, sz in designs:
                cur[sz] = d
            raise ValueError(f'设计 {design_id} 已不在本国设计里（科技升级后游戏会换掉自动设计）。现有：{cur}；也可以改传 ship_size')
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
    out = []
    for pid in pids:
        col = C.get(str(P[pid]['colony'])) or {}
        for bid in col.get('buildings_cache') or []:
            t = (B.get(str(bid)) or {}).get('type')
            for to in ups.get(t, []):
                r = pipe.request('upgrade_building', planet_id=int(pid), building_id=int(bid), type=to, dry_run=True)
                out.append({'planet_id': int(pid), 'planet': _planet_label(P[pid]), 'building_id': int(bid), 'from': t, 'to': to,
                            'ok': bool(r.get('game_ok')), 'detail': r.get('output')})
    return {'upgrades': out, 'note': '升级：run_action upgrade_building {planet_id, building_id, to}'}


@action('upgrade_building', '【会改动游戏】升级星球上的一座建筑——和界面点建筑上的"升级"一样（游戏校验，扣资源）',
        params={'planet_id': '我方星球 ID', 'building_id': '现有建筑 ID（list_building_upgrades 里的）', 'to': '升级后的建筑类型',
                'dry_run': '只校验，默认 false'})
def _upgrade_building(ctx, planet_id, building_id, to: str, dry_run: bool = False) -> dict:
    r = ctx.pipe().request('upgrade_building', planet_id=int(planet_id), building_id=int(building_id), type=str(to), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}


@action('list_zone_slots', '某颗我方星球的区划和区域槽（只读）：每个区划有哪些槽、槽里建了什么区域（zone，界面叫"专精"），'
        '空槽现在能建哪些区域（游戏逐个校验，带花费）。4.x 的工厂 / 铸造厂等建筑要建在对应区域里：先 build_zone，再在那个区划 build 建筑',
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
                opts = []
                for k in keys:
                    r = pipe.request('build_zone', planet_id=int(planet_id), district_id=d['district_id'], slot_id=sl['slot_id'],
                                     type=k, dry_run=True)
                    if r.get('game_ok'):
                        opts.append({'zone': k, 'name': loc.get(k), 'detail': r.get('output')})
                    elif 'already has a queued construction' in (r.get('output') or ''):
                        sl['queued'] = True
                        break
                sl['can_build'] = opts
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
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}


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
        n = p.get('name')
        # 栖息地名字 {key: HABITAT_PLANET_NAME, variables: [{key: prev.solar_system.GetName, value: {key: NAME_Sol}}]}：
        # 本地化文本里的 [prev.solar_system.GetName] 不会被 render 展开，这里按变量值替换
        txt = render(n)
        if isinstance(n, dict):
            vs = n.get('variables') or []
            for v in (vs if isinstance(vs, list) else [vs]):
                if isinstance(v, dict) and v.get('key') and isinstance(v.get('value'), dict):
                    txt = txt.replace(f"[{v['key']}]", render(v['value']))
        return txt
    except Exception:  # noqa: BLE001
        return str(p.get('name'))


_CLIMATE_CACHE: dict = {}


def _planet_climates() -> dict:
    """读游戏定义 common/planet_classes/*.txt：星球类型 → climate（wet / dry / cold / …）。"""
    if _CLIMATE_CACHE:
        return _CLIMATE_CACHE
    from . import config
    from .clausewitz import parse_bytes
    for f in sorted((config.GAME_DIR / 'common' / 'planet_classes').glob('*.txt')):
        try:
            d = parse_bytes(f.read_bytes())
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


@action('list_colony_targets', '现在能殖民的星球（只读，游戏校验 + 界面把关）：已勘测、本国能殖民、不在扩张计划里、可达。'
        '按物种逐个 dry-run（默认创始物种；species=all 把我方所有有人口的物种都过一遍）。带离我方星系的跳数、'
        '每个物种的宜居度粗估（按物种偏好和气候组，以游戏界面为准）',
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
    by_planet = {}
    for sp in sp_ids:
        # 管道批量 op 一次最多 2000 个键（超出的静默丢掉——2026-12-01 大星系 5972 个候选，栖息地 6084 因此漏列），分块发
        res = {}
        for i in range(0, len(cands), 1500):
            res.update(ctx.pipe().build_dry_batch('colonize', cands[i:i + 1500], species_id=int(sp), design_id=designs[0],
                                                  starbase_id=0).get('results', {}))
        spd = sdb.get(sp) or {}
        for pid in cands:
            if (res.get(str(pid)) or {}).get('ok'):
                p = planets[pid]
                row = by_planet.get(pid)
                if row is None:
                    sysid = str((p.get('coordinate') or {}).get('origin'))
                    row = by_planet[pid] = {'planet_id': int(pid), 'name': _planet_label(p), 'planet_class': p.get('planet_class'),
                                            'size': p.get('planet_size'), 'system_id': sysid, 'system': s._system_name(sysid),
                                            'jumps_from_our_systems': dist.get(sysid), 'species_options': []}
                row['species_options'].append({'species_id': int(sp), 'species': render(spd.get('name')),
                                               'habitability_guess': _habitability_guess(spd, p.get('planet_class'))})
    out = sorted(by_planet.values(), key=lambda x: (x['jumps_from_our_systems'] if isinstance(x['jumps_from_our_systems'], int) else 99,
                                                    -int(x['size'] or 0)))
    # 先修前哨才能殖民的好星球（2026-12-02，第 6 局 2210：游戏全拒、targets 为 0，但扩张规划界面里 Sirius III 大陆 90% 就在无主星系——
    # 殖民要先拥有星系）。条件：我方勘测过、可居住气候、无主星系、在视野距离内；宜居度按创始物种粗估，"不同气候"不列。
    me = str(s.player_country_id())
    owners = _system_owners(s)
    cl = _planet_climates()
    fsp = sdb.get(founder) or {}
    need_outpost = []
    for pid in cands:
        if pid in by_planet:
            continue
        p = planets[pid]
        pcl = p.get('planet_class')
        if not cl.get(pcl) or cl.get(pcl) == 'artificial':
            continue
        if me not in [str(x) for x in _as_list_any(p.get('surveyed_by'))]:
            continue
        sysid = str((p.get('coordinate') or {}).get('origin'))
        if owners.get(sysid) is not None or not isinstance(dist.get(sysid), int):
            continue
        g = _habitability_guess(fsp, pcl)
        if g.startswith('不同气候') or g.startswith('未知'):
            continue
        need_outpost.append({'planet_id': int(pid), 'name': _planet_label(p), 'planet_class': pcl, 'size': p.get('planet_size'),
                             'system_id': int(sysid) if sysid.isdigit() else sysid, 'system': s._system_name(sysid),
                             'jumps_from_our_systems': dist.get(sysid), 'habitability_guess': g})
    need_outpost.sort(key=lambda x: (0 if x['habitability_guess'].startswith(('理想', '盖亚')) else 1, x['jumps_from_our_systems'],
                                     -int(x['size'] or 0)))
    return {'species_checked': [{'species_id': int(sp), 'species': render((sdb.get(sp) or {}).get('name')),
                                 'pops_internal': ours.get(sp)} for sp in sp_ids],
            'colony_ship_design': designs[0], 'targets': out,
            'need_outpost_first': need_outpost[:15],
            'note': '下令：run_action colonize {planet_id, species_id}（宜居度最好的物种去；规划方向默认自动）。'
                    'need_outpost_first = 好星球在无主星系里，先 build_outpost 拿下星系再殖民'}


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


# ---------------- 舰队：移动 / 合并（命令层，和界面右键 / 合并按钮一样） + 周边舰队情报（只读） ----------------

def _system_target_planet(s, system_id) -> int:
    """星系 → 用来当移动目标的星球：轨道 0 的那颗（恒星 / 黑洞等），没有就取第一颗。"""
    g = s._section('galactic_object').get(str(system_id))
    if not isinstance(g, dict):
        raise ValueError(f'没有星系 {system_id}')
    ids = g.get('planet')
    ids = list(ids) if isinstance(ids, (list, tuple)) else ([ids] if ids is not None else [])
    if not ids:
        raise ValueError(f'星系 {system_id} 里没有可作目标的天体')
    pl = s._section('planets').get('planet') or {}
    for p in ids:
        if str((pl.get(str(p)) or {}).get('orbit')) == '0':
            return int(p)
    return int(ids[0])


@action('move_fleet', '【会改动游戏】移动舰队——和地图上右键移动一样（游戏校验）。给 system_id（去该星系）或 planet_id（去该星球轨道）其一。'
        '攻击：军舰在"进攻姿态"下进入有敌人的星系会自动交战。append=true 追加到指令队列末尾（相当于按住 Shift）',
        params={'fleet_id': '我方舰队 ID', 'system_id': '目标星系 ID', 'planet_id': '目标星球 ID',
                'append': '追加到队列，默认 false（替换当前指令）', 'dry_run': '只校验，默认 false',
                'force': '路线检查说没路也照样下令，默认 false'})
def _move_fleet(ctx, fleet_id, system_id=None, planet_id=None, append: bool = False, dry_run: bool = False,
                force: bool = False) -> dict:
    if (system_id is None) == (planet_id is None):
        raise ValueError('system_id 和 planet_id 必须给且只给一个')
    s = ctx.snapshot(120)
    if planet_id is None:
        planet_id = _system_target_planet(s, system_id)
    # 游戏的移动校验不查目标、也不查路线：没路时命令被接下、寻路失败后悄悄取消（2264 年大臣 4 支舰队去 Iflore 全停在 Sol）。先按航道 + 边境查一遍
    f = s._section('fleet').get(str(int(fleet_id))) or {}
    src = ((f.get('movement_manager') or {}).get('coordinate') or {}).get('origin')
    dst = ((s._section('planets')['planet'].get(str(int(planet_id))) or {}).get('coordinate') or {}).get('origin')
    if src is not None and dst is not None and str(src) != str(dst) and not (append and not force):
        path, blocked, _ = _route(s, src, dst)
        if path is None and not force:
            from .localisation import render
            who = [render((s.countries().get(str(o)) or {}).get('name')) for o in blocked]
            return {'ok': False, 'dry_run': bool(dry_run), 'target_planet_id': int(planet_id),
                    'output': f'没有可走的航道：{s._system_name(src)} → {s._system_name(dst)} 被关闭的边境挡住（{"、".join(map(str, who))}）。'
                              '游戏会接下命令但寻路失败后悄悄取消，所以没有下令。查路线用 find_route；确实要试用 force=true'}
    warnings = []
    # An explicit move to another system drops the fleet's pursuit leash: otherwise war_loop's live leash enforcement keeps
    # ordering it back (minister 2411: fleet 3 leashed to Sirius never left, every move_fleet was undone within 2 game days)
    if not dry_run:
        L = _load_leashes()
        if str(int(fleet_id)) in L and dst is not None and str(L[str(int(fleet_id))]) != str(dst):
            _set_pursuit_leash(ctx, int(fleet_id), remove=True)
            warnings.append(f'这支舰队原来拴在 {s._system_name(L[str(int(fleet_id))])}（追击拴绳），已自动解除，否则 war_loop 会把它拉回去')
    # 交战中的舰队：移动命令会被接下但打完之前不执行（大臣 2411 报：打恒星基地时移动命令"悄悄不动"）
    icw = [str(x.get('fleet')) for x in _as_list_any((f.get('combat') or {}).get('in_combat_with')) if isinstance(x, dict) and x.get('fleet')]
    if icw:
        warnings.append(f'这支舰队正在交战（对手舰队 {icw}）：移动命令要等战斗结束 / 脱离后才执行')
    # 运兵舰：路上有交战国的星系 / 敌对舰队，或目的地没有我方军舰护航
    if f.get('ship_class') == 'shipclass_transport' and src is not None and dst is not None:
        path, _, owners = _route(s, src, dst)
        if path:
            at_war = _at_war_with(s)
            hostile_sys = [s._system_name(x) for x in path[1:] if str(owners.get(x)) in at_war]
            if hostile_sys:
                warnings.append(f'运兵舰路线经过交战国星系：{hostile_sys}（敌方恒星基地 / 舰队会打运兵舰）')
            hz = _hostile_presence(s, {str(x) for x in path})
            if hz:
                warnings.append(f'运兵舰路线上有敌对舰队：{[(h["name"], h["system"]) for h in hz]}')
        me = str(s.player_country_id())
        escort = [x for x in s.fleets_of(me, _skip_fog=True) if x.get('class') == 'shipclass_military'
                  and str(((s._section('fleet').get(str(x['fleet_id'])) or {}).get('movement_manager') or {}).get('coordinate', {}).get('origin')) == str(dst)]
        if not escort and str(_system_owners(s).get(str(dst))) != me:
            warnings.append('目的地不是我方星系、现在也没有我方军舰：运兵舰会独自在那里（入侵前先让舰队清场；停靠用 park_fleet）')
    r = ctx.pipe().request('fleet_move', fleet_id=int(fleet_id), target_id=int(planet_id), target_type=1,
                           append=bool(append), dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'target_planet_id': int(planet_id), 'dry_run': bool(dry_run)}
    if warnings:
        out['warnings'] = warnings
    return out


def _at_war_with(s) -> set:
    """和我方交战的国家 ID（存档 war 段：我方在攻方则守方全部，反之亦然）。"""
    me = str(s.player_country_id())
    out = set()
    for w in (s._section('war') or {}).values():
        if not isinstance(w, dict):
            continue
        att = [str(a.get('country')) for a in _as_list_any(w.get('attackers')) if isinstance(a, dict)]
        dfn = [str(a.get('country')) for a in _as_list_any(w.get('defenders')) if isinstance(a, dict)]
        if me in att:
            out.update(dfn)
        elif me in dfn:
            out.update(att)
    return out


@action('park_fleet', '【会改动游戏】把舰队（多用于运兵舰）停到某颗星球轨道并设为被动姿态——不追敌、不逃跑（躲避姿态的运兵舰会往敌方出口跳点跑，大臣 2411 报）',
        params={'fleet_id': '我方舰队 ID', 'planet_id': '停靠的星球 ID（最好是有我方恒星基地 / 舰队的星系）', 'dry_run': '只校验，默认 false'})
def _park_fleet(ctx, fleet_id, planet_id, dry_run: bool = False) -> dict:
    # Stance first, then move: a stance change issued after a move in the same pause cancelled the move (minister 2410.06)
    st = None if dry_run else ctx.pipe().request('fleet_stance', fleet_id=int(fleet_id), stance=0)
    mv = _move_fleet(ctx, fleet_id, planet_id=planet_id, dry_run=dry_run)
    return {'ok': bool(mv.get('ok')) and (dry_run or bool((st or {}).get('game_ok'))), 'move': mv,
            'stance': (st or {}).get('output') if st else ('dry run' if dry_run else None), 'dry_run': bool(dry_run)}


def _id_list(v) -> list[int]:
    return [int(x) for x in (str(v).split(',') if not isinstance(v, (list, tuple)) else v)]


_STANCES = {'passive': 0, 'aggressive': 1, 'evasive': 2}


@action('set_fleet_stance', '【会改动游戏】设置舰队姿态——和舰队界面姿态按钮一样（游戏校验）。【坑】同一暂停里先 move_fleet 再改姿态，移动令会被取消（大臣 2410.06）——先改姿态再移动。aggressive = 主动攻击敌舰和敌方恒星基地；'
        'passive = 不主动交战（存档里不写 fleet_stance 就是它；游牧事件送的舰队默认被动）；evasive = 躲避战斗。'
        '舰队在敌方星系不开打时先检查这个',
        params={'fleet_ids': '舰队 ID（一个或 "a,b"）', 'stance': 'aggressive / passive / evasive', 'dry_run': '只校验，默认 false'})
def _set_fleet_stance(ctx, fleet_ids, stance: str, dry_run: bool = False) -> dict:
    if stance not in _STANCES:
        raise ValueError('stance 只能是 aggressive / passive / evasive')
    s = ctx.snapshot(120)
    F = s._section('fleet')
    pipe = ctx.pipe()
    out = []
    for fid in _id_list(fleet_ids):
        before = (F.get(str(fid)) or {}).get('fleet_stance') or 'passive'
        r = pipe.request('fleet_stance', fleet_id=int(fid), stance=_STANCES[stance], dry_run=bool(dry_run))
        out.append({'fleet_id': fid, 'was': before, 'ok': bool(r.get('game_ok')), 'output': r.get('output'),
                    'already': before == stance})
    res = {'results': out, 'dry_run': bool(dry_run)}
    if all(o['already'] for o in out):
        res['already_in_state'] = True  # 本来就是这个姿态：存档不会有变化，核对层别报"没变化"
    return res


@action('disband_fleet', '【会改动游戏，不可逆】解散我方舰队（整支舰队的船全部拆掉）——和舰队界面"解散"一样（游戏校验）。'
        '用来把海军容量压回上限、省维护费。拆单艘船用 disband_ship',
        params={'fleet_ids': '舰队 ID（一个或 "a,b"）', 'dry_run': '只校验，默认 false'})
def _disband_fleet(ctx, fleet_ids, dry_run: bool = False) -> dict:
    s = ctx.snapshot(120)
    own = {str(f['fleet_id']): f for f in s.fleets_of(s.player_country_id())}
    ids = _id_list(fleet_ids)
    for i in ids:
        f = own.get(str(i))
        if not f:
            raise ValueError(f'舰队 {i} 不是我方舰队')
        if f.get('class') in s._STATION_CLASSES:
            raise ValueError(f'舰队 {i} 是 {f.get("class")}（恒星基地 / 平台），不解散')
    r = ctx.pipe().request('disband', what='fleets', ids=','.join(map(str, ids)), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}


@action('disband_ship', '【会改动游戏，不可逆】拆掉我方的单艘船——和舰船界面"解散"一样（游戏校验）。船 ID 在存档 fleet.ships 里（fleet_orders / query_gamestate 可查）',
        params={'ship_ids': '船 ID（一个或 "a,b"）', 'dry_run': '只校验，默认 false'})
def _disband_ship(ctx, ship_ids, dry_run: bool = False) -> dict:
    ids = _id_list(ship_ids)
    r = ctx.pipe().request('disband', what='ships', ids=','.join(map(str, ids)), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}


@action('merge_fleets', '【会改动游戏】合并舰队——和舰队界面"合并"一样（须同属我方、在同一处，由游戏判断）。'
        '【坑】合并在下一帧执行、会清掉同一暂停里给这几支舰队下的移动令（大臣 2410：合并后再 move_fleet，舰队在天狼星停了 5 个月）——'
        '要合并后移动就用 then_move_to：工具等合并落地（读内存），再给留下的那支下移动令',
        params={'fleet_ids': '舰队 ID 列表（≥2），如 [3, 386] 或 "3,386"', 'dry_run': '只校验，默认 false',
                'then_move_to_system': '合并落地后移动到这个星系（可选）', 'then_move_to_planet': '或：移动到这颗星球（可选）'})
def _merge_fleets(ctx, fleet_ids, dry_run: bool = False, then_move_to_system=None, then_move_to_planet=None) -> dict:
    import time
    ids = [int(x) for x in (fleet_ids.split(',') if isinstance(fleet_ids, str) else fleet_ids)]
    if len(ids) < 2:
        raise ValueError('至少两支舰队')
    pipe = ctx.pipe()
    r = pipe.request('fleet_merge', fleet_ids=','.join(map(str, ids)), dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}
    if dry_run or not out['ok'] or (then_move_to_system is None and then_move_to_planet is None):
        return out
    # Commands run on the next frame even while paused: poll the live fleet table until only one of the merged fleets
    # is left, then give the move order to that survivor (a move issued before the merge lands is wiped by it).
    survivor = None
    for _ in range(30):
        time.sleep(0.25)
        mine = {int(f['id']) for f in (pipe.request('fleets_live', systems='').get('fleets') or [])}
        left = [i for i in ids if i in mine]
        if len(left) == 1:
            survivor = left[0]
            break
    out['merged_into'] = survivor
    if survivor is None:
        out['warning'] = '7 秒内没看到合并落地（几支舰队都还在）：没有下移动令，合并后自己 move_fleet'
        return out
    mv = _move_fleet(ctx, survivor, system_id=then_move_to_system, planet_id=then_move_to_planet)
    out['move'] = mv
    return out


_MONSTER_TYPES = {'tiyanki', 'amoeba', 'crystal', 'drone', 'vluur', 'shroud', 'global_event', 'tiyanki_garrison',
                  'amoeba_garrison', 'crystal_garrison', 'drone_garrison'}


def _visible_systems(s, sensor_jumps: int) -> dict:
    """近似视野：我方星系（0）+ sensor_jumps 跳以内（跳数）+ 我方舰队所在星系（'fleet'）。"""
    go = s._section('galactic_object')
    owned = s.owned_system_ids()
    seen = {sid: 0 for sid in owned}
    frontier = list(owned)
    for _ in range(int(sensor_jumps)):
        nxt = []
        for sid in frontier:
            for h in (go.get(sid) or {}).get('hyperlane') or []:
                t = str(h.get('to')) if isinstance(h, dict) else None
                if t and t not in seen:
                    seen[t] = seen[sid] + 1
                    nxt.append(t)
        frontier = nxt
    return seen


@action('nearby_fleets', '周边舰队情报（只读，近似战争迷雾）：我方星系、离我方星系 sensor_jumps 跳以内、我方舰队所在星系里，'
        '别国 / 怪物 / 海盗的舰队和战力。未接触的国家只标"未知势力"。空间站默认不列',
        params={'sensor_jumps': '我方星系外多少跳算"看得见"，默认 1（近似恒星基地传感器）', 'include_stations': '默认 false',
                'max_age_s': '快照最大陈旧秒数，默认 60'})
def _nearby_fleets(ctx, sensor_jumps: int = 1, include_stations: bool = False, max_age_s: float = 60) -> dict:
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    me = s.player_country_id()
    fleets = s._section('fleet')
    seen = _visible_systems(s, sensor_jumps)
    _, mine = s.country(me)
    my_power = 0.0
    for ref in (mine.get('fleets_manager') or {}).get('owned_fleets') or []:
        fid = ref.get('fleet') if isinstance(ref, dict) else ref
        f = fleets.get(str(fid))
        if isinstance(f, dict):
            loc = ((f.get('movement_manager') or {}).get('coordinate') or {}).get('origin')
            if loc is not None and str(loc) not in seen:
                seen[str(loc)] = 'fleet'
            if f.get('ship_class') == 'shipclass_military':
                my_power = max(my_power, float(f.get('military_power') or 0))
    countries = s.countries()
    owner = {}
    for cid, c in countries.items():
        if isinstance(c, dict):
            for ref in (c.get('fleets_manager') or {}).get('owned_fleets') or []:
                owner[str(ref.get('fleet') if isinstance(ref, dict) else ref)] = cid
    known = s.known_country_ids()
    out = []
    for fid, f in fleets.items():
        if not isinstance(f, dict):
            continue
        o = owner.get(fid)
        if o == me:
            continue
        cls = f.get('ship_class')
        if cls in s._STATION_CLASSES and not include_stations:
            continue
        loc = ((f.get('movement_manager') or {}).get('coordinate') or {}).get('origin')
        if loc is None or str(loc) not in seen:
            continue
        c = countries.get(o) if o else None
        ctype = c.get('type') if isinstance(c, dict) else None
        is_empire = ctype in ('default', 'fallen_empire')
        if is_empire:
            who = render(c.get('name')) if o in known else '未知势力（未接触）'
            kind = '帝国' if ctype == 'default' else '堕落帝国'
        elif ctype == 'pirate':
            who, kind = '海盗', '海盗'
        elif ctype in _MONSTER_TYPES:
            who, kind = ctype, '太空生物 / 怪物'
        else:
            who = kind = ctype or '未知'
        ships = f.get('ships')
        power = float(f.get('military_power') or 0)
        where = seen[str(loc)]
        out.append({'fleet_id': fid, 'owner': who, 'owner_id': o if (not is_empire or o in known) else None,
                    'kind': kind, 'class': cls, 'ships': len(ships) if isinstance(ships, (list, tuple)) else 1,
                    'military_power': round(power, 1),
                    'vs_my_strongest_fleet': round(power / my_power, 2) if my_power else None,
                    'system_id': str(loc), 'system': s._system_name(loc),
                    'jumps_from_border': '我方舰队所在' if where == 'fleet' else where})
    out.sort(key=lambda x: -x['military_power'])
    return {'snapshot_date': s.date, 'my_strongest_fleet_power': round(my_power, 1), 'fleets': out,
            'note': '战力 = 存档 military_power。是否敌对看外交（get_diplomacy）；怪物多数原地不动，进攻姿态的舰队进入其星系会开战'}


# ---------------- 恒星基地：模块 / 建筑 / 升级（命令层，和恒星基地界面点按钮一样，进恒星基地建造队列） ----------------

_SB_DEFS: dict = {}


def _starbase_defs() -> dict:
    """读游戏定义：等级（next_level、模块槽数、建筑槽数）、全部模块键、全部建筑键。"""
    if _SB_DEFS:
        return _SB_DEFS
    from . import config
    from .clausewitz import parse_bytes

    def load(folder):
        out = {}
        for f in sorted((config.GAME_DIR / 'common' / folder).glob('*.txt')):
            try:
                d = parse_bytes(f.read_bytes())
            except Exception:  # noqa: BLE001
                continue
            if isinstance(d, dict):
                for k, v in d.items():
                    if isinstance(v, dict) and not k.startswith('@'):
                        out[k] = v
        return out

    lv = load('starbase_levels')
    _SB_DEFS['levels'] = {k: {'next': v.get('next_level'),
                              'modules': len(v['module_slots']) if isinstance(v.get('module_slots'), (list, tuple)) else 0,
                              'buildings': len(v['building_slots']) if isinstance(v.get('building_slots'), (list, tuple)) else 0}
                          for k, v in lv.items()}
    _SB_DEFS['modules'] = sorted(load('starbase_modules'))
    _SB_DEFS['buildings'] = sorted(load('starbase_buildings'))
    return _SB_DEFS


def _our_starbases(s) -> dict:
    """我方恒星基地：{starbase_id: {system_id, 存档条目}}（我方星系 → galactic_object.starbases）。"""
    go = s._section('galactic_object')
    sm = (s._section('starbase_mgr') or {}).get('starbases') or {}
    out = {}
    for sysid in s.owned_system_ids():
        for sb in (go.get(sysid) or {}).get('starbases') or []:
            if str(sb) in sm:
                out[str(sb)] = {'system_id': sysid, 'entry': sm[str(sb)]}
    return out


def _slots(entry: dict, key: str, n: int) -> tuple[dict, list[int]]:
    used = entry.get(key) or {}
    used = {int(k): v for k, v in used.items()} if isinstance(used, dict) else {}
    return used, [i for i in range(n) if i not in used]


@action('list_starbase_options', '恒星基地（只读，游戏校验）：我方每个恒星基地的等级、已装模块 / 建筑、空槽，以及现在能装的模块 / 建筑'
        '（在第一个空槽上 dry-run，带花费）和能否升级到下一级',
        params={'starbase_id': '只看这一个（默认全部我方恒星基地）',
                'include_unaffordable': '也列出游戏认可但现在付不起的（含要稀有资源的方舟 / 考古 / 灵能类），默认 false，只给计数',
                'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_starbase_options(ctx, starbase_id=None, include_unaffordable: bool = False, max_age_s: float = 60) -> dict:
    s = ctx.snapshot(max_age_s)
    defs = _starbase_defs()
    mine = _our_starbases(s)
    if starbase_id is not None:
        if str(starbase_id) not in mine:
            raise ValueError(f'恒星基地 {starbase_id} 不是我方的（我方：{sorted(mine)}）')
        mine = {str(starbase_id): mine[str(starbase_id)]}
    pipe = ctx.pipe()
    out = []
    for sid, info in sorted(mine.items(), key=lambda x: int(x[0])):
        e = info['entry']
        lvl = e.get('level')
        ld = defs['levels'].get(lvl, {})
        mods, free_m = _slots(e, 'modules', ld.get('modules', 0))
        blds, free_b = _slots(e, 'buildings', ld.get('buildings', 0))
        row = {'starbase_id': int(sid), 'system_id': info['system_id'], 'system': s._system_name(info['system_id']),
               'level': lvl, 'next_level': ld.get('next'), 'modules': mods, 'free_module_slots': free_m,
               'buildings': blds, 'free_building_slots': free_b}

        def opts(kind, keys, slot):
            res = pipe.request('build_dry_batch', kind=kind, keys=','.join(keys), starbase_id=int(sid), zone_id=slot)
            got, poor = [], 0
            for k, v in (res.get('results') or {}).items():
                msg = v.get('msg', '')
                if v.get('ok'):
                    got.append({'type': k, 'cost': msg.split('cost: ', 1)[-1]})
                elif msg.startswith('not enough resources'):
                    poor += 1
                    if include_unaffordable:
                        got.append({'type': k, 'ok_now': False, 'msg': msg})
            return got, poor

        if free_m:
            row['module_options'], row['modules_unaffordable_count'] = opts('sb_module', defs['modules'], free_m[0])
        if free_b:
            row['building_options'], row['buildings_unaffordable_count'] = opts('sb_building', defs['buildings'], free_b[0])
        if ld.get('next'):
            r = pipe.request('build_dry_batch', kind='sb_upgrade', keys=ld['next'], starbase_id=int(sid))
            v = (r.get('results') or {}).get(ld['next']) or {}
            row['upgrade'] = {'to': ld['next'], 'ok_now': bool(v.get('ok')), 'msg': v.get('msg')}
        out.append(row)
    return {'snapshot_date': s.date, 'starbases': out,
            'note': '下令：run_action starbase_build {starbase_id, kind: module|building|upgrade, type?, slot?}。'
                    '槽位编号从 0 起；默认只往空槽装，替换已有模块须 replace=true'}


@action('starbase_build', '【会改动游戏】恒星基地建造——和恒星基地界面点按钮一样（游戏校验、扣资源、进恒星基地建造队列）。'
        'kind=module / building：type 为模块 / 建筑键，slot 默认第一个空槽，占用的槽须 replace=true；kind=upgrade：升到下一级（type 可省略）',
        params={'starbase_id': '我方恒星基地 ID（list_starbase_options 里的）', 'kind': 'module | building | upgrade',
                'type': '模块 / 建筑键，如 anchorage、crew_quarters', 'slot': '槽位（0 起），默认第一个空槽',
                'replace': '允许替换已占用的槽，默认 false', 'dry_run': '只校验，默认 false'})
def _starbase_build(ctx, starbase_id, kind: str, type: str | None = None, slot=None, replace: bool = False,  # noqa: A002
                    dry_run: bool = False) -> dict:
    s = ctx.snapshot(300)
    defs = _starbase_defs()
    mine = _our_starbases(s)
    sid = str(starbase_id)
    if sid not in mine:
        raise ValueError(f'恒星基地 {starbase_id} 不是我方的（我方：{sorted(mine)}）')
    e = mine[sid]['entry']
    ld = defs['levels'].get(e.get('level'), {})
    if kind == 'upgrade':
        nxt = ld.get('next')
        if not nxt:
            raise ValueError(f'{e.get("level")} 已是最高级（或不能升级）')
        if type and type != nxt:
            raise ValueError(f'只能升到下一级 {nxt}，不能跳级到 {type}')
        type, slot = nxt, 0  # noqa: A001
    elif kind in ('module', 'building'):
        if not type:
            raise ValueError('需要 type（模块 / 建筑键）')
        used, free = _slots(e, kind + 's', ld.get(kind + 's', 0))
        if slot is None:
            if not free:
                raise ValueError(f'没有空的{"模块" if kind == "module" else "建筑"}槽（已装：{used}）；要替换请给 slot 和 replace=true')
            slot = free[0]
        slot = int(slot)
        if slot in used and not replace:
            raise ValueError(f'槽 {slot} 已有 {used[slot]}；替换须 replace=true')
    else:
        raise ValueError('kind 只能是 module / building / upgrade')
    r = ctx.pipe().request('starbase_build', kind=kind, starbase_id=int(sid), type=type, slot=int(slot), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'kind': kind, 'type': type, 'slot': slot,
            'dry_run': bool(dry_run)}


# ---------------- 法令 / 飞升天赋（命令层，和界面点按钮一样：游戏校验、扣资源） ----------------

def _game_keys(folder: str, prefix: str = '') -> list[str]:
    """common/<folder>/*.txt 的顶层键（按文件顺序去重）。"""
    from . import config
    from .clausewitz import parse_bytes
    out: list[str] = []
    for f in sorted((config.GAME_DIR / 'common' / folder).glob('*.txt')):
        try:
            d = parse_bytes(f.read_bytes())
        except Exception:  # noqa: BLE001
            continue
        if isinstance(d, dict):
            out += [k for k, v in d.items() if isinstance(v, dict) and k.startswith(prefix) and k not in out]
    return out


def _as_items(x) -> list:
    return list(x) if isinstance(x, (list, tuple)) else ([x] if x is not None else [])


def _active_edicts(c: dict) -> list[str]:
    """存档里已启用的法令。【已验证 2026-11-30】edicts = { {edict=research_subsidies date=-5070.07.21 perpetual=yes
    start_date=2210.12.20} }：perpetual=yes 的是常驻法令，date 是哨兵值（无到期日）。"""
    out = []
    for e in _as_items(c.get('edicts')):
        if isinstance(e, dict) and e.get('edict'):
            perpetual = e.get('perpetual') == 'yes'
            out.append({'edict': e.get('edict'), 'since': e.get('start_date'), 'perpetual': perpetual,
                        'until': None if perpetual else e.get('date')})
    return out



_EDICT_COSTS: dict = {}


def _edict_costs() -> dict:
    """法令花费 / 维护费的基础值（common/edicts/*.txt 的 resources.cost / upkeep，@变量按文件解析）。
    实际值 = 基础值 × value:edict_size_effect = ×(1 + 0.01 × 超出行政上限的扩张度)（common/script_values/00_script_values.txt）。"""
    if _EDICT_COSTS:
        return _EDICT_COSTS
    import re
    from . import config
    from .clausewitz import parse_bytes
    for f in sorted((config.GAME_DIR / 'common' / 'edicts').glob('*.txt')):
        raw = f.read_bytes()
        txt = raw.decode('utf-8-sig', errors='ignore')
        vars_ = {m.group(1): float(m.group(2)) for m in re.finditer(r'^(@\w+)\s*=\s*(-?[\d.]+)', txt, re.M)}
        try:
            d = parse_bytes(raw)
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(d, dict):
            continue
        for k, body in d.items():
            if not isinstance(body, dict):
                continue
            res = body.get('resources') if isinstance(body.get('resources'), dict) else {}

            def amounts(block):
                out = {}
                if isinstance(block, dict):
                    for rk, rv in block.items():
                        if rk in ('multiplier', 'mult'):
                            continue
                        v = vars_.get(rv, rv) if isinstance(rv, str) else rv
                        try:
                            out[rk] = float(v)
                        except (TypeError, ValueError):
                            out[rk] = rv
                return out

            length = body.get('length')
            length = vars_.get(length, length) if isinstance(length, str) else length
            _EDICT_COSTS[k] = {'cost': amounts(res.get('cost')), 'upkeep_monthly': amounts(res.get('upkeep')),
                               'length_months': None if str(length) in ('-1', '-1.0') else length}
    return _EDICT_COSTS


def _leader_recruit_cost(level) -> float | None:
    """招募花费（凝聚力）= 50 × (等级-1)² + 25 × (等级-1) + 100（script_values leader_cost，按基础等级）。"""
    try:
        lv = int(level)
    except (TypeError, ValueError):
        return None
    return 50 * (lv - 1) ** 2 + 25 * (lv - 1) + 100


@action('list_edicts', '法令（只读，游戏判断）：已启用的、现在对本国开放且能启用的（和界面法令列表同款过滤：potential + 前置），带游戏校验结果。'
        '付不起 / 法令上限满时游戏校验会拒，msg 里能看到',
        params={'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_edicts(ctx, max_age_s: float = 60) -> dict:
    from .localisation import table
    s = ctx.snapshot(max_age_s)
    _, c = s.country(None)
    keys = _game_keys('edicts')
    res = ctx.pipe().request('build_dry_batch', kind='edict_on', keys=','.join(keys)).get('results') or {}
    loc = table()
    avail, blocked = [], []
    active = {e['edict'] for e in _active_edicts(c)}
    for k in keys:
        if k in active:
            continue
        v = res.get(k) or {}
        msg = v.get('msg', '')
        if msg.startswith('this edict is not available') or msg == 'unknown edict':
            continue
        row = {'edict': k, 'name': loc.get(f'edict_{k}') or loc.get(k), 'msg': msg, **_edict_costs().get(k, {})}
        (avail if v.get('ok') else blocked).append(row)
    act = [{**e, **_edict_costs().get(e['edict'], {})} for e in _active_edicts(c)]
    return {'snapshot_date': s.date, 'active': act, 'can_activate_now': avail,
            'cost_note': '花费 / 维护费是基础值，实际 ×(1 + 1% × 超出行政上限的扩张度)；upkeep_monthly 是每月维护费',
            'shown_but_rejected': blocked,
            'note': '下令：run_action set_edict {edict, activate: true/false}。法令要花影响力 / 能量等，有持续时间或锁定期'}


@action('set_edict', '【会改动游戏】启用 / 取消法令——和法令界面点按钮一样（游戏校验、扣资源；取消受锁定期限制）',
        params={'edict': '法令键（list_edicts 里的）', 'activate': 'true 启用（默认）/ false 取消', 'dry_run': '只校验，默认 false'})
def _set_edict(ctx, edict: str, activate: bool = True, dry_run: bool = False) -> dict:
    r = ctx.pipe().request('edict', edict=str(edict), activate=bool(activate), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}


@action('list_ascension_perks', '飞升天赋（只读，游戏校验）：已选的、现在能选的。每采纳完一棵传统树（或其他来源）多一个天赋槽；'
        '没有空槽时全部会被拒',
        params={'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_ascension_perks(ctx, max_age_s: float = 60) -> dict:
    from .localisation import table
    s = ctx.snapshot(max_age_s)
    _, c = s.country(None)
    keys = _game_keys('ascension_perks', 'ap_')
    res = ctx.pipe().request('build_dry_batch', kind='perk', keys=','.join(keys)).get('results') or {}
    loc = table()
    ok = [{'perk': k, 'name': loc.get(k)} for k in keys if (res.get(k) or {}).get('ok')]
    taken = [x for x in _as_items(c.get('ascension_perks')) if isinstance(x, str)]
    return {'snapshot_date': s.date, 'taken': taken, 'can_pick_now': ok,
            'note': '下令：run_action pick_ascension_perk {perk}。能选的为空 = 没有空天赋槽或条件都不满足'}


@action('pick_ascension_perk', '【会改动游戏】选飞升天赋——和飞升天赋界面点选一样（游戏校验）',
        params={'perk': '天赋键（list_ascension_perks 里的，如 ap_technological_ascendancy）', 'dry_run': '只校验，默认 false'})
def _pick_ascension_perk(ctx, perk: str, dry_run: bool = False) -> dict:
    r = ctx.pipe().request('pick_perk', perk=str(perk), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}


# ---------------- 领袖：查看 / 从领袖池招募（命令层，和"招募领袖"界面一样） ----------------

def _leader_row(s, lid: str, l: dict) -> dict:
    from .localisation import render
    loc = l.get('location') if isinstance(l.get('location'), dict) else None
    traits = l.get('traits')
    traits = list(traits) if isinstance(traits, (list, tuple)) else ([traits] if traits else [])
    try:
        n = l.get('name')
        name = render(n.get('full_names') if isinstance(n, dict) and n.get('full_names') else n) or None
    except Exception:  # noqa: BLE001
        name = None
    return {'leader_id': int(lid), 'name': name, 'class': l.get('class'), 'level': l.get('level'),
            'traits': [t for t in traits if isinstance(t, str)],
            'assigned_to': ({'type': loc.get('type'), 'id': loc.get('id')} if loc else None)}


def _leader_pool(s) -> tuple[dict, dict]:
    """(我方已有领袖, 领袖池)。领袖池 = 存档 leaders 里 country=本国、但不在 owned_leaders 里的（招募界面那几位）。"""
    me = s.player_country_id()
    _, c = s.country(me)
    owned = {str(x) for x in (c.get('owned_leaders') or [])}
    mine, pool = {}, {}
    for lid, l in (s._section('leaders') or {}).items():
        if isinstance(l, dict) and str(l.get('country')) == str(me):
            (mine if lid in owned else pool)[lid] = l
    return mine, pool


@action('list_leaders', '领袖（只读）：我方领袖（职业、等级、特质、当前岗位）和领袖池里可招募的人（游戏校验能否招募）',
        params={'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_leaders(ctx, max_age_s: float = 60) -> dict:
    s = ctx.snapshot(max_age_s)
    mine, pool = _leader_pool(s)
    res = ctx.pipe().request('build_dry_batch', kind='recruit', keys=','.join(pool)).get('results') or {} if pool else {}
    pool_rows = []
    for lid, l in pool.items():
        row = _leader_row(s, lid, l)
        v = res.get(lid) or {}
        row['can_recruit_now'] = bool(v.get('ok'))
        row['recruit_cost_unity'] = _leader_recruit_cost(l.get('level'))
        if not v.get('ok'):
            row['why_not'] = v.get('msg')
        pool_rows.append(row)
    _, c = s.country(None)
    ours = []
    for k, v in mine.items():
        row = _leader_row(s, k, v)
        # 维护费（inline_scripts/paragon/leader_base_upkeep）：凝聚力 2 × 等级，再乘帝国修正；使节类（can_be_envoy）不付维护费
        row['unity_upkeep_base'] = 0 if v.get('class') == 'envoy' else 2 * int(v.get('level') or 0)
        row['idle'] = not isinstance(v.get('location'), dict)
        row['is_ruler'] = str(c.get('ruler')) == str(k)
        ours.append(row)
    return {'snapshot_date': s.date, 'our_leaders': ours,
            'recruitable_pool': pool_rows,
            'note': '招募：run_action recruit_leader {leader_id}；指派：run_action assign_leader {leader_id, fleet_id}（指挥官→军事舰队、科学家→科学船）'}


@action('recruit_leader', '【会改动游戏】从领袖池招募一名领袖——和"招募领袖"界面一样（游戏校验、扣费用）。只能招领袖池里的人',
        params={'leader_id': '领袖 ID（list_leaders 的 recruitable_pool 里的）', 'dry_run': '只校验，默认 false'})
def _recruit_leader(ctx, leader_id, dry_run: bool = False) -> dict:
    s = ctx.snapshot(300)
    mine, pool = _leader_pool(s)
    lid = str(int(leader_id))
    if lid in mine:
        raise ValueError(f'领袖 {lid} 已经是我方领袖，不用招募')
    if lid not in pool:
        raise ValueError(f'领袖 {lid} 不在领袖池里（池里：{sorted(pool)}）')
    r = ctx.pipe().request('recruit_leader', leader_id=int(lid), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}


@action('dismiss_leader', '【会改动游戏，不可逆】解雇一名我方领袖——和领袖界面 Dismiss 一样（游戏校验、扣解雇花费）。'
        '解雇后不再付他的月维护费（领袖维护费是凝聚力）。不能解雇统治者（元首）',
        params={'leader_id': '我方领袖 ID（list_leaders 的 our_leaders 里的）', 'dry_run': '只校验，默认 false（先 dry_run 看花费）'})
def _dismiss_leader(ctx, leader_id, dry_run: bool = False) -> dict:
    s = ctx.snapshot(300)
    mine, _ = _leader_pool(s)
    lid = str(int(leader_id))
    if lid not in mine:
        raise ValueError(f'领袖 {lid} 不是我方已有领袖')
    _, c = s.country(None)
    if str(c.get('ruler')) == lid:
        raise ValueError(f'领袖 {lid} 是统治者，不能解雇')
    r = ctx.pipe().request('dismiss_leader', leader_id=int(lid), dry_run=bool(dry_run))
    l = mine[lid]
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run),
            'leader': {'leader_id': int(lid), 'name': s._leader_name(lid), 'class': l.get('class'), 'level': l.get('level')}}


@action('assign_leader', '【会改动游戏】指派 / 调动 / 解除领袖——和领袖指派界面一样（游戏校验职业、岗位是否有效）。三选一：'
        'fleet_id（指挥官 → 军事舰队、科学家 → 科学船，挂到第一艘船 / 旗舰）、planet_id（官员 → 我方星球当总督）、unassign=true（解除当前岗位）。'
        '只能动我方已有领袖（领袖池里的先 recruit_leader）',
        params={'leader_id': '我方领袖 ID', 'fleet_id': '目标舰队 ID', 'planet_id': '目标星球 ID（官员当总督）',
                'unassign': '解除当前岗位，默认 false', 'replace': '目标舰队已有领袖时仍然指派（游戏自己处理原领袖），默认 false',
                'dry_run': '只校验，默认 false'})
def _assign_leader(ctx, leader_id, fleet_id=None, planet_id=None, unassign: bool = False, replace: bool = False,
                   dry_run: bool = False) -> dict:
    s = ctx.snapshot(300)
    mine, pool = _leader_pool(s)
    lid = str(int(leader_id))
    if lid not in mine:
        raise ValueError(f'领袖 {lid} 不是我方已有领袖' + ('（在领袖池里，先 recruit_leader）' if lid in pool else ''))
    cls = mine[lid].get('class')
    if sum(x is not None and x is not False for x in (fleet_id, planet_id, unassign or None)) != 1:
        raise ValueError('fleet_id / planet_id / unassign 必须且只能给一个')
    if unassign:
        # 【已验证 dry-run】岗位类型 0 + 目标 -1 = 解除指派
        ty, target, extra = 0, 0xffffffff, {}
    elif planet_id is not None:
        if cls != 'official':
            raise ValueError(f'星球总督要官员（official），领袖 {lid} 是 {cls}')
        p = (s._section('planets')['planet']).get(str(planet_id)) or {}
        if str(p.get('owner')) != str(s.player_country_id()):
            raise ValueError(f'星球 {planet_id} 不是我方星球')
        # 【已验证 dry-run】类型 1 + 星球 ID（填殖民地 ID 会被拒）
        ty, target, extra = 1, int(planet_id), {}
    else:
        own = {str(f['fleet_id']): f for f in s.fleets_of(s.player_country_id())}
        f = own.get(str(fleet_id))
        if not f:
            raise ValueError(f'舰队 {fleet_id} 不是我方舰队')
        want = {'shipclass_military': 'commander', 'shipclass_science_ship': 'scientist'}.get(f['class'])
        if not want:
            raise ValueError(f'舰队 {fleet_id} 是 {f["class"]}，目前只支持军事舰队（指挥官）和科学船（科学家）')
        if cls != want:
            raise ValueError(f'{f["class"]} 要 {want}，领袖 {lid} 是 {cls}')
        ships = s._section('fleet').get(str(fleet_id), {}).get('ships') or []
        ships = list(ships) if isinstance(ships, (list, tuple)) else [ships]
        if not ships:
            raise ValueError(f'舰队 {fleet_id} 没有船')
        if not replace:
            for olid, ol in mine.items():
                loc = ol.get('location') if isinstance(ol.get('location'), dict) else {}
                if loc.get('type') == 'ship' and str(loc.get('id')) in {str(x) for x in ships} and olid != lid:
                    raise ValueError(f'舰队 {fleet_id} 已有领袖 {olid}；先 unassign 他，或 replace=true')
        ty, target, extra = 2, int(ships[0]), {'ship_id': int(ships[0])}
    r = ctx.pipe().request('assign_leader', leader_id=int(lid), type=ty, target=target, task=10, dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run), **extra}


# ---------------- 政策（policy；命令层，和政策界面选选项 + 确认一样） ----------------

def _policy_options(pipe) -> dict:
    out = {}
    for part in (pipe.request('policy_names').get('output') or '').split(';'):
        if ':' in part:
            k, v = part.split(':', 1)
            out[k] = [x for x in v.split(',') if x]
    return out


@action('list_policies', '政策（只读）：我方现行的每条政策、改的日期，以及游戏现在允许改成的选项（游戏逐个校验：potential / allow / 冷却）。'
        '改过的政策 10 年内不能再改',
        params={'include_locked': '也列出现在一个选项都改不了的政策（冷却中 / 不适用），默认 false'})
def _list_policies(ctx, include_locked: bool = False) -> dict:
    from .localisation import table
    s = ctx.snapshot(120)
    _, c = s.country(None)
    ap = c.get('active_policies') or []
    ap = ap if isinstance(ap, list) else [ap]
    cur = {a.get('policy'): a for a in ap if isinstance(a, dict)}
    pipe = ctx.pipe()
    opts = _policy_options(pipe)
    keys = [f'{p}:{o}' for p, os_ in opts.items() for o in os_ if (cur.get(p) or {}).get('selected') != o]
    res = pipe.request('build_dry_batch', kind='policy', keys=','.join(keys)).get('results') or {}
    loc = table()
    out = []
    for p, os_ in opts.items():
        a = cur.get(p) or {}
        can = [{'option': o, 'name': loc.get(o)} for o in os_ if (res.get(f'{p}:{o}') or {}).get('ok')]
        if not a and not can and not include_locked:
            continue  # 不适用于本国（如蜂巢 / 机械专用）
        row = {'policy': p, 'name': loc.get(p), 'current': a.get('selected'), 'current_name': loc.get(a.get('selected')),
               'changed': a.get('date'), 'can_change_to': can}
        if not can and not include_locked:
            row = {'policy': p, 'current': a.get('selected'), 'changed': a.get('date'), 'can_change_to': []}
        out.append(row)
    return {'policies': out, 'note': '改：run_action set_policy {policy, option}。can_change_to 为空 = 冷却中或没有别的可选项'}


@action('set_policy', '【会改动游戏】改一条政策——和政策界面点选项再确认一样（游戏校验 potential / allow / 冷却）。改后 10 年内不能再改',
        params={'policy': '政策键（list_policies 里的，如 economic_policy）', 'option': '选项键（如 economic_policy_military）',
                'dry_run': '只校验，默认 false'})
def _set_policy(ctx, policy: str, option: str, dry_run: bool = False) -> dict:
    r = ctx.pipe().request('set_policy', policy=str(policy), option=str(option), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}


# ---------------- 使节（envoy；就是 class=envoy 的领袖，走领袖指派命令） ----------------
# 【已验证，读内存】AI 使节的岗位结构：改善关系 = {4 empire, 任务 0, 对方国家 ID}；破坏关系 = {4, 任务 1, 国家 ID}；
# 间谍网 = {7, 任务 8, 间谍网 ID}；首次接触 = {8 first_contact_system, 任务 5, 首次接触编号}；闲置 = {0, 10, -1}。
# 【更正 2026-11-30】首次接触的目标是存档 first_contacts.contacts 的编号，不是星系：AI 使节 location.id 与它负责的
# 首次接触记录编号逐条相等（22 → 22、28 → 28…），记录自己的 location 才是星系。
# 【坑】游戏校验连不存在的国家都放行，这里只允许已接触、非我方的国家。
_ENVOY_TASK = {'improve': 0, 'harm': 1}


def _my_first_contacts(s) -> list:
    """存档 first_contacts.contacts 里 owner = 我方的记录（我方对别人的首次接触进度）。"""
    me = str(s.player_country_id())
    out = []
    for k, v in ((s._section('first_contacts') or {}).get('contacts') or {}).items():
        if not isinstance(v, dict) or str(v.get('owner')) != me:
            continue
        lid = v.get('leader')
        out.append({'first_contact_id': int(k), 'country_id': int(v.get('country')), 'status': v.get('status'),
                    'stage': v.get('stage'), 'clues': v.get('clues'), 'difficulty': v.get('difficulty'),
                    'days_left': v.get('days_left'), 'started': v.get('date'),
                    'system_id': v.get('location'), 'system': s._system_name(v.get('location')),
                    'envoy_id': None if lid in (None, '4294967295') else int(lid)})
    return out


@action('list_first_contacts', '我方的首次接触（只读）：对哪个国家、进行中 / 已完成、阶段、线索、有没有使节在做。'
        '首次接触完成前和对方不能通讯（communications=false），宣称 / 外交都做不了',
        params={'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_first_contacts(ctx, max_age_s: float = 60) -> dict:
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    names = {str(k): v.get('name') for k, v in s.countries().items() if isinstance(v, dict)}
    rows = _my_first_contacts(s)
    for r in rows:
        r['country'] = render(names.get(str(r['country_id'])))
    rows.sort(key=lambda r: (r['status'] != 'in_progress', r['first_contact_id']))
    return {'first_contacts': rows,
            'note': '派使节推进：run_action assign_envoy {leader_id, mission: "first_contact", country_id 或 first_contact_id}'}


@action('list_envoys', '我方使节（只读）：每个使节现在在干什么（闲置 / 改善关系 / 破坏关系 / 间谍网 / 首次接触）、对哪个国家',
        params={'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_envoys(ctx, max_age_s: float = 60) -> dict:
    s = ctx.snapshot(max_age_s)
    mine, _ = _leader_pool(s)
    names = {str(k): v.get('name') for k, v in s.countries().items() if isinstance(v, dict)}
    out = []
    for lid, l in mine.items():
        if l.get('class') != 'envoy':
            continue
        loc = l.get('location') if isinstance(l.get('location'), dict) else {}
        row = {'leader_id': int(lid), 'name': s._leader_name(lid), 'level': l.get('level'),
               'assignment': loc.get('assignment') or 'idle'}
        if loc.get('type') == 'empire':
            row['country_id'] = loc.get('id')
            from .localisation import render
            row['country'] = render(names.get(str(loc.get('id'))))
        elif loc.get('type') == 'first_contact_system':
            row['first_contact_id'] = loc.get('id')
            fc = next((f for f in _my_first_contacts(s) if str(f['first_contact_id']) == str(loc.get('id'))), None)
            if fc:
                from .localisation import render
                row['country_id'] = fc['country_id']
                row['country'] = render(names.get(str(fc['country_id'])))
        elif loc:
            row['target_id'] = loc.get('id')
        out.append(row)
    return {'envoys': out, 'note': '派遣：run_action assign_envoy {leader_id, country_id, mission: improve|harm|first_contact}；撤回：assign_envoy {leader_id, recall: true}'}


@action('assign_envoy', '【会改动游戏】派使节去某国改善关系 / 破坏关系、去做首次接触，或撤回——和外交界面派使节一样（领袖指派命令）。'
        '改善关系每月涨对方看法，也满足"有使馆 OR 有使节在改善关系"这类条件；'
        '首次接触（first_contact）= 派使节去推进首次接触，完成后才能和对方通讯（communications），之后才能宣称 / 外交',
        params={'leader_id': '我方使节 ID（list_envoys 里的）', 'country_id': '对方国家 ID（已接触；first_contact 时用它找进行中的首次接触）',
                'mission': 'improve（改善关系，默认）/ harm（破坏关系）/ first_contact（首次接触）/ spy_network（建 / 维护间谍网，提高情报等级）',
                'first_contact_id': 'first_contact 时可直接给首次接触编号（list_first_contacts 里的），代替 country_id',
                'recall': '撤回（变闲置），默认 false', 'dry_run': '只校验，默认 false'})
def _assign_envoy(ctx, leader_id, country_id=None, mission: str = 'improve', recall: bool = False, dry_run: bool = False,
                  first_contact_id=None) -> dict:
    s = ctx.snapshot(300)
    mine, pool = _leader_pool(s)
    lid = str(int(leader_id))
    if lid not in mine:
        raise ValueError(f'领袖 {lid} 不是我方已有领袖' + ('（在领袖池里，先 recruit_leader）' if lid in pool else ''))
    if mine[lid].get('class') != 'envoy':
        raise ValueError(f'领袖 {lid} 是 {mine[lid].get("class")}，不是使节（envoy）')
    if recall:
        ty, task, target = 0, 10, 0xffffffff
    else:
        if mission == 'first_contact':
            fcs = _my_first_contacts(s)
            fc = None
            if first_contact_id is not None:
                fc = next((f for f in fcs if f['first_contact_id'] == int(first_contact_id)), None)
            elif country_id is not None:
                fc = next((f for f in fcs if f['country_id'] == int(country_id) and f['status'] == 'in_progress'), None)
            else:
                raise ValueError('first_contact 要给 country_id 或 first_contact_id（list_first_contacts 里的）')
            if not fc:
                raise ValueError('没有这条进行中的首次接触（看 list_first_contacts）')
            if fc['status'] != 'in_progress':
                raise ValueError(f'首次接触 {fc["first_contact_id"]} 状态是 {fc["status"]}，不是进行中')
            ty, task, target = 8, 5, fc['first_contact_id']
            r = ctx.pipe().request('assign_leader', leader_id=int(lid), type=ty, target=target, task=task, dry_run=bool(dry_run))
            return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run), 'first_contact': fc}
        if mission == 'spy_network':
            # 间谍网对每对国家都预先存在（存档 spy_networks.<ID> = {owner, target, leader?, power?}），派使节 = 岗位 {7, 任务 8, 间谍网 ID}
            # （AI 使节岗位同款，CLAUDE.md "使节"条）
            if country_id is None:
                raise ValueError('spy_network 要给 country_id')
            cid = str(int(country_id))
            if cid == str(s.player_country_id()) or cid not in s.known_country_ids():
                raise ValueError(f'国家 {cid} 不是已接触的他国')
            me = str(s.player_country_id())
            net = next((k for k, v in (s._section('spy_networks') or {}).items()
                        if isinstance(v, dict) and str(v.get('owner')) == me and str(v.get('target')) == cid), None)
            if net is None:
                raise ValueError(f'存档里没有我方对 {cid} 的间谍网对象')
            r = ctx.pipe().request('assign_leader', leader_id=int(lid), type=7, target=int(net), task=8, dry_run=bool(dry_run))
            return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run), 'spy_network_id': int(net)}
        if mission not in _ENVOY_TASK:
            raise ValueError("mission 只能是 improve / harm / first_contact / spy_network")
        if country_id is None:
            raise ValueError('要给 country_id（或 recall=true）')
        cid = str(int(country_id))
        if cid == str(s.player_country_id()) or cid not in s.known_country_ids():
            raise ValueError(f'国家 {cid} 不是已接触的他国')
        ty, task, target = 4, _ENVOY_TASK[mission], int(cid)
    r = ctx.pipe().request('assign_leader', leader_id=int(lid), type=ty, target=target, task=task, dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}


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
            '下令：run_action set_designation {planet_id, designation}（designation 留空 = 自动）'}


@action('set_designation', '【会改动游戏】设置星球规划方向——和星球界面选规划方向一样（游戏校验）。designation 留空 = 自动',
        params={'planet_id': '我方星球 ID', 'designation': '规划方向键（list_designations 里的，如 col_mining），空 = 自动',
                'dry_run': '只校验，默认 false'})
def _set_designation(ctx, planet_id, designation: str = '', dry_run: bool = False) -> dict:
    r = ctx.pipe().request('set_designation', planet_id=int(planet_id), designation=str(designation or ''), dry_run=bool(dry_run))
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
    go = s._section('galactic_object')
    pipe = ctx.pipe()
    out = []
    for sid in sorted(s.owned_system_ids(), key=int):
        for pid in go.get(sid, {}).get('planet') or []:
            p = pl.get(str(pid)) or {}
            if p.get('colony') is not None:
                continue
            types = _planet_deposits(s, p)
            if not types:
                continue
            kind = _station_kind(types)
            r = pipe.request('fleet_target_order', order='build', fleet_id=fid, target_type=0, target_id=int(pid), system_id=-1,
                             kind=kind, dry_run=True)
            if r.get('game_ok'):
                out.append({'planet_id': int(pid), 'name': _planet_label(p), 'system_id': sid, 'system': s._system_name(sid),
                            'deposits': types, 'station': 'research' if kind == 6 else 'mining'})
    return {'snapshot_date': s.date, 'checked_with_fleet': fid, 'constructors': [c['fleet_id'] for c in cons], 'targets': out,
            'note': '下令：run_action build_station {fleet_id, planet_id}（站种按资源点自动选）。被拒的（已有站、缺科技如 Zro）不列'}


@action('build_station', '【会改动游戏】派建造船在星球上修采矿站 / 研究站——和地图右键"建空间站"一样（游戏校验、扣资源）',
        params={'fleet_id': '建造船舰队 ID', 'planet_id': '目标星球（list_station_targets 里的）',
                'station': 'auto（默认，按资源点）/ mining / research', 'append': '追加到这艘船的指令队列（相当于按住 Shift），默认 false',
                'dry_run': '只校验，默认 false'})
def _build_station(ctx, fleet_id, planet_id, station: str = 'auto', append: bool = False, dry_run: bool = False) -> dict:
    s = ctx.snapshot(300)
    p = (s._section('planets')['planet']).get(str(planet_id))
    if not isinstance(p, dict):
        raise ValueError(f'没有星球 {planet_id}')
    kind = {'mining': 5, 'research': 6}.get(station) or _station_kind(_planet_deposits(s, p))
    r = ctx.pipe().request('fleet_target_order', order='build', fleet_id=int(fleet_id), target_type=0, target_id=int(planet_id),
                           system_id=-1, kind=kind, append=bool(append), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'station': 'research' if kind == 6 else 'mining',
            'dry_run': bool(dry_run)}


@action('survey_system', '【会改动游戏】派科学船勘测某个星系——和地图右键"勘测"一样（游戏校验）。会替换这艘船的当前指令（含自动化）',
        params={'fleet_id': '科学船舰队 ID', 'system_id': '目标星系 ID', 'append': '追加到指令队列，默认 false',
                'dry_run': '只校验，默认 false'})
def _survey_system(ctx, fleet_id, system_id, append: bool = False, dry_run: bool = False) -> dict:
    r = ctx.pipe().request('fleet_target_order', order='survey', fleet_id=int(fleet_id), target_type=3, target_id=-1,
                           system_id=int(system_id), kind=0, append=bool(append), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}


# ---------------- 外交：答复对方发来的提案（命令层，和外交答复窗口点"接受 / 拒绝"一样） ----------------

# 行动虚表 → 行动名（2026-11-30：扫工厂 sub_acb620 里每个 'mov edx, 编号 … lea 虚表'，编号按注册表 sub_185940 对名字；60 项，手工核对过 7 项）
_ACTION_VTBLS = {
    # 附庸 / 宗主类（2026-12-02 补：这些不在工厂 sub_acb620 里，另有构造函数如 sub_c22020；按虚表槽 0x70 的名字函数
    # "lea rax, ACTION_XXX; ret" 反查——全 exe 68 个行动虚表，与原表 57 个一致（4 个只是本地化键少了 _status 后缀））
    '0x25a6160': 'action_cancel_subject_integration',
    '0x25a6308': 'action_integrate_subject',
    '0x25a64b0': 'action_negotiate_existing_agreement',
    '0x25a6690': 'action_propose_secret_fealty',
    '0x25a6838': 'action_pledge_secret_fealty',
    '0x25a69e0': 'action_propose_to_break_secret_fealty',
    '0x25a6b88': 'action_break_secret_fealty',
    '0x25a6d30': 'action_ask_to_become_subjugated',
    '0x25a6f10': 'action_ask_to_be_released_subject',
    '0x25a70b8': 'action_release_subject',
    '0x25a7260': 'action_demand_subjugation',  # 2253.01 Quvarian 发来：要求我方臣服（构造 sub_c23a40，行动编号 0x2eb1）
    # 名字函数是动态的（槽 0x70 不是 lea+ret），按基类构造 sub_a48c70 前的 "mov edx, 行动编号" 反查注册表（2026-12-02，大臣 2285 报）
    '0x2594db0': 'action_invite_to_federation',  # 构造 sub_ad1c20，编号 0x2ebd
    '0x2593ce8': 'action_offer_trade_deal',
    '0x258f200': 'action_open_pre_ftl_homeworld',
    '0x258f3a8': 'action_stop_pre_ftl_trade',
    '0x258f550': 'action_pre_ftl_trade',
    '0x258f6f8': 'action_stratified_technological_enlightenment',
    '0x258f8a0': 'action_end_ideological_rivalry',
    '0x258fa48': 'action_declare_ideological_rival',
    '0x258fc30': 'action_make_rival',
    '0x258fdd8': 'action_ask_for_federation_association_status',
    '0x258ff80': 'action_insult',
    '0x2590128': 'action_end_rivalry',
    '0x25902d0': 'action_embassy',
    '0x2590478': 'action_sow_peace',
    '0x2590620': 'action_open_borders',
    '0x25907c8': 'action_close_borders',
    '0x2590970': 'action_recall_embassy',
    '0x2590b18': 'action_open_technological_enlightenment',
    '0x2590cc0': 'action_stop_societal_enlightenment',
    '0x2590e68': 'action_societal_enlightenment',
    '0x2591010': 'action_reveal_presence',
    '0x25911d8': 'action_invite_adopt_ideology',
    '0x2591380': 'action_start_proxy_war',
    '0x2591528': 'action_stop_stratified_technological_enlightenment',
    '0x25916d0': 'action_form_waystation_pact',
    '0x2591878': 'action_break_migration_pact',
    '0x2591a20': 'action_form_migration_pact',
    '0x2591bc8': 'action_break_defensive_pact',
    '0x2591d70': 'action_form_commercial_pact',
    '0x2591f18': 'action_break_non_aggression_pact',
    '0x25920c0': 'action_form_non_aggression_pact',
    '0x2592268': 'action_break_waystation_pact',
    '0x2592410': 'action_ask_to_join_galactic_empire',
    '0x25925b8': 'action_break_research_agreement',
    '0x2592760': 'action_form_research_agreement',
    '0x2592908': 'action_break_commercial_pact',
    '0x2592ab0': 'action_break_support',
    '0x2592c58': 'action_support_independence',
    '0x2592e00': 'action_break_guarantee',
    '0x2592fa8': 'action_guarantee_independence',
    '0x2593150': 'action_harm_relation',
    '0x25932f8': 'action_manage_spy_network',
    '0x25934a0': 'action_build_spy_network',
    '0x2593648': 'action_improve_relation',
    '0x2593998': 'action_cancel_trade_deal',
    '0x2593b40': 'action_accept_trade_deal_vote',
    '0x2593e90': 'action_stop_open_technological_enlightenment',
    '0x2594388': 'action_remove_imperial_council_member',
    '0x2594530': 'action_offer_peace_diplomacy_view',
    '0x25946d8': 'action_offer_peace',
    '0x25937f0': 'action_offer_trade_deal',  # 不经通用工厂：专用构造 sub_ac8ec0（编号 0x3080）；条款内容还没解出
    '0x25948b8': 'action_declare_war',
    '0x2594a60': 'action_vote_for_federation_type',
    '0x2594c08': 'action_vote_for_federation_law',
    '0x2594f58': 'action_make_claims_diplomacy_view',
    '0x2595100': 'action_ask_to_leave_federation',
    '0x25952a8': 'action_leave_federation',
    '0x2595450': 'action_ask_to_join_federation',
    '0x25955f8': 'action_kick_from_federation',
    '0x25957a0': 'action_form_defensive_pact',
    '0x2595948': 'action_end_federation_association_status',
    '0x2595af0': 'action_revoke_federation_association_status',
    '0x2595c98': 'action_offer_federation_association_status',
}


@action('list_diplomatic_proposals', '挂在我方国家上、还没结果的外交提案（只读，直接读游戏内存）：带行动名、双方国家（party_a / party_b）、key（answer_proposal 用）。'
        '【注意】key 低 32 位（key_low）不是发起方：我方发出的求和也是 0。哪一方是发起方没核实；如果是对方发给我们的，可以 answer_proposal 接受',
        params={})
def _list_diplomatic_proposals(ctx) -> dict:
    from .localisation import render
    r = ctx.pipe().request('diplo_pending')
    rows = r.get('pending')
    if rows is None:
        return {'available': False, 'note': '读不到（特征码缺失或不在游戏中）'}
    names = {}
    try:
        s = ctx.snapshot(300)
        for cid, c in s.countries().items():
            if isinstance(c, dict):
                names[str(cid)] = render(c.get('name'))
    except Exception:  # noqa: BLE001
        pass
    for row in rows:
        row['action'] = _ACTION_VTBLS.get(row.get('vtbl_rva'), '未知（' + str(row.get('vtbl_rva')) + '）')
        for k in ('party_a', 'party_b'):
            row[k + '_name'] = names.get(str(row.get(k)))
    return {'available': True, 'pending': rows,
            'note': '答复：run_action answer_proposal {key, accept: true/false}。不答复的提案到期会自动作废'}


@action('answer_proposal', '【会改动游戏】答复对方的外交提案——和外交答复窗口点"接受 / 拒绝"一样（游戏校验提案是否还在）',
        params={'key': 'list_diplomatic_proposals 里的 key（字符串）', 'accept': 'true 接受 / false 拒绝', 'dry_run': '只校验，默认 false'})
def _answer_proposal(ctx, key, accept: bool, dry_run: bool = False) -> dict:
    r = ctx.pipe().request('diplo_answer', key=str(key), accept=bool(accept), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}


# ---------------- 战争（只读）+ 外交提案（命令层，和外交界面发提案一样：游戏校验、对方决定） ----------------

# 不走 propose_diplomacy 的：宣战要战争目标、贸易协定 / 重新谈判要条款、使节类（改善 / 恶化关系、间谍网）是指派而不是提案、
# 地图上的辅助视图项。
_DIPLO_BLOCK = {'action_declare_war', 'action_start_proxy_war', 'action_offer_trade_deal', 'action_cancel_trade_deal',
                'action_negotiate_existing_agreement', 'action_improve_relation', 'action_harm_relation',
                'action_build_spy_network', 'action_manage_spy_network', 'action_offer_peace_diplomacy_view',
                'action_make_claims_diplomacy_view', 'action_accept_trade_deal_vote', 'action_demand_subjugation'}


def _diplo_keys() -> list[str]:
    return [k for k in _game_keys('diplomatic_actions', 'action_') if k not in _DIPLO_BLOCK]


@action('list_wars', '我方参与的战争（只读）：交战双方、我方阵营、战争目标、双方厌战度（0–100%）、最近的战斗。被宣战后先看这里。'
        '求和：run_action propose_diplomacy {action:"action_offer_peace", country_id: 对方主战国}',
        params={'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_wars(ctx, max_age_s: float = 60) -> dict:
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    countries = s.countries()

    def cname(cid):
        c = countries.get(str(cid))
        return render(c.get('name')) if isinstance(c, dict) else str(cid)

    out = []
    occ = None
    for wid, w in (s._section('war') or {}).items():
        if not isinstance(w, dict):
            continue
        att = [x for x in (w.get('attackers') or []) if isinstance(x, dict)]
        dfn = [x for x in (w.get('defenders') or []) if isinstance(x, dict)]
        side = 'attacker' if any(str(x.get('country')) == me for x in att) else (
            'defender' if any(str(x.get('country')) == me for x in dfn) else None)
        if not side:
            continue

        def pct(v):
            try:
                return round(float(v) * 100, 1)
            except (TypeError, ValueError):
                return None

        battles = [b for b in (w.get('battles') or []) if isinstance(b, dict)]
        enemies = {str(x.get('country')) for x in (dfn if side == 'attacker' else att)}
        if occ is None:
            occ = _occupation_ctx(s, me)
        out.append({
            'war_id': wid, 'name': render(w.get('name')), 'start_date': w.get('start_date'), 'our_side': side,
            'attackers': [{'country_id': x.get('country'), 'name': cname(x.get('country')), 'role': x.get('call_type')} for x in att],
            'defenders': [{'country_id': x.get('country'), 'name': cname(x.get('country')), 'role': x.get('call_type')} for x in dfn],
            'attacker_war_goal': (w.get('attacker_war_goal') or {}).get('type'),
            'defender_war_goal': (w.get('defender_war_goal') or {}).get('type') if w.get('have_defender_war_goal') == 'yes' else None,
            'attacker_war_exhaustion_pct': pct(w.get('attacker_war_exhaustion')),
            'defender_war_exhaustion_pct': pct(w.get('defender_war_exhaustion')),
            # 存档原样字段：*_force_peace = yes 时带日期（ENFORCE_STATUS_QUO_MONTHS = 24）；哪一方能强制现状、到期后怎样，未在游戏里核实
            'force_peace': {k: w.get(k) for k in ('attacker_force_peace', 'attacker_force_peace_date',
                                                   'defender_force_peace', 'defender_force_peace_date') if w.get(k) is not None} or None,
            'battles': len(battles),
            'last_battles': [{k: b.get(k) for k in ('date', 'type', 'system', 'attacker_victory', 'attacker_losses', 'defender_losses')}
                             for b in battles[-3:]],
            'occupation': _war_occupation(s, me, enemies, occ),
        })
    return {'snapshot_date': s.date, 'wars': out,
            'note': '厌战度满 100% 的一方会被迫接受现状和平（status quo）。只有主攻方 / 主守方能求和。'
                    'occupation：星系控制方（controller）= 星系恒星的 controller；没有殖民地的星系，舰队把敌方恒星基地打瘫就算占领（不用陆军），'
                    '之后基地不再开火（battles 不增加），船体会回满。有殖民地的星系要先用陆军占领殖民地。维持现状议和时，'
                    '我方占领且宣称过的星系归我方（游戏规则；本工具未实测）。'
                    'AI 接受现状求和的倾向（defines）：-75 + 100×对方厌战度，厌战度高再 +100，僵持战争再 +75'}


def _occupation_ctx(s, me: str) -> dict:
    """占领判断要的公共数据：星系 → (所有者, 控制方)；迷雾内可见星系集合。"""
    G = s._section('galactic_object') or {}
    P = (s._section('planets') or {}).get('planet') or {}
    owners = _system_owners(s)
    ctrl = {}
    for sysid, g in G.items():
        if not isinstance(g, dict):
            continue
        pl = g.get('planet')
        pl = pl if isinstance(pl, list) else ([pl] if pl is not None else [])
        if pl:
            c = (P.get(str(pl[0])) or {}).get('controller')
            if c is not None:
                ctrl[str(sysid)] = str(c)
    seen = set(map(str, _visible_systems(s, 1)))
    F = s._section('fleet') or {}
    for f in s.fleets_of(me):
        loc = ((F.get(str(f['fleet_id'])) or {}).get('movement_manager') or {}).get('coordinate', {}).get('origin')
        if loc is not None:
            seen.add(str(loc))
            for h in (G.get(str(loc)) or {}).get('hyperlane') or []:
                seen.add(str(h.get('to')))
    for sysid, g in G.items():
        disc = (g or {}).get('discovery') if isinstance(g, dict) else None
        disc = disc if isinstance(disc, list) else ([disc] if disc is not None else [])
        if me in map(str, disc):
            seen.add(str(sysid))
    return {'G': G, 'P': P, 'owners': owners, 'ctrl': ctrl, 'seen': seen}


def _war_occupation(s, me: str, enemies: set, occ: dict) -> dict:
    """一场战争里的占领情况（迷雾：只看我方已探索 / 视野内的星系；我方自己的星系总能看到）。"""
    G, P, owners, ctrl, seen = occ['G'], occ['P'], occ['owners'], occ['ctrl'], occ['seen']
    we_hold, they_hold, claims = [], [], []
    for sysid, c in ctrl.items():
        o = owners.get(sysid)
        if o in enemies and c == me and sysid in seen:
            we_hold.append({'system_id': int(sysid), 'system': s._system_name(sysid)})
        elif o == me and c != me:
            they_hold.append({'system_id': int(sysid), 'system': s._system_name(sysid), 'controller': c})
    for sysid, g in G.items():
        if not isinstance(g, dict) or owners.get(str(sysid)) not in enemies:
            continue
        cl = g.get('claims')
        cl = cl if isinstance(cl, list) else ([cl] if cl is not None else [])
        if any(isinstance(x, dict) and str(x.get('owner')) == me for x in cl):
            c = ctrl.get(str(sysid)) if str(sysid) in seen else None
            claims.append({'system_id': int(sysid), 'system': s._system_name(sysid),
                           'occupied_by_us': None if c is None else c == me,
                           'has_colony': any((P.get(str(q)) or {}).get('colony') is not None for q in (g.get('planet') or []))})
    cols_we, cols_they = [], []
    for pid, p in P.items():
        if not isinstance(p, dict) or p.get('colony') is None or p.get('controller') is None:
            continue
        o, c = str(p.get('owner')), str(p.get('controller'))
        sysid = str((p.get('coordinate') or {}).get('origin'))
        if o in enemies and c == me:
            cols_we.append({'planet_id': int(pid), 'system_id': int(sysid)})
        elif o == me and c != me:
            cols_they.append({'planet_id': int(pid), 'system_id': int(sysid), 'controller': c})
    return {'systems_we_occupy': we_hold, 'colonies_we_occupy': cols_we,
            'our_systems_enemy_occupies': they_hold, 'our_colonies_enemy_occupies': cols_they,
            'our_claims_in_enemy_territory': claims}


def _split_acceptance(msg: str) -> tuple[str, dict | None]:
    """DLL 在提案 dry-run 后附 " | AI acceptance N: 构成…"，拆成 (原话, {value, breakdown})。"""
    import re
    m = re.search(r' \| AI acceptance (-?\d+): ?(.*)$', msg or '')
    if not m:
        return msg, None
    parts = re.findall(r'([^:]+?): ([+-]\d+)', m.group(2))
    return msg[:m.start()], {'value': int(m.group(1)), 'breakdown': {k.strip(): int(v) for k, v in parts},
                             'note': '> 0 对方 AI 大概率接受（以游戏为准）'}


@action('list_diplomatic_options', '对某个已接触国家现在能发哪些外交提案（只读，游戏逐个校验，带被拒原因原话）。宣战不在其列',
        params={'country_id': '对方国家 ID（get_diplomacy 里的）',
                'include_all': '列出全部不能发的行动（默认只列防御 / 研究 / 商业 / 互不侵犯 / 使馆等常用几项）'})
def _list_diplomatic_options(ctx, country_id, include_all: bool = False) -> dict:
    s = ctx.snapshot(300)
    cid = str(int(country_id))
    if cid not in s.known_country_ids():
        raise ValueError(f'国家 {cid} 还没接触过（战争迷雾）')
    pipe = ctx.pipe()
    ok, no = [], []
    for k in _diplo_keys():
        r = pipe.request('diplo_propose', action=k, target_country=int(cid), dry_run=True)
        msg, acc = _split_acceptance(r.get('output') or r.get('error') or '')
        if r.get('game_ok'):
            ok.append({'action': k, 'ai_acceptance': acc} if acc else k)
        elif 'unknown diplomatic action' not in msg and 'could not create' not in msg:
            row = {'action': k, 'why_not': msg.replace('game rejected the proposal: ', '')}
            if acc:
                row['ai_acceptance'] = acc
            no.append(row)
    # "Requires Positive Relations OR 20 Trust"（common/diplomatic_actions/00_actions.txt 的 requires_20_trust_or_good）：
    # opinion_level { who = from level >= good }（OPINION_GOOD = 300，defines）或 from 对我方 trust >= 20。
    # 用于防御条约 / 商业协定 / 研究协议 / 移民 / 中转站条约 / 联邦准成员。另一条独立要求：有使馆 或 外交网络传统。
    gate = None
    if any('Trust' in x['why_not'] for x in no):
        rel = next((r for r in s.diplomacy()['relations'] if str(r['country_id']) == cid), {}) or {}
        gate = {'rule': 'opinion >= 300（Good 档）OR 对方对我方信任 >= 20（二者满足其一）',
                'opinion_now': rel.get('our_view_of_them'), 'their_opinion_of_us': rel.get('their_view_of_us'),
                'their_trust_in_us': rel.get('their_trust_in_us'),
                'note': '脚本写的是 opinion_level{who=from}，按惯例是我方（提案方）对对方的看法；存档里两个方向读出来目前相同。'
                        '另需：有使馆（action_embassy 被接受）或外交网络传统（tr_diplomacy_diplomatic_networking）'}
    hidden = 0
    if not include_all:
        keep = [x for x in no if x['action'] in _DIPLO_INTEREST]
        hidden = len(no) - len(keep)
        no = keep
    return {'country_id': int(cid), 'can_propose_now': ok, 'cannot': no, 'cannot_hidden': hidden, 'trust_or_good_gate': gate,
            'note': '发：run_action propose_diplomacy {action, country_id}。发出后由对方 AI 决定接不接受。'
                    '其余不能发的行动用 include_all=true 看'}


_DIPLO_INTEREST = {'action_form_defensive_pact', 'action_form_research_agreement', 'action_form_commercial_pact',
                   'action_form_non_aggression_pact', 'action_embassy', 'action_guarantee_independence', 'action_form_migration_pact'}


@action('propose_diplomacy', '【会改动游戏】向已接触国家发外交提案 / 行动——和外交界面点按钮一样（游戏校验，对方 AI 决定是否接受）。'
        '（2026-11-30 修正：之前双方写反，实际是"以对方名义向我方提案"，旧的提案都无效。dry_run 带对方 AI 接受度和构成）'
        '例：action_embassy（建使馆）、action_form_non_aggression_pact、action_form_research_agreement、action_offer_peace（求和）',
        params={'action': '行动键（list_diplomatic_options 里的）', 'country_id': '对方国家 ID', 'dry_run': '只校验，默认 false'})
def _propose_diplomacy(ctx, action: str, country_id, dry_run: bool = False) -> dict:
    s = ctx.snapshot(300)
    cid = str(int(country_id))
    if cid not in s.known_country_ids():
        raise ValueError(f'国家 {cid} 还没接触过（战争迷雾）')
    if action in _DIPLO_BLOCK:
        raise ValueError(f'{action} 不走这里（宣战用 declare_war；贸易协定要条款、使节类用 assign_envoy）')
    r = ctx.pipe().request('diplo_propose', action=str(action), target_country=int(cid), dry_run=bool(dry_run))
    msg, acc = _split_acceptance(r.get('output') or r.get('error') or '')
    out = {'ok': bool(r.get('game_ok')), 'output': msg, 'dry_run': bool(dry_run)}
    if acc:
        out['ai_acceptance'] = acc
    return out


@action('empire_stats', '实时国家数据（只读，直接读游戏内存，不用导出快照）：海军容量已用 / 上限、我方正在进行的战争数。超上限时舰船维护费按超出比例上涨',
        params={'max_age_s': '已用量取自快照，最大陈旧秒数，默认 60'})
def _empire_stats(ctx, max_age_s: float = 60) -> dict:
    r = ctx.pipe().request('empire_stats')
    s = ctx.snapshot(max_age_s)
    _, c = s.country(None)
    used = c.get('used_naval_capacity')
    mx = r.get('naval_capacity_max')
    out = {'naval_capacity_used': float(used) if used is not None else None, 'naval_capacity_max': mx,
           'wars_in_progress': r.get('wars'), 'snapshot_date': s.date}
    if out['naval_capacity_used'] is not None and mx:
        out['naval_over_cap'] = out['naval_capacity_used'] > mx
        out['naval_over_by_pct'] = round((out['naval_capacity_used'] / mx - 1) * 100, 1) if out['naval_over_cap'] else 0
    out['note'] = '上限来自游戏实时计算（sub_80e540，和顶栏一致）；提高办法：锚地模块、科技、传统、政策'
    return out


@action('attack_fleet', '【会改动游戏】让我方舰队跟随并攻击另一支舰队——和地图上右键敌舰"跟随并攻击"一样（游戏校验）。'
        '【未实测】对 3 跳外的天马鲸守卫 dry-run 被拒（游戏不给原因，可能是看不见 / 不敌对），对真正的敌方舰队还没试过',
        params={'fleet_id': '我方军事舰队 ID', 'target_fleet_id': '目标舰队 ID（nearby_fleets 里的）',
                'append': '追加到指令队列，默认 false', 'dry_run': '只校验，默认 false'})
def _attack_fleet(ctx, fleet_id, target_fleet_id, append: bool = False, dry_run: bool = False) -> dict:
    r = ctx.pipe().request('fleet_follow', fleet_id=int(fleet_id), target_fleet_id=int(target_fleet_id), append=bool(append),
                           dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}
    if not out['ok']:
        # 游戏校验不给原因：按存档补一句（紧急跃迁 / 不在视野 / 是恒星基地）
        s = ctx.snapshot(120)
        t = s._section('fleet').get(str(int(target_fleet_id)))
        if isinstance(t, dict):
            if (t.get('properties') or {}).get('mia') == 'yes':
                out['why'] = f"目标正在紧急跃迁（MIA，{t.get('mia_type')}），预计 {t.get('return_date')} 返回，现在不在地图上，打不到"
            elif t.get('ship_class') == 'shipclass_starbase':
                out['why'] = '目标是恒星基地：不能跟随攻击，用 move_fleet 把舰队开进那个星系，战时会自动交战'
            else:
                loc = ((t.get('movement_manager') or {}).get('coordinate') or {}).get('origin')
                if loc is None or str(loc) not in _visible_systems(s, 1):
                    out['why'] = f'目标不在我方视野内（所在星系 {s._system_name(loc) if loc else "未知"}），先靠近或用 move_fleet'
    return out


def _shipyard_queue(s, starbase_id) -> int:
    e = _our_starbases(s).get(str(int(starbase_id)))
    if not e:
        raise ValueError(f'恒星基地 {starbase_id} 不是我方的')
    q = (e['entry'] or {}).get('shipyard_build_queue')
    if q is None:
        raise ValueError(f'恒星基地 {starbase_id} 没有船坞（升级舰队要去有船坞的恒星基地）')
    return int(q)


@action('list_fleet_upgrades', '哪些军事舰队现在能在某个恒星基地升级到最新设计（只读，游戏逐个校验：有没有可升级的、能不能到、是否已在升级）',
        params={'starbase_id': '有船坞的我方恒星基地 ID，默认 0（Sol）'})
def _list_fleet_upgrades(ctx, starbase_id=0) -> dict:
    s = ctx.snapshot(120)
    q = _shipyard_queue(s, starbase_id)
    pipe = ctx.pipe()
    out = []
    for f in s.fleets_of(s.player_country_id()):
        if f.get('class') != 'shipclass_military':
            continue
        r = pipe.request('fleet_upgrade', fleet_id=int(f['fleet_id']), starbase_id=q, dry_run=True)
        out.append({'fleet_id': int(f['fleet_id']), 'name': f.get('name'), 'can_upgrade': bool(r.get('game_ok')),
                    'detail': (r.get('output') or '').replace(f'starbase {q}', f'starbase {starbase_id}')})
    return {'starbase_id': int(starbase_id), 'fleets': out,
            'note': '下令：run_action upgrade_fleet {fleet_id, starbase_id}。舰队会开去该恒星基地换装（花合金，游戏照界面算）。'
                    'can_upgrade=false 且无原因 = 没有更新的设计 / 舰队正忙'}


@action('upgrade_fleet', '【会改动游戏】让舰队去某个恒星基地升级到最新设计——和舰队界面点"升级"一样（游戏校验，花合金）',
        params={'fleet_id': '我方军事舰队 ID', 'starbase_id': '有船坞的我方恒星基地 ID，默认 0（Sol）',
                'append': '追加到指令队列，默认 false', 'dry_run': '只校验，默认 false'})
def _upgrade_fleet(ctx, fleet_id, starbase_id=0, append: bool = False, dry_run: bool = False) -> dict:
    s = ctx.snapshot(300)
    q = _shipyard_queue(s, starbase_id)
    r = ctx.pipe().request('fleet_upgrade', fleet_id=int(fleet_id), starbase_id=q, append=bool(append), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': (r.get('output') or '').replace(f'starbase {q}', f'starbase {starbase_id}'),
            'dry_run': bool(dry_run)}


@action('list_invasion_targets', '交战国在我方视野内的殖民地（只读）：星球 ID、名字、所在星系、星系主人、对方地面守军（支数 / 血量），'
        '以及游戏对"现在能不能登陆"的判断（用我方一支运兵舰队 dry-run 登陆，返回游戏原话，比如恒星基地还没打瘫）。'
        '视野 = 我方星系 + 1 跳、我方舰队所在星系及其相邻星系（和游戏界面能看到的范围大致一致）',
        params={'country_id': '只看这个交战国（默认全部交战国）'})
def _list_invasion_targets(ctx, country_id=None) -> dict:
    from .localisation import render
    s = ctx.snapshot(60)
    me = str(s.player_country_id())
    _, mine = s.country(me)
    enemies = set()
    for r in (mine.get('relations_manager') or {}).get('relation') or []:
        # hostile=yes 不等于交战（停战期也是 yes，2277 实测），只认 wars
        if isinstance(r, dict) and r.get('wars') is not None:
            enemies.add(str(r.get('country')))
    if country_id is not None:
        enemies &= {str(int(country_id))}
    if not enemies:
        return {'targets': [], 'note': '没有交战国（或给的国家不在交战中）'}
    G = s._section('galactic_object')
    seen = set(map(str, _visible_systems(s, 1)))
    F = s._section('fleet')
    own_fleets = s.fleets_of(me)
    for f in own_fleets:
        loc = ((F.get(str(f['fleet_id'])) or {}).get('movement_manager') or {}).get('coordinate', {}).get('origin')
        if loc is not None:
            seen.add(str(loc))
            for h in (G.get(str(loc)) or {}).get('hyperlane') or []:
                seen.add(str(h.get('to')))
    transport = next((f['fleet_id'] for f in own_fleets if f.get('class') == 'shipclass_transport'), None)
    owners = _system_owners(s)
    A = s._section('army') or {}
    names = s.countries()
    pipe = ctx.pipe()
    out = []
    for pid, pl in s._section('planets')['planet'].items():
        if not isinstance(pl, dict) or str(pl.get('owner')) not in enemies or pl.get('colony') is None:
            continue
        sysid = str((pl.get('coordinate') or {}).get('origin'))
        disc = (G.get(sysid) or {}).get('discovery')
        disc = disc if isinstance(disc, list) else ([disc] if disc is not None else [])
        # 迷雾：只列我方已探索过（discovery 含我方）或当前视野内的星系里的殖民地；守军只在视野内给
        if sysid not in seen and me not in map(str, disc):
            continue
        col = str(pl['colony'])
        defenders = [a for a in A.values() if isinstance(a, dict) and str(a.get('colony')) == col and str(a.get('owner')) != me]
        row = {'planet_id': int(pid), 'name': render(pl.get('name')), 'owner': render((names.get(str(pl.get('owner'))) or {}).get('name')),
               'controller': pl.get('controller'), 'system_id': int(sysid), 'system': s._system_name(sysid),
               'system_owner': render((names.get(str(owners.get(sysid))) or {}).get('name')) if owners.get(sysid) else None,
               'in_sight': sysid in seen}
        if sysid in seen:
            row['defenders'] = len(defenders)
            row['defender_health'] = round(sum(float(a.get('health') or 0) for a in defenders))
        if transport is not None:
            r = pipe.request('fleet_land', fleet_id=int(transport), target_id=int(col), dry_run=True)
            row['can_land_now'] = bool(r.get('game_ok'))
            row['game_says'] = (r.get('output') or '').replace('game rejected landing: ', '')
        out.append(row)
    scout = []
    if not out:
        # 一个都看不到：给出边境可见的交战国星系（地图上的国界本来就可见）当侦察方向，按离我方舰队的跳数
        from collections import deque
        starts = [str(((F.get(str(f['fleet_id'])) or {}).get('movement_manager') or {}).get('coordinate', {}).get('origin'))
                  for f in own_fleets if f.get('class') == 'shipclass_military']
        dist = {x: 0 for x in starts if x != 'None'}
        q = deque(dist)
        while q:
            c = q.popleft()
            if dist[c] >= 6:
                continue
            for h in (G.get(c) or {}).get('hyperlane') or []:
                n = str(h.get('to'))
                if n not in dist:
                    dist[n] = dist[c] + 1
                    q.append(n)
        scout = sorted(({'system_id': int(k), 'system': s._system_name(k), 'owner_id': owners.get(k), 'jumps_from_our_fleets': d}
                        for k, d in dist.items() if owners.get(k) in enemies), key=lambda x: x['jumps_from_our_fleets'])[:12]
    return {'targets': out, 'checked_with_transport': transport, 'scout_these_enemy_systems': scout,
            'note': '登陆：land_armies {fleet_id: 运兵舰队, planet_id}。我方陆军总血量要明显高于 defender_health。'
                    + ('' if transport is not None else '（我方现在没有运兵舰队，can_land_now 没法判断：先 recruit_army / embark_armies）')}


@action('land_armies', '【会改动游戏】运兵舰队把陆军登陆到某颗星球——入侵敌方星球，或把陆军送回我方星球（和舰队窗口"登陆陆军"一样，游戏校验）。'
        '入侵前提（游戏原话）：先打瘫该星系的敌方恒星基地；只能对交战国。陆军总血量要压过对方守军才能占领（list_ground_forces 看我方，'
        '对方守军看不到时先少量试探）。dry_run=true 只校验',
        params={'fleet_id': '我方运兵舰队 ID（装着陆军的 shipclass_transport 舰队）', 'planet_id': '目标星球 ID（有殖民地的）',
                'append': '追加到指令队列（先飞过去再登陆），默认 false', 'dry_run': '只校验，默认 false'})
def _land_armies(ctx, fleet_id, planet_id, append: bool = False, dry_run: bool = False) -> dict:
    s = ctx.snapshot(120)
    own = {str(f['fleet_id']): f for f in s.fleets_of(s.player_country_id())}
    f = own.get(str(int(fleet_id)))
    if not f:
        raise ValueError(f'舰队 {fleet_id} 不是我方舰队')
    if f.get('class') != 'shipclass_transport':
        raise ValueError(f'舰队 {fleet_id} 是 {f.get("class")}，要用运兵舰队（shipclass_transport）')
    pl = s._section('planets')['planet'].get(str(int(planet_id)))
    if not isinstance(pl, dict) or pl.get('colony') is None:
        raise ValueError(f'星球 {planet_id} 不存在或没有殖民地（只能登陆有殖民地的星球）')
    # 【已验证 dry-run】命令目标是殖民地 ID（星球 ID 会被当成别的殖民地）
    r = ctx.pipe().request('fleet_land', fleet_id=int(fleet_id), target_id=int(pl['colony']), append=bool(append), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': (r.get('output') or '').replace(f"on {pl['colony']}", f'on planet {planet_id}'),
            'dry_run': bool(dry_run)}


def _decision_keys(game_dir) -> list[str]:
    import re
    keys = []
    for f in sorted((game_dir / 'common' / 'decisions').glob('*.txt')):
        keys += re.findall(r'^(decision_[A-Za-z0-9_]+)\s*=\s*\{', f.read_text(encoding='utf-8-sig', errors='replace'), re.M)
    return list(dict.fromkeys(keys))


@action('list_decisions', '某颗我方星球现在能执行哪些星球决议（planetary decisions，只读，游戏逐个校验）。'
        '没给 planet_id 就把我方所有星球都过一遍。被拒但有原因的（多半是缺资源，如 "Lacking ... 375"）也列出',
        params={'planet_id': '我方星球 ID（可省略）'})
def _list_decisions(ctx, planet_id=None) -> dict:
    from .localisation import table
    s = ctx.snapshot(120)
    me = str(s.player_country_id())
    P = s._section('planets')['planet']
    pids = [str(int(planet_id))] if planet_id is not None else [pid for pid, pl in P.items() if isinstance(pl, dict)
                                                                and str(pl.get('owner')) == me and pl.get('colony') is not None]
    keys = _decision_keys(ctx.config.GAME_DIR)
    loc = table()
    pipe = ctx.pipe()
    out = []
    for pid in pids:
        res = pipe.request('build_dry_batch', kind='decision', keys=','.join(keys), planet_id=int(pid)).get('results') or {}
        can = [{'decision': k, 'name': loc.get(k)} for k in keys if (res.get(k) or {}).get('ok')]
        near = [{'decision': k, 'name': loc.get(k), 'why_not': (res.get(k) or {}).get('msg', '').replace('game rejected the decision: ', '')}
                for k in keys if not (res.get(k) or {}).get('ok') and 'not available on this planet' not in (res.get(k) or {}).get('msg', '')
                and (res.get(k) or {}).get('msg')]
        out.append({'planet_id': int(pid), 'planet': _planet_label(P[pid]), 'can_enact': can, 'blocked_with_reason': near})
    return {'planets': out, 'note': '执行：run_action enact_decision {planet_id, decision}（花费以游戏为准；"Lacking … N" = 差 N 资源）'}


@action('enact_decision', '【会改动游戏】在我方星球执行星球决议——和星球界面"决议"一样（游戏校验、扣资源）',
        params={'planet_id': '我方星球 ID', 'decision': '决议键（list_decisions 里的）', 'dry_run': '只校验，默认 false'})
def _enact_decision(ctx, planet_id, decision: str, dry_run: bool = False) -> dict:
    r = ctx.pipe().request('decision', planet_id=int(planet_id), decision=str(decision), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}


_WAR_GOALS_PLAYER = ['wg_conquest', 'wg_subjugation', 'wg_humiliation', 'wg_tribute', 'wg_independence', 'wg_end_threat',
                     'wg_plunder', 'wg_force_ideology', 'wg_counterattack', 'wg_cleansing', 'wg_absorption', 'wg_assimilation',
                     'wg_megacorp_subjugate', 'wg_expel_corp', 'wg_hostile_takeover', 'wg_take_galatron', 'wg_impose_ideology',
                     'wg_ideological_subjugation', 'wg_proxy_war', 'wg_bring_into_the_fold', 'wg_wipe_them_out']


def _war_backers(s, cid: str) -> list[dict]:
    """对 cid 宣战时可能被拉进战争的国家（存档关系，和外交界面能看到的一致）：
    防御协定 defensive_pact、同盟 alliance、联邦成员 / 准成员、宗主 overlord、附庸 subjects；再加这些国家各自的附庸（附庸跟宗主参战）。
    游戏实际的参战规则（谁算防守方、附庸协议条款）没核对，这里列的是"有这层关系"的国家。"""
    from .localisation import render
    from .gamestate import _power_bucket, _f
    C = s.countries()
    me = str(s.player_country_id())
    known = set(map(str, s.known_country_ids()))

    def rels(x):
        c = C.get(str(x))
        return [r for r in ((c or {}).get('relations_manager') or {}).get('relation') or [] if isinstance(r, dict)] if isinstance(c, dict) else []

    def subjects(x):
        v = (C.get(str(x)) or {}).get('subjects') if isinstance(C.get(str(x)), dict) else None
        return [str(i) for i in (v if isinstance(v, list) else ([v] if v is not None else []))]

    out = {}

    def add(x, why):
        x = str(x)
        if x in (cid, me):
            return
        out.setdefault(x, []).append(why)

    for r in rels(cid):
        if r.get('defensive_pact') == 'yes':
            add(r.get('country'), 'defensive_pact')
        if r.get('alliance') == 'yes':
            add(r.get('country'), 'alliance')
    c = C.get(cid) if isinstance(C.get(cid), dict) else {}
    if c.get('overlord') is not None:
        add(c['overlord'], 'overlord')
    for x in subjects(cid):
        add(x, 'subject')
    fid = c.get('federation')
    if fid is not None:
        f = (s._section('federation') or {}).get(str(fid)) or {}
        for x in f.get('members') or []:
            add(x, 'federation_member')
        for x in f.get('associates') or []:
            add(x, 'federation_associate')
    for x in list(out):
        for y in subjects(x):
            add(y, f'subject_of_{x}')
    res = []
    for x, why in out.items():
        cc = C.get(x) if isinstance(C.get(x), dict) else {}
        res.append({'country_id': int(x), 'name': render(cc.get('name')) if x in known else '未接触国家', 'relation': why,
                    'military_power_vs_us': _power_bucket(s._military_power(x), s._military_power(me)) if x in known else None})
    return res


@action('list_country_allies', '某国的盟友（只读）：防御协定、同盟、联邦、宗主 / 附庸，以及这些国家的附庸——对它宣战时可能一起参战的国家',
        params={'country_id': '对方国家 ID（已接触）'})
def _list_country_allies(ctx, country_id) -> dict:
    s = ctx.snapshot(120)
    cid = str(int(country_id))
    if cid not in s.known_country_ids():
        raise ValueError(f'国家 {cid} 还没接触过')
    return {'country_id': int(cid), 'likely_joiners': _war_backers(s, cid)}


@action('list_war_options', '对某国现在能用哪些战争目标宣战（只读，游戏逐个校验，带被拒原因原话：停战期、缺宣战理由等）',
        params={'country_id': '对方国家 ID（已接触）'})
def _list_war_options(ctx, country_id) -> dict:
    s = ctx.snapshot(120)
    cid = str(int(country_id))
    if cid not in s.known_country_ids():
        raise ValueError(f'国家 {cid} 还没接触过')
    pipe = ctx.pipe()
    ok, no = [], {}
    for g in _WAR_GOALS_PLAYER:
        r = pipe.request('declare_war', target_country=int(cid), war_goal=g, dry_run=True)
        if r.get('game_ok'):
            ok.append(g)
        else:
            why = (r.get('output') or '').replace('game rejected the proposal: ', '')
            if why != 'unknown war goal':
                no[g] = why
    return {'country_id': int(cid), 'can_declare_with': ok, 'cannot': no,
            'likely_joiners': _war_backers(s, cid),
            'note': 'likely_joiners = 对方的防御协定 / 同盟 / 联邦 / 宗主 / 附庸（及其附庸），宣战后多半会一起打你，先比一比军力（list_countries / get_diplomacy）。'
                    'wg_conquest = 拿走宣称过的星系（先 claim_system 宣称对方的星系）；wg_subjugation = 附庸；wg_humiliation = 羞辱（要先宣布对手 / 宿敌）。'
                    '宣战：run_action declare_war {country_id, war_goal}'}


@action('declare_war', '【会改动游戏，开战！】用某个战争目标对他国宣战——和外交界面"宣战"一样（游戏校验停战期、宣战理由等；工具不白送宣战理由）',
        params={'country_id': '对方国家 ID', 'war_goal': '战争目标（list_war_options 里 can_declare_with 的，如 wg_conquest）',
                'dry_run': '只校验，默认 false'})
def _declare_war(ctx, country_id, war_goal: str, dry_run: bool = False) -> dict:
    s = ctx.snapshot(300)
    cid = str(int(country_id))
    if cid not in s.known_country_ids():
        raise ValueError(f'国家 {cid} 还没接触过')
    r = ctx.pipe().request('declare_war', target_country=int(cid), war_goal=str(war_goal), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}


@action('list_truces', '我方的停战期（只读）：和谁、从哪天起、类型、到哪天结束（停战期 10 年，defines TRUCE_YEARS）',
        params={})
def _list_truces(ctx) -> dict:
    from .localisation import render
    s = ctx.snapshot(120)
    _, c = s.country(None)
    T = s._section('truce') or {}
    names = s.countries()
    out = []
    for r in (c.get('relations_manager') or {}).get('relation') or []:
        if isinstance(r, dict) and r.get('truce') is not None:
            t = T.get(str(r['truce']))
            if not isinstance(t, dict):
                continue  # 停战已结束：关系里还留着编号，truce 段里已经没了
            sd = t.get('start_date') or ''
            end = None
            try:
                y, m, d = sd.split('.')
                end = f'{int(y) + 10}.{m}.{d}'
            except ValueError:
                pass
            out.append({'country_id': r.get('country'), 'country': render((names.get(str(r.get('country'))) or {}).get('name')),
                        'truce_type': t.get('truce_type'), 'start_date': sd, 'ends': end})
    return {'snapshot_date': s.date, 'truces': out, 'note': 'ends 按 10 年推算；游戏宣战校验会给出准确的截止日（list_war_options）'}


@action('list_claim_targets', '现在能宣称（claim）的星系（只读，游戏逐个校验）：只看离我方星系 max_jumps 跳以内、不是我方的星系。'
        '宣称花影响力，开战时用来要领土（战争目标），和平时也能挂着。带星系主人和跳数',
        params={'max_jumps': '最大跳数，默认 6'})
def _list_claim_targets(ctx, max_jumps: int = 6) -> dict:
    s = ctx.snapshot(120)
    own = set(map(str, s.owned_system_ids()))
    dist = _visible_systems(s, 30)
    cands = [sid for sid, d in dist.items() if isinstance(d, int) and 0 < d <= int(max_jumps) and str(sid) not in own]
    res = ctx.pipe().request('build_dry_batch', kind='claim', keys=','.join(map(str, cands))).get('results') or {}
    out = [{'system_id': int(sid), 'system': s._system_name(sid), 'jumps': dist[sid]} for sid in cands if (res.get(str(sid)) or {}).get('ok')]
    out.sort(key=lambda x: x['jumps'])
    reasons = {}
    for v in res.values():
        if not v.get('ok'):
            k = (v.get('msg') or '').replace('game rejected the claim: ', '')[:90]
            reasons[k] = reasons.get(k, 0) + 1
    return {'claimable': out, 'checked': len(cands), 'rejected_reasons': reasons,
            'note': '宣称：run_action claim_system {system_id}（花影响力；花费以游戏界面为准，工具暂未读出）'}


@action('claim_system', '【会改动游戏】宣称一个星系——和星系界面点"宣称"一样（花影响力，游戏校验）。战时宣称的星系才能在和约里要走',
        params={'system_id': '星系 ID（list_claim_targets 里的）', 'dry_run': '只校验，默认 false'})
def _claim_system(ctx, system_id, dry_run: bool = False) -> dict:
    r = ctx.pipe().request('claim', system_id=int(system_id), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}


def _system_owners(s) -> dict:
    """星系 → 所有者国家 ID（按星系里恒星基地的所有者：恒星基地 station 船 → 舰队 → 国家 fleets_manager）。"""
    fleet_owner = {}
    for cid, c in s.countries().items():
        if isinstance(c, dict):
            for ref in (c.get('fleets_manager') or {}).get('owned_fleets') or []:
                fleet_owner[str(ref.get('fleet') if isinstance(ref, dict) else ref)] = str(cid)
    ships = s._section('ships') or {}
    sm = (s._section('starbase_mgr') or {}).get('starbases') or {}
    out = {}
    for sysid, g in (s._section('galactic_object') or {}).items():
        if not isinstance(g, dict):
            continue
        sbs = g.get('starbases')
        sbs = sbs if isinstance(sbs, list) else ([sbs] if sbs is not None else [])
        for sb in sbs:
            st = (sm.get(str(sb)) or {}).get('station')
            o = fleet_owner.get(str((ships.get(str(st)) or {}).get('fleet')))
            if o is not None:
                out[str(sysid)] = o
                break
    return out


def _route(s, src, dst):
    """我方舰队从 src 到 dst 的超空间航道路线（BFS，按跳数）。禁行：对我方关闭边境、且没在和我方打仗的国家的星系。
    不算虫洞 / 星门 / L-gate；游戏实际按距离寻路，这里只判断"有没有路"和大致经过哪些星系。"""
    from collections import deque
    me = str(s.player_country_id())
    G = s._section('galactic_object')
    owners = _system_owners(s)
    closed, war = set(), set()
    for cid, c in s.countries().items():
        if not isinstance(c, dict):
            continue
        for r in (c.get('relations_manager') or {}).get('relation') or []:
            if isinstance(r, dict) and str(r.get('country')) == me:
                # 对方关闭边境，或对方把我方列为宿敌（游戏原话 "Borders are always closed towards rivals."，
                # 存档里没有 closed_borders 字段；2277 年 Union Snotalitvish 的 Istora 就是这样挡住舰队的）
                if r.get('closed_borders') == 'yes' or r.get('is_rival') == 'yes':
                    closed.add(str(cid))
    _, mine = s.country(me)
    for r in (mine.get('relations_manager') or {}).get('relation') or []:
        # hostile=yes 不等于交战（停战期也是 yes，2277 实测），只认 wars
        if isinstance(r, dict) and r.get('wars') is not None:
            war.add(str(r.get('country')))

    def ok(sysid):
        o = owners.get(str(sysid))
        return o is None or o == me or o in war or o not in closed

    src, dst = str(src), str(dst)
    prev = {src: None}
    q = deque([src])
    blocked_by = {}
    while q:
        cur = q.popleft()
        if cur == dst:
            break
        for h in (G.get(cur) or {}).get('hyperlane') or []:
            nxt = str(h.get('to'))
            if nxt in prev:
                continue
            if not ok(nxt):
                blocked_by.setdefault(owners.get(nxt), set()).add(nxt)
                continue
            prev[nxt] = cur
            q.append(nxt)
    if dst not in prev:
        return None, {k: sorted(v) for k, v in blocked_by.items()}, owners
    path = []
    cur = dst
    while cur is not None:
        path.append(cur)
        cur = prev[cur]
    return path[::-1], {}, owners


@action('find_route', '我方舰队能不能从 A 星系开到 B 星系（只读）：按超空间航道 BFS，避开对我方关闭边境、又没在交战的国家的星系。'
        '有路给出经过的星系（含主人）；没路说明被哪些国家的边境挡住。A / B 可以给星系 ID，也可以给舰队 ID / 星球 ID',
        params={'from_system': '起点星系 ID', 'to_system': '终点星系 ID', 'from_fleet': '或：起点 = 这支舰队所在星系',
                'to_planet': '或：终点 = 这颗星球所在星系'})
def _find_route(ctx, from_system=None, to_system=None, from_fleet=None, to_planet=None) -> dict:
    from .localisation import render
    s = ctx.snapshot(60)
    if from_fleet is not None:
        f = s._section('fleet').get(str(int(from_fleet))) or {}
        from_system = ((f.get('movement_manager') or {}).get('coordinate') or {}).get('origin')
    if to_planet is not None:
        pl = s._section('planets')['planet'].get(str(int(to_planet))) or {}
        to_system = (pl.get('coordinate') or {}).get('origin')
    if from_system is None or to_system is None:
        raise ValueError('要给 from_system / from_fleet 和 to_system / to_planet')
    path, blocked, owners = _route(s, from_system, to_system)
    names = s.countries()
    cname = lambda o: render((names.get(str(o)) or {}).get('name')) if o else None  # noqa: E731
    if path is None:
        return {'reachable': False, 'from': s._system_name(from_system), 'to': s._system_name(to_system),
                'blocked_by': [{'country_id': o, 'country': cname(o), 'systems_seen': len(v)} for o, v in blocked.items()],
                'note': '没有不经过关闭边境的航道。办法：外交让对方开放边境（action_open_borders 由对方决定）/ 与其交战 / 走别的路'}
    out = {'reachable': True, 'jumps': len(path) - 1,
           'path': [{'system_id': int(x), 'system': s._system_name(x), 'owner': cname(owners.get(x))} for x in path]}
    # 路上有非帝国（怪物 / 事件 / 海盗…）的军用舰队：民用船（建造 / 科学 / 殖民）下前哨 / 建站等指令时游戏寻路会绕开，
    # 绕不开就报 "There is no route for the selected fleet to reach this system."（2226.12 大臣报：Ijax 里事件陨石 asteroid_faction
    # 挡住 Ampal Dir 唯一出口，建造船 Amazon 对 4 个目标都报没路，移动命令 dry-run 却通过、本工具也说可达）
    hz = _hostile_presence(s, set(str(x) for x in path))
    if hz:
        out['hostile_fleets_on_path'] = hz
        out['warning'] = '路上有非帝国的军用舰队：军舰能走，民用船的建造 / 勘测指令很可能报"没路"（游戏寻路避开敌对舰队）'
    return out


def _hostile_presence(s, systems: set) -> list:
    """这些星系里非帝国（type 不是 default）国家的军用舰队（怪物、事件陨石、海盗…）。只看存档位置，不判断外交关系。"""
    from .localisation import render
    owner = {}
    for cid, c in s.countries().items():
        if isinstance(c, dict) and c.get('type') not in ('default', None):
            for ref in _as_list_any((c.get('fleets_manager') or {}).get('owned_fleets')):
                owner[str(ref.get('fleet') if isinstance(ref, dict) else ref)] = (cid, c.get('type'), render(c.get('name')))
    out = []
    for fid, f in (s._section('fleet') or {}).items():
        if fid not in owner or not isinstance(f, dict) or f.get('ship_class') != 'shipclass_military':
            continue
        mm = f.get('movement_manager') or {}
        sysid = str((mm.get('coordinate') or {}).get('origin'))
        if sysid in systems:
            out.append({'fleet_id': int(fid), 'name': render(f.get('name')), 'owner_type': owner[fid][1], 'owner': owner[fid][2],
                        'system_id': int(sysid), 'system': s._system_name(sysid), 'military_power': _f_float(f.get('military_power')),
                        'moving_until': (mm.get('path') or {}).get('date') if mm.get('state') != 'move_idle' else None})
    return out


@action('build_defense_platform', '【会改动游戏】在恒星基地造防御平台——和恒星基地"Defenses"页签点平台设计一样（游戏校验花费 / 平台上限，扣合金）。'
        '2026-12-02 更正：平台走普通造船命令（船坞 + 平台设计），花费与界面一致（Brooklyn-class 450 合金）',
        params={'starbase_id': '我方恒星基地 ID', 'ship_size': 'military_station_small / medium / large，默认 small',
                'dry_run': '只校验，默认 true'})
def _build_defense_platform(ctx, starbase_id, ship_size: str = 'military_station_small', dry_run: bool = True) -> dict:
    # 【坑】原来走 sub_bd6140（0x548 可建造项）：那是"按设计造恒星基地"，只接受 starbase_* 设计（outpost 100 / starport 250 合金），
    # 对平台设计在可建造项 vtbl[0x60]（按设计的舰船尺寸找恒星基地等级）里无原因失败。平台其实就是船：build_ship + 平台设计。
    ds = [d for d, sz in _designs_of(ctx.snapshot(60)) if sz == ship_size]
    if not ds:
        raise ValueError(f'本国没有 {ship_size} 的设计')
    r = ctx.pipe().request('build_ship', starbase_id=int(starbase_id), design_id=ds[-1], dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'design_id': ds[-1], 'dry_run': bool(dry_run)}


@action('offer_peace', '【会改动游戏】向交战主国求和——和战争界面"发送和谈提议"一样（游戏校验，对方 AI 决定接不接受）。'
        '目前只开放"维持现状"（status quo）；投降类条款含义还没核实（可能等于接受对方战争目标），先不开放',
        params={'country_id': '对方主战国 ID（list_wars 里 role=primary 的那个）', 'dry_run': '只校验，默认 false'})
def _offer_peace(ctx, country_id, dry_run: bool = False) -> dict:
    wars = _list_wars(ctx, 300).get('wars') or []
    cid = str(int(country_id))
    ok_targets = set()
    for w in wars:
        enemy = w['defenders'] if w['our_side'] == 'attacker' else w['attackers']
        ok_targets |= {str(x['country_id']) for x in enemy if x.get('role') == 'primary'}
    if not wars:
        raise ValueError('快照里我方没有战争（如果刚开战，先刷新快照）')
    if cid not in ok_targets:
        raise ValueError(f'只能向交战的对方主战国求和：{sorted(ok_targets)}')
    r = ctx.pipe().request('offer_peace', target_country=int(cid), term=0, dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'term': 'status_quo', 'dry_run': bool(dry_run)}


@action('list_ground_forces', '地面防御（只读）：我方每颗星球上的陆军（数量、血量、类型），已经登陆到我方星球的外国陆军，'
        '以及载在外国舰船上的陆军（运兵舰，按所在星系，只列我方视野内）。招募用 list_army_options / recruit_army',
        params={'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_ground_forces(ctx, max_age_s: float = 60) -> dict:
    from collections import defaultdict
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    planets = s._section('planets')['planet']
    col2planet = {str(p.get('colony')): (pid, p) for pid, p in planets.items()
                  if isinstance(p, dict) and p.get('colony') is not None}
    ships = s._section('ships') or {}
    fleets = s._section('fleet') or {}
    seen = _visible_systems(s, 1)
    ours = defaultdict(lambda: {'armies': 0, 'health': 0.0, 'max_health': 0.0, 'types': defaultdict(int)})
    landed, embarked = [], defaultdict(lambda: {'armies': 0, 'health': 0.0})
    for aid, a in (s._section('army') or {}).items():
        if not isinstance(a, dict):
            continue
        owner = str(a.get('owner'))
        hp, mx = float(a.get('health') or 0), float(a.get('max_health') or 0)
        col = str(a.get('colony')) if a.get('colony') is not None else None
        if col and col in col2planet:
            pid, p = col2planet[col]
            if owner == me:
                o = ours[pid]
                o['armies'] += 1
                o['health'] += hp
                o['max_health'] += mx
                o['types'][a.get('type')] += 1
                o['name'] = _planet_label(p)
            elif str(p.get('owner')) == me:
                landed.append({'army_id': aid, 'owner': owner, 'type': a.get('type'), 'health': hp, 'planet_id': int(pid),
                               'planet': _planet_label(p)})
        elif a.get('ship') is not None and owner != me:
            sh = ships.get(str(a.get('ship'))) or {}
            fl = fleets.get(str(sh.get('fleet'))) or {}
            sysid = ((fl.get('movement_manager') or {}).get('coordinate') or {}).get('origin')
            if sysid is not None and str(sysid) in seen:
                key = (owner, str(sh.get('fleet')), str(sysid))
                embarked[key]['armies'] += 1
                embarked[key]['health'] += hp
    return {
        'snapshot_date': s.date,
        'our_planets': [{'planet_id': int(pid), 'name': o.get('name'), 'armies': o['armies'], 'health': round(o['health']),
                         'max_health': round(o['max_health']), 'types': dict(o['types'])} for pid, o in ours.items()],
        'enemy_landed_on_our_planets': landed,
        'foreign_armies_in_transports_nearby': [{'owner': k[0], 'fleet_id': k[1], 'system_id': k[2], 'system': s._system_name(k[2]),
                                                 'armies': v['armies'], 'health': round(v['health'])} for k, v in embarked.items()],
        'note': '入侵：对方陆军总血量 > 我方星球陆军总血量时容易失守。我方舰队把运兵舰打掉最有效（attack_fleet / move_fleet）',
    }


def _army_type_keys(game_dir) -> list[str]:
    """common/armies 里的陆军类型键（防御 / 突击两个文件；事件、占领陆军不能招）。"""
    import re
    keys = []
    for name in ('00_defense_armies.txt', '01_assault_armies.txt'):
        f = game_dir / 'common' / 'armies' / name
        if f.exists():
            keys += re.findall(r'^([A-Za-z0-9_]+)\s*=\s*\{', f.read_text(encoding='utf-8-sig', errors='replace'), re.M)
    return list(dict.fromkeys(keys))


def _founder_species(ctx) -> int:
    _, c = ctx.snapshot(300).country(None)
    return int(c.get('founder_species_ref') or 0)


@action('list_army_options', '某颗我方星球现在能招哪些陆军（只读，游戏校验逐个 dry-run，带花费）。兵源默认创始物种',
        params={'planet_id': '我方星球 ID', 'species_id': '兵源物种 ID，默认创始物种'})
def _list_army_options(ctx, planet_id, species_id=None) -> dict:
    sp = int(species_id) if species_id is not None else _founder_species(ctx)
    keys = _army_type_keys(ctx.config.GAME_DIR)
    pipe = ctx.pipe()
    out = []
    for k in keys:
        r = pipe.build_army(int(planet_id), k, sp, dry_run=True)
        if r.get('game_ok'):
            out.append({'type': k, 'detail': r.get('output')})
    return {'planet_id': int(planet_id), 'species_id': sp, 'recruitable': out, 'checked': len(keys),
            'note': '招募：run_action recruit_army {planet_id, army_type, count}。突击陆军（assault_army）才能上运兵船去入侵；'
                    '防御陆军只守本星球（本帝国界面目前只给突击陆军）'}


@action('embark_armies', '【会改动游戏】把我方星球地表上的突击陆军送进轨道、编成运兵舰队——和星球陆军页"Embark"一样（游戏校验；防御陆军不能上船）。'
        '之后用 move_fleet 开过去、land_armies 登陆',
        params={'planet_id': '我方星球 ID', 'count': '上几支，默认全部突击陆军', 'dry_run': '只校验，默认 false'})
def _embark_armies(ctx, planet_id, count=None, dry_run: bool = False) -> dict:
    s = ctx.snapshot(60)
    pl = s._section('planets')['planet'].get(str(int(planet_id))) or {}
    col = str(pl.get('colony'))
    me = str(s.player_country_id())
    ids = [k for k, a in (s._section('army') or {}).items() if isinstance(a, dict) and str(a.get('owner')) == me
           and str(a.get('colony')) == col and a.get('type') == 'assault_army']
    if not ids:
        raise ValueError(f'星球 {planet_id} 地表没有我方突击陆军')
    if count is not None:
        ids = ids[:int(count)]
    r = ctx.pipe().request('embark_armies', army_ids=','.join(ids), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'armies': len(ids), 'dry_run': bool(dry_run),
            'note': '上船后在 list_fleets 里找新的 shipclass_transport 舰队'}


@action('recruit_army', '【会改动游戏】招募陆军——和星球界面陆军页点招募一样：进该星球建造队列，扣矿物（突击陆军 100 矿物）。'
        '造好后出现在星球上；突击陆军可上运兵船入侵。dry_run=true 只校验',
        params={'planet_id': '我方星球 ID', 'army_type': '陆军类型，默认 assault_army（list_army_options 里的）',
                'count': '招几支，默认 1（最多 20）', 'species_id': '兵源物种 ID，默认创始物种', 'dry_run': '只校验，默认 false'})
def _recruit_army(ctx, planet_id, army_type: str = 'assault_army', count=1, species_id=None, dry_run: bool = False) -> dict:
    n = int(count)
    if not 1 <= n <= 20:
        raise ValueError('count 须在 1–20 之间')
    sp = int(species_id) if species_id is not None else _founder_species(ctx)
    pipe = ctx.pipe()
    if dry_run:
        r = pipe.build_army(int(planet_id), str(army_type), sp, dry_run=True)
        return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': True}
    done, last = 0, None
    for _ in range(n):
        last = pipe.build_army(int(planet_id), str(army_type), sp, dry_run=False)
        if not last.get('game_ok'):
            break
        done += 1
    return {'ok': done == n, 'queued': done, 'requested': n, 'output': (last or {}).get('output'), 'species_id': sp}


# ---------------- 游戏生命周期：存档 / 读档 / 回主菜单 / 开新局（2026-11-30） ----------------

def _lifecycle(pipe) -> dict:
    import json as _json
    return _json.loads(pipe.request('lifecycle_status').get('output') or '{}')


def _save_meta(path) -> dict:
    import zipfile
    out = {}
    try:
        with zipfile.ZipFile(path) as z:
            text = z.read('meta').decode('utf-8', 'replace')
        for line in text.splitlines():
            if '=' in line and line[:1] not in ' \t{}':
                k, v = line.split('=', 1)
                if k in ('name', 'date', 'version'):
                    out[k] = v.strip().strip('"')
    except Exception as e:  # 云存档占位 / 写到一半
        out['error'] = str(e)
    return out


def _all_saves() -> list:
    from . import config
    rows = []
    for p in config.SAVE_DIR.glob('*/*.sav'):
        st = p.stat()
        rows.append({'save': f'{p.parent.name}/{p.name}', 'mtime': st.st_mtime, 'size_kb': st.st_size // 1024, '_path': p})
    rows.sort(key=lambda r: r['mtime'], reverse=True)
    return rows


@action('list_saves', '本地存档列表（只读）：最新的在前，带存档名、帝国名、游戏日期。云存档不在本地，列不出来',
        params={'limit': '最多列多少个，默认 20', 'folder': '只看这个帝国文件夹（save 字段斜杠前那段）'})
def _list_saves(ctx, limit: int = 20, folder: str | None = None) -> dict:
    import time as _t
    rows = [r for r in _all_saves() if not folder or r['save'].split('/')[0] == folder][: int(limit)]
    out = []
    for r in rows:
        m = _save_meta(r['_path'])
        out.append({'save': r['save'], 'empire': m.get('name'), 'game_date': m.get('date'),
                    'saved_at': _t.strftime('%Y-%m-%d %H:%M', _t.localtime(r['mtime'])), 'size_kb': r['size_kb']})
    return {'saves': out, 'note': '读档：run_action load_game {save, confirm:true}（会重启游戏）'}


@action('save_game', '【会写存档文件】存一个本地存档（不走云存档），放在当前帝国的存档文件夹里，和界面"存档"一样',
        params={'name': '存档名（不含 .sav；不能有 \\ / : * ? " < > |）', 'overwrite': '同名存档已存在时覆盖，默认 false'})
def _save_game(ctx, name: str, overwrite: bool = False) -> dict:
    import time as _t
    pipe = ctx.pipe()
    before = {r['save']: r['mtime'] for r in _all_saves()}
    r = pipe.request('save_game', name=str(name), overwrite=bool(overwrite))
    out = r.get('output') or ''
    if not r.get('game_ok'):
        return {'ok': False, 'output': out}
    if out.endswith('returned 1)'):
        return {'ok': False, 'output': out, 'error': f'存档 {name}.sav 已存在；要覆盖请加 overwrite=true'}
    t0 = _t.time()
    while _t.time() - t0 < 60:  # 游戏后台线程写文件
        _t.sleep(1)
        for row in _all_saves():
            if row['save'].endswith('/' + str(name) + '.sav') and row['mtime'] != before.get(row['save']):
                _t.sleep(1)
                return {'ok': True, 'save': row['save'], 'meta': _save_meta(row['_path'])}
    return {'ok': False, 'output': out, 'error': '60 秒内没看到存档文件（游戏返回值含义未全核对）'}


@action('exit_to_menu', '【会改动游戏】退出当前这局回到主菜单（= 界面 Resign → Exit to Menu）。不会自动存档，先 save_game',
        params={'confirm': '必须为 true（防误调）'})
def _exit_to_menu(ctx, confirm: bool = False) -> dict:
    import time as _t
    if not confirm:
        return {'ok': False, 'error': '会离开当前这局；先 save_game，再带 confirm=true 调用'}
    pipe = ctx.pipe()
    r = pipe.request('exit_to_menu')
    if not r.get('game_ok'):
        return {'ok': False, 'output': r.get('output')}
    for _ in range(30):
        _t.sleep(1)
        if _lifecycle(pipe).get('state') == 'front_end':
            return {'ok': True, 'state': 'front_end'}
    return {'ok': False, 'error': '30 秒内没回到主菜单', 'state': _lifecycle(pipe).get('state')}


@action('new_game', '【会改动游戏】在主菜单开新局：点 New Game → Select（列表默认的帝国 = 联合国 UNE）→ Play。'
        '难度 / 铁人 / 星系大小 / 胜利年份沿用游戏记住的上次设置（现在：ensign、非铁人、medium、victory_year 300），开局后读出来给你核对。'
        '会短暂把游戏窗口切到前台并点鼠标。在局里时先 save_game + exit_to_menu',
        params={})
def _new_game(ctx) -> dict:
    import re as _re
    import time as _t
    from . import game_ui
    from .localisation import render
    pipe = ctx.pipe()
    st = _lifecycle(pipe).get('state')
    if st != 'front_end':
        return {'ok': False, 'error': f'不在主菜单（state={st}）；先 save_game + exit_to_menu'}
    res = game_ui.new_game_from_menu(pipe)
    if not res.get('ok'):
        return res
    _t.sleep(2)
    # 开局介绍窗口（"<Origin> … BEGIN!"，interface/start_screen.gui，BEGIN = shortCut RETURN）以前每局都没关（2026-12-01 皇帝发现）。
    # 刚进局时最上层就是它，往游戏窗口投递一次 RETURN 关掉（PostMessage，不抢焦点）
    try:
        from . import keyboard
        hwnd = keyboard.find_game_window()
        if hwnd:
            _t.sleep(1.5)
            keyboard.post_key(hwnd, 0x0D, 0x1C)
            res.setdefault('steps', []).append('closed the origin intro window (posted RETURN)')
    except Exception as e:  # noqa: BLE001
        res.setdefault('steps', []).append(f'could not close the intro window: {e}')
    s = ctx.snapshot(0)
    me = s.player_country_id()
    settings = {}
    try:
        text = s.path.read_text('utf-8', errors='replace')
        i = text.find('victory_year=')
        blk = text[max(0, i - 2500): i + 40]
        for k in ('difficulty', 'ironman', 'victory_year', 'aggressiveness'):
            m = _re.search(r'\b' + k + r'=(\S+)', blk)
            if m:
                settings[k] = m.group(1)
    except Exception as e:
        settings['error'] = str(e)
    if me is None:
        res.update({'ok': False, 'error': '开局了但没有玩家国家（观察者局）：选帝国那一下可能没点中'})
        return res
    _, c = s.country(me)
    res.update({'date': s.date, 'player_country': me, 'empire': render(c.get('name')), 'settings': settings})
    return res


@action('load_game', '【会改动游戏，重启游戏】读一个本地存档：退回主菜单 → 关游戏 → 带 -quick=存档 重新启动游戏直接读档（实测约 40 秒进局）。'
        '当前这局没存的进度会丢，先 save_game。公平：只用于崩溃 / 换局恢复，不用来悔棋',
        params={'save': 'list_saves 里的 save 字段（文件夹/文件名.sav）', 'confirm': '必须为 true'})
def _load_game(ctx, save: str, confirm: bool = False) -> dict:
    import os
    import subprocess
    import time as _t
    from . import config, keyboard
    if not confirm:
        return {'ok': False, 'error': '会关掉并重启游戏；当前进度先 save_game，再带 confirm=true 调用'}
    target = next((r for r in _all_saves() if r['save'] == str(save).replace('\\', '/')), None)
    if not target:
        return {'ok': False, 'error': f'没有这个本地存档：{save}（看 list_saves）'}
    meta = _save_meta(target['_path'])
    # 防并发：2026-11-30 大臣和我同时调 load_game，起了两个游戏进程，两个都开着管道、请求随机落到其中一个。
    import tempfile
    lock = os.path.join(tempfile.gettempdir(), 'stellaris_mcp_load_game.lock')
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
    except FileExistsError:
        if _t.time() - os.path.getmtime(lock) < 600:
            return {'ok': False, 'error': '另一个 load_game 正在进行（10 分钟内的锁）；等它结束'}
        os.remove(lock)
        return {'ok': False, 'error': '清掉了过期的 load_game 锁，请重试'}
    try:
        return _load_game_locked(ctx, target, meta)
    finally:
        try:
            os.remove(lock)
        except OSError:
            pass


def _launch_detached(argv: list, cwd: str) -> str:
    """在我们的进程树 / 作业对象之外启动游戏。
    【根因，2026-12-02】大臣 2410–2411 两次 load_game 后游戏 1–2 分钟内消失（桥接日志没有 detached、没有崩溃转储 = 被 TerminateProcess）：
    mcp Python SDK（mcp/os/win32/utilities.py）把 stdio 服务器放进 KILL_ON_JOB_CLOSE、不许脱离的作业对象，服务器 Popen 出来的游戏也在里面；
    大臣用 mcpcall.py 一次一个服务器，调用结束 → 作业关闭 → 游戏被一起杀掉（时间点正好是 load_game 返回后）。
    办法：写个 .bat 交给 explorer.exe 打开（真正启动发生在资源管理器外壳进程里，不在我们的作业里）。"""
    import os
    import subprocess
    import tempfile
    # 【实测 2026-12-02】CREATE_BREAKAWAY_FROM_JOB 在嵌套作业里"成功"但孙进程照样被杀，所以直接走 explorer（实测作业关闭后存活）
    bat = os.path.join(tempfile.gettempdir(), 'stellaris_mcp_launch.bat')
    quoted = ' '.join(f'"{a}"' if ' ' in a else a for a in argv[1:])
    with open(bat, 'w', encoding='ascii', errors='replace', newline='') as fh:
        fh.write('@echo off' + chr(13) + chr(10) + f'cd /d "{cwd}"' + chr(13) + chr(10) + f'start "" "{argv[0]}" {quoted}' + chr(13) + chr(10))
    subprocess.Popen(['explorer.exe', bat], close_fds=True)
    return 'launched via explorer.exe (outside our job object)'


def _game_processes() -> int:
    import subprocess
    out = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq stellaris.exe', '/NH'], capture_output=True, text=True).stdout
    return out.lower().count('stellaris.exe')


def _load_game_locked(ctx, target, meta) -> dict:
    import subprocess
    import time as _t
    from . import config, keyboard
    pipe = ctx.pipe()
    steps = []
    try:
        if _lifecycle(pipe).get('state') == 'in_game':
            pipe.request('exit_to_menu')
            for _ in range(30):
                _t.sleep(1)
                if _lifecycle(pipe).get('state') == 'front_end':
                    break
            steps.append('exited to menu')
    except Exception as e:
        steps.append(f'exit skipped: {e}')
    hwnd = keyboard.find_game_window()
    if hwnd:
        keyboard.user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
        steps.append('sent WM_CLOSE')
    t0 = _t.time()
    while keyboard.find_game_window() and _t.time() - t0 < 90:
        _t.sleep(1)
    if keyboard.find_game_window():
        return {'ok': False, 'steps': steps, 'error': '90 秒内游戏没退出（可能弹了确认框）'}
    t0 = _t.time()
    while _game_processes() and _t.time() - t0 < 60:  # 窗口没了进程可能还在收尾
        _t.sleep(1)
    if _game_processes():
        return {'ok': False, 'steps': steps, 'error': '游戏进程还在，不重复启动（避免两个游戏同时开着）'}
    steps.append('game closed')
    _t.sleep(3)
    # 启动参数 -quick=<存档目录下的相对路径>：命令行解析 sub_166920 把它写进"待读存档"全局（0x2a29bc0），前端每帧更新 sub_9cc410 读到后直接读档。
    # （-continuelastsave 读 continue_game.json，那个文件平时被 debug_dumpgamestate 改成 dump_mcp.sav.txt，实测不读档。）
    exe = config.GAME_DIR / 'stellaris.exe'
    # 【根因，2026-12-02】前端更新 sub_9cc410 在 0x9cccf8 一带：全局开关 0x2a296d8 为真时读 continue_game.json（sub_a7f700，解析出 title / desc / date
    # 就置"有继续"），然后**用它的 title 覆盖 -quick 的待读存档路径**（0x9cce74 → 0x2a29bc0）。我们每次 debug_dumpgamestate 都会把 continue_game.json
    # 改成 save games/dump_mcp.sav.txt，所以 -quick 读的其实是最近一次导出（大臣 2412 报：怎么读都回到 2412.02.24 = 当时的导出）。
    # 这个开关当时是 1（运行中的游戏命令行里没有 -continuelastsave，开关含义未查清）。办法：启动前把 continue_game.json 指向要读的存档，两条路都读它。
    try:
        import json as _json
        cg = config.USER_DIR / 'continue_game.json' if hasattr(config, 'USER_DIR') else None
        if cg is None:
            from pathlib import Path as _P
            cg = _P.home() / 'Documents' / 'Paradox Interactive' / 'Stellaris' / 'continue_game.json'
        cg.write_text(_json.dumps({'title': 'save games/' + target['save'], 'desc': meta.get('name') or '', 'date': meta.get('date') or ''},
                                  ensure_ascii=False, indent='	'), 'utf-8')
        steps.append('continue_game.json -> ' + target['save'])
        # Leashes / escorts refer to fleets of the timeline we are leaving; stale entries would drag fleets around after the load
        for pth in (_leash_path(), _escort_path()):
            if pth.exists():
                pth.write_text('{}', 'utf-8')
        steps.append('cleared pursuit leashes and escorts')
    except Exception as e:  # noqa: BLE001
        steps.append(f'could not rewrite continue_game.json: {e}')
    steps.append(_launch_detached([str(exe), '-gdpr-compliant', '-quick=' + target['save']], str(config.GAME_DIR)))
    steps.append('launched with -quick=' + target['save'])
    t0 = _t.time()
    state = None
    while _t.time() - t0 < 240:
        _t.sleep(3)
        try:
            state = _lifecycle(pipe).get('state')
            if state == 'in_game':
                break
        except Exception:
            pass
    else:
        return {'ok': False, 'steps': steps, 'error': f'4 分钟内没进局（state={state}）'}
    steps.append(f'in game after {_t.time() - t0:.0f}s')
    hwnd = keyboard.find_game_window()
    if hwnd:  # 后台启动的游戏会最小化
        keyboard.user32.ShowWindow(hwnd, 9)
    s = None
    for _ in range(5):  # 刚进局时导出存档偶尔访问冲突（被 SEH 兜住），稍等重试
        _t.sleep(4)
        try:
            s = ctx.snapshot(0)
            break
        except Exception as e:
            steps.append(f'snapshot retry: {e}')
    if s is None:
        return {'ok': False, 'steps': steps, 'error': '进局了但读不到游戏状态'}
    ok = s.date == meta.get('date')
    return {'ok': ok, 'steps': steps, 'loaded_date': s.date, 'expected_date': meta.get('date'), 'save': target['save'],
            'note': None if ok else '日期对不上：游戏读的可能不是这个存档'}


# ---------------- 银河议会（Galactic Community） ----------------
# 存档：顶层 galactic_community = {members, proposed（提案队列，决议 ID）, voting（正在表决的决议 ID，没有就不写）, passed / laws,
# council, focus, cooldown, election, community_formed, category_timers, type_timers …}；顶层 resolution = {ID: {type, country（提案国）,
# supporters, opponents, abstain …}}。【2026-11-30 第 4 局 2252.04 实看】members / proposed / emissaries / focus / cooldown / community_formed
# 和 resolution.{type, country, supporters}；voting / opponents / laws 等键名来自游戏可执行文件里的字符串，还没在存档里见过。
# 外交权重（diplomatic weight）不在存档里（游戏实时算），TODO(RE)：从内存读。
_RESOLUTION_DEFS: dict = {}


def _as_list_any(x) -> list:
    if x is None:
        return []
    return list(x) if isinstance(x, list) else [x]


def _f_int(x):
    try:
        return int(float(x))
    except (TypeError, ValueError):
        return None


def _strip_fmt_any(t):
    import re
    if not t:
        return t
    return re.sub(r'§.|£\w+£', '', t)


# 已装 DLC（游戏目录 dlc/ 下的文件夹名）。脚本里的 DLC 触发器（has_federations_dlc、has_nemesis …）按名字里的关键词对应；
# 对不上的一律当没装（宁可拦）。2026-11-30 本机只有 dlc013_horizon_signal、dlc014_utopia，脚本里没有对应它们的触发器。
_DLC_ALIAS = {'ancrel': 'ancient_relics', 'paragon': 'paragons', 'force_of_will': 'force_of_will', 'nemesis': 'nemesis',
              'lithoids': 'lithoids', 'megacorp': 'megacorp', 'overlord': 'overlord'}


def _installed_dlc_folders() -> list:
    from . import config
    d = config.GAME_DIR / 'dlc'
    return [x.name.lower() for x in d.iterdir()] if d.is_dir() else []


def _dlc_trigger_installed(trigger: str) -> bool:
    tok = trigger[len('has_'):]
    if tok.endswith('_dlc'):
        tok = tok[:-len('_dlc')]
    if tok.startswith('nemesis'):  # has_nemesis_or_control_fragment 等脚本触发器
        tok = 'nemesis'
    tok = _DLC_ALIAS.get(tok, tok)
    return any(tok in f for f in _installed_dlc_folders())


def _dlc_requirements(block) -> list:
    """potential 里要求"= yes"的 DLC 触发器名。"""
    import re
    return sorted(set(re.findall(r"'(has_(?:\w+_dlc|nemesis\w*|ancrel|lithoids))': 'yes'", str(block))))


def _resolution_defs() -> dict:
    """common/resolutions + resolution_categories + static_modifiers：{键: {category, group, level, cost_influence, target, modifiers}}"""
    if _RESOLUTION_DEFS:
        return _RESOLUTION_DEFS
    import re
    from . import config
    from .clausewitz import parse_bytes
    gd = config.GAME_DIR / 'common'
    num = re.compile(r'^(@\w+)\s*=\s*(-?[\d.]+)', re.M)
    vars_ = {}
    for f in sorted((gd / 'scripted_variables').glob('*.txt')):
        vars_.update(dict(num.findall(f.read_bytes().decode('utf-8-sig', errors='ignore'))))

    def load(folder):
        out = {}
        for f in sorted((gd / folder).glob('*.txt')):
            raw = f.read_bytes()
            local = dict(vars_)
            local.update(dict(num.findall(raw.decode('utf-8-sig', errors='ignore'))))
            try:
                d = parse_bytes(raw)
            except Exception:  # noqa: BLE001
                continue
            if isinstance(d, dict):
                for k, v in d.items():
                    if isinstance(v, dict):
                        out[k] = (v, local)
        return out

    cats = {}
    for ck, (cv, _) in load('resolution_categories').items():
        for t in _as_list_any(cv.get('resolution_types')):
            cats[str(t)] = (ck, cv.get('group'))
    mods = {k: v for k, (v, _) in load('static_modifiers').items()}
    for k, (v, local) in load('resolutions').items():
        if not k.startswith('resolution_'):
            continue
        res = v.get('resources') if isinstance(v.get('resources'), dict) else {}
        cost = (res.get('cost') or {}).get('influence') if isinstance(res.get('cost'), dict) else None
        if isinstance(cost, str):
            cost = local.get(cost, cost)
        try:
            cost = float(cost) if cost is not None else None
        except (TypeError, ValueError):
            pass
        m = {}
        for mk in (v.get('modifier') if isinstance(v.get('modifier'), dict) else {}):
            sm = mods.get(mk)
            if isinstance(sm, dict):
                m.update({a: b for a, b in sm.items() if not isinstance(b, dict)})
        cat, group = cats.get(k, (None, None))
        req = _dlc_requirements(v.get('potential'))
        # 近似：要求的 DLC 里装了任意一个就算满足（potential 里多是 OR）；一个都没装 = 不可能提
        _RESOLUTION_DEFS[k] = {'category': cat, 'group': group, 'level': v.get('level'), 'cost_influence': cost,
                               'target': v.get('target') == 'yes', 'modifiers': m or None,
                               'requires_dlc': req or None, 'dlc_ok': (not req) or any(_dlc_trigger_installed(t) for t in req)}
    return _RESOLUTION_DEFS


def _resolution_row(s, rid, names) -> dict:
    from .localisation import table
    r = (s._section('resolution') or {}).get(str(rid))
    if not isinstance(r, dict):
        return {'resolution_id': int(rid), 'missing': True}
    t = r.get('type')
    loc = table()
    d = _resolution_defs().get(t, {})

    def who(key):
        return [{'country_id': int(c), 'country': names.get(str(c))} for c in _as_list_any(r.get(key))]
    row = {'resolution_id': int(rid), 'type': t, 'name': _strip_fmt_any(loc.get(t)), 'desc': _strip_fmt_any(loc.get(f'{t}_desc')),
           'proposer_id': int(r['country']) if r.get('country') is not None else None,
           'proposer': names.get(str(r.get('country'))),
           'supporters': who('supporters'), 'opponents': who('opponents'), 'abstain': who('abstain'),
           'category': d.get('category'), 'cost_influence': d.get('cost_influence'), 'modifiers': d.get('modifiers')}
    extra = {k: v for k, v in r.items() if k not in ('type', 'country', 'supporters', 'opponents', 'abstain')}
    if extra:
        row['other_fields'] = extra
    return row


@action('galactic_community', '银河议会（只读）：成员、正在表决的决议（谁支持 / 反对 / 弃权）、提案队列、已通过的法律、议会状态（重心 / 冷却天数）、'
        '我方是否成员；available=true 时另列游戏里全部决议类型（名字、类别、花费、效果修正），供提案参考（是否满足条件游戏会在提交时校验）',
        params={'available': '是否列出全部决议类型（默认 false）', 'category': '只列这个类别（如 resolution_category_commerce）',
                'include_unavailable': '也列出需要没装 DLC 的决议（默认 false，不列）',
                'max_age_s': '快照最大陈旧秒数，默认 60'})
def _galactic_community(ctx, available: bool = False, category: str | None = None, max_age_s: float = 60,
                        include_unavailable: bool = False) -> dict:
    from .localisation import render, table
    s = ctx.snapshot(max_age_s)
    gc = s._section('galactic_community') or {}
    names = {str(k): render(v.get('name')) for k, v in s.countries().items() if isinstance(v, dict)}
    me = str(s.player_country_id())
    members = [str(m) for m in _as_list_any(gc.get('members'))]
    out = {'formed': gc.get('community_formed'), 'we_are_member': me in members,
           'members': [{'country_id': int(m), 'country': names.get(m)} for m in members],
           'focus': gc.get('focus'), 'cooldown_days': _f_int(gc.get('cooldown')), 'election_days': _f_int(gc.get('election')),
           'vote_days_left': _f_int(gc.get('days')) if gc.get('voting') is not None else None,
           'voting': [_resolution_row(s, r, names) for r in _as_list_any(gc.get('voting'))],
           'proposed': [_resolution_row(s, r, names) for r in _as_list_any(gc.get('proposed'))]}
    for k in ('passed', 'laws', 'council', 'council_established', 'category_timers', 'type_timers', 'emissaries', 'emergency_fund'):
        if gc.get(k) is not None:
            out[k] = gc.get(k)
    favors = [{'country_id': int(r['country']), 'country': names.get(str(r['country'])), 'num_favors': _f_int(r.get('num_favors'))}
              for r in s._relations(me) if r.get('num_favors') not in (None, '0') and r.get('country') is not None]
    if favors:
        out['favors_raw'] = favors
    out['diplomatic_weight'] = None
    for row in out['voting']:  # 表决中：supporters / opponents / abstain 就是已投的票
        row['our_vote'] = ('support' if any(x['country_id'] == int(me) for x in row['supporters']) else
                           'oppose' if any(x['country_id'] == int(me) for x in row['opponents']) else
                           'abstain' if any(x['country_id'] == int(me) for x in row['abstain']) else None)
    for row in out['proposed']:
        row['our_stance'] = ('support' if any(x['country_id'] == int(me) for x in row['supporters']) else
                             'oppose' if any(x['country_id'] == int(me) for x in row['opponents']) else None)
    out['notes'] = ['voting 为空 = 现在没有决议在表决（cooldown_days 是休会剩余天数，之后队列里支持最多的上会，表决期 1440 天）；'
                    'vote_days_left = 当前表决剩余天数',
                    '外交权重游戏实时算、不在存档里，暂不可读（TODO(RE)）',
                    '投票 / 对提案表态 / 提新决议：run_action galactic_community_act']
    if available:
        loc = table()
        rows = []
        for k, d in sorted(_resolution_defs().items()):
            if category and d.get('category') != category:
                continue
            if not d.get('dlc_ok') and not include_unavailable:
                continue
            rows.append({'type': k, 'name': _strip_fmt_any(loc.get(k)), **d})
        out['resolution_types'] = rows
    return out


@action('galactic_community_act', '【dry_run=false 时会改动游戏】银河议会操作（和界面同一套命令，游戏校验并给出拒绝原因）。'
        'what：vote_support / vote_oppose / vote_abstain = 给正在表决的决议投票（resolution_id 默认取当前表决的那个）；'
        'support / oppose / abstain = 对提案队列里的决议表态（影响谁先上会）；propose = 提新决议（type = 决议键，只支持无目标决议，花影响力）。'
        '注意：游戏对 propose 的校验只查成员 / 已有待决提案 / 已被提过 / 类别冷却，【不查决议自己的 allow 条件】'
        '（如废除一条没通过的法律也会说接受）——提之前自己确认条件',
        params={'what': 'vote_support / vote_oppose / vote_abstain / support / oppose / abstain / propose',
                'resolution_id': '决议 ID（galactic_community 返回里的 resolution_id）', 'type': 'propose 用：决议键',
                'dry_run': '只让游戏校验不执行，默认 false', 'max_age_s': '快照最大陈旧秒数，默认 30'})
def _galactic_community_act(ctx, what: str, resolution_id=None, type: str | None = None, dry_run: bool = False,
                            max_age_s: float = 30) -> dict:
    s = ctx.snapshot(max_age_s)
    gc = s._section('galactic_community') or {}
    me = str(s.player_country_id())
    if me not in [str(m) for m in _as_list_any(gc.get('members'))]:
        raise ValueError('我方不是银河议会成员')
    what = str(what)
    if what.startswith('vote_'):
        voting = gc.get('voting')
        if voting is None:
            raise ValueError('现在没有决议在表决（看 galactic_community 的 cooldown_days）')
        if resolution_id is None:
            resolution_id = voting
        if str(resolution_id) != str(voting):
            # 游戏对"给不在表决的决议投票"的 dry_run 也会说接受，所以这里先拦
            raise ValueError(f'决议 {resolution_id} 不在表决；正在表决的是 {voting}')
    elif what in ('support', 'oppose', 'abstain'):
        if resolution_id is None:
            raise ValueError('需要 resolution_id（提案队列里的）')
        if str(resolution_id) not in [str(x) for x in _as_list_any(gc.get('proposed'))]:
            raise ValueError(f'决议 {resolution_id} 不在提案队列：{_as_list_any(gc.get("proposed"))}')
    elif what == 'propose':
        if not type:
            raise ValueError('propose 需要 type（决议键，见 galactic_community available=true）')
        d = _resolution_defs().get(str(type))
        if d is None:
            raise ValueError(f'没有决议类型 {type}')
        if not d.get('dlc_ok'):
            # 游戏的提案校验不查 potential，这里不拦就等于绕过 DLC 限制（不公平）
            raise ValueError(f'{type} 需要没装的 DLC（{d.get("requires_dlc")}），按规则不能提')
        if d.get('target'):
            raise ValueError('有目标的决议（制裁 / 谴责等）还不支持：目标字段格式未逆向，TODO(RE)')
    else:
        raise ValueError('what 只能是 vote_support / vote_oppose / vote_abstain / support / oppose / abstain / propose')
    kw = {'what': what, 'dry_run': bool(dry_run)}
    if resolution_id is not None:
        kw['resolution_id'] = int(resolution_id)
    if type:
        kw['type'] = str(type)
    r = ctx.pipe().request('galactic_community', **kw)
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'request': kw}
    if what == 'propose':
        out['warning'] = '游戏校验不查决议的 allow 条件（如废除需要对应法律已生效），请自行确认'
    return out


# ---------------- 边境地图（只读） ----------------
# 公平性：只用界面星图上看得到的东西——我方探索过的星系（galactic_object.<id>.discovery 含我方）的主人和航道；
# 没探索过的邻居只给"有一条航道通向它"（星图上也画得出来），不给主人、不从它再往外走。
def _known_systems(s) -> set:
    me = str(s.player_country_id())
    G = s._section('galactic_object')
    out = set(s.owned_system_ids())
    for sid, g in G.items():
        if isinstance(g, dict) and me in [str(x) for x in _as_list_any(g.get('discovery'))]:
            out.add(str(sid))
    return out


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


# ---------------- 情报（只读，按情报等级解锁，和外交界面"情报"页一样） ----------------
# 我方对某国的情报值 = country.intel_manager.intel 里 {_tag 国家, _value {intel}}（0~100）。common/intel_levels：值 → 等级 → 各类别档位；
# common/intel_categories/04_intel_military.txt：军事档 1 = 相对舰队实力 / 恒星基地 / 宣战理由 / AI 备战，2 = 舰队详情 / 将领，
# 3 = 全部舰队（位置），4 = 舰队指令 / 隐形舰队。这里只给到解锁的档位。
_INTEL_LEVELS: list = []


def _intel_levels() -> list:
    if _INTEL_LEVELS:
        return _INTEL_LEVELS
    from . import config
    from .clausewitz import parse_bytes
    for f in sorted((config.GAME_DIR / 'common' / 'intel_levels').glob('*.txt')):
        d = parse_bytes(f.read_bytes())
        for k, v in (d.items() if isinstance(d, dict) else []):
            if isinstance(v, dict) and isinstance(v.get('intel'), list):
                lo, hi = (int(x) for x in v['intel'][:2])
                _INTEL_LEVELS.append({'level': k, 'min': lo, 'max': hi,
                                      **{c: int(v.get(c, 0)) for c in ('government', 'diplomacy', 'economy', 'technology', 'military')}})
    _INTEL_LEVELS.sort(key=lambda x: x['min'])
    return _INTEL_LEVELS


def _intel_on(s, cid: str) -> int:
    _, me = s.country(None)
    for e in (me.get('intel_manager') or {}).get('intel') or []:
        for x in (e if isinstance(e, list) else [e]):
            if isinstance(x, dict) and str(x.get('_tag')) == cid:
                return _f_int((x.get('_value') or {}).get('intel')) or 0
    return 0


@action('intel_report', '我方对某国的情报（只读，按情报等级解锁，等同外交界面情报页）：情报值 / 等级 / 各类别档位、我方间谍网（使节、实力）；'
        '军事档 >=1 给相对舰队实力档位和对方恒星基地，>=2 给舰队构成，>=3 给全部军用舰队位置和战力。没解锁的不给',
        params={'country_id': '对方国家 ID', 'max_age_s': '快照最大陈旧秒数，默认 60'})
def _intel_report(ctx, country_id, max_age_s: float = 60) -> dict:
    from .localisation import render
    from .gamestate import _power_bucket, _f
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    cid = str(int(country_id))
    if cid == me or cid not in s.known_country_ids():
        raise ValueError(f'国家 {cid} 不是已接触的他国')
    val = _intel_on(s, cid)
    lv = next((x for x in _intel_levels() if x['min'] <= val <= x['max']), None) or {'level': None, 'military': 0}
    mil = lv.get('military', 0)
    _, them = s.country(cid)
    _, us = s.country(me)
    out = {'country_id': int(cid), 'country': render(them.get('name')), 'intel': val, 'intel_level': lv.get('level'),
           'category_tiers': {c: lv.get(c) for c in ('government', 'diplomacy', 'economy', 'technology', 'military')}}
    net = next(((k, v) for k, v in (s._section('spy_networks') or {}).items()
                if isinstance(v, dict) and str(v.get('owner')) == me and str(v.get('target')) == cid), None)
    if net:
        k, v = net
        lid = v.get('leader')
        out['our_spy_network'] = {'spy_network_id': int(k), 'envoy_id': int(lid) if lid else None,
                                  'envoy': s._leader_name(lid) if lid else None,
                                  'power': round(float(v.get('power') or 0), 1), 'formed': v.get('formed')}
    nxt = {1: 30, 2: 60, 3: 90, 4: 99}
    out['military'] = {'tier': mil, 'next_tier_at_intel': nxt.get(mil + 1)}
    if mil >= 1:
        out['military']['relative_fleet_power'] = _power_bucket(_f(them.get('military_power')), _f(us.get('military_power')))
        owners = _system_owners(s)
        sm = (s._section('starbase_mgr') or {}).get('starbases') or {}
        G = s._section('galactic_object')
        sbs = []
        for sysid, o in owners.items():
            if o != cid:
                continue
            for sb in _as_list_any((G.get(sysid) or {}).get('starbases')):
                lvl = (sm.get(str(sb)) or {}).get('level')
                if lvl and lvl != 'starbase_level_outpost':
                    sbs.append({'system_id': int(sysid), 'system': s._system_name(sysid), 'level': lvl.replace('starbase_level_', '')})
        out['military']['starbases_above_outpost'] = sorted(sbs, key=lambda x: x['level'])
        out['military']['outposts'] = sum(1 for o in owners.values() if o == cid)
    if mil >= 2:
        fleets = s._section('fleet')
        ships = s._section('ships') or {}
        sd = s.gs.section('ship_design')
        rows = []
        # 档 2（舰队详情）= 看得见的舰队能看构成；看全部舰队要档 3。所以档 2 只列我方传感器内（近似：我方星系 1 跳内）的
        seen = None if mil >= 3 else _visible_systems(s, 1)
        for ref in (them.get('fleets_manager') or {}).get('owned_fleets') or []:
            fid = str(ref.get('fleet') if isinstance(ref, dict) else ref)
            f = fleets.get(fid)
            if not isinstance(f, dict) or f.get('ship_class') != 'shipclass_military':
                continue
            loc0 = ((f.get('movement_manager') or {}).get('coordinate') or {}).get('origin')
            if seen is not None and str(loc0) not in seen:
                continue
            comp = {}
            for sh in _as_list_any(f.get('ships')):
                d = sd.get(str(((ships.get(str(sh)) or {}).get('ship_design_implementation') or {}).get('design')))
                gs = d.get('growth_stages') if isinstance(d, dict) else None
                gs = gs[0] if isinstance(gs, list) and gs else (gs if isinstance(gs, dict) else {})
                size = gs.get('ship_size') or '?'
                comp[size] = comp.get(size, 0) + 1
            row = {'fleet_id': int(fid), 'ships': sum(comp.values()), 'composition': comp}
            if mil >= 3:
                loc = ((f.get('movement_manager') or {}).get('coordinate') or {}).get('origin')
                row.update({'military_power': round(float(f.get('military_power') or 0), 1),
                            'system_id': int(loc) if loc is not None else None, 'system': s._system_name(loc)})
            rows.append(row)
        rows.sort(key=lambda r: -r['ships'])
        out['military']['fleets'] = rows
        if mil < 3:
            out['military']['note'] = '档 2：只列我方传感器内的舰队、只有构成；全部舰队的位置 / 战力要情报 90+'
    if mil < 1:
        out['military']['note'] = '军事情报未解锁（情报 30+ 才有相对实力）'
    out['how_to_raise'] = '派使节建间谍网：run_action assign_envoy {leader_id, country_id, mission: "spy_network"}'
    return out


# ---------------- 物种权利（物种权利界面） ----------------
# 存档：country.modules.standard_species_rights_module = {default, primary, built_species, species_rights: [..]}，每条 {species_index,
# citizenship, living_standard, military_service, slavery, purge, …, last_changed_*}；没有单独条目的物种用 default。
# 游戏的命令校验【不查】权利类型的 potential / allow（界面把关），所以下面自己查公民身份 full / limited 两种的条件
# （common/species_rights/citizenship_types/00_citizenship_types.txt，4.6）。limited 的界面说明："the species can not produce Leaders"。
_RIGHT_KEYS = ('citizenship', 'living_standard', 'military_service', 'slavery', 'purge', 'population_control',
               'colonization_control', 'migration_control', 'subspecies_integration')


def _rights_of(c: dict, species_id: str) -> tuple[dict, str]:
    m = ((c.get('modules') or {}).get('standard_species_rights_module') or {})
    for k in ('primary', 'built_species'):
        e = m.get(k)
        if isinstance(e, dict) and str(e.get('species_index')) == species_id:
            return e, k
    for e in _as_list_any(m.get('species_rights')):
        if isinstance(e, dict) and str(e.get('species_index')) == species_id:
            return e, 'species_rights'
    return (m.get('default') or {}), 'default'


def _species_pops(s, me: str) -> dict:
    # pop_groups.<id>.planet 是殖民地（colony）ID，不是星球 ID
    planets = (s._section('planets').get('planet') or {})
    c2p = s._colony_to_planet()
    out = {}
    for g in (s._section('pop_groups') or {}).values():
        if isinstance(g, dict) and str((planets.get(str(c2p.get(str(g.get('planet'))))) or {}).get('owner')) == me:
            sp = str((g.get('key') or {}).get('species'))
            out[sp] = out.get(sp, 0) + (_f_int(g.get('size')) or 0)
    return out


@action('list_species_rights', '我方各物种（只读）：名字、类别、特质、人口（游戏内部数值）、当前权利（公民身份 / 生活标准 / 兵役 …）、'
        '是否建国物种、该物种的领袖数和是否统治者物种',
        params={'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_species_rights(ctx, max_age_s: float = 60) -> dict:
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    _, c = s.country(me)
    sp_db = s._section('species_db')
    pops = _species_pops(s, me)
    mine, _ = _leader_pool(s)
    ruler = (s._section('leaders').get(str(c.get('ruler'))) or {})
    rows = []
    for sid in [str(x) for x in _as_list_any(c.get('owned_species_refs'))]:
        sp = sp_db.get(sid) or {}
        rights, src = _rights_of(c, sid)
        rows.append({'species_id': int(sid), 'name': render(sp.get('name')), 'class': sp.get('class'),
                     'traits': _as_list_any((sp.get('traits') or {}).get('trait')),
                     'pops_internal': pops.get(sid, 0), 'founder': sid == str(c.get('founder_species_ref')),
                     'rights': {k: rights.get(k) for k in _RIGHT_KEYS}, 'rights_entry': src,
                     'leaders': sum(1 for l in mine.values() if str(l.get('species')) == sid),
                     'ruler_species': str(ruler.get('species')) == sid})
    rows.sort(key=lambda r: -r['pops_internal'])
    return {'species': rows, 'note': '改公民身份：run_action set_citizenship {species_id, citizenship: full | limited, dry_run}。'
            'limited（居民）= 该物种不能产生领袖（游戏原文 "can not produce Leaders"）'}


@action('set_citizenship', '【dry_run=false 时会改动游戏】改某物种的公民身份（物种权利界面同款命令，只改这一项）：full（完全公民）/ limited（居民，'
        '不能产生领袖）。游戏命令校验不查权利条件，这里按游戏文件自己查（建国物种不能降为居民、狂热净化者 / 公民服役 / 选择性亲缘 / 排外等）',
        params={'species_id': '物种 ID（list_species_rights 里的）', 'citizenship': 'full / limited',
                'dry_run': '只校验不执行，默认 false', 'max_age_s': '快照最大陈旧秒数，默认 30'})
def _set_citizenship(ctx, species_id, citizenship: str, dry_run: bool = False, max_age_s: float = 30) -> dict:
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    _, c = s.country(me)
    sid = str(int(species_id))
    if sid not in [str(x) for x in _as_list_any(c.get('owned_species_refs'))]:
        raise ValueError(f'物种 {sid} 不在我方（list_species_rights）')
    key = {'full': 'citizenship_full', 'limited': 'citizenship_limited'}.get(str(citizenship))
    if not key:
        raise ValueError('citizenship 只支持 full / limited（其他类型的条件还没核对）')
    sp_db = s._section('species_db')
    sp = sp_db.get(sid) or {}
    founder = str(c.get('founder_species_ref'))
    fsp = sp_db.get(founder) or {}
    traits = set(_as_list_any((sp.get('traits') or {}).get('trait')))
    gov = c.get('government') or {}
    civics = set(_as_list_any(gov.get('civics')))
    ethics = set(_as_list_any((c.get('ethos') or {}).get('ethics')))
    rights, _src = _rights_of(c, sid)
    same_species = sid == founder or str(sp.get('base_ref')) == founder or str(fsp.get('base_ref')) == sid
    same_class = sp.get('class') == fsp.get('class')
    problems = []
    if gov.get('authority') in ('auth_hive_mind', 'auth_machine_intelligence'):
        problems.append('蜂巢 / 机械国家不适用')
    if any(t.startswith('trait_presapient') for t in traits) or 'trait_wilderness' in traits:
        problems.append('前智慧 / 荒野物种')
    if 'civic_fanatic_purifiers' in civics and not same_species:
        problems.append('FANATIC_PURIFIERS_MUST_PURIFY')
    if key == 'citizenship_limited':
        if same_species:
            problems.append('same_species_disallowed：建国物种不能降为居民')
        if 'civic_citizen_service' in civics and rights.get('military_service') == 'military_service_full':
            problems.append('yes_service_yes_citizenship：公民服役下，先把该物种兵役改成非完全')
        if 'civic_selective_kinship' in civics and same_class:
            problems.append('selective_kinship_must_citizen')
    else:
        if ({'ethic_xenophobe', 'ethic_fanatic_xenophobe'} & ethics) and not same_species and \
                not ('civic_selective_kinship' in civics and same_class):
            problems.append('too_alien（排外）')
        if 'civic_selective_kinship' in civics and not same_class:
            problems.append('wrong_species_class')
        if 'civic_citizen_service' in civics and rights.get('military_service') != 'military_service_full':
            problems.append('no_service_no_citizenship')
        if {'trait_mechanical', 'trait_machine_unit'} & traits:
            problems.append('ROBOTS_NO_RIGHTS（机器人要 AI 完全权利政策，这里不处理）')
    if problems:
        return {'ok': False, 'output': '条件不满足：' + '；'.join(problems), 'species_id': int(sid), 'citizenship': key}
    r = ctx.pipe().request('set_citizenship', species_id=int(sid), citizenship=key, dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'species_id': int(sid), 'citizenship': key,
           'previous': rights.get('citizenship'), 'dry_run': bool(dry_run)}
    if key == 'citizenship_limited':
        warn = ['现任领袖 / 统治者是否被撤换未核实（游戏说明只讲"不能产生领袖"）']
        if {'ethic_egalitarian', 'ethic_fanatic_egalitarian', 'ethic_xenophile', 'ethic_fanatic_xenophile'} & ethics:
            warn.append('我方是平等 / 亲外思潮：给外星物种降权会让相关派系不满、该物种幸福度下降')
        out['warnings'] = warn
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


@action('habitat_targets', '轨道栖息地可建位置（只读，按游戏文件 habitats.txt 的条件近似；最终以游戏校验为准）：我方星系、每个星系可放的星球、花费与我方库存',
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
    rows = []
    for sid in sorted(s.owned_system_ids(), key=int):
        g = G.get(sid) or {}
        pids = [str(x) for x in _as_list_any(g.get('planet'))]
        if any((pl.get(p) or {}).get('planet_class') == 'pc_habitat' for p in pids):
            continue
        if sid in ruined_ring:
            continue
        ok = []
        for p in pids:
            x = pl.get(p) or {}
            cls = str(x.get('planet_class') or '')
            if cls in _HAB_BAD_CLASSES or 'asteroid' in cls or x.get('anomaly') or x.get('megastructures'):
                continue
            mo = x.get('moon_of')
            if mo is not None and not str((pl.get(str(mo)) or {}).get('planet_class', '')).endswith('_star'):
                continue  # 卫星（绕恒星的伴星行星不算）
            if me not in [str(v) for v in _as_list_any(x.get('surveyed_by'))] and x.get('owner') != me:
                continue
            ok.append({'planet_id': int(p), 'name': render(x.get('name')), 'class': cls,
                       'colonized': x.get('owner') is not None})
        if ok:
            rows.append({'system_id': int(sid), 'system': s._system_name(sid), 'planets': ok})
    stock = s.empire_summary(me).get('stockpile') or {}
    cost = {'influence': 200, 'alloys': 1500}
    return {'has_tech_habitat_1': 'tech_habitat_1' in techs, 'cost': cost, 'build_days': 1800,
            'stockpile': {k: stock.get(k) for k in cost}, 'can_afford': all((stock.get(k) or 0) >= v for k, v in cost.items()),
            'systems': rows,
            'note': '每个星系只能有一个栖息地。下令：run_action build_habitat {fleet_id, planet_id, dry_run}。'
                    '近似：轨道残骸 / 星界伤痕没查；花费没算修正'}


# ---------------- 谍报行动（间谍网界面 Launch） ----------------
_ESPOP_DEFS: dict = {}


def _espop_defs() -> dict:
    if _ESPOP_DEFS:
        return _ESPOP_DEFS
    from . import config
    from .clausewitz import parse_bytes
    for f in sorted((config.GAME_DIR / 'common' / 'espionage_operation_types').glob('*.txt')):
        try:
            d = parse_bytes(f.read_bytes())
        except Exception:  # noqa: BLE001
            continue
        for k, v in (d.items() if isinstance(d, dict) else []):
            if not (isinstance(v, dict) and k.startswith('operation_')):
                continue
            res = v.get('resources') if isinstance(v.get('resources'), dict) else {}
            req = _dlc_requirements(v.get('potential'))
            _ESPOP_DEFS[k] = {'cost': res.get('cost'), 'upkeep': res.get('upkeep'), 'spy_power_cost': v.get('spy_power_cost'),
                              'stages': v.get('stages'), 'requires_dlc': req or None,
                              'dlc_ok': (not req) or any(_dlc_trigger_installed(t) for t in req)}
    return _ESPOP_DEFS


@action('start_operation', '【dry_run=false 时会改动游戏】对某国发起谍报行动（间谍网界面 Launch 同款命令，游戏校验情报等级 / 花费 / 一次一个等）。'
        '默认 operation_gather_information（20 影响力，成功加情报并临时提高间谍网等级上限）。list=true 只列可用行动',
        params={'country_id': '目标国家 ID', 'operation': '行动键，默认 operation_gather_information', 'dry_run': '只校验，默认 false',
                'list': '只列出行动类型（花费、需要的 DLC）',
                'auto_start': '界面 autolaunch 勾：条件 / 资产齐了自动开始（命令 +0x74），默认 false'})
def _start_operation(ctx, country_id=None, operation: str = 'operation_gather_information', dry_run: bool = False,
                     list: bool = False, auto_start: bool = False) -> dict:  # noqa: A002
    defs = _espop_defs()
    if list:
        return {'operations': [{'operation': k, **v} for k, v in sorted(defs.items()) if v['dlc_ok']]}
    if country_id is None:
        raise ValueError('要给 country_id')
    d = defs.get(str(operation))
    if d is None:
        raise ValueError(f'没有行动 {operation}（start_operation list=true）')
    if not d['dlc_ok']:
        raise ValueError(f'{operation} 需要没装的 DLC {d["requires_dlc"]}')
    s = ctx.snapshot(30)
    me = str(s.player_country_id())
    cid = str(int(country_id))
    net = next((k for k, v in (s._section('spy_networks') or {}).items()
                if isinstance(v, dict) and str(v.get('owner')) == me and str(v.get('target')) == cid), None)
    if net is None:
        raise ValueError(f'没有我方对 {cid} 的间谍网')
    r = ctx.pipe().request('start_operation', operation=str(operation), network_id=int(net), target_country=int(cid),
                           dry_run=bool(dry_run), auto_start=bool(auto_start))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'spy_network_id': int(net), 'operation': operation,
            'cost': d['cost'], 'dry_run': bool(dry_run)}


@action('build_habitat', '【dry_run=false 时会改动游戏】让建造船在某星球处建轨道栖息地（和界面"建造巨构 → Habitat Central Complex → 点星球"同一条命令，'
        '游戏校验位置 / 花费 / 是否已有船在建，拒绝时给原因）。可选位置见 habitat_targets',
        params={'fleet_id': '建造船舰队 ID', 'planet_id': '星球 ID（habitat_targets 里的）', 'dry_run': '只校验，默认 false',
                'type': '巨构键，默认 habitat_central_complex'})
def _build_habitat(ctx, fleet_id, planet_id, dry_run: bool = False, type: str = 'habitat_central_complex') -> dict:  # noqa: A002
    r = ctx.pipe().request('build_megastructure', fleet_id=int(fleet_id), planet_id=int(planet_id), type=str(type),
                           dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run),
            'note': '"Cost: |1 200 |1 1500" = 影响力 / 合金不够（200 / 1500）'}


# ---------------- 星系勘测情报（只读；只给我方已勘测 / 已探索的，等同界面星系视图） ----------------
_DEPOSIT_DEFS: dict = {}
_RES_WEIGHT = {'energy': 1, 'minerals': 1, 'food': 1, 'trade': 1, 'physics_research': 2, 'society_research': 2,
               'engineering_research': 2, 'alloys': 3, 'consumer_goods': 2, 'unity': 2, 'influence': 4}


def _deposit_defs() -> dict:
    """common/deposits：{键: {produces, station, category, is_for_colonizable}}"""
    if _DEPOSIT_DEFS:
        return _DEPOSIT_DEFS
    import re
    from . import config
    from .clausewitz import parse_bytes
    num = re.compile(r'^(@\w+)\s*=\s*(-?[\d.]+)', re.M)
    for f in sorted((config.GAME_DIR / 'common' / 'deposits').glob('*.txt')):
        raw = f.read_bytes()
        local = dict(num.findall(raw.decode('utf-8-sig', errors='ignore')))
        try:
            d = parse_bytes(raw)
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
    return _DEPOSIT_DEFS


def _system_intel(s, sid: str, species: dict | None = None) -> dict:
    """单个星系的勘测情报（只含我方已勘测的星球）。species = 用来估宜居度的物种（默认建国物种）。"""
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
        surveyed = me in [str(v) for v in _as_list_any(p.get('surveyed_by'))] or p.get('owner') == me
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
            'station_yield_per_month': {k: round(v, 2) for k, v in yields.items()}, 'value_score': round(score, 1)}


def _founder_species_obj(s) -> dict:
    _, c = s.country(None)
    return s._section('species_db').get(str(c.get('founder_species_ref'))) or {}


@action('system_survey', '星系勘测情报（只读，等同界面星系视图；只给我方已勘测的星球，没勘测的标 surveyed=false）：每颗星球类型 / 大小 / 资源点'
        '（产出、可建采矿站 / 研究站、是否障碍）/ 建国物种宜居度粗估 / 异常；星系汇总：前哨 + 建站后每月产出、超空间航道数、邻居归属、价值分',
        params={'system_id': '星系 ID', 'max_age_s': '快照最大陈旧秒数，默认 60'})
def _system_survey(ctx, system_id, max_age_s: float = 60) -> dict:
    s = ctx.snapshot(max_age_s)
    out = _system_intel(s, str(int(system_id)), _founder_species_obj(s))
    out['note'] = ('value_score = 站点每月产出加权（能量 / 矿物 / 食物 1、科研 2、合金 3、稀有资源 4）+ 可殖民理想星球 5 / 同气候 2；'
                   '宜居度是按物种偏好的粗估，产出不含科技 / 修正')
    return out


@action('rank_outpost_targets', '前哨候选按价值排序（只读）：list_outpost_targets 的星系逐个算 system_survey 的价值分、站点产出、邻居归属；'
        '再用一艘建造船让游戏 dry-run 一次（game_check：能否到达等，不下令）',
        params={'max_jumps': '离我方星系几跳以内，默认 3', 'top': '列前几个，默认 15', 'fleet_id': '用哪艘建造船做 game_check，默认第一艘',
                'max_age_s': '快照最大陈旧秒数，默认 60'})
def _rank_outpost_targets(ctx, max_jumps: int = 3, top: int = 15, fleet_id=None, max_age_s: float = 60) -> dict:
    s = ctx.snapshot(max_age_s)
    sp = _founder_species_obj(s)
    if fleet_id is None:
        cons = _constructors(s)
        fleet_id = cons[0]['fleet_id'] if cons else None
    rows = []
    for t in s.outpost_targets(max(1, min(int(max_jumps), 5))):
        sv = _system_intel(s, str(t['system_id']), sp)
        if not sv.get('discovered'):
            continue
        unsurveyed = sum(1 for p in sv['planets'] if p.get('surveyed') is False)
        colonizable = [p['name'] for p in sv['planets'] if str(p.get('habitability_guess', '')).startswith(('理想', '盖亚', '同气候'))]
        rows.append({'system_id': sv['system_id'], 'system': sv['system'], 'jumps': t['jumps'], 'value_score': sv['value_score'],
                     'station_yield_per_month': sv['station_yield_per_month'], 'colonizable_guess': colonizable,
                     'unsurveyed_planets': unsurveyed, 'hyperlanes': sv['hyperlanes'],
                     'bordering': sorted({n['owner'] for n in sv['neighbours'] if n['owner'] not in ('us', 'unclaimed', 'unknown (unexplored)')})})
    rows.sort(key=lambda r: (-r['value_score'], r['jumps']))
    rows = rows[:max(1, int(top))]
    if fleet_id is not None:
        pipe = ctx.pipe()
        for r in rows:
            g = pipe.build_outpost(int(fleet_id), int(r['system_id']), dry_run=True)
            r['game_check'] = g.get('output')
            r['reachable'] = 'no route' not in str(g.get('output', '')).lower()
    return {'snapshot_date': s.date, 'checked_with_fleet': fleet_id, 'targets': rows,
            'note': '价值分见 system_survey 说明；unsurveyed_planets > 0 的分数偏低（没勘测的不计）。'
                    'game_check 是用 checked_with_fleet 让游戏 dry-run 的结果（"This Ship is already performing this order" = 这艘船正在修）'}


def _planet_buildings(s, planet_id) -> list:
    """星球上的建筑：区划 → 区域槽 → 区域（zones.<id>.buildings）→ 建筑（buildings.<id> = {type, position}）。"""
    _, layout = _planet_zone_layout(s, planet_id)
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


# ---------------- 防守方战争目标（宣战对话框 "Set War Goal"） ----------------
_WAR_GOAL_DEFS: dict = {}


def _war_goal_defs() -> dict:
    """common/war_goals：{键: {'requires_dlc': [...], 'dlc_ok': bool}}"""
    if _WAR_GOAL_DEFS:
        return _WAR_GOAL_DEFS
    from . import config
    from .clausewitz import parse_bytes
    for f in sorted((config.GAME_DIR / 'common' / 'war_goals').glob('*.txt')):
        try:
            d = parse_bytes(f.read_bytes())
        except Exception:  # noqa: BLE001
            continue
        for k, v in (d.items() if isinstance(d, dict) else []):
            if isinstance(v, dict) and k.startswith('wg_'):
                req = _dlc_requirements(v.get('potential')) + _dlc_requirements(v.get('possible'))
                _WAR_GOAL_DEFS[k] = {'requires_dlc': sorted(set(req)) or None,
                                     'dlc_ok': (not req) or any(_dlc_trigger_installed(t) for t in req)}
    return _WAR_GOAL_DEFS


@action('list_defender_war_goals', '防守方能设的战争目标（只读）：对全部战争目标类型逐个让游戏 dry-run（和宣战对话框 "Set War Goal" 同一条命令），'
        '列出游戏接受的，以及被拒的原因（需要没装 DLC 的不试）',
        params={'war_id': '战争 ID（list_wars 里的）', 'show_rejected': '也列出被拒的及原因，默认 true'})
def _list_defender_war_goals(ctx, war_id, show_rejected: bool = True) -> dict:
    from .localisation import table
    loc = table()
    pipe = ctx.pipe()
    ok, bad = [], []
    for k, d in sorted(_war_goal_defs().items()):
        if not d['dlc_ok']:
            continue
        r = pipe.request('set_war_goal', war_id=int(war_id), war_goal=k, dry_run=True)
        row = {'war_goal': k, 'name': _strip_fmt_any(loc.get('war_goal_' + k) or loc.get(k)),
               'desc': _strip_fmt_any(loc.get('war_goal_' + k + '_desc')), 'detail': r.get('output')}
        (ok if r.get('game_ok') else bad).append(row)
    out = {'war_id': int(war_id), 'available': ok,
           'note': '设定：run_action set_war_goal {war_id, war_goal, dry_run}。只能设一次（SET_WAR_GOAL_ALREADY_SET）'}
    if show_rejected:
        out['rejected'] = [b for b in bad if 'no reason text' not in str(b['detail'])]
        out['rejected_without_reason'] = len([b for b in bad if 'no reason text' in str(b['detail'])])
    return out


@action('set_war_goal', '【dry_run=false 时会改动游戏】防守方设定战争目标（宣战对话框 "Set War Goal" 同一条命令，游戏校验并给原因；只能设一次）',
        params={'war_id': '战争 ID', 'war_goal': '战争目标键（list_defender_war_goals 里的）', 'dry_run': '只校验，默认 false'})
def _set_war_goal(ctx, war_id, war_goal: str, dry_run: bool = False) -> dict:
    d = _war_goal_defs().get(str(war_goal))
    if d is None:
        raise ValueError(f'没有战争目标 {war_goal}')
    if not d['dlc_ok']:
        raise ValueError(f'{war_goal} 需要没装的 DLC {d["requires_dlc"]}')
    r = ctx.pipe().request('set_war_goal', war_id=int(war_id), war_goal=str(war_goal), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}


# ---------------- 局势（situations：资源亏空等；界面局势日志里选"做法"） ----------------
_SITUATION_DEFS: dict = {}


def _situation_defs() -> dict:
    """common/situations：{局势类型: {'approaches': [{name, modifier, potential?, allow?, default}], 'stages': [...]}}"""
    if _SITUATION_DEFS:
        return _SITUATION_DEFS
    from . import config
    from .clausewitz import parse_bytes
    for f in sorted((config.GAME_DIR / 'common' / 'situations').glob('*.txt')):
        try:
            d = parse_bytes(f.read_bytes())
        except Exception:  # noqa: BLE001
            continue
        for k, v in (d.items() if isinstance(d, dict) else []):
            if not isinstance(v, dict):
                continue
            aps = [a for a in _as_list_any(v.get('approach')) if isinstance(a, dict) and a.get('name')]
            st = v.get('stages') if isinstance(v.get('stages'), dict) else {}
            _SITUATION_DEFS[k] = {
                'approaches': [{'name': a.get('name'), 'modifier': a.get('modifier'), 'has_potential': a.get('potential') is not None,
                                'has_allow': a.get('allow') is not None, 'default': a.get('default') == 'yes'} for a in aps],
                'stages': [{'stage': sk, 'end': sv.get('end'), 'modifier': sv.get('modifier')} for sk, sv in st.items() if isinstance(sv, dict)]}
    return _SITUATION_DEFS


@action('list_situations', '我方的局势（只读，等同局势日志）：类型、进度、上月变化、阶段（及阶段惩罚）、当前做法；每个做法的效果修正，'
        '并让游戏逐个 dry-run（available = 界面能选）。资源亏空类：进度每月 −5 需要该资源月收入 >= 0，只是有库存但收入为负时每月只 −1',
        params={'max_age_s': '快照最大陈旧秒数，默认 30'})
def _list_situations(ctx, max_age_s: float = 30) -> dict:
    from .gamestate import _f
    from .localisation import table
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    loc = table()
    defs = _situation_defs()
    pipe = ctx.pipe()
    out = []
    for sid, v in ((s._section('situations') or {}).get('situations') or {}).items():
        if not isinstance(v, dict) or str(v.get('country')) != me:
            continue
        t = v.get('type')
        d = defs.get(t, {})
        stage = _f_int(v.get('stage'))
        stages = d.get('stages') or []
        aps = []
        for a in d.get('approaches') or []:
            r = pipe.request('set_situation_approach', situation_id=int(sid), approach=a['name'], dry_run=True)
            aps.append({'approach': a['name'], 'name': _strip_fmt_any(loc.get(a['name'])), 'modifier': a['modifier'],
                        'current': a['name'] == v.get('approach'), 'available': bool(r.get('game_ok')),
                        'detail': None if r.get('game_ok') else r.get('output')})
        out.append({'situation_id': int(sid), 'type': t, 'name': _strip_fmt_any(loc.get(t)), 'progress': _f(v.get('progress')),
                    'last_month_change': _f(v.get('last_month_progress')), 'stage': stage,
                    'stage_penalty': stages[stage]['modifier'] if stage is not None and 0 <= stage < len(stages) else None,
                    'approach': v.get('approach'), 'approaches': aps})
    return {'snapshot_date': s.date, 'situations': out,
            'note': '换做法：run_action set_situation_approach {situation_id, approach, dry_run}'}


@action('set_situation_approach', '【dry_run=false 时会改动游戏】给我方局势换做法（同局势日志里点做法，游戏校验）。'
        '只允许我方局势（游戏校验不查归属，对别国局势也说接受）',
        params={'situation_id': '局势 ID（list_situations 里的）', 'approach': '做法键', 'dry_run': '只校验，默认 false'})
def _set_situation_approach(ctx, situation_id, approach: str, dry_run: bool = False) -> dict:
    s = ctx.snapshot(60)
    v = ((s._section('situations') or {}).get('situations') or {}).get(str(int(situation_id)))
    if not isinstance(v, dict):
        raise ValueError(f'没有局势 {situation_id}')
    if str(v.get('country')) != str(s.player_country_id()):
        raise ValueError(f'局势 {situation_id} 不是我方的')
    names = [a['name'] for a in (_situation_defs().get(v.get('type'), {}).get('approaches') or [])]
    if str(approach) not in names:
        raise ValueError(f'{v.get("type")} 没有做法 {approach}；可选：{names}')
    r = ctx.pipe().request('set_situation_approach', situation_id=int(situation_id), approach=str(approach), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'previous': v.get('approach'), 'dry_run': bool(dry_run)}


# ---------------- 盯办清单（watchlist；见 watchlist.py 文档） ----------------

@action('watchlist_add', '盯办清单加一条：要持续盯的事（每轮提醒，不盯了用 watchlist_rm 删）。check 可选（check 字段 = 类型）：'
        '{check: runway, resource, min_months} / {check: stockpile, resource, below?, above?} / '
        '{check: fleet, fleet_id, power_below?, expect_system?} / {check: pact, country_id, pact: defensive_pact|research_agreement|commercial_pact|embassy…} / '
        '{check: situation, situation_id|type, progress_above?, alert_when_gone?} / {check: war, war_id, side: ours|theirs, exhaustion_above} / '
        '{check: queued, build_kind: building|district|ship, planet_id?|starbase_id?, type?} / {check: peace, country_id, acceptance_above}'
        '（求和 AI 接受度，读实时游戏）；不给 check = 每轮都列出的纯提醒',
        params={'note': '这一条要盯什么（中文可）', 'check': '检查条件（dict，kind 见说明），可省略', 'until': '到这个游戏日期提醒（"2295.01.01"），可省略'})
def _watchlist_add(ctx, note: str, check: dict | None = None, until: str | None = None) -> dict:
    from . import watchlist
    s = ctx.snapshot(None)
    item = watchlist.add(note, check, until, s.date)
    return {'added': item, 'now': watchlist.evaluate(s, item)}


@action('watchlist_rm', '盯办清单删一条（不盯了）', params={'id': '条目 id'})
def _watchlist_rm(ctx, id) -> dict:  # noqa: A002
    from . import watchlist
    return {'removed': watchlist.remove(int(id)), 'remaining': len(watchlist.load())}


@action('watchlist_check', '盯办清单全部检查一遍（只读）：触发的在前、纯提醒、正常的。默认用现有快照（不导出）',
        params={'max_age_s': '快照最大陈旧秒数；省略 = 用现有快照'})
def _watchlist_check(ctx, max_age_s=None) -> dict:
    from . import watchlist
    s = ctx.snapshot(max_age_s)
    res = watchlist.check_all(s)
    return {**res, 'text': watchlist.render(res, max_quiet=50)}


# ---------------- 发展体检（growth_report；第 4 局复盘：好几年没发现的问题集中查一遍） ----------------
_ZONE_MAX_BUILDINGS: dict = {}
_DEFAULT_ZONE_BUILDINGS = 3  # common/defines/00_defines.txt DEFAULT_MAX_PLANET_BUILDINGS_PER_ZONE（4.x）


def _zone_max_buildings() -> dict:
    if _ZONE_MAX_BUILDINGS:
        return _ZONE_MAX_BUILDINGS
    import re
    from . import config
    for f in sorted((config.GAME_DIR / 'common' / 'zones').glob('*.txt')):
        txt = f.read_text(encoding='utf-8-sig', errors='replace')
        heads = list(re.finditer(r'^(zone_[A-Za-z0-9_]+)\s*=\s*\{', txt, re.M))
        for i, m in enumerate(heads):
            body = txt[m.end():heads[i + 1].start() if i + 1 < len(heads) else len(txt)]
            mb = re.search(r'^\s*max_buildings\s*=\s*(\d+)', body, re.M)
            _ZONE_MAX_BUILDINGS[m.group(1)] = int(mb.group(1)) if mb else None
    return _ZONE_MAX_BUILDINGS


_ZONE_SLOT_TECHS: dict = {}


def _zone_slot_techs() -> dict:
    """common/zone_slots：{槽类型: [unlock 里要求的科技]}（TECH = x / has_technology = x）。"""
    if _ZONE_SLOT_TECHS:
        return _ZONE_SLOT_TECHS
    import re
    from . import config
    for f in sorted((config.GAME_DIR / 'common' / 'zone_slots').glob('*.txt')):
        txt = f.read_text(encoding='utf-8-sig', errors='replace')
        heads = list(re.finditer(r'^(slot_\w+)\s*=\s*\{', txt, re.M))
        for i, m in enumerate(heads):
            body = txt[m.end():heads[i + 1].start() if i + 1 < len(heads) else len(txt)]
            um = re.search(r'unlock\s*=\s*\{(.*)', body, re.S)
            _ZONE_SLOT_TECHS[m.group(1)] = re.findall(r'(?:TECH|has_technology)\s*=\s*(tech_\w+)', um.group(1)) if um else []
    return _ZONE_SLOT_TECHS


@action('growth_report','发展体检（只读）：每颗殖民地人口、上月增长按原因拆（增长 / 移民出入 / 晋升…）、住房 / 宜居、稳定度、平民（无业）人口、'
        '空的区域槽、区域里还有空位的建筑槽；全国：科研 / 月、殖民地数、库存超过 12 个月收入的资源、法令数、传统 / 飞升天赋（完成的传统树多于天赋 = 可能有空天赋槽）',
        params={'max_age_s': '快照最大陈旧秒数，默认 60'})
def _growth_report(ctx, max_age_s: float = 60) -> dict:
    from collections import Counter
    from .gamestate import _f
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    _, c = s.country(me)
    P = s._section('planets')['planet']
    C = s._section('colony') or {}
    G = s._section('pop_groups') or {}
    ZS = s._section('zone_slots') or {}
    Z = s._section('zones') or {}
    D = s._section('districts') or {}
    zmax = _zone_max_buildings()
    techs = _CountryTriggers(s).techs
    planets, issues = [], []
    for pid, p in P.items():
        if not isinstance(p, dict) or str(p.get('owner')) != me or p.get('colony') is None:
            continue
        col = C.get(str(p['colony'])) or {}
        growth, civ = Counter(), 0.0
        for gid in _as_list_any(col.get('pop_groups')):
            g = G.get(str(gid)) or {}
            if (g.get('key') or {}).get('category') == 'civilian':
                civ += _f(g.get('size'), 0)
            det = g.get('last_month_growth_details') or {}
            ks, vs = _as_list_any(det.get('key')), _as_list_any(det.get('value'))
            for k, v in zip(ks, vs):
                growth[str(k).replace('GROWTH_CAT_', '').lower()] += _f(v, 0)
        empty_zone_slots, free_building_slots = 0, 0
        locked = Counter()
        for did in _as_list_any(col.get('districts')):
            for slot in _as_list_any((D.get(str(did)) or {}).get('zone_slots')):
                zid = (ZS.get(str(slot)) or {}).get('zone')
                if zid is None:
                    # 【2026-12-02 大臣报误报】资源区划的槽（slot_energy / minerals / food）要科技解锁（zone_slots 文件 unlock 里的 TECH），
                    # 没科技时界面 can_build 为空——单列"缺科技"，不算待办
                    need = [t for t in _zone_slot_techs().get(str((ZS.get(str(slot)) or {}).get('zone_slot')), []) if t not in techs]
                    if need:
                        locked[need[0]] += 1
                    else:
                        empty_zone_slots += 1
                    continue
                z = Z.get(str(zid)) or {}
                mx = zmax.get(str(z.get('type')))
                if mx is None and str(z.get('type')) in zmax:
                    mx = _DEFAULT_ZONE_BUILDINGS  # 区域文件没写 max_buildings = defines 默认（地球上 Civilian Industry 等各 3 格）
                if mx:
                    free_building_slots += max(0, mx - len(_as_list_any(z.get('buildings'))))
        row = {'planet_id': int(pid), 'name': render(p.get('name')), 'pops': _f(col.get('num_pops'), 0),
               'growth_last_month': {k: round(v, 1) for k, v in growth.items() if abs(v) >= 0.05},
               'net_growth': round(sum(growth.values()), 1), 'free_housing': _f(col.get('free_housing')),
               'free_amenities': _f(col.get('free_amenities')), 'stability': _f(col.get('stability')), 'civilians': civ,
               'empty_zone_slots': empty_zone_slots, 'zone_slots_locked_by_tech': dict(locked) or None,
               'free_building_slots_approx': free_building_slots}
        planets.append(row)
        if growth.get('emigration', 0) < 0 and row['net_growth'] <= 0:
            issues.append(f'{row["name"]}：外迁 {growth["emigration"]:.1f} 吃掉增长，净 {row["net_growth"]:+.1f}')
        if empty_zone_slots:
            issues.append(f'{row["name"]}：{empty_zone_slots} 个区域槽没建区域（build_zone）')
        if free_building_slots:
            issues.append(f'{row["name"]}：约 {free_building_slots} 个建筑空位（list_build_options）')
        if row['free_housing'] is not None and row['free_housing'] < 0:
            issues.append(f'{row["name"]}：住房不足 {row["free_housing"]:.0f}')
    e = s.empire_summary(me)
    stock, bal = e.get('stockpile') or {}, e.get('monthly_balance') or {}
    hoard = []
    for r, v in stock.items():
        inc = _f(bal.get(r), 0)
        if inc > 0 and _f(v, 0) > 12 * inc and r not in ('influence', 'unity'):
            hoard.append({'resource': r, 'stock': round(_f(v, 0)), 'months_of_income': round(_f(v, 0) / inc, 1)})
    research = sum(_f(bal.get(k), 0) for k in ('physics_research', 'society_research', 'engineering_research'))
    trads = _as_list_any(c.get('traditions'))
    finished = [t for t in trads if str(t).endswith('_finish')]
    perks = _as_list_any(c.get('ascension_perks'))
    empire = {'research_per_month': round(research, 1), 'colonies': len(planets), 'total_pops': sum(p['pops'] for p in planets),
              'stockpile_over_12_months_income': hoard, 'edicts_active': len(_as_list_any(c.get('edicts'))),
              'unity': stock.get('unity'), 'traditions': len(trads), 'finished_tradition_trees': len(finished),
              'ascension_perks': len(perks)}
    if len(finished) > len(perks):
        issues.append(f'完成了 {len(finished)} 棵传统树、只有 {len(perks)} 个飞升天赋——可能有空的天赋槽（list_ascension_perks）')
    for h in hoard:
        issues.append(f'{h["resource"]} 囤了 {h["stock"]}（{h["months_of_income"]} 个月收入）——花掉 / 卖掉')
    planets.sort(key=lambda r: -r['pops'])
    return {'snapshot_date': s.date, 'issues': issues, 'empire': empire, 'planets': planets,
            'note': '人口是游戏内部数值；建筑空位按区域定义 max_buildings 估（不含星球类型上限 / 修正）；法令容量不在存档里，只给已启用数'}



@action('close_start_screen', '关掉开局介绍窗口（"<Origin> … BEGIN!"）：往游戏窗口投递一次 RETURN（BEGIN 按钮的快捷键），不抢焦点。'
        '只在确知最上层是这个窗口时用（刚开局）——很多窗口的 RETURN 是"接受"。new_game 已自动做',
        params={})
def _close_start_screen(ctx) -> dict:
    from . import keyboard
    hwnd = keyboard.find_game_window()
    if not hwnd:
        return {'ok': False, 'error': '找不到游戏窗口'}
    keyboard.post_key(hwnd, 0x0D, 0x1C)
    return {'ok': True, 'output': 'posted RETURN to the game window', 'note': '看不到窗口状态（界面窗口不在存档里），请皇帝看一眼是否关掉'}


# ---------------- 星球自动化 / 自动研究 / 议会（2026-12-02，录制 + 静态分析；见 CLAUDE.md） ----------------

def _our_colonies(s) -> list[tuple[int, dict, str]]:
    """[(星球 ID, 星球, 殖民地 ID)]，我方已殖民的星球。"""
    me = str(s.player_country_id())
    out = []
    for pid, p in (s._section('planets')['planet']).items():
        if isinstance(p, dict) and str(p.get('owner')) == me and p.get('colony') is not None:
            out.append((int(pid), p, str(p['colony'])))
    return out


@action('list_planet_automation', '星球自动化（只读，读游戏实时状态）：每颗我方殖民地的星球自动化（Planetary Automation）开关、规划方向；'
        '以及三个领域的自动研究开关',
        params={'max_age_s': '快照最大陈旧秒数，默认 120'})
def _list_planet_automation(ctx, max_age_s: float = 120) -> dict:
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    cols = _our_colonies(s)
    r = ctx.pipe().request('automation_state', colony_ids=','.join(c for _, _, c in cols))
    live = r.get('automation') or {}
    C = s._section('colony') or {}
    rows = []
    for pid, p, cid in cols:
        col = C.get(cid) or {}
        st = live.get(cid)
        rows.append({'planet_id': pid, 'name': render(p.get('name')), 'colony_id': int(cid),
                     'automation': None if st is None or st < 0 else bool(st),
                     'designation': col.get('final_designation'),
                     'automation_settings': (col.get('automation') or {}).get('settings')})
    bits = r.get('auto_research_bits')
    areas = ('physics', 'society', 'engineering')
    auto = {a: bool(bits >> i & 1) for i, a in enumerate(areas)} if isinstance(bits, int) and bits >= 0 else None
    return {'colonies': rows, 'auto_research': auto,
            'note': '自动化按每颗星球自己的"Automation Settings"勾选项（默认全勾：防赤字、按规划方向建造、升级建筑、宜居、住房、犯罪…）'
                    '自动排建造；开关：set_planet_automation。自动研究：set_auto_research'}


@action('set_planet_automation', '【会改动游戏】星球自动化开关——和星球界面"Automation Settings"右上角按钮一样（Shift = 本星区、Ctrl = 全国）。'
        '给 planet_id 只动这一颗；all=true 一键对全部殖民地',
        params={'planet_id': '星球 ID', 'all': '对全国所有殖民地（同界面 Ctrl+点），默认 false',
                'sector': '对这颗星球所在星区的所有殖民地（同 Shift+点），默认 false',
                'on': 'true 开 / false 关', 'dry_run': '只校验，默认 false'})
def _set_planet_automation(ctx, on, planet_id=None, all: bool = False, sector: bool = False, dry_run: bool = False) -> dict:  # noqa: A002
    s = ctx.snapshot(300)
    cols = _our_colonies(s)
    if not cols:
        raise ValueError('没有我方殖民地')
    if planet_id is None:
        if not all:
            raise ValueError('给 planet_id，或 all=true')
        pid, _, cid = next(((pid, p, c) for pid, p, c in cols if pid == 3), cols[0])
    else:
        hit = next(((pid, p, c) for pid, p, c in cols if pid == int(planet_id)), None)
        if hit is None:
            raise ValueError(f'星球 {planet_id} 不是我方殖民地')
        pid, _, cid = hit
    scope = 2 if all else (1 if sector else 0)
    on = on if isinstance(on, bool) else str(on).lower() in ('1', 'true', 'yes', 'on')
    r = ctx.pipe().request('planet_automation', colony_id=int(cid), on=bool(on), scope=scope, dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run), 'scope': ('colony', 'sector', 'empire')[scope]}
    if out['ok'] and not dry_run:
        import time
        time.sleep(0.6)
        st = ctx.pipe().request('automation_state', colony_ids=','.join(c for _, _, c in cols)).get('automation') or {}
        out['now_on'] = sorted(pid for pid, _, c in cols if st.get(c) == 1)
        out['now_off'] = sorted(pid for pid, _, c in cols if st.get(c) == 0)
    return out


@action('set_auto_research', '【会改动游戏】自动研究开关——和研究界面每个领域右边的齿轮按钮一样（开了游戏自动从三选一里挑）',
        params={'area': 'physics / society / engineering / all', 'on': 'true 开 / false 关', 'dry_run': '只校验，默认 false'})
def _set_auto_research(ctx, area, on, dry_run: bool = False) -> dict:
    areas = ('physics', 'society', 'engineering')
    want = areas if str(area) == 'all' else (str(area),)
    if any(a not in areas for a in want):
        raise ValueError(f'area 只能是 {areas} 或 all')
    on = on if isinstance(on, bool) else str(on).lower() in ('1', 'true', 'yes', 'on')
    pipe = ctx.pipe()
    res = {a: pipe.request('auto_research', area=areas.index(a), on=bool(on), dry_run=bool(dry_run)) for a in want}
    out = {'ok': all(r.get('game_ok') for r in res.values()), 'output': {a: r.get('output') for a, r in res.items()}, 'dry_run': bool(dry_run)}
    if not dry_run:
        import time
        time.sleep(0.6)
        bits = pipe.request('automation_state', colony_ids='').get('auto_research_bits')
        if isinstance(bits, int) and bits >= 0:
            out['auto_research_now'] = {a: bool(bits >> i & 1) for i, a in enumerate(areas)}
    return out


_COUNCILOR_CLASSES: dict = {}


def _councilor_classes() -> dict:
    """common/governments/councilors：席位类型 -> 可任职业（leader_class）。"""
    if _COUNCILOR_CLASSES:
        return _COUNCILOR_CLASSES
    import re
    from . import config
    for f in sorted((config.GAME_DIR / 'common' / 'governments' / 'councilors').glob('*.txt')):
        txt = f.read_text(encoding='utf-8-sig', errors='replace')
        heads = list(re.finditer(r'^([A-Za-z0-9_]+)\s*=\s*\{', txt, re.M))
        for i, m in enumerate(heads):
            body = txt[m.end():heads[i + 1].start() if i + 1 < len(heads) else len(txt)]
            lc = re.search(r'leader_class\s*=\s*\{([^}]*)\}', body)
            _COUNCILOR_CLASSES[m.group(1)] = lc.group(1).split() if lc else []
    return _COUNCILOR_CLASSES


@action('list_council', '议会（只读）：元首 + 各议会席位（Head of Research 等）、现任、空缺、能任的职业和我方空闲的合适人选；当前议程进度',
        params={'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_council(ctx, max_age_s: float = 60) -> dict:
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    _, c = s.country(me)
    gov = c.get('government') or {}
    CP = s._section('council_positions') or {}
    CP = CP.get('council_positions', CP)
    mine, pool = _leader_pool(s)
    cls_of = _councilor_classes()
    seated = {}
    for lid, l in mine.items():
        cl = l.get('council_location') if isinstance(l.get('council_location'), dict) else None
        if cl and cl.get('type') == 'council_position':
            seated[str(cl.get('id'))] = lid
    positions = []
    for pos_id in _as_list_any(gov.get('council_positions')):
        cp = CP.get(str(pos_id)) or {}
        t = cp.get('type')
        lid = str(cp.get('leader')) if cp.get('leader') is not None else seated.get(str(pos_id))
        row = {'position_id': int(pos_id), 'type': t, 'name': render({'key': t}) if t else None,
               'classes': cls_of.get(str(t), []), 'vacant': lid is None}
        if lid is not None:
            l = mine.get(lid) or {}
            row['leader'] = {'leader_id': int(lid), 'name': s._leader_name(lid), 'class': l.get('class'), 'level': l.get('level')}
        positions.append(row)
    def busy(l):
        loc = l.get('location') if isinstance(l.get('location'), dict) else {}
        return loc.get('type') not in (None, 'none')
    free = [{'leader_id': int(lid), 'name': s._leader_name(lid), 'class': l.get('class'), 'level': l.get('level'),
             'has_other_job': busy(l)}
            for lid, l in mine.items() if not (isinstance(l.get('council_location'), dict) and l['council_location'].get('type'))
            and str(c.get('ruler')) != lid]
    ruler = c.get('ruler')
    return {'ruler': {'leader_id': int(ruler), 'name': s._leader_name(str(ruler)), 'class': (mine.get(str(ruler)) or {}).get('class')}
            if ruler is not None else None,
            'positions': positions, 'candidates_not_on_council': free,
            'pool_size': len(pool),
            'agenda': {'current': gov.get('council_agenda'), 'progress': _f_or_none(gov.get('council_agenda_progress'))},
            'note': '指派：run_action assign_council {leader_id, position}（position = position_id 或席位类型名）。'
                    '空缺席位没有合适人选：recruit_leader 先招（领袖池里有人），再 assign_council。'
                    '议程：list_agendas / set_agenda（没设议程 = 议程进度白白不涨）'}


def _f_or_none(x):
    try:
        return round(float(x), 1)
    except (TypeError, ValueError):
        return None


@action('assign_council', '【会改动游戏】把我方领袖放进议会席位——和议会界面点空席位选人一样（游戏校验职业：Head of Research 要科学家等）',
        params={'leader_id': '我方领袖 ID（领袖池里的先 recruit_leader）', 'position': '席位 ID（list_council 的 position_id）或类型名（councilor_research 等）',
                'dry_run': '只校验，默认 false'})
def _assign_council(ctx, leader_id, position, dry_run: bool = False) -> dict:
    s = ctx.snapshot(300)
    mine, pool = _leader_pool(s)
    lid = str(int(leader_id))
    if lid not in mine:
        # 【坑】游戏校验允许指派领袖池里没招的人（同 assign_leader），这里拦
        raise ValueError(f'领袖 {lid} 不是我方已有领袖' + ('（在领袖池里，先 recruit_leader）' if lid in pool else ''))
    _, c = s.country(None)
    gov = c.get('government') or {}
    CP = s._section('council_positions') or {}
    CP = CP.get('council_positions', CP)
    ids = [str(x) for x in _as_list_any(gov.get('council_positions'))]
    pos = str(position)
    if pos not in ids:
        hit = [x for x in ids if (CP.get(x) or {}).get('type') == pos]
        if not hit:
            raise ValueError(f'没有席位 {position}；本国席位：' + ', '.join(f'{x}={(CP.get(x) or {}).get("type")}' for x in ids))
        pos = hit[0]
    want = _councilor_classes().get(str((CP.get(pos) or {}).get('type')), [])
    cls = mine[lid].get('class')
    if want and cls not in want:
        raise ValueError(f'席位 {(CP.get(pos) or {}).get("type")} 要 {want}，领袖 {lid} 是 {cls}')
    # 岗位 {9 = 议会席位, 任务 10, 席位 ID}（2026-12-02 录制）
    r = ctx.pipe().request('assign_leader', leader_id=int(lid), type=9, target=int(pos), task=10, dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run), 'position_id': int(pos),
            'position_type': (CP.get(pos) or {}).get('type')}


# ---------------- 议会议程（council agenda，2026-12-02，静态分析） ----------------
_AGENDA_DEFS: dict = {}


def _agenda_defs() -> dict:
    """common/council_agendas：{键: {potential, allow, modifier, finish_modifier, dlc}}"""
    if _AGENDA_DEFS:
        return _AGENDA_DEFS
    from . import config
    from .clausewitz import parse_bytes
    for f in sorted((config.GAME_DIR / 'common' / 'council_agendas').glob('*.txt')):
        try:
            data = parse_bytes(f.read_bytes())
        except Exception:  # noqa: BLE001
            continue
        for k, v in (data.items() if isinstance(data, dict) else []):
            if not isinstance(v, dict):
                continue
            req = _dlc_requirements(v.get('potential')) + _dlc_requirements(v.get('allow'))
            _AGENDA_DEFS[k] = {'modifier': v.get('modifier'), 'finish_modifier': v.get('finish_modifier'),
                               'potential': v.get('potential'), 'allow': v.get('allow'),
                               'requires_dlc': sorted(set(req)) or None,
                               'dlc_ok': (not req) or all(_dlc_trigger_installed(t) for t in req)}
    return _AGENDA_DEFS


_ASCENSION_PERK = {'has_genetic_ascension': 'ap_engineered_evolution', 'has_cybernetic_ascension': 'ap_the_flesh_is_weak',
                   'has_synthetic_ascension': 'ap_synthetic_evolution', 'has_psionic_ascension': 'ap_mind_over_matter'}


class _CountryTriggers:
    """国家作用域常见触发器的小求值器（议程 potential / allow 用）：True / False / None（看不懂）。
    【坑】议程命令的游戏校验不查 potential / allow（2328.07 实测：psionic / 和平主义议程都说能选），界面列表才查，所以这里自己算。"""

    def __init__(self, s):
        self.s = s
        _, c = s.country(None)
        self.c = c
        gov = c.get('government') or {}
        self.authority = gov.get('authority')
        self.civics = set(_as_list_any(gov.get('civics')))
        self.origin = gov.get('origin')
        self.ethics = set(_as_list_any((c.get('ethos') or {}).get('ethics')))
        self.perks = set(_as_list_any(c.get('ascension_perks')))
        self.traditions = set(_as_list_any(c.get('traditions')))
        ts = c.get('tech_status') or {}
        self.techs = {str(t) for t in _as_list_any(ts.get('technology'))}
        self.flags = set((c.get('flags') or {}).keys()) if isinstance(c.get('flags'), dict) else set()
        tm = c.get('timed_modifier') or {}
        self.modifiers = {str(x.get('modifier')) for x in _as_list_any(tm.get('items')) if isinstance(x, dict)}

    def _ethic(self, name):
        return f'ethic_{name}' in self.ethics or f'ethic_fanatic_{name}' in self.ethics

    def atom(self, k, v):
        yes = str(v) == 'yes'
        def b(x):
            return x if yes else (not x)
        k0 = k.rstrip('?')
        if k0.startswith('has_') and k0.endswith('_dlc') or k0 == 'has_nemesis':
            return b(_dlc_trigger_installed(k0))
        if k0 == 'host_has_dlc':
            return None
        if k0 == 'is_gestalt':
            return b(self.authority in ('auth_hive_mind', 'auth_machine_intelligence'))
        if k0 == 'is_hive_empire':
            return b(self.authority == 'auth_hive_mind')
        if k0 == 'is_machine_empire':
            return b(self.authority == 'auth_machine_intelligence')
        if k0 == 'is_megacorp':
            return b(self.authority == 'auth_corporate')
        if k0 == 'is_regular_empire':
            return b(self.authority not in ('auth_hive_mind', 'auth_machine_intelligence'))
        if k0 in ('is_individual_machine', 'is_nomadic', 'is_dark_consortium_empire', 'is_wilderness_empire', 'is_natural_design_empire'):
            # 本局人类民主国家都不是；这些都有专门的起源 / 公民性，见到就看不懂
            special = any(x for x in self.civics | {self.origin or ''} if any(t in x for t in ('machine', 'nomad', 'consortium', 'wilderness', 'natural_design')))
            return None if special else b(False)
        if k0 == 'is_homicidal':
            return b(bool(self.civics & {'civic_fanatic_purifiers', 'civic_machine_terminator', 'civic_hive_devouring_swarm'}))
        if k0.startswith('is_') and k0[3:] in ('pacifist', 'militarist', 'xenophile', 'xenophobe', 'egalitarian', 'authoritarian',
                                                  'materialist', 'spiritualist'):
            return b(self._ethic(k0[3:]))
        if k0 in _ASCENSION_PERK:
            return b(_ASCENSION_PERK[k0] in self.perks)
        if k0 in ('has_purity_ascension', 'has_cloning_ascension', 'has_mutation_ascension'):
            return b(False) if not _dlc_trigger_installed('has_biogenesis_dlc') else None
        if k0 in ('has_civic', 'has_valid_civic'):
            return str(v) in self.civics
        if k0 == 'has_origin':
            return str(v) == self.origin
        if k0 == 'has_ethic':
            return str(v) in self.ethics
        if k0 == 'has_tradition':
            return str(v) in self.traditions
        if k0 == 'has_ascension_perk':
            return str(v) in self.perks
        if k0 == 'has_technology':
            return str(v) in self.techs
        if k0 == 'has_country_flag':
            return str(v) in self.flags
        if k0 == 'has_modifier':
            return str(v) in self.modifiers
        if k0 == 'always':
            return yes
        return None

    def block(self, blk, mode='AND'):
        """块求值：mode AND / OR / NOR / NAND。"""
        if blk is None:
            return True
        items = []
        if isinstance(blk, list):
            for x in blk:
                items.append(self.block(x, 'AND'))
        elif isinstance(blk, dict):
            for k, v in blk.items():
                vals = v if isinstance(v, list) and k not in ('if',) else [v]
                for one in vals:
                    if k in ('AND', 'OR', 'NOR', 'NAND'):
                        items.append(self.block(one, k))
                    elif k == 'NOT':
                        r = self.block(one, 'AND')
                        items.append(None if r is None else not r)
                    elif k in ('if', 'limit', 'which', 'value', '_op', '_value', '_values'):
                        items.append(None)
                    elif k in ('custom_tooltip', 'custom_tooltip_fail') and isinstance(one, dict):
                        items.append(self.block({x: y for x, y in one.items() if x not in ('fail_text', 'success_text', 'text')}, 'AND'))
                    elif k in ('fail_text', 'success_text', 'text'):
                        continue
                    elif isinstance(one, dict):
                        # ideology? = {is_pacifist = yes} 这类子作用域：只认 ideology（= 本国理念）
                        items.append(self.block(one, 'AND') if k.rstrip('?') == 'ideology' else None)
                    else:
                        items.append(self.atom(k, one))
        else:
            return None
        def all3(xs):
            if any(x is False for x in xs):
                return False
            return None if any(x is None for x in xs) else True
        def any3(xs):
            if any(x is True for x in xs):
                return True
            return None if any(x is None for x in xs) else False
        if mode == 'AND':
            return all3(items)
        if mode == 'OR':
            return any3(items)
        if mode == 'NOR':
            r = any3(items)
            return None if r is None else not r
        if mode == 'NAND':
            r = all3(items)
            return None if r is None else not r
        return None


@action('list_agendas', '议会议程（只读）：当前议程和进度、游戏校验现在能选的议程（带效果：进行中修正 modifier、启动后修正 finish_modifier）',
        params={'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_agendas(ctx, max_age_s: float = 60) -> dict:
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    _, c = s.country(None)
    gov = c.get('government') or {}
    pipe = ctx.pipe()
    rows, unavailable = [], []
    tr = _CountryTriggers(s)
    for k, d in _agenda_defs().items():
        if not d['dlc_ok']:
            continue
        pot = tr.block(d['potential'])
        if pot is False:
            continue
        r = pipe.request('council_agenda', agenda=k, dry_run=True)
        if not r.get('game_ok'):
            continue  # 冷却中 / 不存在
        allow = tr.block(d['allow'])
        row = {'agenda': k, 'name': render({'key': f'council_agenda_{k}_name'}) or k,
               'modifier': d['modifier'], 'finish_modifier': d['finish_modifier']}
        if pot is None or allow is None:
            row['uncertain'] = '条件里有工具看不懂的触发器，界面列表里核对一下'
        (unavailable if allow is False else rows).append(row)
    return {'current': gov.get('council_agenda'), 'progress': _f_or_none(gov.get('council_agenda_progress')),
            'available': rows, 'unavailable_allow_failed': [r['agenda'] for r in unavailable],
            'note': '选：run_action set_agenda {agenda}。换议程保留已有进度（游戏 effect 说明原文）；但当前议程进度已满（可启动）时界面不让换。'
                    '进度 = 每位议员每月 10 + 技能 0.5/级（defines），议员越多越快。'
                    '启动：2328.07 观察到进度满后议程自己进了"已启动"，没有我们的命令；提前花凝聚力启动暂不提供（游戏校验不查花费，没核实）'}


@action('set_agenda', '【会改动游戏】选议会议程——和议会界面议程列表点一项一样（游戏校验）',
        params={'agenda': '议程键（list_agendas 里的，如 agenda_evolving_society）', 'dry_run': '只校验，默认 false'})
def _set_agenda(ctx, agenda, dry_run: bool = False) -> dict:
    d = _agenda_defs().get(str(agenda))
    if d is None:
        raise ValueError(f'没有议程 {agenda}（list_agendas）')
    if not d['dlc_ok']:
        raise ValueError(f'议程 {agenda} 需要未安装的 DLC：{d["requires_dlc"]}')
    tr = _CountryTriggers(ctx.snapshot(300))
    pot, allow = tr.block(d['potential']), tr.block(d['allow'])
    if pot is False or allow is False:
        # 游戏校验不查 potential / allow——不拦就等于选了界面不给选的议程
        raise ValueError(f'议程 {agenda} 本国不满足条件（{"potential" if pot is False else "allow"}），界面不会给选')
    r = ctx.pipe().request('council_agenda', agenda=str(agenda), dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}
    if out['ok'] and not dry_run:
        import time
        time.sleep(0.6)
        try:
            _, c = ctx.snapshot(0).country(None)
            out['council_agenda_now'] = (c.get('government') or {}).get('council_agenda')
        except Exception:  # noqa: BLE001
            pass
    return out


# ---------------- 公民性 / 政府改革（2026-12-02，静态分析 + 读内存；见 CLAUDE.md） ----------------
_CIVIC_DEFS: dict = {}


def _civic_defs() -> dict:
    """common/governments/civics（不含起源）：{键: {potential, possible, modifier, dlc_ok, requires_dlc}}"""
    if _CIVIC_DEFS:
        return _CIVIC_DEFS
    from . import config
    from .clausewitz import parse_bytes
    for f in sorted((config.GAME_DIR / 'common' / 'governments' / 'civics').glob('*.txt')):
        if 'origin' in f.name or 'README' in f.name:
            continue
        try:
            data = parse_bytes(f.read_bytes())
        except Exception:  # noqa: BLE001
            continue
        for k, v in (data.items() if isinstance(data, dict) else []):
            if not isinstance(v, dict) or not str(k).startswith('civic_'):
                continue
            import re
            req = _dlc_requirements(v.get('potential')) + _dlc_requirements(v.get('possible'))
            # playable 里的 DLC / 物种包（has_toxoids、has_infernals …）也算
            req += [t for t in re.findall(r"'(has_\w+)': 'yes'", str(v.get('playable')))
                    if t.endswith('_dlc') or t[4:] in ('toxoids', 'infernals', 'lithoids', 'plantoids', 'necroids', 'aquatics', 'humanoids', 'ancrel')]
            _CIVIC_DEFS[k] = {'potential': v.get('potential'), 'possible': v.get('possible'), 'modifier': v.get('modifier'),
                              'cost': int(float(v.get('cost') or 1)) if str(v.get('cost') or '1').replace('.', '').isdigit() else 1,
                              'modification': v.get('modification'),
                              'playable': v.get('playable'), 'requires_dlc': sorted(set(req)) or None,
                              'dlc_ok': (not req) or all(_dlc_trigger_installed(t) for t in req)}
    return _CIVIC_DEFS


class _GovCond:
    """政府条件块（civics 的 potential / possible）：ethics / authority / civics / origin = { value / NOT / OR / NOR … }。
    True / False / None（看不懂）。"""

    def __init__(self, s, civics_override=None):
        _, c = s.country(None)
        gov = c.get('government') or {}
        self.sets = {'ethics': set(_as_list_any((c.get('ethos') or {}).get('ethics'))),
                     'authority': {gov.get('authority')},
                     'civics': set(civics_override if civics_override is not None else _as_list_any(gov.get('civics'))),
                     'origin': {gov.get('origin')}}
        self.tr = _CountryTriggers(s)

    def _vals(self, cat, blk, mode='AND'):
        """类别内：value = X 表示"有 X"。"""
        have = self.sets[cat]
        items = []
        for k, v in (blk.items() if isinstance(blk, dict) else []):
            for one in (v if isinstance(v, list) else [v]):
                if k == 'value':
                    items.append(str(one) in have)
                elif k in ('AND', 'OR', 'NOR', 'NAND'):
                    items.append(self._vals(cat, one, k))
                elif k == 'NOT':
                    r = self._vals(cat, one, 'AND')
                    items.append(None if r is None else not r)
                elif k in ('text',):
                    continue
                else:
                    items.append(None)
        return _combine(items, mode)

    def block(self, blk, mode='AND'):
        if blk is None:
            return True
        items = []
        for k, v in (blk.items() if isinstance(blk, dict) else []):
            for one in (v if isinstance(v, list) else [v]):
                if k in self.sets:
                    items.append(self._vals(k, one, 'AND'))
                elif k in ('AND', 'OR', 'NOR', 'NAND'):
                    items.append(self.block(one, k))
                elif k == 'NOT':
                    r = self.block(one, 'AND')
                    items.append(None if r is None else not r)
                elif k in ('text', 'custom_tooltip'):
                    continue
                elif k == 'always':
                    items.append(str(one) == 'yes')
                elif k == 'country_type':
                    items.append(self._vals_simple(one, {'default'}))
                elif k in ('species_class', 'species_archetype'):
                    items.append(None)
                else:
                    items.append(self.tr.block({k: one}))
        return _combine(items, mode)

    @staticmethod
    def _vals_simple(blk, have):
        if isinstance(blk, dict) and 'value' in blk:
            return str(blk['value']) in have
        if isinstance(blk, dict) and 'NOT' in blk and isinstance(blk['NOT'], dict) and 'value' in blk['NOT']:
            return str(blk['NOT']['value']) not in have
        return None


def _combine(items, mode):
    def all3(xs):
        if any(x is False for x in xs):
            return False
        return None if any(x is None for x in xs) else True
    def any3(xs):
        if any(x is True for x in xs):
            return True
        return None if any(x is None for x in xs) else False
    if mode == 'AND':
        return all3(items)
    if mode == 'OR':
        return any3(items)
    if mode == 'NOR':
        r = any3(items)
        return None if r is None else not r
    if mode == 'NAND':
        r = all3(items)
        return None if r is None else not r
    return None


def _civic_points(s) -> dict:
    """公民性点数 = defines GOVERNMENT_CIVIC_POINTS_BASE (2) + max(0, country_government_civic_points_add)（civics/00_README.txt）。
    加点来源（2026-12-02 全目录 grep）：科技 tech_galactic_administration、少数公民性 / 起源的 modifier、first contact 的静态修正。"""
    import re
    from . import config
    _, c = s.country(None)
    gov = c.get('government') or {}
    tr = _CountryTriggers(s)
    add, src = 0, []
    if 'tech_galactic_administration' in tr.techs:
        add += 1
        src.append('tech_galactic_administration')
    gd = config.GAME_DIR / 'common'
    texts = {}
    for f in list((gd / 'governments' / 'civics').glob('*.txt')) + list((gd / 'static_modifiers').glob('*.txt')):
        texts[f.name] = f.read_text(encoding='utf-8-sig', errors='replace')
    owned = set(_as_list_any(gov.get('civics'))) | {gov.get('origin')} | tr.modifiers
    for txt in texts.values():
        heads = list(re.finditer(r'^(\w+)\s*=\s*\{', txt, re.M))
        for i, m in enumerate(heads):
            if m.group(1) not in owned:
                continue
            body = txt[m.end():heads[i + 1].start() if i + 1 < len(heads) else len(txt)]
            n = sum(int(x) for x in re.findall(r'country_government_civic_points_add\s*=\s*(-?\d+)', body))
            if n:
                add += n
                src.append(m.group(1))
    total = 2 + max(0, add)
    used = sum(_civic_defs().get(str(x), {}).get('cost', 1) for x in _as_list_any(gov.get('civics')))
    return {'total': total, 'used': used, 'free': total - used, 'sources': src,
            'note': '有条件的加点（科技 swap 等）按无条件算，界面"Civic Picks Left"为准'}


def _civic_ok(s, key, civics_after) -> tuple:
    """(potential, possible) 按改革后的公民性集合算。possible 里的"不能和某公民性同时选"要用改革后的集合（去掉自己）。"""
    d = _civic_defs()[key]
    g = _GovCond(s, [c for c in civics_after if c != key])
    return g.block(d['potential']), g.block(d['possible'])


@action('list_civics', '公民性（只读）：当前公民性、本国条件允许的可加公民性（带修正 modifier），以及游戏对"加这一个"的校验结果（含改革花费原因）',
        params={'max_age_s': '快照最大陈旧秒数，默认 60', 'check_game': '逐个让游戏校验（约 2–5 秒），默认 true'})
def _list_civics(ctx, max_age_s: float = 60, check_game: bool = True) -> dict:
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    _, c = s.country(None)
    gov = c.get('government') or {}
    cur = [str(x) for x in _as_list_any(gov.get('civics'))]
    live = ctx.pipe().request('reform_civics').get('civics')
    if live:
        cur = live.split(',')
    rows = []
    for k, d in _civic_defs().items():
        if k in cur or not d['dlc_ok'] or str(d.get('playable') or '').strip() == "{'always': 'no'}":
            continue
        if d.get('modification') == 'no':
            continue  # 开局后不能加 / 去（游戏文件 modification = no）
        pot, pos = _civic_ok(s, k, cur + [k])
        add = _CountryTriggers(s).block(d['modification'].get('add')) if isinstance(d.get('modification'), dict) else True
        if pot is False or pos is False or add is False:
            continue
        row = {'civic': k, 'name': render({'key': k}) or k, 'modifier': d['modifier']}
        if pot is None or pos is None or add is None:
            row['uncertain'] = '条件里有工具看不懂的部分'
        if check_game:
            r = ctx.pipe().request('reform_civics', civics=','.join(cur + [k]), dry_run=True)
            row['game_ok'] = bool(r.get('game_ok'))
            if not r.get('game_ok'):
                row['why'] = r.get('output')
        rows.append(row)
    return {'current': cur, 'civic_points': _civic_points(s), 'addable': rows,
            'note': '加：run_action add_civic {civic}（换掉一个：再给 replace）。改革花费凝聚力（录制时界面 4760，库存不够游戏会拒，原因 '
                    'GOVERNMENT_CHANGE_CANNOT_AFFORD）。空余名额数在改革界面"Civic Picks Left"，存档里没有——超出名额的组合以游戏校验为准'}


@action('add_civic', '【会改动游戏】政府改革：加一个公民性（或用 replace 换掉一个）——和改革界面选公民性后点 Reform 一样（游戏校验花费和条件，花凝聚力）',
        params={'civic': '要加的公民性键（list_civics 里的）', 'replace': '同时去掉的现有公民性（可选）', 'dry_run': '只校验，默认 false'})
def _add_civic(ctx, civic, replace=None, dry_run: bool = False) -> dict:
    d = _civic_defs().get(str(civic))
    if d is None:
        raise ValueError(f'没有公民性 {civic}')
    if not d['dlc_ok']:
        raise ValueError(f'公民性 {civic} 需要未安装的 DLC：{d["requires_dlc"]}')
    s = ctx.snapshot(120)
    pipe = ctx.pipe()
    live = pipe.request('reform_civics').get('civics') or ''
    cur = [x for x in live.split(',') if x] or [str(x) for x in _as_list_any(((s.country(None)[1]).get('government') or {}).get('civics'))]
    if str(civic) in cur:
        raise ValueError(f'已经有 {civic}')
    if d.get('modification') == 'no':
        raise ValueError(f'公民性 {civic} 开局后不能加（游戏文件 modification = no）')
    if replace is not None and _civic_defs().get(str(replace), {}).get('modification') == 'no':
        raise ValueError(f'公民性 {replace} 开局后不能去掉（modification = no）')
    if replace is not None and str(replace) not in cur:
        raise ValueError(f'现有公民性里没有 {replace}：{cur}')
    after = [x for x in cur if x != str(replace)] + [str(civic)]
    pot, pos = _civic_ok(s, str(civic), after)
    add_ok = _CountryTriggers(s).block(d['modification'].get('add')) if isinstance(d.get('modification'), dict) else True
    if pot is None or add_ok is None:
        raise ValueError(f'公民性 {civic} 的条件工具判断不了（物种类型等），先在改革界面看它在不在可选列表里')
    if add_ok is False:
        raise ValueError(f'公民性 {civic} 现在不能加（modification.add 条件不满足）')
    if pot is False or pos is False:
        # 游戏校验查 possible，但不查 potential（同议程 / 法令的坑）——这里拦
        raise ValueError(f'公民性 {civic} 本国不满足条件（{"potential" if pot is False else "possible"}），界面不会给选')
    pts = _civic_points(s)
    need = sum(_civic_defs().get(x, {}).get('cost', 1) for x in after)
    if need > pts['total']:
        # 【坑】游戏的改革校验不查公民性点数（2331.01 实测：一次加两个也说可以）——这里拦
        raise ValueError(f'公民性点数不够：改革后要 {need}，本国共 {pts["total"]}（{pts["sources"]}）。用 replace 换掉一个')
    r = pipe.request('reform_civics', civics=','.join(after), dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run), 'civics_after': after}
    if out['ok'] and not dry_run:
        import time
        time.sleep(0.6)
        out['civics_now'] = pipe.request('reform_civics').get('civics')
    return out


# ---------------- 外交态势（2026-12-02，存档核对；大臣缺口 A） ----------------
# 存档：国家 X 的 relations_manager.relation 里 {owner=X, country=Y} 那条 = X 对 Y 的看法：relation_current（总看法）、
# modifier 列表（{modifier, value, start_date?, decay?}）、trust、threat、hostile / borders / 各协定。
# 宣战理由：国家 X 的 modules.standard_diplomacy_module.casus_belli = [{type, owner（省略 = 0）, country}]——X 持有的、对 country 的 CB。
# 【已验证 2331.01】两个堕落帝国都没有 CB 模块条目；1 / 16777221 / 16777223 / 1174405132 对我方有 cb_subjugation。

def _opinion_entry(s, owner_id: str, target_id: str) -> dict:
    _, c = s.country(owner_id)
    for r in _as_list_any((c.get('relations_manager') or {}).get('relation')):
        if isinstance(r, dict) and str(r.get('country')) == str(target_id):
            return r
    return {}


def _cbs_of(s, owner_id: str) -> list:
    _, c = s.country(owner_id)
    mod = ((c.get('modules') or {}).get('standard_diplomacy_module') or {})
    return [x for x in _as_list_any(mod.get('casus_belli')) if isinstance(x, dict)]


@action('list_diplomatic_standing', '外交态势（只读，只看接触过的国家）：每个国家对我方的看法（总值 + 各项修正：谁因为什么喜欢 / 讨厌我们）、'
        '信任、威胁、协定，以及谁对我们握有宣战理由（casus belli）、我们对谁有',
        params={'country_id': '只看这一个国家（可选）', 'max_age_s': '快照最大陈旧秒数，默认 300'})
def _list_diplomatic_standing(ctx, country_id=None, max_age_s: float = 300) -> dict:
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    known = s.known_country_ids() - {me}
    if country_id is not None:
        if str(country_id) not in known:
            raise ValueError(f'没有接触过国家 {country_id}')
        known = {str(country_id)}
    ours = {}
    for x in _cbs_of(s, me):
        ours.setdefault(str(x.get('country')), []).append(x.get('type'))
    rows = []
    for cid in sorted(known, key=lambda x: int(x)):
        try:
            _, c = s.country(cid)
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(c, dict):
            continue
        theirs = _opinion_entry(s, cid, me)
        mine = _opinion_entry(s, me, cid)
        mods = []
        for m in _as_list_any(theirs.get('modifier')):
            if isinstance(m, dict):
                key = m.get('modifier')
                mods.append({'modifier': key, 'name': render({'key': str(key)}) or key, 'value': _f_or_none(m.get('value')),
                             'since': m.get('start_date'), 'decays': m.get('decay') == 'yes'})
        their_cb = sorted({x.get('type') for x in _cbs_of(s, cid) if str(x.get('country')) == me and str(x.get('owner', '0')) == str(cid)})
        pacts = [k for k in ('defensive_pact', 'research_agreement', 'commercial_pact', 'non_aggression_pledge', 'embassy',
                             'migration_access', 'guarantee', 'alliance', 'closed_borders', 'rivalry', 'hostile') if mine.get(k) not in (None, 'no')]
        rows.append({'country_id': int(cid), 'name': render(c.get('name')), 'type': c.get('type'),
                     'relation_value': _f_or_none(theirs.get('relation_current')), 'opinion_modifiers': mods,
                     'their_trust': _f_or_none(theirs.get('trust')), 'their_threat_from_us': _f_or_none(theirs.get('threat')),
                     'pacts_and_flags': pacts,
                     'casus_belli_they_hold_on_us': their_cb, 'casus_belli_we_hold_on_them': sorted(set(ours.get(cid, [])))})
    danger = [r for r in rows if set(r['casus_belli_they_hold_on_us']) - {'cb_proxy_war'}]
    return {'snapshot_date': s.date, 'countries': rows,
            'watch': [{'country_id': r['country_id'], 'name': r['name'], 'cb': r['casus_belli_they_hold_on_us'],
                       'relation_value': r['relation_value']} for r in danger],
            'note': 'relation_value = 存档 relation_current（两个方向存的是同一个数，不是单方看法；含理念等存档里没有的基础项，'
                    '所以和修正之和对不上）。对方态度的来源看 opinion_modifiers（对方那条关系里的修正）。'
                    'watch = 对我方握有实质宣战理由的国家（cb_proxy_war 是代理战争，单列不算）。堕落帝国的惩戒多半走事件而不是 CB，'
                    '看 opinion_modifiers 里的 opinion_refused_fallen_empire_request 之类'}


# ---------------- 巨构（只读；2026-12-02，大臣缺口 B） ----------------
_MEGA_DEFS: dict = {}


def _mega_defs() -> dict:
    """common/megastructures：{键: {upgrade_from, prerequisites, cost, build_time, tech_in_possible, dlc, placement}}"""
    if _MEGA_DEFS:
        return _MEGA_DEFS
    import re
    from . import config
    from .clausewitz import parse_bytes
    gd = config.GAME_DIR / 'common'
    num = re.compile(r'^(@\w+)\s*=\s*(-?[\d.]+)', re.M)
    gvars = {}
    for f in sorted((gd / 'scripted_variables').glob('*.txt')):
        gvars.update(dict(num.findall(f.read_bytes().decode('utf-8-sig', errors='ignore'))))
    for f in sorted((gd / 'megastructures').glob('*.txt')):
        raw = f.read_bytes()
        local = {**gvars, **dict(num.findall(raw.decode('utf-8-sig', errors='ignore')))}
        try:
            d = parse_bytes(raw)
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
                ok = ok and (_dlc_trigger_installed(t) if t.startswith('has_') else
                             any(w in ' '.join(_installed_dlc_folders()) for w in t.lower().replace("'", '').split()[:1]))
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


@action('list_megastructures', '巨构（只读）：我方现有巨构（含破损的环世界等）及其下一阶段 / 修复（花费、工期、需要的科技、有没有）；'
        '以及新建各类巨构需要的科技和 DLC。建 / 修目前只有 build_habitat（栖息地）能下单',
        params={'max_age_s': '快照最大陈旧秒数，默认 300'})
def _list_megastructures(ctx, max_age_s: float = 300) -> dict:
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    defs = _mega_defs()
    techs = _CountryTriggers(s).techs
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
        ok = d['dlc_ok'] and all(x != 'is_nomadic' and _dlc_trigger_installed(x) for x in tdlc)
        starts.append({'type': k, 'name': render({'key': k}) or k, 'cost': d['cost'], 'build_days': d['build_days'],
                       'needs_tech': need, 'missing_tech': [x for x in need if x not in techs],
                       'dlc_ok': ok, 'requires_dlc': sorted(set((d['requires_dlc'] or []) + tdlc)) or None})
    starts.sort(key=lambda r: (not r['dlc_ok'], len(r['missing_tech']), r['type']))
    return {'ours': ours, 'new_builds': starts, 'has_mega_engineering': 'tech_mega_engineering' in techs,
            'note': '修复破损环世界 = 巨构"升级"（ring_world_ruined → ring_world_restored，10000 合金、3600 天，要 tech_mega_engineering、'
                    '星系内全部星球已勘测）。升级 / 新建非栖息地巨构的下单命令还没做（等有 Mega-Engineering 再录）'}


# ---------------- 物种权利：生活标准 / 人口控制 / 移民控制 / 兵役 …（2026-12-02，大臣缺口 D） ----------------
# 命令同公民身份（虚表 0x25712c0），核心按键前缀找权利设置里的那一格、在公民身份库前后找该类别的类型库（运行时按首项名字核对）。
# 【已验证 dry-run 2206】人类：living_standard_* 在 +0x18、military_service_ +0x20、population_control_ +0x38、migration_control_ +0x48。
# **游戏校验不查权利类型的 potential / allow**（academic_privilege 要唯物主义，非唯物主义国家也说接受）——这里自己按游戏文件算。
_RIGHT_CATS = {'citizenship': 'citizenship_types', 'living_standard': 'living_standards', 'military_service': 'military_service_types',
               'slavery': 'slavery_types', 'purge': 'purge_types', 'population_control': 'population_controls',
               'migration_control': 'migration_controls', 'colonization_control': 'colonization_controls'}
_RIGHT_DEFS: dict = {}


def _right_defs() -> dict:
    """{类别: {键: {potential, allow, dlc_ok}}}"""
    if _RIGHT_DEFS:
        return _RIGHT_DEFS
    from . import config
    from .clausewitz import parse_bytes
    base = config.GAME_DIR / 'common' / 'species_rights'
    for cat, folder in _RIGHT_CATS.items():
        out = {}
        for f in sorted((base / folder).glob('*.txt')):
            try:
                d = parse_bytes(f.read_bytes())
            except Exception:  # noqa: BLE001
                continue
            for k, v in (d.items() if isinstance(d, dict) else []):
                if isinstance(v, dict) and str(k).startswith(cat + '_'):
                    req = _dlc_requirements(v.get('potential')) + _dlc_requirements(v.get('allow'))
                    out[k] = {'potential': v.get('potential'), 'allow': v.get('allow'), 'requires_dlc': req or None,
                              'dlc_ok': all(_dlc_trigger_installed(t) for t in req)}
        _RIGHT_DEFS[cat] = out
    return _RIGHT_DEFS


class _SpeciesTriggers:
    """物种作用域（from = 本国）的权利条件求值：True / False / None（看不懂）。fail_text 收集到 self.fails。"""

    def __init__(self, s, species_id):
        _, c = s.country(None)
        self.s, self.c = s, c
        self.sid = str(species_id)
        sp_db = s._section('species_db') or {}
        self.sp = sp_db.get(self.sid) or {}
        self.traits = set(_as_list_any((self.sp.get('traits') or {}).get('trait')))
        founder = str(c.get('founder_species_ref'))
        fsp = sp_db.get(founder) or {}
        self.same_species = self.sid == founder or str(self.sp.get('base_ref')) == founder or str(fsp.get('base_ref')) == self.sid
        self.robotic = self.sp.get('class') in ('ROBOT', 'MACHINE') or 'trait_mechanical' in self.traits or 'trait_machine_unit' in self.traits
        self.rights, _ = _rights_of(c, self.sid)
        self.ct = _CountryTriggers(s)
        self.policy_flags = set(_as_list_any(c.get('policy_flags')))
        self.civics = set(_as_list_any((c.get('government') or {}).get('civics')))
        self.fails = []

    def country(self, blk):
        """from = { … }：国家作用域。"""
        if not isinstance(blk, dict):
            return None
        items = []
        for k, v in blk.items():
            for one in (v if isinstance(v, list) else [v]):
                if k == 'has_policy_flag':
                    items.append(str(one) in self.policy_flags)
                elif k == 'is_worker_coop_empire':
                    items.append(('civic_worker_coop' in self.civics) == (str(one) == 'yes'))
                elif k in ('is_genocidal_infernal',):
                    items.append(str(one) != 'yes')  # 本机没有 Infernals DLC
                elif k in ('AND', 'OR', 'NOR', 'NAND', 'NOT'):
                    r = self.country(one)
                    items.append(r if k == 'AND' else (None if r is None else (not r) if k == 'NOT' else r) if k != 'OR' else r)
                    if k in ('OR', 'NOR', 'NAND'):
                        sub = [self.country({kk: vv}) for kk, vv in one.items()] if isinstance(one, dict) else [None]
                        items[-1] = _combine(sub, k)
                else:
                    items.append(self.ct.block({k: one}))
        return _combine(items, 'AND')

    def atom(self, k, v):
        yes = str(v) == 'yes'
        if k == 'exists':
            return True
        if k == 'has_trait':
            return str(v) in self.traits
        if k == 'is_robotic_species':
            return self.robotic == yes
        if k in ('is_cruise_passenger', 'is_shackled_robot_species_rights', 'has_resource_slavery_type'):
            return (False if not self.robotic or k != 'is_shackled_robot_species_rights' else None) == yes if not self.robotic else None
        if k == 'is_same_species':
            return self.same_species if str(v) == 'from' else None
        if k in ('has_citizenship_type', 'has_purge_type', 'has_slavery_type', 'has_living_standard', 'has_military_service_type'):
            if not isinstance(v, dict) or str(v.get('country')) != 'from':
                return None
            cat = {'has_citizenship_type': 'citizenship', 'has_purge_type': 'purge', 'has_slavery_type': 'slavery',
                   'has_living_standard': 'living_standard', 'has_military_service_type': 'military_service'}[k]
            return self.rights.get(cat) == str(v.get('type'))
        if k == 'species_rights_robot_full_rights_check':
            return None if self.robotic else (not yes)
        return None

    def block(self, blk, mode='AND'):
        if blk is None:
            return True
        if isinstance(blk, list):
            return _combine([self.block(x, 'AND') for x in blk], mode)
        if not isinstance(blk, dict):
            return None
        items = []
        keys = list(blk.items())
        i = 0
        while i < len(keys):
            k, v = keys[i]
            for one in (v if isinstance(v, list) and k not in ('if',) else [v]):
                if k in ('AND', 'OR', 'NOR', 'NAND'):
                    items.append(self.block(one, k))
                elif k == 'NOT':
                    r = self.block(one, 'AND')
                    items.append(None if r is None else not r)
                elif k in ('hidden_trigger',):
                    items.append(self.block(one, 'AND'))
                elif k == 'custom_tooltip':
                    body = {x: y for x, y in one.items() if x not in ('fail_text', 'success_text', 'text')} if isinstance(one, dict) else None
                    r = self.block(body, 'AND') if body is not None else None
                    if r is False and isinstance(one, dict) and one.get('fail_text'):
                        self.fails.append(str(one['fail_text']))
                    items.append(r)
                elif k == 'from':
                    items.append(self.country(one))
                elif k == 'if':
                    for branch in (one if isinstance(one, list) else [one]):
                        lim = self.block((branch or {}).get('limit'), 'AND') if isinstance(branch, dict) else None
                        rest = {x: y for x, y in branch.items() if x != 'limit'} if isinstance(branch, dict) else {}
                        els = dict(keys).get('else')
                        if lim is True:
                            items.append(self.block(rest, 'AND'))
                        elif lim is False:
                            items.append(self.block(els, 'AND') if els is not None else True)
                        else:
                            items.append(None)
                elif k == 'else':
                    pass  # 和 if 一起处理
                else:
                    items.append(self.atom(k, one))
            i += 1
        return _combine(items, mode)


@action('list_species_right_options', '物种权利选项（只读）：某物种每一类权利（生活标准 living_standard、兵役、人口控制、移民控制、殖民控制、'
        '公民身份…）的当前值和按游戏文件条件算出的可选项（不可选的带游戏的失败原因键）。默认建国物种',
        params={'species_id': '物种 ID（list_species_rights 里的），默认建国物种', 'category': '只看一类（如 living_standard），可选',
                'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_species_right_options(ctx, species_id=None, category=None, max_age_s: float = 60) -> dict:
    s = ctx.snapshot(max_age_s)
    _, c = s.country(None)
    sid = str(species_id if species_id is not None else c.get('founder_species_ref'))
    if sid not in [str(x) for x in _as_list_any(c.get('owned_species_refs'))]:
        raise ValueError(f'物种 {sid} 不在我方（list_species_rights）')
    out = {}
    for cat, defs in _right_defs().items():
        if category and cat != category:
            continue
        tr = _SpeciesTriggers(s, sid)
        cur = tr.rights.get(cat)
        ok, blocked, unsure = [], [], []
        for k, d in defs.items():
            if not d['dlc_ok']:
                continue
            t = _SpeciesTriggers(s, sid)
            pot = t.block(d['potential'])
            if pot is False:
                continue
            allow = t.block(d['allow'])
            if allow is False:
                blocked.append({'key': k, 'why': sorted(set(t.fails)) or None})
            elif pot is None or allow is None:
                unsure.append(k)
            else:
                ok.append(k)
        out[cat] = {'current': cur, 'allowed': ok, 'blocked': blocked, 'uncertain': unsure}
    return {'species_id': int(sid), 'rights': out,
            'note': '改：run_action set_species_right {species_id, right: 类型键, dry_run}。只放行 allowed 里的（游戏命令校验不查条件）。'
                    'uncertain = 条件里有工具看不懂的触发器，先在物种权利界面看'}


@action('set_species_right', '【会改动游戏】改某物种的一项权利（生活标准 / 兵役 / 人口控制 / 移民控制 / 殖民控制 / 公民身份…）——物种权利界面同款命令，只改这一项。'
        '游戏命令校验不查条件，这里按游戏文件算，只放行条件满足的',
        params={'species_id': '物种 ID', 'right': '类型键（list_species_right_options 的 allowed 里，如 living_standard_utopian）',
                'dry_run': '只校验，默认 false'})
def _set_species_right(ctx, species_id, right, dry_run: bool = False) -> dict:
    s = ctx.snapshot(30)
    _, c = s.country(None)
    sid = str(int(species_id))
    if sid not in [str(x) for x in _as_list_any(c.get('owned_species_refs'))]:
        raise ValueError(f'物种 {sid} 不在我方')
    key = str(right)
    cat = next((x for x in _RIGHT_CATS if key.startswith(x + '_')), None)
    if cat is None or key not in _right_defs()[cat]:
        raise ValueError(f'不认识的权利类型 {key}')
    if cat == 'citizenship':
        raise ValueError('公民身份用 set_citizenship（那边有更细的检查）')
    d = _right_defs()[cat][key]
    if not d['dlc_ok']:
        raise ValueError(f'{key} 需要未安装的 DLC：{d["requires_dlc"]}')
    t = _SpeciesTriggers(s, sid)
    if t.rights.get(cat) == key:
        raise ValueError(f'物种 {sid} 已经是 {key}')
    pot, allow = t.block(d['potential']), t.block(d['allow'])
    if pot is False or allow is False:
        raise ValueError(f'{key} 不满足条件（{"potential" if pot is False else "allow"}）：{sorted(set(t.fails)) or "无原因键"}')
    if pot is None or allow is None:
        raise ValueError(f'{key} 的条件工具判断不了，先在物种权利界面核对')
    r = ctx.pipe().request('set_citizenship', species_id=int(sid), citizenship=key, dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run), 'category': cat, 'from': t.rights.get(cat)}


# ---------------- 自动化全家（2026-12-02，皇帝："整个帝国都有自动化的工具 都可加以利用 但不要放松监管"） ----------------
# 舰队自动化勾选项（exe 字符串 AUTOMATION_* + 本地化 *_TT 说明）。**游戏校验不按船种限制勾选项**（2207 dry-run：军舰勾采矿站也接受），
# 这里按功能分：科学船 / 建造船；DLC 专用的按本机 dlc/ 过滤。
_FLEET_AUTOMATION = {
    'shipclass_science_ship': {
        'explore': ('AUTOMATION_EXPLORE', None, '探索未知星系'),
        'survey': ('AUTOMATION_SURVEY', None, '勘测星系'),
        'anomalies': ('AUTOMATION_ANOMALIES', None, '调查异常'),
        'special_projects': ('AUTOMATION_COMPLETE_SPECIAL_PROJECTS', None, '完成特殊项目'),
        'digsites': ('AUTOMATION_DIGSITES', None, '考古发掘'),
        'astral_rifts': ('AUTOMATION_ASTRAL_RIFTS', 'has_astral_planes_dlc', '星界裂隙'),
    },
    'shipclass_constructor': {
        'mining_stations': ('AUTOMATION_MINING_STATIONS', None, '在境内资源点自动建采矿站'),
        'research_stations': ('AUTOMATION_RESEARCH_STATIONS', None, '在境内研究资源点自动建研究站'),
        'observation_posts': ('AUTOMATION_OBSERVATION_POSTS', None, '在境内前超光速文明上空自动建观察站'),
        'gravity_snares': ('AUTOMATION_SEND_GRAVITY_SNARES', 'has_grand_archive_dlc', '部署引力陷阱捕捉太空生物'),
    },
}


@action('list_fleet_automation_options', '舰队自动化可选项（只读）：按船种列出勾选项（科学船 / 建造船）、说明、本机是否可用（DLC）',
        params={})
def _list_fleet_automation_options(ctx) -> dict:
    out = {}
    for cls, opts in _FLEET_AUTOMATION.items():
        out[cls] = [{'option': k, 'internal': v[0], 'what': v[2], 'available': (v[1] is None or _dlc_trigger_installed(v[1])),
                     'requires_dlc': v[1]} for k, v in opts.items()]
    return {'options': out, 'note': '开：run_action automate_fleet {fleet_id, options: [..], dry_run}。开了以后舰队原有指令会被自动化接管；'
                                    '关：给舰队下任意普通指令（move_fleet 等）就退出自动化'}


@action('automate_fleet', '【会改动游戏】舰队自动化——和舰队面板"自动化"一样（科学船：探索 / 勘测 / 异常…；建造船：自动建采矿站 / 研究站 / 观察站）。'
        '游戏校验不按船种限制勾选项，这里只放行该船种的项',
        params={'fleet_id': '我方科学船 / 建造船舰队 ID', 'options': '勾选项列表（list_fleet_automation_options 的 option 名），'
                'options 省略时：科学船 = 探索 + 勘测 + 异常，建造船 = 采矿站 + 研究站', 'dry_run': '只校验，默认 false'})
def _automate_fleet(ctx, fleet_id, options=None, dry_run: bool = False) -> dict:
    s = ctx.snapshot(60)
    own = {str(f['fleet_id']): f for f in s.fleets_of(s.player_country_id(), include_stations=False, _skip_fog=True)}
    f = own.get(str(int(fleet_id)))
    if not f:
        raise ValueError(f'舰队 {fleet_id} 不是我方舰队')
    table = _FLEET_AUTOMATION.get(f.get('class'))
    if not table:
        raise ValueError(f'舰队 {fleet_id} 是 {f.get("class")}，只有科学船 / 建造船能自动化')
    if options is None:
        options = ['explore', 'survey', 'anomalies'] if f.get('class') == 'shipclass_science_ship' else ['mining_stations', 'research_stations']
    if isinstance(options, str):
        options = [x.strip() for x in options.split(',') if x.strip()]
    internal = []
    for o in options:
        key = str(o).lower().replace('automation_', '')
        hit = table.get(key) or next((v for v in table.values() if v[0] == str(o).upper()), None)
        if not hit:
            raise ValueError(f'{f.get("class")} 没有自动化项 {o}；可选：{sorted(table)}')
        if hit[1] and not _dlc_trigger_installed(hit[1]):
            raise ValueError(f'{o} 需要未安装的 DLC（{hit[1]}）')
        internal.append(hit[0])
    r = ctx.pipe().request('automate_fleet', fleet_id=int(fleet_id), options=','.join(internal), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run), 'options': internal,
            'fleet_class': f.get('class'), 'previous_order': f.get('order')}


_PA_SETTING_NAMES = {
    'planet_automation_deficit_restriction': '防赤字：会造成赤字时不建',
    'planet_automation_designation_construction': '按规划方向建造区划 / 建筑',
    'planet_automation_upgrade_buildings': '自动升级建筑',
    'planet_automation_amenities': '宜居不足时建宜居设施',
    'planet_automation_rare_resources': '建战略资源建筑',
    'planet_automation_pop_assembly': '建人口组装（机器人等）',
    'planet_automation_housing': '住房不足时建住房',
    'planet_automation_crime': '犯罪高时建治安建筑',
    'planet_automation_clear_blockers': '自动清障碍',
    'planet_automation_biotrophy_management': '（生物营养体，DLC / 特定公民性）',
    'planet_automation_worm': '（虫子事件链）',
    'planet_automation_permanent_employment_center': '（永久雇佣中心，特定公民性）',
    'planet_automation_psi_corps_building': '（灵能军团，特定公民性）',
}


@action('set_planet_automation_setting', '【会改动游戏】星球自动化的单项勾选（Automation Settings 面板每一行：防赤字、按规划方向建造、升级建筑、宜居、住房、犯罪、清障碍…）。'
        '给 planet_id 只动这一颗；sector=true = 同星区（界面 Shift）；all=true = 全国（界面 Ctrl）',
        params={'setting': 'planet_automation_* 键（list_planet_automation 的 automation_settings 里）', 'on': 'true 勾 / false 取消',
                'planet_id': '星球 ID', 'sector': '同星区，默认 false', 'all': '全国，默认 false', 'dry_run': '只校验，默认 false'})
def _set_planet_automation_setting(ctx, setting, on, planet_id=None, sector: bool = False, all: bool = False, dry_run: bool = False) -> dict:  # noqa: A002
    if str(setting) not in _PA_SETTING_NAMES:
        raise ValueError(f'不认识的勾选项 {setting}；可选：{sorted(_PA_SETTING_NAMES)}')
    s = ctx.snapshot(120)
    cols = _our_colonies(s)
    if planet_id is None:
        if not all:
            raise ValueError('给 planet_id，或 all=true')
        pid, _, cid = cols[0]
    else:
        hit = next(((a, b, c) for a, b, c in cols if a == int(planet_id)), None)
        if hit is None:
            raise ValueError(f'星球 {planet_id} 不是我方殖民地')
        pid, _, cid = hit
    on = on if isinstance(on, bool) else str(on).lower() in ('1', 'true', 'yes', 'on')
    scope = 2 if all else (1 if sector else 0)
    r = ctx.pipe().request('planet_automation_setting', colony_id=int(cid), setting=str(setting), on=bool(on), scope=scope,
                           dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run), 'scope': ('colony', 'sector', 'empire')[scope]}
    if out['ok'] and not dry_run:
        import time
        time.sleep(0.6)
        C = ctx.snapshot(0)._section('colony') or {}
        out['now'] = {int(a): str(setting) in _as_list_any(((C.get(c) or {}).get('automation') or {}).get('settings')) for a, _, c in cols}
    return out


@action('set_automation_resource', '【会改动游戏】星球自动化可以花哪些资源（面板下方 Resources Usage 的勾；**全国设置**，所有开了自动化的星球共用）',
        params={'resource': '资源键（energy / minerals / food / alloys / consumer_goods / 战略资源…；unity / influence 不能勾）',
                'allow': 'true 允许 / false 禁止', 'dry_run': '只校验，默认 false'})
def _set_automation_resource(ctx, resource, allow, dry_run: bool = False) -> dict:
    allow = allow if isinstance(allow, bool) else str(allow).lower() in ('1', 'true', 'yes', 'on')
    r = ctx.pipe().request('automation_resource', resource=str(resource), allow=bool(allow), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run),
            'note': '当前勾选状态存档里没找到对应字段（默认全勾），改完以界面为准'}


@action('list_automation_switches', '帝国全部"自动化"开关一览（只读）：每项现在有没有工具、当前状态（能读到的）、缺的按价值排',
        params={'max_age_s': '快照最大陈旧秒数，默认 120'})
def _list_automation_switches(ctx, max_age_s: float = 120) -> dict:
    s = ctx.snapshot(max_age_s)
    pa = _list_planet_automation(ctx, max_age_s)
    fleets = s.fleets_of(s.player_country_id(), include_stations=False, _skip_fog=True)
    auto_fleets = [{'fleet_id': f['fleet_id'], 'class': f.get('class'), 'order': f.get('order')} for f in fleets
                   if f.get('class') in _FLEET_AUTOMATION]
    have = [
        {'switch': '星球自动化 开 / 关（每颗 / 星区 / 全国）', 'tool': 'set_planet_automation', 'state': {r['planet_id']: r['automation'] for r in pa['colonies']}},
        {'switch': '星球自动化勾选项（防赤字 / 按方向建造 / 升级 / 宜居 / 住房 / 犯罪 / 清障碍…）', 'tool': 'set_planet_automation_setting',
         'state': '见 list_planet_automation 的 automation_settings'},
        {'switch': '星球自动化可用资源（全国）', 'tool': 'set_automation_resource', 'state': '存档里读不到，默认全勾'},
        {'switch': '自动研究（三个领域）', 'tool': 'set_auto_research', 'state': pa['auto_research']},
        {'switch': '舰队自动化：科学船（探索 / 勘测 / 异常 / 特殊项目 / 考古）、建造船（采矿站 / 研究站 / 观察站）', 'tool': 'automate_fleet',
         'state': auto_fleets},
        {'switch': '议会议程（选择；满了游戏自己启动）', 'tool': 'set_agenda', 'state': None},
        {'switch': '每月自动市场交易', 'tool': 'set_monthly_trade', 'state': '见 list_monthly_trades'},
    ]
    missing = [
        {'switch': '星区自动扩张 / 星区设置（sector_edit_view auto_expand）', 'value': '中', 'status': '未做'},
        {'switch': '舰队模板自动补员（fleet_manager reinforce）', 'value': '中', 'status': '未做'},
        {'switch': '谍报行动自动重开（espionage autolaunch_operation）', 'value': '低', 'status': '未做'},
        {'switch': '殖民时自动开自动化（colonize_planet_view automation_toggle）', 'value': '低', 'status': '可用 set_planet_automation 事后开'},
        {'switch': '领袖升级自动选特质（autoselect_traits，游戏设置项）', 'value': '低', 'status': '未做'},
    ]
    return {'have_tools': have, 'missing_by_value': missing,
            'oversight': '自动化开着也要看：growth_report（体检）、watchlist（盯办）、各星球建造队列；自动化只在勾选的资源范围内花钱'}


# ---------------- 每月自动市场交易（2026-12-02，录制 + 静态分析；大臣缺口"每月市场单"） ----------------
# 命令见 signatures.h kMonthlyTrade*。**游戏校验只查数量（0 → Invalid Amount、> 20000 → Max amount…），不查资源能不能交易、
# 也不查要改 / 删的编号存不存在**（2207 dry-run：卖 unity、删编号 5 都说接受）——这里拦。
_MARKET_BASIC = ('energy', 'minerals', 'food', 'alloys', 'consumer_goods')


def _monthly_trades(s) -> tuple:
    """(我方每月交易 [{id, side, resource, amount, price}], 下一个编号)。
    【已核对 2208，大臣实投 4 条】存档 market.monthly_trades = [{trade_data: {trade_type: market_sell|market_buy, resource, country},
    amount, price, id}]（全部国家一张表，按 country 过滤）；market.next_monthly_trade_item_id。"""
    m = s._section('market') or {}
    me = str(s.player_country_id())
    rows = []
    for t in _as_list_any(m.get('monthly_trades')):
        if not isinstance(t, dict):
            continue
        td = t.get('trade_data') or {}
        if str(td.get('country')) != me:
            continue
        rows.append({'id': int(t['id']) if str(t.get('id', '')).lstrip('-').isdigit() else t.get('id'),
                     'side': 'sell' if td.get('trade_type') == 'market_sell' else 'buy' if td.get('trade_type') == 'market_buy' else td.get('trade_type'),
                     'resource': td.get('resource'), 'amount': _f_or_none(t.get('amount')), 'price': _f_or_none(t.get('price'))})
    return rows, m.get('next_monthly_trade_item_id')


@action('list_monthly_trades', '每月自动市场交易（只读）：现有的每月交易（存档原样）和下一个编号',
        params={'max_age_s': '快照最大陈旧秒数，默认 30'})
def _list_monthly_trades(ctx, max_age_s: float = 30) -> dict:
    s = ctx.snapshot(max_age_s)
    trades, nxt = _monthly_trades(s)
    return {'trades': trades, 'next_item_id': nxt,
            'note': '加 / 改 / 删：run_action set_monthly_trade {action: add|update|remove, resource, side: buy|sell, amount, item_id?}。'
                    '编号从 0 开始按新建顺序递增（删掉不回收）；改 / 删要给现有交易的编号'}


@action('set_monthly_trade', '【会改动游戏】每月自动市场交易——和市场界面 Automatic Trades 的"Add new monthly trade"对话框一样（每月自动按市价买 / 卖，花贸易值）。'
        'action=add 新建；update / remove 要给 item_id（list_monthly_trades）',
        params={'action': 'add / update / remove', 'resource': 'energy / minerals / food / alloys / consumer_goods（战略资源要市场允许）',
                'side': 'buy / sell', 'amount': '每月数量（1–20000）', 'price': '价格限制（卖 = 最低价、买 = 最高价；0 = 不限，默认 0）',
                'item_id': '现有交易编号（update / remove）', 'dry_run': '只校验，默认 false'})
def _set_monthly_trade(ctx, action, resource=None, side='sell', amount=0, price=0, item_id=None, dry_run: bool = False) -> dict:  # noqa: A002
    # 注：update 不给 side 时用现有交易的方向（见下）
    act = str(action).lower()
    if act not in ('add', 'update', 'remove'):
        raise ValueError('action 只能是 add / update / remove')
    s = ctx.snapshot(30)
    if act in ('remove', 'update') and item_id is not None:
        rows, _ = _monthly_trades(s)
        hit = next((r for r in rows if str(r['id']) == str(int(item_id))), None)
        if hit is None:
            raise ValueError(f'我方没有编号 {item_id} 的每月交易；现有：{[r["id"] for r in rows]}')
        if resource is None:
            resource = hit['resource']  # 删 / 改只要编号，没给的字段照抄现有交易（大臣 2210 报：update 只给数量会报缺 resource）
        if act == 'update' and side == 'sell' and hit['side'] == 'buy':
            side = 'buy'  # side 默认值是 sell；没显式给时沿用现有方向
    if resource is None:
        raise ValueError('要给 resource（remove 给 item_id 即可）')
    res = str(resource)
    if res not in _MARKET_BASIC:
        # 战略资源：照市场工具问游戏能不能买 1 手（不能交易的会直接拒）
        r = ctx.pipe().market_trade(res, 1, sell=False, dry_run=True)
        out = (r.get('output') or '').lower()
        if not r.get('game_ok') and 'not enough' not in out and 'lacking' not in out:
            raise ValueError(f'{res} 现在不能在市场交易（{r.get("output")}）')
    if act != 'add':
        if item_id is None:
            raise ValueError('update / remove 要给 item_id')
        rows, _ = _monthly_trades(s)
        hit = next((r for r in rows if str(r['id']) == str(int(item_id))), None)
        if hit is None:
            # 游戏校验不查编号存在——这里拦
            raise ValueError(f'我方没有编号 {item_id} 的每月交易；现有：{[r["id"] for r in rows]}')
        if act == 'remove':
            # 删除时游戏用编号定位，其余字段照抄现有的（界面也是从现有交易抄进对话框）
            resource, side, amount, price = hit['resource'], hit['side'], int(hit['amount'] or 0), int(hit['price'] or 0)
    side = str(side).lower()
    if side not in ('buy', 'sell'):
        raise ValueError('side 只能是 buy / sell')
    r = ctx.pipe().request('monthly_trade', what=act, resource=res, sell=(side == 'sell'), amount=int(amount), price=int(price),
                           item_id=-1 if item_id is None else int(item_id), dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}
    if out['ok'] and not dry_run:
        import time
        time.sleep(0.6)
        out['now'] = _list_monthly_trades(ctx, 0)
    return out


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
    for pid, p, cid in _our_colonies(s):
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


@action('resettle_pops', '【会改动游戏】人口迁移——和星球人口页"迁移"一样，把某人口组迁一份到我方另一颗星球（游戏校验、扣花费）',
        params={'pop_group_id': '人口组 ID（list_resettle_options）', 'target_planet_id': '目标星球 ID（我方殖民地）', 'dry_run': '只校验，默认 false'})
def _resettle_pops(ctx, pop_group_id, target_planet_id, dry_run: bool = False) -> dict:
    s = ctx.snapshot(60)
    cols = {pid: cid for pid, _, cid in _our_colonies(s)}
    if int(target_planet_id) not in cols:
        raise ValueError(f'星球 {target_planet_id} 不是我方殖民地')
    g = (s._section('pop_groups') or {}).get(str(int(pop_group_id)))
    if not isinstance(g, dict) or str(g.get('planet')) not in set(cols.values()):
        raise ValueError(f'人口组 {pop_group_id} 不在我方星球上')
    if str(g.get('planet')) == cols[int(target_planet_id)]:
        raise ValueError('人口组已经在目标星球上')
    if 'resettlement_allowed' not in set(_as_list_any((s.country(None)[1]).get('policy_flags'))):
        raise ValueError('现行政策不允许迁移（policy_flags 里没有 resettlement_allowed）')
    r = ctx.pipe().request('resettle', pop_group_id=int(pop_group_id), colony_id=int(cols[int(target_planet_id)]), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}


# ---------------- 舰队模板（2026-12-02，静态分析；大臣优先级第一） ----------------
# 命令 0x264d898（signatures.h kFleetTemplateAdd）：模板加 N 艘某设计；模板 = 存档 fleet_template.<ID>
# {fleet, home_base: {orbitable: {starbase}}, fleet_template_design: [{ship_design_implementation: {design, upgrade, growth_stage}, count}],
#  all_queued, fleet_size}；国家 fleet_template_manager.fleet_template = 本国模板 ID 列表。

def _our_templates(s) -> dict:
    _, c = s.country(None)
    ids = [str(x) for x in _as_list_any((c.get('fleet_template_manager') or {}).get('fleet_template'))]
    ft = s._section('fleet_template') or {}
    return {i: ft.get(i) for i in ids if isinstance(ft.get(i), dict)}


@action('list_fleet_templates', '舰队模板（只读）：我方每支舰队的模板——对应舰队、母港恒星基地、每种设计的目标艘数、舰队实际规模、排队中的补员',
        params={'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_fleet_templates(ctx, max_age_s: float = 60) -> dict:
    s = ctx.snapshot(max_age_s)
    sd = dict(_designs_of(s))
    fl = s._section('fleet') or {}
    rows = []
    for tid, t in _our_templates(s).items():
        designs = []
        for e in _as_list_any(t.get('fleet_template_design')):
            if not isinstance(e, dict):
                continue
            impl = e.get('ship_design_implementation') or {}
            did = impl.get('design')
            designs.append({'design_id': int(did) if str(did).isdigit() else did, 'ship_size': sd.get(int(did)) if str(did).isdigit() else None,
                            'count': int(e.get('count') or 0), 'upgrade': impl.get('upgrade')})
        f = fl.get(str(t.get('fleet'))) or {}
        rows.append({'template_id': int(tid), 'fleet_id': t.get('fleet'), 'fleet_name': s._fleet_name(str(t.get('fleet'))) if hasattr(s, '_fleet_name') else None,
                     'home_starbase': ((t.get('home_base') or {}).get('orbitable') or {}).get('starbase'),
                     'designs': designs, 'fleet_size': t.get('fleet_size'), 'ships_now': len(_as_list_any(f.get('ships'))),
                     'queued': t.get('all_queued')})
    return {'templates': rows, 'note': '加船：run_action add_to_fleet_template {fleet_id | template_id, ship_size | design_id, count}。'
                                       '模板变大后游戏在母港排补员（扣合金）；实际有没有自动排，第一次实投后核对 queued / 建造队列'}


@action('add_to_fleet_template', '【会改动游戏】舰队模板加 / 减船——和舰队管理器里点"+" / "−"一样（游戏校验，带原因）。模板加了之后游戏在母港补造；'
        'remove=true 是减（0x264d898，"Cannot remove N ships" = 减多了）',
        params={'fleet_id': '舰队 ID（或给 template_id）', 'template_id': '模板 ID', 'ship_size': '舰船尺寸（corvette 等，取最新设计）',
                'design_id': '或直接给设计 ID', 'count': '几艘（1–10），默认 1', 'remove': '减船，默认 false（加）', 'dry_run': '只校验，默认 false',
                'force': '加完超过估算的指挥上限也照样加，默认 false'})
def _add_to_fleet_template(ctx, fleet_id=None, template_id=None, ship_size=None, design_id=None, count: int = 1, remove: bool = False,
                           dry_run: bool = False, force: bool = False) -> dict:
    s = ctx.snapshot(60)
    temps = _our_templates(s)
    if template_id is None:
        if fleet_id is None:
            raise ValueError('给 fleet_id 或 template_id')
        template_id = next((tid for tid, t in temps.items() if str(t.get('fleet')) == str(int(fleet_id))), None)
        if template_id is None:
            raise ValueError(f'舰队 {fleet_id} 没有我方模板（list_fleet_templates）')
    elif str(int(template_id)) not in temps:
        raise ValueError(f'模板 {template_id} 不是我方的')
    designs = _designs_of(s)
    picked_from = None
    if design_id is None:
        if not ship_size:
            raise ValueError('给 ship_size 或 design_id')
        # 先用模板里现有的同尺寸设计（大臣 2245.07 报：按"最新设计"减船，模板里实际是自动升级后的另一个设计 ID，补员照旧按原数造，超了海军容量）
        sizes = dict(designs)
        sd_sec = s.gs.section('ship_design')

        def _size_of(did):
            if int(did) in sizes:
                return sizes[int(did)]
            d0 = sd_sec.get(str(did)) or {}
            gs = d0.get('growth_stages') if isinstance(d0, dict) else None
            gs = gs[0] if isinstance(gs, list) and gs else (gs if isinstance(gs, dict) else {})
            return gs.get('ship_size')
        in_tpl = [str((e.get('ship_design_implementation') or {}).get('design'))
                  for e in _as_list_any(temps[str(int(template_id))].get('fleet_template_design')) if isinstance(e, dict)]
        in_tpl = [d for d in in_tpl if _size_of(d) == ship_size]
        if in_tpl:
            design_id, picked_from = int(in_tpl[0]), 'template'
        else:
            if remove:
                raise ValueError(f'模板 {template_id} 里没有 {ship_size}，没得减')
            ds = [d for d, sz in designs if sz == ship_size]
            if not ds:
                raise ValueError(f'本国没有 {ship_size} 的设计')
            design_id, picked_from = ds[-1], 'newest_design'
    elif int(design_id) not in {d for d, _ in designs}:
        raise ValueError(f'设计 {design_id} 不在本国设计里')
    if not 1 <= int(count) <= 10:
        # 游戏"加船"校验不查舰队容量（2210 dry-run：一次加 50 也接受；界面步长 sub_1711d10 自己按容量封顶）——一次最多 10，防手滑
        raise ValueError('count 一次 1–10（游戏校验不查舰队容量，多了会一口气排很多补员）')
    # 指挥上限：加船校验不查，但补员（reinforce）会拒 "larger than the current Command Limit"（大臣 2213.12 实测：模板 9→11 后补不了）
    cap = _template_command_check(s, str(int(template_id)), temps[str(int(template_id))], int(design_id), int(count), bool(remove))
    if not remove and cap.get('over') and not force:
        return {'ok': False, 'refused_by_tool': True, 'command_limit': cap,
                'output': f"加完模板规模 {cap['size_after']} > 估算指挥上限 {cap['limit']}：游戏会接受加船，但补员会被拒"
                          f"（Cannot reinforce a template which is larger than the current Command Limit）。确认估算有误再给 force=true"}
    # 海军容量：模板变大后补员会把多出来的船都造出来，超容量 = 全部舰船维护费上涨（大臣 2245.07：140/120）
    naval = None
    if not remove:
        try:
            st = _empire_stats(ctx)  # 已用量来自存档 used_naval_capacity，上限来自游戏实时计算
            used, mx = _f_float(st.get('naval_capacity_used')), _f_float(st.get('naval_capacity_max'))
            per = cap.get('per_ship') or 0
            naval = {'used': used, 'max': mx, 'adds': per * int(count), 'after_reinforce': used + per * int(count)}
            if mx and naval['after_reinforce'] > mx:
                naval['warning'] = f"补员后海军容量 {naval['after_reinforce']:.0f} / {mx:.0f}，超了（超容量全部舰船维护费上涨）"
        except Exception as e:  # noqa: BLE001
            naval = {'error': str(e)}
    r = ctx.pipe().request('fleet_template_add', template_id=int(template_id), design_id=int(design_id), count=int(count),
                           remove=bool(remove), dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run), 'template_id': int(template_id),
           'design_id': int(design_id), 'design_picked_from': picked_from, 'command_limit': cap, 'naval_capacity': naval}
    if naval and naval.get('warning'):
        out['warning'] = naval['warning']
    return out


# ---------------- 修正来源查找 / 影响力规划（2026-12-02，大臣：影响力每月 +4.5，修前哨太慢） ----------------
_MOD_INDEX: dict = {}


def _modifier_index() -> dict:
    """扫 common/ 下全部 .txt：{修正名: [(类别目录, 顶层定义键, 值)]}。值保留原文（@变量不展开）。"""
    if _MOD_INDEX:
        return _MOD_INDEX
    import re
    from . import config
    root = config.GAME_DIR / 'common'
    head = re.compile(r'^([A-Za-z0-9_@.\-]+)\s*=\s*\{', re.M)
    line = re.compile(r'^\s*([a-z][a-z0-9_]*)\s*=\s*(-?[\d.]+|@[\w]+)\s*(?:#.*)?$', re.M)
    for f in root.rglob('*.txt'):
        try:
            txt = f.read_text(encoding='utf-8-sig', errors='replace')
        except OSError:
            continue
        cat = f.relative_to(root).parts[0]
        heads = list(head.finditer(txt))
        for i, m in enumerate(heads):
            body = txt[m.end():heads[i + 1].start() if i + 1 < len(heads) else len(txt)]
            for lm in line.finditer(body):
                _MOD_INDEX.setdefault(lm.group(1), []).append((cat, m.group(1), lm.group(2)))
    return _MOD_INDEX


@action('find_modifier_sources', '修正来源查找（只读，扫游戏文件）：哪些政策 / 公民性 / 传统 / 法令 / 科技 / 建筑 / 岗位 / 天赋 / 议程…带某个修正。'
        'pattern 是修正名的正则（如 influence_produces、starbase_influence_cost、research_speed）',
        params={'pattern': '修正名正则', 'category': '只看某个 common 子目录（policies / governments / traditions / edicts / technology / buildings / '
                'pop_jobs / ascension_perks / council_agendas …），可选', 'limit': '最多返回几条，默认 80'})
def _find_modifier_sources(ctx, pattern, category=None, limit: int = 80) -> dict:
    import re
    rx = re.compile(str(pattern))
    rows = []
    for mod, hits in _modifier_index().items():
        if not rx.search(mod):
            continue
        for cat, key, val in hits:
            if category and cat != category:
                continue
            rows.append({'modifier': mod, 'value': val, 'category': cat, 'source': key})
    rows.sort(key=lambda r: (r['category'], r['modifier'], r['source']))
    by_cat = {}
    for r in rows:
        by_cat[r['category']] = by_cat.get(r['category'], 0) + 1
    return {'matches': rows[:int(limit)], 'total': len(rows), 'by_category': by_cat,
            'note': '只列定义里出现的位置；条件（potential / 触发器）和 DLC 门槛另查（list_policies / list_civics / get_traditions / list_edicts …）'}


@action('influence_plan', '影响力规划（只读）：当前影响力收入 / 支出构成（存档 budget）、修前哨 / 宣称要花多少，'
        '以及能加影响力或降前哨花费的来源：现在就能改的政策选项、可加的公民性、可采纳的传统、可启用的法令，其余按游戏文件列出',
        params={'max_age_s': '快照最大陈旧秒数，默认 120'})
def _influence_plan(ctx, max_age_s: float = 120) -> dict:
    import re
    s = ctx.snapshot(max_age_s)
    _, c = s.country(None)
    cm = (c.get('budget') or {}).get('current_month') or {}
    inc = {k: round(float(v['influence']), 2) for k, v in (cm.get('income') or {}).items() if isinstance(v, dict) and 'influence' in v}
    exp = {k: round(float(v['influence']), 2) for k, v in (cm.get('expenses') or {}).items() if isinstance(v, dict) and 'influence' in v}
    stock = (s.empire_summary(s.player_country_id()).get('stockpile') or {}).get('influence')
    want = re.compile(r'(country_\w*influence_produces_(add|mult)|country_starbase_influence_cost(_distance)?_mult|country_claim_influence_cost_mult)')
    idx = _modifier_index()
    sources = {}
    for mod, hits in idx.items():
        if want.fullmatch(mod) or want.match(mod):
            for cat, key, val in hits:
                sources.setdefault(key, []).append({'modifier': mod, 'value': val, 'category': cat})
    out = {'stockpile': stock, 'income': inc, 'income_total': round(sum(inc.values()), 2), 'expenses': exp}
    # 现在能用的：政策选项 / 公民性 / 传统 / 法令 —— 用各自已有的只读工具判断可用，再和来源表求交
    avail = []
    try:
        pol = _list_policies(ctx)
        for p in pol.get('policies') or []:
            for o in p.get('can_change_to') or p.get('options') or []:
                key = o.get('option') if isinstance(o, dict) else o
                if key in sources:
                    avail.append({'kind': 'policy', 'policy': p.get('policy'), 'option': key, 'modifiers': sources[key]})
    except Exception as e:  # noqa: BLE001
        avail.append({'kind': 'policy', 'error': str(e)})
    try:
        cv = _list_civics(ctx, max_age_s, check_game=False)
        for r in cv.get('addable') or []:
            if r['civic'] in sources:
                avail.append({'kind': 'civic', 'civic': r['civic'], 'modifiers': sources[r['civic']], 'civic_points': cv.get('civic_points')})
    except Exception as e:  # noqa: BLE001
        avail.append({'kind': 'civic', 'error': str(e)})
    try:
        tr = _get_traditions(ctx)
        for t in tr.get('available_now') or []:
            key = t.get('key') or t.get('tradition') if isinstance(t, dict) else t
            if key in sources:
                avail.append({'kind': 'tradition', 'tradition': key, 'modifiers': sources[key]})
        have = []
        for tree in tr.get('adopted_trees') or []:
            for t in tree.get('adopted') or []:
                if t.get('key') in sources:
                    have.append({'kind': 'tradition', 'key': t['key'], 'modifiers': sources[t['key']]})
            for t in tree.get('remaining') or []:
                if t.get('key') in sources:
                    avail.append({'kind': 'tradition_later', 'tradition': t['key'], 'can_adopt_now': t.get('can_adopt'), 'modifiers': sources[t['key']]})
        _, c2 = s.country(None)
        for perk in _as_list_any(c2.get('ascension_perks')):
            if perk in sources:
                have.append({'kind': 'ascension_perk', 'key': perk, 'modifiers': sources[perk]})
        out['already_have'] = have
    except Exception as e:  # noqa: BLE001
        avail.append({'kind': 'tradition', 'error': str(e)})
    try:
        ed = _list_edicts(ctx)
        for e in ed.get('can_activate_now') or []:
            key = e.get('edict') if isinstance(e, dict) else e
            if key in sources:
                avail.append({'kind': 'edict', 'edict': key, 'modifiers': sources[key]})
    except Exception as e:  # noqa: BLE001
        avail.append({'kind': 'edict', 'error': str(e)})
    out['usable_now'] = avail
    cats = {}
    for key, ms in sources.items():
        for m in ms:
            cats.setdefault(m['category'], set()).add(key)
    out['other_sources_by_category'] = {k: sorted(v)[:25] for k, v in sorted(cats.items())}
    out['levers'] = [
        '飞升天赋 ap_interstellar_dominion：前哨影响力花费 −20%（要一个空天赋槽 = 采完一棵传统树）',
        '传统 tr_expansion_reach_for_the_stars：前哨花费 −10%（扩张树第一项）',
        '科技 tech_autonomous_agents：影响力 +1/月',
        '实力投射：基础 +2/月 × (1 − 海军覆盖缺口)，缺口 = 1 − 海军规模 / 帝国规模；舰队跟上扩张就拿满',
        '议员 / 元首特质：trait_ruler_deep_connections（议员 +0.5～1）等；领袖池里有这类特质的优先招进议会',
        '前哨花费随距离涨（country_starbase_influence_cost_distance_mult）：先修离首都近的']
    out['note'] = ('4.x 影响力主要来自国家级修正（基础 3、实力投射、元首 / 议员、理念、公民性、信条），没有政客岗位。'
                   '降前哨花费（country_starbase_influence_cost_mult）和加收入一样有用。usable_now 只列现在就能改 / 采 / 开的；'
                   '其他来源（科技、天赋、议程…）看 other_sources_by_category，用 find_modifier_sources 查数值')
    return out


@action('reinforce_fleets', '【会改动游戏】舰队补员——和舰队管理器"Reinforce All"一样：模板里缺的船在母港恒星基地排单（扣合金）。'
        '加船到模板（add_to_fleet_template）后游戏**不会**自动补，要调这个（2211 大臣实测）',
        params={'fleet_id': '只补这一支舰队（或给 template_id）；都不给 = 全部缺船的模板', 'template_id': '模板 ID', 'dry_run': '只校验，默认 false'})
def _reinforce_fleets(ctx, fleet_id=None, template_id=None, dry_run: bool = False) -> dict:
    s = ctx.snapshot(60)
    temps = _our_templates(s)
    if template_id is not None:
        if str(int(template_id)) not in temps:
            raise ValueError(f'模板 {template_id} 不是我方的')
        ids = [str(int(template_id))]
    elif fleet_id is not None:
        ids = [tid for tid, t in temps.items() if str(t.get('fleet')) == str(int(fleet_id))]
        if not ids:
            raise ValueError(f'舰队 {fleet_id} 没有我方模板')
    else:
        ids = list(temps)
    pipe = ctx.pipe()
    res = {tid: pipe.request('reinforce_template', template_id=int(tid), dry_run=bool(dry_run)) for tid in ids}
    return {'ok': any(r.get('game_ok') for r in res.values()), 'dry_run': bool(dry_run),
            'results': {tid: r.get('output') for tid, r in res.items()},
            'note': '被拒的多半是不缺船（模板和实有一致）或超了指挥上限 / 付不起'}


# ---------------- 闲置巡检（2026-12-02：建造船 Amazon 在 Ijax 闲了一阵没人发现） ----------------
@action('idle_report', '闲置巡检（只读，一次看全）：没指令的民用船（建造 / 科学 / 殖民）、没科学家的科学船、某领域没在研究也没开自动研究、'
        '付维护费却没岗位的领袖、空议会席位、建造队列空着的殖民地、能采的传统 / 能选的天赋、待处理弹窗。每轮推进前后跑一次',
        params={'max_age_s': '快照最大陈旧秒数，默认 60'})
def _idle_report(ctx, max_age_s: float = 60) -> dict:
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    todo, errors = [], []
    # 1) 民用船
    try:
        fo = _fleet_orders(ctx)
        civ = {'shipclass_science_ship': '科学船', 'shipclass_constructor': '建造船', 'shipclass_colonizer': '殖民船'}
        for f in fo.get('fleets') or []:
            kind = civ.get(f.get('class'))
            if not kind:
                continue
            if f.get('order') is None:
                todo.append({'what': 'idle_ship', 'fleet_id': f['fleet_id'], 'name': f.get('name'), 'kind': kind,
                             'hint': {'建造船': 'rank_outpost_targets / list_station_targets，或 automate_fleet mining_stations,research_stations',
                                      '科学船': 'automate_science_ship / survey_system',
                                      '殖民船': 'colonize'}[kind]})
            if f.get('warning') and kind == '科学船':
                todo.append({'what': 'science_ship_no_scientist', 'fleet_id': f['fleet_id'], 'name': f.get('name'), 'hint': f['warning']})
            # 自动化挂着但什么都不做（大臣 2218 报：建造船 Ganges 2215.03 开自动化后 3 年半没修一个站，sub_order 一直空、move_idle）
            if f.get('order') == 'automate_fleet_order' and not f.get('sub_order'):
                raw = (s._section('fleet') or {}).get(str(f['fleet_id'])) or {}
                mm = raw.get('movement_manager') or {}
                last = str(((mm.get('path') or {}).get('date')) or '')
                idle_months = None
                try:
                    y1, m1 = (int(x) for x in last.split('.')[:2])
                    y2, m2 = (int(x) for x in str(s.date).split('.')[:2])
                    idle_months = (y2 - y1) * 12 + (m2 - m1)
                except ValueError:
                    pass
                if mm.get('state') == 'move_idle' and (idle_months is None or idle_months >= 6):
                    todo.append({'what': 'automation_stalled', 'fleet_id': f['fleet_id'], 'name': f.get('name'), 'kind': kind,
                                 'last_move_arrival': last or None, 'idle_months': idle_months,
                                 'hint': '自动化开着但没活干（可能资源不够它就不修 / 目标都不合它的规则）。手动下令（build_station / outpost / survey_system）'})
    except Exception as e:  # noqa: BLE001
        errors.append(f'fleets: {e}')
    # 2) 研究
    try:
        r = s.research()
        for a in ('physics', 'society', 'engineering'):
            if not (r.get('current') or {}).get(a) and not (r.get('auto_research') or {}).get(a):
                todo.append({'what': 'research_idle', 'area': a, 'options': [o['key'] for o in (r.get('options') or {}).get(a) or []],
                             'hint': 'set_research 或 set_auto_research'})
    except Exception as e:  # noqa: BLE001
        errors.append(f'research: {e}')
    # 3) 领袖 / 议会
    try:
        ll = _list_leaders(ctx)
        for l in ll.get('our_leaders') or []:
            if l.get('idle') and not l.get('is_ruler') and l.get('class') != 'envoy':
                todo.append({'what': 'leader_idle_paying_upkeep', 'leader_id': l['leader_id'], 'name': l.get('name'), 'class': l.get('class'),
                             'unity_upkeep_base': l.get('unity_upkeep_base'), 'hint': 'assign_leader / assign_council，用不上就 dismiss_leader'})
            elif l.get('idle') and l.get('class') == 'envoy':
                todo.append({'what': 'envoy_idle', 'leader_id': l['leader_id'], 'name': l.get('name'),
                             'hint': 'assign_envoy improve / spy_network / first_contact（使节不付维护费）'})
    except Exception as e:  # noqa: BLE001
        errors.append(f'leaders: {e}')
    try:
        for p in (_list_council(ctx).get('positions') or []):
            if p.get('vacant'):
                todo.append({'what': 'council_vacant', 'position_id': p.get('position_id'), 'type': p.get('type'), 'classes': p.get('classes'),
                             'hint': 'assign_council'})
    except Exception as e:  # noqa: BLE001
        errors.append(f'council: {e}')
    # 4) 殖民地建造队列
    try:
        busy = set()
        items = ((s._section('construction') or {}).get('item_mgr') or {}).get('items') or {}
        for it in (items.values() if isinstance(items, dict) else []):
            if isinstance(it, dict):
                busy.add(str(it.get('queue')))
        from .localisation import render
        cols = s._section('colony') or {}
        for pid, p in ((s._section('planets') or {}).get('planet') or {}).items():
            if isinstance(p, dict) and str(p.get('owner')) == me and p.get('colony') is not None and p.get('build_queue') is not None:
                # 殖民中（colony 带 colonizing_species）不能建造，界面报 "Planet is under colonization"——不算空闲（大臣 2213 报）
                if 'colonizing_species' in (cols.get(str(p.get('colony'))) or {}):
                    continue
                if str(p.get('build_queue')) not in busy:
                    todo.append({'what': 'colony_build_queue_empty', 'planet_id': int(pid), 'name': render(p.get('name')),
                                 'hint': 'list_build_options / growth_report 看空位'})
    except Exception as e:  # noqa: BLE001
        errors.append(f'build queues: {e}')
    # 5) 传统 / 天赋
    try:
        tr = _get_traditions(ctx)
        can = [x.get('key') if isinstance(x, dict) else x for x in tr.get('available_now') or []]
        for t in tr.get('adopted_trees') or []:
            can += [x['key'] for x in t.get('remaining') or [] if x.get('can_adopt')]
        if can:
            todo.append({'what': 'tradition_adoptable', 'traditions': can, 'unity': tr.get('unity'), 'cost': tr.get('next_tradition_cost'),
                         'hint': 'adopt_tradition'})
    except Exception as e:  # noqa: BLE001
        errors.append(f'traditions: {e}')
    try:
        pk = _list_ascension_perks(ctx)
        if pk.get('can_pick_now'):
            todo.append({'what': 'perk_pickable', 'perks': [x.get('perk') if isinstance(x, dict) else x for x in pk['can_pick_now']][:12],
                         'hint': 'pick_ascension_perk'})
    except Exception as e:  # noqa: BLE001
        errors.append(f'perks: {e}')
    # 6) 弹窗
    try:
        pops = ctx.pipe().request('list_popups')
        n = len(pops.get('popups') or []) if isinstance(pops, dict) else 0
        if n:
            todo.append({'what': 'popups_pending', 'count': n, 'hint': 'list_popups → answer_event'})
    except Exception as e:  # noqa: BLE001
        errors.append(f'popups: {e}')
    return {'snapshot_date': s.date, 'count': len(todo), 'todo': todo, 'errors': errors,
            'note': '只读汇总；军舰闲着不算（防守待命正常）。建筑空位 / 囤积看 growth_report'}


# ---------------- 胜利分（2026-12-02：目标是普通难度按规则赢，得知道自己排第几） ----------------
_SCORE_W = {'economy_power': 1.0, 'tech_power': 0.25, 'pops': 0.02, 'colonies': 50.0, 'systems': 10.0}  # defines SCORE_*（军力 0）


def _score_parts(s, cid: str, c: dict, sys_count: dict) -> dict:
    parts = {'economy_power': _f_float(c.get('economy_power')), 'tech_power': _f_float(c.get('tech_power')),
             'pops': _f_float(c.get('num_sapient_pops')), 'colonies': len(_as_list_any(c.get('owned_planets'))),
             'systems': sys_count.get(cid, 0)}
    pts = {k: round(v * _SCORE_W[k], 1) for k, v in parts.items()}
    return {'raw': parts, 'points': pts, 'computed': round(sum(pts.values()), 1)}


def _f_float(x) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


@action('victory_status', '胜利分 / 排名（只读，等同"胜利"界面）：我方名次和分数构成（经济实力 ×1、科技实力 ×0.25、人口 ×0.02、殖民地 ×50、星系 ×10，'
        '军力不计分），已接触国家的名次和分数，胜利年份还剩几年；看分数差在哪一项',
        params={'max_age_s': '快照最大陈旧秒数，默认 120'})
def _victory_status(ctx, max_age_s: float = 120) -> dict:
    import re as _re2
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    known = {str(x) for x in s.known_country_ids()}
    sys_count = {}
    for _sid, own in _system_owners(s).items():
        if own is not None:
            sys_count[str(own)] = sys_count.get(str(own), 0) + 1
    rows = []
    for cid, c in s.countries().items():
        # 只算参与排名的：普通帝国 + 堕落帝国。原始文明 / 海盗 / 太空生物等 rank 都是占位值 50、分数是 SCORE_NO_ECONOMY 5000 起
        if not isinstance(c, dict) or c.get('victory_score') is None or c.get('type') not in ('default', 'fallen_empire'):
            continue
        rows.append((str(cid), c))
    rows.sort(key=lambda x: -_f_float(x[1].get('victory_score')))
    _, mc = s.country(me)
    mine = _score_parts(s, me, mc, sys_count)
    mine['economy_breakdown'] = _econ_power_parts(mc)
    regular = [cid for cid, c in rows if c.get('type') == 'default']
    mine.update({'rank': _f_int(mc.get('victory_rank')), 'score': round(_f_float(mc.get('victory_score')), 1), 'ranked_countries': len(rows),
                 'rank_among_regular_empires': regular.index(me) + 1 if me in regular else None, 'regular_empires': len(regular),
                 'fallen_empires_ranked_above': sum(1 for _, c in rows if c.get('type') == 'fallen_empire'
                                                    and _f_float(c.get('victory_score')) > _f_float(mc.get('victory_score')))})
    others = []
    for cid, c in rows:
        if cid == me or cid not in known:
            continue
        others.append({'country_id': int(cid), 'name': render(c.get('name')), 'type': c.get('type'), 'rank': _f_int(c.get('victory_rank')),
                       'score': round(_f_float(c.get('victory_score')), 1), 'gap_vs_us': round(_f_float(c.get('victory_score')) - mine['score'], 1)})
    out = {'snapshot_date': s.date, 'us': mine, 'known_rivals': others,
           'unknown_countries_ranked': sum(1 for cid, _ in rows if cid != me and cid not in known)}
    try:
        text = s.path.read_text('utf-8', errors='replace')
        m = _re2.search(r'\bvictory_year=(\d+)', text)
        if m:
            vy = int(m.group(1))
            end = 2200 + vy
            out['victory_year'] = end
            out['years_left'] = round(end - float(str(s.date).split('.')[0]) - (float(str(s.date).split('.')[1]) - 1) / 12, 1)
    except Exception as e:  # noqa: BLE001
        out['victory_year_error'] = str(e)
    out['note'] = ('computed 是按 defines 权重自己算的（2212 核对：普通帝国全部和存档 victory_score 差 < 0.2），有出入说明还有附庸 / 联邦成员 / 危机击杀。'
                   '堕落帝国分数极高（科技实力巨大）排在最前，它们算不算到期胜利没核实——先盯 rank_among_regular_empires。'
                   '殖民地一个 50 分、星系一个 10 分——扩张是最直接的加分；经济实力看经济产出')
    return out


# ---------------- 指挥上限估算（2026-12-02，大臣：模板超指挥上限后补员被拒） ----------------
_SVARS: dict = {}


def _svar_num(v):
    """数值或 @变量 → float（变量按 common/scripted_variables 全局表；解不出返回 None）。"""
    try:
        return float(v)
    except (TypeError, ValueError):
        pass
    if not _SVARS:
        import re
        from . import config
        num = re.compile(r'^(@\w+)\s*=\s*(-?[\d.]+)', re.M)
        for f in sorted((config.GAME_DIR / 'common' / 'scripted_variables').glob('*.txt')):
            _SVARS.update(dict(num.findall(f.read_bytes().decode('utf-8-sig', errors='ignore'))))
    x = _SVARS.get(str(v))
    return float(x) if x is not None else None


def _ship_size_cost(size):
    """舰船尺寸占用（ship_sizes 的 size_multiplier：护卫舰 5、驱逐舰 10、巡洋舰 20、战列舰 40）。"""
    for cat, key, val in _modifier_index().get('size_multiplier', []):
        if cat == 'ship_sizes' and key == size:
            return _svar_num(val)
    return None


def _command_limit_estimate(s, fleet_id=None) -> dict:
    """指挥上限 ≈ COMMAND_LIMIT_BASE 50 + 本国科技 / 传统 / 天赋 / 公民性 的 command_limit_add + 该舰队指挥官特质的 command_limit_add，
    再 ×(1 + command_limit_mult)。银河设置的指挥上限倍率按 1 算。估算，不是游戏实时值。"""
    _, c = s.country(None)
    have = set()
    ts = c.get('tech_status') or {}
    have |= {str(x) for x in _as_list_any(ts.get('technology'))}
    have |= {str(x) for x in _as_list_any(c.get('traditions'))}
    have |= {str(x) for x in _as_list_any(c.get('ascension_perks'))}
    have |= {str(x) for x in _as_list_any((c.get('government') or {}).get('civics'))}
    traits = set()
    if fleet_id is not None:
        ships = {str(x) for x in _as_list_any(((s._section('fleet') or {}).get(str(fleet_id)) or {}).get('ships'))}
        for l in (s._section('leaders') or {}).values():
            loc = l.get('location') if isinstance(l, dict) else None
            if isinstance(loc, dict) and loc.get('type') == 'ship' and str(loc.get('id')) in ships:
                traits |= {str(x) for x in _as_list_any(l.get('traits'))}
    idx = _modifier_index()
    add, mult, src, unk = 0.0, 0.0, [], []
    for mod in ('command_limit_add', 'command_limit_mult'):
        for cat, key, val in idx.get(mod, []):
            if key in have or (cat == 'traits' and key in traits):
                v = _svar_num(val)
                if v is None:
                    unk.append(f'{key}:{mod}={val}')
                    continue
                if mod == 'command_limit_add':
                    add += v
                else:
                    mult += v
                src.append({'source': key, 'category': cat, 'modifier': mod, 'value': v})
    return {'limit': round((50 + add) * (1 + mult), 1), 'base': 50, 'sources': src, 'unresolved': unk}


def _template_command_check(s, tid, t, design_id, count, remove) -> dict:
    sizes = dict(_designs_of(s))
    sd = s.gs.section('ship_design')

    def size_of(did):
        try:
            sz = sizes.get(int(did))
        except (TypeError, ValueError):
            sz = None
        if sz is None:
            d = sd.get(str(did)) or {}
            gs = d.get('growth_stages') if isinstance(d, dict) else None
            gs = gs[0] if isinstance(gs, list) and gs else (gs if isinstance(gs, dict) else {})
            sz = gs.get('ship_size')
        return sz, (_ship_size_cost(sz) if sz else None)

    now = 0.0
    for e in _as_list_any(t.get('fleet_template_design')):
        if isinstance(e, dict):
            _, cst = size_of((e.get('ship_design_implementation') or {}).get('design'))
            now += (cst or 0) * float(e.get('count') or 0)
    sz, cst = size_of(design_id) if count else (None, 0)
    after = now + (-1 if remove else 1) * (cst or 0) * count
    lim = _command_limit_estimate(s, t.get('fleet'))
    return {'size_now': now, 'size_after': after, 'ship_size': sz, 'per_ship': cst, 'limit': lim['limit'],
            'limit_sources': lim['sources'], 'unresolved': lim['unresolved'], 'over': after > lim['limit'],
            'note': '指挥上限是估算（基础 50 + 已有科技 / 传统 / 天赋 / 公民性 / 指挥官特质）'}


@action('fleet_command_limits', '舰队指挥上限（只读，估算）：每个模板现在多大 / 指挥上限多少 / 还能加几艘各尺寸的船。模板超上限时补员（reinforce_fleets）会被游戏拒',
        params={'max_age_s': '快照最大陈旧秒数，默认 60'})
def _fleet_command_limits(ctx, max_age_s: float = 60) -> dict:
    s = ctx.snapshot(max_age_s)
    rows = []
    for tid, t in _our_templates(s).items():
        chk = _template_command_check(s, tid, t, 0, 0, False)
        room = chk['limit'] - chk['size_now']
        can = {}
        for sz in ('corvette', 'destroyer', 'cruiser', 'battleship'):
            c = _ship_size_cost(sz)
            if c:
                can[sz] = int(room // c)
        rows.append({'template_id': int(tid), 'fleet_id': t.get('fleet'), 'size': chk['size_now'], 'command_limit': chk['limit'],
                     'room': room, 'can_add': can, 'limit_sources': chk['limit_sources'], 'unresolved': chk['unresolved']})
    return {'snapshot_date': s.date, 'templates': rows,
            'note': '估算：基础 50 + 科技 / 传统 / 天赋 / 公民性 / 指挥官特质的 command_limit_add；游戏实时值以 reinforce 拒绝原因为准'}


# ---------------- 研究建议（2026-12-02：自动研究在三个领域偏军事，2214 年还没 tech_mining_1） ----------------
_TECH_DEFS: dict = {}
_TECH_REFS: dict = {}
_ECON_FOLDERS = ('buildings', 'zones', 'zone_slots', 'districts', 'pop_jobs', 'planet_classes', 'deposits', 'colony_types', 'trade_conversions')
_MIL_FOLDERS = ('component_templates', 'ship_sizes', 'starbase_modules', 'starbase_buildings', 'armies', 'section_templates')


def _tech_defs() -> dict:
    """common/technology：{键: {area, tier, category, cost, prereqs, modifier, dangerous, repeatable}}"""
    if _TECH_DEFS:
        return _TECH_DEFS
    import re
    from . import config
    from .clausewitz import parse_bytes
    num = re.compile(r'^(@\w+)\s*=\s*(-?[\d.]+)', re.M)
    for f in sorted((config.GAME_DIR / 'common' / 'technology').glob('*.txt')):
        raw = f.read_bytes()
        local = dict(num.findall(raw.decode('utf-8-sig', errors='ignore')))
        try:
            d = parse_bytes(raw)
        except Exception:  # noqa: BLE001
            continue
        for k, v in (d.items() if isinstance(d, dict) else []):
            if not isinstance(v, dict) or not str(k).startswith('tech_'):
                continue
            cost = v.get('cost')
            cv = _svar_num(local.get(str(cost), cost)) if not isinstance(cost, dict) else None
            cat = v.get('category')
            mod = v.get('modifier') if isinstance(v.get('modifier'), dict) else {}
            _TECH_DEFS[str(k)] = {'area': v.get('area'), 'tier': _f_int(v.get('tier')), 'category': [str(x) for x in _as_list_any(cat)],
                                  'cost': cv, 'prereqs': [str(x) for x in _as_list_any(v.get('prerequisites'))],
                                  'modifier': {str(a): b for a, b in mod.items() if not isinstance(b, dict)},
                                  'dangerous': v.get('is_dangerous') == 'yes', 'repeatable': 'repeatable' in f.name,
                                  'potential': v.get('potential') if isinstance(v.get('potential'), dict) else None}
    return _TECH_DEFS


def _tech_refs() -> dict:
    """{科技键: {common 子目录: 次数}}——哪些建筑 / 区域 / 组件 / 舰船尺寸…引用了它（解锁线索）。"""
    if _TECH_REFS:
        return _TECH_REFS
    import re
    from . import config
    rx = re.compile(r'\b(tech_[a-z0-9_]+)\b')
    root = config.GAME_DIR / 'common'
    for folder in _ECON_FOLDERS + _MIL_FOLDERS:
        for f in (root / folder).rglob('*.txt') if (root / folder).exists() else []:
            for m in rx.finditer(f.read_bytes().decode('utf-8-sig', errors='ignore')):
                d = _TECH_REFS.setdefault(m.group(1), {})
                d[folder] = d.get(folder, 0) + 1
    return _TECH_REFS


def _tech_kind(key: str) -> dict:
    d = _tech_defs().get(key) or {}
    refs = _tech_refs().get(key) or {}
    mods = d.get('modifier') or {}
    econ_mod = [m for m in mods if any(w in m for w in ('produces', 'upkeep', 'housing', 'pop_growth', 'jobs', 'amenities', 'stability',
                                                         'districts', 'building', 'research_speed', 'resource', 'admin', 'empire_size',
                                                         'leader', 'trade', 'pop_assembly', 'habitability'))]
    mil_mod = [m for m in mods if any(w in m for w in ('ship_', 'weapon', 'army', 'damage', 'fire_rate', 'naval', 'command_limit',
                                                        'starbase_', 'armor', 'shield', 'hull', 'evasion', 'speed'))]
    econ = len(econ_mod) + sum(refs.get(x, 0) for x in _ECON_FOLDERS)
    mil = len(mil_mod) + sum(refs.get(x, 0) for x in _MIL_FOLDERS)
    kind = 'economy' if econ and econ >= mil else ('military' if mil else 'other')
    return {'kind': kind, 'econ_signals': econ, 'military_signals': mil, 'unlock_refs': refs}


@action('research_advice', '研究建议（只读）：三个领域当前可选项按经济价值排序——类别、花费、修正、它解锁 / 被引用的东西（建筑 / 区域 / 组件…）、'
        '它是哪些经济科技的前置；另列"已满足前置但还没抽到"的低级经济科技（如 tech_mining_1 → tech_mineral_purification_1）。'
        '胜利分里军力 0 分、科技实力 ×0.25、经济实力 ×1：和平期优先经济科技',
        params={'max_age_s': '快照最大陈旧秒数，默认 120'})
def _research_advice(ctx, max_age_s: float = 120) -> dict:
    s = ctx.snapshot(max_age_s)
    _, c = s.country(None)
    ts = c.get('tech_status') or {}
    have = {str(x) for x in _as_list_any(ts.get('technology'))}
    defs = _tech_defs()
    leads = {}
    for k, d in defs.items():
        for pr in d['prereqs']:
            leads.setdefault(pr, []).append(k)
    alts = ts.get('alternatives') or {}
    out = {'snapshot_date': s.date, 'researched': len(have), 'areas': {}}
    rank = {'economy': 0, 'other': 1, 'military': 2}
    for a in ('physics', 'society', 'engineering'):
        cur = [x.get('technology') for x in _as_list_any(ts.get(f'{a}_queue')) if isinstance(x, dict)]
        rows = []
        for k in [str(x) for x in _as_list_any(alts.get(a))]:
            d = defs.get(k) or {}
            kd = _tech_kind(k)
            nxt = [t for t in leads.get(k, []) if t not in have and _tech_kind(t)['kind'] == 'economy' and not defs[t]['repeatable']]
            _st = ts.get('stored_techpoints_for_tech')
            rows.append({'tech': k, 'name': _loc_key(k), 'kind': kd['kind'], 'tier': d.get('tier'), 'category': d.get('category'),
                         'cost': d.get('cost'), 'stored_progress': _f_float(_st.get(k)) if isinstance(_st, dict) and k in _st else None,
                         'modifier': d.get('modifier'), 'unlock_refs': kd['unlock_refs'],
                         'leads_to_economy': nxt[:8], 'dangerous': d.get('dangerous'), 'researching_now': k in cur})
        rows.sort(key=lambda r: (rank[r['kind']], -len(r['leads_to_economy']), r['cost'] or 0))
        auto = ts.get(f'auto_researching_{a}') == 'yes'
        cur_kind = [_tech_kind(x)['kind'] for x in cur if x]
        warn = None
        if rows and rows[0]['kind'] == 'economy' and cur_kind and cur_kind[0] != 'economy':
            warn = (f'正在研究的 {cur[0]} 是{cur_kind[0]}类，而选项里有经济科技 {rows[0]["tech"]}'
                    + ('；自动研究开着——它按 AI 权重选，偏军事。想换就 set_auto_research {area, on:false} 再 set_research' if auto else ''))
        out['areas'][a] = {'auto_research': auto, 'researching': cur, 'options_ranked': rows, 'warning': warn}
    # 已满足前置、还没研究的低级经济科技（抽卡池里，只是还没抽到）
    pend = []
    offered = {str(x) for a in ('physics', 'society', 'engineering') for x in _as_list_any(alts.get(a))}
    ct = _CountryTriggers(s)
    for k, d in defs.items():
        if k in have or k in offered or d['repeatable'] or d.get('dangerous') or (d.get('tier') or 9) > 2 or not d['prereqs']:
            continue
        if d.get('potential') is not None:
            try:
                if ct.block(d['potential'], 'AND') is False:
                    continue  # potential 不满足（机械 / 荒野 / 缺 DLC …），永远抽不到
            except Exception:  # noqa: BLE001
                pass
        if all(p in have for p in d['prereqs']) and _tech_kind(k)['kind'] == 'economy':
            pend.append({'tech': k, 'name': _loc_key(k), 'area': d['area'], 'tier': d['tier'], 'unlock_refs': _tech_kind(k)['unlock_refs'],
                         'leads_to_economy': [t for t in leads.get(k, []) if t not in have][:6]})
    pend.sort(key=lambda r: (r['tier'] or 0, -len(r['leads_to_economy'])))
    out['economy_techs_not_drawn_yet'] = pend[:20]
    out['note'] = ('kind 是启发式（修正名 + 被建筑 / 区域 / 区划 / 岗位 vs 组件 / 舰船尺寸 / 恒星基地引用的次数），不是游戏分类。'
                   '没抽到的科技只能等它出现在三选一里（研究完一项会重抽）；DLC / potential 不满足的可能永远不出现。')
    return out


def _loc_key(k):
    try:
        from .localisation import render
        return render({'key': k})
    except Exception:  # noqa: BLE001
        return k


@action('switch_research', '【会改动游戏】中途换研究——和科技界面先取消当前研究再点新选项一样。tech 必须在该领域当前三选一里；'
        '领域正忙时 set_research 必被拒（游戏的"能否研究"检查要求领域空着），用这个。原项目进度保留（stored_techpoints_for_tech，2215 实测）',
        params={'tech': '要换成的科技键（research_advice / get_research 的选项）', 'dry_run': '只校验，默认 false'})
def _switch_research(ctx, tech, dry_run: bool = False) -> dict:
    s = ctx.snapshot(0)
    r = s.research()
    area = next((a for a, opts in (r.get('options') or {}).items() if tech in [o['key'] for o in opts]), None)
    if area is None:
        raise ValueError(f'{tech} 不在当前任何领域的三选一里：{ {a: [o["key"] for o in v] for a, v in (r.get("options") or {}).items()} }')
    cur = [x['key'] for x in ((r.get('current') or {}).get(area) or [])]
    if not cur:
        res = ctx.pipe().research(tech) if not dry_run else {'game_ok': True, 'output': '领域空着，直接 set_research 即可'}
        return {'ok': bool(res.get('game_ok')), 'output': res.get('output'), 'area': area, 'cancelled': None, 'dry_run': bool(dry_run)}
    if cur[0] == tech:
        return {'ok': True, 'output': f'{tech} 已经在研究', 'area': area}
    res = ctx.pipe().request('research_switch', tech=tech, cancel=cur[0], dry_run=bool(dry_run))
    out = {'ok': bool(res.get('game_ok')), 'output': res.get('output'), 'area': area, 'cancelled': cur[0], 'dry_run': bool(dry_run)}
    if not dry_run and out['ok']:
        try:
            s2 = ctx.snapshot(0)
            now = [x['key'] for x in ((s2.research().get('current') or {}).get(area) or [])]
            out['researching_now'] = now
            if tech not in now:
                out['warning'] = f'读回 {area} 现在研究 {now}——新选项没上；可能要再 set_research {tech}（领域若空着）'
        except Exception as e:  # noqa: BLE001
            out['readback_error'] = str(e)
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
        '新人口先填它（defines FAVORITE_JOB_WEIGHT_MULT ×10）；每个阶层一个，收藏别的会替换。游戏命令是切换，工具先读存档判断当前状态',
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
_ECON_W = {'energy': 1, 'minerals': 1, 'food': 1, 'consumer_goods': 2, 'alloys': 4,
           'volatile_motes': 10, 'exotic_gases': 10, 'rare_crystals': 10}


def _econ_power_parts(c: dict) -> dict:
    cm = (c.get('budget') or {}).get('current_month') or {}
    gross = {}
    for _cat, v in (cm.get('income') or {}).items():
        if isinstance(v, dict):
            for r, x in v.items():
                if r in _ECON_W:
                    gross[r] = gross.get(r, 0.0) + _f_float(x)
    pts = {r: round(g * _ECON_W[r], 1) for r, g in gross.items()}
    return {'gross_income': {r: round(g, 2) for r, g in gross.items()}, 'weight': _ECON_W, 'points': pts,
            'computed': round(sum(pts.values()), 1), 'saved_economy_power': round(_f_float(c.get('economy_power')), 1),
            'note': '经济实力 = 月毛产出加权（能量 / 矿物 / 食物 ×1、消费品 ×2、合金 ×4）；科研 / 凝聚力 / 影响力 / 贸易值不计。'
                    '毛产出不扣消耗：矿物炼成合金是加分（1 合金 = 4 分），少开铸造厂会掉分'}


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
    idx = _modifier_index()
    src = []
    for mod in ('logistic_growth_mult', 'bonus_pop_growth', 'bonus_pop_growth_mult'):
        for cat, key, val in idx.get(mod, []):
            if cat not in ('technology', 'traditions', 'edicts', 'policies', 'ascension_perks', 'buildings', 'species_rights', 'council_agendas'):
                continue
            if cat == 'technology':
                td = _tech_defs().get(key) or {}
                if td.get('potential') is not None and _CountryTriggers(s).block(td['potential'], 'AND') is False:
                    continue
            v = _svar_num(val)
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
                     'resettle_pops 一次迁 100 人（约 65 能量 + 6.5 凝聚力），对小殖民地相当于几十个月的自然增长；目标星球要有空岗位，否则迁过去是平民。'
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
    from .clausewitz import parse_bytes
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
            g = lambda rx: (re.search(rx, blk) or [None, None])[1]  # noqa: E731
            val = lambda v: _svar_num(local.get(v, v)) if v else None  # noqa: E731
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
    sp = _founder_species_obj(s)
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
            opts.append({'to': L['to'], 'link_id': links.index(L), 'habitability_guess': _habitability_guess(sp, L['to']), 'energy': L['energy'], 'biomass': L['biomass'],
                         'years': round((L['days'] or 0) / 360, 1), 'techs': techs, 'tech_ok': all(t in have for t in techs)})
        if not opts:
            continue
        opts.sort(key=lambda o: (not o['tech_ok'], '理想' not in o['habitability_guess'], o['energy'] or 0))
        rows.append({'planet_id': int(pid), 'name': render(p.get('name')), 'system': s._system_name(sid), 'class': cls,
                     'size': _f_int(p.get('planet_size')), 'colony': is_col, 'current_habitability_guess': _habitability_guess(sp, cls),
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


# ---------------- 星系内位置 / 距离（2026-12-02，大臣 2411 战争：要坐标、跳点、距离，原来只能 fog=False 读原始存档） ----------------
def _jump_points(s) -> dict:
    """{(星系, 去向星系): (x, y)}：从所有舰队路径的节点推出跳点位置（节点 i 在 A、节点 i+1 在 B → A 里通往 B 的跳点 ≈ 节点 i 坐标）。
    跳点是地图几何，不是舰队情报；只对看得见的星系输出。"""
    out = {}
    for f in (s._section('fleet') or {}).values():
        if not isinstance(f, dict):
            continue
        nodes = _as_list_any(((f.get('movement_manager') or {}).get('path') or {}).get('node'))
        for a, b in zip(nodes, nodes[1:]):
            ca, cb = (a or {}).get('coordinate') or {}, (b or {}).get('coordinate') or {}
            oa, ob = str(ca.get('origin')), str(cb.get('origin'))
            if oa != ob and (oa, ob) not in out:
                out[(oa, ob)] = (round(_f_float(ca.get('x')), 1), round(_f_float(ca.get('y')), 1))
    return out


@action('fleet_positions', '星系内位置（只读，按近似视野——我方星系 +1 跳 + 我方舰队所在星系，看不见的敌舰不列）：每个有我方军舰 / 运兵舰的星系里，'
        '我方舰队和看得见的他国舰队的星系内坐标、战力、是否在交战；同星系我方 ↔ 他方的距离和粗估到达天数；'
        '每条航道的跳点坐标（从舰队航线推出，没观测到时给方位角）',
        params={'system_id': '只看这个星系（可选；默认所有有我方军舰 / 运兵舰的星系）', 'max_age_s': '快照最大陈旧秒数，默认 30'})
def _fleet_positions(ctx, system_id=None, max_age_s: float = 30) -> dict:
    import math
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    F = s._section('fleet') or {}
    SH = s._section('ships') or {}
    GO = s._section('galactic_object') or {}
    vis = {str(k) for k in _visible_systems(s, 1)}
    owner = {}
    for cid, c in s.countries().items():
        if isinstance(c, dict):
            for ref in _as_list_any((c.get('fleets_manager') or {}).get('owned_fleets')):
                owner[str(ref.get('fleet') if isinstance(ref, dict) else ref)] = str(cid)
    known = {str(x) for x in s.known_country_ids()}
    at_war = _at_war_with(s)
    sysowner = _system_owners(s)

    def pos(f):
        co = (f.get('movement_manager') or {}).get('coordinate') or {}
        return str(co.get('origin')), _f_float(co.get('x')), _f_float(co.get('y'))

    def speed(f):
        sp = [_f_float((SH.get(str(x)) or {}).get('speed')) for x in _as_list_any(f.get('ships'))]
        sp = [v for v in sp if v > 0]
        return min(sp) if sp else None

    by_sys = {}
    for fid, f in F.items():
        if not isinstance(f, dict):
            continue
        sid, x, y = pos(f)
        by_sys.setdefault(sid, []).append((fid, f, x, y))
    for fid, f, _, _ in [t for v in by_sys.values() for t in v]:
        if owner.get(fid) == me:
            vis.add(pos(f)[0])
    if system_id is not None:
        targets = [str(int(system_id))]
    else:
        targets = sorted({pos(f)[0] for fid, f in F.items() if isinstance(f, dict) and owner.get(fid) == me
                          and f.get('ship_class') in ('shipclass_military', 'shipclass_transport')})
    jp = _jump_points(s)
    out = []
    for sid in targets:
        if sid not in vis:
            out.append({'system_id': int(sid), 'visible': False})
            continue
        ours, others = [], []
        for fid, f, x, y in by_sys.get(sid, []):
            icw = [str(z.get('fleet')) for z in _as_list_any((f.get('combat') or {}).get('in_combat_with')) if isinstance(z, dict)]
            row = {'fleet_id': int(fid), 'name': render(f.get('name')), 'class': f.get('ship_class'), 'x': round(x, 1), 'y': round(y, 1),
                   'military_power': round(_f_float(f.get('military_power')), 1), 'in_combat_with': icw or None}
            o = owner.get(fid)
            if o == me:
                if f.get('ship_class') in ('shipclass_mining_station', 'shipclass_research_station', 'shipclass_observation_station'):
                    continue
                row['speed'] = speed(f)
                ours.append(row)
            elif f.get('ship_class') not in ('shipclass_mining_station', 'shipclass_research_station', 'shipclass_observation_station'):
                row['owner'] = render((s.countries().get(o) or {}).get('name')) if o in known else '未知势力'
                row['at_war'] = o in at_war
                others.append(row)
        pairs = []
        for a in ours:
            for b in others:
                if not (b['at_war'] or b['class'] == 'shipclass_military'):
                    continue
                d = math.hypot(a['x'] - b['x'], a['y'] - b['y'])
                pairs.append({'ours': a['fleet_id'], 'other': b['fleet_id'], 'distance': round(d, 1),
                              'eta_days_est': round(d / a['speed'], 1) if a.get('speed') else None})
        go = GO.get(sid) or {}
        cx, cy = _f_float((go.get('coordinate') or {}).get('x')), _f_float((go.get('coordinate') or {}).get('y'))
        lanes = []
        for h in _as_list_any(go.get('hyperlane')):
            to = str((h or {}).get('to'))
            t = (GO.get(to) or {}).get('coordinate') or {}
            bearing = round(math.degrees(math.atan2(_f_float(t.get('y')) - cy, _f_float(t.get('x')) - cx)), 0)
            lanes.append({'to': int(to), 'to_system': s._system_name(to), 'to_owner': sysowner.get(to),
                          'enemy_held': str(sysowner.get(to)) in at_war, 'jump_point': jp.get((sid, to)), 'bearing_deg_galaxy': bearing})
        out.append({'system_id': int(sid), 'system': s._system_name(sid), 'owner': sysowner.get(sid), 'ours': ours, 'others': others,
                    'distances': sorted(pairs, key=lambda r: r['distance']), 'lanes': lanes, 'radius': _f_float(go.get('outer_radius'))})
    return {'snapshot_date': s.date, 'systems': out,
            'note': ('坐标是星系内坐标（星系中心 0,0）。eta_days_est = 距离 / 我方最慢船的 speed（存档 ships.speed，单位按"每天"估，未实测）。'
                     '跳点坐标从当前各舰队航线推出，没观测到时只有银河方位角（跳点大致在那个方向的星系边缘）。'
                     '视野近似：我方星系 +1 跳 + 我方舰队所在星系；看不见的星系 visible=false')}


# ---------------- 追击拴绳（2026-12-02，大臣 2411 报：attack_fleet 的跟随把舰队拖进敌方要塞星系） ----------------
def _leash_path():
    from . import config
    return config.PROJECT_ROOT / '.claude' / 'skills' / 'stellaris-minister' / 'leashes.json' if hasattr(config, 'PROJECT_ROOT') else \
        __import__('pathlib').Path(__file__).resolve().parents[2] / '.claude' / 'skills' / 'stellaris-minister' / 'leashes.json'


def _load_leashes() -> dict:
    import json
    try:
        return json.loads(_leash_path().read_text('utf-8'))
    except (OSError, ValueError):
        return {}


@action('set_pursuit_leash', '给舰队拴上星系"拴绳"：之后每次 enforce_pursuit_leashes（war_loop.py 每步自动调）发现它往别的星系走或已离开，就命令它回到这个星系。'
        '用法：attack_fleet 追敌前先拴在当前星系，敌人逃进要塞星系时不跟进去。只记在本地文件，不改游戏',
        params={'fleet_id': '我方舰队 ID', 'system_id': '拴在哪个星系（默认舰队当前所在星系）', 'remove': 'true = 解除拴绳'})
def _set_pursuit_leash(ctx, fleet_id, system_id=None, remove: bool = False) -> dict:
    import json
    L = _load_leashes()
    fid = str(int(fleet_id))
    if remove:
        L.pop(fid, None)
    else:
        if system_id is None:
            f = (ctx.snapshot(60)._section('fleet') or {}).get(fid) or {}
            system_id = ((f.get('movement_manager') or {}).get('coordinate') or {}).get('origin')
            if system_id is None:
                raise ValueError(f'找不到舰队 {fid}')
        L[fid] = str(int(system_id))
    path = _leash_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(L, ensure_ascii=False, indent=1), 'utf-8')
    return {'ok': True, 'leashes': L, 'file': str(path)}


@action('enforce_pursuit_leashes', '【会改动游戏】检查所有拴绳：拴住的舰队正往别的星系走（目的地在拴绳星系外）或已经离开，就下令回到拴绳星系（替换当前指令，'
        '包括跟随攻击）。war_loop.py 每步自动调用',
        params={'dry_run': '只报告不下令，默认 false'})
def _enforce_pursuit_leashes(ctx, dry_run: bool = False) -> dict:
    L = _load_leashes()
    if not L:
        return {'ok': True, 'checked': 0, 'actions': []}
    s = ctx.snapshot(30)
    F = s._section('fleet') or {}
    acts = []
    for fid, sid in L.items():
        f = F.get(fid)
        if not isinstance(f, dict):
            acts.append({'fleet_id': fid, 'status': 'fleet gone'})
            continue
        mm = f.get('movement_manager') or {}
        here = str((mm.get('coordinate') or {}).get('origin'))
        dest = str(((mm.get('target') or {}).get('coordinate') or {}).get('origin'))
        leaving = here != sid or (dest not in ('None', '4294967295', sid) and mm.get('state') != 'move_idle')
        if not leaving:
            continue
        row = {'fleet_id': fid, 'leash_system': s._system_name(sid), 'at': s._system_name(here), 'heading': s._system_name(dest)}
        try:
            r = _move_fleet(ctx, int(fid), system_id=int(sid), dry_run=dry_run)
            row['ordered_back'] = r.get('ok')
            row['output'] = r.get('output')
        except Exception as e:  # noqa: BLE001
            row['error'] = str(e)
        acts.append(row)
    return {'ok': True, 'checked': len(L), 'actions': acts, 'dry_run': bool(dry_run)}


# ---------------- 舰队实时状态（读内存，毫秒级；2026-12-02 皇帝："查几个数应该是毫秒级"） ----------------
_LIVE_CACHE: dict = {}


def fleets_live(ctx, base=None) -> dict:
    """实时读内存的舰队状态（管道 op fleets_live），按近似视野过滤：我方全部舰队 + 视野内星系里的别国舰队。
    视野 = 上一份快照的我方星系 +1 跳，加上我方舰队"现在"所在星系及其相邻（航道图来自快照，不会变）。
    舰队类别 / 名字来自快照（快照之后新出现的舰队类别标 None）。base = 现成快照（不传就用缓存的，不导出）。"""
    import time as _t
    from .localisation import render
    s = base or ctx.snapshot(None)
    me = str(s.player_country_id())
    GO = s._section('galactic_object') or {}
    F = s._section('fleet') or {}

    def nb(sid):
        return {str((h or {}).get('to')) for h in _as_list_any((GO.get(str(sid)) or {}).get('hyperlane')) if (h or {}).get('to') is not None}
    # 视野 / 已接触国家按快照缓存（每次重算要 2 秒多；实时读本身只要几毫秒）
    key = (id(s), s.date)
    if _LIVE_CACHE.get('key') != key:
        _LIVE_CACHE.clear()
        _LIVE_CACHE.update(key=key, vis={str(k) for k in _visible_systems(s, 1)}, known={str(x) for x in s.known_country_ids()},
                           at_war=_at_war_with(s))
    vis = set(_LIVE_CACHE['vis'])
    pipe = ctx.pipe()
    t0 = _t.time()
    r = pipe.request('fleets_live', systems=','.join(sorted(vis)))
    fl = r.get('fleets') or []
    extra = set()
    for f in fl:
        if str(f['owner']) == me and int(f['system']) != 4294967295:
            extra |= {str(f['system'])} | nb(f['system'])
    if extra - vis:
        vis |= extra
        r = pipe.request('fleets_live', systems=','.join(sorted(vis)))
        fl = r.get('fleets') or []
    ms = round((_t.time() - t0) * 1000, 1)
    known = _LIVE_CACHE['known']
    out = []
    for f in fl:
        own = str(f['owner'])
        if int(f['system']) == 4294967295:
            f['system'] = None  # 在超空间航道上（两星系之间）
        if own != me and (f['system'] is None or str(f['system']) not in vis):
            continue
        raw = F.get(str(f['id'])) or {}
        f['class'] = raw.get('ship_class')
        f['name'] = render(raw.get('name')) if raw else None
        f['owner_name'] = render((s.countries().get(own) or {}).get('name')) if (own == me or own in known) else '未知势力'
        out.append(f)
    return {'fleets': out, 'visible_systems': vis, 'ms': ms, 'base_snapshot_date': s.date}


@action('list_fleets_live', '舰队实时状态（只读，读内存，几毫秒，不导出存档）：我方全部舰队 + 视野内（我方星系 +1 跳、我方舰队所在及相邻星系）的别国舰队：'
        '所在星系、星系内坐标、艘数、军力、正在和谁交战。类别 / 名字来自上一份快照',
        params={'system_id': '只看这个星系（可选）', 'military_only': '只列军舰 / 恒星基地 / 运兵舰，默认 true'})
def _list_fleets_live(ctx, system_id=None, military_only: bool = True) -> dict:
    r = fleets_live(ctx)
    rows = r['fleets']
    if system_id is not None:
        rows = [f for f in rows if str(f['system']) == str(int(system_id))]
    if military_only:
        rows = [f for f in rows if f.get('class') in (None, 'shipclass_military', 'shipclass_starbase', 'shipclass_transport')]
    return {'fleets': rows, 'read_ms': r['ms'], 'visible_systems': len(r['visible_systems']), 'base_snapshot_date': r['base_snapshot_date'],
            'note': '实时值来自游戏内存（军力 / 艘数 / 坐标 / 交战对手）；类别为 None 的是快照之后新出现的舰队'}


def enforce_leashes_live(ctx, base, live=None) -> list:
    """拴绳的实时版（war_loop 每 2 个游戏日调）：读内存里拴住的舰队现在在哪，不在拴绳星系（含在航道上）就直接下令回去。
    不导出存档：目标星球用 base 快照算，命令直接走管道（_move_fleet 会因快照过旧而导出）。"""
    L = _load_leashes()
    if not L:
        return []
    live = live or fleets_live(ctx, base)
    where = {str(f['id']): f['system'] for f in live['fleets']}
    pipe = ctx.pipe()
    acts = []
    for fid, sid in L.items():
        if fid not in where:
            continue
        here = where[fid]
        if here is not None and str(here) == sid:
            continue
        try:
            planet = _system_target_planet(base, sid)
            r = pipe.request('fleet_move', fleet_id=int(fid), target_id=int(planet), target_type=1, append=False, dry_run=False)
            acts.append({'fleet_id': fid, 'at': base._system_name(here) if here is not None else 'in transit',
                         'leash_system': base._system_name(sid), 'ordered_back': bool(r.get('game_ok')), 'output': r.get('output')})
        except Exception as e:  # noqa: BLE001
            acts.append({'fleet_id': fid, 'error': str(e)})
    return acts


# ---------------- Batch writes (2026-12-02: recruiting 14 armies took 3 min, every write dumps the save before and after) ----------------
@action('batch', '一次执行多个 run_action 操作，写前写后只核对一次（每个写操作单独调会各导出两次存档、10–15 秒；批量只导出两次）。'
        '例：{calls: [{name: "recruit_army", params: {planet_id: 3, army_type: "assault_army"}}, …]}。每个调用单独报 ok / 错误，不因一个失败而停',
        params={'calls': '[{name, params}] 列表（name 来自 list_actions）', 'verify': '写前写后对比一次（默认 true；false = 只下令，不导出）',
                'stop_on_error': '遇到第一个失败就停，默认 false'})
def _batch(ctx, calls, verify: bool = True, stop_on_error: bool = False) -> dict:
    import time
    if not isinstance(calls, list) or not calls:
        raise ValueError('calls 要是非空列表：[{name, params}]')
    if len(calls) > 100:
        raise ValueError('一次最多 100 个调用')
    for c in calls:
        if not isinstance(c, dict) or c.get('name') not in REGISTRY:
            raise ValueError(f'不认识的调用：{c}（name 要来自 list_actions）')
        if c['name'] in ('batch', 'load_game', 'new_game', 'exit_to_menu'):
            raise ValueError(f'{c["name"]} 不能放进 batch')
    before = None
    if verify:
        try:
            before = _facts(ctx.snapshot(0))
        except Exception:  # noqa: BLE001
            before = None
    results = []
    t0 = time.time()
    for c in calls:
        try:
            r = REGISTRY[c['name']].raw(ctx, **(c.get('params') or {}))
            ok = bool(r.get('ok', True)) if isinstance(r, dict) else True
            results.append({'name': c['name'], 'params': c.get('params'), 'ok': ok,
                            'output': (r.get('output') if isinstance(r, dict) else r)})
        except Exception as e:  # noqa: BLE001
            ok = False
            results.append({'name': c['name'], 'params': c.get('params'), 'ok': False, 'error': f'{type(e).__name__}: {e}'})
        if stop_on_error and not ok:
            break
    out = {'ok': all(r['ok'] for r in results), 'done': len(results), 'of': len(calls), 'results': results,
           'orders_s': round(time.time() - t0, 1)}
    if verify and before is not None:
        changes = []
        for i in range(3):
            if i:
                time.sleep(0.5)
            try:
                changes = _diff_facts(before, _facts(ctx.snapshot(0)))
            except Exception as e:  # noqa: BLE001
                changes = [f'(对比失败：{type(e).__name__}: {e})']
                break
            if changes:
                break
        out['changes'] = changes
        out['confirmed'] = bool(changes)
        if any(r['ok'] for r in results) and not changes:
            out['warning'] = '有调用报成功，但存档里看不到任何变化——用相关只读工具核对'
    return out


# ---------------- Escorts: a transport follows a given warfleet (2026-12-02: transports kept ending up a jump behind) ----------------
def _escort_path():
    from pathlib import Path
    return Path(__file__).resolve().parents[2] / '.claude' / 'skills' / 'stellaris-minister' / 'escorts.json'


def _load_escorts() -> dict:
    import json
    try:
        return json.loads(_escort_path().read_text('utf-8'))
    except (OSError, ValueError):
        return {}


@action('set_escort', '让运兵舰（或任何我方舰队）跟随一支军舰舰队：war_loop 每 2 个游戏日实时检查一次（enforce_escorts_live），'
        '护航舰队在别的星系就把它调过去（被动姿态）；护航舰队在航道上或正在交战时先不动，等它到了 / 打完再跟。只记在本地文件，不改游戏',
        params={'fleet_id': '跟随的舰队（运兵舰）', 'escort_fleet_id': '被跟随的军舰舰队', 'remove': 'true = 取消跟随（只给 fleet_id）'})
def _set_escort(ctx, fleet_id, escort_fleet_id=None, remove: bool = False) -> dict:
    import json
    E = _load_escorts()
    fid = str(int(fleet_id))
    if remove:
        E.pop(fid, None)
    else:
        if escort_fleet_id is None:
            raise ValueError('给 escort_fleet_id')
        E[fid] = str(int(escort_fleet_id))
    path = _escort_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(E, ensure_ascii=False, indent=1), 'utf-8')
    return {'ok': True, 'escorts': E, 'file': str(path)}


def enforce_escorts_live(ctx, base, live=None) -> list:
    """Live escort enforcement: if a follower is not in its escort's system (and the escort is not in transit),
    order the follower to the escort's system and set it passive. Reads memory only, never dumps."""
    E = _load_escorts()
    if not E:
        return []
    live = live or fleets_live(ctx, base)
    where = {str(f['id']): f['system'] for f in live['fleets']}
    # Only a fight against real warships blocks following. Minister 2410.03: 3rd Fleet spent three months "in combat" with enemy
    # transports at Annawan, which kept the transports waiting forever. Opponent class comes from the base snapshot.
    F = base._section('fleet') or {}
    fighting = set()
    for f in live['fleets']:
        for opp in f.get('combat') or []:
            cls = (F.get(str(opp)) or {}).get('ship_class')
            if cls in (None, 'shipclass_military', 'shipclass_starbase'):
                fighting.add(str(f['id']))
                break
    pipe = ctx.pipe()
    acts = []
    for fid, eid in E.items():
        if fid not in where or eid not in where:
            acts.append({'fleet_id': fid, 'status': 'fleet or escort gone'})
            continue
        es, fs = where[eid], where[fid]
        if es is None or (fs is not None and str(fs) == str(es)):
            continue  # escort is in transit (wait until it arrives) or both are already in the same system
        if eid in fighting:
            # Do not send transports into an ongoing fight with warships / a starbase; follow once it is over
            acts.append({'fleet_id': fid, 'status': 'escort in combat, waiting', 'escort': eid})
            continue
        if fs is None:
            continue  # follower itself is in transit; check again once it arrives
        try:
            planet = _system_target_planet(base, es)
            st = pipe.request('fleet_stance', fleet_id=int(fid), stance=0)  # stance before move (stance after a move cancels it)
            r = pipe.request('fleet_move', fleet_id=int(fid), target_id=int(planet), target_type=1, append=False, dry_run=False)
            acts.append({'fleet_id': fid, 'to': base._system_name(es), 'escort': eid, 'ordered': bool(r.get('game_ok')),
                         'output': r.get('output'), 'stance': st.get('output')})
        except Exception as e:  # noqa: BLE001
            acts.append({'fleet_id': fid, 'error': str(e)})
    return acts


@action('enforce_escorts', '【会改动游戏】立刻检查一次所有护航（set_escort）：跟随舰队不在护航舰队所在星系就调过去（被动）。war_loop 每 2 个游戏日自动调',
        params={})
def _enforce_escorts(ctx) -> dict:
    return {'ok': True, 'actions': enforce_escorts_live(ctx, ctx.snapshot(None))}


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


# ---------------- Elections (2026-12-02, static; not exercised in game yet) ----------------
@action('support_candidate', '【会改动游戏】在选举中支持某位候选人（花凝聚力）——和选举界面点候选人旁的支持按钮一样（游戏校验：候选人有效、凝聚力够、在选举期）。'
        '民主制才有选举；存档 country.next_election 是下次选举日期',
        params={'leader_id': '候选人（领袖 ID）', 'dry_run': '只校验，默认 false'})
def _support_candidate(ctx, leader_id, dry_run: bool = False) -> dict:
    s = ctx.snapshot(120)
    _, c = s.country(None)
    r = ctx.pipe().request('support_candidate', leader_id=int(leader_id), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'next_election': c.get('next_election'), 'dry_run': bool(dry_run)}


# ---------------- Ground combat status (2026-12-02, minister: war_loop missed the Theia invasion until 5 armies were lost) ----------------
def ground_combat_status(s) -> list:
    """Planets where our armies stand on a colony we do not own (= an invasion in progress), with both sides' army health.
    Save fields (checked 2410.11): army.colony = where it stands (army.ship when embarked), health / max_health, owner."""
    from .localisation import render
    me = str(s.player_country_id())
    P = (s._section('planets') or {}).get('planet') or {}
    col_planet = {str(p.get('colony')): (pid, p) for pid, p in P.items() if isinstance(p, dict) and p.get('colony') is not None}
    by_col = {}
    for aid, a in (s._section('army') or {}).items():
        if not isinstance(a, dict) or a.get('colony') is None:
            continue
        by_col.setdefault(str(a['colony']), []).append(a)
    out = []
    for col, armies in by_col.items():
        pid, p = col_planet.get(col, (None, {}))
        owner = str(p.get('owner'))
        ours = [a for a in armies if str(a.get('owner')) == me]
        if not ours or owner == me:
            continue
        theirs = [a for a in armies if str(a.get('owner')) == owner]
        hp = lambda xs: round(sum(_f_float(a.get('health')) for a in xs), 1)  # noqa: E731
        mx = lambda xs: round(sum(_f_float(a.get('max_health')) for a in xs), 1)  # noqa: E731
        out.append({'planet_id': int(pid) if pid else None, 'planet': render(p.get('name')), 'owner': owner,
                    'our_armies': len(ours), 'our_health': hp(ours), 'our_max': mx(ours),
                    'their_armies': len(theirs), 'their_health': hp(theirs), 'their_max': mx(theirs)})
    return out


@action('ground_combat', '地面战况（只读）：我方陆军正站在别人星球上（=入侵进行中）的地方，双方陆军数量和总血量。'
        '轨道轰炸 / 再派陆军 / 撤退前先看',
        params={'max_age_s': '快照最大陈旧秒数，默认 30'})
def _ground_combat(ctx, max_age_s: float = 30) -> dict:
    s = ctx.snapshot(max_age_s)
    return {'snapshot_date': s.date, 'battles': ground_combat_status(s)}
