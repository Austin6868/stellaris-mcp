"""Minister 2306.01: the new cruiser design has no ship in service, so ship_design_details returned nothing for it and
query_gamestate refused ship_design.<id> as not ours."""
import pytest

from stellaris_mcp import actions_combat
from stellaris_mcp.gamestate import FogError
from test_minister_gaps_2394 import _snap


def _design(size, *components):
    return {'name': {'key': size}, 'auto_gen_design': 'yes',
            'growth_stages': [{'ship_size': size, 'section': [{'component': [{'template': c} for c in components]}]}]}


@pytest.fixture
def s(monkeypatch):
    monkeypatch.setattr(actions_combat, '_weapon_row', lambda k: None)  # no game files in the unit tests
    monkeypatch.setattr(actions_combat, 'components', lambda: {})
    monkeypatch.setattr(actions_combat, 'ship_profile', lambda _s, _sid: None)
    s = _snap()
    d = s.gs.data
    d['ship_design'] = {'70': _design('cruiser', 'NEW_PART'), '71': _design('corvette'), '72': _design('corvette'),
                        '73': _design('starbase_outpost'), '90': _design('battleship')}
    d['country']['0']['ship_design_collection'] = {'ship_design': ['70', '71']}
    d['country']['0']['fleets_manager']['owned_fleets'] = [{'fleet': '1000'}, {'fleet': '7'}]
    d['fleet']['7'] = {'ship_class': 'shipclass_military', 'ships': ['7']}
    d['ships'].update({'7': {'fleet': '7', 'ship_design_implementation': {'design': '72'}},
                       '100': {'fleet': '1000', 'ship_design_implementation': {'design': '73'}},
                       '200': {'fleet': '2000', 'ship_design_implementation': {'design': '90'}}})
    return s


def _run(s, **kw):
    ctx = type('Ctx', (), {'snapshot': lambda self, *_a: s})()
    res = actions_combat._ship_design_details(ctx, **kw)
    return res, {r['design_id']: r for r in res['designs']}


@pytest.mark.parametrize('kw', [{'ship_size': 'cruiser'}, {'design_id': 70}])
def test_a_design_without_ships_is_shown(s, kw):
    res, rows = _run(s, **kw)
    assert list(rows) == [70] and 'no_match' not in res
    assert rows[70]['ships_in_service'] == 0 and rows[70]['current_design'] is True and rows[70]['sample_ship'] is None
    assert [c['component'] for c in rows[70]['components']] == ['NEW_PART']


def test_one_design_in_the_collection_is_a_scalar_in_the_save(s):
    s.gs.data['country']['0']['ship_design_collection'] = {'ship_design': '70'}
    assert list(_run(s, ship_size='cruiser')[1]) == [70]


def test_the_plain_list_has_current_and_older_designs_without_stations(s):
    res, rows = _run(s)
    assert {k: r['current_design'] for k, r in rows.items()} == {70: True, 71: True, 72: False}
    assert rows[72]['ships_in_service'] == 1
    assert res['station_designs_left_out'] == {'starbase_outpost': 1}
    assert list(_run(s, ship_size='starbase_outpost')[1]) == [73]


def test_no_match_says_so_and_a_foreign_design_stays_hidden(s):
    res, rows = _run(s, design_id=90)
    assert not rows and 'design_id 90' in res['no_match'] and 'battleship' not in res['no_match']
    assert 'cruiser' in _run(s, ship_size='titan')[0]['no_match']


def test_query_gamestate_opens_our_designs_only(s):
    s.fog = True
    for did in ('70', '72'):
        s._check_query_fog(['ship_design', did])
    for did in ('90', '12345'):
        with pytest.raises(FogError):
            s._check_query_fog(['ship_design', did])
