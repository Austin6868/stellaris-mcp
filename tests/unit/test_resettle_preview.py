"""resettle_pops {dry_run} raised "policy does not allow" and told the caller nothing else (2026-12-18, minister: no way
to see what a move would cost or what changing the policy means before committing to a 10-year policy change). A dry
run now returns a preview built from the game's definition files; a real call is still refused."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'mcp_server'))

from stellaris_mcp import actions_planets as ap  # noqa: E402
from stellaris_mcp import actions_registry  # noqa: E402

BLOCKS = [{'amounts': {'energy': 100.0}, 'unless_civics': None, 'conditional': False},
          {'amounts': {'unity': 10.0}, 'unless_civics': ['civic_corvee_system'], 'conditional': False}]
GAME_SAYS = 'Has Policy Resettlement Allowed'


def test_cost_blocks_come_from_the_category_definition(tmp_path, monkeypatch):
    from stellaris_mcp import config
    c = tmp_path / 'common'
    (c / 'pop_categories').mkdir(parents=True)
    (c / 'inline_scripts' / 'pop_categories').mkdir(parents=True)
    (c / 'scripted_variables').mkdir()
    (c / 'scripted_variables' / 'v.txt').write_text('@resettlement_energy = 100\n@resettlement_unity = 10\n', 'utf-8')
    (c / 'inline_scripts' / 'pop_categories' / 'resettlement_costs.txt').write_text(
        'resettlement_cost = { energy = @resettlement_energy }\n'
        'resettlement_cost = { trigger = { owner = { NOR = { has_valid_civic = civic_corvee_system '
        'has_valid_civic = civic_hive_subsumed_will } } } unity = @resettlement_unity }\n', 'utf-8')
    (c / 'pop_categories' / 'a.txt').write_text(
        'worker = { inline_script = "pop_categories/resettlement_costs" inline_script = "pop_categories/other" }\n'
        'tourist = { resettlement_cost = { energy = 100 unity = 25 } }\n'
        'odd = { resettlement_cost = { trigger = { is_enslaved = yes } energy = 40 } }\n', 'utf-8')
    monkeypatch.setattr(config, 'GAME_DIR', tmp_path)
    monkeypatch.setattr(ap, '_RESETTLE_BLOCKS', {})
    monkeypatch.setattr(ap.actions_fleets, '_SVARS', {})
    w = ap._resettle_cost_blocks('worker')
    assert w[0] == {'amounts': {'energy': 100.0}, 'unless_civics': None, 'conditional': False}
    assert w[1] == {'amounts': {'unity': 10.0}, 'unless_civics': ['civic_corvee_system', 'civic_hive_subsumed_will'], 'conditional': False}
    assert ap._resettle_cost_blocks('tourist') == [{'amounts': {'energy': 100.0, 'unity': 25.0}, 'unless_civics': None, 'conditional': False}]
    assert ap._resettle_cost_blocks('odd')[0]['conditional'] is True  # a trigger we cannot decide stays conditional
    assert ap._resettle_cost_blocks('nobody') is None


def test_preview_scales_with_the_part_that_moves():
    p = ap._resettle_preview(size=250, blocks=BLOCKS, civics=[], source_pops=900, target_free_housing=300)
    assert p['moves'] == 100 and p['base_cost'] == {'energy': 100.0, 'unity': 10.0}
    p = ap._resettle_preview(size=40, blocks=BLOCKS, civics=[], source_pops=900, target_free_housing=300)
    assert p['moves'] == 40 and p['base_cost'] == {'energy': 40.0, 'unity': 4.0}
    assert 'housing_short_by' not in p


def test_preview_honours_the_exempt_civics_and_unknown_civics():
    p = ap._resettle_preview(size=100, blocks=BLOCKS, civics=['civic_corvee_system'], source_pops=900, target_free_housing=300)
    assert p['base_cost'] == {'energy': 100.0}
    p = ap._resettle_preview(size=100, blocks=BLOCKS, civics=None, source_pops=900, target_free_housing=300)
    assert p['base_cost'] == {'energy': 100.0} and p['conditional_cost'] == [{'unity': 10.0}]


def test_preview_flags_the_last_pops_of_a_colony_and_short_housing():
    p = ap._resettle_preview(size=60, blocks=BLOCKS, civics=[], source_pops=60, target_free_housing=25)
    assert p['empties_source_colony'] is True and p['base_cost']['influence'] == ap._RESETTLE_LAST_POP_INFLUENCE
    assert p['housing_short_by'] == 35
    assert ap._resettle_preview(size=60, blocks=None, civics=[], source_pops=500, target_free_housing=None)['base_cost'] is None


class _Snap:
    date = '2237.09.03'

    def __init__(self, flags):
        self._flags = flags

    def _section(self, name):
        return {'pop_groups': {'7': {'key': {'species': 1, 'category': 'worker'}, 'planet': '11', 'size': 250}},
                'colony': {'11': {'pop_groups': [7]}, '12': {'free_housing': 300}}}.get(name)

    def country(self, _):
        return 0, {'policy_flags': self._flags, 'government': {'civics': ['civic_idealistic_foundation']}}


class _Pipe:
    def __init__(self):
        self.calls = []

    def request(self, op, **kw):
        self.calls.append((op, kw))
        if op == 'resettle':
            return {'game_ok': False, 'output': GAME_SAYS}
        return {'game_ok': True, 'output': 'ok'}


class _Ctx:
    def __init__(self, flags):
        self._s, self._p = _Snap(flags), _Pipe()

    def snapshot(self, *_a, **_k):
        return self._s

    def pipe(self):
        return self._p


@pytest.fixture
def patched(monkeypatch):
    monkeypatch.setattr(ap.actions_automation, '_our_colonies', lambda s: [(3, {}, '11'), (5, {}, '12')])
    monkeypatch.setattr(ap, '_resettle_cost_blocks', lambda cat: BLOCKS)
    return actions_registry.REGISTRY['resettle_pops'].fn


def test_dry_run_under_the_forbidding_policy_returns_a_preview(patched):
    ctx = _Ctx(['resettlement_not_allowed'])
    r = patched(ctx, 7, 5, dry_run=True)
    assert r['ok'] is False and r['dry_run'] is True and r['blocked_by'] == 'policy'
    assert r['output'] == GAME_SAYS
    assert r['preview']['moves'] == 100 and r['preview']['base_cost'] == {'energy': 100.0, 'unity': 10.0}
    assert r['policy']['set_policy'] == {'policy': 'resettlement', 'option': 'resettlement_allowed'}
    assert r['policy']['game_accepts_change_now'] is True
    ops = [(op, kw.get('dry_run')) for op, kw in ctx._p.calls]
    assert ops == [('resettle', True), ('set_policy', True)]  # nothing but validations reached the game


def test_real_call_under_the_forbidding_policy_is_still_refused(patched):
    ctx = _Ctx(['resettlement_not_allowed'])
    with pytest.raises(ValueError, match='dry_run'):
        patched(ctx, 7, 5)
    assert not [op for op, _ in ctx._p.calls if op in ('resettle', 'set_policy')]  # refused before the game is asked


def test_dry_run_with_the_policy_allowed_carries_the_preview_too(patched):
    ctx = _Ctx(['resettlement_allowed'])
    r = patched(ctx, 7, 5, dry_run=True)
    assert 'blocked_by' not in r and r['preview']['moves'] == 100
    assert [op for op, _ in ctx._p.calls] == ['resettle']
