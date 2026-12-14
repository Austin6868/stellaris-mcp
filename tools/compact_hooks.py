"""Claude Code PreCompact / SessionStart hook helpers.

  python tools/compact_hooks.py precompact     # plain text: instructions for the compaction summary
  python tools/compact_hooks.py sessionstart   # after a compaction: pointer to (and content of) the role's handoff file

Both read the hook JSON payload from stdin and never raise (exit code 0, empty output on error).
"""
import os
import sys
import tempfile
from pathlib import Path

MAX_HANDOFF_CHARS = 6000


def _norm_cwd(payload: dict) -> str:
    return str(payload.get('cwd') or '').replace(chr(92), '/').lower()


def role_of(payload: dict) -> str:
    return 'toolmaker' if '/.claude/worktrees/' in _norm_cwd(payload) + '/' else 'minister'


def handoff_dir_of(payload: dict) -> Path:
    """Each session keeps its handoff file in its own checkout: <payload cwd>/.claude/handoff (cwd fallback)."""
    return Path(str(payload.get('cwd') or os.getcwd())) / '.claude' / 'handoff'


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


def sessionstart_text(payload: dict, handoff_dir=None, tmpdir=None) -> str:
    if payload.get('source') != 'compact':
        return ''
    tmpdir = Path(tempfile.gettempdir() if tmpdir is None else tmpdir)
    sid = ''.join(c for c in str(payload.get('session_id') or '') if c.isalnum() or c in '-_')
    if sid:
        try:
            (tmpdir / f'stellaris_watchlist_last_{sid}.txt').unlink()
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


def main(argv) -> None:
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        try:
            raw = sys.stdin.read() if not sys.stdin.isatty() else ''
        except (OSError, ValueError):
            raw = ''
        import json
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
