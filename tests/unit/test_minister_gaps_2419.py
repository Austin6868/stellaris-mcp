"""Minister 2419.01 (campaign 9): (1) before a status quo peace it needs to know which of our enemy-occupied systems
the occupier claims (the map tooltip), since status quo gives each side the occupied claims; (2) repair_status said
a fleet orbiting our Procyon starbase should repair but never named what stops it. Saves 2410-2419: the only two
damaged fleets that never regained hull both kept a stale fleet.mia_type."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import actions_combat, actions_core  # noqa: E402
from stellaris_mcp import actions_registry  # noqa: E402,F401  (registers every action)

ME = '0'


class Snap:
    """We (0) own systems 1-4. Enemy 12 occupies 1 (claims it, colony 101 inside) and 2 (no claim). Unknown 99 claims 3.
    Country 12 claims 4 too but does not hold it. War 7: 12 against us; country 5 claims 1 too but is at peace."""
    date = '2419.01.01'

    def __init__(self):
        cl = lambda *xs: [{'owner': o, 'date': '2411.08.01', 'claims': n} for o, n in xs]  # noqa: E731
        self.data = {
            'galactic_object': {
                '1': {'name': {'key': 'Deneb'}, 'planet': ['10', '101'], 'claims': cl(('12', '1'), ('5', '10'))},
                '2': {'name': {'key': 'Sol'}, 'planet': ['20']},
                '3': {'name': {'key': 'Kel'}, 'planet': ['30'], 'claims': cl(('99', '10'))},
                '4': {'name': {'key': 'Lane'}, 'planet': ['40'], 'claims': cl(('12', '1'))},
            },
            'planets': {'planet': {
                '10': {'owner': ME, 'controller': '12', 'coordinate': {'origin': '1'}},
                '101': {'owner': ME, 'controller': '12', 'colony': '3', 'name': {'key': 'Unity'}, 'coordinate': {'origin': '1'}},
                '20': {'owner': ME, 'controller': '12', 'coordinate': {'origin': '2'}},
                '30': {'owner': ME, 'controller': ME, 'coordinate': {'origin': '3'}},
                '40': {'owner': ME, 'controller': ME, 'coordinate': {'origin': '4'}},
            }},
            'war': {'7': {'name': {'key': 'War'}, 'attackers': [{'country': ME}], 'defenders': [{'country': '12'}]},
                    '8': {'attackers': [{'country': '5'}], 'defenders': [{'country': '6'}]}},
        }

    def _section(self, k):
        return self.data.get(k)

    def player_country_id(self):
        return 0

    def countries(self):
        return {ME: {'name': {'key': 'Us'}}, '12': {'name': {'key': 'Commonwealth of Man'}}, '5': {'name': {'key': 'Neutral'}}}

    def known_country_ids(self):
        return {ME, '12', '5'}

    def system_owner_map(self):
        return {'1': ME, '2': ME, '3': ME, '4': ME}

    def owned_system_ids(self):
        return ['1', '2', '3', '4']

    def fleets_of(self, cid):
        return []

    def _system_name(self, sid):
        return (self.data['galactic_object'].get(str(sid)) or {}).get('name', {}).get('key')


class Ctx:
    def __init__(self, s):
        self.s = s

    def snapshot(self, *a, **k):
        return self.s


def _run(**kw):
    return actions_core.REGISTRY['list_claims_on_us'].fn(Ctx(Snap()), **kw)


def test_claims_on_us_flags_occupied_claims_as_status_quo_losses():
    r = _run(war_id=7)
    by = {x['system_id']: x for x in r['systems']}
    assert by[1]['lost_in_status_quo'] is True
    assert by[1]['controller'] == '12'
    assert [c['country_id'] for c in by[1]['claimed_by']] == ['5', '12']  # most claims first
    assert {c['country_id']: c['at_war_with_us'] for c in by[1]['claimed_by']} == {'5': False, '12': True}
    assert by[1]['colonies'] == [{'planet_id': 101, 'name': 'Unity', 'owner': ME, 'controller': '12',
                                  'controller_name': 'Commonwealth of Man'}]
    # occupied without a claim: occupied, not lost by the status quo rule
    assert by[2]['occupied_by_enemy'] is True and by[2]['lost_in_status_quo'] is False
    # claimed but still ours
    assert by[4]['occupied_by_enemy'] is False and by[4]['lost_in_status_quo'] is False
    # a claim by a country we have not met stays behind the fog
    assert 3 not in by
    assert r['summary']['lost_in_status_quo'] == [{'system_id': 1, 'system': 'Deneb', 'to': 'Commonwealth of Man',
                                                   'colonies': [101]}]
    assert r['systems'][0]['system_id'] == 1  # losses sort first


def test_claims_on_us_only_occupied_and_bad_war():
    assert {x['system_id'] for x in _run(only_occupied=True)['systems']} == {1, 2}
    r = _run(war_id=8)
    assert 'error' in r and r['our_wars'] == ['7']


def test_list_wars_occupation_names_claimants():
    r = actions_core.REGISTRY['list_wars'].fn(Ctx(Snap()))
    held = {x['system_id']: x for x in r['wars'][0]['occupation']['our_systems_enemy_occupies']}
    assert held[1]['claimed_by'] == ['12', '5'] and held[1]['controller_claims_it'] is True
    assert held[2]['claimed_by'] == [] and held[2]['controller_claims_it'] is False


def test_possible_repair_blockers_at_procyon():
    """Procyon 2418.07: fleet back on the map with a retreat record, our colony 409 held by the League (1)."""
    go = {'355': {'planet': ['403', '409']}}
    pl = {'403': {'owner': ME, 'controller': ME}, '409': {'owner': ME, 'controller': '1', 'name': {'key': 'Procyon II'}}}
    back = {'mia_type': 'mia_emergency_ftl', 'movement_manager': {'state': 'move_idle', 'coordinate': {'origin': '355'}}}
    out = actions_combat._possible_repair_blockers(back, '355', ME, go, pl, lambda n: (n or {}).get('key'))
    assert [b['kind'] for b in out] == ['stale_mia_record', 'enemy_occupied_colony_in_system']
    assert out[1]['planets'] == [{'planet_id': 409, 'name': 'Procyon II', 'controller': '1'}]
    gone = {'mia_type': 'mia_emergency_ftl', 'return_date': '2419.02.01',
            'movement_manager': {'state': 'move_idle', 'coordinate': {'origin': '4294967295'}}}
    assert actions_combat._possible_repair_blockers(gone, '355', ME, {}, {}, str) == []  # really missing: not stale


def test_repair_warning_lists_candidates_only_when_hp_contradicts_rule():
    row = {'hull_pct': 37.5, 'armor_pct': 1.7, 'moving': False, 'our_starbase_here': {'level': 'x'},
           'at_our_starbase': True, 'days_since_damage': 357,
           'possible_blockers': [{'kind': 'stale_mia_record', 'test': 'merge_fleets ...'}]}
    out = actions_combat._repair_expectation(row)
    assert out['repair_expected'] is True
    assert 'stale_mia_record' in out['warning'] and 'merge_fleets' in out['warning'] and 'none verified' in out['warning']
    row['days_since_damage'] = 3
    assert 'warning' not in actions_combat._repair_expectation(row)
