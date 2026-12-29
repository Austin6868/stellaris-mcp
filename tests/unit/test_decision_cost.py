"""Decision "Lacking N / M" refusals name their resources (minister 2265.02: "decision_market_nomination blocked
'Lacking 102 / 6'" with no resource names: game text strips the icon tokens). Hand-built game files and snapshot."""
from types import SimpleNamespace

import pytest

from stellaris_mcp import actions_war

DECISIONS = b'''
@local_cost = 40
decision_market_nomination = {
    owned_planets_only = yes
    resources = { category = decisions cost = { energy = 1000 influence = 150 } }
}
decision_var_cost = { resources = { category = decisions cost = { minor_artifacts = @artifact_cost } } }
decision_local_var = { resources = { category = decisions cost = { unity = @local_cost } } }
decision_scaled = { resources = { category = decisions cost = { alloys = 500 mult = value:some_mult } } }
decision_conditional = { resources = { category = decisions cost = { trigger = { always = yes } food = 10 } cost = { trigger = { always = no } food = 20 } } }
decision_no_cost = { allow = { always = yes } }
'''


@pytest.fixture
def game(tmp_path):
    (tmp_path / 'common' / 'decisions').mkdir(parents=True)
    (tmp_path / 'common' / 'scripted_variables').mkdir(parents=True)
    (tmp_path / 'common' / 'decisions' / '02_special_decisions.txt').write_bytes(DECISIONS)
    (tmp_path / 'common' / 'scripted_variables' / 'vars.txt').write_bytes(b'@artifact_cost = 100\n')
    actions_war._decision_costs.cache_clear()
    yield tmp_path
    actions_war._decision_costs.cache_clear()


class Ctx:
    def __init__(self, game_dir, stock, reply):
        self.config = SimpleNamespace(GAME_DIR=game_dir)
        self.s = SimpleNamespace(player_country_id=lambda: 1, empire_summary=lambda cid: {'stockpile': dict(stock)})
        self.reply = reply
        self.requests = []

    def snapshot(self, max_age_s=60):
        return self.s

    def pipe(self):
        ctx = self

        class P:
            def request(self, op, **kw):
                ctx.requests.append((op, kw))
                return ctx.reply
        return P()


def test_costs_read_from_game_files(game):
    c = actions_war._decision_costs(game)
    assert c['decision_market_nomination'] == {'cost': {'energy': 1000.0, 'influence': 150.0}, 'scaled': False}
    assert c['decision_var_cost']['cost'] == {'minor_artifacts': 100.0}
    assert c['decision_local_var']['cost'] == {'unity': 40.0}
    assert c['decision_scaled'] == {'cost': {'alloys': 500.0}, 'scaled': True}
    assert 'decision_conditional' not in c and 'decision_no_cost' not in c


def test_enact_refusal_names_short_resources(game):
    ctx = Ctx(game, {'energy': 898, 'influence': 144, 'minerals': 5000},
              {'game_ok': False, 'output': 'game rejected the decision: Lacking 102 / 6'})
    r = actions_war._enact_decision(ctx, 5, 'decision_market_nomination', dry_run=True)
    assert r['ok'] is False
    assert r['cost'] == {'energy': 1000.0, 'influence': 150.0}
    assert r['short'] == {'energy': 102.0, 'influence': 6.0}
    assert '102 energy' in r['lacking_note'] and '6 influence' in r['lacking_note']


def test_enact_success_and_other_refusal_unchanged(game):
    ok = actions_war._enact_decision(Ctx(game, {}, {'game_ok': True, 'output': ''}), 5, 'decision_market_nomination')
    assert ok == {'ok': True, 'output': '', 'dry_run': False}
    other = actions_war._enact_decision(Ctx(game, {}, {'game_ok': False, 'output': 'not available on this planet'}), 5,
                                        'decision_market_nomination')
    assert 'short' not in other and 'lacking_note' not in other


def test_scaled_and_unknown_costs_say_so(game):
    reply = {'game_ok': False, 'output': 'Lacking 300'}
    r = actions_war._enact_decision(Ctx(game, {'alloys': 200}, reply), 5, 'decision_scaled')
    assert r['short'] == {'alloys': 300.0} and 'scales' in r['lacking_note']
    r = actions_war._enact_decision(Ctx(game, {'food': 0}, reply), 5, 'decision_conditional')
    assert 'short' not in r and 'not readable' in r['lacking_note']
