"""Minister 2666.02 (campaign 9, Gozam): 2nd Fleet parked on the star the NEX citadel orbits stopped firing after a short
contact, and war_map's NOT BOMBARDING told the same fleet to leave the star for a colony while HOSTILE STARBASE NOT
ENGAGED told it to stay. 1) a fleet already on the station's orbit body is told to move to another body and back;
2) NOT BOMBARDING names the live hostile starbase and asks for one job per fleet."""
import pytest

from stellaris_mcp import actions_fleets, actions_war
from test_starbase_not_engaged_2665 import ORBIT, run, snap, warfleet
from test_war_map_minister2461 import nb_alerts, nb_run
from test_war_guard import ENEMY, fleet, world  # noqa: F401  (world: the toy galaxy's autouse fixture)


def _base(system_id):
    return {'fleet_id': 882, 'name': 'Citadel', 'country_id': '9', 'country': 'NEX', 'system': 'Gozam',
            'system_id': system_id, 'power': 52000, 'starbase': True, 'level': 'citadel'}


@pytest.fixture
def war(monkeypatch):
    monkeypatch.setattr(actions_fleets, '_at_war_with', lambda s: {ENEMY})


@pytest.fixture
def base_in(monkeypatch):
    def put(system_id):
        monkeypatch.setattr(actions_war, '_hostile_starbases',
                            lambda s, systems: [_base(system_id)] if str(system_id) in {str(x) for x in systems} else [])
    return put


def _on_orbit_body(s):
    planets = {'planet': {ORBIT: {'coordinate': {'origin': 554}}, '5893': {'coordinate': {'origin': 554}},
                          '7000': {'coordinate': {'origin': 600}}}}
    base = s._section
    s._section = lambda k: planets if k == 'planets' else base(k)
    m = warfleet()
    m['f']['movement_manager']['orbit'] = {'orbitable': {'planet': ORBIT}}
    return s, m


def test_fleet_parked_on_the_orbit_body_is_told_to_move_away_and_back(base_in):
    base_in(554)
    s, m = _on_orbit_body(snap(ship_combat='2665.08.06'))
    (a,) = [x for x in run(s, [m])[0]['alerts'] if 'HOSTILE STARBASE NOT ENGAGED' in x]
    assert f"already on the station's orbit body {ORBIT}" in a
    assert 'planet_id:5893' in a and f'back to {ORBIT}' in a and 'not verified' in a


def test_fleet_away_from_the_orbit_body_is_told_to_move_onto_it(base_in):
    base_in(554)
    (a,) = run(snap(ship_combat='2665.08.06'), [warfleet()])[0]['alerts']
    assert f'planet_id:{ORBIT}' in a and 'failed once (2666.03), not reliable' in a and 'stopped firing' in a


def test_not_bombarding_names_the_live_starbase(war, base_in):
    base_in(6)
    held = {'11': {'reason': 'Bombarding Kamak', 'until_date': '2460.01.01'}}
    (a,) = nb_alerts(nb_run({'11': fleet(6, 3000)}, holds=held))
    assert 'planet_id:60' in a and 'NOTE NEX starbase 882 here is not disabled' in a and 'pick one job' in a


def test_not_bombarding_without_a_starbase_has_no_note(war, base_in):
    base_in(99)
    held = {'11': {'reason': 'Bombarding Kamak', 'until_date': '2460.01.01'}}
    (a,) = nb_alerts(nb_run({'11': fleet(6, 3000)}, holds=held))
    assert 'NOTE' not in a
