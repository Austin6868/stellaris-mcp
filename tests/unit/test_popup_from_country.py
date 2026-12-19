"""Minister 2026-12-18 (pre-FTL popups preftl.180 / preftl.1100): the title "[From.GetName]" and the text
"[From.Capital.GetName]" stayed unfilled, the description came back null next to four variants (two of them
`exclusive_trigger` ones that were listed as unconditional), and the watcher printed the raw title.
- `From` is the popup's own scope: its country is named even before we have met it; its capital only where the event's
  `location` points at it (the window shows that planet / system); any other foreign capital stays unresolved.
- `exclusive_trigger` on a desc variant is a condition (the first holding exclusive one wins); a variant about a foreign
  country's flags is undecided (fog), so the candidates are listed with their condition.
- `is_homicidal = no` on an option is decided from our civics."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))
sys.path.insert(0, str(ROOT / 'tools'))

from stellaris_mcp import actions_events, config, events_db, localisation  # noqa: E402

EVENTS = '''
namespace = pf
country_event = {
	id = pf.1100
	title = "pf.1100.name"
	desc = "pf.1100.desc"
	location = FROM.capital_scope
	is_triggered_only = yes
	option = { name = pf.1100.a }
}
country_event = {
	id = pf.1101
	title = "pf.1100.name"
	desc = "pf.1100.desc"
	location = root.capital_scope
	is_triggered_only = yes
	option = { name = pf.1100.a }
}
country_event = {
	id = pf.180
	title = pf.180.name
	location = from.capital_scope.solar_system
	desc = { trigger = { from = { NOT = { has_country_flag = knew_of_aliens } } } text = pf.180.desc.no }
	desc = { trigger = { from = { has_country_flag = knew_of_aliens } } text = pf.180.desc.yes }
	desc = {
		exclusive_trigger = { from = { NOT = { has_country_flag = knew_of_aliens } capital_scope = { has_planet_flag = shackles } } }
		text = pf.180.desc.shackles
	}
	option = { name = pf.180.a trigger = { is_homicidal = no } }
	option = { name = pf.180.b }
	option = { name = pf.180.c trigger = { has_valid_civic = civic_machine_terminator } }
}
country_event = {
	id = pf.190
	title = pf.180.name
	desc = { exclusive_trigger = { owner = { has_country_flag = we_are_odd } } text = pf.190.odd }
	desc = { exclusive_trigger = { owner = { has_country_flag = we_are_rare } } text = pf.190.rare }
	desc = { trigger = { owner = { has_country_flag = we_are_odd } } text = pf.190.plain }
	desc = { trigger = { owner = { NOT = { has_country_flag = we_are_odd } } } text = pf.190.other }
	option = { name = pf.180.b }
}
'''
LOC = '''l_english:
 pf.1100.name:0 "The Space Age"
 pf.1100.desc:1 "The aliens on [From.Capital.GetName] built a ship. [From.Capital.GetStarName] / [From.Capital.Solar_System.GetName]."
 pf.1100.a:0 "Fine."
 pf.180.name:0 "[From.GetName]"
 pf.180.desc.no:0 "Hello. You have taken note of our ascent, as we of your $pf.180.desc.end$"
 pf.180.desc.yes:0 "Hello again. $pf.180.desc.end$"
 pf.180.desc.shackles:0 "What?!"
 pf.180.desc.end:0 "$fleet_type_shipclass_starbase$ orbiting [From.Capital.GetStarName]."
 fleet_type_shipclass_starbase:0 "Starbase"
 pf.180.a:0 "Cede"
 pf.180.b:0 "Do not cede"
 pf.180.c:0 "Exterminate"
 pf.190.odd:0 "Odd (exclusive)"
 pf.190.rare:0 "Rare (exclusive)"
 pf.190.plain:0 "Odd (plain)"
 pf.190.other:0 "Other"
'''
SCRIPTED = '''
is_homicidal = {
	OR = {
		has_valid_civic = civic_fanatic_purifiers
		has_valid_civic = civic_machine_terminator
		has_menace_perk = menp_behemoth_ever_hungry
	}
}
'''


@pytest.fixture
def game(tmp_path, monkeypatch):
    (tmp_path / 'events').mkdir()
    (tmp_path / 'events' / 'pf_events.txt').write_text(EVENTS, encoding='utf-8')
    (tmp_path / 'common' / 'scripted_triggers').mkdir(parents=True)
    (tmp_path / 'common' / 'scripted_triggers' / '00_test.txt').write_text(SCRIPTED, encoding='utf-8')
    (tmp_path / 'localisation' / 'english').mkdir(parents=True)
    (tmp_path / 'localisation' / 'english' / f'pf_l_{config.LANGUAGE}.yml').write_text(LOC, encoding='utf-8-sig')
    monkeypatch.setattr(config, 'GAME_DIR', tmp_path)
    caches = (events_db._index, events_db.get, events_db._scripted_triggers, events_db._scripted_loc,
              events_db._defined_text, localisation.table)
    for c in caches:
        c.cache_clear()
    yield
    for c in caches:
        c.cache_clear()


class Snap:
    """We are country 0; country 5 is a pre-FTL country we have not met (not in known_country_ids); country 6 is the
    popup's from of a second popup that does not point at its capital."""
    def __init__(self, event='pf.1100'):
        self.data = {
            'player_event': [{'id': 7, 'event': event, 'country': 0,
                              'scope': {'type': 'country', 'id': 0, 'from': {'type': 'country', 'id': 5}}}],
            'galactic_object': {'78': {'name': {'key': 'Sol'}}},
            'planets': {'planet': {'51': {'name': {'key': 'Terra'}, 'owner': 5, 'colony': 50, 'coordinate': {'origin': 78}},
                                   '12': {'name': {'key': 'Earth'}, 'owner': 0, 'colony': 10, 'coordinate': {'origin': 79}}}},
        }

    def _colony_to_planet(self):
        return {'50': '51', '10': '12'}

    def player_country_id(self):
        return '0'

    def countries(self):
        return {'0': {'name': {'key': 'Us'}, 'capital': 10}, '5': {'name': {'key': 'Pre'}, 'capital': 50}}

    def known_country_ids(self):
        return {'0'}

    def _section(self, key):
        v = self.data.get(key)
        return v if isinstance(v, dict) else {}

    def _section_any(self, key):
        return self.data.get(key)

    def _system_name(self, sid):
        s = self._section('galactic_object').get(str(sid))
        return localisation.render(s.get('name')) if isinstance(s, dict) else None

    def _leader_name(self, lid):
        return None


def row(key, n=1):
    return {'player_event_id': 7, 'key': key, 'n_options': n, 'option_keys': [f'{key}.option.{i}' for i in range(n)],
            'shown_options': list(range(n))}


def facts(civics=('civic_a',), flags=()):
    return events_db.country_facts({'government': {'authority': 'auth_democratic', 'civics': list(civics)},
                                    'flags': {f: 1 for f in flags}, 'policy_flags': ['x']})


def test_event_location_is_recorded(game):
    assert events_db.get('pf.1100')['location'] == 'FROM.capital_scope'


def test_from_country_and_its_capital_are_named_where_the_event_points_at_it(game):
    v = actions_events._popup_view(row('pf.1100'), facts(), Snap('pf.1100'))
    assert v['title'] == 'The Space Age'
    assert v['desc'] == 'The aliens on Terra built a ship. Sol / Sol.'
    assert 'unresolved' not in v


def test_preftl_180_title_and_nested_keys_are_filled(game):
    v = actions_events._popup_view(row('pf.180', 3), facts(), Snap('pf.180'))
    assert v['title'] == 'Pre'
    assert any(x['text'].startswith('Hello. You have taken note') and 'Starbase orbiting Sol.' in x['text']
               for x in v['desc_variants'])


def test_a_foreign_capital_the_event_does_not_point_at_stays_unresolved(game):
    snap = Snap('pf.1101')           # location = root.capital_scope: the from country's capital is not what the window shows
    v = actions_events._popup_view(row('pf.1101'), facts(), snap)
    assert '[From.Capital.GetName]' in v['desc']
    assert '[From.Capital.GetName]' in v['unresolved']


def test_exclusive_variants_are_conditions_and_the_undecided_candidates_are_listed(game):
    d = events_db.get('pf.180')
    assert [bool(x.get('exclusive')) for x in d['desc_variants']] == [False, False, True]
    assert all(x['conditional'] and x.get('when') for x in d['desc_variants'])
    v = actions_events._popup_view(row('pf.180', 3), facts(), Snap('pf.180'))
    assert v['desc'] is None
    assert len(v['desc_variants']) == 3 and all('when' in x and 'text' in x for x in v['desc_variants'])


def test_an_exclusive_variant_about_our_country_wins_when_it_holds(game):
    d = events_db.get('pf.190')
    assert events_db.pick_desc(d, facts(flags=('we_are_odd',))) == 'Odd (exclusive)'
    assert events_db.pick_desc(d, facts(flags=('we_are_rare', 'we_are_odd'))) == 'Odd (exclusive)'   # the first one wins
    assert events_db.pick_desc(d, facts(flags=('we_are_rare',))) == 'Rare (exclusive)'
    assert events_db.pick_desc(d, facts(flags=())) == 'Other'            # no exclusive holds: the normal variants
    assert events_db.pick_desc(d, events_db.country_facts({'government': {'authority': 'auth_democratic'}})) is None


def test_option_states_of_a_pre_ftl_popup(game):
    d = events_db.get('pf.180')
    assert events_db.option_state(d, 0, facts())['shown'] is True        # is_homicidal = no, a normal empire
    assert events_db.option_state(d, 1, facts())['shown'] is True        # no trigger
    assert events_db.option_state(d, 2, facts())['shown'] is False       # we do not have the terminator civic
    # a civic we have may still be invalid (its own conditions are not read): undecided, not guessed
    assert events_db.option_state(d, 0, facts(civics=('civic_machine_terminator',)))['shown'] is None
    assert events_db.option_state(d, 0, events_db.country_facts({'government': {'authority': 'auth_democratic'}}))['shown'] is None
    v = actions_events._popup_view({**row('pf.180', 3), 'shown_options': None}, facts())
    assert [o['shown'] for o in v['options']] == [True, True] and v['shown_known'] is True


def test_watcher_title_is_filled(game, monkeypatch):
    import watch_events
    monkeypatch.setattr(watch_events, 'our_snapshot', lambda: Snap('pf.180'))
    monkeypatch.setattr(watch_events, 'our_facts', lambda: facts())
    e = watch_events.describe({'player_event_id': 7, 'key': 'pf.180'})
    assert e['title'] == 'Pre'
    # the popup is in no dump, not even a new one: the title stays as written, nothing is guessed, and the line says so
    snap = Snap('pf.180')
    snap.data['player_event'] = []
    monkeypatch.setattr(watch_events, 'our_snapshot', lambda: snap)
    monkeypatch.setattr(watch_events, 'fresh_snapshot', lambda: None)
    e = watch_events.describe({'player_event_id': 7, 'key': 'pf.180'})
    assert e['title'] == '[From.GetName]' and 'list_popups' in e['names']


def test_watcher_takes_one_new_export_for_a_popup_the_dump_does_not_have(game, monkeypatch):
    """Minister 2265: the line of a popup that had just opened said "[From.GetName]"; the dump on disk was older than it."""
    import watch_events
    old, taken = Snap('pf.180'), []
    old.data['player_event'] = []
    monkeypatch.setattr(watch_events, 'our_snapshot', lambda: old)
    monkeypatch.setattr(watch_events, 'our_facts', lambda: facts())
    monkeypatch.setattr(watch_events, 'fresh_snapshot', lambda: taken.append(1) or Snap('pf.180'))
    e = watch_events.describe({'player_event_id': 7, 'key': 'pf.180'})
    assert e['title'] == 'Pre' and 'names' not in e and len(taken) == 1
    monkeypatch.setattr(watch_events, 'our_snapshot', lambda: Snap('pf.180'))
    assert watch_events.describe({'player_event_id': 7, 'key': 'pf.180'})['title'] == 'Pre' and len(taken) == 1
