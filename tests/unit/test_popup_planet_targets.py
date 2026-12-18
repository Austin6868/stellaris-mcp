"""Minister 2237: the Namarian nomads popup (namarian.21 / .41) said "[NomadMissionPlanet.GetName]" - the planet is a
saved event target of type `planet` (save: saved_event_target = { type=planet id=... name="NomadMissionPlanet" }) and
the resolver only knew systems, fleets, ships, leaders and countries. A planet of ours is named (and its system);
a planet that is not ours is not (what the popup says about it is not ours to know), and whatever stays raw is
listed in `unresolved`."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))
sys.path.insert(0, str(ROOT / 'tools'))

from stellaris_mcp import actions_events, config, events_db, localisation  # noqa: E402
import pytest  # noqa: E402

EVENTS = '''
namespace = nm
country_event = {
	id = nm.21
	title = nm.21.name
	desc = nm.21.desc
	option = { name = nm.21.a custom_tooltip = nm.21.a.tt }
}
'''
LOC = '''l_english:
 nm.21.name:0 "Nomads"
 nm.21.desc:0 "Settle on [NomadMissionPlanet.GetName] in [NomadMissionPlanet.GetStarName]? Also [Foreign.GetName], [Lost.GetName], [Fleetc.GetName]."
 nm.21.a:0 "Yes"
 nm.21.a.tt:0 "[event_target:NomadMissionPlanet.GetName]: +300 pops"
'''


@pytest.fixture
def game(tmp_path, monkeypatch):
    (tmp_path / 'events').mkdir()
    (tmp_path / 'events' / 'nm_events.txt').write_text(EVENTS, encoding='utf-8')
    (tmp_path / 'localisation' / 'english').mkdir(parents=True)
    (tmp_path / 'localisation' / 'english' / f'nm_l_{config.LANGUAGE}.yml').write_text(LOC, encoding='utf-8-sig')
    monkeypatch.setattr(config, 'GAME_DIR', tmp_path)
    caches = (events_db._index, events_db.get, events_db._scripted_triggers, events_db._scripted_loc,
              events_db._defined_text, localisation.table)
    for c in caches:
        c.cache_clear()
    yield
    for c in caches:
        c.cache_clear()


class Snap:
    DATA = {
        'player_event': [{'id': 7, 'event': 'nm.21', 'country': 0, 'scope': {
            'type': 'country', 'id': 0,
            'saved_event_target': [{'type': 'planet', 'id': 12, 'name': 'NomadMissionPlanet'},
                                   {'type': 'planet', 'id': 13, 'name': 'Foreign'},
                                   {'type': 'country', 'id': 9, 'name': 'Fleetc'}]}}],
        'galactic_object': {'78': {'name': {'key': 'Sol'}}},
        'planets': {'planet': {'12': {'name': {'key': 'Earth'}, 'owner': 0, 'coordinate': {'origin': 78}},
                               '13': {'name': {'key': 'Secret'}, 'owner': 3, 'coordinate': {'origin': 78}}}},
    }

    def _colony_to_planet(self):
        return {}

    def player_country_id(self):
        return '0'

    def countries(self):
        return {'0': {'name': {'key': 'Us'}}, '9': {'name': {'key': 'Unmet'}}}

    def known_country_ids(self):
        return {'0'}

    def _section(self, key):
        v = self.DATA.get(key)
        return v if isinstance(v, dict) else {}

    def _section_any(self, key):
        return self.DATA.get(key)

    def _system_name(self, sid):
        s = self._section('galactic_object').get(str(sid))
        return localisation.render(s.get('name')) if isinstance(s, dict) else None

    def _leader_name(self, lid):
        return None


P = {'player_event_id': 7, 'key': 'nm.21', 'n_options': 1, 'option_keys': ['nm.21.option.0'], 'shown_options': [0]}


def test_a_saved_planet_of_ours_is_named_with_its_system(game):
    v = actions_events._popup_view(P, {}, Snap())
    assert v['desc'].startswith('Settle on Earth in Sol? Also ')
    assert v['options'][0]['tooltip'] == ['Earth: +300 pops']


def test_what_stays_raw_is_listed_and_a_foreign_planet_is_not_named(game):
    v = actions_events._popup_view(P, {}, Snap())
    assert v['desc'].endswith('[Foreign.GetName], [Lost.GetName], [Fleetc.GetName].')
    assert v['unresolved'] == ['[Fleetc.GetName]', '[Foreign.GetName]', '[Lost.GetName]']


def test_without_a_snapshot_everything_is_unresolved(game):
    v = actions_events._popup_view(P, {}, None)
    assert '[NomadMissionPlanet.GetName]' in v['unresolved'] and '[NomadMissionPlanet.GetStarName]' in v['unresolved']


def test_no_commands_no_field(game, monkeypatch):
    monkeypatch.setattr(events_db, 'get', lambda k: {'event': 'nm.21', 'title': 'T', 'desc': 'plain', 'options': [{'text': 'x'}]})
    v = actions_events._popup_view(P, {}, None)
    assert 'unresolved' not in v
