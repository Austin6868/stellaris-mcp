"""move_fleet with the order in the save but no path yet (minister 2299.07.06: Susquehanna 1636 -> Sterope 422, confirmed, no
game_eta and no word about it): the read-back waits for the date, then says the rough estimate or that the arrival is unknown."""
import pytest

from stellaris_mcp import actions_core as core, actions_design

from test_move_fleet_dropped import _IDLE, _snap

_MM = {'coordinate': {'origin': '2'}, 'state': 'move_wind_up', 'target_coordinate': {'origin': '553'}}
_HELD = dict(_IDLE, current_order={'move_order': {}}, movement_manager=_MM)
_DATED = dict(_HELD, movement_manager=dict(_MM, path={'date': '2459.03.11', 'node': [{'coordinate': {'origin': '310'}},
                                                                                    {'coordinate': {'origin': '553'}}]}))


class _Ctx:
    def __init__(self, *fleets):
        self.fleets, self.reads = list(fleets), 0

    def snapshot(self, max_age_s=None):
        f = self.fleets[min(self.reads, len(self.fleets) - 1)]
        self.reads += 1
        return _snap(f)


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr('time.sleep', lambda _t: None)
    monkeypatch.setattr(actions_design, 'travel_calibration', lambda s: {})
    monkeypatch.setattr(actions_design, 'route_estimate', lambda s, f, path, cal: {'days_est': 88, 'days_basis': 'test'})


def _res(**kw):
    return {'ok': True, 'post_check': {'check': 'move', 'fleet_id': 727, 'dst': '553', 'append': False, 'reasons': [],
                                       'bfs': ['2', '310', '553'], **kw}}


def test_date_that_appears_on_a_later_read_is_reported():
    ctx, res = _Ctx(_HELD, _HELD, _DATED), _res()
    core._apply_post_check(ctx, res)
    assert res['game_eta'] == '2459.03.11' and res['game_eta_days'] == 70 and ctx.reads == 3
    assert 'eta_note' not in res and 'days_est' not in res and core.READ_AGAIN not in res


def test_no_date_gives_the_estimate():
    ctx, res = _Ctx(_HELD), _res()
    core._apply_post_check(ctx, res)
    assert ctx.reads == core.POST_CHECK_TRIES and res['ok'] is True
    assert res['days_est'] == 88 and 'about 88 days' in res['eta_note'] and 'fleet_orders {fleet_id: 727}' in res['eta_note']
    assert core.READ_AGAIN not in res and 'game_eta' not in res


@pytest.mark.parametrize('bfs, est', [(None, {'days_est': 88, 'days_basis': 'x'}), (['2', '310', '553'], {}),
                                      (['2', '310', '553'], None)])
def test_no_date_and_no_estimate_says_unknown(monkeypatch, bfs, est):
    def route_estimate(*a):
        if est is None:
            raise KeyError('no speed')
        return est
    monkeypatch.setattr(actions_design, 'route_estimate', route_estimate)
    res = _res(bfs=bfs)
    core._apply_post_check(_Ctx(_HELD), res)
    assert 'UNKNOWN' in res['eta_note'] and 'days_est' not in res and res['ok'] is True


def test_order_lost_while_waiting_is_still_a_dropped_move():
    res = _res()
    core._apply_post_check(_Ctx(_HELD, _IDLE), res)
    assert res['ok'] is False and 'order_dropped_warning' in res and 'eta_note' not in res


@pytest.mark.parametrize('fleet, kw', [(_HELD, {'append': True}), (_DATED, {}),
                                       (dict(_HELD, movement_manager=dict(_MM, coordinate={'origin': '553'})), {})])
def test_no_waiting_when_no_date_is_due(fleet, kw):
    ctx, res = _Ctx(fleet), _res(**kw)
    core._apply_post_check(ctx, res)
    assert ctx.reads == 1 and 'eta_note' not in res
