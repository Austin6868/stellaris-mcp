"""Minister 2411 (campaign 9): it backed the unrest.4055 revolt believing the planet's owner was the Othari - the popup
left "[revolt_situation.owner.GetName]" / "[revolt_situation.target.GetName]" raw and never said that option A
"may be considered an act of war". That started war "The [Root.Target.GetName] Uprising" against CoM, SHS and others;
the war name stayed raw too. The Othari then vanished from the save and the stall hook raised KeyError on its id."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import actions_events, actions_fleets, config, events_db, localisation  # noqa: E402

EVENTS = '''
namespace = unrest
country_event = {
	id = unrest.4055
	title = TRANSMISSION
	desc = unrest.4055.desc.normal
	is_triggered_only = yes
	option = { name = unrest.4055.A }
	option = { name = unrest.4055.B }
}
'''
LOC = '''l_english:
 TRANSMISSION:0 "Transmission"
 unrest.4055.desc.normal:1 "We seek to liberate §Y[revolt_situation.target.GetName]§! from the §Y[revolt_situation.owner.GetName]§!."
 unrest.4055.A:0 "We will give you all the support we can."
 unrest.4055.A.tooltip:0 "If their revolt is successful, §Y[revolt_situation.target.GetName]§! will be absorbed into the §Y[Root.GetName]§!.\\n§RThis may be considered an act of war.§!"
 unrest.4055.B:0 "We cannot - will not - help you."
 NAME_WAR_OF_REVOLT:0 "The [Root.Target.GetName] Uprising"
 HUMAN2_PLANET_Euterpe:0 "Euterpe"
'''


@pytest.fixture
def game(tmp_path, monkeypatch):
    (tmp_path / 'events').mkdir()
    (tmp_path / 'events' / 'unrest_events.txt').write_text(EVENTS, encoding='utf-8')
    (tmp_path / 'localisation' / 'english').mkdir(parents=True)
    (tmp_path / 'localisation' / 'english' / f'u_l_{config.LANGUAGE}.yml').write_text(LOC, encoding='utf-8-sig')
    monkeypatch.setattr(config, 'GAME_DIR', tmp_path)
    caches = (events_db._index, events_db.get, events_db._scripted_triggers, events_db._scripted_loc,
              events_db._defined_text, localisation.table)
    for c in caches:
        c.cache_clear()
    yield
    for c in caches:
        c.cache_clear()


class Snap:
    """We are 0. Situation 605 (a revolt) belongs to country 12 and targets planet 658 (Euterpe, owned by 12). Country 12
    has a defensive pact with 16 and an overlord 20 we have not met; 30 is a federation partner of 12. We are at war with
    16 already. The popup's saved target `revolt_situation` has a type string we have never seen."""
    def __init__(self, sit_type='situation'):
        self.data = {
            'player_event': [{'id': 7, 'event': 'unrest.4055', 'country': 0,
                              'scope': {'type': 'country', 'id': 0,
                                        'saved_event_target': [{'name': 'revolt_situation', 'type': sit_type, 'id': 605}]}}],
            'situations': {'situations': {'605': {'type': 'situation_planetary_revolt', 'country': 12,
                                                  'target': {'type': 'planet', 'id': 658}}}},
            'planets': {'planet': {'658': {'name': {'key': 'HUMAN2_PLANET_Euterpe'}, 'owner': 12}}},
            'federation': {'3': {'name': {'key': 'Pact'}, 'members': [12, 30]}},
            'war': {'1': {'attackers': [{'country': 0}], 'defenders': [{'country': 16}, {'country': 99}]}},
        }
        self._countries = {
            '0': {'name': {'key': 'Us'}},
            '12': {'name': {'key': 'CoM'}, 'overlord': 20, 'federation': 3,
                   'relations_manager': {'relation': [{'country': 16, 'defensive_pact': 'yes'},
                                                      {'country': 0, 'defensive_pact': 'no'}]}},
            '16': {'name': {'key': 'SHS'}}, '20': {'name': {'key': 'Lord'}}, '30': {'name': {'key': 'Fed'}},
        }

    def player_country_id(self):
        return '0'

    def countries(self):
        return self._countries

    def country_or_empty(self, cid):
        return self._countries.get(str(cid)) or {}

    def known_country_ids(self):
        return {'0', '12', '16', '30'}

    def _colony_to_planet(self):
        return {}

    def _section(self, key):
        v = self.data.get(key)
        return v if isinstance(v, dict) else {}

    def _section_any(self, key):
        return self.data.get(key)

    def _system_name(self, sid):
        return None

    def _leader_name(self, lid):
        return None


def row():
    return {'player_event_id': 7, 'key': 'unrest.4055', 'n_options': 2,
            'option_keys': ['unrest.4055.option.0', 'unrest.4055.option.1'], 'shown_options': [0, 1]}


def test_war_name_fills_bracket_command_from_its_variables(game):
    name = {'key': 'NAME_WAR_OF_REVOLT',
            'variables': [{'key': 'Root.Target.GetName', 'value': {'key': 'HUMAN2_PLANET_Euterpe'}}]}
    assert localisation.render(name) == 'The Euterpe Uprising'


@pytest.mark.parametrize('sit_type', ['situation', 'some_unseen_type'])
def test_revolt_situation_owner_and_target_are_named(game, sit_type):
    v = actions_events._popup_view(row(), None, Snap(sit_type))
    assert 'Euterpe' in v['desc'] and 'CoM' in v['desc']
    assert 'unresolved' not in v or not any('revolt_situation' in x for x in v['unresolved'])


def test_a_known_type_with_a_situation_id_is_not_read_as_a_situation(game):
    s = Snap('fleet')                      # a fleet that happens to share the id: not ours, not named
    v = actions_events._popup_view(row(), None, s)
    assert '[revolt_situation.owner.GetName]' in v['desc']


def test_act_of_war_option_is_flagged_and_names_the_other_side(game):
    v = actions_events._popup_view(row(), None, Snap())
    w = v['act_of_war_warning']
    assert w['options'] == [0]
    assert v['options'][0]['act_of_war'] is True and 'act_of_war' not in v['options'][1]
    (party,) = w['against']
    assert party['name'] == 'CoM' and party['at_war_with_us'] is False
    assert party['overlord'] == {'country_id': 20, 'name': 'a country we have not met', 'at_war_with_us': False}
    assert party['defensive_pacts'] == [{'country_id': 16, 'name': 'SHS', 'at_war_with_us': True}]
    assert party['federation']['members'] == [{'country_id': 30, 'name': 'Fed', 'at_war_with_us': False}]


def test_answer_event_refuses_an_act_of_war_option_without_accept_danger(game, monkeypatch):
    snap = Snap()

    class Pipe:
        sent = []

        def list_popups(self):
            return {'ok': True, 'popups': [row()]}

        def answer_event(self, pid, idx, force=False):
            self.sent.append(idx)
            return {'game_ok': True}

    class Ctx:
        def pipe(self):
            return Pipe()

    monkeypatch.setattr(actions_events, '_snap_at_hand', lambda _c: snap)
    monkeypatch.setattr(config, 'TRIGGER', 'manual')
    r = actions_events._answer_event(Ctx(), 7, 0)
    assert r['ok'] is False and r['refused_by_tool'] and 'act of war' in r['output']
    assert r['act_of_war_warning']['against'][0]['name'] == 'CoM'
    assert Pipe.sent == []


def test_at_war_with_drops_a_country_that_vanished():
    s = Snap()                             # 99 is still a war defender but no longer in the save
    assert actions_fleets._at_war_with(s) == {'16'}


def test_country_or_empty_on_a_vanished_country():
    from stellaris_mcp.gamestate import Snapshot

    class S(Snapshot):
        def __init__(self):
            pass

        def countries(self):
            return {'0': {'name': 'x'}}
    assert S().country_or_empty('16777225') == {} and S().country_or_empty(None) == {}
    assert S().country_or_empty(0) == {'name': 'x'}
