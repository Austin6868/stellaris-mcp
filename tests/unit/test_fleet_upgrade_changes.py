"""list_fleet_upgrades says what an upgrade would change (minister 2212: an auto-design sidegrade looked like an upgrade)."""
from stellaris_mcp import actions_war


class _Snap:
    def __init__(self, sections):
        self._s = sections

    def _section(self, name):
        return self._s.get(name)


def _design(parts):
    return {'growth_stages': [{'ship_size': 'corvette', 'section': [{'component': [{'template': p} for p in parts]}]}]}


def test_upgrade_changes_lists_parts_that_leave_and_arrive():
    s = _Snap({
        'fleet': {'3': {'ships': ['10', '11', '12']}},
        'ships': {'10': {'ship_design_implementation': {'design': '1', 'upgrade': '2'}},
                  '11': {'ship_design_implementation': {'design': '1', 'upgrade': '2'}},
                  '12': {'ship_design_implementation': {'design': '2', 'upgrade': '4294967295'}}},
        'ship_design': {'1': _design(['POINT_DEFENCE_1', 'SMALL_RED_LASER', 'SMALL_RED_LASER']),
                        '2': _design(['SMALL_RED_LASER', 'SMALL_RED_LASER', 'SMALL_RED_LASER'])},
    })
    assert actions_war.upgrade_changes(s, 3) == [{
        'ships': 2, 'ship_size': 'corvette', 'from_design': 1, 'to_design': 2,
        'removed': ['POINT_DEFENCE_1'], 'added': ['SMALL_RED_LASER']}]


def test_upgrade_changes_is_empty_without_a_pending_design():
    s = _Snap({'fleet': {'3': {'ships': ['10']}},
               'ships': {'10': {'ship_design_implementation': {'design': '1', 'upgrade': '4294967295'}}},
               'ship_design': {'1': _design(['SMALL_RED_LASER'])}})
    assert actions_war.upgrade_changes(s, 3) == []
    assert actions_war.upgrade_changes(s, 999) == []
