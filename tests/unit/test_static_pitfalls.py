"""Static checks for pitfalls we already hit once. Each test names the incident it guards against.

Rule (user, 2026-12-02): every code pitfall becomes a check here instead of a note in memory / CLAUDE.md.
These tests read source files only - no game, no bridge, no imports of game-dependent code.
"""
import ast
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PKG = ROOT / 'mcp_server' / 'stellaris_mcp'
REGISTRY_SRC = PKG / 'actions_registry.py'
ACTION_SRCS = sorted(p for p in PKG.glob('actions_*.py') if p != REGISTRY_SRC)  # actions_core / actions_<domain> (split 2026-12-02); the facade has no actions
IPC_SRC = ROOT / 'native' / 'src' / 'ipc.cpp'
SIG_SRC = ROOT / 'native' / 'src' / 'signatures.h'
SCRIPTS = ROOT / '.claude' / 'skills' / 'stellaris-minister' / 'scripts'
WRITE_MARK = '会改动游戏'
LOCAL_MARK = '只记在本地文件'  # actions that only change local state files the minister's scripts act on


def _py_sources():
    for d in (PKG, ROOT / 'tools', SCRIPTS):
        yield from d.rglob('*.py')


def _ipc_ops() -> set:
    return set(re.findall(r'op->second\.str == "([a-z_]+)"', IPC_SRC.read_text(encoding='utf-8')))


# ---- 1. action modules: top-level names ----
def _top_level_names(path) -> list:
    out = []
    for node in ast.parse(path.read_text(encoding='utf-8')).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.append(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            out += [n.id for t in targets for n in ast.walk(t) if isinstance(n, ast.Name)]
    return out


def test_no_duplicate_top_level_names():
    """2026-12-01: system_survey's new _founder_species(s) silently replaced the army tools' _founder_species(ctx).
    Checked across all action modules: actions_registry re-exports every part's names, so a duplicate in two parts
    would silently shadow one of them for callers of actions_registry.<name>."""
    names = [n for f in ACTION_SRCS for n in _top_level_names(f)]
    dups = [n for n, c in Counter(names).items() if c > 1]
    assert not dups, f'duplicate top-level names across actions_*.py (one silently wins in the facade): {dups}'


def test_action_names_unique():
    """Two @action registrations with the same name: the later import silently replaces the earlier one."""
    names = [a[0] for a in _actions()]
    dups = [n for n, c in Counter(names).items() if c > 1]
    assert not dups, f'duplicate action names: {dups}'


def test_facade_lists_every_action_module():
    """actions_registry.PARTS decides what gets imported / reloaded; a module missing there never registers its actions."""
    src = REGISTRY_SRC.read_text(encoding='utf-8')
    parts = set(re.findall(r"'(actions_[a-z_]+)'", re.search(r'PARTS = \[(.*?)\]', src, re.S).group(1)))
    missing = {f.stem for f in ACTION_SRCS} - parts
    assert not missing, f'action modules missing from actions_registry.PARTS: {sorted(missing)}'


# ---- 2. pipe ops used from Python must exist in the DLL ----
def test_pipe_ops_exist_in_ipc():
    """A misspelled / renamed op only fails at runtime with 'unknown op' (e.g. fleet_stance called with the wrong name)."""
    ops = _ipc_ops()
    pipe_src = (PKG / 'pipe.py').read_text(encoding='utf-8')
    used = {}
    for f in _py_sources():
        for m in re.finditer(r"\.request\(\s*['\"]([a-z_]+)['\"]", f.read_text(encoding='utf-8')):
            used.setdefault(m.group(1), set()).add(f.relative_to(ROOT).as_posix())
    used.update({op: {'pipe.py'} for op in re.findall(r"self\.request\(\s*['\"]([a-z_]+)['\"]", pipe_src)})
    missing = {op: sorted(files) for op, files in used.items() if op not in ops}
    assert not missing, f'pipe ops used in Python but not handled in native/src/ipc.cpp: {missing}'


# ---- 3. signatures.h ----
def test_signatures_inside_namespace_and_unique():
    """2026-12-02: signatures appended after the closing '}  // namespace bridge::sig' compiled into the global namespace;
    kCdGlobal was defined twice (rename to kCivicDbGlobal)."""
    text = SIG_SRC.read_text(encoding='utf-8')
    close = text.rfind('}  // namespace bridge::sig')
    assert close != -1, 'closing tag "}  // namespace bridge::sig" not found'
    tail = text[close:]
    assert 'constexpr' not in tail, 'constants defined after the closing tag of namespace bridge::sig'
    names = re.findall(r'inline constexpr [^=]*?\b(k[A-Za-z0-9_]+)\s*=', text)
    dups = [n for n, c in Counter(names).items() if c > 1]
    assert not dups, f'signature constants defined twice: {dups}'


# ---- 4. hot reload must know every module ----
def test_reload_order_covers_package():
    """server.py reloads only modules listed in _RELOAD_ORDER; an unlisted module keeps running old code until reconnect."""
    src = (PKG / 'server.py').read_text(encoding='utf-8')
    m = re.search(r'_RELOAD_ORDER = \[(.*?)\]', src, re.S)
    listed = set(re.findall(r"'([a-z_]+)'", m.group(1)))
    # actions_* parts are reloaded by the actions_registry facade (server.py watches their mtimes)
    modules = {p.stem for p in PKG.glob('*.py')} - {'server', '__init__', '__main__'} - {f.stem for f in ACTION_SRCS}
    missing = modules - listed
    assert not missing, f'modules missing from server._RELOAD_ORDER (hot reload will not pick them up): {sorted(missing)}'


# ---- 5. minister scripts print Chinese ----
def test_scripts_force_utf8_stdout():
    """2210: minister scripts crashed with UnicodeEncodeError on the cp1252 console when printing Chinese."""
    bad = []
    for f in sorted(SCRIPTS.glob('*.py')):
        t = f.read_text(encoding='utf-8')
        if 'print(' in t and 'reconfigure(' not in t:
            bad.append(f.name)
    assert not bad, f'scripts that print without sys.stdout.reconfigure(encoding="utf-8"): {bad}'


# ---- 6. fog of war ----
FOG_FALSE_ALLOWED = {'war_watch.py', 'gamestate.py', 'server.py', 'console.py'}


def test_fog_false_only_in_whitelisted_files():
    """Fair play: Snapshot(fog=False) reads everything in the save. war_watch.py uses it but filters to our vision
    (it once printed enemy fleet destinations - removed 2026-12-02). New uses must be reviewed and whitelisted."""
    bad = []
    for f in _py_sources():
        if f.name in FOG_FALSE_ALLOWED:
            continue
        for node in ast.walk(ast.parse(f.read_text(encoding='utf-8'))):
            if isinstance(node, ast.keyword) and node.arg == 'fog' and isinstance(node.value, ast.Constant) and node.value.value is False:
                bad.append(f.relative_to(ROOT).as_posix())
    assert not bad, f'fog=False outside the reviewed whitelist {sorted(FOG_FALSE_ALLOWED)}: {bad}'


# ---- 7. actions ----
def _actions():
    """[(name, description, declared params, function node)] from @action(...) decorators, via AST."""
    out = []
    nodes = [n for f in ACTION_SRCS for n in ast.parse(f.read_text(encoding='utf-8')).body]
    for node in nodes:
        if not isinstance(node, ast.FunctionDef):
            continue
        for d in node.decorator_list:
            if isinstance(d, ast.Call) and getattr(d.func, 'id', None) == 'action':
                name = d.args[0].value
                desc = ''.join(c.value for c in ast.walk(d.args[1]) if isinstance(c, ast.Constant) and isinstance(c.value, str))
                params = set()
                for kw in d.keywords:
                    if kw.arg == 'params' and isinstance(kw.value, ast.Dict):
                        params = {k.value for k in kw.value.keys if isinstance(k, ast.Constant)}  # set of names
                out.append((name, desc, params, node))
    return out


def test_action_params_match_signature():
    """run_action passes params straight to the function: a documented param the function does not take fails at runtime
    (2026-12-02: growth_levers {planet_id} -> hidden TypeError); an undocumented param is invisible to the minister."""
    problems = []
    for name, _desc, params, fn in _actions():
        args = [a.arg for a in fn.args.args[1:]] + [a.arg for a in fn.args.kwonlyargs]
        extra_doc = params - set(args)
        if extra_doc:
            problems.append(f'{name}: documented but not accepted: {sorted(extra_doc)}')
    assert not problems, 'action params out of sync with signatures:\n' + '\n'.join(problems)


# Ops that change no game state (save_game only writes a save file)
NON_GAME_OPS = {'save_game'}
# (op, keyword) pairs: the op is a pure read when called without that keyword (reform_civics without civics = read current civics)
READ_WITHOUT_KW = {('reform_civics', 'civics')}
READ_OPS = {'build_dry_batch', 'can_adopt_traditions', 'diplo_pending', 'empire_stats', 'fleets_live', 'game_info', 'lifecycle_status',
            'list_popups', 'ping', 'policy_names', 'recent_commands', 'research_queues', 'status', 'tradition_cost', 'wait_events',
            'wars_live', 'ascension_info', 'automation_state', 'record_commands', 'galactic_community', 'exec_console', 'reload_core',
            'diplo_windows', 'agenda_state', 'building_state', 'habitability'}


def test_write_actions_are_marked():
    """Actions that send a write command must say 会改动游戏 so they get the before/after save check
    (2026-12-01: build_outpost lost dry_run and really built; a refused-at-execution order went unnoticed)."""
    write_ops = _ipc_ops() - READ_OPS - NON_GAME_OPS
    problems = []
    for name, desc, _params, fn in _actions():
        if WRITE_MARK in desc:
            continue
        for call in ast.walk(fn):
            if not (isinstance(call, ast.Call) and getattr(call.func, 'attr', None) == 'request' and call.args
                    and isinstance(call.args[0], ast.Constant) and call.args[0].value in write_ops):
                continue
            dry = next((k.value for k in call.keywords if k.arg == 'dry_run'), None)
            if isinstance(dry, ast.Constant) and dry.value is True:
                continue  # validation-only call
            kws = {k.arg for k in call.keywords}
            if any(op == call.args[0].value and kw not in kws for op, kw in READ_WITHOUT_KW):
                continue  # read form of the op
            problems.append(f'{name}: calls write op {call.args[0].value!r} without the {WRITE_MARK} marker')
    assert not problems, '\n'.join(problems)


def test_actions_that_press_keys_or_click_are_marked():
    """2026-12-14: close_start_screen posts RETURN to the game window ("accept" in many windows) but carried no
    会改动游戏 marker, so a sweep over the read-only actions ran it on a campaign in progress. Anything that posts a key
    or clicks in the game window is a write."""
    problems = []
    for name, desc, _params, fn in _actions():
        if WRITE_MARK in desc:
            continue
        for n in ast.walk(fn):
            if isinstance(n, ast.Attribute) and (n.attr in ('post_key', 'click')
                                                 or isinstance(n.value, ast.Name) and n.value.id == 'game_ui'):
                problems.append(f'{name}: sends input to the game window ({n.attr}) without the {WRITE_MARK} marker')
                break
    assert not problems, '\n'.join(problems)


# ---- 8. anti-patterns: recursion, wild pointers (user, 2026-12-02: "把野指针 递归这种 anti pattern 全禁掉") ----
import sys as _sys  # noqa: E402

_sys.path.insert(0, str(Path(__file__).resolve().parent))
import cpp_scan  # noqa: E402

CPP_FILES = sorted((ROOT / 'native' / 'src').glob('*.cpp'))
# Functions that dereference memory we own (not game memory), so they need no SEH guard; keep the reason next to each.
UNGUARDED_DEREF_OK = {
    ('game.cpp', 'pdx_string_plain'): 'reads PdxString objects built by our own pdx_string_make',
    ('empire.cpp', 'init'): 'reads signature bytes from the stellaris.exe image (always mapped)',
    ('empire.cpp', 'db_find_unguarded'): 'only called from db_find, which wraps it in __try',
}
# Pointer members that cannot take a default initializer (union aliasing a buffer, layout mirrors a game type)
UNINIT_POINTER_OK = {('game.cpp', 'char* ptr')}
DELETE_OK = {'delete_obj'}  # calls the game's own virtual destructor on objects we created


def _cpp(f):
    return cpp_scan.strip(f.read_text(encoding='utf-8'))


def test_cpp_no_recursion():
    """No recursion in the injected DLL: it runs on the game's main thread with the game's stack."""
    found = []
    for f in CPP_FILES:
        for cyc in cpp_scan.cycles(cpp_scan.call_graph(cpp_scan.functions(_cpp(f)))):
            found.append(f'{f.name}: {cyc}')
    assert not found, 'recursive call cycles in native code:\n' + '\n'.join(found)


def test_cpp_game_memory_reads_are_seh_guarded():
    """Every function that dereferences raw memory (*reinterpret_cast<...>) must have __try, or be called (within its file)
    only from guarded functions. 2026-12-02: declare_war / save_game / claim_system / the EnqueueCommand detour read game
    memory unguarded - a stale pointer there crashes the game instead of returning an error."""
    bad = []
    for f in CPP_FILES:
        fs = cpp_scan.functions(_cpp(f))
        graph = cpp_scan.call_graph(fs)
        callers = {}
        for a, cs in graph.items():
            for c in cs:
                callers.setdefault(c, set()).add(a)
        guarded = {n for n, b in fs if '__try' in b}
        changed = True
        while changed:
            changed = False
            for n, _ in fs:
                cs = callers.get(n, set())
                if n not in guarded and cs and all(c in guarded for c in cs):
                    guarded.add(n)
                    changed = True
        for n, b in fs:
            if '*reinterpret_cast<' in b.replace(' ', '') and n not in guarded and (f.name, n) not in UNGUARDED_DEREF_OK:
                bad.append(f'{f.name}:{n}')
    assert not bad, f'raw memory dereference outside any __try call chain: {sorted(set(bad))}'


def test_cpp_no_uninitialized_pointers():
    """Wild pointers: every raw pointer variable / member gets an initializer (= nullptr or a value)."""
    bad = []
    for f in CPP_FILES:
        for m in re.finditer(r'^\s*(?:const\s+)?[A-Za-z_][\w:]*\s*\*+\s*(\w+)\s*;', _cpp(f), re.M):
            decl = ' '.join(m.group(0).split()).rstrip(';')
            if (f.name, decl) not in UNINIT_POINTER_OK:
                bad.append(f'{f.name}: {decl}')
    assert not bad, f'uninitialized raw pointers: {bad}'


def test_cpp_no_delete_or_free_of_game_objects():
    """We never own game objects: freeing one corrupts the game heap. Only delete_obj (game's virtual destructor on
    objects we created ourselves) is allowed."""
    bad = []
    for f in CPP_FILES:
        t = _cpp(f)
        for m in re.finditer(r'(?<![\w.>])(delete|free|HeapFree)\b\s*[\[(]?', t):
            line = t[m.start():t.find('\n', m.start())].strip()
            if not any(ok in line for ok in DELETE_OK):
                bad.append(f'{f.name}: {line[:60]}')
    assert not bad, f'delete / free in native code: {bad}'


def _py_recursion(path):
    """Cycles in one file's call graph: plain-name calls between functions, and self.m(...) between the methods of a class
    (2026-12-18: two recursive walker methods in building_defs.py passed the name-only scan)."""
    tree = ast.parse(path.read_text(encoding='utf-8'))
    graph = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            calls = {c.func.id for c in ast.walk(node) if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)}
            graph.setdefault(node.name, set()).update(calls)
    names = set(graph)
    graph = {k: {c for c in v if c in names} for k, v in graph.items()}
    for cls in ast.walk(tree):
        if not isinstance(cls, ast.ClassDef):
            continue
        methods = {m.name: m for m in cls.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))}
        for name, m in methods.items():
            calls = {c.func.attr for c in ast.walk(m)
                     if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)
                     and isinstance(c.func.value, ast.Name) and c.func.value.id in ('self', 'cls') and c.func.attr in methods}
            graph[f'{cls.name}.{name}'] = {f'{cls.name}.{c}' for c in calls}
    return cpp_scan.cycles(graph)


def test_recursion_scan_sees_methods(tmp_path):
    """The scan must catch self.m() -> self.m() (directly and through another method), not only plain functions."""
    f = tmp_path / 'm.py'
    f.write_text('class W:\n    def a(self, n):\n        return self.b(n)\n    def b(self, n):\n        return self.a(n - 1)\n'
                 '    def c(self):\n        return self.d()\n    def d(self):\n        return 1\n', encoding='utf-8')
    cyc = _py_recursion(f)
    assert cyc and any('W.a' in str(c) for c in cyc), cyc
    assert not any('W.c' in str(c) or 'W.d' in str(c) for c in cyc), cyc


def _actions_recursion():
    """Call graph over all action modules together; actions_<x>.f(...) counts as a call to f (names are unique across parts)."""
    graph = {}
    for f in ACTION_SRCS:
        for node in ast.walk(ast.parse(f.read_text(encoding='utf-8'))):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                calls = set()
                for c in ast.walk(node):
                    if isinstance(c, ast.Call) and isinstance(c.func, ast.Name):
                        calls.add(c.func.id)
                    elif (isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute) and isinstance(c.func.value, ast.Name)
                          and c.func.value.id.startswith('actions_')):
                        calls.add(c.func.attr)
                graph.setdefault(node.name, set()).update(calls)
    names = set(graph)
    return cpp_scan.cycles({k: {c for c in v if c in names} for k, v in graph.items()})


# Found on 2026-12-18 when the scan learnt self.m() calls: trigger evaluators over game script definitions (civics,
# authorities, species traits), which nest a handful of levels - not the deep save trees the rule is about. Frozen:
# nothing may be added here; convert them to explicit stacks when one of these files is next reworked.
_KNOWN_RECURSIVE_METHODS = {
    "mcp_server/stellaris_mcp/actions_government.py: ['_CountryTriggers.block']",
    "mcp_server/stellaris_mcp/actions_government.py: ['_GovCond._vals']",
    "mcp_server/stellaris_mcp/actions_government.py: ['_GovCond.block']",
    "mcp_server/stellaris_mcp/actions_species.py: ['_SpeciesTriggers.country']",
    "mcp_server/stellaris_mcp/actions_species.py: ['_SpeciesTriggers.block']",
}


def test_python_no_recursion():
    """No recursion in our Python either (deep save trees made recursive walkers risky; use explicit stacks)."""
    found = [f'actions_*.py: {cyc}' for cyc in _actions_recursion()]
    for f in _py_sources():
        for cyc in _py_recursion(f):
            found.append(f'{f.relative_to(ROOT).as_posix()}: {cyc}')
    found = [x for x in found if x not in _KNOWN_RECURSIVE_METHODS]
    assert not found, 'recursive call cycles in Python:\n' + '\n'.join(found)


# ---- 9. actions that write local state must say so ----
_FILE_WRITE_ATTRS = {'write_text', 'write_bytes', 'unlink', 'dump'}


def _writes_local_state(fn) -> bool:
    for c in ast.walk(fn):
        if not isinstance(c, ast.Call):
            continue
        f = c.func
        if isinstance(f, ast.Attribute) and f.attr in _FILE_WRITE_ATTRS:
            return True
        if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id == 'watchlist' and f.attr in ('add', 'remove'):
            return True
        if isinstance(f, ast.Name) and f.id == 'open' and any(isinstance(a, ast.Constant) and isinstance(a.value, str)
                                                              and set(a.value) & set('wax') for a in c.args[1:2]):
            return True
    return False


def test_local_state_writers_are_marked():
    """2026-12-02: set_pursuit_leash only writes leashes.json, so it carried no write marker; the read-only smoke test called it
    with sample params, leashed fleet 3 to Sol, and war_loop kept ordering the fleet home. Every action that writes a file must
    carry WRITE_MARK or LOCAL_MARK so the smoke test (and readers) know it is not a pure read."""
    bad = [name for name, desc, _p, fn in _actions()
           if _writes_local_state(fn) and WRITE_MARK not in desc and LOCAL_MARK not in desc]
    assert not bad, f'actions writing local files without {WRITE_MARK!r} / {LOCAL_MARK!r} in the description: {bad}'


def test_surveyed_by_read_only_in_hint():
    """2422.12 (minister): system_survey / border_map called surveyed planets unsurveyed. The save's planet `surveyed_by` holds
    ONE country (the first surveyor), not the set of everyone who surveyed it; membership tests like `me in surveyed_by` are
    wrong. Read it only through Snapshot.planet_surveyed_hint (or ask the game: actions_expansion._game_survey_status)."""
    bad = []
    for f in _py_sources():
        for i, line in enumerate(f.read_text(encoding='utf-8').splitlines(), 1):
            if "get('surveyed_by')" in line and not (f.name == 'gamestate.py' and ('return bool(_as_list(' in line or 'by = [str(x) for x in _as_list(' in line)):
                bad.append(f'{f.relative_to(ROOT).as_posix()}:{i}')
    assert not bad, f'read surveyed_by via Snapshot.planet_surveyed_hint: {bad}'


def test_system_not_fully_surveyed_does_not_blank_its_planets():
    """2201.09 (minister, campaign 9): system_survey listed every body of a half-surveyed system as surveyed=false for
    eight months. _game_survey_status answers per SYSTEM: False = "the game would still accept a survey order here", which
    says nothing about a single planet. Only True may override the per-planet save hint."""
    src = (PKG / 'actions_expansion.py').read_text(encoding='utf-8')
    lines = [ln.strip() for ln in src.splitlines() if re.match(r'\s*surveyed = ', ln) and 'game_surveyed' in ln]
    assert lines, 'the per-planet surveyed line of _system_intel was not found'
    for ln in lines:
        assert 'game_surveyed is True or s.planet_surveyed_hint(p)' in ln, ln


def test_no_hardcoded_rva_tables_in_python():
    """2451 (minister): the diplomatic action table keyed by v4.6.0 vtable RVAs went stale after the 4.6.1 update and every
    proposal showed as unknown. Addresses in Python must come from the installed exe (actions_diplomacy.action_vtbl_names) or
    the bridge; string literals like '0x2599e68' are only allowed in the documented fallback table."""
    allowed = {'actions_diplomacy.py'}
    rx = re.compile(r"""['"]0x2[0-9a-f]{6}['"]""")
    bad = []
    for f in _py_sources():
        if f.name in allowed:
            continue
        for i, line in enumerate(f.read_text(encoding='utf-8').splitlines(), 1):
            if rx.search(line) and not line.lstrip().startswith('#'):
                bad.append(f'{f.relative_to(ROOT).as_posix()}:{i}')
    assert not bad, f'hard-coded RVA literals (go stale on game updates): {bad}'


def test_subprocesses_do_not_open_console_windows():
    """User 2483: "a terminal keeps appearing on my screen". tools/watchlist.py started its background refresh with
    DETACHED_PROCESS; the venv python.exe is a launcher, and the real python.exe it starts got a new visible console.
    Every subprocess call in our Python passes creationflags with CREATE_NO_WINDOW and never uses DETACHED_PROCESS.
    Exception: launching the game / explorer.exe (GUI programs, and the explorer launch must stay outside our job)."""
    allowed = {('mcp_server/stellaris_mcp/actions_lifecycle.py', 'explorer.exe'), ('tools/launch_game.py', 'gdpr'),
               ('tools/reload_core.py', 'health_check')}  # run from a shell; the child shares that console
    bad = []
    files = [p for d in ('mcp_server', 'tools', '.claude/skills/stellaris-minister/scripts') for p in (ROOT / d).rglob('*.py')]
    for p in files:
        rel = p.relative_to(ROOT).as_posix()
        if rel.startswith('tools/re/'):
            continue  # offline RE helpers, run by hand from a terminal
        src = p.read_text(encoding='utf-8')
        if 'DETACHED_PROCESS' in src or '0x00000008' in src:
            bad.append(f'{rel}: DETACHED_PROCESS')
        for node in ast.walk(ast.parse(src)):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ('Popen', 'run', 'call')
                    and isinstance(node.func.value, ast.Name) and node.func.value.id == 'subprocess'):
                seg = ast.get_source_segment(src, node) or ''
                if 'CREATE_NO_WINDOW' not in seg and not any(rel == f and tok in seg for f, tok in allowed):
                    bad.append(f'{rel}:{node.lineno}: subprocess.{node.func.attr} without CREATE_NO_WINDOW')
    assert not bad, '\n'.join(bad)


def test_nothing_takes_the_focus_from_the_user():
    """User 2026-12-14: "whenever game is made active it interrupts my typing". new_game brought the game to the
    foreground to click, load_game restored it with SW_RESTORE (which activates). Input goes to the game as posted
    messages (keyboard.post_key, game_ui.click); windows are shown with SW_SHOWNOACTIVATE / SW_SHOWNA.
    Allowed: keyboard.focus (the M0 SendInput fallback, STELLARIS_TRIGGER=keyboard) and the full-screen launch."""
    allowed = {('mcp_server/stellaris_mcp/keyboard.py', 'focus'), ('mcp_server/stellaris_mcp/keyboard.py', 'run_console_line'),
               ('tools/launch_game.py', 'place')}
    activating = {'SetForegroundWindow', 'SetActiveWindow', 'SetFocus', 'BringWindowToTop', 'SwitchToThisWindow'}
    bad = []
    files = [p for d in ('mcp_server', 'tools', '.claude/skills/stellaris-minister/scripts') for p in (ROOT / d).rglob('*.py')]
    for p in files:
        rel = p.relative_to(ROOT).as_posix()
        if rel.startswith('tools/re/'):
            continue
        src = p.read_text(encoding='utf-8')
        for fn in [n for n in ast.walk(ast.parse(src)) if isinstance(n, ast.FunctionDef)]:
            if (rel, fn.name) in allowed:
                continue
            for node in ast.walk(fn):
                if not isinstance(node, ast.Call):
                    continue
                name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, 'id', '')
                if name in activating or name == 'focus':
                    bad.append(f'{rel}:{node.lineno}: {name} in {fn.name}')
                elif name == 'ShowWindow':
                    seg = ast.get_source_segment(src, node) or ''
                    if any(tok in seg for tok in ('SW_HIDE', 'SW_SHOWNA', 'SW_SHOWNOACTIVATE')):
                        continue
                    bad.append(f'{rel}:{node.lineno}: ShowWindow that activates in {fn.name}: {seg}')
    assert not bad, '\n'.join(bad)


def test_timelapse_never_activates_moves_or_shows_a_window():
    """The timelapse recorder captures the game window with PrintWindow and the renderer runs in a hidden Electron
    window: neither may take the focus, move, resize or show anything (a closing window hands the foreground to the
    game, whose edge scrolling then moves the map)."""
    py = (ROOT / 'tools' / 'timelapse.py').read_text(encoding='utf-8')
    forbidden = ('SetWindowPos', 'MoveWindow', 'ShowWindow', 'SetForegroundWindow', 'SetActiveWindow', 'SetFocus',
                 'BringWindowToTop', 'AttachThreadInput', 'keybd_event', 'SendInput', 'PostMessage', 'SendMessage')
    assert [t for t in forbidden if t in py] == []
    js_files = sorted((ROOT / 'app').glob('timelapse_*.js'))
    assert [p.name for p in js_files] == ['timelapse_page.js', 'timelapse_render.js']
    for p in js_files:
        src = p.read_text(encoding='utf-8')
        assert not re.search(r'\.(show|focus|showInactive|moveTop|restore|maximize)\(', src), p.name
        assert not re.search(r'\bfocus\s*:\s*true', src), p.name
    main = (ROOT / 'app' / 'timelapse_render.js').read_text(encoding='utf-8')
    assert len(re.findall(r'new BrowserWindow\(', main)) == 1
    assert re.search(r'new BrowserWindow\(\{[^}]*show:\s*false', main, re.S)
    assert 'dialog.showErrorBox = ' in main and "'uncaughtException'" in main


def test_detached_launch_does_not_open_a_console():
    """User 2026-12-14: "focus is stolen a lot". The out-of-job launch wrote a .bat and had explorer open it: measured,
    a Windows Terminal window took the foreground for 0.3 s on every load_game / layout restore. The launch goes
    through a shortcut with show command 7 (minimised, not activated); nothing writes a batch file to run it."""
    bad = []
    files = [p for d in ('mcp_server', 'tools', '.claude/skills/stellaris-minister/scripts') for p in (ROOT / d).rglob('*.py')]
    for p in files:
        rel = p.relative_to(ROOT).as_posix()
        if rel.startswith('tools/re/'):
            continue
        for node in ast.walk(ast.parse(p.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.lower().endswith(('.bat', '.vbs')):
                bad.append(f'{rel}:{node.lineno}: {node.value!r}')
    assert not bad, '\n'.join(bad)
    src = (ROOT / 'mcp_server/stellaris_mcp/actions_lifecycle.py').read_text(encoding='utf-8')
    fn = next(n for n in ast.walk(ast.parse(src)) if isinstance(n, ast.FunctionDef) and n.name == '_write_shortcut')
    assert 'show: int = 7' in (ast.get_source_segment(src, fn) or '') and 'SetShowCmd(show)' in (ast.get_source_segment(src, fn) or '')


def test_research_buffer_is_not_compared_as_stockpile():
    """Paused writes reported 'stockpile physics_research -62.6' (campaign 9, 2202): the research entries of the country
    stockpile are a buffer the game clears on the next payment, not something the write spent."""
    from stellaris_mcp import actions_core
    assert actions_core._is_research_buffer('physics_research')
    assert actions_core._is_research_buffer('society_research')
    assert actions_core._is_research_buffer('engineering_research')
    assert not actions_core._is_research_buffer('unity')
    assert not actions_core._is_research_buffer('minerals')
    src = (ROOT / 'mcp_server' / 'stellaris_mcp' / 'actions_core.py').read_text(encoding='utf-8')
    assert "if not _is_research_buffer(k)}" in src


def test_governor_assignment_is_a_planet_id_not_a_colony_id():
    """list_leaders showed assigned_to {planet, 2264924160} for Earth's governor (campaign 9, 2202.12): a leader's
    location.id is the colony id for type 'planet'. The row must carry the planet id get_planet accepts."""
    from stellaris_mcp import actions_leaders

    class Snap:
        def _colony_to_planet(self):
            return {'2264924160': '3'}

        def _section(self, name):
            return {'planet': {'3': {'name': 'Earth', 'owner': '0'}}} if name == 'planets' else {}

        def player_country_id(self):
            return '0'

    a = actions_leaders._assignment(Snap(), {'type': 'planet', 'id': 2264924160})
    assert a['id'] == 3 and a['colony_id'] == 2264924160 and a['type'] == 'planet'
    assert actions_leaders._assignment(Snap(), {'type': 'ship', 'id': 1611}) == {'type': 'ship', 'id': 1611}
    assert actions_leaders._assignment(Snap(), None) is None
    assert 'id_note' in actions_leaders._assignment(Snap(), {'type': 'planet', 'id': 99})



def test_fleet_listing_shows_the_queued_orders_in_order():
    """Campaign 9, 2205.04: the minister could not tell whether an appended outpost order was still queued, because
    the fleet listings showed the current order only. Queued orders sit in the fleet's `order` block (one key per
    kind, repeats as a list): they must be listed, in order_id sequence, with the target planet and system."""
    from stellaris_mcp.gamestate import Snapshot

    class Snap:
        _order_row = Snapshot._order_row
        _queued_orders = Snapshot._queued_orders

        def _section(self, name):
            return {'planet': {'316': {'name': 'Sirius A', 'coordinate': {'origin': '7'}},
                               '9': {'name': 'Rock', 'coordinate': {'origin': '8'}}}} if name == 'planets' else {}

        def _system_name(self, sid):
            return {'7': 'Sirius', '8': 'Ysum'}.get(str(sid))

    fleet = {'order': {'survey_planet_order': [{'deposit_holder': {'type': '0', 'id': '9'}, 'order_id': '8'},
                                               {'deposit_holder': {'type': '0', 'id': '9'}, 'order_id': '6'}],
                       'build_orbital_station_order': {'deposit_holder': {'type': '0', 'id': '316'}, 'order_id': '7',
                                                       'class': 'shipclass_starbase'}}}
    q = Snap()._queued_orders(fleet)
    assert [r['order'] for r in q] == ['survey_planet_order', 'build_orbital_station_order', 'survey_planet_order']
    assert q[1] == {'order': 'build_orbital_station_order', 'class': 'shipclass_starbase', 'planet_id': 316, 'building': False,
                    'planet': 'Sirius A', 'system': 'Sirius'}
    assert Snap()._queued_orders({}) == []
    # the target of a current order can sit on a nested sub_order
    nested = {'sub_order': {'move_to_system_point_order': {'coordinate': {'origin': '8'}}}}
    assert Snap()._order_row('orbit_planet_order', nested) == {'order': 'orbit_planet_order', 'system': 'Ysum'}
    src = (ROOT / 'mcp_server' / 'stellaris_mcp' / 'actions_fleets.py').read_text(encoding='utf-8')
    assert "'queued_orders'" in src


def test_queued_outpost_that_cannot_be_paid_is_reported(tmp_path, monkeypatch):
    """Campaign 9, 2205: an appended outpost order vanished when its turn came with influence 74 against 75. The checks
    for it existed but 1) a queued outpost with no started outpost to price it from counted as unpriced = no warning,
    2) the dropped-order report went once to whoever asked first and only the war loop asked. Now: a queued outpost is
    priced at least at the defines' base cost, the dropped report is the same for every caller on a snapshot, and the
    peacetime tick (idle_report), the per-turn hook and the outpost action all carry it."""
    from stellaris_mcp import actions_alerts as A

    class Snap:
        def __init__(self, date, order, owned=()):
            self.date, self._order, self._owned = date, order, list(owned)

        def player_country_id(self):
            return 0

        def country(self, _cid):
            return '0', {'fleets_manager': {'owned_fleets': [{'fleet': '409'}]}}

        def _section(self, name):
            if name == 'fleet':
                return {'409': {'ship_class': 'shipclass_constructor', 'name': {'key': 'Amazon'}, 'order': self._order}}
            return {'planet': {'316': {'coordinate': {'origin': '7'}}}} if name == 'planets' else {}

        def owned_system_ids(self):
            return self._owned

        def jumps_from(self, sources):
            return {}

        def system_owner_map(self):
            return {sid: '0' for sid in self._owned}

        def known_system_ids(self):
            return {'7'}

        def known_country_ids(self):
            return {'0'}

        def _system_name(self, sid):
            return {'7': 'Sirius'}.get(str(sid))

    monkeypatch.setattr(A, 'CIV_ORDERS', tmp_path / 'civilian_orders.json')
    monkeypatch.setattr(A, '_EXPANSION_BASE', [75.0])
    monkeypatch.setattr(A, '_OUTPOST_ALLOYS', [100.0])
    monkeypatch.setattr(A.actions_economy, 'economy_state',
                        lambda s: {'stock': {'influence': 74.0, 'alloys': 300.0}, 'net': {'influence': 3.0},
                                   'monthly_trades_effect': {}})
    queued = {'build_orbital_station_order': {'deposit_holder': {'type': '0', 'id': '316'}, 'order_id': '7',
                                              'class': 'shipclass_starbase'}}
    s1 = Snap('2205.07.01', queued)
    qb = A.queued_build_costs(s1)
    assert qb['cost'] == {'influence': 75.0, 'alloys': 100.0} and qb['unpriced'] == 0 and 'shipclass_starbase' in qb['estimated']
    short = A.queued_build_shortfalls(s1)
    assert [w['resource'] for w in short] == ['influence']
    # 2224.01: the hook called the base value a floor ("at least 75") while the game charged 60 under our cost
    # modifiers (dry run accepted at 62). A base value is an estimate in both directions and the text must say so.
    assert 'at least' not in short[0]['text'] and 'about 75' in short[0]['text'] and short[0]['estimated'] is True
    assert 'dry_run' in short[0]['text'] and 'modifiers' in short[0]['text']
    assert A.dropped_civilian_orders(s1) == []
    s2 = Snap('2205.10.01', None)  # the order is gone and Sirius is not ours
    d = A.dropped_civilian_orders(s2)
    assert [(x['fleet_id'], x['planet_id'], x['kind']) for x in d] == [('409', '316', 'outpost')]
    assert A.dropped_civilian_orders(s2) == d, 'a second caller on the same snapshot must see the same drops'
    assert 'influence was 74, alloys 300' in A.dropped_order_text(d[0]) and 'Sirius' in A.construction_text(s2)
    assert 'influence or alloys' in A.dropped_order_text(d[0])
    assert A.dropped_civilian_orders(Snap('2205.10.11', None)) == d, 'still shown a few days later'
    assert A.dropped_civilian_orders(Snap('2205.10.21', None, owned=['7'])) == [], 'built = no longer reported'
    for rel, needle in (('tools/watchlist.py', 'construction_text('),
                        ('mcp_server/stellaris_mcp/actions_reports.py', 'queued_build_shortfalls('),
                        ('mcp_server/stellaris_mcp/actions_expansion.py', 'queue_payment_warning')):
        assert needle in (ROOT / rel).read_text(encoding='utf-8'), rel


def test_planet_build_queue_is_listed_in_build_order():
    """Campaign 9, 2207: get_planet listed a queue's items in item-id order (the dict order of construction.item_mgr),
    the minister read that as the build order and planned around a factory that was in fact second in line. The order
    is construction.queue_mgr.queues[<id>].items; rows carry their position, the item id and when they start."""
    from stellaris_mcp.gamestate import Snapshot

    con = {'queue_mgr': {'queues': {'77': {'items': ['31', '5', '12'], 'simultaneous': '1', 'type': 'planet'}}},
           'item_mgr': {'items': {
               '5': {'queue': '77', 'progress': '0', 'progress_needed': '360', 'resources': {'minerals': '400'},
                     'buildable_planet_building': {'building': 'building_factory_1', 'planet': '60', 'zone': '173'}},
               '12': {'queue': '77', 'progress': '0', 'progress_needed': '240',
                      'buildable_district': {'district': 'district_mining', 'planet': '60'}},
               '31': {'queue': '77', 'progress': '422', 'progress_needed': '480',
                      'buildable_district': {'district': 'district_city', 'planet': '60'}},
               '99': {'queue': '78', 'progress': '0', 'progress_needed': '100'}}}}
    snap = Snapshot.__new__(Snapshot)
    snap._section = lambda name: con if name == 'construction' else {}
    rows = snap.build_queue_rows({'build_queue': '77', 'colony': '60'}, 3)
    assert [r['item_id'] for r in rows] == ['31', '5', '12'], rows
    assert [r['position'] for r in rows] == [1, 2, 3]
    assert [(r['starts_in_days_est'], r['done_in_days_est']) for r in rows] == [(0, 58), (58, 418), (418, 658)], rows
    assert rows[1]['key'] == 'building_factory_1' and rows[1]['zone'] == '173' and rows[1]['cost'] == {'minerals': 400.0}
    assert rows[1]['what']['planet_building']['planet'] == '3', 'the save stores the colony id there: show the planet id'
    assert isinstance(rows[0]['what'], dict), 'an object, not a JSON string'


def test_queue_move_plan_and_its_before_after_check():
    """queue_move (campaign 9, 2207): `position` becomes the game's own commands (top / bottom = one command, otherwise
    single steps), an item that is already there sends nothing, and the save comparison looks at the build ORDER - the
    'queue' counter (what is queued where) is the same before and after a reorder."""
    import pytest
    from stellaris_mcp import actions_core
    from stellaris_mcp.actions_planets import _queue_move_plan as plan

    q = ['31', '5', '12', '40']
    assert plan(q, 12, to='top') == {'move': 'top', 'count': 1, 'from_position': 3, 'to_position': 1, 'expected_order': ['12', '31', '5', '40']}
    assert plan(q, '31', position=3)['move'] == 'down' and plan(q, '31', position=3)['count'] == 2
    assert plan(q, '31', position=3)['expected_order'] == ['5', '12', '31', '40']
    assert plan(q, '40', position=2) == {'move': 'up', 'count': 2, 'from_position': 4, 'to_position': 2, 'expected_order': ['31', '40', '5', '12']}
    assert plan(q, '5', to='up')['move'] == 'up' and plan(q, '5', to='up')['count'] == 1, 'one step up is the arrow, not shift-click'
    assert plan(q, '5', position=99)['move'] == 'bottom'
    assert plan(q, '31', to='top') == {'noop': True, 'position': 1}
    assert plan(q, '40', to='down') == {'noop': True, 'position': 4}
    for bad in ({'to': 'top', 'position': 1}, {}, {'to': 'sideways'}):
        with pytest.raises(ValueError):
            plan(q, '5', **bad)
    with pytest.raises(ValueError):
        plan(q, '999', to='top')

    assert 'queue_order' in actions_core._FACT_GROUPS_BY_ACTION['queue_move']
    assert {'queue', 'queue_order'} <= set(actions_core._FACT_GROUPS_BY_ACTION['queue_cancel'])
    a = {'queue_order': {'77': '31 > 5 > 12'}, 'stockpile': {'minerals': 100.0}}
    b = {'queue_order': {'77': '12 > 31 > 5'}, 'stockpile': {'minerals': 100.0}}
    assert actions_core._diff_facts(a, b) == ['queue_order 77: 31 > 5 > 12 -> 12 > 31 > 5']


def test_no_code_swallowed_by_a_trailing_comment():
    """Minister 2026-12-14: load_game raised AttributeError on every call. A scripted edit had appended a comment to a
    `subprocess.run(...)` line in front of the `.stdout` that followed the closing parenthesis, so the attribute access
    became part of the comment (`...)  # no console flash.stdout`) and the caller got the CompletedProcess.
    No trailing comment after a closing bracket may end in an attribute of a process result."""
    import io
    import tokenize
    bad = []
    files = [p for d in ('mcp_server', 'tools', '.claude/skills/stellaris-minister/scripts') for p in (ROOT / d).rglob('*.py')]
    for p in files:
        src = p.read_text(encoding='utf-8')
        prev = None
        for tok in tokenize.generate_tokens(io.StringIO(src).readline):
            if (tok.type == tokenize.COMMENT and prev is not None and prev.string in (')', ']') and prev.end[0] == tok.start[0]
                    and re.search(r'\.(stdout|stderr|returncode|strip\(\)|lower\(\)|decode\([^)]*\)|splitlines\(\))\s*$', tok.string)):
                bad.append(f'{p.relative_to(ROOT).as_posix()}:{tok.start[0]}: {tok.string.strip()}')
            if tok.type not in (tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT):
                prev = tok
    assert not bad, 'code hidden behind a comment:\n' + '\n'.join(bad)


def test_answer_proposal_only_answers_what_is_addressed_to_us():
    """Minister 2211.03 (campaign 9): answer_proposal passed any key to the game, and the game's answer command never checks
    who answers (it finds the country from the key). A tool that posts an answer must first see `awaiting_us` on the row,
    dry run included; the refusal comes before the pipe request."""
    src = (ROOT / 'mcp_server/stellaris_mcp/actions_diplomacy.py').read_text(encoding='utf-8')
    fn = next(n for n in ast.walk(ast.parse(src)) if isinstance(n, ast.FunctionDef) and n.name == '_answer_proposal')
    body = ast.get_source_segment(src, fn)
    assert "'awaiting_us'" in body and body.index("'awaiting_us'") < body.index("'diplo_answer'")
    # nothing else may send the answer op around that filter
    users = []
    for d in ('mcp_server', 'tools', '.claude/skills/stellaris-minister/scripts'):
        for p in (ROOT / d).rglob('*.py'):
            rel = p.relative_to(ROOT).as_posix()
            if "'diplo_answer'" in p.read_text(encoding='utf-8') or '"diplo_answer"' in p.read_text(encoding='utf-8'):
                users.append(rel)
    assert sorted(users) == ['mcp_server/stellaris_mcp/actions_diplomacy.py', 'tools/health_check.py'], users


def test_load_game_names_only_a_crash_folder_of_this_launch(tmp_path):
    """Campaign 9, 2214.12: the game was closed from outside during a load and load_game answered 'probably crashed' with
    `crash_dump: stellaris_20261203_011636`, a folder eleven days old (it took the newest folder whatever its age). The
    field must name a folder written since this launch or be None."""
    import os

    from stellaris_mcp import actions_lifecycle as L
    old, new = tmp_path / 'stellaris_20261203_011636', tmp_path / 'stellaris_20261214_190500'
    old.mkdir()
    os.utime(old, (1_000_000.0, 1_000_000.0))
    assert L._crash_folder_since(2_000_000.0, tmp_path) is None
    new.mkdir()
    os.utime(new, (2_000_030.0, 2_000_030.0))
    assert L._crash_folder_since(2_000_000.0, tmp_path) == new.name
    assert L._crash_folder_since(2_000_000.0, tmp_path / 'missing') is None
    src = (ROOT / 'mcp_server' / 'stellaris_mcp' / 'actions_lifecycle.py').read_text(encoding='utf-8')
    assert 'crashes[-1]' not in src, 'the newest crash folder of any age is not the crash of this launch'


def test_queued_stations_are_priced_from_the_game_files_and_stale_orders_are_named(tmp_path, monkeypatch):
    """Campaign 9, 2214.12: the hook said 'queued orders will cost minerals 800' before a load_game and 600 after it:
    load_game clears civilian_orders.json, the research-station price learned from a started order was gone and two
    queued research stations silently became unpriced. Also: an order for a planet that already had a station stayed in
    the sum. Now: mining / research stations fall back to @civilian_station_cost of the game files (marked estimated),
    the text says how many orders have no price, and stale / duplicate orders are left out of the sum and named."""
    from stellaris_mcp import actions_alerts as A

    def order(pid, cls, oid, **more):
        return {'build_orbital_station_order': dict({'deposit_holder': {'type': '0', 'id': pid}, 'order_id': oid, 'class': cls}, **more)}

    fleets = {
        '409': {'ship_class': 'shipclass_constructor', 'name': {'key': 'Amazon'},
                'order': [order('10', 'shipclass_mining_station', '1'), order('11', 'shipclass_research_station', '2'),
                          order('12', 'shipclass_mining_station', '3'),      # 12 already has a station
                          order('14', 'shipclass_observation_station', '4')]},  # no price anywhere
        '2': {'ship_class': 'shipclass_constructor', 'name': {'key': 'Nile'},
              'order': [order('10', 'shipclass_mining_station', '5'), order('13', 'shipclass_research_station', '6')]},
    }

    class Snap:
        date = '2214.12.03'

        def player_country_id(self):
            return 0

        def country(self, _cid):
            return '0', {'fleets_manager': {'owned_fleets': [{'fleet': '409'}, {'fleet': '2'}]}}

        def _section(self, name):
            if name == 'fleet':
                return fleets
            return {'planet': {'12': {'name': {'key': 'Kehines IIa'}, 'shipclass_orbital_station': '867'}}} if name == 'planets' else {}

        def owned_system_ids(self):
            return []

        def _system_name(self, sid):
            return None

    monkeypatch.setattr(A, 'CIV_ORDERS', tmp_path / 'civilian_orders.json')  # empty, as right after load_game
    monkeypatch.setattr(A, '_CIV_STATION', [100.0])
    monkeypatch.setattr(A.actions_economy, 'economy_state',
                        lambda s: {'stock': {'minerals': 250.0}, 'net': {'minerals': 20.0}, 'monthly_trades_effect': {}})
    qb = A.queued_build_costs(Snap())
    assert qb['cost'] == {'minerals': 300.0}, qb
    assert qb['orders'] == 4 and qb['unpriced'] == 1
    assert set(qb['estimated']) == {'shipclass_mining_station', 'shipclass_research_station'}
    assert sorted((d['fleet_id'], d['planet_id'], d['reason']) for d in qb['stale']) == [
        ('2', '10', 'duplicate'), ('409', '12', 'station_exists')], qb['stale']
    short = A.queued_build_shortfalls(Snap())
    assert [w['resource'] for w in short] == ['minerals'] and '1 more order' in short[0]['text'], short
    text = A.construction_text(Snap())
    assert 'Kehines IIa' in text and 'already has a station' in text and 'Nile' in text, text
    monkeypatch.setattr(A, '_CIV_STATION', [None])  # file value not found: unpriced, never an assumed number
    qb = A.queued_build_costs(Snap())
    assert qb['cost'] == {} and qb['unpriced'] == 4
    for rel in ('mcp_server/stellaris_mcp/actions_reports.py',):
        assert 'stale_build_orders(' in (ROOT / rel).read_text(encoding='utf-8'), rel


def test_game_script_files_are_parsed_without_their_comments():
    """2026-12-14: `parse_bytes` is the save-dump parser and knows no comments. On a game script file it read
    `name = situation.5.A #investigate it` as the bare values '#investigate', 'it', took commented-out blocks for real
    ones (common/situations: junk top-level keys 'Owner', 'Scope', 'target' out of comment text) and was used that way by
    every definition reader. Game files go through `clausewitz.parse_script` (comments stripped first); `parse_bytes`
    stays inside clausewitz.py / gamestate.py for the dump."""
    bad = []
    for p in (ROOT / 'mcp_server' / 'stellaris_mcp').glob('*.py'):
        if p.name in ('clausewitz.py', 'gamestate.py'):
            continue
        for i, line in enumerate(p.read_text(encoding='utf-8').splitlines(), 1):
            if re.search(r'\bparse_bytes\b|\bparse_text\(', line):
                bad.append(f'{p.name}:{i}: {line.strip()[:90]}')
    assert not bad, 'game script parsed with the dump parser (use clausewitz.parse_script):\n' + '\n'.join(bad)
    from stellaris_mcp.clausewitz import parse_script
    d = parse_script(b'a = { name = x #investigate it\n # b = { c = d }\n t = "q # r" }\n')
    assert d == {'a': {'name': 'x', 't': 'q # r'}}



def test_fixed_tools_accept_an_id_as_a_number():
    """Ids come back from the read tools as strings but a caller often sends them as JSON numbers; a parameter
    annotated `str` makes the MCP layer refuse the call ("Input should be a valid string") before our code runs
    (minister, automate_science_ship, 2223)."""
    tree = ast.parse((ROOT / 'mcp_server' / 'stellaris_mcp' / 'server.py').read_text(encoding='utf-8'))
    bad = []
    for fn in tree.body:
        if not isinstance(fn, ast.FunctionDef):
            continue
        if not any('tool' in ast.unparse(d) for d in fn.decorator_list):
            continue
        for a in fn.args.args + fn.args.kwonlyargs:
            if a.arg.endswith('_id') and a.annotation is not None and 'int' not in ast.unparse(a.annotation):
                bad.append(f'{fn.name}({a.arg}: {ast.unparse(a.annotation)})')
    assert not bad, f'id parameters that refuse a number: {bad}'


def test_state_dumps_are_only_requested_through_the_console_module():
    """2026-12-15: save_game returned "no file after 60 s" because another client's debug_dumpgamestate ran 0.37 s
    after the save request; the game drops the save (reproduced 2026-12-17 at +0.28 s). console.exec_lines waits for
    a save in flight before a dump, so nothing else may send the dump command itself."""
    bad = []
    for p in _py_sources():
        if p.name in ('console.py', 'config.py', 'save_guard.py'):
            continue
        for n, line in enumerate(p.read_text(encoding='utf-8').splitlines(), 1):
            code = line.split('#', 1)[0]
            if re.search(r"""['"][^'"]*debug_dumpgamestate""", code) and 'description' not in code and '"""' not in code:
                bad.append(f'{p.relative_to(ROOT)}:{n}')
    assert not bad, bad
    src = (PKG / 'console.py').read_text(encoding='utf-8')
    assert 'save_guard.wait_clear' in src


def test_mouse_is_parked_off_the_window_edge_when_it_leaves():
    """2026-12-18: the camera kept sliding to the map corner while nobody touched the game. SDL answers WM_MOUSELEAVE
    by setting its mouse position to the real cursor clamped to the window, i.e. onto the edge nearest the chat, and
    the game edge-scrolls on that position for as long as the cursor stays away (also after every posted click, when
    the parked cursor jumps back). The window hook must follow a leave with a mouse position inside the window."""
    src = (ROOT / 'native' / 'src' / 'mainthread.cpp').read_text(encoding='utf-8')
    proc = src[src.index('LRESULT CALLBACK subclass_proc'):]
    proc = proc[:proc.index('\n}\n')]
    assert 'case WM_MOUSELEAVE' in proc, 'subclass_proc does not handle WM_MOUSELEAVE'
    assert 'park_mouse(' in proc, 'subclass_proc does not park the mouse after a leave'
    park = src[src.index('void park_mouse('):]
    park = park[:park.index('\n}\n')]
    assert 'WM_MOUSEMOVE' in park and 'CallWindowProcW' in park, 'park_mouse must hand SDL a position inside the window'
    assert 'PostMessageW(ctx.found, WM_MOUSELEAVE' in src, \
        'a cursor already away at install time (game start, hot reload) is never parked'


def test_parked_mouse_hovers_nothing():
    """2026-12-21: the user saw a map tooltip ('United Nations of Earth') with nobody touching the game: park_mouse put
    SDL's mouse at the client centre, and the game hovers whatever map object lies there. The park point must sit on
    the top bar (a full-width 36 px panel that blocks the map and has no tooltip) in the empty stretch between the
    resources and the clock, at least EDGE_SCROLLING_PIXELS (3) from every edge."""
    src = (ROOT / 'native' / 'src' / 'mainthread.cpp').read_text(encoding='utf-8')
    park = src[src.index('void park_mouse('):]
    park = park[:park.index('\n}\n')]
    assert 'rc.right / 2, rc.bottom / 2' not in park, 'park_mouse still parks at the client centre (map hover)'
    assert 'kParkY' in src and 'kParkFromRight' in src, 'park point constants missing'
    y = int(re.search(r'kParkY\s*=\s*(\d+)', src).group(1))
    from_right = int(re.search(r'kParkFromRight\s*=\s*(\d+)', src).group(1))
    assert 3 <= y <= 36 - 3, 'park y must be on the top bar (36 px) and off the edge-scroll border'
    assert 226 < from_right, 'park x must be left of the clock / pause widgets (right 226 px of the top bar)'


def _check_private():
    import importlib.util
    spec = importlib.util.spec_from_file_location('check_private', ROOT / 'tools' / 'check_private.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_no_personal_details_in_tracked_files():
    """The repository is public (2026-12-18). Before that, five tracked files carried absolute paths with the
    local account name and the handoff file carried session ids and a city. Tracked files name the user profile
    as %USERPROFILE% / ${USERPROFILE} / $USERPROFILE and carry no session ids, mail addresses or secrets."""
    bad = _check_private().scan_tracked()
    assert not bad, bad


def test_private_scanner_catches_each_kind():
    """The scanner must flag every kind of detail that reached the repository before it went public, and must
    pass the placeholders the files use instead. Samples are assembled here so this file stays clean."""
    cp = _check_private()
    name = 'jdoe' + '42'
    samples = {
        'user profile path': ['C:' + chr(92) + 'Users' + chr(92) + name + chr(92) + 'Desktop', '/c/Users/' + name + '/x',
                              'C:/Users/' + name, '/home/' + name + '/repo'],
        'session id': ['local_' + '009d3a7f' + '-04a4-4d32-a4e8-0b21ae598f7c', '271bc539' + '-2c3c-47ca-82c7-037c783c185d'],
        'mail address': [name + '@' + 'gmail.com', 'first.last' + '@' + 'corp.co.uk'],
        'secret': ['ghp_' + 'a' * 36, 'sk-ant-' + 'b' * 30, '-----BEGIN RSA ' + 'PRIVATE KEY-----'],
        'local private term': ['lives in ' + 'Springfield'],
    }
    for label, texts in samples.items():
        for text in texts:
            got = [k for k, _ in cp.scan_text('first line' + chr(10) + text, terms=['springfield'])]
            assert got == [label], (label, got)
    clean = ['%USERPROFILE%' + chr(92) + 'Desktop', '$USERPROFILE/Desktop/Repos', '${USERPROFILE}' + chr(92) + 'x',
             'C:/Users/you/x', 'C:' + chr(92) + 'Users' + chr(92) + 'Public', 'Documents/Paradox Interactive',
             'Claude <noreply' + '@' + 'anthropic.com>', '1234+name' + '@' + 'users.noreply.github.com', 'sig@0x40']
    for text in clean:
        assert cp.scan_text(text, terms=['springfield']) == [], text
    assert cp.scan_text('a' + chr(10) + 'b' + chr(10) + 'C:/Users/' + name, terms=[])[0][1] == 3


def test_private_scanner_runs_where_text_enters_the_repository():
    """A check that only runs in the test suite finds a leak after it is committed. The same scanner runs on
    staged files, on the commit message and on the commits of a push (git hooks), and in CI."""
    hooks = {'pre-commit': 'staged', 'commit-msg': 'message', 'pre-push': 'push'}
    for hook, mode in hooks.items():
        body = (ROOT / '.githooks' / hook).read_text(encoding='utf-8')
        assert 'check_private.py' in body and f' {mode}' in body, hook
        assert chr(13) not in body, f'{hook}: CRLF line endings break the hook under Git for Windows sh'
    attrs = (ROOT / '.gitattributes').read_text(encoding='utf-8')
    assert '.githooks/* text eol=lf' in attrs
    ci = (ROOT / '.github' / 'workflows' / 'ci.yml').read_text(encoding='utf-8')
    assert 'check_private.py history' in ci


def test_the_core_finds_the_game_window_while_the_dock_hides_it():
    """2026-12-18: a hot reload while another program was in front left the bridge without its main-thread dispatcher: the window
    search skipped windows that are not visible, and the dock hides the game whenever the user is elsewhere."""
    src = (Path(__file__).resolve().parents[2] / 'native' / 'src' / 'mainthread.cpp').read_text(encoding='utf-8')
    cb = src[src.index('BOOL CALLBACK enum_cb('):src.index('void set_main_thread_id(')]
    skip = [ln for ln in cb.splitlines() if 'IsWindowVisible' in ln and 'return TRUE' in ln]
    assert not skip, f'the window search drops a hidden game window: {skip}'
    assert 'ctx->hidden = hwnd' in cb and 'ctx.hidden' in src


def test_a_core_without_its_main_thread_dispatcher_is_not_reloaded():
    """Unloading such a core removes the hooks from the pipe thread while the game may be running through them."""
    src = (Path(__file__).resolve().parents[2] / 'tools' / 'reload_core.py').read_text(encoding='utf-8')
    assert src.index("before.get('dispatcher_ready')") < src.index('PipeClient().reload_core()')


def test_species_rights_changes_go_through_the_guarded_sender():
    """2026-12-22 (gap 2367.11): the core read only the category default rights, so a species with its own entry (a purged
    captured hive mind) was told "already has citizenship_full", and an applied change would have copied the default's other
    rights onto it. Every species-rights pipe request in Python goes through actions_species._send_right (old-core guard,
    readback conflict); the core reads the per-species settings (kSrGetSpecies), not kSrGetSettings."""
    for f in PKG.glob('*.py'):
        tree = ast.parse(f.read_text(encoding='utf-8'))
        for fn in ast.walk(tree):
            if not isinstance(fn, ast.FunctionDef) or fn.name == '_send_right':
                continue
            for node in ast.walk(fn):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'request'
                        and node.args and isinstance(node.args[0], ast.Constant) and node.args[0].value == 'set_citizenship'):
                    raise AssertionError(f'{f.name}:{node.lineno} {fn.name} sends set_citizenship without _send_right')
    src = (ROOT / 'native' / 'src' / 'empire.cpp').read_text(encoding='utf-8')
    assert 'p + kSrGetSpecies' in src and 'G.rights_get = ' in src
    assert 'rights_get = reinterpret_cast<void*(__fastcall*)(void*, void*)>(scan::rel32(p + kSrGetSettings))' not in src


def test_trade_budgets_use_the_latest_recorded_price():
    """Minister 2370.05: buy budgets priced orders at the FIRST price ever recorded (trade_order_prices.json 'unit') while
    the market had doubled, so a skip the trade value explained was reported as "cause unknown". Readers outside
    actions_alerts go through actions_market._order_unit (latest quote, stale flag)."""
    src = (ROOT / 'mcp_server' / 'stellaris_mcp' / 'actions_market.py').read_text(encoding='utf-8')
    body = src.replace("(rec.get('unit'), rec.get('date'))", '').replace("if not rec.get('unit_last')", '')
    assert ".get('unit')" not in body, "read trade_order_prices.json through _order_unit, not its first price"
    assert src.count('_order_unit(prices.get(') >= 2


def test_skill_state_files_are_gitignored_and_ledgers_reset_on_load():
    """Minister 2371.04: the stock ledger (stock_changes) is per-timeline state like trade_order_prices.json. colony_roster.json
    was written for weeks without a .gitignore entry (untracked noise in every git status of the public repo). Every
    'name.json' a module keeps next to the skill state (ROSTER.parent / ..., or the skill dir path) is ignored, and the
    stock ledger is cleared by load_game (a load to an older date would otherwise mix two timelines)."""
    ignored = (ROOT / '.gitignore').read_text(encoding='utf-8')
    missing = []
    for f in PKG.glob('actions_*.py'):
        for line in f.read_text(encoding='utf-8').splitlines():
            if ('ROSTER.parent /' in line or "'stellaris-minister' /" in line) and '=' in line.split('/')[0]:
                for name in re.findall(r"'([a-z_]+\.json)'", line):
                    if f'stellaris-minister/{name}' not in ignored:
                        missing.append(f'{f.name}: {name}')
    assert not missing, f'skill state files missing from .gitignore: {missing}'
    life = (PKG / 'actions_lifecycle.py').read_text(encoding='utf-8')
    assert 'actions_economy.STOCK_LEDGER' in life
    assert 'record_stock_ledger(s)' in (PKG / 'actions_alerts.py').read_text(encoding='utf-8')


def test_building_downgrade_names_a_lower_tier_and_sends_the_colony_id(monkeypatch):
    """Campaign 9, 2430.09: the minister wanted factory_3 -> factory_2 to cut upkeep; the strategic report said
    "downgrade = replace", which is a different, pricier order. The game's downgrade validator (sub_784fb0) checks only
    that the building is on the colony - not that a lower tier exists, nor the UI's flag bit 0 (then the planet view
    offers DESTROY only). So: the tool refuses a top-of-chain type before the pipe, the core refuses flag bit 0, the
    command gets the colony id (not the planet id, the governor bug of 2026-12-20), and success is read back."""
    from types import SimpleNamespace

    from stellaris_mcp import actions_planets as AP

    class Snap:
        def __init__(self, btype, cache=('5', '6'), extra=None):
            self.btype, self.cache, self.extra = btype, list(cache), extra or {}

        def player_country_id(self):
            return 0

        def _section(self, name):
            return {'planets': {'planet': {'12': {'owner': 0, 'colony': 77}}},
                    'colony': {'77': {'buildings_cache': self.cache}},
                    'buildings': {'5': {'type': self.btype, 'position': '2', 'disabled': 'yes'},
                                  '6': {'type': 'building_capital'}, **self.extra}}.get(name)

    sent = []

    class Pipe:
        def request(self, op, **kw):
            sent.append((op, kw))
            return {'ok': True, 'game_ok': True, 'output': 'posted'}

    # 2431.04, live: the game kills the old building and builds the chain ROOT (factory_1, not factory_2) as a new id in
    # the same slot, switched on even when the old one was off
    done = Snap('building_factory_3', cache=('6', '9', '40'),
                extra={'5': {'type': 'building_factory_3', 'killed': 'yes'}, '9': {'type': 'building_mine'},
                       '40': {'type': 'building_factory_1', 'position': '2'}})
    snaps = [Snap('building_factory_3'), done]
    ctx = SimpleNamespace(snapshot=lambda age: snaps[0] if age else snaps[1], pipe=Pipe, config=SimpleNamespace(GAME_DIR=None))
    ups = {'building_factory_2': ['building_factory_3'], 'building_factory_1': ['building_factory_2']}
    monkeypatch.setattr(AP, '_building_upgrades', lambda _d: ups)
    monkeypatch.setattr('time.sleep', lambda _s: None)
    r = AP._downgrade_building(ctx, 12, 6)
    assert r['ok'] is False and 'no lower tier' in r['output'] and not sent
    ups.update({'building_colony_shelter': ['building_capital'], 'building_low_tech_capital': ['building_capital']})
    r = AP._downgrade_building(ctx, 12, 6)  # two lower tiers: the game's pick is unverified
    assert r['ok'] is False and 'several lower tiers' in r['output'] and not sent
    r = AP._downgrade_building(ctx, 12, 9)
    assert r['ok'] is False and 'not on planet' in r['output'] and not sent
    r = AP._downgrade_building(ctx, 12, 5)
    assert sent == [('building_downgrade', {'colony_id': 77, 'building_id': 5, 'dry_run': False})]
    assert r['ok'] and r['confirmed'] and r['downgrade_to'] == 'building_factory_1', r
    assert r['new_building_id'] == 40 and r['type_now'] == 'building_factory_1' and r['enabled_now'] is True
    assert AP._building_downgrades(None)['building_factory_3'] == 'building_factory_1'
    snaps[1] = Snap('building_factory_3')  # nothing happened: the old building is alive, no replacement
    r = AP._downgrade_building(ctx, 12, 5)
    assert r['confirmed'] is False and 'warning' in r and r['new_building_id'] is None
    # 2431.05, live (4 labs): the first export after the send still showed the old building, the change came a tick later;
    # the old record may also vanish instead of carrying killed=yes
    gone = Snap('building_factory_3', cache=('6', '40'), extra={'40': {'type': 'building_factory_1', 'position': '2'}})
    del_old = gone._section
    gone._section = lambda name: {k: v for k, v in del_old(name).items() if k != '5'} if name == 'buildings' else del_old(name)
    late = iter([Snap('building_factory_3'), gone])
    ctx.snapshot = lambda age: snaps[0] if age else next(late)
    r = AP._downgrade_building(ctx, 12, 5)
    assert r['confirmed'] and r['old_killed'] and r['new_building_id'] == 40, r
    emp =(ROOT / 'native' / 'src' / 'empire.cpp').read_text(encoding='utf-8')
    body = emp[emp.index('bool downgrade_building('):]
    assert 'flags & 1' in body[:body.index('bld_downgrade_raw(')], 'the core must refuse what the UI offers only DESTROY for'
    assert 'downgrade_building' in (PKG / 'actions_strategic.py').read_text(encoding='utf-8')


_SCOPE_BREAKERS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef,
                   ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


def _module_imports(tree: ast.Module) -> set:
    names, stack = set(), list(tree.body)
    while stack:
        n = stack.pop()
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            names |= {(a.asname or a.name).split('.')[0] for a in n.names if a.name != '*'}
        elif isinstance(n, (ast.If, ast.Try)):
            stack += n.body + n.orelse + getattr(n, 'finalbody', [])
            stack += [x for h in getattr(n, 'handlers', []) for x in h.body]
    return names


def _own_scope(fn):
    stack = list(fn.body)
    while stack:
        n = stack.pop()
        yield n
        stack += [c for c in ast.iter_child_nodes(n) if not isinstance(c, _SCOPE_BREAKERS)]


def test_no_function_shadows_a_module_import():
    """A function that assigns a name the module imports makes that name local for the whole function, so every use
    of the import inside it reads the local instead. war_loop 2443.11.04: `war_state = {}` (battle tracking) in main()
    shadowed `from tick_lib import war_state`; the first `war_state(ws)` raised "'dict' object is not callable"
    after one loop step. Rename the local or import under another name."""
    bad = []
    for p in _py_sources():
        tree = ast.parse(p.read_text(encoding='utf-8'))
        imported = _module_imports(tree)
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            nodes = list(_own_scope(fn))
            declared = {x for n in nodes if isinstance(n, (ast.Global, ast.Nonlocal)) for x in n.names}
            stored = {n.id for n in nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
            loaded = {n.id for n in nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
            for name in sorted((stored & loaded & imported) - declared):
                bad.append(f'{p.relative_to(ROOT)}:{fn.lineno} {fn.name}() assigns imported name {name!r}')
    assert not bad, '\n'.join(bad)


def test_send_to_repair_is_the_repair_button():
    """Sol 2451: move_fleet to the dock's planet leaves the fleet orbiting {planet=P}, undocked, and it never repairs.
    send_to_repair must issue the game's own Repair command (pipe op fleet_repair), never a move or a split, and the
    pipe op must honour dry_run."""
    src = (ROOT / 'mcp_server/stellaris_mcp/actions_combat.py').read_text(encoding='utf-8')
    body = src[src.index('def _send_to_repair('):]
    nxt = re.search(r'\n(?:def |class |[A-Za-z_]\w* *=)', body[1:])
    body = body[:nxt.start() + 1] if nxt else body
    assert "'fleet_repair'" in body
    for bad in ('fleet_move', '_move_fleet', 'fleet_split', 'split_fleet'):
        assert bad not in body, bad
    ipc = (ROOT / 'native/src/ipc.cpp').read_text(encoding='utf-8')
    op = ipc[ipc.index('"fleet_repair"'):]
    op = op[:op.index('run_task')]
    assert 'dry_run' in op


def test_fleet_combat_coordinate_is_not_read_as_a_position():
    """fleet.combat.coordinate is the point of the fleet's last battle, kept after the battle ends; it is not where the
    fleet is. 798d52f measured the distance to a starbase with it (dump 2666.10.01: our three Gozam fleets and the citadel
    shared one point while their map positions were 27-98 apart). Positions come from movement_manager.coordinate."""
    pat = re.compile(r"""get\(\s*['"]combat['"]\s*\)[^\n]{0,40}get\(\s*['"]coordinate['"]\s*\)""")
    bad = [f'{p.relative_to(ROOT)}:{p.read_text(encoding="utf-8")[:m.start()].count(chr(10)) + 1}'
           for p in _py_sources() for m in pat.finditer(p.read_text(encoding='utf-8'))]
    assert not bad, '\n'.join(bad)


def test_wm_close_goes_through_close_game():
    """Minister 2710.01: load_game posted WM_CLOSE once to a window handle found once, while the game was still starting and
    re-creating its window, and gave up 90 s later with the game at the main menu. The MCP server closes the game only through
    actions_lifecycle._close_game (re-finds the window, re-posts, force-closes a game not in a campaign)."""
    pat = re.compile(r'PostMessageW\([^\n]*0x0*10\b')
    bad = []
    for p in _py_sources():
        if 'mcp_server' not in p.parts:
            continue
        src = p.read_text(encoding='utf-8')
        for m in pat.finditer(src):
            line = src[:m.start()].count('\n') + 1
            ctx = src[max(0, m.start() - 400):m.start()]
            if not (p.name == 'actions_lifecycle.py' and '_close_game(' in ctx):
                bad.append(f'{p.relative_to(ROOT)}:{line}')
    assert not bad, '\n'.join(bad)


def test_an_outpost_order_without_append_checks_the_queue_it_drops():
    """Campaign 10, 2203.05.15: an outpost order without append took the ship's other build orders away, ok and no message.
    Every outpost order that can go out for real (not a fixed dry_run=True) lists them first (orders_a_replace_drops)."""
    pat = re.compile(r"""\.build_outpost\(|_player_cmd\(\s*['"]build_outpost['"]""")
    bad = []
    for p in _py_sources():
        if 'mcp_server' not in p.parts or p.name == 'pipe.py':
            continue
        src = p.read_text(encoding='utf-8')
        for m in pat.finditer(src):
            call = src[m.start():src.find('\n', m.start())]
            if 'dry_run=True)' in call:
                continue
            fn = src[src.rfind('\ndef ', 0, m.start()):m.start()]
            if 'orders_a_replace_drops(' not in fn:
                bad.append(f'{p.relative_to(ROOT)}:{src[:m.start()].count(chr(10)) + 1}')
    assert not bad, '\n'.join(bad)


def test_a_bridge_error_reaches_the_tool_output():
    """2203.02: colonize answered ok:false, output:null - the old core had no fleet_colonize op and its error text sat in
    'error', which most actions never return. pipe.request copies it into 'output'."""
    src = (ROOT / 'mcp_server' / 'stellaris_mcp' / 'pipe.py').read_text(encoding='utf-8')
    assert re.search(r"""resp\['output'\]\s*=\s*f?["']bridge error: \{resp\['error'\]\}""", src)


def test_colonize_counts_from_the_live_date_and_build_refuses_empty_colony_ships():
    """Campaign 10, 2205.11 / 2206.12: a colony ship built with build kind=ship ship_size=colonizer carried no colonists (no
    colonization_data species) and two colonize orders came to nothing; the dry run's arrival date was in the past because
    'today' was the snapshot's date, months old at speed 5. _colonize counts from live_game_date(), the fleet path refuses a
    ship without colonists, and _build kind=ship refuses a colonizer design."""
    exp = (PKG / 'actions_expansion.py').read_text(encoding='utf-8')
    for fn in ('_colonize', '_colonize_with_fleet'):
        body = exp[exp.find(f'\ndef {fn}('):]
        body = body[:body.find('\ndef ', 1)]
        assert '_date_days(s.date)' not in body and 'live_game_date()' in body, fn
    fleet = exp[exp.find('\ndef _colonize_with_fleet('):]
    assert 'colonists_missing(' in fleet[:fleet.find('\ndef ', 1)]
    build = (PKG / 'actions_planets.py').read_text(encoding='utf-8')
    build = build[build.find('\ndef _build('):]
    assert "== 'colonizer'" in build[:build.find('\ndef ', 1)]


def test_a_direct_player_command_records_the_write():
    """2212.02: set_research went through server._player_cmd, outside the actions' write wrapper; a tick 5 s later reused the
    pre-pick dump (paused game, same date) and called physics idle. Every op _player_cmd sends must be in
    pipe.DIRECT_WRITE_OPS, which ages the dump on an accepted order."""
    from stellaris_mcp import pipe
    src = (PKG / 'server.py').read_text(encoding='utf-8')
    ops = set(re.findall(r"_player_cmd\('([a-z_]+)'", src))
    assert ops and ops <= pipe.DIRECT_WRITE_OPS, ops - pipe.DIRECT_WRITE_OPS
    assert re.search(r'op in DIRECT_WRITE_OPS and .*game_ok.*dry_run', (PKG / 'pipe.py').read_text(encoding='utf-8'))


def test_a_district_cap_building_is_checked_against_the_total_cap():
    """2224.05: Earth's building_generator_districts_1 (400 minerals) was built at the colony's total district cap and added
    no district - it only raises the per-type cap. list_build_options warns on such rows and _build kind=building refuses
    them (accept_district_cap overrides), both through _district_cap_useless."""
    src = (PKG / 'actions_planets.py').read_text(encoding='utf-8')
    for fn in ('_list_build_options', '_build'):
        body = src[src.find(f'\ndef {fn}('):]
        assert '_district_cap_useless(' in body[:body.find('\ndef ', 1)], fn
    assert 'district_max_add' in (PKG / 'building_defs.py').read_text(encoding='utf-8')


def test_every_leader_hire_checks_the_cap_before_sending():
    """2226.04 / 2229.04: officials went over their cap twice and unity fell to -12.9 a month; recruit_leader only warned
    after the hire. Every path that sends 'recruit_leader' must call hire_cap_check first in the same function."""
    src = (PKG / 'actions_leaders.py').read_text(encoding='utf-8')
    for fn in ('_recruit_leader', 'auto_fill_governors'):
        body = src[src.find(f'\ndef {fn}('):]
        body = body[:body.find('\ndef ', 1)]
        assert -1 < body.find('hire_cap_check(') < body.find("request('recruit_leader'"), fn
    for f in PKG.glob('*.py'):
        if f.name != 'actions_leaders.py':
            assert "request('recruit_leader'" not in f.read_text(encoding='utf-8'), f.name


def test_appended_fleet_orders_check_fleet_automation_first():
    """2247.10.11: outposts and a move appended (Shift) to constructor 1636 sat behind its fleet automation and never ran.
    Every action with an append parameter that sends a construction / move order must look at the automation (automation_of
    or the _appended_behind_automation refusal) before it sends anything."""
    checks = {'actions_expansion.py': {'_outpost': '_appended_behind_automation(', '_build_station': '_appended_behind_automation('},
              'actions_fleets.py': {'_move_fleet': 'automation_of('}}
    for mod, fns in checks.items():
        src = (PKG / mod).read_text(encoding='utf-8')
        for fn, guard in fns.items():
            body = src[src.find(f'\ndef {fn}('):]
            body = body[:body.find('\ndef ', 1)]
            sent = min(i for i in (body.find("request('fleet_"), body.find('.build_outpost(')) if i > -1)
            assert -1 < body.find(guard) < sent, fn


def test_a_visible_set_never_takes_a_raw_fleet_origin():
    """2305.06: our own fleet in hyperspace has origin 4294967295, the id of every fleet in no system. nearby_fleets and
    fleet_positions added it to the visible set and showed foreign fleets anywhere in the galaxy. A function that builds on
    _visible_systems and adds our fleets' systems takes them from fleet_system_id (or handles 4294967295 itself)."""
    adds = re.compile(r'\b(?:seen|vis|out)(?:\.add\((?:str\()?(?:loc|sid|at|pos\()|\[(?:str\()?loc\)?\] = )')
    users = []
    for f in ACTION_SRCS:
        src = f.read_text(encoding='utf-8')
        lines = src.splitlines()
        for n in ast.parse(src).body:
            if not isinstance(n, ast.FunctionDef):
                continue
            body = '\n'.join(lines[n.lineno - 1:n.end_lineno])
            if '_visible_systems(' in body and adds.search(body):
                users.append(n.name)
                assert 'fleet_system_id(' in body or '4294967295' in body, f'{f.name} {n.name}'
    assert {'_nearby_fleets', '_fleet_positions', '_occupation_ctx', '_list_invasion_targets', '_vision'} <= set(users), users


# ---- destroyed objects ----
def test_every_section_path_drops_destroyed_objects():
    """The save keeps a destroyed object as `<id>=none`, the truthy string 'none': `section.get(id) or {}` then crashes
    (get_diplomacy, minister 2361.04). GamestateFile must leave them out on the lazy and on the eager path."""
    src = (ROOT / 'mcp_server' / 'stellaris_mcp' / 'clausewitz.py').read_text(encoding='utf-8')
    body = src[src.index('class GamestateFile'):]
    lazy = re.findall(r'LazyMap\(d, (\w+)', body)
    assert lazy and set(lazy) == {'_live'}, f'LazyMap built without _live(): {lazy}'
    assert '_drop_gone(parsed' in body
