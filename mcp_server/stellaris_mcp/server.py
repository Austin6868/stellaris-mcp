"""Stellaris MCP 服务器。

运行：python -m stellaris_mcp.server   （stdio 传输，给 Claude Code / Claude Desktop 用）
"""
from __future__ import annotations

import functools
import json
import time
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import create_model, model_validator

from . import actions_registry, config, docs
from .console import ConsoleError, GameConsole, dump_path
from .gamestate import FogError, Snapshot
from .pipe import BridgeError, PipeClient

INSTRUCTIONS = """你连接的是一局正在运行的《群星》（Stellaris）单机游戏，你是皇帝（用户）的大臣。
- 读状态：get_empire_summary / list_countries / list_planets / get_planet / list_fleets / get_research /
  get_events / get_diplomacy / query_gamestate。这些工具读的是 gamestate 快照
  （结果里有 snapshot_date / snapshot_age_s，汇报时说明数据是哪天的）。
  带 _internal 后缀的人口类数字是游戏内部数值，不要直接当成界面上的人口数汇报。
- 写操作：exec_effect（效果脚本，作用于玩家当前操控的国家）、exec_console（原始控制台命令）、pause / unpause。
  执行前先跟皇帝确认；执行后看返回的 errors，有错就如实汇报。
- 写效果脚本前先用 search_script_docs / get_script_doc 查游戏自带文档确认名字和用法（1143 个效果、1171 个触发器），不要凭记忆。
- eval_text 可以用本地化命令轻量读取，例如 "[Root.GetName]"，不需要导出整份快照。
- 玩家指令（和皇帝在界面上点按钮完全一样，正常扣资源、走游戏自己的合法性检查）：
  set_research（从 get_research 的 options 里选）、build_outpost（目标用 list_outpost_targets 查）、
  automate_science_ship（科学船自动探索）。list_fleets 的 order / sub_order 显示每支舰队正在执行的指令。
  优先用这些，而不是用 exec_effect 里不扣资源的"作弊"效果（create_starbase、set_surveyed、finish_research 之类）。
- 扩展操作：list_actions 列出、run_action 执行。新能力会先加在这里（不需要重连），遇到上面没有的需求先看 list_actions。
- 限制：所有写操作只作用于玩家当前国家（country_id 还不支持）。
""" + (
    """- 【战争迷雾】开启：你只能知道玩家帝国按游戏规则能知道的事。未接触的国家不存在于你的认知里；
  已接触的他国只有外交界面级信息（实力只给相对档位）；他国星球/舰队/内政查询会被拒绝（FogError）。
  被拒绝时如实告诉皇帝"此事尚不可知"，不要换别的工具或控制台命令去绕过迷雾。
""" if config.FOG else """- 【战争迷雾】关闭（调试模式）：能看到全银河信息。
""") + (
    """- 当前是【手动触发】模式：任何会碰游戏的工具（写操作、eval_text、refresh_state）调用前，
  先用一句话请皇帝"去游戏里按 F9"，工具会一直等到皇帝按下（最多约 2 分钟）。
  写操作会顺带刷新快照，所以之后的读取一般不用再按。读工具默认直接用现有快照，不会要求按键。
""" if config.TRIGGER == 'manual' else
    """- 当前是【管道】模式：命令经注入的 DLL 在游戏主线程直接执行，不需要皇帝按键，也不会抢焦点。
  写操作返回的 outputs 是每条命令的控制台结果文本。每条 effect / trigger 控制台命令占用游戏主线程约 0.3 秒（暂停与否都一样），game_paused 之类不到 1 毫秒；每批另加一条回执 effect。
""" if config.TRIGGER == 'pipe' else
    """- 当前是【键盘】模式：执行时游戏窗口会短暂闪一下，属正常现象。
""")

mcp = MCPServer(name='stellaris', instructions=INSTRUCTIONS)
console = GameConsole()
MANUAL = config.TRIGGER == 'manual'

_snap: Snapshot | None = None
_snap_mtime: int | None = None


def _dump_mtime() -> int | None:
    try:
        return dump_path().stat().st_mtime_ns
    except FileNotFoundError:
        return None


def _snapshot(max_age_s: float | None) -> Snapshot:
    """取快照。dump 文件被任何一次导出（包括写操作顺带的导出）更新后，自动重新加载。
    max_age_s=None：有现成的就用，不主动导出（manual 模式读工具的默认行为）。
    max_age_s=数字：文件比这更旧就重新导出（manual 模式下会等皇帝按键）。"""
    global _snap, _snap_mtime
    mtime = _dump_mtime()
    too_old = (mtime is None or max_age_s is not None and time.time() - mtime / 1e9 > max_age_s)
    if too_old:
        console.dump_gamestate()
        mtime = _dump_mtime()
    if _snap is None or mtime != _snap_mtime:
        _snap, _snap_mtime = Snapshot(dump_path(), fog=config.FOG), mtime
    return _snap


def _default_age(max_age_s: float | None) -> float | None:
    if max_age_s is not None and max_age_s >= 0:
        return max_age_s
    return None if MANUAL else 30.0


def _meta(s: Snapshot) -> dict:
    age = time.time() - (_snap_mtime or 0) / 1e9
    return {'snapshot_date': s.date, 'snapshot_age_s': round(age, 1)}


# ---------------- 热加载 + 工具列表刷新 ----------------
# 1) 热加载：每次调用工具前检查本包各模块的修改时间，变了就按依赖顺序 importlib.reload，并更新本模块引用的名字。
#    这样修 bug / 改逻辑不用重连 MCP。server.py 自身（工具注册）不能热加载——新增 / 删改工具仍需重连。
# 2) 工具列表刷新：【已验证】桌面应用自动重启了服务器进程，但客户端仍缓存旧工具清单（11 个）。
#    所以每个服务器进程第一次被调用时，主动发一次 notifications/tools/list_changed，让客户端重新拉取。
_RELOAD_ORDER = ['config', 'clausewitz', 'building_defs', 'localisation', 'keyboard', 'game_ui', 'game_speed', 'pipe', 'save_guard', 'console', 'events_db', 'gamestate',
                 'docs', 'watchlist', 'actions_registry']
_PKG_DIR = Path(__file__).resolve().parent
_mtimes: dict[str, float] = {}
_tools_announced = False


def _scan_mtimes() -> dict[str, float]:
    out = {}
    for name in _RELOAD_ORDER:
        try:
            out[name] = (_PKG_DIR / f'{name}.py').stat().st_mtime
        except OSError:
            pass
    # actions_core / actions_<domain>: not in _RELOAD_ORDER, the actions_registry facade reloads them all in order
    for p in _PKG_DIR.glob('actions_*.py'):  # includes the facade itself (already listed; same value)
        try:
            out[p.stem] = p.stat().st_mtime
        except OSError:
            pass
    return out


# 基准取在导入时：原来取在第一次调用时，进程启动后、第一次调用前改的模块不会被重载（2026-12-01 实测：新加的操作"没有"）。
_mtimes = _scan_mtimes()


def _maybe_reload() -> None:
    global _mtimes, console, _snap, _snap_mtime
    cur = _scan_mtimes()
    if not _mtimes:
        _mtimes = cur
        return
    if cur == _mtimes:
        return
    # Compile every changed module first: a file caught half-edited (2026-12-04, twice: a patch broke actions_alerts.py /
    # actions_economy.py for a minute) must not be reloaded. Keep the loaded code and retry on the next call.
    for name, mt in cur.items():
        if _mtimes.get(name) != mt:
            try:
                path = _PKG_DIR / f'{name}.py'
                compile(path.read_text(encoding='utf-8'), str(path), 'exec')
            except (SyntaxError, OSError, UnicodeDecodeError) as e:
                import sys as _err
                print(f'hot reload skipped: {name}.py does not compile ({e}); keeping the loaded code', file=_err.stderr)
                return
    import importlib
    import sys as _sys
    pkg = __package__
    for name in _RELOAD_ORDER:
        mod = _sys.modules.get(f'{pkg}.{name}')
        if mod is not None:
            importlib.reload(mod)
    g = globals()
    from . import actions_registry as _ar, config as _config, console as _console, docs as _docs, gamestate as _gamestate
    from . import pipe as _pipe
    g.update(config=_config, docs=_docs, ConsoleError=_console.ConsoleError, GameConsole=_console.GameConsole,
             dump_path=_console.dump_path, FogError=_gamestate.FogError, Snapshot=_gamestate.Snapshot,
             BridgeError=_pipe.BridgeError, PipeClient=_pipe.PipeClient, actions_registry=_ar)
    console = _console.GameConsole()
    _snap, _snap_mtime = None, None
    _mtimes = cur


def _guard(fn):
    """统一入口：热加载 → （首次）通知客户端刷新工具列表 → 在线程里跑同步的工具函数 → 统一处理预期内的失败。
    失败处理（mcp 2.x 会把普通异常的文字藏起来，只给模型一句 "Error executing tool"）：
    - 战争迷雾拒绝 → 正常返回 {"denied": true, "reason": ...}；
    - 管道 / 控制台 / 参数 / 找不到对象 → ToolError，原文透传给模型；
    - 其他异常 → 原样抛出（真正的 bug，只记在服务器日志里）。"""
    import inspect

    import anyio
    from mcp.server.mcpserver import Context

    def run_sync(*args, **kwargs):
        _maybe_reload()
        try:
            return fn(*args, **kwargs)
        except globals()['FogError'] as e:
            denied = {'denied': True, 'reason': str(e)}
            return json.dumps(denied, ensure_ascii=False) if fn.__annotations__.get('return') == 'str' else denied
        except (globals()['ConsoleError'], globals()['BridgeError'], ValueError, KeyError, OSError) as e:
            msg = e.args[0] if isinstance(e, KeyError) and e.args else str(e)
            raise ToolError(f'{type(e).__name__}: {msg}') from e

    @functools.wraps(fn)
    async def wrapper(*args, mcp_ctx: Context, **kwargs):
        global _tools_announced
        if not _tools_announced:
            _tools_announced = True
            try:
                await mcp_ctx.session.send_tool_list_changed()
            except Exception:  # 通知失败不影响本次调用
                pass
        return await anyio.to_thread.run_sync(functools.partial(run_sync, *args, **kwargs))

    # 让 SDK 看到"原参数 + 一个 Context 参数"（Context 参数由 SDK 注入，不出现在工具的参数 schema 里）
    sig = inspect.signature(fn, eval_str=True)
    params = list(sig.parameters.values()) + [
        inspect.Parameter('mcp_ctx', inspect.Parameter.KEYWORD_ONLY, annotation=Context)]
    wrapper.__signature__ = sig.replace(parameters=params)
    wrapper.__annotations__ = {**{k: v.annotation for k, v in sig.parameters.items()}, 'mcp_ctx': Context,
                               'return': sig.return_annotation}
    del wrapper.__wrapped__  # 否则 inspect.signature 会穿透到原函数，看不到 ctx 参数
    return wrapper


# ---------------- 底层：写 ----------------

@mcp.tool()
@_guard
def exec_console(lines: list[str]) -> dict:
    """在游戏控制台里按顺序执行若干条原始命令（同一帧内执行完）。参数是列表：{"lines": ["game_paused true"]}
    （不是 line / command；公平模式下只放行 game_paused / speed / help / debug_dumpgamestate / 纯 effect log）。
    返回 ok / game_date / errors（error.log 新增行）/ logs（log 效果的输出）。
    控制台本身的文字回显（如 trigger 的结果）M0 拿不到。play / observe 必须单独一次调用。"""
    is_switch = bool(lines) and lines[0].split()[:1] and lines[0].split()[0].lower() in ('play', 'observe')
    return console.exec_lines(lines, refresh_snapshot=MANUAL and not is_switch).as_dict()


@mcp.tool()
@_guard
def exec_effect(script: str) -> dict:
    """执行一段效果脚本（Clausewitz 语法），作用于玩家当前国家。
    例："add_resource = { energy = 100 }"。支持多行。errors 非空说明脚本有错（带行号）。"""
    return console.exec_effect(script, refresh_snapshot=MANUAL).as_dict()


@mcp.tool()
@_guard
def eval_text(text: str) -> dict:
    """用 `log` 效果求值本地化文本（作用域是玩家国家），结果在 logs 里。
    例："[Root.GetName]"。不能含双引号。"""
    return console.eval_text(text).as_dict()


@mcp.tool()
@_guard
def pause() -> dict:
    """暂停游戏。"""
    return console.set_paused(True, refresh_snapshot=MANUAL).as_dict()


@mcp.tool()
@_guard
def unpause() -> dict:
    """继续游戏。"""
    return console.set_paused(False).as_dict()


@mcp.tool()
@_guard
def refresh_state() -> dict:
    """立刻重新导出 gamestate 快照（manual 模式下需要皇帝按一次触发键）。"""
    s = _snapshot(max_age_s=0)
    return {**_meta(s), 'file': str(s.path), 'size_mb': round(Path(s.path).stat().st_size / 1e6, 1)}


# ---------------- 高层：读 ----------------

@mcp.tool()
@_guard
def get_empire_summary(country_id: str | int | None = None, max_age_s: float | None = None) -> dict:
    """帝国概况：政体、思潮、资源库存、月收支、实力、政策等。country_id 省略 = 玩家。"""
    s = _snapshot(_default_age(max_age_s))
    return {**_meta(s), **s.empire_summary(_sid(country_id))}


@mcp.tool()
@_guard
def list_countries(include_non_default: bool = False, max_age_s: float | None = None) -> dict:
    """银河里的国家列表（默认只列正常帝国，不含野怪/堕落帝国等特殊类型）。"""
    s = _snapshot(_default_age(max_age_s))
    return {**_meta(s), 'countries': s.list_countries(include_non_default)}


@mcp.tool()
@_guard
def list_planets(country_id: str | int | None = None, max_age_s: float | None = None) -> dict:
    """某国拥有的星球。country_id 省略 = 玩家。"""
    s = _snapshot(_default_age(max_age_s))
    cid, _ = s.country(_sid(country_id))
    return {**_meta(s), 'country_id': cid, 'planets': s.planets_of(cid)}


@mcp.tool()
@_guard
def list_fleets(country_id: str | int | None = None, include_stations: bool = False, max_age_s: float | None = None) -> dict:
    """某国的舰队（默认不含恒星基地、采矿站、研究站）。country_id 省略 = 玩家。"""
    s = _snapshot(_default_age(max_age_s))
    cid, _ = s.country(_sid(country_id))
    return {**_meta(s), 'country_id': cid, 'fleets': s.fleets_of(cid, include_stations)}


@mcp.tool()
@_guard
def query_gamestate(path: str = '', max_chars: int = 4000, max_age_s: float | None = None) -> str:
    """按点分路径下钻原始 gamestate，如 "country.0.budget.current_month.balance"。
    path 为空时列出顶层键。超长会被截断成键列表。"""
    return _snapshot(_default_age(max_age_s)).query(path, max_chars)


@mcp.tool()
@_guard
def get_planet(planet_id: str | int, max_age_s: float | None = None) -> dict:
    """我方一颗星球的内部情况：规划、总督、稳定度、犯罪、住房、区划、建筑、岗位、人口组、建造队列。
    planet_id 来自 list_planets。"""
    s = _snapshot(_default_age(max_age_s))
    return {**_meta(s), **s.planet_detail(_sid(planet_id))}


@mcp.tool()
@_guard
def get_research(max_age_s: float | None = None) -> dict:
    """科研：三个方向当前可选的科技（三选一）、积累的研究点、自动研究开关、已研究数量。"""
    s = _snapshot(_default_age(max_age_s))
    return {**_meta(s), **s.research()}


@mcp.tool()
@_guard
def get_events(max_age_s: float | None = None) -> dict:
    """我方的事件与通知消息（标题已本地化）。"""
    s = _snapshot(_default_age(max_age_s))
    return {**_meta(s), **s.events()}


@mcp.tool()
@_guard
def get_diplomacy(max_age_s: float | None = None) -> dict:
    """外交：与我方有接触记录的国家（信任、威胁、是否接壤、相对军力），以及涉及我方的战争 / 联邦 / 停战。"""
    s = _snapshot(_default_age(max_age_s))
    return {**_meta(s), **s.diplomacy()}


# ---------------- 脚本文档 ----------------

@mcp.tool()
@_guard
def search_script_docs(query: str, kind: str = 'all', scope: str | None = None, limit: int = 25) -> dict:
    """检索游戏自带的脚本文档（1143 个效果 effect、1171 个触发器 trigger、102 个作用域 scope）。
    query：空格分隔的关键词，须同时出现在名字或说明里，如 "fleet move"、"resource"。
    kind：all / effect / trigger / scope；scope：只看支持该作用域的条目，如 country、fleet、planet。
    写 exec_effect 之前先在这里确认名字和用法，不要凭记忆写脚本。"""
    return docs.search(query, kind, scope, max(1, min(limit, 100)))


@mcp.tool()
@_guard
def get_script_doc(name: str, kind: str = 'all') -> dict:
    """取某个效果 / 触发器 / 作用域的完整文档（用法示例 + 支持的作用域）。"""
    return docs.get(name, kind)


# ---------------- 玩家指令（命令层回放，需要管道模式 + M3.2 版 DLL） ----------------

def _sid(v: str | int | None) -> str | None:
    """Ids are strings in the snapshot; a caller may send a JSON number."""
    return None if v is None else str(v).strip()


def _player_cmd(op: str, **fields) -> dict:
    if config.TRIGGER != 'pipe':
        raise ToolError('玩家指令只在管道模式（STELLARIS_TRIGGER=pipe）下可用')
    r = PipeClient().request(op, **fields)
    if not r.get('ok'):
        raise ToolError(f"桥接没有执行：{r.get('error')}")
    return {'accepted': bool(r.get('game_ok')), 'message': r.get('output', '')}


@mcp.tool()
@_guard
def set_research(tech_key: str, allow_dangerous: bool = False) -> dict:
    """选一项研究（和在科技界面点选完全一样）。tech_key 必须是 get_research 返回的 options 里的 key，
    如 "tech_lasers_2"。accepted=false 表示游戏拒绝（不在当前选项里等）；领域正在研究别的项目时必被拒，
    换研究用 run_action switch_research。A dangerous tech (get_research dangerous: true) is refused by the tool unless
    allow_dangerous=true."""
    try:  # the guard lives in the hot-reloaded registry; if it is missing (older registry) the pick goes through as before
        refused = globals()['actions_registry'].dangerous_pick_refusal(tech_key, allow_dangerous)
    except Exception:  # noqa: BLE001
        refused = None
    if refused:
        return refused
    out = _player_cmd('research', tech=tech_key)
    if not out['accepted']:
        try:  # the hint is optional: whatever goes wrong here, the game's refusal still reaches the caller
            hint = globals()['actions_registry'].research_refusal_hint(_ActionCtx().snapshot(30).research(), tech_key)
        except Exception:  # noqa: BLE001
            hint = None
        if hint:
            out['hint'] = hint
    return out


@mcp.tool()
@_guard
def list_outpost_targets(max_jumps: int = 2, max_age_s: float | None = None) -> dict:
    """可以修前哨的候选星系：从我方星系沿超空间航道 max_jumps 跳以内、还没有恒星基地的星系。
    能否真的修（是否已勘测、是否被占、资源够不够）以 build_outpost 时游戏的检查为准。
    fully_surveyed takes the game's own survey check into account; survey_complete_per_game = its answer (null = could not ask)."""
    from .actions_expansion import settle_outpost_surveys
    s = _snapshot(_default_age(max_age_s))
    return {**_meta(s), 'targets': settle_outpost_surveys(_ActionCtx(), s, s.outpost_targets(max(1, min(int(max_jumps), 5))))}


@mcp.tool()
@_guard
def build_outpost(fleet_id: str | int, system_id: str | int, dry_run: bool = False) -> dict:
    """命令建造船去目标星系修前哨（和在界面上点"建恒星基地"再选星系完全一样，正常扣合金和影响力）。
    fleet_id 是建造船所在舰队（list_fleets 里 class=shipclass_constructor），system_id 来自 list_outpost_targets。
    dry_run=true 只让游戏校验（含能否到达），不下令。挨着会要求清边境的堕落帝国的星系一律拒绝（要修请用 run_action outpost 并带
    accept_fallen_empire_risk=true）。"""
    s = _snapshot(_default_age(None))
    fe = s.fallen_empire_border(str(system_id))
    if any(x['demands_clear_borders'] for x in fe) and not dry_run:
        raise ToolError(s.fallen_empire_text(str(system_id)) + ' - refused; run_action outpost {..., accept_fallen_empire_risk: true} to override')
    from . import actions_expansion
    twins = actions_expansion.other_outpost_orders(s, fleet_id, system_id)
    if twins and not dry_run:
        raise ToolError(actions_expansion.duplicate_outpost_text(twins) + ' - refused; run_action outpost {..., allow_duplicate: true} '
                        'sends this ship as well')
    dropped = actions_expansion.orders_a_replace_drops(s, fleet_id)
    if dropped and not dry_run:
        raise ToolError(actions_expansion.replace_drop_text(fleet_id, dropped) + ' - refused; run_action outpost '
                        '{..., append: true} builds it after them, {..., replace_queue: true} drops them')
    return _player_cmd('build_outpost', fleet_id=int(fleet_id), system_id=int(system_id), dry_run=bool(dry_run))


_SCIENCE_OPTIONS = {
    'explore': 'AUTOMATION_EXPLORE',                        # 勘探
    'survey': 'AUTOMATION_SURVEY',                          # 勘测星系
    'anomalies': 'AUTOMATION_ANOMALIES',                    # 调查异常
    'special_projects': 'AUTOMATION_COMPLETE_SPECIAL_PROJECTS',  # 完成特殊项目
    'digsites': 'AUTOMATION_DIGSITES',                      # 考古发掘
}


@mcp.tool()
@_guard
def automate_science_ship(fleet_id: str | int, options: list[str] | None = None) -> dict:
    """让科学船自动探索（和面板上点 Automate 完全一样）。fleet_id 来自 list_fleets（class=shipclass_science_ship）。
    options 可选：explore（勘探）、survey（勘测星系）、anomalies（调查异常）、special_projects（完成特殊项目）、
    digsites（考古发掘）；默认 explore + survey（与游戏面板默认一致）。开启后 list_fleets 里 order=automate_fleet_order。"""
    opts = options or ['explore', 'survey']
    bad = [o for o in opts if o not in _SCIENCE_OPTIONS]
    if bad:
        raise ToolError(f'未知选项 {bad}，可选：{list(_SCIENCE_OPTIONS)}')
    # 只允许科学船：【已验证】游戏的合法性检查不拦军舰，军舰开了会挂着自动化指令原地不动
    s = _snapshot(_default_age(None))
    mine = {f['fleet_id']: f['class'] for f in s.fleets_of(s.player_country_id(), include_stations=True)}
    if str(fleet_id) not in mine:
        raise ToolError(f'舰队 {fleet_id} 不是我方舰队（快照日期 {s.date}）')
    if mine[str(fleet_id)] != 'shipclass_science_ship':
        raise ToolError(f'舰队 {fleet_id} 是 {mine[str(fleet_id)]}，只能对科学船开启自动探索')
    return _player_cmd('automate_fleet', fleet_id=int(fleet_id),
                       options=','.join(_SCIENCE_OPTIONS[o] for o in opts))


# ---------------- 通用操作入口（工具清单固定，新能力加在 actions_registry.py 里，热加载生效） ----------------

class _ActionCtx:
    """传给注册表里操作函数的上下文（每次调用时取 server 的最新全局，热加载后也正确）。"""
    @property
    def config(self):
        return globals()['config']

    @property
    def console(self):
        return globals()['console']

    def snapshot(self, max_age_s: float | None = None):
        # Inside a pinned read pass (actions_core.pinned_snapshot) every call returns the pass's one snapshot: a helper
        # asking for max_age 0 must not export and re-parse the whole save again (2500: game_alerts 17 s -> see commit).
        pin = getattr(self, '_pin', None)
        if pin:
            if pin.get('snap') is None:
                pin['snap'] = _snapshot(_default_age(max_age_s))
            return pin['snap']
        return _snapshot(_default_age(max_age_s))

    def pipe(self):
        return globals()['PipeClient']()


@mcp.tool()
@_guard
def list_actions(search: str | None = None) -> dict:
    """列出 run_action 可用的扩展操作（名字、说明、参数）。新能力会先出现在这里，不需要重连 MCP。
    The full list is about 70 KB: pass search (words from the name or description, e.g. "monthly trade") to get only the matches."""
    reg = globals()['actions_registry'].REGISTRY
    if search:
        return reg['list_actions'].fn(_ActionCtx(), search=search)
    return {'actions': [{'name': a.name, 'description': a.description, 'params': a.params} for a in reg.values()]}


@mcp.tool()
@_guard
def run_action(name: str, params: dict | None = None) -> dict:
    """执行一个扩展操作。name 来自 list_actions；params 是参数字典（没有参数就省略）。
    Every action also takes two params that shorten the answer: fields ("fleet_id,order_target.system": keep only these keys, at any
    depth; ok / errors / warnings always stay) and, for reports, where ({"planet_id": 3} or {"planet_id": [3, 4]}: only the matching rows)."""
    reg = globals()['actions_registry'].REGISTRY
    a = reg.get(name)
    if a is None:
        raise ToolError(f'没有操作 {name!r}；先用 list_actions 看有哪些' + globals()['actions_registry'].suggest_action(name))
    result = a.fn(_ActionCtx(), **(params or {}))
    return result if isinstance(result, dict) else {'result': result}


def _refuse_unknown_arguments() -> None:
    """The library drops argument names a tool does not have, so run_action {args: ...} ran without its parameters."""
    for tool in mcp._tool_manager.list_tools():
        model = tool.fn_metadata.arg_model

        def check(cls, data, known=tuple(model.model_fields)):
            bad = [k for k in data if k not in known] if isinstance(data, dict) else []
            if bad:
                raise ValueError(f"unknown argument {', '.join(map(repr, bad))}; this tool takes: {', '.join(known) or 'nothing'}")
            return data
        tool.fn_metadata.arg_model = create_model(
            model.__name__, __base__=model, __validators__={'known_arguments': model_validator(mode='before')(classmethod(check))})


_refuse_unknown_arguments()


def main() -> None:
    mcp.run('stdio')


if __name__ == '__main__':
    main()
