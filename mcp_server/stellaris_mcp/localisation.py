"""把存档里的名字结构（{key=..., variables=[...]}）渲染成可读文本。尽力而为，渲染不了就保留 key。"""
from __future__ import annotations

import re
from functools import lru_cache

from . import config

# A trailing `# comment` after the closing quote is allowed (1261 English lines have one). The text runs to the
# last quote that is followed by nothing or by a comment, so quotes and '#' inside the text survive.
_LINE = re.compile(r'^\s*([^\s#":]+):\d*\s*"(.*)"\s*(?:#.*)?$')
_VAR = re.compile(r'\$([A-Za-z0-9_|]+)\$')
_BRACKET = re.compile(r'\[([A-Za-z0-9_:.]+)\]')


@lru_cache(maxsize=4)
def table(language: str = config.LANGUAGE) -> dict[str, str]:
    root = config.GAME_DIR / 'localisation'
    out: dict[str, str] = {}
    for p in sorted(root.glob(f'**/*_l_{language}.yml')):
        for line in p.read_text('utf-8-sig', errors='replace').splitlines():
            m = _LINE.match(line)
            if m:
                out.setdefault(m.group(1), m.group(2))
    return out


def _lookup(key: str) -> str | None:
    return table().get(key)


def _vars(obj: dict) -> dict:
    out = {}
    vs = obj.get('variables') or []
    if isinstance(vs, dict):
        vs = [vs]
    for v in vs:
        if isinstance(v, dict) and 'key' in v:
            out[v['key']] = v.get('value')
    return out


def _ordinal(num: str) -> str:
    try:
        n = int(num)
    except ValueError:
        return num
    suffix = 'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')
    return f'{n}{suffix}'


# Number placeholders of a numbered name ("$ORD$ Fleet", "Unit $R$"). They are also localisation keys: the lines
# C / CC / CCC / CC0 / R / HEX / ORD / ORD0 of localisation/english/name_system_l_english.yml hold the game's rule for
# writing the number, never text to paste into the name. English rules only: the rule grammar is not interpreted.
_NUM_KEYS = ('ORD0', 'ORD', 'CCC', 'CC0', 'CC', 'C', 'HEX', 'R')
_NUM_VAR = re.compile(r'\$(' + '|'.join(_NUM_KEYS) + r')\$')
_ROMAN = (('', 'C', 'CC', 'CCC', 'CD', 'D', 'DC', 'DCC', 'DCCC', 'CM'), ('', 'X', 'XX', 'XXX', 'XL', 'L', 'LX', 'LXX', 'LXXX', 'XC'),
          ('', 'I', 'II', 'III', 'IV', 'V', 'VI', 'VII', 'VIII', 'IX'))


def _number_text(kind: str, num: str) -> str:
    try:
        n = int(num)
    except (TypeError, ValueError):
        return num
    if kind in ('ORD0', 'CC0', 'HEX'):  # the rule starts with "-1,": the first one is number 0
        n -= 1
    if kind in ('ORD', 'ORD0'):
        return _ordinal(str(n))
    if kind in ('CC', 'CC0'):
        return f'{n:02d}'
    if kind == 'CCC':
        return f'{n:03d}'
    if kind == 'HEX':
        return f'{n:03x}'
    if kind == 'R' and 0 < n < 1000:
        return _ROMAN[0][n // 100] + _ROMAN[1][n // 10 % 10] + _ROMAN[2][n % 10]
    return str(n)


_MAX_DEPTH = 8


def _adjective_text(obj, rendered) -> str:
    key = obj.get('key') if isinstance(obj, dict) else obj
    for k in (f'{key}_adj', f'{key}_ADJ'):
        t = _lookup(k)
        if t:
            return t
    return rendered


def _adjective(obj) -> str:
    return _adjective_text(obj, render(obj))


def _leaf(obj, depth):
    """Rendering of anything that is not an unexpanded dict node (None, too deep, plain string, other scalars)."""
    if obj is None:
        return ''
    if depth > _MAX_DEPTH:
        return '…'
    if isinstance(obj, str):
        return _lookup(obj) or obj
    return str(obj)


def _children(obj, depth):
    """(child, child_depth) pairs a dict node needs rendered first."""
    vs = _vars(obj)
    out = [(v, depth + 1) for v in vs.values()]
    if obj.get('key', '') == '%ADJECTIVE%':
        out.append((vs.get('adjective'), 0))  # the adjective fallback renders its object from depth 0
    return out


def _follow(m):
    name = m.group(1).split('|')[0]
    if name in _NUM_KEYS:  # a number placeholder for %SEQ%, not a reference to the rule line of the same name
        return m.group(0)
    return _lookup(name) or m.group(0)


def _render_node(obj, depth, R) -> str:
    """Render one dict node; R(child, child_depth) returns an already-rendered child."""
    key = obj.get('key', '')
    vs = _vars(obj)
    if key == '%ADJECTIVE%':
        adj = vs.get('adjective')
        return f"{_adjective_text(adj, R(adj, 0))} {R(vs.get('1'), depth + 1)}".strip()
    if key == '%ADJ%':
        return R(vs.get('1'), depth + 1)
    if key == '%SEQ%':
        # 序号名，如 fmt=HUMAN1_FLEET ("$ORD$ Fleet")，num=1 → "1st Fleet"
        fmt = R(vs.get('fmt'), depth + 1)
        num = R(vs.get('num'), depth + 1)
        return _NUM_VAR.sub(lambda m: _number_text(m.group(1), num), fmt)
    text = _lookup(key)
    if text is None:
        if vs:
            # 没有本地化文本的模板（如 PREFIX_NAME_FORMAT）：按变量拼接，前缀放最前
            order = sorted(vs, key=lambda k: 0 if 'PREFIX' in k.upper() else 1)
            return ' '.join(R(vs[k], depth + 1) for k in order).strip()
        # 兜底：预设帝国名之类查不到本地化的 key（如 NAME_Commonwealth_of_Man）→ 去前缀、下划线变空格
        text = key[5:].replace('_', ' ') if key.startswith('NAME_') else key
    used = set()

    def sub(m):
        name = m.group(1).split('|')[0]
        if name in vs:
            used.add(name)
            return R(vs[name], depth + 1)
        return m.group(0)

    text = _VAR.sub(sub, text)
    if vs and '[' in text:
        # a name made in script stores its bracket commands as variables: war 150994944 (2411.08) name = { key =
        # NAME_WAR_OF_REVOLT "The [Root.Target.GetName] Uprising" variables = { { key = "Root.Target.GetName" value = {
        # key = HUMAN2_PLANET_Euterpe } } } }; matched case-insensitively, as the game reads scope names
        low = {k.lower(): k for k in vs}

        def bsub(m):
            name = m.group(1) if m.group(1) in vs else low.get(m.group(1).lower())
            if name is None:
                return m.group(0)
            used.add(name)
            return R(vs[name], depth + 1)
        text = _BRACKET.sub(bsub, text)
    for _ in range(_MAX_DEPTH):  # "$OTHER_KEY$" left over = a reference to another localisation line
        followed = _VAR.sub(_follow, text)
        if followed == text:
            break
        text = followed
    if '1' in vs and '1' not in used:
        text = f"{text} {R(vs['1'], depth + 1)}"
    return text.strip()


def render(obj, depth: int = 0) -> str:
    """Render a localisation object (key + variables) to text. Iterative post-order walk with a memo keyed by
    (node identity, depth): children are rendered before their parent, so no recursion is needed."""
    memo = {}

    def R(o, d):
        if isinstance(o, dict) and d <= _MAX_DEPTH:
            return memo[(id(o), d)]
        return _leaf(o, d)

    stack = [(obj, depth, False)]
    while stack:
        o, d, expanded = stack.pop()
        if not isinstance(o, dict) or d > _MAX_DEPTH or (id(o), d) in memo:
            continue
        if expanded:
            memo[(id(o), d)] = _render_node(o, d, R)
            continue
        stack.append((o, d, True))
        for c, cd in _children(o, d):
            if isinstance(c, dict) and cd <= _MAX_DEPTH and (id(c), cd) not in memo:
                stack.append((c, cd, False))
    return R(obj, depth)
