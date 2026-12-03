"""游戏事件定义索引（读 <游戏目录>/events/*.txt）：事件 id → 类型、标题、选项、是否弹窗。

用途：存档里的 player_event 只有事件 id，没有选项；要分清"等待抉择的弹窗 / 纯通知"，并给出选项文本，得查事件定义。
做法：先用正则扫一遍所有文件建 "id → (文件, 偏移)" 索引（便宜），查到哪个事件才把那个事件块切出来用 Clausewitz 解析。
分类（启发式）：hide_window=yes → hidden（不弹窗）；选项 ≤ 1 → notification（只有一个关闭/确认按钮）；≥ 2 → decision（要抉择）。
注意：选项可能带 trigger/allow 条件，游戏里实际显示的可能少于定义里的数量；这里列的是定义里的全部选项。
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from . import config
from .clausewitz import parse_bytes
from .localisation import table

_ID_LINE = re.compile(rb'^\s*id\s*=\s*"?([A-Za-z0-9_.\-]+)"?', re.M)
_EVENT_HEAD = re.compile(rb'([a-z_]+_event|event)\s*=\s*\{', re.M)


@lru_cache(maxsize=1)
def _index() -> dict[str, tuple[Path, int]]:
    idx: dict[str, tuple[Path, int]] = {}
    for p in sorted((config.GAME_DIR / 'events').glob('*.txt')):
        data = p.read_bytes()
        for m in _ID_LINE.finditer(data):
            idx.setdefault(m.group(1).decode(), (p, m.start()))
    return idx


def _extract_block(data: bytes, id_pos: int) -> tuple[str, bytes] | None:
    """从 id 行往前找最近的 "xxx_event = {"，再按大括号配对切出整个事件块。"""
    heads = [m for m in _EVENT_HEAD.finditer(data, max(0, id_pos - 400), id_pos)]
    if not heads:
        return None
    h = heads[-1]
    start = h.end() - 1  # 指向 '{'
    depth, i, n = 0, start, len(data)
    in_str = False
    while i < n:
        c = data[i]
        if c == 0x22:  # "
            in_str = not in_str
        elif not in_str:
            if c == 0x23:  # # 注释到行尾
                j = data.find(b'\n', i)
                i = n if j < 0 else j
                continue
            if c == 0x7B:
                depth += 1
            elif c == 0x7D:
                depth -= 1
                if depth == 0:
                    return h.group(1).decode(), data[start + 1:i]
        i += 1
    return None


_FMT = re.compile(r'§.|£[a-z_]+£?')
_REF = re.compile(r'\$([A-Za-z0-9_.\-]+)\$')


def _loc(key: str | None) -> str | None:
    """本地化 + 展开 $其他key$ 引用（最多 3 层）+ 去掉 §G…§! 颜色码和 £图标£。
    Iterative: three substitution rounds instead of recursion."""
    if not key:
        return None
    tbl = table()
    t = tbl.get(key, key)
    for _ in range(3):
        t = _REF.sub(lambda m: tbl[m.group(1)] if m.group(1) in tbl else m.group(0), t)
    return _FMT.sub('', t)


def _classify(options: list[dict], hide_window: bool) -> tuple[str, str]:
    if hide_window:
        return 'hidden', '事件定义 hide_window=yes，不弹窗'
    plain = [o for o in options if not o['conditional']]
    cond = [o for o in options if o['conditional']]
    if len(plain) >= 2:
        return 'decision', f'{len(plain)} 个无条件选项，需要抉择'
    if not cond:
        return 'notification', '只有一个确认按钮'
    keys = [o['key'] or '' for o in options]
    base = keys[0]
    share = sum(k.startswith(base) for k in keys) / len(keys)
    if not plain and share >= 0.6:
        return 'likely_notification', '选项多是同一按钮按帝国类型给的变体（如 .a / .a.mech），实际通常只显示一个'
    return 'maybe_decision', '有带条件的选项，实际显示几个取决于条件，以游戏内为准'


# Event options that add one of these modifiers are dangerous: answer_event refuses them unless accept_danger=true.
# Emperor 2426 ("别要外星人的药"): accepting the machine fallen empire's inoculations (fallen_machine_empire.11 option a) adds
# machine_empire_inoculations; ~10 years later fallen_machine_empire.12 may replace it with machine_empire_mutations
# ("Incompatible Inoculations": pop happiness -20%, logistic growth -10%, leader lifespan -10 for 3600 days) - 19 planets fell
# below 40 stability in the 2426 timeline. The good outcome (.13) is a coin flip the emperor does not want.
DANGEROUS_MODIFIERS = {
    'machine_empire_inoculations': 'machine fallen empire inoculations: can turn into "Incompatible Inoculations" (fallen_machine_empire.12): '
                                   'pop happiness -20%, growth -10%, leader lifespan -10 for 10 years - empire-wide stability collapse (2426)',
    'machine_empire_inoculations_xenophobe': 'machine fallen empire inoculations (xenophobe variant): same risk as machine_empire_inoculations',
}


def _option_dangers(option: dict) -> list[str]:
    """Reasons an option is dangerous: add_modifier of a DANGEROUS_MODIFIERS key anywhere in its effects (explicit stack, no recursion)."""
    out, stack = [], [option]
    while stack:
        node = stack.pop()
        if isinstance(node, list):
            stack.extend(node)
            continue
        if not isinstance(node, dict):
            continue
        for k, v in node.items():
            if k == 'add_modifier':
                for am in (v if isinstance(v, list) else [v]):
                    m = am.get('modifier') if isinstance(am, dict) else None
                    if m in DANGEROUS_MODIFIERS and DANGEROUS_MODIFIERS[m] not in out:
                        out.append(DANGEROUS_MODIFIERS[m])
            stack.append(v)
    return out


@lru_cache(maxsize=512)
def get(event_id: str) -> dict | None:
    hit = _index().get(event_id)
    if not hit:
        return None
    path, pos = hit
    blk = _extract_block(path.read_bytes(), pos)
    if not blk:
        return None
    etype, body = blk
    try:
        d = parse_bytes(body)
    except Exception:
        return None
    if not isinstance(d, dict):
        return None
    opts = d.get('option')
    opts = opts if isinstance(opts, list) else ([opts] if opts else [])
    options = []
    for o in opts:
        if not isinstance(o, dict):
            continue
        name = o.get('name')
        key = name if isinstance(name, str) else (name.get('text') if isinstance(name, dict) else None)
        options.append({'key': key, 'text': _loc(key),
                        'conditional': any(k in o for k in ('trigger', 'allow', 'exclusive_trigger')),
                        'danger': _option_dangers(o)})
    title = d.get('title')
    title_key = title if isinstance(title, str) else None
    kind, why = _classify(options, d.get('hide_window') == 'yes')
    return {'event': event_id, 'type': etype, 'title_key': title_key, 'title': _loc(title_key),
            'kind': kind, 'kind_reason': why, 'options': options, 'file': path.name}
