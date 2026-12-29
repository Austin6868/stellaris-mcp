"""load_game closing the game (minister 2710.01: a game launch_game.py had just started stayed at the main menu 90 s
after one WM_CLOSE). _close_game re-finds the window and re-posts WM_CLOSE, and force-closes a game not in a campaign."""
from stellaris_mcp import actions_lifecycle as lc


class _Game:
    """Fake game: the window handle changes once (window re-created while starting); WM_CLOSE to the current handle works
    only after close_works_at seconds; a kill ends everything."""

    def __init__(self, close_works_at=None, running=True):
        self.t = 0.0
        self.alive = running
        self.window = running
        self.close_works_at = close_works_at
        self.posts = []
        self.kills = 0

    def clock(self):
        return self.t

    def sleep(self, s):
        self.t += s

    def find_window(self):
        if not self.window:
            return 0
        return 0x111 if self.t < 2 else 0x222

    def processes(self):
        return 1 if self.alive else 0

    def post_close(self, h):
        self.posts.append((self.t, h))
        if self.close_works_at is not None and self.t >= self.close_works_at and h == 0x222:
            self.window = False
            self.alive = False

    def kill(self):
        self.kills += 1
        self.window = False
        self.alive = False
        return 'killed'


def _run(g, allow_kill):
    steps = []
    err = lc._close_game(steps, allow_kill=allow_kill, find_window=g.find_window, processes=g.processes,
                         post_close=g.post_close, kill=g.kill, sleep=g.sleep, clock=g.clock)
    return err, steps


def test_no_game_running_is_a_no_op():
    g = _Game(running=False)
    err, steps = _run(g, allow_kill=True)
    assert err is None and steps == [] and not g.posts and not g.kills


def test_reposts_to_the_new_window():
    g = _Game(close_works_at=5)
    err, steps = _run(g, allow_kill=True)
    assert err is None and g.kills == 0
    assert len(g.posts) == 2 and g.posts[0][1] == 0x111 and g.posts[1][1] == 0x222  # first handle was stale
    assert any('game gone' in s for s in steps)


def test_main_menu_game_that_ignores_wm_close_is_killed():
    g = _Game(close_works_at=None)
    err, steps = _run(g, allow_kill=True)
    assert err is None and g.kills == 1 and 'killed' in steps
    assert 44 <= g.t <= 47


def test_campaign_game_is_never_killed():
    g = _Game(close_works_at=None)
    err, steps = _run(g, allow_kill=False)
    assert g.kills == 0 and err and 'not force-closed' in err


def test_lingering_process_without_window_is_reported():
    g = _Game(close_works_at=None)
    g.window = False
    err, _ = _run(g, allow_kill=False)
    assert err and 'still running' in err
