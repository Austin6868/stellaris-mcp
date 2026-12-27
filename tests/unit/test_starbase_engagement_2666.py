"""Minister 2666.03 (campaign 9, Gozam 554): moving 1st Fleet onto the NEX citadel's star did not start combat; "can a tool
say WHY a hostile armed starbase is not fighting us?". Dump 2666.04 (RE): every weapon of our fleets held a stale target
(a destroyed ship or a ship in another system), none aimed at the citadel. starbase_engagement reports per fleet what the
weapons aim at and the shots fired since the previous call."""
from types import SimpleNamespace

import pytest

from stellaris_mcp import actions_combat, actions_war

SB_FLEET, SB_SHIP, ORBIT = '882', '2242', '5890'


class _Ctx:
    def __init__(self, s):
        self.s = s

    def snapshot(self, *_a, **_k):
        return self.s


def weapon(target, shots, ttype='0'):
    w = {'template': 'X', 'shots_fired': shots}
    if target is not None:
        w['targeting_module'] = {'target': {'type': ttype, 'id': target}}
    return w


def snap(date='2666.04.01', targets=(('7584', 100), ('9000', 50)), shots_scale=1, in_combat=False):
    ships = {'1': {'fleet': '7', 'section': [{'weapon': [weapon(t, n * shots_scale) for t, n in targets]}]},
             '7584': 'none',                          # destroyed target ship
             '9000': {'fleet': '50'},                 # NEX ship in another system
             '9100': {'fleet': '51'},                 # hostile ship here
             SB_SHIP: {'fleet': SB_FLEET}}
    fleets = {'7': {'ships': ['1'], 'military_power': 5000, 'fleet_stance': 'aggressive',
                    'movement_manager': {'coordinate': {'origin': '554', 'x': 10, 'y': 0}},
                    **({'combat': {'in_combat_with': [{'fleet': SB_FLEET}]}} if in_combat else {})},
              '50': {'ships': ['9000'], 'movement_manager': {'coordinate': {'origin': '535'}}},
              '51': {'ships': ['9100'], 'movement_manager': {'coordinate': {'origin': '554'}}},
              SB_FLEET: {'ships': [SB_SHIP], 'ship_class': 'shipclass_starbase',
                         'movement_manager': {'coordinate': {'origin': '554', 'x': 0, 'y': 0},
                                              'orbit': {'orbitable': {'planet': ORBIT}}}}}
    country = {'fleets_manager': {'owned_fleets': [{'fleet': '7'}]}}
    sec = {'ships': ships, 'fleet': fleets}
    return SimpleNamespace(date=date, _section=lambda k: sec.get(k, {}), player_country_id=lambda: 0,
                           country=lambda cid: (cid, country), _system_name=lambda sid: 'Gozam')


@pytest.fixture(autouse=True)
def setup(monkeypatch, tmp_path):
    monkeypatch.setattr(actions_war, '_hostile_starbases', lambda s, systems: [
        {'fleet_id': int(SB_FLEET), 'name': 'Citadel', 'country_id': '9', 'country': 'NEX', 'system': 'Gozam',
         'system_id': 554, 'power': 52000, 'starbase': True, 'level': 'citadel'}] if '554' in systems else [])
    monkeypatch.setattr(actions_war, 'hostile_to_us', lambda s: {'9'})
    monkeypatch.setattr(actions_combat, '_engagement_history_path', lambda: tmp_path / 'eng.json')
    monkeypatch.setattr(actions_combat, '_fleet_weapon_ranges', lambda s, fid: (40.0, 120.0))


def test_stale_targets_are_named_and_the_station_is_reported():
    r = actions_combat._starbase_engagement(_Ctx(snap()))
    (row,) = r['systems']
    assert row['system_id'] == 554 and row['starbase']['orbit_planet'] == ORBIT and row['hostile_to_us']
    (f,) = row['fleets']
    t = f['weapon_targets']
    assert (t['weapons'], t['at_gone_ship'], t['at_ship_elsewhere'], t['at_station']) == (2, 1, 1, 0)
    assert t['shots_fired_total'] == 150 and f['distance_to_station'] == 10.0 and f['stance'] == 'aggressive'
    assert 'shots_since_last_call' not in f
    assert any('STALE TARGETS' in v for v in row['verdict']) and 'what_to_try' in row


def test_aiming_at_the_station_or_in_combat_is_not_stalled():
    r = actions_combat._starbase_engagement(_Ctx(snap(targets=((SB_SHIP, 10), ('7584', 5)))))
    row = r['systems'][0]
    assert row['fleets'][0]['weapon_targets']['at_station'] == 1
    assert not any('STALE TARGETS' in v for v in row['verdict']) and 'what_to_try' not in row
    r = actions_combat._starbase_engagement(_Ctx(snap(targets=(('9100', 1), (None, 0)), in_combat=True)))
    f = r['systems'][0]['fleets'][0]
    assert f['in_combat_with_station'] and f['weapon_targets']['at_ship_here'] == 1 and f['weapon_targets']['no_target'] == 1


def test_shots_since_the_previous_call():
    actions_combat._starbase_engagement(_Ctx(snap(date='2666.04.01')))
    r = actions_combat._starbase_engagement(_Ctx(snap(date='2666.04.05')))
    f = r['systems'][0]['fleets'][0]
    assert f['shots_since_last_call'] == {'since': '2666.04.01', 'shots': 0}
    assert any('fired no shot since 2666.04.01' in v for v in r['systems'][0]['verdict'])
    r = actions_combat._starbase_engagement(_Ctx(snap(date='2666.04.09', shots_scale=2)))
    assert r['systems'][0]['fleets'][0]['shots_since_last_call'] == {'since': '2666.04.05', 'shots': 150}


def test_out_of_range_and_no_base_here():
    s = snap()
    s._section('fleet')['7']['movement_manager']['coordinate']['x'] = 200
    r = actions_combat._starbase_engagement(_Ctx(s))
    assert any('beyond its longest weapon range 120.0' in v for v in r['systems'][0]['verdict'])
    r = actions_combat._starbase_engagement(_Ctx(snap()), system_id=12)
    assert r['systems'] == [] and 'system 12' in r['note']


def test_a_move_order_that_left_the_position_unchanged_is_flagged():
    """Minister 2666.07: 3rd Fleet sent to body 5892 on 06.02 showed orbit null and the same 37.3 distance on 07.01."""
    s = snap(date='2666.06.02')
    f7 = s._section('fleet')['7']
    f7['movement_manager'].update(state='move_idle', orbit={'orbitable': {'planet': ORBIT}}, path={'date': '2666.05.20'})
    f7['current_order'] = {'aggressive_stance_fleet_order': {'target': '4294967295',
                                                              'return_coordinate': {'target': {'type': '2', 'id': ORBIT}}}}
    f7['order_id'] = '33'
    r = actions_combat._starbase_engagement(_Ctx(s))
    f = r['systems'][0]['fleets'][0]
    assert f['movement'] == {'state': 'move_idle', 'path_date': '2666.05.20', 'current_order': 'aggressive_stance_fleet_order',
                             'order_target': None, 'returns_to': 'planet 5890', 'order_id': 33,
                             'last_jump_from_system': None, 'last_jump_to_system': None, 'last_jump_key': None}
    assert 'movement_since_last_call' not in f
    s2 = snap(date='2666.07.01')
    g7 = s2._section('fleet')['7']
    g7['movement_manager'].update(state='move_idle')
    g7['order_id'] = '35'
    r = actions_combat._starbase_engagement(_Ctx(s2))
    f = r['systems'][0]['fleets'][0]
    assert f['movement_since_last_call'] == {'since': '2666.06.02', 'moved': 0.0, 'orbit_before': ORBIT, 'orbit_now': None,
                                             'orders_given': 2}
    assert any('NOT MOVED - 2 order(s) given since 2666.06.02' in v for v in r['systems'][0]['verdict'])
    # a fleet that did move is not flagged
    s3 = snap(date='2666.08.01')
    s3._section('fleet')['7']['movement_manager']['coordinate']['x'] = 30
    s3._section('fleet')['7']['order_id'] = '36'
    r = actions_combat._starbase_engagement(_Ctx(s3))
    assert r['systems'][0]['fleets'][0]['movement_since_last_call']['moved'] == 20.0
    assert not any('NOT MOVED' in v for v in r['systems'][0]['verdict'])


def test_history_written_before_movement_tracking_still_reads(tmp_path):
    import json
    (tmp_path / 'eng.json').write_text(json.dumps({'7': [['2666.06.01', 100]]}), encoding='utf-8')
    r = actions_combat._starbase_engagement(_Ctx(snap(date='2666.06.02', targets=(('7584', 100),))))
    f = r['systems'][0]['fleets'][0]
    assert f['shots_since_last_call'] == {'since': '2666.06.01', 'shots': 0} and 'movement_since_last_call' not in f


def _moved_snap(date, order_id, path_date, jump_from=None, jx='1', state='move_idle'):
    s = snap(date=date)
    f7 = s._section('fleet')['7']
    f7['movement_manager'].update(state=state, path={'date': path_date})
    if jump_from:
        f7['movement_manager']['last_ftl_jump'] = {'from': {'x': jx, 'y': '2', 'origin': jump_from}, 'to': '554'}
    f7['order_id'] = str(order_id)
    return s


def test_a_round_trip_between_two_calls_is_not_not_moved():
    """Minister 2667.04: 1st Fleet left Gozam 554 for Tendor 300 after the 02.01 call and was back by 04.01, same position;
    NOT MOVED fired. The save keeps the last FTL jump (from system 300) and the idle path's end date (2667.03.30)."""
    actions_combat._starbase_engagement(_Ctx(_moved_snap('2667.02.01', 40, '2666.12.10', jump_from='535', jx='9')))
    r = actions_combat._starbase_engagement(_Ctx(_moved_snap('2667.04.01', 43, '2667.03.30', jump_from='300')))
    row = r['systems'][0]
    ms = row['fleets'][0]['movement_since_last_call']
    assert ms['moved'] == 0.0 and ms['jumped'] and ms['journey_ended_after'] and ms['journey_ended'] == '2667.03.30'
    assert row['fleets'][0]['movement']['last_jump_from_system'] == '300'
    assert any('WENT AND CAME BACK' in v and 'system 300' in v for v in row['verdict'])
    assert not any('NOT MOVED' in v for v in row['verdict'])


def test_history_without_a_jump_key_still_sees_the_journey_end():
    actions_combat._starbase_engagement(_Ctx(_moved_snap('2667.02.01', 40, '2666.12.10')))  # no jump recorded
    r = actions_combat._starbase_engagement(_Ctx(_moved_snap('2667.04.01', 42, '2667.03.30', jump_from='300')))
    ms = r['systems'][0]['fleets'][0]['movement_since_last_call']
    assert 'jumped' not in ms and ms['journey_ended_after']
    assert any('WENT AND CAME BACK' in v and 'journey ended 2667.03.30' in v for v in r['systems'][0]['verdict'])


def test_no_journey_since_the_previous_call_rules_out_a_round_trip():
    actions_combat._starbase_engagement(_Ctx(_moved_snap('2667.02.01', 40, '2666.12.10', jump_from='300')))
    r = actions_combat._starbase_engagement(_Ctx(_moved_snap('2667.04.01', 41, '2666.12.10', jump_from='300')))
    row = r['systems'][0]
    ms = row['fleets'][0]['movement_since_last_call']
    assert ms['jumped'] is False and ms['journey_ended_after'] is False
    (v,) = [v for v in row['verdict'] if 'NOT MOVED' in v]
    assert 'did not go and come back' in v and 'stance changes' in v
    # a moving fleet's path date is a planned arrival, not a finished journey
    r = actions_combat._starbase_engagement(_Ctx(_moved_snap('2667.05.01', 42, '2667.09.01', jump_from='300',
                                                             state='moving')))
    assert 'journey_ended_after' not in r['systems'][0]['fleets'][0]['movement_since_last_call']
