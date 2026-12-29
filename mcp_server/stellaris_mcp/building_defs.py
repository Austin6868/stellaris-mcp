"""Jobs and upkeep of a building, read from the game's own definition files (never assumed).

Sources (game dir /common): buildings/*.txt (the definitions), scripted_variables/*.txt + the `@name = n` lines at the top of
the building file (values), inline_scripts/<script>.txt (blocks included with `inline_script = { script = x ARG = v }`,
their `$ARG$` replaced by text). A building adds jobs through `job_<x>_add = n` in `planet_modifier`, in
`triggered_planet_modifier` (behind a `potential`) or inside an inline script (most 4.x job buildings: jobs/farmers_add ...,
which holds one triggered modifier per empire type). Upkeep is `resources = { upkeep = { energy = 2 } }`, optionally with a
`trigger`. Anything not resolvable (unknown @variable, @[ math ], missing inline script, unparsable file) makes the whole
answer for that building `job_info_unresolved: <reason>` with no numbers. describe() never raises."""
from __future__ import annotations

import re
from pathlib import Path

from . import clausewitz

# Unit, from the game files: common/pop_jobs/00_README.txt says maximum workforce "is in workforce: 100 is one job at full
# output" and divides workforce by POP_BULK_UNIT_SIZE (defines/00_defines.txt, 100); job_<x>_add is a base term of it.
JOBS_UNIT_NOTE = ('Job amounts are the raw values of the building definition (job_x_add = n, scripted variables resolved). '
                  'The game files (common/pop_jobs/00_README.txt, defines POP_BULK_UNIT_SIZE = 100) count job slots in workforce '
                  'units where 100 = one job slot at full output, so 200 = 2 jobs and 60 = 0.6 of a job. jobs_conditional / '
                  'upkeep_conditional: the amount sits behind a trigger (`when`) that could not be decided for this empire; '
                  'only decided-true ones are merged into jobs_added / upkeep.')

_JOB_KEY = re.compile(r'^job_[a-z0-9_]+_add$')
_DISTRICT_MAX_KEY = re.compile(r'^(district_[a-z0-9_]+)_max_add$')   # district_generator_max_add -> district_generator
_ARG = re.compile(r'\$([A-Za-z0-9_]+)(?:\|[^$]*)?\$')
_MAX_DEPTH = 8
_MAX_WHEN = 220


class _Unresolved(Exception):
    pass


_CACHE: dict = {}   # str(game dir) -> {'sig': tuple, 'vars': {}, 'defs': {key: (block, filevars)}, 'errors': {file: msg}}
_INLINE: dict = {}  # path -> (mtime, text)


def _each(v):
    return list(v) if isinstance(v, list) else [v]


def _read(path: Path) -> bytes:
    return path.read_bytes()


def _signature(common: Path) -> tuple:
    sig = []
    for sub in ('buildings', 'scripted_variables'):
        for f in sorted((common / sub).glob('*.txt')):
            sig.append((str(f), f.stat().st_mtime_ns))
    return tuple(sig)


def _num(s) -> float | None:
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def _load(game_dir) -> dict:
    common = Path(game_dir) / 'common'
    sig = _signature(common)
    key = str(common)
    c = _CACHE.get(key)
    if c and c['sig'] == sig:
        return c
    gvars: dict[str, str] = {}
    for f in sorted((common / 'scripted_variables').glob('*.txt')):
        try:
            tree = clausewitz.parse_script(_read(f))
            for k, v in (tree.items() if isinstance(tree, dict) else ()):
                if k.startswith('@') and isinstance(v, str):
                    gvars[k] = v
        except Exception:  # noqa: BLE001 - one bad file must not hide the others
            continue
    defs: dict = {}
    errors: dict = {}
    for f in sorted((common / 'buildings').glob('*.txt')):
        try:
            tree = clausewitz.parse_script(_read(f))
        except Exception as e:  # noqa: BLE001
            errors[f.name] = f'{f.name} did not parse ({type(e).__name__})'
            continue
        if not isinstance(tree, dict):  # an empty / comment-only file
            continue
        fvars = {k: v for k, v in tree.items() if k.startswith('@') and isinstance(v, str)}
        for k, v in tree.items():
            if isinstance(v, dict) and not k.startswith('@'):
                defs[k] = (v, fvars)
    c = {'sig': sig, 'vars': gvars, 'defs': defs, 'errors': errors}
    _CACHE[key] = c
    return c


def _value(raw, fvars: dict, gvars: dict) -> float:
    """A number: literal or @variable (file-local before global, variables may refer to variables; no recursion)."""
    for _ in range(8):
        if not isinstance(raw, str):
            raise _Unresolved('value is not a plain number')
        n = _num(raw)
        if n is not None:
            return n
        if raw.startswith('@[') or raw.startswith('@\\['):
            raise _Unresolved(f'{raw} is inline math, not evaluated')
        if not raw.startswith('@'):
            raise _Unresolved(f'cannot read {raw!r} as a number')
        nxt = fvars.get(raw, gvars.get(raw))
        if nxt is None:
            raise _Unresolved(f'scripted variable {raw} not found')
        raw = nxt
    raise _Unresolved('scripted variables refer to each other too deeply')


def _inline_tree(game_dir, name: str, args: dict):
    p = Path(game_dir) / 'common' / 'inline_scripts' / (name + '.txt')
    try:
        mt = p.stat().st_mtime_ns
    except OSError:
        raise _Unresolved(f'inline script {name} not found') from None
    hit = _INLINE.get(str(p))
    if hit and hit[0] == mt:
        text = hit[1]
    else:
        text = p.read_bytes().decode('utf-8-sig', errors='replace')
        _INLINE[str(p)] = (mt, text)
    for k, v in args.items():
        if not isinstance(v, str):
            raise _Unresolved(f'inline script {name}: argument {k} is not a plain value')
    text = _ARG.sub(lambda m: args.get(m.group(1), m.group(0)), text)
    try:
        return clausewitz.parse_script(text)
    except Exception as e:  # noqa: BLE001
        raise _Unresolved(f'inline script {name} did not parse ({type(e).__name__})') from None


def _render(node) -> str:
    """Short text of a trigger block: k=v, nested blocks as k{...}, repeated keys kept (explicit stack, no recursion)."""
    out: list[str] = []
    stack: list = [node]  # str = emit as is; dict / list = expand
    while stack:
        cur = stack.pop()
        if isinstance(cur, str):
            out.append(cur)
        elif isinstance(cur, list):
            for x in reversed(cur):
                stack.append(x)
                stack.append(' ')
            if stack and stack[-1] == ' ':
                stack.pop()
        elif isinstance(cur, dict):
            seq: list = []
            for k, v in cur.items():
                if k == '_values':
                    seq.append(' '.join(str(x) for x in v))
                    continue
                for x in _each(v):
                    seq.append(f'{k}={x}' if isinstance(x, str) else [f'{k}{{', x, '}'])
            toks: list = []
            for i, t in enumerate(seq):
                if i:
                    toks.append('; ')
                toks.extend(t if isinstance(t, list) and t and t[0].endswith('{') and len(t) == 3 else [t])
            for t in reversed(toks):
                stack.append(t)
        else:
            out.append(str(cur))
    return ''.join(out)


def _when(parts: list[str]) -> str:
    t = ' AND '.join(parts)
    return t if len(t) <= _MAX_WHEN else t[:_MAX_WHEN - 3] + '...'


def _potential_text(pot) -> str | None:
    """The potential without the trivial `exists = owner`; None when nothing else is left."""
    if isinstance(pot, dict):
        pot = {k: v for k, v in pot.items() if not (k == 'exists' and v == 'owner')}
        if not pot:
            return None
    return _render(pot)


def _potential_node(pot):
    if isinstance(pot, dict):
        return {k: v for k, v in pot.items() if not (k == 'exists' and v == 'owner')}
    return pot


# ---- three-valued evaluation of a parsed trigger against the player's empire (True / False / None = unknown) ----
_OPS = ('AND', 'OR', 'NOT', 'NOR', 'NAND', 'owner')
_FALLEN = re.compile(r'^is_fallen_empire(_[a-z_]+)?$')
_FALLEN_FLAG = re.compile(r'^fallen_empire_(\d+|machine)$')
_GESTALT_ETHIC = 'ethic_gestalt_consciousness'


def _empire(e):
    """{'authority': str|None, 'ethics': frozenset|None, 'origin': str|None, 'civics': frozenset|None} or None when nothing
    is known. civics None = the list was not given (an empty list is a known "no civics")."""
    if not isinstance(e, dict):
        return None
    auth = e.get('authority') if isinstance(e.get('authority'), str) and e.get('authority') else None
    eth = e.get('ethics')
    eth = frozenset(x for x in eth if isinstance(x, str)) if isinstance(eth, (list, tuple, set, frozenset)) and eth else None
    org = e.get('origin') if isinstance(e.get('origin'), str) and e.get('origin') else None
    civ = e.get('civics')
    civ = frozenset(x for x in civ if isinstance(x, str)) if isinstance(civ, (list, tuple, set, frozenset)) else None
    if auth is None and eth is None:
        return None
    return {'authority': auth, 'ethics': eth, 'origin': org, 'civics': civ}


def _atom(key: str, val, emp: dict):
    """One `key = value` of a trigger: True / False / None (unknown). Only atoms confirmed in common/scripted_triggers
    (is_gestalt, is_hive_empire, is_machine_empire, is_regular_empire, is_fallen_empire*, is_wilderness_empire) and the
    fallen_empire_* country flags of common/fallen_empires; a player empire is never a fallen empire."""
    if not isinstance(val, str):
        return None
    if key == 'exists':
        return True if val == 'owner' else None
    if key in ('has_valid_civic', 'has_civic'):
        # has_valid_civic = has the civic AND it is validated (game trigger doc): lacking it decides False, having it does
        # not decide True (validity is not in the save)
        civ = emp.get('civics')
        if civ is None:
            return None
        if val not in civ:
            return False
        return True if key == 'has_civic' else None
    if key in ('has_authority', 'has_country_flag', 'has_ethic'):
        if key == 'has_authority':
            r = None if emp['authority'] is None else emp['authority'] == val
        elif key == 'has_country_flag':
            r = False if _FALLEN_FLAG.match(val) else None
        else:
            r = (val in emp['ethics']) if (val == _GESTALT_ETHIC and emp['ethics'] is not None) else None
        return r
    if val not in ('yes', 'no'):
        return None
    if key in ('is_gestalt', 'is_regular_empire'):
        r = None if emp['ethics'] is None else ((_GESTALT_ETHIC in emp['ethics']) == (key == 'is_gestalt'))
    elif key == 'is_hive_empire':
        r = None if emp['authority'] is None else emp['authority'] == 'auth_hive_mind'
    elif key == 'is_machine_empire':
        r = None if emp['authority'] is None else emp['authority'] == 'auth_machine_intelligence'
    elif key == 'is_wilderness_empire':
        r = None if emp['origin'] is None else emp['origin'] == 'origin_wilderness'
    elif _FALLEN.match(key):
        r = False
    else:
        return None
    return r if (r is None or val == 'yes') else not r


def _combine(op: str, acc: list):
    t = sum(1 for x in acc if x is True)
    f = sum(1 for x in acc if x is False)
    if op == 'AND':
        return False if f else (True if t == len(acc) else None)
    if op == 'OR':
        return True if t else (False if acc and f == len(acc) else None)
    if op == 'NOR':
        return False if t else (True if acc and f == len(acc) else None)
    if op == 'NAND':
        return True if f else (False if acc and t == len(acc) else None)
    # NOT: one child negates; several are NOR or NAND, which agree only when all children are alike
    if len(acc) == 1:
        return None if acc[0] is None else not acc[0]
    return False if acc and t == len(acc) else (True if acc and f == len(acc) else None)


def _entries(node) -> list:
    if isinstance(node, dict):
        return [(k, x) for k, v in node.items() if k != '_values' for x in _each(v)]
    return [('?', x) for x in _each(node)]


def evaluate(node, empire):
    """True / False / None (unknown) for a parsed trigger block against `empire` ({'authority', 'ethics', ['origin']});
    None when the empire is not given. Iterative: an explicit stack of [op, entries, pos, results]."""
    emp = _empire(empire)
    if emp is None:
        return None
    stack = [['AND', _entries(node), 0, []]]
    while True:
        fr = stack[-1]
        op, ents, pos, acc = fr
        if pos < len(ents):
            fr[2] += 1
            k, v = ents[pos]
            if isinstance(v, dict) and k in _OPS:
                stack.append(['AND' if k == 'owner' else k, _entries(v), 0, []])
            elif isinstance(v, str):
                acc.append(_atom(k, v, emp))
            else:
                acc.append(None)
            continue
        val = _combine(op, acc)
        stack.pop()
        if not stack:
            return val
        stack[-1][3].append(val)


def empire_label(empire) -> str:
    emp = _empire(empire)
    if emp is None:
        return 'not evaluated: empire type unknown, conditionals keep their trigger text'
    auth = emp['authority']
    if auth == 'auth_hive_mind':
        kind = 'hive'
    elif auth == 'auth_machine_intelligence':
        kind = 'machine'
    elif emp['ethics'] is not None and _GESTALT_ETHIC in emp['ethics']:
        kind = 'gestalt'
    elif emp['ethics'] is not None:
        kind = 'regular'
    else:
        kind = 'unknown type'
    return f'{kind} ({auth})' if auth else kind


class _Walk:
    def __init__(self, game_dir, fvars, gvars):
        self.gd, self.fv, self.gv = game_dir, fvars, gvars
        self.jobs: dict[tuple, dict] = {}     # when-tuple -> {job: amount}
        self.upkeep: dict[tuple, dict] = {}   # when-tuple -> {resource: amount}
        self.dmax: dict[tuple, dict] = {}     # when-tuple -> {district type: max districts added}
        self.nodes: dict[str, object] = {}    # rendered when text -> parsed trigger

    def _add(self, store, when: tuple, key: str, amount: float):
        d = store.setdefault(when, {})
        d[key] = d.get(key, 0) + amount

    def _expand(self, block: dict, depth: int):
        if depth > _MAX_DEPTH:
            raise _Unresolved('inline scripts nested too deeply')
        args = {k: v for k, v in block.items() if k != 'script'}
        name = block.get('script')
        if not isinstance(name, str):
            raise _Unresolved('inline_script without a script name')
        return _inline_tree(self.gd, name, args)

    def jobs_in(self, node, when: tuple, depth: int = 0):
        """job_<x>_add terms under `node`, grouped by the triggers above them. Explicit stack of (block, when, depth)."""
        stack = [(node, when, depth)]
        while stack:
            cur, w0, d = stack.pop()
            if not isinstance(cur, dict):
                continue
            todo = []
            for k, v in cur.items():
                for x in _each(v):
                    if k == 'inline_script' and isinstance(x, dict):
                        todo.append((self._expand(x, d + 1), w0, d + 1))
                    elif k == 'triggered_planet_modifier' and isinstance(x, dict):
                        t = _potential_text(x.get('potential')) if 'potential' in x else None
                        if t:
                            self.nodes[t] = _potential_node(x['potential'])
                        w = w0 + ((t,) if t else ())
                        todo.append(({a: b for a, b in x.items() if a != 'potential'}, w, d))
                    elif k in ('planet_modifier', 'modifier') and isinstance(x, dict):
                        todo.append((x, w0, d))
                    elif _JOB_KEY.match(k):
                        self._add(self.jobs, w0, k[:-4], _value(x, self.fv, self.gv))
                    elif _DISTRICT_MAX_KEY.match(k):
                        self._add(self.dmax, w0, _DISTRICT_MAX_KEY.match(k).group(1), _value(x, self.fv, self.gv))
            stack.extend(reversed(todo))

    def upkeep_in(self, node, when: tuple, depth: int = 0):
        """Upkeep terms of a `resources` block, grouped by their trigger. Explicit stack of (block, when, depth)."""
        stack = [(node, when, depth)]
        while stack:
            cur, w0, d = stack.pop()
            if not isinstance(cur, dict):
                continue
            todo = []
            for k, v in cur.items():
                for x in _each(v):
                    if k == 'inline_script' and isinstance(x, dict):
                        todo.append((self._expand(x, d + 1), w0, d + 1))
                    elif k == 'upkeep' and isinstance(x, dict):
                        t = _render(x['trigger']) if 'trigger' in x else None
                        if t is not None:
                            self.nodes[t] = x['trigger']
                        w = w0 + ((t,) if t is not None else ())
                        for rk, rv in x.items():
                            if rk == 'trigger':
                                continue
                            if rk in ('mult', 'multiplier'):
                                raise _Unresolved('upkeep has a multiplier')
                            self._add(self.upkeep, w, rk, _value(rv, self.fv, self.gv))
            stack.extend(reversed(todo))


def _clean(n: float):
    return int(n) if float(n).is_integer() else round(n, 6)


def _decide(groups: dict, nodes: dict, empire) -> tuple[dict, dict]:
    """Split {when-tuple: amounts} into (merged amounts of decided-true groups incl. the unconditional one, the groups
    still unknown). Decided-false groups are dropped. Without an empire nothing is decided."""
    base: dict = dict(groups.get((), {}))
    left: dict = {}
    for wh, amounts in groups.items():
        if not wh:
            continue
        r = _combine('AND', [evaluate(nodes[t], empire) for t in wh]) if _empire(empire) is not None else None
        if r is True:
            for k, a in amounts.items():
                base[k] = base.get(k, 0) + a
        elif r is None:
            left[wh] = amounts
    return base, left


def _one(game_dir, c: dict, key: str, empire=None) -> dict:
    hit = c['defs'].get(key)
    if hit is None:
        why = 'building definition not found in common/buildings'
        if c['errors']:
            why += ' (' + '; '.join(c['errors'].values()) + ')'
        return {'job_info_unresolved': why}
    block, fvars = hit
    w = _Walk(game_dir, fvars, c['vars'])
    try:
        w.jobs_in(block, ())
        for res in _each(block.get('resources', {})):
            w.upkeep_in(res, ())
    except _Unresolved as e:
        return {'job_info_unresolved': str(e)}
    jobs, jleft = _decide(w.jobs, w.nodes, empire)
    ups, uleft = _decide(w.upkeep, w.nodes, empire)
    out: dict = {'jobs_added': {j: _clean(a) for j, a in jobs.items()}}
    cond = [{'jobs': {j: _clean(a) for j, a in js.items()}, 'when': _when(list(wh))} for wh, js in jleft.items()]
    if cond:
        out['jobs_conditional'] = cond
    out['upkeep'] = {r: _clean(a) for r, a in ups.items()}
    dmax, _dleft = _decide(w.dmax, w.nodes, empire)
    if dmax:   # raises a per-type district cap only: no use on a colony at its total district cap (minister 2224.05)
        out['district_max_add'] = {t: _clean(a) for t, a in dmax.items()}
    ucond = [{'upkeep': {r: _clean(a) for r, a in us.items()}, 'when': _when(list(wh))} for wh, us in uleft.items()]
    if ucond:
        out['upkeep_conditional'] = ucond
    if _empire(empire) is None:
        out['adds_jobs'] = bool(out['jobs_added'] or cond)
    else:
        out['adds_jobs'] = True if out['jobs_added'] else ('conditional' if cond else False)
    return out


def describe(keys, game_dir, empire=None) -> dict:
    """{building key: row fields (jobs_added, [jobs_conditional], upkeep, [upkeep_conditional], adds_jobs) or
    {job_info_unresolved: reason}}. Never raises. `empire` = {'authority', 'ethics': [..], ['origin']} of the player: the
    empire-type triggers are then decided (true ones merged into jobs_added / upkeep, false dropped, undecidable kept as
    conditional, adds_jobs True / False / 'conditional'); without it the old shape (adds_jobs a bool) is kept."""
    keys = list(keys)
    try:
        c = _load(game_dir)
    except Exception as e:  # noqa: BLE001 - game dir missing / unreadable
        why = f'game definition files unreadable ({type(e).__name__})'
        return {k: {'job_info_unresolved': why} for k in keys}
    res = {}
    for k in keys:
        try:
            res[k] = _one(game_dir, c, k, empire)
        except Exception as e:  # noqa: BLE001
            res[k] = {'job_info_unresolved': f'definition could not be read ({type(e).__name__})'}
    return res
