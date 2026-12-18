"""queue_stations (minister, 2246.07): the game's constructor automation sat idle for over a year with four unbuilt station
planets in range, each of which the game accepted as a manual order, so the minister ordered them one by one. One call now
Shift-queues the free station targets on a constructor, nearest first, through the ordinary build order, and stops where the
minerals end (the game drops a queued build without a message when the stock is short at its start)."""
import pytest

from stellaris_mcp import actions_alerts as A
from stellaris_mcp import actions_expansion as E


def build(pid, oid, cls='shipclass_mining_station'):
    return {'build_orbital_station_order': {'deposit_holder': {'type': '0', 'id': str(pid)}, 'order_id': str(oid), 'class': cls}}


def fleet(cls='shipclass_constructor', at='1', **kw):
    return {'ship_class': cls, 'name': {'key': 'C'}, 'movement_manager': {'coordinate': {'origin': at}}, **kw}


# a line of systems 1 - 2 - 3 - 4, one station planet in each (10, 20, 30, 40); system 9 is ours but not connected
SYSTEMS = {'1': {'planet': [10], 'hyperlane': [{'to': '2'}]}, '2': {'planet': [20], 'hyperlane': [{'to': '1'}, {'to': '3'}]},
           '3': {'planet': [30], 'hyperlane': [{'to': '2'}, {'to': '4'}]}, '4': {'planet': [40], 'hyperlane': [{'to': '3'}]},
           '9': {'planet': [90]}}
PLANETS = {str(p): {'name': {'key': f'P{p}'}, 'deposits': [str(p)], 'coordinate': {'origin': str(p // 10)}} for p in (10, 20, 30, 40, 90)}


class Snap:
    date = '2252.03.03'

    def __init__(self, fleets, minerals):
        self.fleets, self.minerals = fleets, minerals

    def player_country_id(self):
        return 0

    def country(self, _cid):
        return '0', {'fleets_manager': {'owned_fleets': [{'fleet': k} for k in self.fleets]},
                     'modules': {'standard_economy_module': {'resources': {'minerals': str(self.minerals)}}}}

    def fleets_of(self, _cid):
        return [{'fleet_id': k, 'class': f['ship_class'], 'name': 'C'} for k, f in self.fleets.items()]

    def owned_system_ids(self):
        return list(SYSTEMS)

    def _system_name(self, sid):
        return f'S{sid}'

    def _section(self, name):
        return {'fleet': self.fleets, 'planets': {'planet': PLANETS}, 'galactic_object': SYSTEMS,
                'deposit': {k: {'type': 'd_physics_2' if k == '30' else 'd_minerals_2'} for k in PLANETS}}.get(name, {})


class Pipe:
    def __init__(self, refuse=()):
        self.refuse, self.sent = set(refuse), []

    def request(self, op, **kw):
        assert op == 'fleet_target_order' and kw['order'] == 'build'
        if kw['target_id'] in self.refuse:
            return {'game_ok': False, 'output': 'no route'}
        if not kw.get('dry_run'):
            self.sent.append((kw['fleet_id'], kw['target_id'], kw['kind'], kw['append']))
        return {'game_ok': True, 'output': 'ok'}


class Ctx:
    def __init__(self, fleets, minerals=1000, refuse=(90,)):
        self.s, self.p = Snap(fleets, minerals), Pipe(refuse)

    def snapshot(self, _age=0):
        return self.s

    def pipe(self):
        return self.p


@pytest.fixture(autouse=True)
def price(monkeypatch):
    monkeypatch.setattr(A, 'civilian_station_cost', lambda: 100.0)
    monkeypatch.setattr(A, '_civ_state', lambda s: {})


def ids(rows):
    return [r['planet_id'] for r in rows]


def test_free_targets_are_queued_nearest_first_behind_the_ships_orders():
    c = Ctx({'2': fleet(at='4', current_order=build(30, 1, 'shipclass_research_station')), '5': fleet(at='1', order=build(10, 2))})
    r = E._queue_stations(c, 2)
    # the ship ends at 30 (its running build); 10 is the other ship's; the game refuses 90
    assert [(t, a) for _, t, _, a in c.p.sent] == [(20, True), (40, True)]
    assert ids(r['queued']) == [20, 40] and r['ok'] is True and r['dry_run'] is False
    assert {x['planet_id']: x['reason'] for x in r['left_out']}.keys() == {90}


def test_research_deposits_get_a_research_station():
    c = Ctx({'2': fleet(at='3')})
    E._queue_stations(c, 2, max_stations=1)
    assert c.p.sent == [(2, 30, 6, True)]


def test_dry_run_sends_nothing():
    c = Ctx({'2': fleet()})
    r = E._queue_stations(c, 2, dry_run=True)
    assert c.p.sent == [] and ids(r['queued']) == [10, 20, 30, 40] and r['dry_run'] is True


def test_the_queue_stops_where_the_minerals_end():
    """350 minerals, 100 of them already spoken for by another ship's queued station, 50 kept back: room for two."""
    c = Ctx({'2': fleet(), '5': fleet(order=build(10, 2))}, minerals=350)
    r = E._queue_stations(c, 2, keep_minerals=50)
    assert ids(r['queued']) == [20, 30]
    assert r['minerals'] == {'stock': 350.0, 'already_queued': 100.0, 'kept': 50.0, 'per_station': 100.0, 'affordable_now': 2}
    assert any(x['planet_id'] == 40 and 'minerals' in x['reason'] for x in r['left_out'])


def test_a_target_the_game_refuses_is_left_out_with_its_reason():
    c = Ctx({'2': fleet()}, refuse=(20, 90))
    r = E._queue_stations(c, 2)
    assert ids(r['queued']) == [10, 30, 40]
    assert [x['reason'] for x in r['left_out'] if x['planet_id'] == 20] == ['no route']


def test_idle_automation_is_replaced_by_the_first_order():
    c = Ctx({'2': fleet(current_order={'automate_fleet_order': {'order_id': '7'}})})
    r = E._queue_stations(c, 2, max_stations=2)
    assert [a for *_, a in c.p.sent] == [False, True]      # behind an endless automation order nothing would ever start
    assert r['automation_replaced'] is True


def test_automation_that_is_building_is_not_interrupted():
    busy = {'automate_fleet_order': {'order_id': '7', 'sub_order': build(10, 8)}}
    c = Ctx({'2': fleet(current_order=busy)})
    r = E._queue_stations(c, 2)
    assert r['ok'] is False and c.p.sent == [] and 'replace_automation' in r['output']
    assert E._queue_stations(c, 2, replace_automation=True)['ok'] is True and c.p.sent[0][3] is False


def test_only_our_construction_ships():
    c = Ctx({'3': fleet(cls='shipclass_science_ship')})
    for fid in (3, 77):
        with pytest.raises(ValueError):
            E._queue_stations(c, fid)


def test_nothing_to_build_is_not_a_success():
    r = E._queue_stations(Ctx({'2': fleet()}, minerals=20), 2)
    assert r['ok'] is False and r['queued'] == [] and r['output']


def test_a_target_without_a_hyperlane_route_comes_last_when_the_game_accepts_it():
    r = E._queue_stations(Ctx({'2': fleet()}, refuse=()), 2)
    assert ids(r['queued']) == [10, 20, 30, 40, 90] and r['queued'][-1]['jumps'] is None


def test_a_station_an_automated_ship_is_building_counts_as_ordered():
    """The automation's build sits in automate_fleet_order.sub_order; it was offered as a free target."""
    s = Snap({'2': fleet(), '5': fleet(current_order={'automate_fleet_order': {'sub_order': build(10, 8)}})}, 1000)
    assert A.station_orders_by_planet(s)['10']['state'] == 'building'


def test_a_planet_with_a_station_is_no_target_at_all(monkeypatch):
    """Live 2252.10: 129 of 161 deposit planets had their station (save: shipclass_orbital_station) and filled left_out."""
    monkeypatch.setitem(PLANETS, '20', {**PLANETS['20'], 'shipclass_orbital_station': '777'})
    r = E._queue_stations(Ctx({'2': fleet()}), 2)
    assert ids(r['queued']) == [10, 30, 40] and 20 not in ids(r['left_out'])
