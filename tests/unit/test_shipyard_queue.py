"""shipyard_queue (minister request, 2026-12-18): what a shipyard of ours is building. Save facts (verified in a 2229.09 dump):
starbase_mgr.starbases.<id>.shipyard_build_queue = queue id (4294967295 = no shipyard); construction.queue_mgr.queues.<qid>
{type=ships, items={<item ids in queue order>}} (no items= key when empty); construction.item_mgr.items.<item>.buildable_ship
{ship_design_implementation{design}, orbitable{starbase}}, progress / progress_needed / resources."""
import pytest

from stellaris_mcp import actions_fleets

NO_YARD = '4294967295'

QUEUES = {
    '3': {'owner': '0', 'type': 'ships', 'items': ['100', '101', '102']},
    '7': {'owner': '0', 'type': 'ships'},                      # shipyard with nothing queued: no items= key
    '9': {'owner': '0', 'type': 'ships', 'items': ['103']},
}
ITEMS = {
    '100': {'queue': '3', 'progress': '13.2', 'progress_needed': '60', 'resources': {'alloys': '115'},
            'buildable_ship': {'ship_design_implementation': {'design': '555', 'upgrade': NO_YARD, 'growth_stage': '0'},
                               'orbitable': {'starbase': '5'}}},
    '101': {'queue': '3', 'progress': '0', 'progress_needed': '90', 'resources': {'alloys': '200'},
            'buildable_ship': {'ship_design_implementation': {'design': '556'}, 'orbitable': {'starbase': '5'}}},
    '102': 'none',
    '103': {'queue': '9', 'progress': '1', 'progress_needed': '2', 'buildable_ship_reinforcement': {'x': '1'}},
}
DESIGNS = {'555': {'name': 'Corvette Mk1', 'growth_stages': [{'ship_size': 'corvette'}]},
           '556': {'name': 'Destroyer Mk1', 'growth_stages': {'ship_size': 'destroyer'}}}
STARBASES = {'5': {'level': 'starbase_level_starport', 'shipyard_build_queue': '3'},
             '6': {'level': 'starbase_level_starport', 'shipyard_build_queue': '7'},
             '8': {'level': 'starbase_level_outpost', 'shipyard_build_queue': NO_YARD},
             '4': {'level': 'starbase_level_outpost', 'shipyard_build_queue': '9'}}


class _Snap:
    date = '2229.09.04'

    def _section(self, name):
        return {'construction': {'item_mgr': {'items': ITEMS}, 'queue_mgr': {'queues': QUEUES}},
                'galactic_object': {'10': {'starbases': ['5', '6', '8']}, '99': {'starbases': ['4']}},
                'starbase_mgr': {'starbases': STARBASES}, 'ship_design': DESIGNS}.get(name)

    def countries(self):
        return {}

    def player_country_id(self):
        return '0'

    def owned_system_ids(self):
        return ['10']          # starbase 4 sits in a system that is not ours

    def _system_name(self, sysid):
        return f'System {sysid}'


class _Ctx:
    def snapshot(self, _age=None):
        return _Snap()


def test_queue_rows_in_queue_order_with_design_names():
    rows = actions_fleets.shipyard_queue_rows(_Snap(), '3')
    assert [r['position'] for r in rows] == [1, 2]            # the 'none' placeholder is skipped
    assert rows[0]['item_id'] == '100' and rows[0]['design'] == 'Corvette Mk1' and rows[0]['ship_size'] == 'corvette'
    assert rows[0]['progress'] == '13.2/60' and rows[0]['cost'] == {'alloys': 115.0}
    assert rows[1]['design'] == 'Destroyer Mk1' and rows[1]['ship_size'] == 'destroyer'


def test_empty_queue_is_stated_explicitly():
    out = actions_fleets._shipyard_queue_action(_Ctx(), starbase_id=6)
    assert out['starbases'] == [{'starbase_id': 6, 'system_id': '10', 'system': 'System 10', 'level': 'starbase_level_starport',
                                 'parallel_builds': 1, 'queue': [], 'queue_length': 0}]
    assert 'empty' in out['note']


def test_without_id_only_non_empty_queues_of_our_starbases():
    out = actions_fleets._shipyard_queue_action(_Ctx())
    assert [r['starbase_id'] for r in out['starbases']] == [5]      # 6 is empty, 8 has no yard, 4 is not ours
    assert out['starbases'][0]['queue_length'] == 2
    assert [r['starbase_id'] for r in out['empty_shipyards']] == [6]


def test_not_our_starbase_is_refused():
    with pytest.raises(ValueError, match='4 is not ours|不是我方'):
        actions_fleets._shipyard_queue_action(_Ctx(), starbase_id=4)


def test_starbase_without_shipyard_says_so():
    out = actions_fleets._shipyard_queue_action(_Ctx(), starbase_id=8)
    assert out['starbases'][0]['shipyard'] is False and out['starbases'][0]['queue'] == []


def test_registered_as_read_action():
    from stellaris_mcp import actions_registry
    a = actions_registry.REGISTRY['shipyard_queue']
    assert '会改动游戏' not in a.description
