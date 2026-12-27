"""Minister 2667.11 (Gozam): ALERT NOT BOMBARDING suggested Gozam II 5892, an enemy colony held by our ally the League of
Tendor - nothing to bombard there. Only colonies an enemy holds are suggested; ones a country not at war with us holds are
named as skipped. (Verified the same day: an in-system move_fleet to another enemy colony restarted bombardment.)"""
import pytest

from stellaris_mcp import actions_fleets, actions_war
from test_war_guard import ENEMY, fleet, snap, world  # noqa: F401  (world: the toy galaxy's autouse fixture)

ALLY = '42'
HOLD = {'11': {'reason': 'Bombarding Gozam', 'until_date': '2460.01.01'}}


@pytest.fixture(autouse=True)
def at_war(monkeypatch):
    monkeypatch.setattr(actions_fleets, '_at_war_with', lambda s: {ENEMY})


def _run(planets):
    s = snap({'11': fleet(6, 3000)})
    secs = {'planets': {'planet': planets}}
    base = s._section
    s._section = lambda k: secs[k] if k in secs else base(k)
    s.countries = lambda: {ALLY: {'name': {'key': 'League of Tendor'}}}
    s.date = '2448.12.09'
    m = actions_war.war_map_of(s, {'wars': [{'war_id': '7'}], 'occupied_systems': []}, {}, None, holds=HOLD)
    return [a for a in m['alerts'] if a.startswith('ALERT NOT BOMBARDING')]


def _colony(name, controller):
    return {'name': {'key': name}, 'colony': 7, 'owner': int(ENEMY), 'controller': int(controller),
            'coordinate': {'origin': 6}}


def test_third_party_held_colony_is_not_the_suggested_target():
    (a,) = _run({'5892': _colony('Gozam II', ALLY), '6249': _colony("Ka'Tanab", ENEMY)})
    assert 'planet_id:6249' in a and 'planet_id:5892' not in a
    assert 'not suggested, held by a country not at war with us: Gozam II(5892) by League of Tendor' in a


def test_only_third_party_held_colonies_means_no_alert():
    assert _run({'5892': _colony('Gozam II', ALLY)}) == []
