"""A fleet of ours between two systems (origin 4294967295) must not make every other fleet in no system visible (live
2305.06: nearby_fleets listed foreign empires' fleets in hyperspace as 'where our fleet is'). Hand-built snapshot only."""
from types import SimpleNamespace

import pytest

from stellaris_mcp import actions_core, actions_fleets, actions_war

NOWHERE = 4294967295


def fleet(at, power=100.0, ship_class='shipclass_military', path=(), **extra):
    mm = {'state': 'move_galaxy' if at == NOWHERE else 'move_idle', 'coordinate': {'origin': at, 'x': 1, 'y': 2},
          'path': {'node': [{'coordinate': {'origin': n}} for n in path]}}
    return {'name': 'F', 'ship_class': ship_class, 'military_power': power, 'movement_manager': mm, **extra}


OURS = {'10': fleet(1, 200.0), '11': fleet(NOWHERE, path=(NOWHERE, 5)),
        '12': fleet(NOWHERE, mia_type='mia_emergency_ftl', return_date='2306.01.01'), '13': fleet(9)}
THEIRS = {'20': fleet(NOWHERE), '21': fleet(9), '22': fleet(5), '23': fleet(1),
          '24': fleet(NOWHERE, mia_type='mia_emergency_ftl', return_date='2306.01.01')}


@pytest.fixture
def ctx(monkeypatch):
    countries = {'1': OURS, '2': THEIRS}
    countries = {k: {'name': f'C{k}', 'type': 'default', 'fleets_manager': {'owned_fleets': [{'fleet': int(f)} for f in v]}}
                 for k, v in countries.items()}
    sections = {'fleet': {**OURS, **THEIRS}, 'galactic_object': {'1': {'hyperlane': []}, '9': {'hyperlane': []}}}
    s = SimpleNamespace(date='2305.06.07', player_country_id=lambda: '1', countries=lambda: countries,
                        country=lambda cid: (str(cid), countries[str(cid)]), known_country_ids=lambda: {'2'},
                        pre_communications_ids=lambda: set(), _section=lambda k: sections.get(k, {}),
                        _system_name=lambda x: f'Sys{x}', _STATION_CLASSES=())
    monkeypatch.setattr(actions_fleets, '_visible_systems', lambda s, n: {'1': 0})
    monkeypatch.setattr(actions_fleets, '_at_war_with', lambda s: set())
    monkeypatch.setattr(actions_fleets, '_system_controllers', lambda s: {})
    monkeypatch.setattr(actions_fleets, '_jump_points', lambda s: {})
    return SimpleNamespace(snapshot=lambda max_age_s=60: s)


def test_fleet_system_id():
    assert actions_core.fleet_system_id(fleet(7)) == '7'
    assert actions_core.fleet_system_id(fleet(NOWHERE)) is None
    assert actions_core.fleet_system_id({}) is None and actions_core.fleet_system_id(None) is None


def test_nearby_fleets_lists_no_fleet_in_no_system(ctx):
    r = actions_fleets._nearby_fleets(ctx)
    # 23 in our system, 21 where our fleet 13 is; 20 and 24 are in no system, 22 is where our fleet 11 is only heading
    assert {x['fleet_id']: x['system_id'] for x in r['fleets']} == {'23': '1', '21': '9'}
    assert r['my_strongest_fleet_power'] == 200.0


def test_fleet_positions_keeps_fleets_in_no_system_apart(ctx):
    r = actions_fleets._fleet_positions(ctx)
    assert [(x['system_id'], [o['fleet_id'] for o in x['others']]) for x in r['systems']] == [(1, [23]), (9, [21])]
    away = {x['fleet_id']: x for x in r['our_fleets_in_no_system']}
    assert set(away) == {11, 12}
    assert away[11]['next_system_id'] == 5 and away[11]['missing_in_action'] is None
    assert away[12]['next_system_id'] is None and away[12]['missing_in_action']['back_on'] == '2306.01.01'


def test_fleet_positions_refuses_the_no_system_id(ctx):
    r = actions_fleets._fleet_positions(ctx, system_id=NOWHERE)
    assert r['systems'] == [{'system_id': NOWHERE, 'visible': False}]


def test_war_tools_share_the_helper():
    assert actions_war.fleet_system_id is actions_core.fleet_system_id
