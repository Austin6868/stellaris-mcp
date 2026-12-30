"""Minister 2408.04 (campaign 9): enemy_targets missed systems visited by our ships and starbases our military intel shows;
campaign_plan failed with a bare "Error executing tool"; fleets 727 / 1514 sat at Feggor 5 months on a move the game never
carried out (eta 4 years out, path ending short of the target) and poisoned every days_est; war_watch did not say where its
positions came from; no tool found a system by name; no tool showed whether a damaged fleet repairs; a captured planet
(Lirchi's Nest) raised no alert."""
import json

import pytest

from stellaris_mcp import actions_alerts, actions_combat, actions_core, actions_design, actions_diplomacy, actions_war
from tests.unit.test_minister_gaps_2400 import _OUR_FLEETS, _Ctx, _mm, _snap, _war_watch


@pytest.fixture
def vision(monkeypatch):
    monkeypatch.setattr(actions_combat, '_vision', lambda _s: {'1', '2', '3'})


# fleet 6 'heading' Home -> Brius: the path stops at Mid (length 40) and the game's arrival date is 4 years away
_STUCK = {'6': {'name': {'key': 'Stuck'}, 'ship_class': 'shipclass_military', 'military_power': 800, 'movement_manager': _mm(
    '1', 'move_wind_up', target_coordinate={'origin': '3'},
    path={'node': [{'coordinate': {'origin': o}} for o in ('1', '2')], 'date': '2404.01.01'})}}


def _stuck_snap():
    return _snap({**_OUR_FLEETS, **_STUCK}, owned=['6', '7', '8'])


def test_move_stall_flags_a_far_eta_and_a_short_path():
    from stellaris_mcp.gamestate import move_stall
    s = _stuck_snap()
    st = move_stall(s, '6')
    assert st and st['length'] == 100 and st['days_left'] > 1400 and st['path_end'] == '2' and st['target'] == '3'
    assert 'ends at Mid and 1 more jump(s) to the target Brius' in st['why'] and 'move_wind_up' in st['why']
    assert move_stall(s, '8') is None and move_stall(s, '7') is None      # healthy journey (0.5 days / unit), idle fleet


def test_stalled_fleet_is_no_calibration_sample_and_shows_in_routes():
    tc = actions_design.travel_calibration(_stuck_snap())
    assert '6' not in tc['rates'] and tc['rates']['8'] == pytest.approx(0.5)
    assert '6' in tc['stalled'] and actions_design.stalled_note(tc) == {6: tc['stalled']['6']}
    row = actions_design.route_estimate(_stuck_snap(), '6', ['1', '2', '3'], tc)
    assert row['days_est'] == 168 and 're-issue the move' in row['move_stalled']


def test_campaign_plan_arrival_row_says_move_stalled():
    row = actions_war._arrival_row(_stuck_snap(), '6', '3')
    assert row['status'] == 'MOVE STALLED' and 'move_fleet' in row['stalled'] and 'eta' not in row


def test_war_watch_alerts_a_stalled_move_once_and_names_its_source(monkeypatch, tmp_path):
    import tempfile
    ww = _war_watch()
    monkeypatch.setattr(tempfile, 'gettempdir', lambda: str(tmp_path))
    first = ww.report(_stuck_snap())
    assert first[0].startswith('positions below: from the save dump of 2400.01.01')
    assert sum('ALERT move stalled: 6 Stuck' in x for x in first) == 1
    again = '\n'.join(ww.report(_stuck_snap()))
    assert 'ALERT move stalled' not in again and 'move still stalled (reported): 6 Stuck' in again


def test_enemy_targets_takes_visited_systems_and_intel_starbases(vision, monkeypatch):
    monkeypatch.setattr(actions_diplomacy, 'military_intel_tier', lambda _s, _c: 1)
    s = _snap(_OUR_FLEETS, owned=['7', '8'])
    s.gs.data['country']['0']['visited_objects'] = ['5']               # Hidden: never in 'discovery', but our ships went there
    r = actions_war._enemy_targets(_Ctx(s))
    assert [t['system_id'] for t in r['targets']] == [3, 4, 5] and r['military_intel_tier'] == {5: 1}
    dimm, hidden = r['targets'][1], r['targets'][2]
    assert dimm['starbase']['level'] == 'starbase_level_citadel' and 'military intel' in dimm['starbase']['source']
    assert hidden['starbase'] is None and 'outpost' in hidden['starbase_note']   # intel shows starbases above outposts only


def test_enemy_targets_without_intel_hides_starbases_out_of_sight(vision, monkeypatch):
    monkeypatch.setattr(actions_diplomacy, 'military_intel_tier', lambda _s, _c: 0)
    r = actions_war._enemy_targets(_Ctx(_snap(_OUR_FLEETS, owned=['7', '8'])))
    assert r['targets'][1]['starbase'] is None and 'level unknown' in r['targets'][1]['starbase_note']


def test_unexpected_exception_names_itself_and_is_logged(monkeypatch, tmp_path):
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))

    @actions_core.action('zz_body_keyless', 'read', params={})
    def _impl(ctx):
        return [][1]
    with pytest.raises(ValueError) as e:
        actions_core.REGISTRY['zz_body_keyless'].fn(object())
    assert 'internal tool error in zz_body_keyless: IndexError' in str(e.value) and 'test_minister_gaps_2408.py:' in str(e.value)
    rec = json.loads((tmp_path / 'stellaris_mcp' / 'action_errors.jsonl').read_text(encoding='utf-8').splitlines()[-1])
    assert rec['action'] == 'zz_body_keyless' and rec['error'].startswith('IndexError')


def test_find_system_by_name_and_id(vision):
    s = _snap(_OUR_FLEETS, owned=['7', '8'])
    r = actions_war._find_system(_Ctx(s), 'bri')
    assert [m['system'] for m in r['matches']] == ['Brius'] and r['matches'][0]['holder']['country_id'] == 5
    hid = actions_war._find_system(_Ctx(s), 'Hidden')['matches'][0]
    assert hid['known'] is False and 'holder' not in hid                 # never explored, out of sight: name only
    assert actions_war._find_system(_Ctx(s), '4')['matches'][0]['system'] == 'Dimm'
    assert actions_war._find_system(_Ctx(s), 'zzz')['matches'] == []


def _repair_snap(hull):
    fl = {'7': {**_OUR_FLEETS['7'], 'ships': ['7001'],                 # docked: orbit names the starbase, not its planet
                'movement_manager': _mm('1', orbit={'orbitable': {'starbase': '10'}})},
          '100': {'ship_class': 'shipclass_starbase', 'ships': ['1001'],
                  'movement_manager': _mm('1', orbit={'orbitable': {'planet': '51'}})}}
    s = _snap(fl, owned=['7'])
    s.gs.data['ships']['7001'] = {'fleet': '7', 'hitpoints': hull, 'max_hitpoints': 1000, 'armor_hitpoints': 500,
                                  'max_armor_hitpoints': 1000, 'shield_hitpoints': 0, 'max_shield_hitpoints': 100,
                                  'last_damage': '2399.12.01'}
    return s


def test_repair_status_trend_and_starbase(monkeypatch, tmp_path):
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    r = actions_combat._repair_status(_Ctx(_repair_snap(700)))
    f = r['fleets'][0]
    assert f['hull_pct'] == 70 and f['armor_pct'] == 50 and f['damaged_ships'] == 1 and f['days_since_damage'] == 30
    assert f['our_starbase_here']['level'] == 'starbase_level_starport' and f['at_our_starbase'] is True
    assert 'repairing' not in f                                          # first call: no history yet
    undocked = _repair_snap(700)
    undocked.gs.data['fleet']['7']['movement_manager']['orbit'] = {'orbitable': {'planet': '51'}}
    assert actions_combat._repair_status(_Ctx(undocked))['fleets'][0]['at_our_starbase'] is False   # Sol 2451
    later = _repair_snap(800)
    later.gs.data['date'] = '2400.01.11'
    f = actions_combat._repair_status(_Ctx(later))['fleets'][0]
    assert f['trend_since'] == '2400.01.01' and f['hull_change'] == 10 and f['repairing'] is True


def test_planet_gained_baseline_then_alert_then_expiry(monkeypatch, tmp_path):
    monkeypatch.setattr(actions_alerts, 'COLONY_ROSTER', tmp_path / 'colony_roster.json')
    cols = {'a': [('51', {'name': {'key': 'Home'}}, '0', {'num_pops': 50})]}
    monkeypatch.setattr(actions_alerts.actions_economy, '_plan_colonies', lambda _s: cols['a'])

    s_p = {'name': {'key': 'Brius'}, 'original_owner': '5', 'colonize_date': '2300.01.01'}

    def run(date):
        s = _snap()
        s.gs.data['date'] = date
        s.gs.data['planets']['planet']['53'].update(s_p, owner='0', controller='0')
        out = []
        actions_alerts.colony_changes(s, out)
        return out
    assert run('2400.01.01') == []                                       # first check: baseline only
    cols['a'] = cols['a'] + [('53', s_p, '0', {'num_pops': 20})]
    g = run('2400.02.01')
    assert [x['planet_id'] for x in g] == [53] and g[0]['how'] == 'changed hands (captured / ceded)'
    assert [x['planet_id'] for x in run('2400.02.21')] == [53]           # still shown inside 30 days
    assert run('2400.03.11') == []                                       # 40 days later: gone


def test_planet_gained_resets_on_a_campaign_switch(monkeypatch, tmp_path):
    monkeypatch.setattr(actions_alerts, 'COLONY_ROSTER', tmp_path / 'colony_roster.json')
    (tmp_path / 'colony_roster.json').write_text(json.dumps(
        {'date': '2500.01.01', 'colonies': {'999': {'name': 'Other', 'pops': 10}}, 'gained': []}), encoding='utf-8')
    monkeypatch.setattr(actions_alerts.actions_economy, '_plan_colonies',
                        lambda _s: [('51', {'name': {'key': 'Home'}}, '0', {'num_pops': 50})])
    out = []
    lost, _ = actions_alerts.colony_changes(_snap(), out)                # older date, no overlap: a different campaign
    assert out == [] and lost == []
