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
'''
LOC = '''l_english:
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
'''


@pytest.fixture
def game(tmp_path, monkeypatch):
    (tmp_path / 'common' / 'scripted_triggers').mkdir(parents=True)
    (tmp_path / 'common' / 'scripted_triggers' / '00_test.txt').write_text(SCRIPTED, encoding='utf-8')
    (tmp_path / 'events').mkdir()
    (tmp_path / 'events' / 'test_events.txt').write_text(EVENTS, encoding='utf-8')
    (tmp_path / 'localisation' / 'english').mkdir(parents=True)
    (tmp_path / 'localisation' / 'english' / f'test_l_{config.LANGUAGE}.yml').write_text(LOC, encoding='utf-8-sig')
    monkeypatch.setattr(config, 'GAME_DIR', tmp_path)
    caches = (events_db._index, events_db.get, events_db._scripted_triggers, localisation.table)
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
