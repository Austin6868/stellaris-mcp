"""answer_event reports the pause state at the end (paused_after), the popups still open (open_popups_after) and, only on the
caller's explicit resume=true, continues the game when the answer worked, no popup is left and the game is paused."""
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import actions_events  # noqa: E402


class FakePipe:
    """paused: the game's flag; popups: what list_popups returns after the answer (the first call, before it, has pid 7)."""

    def __init__(self, paused, left_open=(), game_ok=True):
        self.paused, self.left_open, self.game_ok = paused, list(left_open), game_ok
        self.answered, self.console, self._listed = False, [], 0

    def list_popups(self):
        self._listed += 1
        if not self.answered:
            return {'ok': True, 'popups': [{'player_event_id': 7, 'key': 'x.1', 'shown_options': [0]}]}
        return {'ok': True, 'popups': [{'player_event_id': p, 'key': 'x.2', 'shown_options': [0]} for p in self.left_open]}

    def request(self, op, **kw):
        assert op == 'lifecycle_status'
        import json
        return {'ok': True, 'output': json.dumps({'paused': self.paused})}

    def answer_event(self, pid, idx, force=False):
        self.answered = True
        return {'ok': True, 'game_ok': self.game_ok, 'output': 'ok'}

    def exec_console(self, cmd):
        self.console.append(cmd)
        if cmd == 'game_paused false':
            self.paused = False
        return {'ok': True, 'output': ''}


class Ctx:
    def __init__(self, pipe):
        self._p = pipe

    def pipe(self):
        return self._p

    def snapshot(self, *_a, **_k):
        return None


@pytest.fixture(autouse=True)
def _fakes(monkeypatch):
    monkeypatch.setattr(time, 'sleep', lambda s: None)
    monkeypatch.setattr(actions_events, '_snap_at_hand', lambda ctx: None)
    view = {'event': 'x.1', 'shown_known': True, 'shown_source': 'game',
            'options': [{'index': 0, 'key': 'a', 'text': 'A', 'shown': True}]}
    monkeypatch.setattr(actions_events, '_popup_view', lambda *a, **k: dict(view))


def test_without_resume_a_paused_game_stays_paused_and_says_so():
    p = FakePipe(paused=True)
    r = actions_events._answer_event(Ctx(p), 7, 0)
    assert r['ok'] and r['was_paused'] is True and r['paused_after'] is True and r['open_popups_after'] == 0
    assert 'resumed' not in r and 'game_paused false' not in p.console


def test_resume_unpauses_when_nothing_is_left_open():
    p = FakePipe(paused=True)
    r = actions_events._answer_event(Ctx(p), 7, 0, resume=True)
    assert r['resumed'] is True and r['paused_after'] is False and p.console == ['game_paused false']


def test_resume_waits_when_another_popup_is_open():
    p = FakePipe(paused=True, left_open=[8])
    r = actions_events._answer_event(Ctx(p), 7, 0, resume=True)
    assert r['resumed'] is False and 'popup' in r['resume_skipped'] and r['open_popups_after'] == 1
    assert r['paused_after'] is True and 'game_paused false' not in p.console


def test_a_failed_answer_never_resumes():
    p = FakePipe(paused=True, game_ok=False)
    r = actions_events._answer_event(Ctx(p), 7, 0, resume=True)
    assert r['ok'] is False and r['resumed'] is False and 'answer' in r['resume_skipped']
    assert 'game_paused false' not in p.console


def test_resume_on_a_running_game_does_nothing():
    p = FakePipe(paused=False)
    r = actions_events._answer_event(Ctx(p), 7, 0, resume=True)
    assert r['resumed'] is False and 'not paused' in r['resume_skipped'] and p.console == []


def test_an_answer_whose_popup_left_the_list_is_confirmed_by_read_back():
    """Minister 2249: every answer_event came back `confirmed: false` because an event answer need not move any number
    the before/after comparison looks at. The popup leaving the game's open list is the read-back."""
    r = actions_events._answer_event(Ctx(FakePipe(paused=True)), 7, 0)
    assert r['ok'] and 'left' in r['read_back_confirmed']


def test_no_read_back_when_the_popup_is_still_open_or_the_answer_failed():
    still = actions_events._answer_event(Ctx(FakePipe(paused=True, left_open=[7])), 7, 0)
    assert 'read_back_confirmed' not in still and still['open_popups_after'] == 1
    failed = actions_events._answer_event(Ctx(FakePipe(paused=True, game_ok=False)), 7, 0)
    assert 'read_back_confirmed' not in failed
