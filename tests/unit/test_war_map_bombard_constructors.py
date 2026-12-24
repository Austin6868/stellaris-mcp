"""Minister 2459: war_map lines for a warfleet orbiting an enemy colony with no bombardment (BOMBARD STALLED) and for
constructors idle for a month (IDLE CONSTRUCTORS: war_loop replaces the tick in wartime, so its idle line went unseen)."""
from types import SimpleNamespace

import pytest

from stellaris_mcp import actions_fleets, actions_war

ME, FOE = '0', '9'


@pytest.fixture(autouse=True)
def at_war(monkeypatch):
    monkeypatch.setattr(actions_fleets, '_at_war_with', lambda s: {FOE})


def bomb_snap(date='2459.03.01', last=None):
    planets = {'40': {'name': {'key': 'Kamak'}, 'owner': int(FOE), 'colony': 7, 'last_bombardment': last, 'orbital_devastation': 3.25},
               '41': {'name': {'key': 'Rock'}, 'owner': int(FOE)}}  # no colony
    return SimpleNamespace(date=date, _section=lambda k: {'planets': {'planet': planets}}.get(k, {}))


def warfleet(pid, fid='77', stance='aggressive', combat=False):
    f = {'movement_manager': {'orbit': {'orbitable': {'planet': pid}}}, 'fleet_stance': stance}
    return {'id': fid, 'name': 'Typhoon', 'at': '4', 'combat': combat, 'f': f}


def bombard(s, mine, since='4|2459.01.01', threats=()):
    out = {'alerts': [], 'threats': list(threats)}
    country = {'active_policies': [{'policy': 'orbital_bombardment', 'selected': 'orbital_bombardment_selective'}]}
    actions_war._war_map_bombard_stalled(s, out, {'pos_since': {m['id']: since for m in mine}}, mine, ME,
                                         lambda x: f'Sys{x}({x})', lambda c: {FOE: 'Foe'}.get(str(c), str(c)), country)
    return out


def test_orbit_without_bombardment_listed_with_what_the_save_shows():
    out = bombard(bomb_snap(), [warfleet(40)], threats=[{'kind': 'starbase', 'system_id': 4, 'country': 'Foe', 'fleet_id': 88,
                                                                   'power': 1000, 'system': 'Sys4'}])
    (r,) = out['bombard_stalled']
    assert (r['fleet_id'], r['planet_id'], r['owner'], r['last_bombardment']) == (77, 40, 'Foe', None)
    assert r['hostile_starbase_in_system'] and r['policy_orbital_bombardment'] == 'orbital_bombardment_selective'
    assert out['alerts'] == []
    line = [x for x in actions_war.war_map_lines({**out, 'at_war': True}) if x.startswith('BOMBARD STALLED')]
    assert line and 'last bombardment never' in line[0] and 'hostile starbase in system' in line[0]
    assert 'fleet_stance aggressive' in line[0]
    # minister 2468: warfleet() orbits without a current_order - the line says so
    assert r['bombard_order'] is False and 'NO orbit_planet_order' in line[0]
    f = warfleet(40)
    f['f']['current_order'] = {'orbit_planet_order': {'orbitable': {'planet': 40}}}
    assert bombard(bomb_snap(), [f])['bombard_stalled'][0]['bombard_order'] is True


def test_recent_bombardment_short_orbit_or_no_colony_not_listed():
    assert 'bombard_stalled' not in bombard(bomb_snap(last='2459.02.25'), [warfleet(40)])
    assert 'bombard_stalled' not in bombard(bomb_snap(), [warfleet(40)], since='4|2459.02.20')
    assert 'bombard_stalled' not in bombard(bomb_snap(), [warfleet(41)])
    old = bombard(bomb_snap(last='2459.01.20'), [warfleet(40)])  # 40 days ago: stalled again
    assert old['bombard_stalled'][0]['last_bombardment'] == '2459.01.20'


def con_snap(date):
    F = {'2': {'ship_class': 'shipclass_constructor', 'name': {'key': 'Nile'},
               'movement_manager': {'coordinate': {'origin': 1}, 'state': 'move_idle'}},
         '409': {'ship_class': 'shipclass_constructor', 'name': {'key': 'Amazon'},
                 'movement_manager': {'coordinate': {'origin': 5}, 'state': 'move_idle'},
                 'current_order': {'automate_fleet_order': {}}},
         '6': {'ship_class': 'shipclass_constructor', 'name': {'key': 'Busy'},
               'movement_manager': {'coordinate': {'origin': 1}, 'state': 'move_idle'},
               'current_order': {'build_outpost_order': {}}},
         '7': {'ship_class': 'shipclass_military', 'name': {'key': 'War'},
               'movement_manager': {'coordinate': {'origin': 1}, 'state': 'move_idle'}}}
    country = {'fleets_manager': {'owned_fleets': [{'fleet': int(k)} for k in F]}}
    return SimpleNamespace(date=date), country, F


def constructors(date, mem):
    s, country, F = con_snap(date)
    out, new_mem = {}, {}
    actions_war._war_map_idle_constructors(s, out, new_mem, mem, lambda x: f'Sys{x}({x})', country, F)
    return out, new_mem


def test_idle_constructors_after_30_days():
    out, mem = constructors('2459.01.01', {})
    assert 'idle_constructors' not in out and set(mem['constructor_idle_since']) == {'2', '409'}
    out, mem2 = constructors('2459.02.05', mem)
    rows = {r['fleet_id']: r for r in out['idle_constructors']}
    assert set(rows) == {2, 409} and rows[409]['automated_no_target'] and not rows[2]['automated_no_target']
    assert rows[2]['idle_since'] == '2459.01.01'
    line = [x for x in actions_war.war_map_lines({**out, 'at_war': True}) if x.startswith('IDLE CONSTRUCTORS')]
    assert line and '2 Nile at Sys1(1) since 2459.01.01' in line[0] and '(automated, no target)' in line[0]


def test_constructor_that_moved_restarts_its_clock():
    _, mem = constructors('2459.01.01', {})
    mem['constructor_idle_since']['2'] = '3|2458.01.01'  # was idle in another system
    out, mem2 = constructors('2459.02.05', mem)
    assert {r['fleet_id'] for r in out['idle_constructors']} == {409}
    assert mem2['constructor_idle_since']['2'] == '1|2459.02.05'


def test_section_fault_is_a_visible_line_not_a_crash():
    lines = actions_war.war_map_lines({'at_war': True, 'alerts': [], 'threats': [],
                                       'section_errors': {'occupied_unclaimed': "AttributeError: 'x'"}})
    assert any(x.startswith('WAR_MAP SECTION ERROR occupied_unclaimed: AttributeError') for x in lines)
