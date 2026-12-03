"""Tiny C++ source scanner for the static checks (no clang available): strips comments and literals,
finds function definitions with their bodies, and builds a per-file call graph (free-function calls only)."""
import re
from collections import defaultdict

_KEYWORDS = {'if', 'for', 'while', 'switch', 'catch', 'return', 'sizeof', 'namespace', 'defined', '__except', 'alignof',
             'static_cast', 'reinterpret_cast', 'const_cast', 'dynamic_cast', 'decltype', 'snprintf'}


def strip(text: str) -> str:
    """Remove comments, string and char literals (keep line structure)."""
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if text.startswith('//', i):
            j = text.find('\n', i)
            i = n if j == -1 else j
        elif text.startswith('/*', i):
            j = text.find('*/', i + 2)
            seg = text[i:(n if j == -1 else j + 2)]
            out.append('\n' * seg.count('\n'))
            i = n if j == -1 else j + 2
        elif c == 'R' and text.startswith('R"', i):
            m = re.match(r'R"([^(]*)\(', text[i:])
            end = text.find(')' + m.group(1) + '"', i)
            seg = text[i:end + len(m.group(1)) + 2]
            out.append('""' + '\n' * seg.count('\n'))
            i = end + len(m.group(1)) + 2
        elif c in '"\'':
            j = i + 1
            while j < n and text[j] != c:
                j += 2 if text[j] == '\\' else 1
            out.append(c + c)
            i = j + 1
        else:
            out.append(c)
            i += 1
    return ''.join(out)


def functions(text: str) -> list:
    """[(name, body)] for function definitions in already-stripped text."""
    out = []
    for m in re.finditer(r'^[ \t]*(?:[A-Za-z_][\w:<>,\s*&]*?[\s*&])?([A-Za-z_]\w*)\s*\(([^;{}()]*(?:\([^()]*\)[^;{}()]*)*)\)\s*'
                         r'(?:const\s*)?(?:noexcept\s*)?\{', text, re.M):
        name = m.group(1)
        if name in _KEYWORDS:
            continue
        i, depth = m.end() - 1, 0
        while i < len(text):
            if text[i] == '{':
                depth += 1
            elif text[i] == '}':
                depth -= 1
                if depth == 0:
                    break
            i += 1
        out.append((name, text[m.end():i]))
    return out


def free_calls(body: str) -> set:
    """Names called as free functions (not obj.f( / p->f( / X::f( member or qualified calls)."""
    calls = set()
    for m in re.finditer(r'(?<![\w.>:])([A-Za-z_]\w*)\s*\(', body):
        if m.group(1) not in _KEYWORDS:
            calls.add(m.group(1))
    return calls


def call_graph(funcs: list) -> dict:
    names = {n for n, _ in funcs}
    g = defaultdict(set)
    for n, body in funcs:
        g[n] |= {c for c in free_calls(body) if c in names}
    return g


def cycles(graph: dict) -> list:
    """Strongly connected components with a cycle (self-loop or size > 1), Tarjan."""
    index, low, stack, on, out, counter = {}, {}, [], set(), [], [0]

    def visit(v):  # noqa: C901 - small fixed-depth helper; graphs here are tiny (tens of nodes)
        work = [(v, iter(sorted(graph.get(v, ()))))]
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on.add(v)
        while work:
            node, it = work[-1]
            nxt = next(it, None)
            if nxt is None:
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[node])
                if low[node] == index[node]:
                    comp = []
                    while True:
                        w = stack.pop()
                        on.discard(w)
                        comp.append(w)
                        if w == node:
                            break
                    if len(comp) > 1 or node in graph.get(node, ()):
                        out.append(sorted(comp))
                continue
            if nxt not in index:
                index[nxt] = low[nxt] = counter[0]
                counter[0] += 1
                stack.append(nxt)
                on.add(nxt)
                work.append((nxt, iter(sorted(graph.get(nxt, ())))))
            elif nxt in on:
                low[node] = min(low[node], index[nxt])

    for v in sorted(graph):
        if v not in index:
            visit(v)
    return out
