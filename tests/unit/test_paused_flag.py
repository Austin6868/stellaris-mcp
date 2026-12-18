"""The paused state is read from the game (lifecycle_status 'paused'), not found out by toggling the pause twice.

2026-12-18: the tick header printed 'pause=?' because the only way to know was the console toggle (two commands, a frame
in the other state). The flag's offset comes from the game's own `game_paused` handler through a signature."""
import json
import re
from pathlib import Path

from stellaris_mcp import actions_events, actions_lifecycle

ROOT = Path(__file__).resolve().parents[2]


class _Pipe:
    def __init__(self, status, toggle_says='Toggled paused state to true'):
        self.status, self.toggle_says, self.console = status, toggle_says, []

    def request(self, op, **kw):
        assert op == 'lifecycle_status'
        return {'ok': True, 'output': json.dumps(self.status)}

    def exec_console(self, cmd):
        self.console.append(cmd)
        return {'output': self.toggle_says}


class _Ctx:
    def __init__(self, pipe):
        self._pipe = pipe

    def pipe(self):
        return self._pipe


def test_is_paused_uses_the_read_and_does_not_toggle():
    for flag in (True, False):
        p = _Pipe({'state': 'in_game', 'paused': flag})
        assert actions_events._is_paused(p) is flag
        assert p.console == []


def test_is_paused_falls_back_to_the_toggle_without_the_flag():
    for status in ({'state': 'in_game'}, {'state': 'in_game', 'paused': None}):
        p = _Pipe(status)
        assert actions_events._is_paused(p) is False  # the toggle paused it: it was running
        assert p.console == ['game_paused', 'game_paused']


def test_is_paused_survives_a_pipe_without_the_lifecycle_op():
    class Old(_Pipe):
        def request(self, op, **kw):
            raise RuntimeError('unknown op')
    p = Old({}, toggle_says='Toggled paused state to false')
    assert actions_events._is_paused(p) is True


def test_lifecycle_status_passes_paused_through():
    assert actions_lifecycle._lifecycle_status(_Ctx(_Pipe({'state': 'in_game', 'paused': True})))['paused'] is True
    assert actions_lifecycle._lifecycle_status(_Ctx(_Pipe({'state': 'in_game', 'paused': False})))['paused'] is False
    assert actions_lifecycle._lifecycle_status(_Ctx(_Pipe({'state': 'front_end', 'paused': None})))['paused'] is None
    assert actions_lifecycle._lifecycle_status(_Ctx(_Pipe({'state': 'in_game'})))['paused'] is None


def test_native_reads_the_flag_offset_from_the_games_code():
    sigs = (ROOT / 'native/src/signatures.h').read_text(encoding='utf-8')
    emp = (ROOT / 'native/src/empire.cpp').read_text(encoding='utf-8')
    assert 'kGamePausedFlag' in sigs and 'kGpFlagOff' in sigs
    assert re.search(r'find_first\("GamePausedFlag", kGamePausedFlag, &hits\); p && hits == 1', emp)
    assert re.search(r'G\.paused_off = scan::disp32\(p \+ kGpFlagOff\)', emp)
    body = emp[emp.index('std::string lifecycle_status_json()'):]
    body = body[:body.index('\n}\n')]
    assert 'paused_off' in body and 'safe_read_u8' in body and '\\"paused\\"' in body
    assert '0x594' not in emp  # the 4.6.2 value: never hardcoded
