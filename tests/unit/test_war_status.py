"""war_status (minister gap 2442.12): wars with allies / enemies, occupation of our territory, the tick / loop helpers."""
import sys
from pathlib import Path
from types import SimpleNamespace

from stellaris_mcp import actions_registry as A

SCRIPTS = Path(__file__).resolve().parents[2] / '.claude' / 'skills' / 'stellaris-minister' / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import tick_lib as T  # noqa: E402

ME, ALLY, ENEMY, NEUTRAL = '1', '5', '12', '30'


def snap():
    sections = {
        'war': {'7': {'name': 'The Concord War', 'attacker_war_exhaustion': 0.204, 'defender_war_exhaustion': 0.224,
                      'attackers': [{'country': 1, 'call_type': 'primary'}, {'country': 5, 'call_type': 'alliance'}],
                      'defenders': [{'country': 12, 'call_type': 'primary'}]},
                '8': {'name': 'Somebody else', 'attackers': [{'country': 30}], 'defenders': [{'country': 5}]}},
        'galactic_object': {'100': {'planet': [10, 11]}, '200': {'planet': 20}, '300': {'planet': 30}},
        'planets': {'planet': {
            '10': {'name': 'Home', 'owner': 1, 'controller': 1, 'colony': 900},
            '20': {'name': 'Twax Prime', 'owner': 1, 'controller': 12, 'colony': 901},
            '30': {'name': 'Rock', 'owner': 1, 'controller': 12},
        }},
        'army': {'a1': {'owner': 12, 'colony': 901, 'health': 400}, 'a2': {'owner': 12, 'colony': 901, 'health': 400.5},
                 'a3': {'owner': 1, 'colony': 900, 'health': 300}, 'a4': {'owner': 12, 'health': 50}},
    }
    countries = {ME: {'name': 'Us'}, ALLY: {'name': 'Nharr'}, ENEMY: {'name': 'CoM'}, NEUTRAL: {'name': 'Far'}}
    return SimpleNamespace(date='2443.04.09', player_country_id=lambda: 1, countries=lambda: countries,
                           _section=lambda k: sections.get(k, {}), _system_name=lambda x: f'Sys{x}',
                           system_owner_map=lambda: {'100': ME, '200': ME, '300': ME, '400': NEUTRAL})


def test_war_status_of_reads_our_wars_and_what_others_hold():
    r = A.war_status_of(snap())
    assert r['at_war'] and [w['war_id'] for w in r['wars']] == ['7']  # war 8 is not ours
    w = r['wars'][0]
    assert w['our_side'] == 'attacker' and w['our_role'] == 'primary'
    assert (w['our_exhaustion_pct'], w['their_exhaustion_pct']) == (20.4, 22.4)
    assert [a['name'] for a in w['allies']] == ['Nharr'] and [e['name'] for e in w['enemies']] == ['CoM']
    assert r['ally_ids'] == [ALLY] and r['enemy_ids'] == [ENEMY]
    # system 200's first planet is held by CoM; 100's first planet is ours; 400 is not ours at all
    assert [(o['system_id'], o['controller_name'], o['at_war_with_us']) for o in r['occupied_systems']] == [(200, 'CoM', True), (300, 'CoM', True)]
    assert [c['planet_id'] for c in r['occupied_colonies']] == [20]  # planet 30 has no colony
    assert r['enemy_armies_landed'] == [{'planet_id': 20, 'planet': r['enemy_armies_landed'][0]['planet'], 'owner': ENEMY,
                                         'owner_name': 'CoM', 'armies': 2, 'health': 800}]


def test_war_lines_and_peace_and_failure():
    lines = T.war_lines(A.war_status_of(snap()))
    assert lines[0].startswith('WAR The Concord War (attacker, allies Nharr) vs CoM: exhaustion us 20.4% / them 22.4%')
    assert lines[1].startswith('OCCUPIED systems Sys200 (CoM), Sys300 (CoM) | colonies ') and 'armies landed' in lines[1]
    assert T.war_lines({'wars': [], 'occupied_systems': []}) == []
    assert T.war_lines(None) == []
    assert T.war_lines({'_error': 'boom'})[0].startswith('WAR ? (war_status failed: boom')
    assert T.war_lines('garbage')[0].startswith('WAR ?')
    # ids without names must not break the join
    assert 'vs 12' in T.war_lines({'wars': [{'name': 'x', 'enemies': [{'country_id': 12}]}]})[0]


def test_war_state_changes_and_fleet_side():
    ws = A.war_status_of(snap())
    st = T.war_state(ws)
    assert st == {'wars': ['7'], 'occupied_systems': ['200', '300'], 'occupied_colonies': ['20'], 'armies_landed_on': ['20']}
    freed = dict(st, occupied_systems=['300'], wars=[])
    ch = T.war_state_changes(st, freed)
    assert ch == ['wars: -7', 'our systems held by others: -200']
    assert T.war_state_changes(st, st) == [] and T.war_state_changes(None, st) == [] and T.war_state(None) is None
    assert T.war_state({'_error': 'x'}) is None
    assert [T.fleet_side(x, ws) for x in (12, '5', NEUTRAL, None)] == ['EN', 'AL', 'NB', '??']
    assert T.fleet_side(12, None) == 'NB'
