"""check_outpost asked for a fleet_id even when the question was only about the system (minister 2237). Without a
fleet: the system-level checks and the usual price, a note on what needs a construction ship, no game dry run."""
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import actions_expansion, gamestate  # noqa: E402


def _snap(starbases=None):
    s = SimpleNamespace(date='2237.01.01')
    s.player_country_id = lambda: '0'
    s.fleets_of = lambda *a, **k: []
    s._section = lambda key: {'galactic_object': {'5': {'name': {'key': 'Sol'}, 'starbases': starbases or []}}}.get(key, {})
    s.fallen_empire_border = lambda sid: []
    s.fallen_empire_text = lambda sid: ''
    s.survey_progress = lambda sid: (2, 3)
    s.empire_summary = lambda pid: {'stockpile': {'alloys': 500, 'influence': 200}}
    return s


def test_precheck_without_a_fleet_checks_only_the_system():
    out = gamestate.Snapshot.outpost_precheck(_snap(), None, '5')
    assert out['fleet_id'] is None and out['likely_ok'] is True and out['blockers'] == []
    assert any('surveyed' in w for w in out['warnings'])
    assert 'construction ship' in out['needs_construction_ship']


def test_precheck_without_a_fleet_still_reports_an_occupied_system():
    out = gamestate.Snapshot.outpost_precheck(_snap(starbases=['77']), None, '5')
    assert out['likely_ok'] is False and any('Sol' in b for b in out['blockers'])


def test_precheck_with_an_unknown_fleet_still_blocks():
    out = gamestate.Snapshot.outpost_precheck(_snap(), '40', '5')
    assert out['likely_ok'] is False and any('40' in b for b in out['blockers'])


class _Pipe:
    def build_outpost(self, *a, **k):
        raise AssertionError('no fleet: the game must not be asked')


def test_action_without_fleet_does_not_ask_the_game():
    snap = _snap()
    snap.outpost_precheck = lambda f, sid: gamestate.Snapshot.outpost_precheck(snap, f, sid)
    ctx = SimpleNamespace(snapshot=lambda *a: snap, pipe=lambda: _Pipe())
    out = actions_expansion._check_outpost(ctx, None, '5')
    assert out['likely_ok'] is True and 'game_check' not in out
    assert 'construction ship' in out['needs_construction_ship']
    assert 'cost' in out
