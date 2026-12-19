"""Habitability of uncolonised planets (minister 2265, campaign 9): list_colony_targets gave only a climate guess, so a choice
between species could not be made. The bridge now asks the game for the number its own planet view shows (op `habitability`,
raw 100000 = 100%). It is asked only for bodies we surveyed, and an older core falls back to the guess and says so."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import actions_expansion as X  # noqa: E402
from stellaris_mcp import actions_planets as PL  # noqa: E402
from stellaris_mcp.pipe import PipeClient  # noqa: E402


class _Pipe:
    """Answers the habitability op from a table; None = a core without the op."""

    def __init__(self, table, colonizable=()):
        self.table, self.colonizable, self.asked = table, set(colonizable), []

    def habitability(self, pairs):
        self.asked += list(pairs)
        if self.table is None:
            return {'ok': False, 'error': 'unknown op'}
        return {'ok': True, 'results': {f'{p}:{sp}': {'ok': (p, sp) in self.table, 'raw': self.table.get((p, sp), 0), 'msg': ''}
                                        for p, sp in pairs}}

    def build_dry_batch(self, kind, keys, **ids):
        return {'ok': True, 'results': {str(k): {'ok': int(k) in self.colonizable} for k in keys}}


def _planet(cls='pc_ocean', system='1', by='0'):
    return {'planet_class': cls, 'planet_size': '20', 'coordinate': {'origin': system}, 'surveyed_by': by, 'name': cls}


class _Snap:
    date = '2265.06.02'

    def __init__(self, planets):
        self.planets = planets
        self.gs = SimpleNamespace(section=self._section)

    def _section(self, name):
        return {'planets': {'planet': self.planets}, 'species_db': {'7': {'name': 'Human'}, '8': {'name': 'Blorg'}},
                'galactic_object': {'1': {'planet': list(self.planets)}}}.get(name, {})

    def country(self, _cid=None):
        return '0', {'founder_species_ref': '7'}

    def countries(self):
        return {}

    def player_country_id(self):
        return '0'

    def planet_surveyed_hint(self, p):
        return bool(p.get('surveyed_by'))

    def planet_first_surveyed_by_other(self, p):
        return bool(p.get('surveyed_by')) and p['surveyed_by'] != '0'

    def fallen_empire_text(self, _sid):
        return None

    def _system_name(self, sid):
        return f'S{sid}'


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setattr(X, '_our_species', lambda s: {'7': 100.0, '8': 50.0})
    monkeypatch.setattr(X, '_colonizer_designs', lambda s: [1])
    monkeypatch.setattr(X, '_visible_systems', lambda s, n: {'1': 2, '2': 3})
    monkeypatch.setattr(X, '_known_systems', lambda s: {'1', '2'})
    monkeypatch.setattr(X, '_system_owners', lambda s: {})
    monkeypatch.setattr(X, '_planet_climates', lambda: {'pc_ocean': 'wet', 'pc_desert': 'dry'})
    monkeypatch.setattr(X, '_planet_label', lambda p: p['name'])
    monkeypatch.setattr(X, '_planet_deposits', lambda s, p: [])
    monkeypatch.setattr(X, '_deposit_defs', dict)
    monkeypatch.setattr(X, '_survey_activity', lambda s: {})
    monkeypatch.setattr(X, '_game_survey_status', lambda ctx, s, sids: {str(x): None for x in sids})
    monkeypatch.setattr(X, '_habitability_guess',
                        lambda sp, cls: '同气候（约 60%）' if cls == 'pc_ocean' else '不同气候（约 20%）')

    def make(planets, pipe):
        snap = _Snap(planets)
        return SimpleNamespace(snapshot=lambda _age=0: snap, pipe=lambda: pipe)
    return make


def test_pairs_go_out_in_chunks_the_bridge_accepts(monkeypatch):
    calls = []
    c = PipeClient.__new__(PipeClient)
    monkeypatch.setattr(c, 'request', lambda op, **kw: calls.append(kw['pairs'].split(',')) or
                        {'ok': True, 'results': {k: {'ok': True, 'raw': 1, 'msg': ''} for k in calls[-1]}}, raising=False)
    r = c.habitability([(i, 7) for i in range(2300)])
    assert [len(x) for x in calls] == [1000, 1000, 300]
    assert r['ok'] and len(r['results']) == 2300 and calls[0][0] == '0:7'


def test_each_species_of_a_target_carries_the_number_of_the_game(world):
    pipe = _Pipe({(10, 7): 40000, (10, 8): 85000}, colonizable=[10])
    r = X._list_colony_targets(world({'10': _planet()}, pipe), species='all')
    opts = {o['species_id']: o for o in r['targets'][0]['species_options']}
    assert opts[7]['habitability'] == 0.4 and opts[8]['habitability'] == 0.85
    assert r['habitability_source'] == 'game'


def test_an_older_core_leaves_the_guess_and_says_so(world):
    r = X._list_colony_targets(world({'10': _planet()}, _Pipe(None, colonizable=[10])))
    o = r['targets'][0]['species_options'][0]
    assert o['habitability'] is None and o['habitability_guess'].startswith('同气候')
    assert r['habitability_source'].startswith('guess')


def test_a_system_to_claim_first_is_judged_by_the_number_too(world):
    # the climate guess alone would drop the desert, the game says 80%
    pipe = _Pipe({(10, 7): 30000, (11, 7): 80000})
    r = X._list_colony_targets(world({'10': _planet(), '11': _planet('pc_desert', '2')}, pipe))
    rows = r['need_outpost_first']
    assert [(x['planet_id'], x['species_options'][0]['habitability']) for x in rows] == [(11, 0.8), (10, 0.3)]


def test_a_body_another_empire_surveyed_first_is_not_asked(world, monkeypatch):
    pipe = _Pipe({(10, 7): 30000})
    ctx = world({'10': _planet(by='5')}, pipe)
    r = X._list_colony_targets(ctx)
    assert pipe.asked == [] and r['need_outpost_first'][0]['species_options'][0]['habitability'] is None
    # ... unless the game itself says we surveyed the system
    monkeypatch.setattr(X, '_game_survey_status', lambda ctx, s, sids: {str(x): True for x in sids})
    r = X._list_colony_targets(ctx)
    assert pipe.asked == [(10, 7)] and r['need_outpost_first'][0]['species_options'][0]['habitability'] == 0.3


def test_system_survey_shows_the_number_only_for_bodies_we_surveyed(world):
    pipe = _Pipe({(10, 7): 70000, (11, 7): 70000, (12, 7): 70000})
    r = X._system_survey(world({'10': _planet(), '11': _planet(by=None), '12': _planet(by='5')}, pipe), 1)
    rows = {p['planet_id']: p for p in r['planets']}
    assert rows[10]['habitability'] == 0.7
    assert 'habitability' not in rows[11] and rows[12].get('habitability') is None
    assert pipe.asked == [(10, 7)]


def test_growth_levers_names_the_species_behind_the_lowest_habitability():
    groups = [{'key': {'species': '7'}, 'habitability': '0.8', 'size': '300'}, {'key': {'species': '8'}, 'habitability': '0.3', 'size': '100'},
              {'key': {'species': '7'}, 'habitability': '0.8', 'size': '50'}, {'key': {'species': '8'}, 'size': '10'}]
    rows = PL._habitability_by_species(groups, {'7': {'name': 'Human'}, '8': {'name': 'Blorg'}})
    assert [(r['species_id'], r['habitability'], r['pops']) for r in rows] == [(8, 0.3, 110), (7, 0.8, 350)]
