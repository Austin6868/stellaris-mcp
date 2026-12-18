"""A popup carries what the player sees: the description and each option's tooltip (minister 2215.08: list_popups gave
title + option texts only for situation.5 "The Mysterious Labyrinth"; the monthly energy cost of option A sits in
`situation.5.A.tooltip`, a localisation key no script names, and had to be read from the game files by hand)."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))
sys.path.insert(0, str(ROOT / 'tools'))

from stellaris_mcp import actions_events, config, events_db, localisation  # noqa: E402

EVENTS = '''
situation_event = {
	id = test.5
	title = test.5.name
	desc = test.5.desc
	option = {
		name = test.5.A
		icon = { icon = GFX_x text = icon_text }
		event_target:new_situation = { set_situation_approach = approach_investigate }
		hidden_effect = { add_resource = { energy = 9999 } }
	}
	option = {
		name = test.5.B
		trigger = { custom_tooltip = { fail_text = test.5.fail always = yes } }
		custom_tooltip = test.5.B.tt
		if = { limit = { is_gestalt = yes } custom_tooltip = test.5.B.gestalt }
		ai_chance = { factor = 1 }
	}
}
country_event = {
	id = test.10
	title = test.10.name
	desc = { text = test.10.desc trigger = { owner = { is_gestalt = no } } }
	desc = { text = test.10.desc.gestalt trigger = { owner = { is_gestalt = yes } } }
	option = { name = test.10.A }
}
situation_event = {
	id = test.15
	title = test.15.name
	desc = {
		text = test.15.desc.standard
		trigger = { owner = { is_human_prescripted_empire = no NOR = { has_country_flag = human_plantoid is_human_species = yes } is_gestalt = no } }
	}
	desc = { text = test.15.desc.machine trigger = { owner = { is_machine_empire = yes } } }
	desc = { text = test.15.desc.hive trigger = { owner = { is_hive_empire = yes } } }
	desc = {
		text = test.15.desc.human
		trigger = { owner = { OR = { is_human_prescripted_empire = yes has_country_flag = human_plantoid is_human_species = yes } is_gestalt = no } }
	}
	option = { name = test.15.A }
}
planet_event = {
	id = test.16
	title = test.15.name
	desc = { text = test.15.desc.standard trigger = { has_planet_flag = odd_planet } }
	desc = { text = test.15.desc.human trigger = { owner = { is_human_species = yes } } }
	option = { name = test.15.A }
}
planet_event = {
	id = test.17
	title = test.15.name
	desc = { text = test.15.desc.standard trigger = { owner = { loop_a = yes } } }
	desc = { text = test.15.desc.human trigger = { is_human_species = yes } }
	option = { name = test.15.A }
}
country_event = {
	id = test.20
	title = test.20.name # a title = { with braces
	desc = test.20.desc
	option = {
		name = test.20.A #investigate it
		# add_modifier = { modifier = machine_empire_inoculations days = 10 }
		add_resource = { energy = 5 } # custom_tooltip = test.5.B.tt
		custom_tooltip = "test.20 # in quotes"
	}
}
country_event = {
	id = test.30
	title = test.30.name
	desc = test.30.desc
	option = { name = test.30.A custom_tooltip = test.30.A.tt }
}
situation_event = {
	id = test.31
	title = test.31.name
	desc = test.31.desc
	option = { name = test.31.A }
}
ship_event = {
	id = test.40
	title = test.40.name
	desc = { text = test.40.desc trigger = { controller = { is_industrialist_test = no } } }
	desc = { text = test.40.desc.ind trigger = { controller = { is_industrialist_test = yes } } }
	option = { name = test.40.A }
}
first_contact_event = {
	id = test.41
	title = test.41.name
	desc = { text = test.41.desc trigger = { owner = { NOR = { is_gestalt = yes has_valid_civic = civic_purifier_test } } } }
	desc = { text = test.41.desc.pur trigger = { owner = { has_valid_civic = civic_purifier_test } } }
	desc = { text = test.41.desc.civ trigger = { owner = { has_civic = civic_other_test } } }
	option = { name = test.41.A }
}
planet_event = {
	id = test.42
	title = test.42.name
	desc = { text = test.40.desc trigger = { controller = { is_industrialist_test = no } } }
	desc = { text = test.40.desc.ind trigger = { controller = { is_industrialist_test = yes } } }
	option = { name = test.42.A }
}
first_contact_event = {
	id = test.43
	title = test.43.name
	desc = { text = test.43.desc trigger = { exists = event_target:known_planet } }
	desc = { text = test.43.desc.no trigger = { NOT = { exists = event_target:known_planet } } }
	option = { name = test.43.B }
	option = {
		name = { trigger = { owner = { is_xenophile_test = yes } } text = TEST_FASCINATING }
		name = { trigger = { owner = { is_xenophobe_test = yes } } text = TEST_WORRYING }
		name = { trigger = { owner = { is_xenophile_test = no is_xenophobe_test = no } } text = test.43.A }
		custom_tooltip = test.43.tt
	}
}
'''
LOC = '''l_english:
 test.43.name:0 "Contact"
 test.43.desc:0 "Probes at the planet [known_planet.GetName]."
 test.43.desc.no:0 "Probes in the [known_system.GetName] system."
 test.43.A:0 "Interesting."
 test.43.B:0 "Attack."
 test.43.tt:0 "Talks begin."
 TEST_FASCINATING:0 "Fascinating."
 TEST_FASCINATING.tooltip:0 "We like them."
 TEST_WORRYING:0 "Worrying."
 test.5.name:0 "The Mysterious Labyrinth"
 test.5.desc:1 "Our colonists on [This.GetName] found a §Ystructure§!."
 test.5.A:0 "Send a team to investigate."
 test.5.A.tooltip:0 "This Approach will cost £energy£ §R5§! §YEnergy§! a month."
 test.5.B:0 "We don't have time for this."
 test.5.B.tt:0 "Nothing happens."
 test.5.B.gestalt:0 "The hive forgets."
 test.5.fail:0 "Never shown as a tooltip of the option's effects."
 test.10.name:0 "It moves"
 test.10.desc:0 "The labyrinth moved."
 test.10.desc.gestalt:0 "We sense it moved."
 test.10.A:0 "Odd."
 test.15.name:0 "Attention Seeking"
 test.15.desc.standard:0 "A broadcast from the stars."
 test.15.desc.machine:0 "Signal logged."
 test.15.desc.hive:0 "We hear it."
 test.15.desc.human:0 "Old Earth radio."
 test.15.A:0 "Noted."
 test.20.name:0 "Comments"
 test.20.desc:0 "Text."
 test.20.A:0 "Fine."
 test.30.name:0 "Signal from [gateway_system.GetName]"
 test.30.desc:0 "A gateway woke in [gateway_system.GetName] ([gateway_system.GetStarClass]). [Root.GetName] under [Root.GetRulerName] sent the [From.GetName] of the [From.Fleet.GetName]; the [Root.GetAdj] [Root.GetResearchers] and [FromFrom.GetName] wait near [event_target:Old_Target.GetName]. [Nobody.GetName] [Root.GetMood] [Root.GetCoin] [Root.GetFallback]"
 test.30.A:0 "Tell [Root.GetRulerName]."
 test.30.A.tt:0 "[From.Solar_System.GetName] is marked."
 test.31.name:0 "Study"
 test.31.desc:0 "Our [Owner.GetResearchers] study it on [This.GetName]."
 test.31.A:0 "Good."
 getresearchers_machine:0 "research subroutines"
 getresearchers_hive:0 "research drones"
 getresearchers_wilderness:0 "research symbionts"
 getresearchers_normal:0 "researchers"
 Lambda:0 "Lambda"
 mood_a:0 "calm"
 mood_b:0 "eager"
 coin_a:0 "heads"
 coin_b:0 "tails"
 fallback_x:0 "nothing fits"
 EMPIRE_DESIGN_humans1:0 "United Nations of Earth"
 test.40.desc:0 "The ship found ruins."
 test.40.desc.ind:0 "The ship found ore."
 test.41.desc:0 "Someone is out there."
 test.41.desc.pur:0 "Vermin are out there."
 test.41.desc.civ:0 "Customers are out there."
'''
SCRIPTED = '''
is_human_species = {
	OR = {
		species_portrait = human
		species_portrait = human_legacy # the old portrait
	}
}
is_human_prescripted_empire = { OR = { has_country_flag = human_1 has_country_flag = human_2 } }
loop_a = { loop_b = yes loop_b = yes }
loop_b = { loop_a = yes loop_a = yes }
is_wilderness_empire = { has_origin = origin_wilderness }
is_industrialist_test = { OR = { has_valid_civic = civic_ind_test has_valid_civic = civic_corp_ind_test } }
is_xenophile_test = { OR = { has_ethic = ethic_xenophile has_ethic = ethic_fanatic_xenophile } }
is_xenophobe_test = { OR = { has_ethic = ethic_xenophobe has_ethic = ethic_fanatic_xenophobe } }
'''
# GetResearchers has the shape of the game's own (common/scripted_loc/00_scripted_loc.txt, 4.6.2)
SCRIPTED_LOC = '''
defined_text = {
	name = GetResearchers
	text = {
		trigger = { OR = {
			AND = { NOT = { is_scope_type = country } exists = owner owner = { is_machine_empire = yes } }
			AND = { is_scope_type = country is_machine_empire = yes }
		} }
		localization_key = getresearchers_machine
	}
	text = {
		trigger = { OR = {
			AND = { NOT = { is_scope_type = country } exists = owner owner = { is_hive_empire = yes is_wilderness_empire = no } }
			AND = { is_scope_type = country is_hive_empire = yes is_wilderness_empire = no }
		} }
		localization_key = getresearchers_hive
	}
	text = {
		trigger = { OR = {
			AND = { NOT = { is_scope_type = country } exists = owner owner = { is_wilderness_empire = yes } }
			AND = { is_scope_type = country is_wilderness_empire = yes }
		} }
		localization_key = getresearchers_wilderness
	}
	text = {
		trigger = { OR = {
			AND = { NOT = { is_scope_type = country } exists = owner owner = { NOT = { has_ethic = ethic_gestalt_consciousness } } }
			AND = { is_scope_type = country NOT = { has_ethic = ethic_gestalt_consciousness } } # a comment
		} }
		localization_key = getresearchers_normal
	}
}
defined_text = {
	name = GetMood
	random = no
	text = { localization_key = mood_a trigger = { is_regular_empire = yes } }
	text = { localization_key = mood_b }
}
defined_text = {
	name = GetCoin
	text = { localization_key = coin_a }
	text = { localization_key = coin_b }
}
defined_text = {
	name = GetFallback
	text = { localization_key = mood_a trigger = { is_machine_empire = yes } }
	default = fallback_x
}
'''


@pytest.fixture
def game(tmp_path, monkeypatch):
    (tmp_path / 'common' / 'scripted_triggers').mkdir(parents=True)
    (tmp_path / 'common' / 'scripted_triggers' / '00_test.txt').write_text(SCRIPTED, encoding='utf-8')
    (tmp_path / 'common' / 'scripted_loc').mkdir()
    (tmp_path / 'common' / 'scripted_loc' / '00_test.txt').write_text(SCRIPTED_LOC, encoding='utf-8')
    (tmp_path / 'events').mkdir()
    (tmp_path / 'events' / 'test_events.txt').write_text(EVENTS, encoding='utf-8')
    (tmp_path / 'localisation' / 'english').mkdir(parents=True)
    (tmp_path / 'localisation' / 'english' / f'test_l_{config.LANGUAGE}.yml').write_text(LOC, encoding='utf-8-sig')
    monkeypatch.setattr(config, 'GAME_DIR', tmp_path)
    caches = (events_db._index, events_db.get, events_db._scripted_triggers, events_db._scripted_loc,
              events_db._defined_text, localisation.table)
    for c in caches:
        c.cache_clear()
    yield
    for c in caches:
        c.cache_clear()


def test_event_has_its_description(game):
    assert events_db.get('test.5')['desc'] == 'Our colonists on [This.GetName] found a structure.'


def test_option_tooltip_comes_from_the_name_tooltip_key(game):
    a = events_db.get('test.5')['options'][0]
    assert a['tooltip'] == ['This Approach will cost 5 Energy a month.']


def test_option_tooltip_collects_custom_tooltips_but_not_trigger_fail_texts(game):
    b = events_db.get('test.5')['options'][1]
    assert b['tooltip'] == ['Nothing happens.', '(conditional) The hive forgets.']


def test_effects_shown_leave_out_hidden_effects(game):
    a, b = events_db.get('test.5')['options']
    assert 'set_situation_approach = approach_investigate' in a['effects_shown']
    assert '9999' not in a['effects_shown'] and 'icon' not in a['effects_shown']
    assert 'effects_shown' not in b or 'ai_chance' not in b['effects_shown']


def test_conditional_descriptions_are_all_listed(game):
    d = events_db.get('test.10')
    assert d['desc'] is None
    assert [v['text'] for v in d['desc_variants']] == ['The labyrinth moved.', 'We sense it moved.']
    assert all(v['conditional'] for v in d['desc_variants'])


POPUP = {'player_event_id': 81, 'key': 'test.5', 'n_options': 2, 'option_keys': ['test.5.option.A', 'test.5.B'],
         'shown_options': [0, 1]}


def test_list_popups_row_has_description_and_option_tooltips(game):
    v = actions_events._popup_view(POPUP)
    assert v['desc'].startswith('Our colonists')
    assert v['options'][0]['tooltip'] == ['This Approach will cost 5 Energy a month.']
    assert 'approach_investigate' in v['options'][0]['effects_shown']
    assert 'tooltip' in v['options'][1]


def test_watcher_event_has_description_and_option_tooltips(game):
    import watch_events
    e = watch_events.describe(POPUP)
    assert e['desc'].startswith('Our colonists')
    assert e['options'][0]['tooltip'] == ['This Approach will cost 5 Energy a month.']


def test_script_comments_are_not_parsed_as_data(game):
    """Live game files, situation.5: `name = situation.5.A #investigate it` came back as bare values '#investigate', 'it'
    in the option; a commented-out add_modifier would have counted as a danger. A '#' inside quotes is not a comment."""
    d = events_db.get('test.20')
    assert d['title'] == 'Comments'
    (o,) = d['options']
    assert o['key'] == 'test.20.A' and o['text'] == 'Fine.'
    assert o['effects_shown'] == 'add_resource = { energy = 5 }'
    assert not o['danger']
    assert o['tooltip'] == ['test.20 # in quotes']


def test_description_variant_of_our_empire_kind_is_picked(game):
    """Minister 2216.09 (situation.45): `desc` was null next to three variants all marked conditional - it could not tell
    which one the window shows. A variant whose trigger only asks for the owner's empire kind is decided from our
    authority; any other trigger stays undecided and the variants are listed with their condition."""
    d = events_db.get('test.10')
    assert [v['when'] for v in d['desc_variants']] == ['owner = { is_gestalt = no }', 'owner = { is_gestalt = yes }']
    assert events_db.pick_desc(d, 'regular') == 'The labyrinth moved.'
    assert events_db.pick_desc(d, 'hive') == 'We sense it moved.'
    assert events_db.pick_desc(d, None) is None
    view = actions_events._popup_view({'player_event_id': 1, 'key': 'test.10', 'n_options': 1,
                                       'option_keys': ['test.10.option.0'], 'shown_options': [0]}, 'regular')
    assert view['desc'] == 'The labyrinth moved.' and 'desc_variants' not in view
    view = actions_events._popup_view({'player_event_id': 1, 'key': 'test.10', 'n_options': 1,
                                       'option_keys': ['test.10.option.0'], 'shown_options': [0]})
    assert view['desc'] is None and len(view['desc_variants']) == 2


def test_empire_kind_from_the_authority():
    assert events_db.empire_kind('auth_democratic') == 'regular'
    assert events_db.empire_kind('auth_corporate') == 'regular'
    assert events_db.empire_kind('auth_hive_mind') == 'hive'
    assert events_db.empire_kind('auth_machine_intelligence') == 'machine'
    assert events_db.empire_kind(None) is None


def _facts(authority='auth_democratic', flags=('human_1',), portrait='human'):
    country = {'government': {'authority': authority}, 'founder_species_ref': 7}
    if flags is not None:
        country['flags'] = {f: 62808 for f in flags}
    return events_db.country_facts(country, {'7': {'portrait': portrait}} if portrait else None)


def test_description_variant_is_decided_from_country_flags_and_species(game):
    """Minister 2219.10 (situation.15 "Attention Seeking"): list_popups gave `desc: null` and the watcher printed the first
    variant, the one for non-human empires, although the human one is ours. The triggers ask for a country flag and the
    species portrait through scripted triggers (is_human_prescripted_empire, is_human_species), not only the empire kind."""
    d = events_db.get('test.15')
    assert events_db.pick_desc(d, _facts()) == 'Old Earth radio.'                                    # the UNE
    assert events_db.pick_desc(d, _facts(flags=(), portrait='human_legacy')) == 'Old Earth radio.'   # a custom human empire
    assert events_db.pick_desc(d, _facts(flags=(), portrait='mam1')) == 'A broadcast from the stars.'
    assert events_db.pick_desc(d, _facts('auth_machine_intelligence', (), 'mam1')) == 'Signal logged.'
    assert events_db.pick_desc(d, _facts('auth_hive_mind', (), 'human')) == 'We hear it.'
    # a fact we do not have leaves it undecided: no guess
    assert events_db.pick_desc(d, _facts(flags=None)) == 'Old Earth radio.'     # the portrait alone settles it
    assert events_db.pick_desc(d, _facts(flags=None, portrait='mam1')) is None
    assert events_db.pick_desc(d, _facts(flags=(), portrait=None)) is None
    assert events_db.pick_desc(d, 'regular') is None


def _civic_facts(*civics):
    return events_db.country_facts({'government': {'authority': 'auth_democratic', 'civics': list(civics)}})


def test_description_variant_is_decided_from_our_civics(game):
    """Minister 2223 (country.1150, first_contact.1): `desc: null`. Their triggers ask `has_valid_civic` through
    `owner = { }` and, in a ship_event, through `controller = { }`. A civic we do not have is not valid: False. One we
    have may still be invalid (its own conditions are not read here): undecided, except for plain `has_civic`."""
    assert events_db.country_facts({'government': {'authority': 'auth_democratic'}})['civics'] is None
    assert _civic_facts('civic_a')['civics'] == frozenset(('civic_a',))
    ship, fc = events_db.get('test.40'), events_db.get('test.41')
    assert events_db.pick_desc(ship, _civic_facts('civic_a', 'civic_b')) == 'The ship found ruins.'
    assert events_db.pick_desc(ship, _civic_facts('civic_ind_test')) is None        # we have it; valid or not is not read
    assert events_db.pick_desc(fc, _civic_facts('civic_a')) == 'Someone is out there.'
    assert events_db.pick_desc(fc, _civic_facts('civic_a', 'civic_other_test')) is None      # two variants hold
    assert events_db.pick_desc(fc, _civic_facts('civic_purifier_test')) is None
    assert events_db.pick_desc(fc, events_db.country_facts({'government': {'authority': 'auth_democratic'}})) is None
    # the controller of a planet can be an occupier: only a ship's / fleet's controller is taken for our country
    assert events_db.pick_desc(events_db.get('test.42'), _civic_facts('civic_a')) is None


def test_description_variant_stays_undecided_on_other_triggers(game):
    """A trigger about something else (a planet flag), a scripted trigger that calls itself, and a country fact asked
    outside `owner = { }` in an event whose root is not a country: no pick, and no hang."""
    assert events_db.pick_desc(events_db.get('test.16'), _facts()) is None
    assert events_db.pick_desc(events_db.get('test.17'), _facts()) is None


def test_popup_and_watcher_show_the_variant_of_our_country(game, monkeypatch):
    p = {'player_event_id': 89, 'key': 'test.15', 'n_options': 1, 'option_keys': ['test.15.option.0'], 'shown_options': [0]}
    view = actions_events._popup_view(p, _facts())
    assert view['desc'] == 'Old Earth radio.' and 'desc_variants' not in view
    view = actions_events._popup_view(p)
    assert view['desc'] is None and len(view['desc_variants']) == 4
    assert all(set(v) <= {'text', 'conditional', 'when'} for v in view['desc_variants'])   # the parsed trigger stays private
    import json
    json.dumps(events_db.get('test.15'))
    import watch_events
    monkeypatch.setattr(watch_events, 'our_facts', _facts)
    assert watch_events.describe(p)['desc'] == 'Old Earth radio.'
    monkeypatch.setattr(watch_events, 'our_facts', lambda: None)
    assert watch_events.describe(p)['desc'].startswith('A broadcast from the stars. / Signal logged.')


# ---- [Scope.Function] commands in the window text (minister 2221: "[Owner.GetResearchers]", "[gateway_system.GetName]") ----
class FakeSnap:
    """The few things events_db.TextScope reads from a state snapshot. Popup 91 has the shape seen in the save of
    2221 (apoc.1): scope = { type id root from saved_event_target (repeated, also inside the nested from) }."""
    COUNTRY = {'0': {'name': {'key': 'EMPIRE_DESIGN_humans1'}, 'adjective': {'key': 'Human'}, 'ruler': 5, 'capital': 500,
                     'government': {'authority': 'auth_democratic', 'origin': 'origin_default'},
                     'ethos': {'ethics': ['ethic_fanatic_egalitarian', 'ethic_xenophile']},
                     'fleets_manager': {'owned_fleets': [{'fleet': 40}]}},
               '3': {'name': {'key': 'Blorg Commonality'}, 'adjective': {'key': 'Blorg'}, 'capital': 501},
               '9': {'name': {'key': 'Hidden Empire'}}}
    DATA = {
        'player_event': [
            {'id': 91, 'event': 'test.30', 'country': 0, 'scope': {
                'type': 'country', 'id': 0, 'opener_id': 4294967295, 'random': [0, 1],
                'from': {'type': 'ship', 'id': 700, 'from': {'type': 'country', 'id': 9},
                         'saved_event_target': {'type': 'galactic_object', 'id': 78, 'name': 'old_target'}},
                'saved_event_target': [{'type': 'galactic_object', 'id': 77, 'name': 'gateway_system'}]}},
            {'id': 92, 'event': 'test.31', 'country': 0, 'scope': {'type': 'no_such_scope_type', 'id': 12}},
            {'id': 93, 'event': 'test.30', 'country': 0},
            {'id': 94, 'event': 'test.30', 'country': 3, 'scope': {'type': 'country', 'id': 3}},
        ],
        'galactic_object': {'77': {'name': {'key': 'Iswyria'}}, '78': {'name': {'key': 'Sol'}}},
        'ships': {'700': {'name': {'key': 'UNS Tereshkova'}, 'fleet': 40}},
        'fleet': {'40': {'name': {'key': '1st Fleet'}, 'movement_manager': {'coordinate': {'origin': 78}}}},
        'leaders': {'5': {'name': {'full_names': {'key': 'Anna Ruiz'}}, 'country': 0}},
        # country.capital is a colony id, not a planet id (docs/re_notes.md 2026-12-14): planet 500 is another world
        'planets': {'planet': {'12': {'name': {'key': 'Earth'}, 'colony': 500}, '500': {'name': {'key': 'Wrong World'}},
                               '13': {'name': {'key': 'Blorg Prime'}, 'colony': 501}}},
    }

    def _colony_to_planet(self):
        return {str(p['colony']): pid for pid, p in self.DATA['planets']['planet'].items() if p.get('colony')}

    def player_country_id(self):
        return '0'

    def countries(self):
        return self.COUNTRY

    def known_country_ids(self):
        return {'0', '3'}

    def _section(self, key):
        v = self.DATA.get(key)
        return v if isinstance(v, dict) else {}

    def _section_any(self, key):
        return self.DATA.get(key)

    def _system_name(self, sid):
        s = self._section('galactic_object').get(str(sid))
        return localisation.render(s.get('name')) if isinstance(s, dict) else None

    def _leader_name(self, lid):
        ld = self._section('leaders').get(str(lid))
        return localisation.render(ld['name']['full_names']) if isinstance(ld, dict) else None


def _snap_facts():
    return events_db.country_facts(FakeSnap.COUNTRY['0'], None)


P30 = {'player_event_id': 91, 'key': 'test.30', 'n_options': 1, 'option_keys': ['test.30.option.0'], 'shown_options': [0]}
P31 = {'player_event_id': 92, 'key': 'test.31', 'n_options': 1, 'option_keys': ['test.31.option.0'], 'shown_options': [0]}


def test_country_facts_carry_ethics_and_origin():
    f = _snap_facts()
    assert f['ethics'] == frozenset(('ethic_fanatic_egalitarian', 'ethic_xenophile')) and f['origin'] == 'origin_default'
    assert events_db.country_facts({'government': {'authority': 'auth_hive_mind'}})['ethics'] is None


def test_text_commands_are_resolved_in_the_popups_scope(game):
    """Minister 2221.12: list_popups printed "[gateway_system.GetName]" (apoc.1) and "[Owner.GetResearchers]"
    (situation.30) as they stand in the localisation file. The popup's scope is in the save (player_event.scope): saved
    event targets, root, from; names come from there, scripted loc from the game's common/scripted_loc."""
    v = actions_events._popup_view(P30, _snap_facts(), FakeSnap())
    assert v['title'] == 'Signal from Iswyria'
    d = v['desc']
    assert d.startswith('A gateway woke in Iswyria ([gateway_system.GetStarClass]). United Nations of Earth under Anna Ruiz '
                        'sent the UNS Tereshkova of the 1st Fleet; the Human researchers and [FromFrom.GetName] wait near Sol.')
    # a country we have not met is not named; a head that is no target and no link stays; random scripted loc stays;
    # `random = no` takes the first entry that holds; `default` when none holds
    assert d.endswith('[Nobody.GetName] calm [Root.GetCoin] nothing fits')
    assert v['options'][0]['text'] == 'Tell Anna Ruiz.'
    assert v['options'][0]['tooltip'] == ['Sol is marked.']
    # what could not be put into the text is still named: the scope the command talks about
    assert v['scopes'] == {'gateway_system': 'system Iswyria'}
    assert events_db.get('test.30')['options'][0]['tooltip'] == ['[From.Solar_System.GetName] is marked.']   # cache untouched


def test_capital_of_our_country_is_named_through_its_colony(game):
    """Minister 2223 (country.1150, Root = a ship): "[Root.Owner.Capital.GetName]" stayed as written. The capital of our
    own country is named; another country's is not (not something the popup tells us)."""
    ts = events_db.text_scope(FakeSnap(), 91, events_db.get('test.30'), _snap_facts())
    assert ts.text('[From.Owner.Capital.GetName] / [Root.Capital.GetName]') == 'Earth / Earth'
    assert ts.text('[FromFrom.Capital.GetName]') == '[FromFrom.Capital.GetName]'
    ts3 = events_db.TextScope(FakeSnap(), {'type': 'country', 'id': 3}, _snap_facts(), 'country_event')
    assert ts3.text('[This.GetName]: [This.Capital.GetName]') == 'Blorg Commonality: [This.Capital.GetName]'


def test_owner_of_a_situation_popup_is_our_country(game):
    v = actions_events._popup_view(P31, _snap_facts(), FakeSnap())
    assert v['desc'] == 'Our researchers study it on [This.GetName].' and 'scopes' not in v
    hive = events_db.country_facts({'government': {'authority': 'auth_hive_mind', 'origin': 'origin_default'},
                                    'ethos': {'ethics': ['ethic_gestalt_consciousness']}})
    assert actions_events._popup_view(P31, hive, FakeSnap())['desc'].startswith('Our research drones study')
    wild = events_db.country_facts({'government': {'authority': 'auth_hive_mind', 'origin': 'origin_wilderness'},
                                    'ethos': {'ethics': ['ethic_gestalt_consciousness']}})
    assert actions_events._popup_view(P31, wild, FakeSnap())['desc'].startswith('Our research symbionts study')
    # a fact that was not read leaves the command as it is: no guess
    assert '[Owner.GetResearchers]' in actions_events._popup_view(P31, _facts(), FakeSnap())['desc']
    assert '[Owner.GetResearchers]' in actions_events._popup_view(P31, None, FakeSnap())['desc']


def test_text_commands_stay_raw_without_the_popups_scope(game):
    raw = events_db.get('test.30')['desc']
    assert actions_events._popup_view(P30, _snap_facts())['desc'] == raw                       # no snapshot
    for pid in (93, 94, 999):   # a popup without a scope block, another country's popup, one the snapshot predates
        assert actions_events._popup_view({**P30, 'player_event_id': pid}, _snap_facts(), FakeSnap())['desc'] == raw
    assert events_db.popup_scope(FakeSnap(), 91)['saved_event_target'][0]['name'] == 'gateway_system'
    assert events_db.popup_scope(FakeSnap(), 93) == {} and events_db.popup_scope(FakeSnap(), 999) is None
    assert events_db.has_commands('test.30') and events_db.has_commands('test.5') and not events_db.has_commands('test.10')


class _Ctx:
    """A context like the server's: a pinned pass returns its first snapshot until it is dropped."""
    def __init__(self, old, new):
        self.old, self.new, self._pin, self.exports = old, new, None, 0

    def snapshot(self, max_age_s=None):
        if self._pin and self._pin.get('snap') is not None:
            return self._pin['snap']
        if max_age_s == 0:
            self.exports += 1
        s = self.new if self.exports else self.old
        if self._pin is not None:
            self._pin['snap'] = s
        return s

    def pipe(self):
        return self

    def list_popups(self):
        return {'ok': True, 'popups': self.pops}


class _OldSnap(FakeSnap):
    DATA = {**FakeSnap.DATA, 'player_event': None}


def test_list_popups_exports_once_when_the_snapshot_predates_the_popup(game):
    from stellaris_mcp import actions_core
    ctx = _Ctx(_OldSnap(), FakeSnap())
    ctx.pops = [P30]
    r = actions_core.REGISTRY['list_popups'].fn(ctx)
    assert r['popups'][0]['title'] == 'Signal from Iswyria' and ctx.exports == 1
    ctx = _Ctx(FakeSnap(), FakeSnap())      # the snapshot on hand has the popup: nothing is exported
    ctx.pops = [P30]
    assert actions_core.REGISTRY['list_popups'].fn(ctx)['popups'][0]['title'] == 'Signal from Iswyria' and ctx.exports == 0
    ctx = _Ctx(_OldSnap(), FakeSnap())      # no command in the text: nothing is exported
    ctx.pops = [{'player_event_id': 1, 'key': 'test.10', 'n_options': 1, 'option_keys': ['test.10.option.0'], 'shown_options': [0]}]
    actions_core.REGISTRY['list_popups'].fn(ctx)
    assert ctx.exports == 0


def test_watcher_resolves_text_commands_from_the_dump_on_disk(game, monkeypatch):
    import watch_events
    monkeypatch.setattr(watch_events, 'our_snapshot', lambda: FakeSnap())
    e = watch_events.describe(P30)
    assert e['title'] == 'Signal from Iswyria' and e['desc'].startswith('A gateway woke in Iswyria')
    assert e['options'][0]['text'] == 'Tell Anna Ruiz.' and e['options'][0]['tooltip'] == ['Sol is marked.']
    monkeypatch.setattr(watch_events, 'our_snapshot', lambda: None)
    assert watch_events.describe(P30)['title'] == 'Signal from [gateway_system.GetName]'


class _ContactSnap(FakeSnap):
    """first_contacts.contacts as in the save of 2224 (contact 5: owner, country, name = "%ADJ%" of two parts, leader =
    our envoy; the popup's scope is { type=first_contact id=5 from={ the same } })."""
    _ALIAS = {'key': '%ADJ%', 'variables': [{'key': '1', 'value': {'key': 'Lambda', 'variables': [
        {'key': '1', 'value': {'key': 'Aliens'}}]}}]}
    DATA = {**FakeSnap.DATA,
            'first_contacts': {'contacts': {
                '5': {'owner': 0, 'country': 9, 'name': _ALIAS, 'leader': 6},
                '6': {'owner': 3, 'country': 0, 'name': _ALIAS, 'leader': 7},     # their study of us: not ours to read
                '7': {'owner': 0, 'country': 3, 'name': _ALIAS, 'leader': 8},     # a country we have since met
                '8': {'owner': 0, 'country': 9, 'name': _ALIAS, 'leader': 4294967295}}},
            'leaders': {**FakeSnap.DATA['leaders'],
                        '6': {'name': {'full_names': {'key': 'Hask Endek'}}, 'country': 0, 'gender': 'male'},
                        '7': {'name': {'full_names': {'key': 'Their Envoy'}}, 'country': 3, 'gender': 'female'},
                        '8': {'name': {'full_names': {'key': 'Mira Sato'}}, 'country': 0, 'gender': 'female'}}}


def _contact_scope(cid):
    return {'type': 'first_contact', 'id': cid, 'from': {'type': 'first_contact', 'id': cid}}


def test_first_contact_popup_names_our_envoy_and_the_contact(game, monkeypatch):
    """Minister 2224 (first_contact.5010): the popup printed [This.Owner.GetLinguists], [This.ContactCountry.GetName],
    [This.Leader.GetHerHis], [This.Owner.GetEnvoyCap] and [This.Leader.GetName] as written. A first contact of ours
    links to our country, to our envoy and to the contact - which, before we have met, has only the name the First
    Contact panel lists it under."""
    monkeypatch.setattr(config, 'LANGUAGE', 'english')
    raw = ('our [This.Owner.GetResearchers] / [This.ContactCountry.GetName] / [This.Leader.GetHerHis] report / '
           '[This.Leader.GetName] / [This.Leader.GetSheHeCap] / [This.ContactCountry.GetAdj]')
    ts = events_db.TextScope(_ContactSnap(), _contact_scope(5), _snap_facts(), 'first_contact_event')
    assert ts.text(raw) == ('our researchers / Lambda Aliens / his report / Hask Endek / He / '
                            '[This.ContactCountry.GetAdj]')
    assert ts.notes == {'This.ContactCountry': 'first contact Lambda Aliens'}
    met = events_db.TextScope(_ContactSnap(), _contact_scope(7), _snap_facts(), 'first_contact_event')
    assert met.text(raw) == 'our researchers / Blorg Commonality / her report / Mira Sato / She / Blorg'
    # another country's first contact (their study of us) tells us nothing; no envoy assigned = no leader
    assert events_db.TextScope(_ContactSnap(), _contact_scope(6), _snap_facts(), 'first_contact_event').text(raw) == raw
    none = events_db.TextScope(_ContactSnap(), _contact_scope(8), _snap_facts(), 'first_contact_event')
    assert none.text('[This.Leader.GetName] [This.Leader.GetHerHis]') == '[This.Leader.GetName] [This.Leader.GetHerHis]'
    # the words are English: another game language leaves the pronoun as written; so does a gender we have no word for
    monkeypatch.setattr(config, 'LANGUAGE', 'german')
    assert ts.text('[This.Leader.GetHerHis]') == '[This.Leader.GetHerHis]'
    monkeypatch.setattr(config, 'LANGUAGE', 'english')
    ruler = events_db.TextScope(_ContactSnap(), {'type': 'country', 'id': 0}, _snap_facts(), 'country_event')
    assert ruler.text('[This.Ruler.GetName] [This.Ruler.GetHisHer]') == 'Anna Ruiz [This.Ruler.GetHisHer]'   # no gender read


def test_first_contact_popup_names_the_system_of_the_contact(game):
    """Minister 2249 (first contact popups): "[This.System.GetName]" stayed as written. A contact of ours carries
    `location = <system id>` (campaign 9, 2250: location=395); no location, the save's null id or another country's
    contact leave the text alone."""
    class Snap(_ContactSnap):
        DATA = {**_ContactSnap.DATA, 'first_contacts': {'contacts': {
            '5': {'owner': 0, 'country': 9, 'location': '77', 'leader': 6},
            '6': {'owner': 3, 'country': 0, 'location': 77},
            '7': {'owner': 0, 'country': 3, 'location': 4294967295},
            '8': {'owner': 0, 'country': 9}}}}
    raw = 'in [This.System.GetName] / [This.Solar_System.GetName] / [From.System.GetName]'
    ts = events_db.TextScope(Snap(), _contact_scope(5), _snap_facts(), 'first_contact_event')
    assert ts.text(raw) == 'in Iswyria / Iswyria / Iswyria'
    for cid in (6, 7, 8):
        assert events_db.TextScope(Snap(), _contact_scope(cid), _snap_facts(), 'first_contact_event').text(raw) == raw


def test_system_is_another_word_for_the_solar_system_of_our_fleet(game):
    ts = events_db.TextScope(FakeSnap(), {'type': 'ship', 'id': 700}, _snap_facts(), 'ship_event')
    assert ts.text('[This.System.GetName] = [This.Solar_System.GetName]') == 'Sol = Sol'


P43 = {'player_event_id': 95, 'key': 'test.43', 'n_options': 2,
       'option_keys': ['test.43.option.0', 'test.43.option.1'], 'shown_options': [0, 1]}


def _snap43(local=('known_system',), world=()):
    """Popup 95 as first_contact.15 sat in the save of 2227.06: scope = { type=first_contact id from={ type=country
    saved_event_target={ type id name } } }; the save's top-level saved_event_target section = the global targets."""
    targets = [{'type': 'galactic_object', 'id': 77, 'name': n} for n in local]

    class Snap(_ContactSnap):
        DATA = {**_ContactSnap.DATA,
                'player_event': [{'id': 95, 'event': 'test.43', 'country': 0, 'scope': {
                    'type': 'first_contact', 'id': 5, 'from': {'type': 'country', 'id': 0, 'saved_event_target': targets}}}],
                'saved_event_target': [{'type': 'planet', 'id': 12, 'name': n} for n in world]}
    return Snap()


def test_option_with_several_names_shows_the_one_for_our_empire(game):
    """Minister 2227 (first_contact.15): the second option came back with key and text None. Its name is three
    `name = { trigger text }` blocks (xenophile / xenophobe / neither); the window shows the one whose trigger holds."""
    o = events_db.get('test.43')['options'][1]
    assert o['key'] is None and o['text'] is None
    assert [v['text'] for v in o['name_variants']] == ['Fascinating.', 'Worrying.', 'Interesting.']
    assert all(set(v) <= {'key', 'text', 'conditional', 'when'} for v in o['name_variants'])
    import json
    json.dumps(events_db.get('test.43'))
    row = actions_events._popup_view(P43, _snap_facts(), _snap43())['options'][1]      # our country is xenophile
    assert row['text'] == 'Fascinating.' and 'name_variants' not in row
    assert row['tooltip'] == ['We like them.', 'Talks begin.']     # the picked name's own .tooltip key comes first
    phobe = {**_snap_facts(), 'ethics': frozenset(('ethic_xenophobe',))}
    assert actions_events._popup_view(P43, phobe, _snap43())['options'][1]['text'] == 'Worrying.'
    plain = {**_snap_facts(), 'ethics': frozenset(('ethic_militarist',))}
    row = actions_events._popup_view(P43, plain, _snap43())['options'][1]
    assert row['text'] == 'Interesting.' and row['tooltip'] == ['Talks begin.']
    # nothing known about our country: all three are listed with their conditions, none is guessed
    row = actions_events._popup_view(P43)['options'][1]
    assert row['text'] is None and len(row['name_variants']) == 3 and 'is_xenophobe_test' in row['name_variants'][1]['when']
    assert actions_events._popup_view(P43, _snap_facts(), _snap43())['options'][0]['text'] == 'Attack.'
    import watch_events
    watch_events_facts = _snap_facts()
    import pytest as _pt
    mp = _pt.MonkeyPatch()
    try:
        mp.setattr(watch_events, 'our_facts', lambda: watch_events_facts)
        mp.setattr(watch_events, 'our_snapshot', lambda: None)
        assert watch_events.describe(P43)['options'][1]['text'] == 'Fascinating.'
        mp.setattr(watch_events, 'our_facts', lambda: None)
        assert watch_events.describe(P43)['options'][1]['text'] == 'Fascinating. / Worrying. / Interesting.'
    finally:
        mp.undo()


def test_description_variant_is_decided_from_the_popups_saved_targets(game):
    """Minister 2227 (first_contact.15): both descriptions were listed, each behind `exists = event_target:known_planet`
    or its negation. The targets an event saves are in the popup's scope in the save, so the window's choice is known."""
    v = actions_events._popup_view(P43, _snap_facts(), _snap43())
    assert v['desc'] == 'Probes in the Iswyria system.' and 'desc_variants' not in v
    v = actions_events._popup_view(P43, _snap_facts(), _snap43(local=('known_system', 'Known_Planet')))
    assert v['desc'].startswith('Probes at the planet') and 'desc_variants' not in v
    # a target of that name saved globally, not by this popup: not decided here
    v = actions_events._popup_view(P43, _snap_facts(), _snap43(world=('known_planet',)))
    assert v['desc'] is None and len(v['desc_variants']) == 2
    assert v['desc_variants'][1]['text'] == 'Probes in the Iswyria system.'
    # no snapshot with this popup: the scope is unknown, so is the choice
    assert len(actions_events._popup_view(P43, _snap_facts())['desc_variants']) == 2
    assert len(actions_events._popup_view(P43, _snap_facts(), FakeSnap())['desc_variants']) == 2
    f = {**_snap_facts(), 'event_targets': frozenset(('known_system',)), 'global_event_targets': frozenset()}
    trig = events_db.get('test.43')['_desc_triggers']
    assert events_db.trigger_holds(trig[0], f, False) is False and events_db.trigger_holds(trig[1], f, False) is True
    assert events_db.trigger_holds(trig[0], _snap_facts(), False) is None
    import watch_events
    import pytest as _pt
    mp = _pt.MonkeyPatch()
    try:
        mp.setattr(watch_events, 'our_snapshot', lambda: _snap43())
        assert watch_events.describe(P43)['desc'] == 'Probes in the Iswyria system.'
    finally:
        mp.undo()
