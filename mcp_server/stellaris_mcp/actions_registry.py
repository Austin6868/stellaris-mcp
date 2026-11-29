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


@action('fleet_orders', '我方所有舰队（含空间站）当前在执行什么指令', params={'include_stations': '是否包含空间站，默认 false'})
def _fleet_orders(ctx, include_stations: bool = False) -> dict:
    s = ctx.snapshot()
    return {'snapshot_date': s.date,
            'fleets': [{k: f[k] for k in ('fleet_id', 'name', 'class', 'order', 'sub_order', 'heading_to')}
                       for f in s.fleets_of(s.player_country_id(), include_stations=bool(include_stations))]}
