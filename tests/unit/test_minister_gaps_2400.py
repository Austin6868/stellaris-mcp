"""Minister 2400.01 (campaign 9, Othari war): 1) no read-only list of the enemy systems / starbases / colonies we know, with
jumps and days from our fleets (country / galactic_object queries are fog-denied); 2) campaign_plan's eta - is it real?
(it is the game's path.date, but an idle fleet keeps a stale one); 3) war_loop printed "moved our system: 4294967295" for an
enemy fleet in hyperlane transit (our own in-transit fleets put the sentinel into 'our systems')."""
import importlib.util
from pathlib import Path

import pytest

from stellaris_mcp import actions_combat, actions_war
from stellaris_mcp.gamestate import Snapshot

TRANSIT = '4294967295'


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


def _lanes(*pairs):
    return [{'to': t, 'length': n} for t, n in pairs]


# 1 Home (ours) - 2 Mid (nobody) - 3 Brius (Othari, in sight) - 4 Dimm (Othari, discovered, out of sight) - 5 Hidden (Othari,
# never discovered, out of sight)
_SYS = {'1': {'name': {'key': 'Home'}, 'starbases': ['10'], 'planet': ['51'], 'hyperlane': _lanes(('2', 40)), 'discovery': ['0']},
        '2': {'name': {'key': 'Mid'}, 'planet': ['52'], 'hyperlane': _lanes(('1', 40), ('3', 60)), 'discovery': ['0']},
        '3': {'name': {'key': 'Brius'}, 'starbases': ['30'], 'planet': ['53'], 'hyperlane': _lanes(('2', 60), ('4', 50)),
              'discovery': ['0', '5']},
        '4': {'name': {'key': 'Dimm'}, 'starbases': ['40'], 'planet': ['54'], 'hyperlane': _lanes(('3', 50), ('5', 50)),
              'discovery': ['0', '5']},
        '5': {'name': {'key': 'Hidden'}, 'starbases': ['50'], 'planet': ['55'], 'hyperlane': _lanes(('4', 50)), 'discovery': ['5']}}


def _mm(origin, state='move_idle', **kw):
    return {'coordinate': {'origin': origin}, 'state': state, **kw}


def _snap(fleets=None, owned=None, enemy_owned=None):
    s = Snapshot.__new__(Snapshot)
    s.fog = False
    planets = {'51': {'name': {'key': 'Home'}, 'controller': '0', 'owner': '0', 'colony': '901', 'coordinate': {'origin': '1'}},
               '52': {'name': {'key': 'Mid'}, 'coordinate': {'origin': '2'}},
               '53': {'name': {'key': 'Brius'}, 'controller': '5', 'owner': '5', 'colony': '903', 'coordinate': {'origin': '3'}},
               '54': {'name': {'key': 'Dimm'}, 'controller': '5', 'owner': '5', 'colony': '904', 'coordinate': {'origin': '4'}},
               '55': {'name': {'key': 'Hidden'}, 'controller': '5', 'owner': '5', 'colony': '905', 'coordinate': {'origin': '5'}}}
    base_fleets = {'100': {'ship_class': 'shipclass_starbase', 'ships': ['1001'], 'movement_manager': _mm('1')},
                   '300': {'ship_class': 'shipclass_starbase', 'ships': ['3001'], 'movement_manager': _mm('3')},
                   '400': {'ship_class': 'shipclass_starbase', 'ships': ['4001'], 'movement_manager': _mm('4')},
                   '500': {'ship_class': 'shipclass_starbase', 'ships': ['5001'], 'movement_manager': _mm('5')}}
    base_fleets.update(fleets or {})
    s.gs = _GS({'date': '2400.01.01', 'player': [{'name': 'x', 'country': '0'}], 'galactic_object': _SYS,
                'country': {'0': {'type': 'default', 'name': {'key': 'UNE'},
                                  'relations_manager': {'relation': [{'country': '5', 'wars': ['1']}]},
                                  'fleets_manager': {'owned_fleets': [{'fleet': x} for x in ['100'] + (owned or [])]}},
                            '5': {'type': 'default', 'name': {'key': 'Othari'},
                                  'relations_manager': {'relation': [{'country': '0', 'wars': ['1']}]},
                                  'fleets_manager': {'owned_fleets': [{'fleet': x} for x in ['300', '400', '500'] + (enemy_owned or [])]}}},
                'war': {'1': {'name': {'key': 'Othari War'}, 'attackers': [{'country': '0'}], 'defenders': [{'country': '5'}]}},
                'starbase_mgr': {'starbases': {'10': {'station': '1001', 'level': 'starbase_level_starport'},
                                               '30': {'station': '3001', 'level': 'starbase_level_starhold'},
                                               '40': {'station': '4001', 'level': 'starbase_level_citadel'},
                                               '50': {'station': '5001', 'level': 'starbase_level_outpost'}}},
                'ships': {'1001': {'fleet': '100'}, '3001': {'fleet': '300'}, '4001': {'fleet': '400'}, '5001': {'fleet': '500'}},
                'fleet': base_fleets, 'planets': {'planet': planets}, 'army': {}})
    return s


# fleet 7 idle at Home; fleet 8 moving Home -> Brius (100 length in 50 days = 0.5 days per length unit)
_OUR_FLEETS = {'7': {'name': {'key': 'Home Guard'}, 'ship_class': 'shipclass_military', 'movement_manager': _mm('1')},
               '8': {'name': {'key': 'Strike'}, 'ship_class': 'shipclass_military', 'movement_manager': _mm(
                   '1', 'move_galaxy', target_coordinate={'origin': '3'},
                   path={'node': [{'coordinate': {'origin': o}} for o in ('1', '2', '3')], 'date': '2400.02.21'})}}


class _Ctx:
    def __init__(self, s):
        self.s = s

    def snapshot(self, *_a, **_k):
        return self.s


@pytest.fixture
def vision(monkeypatch):
    monkeypatch.setattr(actions_combat, '_vision', lambda _s: {'1', '2', '3'})


def test_enemy_targets_lists_known_enemy_systems_only(vision):
    r = actions_war._enemy_targets(_Ctx(_snap(_OUR_FLEETS, owned=['7', '8'])))
    assert [e['country_id'] for e in r['enemies']] == [5]
    ids = [t['system_id'] for t in r['targets']]
    assert ids == [3, 4]                                   # nearest first; Hidden (never discovered, out of sight) is left out
    brius, dimm = r['targets']
    assert brius['system'] == 'Brius' and brius['in_sight'] is True and brius['holder_id'] == 5
    assert brius['starbase'] == {'starbase_id': 30, 'level': 'starbase_level_starhold'}
    assert dimm['in_sight'] is False and dimm['starbase'] is None and 'not in sight' in dimm['starbase_note']
    assert [c['planet_id'] for c in brius['colonies']] == [53] and [c['planet_id'] for c in dimm['colonies']] == [54]


def test_enemy_targets_gives_jumps_and_days_per_fleet(vision):
    r = actions_war._enemy_targets(_Ctx(_snap(_OUR_FLEETS, owned=['7', '8'])), compact=False)
    brius, dimm = r['targets']
    assert brius['routes']['7']['jumps'] == 2 and brius['routes']['7']['length'] == 100
    assert brius['routes']['7']['days_est'] == 168        # warships' usual rate 1.68 x 100; fleet 8's short trip is no sample
    assert dimm['routes']['8']['jumps'] == 3 and dimm['routes']['8']['days_est'] == 252
    assert brius['min_jumps'] == 2 and dimm['min_jumps'] == 3


def test_enemy_targets_by_war_id_and_unknown_war(vision):
    s = _snap(_OUR_FLEETS, owned=['7', '8'])
    assert [t['system_id'] for t in actions_war._enemy_targets(_Ctx(s), war_id=1)['targets']] == [3, 4]
    r = actions_war._enemy_targets(_Ctx(s), war_id=99)
    assert r['targets'] == [] and 'war' in r['note']


def test_enemy_targets_skips_fleets_in_transit(vision):
    fl = dict(_OUR_FLEETS)
    fl['9'] = {'name': {'key': 'Lane'}, 'ship_class': 'shipclass_military', 'movement_manager': _mm(TRANSIT, 'move_galaxy')}
    r = actions_war._enemy_targets(_Ctx(_snap(fl, owned=['7', '8', '9'])), compact=False)
    assert 'error' in r['targets'][0]['routes']['9']


def test_enemy_targets_compact_names_only_the_nearest_fleet(vision):
    r = actions_war._enemy_targets(_Ctx(_snap(_OUR_FLEETS, owned=['7', '8'])))
    brius, dimm = r['targets']
    assert 'routes' not in brius
    assert brius['nearest_fleet']['fleet_id'] == 7 and brius['nearest_fleet']['jumps'] == 2
    assert brius['nearest_fleet']['days_est'] == 168
    assert dimm['nearest_fleet']['jumps'] == 3


def test_enemy_targets_for_one_fleet_ranks_and_limits(vision):
    r = actions_war._enemy_targets(_Ctx(_snap(_OUR_FLEETS, owned=['7', '8'])), fleet_id=8, limit=1)
    assert len(r['targets']) == 1 and r['targets_omitted'] == 1
    assert 'nearest_fleet' not in r['targets'][0] and 'jumps' in r['targets'][0]['route']
    with pytest.raises(ValueError):
        actions_war._enemy_targets(_Ctx(_snap(_OUR_FLEETS, owned=['7', '8'])), fleet_id=99)


def test_enemy_targets_ranks_systems_we_hold_last(vision, monkeypatch):
    # smoke 2465.07: occupied enemy systems (0 jumps, our fleet there) filled the top of the list
    s = _snap(_OUR_FLEETS, owned=['7', '8'])
    real = actions_war._system_controllers
    monkeypatch.setattr(actions_war, '_system_controllers', lambda snap: {**real(snap), '3': '0'})
    r = actions_war._enemy_targets(_Ctx(s))
    assert [t['system'] for t in r['targets']][-1] == 'Brius' and r['targets'][-1]['occupied_by_us']
    assert r['occupied_by_us_count'] == 1


def test_enemy_targets_ranks_a_recently_dropped_move_last(vision, monkeypatch):
    # minister 2468.05: 1st Fleet's moves to Uprfarvis were dropped while enemy_targets kept ranking it first
    from stellaris_mcp import actions_fleets
    s = _snap(_OUR_FLEETS, owned=['7', '8'])
    first = actions_war._enemy_targets(_Ctx(s), fleet_id=8)['targets'][0]
    monkeypatch.setattr(actions_fleets, 'dropped_moves', lambda fid, date, *a, **k:
                        {str(first['system_id']): {'date': '2468.05.11', 'count': 2, 'first': '2468.04.01'}} if str(fid) == '8' else {})
    r = actions_war._enemy_targets(_Ctx(s), fleet_id=8)
    assert r['targets'][-1]['system_id'] == first['system_id']
    assert r['targets'][-1]['move_dropped_recently'] == {'last': '2468.05.11', 'count': 2, 'since': '2468.04.01'}
    assert 'move_dropped_note' in r
    assert all('move_dropped_recently' not in t for t in actions_war._enemy_targets(_Ctx(s))['targets'])


def test_campaign_plan_arrival_uses_the_game_path_date_and_ignores_a_stale_one():
    moving = _snap(_OUR_FLEETS, owned=['7', '8'])
    row = actions_war._arrival_row(moving, '8', '3')
    assert row['status'] == 'heading there' and row['eta'] == '2400.02.21'
    assert 'path.date' in row['eta_source']
    # idle fleet whose last path pointed at Brius: no arrival date, not counted as heading there
    stale = dict(_OUR_FLEETS)
    stale['8'] = {**stale['8'], 'movement_manager': {**stale['8']['movement_manager'], 'state': 'move_idle'}}
    row = actions_war._arrival_row(_snap(stale, owned=['7', '8']), '8', '3')
    assert row['status'] != 'heading there' and 'eta' not in row


def _war_watch():
    p = Path(__file__).resolve().parents[2] / '.claude/skills/stellaris-minister/scripts/war_watch.py'
    spec = importlib.util.spec_from_file_location('war_watch_under_test', p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_war_watch_enemy_in_transit_is_not_in_our_system(monkeypatch, tmp_path):
    import json
    import tempfile
    ww = _war_watch()
    monkeypatch.setattr(tempfile, 'gettempdir', lambda: str(tmp_path))
    # enemy fleet 2000 was last seen at Mid (next to our fleet 7 at Home); now it and our fleet 9 are both between systems
    (tmp_path / 'war_watch_hist.json').write_text(json.dumps(
        {'2000': {'ships': 3, 'power': 500.0, 'close': False, 'where': 'next to our fleets', 'sys': '2'}}), encoding='utf-8')
    fl = {'7': _OUR_FLEETS['7'],
          '9': {'name': {'key': 'Lane'}, 'ship_class': 'shipclass_military', 'military_power': 900,
                'movement_manager': _mm(TRANSIT, 'move_galaxy')},
          '2000': {'name': {'key': 'Raiders'}, 'ship_class': 'shipclass_military', 'military_power': 500, 'ships': ['1', '2', '3'],
                   'movement_manager': _mm(TRANSIT, 'move_galaxy')}}
    lines = '\n'.join(ww.report(_snap(fl, owned=['7', '9'], enemy_owned=['2000'])))
    assert TRANSIT + ')' not in lines and 'our system' not in lines
    assert 'in hyperlane transit (last seen at Mid)' in lines
    assert 'ALERT' not in lines and 'no longer in sight' not in lines
    hist = json.loads((tmp_path / 'war_watch_hist.json').read_text(encoding='utf-8'))
    assert hist['2000']['sys'] == '2' and not hist['2000'].get('gone')


def test_war_watch_transport_is_not_our_fleet_and_the_tag_names_our_fleet(monkeypatch, tmp_path):
    """Minister 2451: a lone transport made an enemy 'next to our fleets' (ALERT), and the tag did not say which fleet."""
    import tempfile
    ww = _war_watch()
    monkeypatch.setattr(tempfile, 'gettempdir', lambda: str(tmp_path))
    enemy = {'2000': {'name': {'key': 'Raiders'}, 'ship_class': 'shipclass_military', 'military_power': 500, 'ships': ['1', '2'],
                      'movement_manager': _mm('2')}}
    transport = {'9': {'name': {'key': 'Troops'}, 'ship_class': 'shipclass_transport', 'ships': ['91'], 'movement_manager': _mm('1')}}
    lines = '\n'.join(ww.report(_snap({**transport, **enemy}, owned=['9'], enemy_owned=['2000'])))
    assert '[in sight]' in lines and 'next to our' not in lines
    (tmp_path / 'war_watch_hist.json').unlink()
    guard = {'7': {**_OUR_FLEETS['7'], 'military_power': 900}}
    lines = '\n'.join(ww.report(_snap({**guard, **transport, **enemy}, owned=['7', '9'], enemy_owned=['2000'])))
    assert '[next to our fleet 7 Home Guard at Home]' in lines
    assert 'ALERT new enemy fleet in sight: 2000' in lines
