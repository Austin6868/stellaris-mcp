"""propose_diplomacy action_make_rival came back confirmed:false although the rivalry stood (minister 2302.09.08): the relation
fact left rivalries out, and list_diplomatic_standing looked for `rivalry`, a key the save does not have (it is `is_rival`)."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import actions_core, actions_diplomacy, gamestate  # noqa: E402

# Every yes-valued key of a `relation` entry in the newest saves of six campaigns (4805 entries, 2026-12-30)
KEYS_IN_SAVES = {'contact', 'communications', 'closed_borders', 'embassy', 'hostile', 'borders', 'migration_access', 'commercial_pact',
                 'research_agreement', 'neutral', 'alliance', 'subject', 'is_rival', 'non_aggression_pledge', 'defensive_pact',
                 'friendly', 'guarantee', 'secret_fealty', 'acquainted_with'}
MET = {'country': '7', 'contact': 'yes', 'embassy': 'yes'}
RIVAL = dict(MET, is_rival='yes', rival_date='2312.09.08')


def _snap(rel):
    countries = {'0': {'relations_manager': {'relation': [rel]}}, '7': {'type': 'default', 'name': 'Fellnoll'}}
    return SimpleNamespace(date='2302.09.08', player_country_id=lambda: 0, known_country_ids=lambda: {'0', '7'},
                           country=lambda cid=None: (str(cid or 0), countries[str(cid or 0)]), _section=lambda k: {},
                           _relations=lambda cid: countries[str(cid)].get('relations_manager', {}).get('relation', []))


def _pacts(rel):
    return actions_core._facts(_snap(rel), actions_core._FACT_GROUPS_BY_ACTION['propose_diplomacy'])


@pytest.mark.parametrize('before,after', [(MET, RIVAL), (RIVAL, MET)])
def test_making_and_ending_a_rivalry_is_a_change(before, after):
    assert actions_core._diff_facts(_pacts(before), _pacts(after))


def test_relations_turning_hostile_on_their_own_confirm_nothing():
    assert not actions_core._diff_facts(_pacts(MET), _pacts(dict(MET, hostile='yes')))


def test_standing_shows_our_rivalry_and_its_lock(monkeypatch):
    monkeypatch.setattr(actions_diplomacy, 'fealty_to_us', lambda s: [])
    fn = getattr(actions_diplomacy._list_diplomatic_standing, '__wrapped__', actions_diplomacy._list_diplomatic_standing)
    row = fn(SimpleNamespace(snapshot=lambda age: _snap(RIVAL)))['countries'][0]
    assert row['pacts_and_flags'] == ['embassy', 'is_rival'] and row['our_rivalry_locked_until'] == '2312.09.08'
    assert 'our_rivalry_locked_until' not in fn(SimpleNamespace(snapshot=lambda age: _snap(MET)))['countries'][0]


def test_relation_flags_are_real_save_keys():
    assert set(gamestate.RELATION_FLAGS) <= KEYS_IN_SAVES
