"""Minister 2418.07 (campaign 9): Transport Fleet 17 (40 transports, speed_est 280) showed ~37 days a jump and a
516-day ETA over 15 own-space jumps; fleet_speed said no design holds it back and no tool said where the time goes.
The 2418.07.01 save: ships' `speed` = 14.09 units/day = 313 x SHIP_SPEED_SCALE 0.045 (full speed), 5294 units of
in-system sublight left over 14 jumps, HYPERLANE_WINDUP 150 micro updates = 15 days a jump (base)."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import actions_combat, actions_core, actions_design, config  # noqa: E402
from stellaris_mcp import actions_registry  # noqa: E402,F401  (registers every action)

DEFINES = '''NShip = {
\t\tSHIP_SPEED_SCALE\t\t\t\t\t= 0.045\t\t# Setting this to 1 makes the scripted speed value correspond to units/day
\t\tHYPERLANE_WINDUP\t\t\t\t\t= 150\t# In micro updates ( 10/day )
}
'''
VARS = '@speed_very_fast = 160\n'
SIZES = 'corvette = { max_speed = @speed_very_fast }\n'
COMPS = 'utility_component_template = { key = "SHIP_THRUSTER_4" size = small modifier = { ship_base_speed_mult = 0.75 } }\n'


@pytest.fixture
def game(tmp_path, monkeypatch):
    for folder, text in (('defines', DEFINES), ('scripted_variables', VARS), ('ship_sizes', SIZES),
                         ('component_templates', COMPS)):
        (tmp_path / 'common' / folder).mkdir(parents=True)
        name = '00_defines.txt' if folder == 'defines' else 'x.txt'
        (tmp_path / 'common' / folder / name).write_text(text, encoding='utf-8')
    monkeypatch.setattr(config, 'GAME_DIR', tmp_path)
    actions_combat._CACHE.clear()
    yield tmp_path
    actions_combat._CACHE.clear()


def _c(origin, x, y=0):
    return {'x': str(x), 'y': str(y), 'origin': str(origin), 'randomized': 'no'}


def _node(origin, x, y=0):
    return {'coordinate': _c(origin, x, y), 'ftl': 'jump_hyperlane'}


class Snap:
    """Fleet 20 crosses systems 1 -> 2 -> 3: 300 + 400 + 100 = 800 units at 10 units/day, 2 jumps. Fleet 21 goes
    1 -> 2 -> 1 -> 3 (a system twice). Fleet 22 is at 2 units/day (below its 280 x 0.045 = 12.6). Fleet 23 is idle."""
    date = '2418.07.01'

    def __init__(self):
        mv = lambda pts, speed: {'state': 'move_system', 'coordinate': _c(*pts[0]),  # noqa: E731
                                 'path': {'node': [_node(*p) for p in pts[1:]]},
                                 'last_ftl_jump': {'from': _c(9, 5), 'to': '1', 'jump_method': 'jump_hyperlane'}}
        line = [(1, 0), (1, 300), (2, -200), (2, 200), (3, -100), (3, 0)]
        self.data = {
            'galactic_object': {'1': {'name': {'key': 'Advatir'}}, '2': {'name': {'key': 'Kel'}},
                                '3': {'name': {'key': 'Procyon'}}, '9': {'name': {'key': 'Vernier'}}},
            'ship_design': {'1': {'name': {'key': 'Cowpens'}, 'growth_stages': [
                {'ship_size': 'corvette', 'section': [{'component': [{'template': 'SHIP_THRUSTER_4'}]}]}]}},
            'ships': {**{str(i): {'ship_design_implementation': {'design': 1}, 'speed': '10.0'} for i in (1, 2, 3)},
                      '4': {'ship_design_implementation': {'design': 1}, 'speed': '2.0'},
                      '5': {'ship_design_implementation': {'design': 1}}},
            'fleet': {'20': {'name': {'key': 'Transport Fleet 17'}, 'ships': [1, 2], 'movement_manager': mv(line, 10)},
                      '21': {'name': {'key': 'Loop'}, 'ships': [3], 'movement_manager': mv(
                          [(1, 0), (1, 300), (2, -200), (2, 200), (1, 300), (1, -300), (3, -100)], 10)},
                      '22': {'name': {'key': 'Slow'}, 'ships': [4], 'movement_manager': mv(line, 2)},
                      '23': {'name': {'key': 'Parked'}, 'ships': [5], 'movement_manager': {
                          'state': 'move_idle', 'coordinate': _c(1, 0)}}},
        }

    def _section(self, k):
        return self.data.get(k)

    def _system_name(self, sid):
        g = self.data['galactic_object'].get(str(sid))
        return g['name']['key'] if g else None

    def player_country_id(self):
        return 0

    def fleets_of(self, cid, include_stations=False, _skip_fog=False):
        return [{'fleet_id': int(f), 'class': 'shipclass_transport'} for f in self.data['fleet']]


def test_where_the_days_go(game):
    r = actions_design.fleet_travel(Snap(), 20)
    assert r['state'] == 'move_system' and r['jumps_left'] == 2 and r['ftl_types'] == {'jump_hyperlane': 2}
    assert r['sublight_units_left'] == 800
    assert [(x['system'], x['units']) for x in r['crossings']] == [('Advatir', 300), ('Kel', 400), ('Procyon', 100)]
    sp = r['speed']
    assert sp['units_per_day'] == 10.0 and sp['speed_scale'] == 0.045 and sp['effective_speed'] == pytest.approx(222.2, 0.01)
    assert sp['design_speed_est'] == 280.0
    est = r['estimate']
    assert est['sublight_days'] == 80 and est['windup_days_per_jump'] == 15.0 and est['jump_days'] == 30
    assert est['eta_days'] == 110 and est['sublight_share'] == 0.73
    assert 'sublight' in r['verdict'] and 'revisits' not in r
    assert r['last_jump'] == {'from': 'Vernier', 'to': 'Advatir', 'method': 'jump_hyperlane'}


def test_path_that_visits_a_system_twice_is_flagged(game):
    r = actions_design.fleet_travel(Snap(), 21)
    assert r['revisits'] == [{'system': 'Advatir', 'system_id': 1, 'times': 2}]
    assert 're-issue' in r['verdict'] or 'twice' in r['verdict']


def test_ships_below_top_speed(game):
    r = actions_design.fleet_travel(Snap(), 22)
    assert r['speed']['units_per_day'] == 2.0 and r['speed']['below_top_speed'] is True
    assert 'below' in r['verdict']


def test_idle_fleet_and_missing_defines(game):
    r = actions_design.fleet_travel(Snap(), 23)
    assert r['state'] == 'move_idle' and 'estimate' not in r and 'not moving' in r['verdict']
    (game / 'common' / 'defines' / '00_defines.txt').write_text('NShip = { }\n', encoding='utf-8')
    actions_combat._CACHE.clear()
    r = actions_design.fleet_travel(Snap(), 20)
    # never assumed: without the defines there is no effective speed and no jump time, only the sublight days
    assert r['speed']['speed_scale'] is None and 'effective_speed' not in r['speed']
    assert r['estimate']['sublight_days'] == 80 and r['estimate'].get('eta_days') is None


class Ctx:
    def __init__(self, snap):
        self.s = snap

    def snapshot(self, max_age=60):
        return self.s


def test_action_lists_moving_fleets_and_refuses_others(game):
    act = actions_core.REGISTRY['fleet_travel']
    assert 'travel time' in act.description.lower()
    r = act.fn(Ctx(Snap()))
    assert [f['fleet_id'] for f in r['fleets']] == [20, 21, 22]
    assert 'error' in act.fn(Ctx(Snap()), fleet_id=999)
    assert act.fn(Ctx(Snap()), fleet_id=20)['fleets'][0]['fleet_id'] == 20


def test_fleet_speed_points_at_fleet_travel():
    src = (ROOT / 'mcp_server' / 'stellaris_mcp' / 'actions_design.py').read_text(encoding='utf-8')
    assert 'fleet_travel' in src.split('def fleet_speed_breakdown', 1)[1].split('\n@action', 1)[0]


# --- gap: combat_assessment and current HP (the simulation starts from current HP, but the output never said so;
#     military_power does not drop with damage) ---

def _grp(hull, hull_max, armor, armor_max, shields, shields_max, dmg=100.0):
    w = {'type': 'kinetic', 'per_day': dmg, 'accuracy': 1.0, 'tracking': 1.0, 'hull_damage': 1, 'shield_damage': 1,
         'armor_damage': 1, 'shield_penetration': 0, 'armor_penetration': 0, 'missile': False, 'range': 60}
    return {'label': 'x', 'ships': 1, 'hull': hull, 'hull_max': hull_max, 'armor': armor, 'armor_max': armor_max,
            'shields': shields, 'shields_max': shields_max, 'evasion_avg': 0.0,
            'regen_per_day': {'shield': 0.0, 'armor': 0.0, 'hull': 0.0}, 'weapons_by_type': {}, '_weapons': [w]}


def test_condition_percentages():
    from stellaris_mcp import actions_combat as ac
    c = ac._condition(_grp(7710, 20540, 192, 11480, 27140, 27140))
    assert c == {'hull_pct': 38, 'armor_pct': 2, 'shields_pct': 100, 'total_pct': 59}
    assert ac._condition(_grp(0, 0, 0, 0, 0, 0)) == {}


def test_damaged_fleet_gets_repaired_comparison():
    from stellaris_mcp import actions_combat as ac
    ours = _grp(1000, 5000, 0, 3000, 2000, 2000)
    enemy = _grp(4000, 4000, 0, 0, 0, 0, dmg=150.0)
    rep = ac._repair_compare(ours, enemy)
    assert rep is not None
    assert 'hull 20%' in rep['note'] and 'armor 0%' in rep['note'] and 'current' in rep['note']
    assert rep['if_repaired']['verdict'].startswith('we win')
    assert rep['verdict_now'].startswith('we lose')
    assert 'repair' in rep['note']


def test_healthy_fleet_has_no_repair_comparison():
    from stellaris_mcp import actions_combat as ac
    assert ac._repair_compare(_grp(4900, 5000, 3000, 3000, 2000, 2000), _grp(4000, 4000, 0, 0, 0, 0)) is None


def test_combat_assessment_surfaces_condition_and_power_caveat():
    src = (ROOT / 'mcp_server' / 'stellaris_mcp' / 'actions_combat.py').read_text(encoding='utf-8')
    body = src.split('def _combat_assessment', 1)[1].split('\n@action', 1)[0]
    assert "_condition(ours)" in body and '_repair_compare(' in body
    assert 'does not drop with damage' in body


# repair_status: the game's shipyard-repair rule (orbit of our starbase, ~2% of max per day out of combat) and a warning when
# the HP contradicts it (minister gap 2418: fleet 1514 idle at our starbase for ~a year, still at hull 38% / armor 2%).
def _rrow(**kw):
    base = {'hull_pct': 40.0, 'armor_pct': 10.0, 'moving': False, 'our_starbase_here': {'starbase_id': 1},
            'at_our_starbase': True, 'days_since_damage': 5}
    base.update(kw)
    return base


def test_repair_expected_at_our_starbase():
    from stellaris_mcp.actions_combat import _repair_expectation
    r = _repair_expectation(_rrow())
    assert r['repair_expected'] is True and r['expected_full_in_days'] == 45 and 'warning' not in r


def test_repair_warning_when_hp_contradicts_rule():
    from stellaris_mcp.actions_combat import _repair_expectation
    r = _repair_expectation(_rrow(days_since_damage=358))
    assert 'warning' in r and 'TODO(RE)' in r['warning']


def test_repair_not_expected_reasons():
    from stellaris_mcp.actions_combat import _repair_expectation
    assert _repair_expectation(_rrow(moving=True))['repair_expected'] is False
    assert _repair_expectation(_rrow(our_starbase_here=None))['repair_expected'] is False
    assert 'planet' in _repair_expectation(_rrow(at_our_starbase=False))['repair_reason']
    assert _repair_expectation(_rrow(hull_pct=100.0, armor_pct=100.0)) == {}
