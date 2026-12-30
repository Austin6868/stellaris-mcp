"""A refused building upgrade names its tech prerequisites even when they are researched (minister 2287.01: the Earth capital
upgrade was short of minerals only, and "Galactic Administration" in the refusal read as a missing tech)."""
from types import SimpleNamespace

from stellaris_mcp import actions_government, actions_strategic
from stellaris_mcp import actions_planets as ap

SHORT = 'not enough resources: minerals 1800.00 (have 1113.32) | Lacking |1 687 |1 Galactic Administration'
DEFS = {'building_system_capital': {'prerequisites': ['tech_galactic_administration']}, 'building_plain': {'prerequisites': []}}


def test_researched_tech_is_not_the_blocker():
    r = ap._upgrade_tech('building_system_capital', SHORT, {'tech_galactic_administration'}, DEFS)
    assert r['tech_ok'] is True and 'missing_tech' not in r
    assert 'tech_galactic_administration already researched' in r['note'] and 'resources' in r['note']


def test_other_refusal_does_not_blame_resources():
    r = ap._upgrade_tech('building_system_capital', 'game rejected the upgrade: x', {'tech_galactic_administration'}, DEFS)
    assert r['tech_ok'] is True and 'resources' not in r['note']


def test_missing_and_no_prerequisite():
    assert ap._upgrade_tech('building_system_capital', SHORT, set(), DEFS) == {'missing_tech': ['tech_galactic_administration']}
    assert ap._upgrade_tech('building_plain', SHORT, set(), DEFS) == {}


def _ctx(reply, snapshot):
    return SimpleNamespace(pipe=lambda: SimpleNamespace(request=lambda op, **kw: reply), snapshot=snapshot)


def test_upgrade_building_explains_a_refusal(monkeypatch):
    monkeypatch.setattr(actions_strategic, 'building_defs', lambda: DEFS)
    monkeypatch.setattr(actions_government, '_CountryTriggers', lambda s: SimpleNamespace(techs={'tech_galactic_administration'}))
    r = ap._upgrade_building(_ctx({'game_ok': False, 'output': SHORT}, lambda age: None), 1, 2, 'building_system_capital', True)
    assert r['ok'] is False and r['output'] == SHORT and r['tech_ok'] is True


def test_refusal_survives_a_failed_check():
    def broken(age):
        raise RuntimeError('no dump')
    r = ap._upgrade_building(_ctx({'game_ok': False, 'output': SHORT}, broken), 1, 2, 'building_system_capital', True)
    assert r['ok'] is False and r['output'] == SHORT and 'no dump' in r['tech_check_error']


def test_accepted_upgrade_reads_no_snapshot():
    def never(age):
        raise AssertionError('snapshot read for an accepted order')
    r = ap._upgrade_building(_ctx({'game_ok': True, 'output': 'game accepts'}, never), 1, 2, 'building_system_capital', True)
    assert r == {'ok': True, 'output': 'game accepts', 'dry_run': True}
