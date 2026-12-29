"""A station target that a constructor is already building / has queued is marked, not offered as unbuilt
(minister 2215.06: tick.py's STATIONS line listed planet 4856 although it sat in fleet 409's queue - the game's dry run
accepts a second order for the same planet, so the list invited a duplicate)."""
from pathlib import Path

from stellaris_mcp import actions_alerts as A
from stellaris_mcp import actions_expansion as E


def order(pid, cls, oid):
    return {'build_orbital_station_order': {'deposit_holder': {'type': '0', 'id': pid}, 'order_id': oid, 'class': cls}}


FLEETS = {
    '409': {'ship_class': 'shipclass_constructor', 'name': {'key': 'Amazon'},
            'current_order': order('20', 'shipclass_research_station', '1'),
            'order': [order('10', 'shipclass_mining_station', '2'), order('30', 'shipclass_outpost_station', '3')]},
    '2': {'ship_class': 'shipclass_constructor', 'name': {'key': 'Nile'}},
}
PLANETS = {str(p): {'name': {'key': f'P{p}'}, 'deposits': [str(p)]} for p in (10, 11, 20)}


class Snap:
    date = '2215.06.03'

    def player_country_id(self):
        return 0

    def country(self, _cid):
        return '0', {'fleets_manager': {'owned_fleets': [{'fleet': '409'}, {'fleet': '2'}]}}

    def fleets_of(self, _cid):
        return [{'fleet_id': k, 'class': 'shipclass_constructor'} for k in ('2', '409')]

    def owned_system_ids(self):
        return ['5']

    def _system_name(self, sid):
        return 'Sol'

    def _section(self, name):
        return {'fleet': FLEETS, 'planets': {'planet': PLANETS}, 'galactic_object': {'5': {'planet': [10, 11, 20]}},
                'deposit': {'10': {'type': 'd_minerals_2'}, '11': {'type': 'd_energy_3'}, '20': {'type': 'd_physics_2'}}}.get(name, {})


class Pipe:
    def request(self, op, **kw):
        return {'game_ok': True, 'output': 'ok'}  # the game's dry run accepts a planet that is already queued


class Ctx:
    def snapshot(self, max_age=0):
        return Snap()

    def pipe(self):
        return Pipe()


def test_station_orders_by_planet_reads_building_and_queued():
    got = A.station_orders_by_planet(Snap())
    assert set(got) == {'10', '20'}  # the outpost order is not a mining / research station
    assert got['10'] == {'fleet_id': '409', 'fleet': 'Amazon', 'state': 'queued', 'order_id': '2'}
    assert got['20']['state'] == 'building'


def test_list_station_targets_marks_targets_already_ordered():
    r = E._list_station_targets(Ctx())
    by = {t['planet_id']: t for t in r['targets']}
    assert set(by) == {10, 11, 20}
    assert by[10]['ordered']['fleet_id'] == '409' and by[10]['ordered']['state'] == 'queued'
    assert by[20]['ordered']['state'] == 'building' and 'ordered' not in by[11]
    assert r['already_ordered'] == 2 and r['free_targets'] == 1


def test_build_station_warns_about_a_duplicate_order():
    assert 'Amazon' in E._build_station(Ctx(), 2, 10, dry_run=True)['duplicate_warning']
    assert 'duplicate_warning' not in E._build_station(Ctx(), 2, 11, dry_run=True)


def test_tick_script_leaves_ordered_targets_out_of_the_unbuilt_line():
    src = (Path(__file__).parents[2] / '.claude/skills/stellaris-minister/scripts/tick_lib.py').read_text(encoding='utf-8')
    assert "x.get('ordered')" in src


class RefusingPipe:
    def request(self, op, **kw):  # the game refuses a planet a constructor has claimed (live 2215.07.01, 2215.09.01)
        claimed = kw.get('target_id') in (10, 20)
        return {'game_ok': not claimed, 'output': 'Another Ship is performing or has finished performing this order.' if claimed else 'ok'}


class RefusingCtx(Ctx):
    def pipe(self):
        return RefusingPipe()


def test_ordered_stations_are_counted_when_the_game_refuses_them():
    """Minister 2215.09.01: fleet 2 was building one station with six queued, fleet 409 had one more; the tick said
    '0 more already building / queued' because the count only covered targets the game's dry run let through."""
    r = E._list_station_targets(RefusingCtx())
    assert [t['planet_id'] for t in r['targets']] == [11]
    assert r['free_targets'] == 1 and r['already_ordered'] == 2
    so = r['stations_ordered']
    assert (so['building'], so['queued'], so['total']) == (1, 1, 2)
    assert {(x['planet_id'], x['state'], x['fleet_id']) for x in so['planets']} == {(10, 'queued', '409'), (20, 'building', '409')}


def test_tick_script_prints_the_ordered_station_count_from_the_orders():
    src = (Path(__file__).parents[2] / '.claude/skills/stellaris-minister/scripts/tick_lib.py').read_text(encoding='utf-8')
    assert 'stations_ordered' in src


def test_station_shortfall_reads_a_price_only_refusal():
    assert E.station_shortfall('game rejected the build order: Lacking |1 37') == 37
    assert E.station_shortfall('Lacking 12.5') == 12.5
    # another reason in front: not a site to save up for
    assert E.station_shortfall('game rejected the build order: This star is within a system that has not been '
                               'discovered. Lacking |1 210') is None
    assert E.station_shortfall('Another Ship is performing or has finished performing this order.') is None
    assert E.station_shortfall(None) is None


class PoorPipe:
    def request(self, op, **kw):  # minister 2212.02.23: minerals short, the game refused every site for the price
        return {'game_ok': False, 'output': 'game rejected the build order: Lacking |1 37'}


class PoorCtx(Ctx):
    def pipe(self):
        return PoorPipe()


def test_unaffordable_sites_are_listed_with_their_shortfall():
    """Minister 2212.02.23: list_station_targets came back empty while minerals were short, so the tick showed no
    sites to save up for."""
    r = E._list_station_targets(PoorCtx())
    by = {t['planet_id']: t for t in r['targets']}
    assert set(by) == {10, 11, 20}
    assert all(t['affordable'] is False and t['short_by'] == 37 for t in by.values())
    assert r['unaffordable'] == 3 and r['free_targets'] == 1 and r['free_affordable'] == 0


def test_tick_script_marks_short_sites():
    src = (Path(__file__).parents[2] / '.claude/skills/stellaris-minister/scripts/tick_lib.py').read_text(encoding='utf-8')
    assert "short_by" in src
