"""Merge rule (emperor, campaign 9): own fleets in one system with the same class and orders are merged. The hook carries a
loud line with the exact merge_fleets call on every prompt until they are merged or exempted (merge_exempt); military groups
show the combined command size against the fleet command limit; transports heading to one target get a merge-on-arrival hint."""
import json
import sys
from pathlib import Path

import pytest

from stellaris_mcp import actions_alerts, actions_core, actions_fleets, actions_plans
from stellaris_mcp.gamestate import Snapshot

ROOT = Path(__file__).resolve().parents[2]
_REAL_LOAD_MERGE_MOVES = actions_fleets._load_merge_moves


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


def _fleet(name, at, cls='shipclass_military', tgt=None, ships=('1',), order=None, power=100, combat=False):
    f = {'name': {'key': name}, 'ship_class': cls, 'ships': list(ships), 'military_power': power,
         'movement_manager': {'coordinate': {'origin': at}}}
    if tgt:
        f['movement_manager']['target_coordinate'] = {'origin': tgt}
        f['current_order'] = order or {'move_order': {}}
    if combat:
        f['combat'] = {'in_combat_with': [{'fleet': '999'}]}
    return f


def _snap(fleets, others=None):  # others: fleets in the save that are not ours
    s = Snapshot.__new__(Snapshot)
    s.fog = True
    s.gs = _GS({'date': '2300.01.01', 'player': [{'name': 'x', 'country': '0'}],
                'galactic_object': {'1': {'name': {'key': 'Sol'}}, '2': {'name': {'key': 'Deneb'}},
                                    '3': {'name': {'key': 'Vega'}}},
                'leaders': {}, 'galaxy': {},
                'country': {'0': {'type': 'default', 'name': {'key': 'UNE'},
                                  'fleets_manager': {'owned_fleets': [{'fleet': k} for k in fleets]}}},
                'fleet': {**fleets, **(others or {})}})
    return s


@pytest.fixture(autouse=True)
def _stores(monkeypatch):
    st = {'exempt': {}, 'escorts': {}, 'sizes': {}, 'limit': 100.0}
    monkeypatch.setattr(actions_fleets, '_load_merge_exempt', lambda: st['exempt'])
    monkeypatch.setattr(actions_fleets, '_load_escorts', lambda: st['escorts'])
    monkeypatch.setattr(actions_fleets, '_load_merge_moves', lambda: [])
    monkeypatch.setattr(actions_fleets, '_load_leashes', lambda: {})
    monkeypatch.setattr(actions_plans, 'fleet_steps', lambda: {})
    monkeypatch.setattr(actions_core, '_designs_of', lambda s: {})
    monkeypatch.setattr(actions_fleets, '_fleet_command_size', lambda s, fid, sizes=None: st['sizes'].get(str(fid), 10.0))
    monkeypatch.setattr(actions_fleets, '_command_limit_estimate',
                        lambda s, fid=None: {'limit': st['limit'], 'galaxy_mult': 1.0, 'sources': [], 'unresolved': []})
    return st


def test_same_system_same_orders_is_one_group_with_the_exact_call():
    m = actions_alerts.mergeable_fleets(_snap({'10': _fleet('A', '1', power=300), '11': _fleet('B', '1', power=50),
                                              '12': _fleet('C', '2')}))
    assert len(m['groups']) == 1
    g = m['groups'][0]
    assert g['fleet_ids'] == [10, 11] and g['class'] == 'military' and g['system'] == 'Sol'
    assert g['call'] == 'run_action merge_fleets ' + json.dumps({'fleet_ids': [10, 11]})
    assert g['command_size'] == 20 and g['command_limit_est'] == 100 and g['left_out'] == []
    assert 'merge_exempt' in g['exempt_with']


def test_moving_fleets_merge_only_with_the_same_target_and_the_call_moves_on():
    m = actions_alerts.mergeable_fleets(_snap({'10': _fleet('A', '1', tgt='3'), '11': _fleet('B', '1', tgt='3'),
                                              '12': _fleet('C', '1', tgt='2')}))
    assert [g['fleet_ids'] for g in m['groups']] == [[10, 11]]
    assert json.loads(m['groups'][0]['call'].split(' ', 2)[2]) == {'fleet_ids': [10, 11], 'then_move_to_system': 3}


def test_military_and_transport_never_mix_and_combat_or_exempt_fleets_are_left_alone(_stores):
    fl = {'10': _fleet('A', '1'), '11': _fleet('T', '1', cls='shipclass_transport'),
          '12': _fleet('B', '1', combat=True), '13': _fleet('C', '1')}
    enemy = {'999': _fleet('E', '3')}  # 12's opponent; a record vs a gone fleet is no battle (minister 2449.08)
    assert [g['fleet_ids'] for g in actions_alerts.mergeable_fleets(_snap(fl, enemy))['groups']] == [[10, 13]]
    assert [g['fleet_ids'] for g in actions_alerts.mergeable_fleets(_snap(fl))['groups']] == [[10, 12, 13]]
    _stores['exempt'] = {'13': 'picket'}
    m = actions_alerts.mergeable_fleets(_snap(fl, enemy))
    assert m['groups'] == [] and m['exempt'] == {'13': 'picket'}
    assert actions_alerts.mergeable_text(_snap(fl, enemy)) == ''


def test_transports_with_different_escorts_are_not_one_group(_stores):
    fl = {'20': _fleet('T1', '1', cls='shipclass_transport'), '21': _fleet('T2', '1', cls='shipclass_transport')}
    _stores['escorts'] = {'20': '10', '21': '11'}
    assert actions_alerts.mergeable_fleets(_snap(fl))['groups'] == []
    _stores['escorts'] = {'20': '10', '21': '10'}
    assert [g['fleet_ids'] for g in actions_alerts.mergeable_fleets(_snap(fl))['groups']] == [[20, 21]]


def test_a_merge_over_the_command_limit_takes_what_fits_and_names_the_rest(_stores):
    _stores['sizes'] = {'10': 60, '11': 30, '12': 30}
    m = actions_alerts.mergeable_fleets(_snap({'10': _fleet('A', '1', power=900), '11': _fleet('B', '1', power=500),
                                              '12': _fleet('C', '1', power=400)}))
    g = m['groups'][0]
    assert g['fleet_ids'] == [10, 11] and g['left_out'] == [12] and g['command_size'] == 90 and g['combined_size_all'] == 120
    assert 'left out' in actions_alerts.mergeable_text(_snap({'10': _fleet('A', '1', power=900),
                                                              '11': _fleet('B', '1', power=500),
                                                              '12': _fleet('C', '1', power=400)}))
    _stores['sizes'] = {'10': 90, '11': 30, '12': 30}  # nothing fits next to the biggest: no group
    assert actions_alerts.mergeable_fleets(_snap({'10': _fleet('A', '1', power=900), '11': _fleet('B', '1'),
                                                  '12': _fleet('C', '1')}))['groups'] == []


def test_transports_heading_to_one_target_from_different_systems_get_a_merge_on_arrival_hint():
    m = actions_alerts.mergeable_fleets(_snap({'20': _fleet('T1', '1', cls='shipclass_transport', tgt='3'),
                                              '21': _fleet('T2', '2', cls='shipclass_transport', tgt='3')}))
    assert m['groups'] == []
    assert m['in_transit'][0]['fleet_ids'] == [20, 21] and m['in_transit'][0]['moving_to'] == 'Vega'
    assert 'merge_fleets' in m['in_transit'][0]['call_on_arrival']


def _watchlist():
    sys.path.insert(0, str(ROOT / 'tools'))
    import watchlist
    return watchlist


def test_the_merge_line_repeats_on_every_prompt_while_other_lines_show_once():
    wl = _watchlist()
    text = ('【舰队停滞】\n  #5 Old Fleet idle\n' + actions_alerts.MERGE_HEADER + ' rule\n'
            '  Sol(1) military x2: A, B -> run_action merge_fleets {"fleet_ids": [10, 11]}\n'
            '  en route to Vega(3) transport x2: T1, T2 -> when all are there: run_action merge_fleets {"fleet_ids": [20, 21]}')
    seen = {}
    for sec in wl.parse_reminder(text):
        for it in sec['items']:
            seen[f"{sec['key']}|{it['id']}"] = {'text': it['text'], 'label': it['label']}
    again = wl.diff_reminder(text, seen, 'UserPromptSubmit')
    assert 'merge_fleets {"fleet_ids": [10, 11]}' in again and actions_alerts.MERGE_HEADER in again
    assert 'Old Fleet' not in again and 'en route' not in again  # unchanged non-loud lines are only counted


def test_the_hook_text_includes_the_merge_rule():
    src = (ROOT / 'tools' / 'watchlist.py').read_text(encoding='utf-8')
    assert 'actions_alerts.mergeable_text(snap)' in src


def test_an_exemption_invalidates_the_hook_cache():
    src = (ROOT / 'tools' / 'watchlist.py').read_text(encoding='utf-8')
    assert '_merge_exempt_path()' in src.split('def _check_text', 1)[1].split('cache_file()', 1)[0]


def test_own_and_federation_fleets_are_never_one_merge_group():
    # minister 2454: the game refused merge_fleets [33555151, 150998267]: "You cannot merge your own fleets with Federation fleets."
    fl = {'10': _fleet('A', '1', ships=('100',)), '11': _fleet('Fed', '1', ships=('110',)),
          '12': _fleet('B', '1', ships=('120',)), '13': _fleet('Fed2', '1', ships=('130',)),
          '14': _fleet('Main', '2', ships=('140',), power=1000)}  # the big fleet elsewhere: the four count as scattered
    s = _snap(fl)
    s.gs.data['ships'] = {i: {'ship_design_implementation': {'design': d}} for i, d in
                          (('100', '1'), ('110', '2'), ('120', '1'), ('130', '2'), ('140', '1'))}
    s.gs.data['ship_design'] = {'1': {}, '2': {'ship_owner_type': 'federation'}}
    groups = {tuple(g['fleet_ids']): g['federation'] for g in actions_alerts.mergeable_fleets(s)['groups']}
    assert groups == {(10, 12): False, (11, 13): True}
    scat = {tuple(g['fleet_ids']) for g in actions_alerts.scattered_fleets(s)}
    assert scat == {(10, 12), (11, 13)}


def test_merge_move_goes_stale_then_expires(tmp_path, monkeypatch):
    # minister 2459: a merge that never landed kept its fleets exempt from idle / merge alerts forever
    from types import SimpleNamespace
    assert actions_fleets.merge_move_active({'fleet_ids': [1, 2]}, '2459.01.01')  # undated: active until stamped
    assert actions_fleets.merge_move_active({'fleet_ids': [1, 2], 'since': '2459.01.01'}, '2459.01.10')
    assert not actions_fleets.merge_move_active({'fleet_ids': [1, 2], 'since': '2459.01.01'}, '2459.01.20')
    p = tmp_path / 'merge_moves.json'
    monkeypatch.setattr(actions_fleets, '_merge_moves_path', lambda: p)
    monkeypatch.setattr(actions_fleets, '_load_merge_moves', _REAL_LOAD_MERGE_MOVES)  # the fixture stubs it to []
    p.write_text(json.dumps([{'fleet_ids': [1, 2], 'system_id': 7}, {'fleet_ids': [3, 4], 'system_id': 8, 'since': '2459.01.01'}]), 'utf-8')
    assert actions_fleets.active_merge_move_fleets('2459.01.20') == {'1', '2'}
    live = {'fleets': [{'id': i} for i in (1, 2, 3, 4)]}
    acts = actions_fleets.enforce_merge_moves_live(None, base=SimpleNamespace(date='2459.01.20'), live=live)
    assert acts == []  # 19 days: kept (stale only), the undated one stamped
    assert json.loads(p.read_text('utf-8'))[0]['since'] == '2459.01.20'
    acts = actions_fleets.enforce_merge_moves_live(None, base=SimpleNamespace(date='2459.02.01'), live=live)
    assert len(acts) == 1 and acts[0]['fleet_ids'] == [3, 4] and 'merge never landed in 30 days' in acts[0]['status']
    assert [m['fleet_ids'] for m in json.loads(p.read_text('utf-8'))] == [[1, 2]]


def test_undated_merge_move_stamped_by_alert_check_then_stale(tmp_path, monkeypatch):
    # minister 2469: TF31's undated entry kept 'pending merge-move' in the stall bar from 2467.12 to 2469 (war_loop's
    # enforce, the only stamper, never ran on it) - the alert check stamps it now, so the 14-day stale clock runs
    p = tmp_path / 'merge_moves.json'
    monkeypatch.setattr(actions_fleets, '_merge_moves_path', lambda: p)
    monkeypatch.setattr(actions_fleets, '_load_merge_moves', _REAL_LOAD_MERGE_MOVES)
    p.write_text(json.dumps([{'fleet_ids': [83886737, 134219900], 'system_id': 581, 'planet_id': None}]), 'utf-8')
    assert actions_fleets.active_merge_move_fleets('2467.12.01') == {'83886737', '134219900'}
    assert json.loads(p.read_text('utf-8'))[0]['since'] == '2467.12.01'
    assert actions_fleets.active_merge_move_fleets('2468.01.01') == set()  # stale: the stall bar names the real cause


def test_merge_fleets_registration_stamps_since(tmp_path, monkeypatch):
    from types import SimpleNamespace
    p = tmp_path / 'merge_moves.json'
    monkeypatch.setattr(actions_fleets, '_merge_moves_path', lambda: p)
    monkeypatch.setattr(actions_fleets, '_load_merge_moves', _REAL_LOAD_MERGE_MOVES)
    monkeypatch.setattr('time.sleep', lambda s: None)

    class Pipe:
        def request(self, op, **kw):
            if op == 'fleet_merge':
                return {'game_ok': True, 'output': 'ok'}
            return {'fleets': [{'id': 5}, {'id': 6}]}  # merge not landed (game paused)
    ctx = SimpleNamespace(pipe=lambda: Pipe(),
                          console=SimpleNamespace(exec_lines=lambda lines: SimpleNamespace(game_date='2469.11.01')))
    out = actions_fleets._merge_fleets(ctx, [5, 6], then_move_to_system=9)
    assert out['pending_move']
    assert json.loads(p.read_text('utf-8')) == [{'fleet_ids': [5, 6], 'system_id': 9, 'planet_id': None, 'since': '2469.11.01'}]
