"""war_guard (emperor 2448: strong fleets idled while CoM held three of our systems): the deterministic wartime checks."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from stellaris_mcp import actions_combat, actions_war, gamestate

SCRIPTS = Path(__file__).resolve().parents[2] / '.claude' / 'skills' / 'stellaris-minister' / 'scripts'
sys.path.insert(0, str(SCRIPTS))

ME, NEUTRAL, ENEMY = '1', '5', '9'
# lane chain 1-2-3-4-5-6, 7 hangs off 6. Ours: 1, 2, 3; 5 is a neutral's, 6 the enemy's.
LANES = {1: [2], 2: [1, 3], 3: [2, 4], 4: [3, 5], 5: [4, 6], 6: [5, 7], 7: [6]}
OWNERS = {'1': ME, '2': ME, '3': ME, '5': NEUTRAL, '6': ENEMY}


def fleet(at, power, dest=None, ship_class='shipclass_military'):
    mm = {'state': 'move_idle' if dest is None else 'move_galaxy', 'coordinate': {'origin': at},
          'target_coordinate': {'origin': 4294967295 if dest is None else dest}}
    return {'ship_class': ship_class, 'military_power': power, 'movement_manager': mm}


def snap(fleets, enemy_fleets=('21',)):
    F = dict(fleets)
    F['21'] = fleet(3, 5000)  # enemy raid in our system 3
    countries = {ME: {'name': 'Us', 'fleets_manager': {'owned_fleets': [{'fleet': int(k)} for k in fleets]}},
                 NEUTRAL: {'name': 'Neutral'},
                 ENEMY: {'name': 'CoM', 'fleets_manager': {'owned_fleets': [{'fleet': int(k)} for k in enemy_fleets]}}}
    sections = {'galactic_object': {str(k): {'hyperlane': [{'to': t} for t in v]} for k, v in LANES.items()}, 'fleet': F}
    return SimpleNamespace(date='2448.12.09', player_country_id=lambda: 1, countries=lambda: countries,
                           country=lambda cid: (str(cid), countries.get(str(cid))),
                           _section=lambda k: sections.get(k, {}), _system_name=lambda x: f'Sys{x}')


WAR = {'wars': [{'war_id': '7'}], 'occupied_systems': [{'system_id': 2, 'controller': int(ENEMY)}]}


@pytest.fixture(autouse=True)
def world(monkeypatch):
    holders = dict(OWNERS, **{'2': ENEMY})
    monkeypatch.setattr(actions_war, '_system_owners', lambda s: dict(OWNERS))
    monkeypatch.setattr(actions_war, '_system_controllers', lambda s: dict(holders))
    monkeypatch.setattr(actions_war, 'hostile_to_us', lambda s: {ENEMY})
    monkeypatch.setattr(actions_combat, '_vision', lambda s: {str(k) for k in LANES})
    monkeypatch.setattr(gamestate, 'move_stall', lambda s, fid: None)


def guard(fleets, ws=WAR, leashes=None):
    return actions_war.war_guard_of(snap(fleets), ws, leashes or {})


BASE = {'11': fleet(5, 10000),          # strong, idle in the neutral's system 5
        '12': fleet(1, 3000, dest=2),    # strong, ordered to the held system 2
        '13': fleet(1, 500)}             # weak and idle: never alerted


def test_held_system_answered_raided_system_unanswered_and_idle_fleet_abroad():
    g = guard(BASE)
    assert g['at_war']
    assert any(x.startswith('Sys2(2) answered: 12 (3000) heading to Sys2(2)') for x in g['info'])
    held = [a for a in g['alerts'] if a.startswith('ALERT Sys3(3)')]
    # fleet 12 heads to a neighbour of 3 but 3000 < the 5000 raiding there; 11 is the nearest strong fleet (2 jumps)
    assert len(held) == 1 and 'hostile fleets 5000 power' in held[0] and 'Nearest strong fleets: 11 ' in held[0]
    assert 'Sys5(5) idle, 2 jumps' in held[0]
    f11 = [a for a in g['alerts'] if a.startswith('ALERT fleet 11 ')]
    assert len(f11) == 1  # (a) idle and (d) abroad share one line
    assert 'idle (no move order) while Sys2(2) is held, 3 jumps away' not in f11[0]  # nearest target is 3 (2 jumps)
    assert 'idle (no move order) while Sys3(3) is raided, 2 jumps away' in f11[0]
    assert 'in Neutral territory while Sys3(3) is unanswered, 2 jumps away' in f11[0]
    assert not any('fleet 12 ' in a or 'fleet 13 ' in a for a in g['alerts'])
    assert g['threats'] == ['threat: CoM fleet 21 (5000) at Sys3(3) [in our territory]; jumps from our fleets: 11 2, 12 2']
    lines = actions_war.war_guard_lines(g)
    assert lines[:len(g['alerts'])] == g['alerts'] and lines[-1].startswith('guard: ')


def test_strong_enough_fleet_ordered_to_a_neighbour_answers_the_raid():
    g = guard(dict(BASE, **{'11': fleet(5, 10000, dest=4)}))
    assert not any(a.startswith('ALERT Sys3(3)') for a in g['alerts'])
    assert any(x.startswith('Sys3(3) answered: 11 (10000) heading to Sys4(4)') for x in g['info'])
    assert g['alerts'] == []  # 11 moves (no a), nothing is unanswered (no d)


def test_leashed_fleet_is_exempt_from_idle_and_abroad_but_systems_still_alert():
    g = guard(BASE, leashes={'11': '5'})
    assert not any(a.startswith('ALERT fleet 11 ') for a in g['alerts'])
    assert any(a.startswith('ALERT Sys3(3)') for a in g['alerts'])


def test_stalled_move_alerts_and_idle_in_enemy_space_counts_as_offensive(monkeypatch):
    monkeypatch.setattr(gamestate, 'move_stall', lambda s, fid: {'why': 'path ends short'} if fid == '12' else None)
    g = guard(dict(BASE, **{'11': fleet(6, 10000)}))
    f12 = [a for a in g['alerts'] if a.startswith('ALERT fleet 12 ')]
    assert len(f12) == 1 and 'move stalled (path ends short)' in f12[0]
    f11 = [a for a in g['alerts'] if a.startswith('ALERT fleet 11 ')]
    # idle in the enemy's system 6 is no (a), but a strong fleet abroad while 3 is unanswered is still (d)
    assert len(f11) == 1 and 'idle' not in f11[0] and 'in CoM territory while Sys3(3) is unanswered' in f11[0]


def test_idle_fleet_with_nothing_held_is_info_only_and_peace_is_silent():
    calm = {'wars': [{'war_id': '7'}], 'occupied_systems': []}
    g = actions_war.war_guard_of(snap({'11': fleet(1, 10000)}, enemy_fleets=()), calm, {})
    assert g['alerts'] == [] and g['threats'] == []
    assert g['info'] == ['fleet 11 11 (10000) at Sys1(1) idle (no move order); nothing of ours is held']
    peace = actions_war.war_guard_of(snap(BASE), {'wars': [], 'occupied_systems': []}, {})
    assert peace['at_war'] is False and actions_war.war_guard_lines(peace) == []


def test_war_loop_stops_on_a_newly_held_system_or_colony(monkeypatch):
    monkeypatch.setattr(sys, 'argv', ['war_loop.py'])  # war_loop reads its step count from argv at import
    import war_loop
    import tick_lib as T
    old = {'wars': ['7'], 'occupied_systems': ['200'], 'occupied_colonies': [], 'armies_landed_on': []}
    taken = dict(old, occupied_systems=['200', '300'])
    freed = dict(old, occupied_systems=[])
    assert war_loop.newly_held(T.war_state_changes(old, taken))
    assert not war_loop.newly_held(T.war_state_changes(old, freed))
    assert war_loop.newly_held(T.war_state_changes(old, dict(old, occupied_colonies=['20'])))
    assert not war_loop.newly_held(T.war_state_changes(old, dict(old, armies_landed_on=['20'])))
