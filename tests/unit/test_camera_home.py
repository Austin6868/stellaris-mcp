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


# campaign 9, 2211: the eight UNE systems (save coordinates) in the 2000x1392 game window
UNE = [(-89.99, 287.31), (-145.45, 280.87), (-119.55, 277.61), (-107.99, 305.75), (-99.38, 265.29),
       (-147.54, 256.51), (-119.11, 252.07), (-133.39, 238.67)]


def test_territory_frame_is_the_padded_box():
    cx, cy, w, h = camera_home.territory_frame([(0, 0), (10, 20)], pad=5)
    assert (cx, cy, w, h) == (5, 10, 20, 30)


def test_camera_for_fits_the_border_into_the_free_part_of_the_window():
    win_w, win_h = 2000, 1392
    x, y, height = camera_home.camera_for(UNE, win_w, win_h)
    assert 300 < height < 400                      # 400 was loose and 300 cut the border, both seen live
    px_x, px_y = camera_home.KX * win_h / height, camera_home.KY * win_h / height
    left, top, right, bottom = camera_home.FREE
    pad = camera_home.BORDER_PAD
    for sx, sy in UNE:
        for dx, dy in ((-pad, 0), (pad, 0), (0, -pad), (0, pad)):
            screen_x = win_w / 2 + px_x * (x / 2 - (sx + dx))     # screen x runs against the save's x
            screen_y = win_h / 2 + px_y * ((sy + dy) - y / 2)
            assert left * win_w <= screen_x <= right * win_w
            assert top * win_h <= screen_y <= bottom * win_h


def test_camera_for_one_system_still_gives_a_usable_height():
    _, _, height = camera_home.camera_for([(10.0, 10.0)], 2000, 1392)
    assert 50 < height < 200


def test_share_in_view_tells_a_framed_empire_from_empty_space():
    """2026-12-19: 357 of 400 timelapse frames showed empty space, because the map had slid off the empire."""
    pts = [(-150.0, 280.0), (-230.0, 300.0), (-190.0, 340.0), (-180.0, 310.0)]
    x, y, height = camera_home.camera_for(pts, 2000, 1392)
    assert camera_home.share_in_view(pts, x, y, height, 2000, 1392) == 1.0
    assert camera_home.share_in_view(pts, -1000.0, 1000.0, height, 2000, 1392) == 0.0     # the corner the map slides to
    assert 0 < camera_home.share_in_view(pts, pts[0][0] * 2, pts[0][1] * 2, 100.0, 2000, 1392) < 0.6    # a close-up
    assert camera_home.share_in_view([], x, y, height, 2000, 1392) is None


def test_watcher_keeps_running_while_the_game_is_gone(monkeypatch):
    """A relaunch (load_game) can keep the window away for minutes; a second watcher exits on the mutex, so this one must
    not quit (2026-12-29: no watcher left after a relaunch, the camera stayed where it was)."""
    import types
    polls = {'n': 0}

    def wait(_h, _ms):
        polls['n'] += 1
        return camera_home.WAIT_OBJECT_0 if polls['n'] > 100 else 0x102      # 100 polls = 500 s without a game

    k32 = types.SimpleNamespace(CreateMutexW=lambda *a: 1, CreateEventW=lambda *a: 2, WaitForSingleObject=wait)
    monkeypatch.setattr(camera_home, 'kernel32', k32)
    monkeypatch.setattr(camera_home.ctypes, 'get_last_error', lambda: 0)
    seen = []
    monkeypatch.setattr(camera_home.keyboard, 'find_game_window', lambda: seen.append(1))
    assert camera_home.watch(60) == 0
    assert len(seen) == 100


def _watch_with_camera(monkeypatch, view, at_game=lambda n: False, polls=60):
    """Run the watch loop for `polls` polls of 5 s with a fake camera; returns the poll numbers it framed at."""
    import json
    import types
    n, framed = {'n': 0}, []

    def wait(_h, _ms):
        n['n'] += 1
        return camera_home.WAIT_OBJECT_0 if n['n'] > polls else 0x102

    def recentre(_hwnd):
        framed.append(n['n'])
        camera_home._framed[:] = UNE
        return True, ''

    k32 = types.SimpleNamespace(CreateMutexW=lambda *a: 1, CreateEventW=lambda *a: 2, WaitForSingleObject=wait)
    rect = types.SimpleNamespace(GetClientRect=lambda _h, r: (setattr(r._obj, 'right', 2000), setattr(r._obj, 'bottom', 1392)))
    client = types.SimpleNamespace(camera_frame=lambda: {'output': json.dumps(view(n['n']))})
    monkeypatch.setattr(camera_home, 'kernel32', k32)
    monkeypatch.setattr(camera_home, 'user32', rect)
    monkeypatch.setattr(camera_home, '_framed', [])
    monkeypatch.setattr(camera_home, 'recentre', recentre)
    monkeypatch.setattr(camera_home, 'user_at_game', lambda _h, _i: at_game(n['n']))
    monkeypatch.setattr(camera_home.ctypes, 'get_last_error', lambda: 0)
    monkeypatch.setattr(camera_home.time, 'monotonic', lambda: n['n'] * 5.0)
    monkeypatch.setattr(camera_home.keyboard, 'find_game_window', lambda: 1)
    monkeypatch.setattr(camera_home.pipe, 'PipeClient', lambda: client)
    camera_home.watch(60)
    return framed


def _view(x, y, height, **kw):
    return {'galaxy_map': True, 'busy': False, 'x': x, 'y': y, 'height': height, **kw}


def test_a_map_that_slid_off_the_empire_is_framed_again(monkeypatch):
    """2026-12-29: the user saw only empty space; one frame per absence left a later slide to the corner in place."""
    home = camera_home.camera_for(UNE, 2000, 1392)
    first = _watch_with_camera(monkeypatch, lambda n: _view(*home))
    assert len(first) == 1                                                        # still on the empire: left alone
    slid = _watch_with_camera(monkeypatch, lambda n: _view(-1000.0, 1000.0, home[2]) if 30 <= n < 36 else _view(*home))
    assert len(slid) == 2 and 30 <= slid[1] <= 36


def test_slide_check_leaves_the_user_and_system_views_alone(monkeypatch):
    height = camera_home.camera_for(UNE, 2000, 1392)[2]
    corner = _view(-1000.0, 1000.0, height)
    assert len(_watch_with_camera(monkeypatch, lambda n: corner, at_game=lambda n: n > 14)) == 1
    assert len(_watch_with_camera(monkeypatch, lambda n: {**corner, 'galaxy_map': False})) == 1
    assert len(_watch_with_camera(monkeypatch, lambda n: {**corner, 'busy': True})) == 1
