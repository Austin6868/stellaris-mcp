"""Deposits in our own systems could not be read (minister, 2026-12-20): `habitat_targets` named the planets but not what lies on
them, and `query_gamestate deposit.<id>` was refused as 'not our object' although planets.planet.<id> listed those very ids."""
import pytest

from stellaris_mcp import actions_expansion as E
from stellaris_mcp.gamestate import FogError, Snapshot

GO = {'5': {'planet': ['10', '11', '12'], 'starbases': ['1']}, '6': {'planet': ['20'], 'starbases': ['2']}}
PLANETS = {
    '10': {'name': {'key': 'Star'}, 'planet_class': 'pc_g_star', 'deposits': ['100'], 'coordinate': {'origin': '5'}},
    '11': {'name': {'key': 'Rock'}, 'planet_class': 'pc_barren', 'deposits': ['110', '111', '112'], 'coordinate': {'origin': '5'}},
    '12': {'name': {'key': 'Pebble'}, 'planet_class': 'pc_asteroid', 'deposits': ['120'], 'coordinate': {'origin': '5'}},
    '20': {'name': {'key': 'Far'}, 'planet_class': 'pc_barren', 'deposits': ['200'], 'coordinate': {'origin': '6'}},
}
DEPOSITS = {'100': {'type': 'd_energy_3'}, '110': {'type': 'd_minerals_2'}, '111': {'type': 'd_physics_2'},
            '112': {'type': 'd_great_crater'}, '120': {'type': 'd_minerals_2'}, '200': {'type': 'd_alloys_1'}}
DEFS = {'d_energy_3': {'produces': {'energy': 3.0}, 'station': 'shipclass_mining_station'},
        'd_minerals_2': {'produces': {'minerals': 2.0}, 'station': 'shipclass_mining_station'},
        'd_physics_2': {'produces': {'physics_research': 2.0}, 'station': 'shipclass_research_station'},
        'd_great_crater': {'produces': None, 'station': None}}


class Snap(Snapshot):
    def __init__(self, unsurveyed=()):
        self.unsurveyed = unsurveyed

    def player_country_id(self):
        return '0'

    def country(self, _cid):
        return '0', {'tech_status': {'technology': ['tech_habitat_1']}}

    def fleets_of(self, _cid):
        return []

    def empire_summary(self, _cid=None):
        return {'stockpile': {'influence': 300, 'alloys': 100}}

    def owned_system_ids(self):
        return {'5'}

    def _system_name(self, sid):
        return 'Sol'

    def planet_surveyed_hint(self, p):
        return p['name']['key'] not in self.unsurveyed

    def _section(self, name):
        return {'galactic_object': GO, 'planets': {'planet': PLANETS}, 'deposit': DEPOSITS}.get(name, {})


class Ctx:
    def __init__(self, snap):
        self.s = snap

    def snapshot(self, _max_age=0):
        return self.s


@pytest.fixture(autouse=True)
def defs(monkeypatch):
    monkeypatch.setattr(E, '_deposit_defs', lambda: DEFS)


def test_habitat_targets_show_the_deposits_of_each_planet_and_the_system_total():
    row, = E._habitat_targets(Ctx(Snap()))['systems']
    by = {p['planet_id']: p for p in row['planets']}
    assert by[11]['deposits'] == [{'deposit': 'd_minerals_2', 'produces': {'minerals': 2.0}},
                                  {'deposit': 'd_physics_2', 'produces': {'physics_research': 2.0}}]
    # d_great_crater yields nothing (a planet feature), so it is left out: the features of Earth alone filled the answer
    assert 12 not in by  # no habitat at an asteroid, but its deposit is part of the system
    assert row['system_deposits'] == {'energy': 3.0, 'minerals': 4.0, 'physics_research': 2.0}


def test_unsurveyed_bodies_stay_out_of_the_total():
    row, = E._habitat_targets(Ctx(Snap(unsurveyed=('Pebble',))))['systems']
    assert row['system_deposits']['minerals'] == 2.0


def test_a_deposit_on_a_surveyed_body_of_our_system_can_be_queried():
    Snap()._check_query_fog(['deposit', '110'])
    Snap()._check_query_fog(['deposit', '120', 'type'])


@pytest.mark.parametrize('oid,unsurveyed', [('200', ()), ('120', ('Pebble',)), ('999', ())])
def test_any_other_deposit_stays_refused_and_the_answer_names_the_right_tool(oid, unsurveyed):
    with pytest.raises(FogError) as e:
        Snap(unsurveyed=unsurveyed)._check_query_fog(['deposit', oid])
    assert 'system_survey' in str(e.value)
