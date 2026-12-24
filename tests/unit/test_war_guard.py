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


def fleet(at, power, dest=None, ship_class='shipclass_military', eta='2449.01.10', path_end=None):
    mm = {'state': 'move_idle' if dest is None else 'move_galaxy', 'coordinate': {'origin': at},
          'target_coordinate': {'origin': 4294967295 if dest is None else dest}}
    if dest is not None:  # the game's path: nodes up to the destination (or path_end), arrival date eta
        mm['path'] = {'date': eta, 'node': [{'coordinate': {'origin': at}},
                                            {'coordinate': {'origin': dest if path_end is None else path_end}}]}
    return {'ship_class': ship_class, 'military_power': power, 'movement_manager': mm}


def snap(fleets, enemy_fleets=('21', '22')):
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
    monkeypatch.setattr(actions_combat, '_starbase_docks', lambda s: {})  # no starbases in this toy galaxy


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


def test_a_group_gathering_within_two_jumps_answers_the_raid_together():
    # minister 2449: war_map COMBINE sent Tsunami to a rally 2 jumps out; war_guard still called the target unanswered
    # and flagged the travelling fleet as "abroad". 11 (3000) -> 4 and 14 (2500) -> 5: neither alone beats 5000.
    g = guard(dict(BASE, **{'11': fleet(6, 3000, dest=4), '14': fleet(7, 2500, dest=5)}))
    assert not any(a.startswith('ALERT Sys3(3)') for a in g['alerts'])
    line = [x for x in g['info'] if x.startswith('Sys3(3) answered by a gathering group')]
    assert len(line) == 1 and '11 (3000) heading to Sys4(4)' in line[0] and '14 (2500) heading to Sys5(5)' in line[0]
    assert '12 (3000)' not in line[0]  # 12 goes into the hostile-held 2: not part of the group
    assert not any(a.startswith(('ALERT fleet 11 ', 'ALERT fleet 14 ')) for a in g['alerts'])
    assert g['alerts'] == []


def test_a_gathering_group_too_weak_or_all_arrived_and_idle_does_not_answer():
    weak = guard(dict(BASE, **{'11': fleet(6, 3000, dest=4), '14': fleet(7, 1000, dest=5)}))
    assert any(a.startswith('ALERT Sys3(3)') for a in weak['alerts'])  # 3000 + 1000 + 500 < 5000
    assert any(a.startswith('ALERT fleet 11 ') and 'in CoM territory' in a for a in weak['alerts'])
    idle = guard(dict(BASE, **{'11': fleet(4, 3000), '14': fleet(5, 2500)}))  # gathered, nobody moves on: merge and go
    assert any(a.startswith('ALERT Sys3(3)') for a in idle['alerts'])
    assert any(a.startswith('ALERT fleet 11 ') and 'idle' in a for a in idle['alerts'])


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


# ---------------- war_map (minister 2449) ----------------
def wmap(fleets, ws=WAR, leashes=None, memory=None, date='2448.12.09', enemy=None):
    s = snap(fleets)
    s.date = date
    if enemy:
        s._section('fleet').update(enemy)
    return actions_war.war_map_of(s, ws, leashes or {}, memory)


def test_war_map_sends_the_nearest_single_fleet_that_beats_the_threat():
    m = wmap(BASE)
    assert m['at_war'] and [t['fleet_id'] for t in m['threats']] == [21]
    t = m['threats'][0]
    assert t['where'] == 'our territory' and t['power'] == 5000 and t['moved_since_last'] is None
    assert t['jumps_from_strong'] == {'11': 2, '12': 2}
    a = m['assignments'][0]
    # 12 (3000, heading to the neighbour 2) is too weak for 1.5 x 5000; 11 (10000) alone is enough
    assert a['status'] == 'send' and a['need_power'] == 7500 and a['move_fleet'] == [{'fleet_id': 11, 'system_id': 3}]
    assert m['assignment_signature'] == '3:send:11'
    lines = actions_war.war_map_lines(m)
    assert lines[0].startswith('SEND Sys3(3) [ours] hostile 5000: 11(10000, 2j) -> move_fleet {fleet_id:11, system_id:3}')
    assert [h['kind'] for h in m['holdings']] == ['system'] and 'Sys3(3), 1 jumps' in m['holdings'][0]['nearest_hostile']


def test_war_map_combines_when_no_single_fleet_is_enough_and_flags_outmatched():
    m = wmap({'11': fleet(5, 4000), '12': fleet(1, 4000)})
    a = m['assignments'][0]
    assert a['status'] == 'combine' and {f['fleet_id'] for f in a['fleets']} == {11, 12} and a['our_power'] == 8000
    m = wmap({'11': fleet(5, 2000), '12': fleet(1, 2000)})
    assert m['assignments'][0]['status'] == 'outmatched' and 'note' in m['assignments'][0]


def test_war_map_combine_gathers_at_a_safe_rally_system_first():
    # minister 2449: combined fleets sent straight at the target arrive one at a time. Candidates <= 2 jumps from 3:
    # 2 is enemy-held (out), 4 (slowest arrival 3 jumps), 1 and 5 (4 jumps each): 4 wins.
    m = wmap({'11': fleet(5, 4000), '12': fleet(1, 4000)})
    a = m['assignments'][0]
    r = a['rally']
    assert (r['system_id'], r['jumps_to_target'], r['slowest_arrival_jumps']) == (4, 1, 3)
    assert r['then'][0]['action'] == 'merge_fleets' and sorted(r['then'][0]['fleet_ids']) == [11, 12]
    assert r['then'][1] == {'action': 'move_fleet', 'system_id': 3}
    assert sorted(o['fleet_id'] for o in a['move_fleet']) == [11, 12] and {o['system_id'] for o in a['move_fleet']} == {4}
    line = actions_war.war_map_lines(m)[0]
    assert line.startswith('COMBINE Sys3(3)') and 'system_id:4}' in line and 'then merge_fleets' in line and 'move_fleet to 3' in line
    # tie on the slowest arrival (4 and 1: 3 jumps each): our own system 1 wins; 12 already sits there, gets no move order
    m = wmap({'11': fleet(4, 4000), '12': fleet(1, 4000)})
    a = m['assignments'][0]
    assert a['rally']['system_id'] == 1 and a['move_fleet'] == [{'fleet_id': 11, 'system_id': 1}]


def test_war_map_rally_skips_unsafe_systems_and_far_picks_are_flagged(monkeypatch):
    G = {str(k): {'hyperlane': [{'to': t} for t in v]} for k, v in LANES.items()}
    pick = [{'id': '11'}, {'id': '12'}]
    dist = {'11': actions_war._jumps_from(G, '5'), '12': actions_war._jumps_from(G, '1')}
    assert actions_war._war_map_rally(G, '3', pick, dist, {'3'}, {'2'}, {'1', '2', '3'}) == ('4', 1)
    assert actions_war._war_map_rally(G, '3', pick, dist, {'3', '4'}, {'2', '1', '5'}, set()) == (None, None)
    monkeypatch.setattr(actions_war, 'WAR_MAP_FAR', 1)
    m = wmap(BASE)
    a = m['assignments'][0]
    assert a['status'] == 'send' and a['far_jumps'] == 2 and 'far_note' in a
    assert actions_war.war_map_lines(m)[0].startswith('SEND FAR 2j Sys3(3)')


def test_war_map_counts_a_strong_enough_fleet_already_on_the_way_and_skips_leashed_and_combat():
    m = wmap({'11': fleet(5, 10000, dest=3), '12': fleet(1, 9000)})  # bound for the system itself (a neighbour gives 'send')
    a = m['assignments'][0]
    assert a['status'] == 'answered' and a['move_fleet'] == [] and [f['fleet_id'] for f in a['fleets']] == [11]
    busy = fleet(1, 9000)
    busy['combat'] = {'in_combat_with': [{'fleet': 99}]}
    m = wmap({'11': fleet(5, 10000), '12': busy}, leashes={'11': 5}, enemy={'99': fleet(1, 100)})
    assert m['assignments'][0]['status'] == 'no_free_fleet'


def test_combat_opponents_splits_live_and_gone_fleets():
    f = {'combat': {'in_combat_with': [{'fleet': 21}, {'fleet': 16777532}, {'fleet': 4294967295}]}}
    assert gamestate.combat_opponents(f, {'21': {}}) == (['21'], ['16777532'])
    assert gamestate.combat_opponents({}, {}) == ([], [])


def _stale(f):
    f['combat'] = {'in_combat_with': [{'fleet': 16777532}]}  # that fleet is gone from the save
    return f


def test_a_combat_record_vs_a_gone_fleet_is_not_a_battle():
    m = wmap({'11': fleet(5, 10000), '12': _stale(fleet(1, 9000))}, leashes={'11': 5})
    a = m['assignments'][0]
    assert a['status'] == 'send' and a['move_fleet'] == [{'fleet_id': 12, 'system_id': 3}]
    s12 = next(x for x in m['strong'] if x['fleet_id'] == 12)
    assert s12['stale_combat_with'] == ['16777532']
    g = guard({'11': _stale(fleet(5, 10000))})
    assert any('fleet 11 11 at Sys5(5): stale combat record vs gone fleet(s) 16777532' in x for x in g['info'])
    f11 = [a for a in g['alerts'] if a.startswith('ALERT fleet 11 ')]
    assert len(f11) == 1 and 'idle (no move order)' in f11[0] and '[stale combat record vs gone fleet(s) 16777532' in f11[0]


def test_war_map_alerts_a_fleet_ordered_away_that_has_not_left(monkeypatch):
    # 11 idles abroad all along: its ALERT IDLE FLEET line is test_fleet_idle's business
    def core(m):
        return [a for a in m['alerts'] if not a.startswith('ALERT IDLE FLEET ')]
    fl = {'11': fleet(5, 10000), '14': _stale(fleet(1, 3000, dest=4, eta='2449.01.01'))}
    m1 = wmap(fl, memory={})
    assert core(m1) == [] and m1['_memory']['move_since']['14'] == '14@1>4|2448.12.09|2449.01.01'
    m2 = wmap(fl, memory=m1['_memory'], date='2448.12.20')  # 11 days: not yet
    assert core(m2) == []
    # minister 2451: 20 days in the same system with the game's own arrival date unchanged is a long wind-up, not stuck
    fl['14'] = _stale(fleet(1, 3000, dest=4, eta='2449.01.01'))
    assert core(wmap(fl, memory=m2['_memory'], date='2448.12.29')) == []
    fl['14'] = _stale(fleet(1, 3000, dest=4, eta='2449.02.05'))  # the arrival date slipped 35 days: stuck
    m3 = wmap(fl, memory=m2['_memory'], date='2448.12.29')
    assert len(core(m3)) == 1
    a = core(m3)[0]
    assert a.startswith('ALERT STUCK fleet 14 ') and 'at Sys1(1) ordered to Sys4(4) for 20 days' in a
    assert 'arrival date slipped from 2449.01.01 to 2449.02.05' in a
    assert '(stale combat record vs gone fleet(s) 16777532)' in a
    assert a.replace('ALERT ', '', 1) in actions_war.war_map_lines(m3)
    assert actions_war.war_map_lines(m3)[0] == a.replace('ALERT ', '', 1)
    s14 = next(x for x in m3['strong'] if x['fleet_id'] == 14)
    assert s14['stuck_days'] == 20 and 'slipped' in s14['stuck_why']
    # the arrival date passed while it still sits there: stuck too
    fl['14'] = _stale(fleet(1, 3000, dest=4, eta='2448.12.01'))
    assert any('arrival date has passed' in x for x in core(wmap(fl, memory=m2['_memory'], date='2448.12.29')))
    # it left: the clock restarts
    fl['14'] = fleet(2, 3000, dest=4)
    m4 = wmap(fl, memory=m3['_memory'], date='2449.01.09')
    assert core(m4) == [] and m4['_memory']['move_since']['14'].startswith('14@2>4|2449.01.09|')


def test_war_map_old_move_memory_without_eta_still_counts():
    fl = {'11': fleet(5, 10000), '14': fleet(1, 3000, dest=4, eta='2449.03.01')}
    m = wmap(fl, memory={'date': '2448.11.01', 'move_since': {'14': '14@1>4|2448.11.01'}}, date='2448.12.09')
    assert m['alerts'] == [] and m['_memory']['move_since']['14'] == '14@1>4|2448.11.01|2449.03.01'


def test_war_map_no_path_in_transit_and_path_ending_short(monkeypatch):
    nopath = fleet(1, 3000, dest=4)
    del nopath['movement_manager']['path']
    m = wmap({'11': fleet(5, 10000), '14': nopath})
    assert any(a.startswith('ALERT STUCK fleet 14 ') and 'holds no path' in a for a in m['alerts'])
    in_transit = actions_war._fleet_in_transit
    monkeypatch.setattr(actions_war, '_fleet_in_transit', lambda f: f is nopath)
    assert wmap({'11': fleet(5, 10000), '14': nopath})['alerts'] == []  # between systems: not stuck
    monkeypatch.setattr(actions_war, '_fleet_in_transit', in_transit)
    partial = wmap({'11': fleet(5, 10000), '14': fleet(1, 3000, dest=4, path_end=2)})  # 2-3-4 goes on: a partial path
    assert partial['short_paths'] == [] and not any(x.startswith('PATH SHORT') for x in actions_war.war_map_lines(partial))
    _dead_end_at(monkeypatch, '2')
    short = wmap({'11': fleet(5, 10000), '14': fleet(1, 3000, dest=4, path_end=2)})
    assert short['alerts'] == [] and short['short_paths'][0]['path_ends_at'] == 'Sys2(2)'
    assert any(x.startswith('PATH SHORT 14 ') for x in actions_war.war_map_lines(short))
    assert next(x for x in short['strong'] if x['fleet_id'] == 14)['path_ends_short'] == 'Sys2(2)'


def test_war_map_does_not_pick_a_stuck_fleet():
    nopath = fleet(5, 10000, dest=7)  # ordered away from the threat, the game holds no path: not a new pick
    del nopath['movement_manager']['path']
    m = wmap({'11': nopath, '15': fleet(1, 9000)})
    a = m['assignments'][0]
    assert a['move_fleet'] == [{'fleet_id': 15, 'system_id': 3}]
    assert a['skipped_stuck'] == [{'fleet_id': 11, 'name': '11', 'why': 'no path'}]
    alone = wmap({'11': nopath})  # the skip shows on the line only where it changes the answer
    assert alone['assignments'][0]['status'] == 'no_free_fleet'
    assert any('(not picked: 11 stuck: no path)' in x for x in actions_war.war_map_lines(alone))


def _dead_end_at(monkeypatch, sid):
    """No route of ours goes on from system sid (a closed border behind it), the 2451 case: the path really ends short."""
    route = actions_war._route
    monkeypatch.setattr(actions_war, '_route', lambda s, a, b: (None, {}, {}) if str(a) == sid else route(s, a, b))


def test_war_map_a_suggested_move_that_ends_short_is_not_suggested_again(monkeypatch):
    _dead_end_at(monkeypatch, '2')
    # minister 2451: the same unreachable pick every snapshot. 15 (9000) is the weakest that wins on equal jumps.
    m1 = wmap({'11': fleet(5, 10000), '15': fleet(1, 9000)})
    assert m1['assignments'][0]['move_fleet'] == [{'fleet_id': 15, 'system_id': 3}]
    short = {'11': fleet(5, 10000), '15': fleet(1, 9000, dest=3, path_end=2)}  # the order went in, the path stops at 2
    m2 = wmap(short, memory=m1['_memory'], date='2448.12.19')
    a = m2['assignments'][0]
    assert a['move_fleet'] == [{'fleet_id': 11, 'system_id': 3}]
    assert a['skipped_bad_route'] == [{'fleet_id': 15, 'name': '15', 'since': '2448.12.19'}]
    m3 = wmap(short, memory=m2['_memory'], date='2449.01.09')  # remembered ...
    assert m3['assignments'][0]['skipped_bad_route'][0]['since'] == '2448.12.19'
    m4 = wmap({'11': fleet(5, 10000), '15': fleet(1, 9000)}, memory=m3['_memory'], date='2449.03.25')  # ... for 90 days
    assert m4['assignments'][0]['move_fleet'] == [{'fleet_id': 15, 'system_id': 3}] and 'skipped_bad_route' not in m4['assignments'][0]
    alone = wmap({'15': fleet(1, 9000)}, memory=m2['_memory'], date='2449.01.09')
    assert any('(not picked: 15 no route (since 2448.12.19))' in x for x in actions_war.war_map_lines(alone))


def test_war_map_keeps_last_runs_pick_unless_another_is_more_than_two_jumps_nearer():
    fl = {'11': fleet(5, 10000), '16': fleet(4, 9000)}  # 16 sits next to the threat (1 jump), 11 is 2 jumps out
    assert wmap(fl)['assignments'][0]['move_fleet'] == [{'fleet_id': 16, 'system_id': 3}]
    kept = wmap(fl, memory={'date': '2448.12.01', 'assign': {'11': '3'}})
    assert kept['assignments'][0]['move_fleet'] == [{'fleet_id': 11, 'system_id': 3}]
    assert kept['_memory']['assign'] == {'11': '3'}


def test_war_map_jumps_go_around_closed_borders(monkeypatch):
    monkeypatch.setitem(LANES, 7, [6, 1])  # a detour 6-7-1-2-3 next to the short way 6-5-4-3
    monkeypatch.setitem(LANES, 1, [2, 7])
    assert wmap({'11': fleet(6, 10000)})['threats'][0]['jumps_from_strong'] == {'11': 3}
    s = snap({'11': fleet(6, 10000)})
    s.countries()[NEUTRAL]['relations_manager'] = {'relation': [{'country': 1, 'closed_borders': 'yes'}]}
    m = actions_war.war_map_of(s, WAR, {}, None)
    assert m['threats'][0]['jumps_from_strong'] == {'11': 4}  # the neutral's 5 is closed to us
    g = actions_war.war_guard_of(s, WAR, {})
    assert 'jumps from our fleets: 11 4' in g['threats'][0]


def test_war_map_remembers_positions_by_snapshot_date():
    m1 = wmap(BASE, memory={})
    mem = m1['_memory']
    assert mem['cur'] == {'21': '3'} and m1['threats'][0]['moved_since_last'] is None
    moved = {'21': fleet(2, 5000)}
    m2 = wmap(BASE, memory=mem, date='2448.12.19', enemy=moved)
    t = m2['threats'][0]
    assert t['moved_since_last'] is True and t['moved_from'] == 'Sys3(3)' and m2['memory']['compared_with'] == '2448.12.09'
    m3 = wmap(BASE, memory=m2['_memory'], date='2448.12.19', enemy=moved)  # same date again: same answer
    assert m3['threats'][0]['moved_from'] == 'Sys3(3)'
    assert any(x.startswith('moved: CoM military 21 (5000) now Sys2(2) from Sys3(3)') for x in actions_war.war_map_lines(m3))


def test_war_map_idle_since_and_lists_far_and_transport_fleets():
    m1 = wmap(BASE, memory={})
    m2 = wmap(BASE, memory=m1['_memory'], date='2449.01.09',
              enemy={'22': fleet(7, 0, ship_class='shipclass_transport')})
    s11 = next(x for x in m2['strong'] if x['fleet_id'] == 11)
    assert s11['idle_since'] == '2448.12.09' and s11['idle_days'] == 30 and s11['foreign_territory']
    # 7 is 4 jumps from our territory (3-4-5-6-7): outside WAR_MAP_REACH, so only 21 is listed
    assert [t['fleet_id'] for t in m2['threats']] == [21]


def test_war_map_at_peace_is_empty():
    m = wmap(BASE, ws={'wars': []}, memory={'cur': {'1': '2'}})
    assert not m['at_war'] and m['threats'] == [] and m['_memory'] == {'cur': {'1': '2'}}
    assert actions_war.war_map_lines(m) == []


def test_war_map_skips_damaged_fleets_and_fleets_too_far_away(monkeypatch):
    # minister 2449: war_map picked fleets at 30% hit points (military_power ignores damage) and one 31 jumps away
    hp = {'11': (300, 1000), '12': (900, 1000)}
    monkeypatch.setattr(actions_combat, 'hp_status',
                        lambda s, fid: {'hull': hp[fid][0], 'hull_max': hp[fid][1]} if fid in hp else None)
    m = wmap({'11': fleet(5, 10000), '12': fleet(1, 8000)})
    a = m['assignments'][0]
    assert a['status'] == 'send' and a['move_fleet'] == [{'fleet_id': 12, 'system_id': 3}]
    assert a['skipped_damaged'] == [{'fleet_id': 11, 'name': '11', 'condition_pct': 30}]
    assert next(x for x in m['strong'] if x['fleet_id'] == 11)['condition_pct'] == 30
    assert 'not picked' not in actions_war.war_map_lines(m)[0]  # a plain SEND: the skip changed nothing
    hp['13'] = (100, 1000)  # weak fleets are checked too: a combine may pick them
    m = wmap({'11': fleet(5, 10000), '13': fleet(4, 900)})
    assert m['assignments'][0]['status'] == 'outmatched' and len(m['assignments'][0]['skipped_damaged']) == 2
    assert 'not picked: 11 damaged 30%, 13 damaged 10%' in actions_war.war_map_lines(m)[0]
    monkeypatch.setattr(actions_war, 'WAR_MAP_MAX_JUMPS', 1)
    m = wmap({'11': fleet(4, 4000), '12': fleet(1, 8000)})  # 12 is 2 jumps out: too far now; 11 is still damaged
    a = m['assignments'][0]
    assert a['status'] == 'outmatched' and a['skipped_too_far'] == [{'fleet_id': 12, 'name': '12', 'jumps': 2}]
    assert actions_war.war_map_lines(m)[0].endswith('none free (not picked: 11 damaged 30%, 12 2j)')


def test_war_map_sends_a_damaged_fleet_whose_scaled_power_still_wins(monkeypatch):
    # minister 2449: 3rd Fleet at 36%, 2 jumps from a 431 raid, was passed over for a fleet 18 jumps away
    monkeypatch.setattr(actions_combat, 'hp_status',
                        lambda s, fid: {'hull': 450, 'hull_max': 1000} if fid == '11' else None)
    m = wmap({'11': fleet(5, 20000), '12': fleet(4, 3000)})  # 20000 x 45% = 9000 >= 7500; 12 alone is too weak
    a = m['assignments'][0]
    assert a['status'] == 'send' and a['move_fleet'] == [{'fleet_id': 11, 'system_id': 3}]
    assert 'skipped_damaged' not in a
    m = wmap({'11': fleet(5, 10000), '12': fleet(4, 3000)})  # 4500 < 7500: still skipped
    assert m['assignments'][0]['skipped_damaged'][0]['fleet_id'] == 11


def test_war_map_keeps_a_fleet_on_the_threat_it_already_answers():
    # 11 sits in 4 facing 22: it answers 4 and is not pulled to 3 (taken first, ours); 12 goes to 3
    m = wmap({'11': fleet(4, 10000), '12': fleet(1, 8000)}, enemy={'22': fleet(4, 1000)})
    by = {a['system_id']: a for a in m['assignments']}
    assert by[3]['status'] == 'send' and by[3]['move_fleet'] == [{'fleet_id': 12, 'system_id': 3}]
    assert by[4]['status'] == 'answered' and [f['fleet_id'] for f in by[4]['fleets']] == [11]


def test_war_map_combines_nearer_fleets_instead_of_one_far_winner(monkeypatch):
    monkeypatch.setattr(actions_war, 'WAR_MAP_FAR', 1)
    # 11 (10000) alone wins but is 2 jumps out (> FAR 1); 12 + 13 at 4, 1 jump out, together beat 7500
    m = wmap({'11': fleet(1, 10000), '12': fleet(4, 4000), '13': fleet(4, 4000)})
    a = m['assignments'][0]
    assert a['status'] == 'combine' and {f['fleet_id'] for f in a['fleets']} == {12, 13}
    # nearer fleets too weak together: the far winner is still sent
    m = wmap({'11': fleet(1, 10000), '12': fleet(4, 4000)})
    assert m['assignments'][0]['status'] == 'send' and m['assignments'][0]['move_fleet'][0]['fleet_id'] == 11


def test_war_map_prefers_the_weakest_winner_on_equal_jumps_and_names_no_free_fleet():
    m = wmap({'11': fleet(1, 30000), '12': fleet(1, 8000)})  # both 2 jumps from 3; 8000 >= 7500 is enough
    assert m['assignments'][0]['move_fleet'] == [{'fleet_id': 12, 'system_id': 3}]
    m = wmap({'11': fleet(1, 8000)}, enemy={'22': fleet(2, 0, ship_class='shipclass_transport')})
    m['assignments'].sort(key=lambda a: a['system_id'])
    # our territory first, then power: 3 (5000) takes 11, the transports in 2 find nobody left
    assert [(a['system_id'], a['status']) for a in m['assignments']] == [(2, 'no_free_fleet'), (3, 'send')]


def test_war_map_reassigns_a_fleet_from_a_much_smaller_threat_to_an_outmatched_one_at_home():
    # minister 2450.06 (Peudeanus): 3 (5000, ours) is outmatched with 12 alone; 11 is on its way to the 1000 raid in 6
    m = wmap({'11': fleet(4, 10000, dest=6), '12': fleet(1, 2000)}, enemy={'22': fleet(6, 1000)})
    by = {a['system_id']: a for a in m['assignments']}
    a = by[3]
    assert a['status'] == 'reassign' and a['our_power'] == 12000 and {f['fleet_id'] for f in a['fleets']} == {11, 12}
    assert {o['fleet_id'] for o in a['move_fleet']} == {11, 12}
    r = a['reassigned_from'][0]
    assert (r['fleet_id'], r['from_system_id'], r['jumps_here'], r['jumps_there']) == (11, 6, 1, 2) and 'smaller' in r['why']
    assert by[6]['status'] == 'outmatched' and by[6]['fleets'] == [] and 'reassigned to Sys3(3)' in by[6]['note']
    assert m['assignment_signature'] == '3:reassign:11,12;6:outmatched:'
    lines = actions_war.war_map_lines(m)
    assert any(x.startswith('REASSIGN Sys3(3)') and '11 off Sys6(6) hostile 1000, 2j' in x for x in lines)
    assert any(x.startswith('OUTMATCHED Sys6(6)') and 'gave 11 to Sys3(3)' in x for x in lines)


def test_war_map_reassigns_a_fleet_three_times_nearer_and_not_otherwise():
    # 11 sits in 2 ordered to the 3000 raid in 6 (4 jumps); 3 is 1 jump away: 4 >= 3 x 1
    m = wmap({'11': fleet(2, 10000, dest=6), '12': fleet(1, 2000)}, enemy={'22': fleet(6, 3000)})
    by = {a['system_id']: a for a in m['assignments']}
    assert by[3]['status'] == 'reassign' and 'farther' in by[3]['reassigned_from'][0]['why']
    # from 4: 2 jumps to 6, 1 to 3 - not 3 x farther, and 3000 is not 4 x smaller: nothing moves
    m = wmap({'11': fleet(4, 10000, dest=6), '12': fleet(1, 2000)}, enemy={'22': fleet(6, 3000)})
    by = {a['system_id']: a for a in m['assignments']}
    assert by[3]['status'] == 'outmatched' and by[6]['status'] == 'answered'
    # even with the donor's fleet the home threat is not won: nothing moves
    m = wmap({'11': fleet(4, 4000, dest=6)}, enemy={'22': fleet(6, 1000)})
    by = {a['system_id']: a for a in m['assignments']}
    assert by[3]['status'] == 'no_free_fleet' and by[6]['status'] == 'answered'


def test_war_loop_stops_when_the_war_map_assignment_changes(monkeypatch):
    monkeypatch.setattr(sys, 'argv', ['war_loop.py'])
    import war_loop
    m = wmap(BASE)
    sig = m['assignment_signature']
    assert sig and war_loop.assignment_changed(sig, m) is None
    assert war_loop.assignment_changed(None, m) is None  # no baseline: never a stop
    why = war_loop.assignment_changed('3:send:12', m)
    assert why and 'move_fleet' in why and 'was: 3:send:12' in why
    assert war_loop.assignment_changed('x', dict(m, at_war=False)) is None  # at peace the occupation checks decide


def _hook(monkeypatch, tmp_path, ws):
    monkeypatch.setattr(actions_war, '_war_map_path', lambda: tmp_path / 'war_map_last.json')
    monkeypatch.setattr(actions_war, 'war_status_of', lambda s: ws)
    monkeypatch.setattr(actions_war.actions_fleets, '_load_leashes', lambda: {})
    s = snap(BASE)
    s.date = '2448.12.09'
    return actions_war.war_map_hook_text(s)


def test_the_war_map_block_is_shown_on_every_prompt_while_at_war(monkeypatch, tmp_path):
    text = _hook(monkeypatch, tmp_path, WAR)
    assert text.startswith(actions_war.WAR_MAP_HEADER) and 'move_fleet' in text
    assert (tmp_path / 'war_map_last.json').exists()
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
    import watchlist as wl
    full = text + '\n【舰队停滞】\n  #5 Old Fleet idle'
    seen = {}
    for sec in wl.parse_reminder(full):
        for it in sec['items']:
            seen[f"{sec['key']}|{it['id']}"] = {'text': it['text'], 'label': it['label']}
    again = wl.diff_reminder(full, seen, 'UserPromptSubmit')
    assert again.startswith(actions_war.WAR_MAP_HEADER) and 'move_fleet' in again and 'Old Fleet' not in again
    assert _hook(monkeypatch, tmp_path, {'wars': [], 'occupied_systems': []}) == ''
    assert actions_war.war_map_hook_text(None) == ''


def test_the_hook_puts_the_war_map_first():
    src = (Path(__file__).resolve().parents[2] / 'tools' / 'watchlist.py').read_text(encoding='utf-8')
    assert 'war_map_hook_text(snap)' in src and 'parts.insert(0, war_block)' in src


def test_war_map_repair_line_only_for_uncommitted_unleashed_fleets(monkeypatch):
    hp = {'13': (400, 1000), '14': (500, 1000), '12': (700, 1000)}
    monkeypatch.setattr(actions_combat, 'hp_status',
                        lambda s, fid: {'hull': hp[fid][0], 'hull_max': hp[fid][1]} if fid in hp else None)
    monkeypatch.setattr(actions_combat, 'repair_gap', lambda s, f, F, d: {
        'why': 'idle, no starbase of ours here', 'stuck': None,
        'dock': {'system_id': 1, 'system': 'Sys1', 'jumps': 2, 'planet_id': 51}})
    m = wmap({'12': fleet(1, 8000), '13': fleet(4, 900), '14': fleet(5, 900)}, leashes={'14': {'system_id': 5}})
    assert m['assignments'][0]['move_fleet'] == [{'fleet_id': 12, 'system_id': 3}]        # 12 is committed: no REPAIR
    assert [r['fleet_id'] for r in m['repair']] == [13]                                   # 14 is leashed
    line = next(x for x in actions_war.war_map_lines(m) if x.startswith('REPAIR'))
    assert line == ('REPAIR 13 13 40% at Sys4(4): idle, no starbase of ours here, nearest dock of ours Sys1(1) 2j '
                    '-> send_to_repair {fleet_id:13}')
    assert not any(a.startswith('REPAIR') for a in m.get('alerts', []))


# ---------------- minister 2454: federation fleets, fleets fighting at the threat ----------------
def _with_designs(s, fed_ships):
    """Ships '<fid>01' per fleet; the ones in fed_ships use a federation design (ship_owner_type = federation)."""
    F = s._section('fleet')
    ships, designs = {}, {'1': {}, '2': {'ship_owner_type': 'federation'}}
    for fid, f in F.items():
        f['ships'] = [f'{fid}01']
        ships[f'{fid}01'] = {'ship_design_implementation': {'design': '2' if fid in fed_ships else '1'}}
    sec = {'ships': ships, 'ship_design': designs}
    old = s._section
    s._section = lambda k: sec[k] if k in sec else old(k)
    return s


def test_is_federation_fleet_reads_the_design_owner_type():
    s = _with_designs(snap({'11': fleet(5, 4000), '12': fleet(1, 4000)}), {'12'})
    F = s._section('fleet')
    assert gamestate.is_federation_fleet(F['12'], s._section('ships'), s._section('ship_design'))
    assert not gamestate.is_federation_fleet(F['11'], s._section('ships'), s._section('ship_design'))
    assert not gamestate.is_federation_fleet({'ships': []}, s._section('ships'), s._section('ship_design'))


def test_war_map_combine_never_merges_own_with_federation_fleets():
    s = _with_designs(snap({'11': fleet(5, 4000), '12': fleet(1, 4000)}), {'12'})
    a = actions_war.war_map_of(s, WAR, {}, None)['assignments'][0]
    assert a['status'] == 'combine'
    assert not any(st['action'] == 'merge_fleets' for st in a['rally']['then'])  # one own + one federation: no merge
    assert 'then together at' in actions_war.war_map_lines(actions_war.war_map_of(s, WAR, {}, None))[0]
    s = _with_designs(snap({'11': fleet(5, 2000), '13': fleet(5, 2000), '12': fleet(1, 2000), '14': fleet(1, 2000)}),
                      {'12', '14'})
    a = actions_war.war_map_of(s, WAR, {}, None)['assignments'][0]
    merges = sorted(sorted(st['fleet_ids']) for st in a['rally']['then'] if st['action'] == 'merge_fleets')
    assert merges == [[11, 13], [12, 14]] and 'merge separately' in a['note']


def test_war_map_a_fleet_fighting_at_the_threat_answers_it():
    # minister 2454: 11 was already in battle at 3 and war_map sent 12 as well
    fighting = fleet(3, 10000)
    fighting['combat'] = {'in_combat_with': [{'fleet': '21'}]}
    m = wmap({'11': fighting, '12': fleet(1, 9000)})
    a = m['assignments'][0]
    assert a['status'] == 'answered' and a['move_fleet'] == [] and [f['fleet_id'] for f in a['fleets']] == [11]


def test_war_map_idle_alert_for_a_strong_fleet_next_to_a_weaker_hostile():
    # minister 2457.09: 2nd Fleet / Tsunami sat at Avar for weeks next to weaker hostiles while their moves were dropped
    def idle_lines(m):
        return [a for a in m['alerts'] if a.startswith('ALERT IDLE fleet 11 ')]
    base = {'11': fleet(4, 10000)}  # 1 jump from the 5000 raid in 3
    m = wmap(base)
    assert idle_lines(m) == []  # idle since this snapshot: 0 days
    m = wmap(base, memory=m['_memory'], date='2448.12.19')
    line = idle_lines(m)
    assert len(line) == 1 and 'idle 10 days at Sys4(4)' in line[0] and '21 (CoM, 5000) at Sys3 (1 jump)' in line[0]
    assert 'attack_fleet the target' in line[0] and 'attack_fleet still works' in line[0]  # minister 2458.03
    assert idle_lines(wmap(base, memory=m['_memory'], date='2448.12.19'))  # the same snapshot again agrees
    m = wmap(base, memory=m['_memory'], date='2448.12.29')
    assert idle_lines(m) == []  # alerted 10 days ago
    assert idle_lines(wmap(base, memory=m['_memory'], date='2449.01.25'))  # 36 days on: again
    strong_enemy = {'21': fleet(3, 15000)}
    m = wmap(base, enemy=strong_enemy)
    assert idle_lines(wmap(base, memory=m['_memory'], date='2448.12.19', enemy=strong_enemy)) == []  # hostile is stronger
    far = {'11': fleet(5, 10000)}  # 2 jumps out
    m = wmap(far)
    assert idle_lines(wmap(far, memory=m['_memory'], date='2448.12.19')) == []


def test_war_map_idle_alert_names_the_aggressive_stance_order():
    f = fleet(3, 10000)
    f['current_order'] = {'aggressive_stance_fleet_order': {'target': 4294967295, 'return_coordinate': {'target': {'type': 2, 'id': 63}}}}
    m = wmap({'11': f})
    line = [a for a in wmap({'11': f}, memory=m['_memory'], date='2448.12.19')['alerts'] if a.startswith('ALERT IDLE fleet 11 ')]
    assert len(line) == 1 and 'game order aggressive_stance_fleet_order' in line[0] and '(same system)' in line[0]
    assert 'set_fleet_stance passive' not in line[0] and 'attack_fleet still works' in line[0]  # recipe withdrawn 2458.03


# ---------------- minister 2459: hostile fleets next to systems we hold (not own) / next to our fleets ----------------
def _held(monkeypatch, held):
    monkeypatch.setattr(actions_war, '_our_held_systems', lambda s: set(held))
    monkeypatch.setattr(actions_war, '_planets_held_systems', lambda s: set(held))


def test_hostile_fleet_next_to_a_held_system_is_a_threat_and_alerts_once(monkeypatch):
    _held(monkeypatch, {'6'})  # we occupy the enemy's 6; 7 is 4 jumps from our territory, 1 from 6
    enemy = {'22': fleet(7, 5900)}
    m = wmap({'12': fleet(1, 3000)}, enemy=enemy)
    t = [r for r in m['threats'] if r['fleet_id'] == 22]
    assert t and t[0]['where'] == '1 jump(s) from our territory'
    a = [x for x in m['alerts'] if x.startswith('ALERT HOSTILE NEAR') and ' 22 ' in x]
    assert len(a) == 1 and 'Sys7(7)' in a[0] and '1 jump from our territory / holdings' in a[0]
    assert not any(x.startswith('ALERT HOSTILE NEAR') and ' 21 ' in x for x in m['alerts'])  # in our own 3: war_guard's
    again = wmap({'12': fleet(1, 3000)}, enemy=enemy, memory=m['_memory'], date='2448.12.20')
    assert not any(x.startswith('ALERT HOSTILE NEAR') for x in again['alerts'])  # deduped for 30 days
    later = wmap({'12': fleet(1, 3000)}, enemy=enemy, memory=again['_memory'], date='2449.02.01')
    assert any(x.startswith('ALERT HOSTILE NEAR') and ' 22 ' in x for x in later['alerts'])
    g = actions_war.war_guard_of(_snap_with(enemy), WAR, {})
    assert any('fleet 22 (5900) at Sys7(7) [next to a system we hold]' in x for x in g['threats'])


def _snap_with(enemy):
    s = snap({'12': fleet(1, 3000)})
    s._section('fleet').update(enemy)
    return s


def test_hostile_fleet_next_to_our_fleet_far_from_home_alerts(monkeypatch):
    _held(monkeypatch, set())
    m = wmap({'11': fleet(6, 2500)}, enemy={'22': fleet(7, 4000)})  # 7: 4 jumps from home, next to 11
    t = [r for r in m['threats'] if r['fleet_id'] == 22]
    assert t and t[0]['where'] == 'next to our fleet(s) 11'
    a = [x for x in m['alerts'] if x.startswith('ALERT HOSTILE NEAR') and ' 22 ' in x]
    assert len(a) == 1 and 'next to our fleet(s) 11' in a[0] and 'our fleets within 1 jump: 2500 (weaker)' in a[0]
    weak = wmap({'11': fleet(6, 2500)}, enemy={'22': fleet(7, 100)})  # below WAR_MAP_NEAR_MIN_POWER: listed, not alerted
    assert any(r['fleet_id'] == 22 for r in weak['threats'])
    assert not any(x.startswith('ALERT HOSTILE NEAR') and ' 22 ' in x for x in weak['alerts'])


def test_hostile_transport_next_to_a_planet_we_hold_alerts(monkeypatch):
    _held(monkeypatch, {'6'})
    m = wmap({'12': fleet(1, 3000)}, enemy={'22': fleet(7, 0, ship_class='shipclass_transport')})
    a = [x for x in m['alerts'] if x.startswith('ALERT HOSTILE NEAR hostile transport') and ' 22 ' in x]
    assert len(a) == 1 and 'planet(s) we hold in Sys6(6)' in a[0]


# ---------------- minister 2459 (Entropy's Maw 276): hostile starbases on our fleets' way ----------------
def _with_starbase(s, sid=6, fid='61'):
    s._section('galactic_object')[str(sid)]['starbases'] = [50]
    extra = {'starbase_mgr': {'starbases': {'50': {'station': 900, 'level': 'starbase_level_starhold'}}},
             'ships': {'900': {'fleet': int(fid)}}}
    orig = s._section
    s._section = lambda k: extra[k] if k in extra else orig(k)
    return s


def test_war_map_lists_a_hostile_starbase_our_fleet_heads_to_without_idle_or_near_alerts(monkeypatch):
    _held(monkeypatch, set())
    s = _with_starbase(snap({'11': fleet(5, 8000, dest=6)}, enemy_fleets=('21', '61')))
    s._section('fleet')['61'] = fleet(6, 3972, ship_class='shipclass_starbase')
    m = actions_war.war_map_of(s, WAR, {}, None)
    t = [r for r in m['threats'] if r['fleet_id'] == 61]
    assert t and t[0]['kind'] == 'starbase' and t[0]['where'].startswith('starbase in ')
    txt = '\n'.join(actions_war.war_map_lines(m, limit=50))
    assert 'STARBASE CoM 61 (3972) at Sys6(6): our fleet(s) there or heading there' in txt
    assert not any(' 61 ' in a for a in m['alerts'])
    far = _with_starbase(snap({'11': fleet(1, 8000)}, enemy_fleets=('21', '61')))
    far._section('fleet')['61'] = fleet(6, 3972, ship_class='shipclass_starbase')
    assert not any(r['fleet_id'] == 61 for r in actions_war.war_map_of(far, WAR, {}, None)['threats'])


def test_war_map_lists_whatever_fights_our_fleet_with_combat_since(monkeypatch):
    _held(monkeypatch, set())
    s = snap({'11': dict(fleet(6, 8000), combat={'in_combat_with': [{'fleet': 61}]})}, enemy_fleets=('21', '61'))
    s._section('fleet')['61'] = dict(fleet(6, 3972, ship_class='shipclass_starbase'), combat={'start_date': '2448.11.30'})
    m = actions_war.war_map_of(s, WAR, {}, None)
    t = [r for r in m['threats'] if r['fleet_id'] == 61]
    assert t and t[0]['kind'] == 'starbase' and t[0]['fighting_us'] and t[0]['combat_since'] == '2448.11.30'


def test_war_map_a_slow_responder_does_not_answer_the_threat():
    # minister 2459: 12 (9000 >= 7500) heads to the threat but arrives in ~170 days: 11 is sent instead, 12 keeps its order
    m = wmap({'11': fleet(5, 10000), '12': fleet(1, 9000, dest=3, eta='2449.06.01')})
    a = m['assignments'][0]
    assert a['status'] == 'send' and a['move_fleet'] == [{'fleet_id': 11, 'system_id': 3}]
    assert [x['fleet_id'] for x in a['slow_responders']] == [12] and a['slow_responders'][0]['arrives'] == '2449.06.01'
    assert 'too slow: 12 arrives 2449.06.01 (172d)' in actions_war.war_map_lines(m)[0]
    assert not any(x.startswith('ALERT SLOW MOVE') for x in m['alerts'])  # under 180 days: no alert
    # the same fleet arriving soon answers it
    m = wmap({'11': fleet(5, 10000), '12': fleet(1, 9000, dest=3, eta='2449.01.10')})
    assert m['assignments'][0]['status'] == 'answered' and 'slow_responders' not in m['assignments'][0]


def test_war_map_alerts_a_very_slow_move_once_per_30_days():
    def slow(m):
        return [x for x in m['alerts'] if x.startswith('ALERT SLOW MOVE')]
    fl = {'11': fleet(5, 10000), '14': fleet(1, 3000, dest=4, eta='2449.12.01')}
    m1 = wmap(fl, memory={})
    assert len(slow(m1)) == 1 and slow(m1)[0].startswith('ALERT SLOW MOVE fleet 14 ')
    assert 'at Sys1(1) -> Sys4(4) arrives 2449.12.01 (352 days, 3 jumps)' in slow(m1)[0]
    assert m1['_memory']['slow_move_alerted'] == {'14>4': '2448.12.09'}
    m2 = wmap(fl, memory=m1['_memory'], date='2448.12.20')
    assert slow(m2) == [] and m2['_memory']['slow_move_alerted'] == {'14>4': '2448.12.09'}
    assert len(slow(wmap(fl, memory=m2['_memory'], date='2449.01.09'))) == 1  # 30 days on: again
    fl['14'] = fleet(1, 3000, dest=4, eta='2449.01.01')  # rerouted, arrives soon: no alert, memory forgets it
    m3 = wmap(fl, memory=m2['_memory'], date='2448.12.21')
    assert slow(m3) == [] and m3['_memory']['slow_move_alerted'] == {}
