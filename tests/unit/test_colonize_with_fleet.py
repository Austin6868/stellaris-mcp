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
            return {'41': {'movement_manager': {'coordinate': {'origin': '1'}}}}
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
