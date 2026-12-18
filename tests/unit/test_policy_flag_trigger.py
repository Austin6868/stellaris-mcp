"""`has_policy_flag` left first-contact options undecided (minister 2249: "refused: the event script does not decide whether
the window shows it (trigger: owner = { has_policy_flag = first_contact_attack_allowed })"). The country block lists the
flags of its policies as `policy_flags = { "diplo_stance_expansionist" "unrestricted_wars" ... }` (campaign 9, 2250): a
flag in the list holds, one that is not does not, a country block without the list leaves the trigger undecided."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import config, events_db  # noqa: E402

EVENTS = '''
namespace = pf
first_contact_event = {
	id = pf.1
	title = pf.1.name
	desc = pf.1.desc
	option = { name = pf.1.a trigger = { owner = { has_policy_flag = first_contact_attack_allowed } } }
	option = { name = pf.1.b trigger = { owner = { NOT = { has_policy_flag = first_contact_attack_allowed } } } }
}
'''


@pytest.fixture
def game(tmp_path, monkeypatch):
    (tmp_path / 'common' / 'scripted_triggers').mkdir(parents=True)
    (tmp_path / 'events').mkdir()
    (tmp_path / 'events' / 'pf_events.txt').write_text(EVENTS, encoding='utf-8')
    (tmp_path / 'localisation' / 'english').mkdir(parents=True)
    monkeypatch.setattr(config, 'GAME_DIR', tmp_path)
    caches = (events_db._index, events_db.get, events_db._scripted_triggers)
    for c in caches:
        c.cache_clear()
    yield
    for c in caches:
        c.cache_clear()


def _country(policy_flags):
    c = {'government': {'authority': 'auth_democratic'}, 'flags': {}}
    if policy_flags is not None:
        c['policy_flags'] = policy_flags
    return c


@pytest.mark.parametrize('saved', [['first_contact_attack_allowed', 'unrestricted_wars'],
                                   {'_values': ['first_contact_attack_allowed']}, 'first_contact_attack_allowed'])
def test_a_listed_policy_flag_holds(game, saved):
    facts = events_db.country_facts(_country(saved))
    assert 'first_contact_attack_allowed' in facts['policy_flags']
    d = events_db.get('pf.1')
    assert events_db.option_state(d, 0, facts)['shown'] is True
    assert events_db.option_state(d, 1, facts)['shown'] is False


def test_a_flag_that_is_not_listed_does_not_hold(game):
    facts = events_db.country_facts(_country(['first_contact_proactive', 'unrestricted_wars']))
    d = events_db.get('pf.1')
    assert events_db.option_state(d, 0, facts)['shown'] is False
    assert events_db.option_state(d, 1, facts)['shown'] is True


def test_no_policy_list_in_the_country_block_stays_undecided(game):
    facts = events_db.country_facts(_country(None))
    assert facts['policy_flags'] is None
    assert events_db.option_state(events_db.get('pf.1'), 0, facts)['shown'] is None
