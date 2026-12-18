"""Claude Code PreCompact / SessionStart hook helpers.

  python tools/compact_hooks.py precompact     # plain text: instructions for the compaction summary
  python tools/compact_hooks.py sessionstart   # after a compaction: pointer to (and content of) the role's handoff file

Both read the hook JSON payload from stdin and never raise (exit code 0, empty output on error).

The role comes from the session's cwd (inside .claude/worktrees = tool maker, else minister). A session that was
started in the wrong checkout can be registered by its Claude Code session id instead:

  python tools/compact_hooks.py setrole minister --session <id> [--home <checkout that holds .claude/handoff>]
  python tools/compact_hooks.py setrole clear --session <id>
  python tools/compact_hooks.py roles

The registry is %LOCALAPPDATA%\\stellaris_mcp\\roles.json (STELLARIS_MCP_STATE overrides the directory).
"""
import json
import os
import sys
import tempfile
from pathlib import Path

MAX_HANDOFF_CHARS = 6000
ROLES = ('toolmaker', 'minister')


def _norm_cwd(payload: dict) -> str:
    return str(payload.get('cwd') or '').replace(chr(92), '/').lower()


def roles_file(env=None) -> Path:
    env = os.environ if env is None else env
    base = env.get('STELLARIS_MCP_STATE') or os.path.join(env.get('LOCALAPPDATA') or tempfile.gettempdir(), 'stellaris_mcp')
    return Path(base) / 'roles.json'


def load_roles(roles=None) -> dict:
    try:
        data = json.loads(Path(roles_file() if roles is None else roles).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def role_override(payload: dict, roles=None) -> dict:
    """The registry entry for this session id ({'role': ..., 'home': ...}), or {} when it has none."""
    sid = str(payload.get('session_id') or '')
    entry = load_roles(roles).get(sid) if sid else None
    return entry if isinstance(entry, dict) and entry.get('role') in ROLES else {}


def set_role(session_id: str, role: str, home=None, roles=None) -> dict:
    """Register (or, with role 'clear', remove) a session; returns the registry as written."""
    f = Path(roles_file() if roles is None else roles)
    data = load_roles(f)
    if role == 'clear':
        data.pop(session_id, None)
    elif role in ROLES:
        data[session_id] = {'role': role, **({'home': str(home)} if home else {})}
    else:
        raise ValueError(f'role must be one of {ROLES} or clear')
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(data, indent=1), encoding='utf-8')
    return data


def role_of(payload: dict, roles=None) -> str:
    registered = role_override(payload, roles).get('role')
    if registered:
        return registered
    return 'toolmaker' if '/.claude/worktrees/' in _norm_cwd(payload) + '/' else 'minister'


def handoff_dir_of(payload: dict, roles=None) -> Path:
    """Each session keeps its handoff file in its own checkout: <payload cwd>/.claude/handoff (cwd fallback).
    A registered session with a home uses <home>/.claude/handoff."""
    home = role_override(payload, roles).get('home')
    return Path(str(home or payload.get('cwd') or os.getcwd())) / '.claude' / 'handoff'


def handoff_path(role: str, handoff_dir: Path) -> Path:
    return Path(handoff_dir) / f'{role}.md'


def precompact_text(payload: dict, handoff_dir=None) -> str:
    role = role_of(payload)
    handoff_dir = handoff_dir_of(payload) if handoff_dir is None else handoff_dir
    return (
        'Keep the compaction summary short (target under 800 words). Durable state lives in the handoff file '
        f'{handoff_path(role, handoff_dir)}; do not restate it at length. Always keep: the session role '
        f'({"tool maker" if role == "toolmaker" else "prime minister"}), the current task and its next concrete step, '
        'IDs / paths / commands needed to continue, uncommitted files, and anything the user decided or forbade in this '
        'session. Drop tool output dumps and resolved dead ends.'
    )


def dedupe_state_path(session_id, tmpdir=None):
    """The watchlist hook's per-session 'what was shown last' file (shared with tools/watchlist.py); None without an id."""
    sid = ''.join(c for c in str(session_id or '') if c.isalnum() or c in '-_')
    if not sid:
        return None
    return Path(tempfile.gettempdir() if tmpdir is None else tmpdir) / f'stellaris_watchlist_last_{sid}.txt'


def sessionstart_text(payload: dict, handoff_dir=None, tmpdir=None) -> str:
    if payload.get('source') != 'compact':
        return ''
    tmpdir = Path(tempfile.gettempdir() if tmpdir is None else tmpdir)
    state = dedupe_state_path(payload.get('session_id'), tmpdir)
    if state is not None:  # the earlier reminders are gone with the compacted context: the next one must be full
        try:
            state.unlink()
        except OSError:
            pass
    role = role_of(payload)
    handoff_dir = handoff_dir_of(payload) if handoff_dir is None else handoff_dir
    f = handoff_path(role, handoff_dir)
    head = f'[context was compacted] Role: {role}. Handoff file: {f}'
    try:
        body = f.read_text(encoding='utf-8')
    except OSError:
        return head + '\nThe handoff file does not exist yet; create it at the next milestone.'
    if len(body) > MAX_HANDOFF_CHARS:
        body = body[:MAX_HANDOFF_CHARS] + '\n...[truncated]'
    return head + '\n' + body


def _cli(argv) -> bool:
    """setrole / roles (no hook payload on stdin); False when argv is a hook command."""
    cmd = argv[1] if len(argv) > 1 else ''
    if cmd == 'roles':
        print(json.dumps(load_roles(), indent=1))
        return True
    if cmd != 'setrole':
        return False
    import argparse
    ap = argparse.ArgumentParser(prog='compact_hooks.py setrole')
    ap.add_argument('role', choices=[*ROLES, 'clear'])
    ap.add_argument('--session', required=True, help='Claude Code session id (the session_id the hooks receive)')
    ap.add_argument('--home', help='checkout whose .claude/handoff this session uses')
    a = ap.parse_args(argv[2:])
    print(json.dumps(set_role(a.session, a.role, a.home), indent=1))
    return True


def main(argv) -> None:
    if len(argv) > 1 and argv[1] in ('setrole', 'roles'):
        _cli(argv)
        return
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        try:
            raw = sys.stdin.read() if not sys.stdin.isatty() else ''
        except (OSError, ValueError):
            raw = ''
        try:
            payload = json.loads(raw or '{}')
            if not isinstance(payload, dict):
                payload = {}
        except ValueError:
            payload = {}
        cmd = argv[1] if len(argv) > 1 else ''
        out = precompact_text(payload) if cmd == 'precompact' else sessionstart_text(payload) if cmd == 'sessionstart' else ''
        if out:
            print(out)
    except Exception:  # noqa: BLE001 - hooks must never fail the session
        pass


if __name__ == '__main__':
    main(sys.argv)
    sys.exit(0)
