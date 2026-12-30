"""A diplomatic refusal without the game's own text gets a reason we can derive: one side is a subject, or it is in force already.

Minister report, 2256: a non-aggression pact with the Avarrian came back "(no reason text)" with AI acceptance +50 and all script
conditions met. They are a subject, and an action needs an independent recipient unless its definition opts out.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'mcp_server'))

from stellaris_mcp import actions_war as W  # noqa: E402

NAP, EMBASSY, MIGRATION = 'action_form_non_aggression_pact', 'action_embassy', 'action_form_migration_pact'
RULES = {NAP: (True, True), EMBASSY: (False, False), MIGRATION: (False, False), 'action_form_commercial_pact': (True, True)}
BLANK = 'game rejected the proposal: (no reason text) | AI acceptance 50: Base: -50 Opinion: +100'


class Snap:
    date = '2256.10.02'

    def __init__(self, known=('0', '5', '7', '8'), me=None, rel=None):
        self.known = set(known)
        self.C = {'0': me or {}, '5': {'overlord': '7'}, '7': {'name': {'key': 'Empire', 'literal': 'yes'}, 'subjects': ['5']}, '8': {'overlord': '0'}}
        self.rel = rel or []

    def player_country_id(self):
        return '0'

    def known_country_ids(self):
        return self.known

    def countries(self):
        return self.C

    def _relations(self, pid):
        return self.rel


class Ctx:
    def __init__(self, snap, out=BLANK, ok=False):
        self.s, self.r = snap, {'game_ok': ok, 'output': out}

    def snapshot(self, _age):
        return self.s

    def pipe(self):
        return self

    def request(self, _op, **_kw):
        return dict(self.r)


@pytest.fixture(autouse=True)
def rules(monkeypatch):
    monkeypatch.setattr(W, '_diplo_independence', lambda: RULES)
    monkeypatch.setattr(W, '_diplo_keys', lambda: list(RULES))


def test_subject_of_a_known_empire_is_named():
    r = W._propose_diplomacy(Ctx(Snap()), NAP, 5, dry_run=True)
    assert 'subject of Empire (7)' in r['likely_reason'] and r['ai_acceptance']['value'] == 50


def test_an_overlord_we_have_not_met_is_not_named():
    why = W._propose_diplomacy(Ctx(Snap(known=('0', '5'))), NAP, 5, dry_run=True)['likely_reason']
    assert 'subject' in why and '7' not in why


def test_our_own_subject_and_our_own_overlord():
    assert 'our subject' in W._propose_diplomacy(Ctx(Snap()), NAP, 8, dry_run=True)['likely_reason']
    assert 'we are a subject' in W._propose_diplomacy(Ctx(Snap(me={'overlord': '7'})), NAP, 7, dry_run=True)['likely_reason']


def test_already_in_force():
    s = Snap(rel=[{'country': '7', 'embassy': 'yes'}])
    assert 'already' in W._propose_diplomacy(Ctx(s), EMBASSY, 7, dry_run=True)['likely_reason']


def test_unknown_stays_unknown_and_game_text_is_left_alone():
    assert 'likely_reason' not in W._propose_diplomacy(Ctx(Snap()), MIGRATION, 5, dry_run=True)  # subjects may sign this one
    assert 'likely_reason' not in W._propose_diplomacy(Ctx(Snap()), NAP, 7, dry_run=True)
    assert 'likely_reason' not in W._propose_diplomacy(Ctx(Snap(), out='game rejected the proposal: At war'), NAP, 5, dry_run=True)
    assert 'likely_reason' not in W._propose_diplomacy(Ctx(Snap(), out='posted', ok=True), NAP, 5)


GUARANTEE = 'action_guarantee_independence'


@pytest.mark.parametrize('action', [NAP, GUARANTEE])
def test_federation_membership_blocks_pact_and_guarantee(action):
    """Minister report, 2309.11: both refused by the Zum without a text while we are in a federation (federation id 0)."""
    why = W._propose_diplomacy(Ctx(Snap(me={'federation': '0'})), action, 7, dry_run=True)['likely_reason']
    assert why.startswith('we are in a federation')
    s = Snap()
    s.C['7']['federation'] = '3'
    assert W._propose_diplomacy(Ctx(s), action, 7, dry_run=True)['likely_reason'].startswith('they are in a federation')


def test_a_game_text_does_not_hide_the_federation_block():
    embassy_first = Ctx(Snap(me={'federation': '0'}), out='game rejected the proposal: Requires an embassy')
    r = W._propose_diplomacy(embassy_first, NAP, 7, dry_run=True)
    assert 'we are in a federation' in r['also_blocked_by'] and 'likely_reason' not in r
    rows = {x['action']: x for x in W._list_diplomatic_options(embassy_first, 7)['cannot']}
    assert 'also_blocked_by' in rows[NAP] and 'also_blocked_by' not in rows[MIGRATION]
    assert 'also_blocked_by' not in W._propose_diplomacy(Ctx(Snap(me={'federation': '0'}), out='posted', ok=True), NAP, 7)


def test_the_options_list_carries_it_too():
    rows = {x['action']: x for x in W._list_diplomatic_options(Ctx(Snap()), 5)['cannot']}
    assert 'subject' in rows[NAP]['likely_reason'] and 'likely_reason' not in rows[MIGRATION]


def test_independence_defaults_to_required(tmp_path, monkeypatch):
    monkeypatch.undo()
    from stellaris_mcp import config
    d = tmp_path / 'common' / 'diplomatic_actions'
    d.mkdir(parents=True)
    (d / '00.txt').write_text('action_a = { icon = "x" }\naction_b = { requires_recipient_independence = no }\n', encoding='utf-8')
    monkeypatch.setattr(config, 'GAME_DIR', tmp_path)
    assert W._diplo_independence() == {'action_a': (True, True), 'action_b': (True, False)}
