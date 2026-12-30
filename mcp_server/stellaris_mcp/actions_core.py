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


# Not pinned: lifecycle actions, and batch (runs write actions and compares a before / after snapshot itself)
_NO_PIN = frozenset(('exit_to_menu', 'new_game', 'load_game', 'save_game', 'batch'))


class pinned_snapshot:  # noqa: N801 - used as a context manager like a function
    """Pin one snapshot for a read pass: every ctx.snapshot() inside returns the same object (first call, or `s` given).
    Read actions are wrapped in it; collect() pins its snapshot too (war_loop calls it directly). Nested pins share the
    outer one. Contexts without the hook (_SnapCtx, tests) are left alone."""

    def __init__(self, ctx, s=None):
        self.ctx, self.s, self.owner = ctx, s, False

    def __enter__(self):
        try:
            if getattr(self.ctx, '_pin', None) is None:
                self.ctx._pin = {'snap': self.s}
                self.owner = True
        except AttributeError:
            pass
        return self.ctx

    def __exit__(self, *exc):
        if self.owner:
            try:
                self.ctx._pin = None
            except AttributeError:
                pass
        return False


def repin_fresh(ctx):
    """Inside a pinned read pass: drop the pinned snapshot, export a new one and pin that instead. For the rare read that
    finds the snapshot at hand older than what it is asked about (list_popups: a popup that opened after it)."""
    pin = getattr(ctx, '_pin', None)
    if isinstance(pin, dict):
        pin['snap'] = None
    return ctx.snapshot(0)


def _with_pin(fn):
    import functools

    @functools.wraps(fn)
    def w(ctx, *a, **kw):
        with pinned_snapshot(ctx):
            return fn(ctx, *a, **kw)
    return w


def action(name: str, description: str, params: dict[str, str] | None = None, skip_verify_if: Callable[..., bool] | None = None):
    """skip_verify_if(ctx, **params) -> True: nothing to do, run without the before/after save comparison (two dumps)."""
    def deco(fn):
        f = fn
        # 会改动游戏的操作（说明里带"会改动游戏"）：实投时前后各取一次存档，对比关键事实，返回 confirmed + changes。
        # 起因（2026-12-01 第 4 局复盘）：build_outpost 吞掉 dry_run 真下了令、换建报失败其实成功、驱逐舰单因涨价执行失败没人发现——
        # 光看 output 不可靠。生命周期操作（读档 / 新局 / 回主菜单）不包。
        if '会改动游戏' in description and name not in ('exit_to_menu', 'new_game', 'load_game', 'close_start_screen',
                                                        'set_game_speed'):  # speed is not in the save
            f = _with_confirmation(fn, name, skip_verify_if)
        elif '会改动游戏' not in description and name not in _NO_PIN:
            f = _with_pin(fn)  # read-only: one snapshot for the whole call
        f = _with_arg_check(fn, f, name, description)
        REGISTRY[name] = Action(name, description, params or {}, f, _with_arg_check(fn, fn, name, description))
        return fn
    return deco


# Names the minister guessed (transcripts of 2026-12-18) -> the real action(s) / MCP tool(s). tests/unit/test_wrong_name_hints.py
# checks that every target exists and that no alias has become a real action.
ACTION_ALIASES = {
    'list_proposals': ('list_diplomatic_proposals',), 'list_traditions': ('get_traditions',),
    'list_build_queue': ('planet_queue', 'shipyard_queue'), 'list_build_queues': ('planet_queue', 'shipyard_queue'),
    'list_ship_designs': ('list_ship_options', 'ship_design_details'), 'list_designs': ('list_ship_options', 'ship_design_details'),
    'list_starbases': ('list_starbase_options',), 'list_colonies': ('list_planets', 'growth_report'),
    'diplomacy_view': ('list_diplo_windows',), 'diplomacy_options': ('list_diplomatic_options',),
    'list_diplo_options': ('list_diplomatic_options',), 'list_countries_diplo': ('get_diplomacy', 'list_countries'),
    'list_constructors': ('list_fleets_live', 'idle_report', 'fleet_orders'), 'watchlist_list': ('watchlist_check',),
    'list_planet_jobs': ('growth_levers', 'list_job_limits', 'resource_jobs'), 'list_archaeological_sites': ('list_dig_sites',),
}
# The MCP tools of server.py: callable directly, not through run_action / batch.
FIXED_TOOLS = ('exec_console', 'exec_effect', 'eval_text', 'pause', 'unpause', 'refresh_state', 'get_empire_summary', 'list_countries',
               'list_planets', 'list_fleets', 'query_gamestate', 'get_planet', 'get_research', 'get_events', 'get_diplomacy',
               'search_script_docs', 'get_script_doc', 'set_research', 'list_outpost_targets', 'build_outpost',
               'automate_science_ship', 'list_actions', 'run_action')
# Wrong parameter -> the real one, where the spelling alone does not lead there. The answer carries the real one's description.
PARAM_HINTS = {'market': {'amount': 'lots', 'action': 'side'}, 'adopt_tradition': {'key': 'tradition'},
               'build': {'building': 'type', 'district': 'type'}}
_WEAK_WORDS = frozenset(('list', 'get', 'set', 'id', 'report', 'options', 'status', 'check', 'show', ''))


def suggest_action(name) -> str:
    """What to call instead of an unknown action name: "；did you mean 'x' or 'y'?", or '' when nothing is close."""
    import difflib
    name = str(name)
    if name in FIXED_TOOLS and name not in REGISTRY:
        return f"；{name} is an MCP tool of its own: call it directly, not through run_action / batch"
    known = [*REGISTRY, *(t for t in FIXED_TOOLS if t not in REGISTRY)]
    hits = list(ACTION_ALIASES.get(name, ()))
    if not hits:
        toks = set(name.split('_')) - _WEAK_WORDS
        hits = difflib.get_close_matches(name, known, n=3, cutoff=0.72)
        shared = [(len(toks & set(n.split('_'))), n) for n in known if n not in hits]
        hits += [n for k, n in sorted(shared, key=lambda t: -t[0]) if k]
    if not hits:
        return ''
    return '；did you mean ' + ' or '.join(repr(h) + (' (an MCP tool of its own)' if h not in REGISTRY else '') for h in hits[:4]) + '?'


# --- `fields` / `where`: accepted by every action ---------------------------------------------------------------------------
# The minister cut answers with head / cut to save tokens and lost facts that way (2026-12-18). These drop whole keys / rows,
# say what they dropped, and never hide the outcome of an order.
_KEEP_TOP = frozenset(('ok', 'output', 'confirmed', 'snapshot_date', 'where_matched'))


def _keep_always(k, top) -> bool:
    k = str(k)
    return k in ('ok', 'confirmed', 'error', 'errors', 'warning', 'warnings') or k.endswith(('_warning', '_warnings', '_error', '_errors')) \
        or (top and k in _KEEP_TOP)


def _parse_fields(fields):
    if fields is None:
        return None
    if isinstance(fields, str):
        fields = fields.split(',')
    out = [f.strip() for f in fields if isinstance(f, str) and f.strip()] if isinstance(fields, (list, tuple)) else []
    if not out or len(out) != len([f for f in fields if f != '']):
        raise ValueError('fields must name at least one key: ["fleet_id", "order_target.system"] or "fleet_id,order_target.system"')
    return out


def _parse_where(where):
    if where is None:
        return None
    if not isinstance(where, dict) or not where:
        raise ValueError('where must be {key: value} or {key: [values]}, e.g. {"planet_id": 3}')
    return where


_ABSENT = object()


def _path_get(node, path):
    for k in path.split('.'):
        if not isinstance(node, dict) or k not in node:
            return _ABSENT
        node = node[k]
    return node


def _same(a, b) -> bool:
    return (a is None) == (b is None) and (a == b or str(a).lower() == str(b).lower())


def _row_matches(row, where) -> bool:
    for k, want in where.items():
        have = _path_get(row, k)
        if have is _ABSENT:
            return False
        haves = have if isinstance(have, list) else [have]
        if not any(_same(h, w) for h in haves for w in (want if isinstance(want, (list, tuple)) else [want])):
            return False
    return True


def _rows_of(node):
    """The rows of a table: a list of dicts, or a dict of dicts keyed by id / name. None when it is neither."""
    if isinstance(node, list):
        return [r for r in node if isinstance(r, dict)] or None
    if isinstance(node, dict) and node and all(isinstance(v, dict) for v in node.values()) \
            and (len(node) > 1 or str(next(iter(node))).isdigit()):
        return list(node.values())
    return None


def _apply_where(data, where, stats):
    """Tables whose rows have all the `where` keys keep the matching rows; everything else is copied unchanged."""
    top = [data]
    todo = [(data, '', top, 0)]  # node, path of its table, where the result goes
    for node, path, holder, slot in todo:  # grows while it runs: breadth first
        if not isinstance(node, (dict, list)):
            continue
        rows = _rows_of(node) if holder is not top or isinstance(node, list) else None
        if rows:
            for r in rows:
                stats['keys'].update(dict.fromkeys(map(str, r)))
            if all(any(_path_get(r, k) is not _ABSENT for r in rows) for k in where):
                if isinstance(node, list):
                    out = [r for r in node if isinstance(r, dict) and _row_matches(r, where)]
                else:
                    out = {k: r for k, r in node.items() if _row_matches(r, where)}
                n = stats['matched'].setdefault(path or 'rows', [0, 0])
                n[0] += len(out)
                n[1] += len(rows)
                holder[slot] = out
                continue
        if isinstance(node, list):
            if not node:
                stats['empty'].append(path)
            copy = list(node)
            todo.extend((v, path, copy, i) for i, v in enumerate(node))
        else:
            copy = dict(node)
            todo.extend((v, path if rows else f'{path}.{k}' if path else str(k), copy, k) for k, v in node.items())
        holder[slot] = copy
    return top[0]


def _pick(data, fields, hits):
    """The parts of `data` under a key named by one of `fields` (a path may start at any depth); _ABSENT when there are none."""
    nodes = [(data, {f: f for f in fields}, None, None)]  # node, path still to match -> field, parent index, key in the parent
    got = []
    for i, (node, paths, _, _) in enumerate(nodes):  # grows while it runs: parents come before their children
        got.append({})
        is_dict = isinstance(node, dict)
        for k, v in node.items() if is_dict else enumerate(node):
            if is_dict and k in paths:
                hits.add(paths[k])
                got[i][k] = v
            elif isinstance(v, (dict, list)):
                rest = {p[len(f'{k}.'):]: f for p, f in paths.items() if is_dict and p.startswith(f'{k}.')}
                nodes.append((v, {**rest, **paths}, i, k))
    for i in range(len(nodes) - 1, -1, -1):
        node, _, parent, key = nodes[i]
        out, top = got[i], parent is None
        if isinstance(node, list):
            out = [out[k] for k in sorted(out)]
        elif out or top or node.get('ok') is False or node.get('error'):
            out = {k: out.get(k, v) for k, v in node.items() if k in out or _keep_always(k, top)}
        if top:
            return out if out or isinstance(node, dict) else _ABSENT
        if out:
            got[parent][key] = out


def _all_keys(data) -> list:
    out, todo = {}, [data]
    for node in todo:
        if isinstance(node, dict):
            out.update(dict.fromkeys(str(k) for k in node if not str(k).isdigit()))
        if isinstance(node, (dict, list)):
            todo.extend(node.values() if isinstance(node, dict) else node)
    return list(out)


def _has_rows(data) -> bool:
    """Is there anything in the answer, or only empty lists (then a field without a hit is no mistake)?"""
    if isinstance(data, list):
        return any(isinstance(v, dict) for v in data)
    return any(v if isinstance(v, dict) else isinstance(v, list) and any(isinstance(r, dict) for r in v) for v in data.values())


def shape_output(data, fields, where):
    """`where` keeps the matching rows of every table that has the keys, then `fields` keeps the named keys at any depth."""
    if not isinstance(data, (dict, list)):
        return data
    full = data
    if where:
        stats = {'keys': {}, 'matched': {}, 'empty': []}
        data = _apply_where(data, where, stats)
        if not stats['matched'] and stats['keys']:
            empty = f"; empty lists: {', '.join(stats['empty'][:10])}" if stats['empty'] else ''
            raise ValueError(f"where: no table of this answer has rows with {', '.join(map(repr, where))}"
                             f"{' together' if len(where) > 1 else ''}; row keys: {', '.join(list(stats['keys'])[:60])}{empty}")
        if isinstance(data, dict) and stats['matched']:
            data['where_matched'] = {p: f'{a} of {b}' for p, (a, b) in stats['matched'].items()}
    if not fields:
        return data
    hits, in_full = set(), set()
    out = _pick(data, fields, hits)
    _pick(full, fields, in_full)
    if out is _ABSENT:
        out = []
    if isinstance(out, dict) and set(fields) - hits:  # nothing to show for a field: an empty list is the answer, say so
        out.update({k: v for k, v in data.items() if v in ([], {}) and k not in out})
        lost = [f for f in fields if f not in in_full]
        if lost and _has_rows(full):
            out['fields_not_found'] = lost
            out['fields_available'] = _all_keys(full)[:80]
    return out


def _did_you_mean(bad, names, name=None) -> str:
    """"; did you mean 'x'?" for each unknown parameter that is close to a real one: PARAM_HINTS, a difflib match, or a shared
    word token (split on '_'; a bare 'id' token is too weak). Empty string when nothing is close.
    Only the call-time check uses it: a TypeError raised inside an action body never reaches this."""
    import difflib
    out = []
    act = REGISTRY.get(name)
    for k in bad:
        known = PARAM_HINTS.get(name, {}).get(k)
        if known:
            out.append(f"{k!r} -> did you mean {known!r} ({act.params.get(known, '') if act else ''})?")
            continue
        toks = set(str(k).split('_')) - {'id', ''}
        close = difflib.get_close_matches(str(k), names, n=3)
        close += [n for n in names if n not in close and toks & (set(n.split('_')) - {'id', ''})]
        if close:
            out.append(f"{k!r} -> did you mean {' or '.join(repr(c) for c in close[:3])}?")
        elif str(k).endswith('_id') and act and _is_read_only(name, act.description):
            out.append(f'{k!r}: this report covers everything; to see one row pass where: {{"{k}": 3}}')
    return ('；' + '; '.join(out)) if out else ''


def _is_read_only(name, description) -> bool:
    return '会改动游戏' not in description and name != 'batch'


def _with_arg_check(orig, f, name, description=''):
    """未知参数 / 缺必填参数 → ValueError（服务端 _guard 会把 ValueError 原文转给模型）。
    起因（2026-12-02 大臣）：run_action growth_levers {planet_id: 3} 只报 "Error executing tool run_action"——TypeError 的原文被 mcp 藏掉了。
    Also takes the reserved `fields` / `where` off every call (checked before the action runs) and shapes its answer."""
    import functools
    import inspect
    sig = inspect.signature(orig)
    names = [p for p in sig.parameters if p != 'ctx']

    @functools.wraps(orig)
    def w(ctx, *a, **kw):
        fields = _parse_fields(kw.pop('fields', None))
        where = _parse_where(kw.pop('where', None))
        if where and not _is_read_only(name, description):
            raise ValueError(f'{name} changes the game: where only filters reports (fields works here)')
        bad = [k for k in kw if k not in sig.parameters or k == 'ctx']
        if bad:
            raise ValueError(f'{name} 不认识参数 {bad}；可用参数：{names}' + _did_you_mean(bad, names, name))
        try:
            sig.bind(ctx, *a, **kw)
        except TypeError as e:
            act = REGISTRY.get(name)
            need = [p for p in names[len(a):] if p not in kw and sig.parameters[p].default is inspect.Parameter.empty
                    and sig.parameters[p].kind not in (inspect.Parameter.VAR_KEYWORD, inspect.Parameter.VAR_POSITIONAL)]
            told = '; '.join(f'{p} = {act.params[p]}' for p in need if act and p in act.params)
            raise ValueError(f'{name} 参数不对：{e}；可用参数：{names}' + (f'；{told}' if told else '')) from None
        try:
            res = f(ctx, *a, **kw)
        except _PASS_THROUGH:
            raise
        except Exception as e:
            if type(e).__name__ in _PASS_THROUGH_NAMES:
                raise  # FogError / ConsoleError / BridgeError: the server reports them itself
            raise ValueError(_internal_error(name, kw, e)) from e
        return shape_output(res, fields, where) if fields or where else res
    return w


# Exceptions server._guard passes to the model as they are; anything else used to reach it as a bare "Error executing tool"
# (minister 2408.04: campaign_plan failed with no message).
_PASS_THROUGH = (ValueError, KeyError, OSError)
_PASS_THROUGH_NAMES = {'FogError', 'ConsoleError', 'BridgeError'}


def _internal_error(name: str, kw: dict, e: BaseException) -> str:
    """Message for an unexpected exception inside an action; the traceback goes to LOCALAPPDATA/stellaris_mcp/action_errors.jsonl."""
    import json
    import os
    import tempfile
    import time
    import traceback
    from pathlib import Path
    tb = traceback.extract_tb(e.__traceback__)
    last = tb[-1] if tb else None
    where = f'{Path(last.filename).name}:{last.lineno}' if last else '?'
    try:
        p = Path(os.environ.get('LOCALAPPDATA') or tempfile.gettempdir()) / 'stellaris_mcp' / 'action_errors.jsonl'
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open('a', encoding='utf-8') as fh:
            fh.write(json.dumps({'time': time.strftime('%Y-%m-%d %H:%M:%S'), 'action': name, 'args': {k: repr(v) for k, v in kw.items()},
                                 'error': f'{type(e).__name__}: {e}', 'traceback': traceback.format_exception(e)},
                                ensure_ascii=False) + '\n')
    except OSError:
        pass
    return (f'internal tool error in {name}: {type(e).__name__}: {e} (at {where}) - a tool bug, not a game refusal; '
            'report it to the tool maker (traceback in action_errors.jsonl)')


# Fact groups a write action can change (speed, 2464: computing every group parses ~3.6 s of the save, twice per write).
# 'stockpile' and the country-only lists are always included (cheap); unknown actions get every group.
_FACT_GROUPS_BY_ACTION = {
    **{a: ('fleets',) for a in ('move_fleet', 'merge_fleets', 'split_fleet', 'park_fleet', 'set_fleet_stance', 'attack_fleet',
                                'land_armies', 'build_station', 'queue_stations', 'survey_system', 'outpost', 'automate_fleet', 'automate_science_ship',
                                'upgrade_fleet', 'emergency_retreat', 'disband_fleet', 'disband_ship', 'embark_armies',
                                'research_project', 'research_anomaly', 'excavate_site', 'build_megastructure', 'build_habitat', 'build_observation_post')},
    **{a: ('queue',) for a in ('build', 'build_zone', 'upgrade_building', 'clear_blocker', 'starbase_build', 'recruit_army', 'reinforce_fleets',
                               'build_defense_platform', 'colonize', 'upgrade_defense_platforms', 'terraform')},
    **{a: ('leaders',) for a in ('recruit_leader', 'assign_leader', 'dismiss_leader', 'assign_envoy', 'assign_council',
                                 'support_candidate')},
    **{a: () for a in ('set_policy', 'set_edict', 'adopt_tradition', 'pick_ascension_perk', 'switch_research', 'set_citizenship',
                       'set_species_right', 'set_agenda', 'launch_agenda', 'close_diplo_window', 'add_civic', 'set_auto_research', 'market',
                       'set_building_enabled')},  # its own read-back of the live flag is the check
    'start_operation': ('operations',), 'set_situation_approach': ('situations',),
    'propose_diplomacy': ('pacts',), 'answer_proposal': ('pacts',), 'declare_war': ('wars', 'pacts'), 'offer_peace': ('wars',),
    'set_war_goal': ('wars',), 'claim_system': ('claims',), 'resettle_pops': ('pops',), 'add_to_fleet_template': ('fleet_templates', 'queue'),
    'cancel_fleet_upgrade': ('fleets', 'queue'), 'queue_move': ('queue_order',), 'queue_cancel': ('queue', 'queue_order'),
    'galactic_community_act': ('resolutions',),
    **{a: ('colony_settings',) for a in ('set_designation', 'set_planet_automation', 'set_planet_automation_setting')},
    'set_job_limit': ('job_limits',), 'downgrade_starbase': ('starbases',), 'set_monthly_trade': ('monthly_trades',), 'ascend_colony': ('ascension',),
}


def _is_research_buffer(resource) -> bool:
    return str(resource).endswith('_research')


def _facts(s, groups=None) -> dict:
    """写操作前后对比用的关键事实（我方）：库存、建造队列、舰队指令、领袖岗位、法令、政策、传统 / 天赋、谍报行动、局势做法、
    物种公民身份、协定、战争目标、宣称、巨构、研究队列。每项都是可比较的扁平 dict / set。
    groups = the expensive groups to compute (None = all); stockpile and the country-only lists are always computed."""
    from collections import Counter
    me = str(s.player_country_id())
    _, c = s.country(me)
    out = {}

    def g(name):
        return groups is None or name in groups
    try:
        # straight from the country's economy module (empire_summary computes the whole overview: ~3 s on a 2464 save)
        from .gamestate import _resources
        econ = ((c.get('modules') or {}).get('standard_economy_module') or {}).get('resources')
        # *_research is not a stockpile the player spends: the entries grow by the monthly research income and the game
        # drops them the next time anything is paid for, so a paused set_edict / outpost / adopt_tradition reported
        # "stockpile physics_research -62.6" while tech progress kept its normal pace (minister, campaign 9, 2202)
        out['stockpile'] = {k: round(float(v), 1) for k, v in (_resources(econ) or {}).items() if not _is_research_buffer(k)}
    except Exception:  # noqa: BLE001
        out['stockpile'] = {}
    q = Counter()
    for it in (((s._section('construction').get('item_mgr') or {}).get('items') or {}).values() if g('queue') else ()):
        if not isinstance(it, dict) or str(it.get('paying_country')) not in (me, 'None') and it.get('paying_country') is not None:
            continue
        for k, v in it.items():
            if k.startswith('buildable_') and isinstance(v, dict):
                what = next((str(v[x]) for x in ('building', 'district', 'zone', 'starbase_module', 'starbase_building', 'army',
                                                 'army_type', 'ship_design', 'design', 'deposit', 'level') if v.get(x) is not None), '')
                where = next((str(v[x]) for x in ('planet', 'starbase', 'colony') if v.get(x) is not None), '')
                q[f'{k}:{what}@{where}'] += 1
    if g('queue'):
        out['queue'] = dict(q)
    if g('queue_order'):
        # build order of our planets' queues: all that queue_move changes (the 'queue' counter cannot see a reorder)
        _queues = ((s._section('construction').get('queue_mgr') or {}).get('queues') or {})
        out['queue_order'] = {}
        for _pl in ((s._section('planets') or {}).get('planet') or {}).values():
            if not isinstance(_pl, dict) or str(_pl.get('owner')) != me or _pl.get('build_queue') is None:
                continue
            _q = _queues.get(str(_pl['build_queue']))
            _ids = _as_list_any(_q.get('items')) if isinstance(_q, dict) else []
            if _ids:
                out['queue_order'][str(_pl['build_queue'])] = ' > '.join(str(i) for i in _ids)
    if g('starbases'):
        # starbase levels + capacity (downgrade_starbase executes on a later day; the level change shows in the next dump)
        sm = (s._section('starbase_mgr') or {}).get('starbases') or {}
        go = s._section('galactic_object') or {}
        lv = {}
        for sysid in s.owned_system_ids():
            for sb in _as_list_any((go.get(sysid) or {}).get('starbases')):
                e = sm.get(str(sb))
                if isinstance(e, dict):
                    lv[str(sb)] = e.get('level')
        out['starbases'] = lv
        out['starbase_capacity'] = f"{c.get('starbase_capacity_used')}/{c.get('starbase_capacity')}"
    fl = {}
    fsec = (s._section('fleet') or {}) if g('fleets') else {}
    for f in (s.fleets_of(me, include_stations=False, _skip_fog=True) if g('fleets') else ()):
        raw = fsec.get(str(f['fleet_id'])) or {}
        stance = raw.get('fleet_stance') or 'passive'  # 存档省略默认值
        # 排队的后续指令在 fleet.order（按住 Shift 追加的），当前指令里看不到；order_id 每下一单 +1（2026-12-01 大臣报追加建站被误判未确认）
        queued = sum(len(_as_list_any(v)) for v in (raw.get('order') or {}).values()) if isinstance(raw.get('order'), dict) else 0
        fl[str(f['fleet_id'])] = (f"{f.get('order')}/{f.get('sub_order')}->{f.get('heading_to')} [{stance}] "
                                  f"queued={queued} order_id={raw.get('order_id')}")
    if g('fleets'):
        out['fleets'] = fl
    if g('leaders'):
        out['leaders'] = {}
    for lid, l in ((s._section('leaders') or {}) if g('leaders') else {}).items():
        if isinstance(l, dict) and str(l.get('country')) == me:
            loc = l.get('location') if isinstance(l.get('location'), dict) else {}
            out['leaders'][str(lid)] = f"{loc.get('assignment') or loc.get('type')}:{loc.get('id')}"
            # a council seat lives in its own field; without it assign_council changed nothing the comparison could see
            cl = l.get('council_location')
            if isinstance(cl, dict) and cl.get('type'):
                out['leaders'][str(lid)] += f"|council:{cl.get('id')}"
    if g('resolutions'):
        # our stance on every resolution on the floor or in the queue: all that a vote, a stance or a proposal changes
        gc, res = s._section('galactic_community') or {}, s._section('resolution') or {}
        out['resolutions'] = {}
        for rid in _as_list_any(gc.get('voting')) + _as_list_any(gc.get('proposed')):
            r = res.get(str(rid)) if isinstance(res.get(str(rid)), dict) else {}
            out['resolutions'][f"{rid} {r.get('type')}"] = next(
                (stance for field, stance in (('supporters', 'support'), ('opponents', 'oppose'), ('abstain', 'abstain'))
                 if me in [str(x) for x in _as_list_any(r.get(field))]), 'no stance')
    out['edicts'] = sorted(str(e.get('edict')) for e in _as_list_any(c.get('edicts')) if isinstance(e, dict))
    out['policies'] = {str(p.get('policy')): str(p.get('selected')) for p in _as_list_any(c.get('active_policies')) if isinstance(p, dict)}
    out['traditions'] = sorted(_as_list_any(c.get('traditions')))
    out['perks'] = sorted(_as_list_any(c.get('ascension_perks')))
    out['research_queue'] = {k: str(v) for k, v in (c.get('tech_status') or {}).items() if str(k).endswith('_queue')}
    out['operations'] = [] if not g('operations') else sorted(f"{k}:{v.get('type')}" for k, v in ((s._section('espionage_operations') or {}).get('operations') or {}).items()
                               if isinstance(v, dict) and str(v.get('spy_network')) in
                               {str(n) for n, x in (s._section('spy_networks') or {}).items() if isinstance(x, dict) and str(x.get('owner')) == me})
    out['situations'] = {} if not g('situations') else {str(k): str(v.get('approach')) for k, v in ((s._section('situations') or {}).get('situations') or {}).items()
                         if isinstance(v, dict) and str(v.get('country')) == me}
    rights = ((c.get('modules') or {}).get('standard_species_rights_module') or {})
    out['citizenship'] = {str(e.get('species_index')): str(e.get('citizenship')) for e in
                          [rights.get('primary'), rights.get('built_species'), rights.get('default')] + _as_list_any(rights.get('species_rights'))
                          if isinstance(e, dict)}
    from .gamestate import RELATION_FLAGS
    pacts = {}
    for r in (s._relations(me) if g('pacts') else ()):
        # 'hostile' changes on its own (first contact, wars of others): not a result of one of our orders
        keys = sorted(k for k in RELATION_FLAGS if k != 'hostile' and r.get(k) not in (None, 'no'))
        if keys:
            pacts[str(r.get('country'))] = ','.join(keys)
    out['pacts'] = pacts
    out['wars'] = {}
    for wid, w in ((s._section('war') or {}) if g('wars') else {}).items():
        if not isinstance(w, dict):
            continue
        att = [str(x.get('country')) for x in _as_list_any(w.get('attackers')) if isinstance(x, dict)]
        dfn = [str(x.get('country')) for x in _as_list_any(w.get('defenders')) if isinstance(x, dict)]
        if me in att or me in dfn:
            out['wars'][str(wid)] = f"att={w.get('attacker_war_goal')} def={w.get('defender_war_goal')}"
    out['claims'] = [] if not g('claims') else sorted(str(sid) for sid, go in (s._section('galactic_object') or {}).items()
                                                       if isinstance(go, dict) and any(isinstance(x, dict) and str(x.get('owner')) == me
                                                                                       for x in _as_list_any(go.get('claims'))))
    out['megastructures'] = sorted(str(x) for x in _as_list_any(c.get('owned_megastructures')))
    # 人口组规模（迁移 / 人口控制核对用；只在月结算时自然变化）
    _pg = (s._section('pop_groups') or {}) if g('pops') else {}
    out['pops'] = {}
    _cols = (s._section('colony') or {}) if g('pops') else {}
    _P = ((s._section('planets') or {}).get('planet') or {}) if g('pops') else {}
    for _p in _P.values():
        if not isinstance(_p, dict) or str(_p.get('owner')) != me or _p.get('colony') is None:
            continue
        for _gid in _as_list_any((_cols.get(str(_p['colony'])) or {}).get('pop_groups')):
            _g = _pg.get(str(_gid)) or {}
            if _g.get('size') is not None:
                out['pops'][str(_gid)] = str(round(float(_g.get('size') or 0)))
    if g('colony_settings'):
        # what the planet view sets per colony: designation, automation switch and its ticks (minister, campaign 9, 2265:
        # set_designation worked and came back confirmed: false)
        _cs = s._section('colony') or {}
        out['colony_settings'] = {}
        for _pid, _p in ((s._section('planets') or {}).get('planet') or {}).items():
            if not isinstance(_p, dict) or str(_p.get('owner')) != me or _p.get('colony') is None:
                continue
            _col = _cs.get(str(_p['colony'])) or {}
            _auto = _col.get('automation') if isinstance(_col.get('automation'), dict) else {}
            out['colony_settings'][f'planet {_pid}'] = (
                f"designation={_col.get('final_designation')} "
                f"automation={','.join(sorted(str(x) for x in _as_list_any(_auto.get('settings'))))}")
    # 舰队模板（大臣 2211 报：加船后 confirmed=false，模板不在对比范围里）
    out['fleet_templates'] = {}
    for _tid in ([str(x) for x in _as_list_any((c.get('fleet_template_manager') or {}).get('fleet_template'))] if g('fleet_templates') else []):
        _t = (s._section('fleet_template') or {}).get(_tid) or {}
        out['fleet_templates'][_tid] = ','.join(
            f"{((e.get('ship_design_implementation') or {}).get('design'))}"
            f"{'' if str((e.get('ship_design_implementation') or {}).get('upgrade')) in ('4294967295', 'None') else '>' + str((e.get('ship_design_implementation') or {}).get('upgrade'))}"
            f"x{e.get('count')}"
            for e in _as_list_any(_t.get('fleet_template_design')) if isinstance(e, dict))
    # 岗位上限（set_job_limit 核对用）：我方殖民地每个有上限的岗位 → workforce_limit / max_workforce
    _mycols = {str(p.get('colony')) for p in (((s._section('planets') or {}).get('planet') or {}) if g('job_limits') else {}).values()
               if isinstance(p, dict) and str(p.get('owner')) == me and p.get('colony') is not None}
    out['job_limits'] = {} if not g('job_limits') else {str(jid): f"{j.get('workforce_limit')}/{j.get('max_workforce')}"
                         for jid, j in (s._section('pop_jobs') or {}).items()
                         if isinstance(j, dict) and str(j.get('planet')) in _mycols and str(j.get('max_workforce')) not in ('-1', 'None')}
    out['monthly_trades'] = [] if not g('monthly_trades') else sorted(
        f"{(t.get('trade_data') or {}).get('trade_type')}:{(t.get('trade_data') or {}).get('resource')}:{t.get('amount')}@{t.get('price')}#{t.get('id')}"
        for t in _as_list_any((s._section('market') or {}).get('monthly_trades'))
        if isinstance(t, dict) and str((t.get('trade_data') or {}).get('country')) == me)
    cols = (s._section('colony') or {}) if g('ascension') else {}
    out['ascension'] = {} if not g('ascension') else {str(pid): str((cols.get(str(p.get('colony'))) or {}).get('ascension_tier'))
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


def _write_marker():
    from . import config
    return config.SAVE_DIR / 'mcp_last_write.marker'


def _mark_write(age_dump: bool = True) -> None:
    """Record that a write was made. `age_dump` (2026-12-18): also set the state dump's mtime an hour back. A write made while
    the game runs skips the before/after comparison, so nothing re-exports, and server._snapshot(max_age) would keep
    serving the pre-order dump for up to 30 s - to this process and to any other (tick.py runs its own MCP server) - and
    a tick called an envoy idle right after assign_envoy. An old mtime makes every reader export again. The paused path
    passes False: it exports a fresh dump itself right after the write. _before_snapshot reuses a dump only when the
    marker is older than it (wm < dm), which an aged dump never satisfies."""
    try:
        p = _write_marker()
        p.write_text('', encoding='utf-8')
    except OSError:
        pass
    if age_dump:
        _age_dump()


def _age_dump() -> None:
    import os
    import time
    try:
        from . import config
        t = time.time() - 3600
        os.utime(config.SAVE_DIR / f'dump_{config.DUMP_SUFFIX}.sav.txt', (t, t))
    except OSError:
        pass


def _game_date_key(d) -> tuple:
    """'2466.2.30' (game.log) and '2466.02.30' (save) compare equal."""
    try:
        return tuple(int(x) for x in str(d).split('.'))
    except ValueError:
        return (str(d),)


def _before_snapshot(ctx):
    """(snapshot to compare a write against or None, game_running).
    - Running game (pause state read through the pipe, ~10 ms): no comparison - the save changes on its own (2465: a no-op
      stance change came back "confirmed") and two exports cost ~5 s.
    - Paused: reuse the current dump when no write was recorded after it (mcp_last_write.marker) and the game date still
      equals the dump date (one ~0.8 s probe); otherwise export a fresh one."""
    import os
    from . import actions_events, config
    try:
        paused = actions_events._is_paused(ctx.pipe())
    except Exception:  # noqa: BLE001
        paused = None
    if paused is False:
        return None, True
    dump = config.SAVE_DIR / f'dump_{config.DUMP_SUFFIX}.sav.txt'
    try:
        cur = ctx.snapshot(None)
        dm = os.stat(dump).st_mtime
        try:
            wm = os.stat(_write_marker()).st_mtime
        except OSError:
            wm = 0.0
        if cur is not None and wm < dm:
            live = ctx.console.exec_lines(['effect log = "mcp_before_probe"']).game_date
            if _game_date_key(live) == _game_date_key(cur.date):
                return cur, False
    except Exception:  # noqa: BLE001
        pass
    return ctx.snapshot(0), False


def _queued_orders_starved(before, after, snap) -> list:
    """Texts for the resources this write action spent that the constructors' queued orders can no longer pay from the
    stock. Campaign 9, 2213.12: 275 alloys went into starbase_build with an outpost queued; the game dropped the outpost
    when its turn came and the only warning arrived on the next prompt, after the clock was running again."""
    try:
        b, a = (before or {}).get('stockpile') or {}, (after or {}).get('stockpile') or {}
        spent = {r for r, v in a.items() if r in b and v < b[r] - 0.05}
        if not spent or snap is None:
            return []
        from . import actions_alerts
        return [f"this action spent {w['resource']}: {w['text']}"
                for w in actions_alerts.queued_build_shortfalls(snap) if w['resource'] in spent]
    except Exception:  # noqa: BLE001 - a note on a finished action; never fail the action on it
        return []


def _queued_order_ids(snap, fleet_id) -> set:
    """order_id of every order in the fleet's queue (save: fleet.order, one key per order kind)."""
    q = ((snap._section('fleet') or {}).get(str(fleet_id)) or {}).get('order')
    nodes = [n for v in q.values() for n in (v if isinstance(v, list) else [v])] if isinstance(q, dict) else []
    return {str(n['order_id']) for n in nodes if isinstance(n, dict) and n.get('order_id') is not None}


def _append_lost_orders(before_ids, after_snap, fleet_id) -> str | None:
    """Warning when an order given with append=true removed queued ones. Only for a paused game, where no order can finish in
    between. Minister 2256: survey_system append replaced the whole queue and came back ok + confirmed."""
    gone = set(before_ids or ()) - _queued_order_ids(after_snap, fleet_id) if before_ids else None
    return (f'append was asked for, but {len(gone)} order(s) that were queued on fleet {fleet_id} are gone: the queue was '
            'replaced. Re-issue them and report this to the tool maker') if gone else None


_POST_CHECKS = {'move': ('actions_fleets', 'move_post_check'), 'refit_cancel': ('actions_war', 'refit_cancel_post_check'),
                'claim_spent': ('actions_war', 'claim_spent_post_check'),
                'market_cap': ('actions_market', 'market_cap_post_check'),
                'colonize_fleet': ('actions_expansion', 'colonize_fleet_post_check'),
                'recruit': ('actions_leaders', 'recruit_post_check')}


POST_CHECK_WAIT_S = 0.5  # pause between the read-backs of a check that asked for a fresher save (READ_AGAIN)
POST_CHECK_TRIES = 5
READ_AGAIN = '_read_again'


def _apply_post_check(ctx, res, snap=None) -> bool:
    """Run the action's own read-back (res['post_check'] = {'check': <_POST_CHECKS key>, **args}) on the after-snapshot (a fresh
    export when none is given) and merge its result into res. True when it reports the order as dropped (key ending in
    '_dropped_warning'); a first miss is read again after 0.5 s (the command runs on the next frame). A check that returns
    READ_AGAIN is still missing something the game writes a moment later: it is read again up to POST_CHECK_TRIES times, then
    called once more with final=True to say what is missing."""
    spec = res.pop('post_check', None) if isinstance(res, dict) else None
    if not isinstance(spec, dict) or spec.get('check') not in _POST_CHECKS:
        return False
    import importlib
    import time
    mod, fname = _POST_CHECKS[spec['check']]
    check = getattr(importlib.import_module(f'{__package__}.{mod}'), fname)
    args = {k: v for k, v in spec.items() if k != 'check'}
    try:
        snap = snap if snap is not None else ctx.snapshot(0)
        r = check(snap, **args)
        if any(k.endswith('_dropped_warning') for k in r):
            time.sleep(0.5)
            snap = ctx.snapshot(0)
            r = check(snap, **args)
        tries = 1
        while r.get(READ_AGAIN) and tries < POST_CHECK_TRIES:
            time.sleep(POST_CHECK_WAIT_S)
            snap = ctx.snapshot(0)
            r = check(snap, **args)
            tries += 1
        if r.get(READ_AGAIN):
            r = check(snap, final=True, **args)
        r.pop(READ_AGAIN, None)
    except Exception as e:  # noqa: BLE001 - an extra check, never fail the order on it
        res['post_check_error'] = f'{type(e).__name__}: {e}'
        return False
    res.update(r)
    dropped = any(k.endswith('_dropped_warning') for k in r)
    if dropped:
        res['confirmed'] = False
    return dropped


def _nothing_sent(res) -> bool:
    """An action that decided to send no command at all (hunt_monsters with every target already hunted, minister 2260.10)
    sets no_command_sent: no save comparison, no 'confirmed', no 'game took it but nothing changed' warning."""
    if not (isinstance(res, dict) and res.pop('no_command_sent', False)):
        return False
    res.pop('post_check', None)
    res.pop('unconfirmed_hint', None)
    res['confirmed'] = None
    res.setdefault('note', 'no command was sent')
    return True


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
            if _nothing_sent(res):
                return res
            if isinstance(res, dict) and 'confirmed' not in res:  # an action that read back its own result set 'confirmed'
                res.setdefault('note', 'nothing to do: no before/after save comparison')
            return res
        groups = _FACT_GROUPS_BY_ACTION.get(name)
        try:
            bsnap, running = _before_snapshot(ctx)
        except Exception:  # noqa: BLE001
            bsnap, running = None, False
        if running:
            # A running game changes fleets / stockpiles on its own: the comparison is noise (a no-op stance change came back
            # "confirmed", 2465) and costs two exports. Skip it and say so.
            res = fn(ctx, *args, **kwargs)
            _mark_write()  # ages the dump: see there
            if _nothing_sent(res):
                return res
            if isinstance(res, dict) and res.get('unconfirmed_hint'):
                res['context'] = res.pop('unconfirmed_hint')  # no comparison to explain: state it as context
            if isinstance(res, dict) and 'post_check' in res:
                if not _apply_post_check(ctx, res):
                    res['read_back_confirmed'] = res.get('read_back_confirmed') or 'the game holds the order (read back from a fresh save)'
            if isinstance(res, dict) and not any(str(k).endswith('_dropped_warning') for k in res):
                read_back = res.pop('read_back_confirmed', None)
                if read_back:
                    res['confirmed'] = True
                    res['note'] = str(read_back)
                res.setdefault('note', 'not verified against the save: the game is running (pause to get a before/after check)')
            return res
        try:
            before = _facts(bsnap, groups) if bsnap is not None else None
        except Exception:  # noqa: BLE001
            before = None
        queue_before = None
        if kwargs.get('append') and kwargs.get('fleet_id') is not None and bsnap is not None:
            try:
                queue_before = _queued_order_ids(bsnap, kwargs['fleet_id'])
            except Exception:  # noqa: BLE001 - an extra check, never fail the order on it
                queue_before = None
        _mark_write(age_dump=False)    # the result below is compared with a fresh export
        res = fn(ctx, *args, **kwargs)
        if _nothing_sent(res):
            return res
        if not isinstance(res, dict) or before is None:
            _age_dump()          # no comparison export follows: the next read must not reuse the pre-order dump
            _apply_post_check(ctx, res)
            return res
        if _nothing_sent(res):
            return res
        if res.get('refused_by_tool'):
            res.pop('post_check', None)
            # The tool refused before sending any command (2423.07: outpost next to a fallen empire); comparing saves of a
            # running game would only show the game ticking and flag a false "it probably succeeded"
            return res
        import time
        changes, asnap, after = [], None, None
        for i in range(2):  # 命令在下一帧执行；【已验证 2026-12-01】暂停时也执行（舰队姿态改了、日期没动）
            if i:
                time.sleep(0.5)
            try:
                asnap = ctx.snapshot(0)
                after = _facts(asnap, groups)
                changes = _diff_facts(before, after)
            except Exception as e:  # noqa: BLE001
                changes = [f'(对比失败：{type(e).__name__}: {e})']
                break
            if changes:
                break
        res['changes'] = changes
        starved = _queued_orders_starved(before, after, asnap)
        if starved:
            res['queued_orders_warning'] = starved
        if queue_before and asnap is not None:
            lost = _append_lost_orders(queue_before, asnap, kwargs['fleet_id'])
            if lost:
                res['queue_replaced_warning'] = lost
        res['confirmed'] = bool(changes)
        hint = res.pop('unconfirmed_hint', None)  # the action's own guess why nothing changed (attack_fleet, 2364.05)
        if _apply_post_check(ctx, res, asnap):
            return res  # the order is gone: no "already in state" / read-back shortcut may confirm it
        read_back = res.pop('read_back_confirmed', None)
        if not changes and read_back:
            # The action read its own effect back from the game (answer_proposal: the row left the pending table)
            res['confirmed'] = True
            res['note'] = str(read_back)
            return res
        already = res.pop('already_in_state', False)
        if not changes and already:
            res['confirmed'] = True
            res['note'] = '本来就是这个状态，存档没有变化是正常的'
            return res
        ok = res.get('ok')
        if ok is None and isinstance(res.get('results'), list):
            ok = all(bool(r.get('ok')) for r in res['results'] if isinstance(r, dict))
        if ok and not changes and hint:
            res['warning'] = f'the game took the order but the save shows no change: {hint}'
        elif ok and not changes:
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


def _no_design_error(ship_size, designs) -> ValueError:
    """No own design of ship_size: name the sizes there are (minister 2202.09 asked for 'colony'; the size is 'colonizer')."""
    have = sorted({str(sz) for _, sz in designs if sz})
    return ValueError(f'本国没有 {ship_size} 的设计 (no design of ship size {ship_size!r}; own sizes: {", ".join(have) or "none"})')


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


def fleet_system_id(f) -> str | None:
    """The system a fleet is in, None while it is in no system (between two systems or missing in action: the save writes
    origin 4294967295). Use this for a visible set: that id is shared by every fleet in no system anywhere, so one of our
    fleets in hyperspace once made all of them "visible" (2305.06, nearby_fleets and fleet_positions)."""
    at = str((((f or {}).get('movement_manager') or {}).get('coordinate') or {}).get('origin'))
    return None if at in ('4294967295', 'None') else at


def _visible_systems(s, sensor_jumps: int) -> dict:
    """近似视野：我方星系（0）+ sensor_jumps 跳以内（跳数）+ 我方舰队所在星系（'fleet'）。
    我方星系 = owned_system_ids + systems we control now (an occupied enemy starbase gives its holder sensor range; minister
    2459: Werewolf at Almach, 1 jump from Navi which we hold but the save still lists under its de-jure owner, was not seen)."""
    go = s._section('galactic_object')
    owned = set(s.owned_system_ids()) | our_held_systems(s)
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
    from .clausewitz import parse_script
    out: list[str] = []
    for f in sorted((config.GAME_DIR / 'common' / folder).glob('*.txt')):
        try:
            d = parse_script(f.read_bytes())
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


def _system_controller(s, sid) -> str | None:
    """Controller of a system = controller of its first body (the star); None if unknown. Occupation shows here: in wartime
    the save's owned_fleets keeps the de-jure owner of an occupied starbase (minister 2394.06: Saphiban occupied by the Othari
    still read as ours; verified 2394.07.02 against list_fleets_live, whose owner is the controller)."""
    g = (s._section('galactic_object') or {}).get(str(sid)) or {}
    pl = _as_list_any(g.get('planet'))
    if not pl:
        return None
    star = ((s._section('planets') or {}).get('planet') or {}).get(str(pl[0])) or {}
    c = star.get('controller')
    return str(c) if c is not None else None


def _system_controllers(s) -> dict:
    """System -> country that holds it now: the star's controller where the save has one, else the starbase owner
    (_system_owners). Use this for 'whose system is it' in war / route / starbase checks; _system_owners is the de-jure owner.
    Cached on the snapshot."""
    cached = getattr(s, '_sys_controller_cache', None)
    if cached is not None:
        return cached
    out = dict(_system_owners(s))
    for sid in list(out):
        c = _system_controller(s, sid)
        if c is not None:
            out[sid] = c
    try:
        s._sys_controller_cache = out
    except AttributeError:
        pass
    return out


def our_held_systems(s) -> set:
    """Systems we hold now but may not own de jure: star controlled by us (occupied starbase), or any planet in it controlled
    by us (an invaded colony under a hostile starbase). Our own owned systems are not included unless they match too."""
    me = str(s.player_country_id())
    out = {str(k) for k, v in _system_controllers(s).items() if str(v) == me}
    for p in ((s._section('planets') or {}).get('planet') or {}).values():
        if isinstance(p, dict) and str(p.get('controller')) == me and str(p.get('owner')) != me:
            sid = (p.get('coordinate') or {}).get('origin')
            if sid is not None:
                out.add(str(sid))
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
