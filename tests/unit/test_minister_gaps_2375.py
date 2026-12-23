"""Tool gap the minister reported at 2375.04 (campaign 9): the 2nd Fleet's three cruisers stayed upgrade_waiting with no
shipyard item for months, fleet idle at Sol, queue empty, and re-issuing the order changed nothing. Static RE of 4.6.x
(sub_dfc050 -> sub_89e340): the order only creates a ship's shipyard item once the stockpile covers that ship's gross
refit cost. refit_status now shows a per-ship estimate of that cost and the resources short of it."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import actions_combat as c  # noqa: E402
from stellaris_mcp import actions_war as w  # noqa: E402

NONE = '4294967295'

COSTS = {'section': {'CRUISER_BOW_OLD': {'alloys': 240.0}, 'CRUISER_BOW_NEW': {'alloys': 240.0},
                     'CRUISER_STERN': {'alloys': 240.0}},
         'component': {'LASER': {'alloys': 220.0, 'rare_crystals': 2.345}, 'ARMOR': {'alloys': 30.0}},
         'unresolved': []}


def _design(bow, comps):
    return {'name': {'key': bow}, 'growth_stages': {'ship_size': 'cruiser', 'section': [
        {'template': bow, 'slot': 'bow', 'component': [{'slot': f'S{i}', 'template': t} for i, t in enumerate(comps)]},
        {'template': 'CRUISER_STERN', 'slot': 'stern', 'component': {'slot': 'X', 'template': 'ARMOR'}}]}}


def _sections(bqi=NONE, alloys='1092.5'):
    order = {'upgrade_design_at_orbitable_fleet_order': {
        'orbitable': {'starbase': '0'}, 'queue': '3', 'self_upgrading': 'no', 'can_reach': 'yes',
        'status': [{'ship': '16781793', 'upgrade_implementation': {'design': '20'}, 'build_queue_item': bqi,
                    'value': '54.4', 'status': 'upgrade_waiting'}]}}
    return {'ships': {'16781793': {'fleet': '727', 'ship_design_implementation': {'design': '10', 'upgrade': '20'}}},
            'fleet': {'727': {'ships': ['16781793'], 'movement_manager': {'state': 'move_idle'}, 'current_order': order}},
            'ship_design': {'10': _design('CRUISER_BOW_OLD', ['ARMOR']),
                            '20': _design('CRUISER_BOW_NEW', ['LASER', 'LASER', 'ARMOR'])},
            'construction': {'item_mgr': {'items': {}}},
            'country': {'0': {'modules': {'standard_economy_module': {'resources': {
                'alloys': alloys, 'rare_crystals': '73', 'energy': '5000'}}}}}}


class _Snap:
    date = '2375.04.01'

    def __init__(self, sec):
        self._s = sec

    def _section(self, k):
        return self._s.get(k)

    def country(self, _cid):
        return '0', self._s['country']['0']


@pytest.fixture(autouse=True)
def _costs(monkeypatch):
    monkeypatch.setitem(c._CACHE, 'part_costs', COSTS)


def test_estimate_counts_changed_sections_in_full_and_added_components():
    est = w.refit_gross_estimate(_Snap(_sections()), '10', '20')
    # bow changes (240), stern does not; two lasers added, the armor count is equal
    assert est == {'alloys': 680.0, 'rare_crystals': 4.7}


def test_waiting_ship_without_build_item_shows_cost_and_shortfall():
    r = w.refit_rows(_Snap(_sections(alloys='500')), 727)
    row = r['ships_to_refit'][0]
    assert row['refit_cost_estimate'] == {'alloys': 680.0, 'rare_crystals': 4.7}
    assert row['short_of'] == {'alloys': {'need_about': 680.0, 'stock': 500.0}}
    assert r['waiting_for_resources'] == ['alloys']
    assert r['stalled'] is True


def test_enough_stock_means_no_shortfall():
    r = w.refit_rows(_Snap(_sections(alloys='1092.5')), 727)
    assert r['ships_to_refit'][0]['short_of'] == {}
    assert r['waiting_for_resources'] == []


def test_ship_with_a_build_item_gets_no_estimate():
    r = w.refit_rows(_Snap(_sections(bqi='55', alloys='10')), 727)
    row = r['ships_to_refit'][0]
    assert 'refit_cost_estimate' not in row and 'short_of' not in row
    assert r['waiting_for_resources'] == []


def test_missing_design_gives_no_estimate():
    sec = _sections(alloys='10')
    del sec['ship_design']['20']
    row = w.refit_rows(_Snap(sec), 727)['ships_to_refit'][0]
    assert 'refit_cost_estimate' not in row
