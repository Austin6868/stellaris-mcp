"""A starbase slot with a queued construction is not free (minister 2212.12: the second Ysum anchorage was half built,
the tool showed the slot as free with no module options and 58 'unaffordable' ones)."""
from stellaris_mcp import actions_fleets


class _Snap:
    def __init__(self, items):
        self._items = items

    def _section(self, name):
        return {'item_mgr': {'items': self._items}} if name == 'construction' else None


ITEMS = {
    '50331648': 'none',
    '285212674': {'queue': '6335', 'progress': '90', 'progress_needed': '180', 'resources': {'alloys': '50'},
                  'buildable_starbase_module': {'starbase_module': 'anchorage', 'slot': '1', 'starbase': '56'}},
    '167772169': {'queue': '6425', 'progress': '0', 'progress_needed': '180',
                  'buildable_starbase_building': {'starbase_building': 'hydroponics_bay', 'slot': '0', 'starbase': '127'}},
    '268435464': {'queue': '6416', 'progress': '120', 'progress_needed': '360',
                  'buildable_starbase_upgrade': {'starbase_upgrade': 'starbase_level_starport', 'starbase': '47'}},
}


def test_queue_lists_our_starbases_only():
    q = actions_fleets.starbase_queue(_Snap(ITEMS), {'56': {}, '47': {}})
    assert q == {
        '56': [{'kind': 'module', 'type': 'anchorage', 'progress': '90/180', 'days_left': 90, 'slot': 1}],
        '47': [{'kind': 'upgrade', 'type': 'starbase_level_starport', 'progress': '120/360', 'days_left': 240}],
    }


def test_unaffordable_means_resources_are_the_only_obstacle():
    f = actions_fleets._unaffordable_only
    assert f('not enough resources: alloys 500.00 (have 241.91) | Lacking |1 259')
    assert not f('not enough resources: sr_zro 100.00 (have 0.00) | Lacking |1 100 Failed potential check')
    assert not f('not enough resources: alloys 5000.00 (have 241.91) | Lacking |1 4759 Failed fit check')
    assert not f('not enough resources: alloys 500.00 (have 1.00) | Lacking |1 499 Slot has already a queued construction.')
    assert not f('game rejected it (not our starbase / slot taken or locked / level too low / not allowed)')
