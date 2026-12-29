"""Minister 2203.02: a colony ship built with plain `build kind=ship ship_size=colonizer` could not be sent to a planet, and a
planet outside our borders came back with a generic refusal. colonize fleet_id=... sends a ship we have (native op
fleet_colonize = the right-click Colonize command); a planet whose system is not ours is refused by the tool, dry run too."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_shipyard_cancel as sc  # noqa: E402

from stellaris_mcp import actions_expansion, actions_fleets  # noqa: E402


class _Snap(sc._Snap):
    def fleets_of(self, _cid, **_kw):
        return [{'fleet_id': 41, 'name': 'Colony Ship', 'class': 'shipclass_colonizer'},
                {'fleet_id': 5, 'name': 'Navy', 'class': 'shipclass_military'}]

    def _section(self, name):
        if name == 'fleet':
            return {'41': {'movement_manager': {'coordinate': {'origin': '1'}}, 'ships': ['1453']}}
        if name == 'ships':
            return {'1453': {'colonization_data': {'species': '16777220'}}}
        if name == 'planets':
            pl = dict(super()._section('planets')['planet'])
            pl['8000'] = {'name': 'Outside', 'coordinate': {'origin': '12'}}
            return {'planet': pl}
        return super()._section(name)


class _Pipe:
    def __init__(self, ok=True):
        self.ok, self.calls = ok, []

    def request(self, op, **kw):
        self.calls.append((op, kw))
        return {'game_ok': self.ok, 'output': 'game accepts' if self.ok else 'game rejected the colonize order: x'}


class _Ctx:
    def __init__(self, snap, pipe):
        self.s, self.p = snap, pipe

    def snapshot(self, _age=None):
        return self.s

    def pipe(self):
        return self.p


@pytest.fixture(autouse=True)
def _rate(monkeypatch):
    monkeypatch.setattr(actions_fleets, 'colony_flight_rate', lambda s, tc=None: (2.0, 'test rate'))
    monkeypatch.setattr(actions_expansion, 'live_game_date', lambda: None)  # no console in the unit tests


def test_fleet_id_sends_the_ship_we_have():
    p = _Pipe()
    r = actions_expansion._colonize(_Ctx(_Snap(), p), 6260, fleet_id=41, dry_run=True)
    assert r['ok'] and r['fleet_id'] == 41 and r['dry_run'] is True
    assert p.calls == [('fleet_colonize', {'fleet_id': 41, 'planet_id': 6260, 'append': False, 'dry_run': True})]


def test_append_is_passed_on():
    p = _Pipe()
    actions_expansion._colonize(_Ctx(_Snap(), p), 6260, fleet_id=41, append=True)
    assert p.calls[0][1]['append'] is True and p.calls[0][1]['dry_run'] is False


def test_the_games_refusal_text_comes_back():
    r = actions_expansion._colonize(_Ctx(_Snap(), _Pipe(ok=False)), 6260, fleet_id=41, dry_run=True)
    assert not r['ok'] and 'rejected' in r['output']


def test_a_fleet_that_is_not_a_colony_ship_is_refused_by_the_tool():
    p = _Pipe()
    with pytest.raises(ValueError, match='not a colony ship.*41'):
        actions_expansion._colonize(_Ctx(_Snap(), p), 6260, fleet_id=5, dry_run=True)
    with pytest.raises(ValueError, match='not one of ours'):
        actions_expansion._colonize(_Ctx(_Snap(), p), 6260, fleet_id=999, dry_run=True)
    assert p.calls == []


def test_build_parameters_do_not_mix_with_fleet_id():
    with pytest.raises(ValueError, match='do not apply'):
        actions_expansion._colonize(_Ctx(_Snap(), _Pipe()), 6260, fleet_id=41, species_id=3)


@pytest.mark.parametrize('fleet_id', [None, 41])
@pytest.mark.parametrize('dry_run', [True, False])
def test_a_planet_outside_our_borders_is_refused_in_so_many_words(fleet_id, dry_run):
    p = _Pipe()
    r = actions_expansion._colonize(_Ctx(_Snap(), p), 8000, fleet_id=fleet_id, dry_run=dry_run)
    assert not r['ok'] and r['refused_by_tool'] and 'not in our borders' in r['output'] and 'outpost' in r['output']
    assert p.calls == []


class _Empty(_Snap):
    """Minister 2205.11 / 2206.12: ship 1453 built with build kind=ship ship_size=colonizer, no colonization_data."""
    def _section(self, name):
        if name == 'ships':
            return {'1453': {'name': 'Colony Ship'}}
        return super()._section(name)


@pytest.mark.parametrize('dry_run', [True, False])
def test_a_colony_ship_without_colonists_is_refused(dry_run):
    p = _Pipe()
    r = actions_expansion._colonize(_Ctx(_Empty(), p), 6260, fleet_id=41, dry_run=dry_run)
    assert not r['ok'] and r['refused_by_tool'] and r['ships_without_colonists'] == [1453]
    assert 'no colonists' in r['output'] and 'species_id' in r['output'] and 'disband' in r['output']
    assert p.calls == []


def test_a_ship_missing_from_the_ships_section_is_not_counted_as_empty():
    class _NoShips(_Snap):
        def _section(self, name):
            return {} if name == 'ships' else super()._section(name)
    assert actions_expansion.colonists_missing(_NoShips(), 41) == []


def test_a_real_order_asks_for_the_read_back():
    r = actions_expansion._colonize(_Ctx(_Snap(), _Pipe()), 6260, fleet_id=41)
    assert r['post_check'] == {'check': 'colonize_fleet', 'fleet_id': 41, 'planet_id': 6260}
    assert 'post_check' not in actions_expansion._colonize(_Ctx(_Snap(), _Pipe()), 6260, fleet_id=41, dry_run=True)


class _Fleet:
    def __init__(self, f):
        self.f = f

    def _section(self, name):
        return {'41': self.f} if name == 'fleet' else {}


@pytest.mark.parametrize('fleet', [
    {'current_order': {'colonize_planet_order': {'planet': '6260'}}},
    {'order': [{'move_order': {}}, {'sub_order': {'colonize_planet_order': {}}}]},
    {'auto_movement': {'auto_move_target': '6260'}},
])
def test_post_check_reads_the_order_back(fleet):
    assert 'read_back_confirmed' in actions_expansion.colonize_fleet_post_check(_Fleet(fleet), 41, 6260)


@pytest.mark.parametrize('fleet', [{}, {'current_order': {'move_order': {}}}, {'auto_movement': {'auto_move_target': '7'}}])
def test_post_check_names_a_dropped_order(fleet):
    r = actions_expansion.colonize_fleet_post_check(_Fleet(fleet), 41, 6260)
    assert 'dropped' in r['order_dropped_warning']


def test_post_check_is_registered():
    from stellaris_mcp import actions_core
    assert actions_core._POST_CHECKS['colonize_fleet'] == ('actions_expansion', 'colonize_fleet_post_check')


def test_the_arrival_date_counts_from_the_live_date_not_the_snapshot(monkeypatch):
    base = actions_expansion._colonize(_Ctx(_Snap(), _Pipe()), 6260, fleet_id=41, dry_run=True)
    monkeypatch.setattr(actions_expansion, 'live_game_date', lambda: '2499.01.01')
    live = actions_expansion._colonize(_Ctx(_Snap(), _Pipe()), 6260, fleet_id=41, dry_run=True)
    assert base.get('arrival_date') and live.get('arrival_date') and live['arrival_date'] > base['arrival_date']
    assert live['arrival_date'] >= '2499.01.01'


def test_build_ship_refuses_a_colony_ship_design(monkeypatch):
    from stellaris_mcp import actions_planets

    class _P:
        def build_ship(self, *a, **k):
            raise AssertionError('must not reach the game')

    class _C:
        def pipe(self):
            return _P()

        def snapshot(self, _age=None):
            return None

    monkeypatch.setattr(actions_planets, '_designs_of', lambda s: [(7, 'corvette'), (9, 'colonizer')])
    monkeypatch.setattr(actions_planets, '_queued_count', lambda *a: 0)
    for kw in ({'ship_size': 'colonizer'}, {'design_id': 9}):
        with pytest.raises(ValueError, match='without colonists.*species_id'):
            actions_planets._build(_C(), 'ship', starbase_id=1, dry_run=True, **kw)
