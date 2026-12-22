"""Minister 2409.11 (campaign 9): economy_plan priced buys at spot quotes and planned net 0 while the game charged -1040/month
against +717 income; enemy_targets gave [] although intel_report named the enemy's starbases above outpost; days_est was ~10x
too slow (a stored calibration measured on stuck fleets, partial stored paths)."""
import json

import pytest

from stellaris_mcp import actions_combat, actions_design, actions_diplomacy, actions_economy, actions_war
from tests.unit.test_minister_gaps_2400 import _OUR_FLEETS, _Ctx, _mm, _snap


@pytest.fixture
def vision(monkeypatch):
    monkeypatch.setattr(actions_combat, '_vision', lambda _s: {'1', '2', '3'})


def _citadel_hidden():
    s = _snap(_OUR_FLEETS, owned=['7', '8'])
    s.gs.data['starbase_mgr']['starbases']['50']['level'] = 'starbase_level_citadel'   # Hidden: never explored
    return s


def test_enemy_targets_lists_a_never_explored_system_our_intel_names(vision, monkeypatch):
    monkeypatch.setattr(actions_diplomacy, 'military_intel_tier', lambda _s, _c: 1)
    r = actions_war._enemy_targets(_Ctx(_citadel_hidden()))
    assert [t['system_id'] for t in r['targets']] == [3, 4, 5]
    hidden = r['targets'][2]
    assert hidden['known_from'] == 'military intel only (never explored)'
    assert hidden['starbase']['level'] == 'starbase_level_citadel' and 'military intel' in hidden['starbase']['source']
    assert 'known_from' not in r['targets'][0] and 'known_from' not in r['targets'][1]


def test_enemy_targets_never_explored_system_needs_intel(vision, monkeypatch):
    monkeypatch.setattr(actions_diplomacy, 'military_intel_tier', lambda _s, _c: 0)
    assert [t['system_id'] for t in actions_war._enemy_targets(_Ctx(_citadel_hidden()))['targets']] == [3, 4]


def test_enemy_targets_never_explored_outpost_stays_unknown(vision, monkeypatch):
    monkeypatch.setattr(actions_diplomacy, 'military_intel_tier', lambda _s, _c: 1)
    r = actions_war._enemy_targets(_Ctx(_snap(_OUR_FLEETS, owned=['7', '8'])))
    assert [t['system_id'] for t in r['targets']] == [3, 4]            # intel names starbases above outpost only


def _store_calibration(rate):
    f = actions_design._calibration_path()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({'date': '2408.11.14', 'days_per_length_median': rate, 'n': 2}), encoding='utf-8')


def _idle_snap(extra=None):
    fl = {'7': _OUR_FLEETS['7'], **(extra or {})}
    return _snap(fl, owned=['7'] + list(extra or {}))


def test_stored_implausible_calibration_is_ignored():
    _store_calibration(65.8)
    tc = actions_design.travel_calibration(_idle_snap())
    assert tc['cal'] is None
    row = actions_design.route_estimate(_idle_snap(), '7', ['1', '2', '3'], tc)
    assert row['days_est'] is None and 'move_fleet gives the game ETA' in row['days_basis']


def test_stored_plausible_calibration_is_used():
    _store_calibration(1.7)
    tc = actions_design.travel_calibration(_idle_snap())
    row = actions_design.route_estimate(_idle_snap(), '7', ['1', '2', '3'], tc)
    assert row['days_est'] == pytest.approx(170)


def _moving(target, nodes, date):
    return {'name': {'key': 'X'}, 'ship_class': 'shipclass_military', 'movement_manager': _mm(
        nodes[0], 'move_galaxy', target_coordinate={'origin': target},
        path={'node': [{'coordinate': {'origin': o}} for o in nodes], 'date': date})}


def test_partial_path_and_implausible_rate_are_no_samples():
    # 9: Home -> Brius, stored path stops at Mid; 11: Home -> Mid, 181 days for 40 length (4.5 per unit)
    s = _idle_snap({'9': _moving('3', ['1', '2'], '2400.01.21'), '11': _moving('2', ['1', '2'], '2400.07.01')})
    tc = actions_design.travel_calibration(s)
    assert tc['rates'] == {} and tc['stalled'] == {}
    assert 'stops short' in tc['skipped']['9'] and tc['skipped']['11'].startswith('implausible')
    row = actions_design.route_estimate(s, '7', ['1', '2', '3'], tc)
    assert row['days_est'] is None and 'fleet 9 stored path stops short' in row['days_basis']
    assert 'fleet 11 implausible' in row['days_basis']


def test_healthy_journey_still_calibrates():
    tc = actions_design.travel_calibration(_snap(_OUR_FLEETS, owned=['7', '8']))
    assert tc['rates'] == {'8': pytest.approx(0.5)} and tc['skipped'] == {}


def _st(buy_spent=0, sell_got=0):
    return {'budget': {'trade_expenses': {'monthly_trades': {'trade': buy_spent}},
                       'trade_income': {'monthly_trades': {'trade': sell_got}}}}


_Q = {'alloys': {'buy': 4.0, 'sell': 2.0}, 'food': {'buy': 1.0, 'sell': 0.5}, 'nothing': None}


def test_price_calibration_scales_buys_by_what_the_game_charged():
    cur = [{'side': 'buy', 'resource': 'alloys', 'amount': 100}, {'side': 'sell', 'resource': 'food', 'amount': 400}]
    cal = actions_economy.price_calibration(_st(buy_spent=600, sell_got=150), cur, _Q)
    assert cal['factors']['buy'] == {'factor': 1.5, 'game_charged': 600, 'at_spot_quotes': 400}
    assert cal['factors']['sell']['factor'] == 0.75
    assert cal['quotes']['alloys'] == {'buy': 6.0, 'sell': 1.5} and 'nothing' not in cal['quotes']


def test_price_calibration_is_conservative_and_says_when_it_cannot_measure():
    cur = [{'side': 'buy', 'resource': 'alloys', 'amount': 100}, {'side': 'sell', 'resource': 'food', 'amount': 400}]
    cal = actions_economy.price_calibration(_st(buy_spent=300, sell_got=300), cur, _Q)
    assert cal['factors']['buy']['factor'] == 1.0 and cal['factors']['sell']['factor'] == 1.0   # never cheaper / dearer
    none = actions_economy.price_calibration(_st(), [], _Q)
    assert all('no executed' in none['factors'][k]['note'] for k in ('buy', 'sell'))
    assert none['quotes']['food'] == {'buy': 1.0, 'sell': 0.5}
