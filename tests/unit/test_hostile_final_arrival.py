"""Minister 2297.10: find_route's date for a hostile fleet was the end of its whole trip, read as its arrival next door."""
from stellaris_mcp import actions_war


class _Snap:
    date = '2297.10.05'

    def __init__(self, state, date):
        self.mm = {'coordinate': {'origin': 382}, 'state': state, 'path': {'date': date}}

    def countries(self):
        return {'9': {'type': 'crystal_faction', 'fleets_manager': {'owned_fleets': [{'fleet': 2973}]}}}

    def _section(self, name):
        return {'2973': {'ship_class': 'shipclass_military', 'military_power': 281, 'movement_manager': self.mm}}

    def _system_name(self, sid):
        return 'Omaggus'


def _row(state, date):
    (row,) = actions_war._hostile_presence(_Snap(state, date), {'382'})
    return row


def test_a_moving_hostile_fleet_says_the_date_is_its_final_arrival():
    row = _row('move_system', '2299.01.02')
    assert row['final_arrival'] == '2299.01.02' and 'not the next system' in row['final_arrival_note']
    assert 'moving_until' not in row


def test_an_idle_fleet_or_a_past_date_gives_no_arrival():
    for row in (_row('move_idle', '2299.01.02'), _row('move_system', '2297.01.01')):
        assert row['final_arrival'] is None and 'final_arrival_note' not in row
