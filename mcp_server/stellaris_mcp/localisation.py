"""把存档里的名字结构（{key=..., variables=[...]}）渲染成可读文本。尽力而为，渲染不了就保留 key。"""
from __future__ import annotations

import re
from functools import lru_cache

from . import config

_LINE = re.compile(r'^\s*([A-Za-z0-9_.\-]+):\d*\s*"(.*)"\s*$')
_VAR = re.compile(r'\$([A-Za-z0-9_|]+)\$')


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


def _adjective(obj) -> str:
    key = obj.get('key') if isinstance(obj, dict) else obj
    for k in (f'{key}_adj', f'{key}_ADJ'):
        t = _lookup(k)
        if t:
            return t
    return render(obj)


def render(obj, depth: int = 0) -> str:
    if obj is None:
        return ''
    if depth > 8:
        return '…'
    if isinstance(obj, str):
        return _lookup(obj) or obj
    if not isinstance(obj, dict):
        return str(obj)
    key = obj.get('key', '')
    vs = _vars(obj)
    if key == '%ADJECTIVE%':
        return f"{_adjective(vs.get('adjective'))} {render(vs.get('1'), depth + 1)}".strip()
    if key == '%ADJ%':
        return render(vs.get('1'), depth + 1)
    if key == '%SEQ%':
        # 序号名，如 fmt=HUMAN1_FLEET ("$ORD$ Fleet")，num=1 → "1st Fleet"
        fmt = render(vs.get('fmt'), depth + 1)
        num = render(vs.get('num'), depth + 1)
        return fmt.replace('$ORD$', _ordinal(num)).replace('$C$', num).replace('$R$', num)
    text = _lookup(key)
    if text is None:
        if vs:
            # 没有本地化文本的模板（如 PREFIX_NAME_FORMAT）：按变量拼接，前缀放最前
            order = sorted(vs, key=lambda k: 0 if 'PREFIX' in k.upper() else 1)
            return ' '.join(render(vs[k], depth + 1) for k in order).strip()
        # 兜底：预设帝国名之类查不到本地化的 key（如 NAME_Commonwealth_of_Man）→ 去前缀、下划线变空格
        text = key[5:].replace('_', ' ') if key.startswith('NAME_') else key
    used = set()

    def sub(m):
        name = m.group(1).split('|')[0]
        if name in vs:
            used.add(name)
            return render(vs[name], depth + 1)
        return m.group(0)

    text = _VAR.sub(sub, text)
    if '1' in vs and '1' not in used:
        text = f"{text} {render(vs['1'], depth + 1)}"
    return text.strip()
