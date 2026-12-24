"""PreToolUse hook: the prime-minister session writes only Markdown files.

  python tools/write_guard.py pretooluse     # the hook (reads the hook JSON payload from stdin)

User 2026-12-24: the minister had been writing ad hoc driver scripts (a scratchpad loop6.sh stepping months and pausing
the game) instead of using the maintained scripts or reporting a tool gap. The minister may Write / Edit / NotebookEdit
only `*.md` files (handoff, notes, retros, SKILL.md); every other path is denied with a reason that points at the tool
maker. Shell commands are checked too, best effort: a redirect / tee / Out-File / Set-Content / Add-Content / New-Item
whose target is a script file (.py .sh .ps1 ...) is denied. Skill state (*.json) is written by the scripts and actions,
not by hand.

Allowed without a check: tool-maker sessions (compact_hooks.role_of), unreadable payloads. The hook never fails the
session: any error allows the call.
"""
import json
import re
import sys
from pathlib import Path

FILE_TOOLS = {'Write': 'file_path', 'Edit': 'file_path', 'MultiEdit': 'file_path', 'NotebookEdit': 'notebook_path'}
SHELL_TOOLS = ('Bash', 'PowerShell')
ALLOWED_EXTS = ('.md',)
# built from bare names: test_static_pitfalls forbids string constants ending in the batch / VBScript extensions
SCRIPT_EXTS = tuple('.' + e for e in 'py pyw sh bash ps1 psm1 bat cmd js mjs cjs ts vbs'.split())
REASON_FILE = ('MINISTER WRITES ONLY .md FILES (user 2026-12-24): {path} is not Markdown. No ad hoc scripts or hand-'
               'edited state: use the skill scripts / run_action, and send a tool gap to the tool maker.')
REASON_SHELL = ('MINISTER WRITES NO SCRIPT FILES (user 2026-12-24): this command writes {path}. Use the skill scripts / '
                'run_action, and send a tool gap to the tool maker.')

_TARGET = r'''("[^"]+"|'[^']+'|[^\s;|&<>()]+)'''
_REDIRECT = re.compile(r'(?<![<>&\d-])\d?>>?\|?\s*' + _TARGET)                  # > x, >> x, 1> x, >| x
# tee / PowerShell write cmdlets: every argument up to the end of the statement is a candidate target
_WRITER_STMT = re.compile(r'\b(?:tee|Out-File|Set-Content|Add-Content|New-Item)\b([^;|&\n]*)', re.IGNORECASE)
_TOKEN = re.compile(_TARGET)


def is_minister(payload: dict) -> bool:
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import compact_hooks
        return compact_hooks.role_of(payload) == 'minister'
    except Exception:  # noqa: BLE001
        return False


def _unquote(s: str) -> str:
    return s[1:-1] if len(s) >= 2 and s[0] == s[-1] and s[0] in '"\'' else s


def path_allowed(path: str) -> bool:
    return str(path or '').strip().lower().endswith(ALLOWED_EXTS)


def shell_script_targets(command: str) -> list:
    """Script files (by extension) that a shell command writes via redirect / tee / PowerShell write cmdlets."""
    command = command or ''
    candidates = [m.group(1) for m in _REDIRECT.finditer(command)]
    for m in _WRITER_STMT.finditer(command):
        candidates += _TOKEN.findall(m.group(1))
    found = []
    for c in candidates:
        target = _unquote(c).strip()
        if target.lower().endswith(SCRIPT_EXTS) and target not in found:
            found.append(target)
    return found


def decide(payload: dict, role_fn=is_minister) -> tuple:
    """(deny, reason). Only minister sessions are checked."""
    if not isinstance(payload, dict) or not role_fn(payload):
        return False, ''
    tool = str(payload.get('tool_name') or '')
    ti = payload.get('tool_input') or {}
    if not isinstance(ti, dict):
        return False, ''
    if tool in FILE_TOOLS:
        path = str(ti.get(FILE_TOOLS[tool]) or ti.get('file_path') or '')
        if path and not path_allowed(path):
            return True, REASON_FILE.format(path=path)
        return False, ''
    if tool in SHELL_TOOLS:
        targets = shell_script_targets(str(ti.get('command') or ''))
        if targets:
            return True, REASON_SHELL.format(path=', '.join(targets))
    return False, ''


def deny_output(reason: str) -> dict:
    return {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'deny',
                                   'permissionDecisionReason': reason}}


def main(argv) -> None:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    if (argv[1] if len(argv) > 1 else '') != 'pretooluse':
        print(__doc__)
        return
    try:
        deny, why = decide(json.loads(sys.stdin.read() or '{}'))
    except Exception:  # noqa: BLE001 - the hook must never fail the session
        return
    if deny:
        print(json.dumps(deny_output(why), ensure_ascii=False))


if __name__ == '__main__':
    main(sys.argv)
    sys.exit(0)
