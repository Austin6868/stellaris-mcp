"""A fleet that is under way says when it arrives. Minister 2240.08 reported colony ship 1924 as stalled ("did not move
for a quarter"); the autosaves showed it crossing five systems on a 2.5-year route, on schedule the whole time: the save's
movement_manager.path.date held 2240.11.01 from 2239.01 on. For a moving fleet that date is the expected arrival; an idle
fleet keeps the date (and nodes) of an old path, so it is reported only while movement_manager.state is not move_idle."""
from stellaris_mcp.gamestate import Snapshot


class _GS:
    index = ()

    def __init__(self, data):
        self.data = data

    def section(self, key):
        if key not in self.data:
            raise KeyError(key)
        return self.data[key]

    def scalar(self, key):
        return self.data.get(key)


def _fleet(origin, state, path_date, **mm):
    return {'name': {'key': 'x'}, 'ship_class': 'shipclass_colonizer', 'ships': ['7'],
            'movement_manager': {'coordinate': {'origin': origin}, 'state': state, 'path': {'date': path_date}, **mm}}


def _rows():
    s = Snapshot.__new__(Snapshot)
    s.fog = True
    s.gs = _GS({'date': '2240.08.03', 'player': [{'name': 'x', 'country': '0'}],
                'galactic_object': {'77': {'name': {'key': 'Iswyria'}}}, 'leaders': {},
                'country': {'0': {'type': 'default', 'name': {'key': 'UNE'}, 'fleets_manager': {'owned_fleets': [
                    {'fleet': '1'}, {'fleet': '2'}, {'fleet': '3'}, {'fleet': '4'}, {'fleet': '5'}]}}},
                'fleet': {'1': _fleet('77', 'move_wind_up', '2240.11.01', ftl_windup='138', ftl_total_windup='150'),
                          '2': _fleet('77', 'move_system', '2241.03.21'),
                          '3': _fleet('77', 'move_idle', '2243.04.28'),   # stale path of an idle fleet (constructor 409)
                          '4': _fleet('77', 'move_idle', '0.01.01'),
                          '5': _fleet('77', 'move_system', '2240.08.01')}})  # overdue: no date in the past as an arrival
    return {r['fleet_id']: r for r in s.fleets_of('0')}


def test_a_moving_fleet_carries_its_arrival_date():
    rows = _rows()
    assert rows['1']['arrives'] == '2240.11.01' and rows['1']['arrives_in_days'] == 88
    assert rows['2']['arrives'] == '2241.03.21' and rows['2']['arrives_in_days'] == 228


def test_a_hyperlane_wind_up_is_named_with_its_progress():
    rows = _rows()
    assert rows['1']['movement'] == 'charging hyperlane jump (138/150)'
    assert rows['2']['movement'] == 'flying'


def test_an_idle_or_overdue_fleet_has_no_arrival_date():
    rows = _rows()
    for fid in ('3', '4'):
        assert 'arrives' not in rows[fid] and 'movement' not in rows[fid]
    assert 'arrives' not in rows['5'] and rows['5']['movement'] == 'flying'
