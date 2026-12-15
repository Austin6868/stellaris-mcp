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
from .clausewitz import Repeated, parse_script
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



_SPACES = re.compile(r' {2,}')  # an icon code between two spaces leaves a double space


def _loc(key: str | None) -> str | None:
    """本地化 + 展开 $其他key$ 引用（最多 3 层）+ 去掉 §G…§! 颜色码和 £图标£。
    Iterative: three substitution rounds instead of recursion."""
    if not key:
        return None
    tbl = table()
    t = tbl.get(key, key)
    for _ in range(3):
        t = _REF.sub(lambda m: tbl[m.group(1)] if m.group(1) in tbl else m.group(0), t)
    return _SPACES.sub(' ', _FMT.sub('', t)).replace('\\n', '\n')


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


# What the player reads in an event window besides the title and the option names (minister 2215.08, situation.5):
# the description, each option's tooltip text and the game's summary of the option's visible effects.
_NOT_SHOWN = frozenset(('trigger', 'allow', 'exclusive_trigger', 'hidden_effect', 'ai_chance', 'limit', 'icon'))
_BRANCHES = frozenset(('if', 'else_if', 'else', 'random_list', 'random', 'switch'))
_NOT_EFFECTS = frozenset(('name', 'icon', 'trigger', 'allow', 'exclusive_trigger', 'ai_chance', 'hidden_effect', 'custom_tooltip',
                          'default_hide_option', 'is_dialog_only', 'response_text', 'tag', 'custom_gui', 'sound'))


def _descriptions(desc) -> list[dict]:
    """`desc = key` or one / several `desc = { text = key trigger = { ... } }`: [{'text', 'conditional', 'when'}] in file
    order; `when` is the variant's trigger as script (only on a conditional one)."""
    out = []
    for v in (desc if isinstance(desc, Repeated) else [desc]):
        key = v if isinstance(v, str) else (v.get('text') if isinstance(v, dict) else None)
        if isinstance(key, str) and key:
            trig = v.get('trigger') if isinstance(v, dict) else None
            out.append({'text': _loc(key), 'conditional': trig is not None})
            if trig is not None:
                out[-1]['when'] = _script(trig) if isinstance(trig, dict) else str(trig)
    return out


# The empire kinds a description trigger may ask for, as the game's scripted triggers define them (common/
# scripted_triggers, read 2026-12-14): is_hive_empire = has_authority auth_hive_mind, is_machine_empire = has_authority
# auth_machine_intelligence, is_gestalt = has_ethic ethic_gestalt_consciousness (the two gestalt authorities require it),
# is_regular_empire = a normal country type without that ethic.
_KIND_TRIGGERS = {'is_regular_empire': {'regular'}, 'is_hive_empire': {'hive'}, 'is_machine_empire': {'machine'},
                  'is_gestalt': {'hive', 'machine'}}
_KIND_WHEN = re.compile(r'^(?:owner = \{ )?(\w+) = (yes|no)(?: \})?$')


def empire_kind(authority: str | None) -> str | None:
    """'hive' / 'machine' / 'regular' from a country's authority; None when it is not known."""
    if not isinstance(authority, str) or not authority:
        return None
    return {'auth_hive_mind': 'hive', 'auth_machine_intelligence': 'machine'}.get(authority, 'regular')


def _variant_holds(v: dict, kind: str) -> bool | None:
    """Does a description variant apply to an empire of this kind? None = its trigger asks for something else."""
    if not v.get('conditional'):
        return True
    m = _KIND_WHEN.match(v.get('when') or '')
    if not m or m.group(1) not in _KIND_TRIGGERS:
        return None
    return (kind in _KIND_TRIGGERS[m.group(1)]) == (m.group(2) == 'yes')


def pick_desc(d: dict | None, kind: str | None) -> str | None:
    """The one description variant the window shows to our empire, when every variant's trigger only asks for the
    owner's empire kind and exactly one holds. Anything else (another trigger, two that hold, kind unknown) -> None:
    the caller lists the variants with their conditions instead of guessing."""
    variants = (d or {}).get('desc_variants') or []
    if not variants or kind is None:
        return None
    held = []
    for v in variants:
        h = _variant_holds(v, kind)
        if h is None:
            return None
        if h:
            held.append(v)
    return held[0]['text'] if len(held) == 1 else None


def _option_tooltips(option: dict, name_key: str | None) -> list[str]:
    """Tooltip texts of an option, in file order: the `<option name>.tooltip` localisation key when the game files have
    one (no script names that key: situation.5.A.tooltip carries the approach's monthly cost), then every
    `custom_tooltip` outside hidden_effect and outside the option's own trigger / allow (those hold fail texts).
    One inside if / else / random_list is prefixed '(conditional)': the window shows it only when the branch applies.
    Explicit stack, no recursion."""
    out: list[str] = []
    if name_key and f'{name_key}.tooltip' in table():
        out.append(_loc(f'{name_key}.tooltip'))
    stack = [(None, option, False)]
    while stack:
        key, node, cond = stack.pop()
        if key == 'custom_tooltip':
            k = node if isinstance(node, str) else (node.get('text') if isinstance(node, dict) else None)
            if isinstance(k, str) and k:
                text = ('(conditional) ' if cond else '') + (_loc(k) or k)
                if text not in out:
                    out.append(text)
            continue
        if isinstance(node, list):
            stack.extend((key, x, cond) for x in reversed(node))
        elif isinstance(node, dict):
            stack.extend((k, v, cond or k in _BRANCHES) for k, v in reversed(list(node.items())) if k not in _NOT_SHOWN)
    return out


def _script(d: dict, drop_top: frozenset = frozenset(), limit: int = 500) -> str:
    """A parsed block back as one line of script, without hidden_effect and custom_tooltip at any depth (explicit stack)."""
    out: list[str] = []
    stack: list = [(k, v) for k, v in reversed(list(d.items())) if k not in drop_top and k != '_values']
    while stack:
        it = stack.pop()
        if isinstance(it, str):
            out.append(it)
            continue
        k, v = it
        if k in ('hidden_effect', 'custom_tooltip'):
            continue
        if isinstance(v, Repeated):
            stack.extend((k, x) for x in reversed(v))
            continue
        op = '='
        if isinstance(v, dict) and '_op' in v:
            op, v = v['_op'], v.get('_value')
        head = f'{k} {op} ' if k is not None else ''
        if isinstance(v, dict) and '_tag' in v:
            head, v = f"{head}{v['_tag']} ", v.get('_value')
        if isinstance(v, dict):
            out.append(head + '{')
            stack.append('}')
            stack.extend((None, x) for x in reversed(v.get('_values') or []))
            stack.extend((kk, vv) for kk, vv in reversed(list(v.items())) if kk != '_values')
        elif isinstance(v, list):
            out.append(head + '{')
            stack.append('}')
            stack.extend((None, x) for x in reversed(v))
        else:
            out.append(head + (f'"{v}"' if ' ' in str(v) else str(v)))
    s = ' '.join(out)
    return s if len(s) <= limit else s[:limit] + ' ...'


def option_extras(o: dict) -> dict:
    """The player-visible extras of a get() option row for a popup listing: {'tooltip': [...], 'effects_shown': '...'}
    (each only when there is something)."""
    return {k: o[k] for k in ('tooltip', 'effects_shown') if o.get(k)}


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
        d = parse_script(body)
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
                        'danger': _option_dangers(o),
                        'tooltip': _option_tooltips(o, key),
                        # what the window's effect summary is generated from: the option's effects outside hidden_effect
                        # (branches are all listed; the window shows the one that applies)
                        'effects_shown': _script(o, _NOT_EFFECTS)})
    title = d.get('title')
    title_key = title if isinstance(title, str) else None
    kind, why = _classify(options, d.get('hide_window') == 'yes')
    descs = _descriptions(d.get('desc'))
    out = {'event': event_id, 'type': etype, 'title_key': title_key, 'title': _loc(title_key),
           # one description -> desc; several (each with its own trigger) -> desc None + desc_variants, the window shows
           # the one whose trigger holds. [Root.GetName]-style commands are left as written (scope unknown here).
           'desc': descs[0]['text'] if len(descs) == 1 else None,
           'kind': kind, 'kind_reason': why, 'options': options, 'file': path.name}
    if len(descs) > 1:
        out['desc_variants'] = descs
    return out
