"""set_game_speed: key plan, rate measurement and refusals, without a game."""
import pytest

from stellaris_mcp import game_speed


def test_key_plan_clamps_low_then_climbs():
    assert game_speed.key_plan(1) == ['-'] * 4
    assert game_speed.key_plan(5) == ['-'] * 4 + ['+'] * 4
    assert game_speed.key_plan(3) == ['-'] * 4 + ['+'] * 2


@pytest.mark.parametrize('bad', [0, 6, -1, '3'])
def test_key_plan_refuses_out_of_range(bad):
    with pytest.raises(ValueError):
        game_speed.key_plan(bad)


def test_normalize_and_days():
    assert game_speed.normalize_date('2200.1.5') == '2200.01.05'
    assert game_speed.normalize_date('x') is None
    assert game_speed.date_days('2200.02.01') - game_speed.date_days('2200.01.01') == 30


class FakeGame:
    """Speed s gives s days per second; '+'/'-' move it within 1..5."""
    def __init__(self, speed=3, paused=False):
        self.speed, self.paused_flag, self.t, self.days = speed, paused, 0.0, game_speed.date_days('2200.01.01')
        self.keys = []

    def post(self, k):
        self.keys.append(k)
        self.speed = min(5, self.speed + 1) if k == '+' else max(1, self.speed - 1)

    def sleep(self, s):
        self.t += s
        if not self.paused_flag:
            self.days += s * self.speed

    def clock(self):
        return self.t

    def read_date(self):
        d = int(self.days)
        y, r = divmod(d, 360)
        m, dd = divmod(r - 1, 30)
        return f'{y}.{m + 1:02d}.{dd + 1:02d}'


def run(g, target):
    return game_speed.set_speed(target, post=g.post, read_date=g.read_date, paused=lambda: g.paused_flag,
                                sleep=g.sleep, clock=g.clock)


def test_running_game_measures_change():
    g = FakeGame(speed=2)
    out = run(g, 5)
    assert g.speed == 5 and out['verified'] and out['changed']
    assert out['after']['days_per_s'] > out['before']['days_per_s']
    assert ''.join(g.keys) == '----++++'


def test_same_speed_reports_no_change():
    g = FakeGame(speed=4)
    out = run(g, 4)
    assert out['verified'] and not out['changed'] and 'note' in out


def test_paused_game_sends_keys_unverified():
    g = FakeGame(speed=3, paused=True)
    out = run(g, 1)
    assert g.speed == 1 and out['verified'] is False and 'paused' in out['note']
    assert 'before' not in out


def test_failed_date_read_is_unverified():
    g = FakeGame(speed=1)
    out = game_speed.set_speed(3, post=g.post, read_date=lambda: None, paused=lambda: False, sleep=g.sleep,
                               clock=g.clock)
    assert out['verified'] is False and g.speed == 3


def test_action_refuses_outside_a_game(monkeypatch):
    from stellaris_mcp import actions_lifecycle

    class Ctx:
        def pipe(self):
            return object()

    monkeypatch.setattr(actions_lifecycle, '_lifecycle', lambda pipe: {'state': 'front_end'})
    out = actions_lifecycle._set_game_speed.__wrapped__(Ctx(), speed=3) if hasattr(
        actions_lifecycle._set_game_speed, '__wrapped__') else actions_lifecycle._set_game_speed(Ctx(), speed=3)
    assert out['ok'] is False and 'not in a game' in out['error']


def test_pause_during_after_window_is_not_a_change():
    """Minister 2200.11.26: wait_month paused the game at the month end inside the after window -> after 0.0."""
    g = FakeGame(speed=3)
    orig = g.post

    def post(k):
        orig(k)
        if len(g.keys) == 8:          # last key: something else pauses the game right after
            g.paused_flag = True
    out = game_speed.set_speed(5, post=post, read_date=g.read_date, paused=lambda: g.paused_flag, sleep=g.sleep,
                               clock=g.clock)
    assert out['verified'] is False and out['paused_during_measurement'] and 'changed' not in out
