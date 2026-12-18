"""The strip's mute button (user, 2026-12-17: "mute the game on a button outside of the glow")."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
import game_audio as GA  # noqa: E402


def test_next_mute():
    assert GA.next_mute('status', [False]) is None
    assert GA.next_mute('mute', [False]) is True
    assert GA.next_mute('unmute', [True]) is False
    assert GA.next_mute('toggle', [False]) is True
    assert GA.next_mute('toggle', [True, True]) is False
    assert GA.next_mute('toggle', [True, False]) is True      # half muted: finish the mute
    assert GA.next_mute('toggle', []) is True


def test_mute_touches_only_the_mixer():
    """A per-program mixer mute, not a game setting: the campaign and the game's files stay as they are."""
    src = (Path(GA.__file__)).read_text(encoding='utf-8')
    for banned in ('exec_console', 'settings.txt', 'SetForegroundWindow', 'PostMessage', 'SendMessage'):
        assert banned not in src, banned
