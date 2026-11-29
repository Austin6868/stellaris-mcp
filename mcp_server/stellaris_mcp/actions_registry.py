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
