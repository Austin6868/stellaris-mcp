"""tools/camera_home.py: when the watcher recentres the galaxy map (pure logic, no game)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
import camera_home  # noqa: E402


def test_recentres_once_per_absence():
    w = camera_home.Watch(idle_s=60)
    assert not w.tick(0, at_game=False)          # away, not long enough yet
    assert not w.tick(59, at_game=False)
    assert w.tick(60, at_game=False)
    w.done(60, ok=True)
    assert not w.tick(500, at_game=False)        # nobody touched the game since: leave the view alone
    assert not w.tick(600, at_game=True)         # the user is back
    assert not w.tick(630, at_game=False)        # left again: the clock restarts here
    assert w.tick(690, at_game=False)


def test_refused_recentre_is_retried_later_not_every_poll():
    w = camera_home.Watch(idle_s=60)
    w.tick(0, at_game=False)
    assert w.tick(60, at_game=False)
    w.done(60, ok=False)                         # a popup was open
    assert not w.tick(65, at_game=False)
    assert w.tick(60 + camera_home.RETRY_S, at_game=False)


def test_user_at_the_game_always_wins():
    w = camera_home.Watch(idle_s=60)
    w.tick(0, at_game=False)
    assert not w.tick(100, at_game=True)
    assert not w.tick(120, at_game=False)
