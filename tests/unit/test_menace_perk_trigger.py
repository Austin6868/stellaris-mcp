"""`has_menace_perk` (inside the scripted trigger is_homicidal / values_others) used to leave first-contact options
undecided: minister 2237, `action.1` option 0 -> refused_by_tool. A country block without any `menp_` id has no menace
perk; one that carries the id has it; no country block -> undecided."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import config, events_db  # noqa: E402

EVENTS = '''
namespace = mp
country_event = {
	id = mp.1
	title = mp.1.name
	desc = mp.1.desc
	option = {
		name = mp.1.a
		trigger = {
			OR = { is_homicidal_mp = no AND = { has_valid_civic = civic_machine_terminator } }
			NOT = { has_valid_civic = civic_inwards_perfection }
		}
	}
	option = { name = mp.1.b trigger = { values_others_mp = yes } }
}
'''
SCRIPTED = '''
is_homicidal_mp = { OR = { has_valid_civic = civic_fanatic_purifiers has_menace_perk = menp_behemoth_ever_hungry } }
values_others_mp = { AND = { OR = { is_xenophile_mp = yes has_animal_handler_job = yes } NOT = { has_menace_perk = menp_behemoth_ever_hungry } } }
is_xenophile_mp = { OR = { has_ethic = ethic_xenophile has_ethic = ethic_fanatic_xenophile } }
'''


@pytest.fixture
def game(tmp_path, monkeypatch):
    (tmp_path / 'common' / 'scripted_triggers').mkdir(parents=True)
    (tmp_path / 'common' / 'scripted_triggers' / '00_mp.txt').write_text(SCRIPTED, encoding='utf-8')
    (tmp_path / 'common' / 'ascension_perks').mkdir()
    (tmp_path / 'common' / 'ascension_perks' / '00_ap.txt').write_text(
        'ap_plain = { on_enabled = { custom_tooltip = "x" } }\n'
        'ap_crisis = { on_enabled = { activate_crisis_progression = nemesis_path } }\n', encoding='utf-8')
    (tmp_path / 'events').mkdir()
    (tmp_path / 'events' / 'mp_events.txt').write_text(EVENTS, encoding='utf-8')
    (tmp_path / 'localisation' / 'english').mkdir(parents=True)
    monkeypatch.setattr(config, 'GAME_DIR', tmp_path)
    caches = (events_db._index, events_db.get, events_db._scripted_triggers, events_db._crisis_path_perks)
    for c in caches:
        c.cache_clear()
    yield
    for c in caches:
        c.cache_clear()


def _country(*ethics, extra=None):
    c = {'government': {'authority': 'auth_democratic', 'civics': {'_values': ['civic_x']}},
         'ethos': {'ethics': {'_values': list(ethics)}}, 'flags': {}}
    c.update(extra or {})
    return c


def test_no_menace_perk_in_the_country_block_decides_is_homicidal(game):
    d = events_db.get('mp.1')
    facts = events_db.country_facts(_country('ethic_xenophile'))
    assert events_db.option_state(d, 0, facts)['shown'] is True
    assert events_db.option_state(d, 1, facts)['shown'] is True       # values_others: xenophile and no perk


def test_a_saved_menace_perk_is_seen(game):
    d = events_db.get('mp.1')
    facts = events_db.country_facts(_country('ethic_xenophile', extra={'menace': {'perks': {'_values': ['menp_behemoth_ever_hungry']}}}))
    assert events_db.option_state(d, 0, facts)['shown'] is False
    assert events_db.option_state(d, 1, facts)['shown'] is False


def test_unknown_country_block_stays_undecided(game):
    d = events_db.get('mp.1')
    assert events_db.option_state(d, 0, events_db.country_facts(None))['shown'] is None


def test_values_others_stays_undecided_without_xenophile_when_a_job_leaf_is_unknown(game):
    d = events_db.get('mp.1')
    facts = events_db.country_facts(_country('ethic_materialist'))
    assert events_db.option_state(d, 1, facts)['shown'] is None       # has_animal_handler_job is not read here


def test_a_crisis_path_perk_without_a_saved_perk_id_is_unknown_not_absent(game):
    """How a save stores a menace perk was never observed: once a crisis path is open, "no menp_ id found" proves nothing."""
    assert events_db._crisis_path_perks() == frozenset({'ap_crisis'})
    d = events_db.get('mp.1')
    plain = events_db.country_facts(_country('ethic_xenophile', extra={'ascension_perks': {'_values': ['ap_plain']}}))
    assert plain['menace_perks'] == frozenset() and events_db.option_state(d, 0, plain)['shown'] is True
    crisis = events_db.country_facts(_country('ethic_xenophile', extra={'ascension_perks': {'_values': ['ap_plain', 'ap_crisis']}}))
    assert crisis['menace_perks'] is None and events_db.option_state(d, 0, crisis)['shown'] is None
