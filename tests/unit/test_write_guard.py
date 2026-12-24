"""tools/write_guard.py: the minister writes only .md files (user 2026-12-24)."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
import write_guard as wg  # noqa: E402

MINISTER = lambda p: True  # noqa: E731
TOOLMAKER = lambda p: False  # noqa: E731


def call(tool, role_fn=MINISTER, **ti):
    return wg.decide({'tool_name': tool, 'tool_input': ti, 'cwd': 'x'}, role_fn=role_fn)


@pytest.mark.parametrize('path', ['C:/r/.claude/handoff/minister.md', 'notes/RETRO.MD', '/tmp/scratchpad/plan.md'])
def test_markdown_writes_allowed(path):
    for tool in ('Write', 'Edit', 'MultiEdit'):
        assert call(tool, file_path=path) == (False, '')


@pytest.mark.parametrize('path', ['C:/tmp/scratchpad/loop6.sh', 'x/pgf.py', '.claude/skills/stellaris-minister/'
                                  'watchlist.json', 'a.md.py', 'notes.txt', 'Makefile'])
def test_other_writes_denied(path):
    for tool in ('Write', 'Edit', 'MultiEdit'):
        deny, why = call(tool, file_path=path)
        assert deny and path in why and 'tool maker' in why


def test_notebook_denied():
    deny, _ = call('NotebookEdit', notebook_path='a.ipynb')
    assert deny


def test_toolmaker_unrestricted():
    assert call('Write', role_fn=TOOLMAKER, file_path='tools/x.py') == (False, '')
    assert call('Bash', role_fn=TOOLMAKER, command='cat > x.py <<EOF\nEOF') == (False, '')


@pytest.mark.parametrize('cmd,target', [
    ("cat > /tmp/s/loop6.sh <<'EOF'\nfor i in 1 2; do :; done\nEOF", '/tmp/s/loop6.sh'),
    ('echo x >> "C:/a b/run.py"', 'C:/a b/run.py'),
    ('printf hi 1>x.ps1', 'x.ps1'),
    ('echo x | tee -a helper.py', 'helper.py'),
    ("Set-Content -Path 'D:\\s\\go.ps1' -Value 'x'", 'D:\\s\\go.ps1'),
    ('"x" | Out-File -Encoding utf8 loop.bat', 'loop.bat'),
    ('New-Item -ItemType File -Force s.cmd', 's.cmd'),
])
def test_shell_script_writes_denied(cmd, target):
    deny, why = call('Bash', command=cmd)
    assert deny and target in why
    assert wg.shell_script_targets(cmd) == [target]


@pytest.mark.parametrize('cmd', [
    'python .claude/skills/stellaris-minister/scripts/war_loop.py 2>&1 | tee war.log',
    'python scripts/wait_month.py 1 > out.txt',
    'python tools/x.py 2>/dev/null',
    'echo $(( 3 > 2 ))',
    'Get-Content a.py | Select-String foo',
    'New-Item -ItemType Directory -Force d',
    'git diff > review.md',
    'python - <<EOF\ndef f() -> int: return 1\nEOF',
])
def test_shell_harmless_allowed(cmd):
    assert call('Bash', command=cmd) == (False, '')
    assert call('PowerShell', command=cmd) == (False, '')


def test_other_tools_and_bad_payloads_allowed():
    assert call('Read', file_path='x.py') == (False, '')
    assert wg.decide({'tool_name': 'Write', 'tool_input': 'junk'}, role_fn=MINISTER) == (False, '')
    assert wg.decide('junk', role_fn=MINISTER) == (False, '')


def test_hook_process_output():
    """End to end through stdin: a minister-like cwd (not under .claude/worktrees) is denied with hook JSON; a worktree
    cwd and garbage stdin pass silently."""
    def run(payload: str):
        return subprocess.run([sys.executable, str(ROOT / 'tools' / 'write_guard.py'), 'pretooluse'], input=payload,
                              capture_output=True, text=True, timeout=30)
    r = run(json.dumps({'tool_name': 'Write', 'cwd': 'C:/Repos/stellaris-mcp', 'session_id': 'unit-test-none',
                        'tool_input': {'file_path': 'C:/tmp/loop6.sh'}}))
    assert r.returncode == 0
    out = json.loads(r.stdout)['hookSpecificOutput']
    assert out['permissionDecision'] == 'deny' and 'loop6.sh' in out['permissionDecisionReason']
    r = run(json.dumps({'tool_name': 'Write', 'cwd': 'C:/Repos/stellaris-mcp/.claude/worktrees/w',
                        'session_id': 'unit-test-none', 'tool_input': {'file_path': 'C:/tmp/loop6.sh'}}))
    assert r.returncode == 0 and r.stdout.strip() == ''
    r = run('not json')
    assert r.returncode == 0 and r.stdout.strip() == ''


def test_settings_wire_the_hook():
    hooks = json.loads((ROOT / '.claude' / 'settings.json').read_text(encoding='utf-8'))['hooks']['PreToolUse']
    entry = next(h for h in hooks if 'write_guard.py' in h['hooks'][0]['command'])
    assert entry['hooks'][0]['command'].endswith('pretooluse')
    for tool in ('Write', 'Edit', 'MultiEdit', 'NotebookEdit', 'Bash', 'PowerShell'):
        assert tool in entry['matcher'].split('|')
