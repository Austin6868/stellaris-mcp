"""propose_subjugation: the subject agreement of the diplomacy screen, always us over them (minister 2301.01)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'mcp_server'))

from stellaris_mcp import actions_war as W  # noqa: E402

REFUSED = '[preset preset_vassal] game rejected the proposal: They are at war | AI acceptance -80: Base: -50 Opinion: -30'


class Snap:
    date = '2301.01.04'

    def __init__(self, me=None):
        self.C = {'0': me or {}, '5': {}}

    def player_country_id(self):
        return '0'

    def known_country_ids(self):
        return {'0', '5'}

    def countries(self):
        return self.C

    def _relations(self, pid):
        return []


class Ctx:
    def __init__(self, out=REFUSED, ok=False, snap=None):
        self.s, self.r, self.sent = snap or Snap(), {'game_ok': ok, 'output': out}, []

    def snapshot(self, _age):
        return self.s

    def pipe(self):
        return self

    def request(self, op, **kw):
        self.sent.append((op, kw))
        if op == 'subject_presets':
            return {'game_ok': True, 'output': 'preset_vassal,preset_tributary'}
        return dict(self.r)


@pytest.fixture(autouse=True)
def files(monkeypatch):
    monkeypatch.setattr(W, '_diplo_independence', lambda: {'action_demand_subjugation': (True, False)})
    monkeypatch.setattr(W, '_diplo_keys', lambda: [])
    monkeypatch.setattr(W, '_agreement_presets', lambda: {'preset_vassal': {'subject_integration': 'subject_can_not_be_integrated'}})


def test_dry_run_gives_the_refusal_the_acceptance_and_the_terms():
    ctx = Ctx()
    r = W._propose_subjugation(ctx, 5, dry_run=True)
    assert not r['ok'] and r['output'] == 'game rejected the proposal: They are at war' and r['preset'] == 'preset_vassal'
    assert r['ai_acceptance']['value'] == -80 and r['ai_acceptance']['breakdown']['Opinion'] == -30
    assert r['offered_presets'] == ['preset_vassal', 'preset_tributary'] and r['terms']
    assert ('subjugate', {'target_country': 5, 'preset': '', 'dry_run': True}) in ctx.sent
    assert 'unconfirmed_hint' not in r


def test_a_sent_proposal_is_not_reported_as_a_subject():
    r = W._propose_subjugation(Ctx('[preset preset_vassal] proposal sent to country 5 (the other side decides)', True), 5)
    assert r['ok'] and 'only if they accept' in r['unconfirmed_hint']


def test_blank_refusal_names_our_own_overlord():
    r = W._propose_subjugation(Ctx('[preset preset_vassal] game rejected the proposal: (no reason text)', snap=Snap({'overlord': '5'})), 5, dry_run=True)
    assert 'we are a subject' in r['likely_reason']


def test_an_unknown_country_is_refused_before_anything_is_sent():
    ctx = Ctx()
    with pytest.raises(ValueError):
        W._propose_subjugation(ctx, 9)
    assert ctx.sent == []


def test_the_options_list_always_shows_it():
    no = W._list_diplomatic_options(Ctx(), 5)['cannot']
    assert [(x['action'], x['why_not']) for x in no] == [('propose_subjugation', 'They are at war')]
    ok = W._list_diplomatic_options(Ctx('[preset preset_vassal] game accepts sending this proposal to country 5', True), 5)['can_propose_now']
    assert [x['action'] for x in ok] == ['propose_subjugation']


@pytest.mark.parametrize('key', ['action_demand_subjugation', 'action_ask_to_become_subjugated'])
def test_propose_diplomacy_never_sends_either_direction(key):
    ctx = Ctx()
    with pytest.raises(ValueError, match='propose_subjugation'):
        W._propose_diplomacy(ctx, key, 5)
    assert ctx.sent == []


def test_preset_terms_are_read_from_the_files(tmp_path, monkeypatch):
    monkeypatch.undo()
    from stellaris_mcp import config
    d = tmp_path / 'common' / 'agreement_presets'
    d.mkdir(parents=True)
    (d / '00.txt').write_text('preset_a = { term_data = { discrete_terms = { { key = t1 value = v1 } { key = t2 value = v2 } } '
                              'resource_terms = { { key = resource_subsidies_basic value = 0.3 } } } }\n', encoding='utf-8')
    monkeypatch.setattr(config, 'GAME_DIR', tmp_path)
    assert W._agreement_presets() == {'preset_a': {'t1': 'v1', 't2': 'v2', 'resource_subsidies_basic': '0.3'}}


def _refused(reason, parts='Base: -50'):
    return f'[preset preset_vassal] game rejected the proposal: {reason} | AI acceptance 55: {parts}'


def test_the_missing_resource_is_named():
    r = W._propose_subjugation(Ctx(_refused('Lacking |1 72 Requires Excellent Relations OR 50 Trust')), 5, dry_run=True)
    assert r['output'] == 'game rejected the proposal: Lacking 72 influence Requires Excellent Relations OR 50 Trust'
    assert W._propose_subjugation(Ctx(_refused('Lacking |1 72')), 5, dry_run=True)['output'].endswith('Lacking 72 influence')


def test_two_missing_amounts_stay_as_the_game_wrote_them():
    r = W._propose_subjugation(Ctx(_refused('Lacking |1 72 |1 30')), 5, dry_run=True)
    assert r['output'].endswith('Lacking |1 72 |1 30')


def test_a_decimal_value_does_not_leak_into_the_next_key():
    parts = 'Base: -50 Neutral attitude: -10.0 Has an Imperialist Faction: -20 Terms: +7.5 Lack of Trust: -100'
    r = W._propose_subjugation(Ctx(_refused('They are at war', parts)), 5, dry_run=True)
    assert r['ai_acceptance']['breakdown'] == {'Base': -50, 'Neutral attitude': -10, 'Has an Imperialist Faction': -20,
                                               'Terms': 7.5, 'Lack of Trust': -100}
