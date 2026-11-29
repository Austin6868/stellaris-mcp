"""游戏自带脚本文档（效果 / 触发器 / 作用域）的检索。

来源：Documents/Paradox Interactive/Stellaris/logs/script_documentation/{effects,triggers,scopes}.log
（每次启动游戏都会重新生成；也可以用控制台命令 `effect_docs` 手动生成）。
条目格式：以空行分隔，第一行 "name - 说明"，后面是用法示例和 "Supported Scopes: ..."。
v4.6.0 实测：1143 个效果、1171 个触发器、102 个作用域切换。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

from . import config

DOC_DIR = config.USER_DIR / 'logs' / 'script_documentation'
KINDS = {'effect': 'effects.log', 'trigger': 'triggers.log', 'scope': 'scopes.log'}
_HEAD = re.compile(r'^([A-Za-z0-9_:@.]+) - (.*)$')


@dataclass
class DocEntry:
    kind: str
    name: str
    desc: str
    body: str            # 整段原文（用法 + 支持的作用域）
    scopes: list[str]    # Supported Scopes
    mtime: float = 0.0

    def brief(self) -> dict:
        return {'kind': self.kind, 'name': self.name, 'desc': self.desc[:200], 'scopes': self.scopes[:12]}


def _parse(kind: str, text: str) -> list[DocEntry]:
    out = []
    for block in re.split(r'\n\s*\n', text):
        lines = [l for l in block.splitlines() if l.strip()]
        if not lines:
            continue
        m = _HEAD.match(lines[0].strip())
        if not m:
            continue
        scopes = []
        for l in lines:
            if l.startswith('Supported Scopes:'):
                scopes = l.split(':', 1)[1].split()
        out.append(DocEntry(kind, m.group(1), m.group(2).strip(), '\n'.join(lines), scopes))
    return out


@lru_cache(maxsize=8)
def _load(kind: str, mtime: float) -> tuple[DocEntry, ...]:
    path = DOC_DIR / KINDS[kind]
    return tuple(_parse(kind, path.read_text('utf-8', errors='replace')))


def entries(kind: str) -> tuple[DocEntry, ...]:
    path = DOC_DIR / KINDS[kind]
    if not path.exists():
        raise FileNotFoundError(f'没有 {path}；启动一次游戏，或在控制台执行 effect_docs 生成脚本文档')
    return _load(kind, path.stat().st_mtime)


def search(query: str, kind: str = 'all', scope: str | None = None, limit: int = 25) -> dict:
    """按关键词检索（空格分隔的多个词须同时命中名字或说明，不区分大小写）。"""
    kinds = list(KINDS) if kind == 'all' else [kind]
    for k in kinds:
        if k not in KINDS:
            raise ValueError(f'kind 只能是 all / {" / ".join(KINDS)}')
    terms = [t.lower() for t in query.split() if t.strip()]
    hits = []
    for k in kinds:
        for e in entries(k):
            hay = f'{e.name} {e.desc}'.lower()
            if terms and not all(t in hay for t in terms):
                continue
            if scope and scope not in e.scopes and 'all' not in e.scopes:
                continue
            # 名字命中优先于只在说明里命中
            score = sum(2 if t in e.name.lower() else 1 for t in terms)
            hits.append((score, e))
    hits.sort(key=lambda x: (-x[0], x[1].name))
    return {'total_matches': len(hits), 'shown': min(len(hits), limit),
            'results': [e.brief() for _, e in hits[:limit]]}


def get(name: str, kind: str = 'all') -> dict:
    kinds = list(KINDS) if kind == 'all' else [kind]
    found = [e for k in kinds for e in entries(k) if e.name == name]
    if not found:
        raise KeyError(f'脚本文档里没有 {name!r}（先用 search_script_docs 搜）')
    return {'entries': [{'kind': e.kind, 'name': e.name, 'doc': e.body} for e in found]}
