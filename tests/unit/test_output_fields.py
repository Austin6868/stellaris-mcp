"""`fields` and `where` work on every action: shorter answers without cutting the text at a length (which hid facts)."""
import json

import pytest

from stellaris_mcp import actions_core

DATA = {'snapshot_date': '2289.01.01', 'note': 'long text', 'fleets': [
    {'fleet_id': '1', 'name': 'A', 'order': None, 'order_target': {'planet_id': 7, 'system': 'Sol'}},
    {'fleet_id': '22', 'name': 'B', 'order': 'move'}], 'owned_system_ids': ['1', '2'], 'empty': []}


@pytest.fixture
def probe():
    ran = []

    @actions_core.action('zz_read_probe', 'read', params={})
    def _r(ctx, a=1):
        ran.append(a)
        return json.loads(json.dumps(DATA))

    @actions_core.action('zz_write_probe', '【会改动游戏】x', params={}, skip_verify_if=lambda ctx, **k: True)
    def _w(ctx, a=1):
        ran.append(a)
        return {'ok': True, 'output': 'done', 'confirmed': False, 'over_cap_warning': 'w', 'error': 'e', 'now': {'trades': [1]}, 'x': 2}
    yield ran
    for n in ('zz_read_probe', 'zz_write_probe'):
        actions_core.REGISTRY.pop(n, None)


def run(name, **kw):
    return actions_core.REGISTRY[name].fn(object(), **kw)


def test_fields_keep_only_the_named_keys(probe):
    out = run('zz_read_probe', fields=['fleet_id', 'order'])
    assert out == {'snapshot_date': '2289.01.01', 'fleets': [{'fleet_id': '1', 'order': None}, {'fleet_id': '22', 'order': 'move'}]}
    assert run('zz_read_probe', fields='fleet_id, order') == out
    assert probe == [1, 1]


def test_fields_reach_nested_and_whole_values(probe):
    assert run('zz_read_probe', fields='order_target.system')['fleets'] == [{'order_target': {'system': 'Sol'}}]
    assert run('zz_read_probe', fields='order_target')['fleets'] == [{'order_target': {'planet_id': 7, 'system': 'Sol'}}]
    assert run('zz_read_probe', fields='owned_system_ids')['owned_system_ids'] == ['1', '2']


def test_a_field_that_is_nowhere_is_reported_with_the_real_ones(probe):
    out = run('zz_read_probe', fields='fleet_id,colour')
    assert out['fields_not_found'] == ['colour'] and 'order_target' in out['fields_available']


def test_an_empty_list_stays_visible_and_is_no_error():
    out = actions_core.shape_output({'popups': []}, ['title'], None)
    assert out == {'popups': []}
    assert actions_core.shape_output(DATA, ['empty'], None)['empty'] == []


def test_where_keeps_the_matching_rows_and_counts_them(probe):
    out = run('zz_read_probe', where={'fleet_id': 22}, fields='name')
    assert out == {'snapshot_date': '2289.01.01', 'fleets': [{'name': 'B'}], 'where_matched': {'fleets': '1 of 2'}}
    assert len(run('zz_read_probe', where={'fleet_id': [1, '22']})['fleets']) == 2
    assert run('zz_read_probe', where={'fleet_id': 5})['where_matched'] == {'fleets': '0 of 2'}
    assert run('zz_read_probe', where={'order': None})['where_matched'] == {'fleets': '1 of 2'}


def test_where_on_a_key_no_row_has_is_an_error_not_an_empty_answer(probe):
    with pytest.raises(ValueError) as e:
        run('zz_read_probe', where={'colony_id': 5})
    assert 'colony_id' in str(e.value) and 'fleet_id' in str(e.value)


def test_where_works_on_tables_keyed_by_id():
    d = {'planets': {'3': {'planet_id': 3, 'pops': 1}, '4': {'planet_id': 4, 'pops': 2}}}
    out = actions_core.shape_output(d, None, {'planet_id': 4})
    assert out['planets'] == {'4': {'planet_id': 4, 'pops': 2}}


def test_a_write_never_hides_its_outcome(probe):
    out = run('zz_write_probe', fields='x')
    assert out == {'ok': True, 'output': 'done', 'confirmed': False, 'over_cap_warning': 'w', 'error': 'e', 'x': 2}


def test_bad_values_are_refused_before_the_action_runs(probe):
    for name, kw in (('zz_write_probe', {'where': {'x': 1}}), ('zz_write_probe', {'fields': 5}), ('zz_read_probe', {'fields': []}),
                     ('zz_read_probe', {'where': 'x'})):
        with pytest.raises(ValueError):
            run(name, **kw)
    assert not probe


def test_without_them_nothing_changes(probe):
    assert run('zz_read_probe') == DATA


def test_no_action_uses_the_reserved_names():
    from stellaris_mcp import actions_registry
    assert not [n for n, a in actions_registry.REGISTRY.items() if {'fields', 'where'} & set(a.params)]


def test_action_index_lists_names_or_searches():
    from stellaris_mcp import actions_registry
    f = actions_registry.REGISTRY['list_actions'].fn
    short = f(object())
    assert 'fleet_orders' in short['names'] and len(json.dumps(short)) < 8000
    hit = f(object(), search='monthly trade')
    assert 'set_monthly_trade' in [a['name'] for a in hit['actions']] and len(hit['actions']) < 30
    assert hit['actions'][0]['params']
    assert 'nothing' in f(object(), search='zzqx')['note']


def test_caller_script_prints_one_row_per_line():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / '.claude/skills/stellaris-minister/scripts'))
    import mcpcall
    text = mcpcall.compact(json.dumps(DATA, indent=2))
    assert json.loads(text) == DATA
    assert '\n{"fleet_id":"22","name":"B","order":"move"}' in text and len(text.splitlines()) < 12
    assert mcpcall.compact('Error: no JSON') == 'Error: no JSON'
    assert mcpcall.parse(['-c', 'run_action', '{"name":"x"}']) == ([('run_action', {'name': 'x'})], True)
    assert mcpcall.parse(['pause']) == ([('pause', {})], False)
