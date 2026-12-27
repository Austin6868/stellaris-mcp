"""盯办清单命令行（给大臣和 hook 用）。
  python tools/watchlist.py list
  python tools/watchlist.py add "<note>" [--check '<json>'] [--until 2295.01.01]
  python tools/watchlist.py rm <id>
  python tools/watchlist.py check [--hook EVENT]   # --hook：输出 Claude Code hook 的 JSON（additionalContext），结果按快照 / 清单的修改时间缓存
只读存档快照（不导出、不碰游戏）。"""
import json
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'mcp_server'))
os.environ.setdefault('PYTHONIOENCODING', 'utf-8')

from stellaris_mcp import config, watchlist  # noqa: E402


def _snapshot():
    from stellaris_mcp.gamestate import Snapshot
    return Snapshot(config.SAVE_DIR / f'dump_{config.DUMP_SUFFIX}.sav.txt')


STALE_OK_S = 600  # a hook may show the previous text while a background refresh runs (speed, 2466)


def cache_file(root: Path = ROOT, tmpdir=None, kind: str = 'cache.json') -> Path:
    """Per-checkout temp file. One shared file let a worktree run (other watchlist.json) feed its text to the minister."""
    import hashlib
    ident = os.path.normcase(os.path.normpath(str(root))).replace('\\', '/').rstrip('/')
    tag = hashlib.sha1(ident.encode('utf-8')).hexdigest()[:10]
    return Path(tmpdir or tempfile.gettempdir()) / f'stellaris_watchlist_{tag}_{kind}'


def _refresh_in_background() -> None:
    """Recompute the hook text in a detached process (the hook must not block the minister's turn for ~6 s)."""
    import subprocess
    lock = cache_file(kind='refresh.lock')
    try:
        import time
        if lock.exists() and time.time() - lock.stat().st_mtime < 60:
            return  # a refresh is already running
        lock.write_text('', encoding='utf-8')
        # CREATE_NO_WINDOW, not the detached-process flag: the venv python.exe is a launcher that starts the real python.exe;
        # a detached launcher has no console, so Windows gave that child a NEW visible console window (user 2483: a terminal
        # kept popping up). CREATE_NO_WINDOW gives a hidden console that the child inherits.
        subprocess.Popen([sys.executable, str(Path(__file__).resolve()), 'refresh'],
                         creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    except OSError:
        pass


def _check_text(allow_stale: bool = False) -> str:
    dump = config.SAVE_DIR / f'dump_{config.DUMP_SUFFIX}.sav.txt'
    from stellaris_mcp import actions_plans
    from stellaris_mcp import actions_fleets
    stores = (dump, watchlist.STORE, actions_plans.STORE, actions_fleets._merge_exempt_path())  # an exemption clears its line now
    stamp = [p.stat().st_mtime_ns if p.exists() else 0 for p in stores]
    key = '-'.join(map(str, stamp))
    cache = cache_file()
    try:
        c = json.loads(cache.read_text(encoding='utf-8'))
        if c.get('key') == key:
            return c['text']
        import time
        if allow_stale and time.time() - cache.stat().st_mtime < STALE_OK_S:
            _refresh_in_background()
            return '（以下是上一份快照的提醒，后台正在按最新快照重算）' + chr(10) + c['text']
    except (FileNotFoundError, ValueError):
        pass
    # Watchlist + campaign plans (actions_plans): both injected into every minister turn
    snap = _snapshot()
    parts = []
    if watchlist.load():
        parts.append(watchlist.render(watchlist.check_all(snap)))
    if snap is not None:
        parts.append(actions_plans.render(snap))
    # War map (minister 2449): while at war, threats / suggested move_fleet orders / idle strong fleets go first, every turn
    try:
        from stellaris_mcp import actions_war
        war_block = actions_war.war_map_hook_text(snap)
    except Exception as e:  # noqa: BLE001
        war_block = f'【WAR MAP】 failed: {type(e).__name__}: {e}' + chr(10) + '  (run_action war_map)'
    if war_block:
        parts.insert(0, war_block)
    # Stalled fleets (emperor 2417: a transport fleet sat 2.5 years with an escort set and nobody noticed) - every turn
    try:
        from stellaris_mcp import actions_alerts
        parts.append(actions_alerts.war_fleets_text(snap))  # every fleet while at war (emperor 2417)
        parts.append(actions_alerts.stalled_text(snap))
        parts.append(actions_alerts.mergeable_text(snap))  # merge rule, loud every prompt (emperor, campaign 9)
        parts.append(actions_alerts.scattered_text(snap))  # idle small fleets left behind (emperor 2429)
        parts.append(actions_alerts.construction_text(snap))  # dropped / unpayable queued build orders (campaign 9, 2205)
        parts.append(actions_alerts.deficit_text(snap))  # deficit situations' penalties (minister 2667.10), every turn
        capped = actions_alerts.capped_resources(snap)  # stockpiles at their cap (user 2467: the minister was never told)
        if capped:
            parts.append('【资源满仓（收入在浪费）】' + chr(10) + chr(10).join('  ' + text for _r, text in capped))
        from stellaris_mcp import actions_advisor
        parts.append(actions_advisor.hook_text(snap))  # upgrades / empty leader posts (emperor 2425), reminders only
    except Exception as e:  # noqa: BLE001
        parts.append(f'【舰队停滞】检查失败：{type(e).__name__}: {e}')
    text = '\n'.join(p for p in parts if p)
    cache.write_text(json.dumps({'key': key, 'text': text}, ensure_ascii=False), encoding='utf-8')
    return text


HOOK_STALE_S = 6 * 3600  # a dump older than this means no game is running


def _norm_cwd(payload: dict) -> str:
    return str(payload.get('cwd') or '').replace(chr(92), '/').lower()


def is_worktree_session(payload: dict, env=None, roles=None) -> bool:
    """True for tool-maker sessions (cwd inside .claude/worktrees); STELLARIS_WATCHLIST_HOOK=always disables the gate.
    A session registered with `compact_hooks.py setrole` counts by its registered role instead of its cwd."""
    env = os.environ if env is None else env
    if env.get('STELLARIS_WATCHLIST_HOOK', '').lower() == 'always':
        return False
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import compact_hooks
        registered = compact_hooks.role_override(payload, roles).get('role')
    except Exception:  # noqa: BLE001 - hooks must never fail the session
        registered = None
    if registered:
        return registered == 'toolmaker'
    return '/.claude/worktrees/' in _norm_cwd(payload) + '/'


def stale_notice(dump: Path, now: float):
    """Short notice when the dump is missing or older than HOOK_STALE_S, else None."""
    import time
    try:
        mtime = dump.stat().st_mtime
    except OSError:
        return '[watchlist] snapshot is missing; no reminders until a game is running - run_action watchlist_check to read the list'
    if now - mtime <= HOOK_STALE_S:
        return None
    when = time.strftime('%Y-%m-%d %H:%M', time.localtime(mtime))
    return (f'[watchlist] snapshot is stale (dump last written {when}); no reminders until a game is running '
            '- run_action watchlist_check to read the list')


# ---- per-session reminder diff (what the minister already saw is not injected again) ----
# Block format (see watchlist.render, actions_plans.render, actions_alerts.*_text, actions_advisor.hook_text): a header line
# without indentation, then its item lines indented; a plan item has deeper-indented step lines that belong to it.
# Section kinds are recognised by the header prefix up to the closing bracket.
_KINDS = (  # (header prefix, singular, plural)
    ('【WAR MAP】', 'war map line', 'war map lines'),
    ('【盯办清单】', 'watch item', 'watch items'),
    ('【作战 / 施政计划】', 'plan', 'plans'),
    ('【舰队停滞】', 'stalled fleet', 'stalled fleets'),
    ('【战时舰队】', 'war fleet line', 'war fleet lines'),
    ('【⚠ 可合并舰队', 'merge line', 'merge lines'),
    ('【散落舰队', 'scattered fleet group', 'scattered fleet groups'),
    ('[Construction orders]', 'construction alert', 'construction alerts'),
    ('[Resource deficit]', 'deficit alert', 'deficit alerts'),
    ('【资源满仓', 'capped resource', 'capped resources'),
    ('【可以升级的', 'upgrade reminder', 'upgrade reminders'),
    ('【领袖空缺', 'leader vacancy line', 'leader vacancy lines'),
    ('【稳定度', 'stability line', 'stability lines'),
)
# Loud kinds: their item lines repeat on every reminder until resolved, not only when they change (the merge rule, war map).
# An 'en route' line is a merge-on-arrival hint and repeats only when it changes.
# Resource deficit (minister 2667.10): its penalties are active every month it lasts.
_LOUD = ('【⚠ 可合并舰队', '【WAR MAP】', '[Resource deficit]')  # war map (minister 2449): shown every turn while at war
_STALE_PREFIX = '（以下是上一份快照的提醒'  # transient first line from _check_text while a refresh runs: never news
_DATE_RE = re.compile(r'(快照|snapshot)\s+\d{4}\.\d{1,2}\.\d{1,2}')  # volatile: snapshot date in headers / items
_DAYS_RE = re.compile(r'（\d+ 天）')  # volatile: stalled-fleet age counter grows every tick
_ID_RE = re.compile(r'^[⚠•!▶·]?\s*(#?\d+)\b')


def _kind_of(header: str):
    for prefix, one, many in _KINDS:
        if header.startswith(prefix):
            return prefix, one, many
    return None


def _volatile(text: str) -> str:
    return _DAYS_RE.sub('（N 天）', _DATE_RE.sub(r'\1 *', text))


def _ident(line: str) -> str:
    """Stable identity of an item line (watch / plan id, fleet id, or the label before the first colon)."""
    t = line.strip()
    m = _ID_RE.match(t)
    if m:
        return m.group(1)
    head = re.split('[:：]', t, maxsplit=1)[0]
    if head != t and len(head) <= 40:
        return re.sub(r'\d+', '#', head)
    return _volatile(t)


def parse_reminder(text: str) -> list:
    """[{'header': str|None, 'key': str, 'kind': (one, many)|None, 'items': [{'id','text','label','due'}]}] in order.
    A header with no item lines is itself an item of a header-less section."""
    sections = []
    cur = None
    base = None
    for raw in text.split('\n'):
        if not raw.strip():
            continue
        indent = len(raw) - len(raw.lstrip())
        if indent == 0:
            kind = _kind_of(raw)
            key = raw[:raw.index('】') + 1] if '】' in raw else raw[:raw.index(']') + 1] if raw.startswith('[') and ']' in raw else raw
            if raw.startswith(_STALE_PREFIX):
                key = _STALE_PREFIX
            cur = {'header': raw, 'key': key, 'kind': kind[1:] if kind else None, 'items': []}
            sections.append(cur)
            base = None
            continue
        if cur is None:
            cur = {'header': None, 'key': '', 'kind': None, 'items': []}
            sections.append(cur)
        if base is None:
            base = indent
        if indent > base and cur['items']:
            it = cur['items'][-1]
            it['raw'] += '\n' + raw
            continue
        cur['items'].append({'raw': raw})
    out = []
    for sec in sections:
        if sec['header'] is not None and sec['header'].startswith(_STALE_PREFIX):
            continue
        if not sec['items']:  # header alone: a single standalone item
            sec = {'header': None, 'key': 'alone:' + sec['key'], 'kind': sec['kind'], 'items': [{'raw': sec['header']}]}
        seen = {}
        for it in sec['items']:
            first = it['raw'].split('\n', 1)[0]
            ident = _ident(first)
            n = seen[ident] = seen.get(ident, 0) + 1
            it['id'] = ident if n == 1 else f'{ident}~{n}'
            it['text'] = _volatile(it['raw'])
            it['label'] = first.strip()[:60]
            is_watch = sec['kind'] is not None and sec['kind'][0] == 'watch item'
            it['due'] = (is_watch and first.lstrip().startswith('⚠')) or \
                (sec['kind'] is not None and sec['kind'][0] == 'plan' and '▶' in it['raw'])
            it['counted'] = not first.lstrip().startswith('（另有')
            it['loud'] = bool(sec['header'] and sec['header'].startswith(_LOUD)) and not first.lstrip().startswith('en route')
        out.append(sec)
    return out


def _flat(sections: list) -> dict:
    flat = {}
    for sec in sections:
        for it in sec['items']:
            flat[f"{sec['key']}|{it['id']}"] = {'text': it['text'], 'label': it['label']}
    return flat


def _summary(counts: dict) -> str:
    parts = []
    for (one, many), (n, due) in counts.items():
        if n:
            parts.append(f"{n} {one if n == 1 else many}" + (f' ({due} due)' if due else ''))
    return ', '.join(parts)


def diff_reminder(text: str, old_items: dict, event: str) -> str:
    """The reminder reduced to what is new / changed / (on PostToolUse) due, plus count and cleared lines."""
    sections = parse_reminder(text)
    stale = text.split('\n', 1)[0] if text.startswith(_STALE_PREFIX) else ''
    shown = []
    counts = {}
    current = set()
    for sec in sections:
        keep = []
        for it in sec['items']:
            k = f"{sec['key']}|{it['id']}"
            current.add(k)
            old = old_items.get(k)
            changed = old is None or old.get('text') != it['text']
            if changed or it.get('loud') or (it['due'] and event == 'PostToolUse'):
                keep.append(it)
            elif it['counted']:
                c = counts.setdefault(sec['kind'] or ('line', 'lines'), [0, 0])
                c[0] += 1
                c[1] += 1 if it['due'] else 0
        if keep:
            if sec['header'] is not None:
                shown.append(sec['header'])
            for it in keep:
                shown.append(it['raw'])
    cleared = [v['label'] for k, v in old_items.items() if k not in current]
    lines = ([stale] if stale and shown else []) + shown
    summary = _summary({k: tuple(v) for k, v in counts.items()})
    if not lines and not cleared:
        return '[watchlist] unchanged since the last reminder in this session' + (': ' + summary if summary else '')
    if summary:
        lines.append('[watchlist] not repeated (unchanged since the last reminder in this session): ' + summary
                     + ' - run_action watchlist_check for the full list')
    if cleared:
        extra = f' (+{len(cleared) - 5} more)' if len(cleared) > 5 else ''
        lines.append('[watchlist] cleared since the last reminder: ' + '; '.join(c[:60] for c in cleared[:5]) + extra)
    return '\n'.join(lines)


def dedupe_key(payload: dict):
    """Whose reminder history this is: the session, plus the subagent when the hook fired inside one (agent_id is a documented
    common input field; whether a subagent shares the parent's session_id is not documented, so both go into the key)."""
    sid = str(payload.get('session_id') or '')
    if not sid:
        return None
    aid = str(payload.get('agent_id') or '')
    return f'{sid}--agent-{aid}' if aid else sid


def dedupe_text(text: str, session_id, tmpdir: Path, event: str = 'UserPromptSubmit') -> str:
    """Full text on the first reminder of a session; afterwards only new / changed items (see diff_reminder).
    Any failure falls back to the full text."""
    if not session_id:
        return text
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import compact_hooks
        f = compact_hooks.dedupe_state_path(session_id, tmpdir)
        if f is None:
            return text
        items = _flat(parse_reminder(text))
        old = None
        try:
            data = json.loads(f.read_text(encoding='utf-8'))
            if isinstance(data, dict) and data.get('v') == 2 and isinstance(data.get('items'), dict):
                old = data['items']
        except (OSError, ValueError):
            old = None
        out = text if old is None else diff_reminder(text, old, event)
        try:
            f.write_text(json.dumps({'v': 2, 'items': items}, ensure_ascii=False), encoding='utf-8')
        except OSError:
            pass
        return out
    except Exception:  # noqa: BLE001 - hooks must never fail the session
        return text


def main(argv):
    sys.stdout.reconfigure(encoding='utf-8')
    cmd = argv[1] if len(argv) > 1 else 'list'
    if cmd == 'list':
        for i in watchlist.load():
            print(json.dumps(i, ensure_ascii=False))
    elif cmd == 'add':
        note = argv[2]
        check = json.loads(argv[argv.index('--check') + 1]) if '--check' in argv else None
        until = argv[argv.index('--until') + 1] if '--until' in argv else None
        print(json.dumps(watchlist.add(note, check, until), ensure_ascii=False))
    elif cmd == 'rm':
        print('removed' if watchlist.remove(int(argv[2])) else 'not found')
    elif cmd == 'refresh':
        try:
            _check_text()
        finally:
            try:
                (cache_file(kind='refresh.lock')).unlink()
            except OSError:
                pass
    elif cmd == 'check':
        if '--hook' in argv:
            event = argv[argv.index('--hook') + 1]
            try:
                payload = json.loads(sys.stdin.read() or '{}')
                if not isinstance(payload, dict):
                    payload = {}
            except (ValueError, OSError):
                payload = {}
            if is_worktree_session(payload):
                return
            if event == 'PostToolUse':
                # only remind after commands that advance game time (wait_month); other tool calls stay silent
                if 'wait_month' not in json.dumps(payload.get('tool_input') or {}, ensure_ascii=False):
                    return
            import time
            dump = config.SAVE_DIR / f'dump_{config.DUMP_SUFFIX}.sav.txt'
            text = stale_notice(dump, time.time())
            if text is None:
                try:
                    text = _check_text(allow_stale=True)
                except Exception as e:  # noqa: BLE001
                    text = f'【盯办清单】检查失败：{type(e).__name__}: {e}'
                if text:
                    text = dedupe_text(text, dedupe_key(payload), Path(tempfile.gettempdir()), event)
            if text:
                print(json.dumps({'hookSpecificOutput': {'hookEventName': event, 'additionalContext': text}}, ensure_ascii=False))
        else:
            print(_check_text() or '（清单是空的）')
    else:
        print(__doc__)


if __name__ == '__main__':
    main(sys.argv)
