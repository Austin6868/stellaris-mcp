"""A ship that is missing in action is not on the map and takes no orders until it is back. Minister 2227.12 (science ship
372, emergency FTL): list_fleets showed it with system null and nothing else, and econsum told the minister to re-automate
it. Save of 2228.03.04: such a fleet has movement_manager.coordinate.origin = 4294967295, mia_type, the expected return in
movement_manager.path.date and the system it returns to in movement_manager.target."""
import sys
from pathlib import Path

from stellaris_mcp import actions_fleets
from stellaris_mcp.gamestate import Snapshot

ROOT = Path(__file__).resolve().parents[2]
NOWHERE = '4294967295'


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


def _fleet(name, origin, cls='shipclass_science_ship', **kw):
    return {'name': {'key': name}, 'ship_class': cls, 'ships': ['7'],
            'movement_manager': {'coordinate': {'origin': origin}, **kw.pop('mm', {})}, **kw}


def _snap():
    s = Snapshot.__new__(Snapshot)
    s.fog = True
    auto = {'automate_fleet_order': {}}
    s.gs = _GS({'date': '2228.03.04', 'player': [{'name': 'x', 'country': '0'}],
                'galactic_object': {'153': {'name': {'key': 'Sol'}}, '9': {'name': {'key': 'Deneb'}}},
                'leaders': {},
                'country': {'0': {'type': 'default', 'name': {'key': 'UNE'},
                                  'fleets_manager': {'owned_fleets': [{'fleet': '372'}, {'fleet': '373'}, {'fleet': '374'}]}}},
                'fleet': {
                    '372': _fleet('Explorer', NOWHERE, mia_type='mia_emergency_ftl', current_order=auto, mm={
                        'target': {'coordinate': {'origin': '153'}}, 'path': {'date': '2228.11.29'}}),
                    # mia_type stays in the save after the ship is back (2444.04, 3rd Fleet orbiting Deneb): not missing
                    '373': _fleet('Back Again', '9', mia_type='mia_return_home', current_order=auto),
                    '374': _fleet('Lost', NOWHERE, mia_type='mia_something_new')}})
    return s


def test_a_missing_fleet_says_so_with_its_return_date_and_system():
    rows = {r['fleet_id']: r for r in _snap().fleets_of('0')}
    assert rows['372']['mia'] == {'type': 'mia_emergency_ftl', 'what': 'emergency FTL', 'back_on': '2228.11.29',
                                  'returns_to': 'Sol'}
    assert 'mia' not in rows['373'] and rows['373']['system'] == 'Deneb'
    assert rows['374']['mia'] == {'type': 'mia_something_new', 'what': 'mia_something_new', 'back_on': None,
                                  'returns_to': None}


def test_fleet_orders_carries_it_and_warns_that_orders_wait():
    class Ctx:
        def snapshot(self, *_a, **_k):
            return _snap()
    rows = {r['fleet_id']: r for r in actions_fleets._fleet_orders(Ctx())['fleets']}
    assert rows['372']['mia']['back_on'] == '2228.11.29'
    assert 'MIA' in rows['372']['warning'] and '2228.11.29' in rows['372']['warning'] and 'Sol' in rows['372']['warning']
    assert 'mia' not in rows['373']


def test_econsum_does_not_tell_the_minister_to_reautomate_a_missing_ship():
    # the rule lives in tick_lib now (one helper for science ships and constructors; econsum / tick render through it)
    src = (ROOT / '.claude' / 'skills' / 'stellaris-minister' / 'scripts' / 'tick_lib.py').read_text(encoding='utf-8')
    stuck = [ln for ln in src.splitlines() if "== 'automate_fleet_order' and not f.get('sub_order')" in ln]
    assert len(stuck) == 1 and "not f.get('mia')" in stuck[0], stuck
    assert 'MISSING IN ACTION' in src


# ---- a return date that lies in the past is not an expected return (live dump 2249.03.01, science ship Marco Polo:
# path.date 2247.11.25, movement_manager.time_since_last_path_update 232, state move_idle)
def _overdue_snap():
    s = _snap()
    s.gs.data['date'] = '2229.01.10'  # 372 is due 2228.11.29: passed
    return s


def test_overdue_return_date_is_flagged():
    rows = {r['fleet_id']: r for r in _overdue_snap().fleets_of('0')}
    assert rows['372']['mia']['overdue'] is True and rows['372']['mia']['back_on'] == '2228.11.29'
    assert 'overdue' not in {r['fleet_id']: r for r in _snap().fleets_of('0')}['372']['mia']  # future date: no flag


def test_overdue_warning_says_the_date_has_passed():
    class Ctx:
        def snapshot(self, *_a, **_k):
            return _overdue_snap()
    rows = {r['fleet_id']: r for r in actions_fleets._fleet_orders(Ctx())['fleets']}
    w = rows['372']['warning']
    assert 'has passed' in w and 'still missing' in w and '2228.11.29' in w and 'expected' not in w


def test_tick_line_words_an_overdue_date_as_passed():
    scripts = str(ROOT / '.claude' / 'skills' / 'stellaris-minister' / 'scripts')
    sys.path.insert(0, scripts)
    try:
        import tick_lib
    finally:
        sys.path.remove(scripts)
    d = {'fleet_orders': {'fleets': [{'fleet_id': 7, 'name': 'Lost', 'class': 'shipclass_science_ship',
                                      'mia': {'what': 'ftl', 'back_on': '2231.03.01', 'returns_to': None, 'overdue': True}}]}}
    line = tick_lib._fleet(d)[0]
    assert 'has passed' in line and 'still missing' in line and "'back'" not in line
