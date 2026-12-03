"""Action registry core: the @action decorator, argument check, before/after save comparison (_facts) and small helpers shared by every domain module.

Original registry notes:
可热加载的"操作注册表"：新增能力写在这里，经固定的 MCP 工具 list_actions / run_action 暴露。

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


def action(name: str, description: str, params: dict[str, str] | None = None, skip_verify_if: Callable[..., bool] | None = None):
    """skip_verify_if(ctx, **params) -> True: nothing to do, run without the before/after save comparison (two dumps)."""
    def deco(fn):
        f = fn
        # 会改动游戏的操作（说明里带"会改动游戏"）：实投时前后各取一次存档，对比关键事实，返回 confirmed + changes。
        # 起因（2026-12-01 第 4 局复盘）：build_outpost 吞掉 dry_run 真下了令、换建报失败其实成功、驱逐舰单因涨价执行失败没人发现——
        # 光看 output 不可靠。生命周期操作（读档 / 新局 / 回主菜单）不包。
        if '会改动游戏' in description and name not in ('exit_to_menu', 'new_game', 'load_game'):
            f = _with_confirmation(fn, name, skip_verify_if)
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


def _with_confirmation(fn, name, skip_verify_if=None):
    import functools

    @functools.wraps(fn)
    def run(ctx, *args, **kwargs):
        if kwargs.get('dry_run') or kwargs.get('list'):
            return fn(ctx, *args, **kwargs)
        # Minister 2026-12-02: enforce_merge_moves with nothing pending still paid two exports and returned a long
        # diff of pops / stockpiles that just moved with the running game
        if skip_verify_if is not None and skip_verify_if(ctx, *args, **kwargs):
            res = fn(ctx, *args, **kwargs)
            if isinstance(res, dict):
                res.setdefault('note', 'nothing to do: no before/after save comparison')
            return res
        try:
            before = _facts(ctx.snapshot(0))
        except Exception:  # noqa: BLE001
            before = None
        res = fn(ctx, *args, **kwargs)
        if not isinstance(res, dict) or before is None:
            return res
        if res.get('refused_by_tool'):
            # The tool refused before sending any command (2423.07: outpost next to a fallen empire); comparing saves of a
            # running game would only show the game ticking and flag a false "it probably succeeded"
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




# ---------------- Shared helpers (used by several domain modules) ----------------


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


def _system_owners(s) -> dict:
    """星系 → 所有者国家 ID（按星系里恒星基地的所有者：恒星基地 station 船 → 舰队 → 国家 fleets_manager）。"""
    if hasattr(s, 'system_owner_map'):
        return s.system_owner_map()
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


def _dlc_requirements(block) -> list:
    """potential 里要求"= yes"的 DLC 触发器名。"""
    import re
    return sorted(set(re.findall(r"'(has_(?:\w+_dlc|nemesis\w*|ancrel|lithoids))': 'yes'", str(block))))


def _f_or_none(x):
    try:
        return round(float(x), 1)
    except (TypeError, ValueError):
        return None


def _f_float(x) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0
