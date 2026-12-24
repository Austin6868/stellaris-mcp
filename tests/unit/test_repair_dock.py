"""Minister 2450.12: damaged fleets did not repair for years (stuck combat record, outposts) and short trips were flagged
STALLED. Covers stuck_combat_record, the starbase repair rule, repair_gap / _repair_expectation, war_map REPAIR lines (in test_war_guard) and
the sublight term of move_stall."""
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'mcp_server'))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from stellaris_mcp import actions_combat, gamestate  # noqa: E402


def _combat(start, opp=None):
    return {'combat': {'start_date': start, 'start_coordinate': {'origin': 472},
                       'in_combat_with': [{'fleet': opp}] if opp else []}}


def test_stuck_combat_record_old_and_alone():
    r = gamestate.stuck_combat_record(_combat('2441.04.27'), {}, '2452.02.16')
    assert r['start_date'] == '2441.04.27' and r['start_system'] == 472 and r['days'] > 3600


def test_stuck_combat_record_not_for_fresh_fights_live_opponents_or_a_reset_record():
    assert gamestate.stuck_combat_record(_combat('2452.02.01'), {}, '2452.02.16') is None   # 15 days: a battle
    assert gamestate.stuck_combat_record(_combat('2441.04.27', 99), {'99': {}}, '2452.02.16') is None  # opponent still there
    assert gamestate.stuck_combat_record(_combat('0.01.01'), {}, '2452.02.16') is None      # normal reset record
    assert gamestate.stuck_combat_record({}, {}, '2452.02.16') is None
    assert gamestate.stuck_combat_record(_combat('2441.04.27', 99), {}, '2452.02.16')       # opponent gone from the save


def _dock_snap(entry, station_disabled=False):
    sections = {'fleet': {'500': {'movement_manager': {'orbit': {'orbitable': {'planet': 51}}}}},
                'ships': {'600': {'fleet': 500, **({'disabled': 'yes'} if station_disabled else {})}},
                'starbase_buildings': {}}
    return SimpleNamespace(_section=lambda k: sections.get(k, {})), {'7': {'system_id': '1', 'entry': {'station': 600, **entry}}}


def _docks(monkeypatch, entry, **kw):
    import stellaris_mcp.actions_fleets as af
    s, sbs = _dock_snap(entry, **kw)
    monkeypatch.setattr(af, '_our_starbases', lambda _s: sbs)
    return actions_combat._starbase_docks(s)['1']


def test_starbase_repair_rule(monkeypatch):
    assert _docks(monkeypatch, {'level': 'starbase_level_outpost'})['can_repair'] is False
    d = _docks(monkeypatch, {'level': 'starbase_level_starport'})
    assert d['can_repair'] is True and d['station_orbits_planet'] == '51' and d['starbase_id'] == 7
    assert _docks(monkeypatch, {'level': 'starbase_level_outpost', 'modules': {'0': 'waystation_repair_bay'}})['can_repair']
    assert _docks(monkeypatch, {'level': 'starbase_level_citadel'}, station_disabled=True)['can_repair'] is False


def _row(**kw):
    base = {'fleet_id': 9, 'hull_pct': 40.0, 'armor_pct': 10.0, 'moving': False, 'at_our_starbase': True,
            'our_starbase_here': {'starbase_id': 1, 'level': 'starbase_level_starport', 'can_repair': True}}
    base.update(kw)
    return actions_combat._repair_expectation(base)


def test_repair_expectation_branches():
    assert _row()['repair_expected'] is True
    r = _row(stuck_combat_record={'start_date': '2441.04.27', 'days': 3900})
    assert r['repair_expected'] is False and 'never closed' in r['repair_reason'] and '"fleet_id": 9' in r['fix']
    r = _row(our_starbase_here={'starbase_id': 1, 'level': 'starbase_level_outpost', 'can_repair': False})
    assert 'does not repair' in r['repair_reason'] and 'starport' in r['repair_reason'] and 'send_to_repair' in r['fix']
    r = _row(our_starbase_here={'starbase_id': 1, 'level': 'starbase_level_citadel', 'can_repair': False, 'station_disabled': True})
    assert 'disabled' in r['repair_reason']
    assert "starbase's planet" in _row(at_our_starbase=False)['repair_reason']
    assert 'not a repairing starbase' in _row(moving=True)['repair_reason']
    assert 'not a repairing' not in _row(moving=True, heading_to_repair_dock=True)['repair_reason']
    assert 'send_to_repair' in _row(our_starbase_here=None)['fix']


class _S(SimpleNamespace):
    def jumps_from(self, src):
        return {'1': 0, '2': 1, '3': 2}


def _gap(f, docks):
    s = _S(date='2452.02.16', _system_name=lambda x: f'Sys{x}', _section=lambda k: {})
    return actions_combat.repair_gap(s, f, {}, docks)


_DOCK = {'2': {'starbase_id': 7, 'level': 'starbase_level_starport', 'can_repair': True, 'station_orbits_planet': '52'},
         '1': {'starbase_id': 8, 'level': 'starbase_level_outpost', 'can_repair': False, 'station_orbits_planet': '51'}}


def test_repair_gap():
    orbit = {'coordinate': {'origin': 2}, 'state': 'move_idle', 'orbit': {'orbitable': {'planet': 52}}}
    assert _gap({'movement_manager': orbit}, _DOCK) is None                                # orbiting a repairing dock
    g = _gap({'movement_manager': orbit, **_combat('2441.04.27')}, _DOCK)                   # same place, stuck record
    assert g['stuck'] and 'never closed' in g['why'] and g['dock']['system_id'] == 2 and g['dock']['planet_id'] == 52
    g = _gap({'movement_manager': {'coordinate': {'origin': 1}, 'state': 'move_idle'}}, _DOCK)
    assert 'does not repair (starbase_level_outpost)' in g['why'] and g['dock']['jumps'] == 1
    assert 'not orbiting' in _gap({'movement_manager': {'coordinate': {'origin': 2}, 'state': 'move_idle'}}, _DOCK)['why']
    moving = {'coordinate': {'origin': 3}, 'state': 'move_galaxy', 'target_coordinate': {'origin': 2}}
    assert _gap({'movement_manager': moving}, _DOCK) is None                                # heading to a repairing dock
    moving['target_coordinate'] = {'origin': 1}
    assert 'no repairing starbase' in _gap({'movement_manager': moving}, _DOCK)['why']
    assert _gap({'movement_manager': {'coordinate': {'origin': 3}, 'state': 'move_idle'}}, {})['dock'] is None


def _sub_mm(nodes, date):
    return {'state': 'move_galaxy', 'coordinate': {'origin': 1, 'x': 0, 'y': 0}, 'target_coordinate': {'origin': 2},
            'path': {'node': [{'coordinate': c} for c in nodes], 'date': date}}


def test_move_stall_counts_sublight_distance():
    G = {'1': {'hyperlane': [{'to': 2, 'length': 41}]}, '2': {'hyperlane': [{'to': 1, 'length': 41}]}}
    nodes = [{'origin': 1, 'x': 300, 'y': 0}, {'origin': 2, 'x': 0, 'y': 0}, {'origin': 2, 'x': 391, 'y': 0}]
    systems, lane, sub = gamestate._path_distances(_sub_mm(nodes, None), G)
    assert systems == ['1', '2'] and lane == 41 and sub == 691
    F = {'6': {'movement_manager': _sub_mm(nodes, '2452.05.20')}}   # 94 days for lane 41 + sublight 691: not stalled
    s = SimpleNamespace(date='2452.02.16', _section=lambda k: {'galactic_object': G, 'fleet': F}.get(k, {}),
                        _system_name=lambda x: f'Sys{x}')
    assert gamestate.move_stall(s, '6') is None
    F['6']['movement_manager']['path']['date'] = '2456.02.16'        # four years: stalled, and the row says why
    st = gamestate.move_stall(s, '6')
    assert st and st['length'] == 41 and st['sublight'] == 691 and 'sublight' in st['why']
