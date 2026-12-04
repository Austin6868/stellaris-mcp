"""Clausewitz（P 社引擎）明文脚本 / 存档格式解析器。

表示方式：
- `{ k=v ... }` → dict。同一个键重复出现时，值变成 `Repeated`（list 子类），保留出现顺序。
- `{ a b c }` → list。
- 块里既有 k=v 又有裸值（如 `player={ { ... } }`）→ dict，裸值放在 `"_values"` 里。
- `rgb { 1 2 3 }` 这种"标签 + 块"的写法 → `{"_tag": "rgb", "_value": [...]}`。
- 标量一律保留字符串（去掉引号），由调用方自己转数字，避免 "0001" 之类的 ID 被误转。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

_TOKEN = re.compile(rb'"(?:[^"\\]|\\.)*"|[{}]|[<>!]?=|[<>]|[^\s{}=<>!"]+', re.S)
_TOPLEVEL = re.compile(rb'^([A-Za-z_][A-Za-z0-9_]*)=', re.M)


class Repeated(list):
    """同一个键在同一块里出现多次时的值。"""


def _scalar(tok: bytes) -> str:
    if tok[:1] == b'"':
        return tok[1:-1].decode('utf-8', 'replace')
    return tok.decode('utf-8', 'replace')


def _put(d: dict, key: str, val) -> None:
    if key in d:
        cur = d[key]
        if isinstance(cur, Repeated):
            cur.append(val)
        else:
            d[key] = Repeated([cur, val])
    else:
        d[key] = val


_OPS = (b'=', b'>', b'<', b'>=', b'<=', b'!=')


class _Frame:
    """One open block while parsing. `attach` says how the finished block goes into its parent:
    ('item',) / ('item_tag', tag) / ('kv', key, op) / ('kv_tag', key, op, tag)."""
    __slots__ = ('d', 'items', 'top', 'attach')

    def __init__(self, attach=None, top=False):
        self.d = None
        self.items = []
        self.top = top
        self.attach = attach

    def result(self):
        if self.d is None:
            return self.items
        if self.items:
            self.d['_values'] = self.items
        return self.d


def _put_kv(fr: _Frame, key: str, op, val) -> None:
    if op not in ('=', b'='):
        val = {'_op': op.decode() if isinstance(op, bytes) else op, '_value': val}
    if fr.d is None:
        fr.d = {}
    _put(fr.d, key, val)


def _attach(parent: _Frame, attach: tuple, val) -> None:
    kind = attach[0]
    if kind == 'item':
        parent.items.append(val)
    elif kind == 'item_tag':
        parent.items.append({'_tag': attach[1], '_value': val})
    elif kind == 'kv':
        _put_kv(parent, attach[1], attach[2], val)
    else:  # kv_tag
        _put_kv(parent, attach[1], attach[2], {'_tag': attach[3], '_value': val})


_TOKEN_S = re.compile(r'[^\s{}=<>!"]+|[{}]|"(?:[^"\\]|\\.)*"|[<>!]?=|[<>]', re.S)
_OPS_S = frozenset(('=', '>', '<', '>=', '<=', '!='))


def parse_bytes(data: bytes):
    """把一段 Clausewitz 文本解析成 Python 结构（顶层视为一个块）。
    Iterative (explicit stack of open blocks) - no recursion, so nesting depth is not limited by the Python stack.
    Speed (2464, 50 MB dumps): the section is decoded once and tokenized as str (no per-token decode), bare words come
    first in the token regex, and the hot helpers are inlined - about 1.5x faster than the bytes tokenizer."""
    toks = _TOKEN_S.findall(data.decode('utf-8', 'replace'))
    n = len(toks)
    pos = 0
    ops = _OPS_S
    stack = [_Frame(top=True)]
    while True:
        fr = stack[-1]
        if pos >= n:
            if len(stack) == 1:
                return fr.result()
            stack.pop()  # unterminated block at end of input: close it as is
            _attach(stack[-1], fr.attach, fr.result())
            continue
        t = toks[pos]
        if t == '}':
            pos += 1
            if fr.top:
                continue  # stray '}' at top level: ignore
            stack.pop()
            _attach(stack[-1], fr.attach, fr.result())
            continue
        if t == '{':
            pos += 1
            stack.append(_Frame(('item',)))
            continue
        nxt = toks[pos + 1] if pos + 1 < n else None
        if nxt in ops:
            key = t[1:-1] if t[:1] == '"' else t
            op = nxt
            pos += 2
            if pos >= n:
                continue  # dangling "key =" at end of input: dropped (as before)
            v = toks[pos]
            pos += 1
            if v == '{':
                stack.append(_Frame(('kv', key, op)))
            elif pos < n and toks[pos] == '{':
                pos += 1
                stack.append(_Frame(('kv_tag', key, op, v[1:-1] if v[:1] == '"' else v)))
            else:
                val = v[1:-1] if v[:1] == '"' else v
                if op != '=':
                    val = {'_op': op, '_value': val}
                d = fr.d
                if d is None:
                    d = fr.d = {}
                if key in d:  # repeated key -> Repeated (inlined _put)
                    cur = d[key]
                    if isinstance(cur, Repeated):
                        cur.append(val)
                    else:
                        d[key] = Repeated([cur, val])
                else:
                    d[key] = val
            continue
        pos += 1
        if nxt == '{':  # tag + block: rgb { ... }
            pos += 1
            stack.append(_Frame(('item_tag', t[1:-1] if t[:1] == '"' else t)))
        else:
            fr.items.append(t[1:-1] if t[:1] == '"' else t)


def parse_text(text: str):
    return parse_bytes(text.encode('utf-8'))


@dataclass
class GamestateFile:
    """按需解析的 gamestate：先建顶层段索引，访问哪段才解析哪段。"""
    path: Path
    data: bytes = field(repr=False)
    index: dict[str, list[tuple[int, int]]] = field(default_factory=dict, repr=False)
    _cache: dict[str, object] = field(default_factory=dict, repr=False)

    @classmethod
    def load(cls, path: str | Path) -> 'GamestateFile':
        path = Path(path)
        data = path.read_bytes()
        gs = cls(path=path, data=data)
        starts = [(m.group(1).decode(), m.start()) for m in _TOPLEVEL.finditer(data)]
        for i, (key, start) in enumerate(starts):
            end = starts[i + 1][1] if i + 1 < len(starts) else len(data)
            gs.index.setdefault(key, []).append((start, end))
        return gs

    def keys(self) -> list[str]:
        return list(self.index)

    def section(self, key: str):
        """解析一个顶层段。重复的顶层键（如 nebula）返回 Repeated。"""
        if key in self._cache:
            return self._cache[key]
        spans = self.index.get(key)
        if not spans:
            raise KeyError(key)
        vals = []
        for start, end in spans:
            parsed = parse_bytes(self.data[start:end])
            vals.append(parsed[key] if isinstance(parsed, dict) and key in parsed else parsed)
        result = vals[0] if len(vals) == 1 else Repeated(vals)
        self._cache[key] = result
        return result

    def scalar(self, key: str, default: str | None = None) -> str | None:
        try:
            v = self.section(key)
        except KeyError:
            return default
        return v if isinstance(v, str) else default
