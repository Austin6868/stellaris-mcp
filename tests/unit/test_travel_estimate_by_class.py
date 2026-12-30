"""Minister 2301.05.07 (campaign 10): a constructor's 8 jumps were estimated at 243 days while the game's date was about 484
days away. The rate came from another fleet's last 1-2 jumps, scaled by the momentary velocity in the save."""
import json

import pytest

from stellaris_mcp import actions_design, actions_fleets
from tests.unit.test_minister_gaps_2400 import _GS, _mm
from stellaris_mcp.gamestate import Snapshot

_LANE = 26.5                                                             # 8 lanes = 212, the length of the reported route
_SYSTEMS = [str(n) for n in range(1, 10)]


def _fleet(cls, first=None, days_date=None, ship=None):
    if first is None:
        return {'ship_class': cls, 'ships': [ship or '1'], 'movement_manager': _mm('1')}
    nodes = _SYSTEMS[_SYSTEMS.index(first):]
    return {'ship_class': cls, 'ships': [ship or '1'], 'movement_manager': _mm(
        first, 'move_galaxy', target_coordinate={'origin': '9'},
        path={'node': [{'coordinate': {'origin': o}} for o in nodes], 'date': days_date})}


def _snap(fleets, date='2301.05.01', speeds=None):
    s = Snapshot.__new__(Snapshot)
    s.fog = False
    go = {a: {'name': {'key': f'S{a}'}, 'hyperlane': [{'to': b, 'length': _LANE} for b in _SYSTEMS if abs(int(a) - int(b)) == 1]}
          for a in _SYSTEMS}
    s.gs = _GS({'date': date, 'player': [{'name': 'x', 'country': '0'}], 'galactic_object': go, 'war': {}, 'ship_design': {},
                'ships': {k: {'speed': v} for k, v in (speeds or {}).items()}, 'fleet': fleets,
                'country': {'0': {'type': 'default', 'name': {'key': 'UNE'},
                                  'fleets_manager': {'owned_fleets': [{'fleet': f} for f in fleets]}}}})
    return s


def _estimate(s, fid='2'):
    return actions_design.route_estimate(s, fid, _SYSTEMS, actions_design.travel_calibration(s))


def test_a_one_jump_remainder_is_not_the_basis_of_a_long_route():
    # a science ship with one lane left, 30 days: 1.13 days per unit, which gave 240 days for the constructor
    s = _snap({'2': _fleet('shipclass_constructor'), '3': _fleet('shipclass_science_ship', '8', '2301.06.01')})
    tc = actions_design.travel_calibration(s)
    assert tc['rates']['3'] == pytest.approx(30 / _LANE) and tc['measured'] == {}
    row = _estimate(s)
    assert row['length'] == 212 and 450 <= row['days_est'] <= 520 and 'constructor' in row['days_basis']


def test_another_class_on_a_long_trip_does_not_set_the_rate():
    s = _snap({'2': _fleet('shipclass_constructor'), '3': _fleet('shipclass_science_ship', '1', '2302.01.01')})
    assert _estimate(s)['days_est'] == round(212 * 2.39)


def test_the_same_class_on_a_long_trip_sets_the_rate_and_is_remembered():
    fleets = {'2': _fleet('shipclass_constructor'), '3': _fleet('shipclass_constructor', '1', '2302.06.01')}      # 390 days
    row = _estimate(_snap(fleets))
    assert row['days_est'] == 390 and '1 constructor fleet(s) with 3+ jumps left' in row['days_basis']
    later = _snap({'2': _fleet('shipclass_constructor')}, date='2303.01.01')
    row = _estimate(later)
    assert row['days_est'] == 390 and '2301.05.01' in row['days_basis']
    # an earlier date: the stored measurement belongs to another campaign
    row = _estimate(_snap({'2': _fleet('shipclass_constructor')}, date='2250.01.01'))
    assert 'usual rate of the class' in row['days_basis']


def test_the_velocity_in_the_save_changes_nothing():
    slow, fast = (_estimate(_snap({'2': _fleet('shipclass_constructor')}, speeds={'1': v})) for v in (0.17, 10.5))
    assert slow == fast


def test_an_old_format_calibration_file_is_ignored():
    f = actions_design._calibration_path()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({'date': '2301.04.01', 'days_per_length_median': 1.146, 'n': 1}), encoding='utf-8')
    assert _estimate(_snap({'2': _fleet('shipclass_constructor')}))['days_est'] == round(212 * 2.39)


def test_colony_flights_use_the_colonizer_rate():
    s = _snap({'3': _fleet('shipclass_science_ship', '1', '2302.01.01')})
    rate, basis = actions_fleets.colony_flight_rate(s)
    assert rate == 3.11 and 'colonizer' in basis
