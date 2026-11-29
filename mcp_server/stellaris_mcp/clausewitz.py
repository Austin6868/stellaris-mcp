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


def parse_bytes(data: bytes):
    """把一段 Clausewitz 文本解析成 Python 结构（顶层视为一个块）。"""
    toks = _TOKEN.findall(data)
    n = len(toks)
    pos = 0

    def parse_value():
        nonlocal pos
        t = toks[pos]
        if t == b'{':
            pos += 1
            return parse_block()
        pos += 1
        # 标签 + 块：rgb { ... } / hsv { ... }
        if pos < n and toks[pos] == b'{':
            pos += 1
            return {'_tag': _scalar(t), '_value': parse_block()}
        return _scalar(t)

    def parse_block(top: bool = False):
        nonlocal pos
        d: dict | None = None
        items: list = []
        while pos < n:
            t = toks[pos]
            if t == b'}':
                pos += 1
                if not top:
                    break
                continue  # 顶层多余的 '}'，忽略
            if t == b'{':
                pos += 1
                items.append(parse_block())
                continue
            # 看下一个 token 是不是运算符
            if pos + 1 < n and toks[pos + 1] in (b'=', b'>', b'<', b'>=', b'<=', b'!='):
                key = _scalar(t)
                op = toks[pos + 1]
                pos += 2
                if pos >= n:
                    break
                val = parse_value()
                if op != b'=':
                    val = {'_op': op.decode(), '_value': val}
                if d is None:
                    d = {}
                _put(d, key, val)
            else:
                items.append(parse_value())
        if d is None:
            return items
        if items:
            d['_values'] = items
        return d

    return parse_block(top=True)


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
