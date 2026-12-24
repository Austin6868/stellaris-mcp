"""Minister 2459: enemy systems we occupy but never claimed go back at a status-quo peace. war_map lists them with a claim
cost estimate (game defines, before modifiers) and alerts once when our influence covers it."""
from types import SimpleNamespace

import pytest

from stellaris_mcp import actions_fleets, actions_war

ME, FOE = '0', '9'
DEFINES = {'CLAIM_COST_BASE': 50.0, 'CLAIM_COST_STARBASE': 25.0, 'CLAIM_COST_COLONY': 25.0, 'CLAIM_COST_DISTANCE': 25.0,
           'CLAIM_COST_MULT_OFFENSIVE_WAR': 1.0, 'CLAIM_COST_MAX': 1000.0}
# lane chain 1-2-3-4; we own 1; the foe owns 2, 3, 4; we occupy 2 (claimed) and 3, 4 (unclaimed); 4 is a colony with a starhold
LANES = {1: [2], 2: [1, 3], 3: [2, 4], 4: [3]}


def snap(influence=100.0, attacker=True, date='2459.06.01'):
    G = {str(k): {'hyperlane': [{'to': t} for t in v]} for k, v in LANES.items()}
    G['2']['claims'] = [{'owner': int(ME), 'level': 1}]
    G['4'].update(planet=[40], starbases=[400])
    sections = {'galactic_object': G, 'planets': {'planet': {'40': {'colony': 7, 'controller': int(ME)}}},
                'starbase_mgr': {'starbases': {'400': {'level': 'starbase_level_starhold'}}},
                'war': {'5': {'attackers': [{'country': int(ME if attacker else FOE)}],
                              'defenders': [{'country': int(FOE if attacker else ME)}]}}}
    countries = {ME: {'name': 'Us'}, FOE: {'name': 'Foe'}}
    return SimpleNamespace(date=date, player_country_id=lambda: 0, owned_system_ids=lambda: ['1'],
                           _section=lambda k: sections.get(k, {}), _system_name=lambda x: f'Sys{x}', countries=lambda: countries,
                           empire_summary=lambda cid: {'stockpile': {'influence': influence}})


@pytest.fixture(autouse=True)
def world(monkeypatch):
    monkeypatch.setattr(actions_war, '_claim_define', lambda n: DEFINES.get(n))
    monkeypatch.setattr(actions_fleets, '_at_war_with', lambda s: {FOE})
    monkeypatch.setattr(actions_war, '_occupation_ctx', lambda s, me: {
        'G': s._section('galactic_object'), 'P': {}, 'owners': {'1': ME, '2': FOE, '3': FOE, '4': FOE},
        'ctrl': {'1': ME, '2': ME, '3': ME, '4': ME}, 'seen': {'1', '2', '3', '4'}})


def run(s, mem=None):
    out, new_mem = {'alerts': []}, {}
    actions_war._war_map_unclaimed(s, out, new_mem, mem or {}, ME, lambda x: f'Sys{x}({x})', lambda c: {FOE: 'Foe'}.get(c, c))
    return out, new_mem


def test_occupied_unclaimed_systems_listed_with_cost_estimate():
    out, _ = run(snap(influence=90.0))
    rows = {r['system_id']: r for r in out['occupied_unclaimed']}
    assert set(rows) == {3, 4}  # 2 is claimed
    # 3: base 50 + 2 jumps x 25 = 100; 4: 50 + 25 starhold + 25 colony + 3 x 25 = 175 (no attacker doubling: Furud cost 180)
    assert rows[3]['claim_cost_estimate'] == 100 and rows[3]['jumps_from_our_space'] == 2
    assert rows[4]['claim_cost_estimate'] == 175
    assert rows[3]['claim_system'] == {'system_id': 3, 'dry_run': True}
    assert out['alerts'] == []  # 90 influence covers neither
    line = [x for x in actions_war.war_map_lines({**out, 'at_war': True}) if x.startswith('OCCUPIED UNCLAIMED')]
    assert line and 'Sys3(3) ~100' in line[0] and 'we have 90' in line[0]


def test_defender_pays_no_offensive_multiplier():
    out, _ = run(snap(attacker=False))
    assert {r['system_id']: r['claim_cost_estimate'] for r in out['occupied_unclaimed']} == {3: 100, 4: 175}


def test_claim_affordable_alerts_once_then_again_after_30_days():
    out, mem = run(snap(influence=150.0))
    assert len(out['alerts']) == 1 and out['alerts'][0].startswith('ALERT CLAIM AFFORDABLE Sys3(3)')
    assert 'claim_system {system_id:3, dry_run:true}' in out['alerts'][0]
    assert mem['claim_affordable_alerted'] == {'3': '2459.06.01'}
    again, mem2 = run(snap(influence=150.0, date='2459.06.20'), mem)
    assert again['alerts'] == [] and mem2['claim_affordable_alerted'] == {'3': '2459.06.01'}
    later, _ = run(snap(influence=150.0, date='2459.07.05'), mem2)
    assert len(later['alerts']) == 1


def test_no_war_no_rows(monkeypatch):
    monkeypatch.setattr(actions_fleets, '_at_war_with', lambda s: set())
    out, mem = run(snap())
    assert 'occupied_unclaimed' not in out and mem['claim_affordable_alerted'] == {}
