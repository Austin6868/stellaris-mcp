"""Archaeological sites (minister 2258, campaign 9): a dig site lay in our space and no action listed it or sent a ship.
Save facts (2258.02 dump): archaeological_sites.sites.N = location {type=2 planet, id}, type, index = the stage being dug
(= the number of stages once finished), clues, days_left, difficulty, excavator_fleet (4294967295 = nobody), visible_to =
the countries that know the site. The order key comes from the program's strings, not from a save yet."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))
sys.path.insert(0, str(ROOT / '.claude' / 'skills' / 'stellaris-minister' / 'scripts'))

import tick_lib as T  # noqa: E402
from stellaris_mcp import actions_core, actions_digs, actions_fleets, actions_government, actions_reports, config  # noqa: E402

NONE = '4294967295'


def _site(planet, kind='site_a', index='0', fleet=NONE, visible=('0',), loc_type='2'):
    r = {'location': {'type': loc_type, 'id': planet}, 'last_excavator_country': NONE, 'excavator_fleet': fleet, 'type': kind,
         'index': index, 'clues': '2', 'last_roll': '0', 'days_left': '90', 'difficulty': '1'}
    return {**r, 'visible_to': list(visible)} if visible else r


class _Snap:
    date = '2258.02.02'

    def __init__(self, order=None):
        self.sites = {
            '1': _site('13', visible=('12',)),            # known to somebody else only
            '2': _site('13', visible=()),                 # known to nobody
            '5': _site('11', index='3'),                  # finished: index = stages
            '7': _site('21'),                             # not our system
            '8': _site('11'),
        }
        self.order = order or {}

    def player_country_id(self):
        return 0

    def country(self, _cid=None):
        return '0', {'events': {}, 'government': {'council_agenda': 'x'}}

    def system_owner_map(self):
        return {'1': '0', '2': '4'}

    def fleets_of(self, _cid):
        return [{'fleet_id': 1, 'name': 'Columbus', 'class': 'shipclass_science_ship', 'system': 'S1'},
                {'fleet_id': 372, 'name': 'Explorer', 'class': 'shipclass_science_ship', 'system': 'S2'},
                {'fleet_id': 5, 'name': 'Navy', 'class': 'shipclass_military', 'system': 'S1'}]

    def _section(self, name):
        pl = {'11': {'coordinate': {'origin': '1'}, 'name': 'Home I'}, '13': {'coordinate': {'origin': '1'}, 'name': 'Secret II'},
              '21': {'coordinate': {'origin': '2'}, 'name': 'Far I'}}
        return {'archaeological_sites': {'sites': self.sites}, 'planets': {'planet': pl},
                'leaders': {'7': {'class': 'scientist', 'level': '3', 'location': {'type': 'ship', 'id': '1'}}},
                'fleet': {'1': {'ships': ['1'], 'current_order': self.order}, '372': {'ships': ['1611']}}}.get(name, {})

    def _system_name(self, sid):
        return f'System {sid}'

    def _leader_name(self, lid):
        return f'Leader {lid}'


class _Pipe:
    def __init__(self, refuse=()):
        self.calls, self.refuse = [], set(refuse)

    def request(self, op, **kw):
        self.calls.append((op, kw))
        if kw.get('fleet_id') in self.refuse or (kw.get('fleet_id'), kw.get('site_id')) in self.refuse:
            return {'ok': True, 'game_ok': False, 'output': 'game rejected the dig order: Needs a scientist'}
        return {'ok': True, 'game_ok': True, 'output': 'accepted'}


def _ctx(s, pipe=None):
    return SimpleNamespace(snapshot=lambda *_a, **_k: s, pipe=lambda: pipe)


@pytest.fixture(autouse=True)
def _files(monkeypatch):
    monkeypatch.setattr(actions_digs, '_site_stages', lambda: {'site_a': 3})


def test_list_names_only_open_sites_we_know():
    out = actions_digs._list_dig_sites(_ctx(_Snap(), _Pipe()))
    rows = {r['site_id']: r for r in out['sites']}
    assert list(rows) == [8, 7], 'ours first; a finished site and sites we do not know of are left out'
    assert rows[8]['ours'] is True and rows[7]['ours'] is False
    assert (rows[8]['stage'], rows[8]['stages'], rows[8]['difficulty'], rows[8]['clues']) == (1, 3, 1, 2)
    assert rows[8]['planet_id'] == 11 and rows[8]['system'] == 'System 1'
    assert out['finished'] == 1
    assert 'Secret' not in repr(out)


def test_ships_are_checked_by_dry_run_only_and_refusals_are_shown():
    p = _Pipe(refuse=[372, (1, 7)])
    out = actions_digs._list_dig_sites(_ctx(_Snap(), p))
    rows = {r['site_id']: r for r in out['sites']}
    assert rows[8]['ships'] == [{'fleet_id': 1, 'scientist_level': 3}]
    assert rows[7]['refused'] == {'Needs a scientist': [1]} and out['refused_everywhere'] == {372: 'Needs a scientist'}
    assert p.calls and all(op == 'fleet_excavate_site' and kw['dry_run'] is True for op, kw in p.calls)
    assert {kw['site_id'] for _op, kw in p.calls} == {7, 8}


def test_a_site_being_dug_says_by_whom_without_naming_a_foreign_fleet():
    s = _Snap()
    s.sites['8']['excavator_fleet'], s.sites['7']['excavator_fleet'] = '1', '9999'
    rows = {r['site_id']: r for r in actions_digs._list_dig_sites(_ctx(s, _Pipe()))['sites']}
    assert rows[8]['dug_by'] == 1 and rows[7]['dug_by'] == 'another empire' and '9999' not in repr(rows)


def test_a_site_that_is_not_on_a_planet_is_listed_without_a_made_up_place():
    s = _Snap()
    s.sites = {'9': _site('44', loc_type='7')}
    (r,) = actions_digs._list_dig_sites(_ctx(s, _Pipe()))['sites']
    assert r['site_id'] == 9 and 'planet_id' not in r and r['ours'] is False


def test_one_visible_country_is_read_as_well_as_a_list():
    s = _Snap()
    s.sites = {'8': {**_site('11'), 'visible_to': '0'}}
    assert [r['site_id'] for r in actions_digs._known_sites(s)[0]] == [8]


def test_order_passes_append_and_dry_run():
    p = _Pipe()
    r = actions_digs._excavate_site(_ctx(_Snap(), p), 1, 8, append=True, dry_run=True)
    assert r['ok'] and r['dry_run'] is True and r['scientist_level'] == 3 and r['planet']
    assert p.calls == [('fleet_excavate_site', {'fleet_id': 1, 'site_id': 8, 'append': True, 'dry_run': True})]


@pytest.mark.parametrize('site', [1, 2, 99])
def test_a_site_we_do_not_know_is_refused_with_the_same_words_as_one_that_does_not_exist(site):
    p = _Pipe()
    r = actions_digs._excavate_site(_ctx(_Snap(), p), 1, site)
    assert not r['ok'] and r['refused_by_tool'] and p.calls == []
    assert r['output'].replace(f'site {site} ', 'site N ') == actions_digs._excavate_site(_ctx(_Snap(), p), 1, 12345)['output'].replace('site 12345 ', 'site N ')


def test_a_finished_site_is_refused_by_the_tool():
    p = _Pipe()
    assert not actions_digs._excavate_site(_ctx(_Snap(), p), 1, 5)['ok'] and p.calls == []


def test_an_order_is_compared_before_and_after():
    assert actions_core._FACT_GROUPS_BY_ACTION['excavate_site'] == ('fleets',)


def test_waiting_sites_are_ours_and_quiet_while_a_ship_digs():
    w = actions_digs.digs_waiting(_Snap())
    assert [r['site_id'] for r in w] == [8]
    assert actions_digs.digs_waiting(_Snap({'excavate_archaeological_site_fleet_order': {'site': '8'}})) == []
    s = _Snap()
    s.sites['8']['excavator_fleet'] = '1'
    assert actions_digs.digs_waiting(s) == []


def test_waiting_sites_need_a_scientist_aboard():
    s = _Snap()
    real = s._section
    s._section = lambda n: {} if n == 'leaders' else real(n)
    assert actions_digs.digs_waiting(s) == []


def test_idle_report_and_peacetime_alerts_say_that_a_site_waits(monkeypatch):
    monkeypatch.setattr(actions_fleets, '_fleet_orders', lambda ctx, **kw: {'fleets': []})
    monkeypatch.setattr(actions_government, 'agenda_live', lambda ctx: {'ready': 0})
    rep = actions_reports._idle_report(_ctx(_Snap()))
    (item,) = [t for t in rep['todo'] if t['what'] == 'dig_sites_waiting']
    assert 'excavate_site' in item['hint'] and item['name']
    assert not [e for e in rep['errors'] if e.startswith('dig sites')]
    (alert,) = [a for a in T.alerts({'idle_report': {'todo': [item]}}) if 'dig' in a['key']]
    assert alert['domain'] == 'science' and 'None' not in alert['text'] and 'list_dig_sites' in alert['drill']


def test_stages_are_read_from_the_game_files(monkeypatch, tmp_path):
    monkeypatch.undo()
    d = tmp_path / 'common' / 'archaeological_site_types'
    d.mkdir(parents=True)
    (d / '00.txt').write_text('site_a = {\n stages = 3\n stage = { difficulty = 1 }\n}\nsite_b = { stages = 6 }\n', encoding='utf-8')
    (d / '99_README_ARC_SITES.txt').write_text('# site_c = { stages = 4 }\n', encoding='utf-8')
    monkeypatch.setattr(config, 'GAME_DIR', tmp_path)
    monkeypatch.setattr(actions_digs, '_STAGES', {})
    assert actions_digs._site_stages() == {'site_a': 3, 'site_b': 6}


def test_a_site_type_we_cannot_read_stays_in_the_list(monkeypatch):
    monkeypatch.setattr(actions_digs, '_site_stages', lambda: {})
    rows, finished = actions_digs._known_sites(_Snap())
    assert {r['site_id'] for r in rows} == {5, 7, 8} and finished == 0 and all(r['stages'] is None for r in rows)


def test_a_bridge_that_could_not_ask_is_not_shown_as_a_refusal():
    """Seen live 2026-12-18: with the bridge not attached, its own error stood under `refused` as if the game had said it."""
    class Down(_Pipe):
        def request(self, op, **kw):
            self.calls.append((op, kw))
            return {'ok': False, 'game_ok': False, 'output': '', 'error': 'main-thread dispatcher not installed'}
    p = Down()
    out = actions_digs._list_dig_sites(_ctx(_Snap(), p))
    assert [r['site_id'] for r in out['sites']] == [8, 7] and 'refused_everywhere' not in out
    for r in out['sites']:
        assert r['ships'] is None and 'refused' not in r and 'dispatcher' in r['not_asked']
    assert len(p.calls) == 1, 'the same answer would come back for every ship'
