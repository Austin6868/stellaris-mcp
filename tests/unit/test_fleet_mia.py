"""A ship that is missing in action is not on the map and takes no orders until it is back. Minister 2227.12 (science ship
372, emergency FTL): list_fleets showed it with system null and nothing else, and econsum told the minister to re-automate
it. Such a fleet has movement_manager.coordinate.origin = 4294967295, mia_type, the expected return in return_date (92 saves:
199 of 199 still missing before it, 69 of 82 back after it) and the system it returns to in movement_manager.target.
movement_manager.path.date is the plan of the last journey before it went missing, not a return date."""
import sys
from pathlib import Path

from stellaris_mcp import actions_alerts, actions_fleets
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
                    '372': _fleet('Explorer', NOWHERE, mia_type='mia_emergency_ftl', current_order=auto,
                                  return_date='2228.11.29', mm={'state': 'move_idle', 'path': {'date': '2227.10.02'},
                                                                'target': {'coordinate': {'origin': '153'}}}),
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


# ---- a return date that lies in the past is not an expected return (saves of 2498: due 2495.11.19, still not on the map)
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


# ---- an ordinary hyperlane jump is not missing in action. Minister 2255: a science ship that had once retreated was called
# missing while it jumped. Between two systems the origin is 4294967295 too, and mia_type stays in the save for good; in 92
# saves all 34 such jumps had state move_galaxy and no return_date, all 412 missing fleets had a return_date.
def _jumping_snap(cls='shipclass_science_ship'):
    s = _snap()
    s.gs.data['fleet']['372'] = _fleet('Explorer', NOWHERE, cls=cls, mia_type='mia_emergency_ftl', mm={
        'state': 'move_galaxy', 'path': {'date': '2228.03.20'}, 'target_coordinate': {'origin': '9'}})
    return s


def test_a_ship_in_a_hyperlane_jump_is_not_missing():
    row = {r['fleet_id']: r for r in _jumping_snap().fleets_of('0')}['372']
    assert 'mia' not in row and row['movement'] == 'move_galaxy' and row['arrives'] == '2228.03.20'


def test_the_wartime_lines_tell_a_jump_from_a_missing_fleet(monkeypatch):
    monkeypatch.setattr(actions_alerts.actions_fleets, '_at_war_with', lambda s: ['1'])
    jump = {r['fleet_id']: r for r in actions_alerts.our_war_fleets(_jumping_snap())}[372]
    assert jump['mia'] is None and jump['arrives'] == '2228.03.20'
    gone = {r['fleet_id']: r for r in actions_alerts.our_war_fleets(_snap())}[372]
    assert gone['mia'] == 'mia_emergency_ftl' and gone['arrives'] == '2228.11.29'


def _stalled(monkeypatch, s):
    monkeypatch.setattr(actions_alerts, 'track_positions',
                        lambda _s: {'372': {'system': NOWHERE, 'since': s.date, 'mia_since': '2226.01.01'}})
    monkeypatch.setattr(actions_alerts.actions_fleets, '_load_escorts', dict)
    monkeypatch.setattr(actions_alerts.actions_fleets, '_load_merge_moves', list)
    return [r['fleet_id'] for r in actions_alerts.stalled_fleets(s)]


def test_the_stall_alarm_waits_for_the_real_return_date(monkeypatch):
    assert _stalled(monkeypatch, _snap()) == []  # due 2228.11.29, although path.date has passed
    late = _snap()
    late.gs.data['date'] = '2230.06.01'
    assert _stalled(monkeypatch, late) == [372]
    jump = _jumping_snap()
    jump.gs.data['date'] = '2230.06.01'
    assert _stalled(monkeypatch, jump) == []


def test_a_jump_does_not_start_the_missing_clock(monkeypatch, tmp_path):
    monkeypatch.setattr(actions_alerts, 'POSITIONS', tmp_path / 'positions.json')
    assert 'mia_since' not in actions_alerts.track_positions(_jumping_snap())['372']
    assert actions_alerts.track_positions(_snap())['372']['mia_since'] == '2228.03.04'


def test_only_one_place_decides_what_missing_means():
    """mia_type alone proves nothing, so nobody but gamestate.missing_in_action may judge by it."""
    files = [*(ROOT / 'mcp_server' / 'stellaris_mcp').glob('*.py'),
             *(ROOT / '.claude' / 'skills' / 'stellaris-minister' / 'scripts').glob('*.py')]
    users = {f.name for f in files if 'mia_type' in f.read_text(encoding='utf-8')}
    assert users <= {'gamestate.py', 'actions_war.py'}, users  # actions_war quotes the type of a target with mia = yes
