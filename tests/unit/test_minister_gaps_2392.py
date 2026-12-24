"""Minister 2392.04 (campaign 9): 1) move_fleet on Transport Fleet 17 came back ok + confirmed, yet the fleet sat idle at
Bidiza with no order; 2) set_fleet_stance {fleet_id} was refused and returned no top-level output; 3) list_ground_forces did not
show the health of the armies on our own transports; 4) war_loop printed an old arrival date for an idle fleet and starbase hp
without saying it came from the save; 5) the route the game took differed from find_route's jump-count BFS."""
import pytest

from stellaris_mcp import actions_alerts, actions_core as core, actions_fleets, actions_war
from stellaris_mcp import gamestate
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


_SYS = {'299': {'name': {'key': 'Bidiza'}, 'hyperlane': [{'to': '300'}]},
        '300': {'name': {'key': 'Mid'}, 'hyperlane': [{'to': '299'}, {'to': '301'}]},
        '301': {'name': {'key': 'Goal'}, 'hyperlane': [{'to': '300'}]}}


def _snap(fleet, armies=None, ships=None, date='2392.07.01'):
    s = Snapshot.__new__(Snapshot)
    s.fog = True
    s.gs = _GS({'date': date, 'player': [{'name': 'x', 'country': '0'}],
                'galactic_object': _SYS,
                'country': {'0': {'type': 'default', 'name': {'key': 'UNE'}, 'fleets_manager': {'owned_fleets': [{'fleet': '17'}]}}},
                'war': {}, 'planets': {'planet': {'50': {'name': {'key': 'Goal I'}, 'coordinate': {'origin': '301'}}}},
                'fleet': {'17': fleet}, 'ships': ships or {}, 'army': armies or {}})
    return s


_IDLE = {'name': {'key': 'Transport Fleet 17'}, 'ship_class': 'shipclass_transport',
         'movement_manager': {'coordinate': {'origin': '299'}, 'state': 'move_idle',
                              'path': {'node': {'coordinate': {'origin': '299'}}, 'date': '2390.09.01'}}}
_MOVING = {'name': {'key': 'Transport Fleet 17'}, 'ship_class': 'shipclass_transport',
           'current_order': {'move_order': {'order_id': '9'}},
           'movement_manager': {'coordinate': {'origin': '299'}, 'state': 'move_wind_up', 'target_coordinate': {'origin': '301'},
                                'path': {'node': [{'coordinate': {'origin': '299'}}, {'coordinate': {'origin': '300'}},
                                                  {'coordinate': {'origin': '301'}}], 'date': '2392.08.15'}}}


def test_dropped_move_order_is_not_confirmed():
    r = actions_fleets.move_post_check(_snap(_IDLE), fleet_id=17, dst='301', append=False, reasons=['x'])
    w = r['order_dropped_warning']  # a known reason comes first, the unexplained drop (TODO(RE), minister 2458.03) last
    assert 'causes: x; otherwise: the game drops some moves' in w
    r = actions_fleets.move_post_check(_snap(_IDLE), fleet_id=17, dst='301', append=False, reasons=[])
    assert 'TODO(RE)' in r['order_dropped_warning']


def test_kept_move_order_reports_the_game_route_and_eta():
    r = actions_fleets.move_post_check(_snap(_MOVING), fleet_id=17, dst='301', append=False, reasons=[], bfs=['299', '300', '301'])
    assert 'order_dropped_warning' not in r
    assert r['game_route'] == ['Bidiza', 'Mid', 'Goal'] and r['game_eta'] == '2392.08.15' and 'route_note' not in r
    r = actions_fleets.move_post_check(_snap(_MOVING), fleet_id=17, dst='301', append=False, reasons=[], bfs=['299', '301'])
    assert 'route_note' in r


class _Ctx:
    def __init__(self, snap):
        self.snap = snap

    def snapshot(self, _age=0):
        return self.snap


@pytest.mark.parametrize('running', [True, False])
def test_confirmation_runs_the_post_check(monkeypatch, running):
    s = _snap(_IDLE)
    monkeypatch.setattr(core, '_before_snapshot', lambda ctx: (s, running))
    monkeypatch.setattr(core, '_facts', lambda snap, groups=None: {'a': 1})
    monkeypatch.setattr(core, '_mark_write', lambda age_dump=True: None)
    monkeypatch.setattr(core, '_age_dump', lambda: None)
    monkeypatch.setattr('time.sleep', lambda _t: None)

    def fn(ctx, **kw):
        return {'ok': True, 'output': 'moved', 'post_check': {'check': 'move', 'fleet_id': 17, 'dst': '301', 'append': False,
                                                              'reasons': []}}
    res = core._with_confirmation(fn, 'move_fleet')(_Ctx(s))
    assert res['confirmed'] is False and 'order_dropped_warning' in res and 'post_check' not in res


def test_set_fleet_stance_takes_fleet_id_and_has_output(monkeypatch):
    class P:
        def request(self, *a, **k):
            return {'game_ok': True, 'output': 'stance set to 1'}

    class C(_Ctx):
        def pipe(self):
            return P()
    res = actions_fleets._set_fleet_stance(C(_snap(_IDLE)), fleet_id=17, stance='aggressive')
    assert res['output'] == '17: stance set to 1' and res['ok'] is True


def test_list_ground_forces_shows_our_transports(monkeypatch):
    monkeypatch.setattr(actions_war, '_visible_systems', lambda s, n=1: {'299'})
    armies = {'1': {'owner': '0', 'ship': '70', 'health': 150, 'max_health': 300},
              '2': {'owner': '0', 'ship': '70', 'health': 300, 'max_health': 300}}
    r = actions_war._list_ground_forces(_Ctx(_snap(_IDLE, armies=armies, ships={'70': {'fleet': '17'}})))
    t = r['our_transports']
    assert t == [{'fleet_id': 17, 'name': 'Transport Fleet 17', 'system': 'Bidiza', 'armies': 2, 'health': 450, 'max_health': 600}]


def test_idle_fleet_has_no_arrival_date():
    assert gamestate.fleet_arrival('2392.07.01', _IDLE['movement_manager']) is None
    assert gamestate.fleet_arrival('2392.07.01', _MOVING['movement_manager']) == '2392.08.15'
    rows = actions_alerts.our_war_fleets(_snap(_IDLE))
    assert rows and rows[0]['arrives'] is None


def test_war_watch_uses_the_idle_aware_arrival():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[2] / '.claude/skills/stellaris-minister/scripts/war_watch.py').read_text(encoding='utf-8')
    assert 'fleet_arrival(' in src and '(mm.get("path") or {}).get("date")' not in src
    assert 'hp from the save of' in src


def test_dropped_move_under_the_aggressive_stance_order_says_so_and_how_to_retry():
    # minister 2457.09: 727 / Tsunami (aggressive, at Avar with hostile planet 63): rc=1, then the save held this order
    f = dict(_IDLE, fleet_stance='aggressive', current_order={'aggressive_stance_fleet_order': {
        'target': '4294967295', 'bombard_target': '4294967295', 'return_coordinate': {'target': {'type': '2', 'id': '63'}},
        'can_reach': 'yes'}})
    r = actions_fleets.move_post_check(_snap(f), fleet_id=17, dst='301', append=False, reasons=[])
    g = r['game_order']
    assert g['order'] == 'aggressive_stance_fleet_order' and g['fleet_stance'] == 'aggressive' and g['returns_to'] == 'planet 63'
    assert 'target' not in g  # 4294967295 = none
    w = r['order_dropped_warning']
    assert 'current order: aggressive_stance_fleet_order' in w and 'attack_fleet' in w and 'TODO(RE)' in w
    # minister 2458.03: the passive recipe failed (no order at all, 55 days); it is withdrawn, game_order is still echoed
    assert 'passive FIRST' not in w and 'stance did not help' in w
    r = actions_fleets.move_post_check(_snap(_IDLE), fleet_id=17, dst='301', append=False, reasons=[])
    assert r['game_order']['order'] is None and 'fleet_stance' in r['game_order']
    assert 'no current order' in r['order_dropped_warning'] and 'attack_fleet' in r['order_dropped_warning']
