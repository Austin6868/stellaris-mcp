"""Tool gap the minister reported at 2373.08 (campaign 9): the 2nd Fleet showed a refit order for months, the Sol shipyard
queue stayed empty, military power did not move, and query_gamestate refused our own ships (ships.<id>: fog filter).
The save keeps the refit as current_order.upgrade_design_at_orbitable_fleet_order with a status per ship (dump
2373.09.02: 21 upgrade_none, 3 cruisers upgrade_waiting with build_queue_item none); by 2373.11 the order had ended and
the cruisers still carried their upgrade design. refit_status shows both states."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import actions_war as w  # noqa: E402
from stellaris_mcp.gamestate import FogError, Snapshot  # noqa: E402

NONE = '4294967295'


def _order(statuses, queue='3'):
    return {'upgrade_design_at_orbitable_fleet_order': {
        'orbitable': {'starbase': '0'}, 'queue': queue, 'self_upgrading': 'no', 'can_reach': 'yes',
        'status': [{'ship': sid, 'upgrade_implementation': {'design': d}, 'build_queue_item': b, 'value': '54.4368',
                    'status': st} for sid, d, b, st in statuses]}}


def _sections(order=None, items=None):
    ships = {'2070': {'fleet': '727', 'ship_design_implementation': {'design': '16778603', 'upgrade': NONE}},
             '16781793': {'fleet': '727', 'ship_design_implementation': {'design': '268437937', 'upgrade': '16778600'}},
             '900': {'fleet': '55', 'ship_design_implementation': {'design': '1', 'upgrade': NONE}}}
    fleet = {'727': {'ships': ['2070', '16781793'], 'movement_manager': {'state': 'move_idle'}},
             '55': {'ships': ['900']}}
    if order is not None:
        fleet['727']['current_order'] = order
    return {'ships': ships, 'fleet': fleet,
            'ship_design': {'268437937': {'name': {'key': 'OLD_CRUISER'}}, '16778600': {'name': {'key': 'NEW_CRUISER'}}},
            'construction': {'item_mgr': {'items': items or {}}}}


class _Snap:
    date = '2373.09.02'

    def __init__(self, sec):
        self._s = sec

    def _section(self, k):
        return self._s.get(k)

    def player_country_id(self):
        return '0'

    def fleets_of(self, _cid):
        return [{'fleet_id': '727'}]


class _Ctx:
    def __init__(self, s):
        self.s = s

    def snapshot(self, _age):
        return self.s


WAITING = [('2070', NONE, NONE, 'upgrade_none'), ('16781793', '16778600', NONE, 'upgrade_waiting')]


def test_waiting_refit_with_empty_shipyard_is_stalled():
    r = w.refit_rows(_Snap(_sections(_order(WAITING))), 727)
    assert r['status_counts'] == {'upgrade_none': 1, 'upgrade_waiting': 1}
    assert r['shipyard_queue'] == 3 and r['starbase_id'] == 0 and r['can_reach'] is True
    assert [x['ship_id'] for x in r['ships_to_refit']] == [16781793]
    row = r['ships_to_refit'][0]
    assert row['build_queue_item'] is None and row['to_design_id'] == 16778600 and row['from_design_id'] == 268437937 and row['value'] == 54.44
    assert r['stalled'] is True


def test_fleet_still_flying_to_the_shipyard_is_en_route_not_stalled():
    # minister 2374.05: 'stalled' while the 2nd Fleet still flew to Sol (move_system, path.date = arrival)
    sec = _sections(_order(WAITING))
    sec['fleet']['727']['movement_manager'] = {'state': 'move_system', 'path': {'date': '2374.05.11', 'node': []}}
    r = w.refit_rows(_Snap(sec), 727)
    assert r['en_route'] is True and r['arrives'] == '2374.05.11' and r['stalled'] is False


def test_refit_with_a_build_item_is_not_stalled():
    busy = [('16781793', '16778600', '77', 'upgrade_waiting')]
    items = {'77': {'queue': '3', 'progress': '4', 'progress_needed': '30'}, '78': {'queue': '9'}}
    r = w.refit_rows(_Snap(_sections(_order(busy), items)), 727)
    assert r['stalled'] is False and r['ships_to_refit'][0]['build_queue_item'] == 77
    assert r['shipyard_items'] == [{'item_id': 77, 'progress': 4.0, 'progress_needed': 30.0}]


def test_done_ship_with_old_item_does_not_hide_a_stall():
    # minister 2374.11: upgrade_done 1 (still naming its finished item), upgrade_waiting 2, shipyard queue empty
    rows = [('16781793', '16778600', '2667577361', 'upgrade_done'), ('2070', '16778600', NONE, 'upgrade_waiting')]
    assert w.refit_rows(_Snap(_sections(_order(rows))), 727)['stalled'] is True


def test_order_to_a_replaced_design_is_target_outdated():
    # dump 2374.10: the order still refit to gunship 'Heraclea' 16778600 (gone from our design list), while the
    # ship's own upgrade field named artillery 'Heraclea' 50333046
    sec = _sections(_order(WAITING))
    sec['ships']['16781793']['ship_design_implementation']['upgrade'] = '50333046'
    sec['ship_design']['16778600']['role'] = 'gunship'
    sec['ship_design']['50333046'] = {'name': {'key': 'NEW_CRUISER'}, 'role': 'artillery'}
    s = _Snap(sec)
    s.country = lambda _cid: ('0', {'ship_design_collection': {'ship_design': ['50333046', '16778603']}})
    row = w.refit_rows(s, 727)['ships_to_refit'][0]
    assert row['target_outdated'] is True and row['to_role'] == 'gunship'
    assert row['current_upgrade_design_id'] == 50333046 and row['current_upgrade_role'] == 'artillery'
    # same target as the ship's upgrade, still in the list: no flags
    sec['ships']['16781793']['ship_design_implementation']['upgrade'] = '16778600'
    s.country = lambda _cid: ('0', {'ship_design_collection': {'ship_design': ['16778600']}})
    row = w.refit_rows(s, 727)['ships_to_refit'][0]
    assert 'target_outdated' not in row and 'current_upgrade_design_id' not in row


def test_order_ended_but_upgrade_still_due_is_listed():
    out = w._refit_status(_Ctx(_Snap(_sections({'aggressive_stance_fleet_order': {}}))))
    assert out['fleets'] == []
    assert out['upgradable_without_refit_order'] == [{'fleet_id': 727, 'ships_with_upgrade_available': 1}]


def test_refit_status_refuses_a_foreign_fleet():
    with pytest.raises(ValueError):
        w._refit_status(_Ctx(_Snap(_sections())), fleet_id=55)


def test_query_gamestate_opens_our_ships_only():
    s = Snapshot.__new__(Snapshot)
    s.fog = True
    sec = _sections()
    s._section = lambda k: sec.get(k)
    s.player_country_id = lambda: '0'
    s.country = lambda _cid: ('0', {'fleets_manager': {'owned_fleets': [{'fleet': '727'}]}})
    s.owned_system_ids = lambda: set()
    s._check_query_fog(['ships', '2070', 'ship_design_implementation'])  # ours: no error
    with pytest.raises(FogError):
        s._check_query_fog(['ships', '900'])  # fleet 55 is not ours
    with pytest.raises(FogError):
        s._check_query_fog(['ships', '123456'])  # unknown ship
