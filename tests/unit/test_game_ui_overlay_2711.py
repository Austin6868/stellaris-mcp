"""Minister 2711: new_game failed with 'the empire dialog did not open after two clicks on New Game': the shell app's
lock overlay lay on the game and took the clicks. game_ui.uncover makes it click-through for the click."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'mcp_server'))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))

from stellaris_mcp import game_ui  # noqa: E402

GAME, OVERLAY, OTHER = 0x100, 0x200, 0x300


class Desk:
    """Windows stacked on the click point; a click-through window is skipped by WindowFromPoint."""

    def __init__(self, stack, titles):
        self.stack, self.titles = stack, titles
        self.styles = {h: 0x8200000 for h in stack}

    def root_at(self, _x, _y):
        for h in self.stack:
            if not self.styles[h] & game_ui.WS_EX_TRANSPARENT:
                return h
        return 0

    def kw(self):
        return dict(root_at=self.root_at, title=self.titles.get, get_style=self.styles.__getitem__,
                    set_style=self.styles.__setitem__, sleep=lambda _s: None)


def test_lock_overlay_is_made_click_through_and_restored():
    desk = Desk([OVERLAY, GAME], {OVERLAY: game_ui.LOCK_OVERLAY_TITLE})
    changed = game_ui.uncover(GAME, 140, 430, **desk.kw())
    assert desk.root_at(0, 0) == GAME
    assert desk.styles[OVERLAY] & game_ui.WS_EX_LAYERED
    game_ui.restore(changed, set_style=desk.styles.__setitem__)
    assert desk.styles[OVERLAY] == 0x8200000
    assert desk.root_at(0, 0) == OVERLAY


def test_uncovered_game_changes_nothing():
    desk = Desk([GAME], {})
    assert game_ui.uncover(GAME, 1, 1, **desk.kw()) == []


def test_other_window_on_the_point_is_named_and_overlay_restored():
    desk = Desk([OVERLAY, OTHER, GAME], {OVERLAY: game_ui.LOCK_OVERLAY_TITLE, OTHER: 'Notepad'})
    with pytest.raises(game_ui.CoveredError, match='Notepad'):
        game_ui.uncover(GAME, 1, 1, **desk.kw())
    assert desk.styles[OVERLAY] == 0x8200000


def test_click_uncovers_before_the_cursor_moves():
    src = Path(game_ui.__file__).read_text(encoding='utf-8')
    body = src.split('def click(', 1)[1].split('\ndef ', 1)[0]
    assert body.index('uncover(') < body.index('SetCursorPos(p.x'), 'click must make the overlay click-through first'
    assert 'restore(changed)' in body.split('finally:', 1)[1]
    assert src.count('SetCursorPos(') == body.count('SetCursorPos(') == 3, 'the cursor moves only inside click'


def test_new_game_reports_covered_error():
    src = Path(game_ui.__file__).read_text(encoding='utf-8')
    assert 'except CoveredError as exc:' in src.split('def new_game_from_menu(', 1)[1]


def test_timelapse_date_probe_skips_outside_a_game(monkeypatch):
    import timelapse
    monkeypatch.setattr(timelapse, 'read_state', lambda: 'front_end')

    calls = []

    class Boom:
        def exec_lines(self, *a, **_k):
            calls.append(a)

    import stellaris_mcp.console as console
    monkeypatch.setattr(console, 'GameConsole', Boom)
    assert timelapse.read_game_date() is None
    assert calls == [], 'no effect may run at the main menu'
