"""tools/stop_guard.py: the minister's Stop hook (paused game, nothing driving it)."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))

import stop_guard as sg  # noqa: E402

NOW = 1_000_000.0
PAUSED = lambda: ('in_game', True)  # noqa: E731
NO_PROCS = lambda: []  # noqa: E731
MINISTER = lambda p: True  # noqa: E731


def _decide(tmp_path, payload=None, state=PAUSED, procs=NO_PROCS, role=MINISTER):
    return sg.decide(payload or {}, NOW, state_fn=state, procs_fn=procs, hold_path=tmp_path / 'hold.json', role_fn=role)


def test_blocks_paused_idle_minister(tmp_path):
    block, why = _decide(tmp_path)
    assert block and why.startswith('GAME PAUSED AND NOTHING RUNNING')


def test_second_stop_of_a_turn_passes(tmp_path):
    block, why = _decide(tmp_path, payload={'stop_hook_active': True})
    assert not block and 'second stop' in why


def test_toolmaker_passes(tmp_path):
    assert not _decide(tmp_path, role=lambda p: False)[0]


def test_role_from_cwd():
    assert not sg.is_minister({'cwd': 'C:/x/stellaris-mcp/.claude/worktrees/abc'})
    assert sg.is_minister({'cwd': 'C:/x/stellaris-mcp'})


def test_no_game_running_game_unknown_pass(tmp_path):
    assert not _decide(tmp_path, state=lambda: (None, None))[0]
    assert not _decide(tmp_path, state=lambda: ('front_end', True))[0]
    assert not _decide(tmp_path, state=lambda: ('in_game', False))[0]
    assert not _decide(tmp_path, state=lambda: ('in_game', None))[0]


def test_driver_process_passes(tmp_path):
    lines = [r'C:\v\python.exe C:\repo\.claude\skills\stellaris-minister\scripts\war_loop.py 6',
             r'C:\v\python.exe -m stellaris_mcp.server']
    block, why = _decide(tmp_path, procs=lambda: lines)
    assert not block and 'war_loop.py' in why
    assert sg.running_drivers(['python .claude/skills/stellaris-minister/scripts/WAIT_MONTH.py']) == ['wait_month.py']
    assert sg.running_drivers(['python -m stellaris_mcp.server', 'python tools/timelapse.py']) == []


def test_failed_process_scan_passes(tmp_path):
    assert not _decide(tmp_path, procs=lambda: None)[0]


def test_hold_passes_until_expiry(tmp_path):
    h = sg.write_hold('waiting on a Tooling hot reload', 30, NOW, tmp_path / 'hold.json')
    assert h['until'] == NOW + 1800
    block, why = _decide(tmp_path)
    assert not block and 'hot reload' in why
    assert sg.read_hold(NOW + 1801, tmp_path / 'hold.json') is None


def test_hold_capped_at_30_min_and_needs_reason(tmp_path):
    h = sg.write_hold('emperor decision', 600, NOW, tmp_path / 'hold.json')
    assert h['until'] == NOW + sg.HOLD_MINUTES * 60
    try:
        sg.write_hold('  ', 10, NOW, tmp_path / 'hold.json')
    except ValueError:
        pass
    else:
        raise AssertionError('empty reason accepted')


def test_bad_hold_file_ignored(tmp_path):
    (tmp_path / 'hold.json').write_text('{not json', encoding='utf-8')
    assert _decide(tmp_path)[0]
    (tmp_path / 'hold.json').write_text(json.dumps({'reason': 'x', 'until': 'soon'}), encoding='utf-8')
    assert _decide(tmp_path)[0]


def test_hold_file_is_gitignored():
    assert '.claude/skills/stellaris-minister/hold.json' in (ROOT / '.gitignore').read_text(encoding='utf-8')


def test_war_loop_says_loop_ended():
    src = (ROOT / '.claude' / 'skills' / 'stellaris-minister' / 'scripts' / 'war_loop.py').read_text(encoding='utf-8')
    assert 'LOOP ENDED - restart me' in src
