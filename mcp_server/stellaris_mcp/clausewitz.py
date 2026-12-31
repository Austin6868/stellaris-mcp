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

def strip_comments(body: bytes) -> bytes:
    """Script comments ('#' to the end of the line, outside quotes) removed. parse_bytes is the save-dump parser and
    knows no comments: `name = situation.5.A #investigate it` gave the option the bare values '#investigate', 'it', and a
    commented-out effect was read as a real one."""
    out = bytearray()
    i, n, in_str = 0, len(body), False
    while i < n:
        j_q, j_h = body.find(b'"', i), (-1 if in_str else body.find(b'#', i))
        if j_h >= 0 and (j_q < 0 or j_h < j_q):  # a comment starts before the next quote
            out += body[i:j_h]
            k = body.find(b'\n', j_h)
            i = n if k < 0 else k
        elif j_q >= 0:
            out += body[i:j_q + 1]
            in_str = not in_str
            i = j_q + 1
        else:
            out += body[i:]
            break
    return bytes(out)


def parse_script(data):
    """A game script file (common/**, events/**): comments stripped, then parsed. Every reader of game files uses this;
    parse_bytes stays for the save dump, which has no comments and may hold a '#' in an unquoted value."""
    if isinstance(data, str):
        data = data.encode('utf-8')
    return parse_bytes(strip_comments(data))


_GONE_RE = re.compile(rb'\s*\d+\s*=\s*none\s*(?!\S)')


class LazyMap(dict):
    """An id-keyed block ({ 0={...} 1={...} }) whose entries are parsed on first access.
    Speed (2500 dump, 53 MB): country / ships / fleet / planets.planet took ~3.7 s to parse in full on every new dump while
    most readers fetch a handful of entries (our country, one ship, our fleets). get / [] / in parse one entry; anything
    that walks the whole map (iteration, items, values, keys, copy, repr, ==) parses the rest first and restores the file
    order, so results are identical to the eager parse."""

    def __init__(self, data: bytes, spans: dict):
        super().__init__()
        self._data = data
        self._spans = spans          # key -> (start, end) of entries not parsed yet
        self._order = list(spans)    # file order
        self._raw = dict(spans)      # key -> (start, end) of every entry (for keys_matching)

    def keys_matching(self, rx) -> list:
        """Keys (file order) whose raw entry text matches compiled bytes regex `rx` - a cheap pre-filter that parses
        nothing; callers still check the parsed value (the regex only narrows the candidates)."""
        d = self._data
        return [k for k, (b, e) in self._raw.items() if rx.search(d, b, e)]

    def _load(self, k):
        b, e = self._spans.pop(k)
        parsed = parse_bytes(self._data[b:e])
        dict.__setitem__(self, k, parsed.get(k) if isinstance(parsed, dict) else parsed)

    def _all(self):
        if self._spans:
            for k in list(self._spans):
                self._load(k)
        if self._order is not None:  # restore file order once everything is loaded
            vals = [(k, dict.__getitem__(self, k)) for k in self._order if dict.__contains__(self, k)]
            dict.clear(self)
            for k, v in vals:
                dict.__setitem__(self, k, v)
            self._order = None

    def __getitem__(self, k):
        if k in self._spans:
            self._load(k)
        return dict.__getitem__(self, k)

    def get(self, k, default=None):
        if k in self._spans:
            self._load(k)
        return dict.get(self, k, default)

    def __contains__(self, k):
        return k in self._spans or dict.__contains__(self, k)

    def __len__(self):
        return len(self._spans) + dict.__len__(self)

    def __bool__(self):
        return len(self) > 0

    def __iter__(self):
        self._all()
        return dict.__iter__(self)

    def keys(self):
        self._all()
        return dict.keys(self)

    def values(self):
        self._all()
        return dict.values(self)

    def items(self):
        self._all()
        return dict.items(self)

    def copy(self):
        self._all()
        return dict(dict.items(self))

    def __eq__(self, other):
        self._all()
        return dict.__eq__(self, other)

    __hash__ = None

    def __repr__(self):
        self._all()
        return dict.__repr__(self)

    def setdefault(self, k, default=None):
        if k in self._spans:
            self._load(k)
        return dict.setdefault(self, k, default)

    def pop(self, k, *default):
        if k in self._spans:
            self._load(k)
        return dict.pop(self, k, *default)

    def __reduce__(self):  # pickle / deepcopy as a plain dict
        self._all()
        return (dict, (dict(dict.items(self)),))


# Big id-keyed sections: entries start at a fixed tab depth in the dump ('\n' + tabs + 'key=').
_LAZY = {'country': 1, 'ships': 1, 'fleet': 1}
_LAZY_SUB = {'planets': ('planet', 2)}  # planets={ planet={ <id>={...} } }
_ENTRY_RE = {n: re.compile(rb'\n' + b'\t' * n + rb'([^\t\n={}"]+)=') for n in (1, 2)}


def _entry_spans(data: bytes, start: int, end: int, tabs: int) -> dict | None:
    """{key: (start, end)} of a block's entries, or None when the layout is unexpected (caller parses eagerly)."""
    marks = [(m.group(1).decode(), m.start() + 1) for m in _ENTRY_RE[tabs].finditer(data, start, end)]
    if not marks:
        return None
    spans = {}
    for i, (k, b) in enumerate(marks):
        if k in spans:
            return None  # repeated key: the eager parser would build a Repeated
        spans[k] = (b, marks[i + 1][1] if i + 1 < len(marks) else end)
    return spans


def _live(data: bytes, spans: dict) -> dict:
    """The entry spans without `<id>=none` (see GamestateFile.section), told from the raw bytes: nothing is parsed."""
    return {k: (b, e) for k, (b, e) in spans.items() if not _GONE_RE.match(data, b, e)}


def _drop_gone(node, depth: int = 3):
    """Remove `<id> = none` entries (destroyed objects the save still lists) from an id-keyed block, down to `depth` levels."""
    todo = [(node, depth)]
    while todo:
        n, left = todo.pop()
        if type(n) is not dict or not left:
            continue
        for k in [k for k, v in n.items() if v == 'none' and k.isdigit()]:
            del n[k]
        todo += [(v, left - 1) for v in n.values()]
    return node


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
        """解析一个顶层段。重复的顶层键（如 nebula）返回 Repeated。
        A destroyed object stays in the save as `<id>=none`; such entries are left out, so an id that is gone reads like an
        id that never existed. As the string 'none' they broke every `section.get(id) or {}` (get_diplomacy, 2361.04)."""
        if key in self._cache:
            return self._cache[key]
        spans = self.index.get(key)
        if not spans:
            raise KeyError(key)
        if len(spans) == 1 and (key in _LAZY or key in _LAZY_SUB):
            lazy = self._lazy_section(key, *spans[0])
            if lazy is not None:
                self._cache[key] = lazy
                return lazy
        vals = []
        for start, end in spans:
            parsed = parse_bytes(self.data[start:end])
            vals.append(_drop_gone(parsed[key] if isinstance(parsed, dict) and key in parsed else parsed))
        result = vals[0] if len(vals) == 1 else Repeated(vals)
        self._cache[key] = result
        return result

    def _lazy_section(self, key: str, start: int, end: int):
        """LazyMap for an id-keyed section, or None to fall back to the eager parse."""
        d = self.data
        body_end = d.rfind(b'}', start, end)  # the section's closing brace
        if key in _LAZY:
            spans = _entry_spans(d, start, body_end, _LAZY[key])
            return LazyMap(d, _live(d, spans)) if spans else None
        sub, tabs = _LAZY_SUB[key]
        heads = list(_ENTRY_RE[1].finditer(d, start, body_end))
        if [m.group(1).decode() for m in heads] != [sub]:
            return None  # only the one sub-block is handled
        open_at = d.find(b'{', heads[0].end(), body_end)  # the sub-block's opening brace
        sub_end = d.rfind(b'}', start, body_end)         # ... and its closing one
        spans = _entry_spans(d, open_at, sub_end, tabs) if open_at > 0 else None
        return {sub: LazyMap(d, _live(d, spans))} if spans else None

    def scalar(self, key: str, default: str | None = None) -> str | None:
        try:
            v = self.section(key)
        except KeyError:
            return default
        return v if isinstance(v, str) else default
