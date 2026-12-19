"""A wrong action or parameter name answers with the right one (minister transcripts, 2026-12-18: ~150 failed calls in a
day, most of them guesses of the same few names), and the hints themselves only name things that exist."""
import re
from pathlib import Path

import pytest

from stellaris_mcp import actions_core, actions_registry

ROOT = Path(__file__).resolve().parents[2]


def _tools():
    src = (ROOT / 'mcp_server' / 'stellaris_mcp' / 'server.py').read_text(encoding='utf-8')
    return set(re.findall(r'@mcp\.tool\([^)]*\)\n(?:@_guard\n)?def (\w+)', src))


def _err(name, **kw):
    with pytest.raises(ValueError) as e:
        actions_registry.REGISTRY[name].fn(object(), **kw)
    return str(e.value)


@pytest.mark.parametrize('wrong,right', [
    ('list_proposals', 'list_diplomatic_proposals'), ('list_traditions', 'get_traditions'),
    ('list_build_queue', 'planet_queue'), ('list_build_queues', 'shipyard_queue'), ('list_ship_designs', 'list_ship_options'),
    ('list_designs', 'ship_design_details'), ('list_starbases', 'list_starbase_options'), ('list_colonies', 'list_planets'),
    ('diplomacy_view', 'list_diplo_windows'), ('diplomacy_options', 'list_diplomatic_options'),
    ('list_diplo_options', 'list_diplomatic_options'), ('list_countries_diplo', 'get_diplomacy'),
    ('list_constructors', 'list_fleets_live'), ('watchlist_list', 'watchlist_check'), ('list_planet_jobs', 'growth_levers'),
    ('list_archaeological_sites', 'list_dig_sites'), ('list_actions_search', 'list_actions'),
    ('list_anomaly', 'list_anomalies'), ('set_edicts', 'set_edict')])
def test_a_guessed_action_name_gets_the_real_one(wrong, right):
    assert re.search(rf'\b{right}\b', actions_core.suggest_action(wrong))


def test_a_fixed_tool_called_as_an_action_says_so():
    msg = actions_core.suggest_action('get_planet')
    assert 'get_planet' in msg and 'tool of its own' in msg


def test_nonsense_gets_no_suggestion():
    assert actions_core.suggest_action('zzqx') == ''


def test_the_hint_tables_only_name_real_things():
    reg, tools = set(actions_registry.REGISTRY), _tools()
    assert len(tools) > 15 and set(actions_core.FIXED_TOOLS) == tools
    for wrong, right in actions_core.ACTION_ALIASES.items():
        assert wrong not in reg, f'{wrong} is a real action now'
        assert right and all(r in reg | tools for r in right), (wrong, right)
    for name, hints in actions_core.PARAM_HINTS.items():
        real = actions_registry.REGISTRY[name].params
        assert not set(hints) & set(real), name


def test_run_action_and_batch_use_the_suggestion():
    src = (ROOT / 'mcp_server' / 'stellaris_mcp' / 'server.py').read_text(encoding='utf-8')
    body = src[src.index('def run_action('):]
    assert 'suggest_action' in body[:body.index('def main')]
    assert 'list_diplomatic_proposals' in _err('batch', calls=[{'name': 'list_proposals'}])


def test_market_amount_names_lots():
    msg = _err('market', resource='energy', amount=10)
    assert 'lots' in msg.split('did you mean')[1]


def test_known_parameter_guesses():
    assert "'tradition'" in _err('adopt_tradition', key='x').split('did you mean')[1]
    assert "'type'" in _err('build', kind='building', planet_id=1, building='x').split('did you mean')[1]


def test_a_missing_parameter_says_what_it_is():
    msg = _err('upgrade_building', planet_id=1, building_id=2)
    real = actions_registry.REGISTRY['upgrade_building'].params['to']
    assert "'to'" in msg and f'to = {real}' in msg and 'list_building_upgrades' in msg


def test_monthly_trade_side_given_as_action():
    with pytest.raises(ValueError) as e:
        actions_registry.REGISTRY['set_monthly_trade'].raw(object(), action='buy', resource='energy', amount=1)
    assert 'action: "add", side: "buy"' in str(e.value)


def test_an_id_a_report_does_not_take_points_to_the_row_filter():
    assert 'where: {"planet_id": 3}' in _err('growth_report', planet_id=3)
    assert 'where' not in _err('adopt_tradition', planet_id=3).split('可用参数')[0]


def test_a_tool_refuses_an_argument_it_does_not_have():
    """run_action {"name": ..., "args": {...}} ran without its parameters: the library drops unknown keys silently."""
    import asyncio

    from stellaris_mcp import server
    with pytest.raises(Exception) as e:
        asyncio.run(server.mcp.call_tool('run_action', {'name': 'list_actions', 'args': {'search': 'trade'}}))
    assert "'args'" in str(e.value) and 'params' in str(e.value)
    asyncio.run(server.mcp.call_tool('run_action', {'name': 'list_actions', 'params': {'search': 'trade'}}))
