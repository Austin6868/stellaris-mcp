"""Two reports from play, 2259.03: a stance on a proposed resolution was taken but came back `confirmed: false` (no fact
looked at the resolutions), and `list_edicts` showed the script's base upkeep (15) where the game charged 32.1, because
edict costs grow with the empire size."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import actions_alerts, actions_core, actions_government, config  # noqa: E402

SIZE_EFFECT = 'value:edict_size_effect'


def _snap(gc, resolutions):
    sections = {'galactic_community': gc, 'resolution': resolutions}
    return SimpleNamespace(player_country_id=lambda: 0, country=lambda cid=None: ('0', {}),
                           _section=lambda k: sections.get(k, {}))


def _changes(before, after):
    groups = actions_core._FACT_GROUPS_BY_ACTION.get('galactic_community_act')
    return actions_core._diff_facts(actions_core._facts(_snap(*before), groups), actions_core._facts(_snap(*after), groups))


@pytest.mark.parametrize('field, stance', [('supporters', 'support'), ('opponents', 'oppose'), ('abstain', 'abstain')])
@pytest.mark.parametrize('where', ['proposed', 'voting'])
def test_our_stance_on_a_resolution_is_a_change(field, stance, where):
    gc = {where: ['7', '8'] if where == 'proposed' else '7'}
    ch = _changes((gc, {'7': {'type': 'resolution_a', 'supporters': ['3']}}),
                  (gc, {'7': {'type': 'resolution_a', 'supporters': ['3'], field: ['3', '0']}}))
    assert ch == [f'resolutions 7 resolution_a: no stance -> {stance}']


def test_another_country_s_stance_is_not_our_change():
    gc = {'proposed': '7'}
    assert _changes((gc, {'7': {'type': 'resolution_a'}}), (gc, {'7': {'type': 'resolution_a', 'opponents': '10'}})) == []


def test_a_resolution_we_propose_is_a_change():
    ch = _changes(({}, {}), ({'proposed': '9'}, {'9': {'type': 'resolution_b', 'country': '0', 'supporters': '0'}}))
    assert ch == ['resolutions 9 resolution_b: None -> support']


def test_the_resolutions_are_the_only_expensive_fact_read_for_a_council_action():
    assert actions_core._FACT_GROUPS_BY_ACTION['galactic_community_act'] == ('resolutions',)


EDICTS = '''@EdictCost = 15
education = { length = -1 resources = { category = edicts
  cost = { unity = @EdictCost multiplier = value:edict_size_effect }
  upkeep = { unity = @EdictCost multiplier = value:edict_size_effect } } }
sacrifice = { length = 3600 resources = { category = edicts cost = { unity = 100 multiplier = value:sacrifice_cost } } }
plain = { length = 3600 resources = { category = edicts cost = { energy = 50 } } }
zro = { length = -1 resources = { category = edicts
  cost = { unity = @EdictCost multiplier = value:edict_size_effect } cost = { sr_zro = 0.2 multiplier = value:zro_leaders } } }
drones = { length = -1 resources = { category = edicts
  cost = { trigger = { is_lithoid_empire = no } food = 10 multiplier = value:edict_size_effect }
  cost = { trigger = { is_lithoid_empire = yes } minerals = 10 multiplier = value:edict_size_effect } } }
'''


@pytest.fixture
def edicts(monkeypatch, tmp_path):
    (tmp_path / 'common' / 'edicts').mkdir(parents=True)
    (tmp_path / 'common' / 'defines').mkdir()
    (tmp_path / 'common' / 'edicts' / 'e.txt').write_text(EDICTS, encoding='utf-8')
    (tmp_path / 'common' / 'defines' / '00_defines.txt').write_text('\tEMPIRE_SIZE_BASE\t= 100 # x\n', encoding='utf-8')
    monkeypatch.setattr(config, 'GAME_DIR', tmp_path)
    monkeypatch.setattr(actions_government, '_EDICT_COSTS', {})
    monkeypatch.setattr(actions_alerts, '_EMPIRE_SIZE_BASE', [])
    monkeypatch.setattr(actions_government, '_game_keys', lambda kind: ['education', 'sacrifice', 'plain', 'zro', 'drones'])
    from stellaris_mcp import localisation
    monkeypatch.setattr(localisation, 'table', lambda: {})

    def run(size, active=(), paid=None):
        country = {'edicts': [{'edict': e} for e in active]}
        if size is not None:
            country['empire_size'] = str(size)
        if paid is not None:
            country['budget'] = {'current_month': {'expenses': {'edicts': paid}}}
        snap = SimpleNamespace(date='2259.03.02', country=lambda cid=None: ('0', country))
        pipe = SimpleNamespace(request=lambda op, **kw: {'results': {k: {'ok': True, 'msg': ''} for k in kw['keys'].split(',')}})
        return actions_government._list_edicts(SimpleNamespace(snapshot=lambda age: snap, pipe=lambda: pipe))
    return run


def _row(out, key):
    return next(e for e in out['active'] + out['can_activate_now'] if e['edict'] == key)


def test_edict_costs_are_what_an_empire_of_this_size_pays(edicts):
    out = edicts(214)
    row = _row(out, 'education')
    assert (row['cost'], row['upkeep_monthly']) == ({'unity': 32.1}, {'unity': 32.1})
    assert out['size_multiplier'] == 2.14
    assert _row(edicts(214, active=['education']), 'education')['upkeep_monthly'] == {'unity': 32.1}


def test_a_small_empire_pays_the_base_cost(edicts):
    assert _row(edicts(80), 'education')['upkeep_monthly'] == {'unity': 15.0}


def test_only_edicts_that_follow_the_empire_size_are_scaled(edicts):
    out = edicts(214)
    assert _row(out, 'plain')['cost'] == {'energy': 50.0} and 'multiplier_not_applied' not in _row(out, 'plain')
    row = _row(out, 'sacrifice')
    assert row['cost'] == {'unity': 100.0} and row['multiplier_not_applied'] == {'unity': 'value:sacrifice_cost'}      # named, not guessed


def test_an_edict_with_several_cost_blocks_shows_them_all(edicts):
    out = edicts(200)
    assert _row(out, 'zro')['cost'] == {'unity': 30.0, 'sr_zro': 0.2}
    assert _row(out, 'zro')['multiplier_not_applied'] == {'sr_zro': 'value:zro_leaders'}
    assert _row(out, 'drones')['cost'] == {}
    assert _row(out, 'drones')['conditional'] == [{'cost': {'food': 20.0}, 'if': {'is_lithoid_empire': 'no'}},
                                                  {'cost': {'minerals': 20.0}, 'if': {'is_lithoid_empire': 'yes'}}]


def test_an_unknown_empire_size_is_said(edicts):
    out = edicts(None)
    assert out['size_multiplier'] is None
    assert _row(out, 'education')['upkeep_monthly'] == {'unity': 15.0}
    assert _row(out, 'education')['multiplier_not_applied'] == {'unity': SIZE_EFFECT}


def test_what_the_edicts_cost_this_month_is_shown(edicts):
    out = edicts(216, active=['education'], paid={'unity': '26.4'})
    assert out['paid_this_month'] == {'unity': 26.4}
