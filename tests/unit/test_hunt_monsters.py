"""beatable_monsters / hunt_monsters (minister 2258.11, emperor: "can we auto clean these?"). Hand-built snapshot only."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from stellaris_mcp import actions_fleets, actions_war

SCRIPTS = Path(__file__).resolve().parents[2] / '.claude' / 'skills' / 'stellaris-minister' / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import tick_lib as T  # noqa: E402

ME, TIYANKI, AMOEBA, VLUUR, FE, EMPIRE = '1', '20', '21', '22', '30', '40'
TYPES = {ME: 'default', TIYANKI: 'tiyanki', AMOEBA: 'amoeba', VLUUR: 'guardian_vluur', FE: 'fallen_empire', EMPIRE: 'default'}


def fleet(at, power, ship_class='shipclass_military', order=None, dest=None):
    mm = {'state': 'move_idle' if dest is None else 'move_galaxy', 'coordinate': {'origin': at},
          'target_coordinate': {'origin': 4294967295 if dest is None else dest}}
    f = {'ship_class': ship_class, 'military_power': power, 'movement_manager': mm}
    if order is not None:
        f['current_order'] = order
    return f


def snap(owned: dict, fe_border=None):
    """owned: country id -> {fleet id: fleet}."""
    F = {fid: f for fl in owned.values() for fid, f in fl.items()}
    countries = {cid: {'name': f'C{cid}', 'type': TYPES[cid],
                       'fleets_manager': {'owned_fleets': [{'fleet': int(k)} for k in owned.get(cid, {})]}} for cid in TYPES}
    sections = {'fleet': F}
    return SimpleNamespace(date='2258.11.01', player_country_id=lambda: 1, countries=lambda: countries,
                           country=lambda cid: (str(cid), countries.get(str(cid))),
                           _section=lambda k: sections.get(k, {}), _system_name=lambda x: f'Sys{x}',
                           fallen_empire_border=lambda loc: (fe_border or {}).get(str(loc), []))


class Ctx:
    def __init__(self, s):
        self.s = s

    def snapshot(self, max_age_s=60):
        return self.s


@pytest.fixture
def world(monkeypatch):
    state = {'wars': set(), 'routes': {}, 'calls': [], 'ctrl': {}}
    # systems 1-3 ours (0 jumps), 4-6 one jump out, 9 seen only through our fleet; 50 is far away (not seen)
    seen = {'1': 0, '2': 0, '3': 0, '4': 1, '5': 1, '6': 1, '9': 'fleet'}
    monkeypatch.setattr(actions_fleets, '_visible_systems', lambda s, n: dict(seen))
    monkeypatch.setattr(actions_fleets, '_system_controllers', lambda s: dict(state['ctrl']))
    monkeypatch.setattr(actions_fleets, '_at_war_with', lambda s: set(state['wars']))
    monkeypatch.setattr(actions_war, 'hostile_to_us', lambda s: set())

    def route(s, src, dst):
        p = state['routes'].get((str(src), str(dst)), [str(src), str(dst)])
        return p, {}, {}
    monkeypatch.setattr(actions_war, '_route', route)

    def attack(ctx, fid, tid, append=False, dry_run=False, force=False):
        state['calls'].append((fid, tid, dry_run))
        return {'ok': True, 'dry_run': dry_run}
    monkeypatch.setattr(actions_war, '_attack_fleet', attack)
    return state


def ids(rows):
    return sorted(r['fleet_id'] for r in rows)


def test_only_huntable_fauna_is_listed_never_empires_guardians_or_unseen(world):
    s = snap({ME: {'1': fleet(1, 1000)},
              TIYANKI: {'100': fleet(2, 200), '101': fleet(50, 50)},   # 101 far away: not seen
              VLUUR: {'200': fleet(3, 100)},                            # guardian: never
              FE: {'300': fleet(4, 100)}, EMPIRE: {'400': fleet(5, 10)}})
    r = actions_fleets._monster_scan(s)
    assert ids(r['beatable']) == [100] and r['skipped'] == []
    assert r['my_strongest_fleet_power'] == 1000


def test_ratio_and_fallen_empire_systems_go_to_skipped(world):
    world['ctrl'] = {'6': FE}
    s = snap({ME: {'1': fleet(1, 1000)},
              TIYANKI: {'100': fleet(2, 600), '101': fleet(5, 100), '102': fleet(6, 100), '103': fleet(9, 300)}},
             fe_border={'5': [{'name': 'Old Ones', 'fe_system': 'Sys7'}]})
    r = actions_fleets._monster_scan(s)
    assert ids(r['beatable']) == [103]  # seen through our fleet ('fleet' jumps) sorts with the border
    why = {x['fleet_id']: x['reason'] for x in r['skipped']}
    assert 'too strong' in why[100] and 'Old Ones' in why[101] and 'held by a fallen empire' in why[102]
    assert ids(actions_fleets._monster_scan(s, ratio=0.7)['beatable']) == [100, 103]


def test_hunt_dry_run_sends_the_nearest_strong_enough_idle_fleet(world):
    world['routes'] = {('1', '2'): ['1', '3', '4', '2'], ('3', '2'): ['3', '2']}
    s = snap({ME: {'1': fleet(1, 2000), '2': fleet(3, 500), '3': fleet(3, 300)},
              TIYANKI: {'100': fleet(2, 200)}})
    r = actions_fleets._hunt_monsters(Ctx(s))
    assert r['dry_run'] is True and r['ok'] is True
    assert [(o['fleet_id'], o['target']['fleet_id'], o['jumps']) for o in r['orders']] == [(2, 100, 1)]
    assert world['calls'] == [(2, 100, True)]
    actions_fleets._hunt_monsters(Ctx(s), dry_run=False)
    assert world['calls'][-1] == (2, 100, False)


def test_busy_fleets_are_not_used(world):
    s = snap({ME: {'1': fleet(1, 2000, dest=4), '2': fleet(1, 2000, order={'move': {'target': 7}}),
                   '3': fleet(1, 1, ship_class='shipclass_constructor')},
              TIYANKI: {'100': fleet(2, 200)}})
    r = actions_fleets._hunt_monsters(Ctx(s))
    assert r['orders'] == [] and world['calls'] == []
    assert ids(r['not_hunted']) == [100] and 'no idle fleet' in r['not_hunted'][0]['reason']


def test_target_already_ordered_is_left_alone(world):
    s = snap({ME: {'1': fleet(1, 2000), '2': fleet(1, 2000, dest=2, order={'follow': {'target': 100}})},
              TIYANKI: {'100': fleet(2, 200)}})
    r = actions_fleets._hunt_monsters(Ctx(s))
    assert r['orders'] == [] and 'already has an order' in r['not_hunted'][0]['reason']


def test_a_strong_monster_on_the_route_refuses_the_hunt(world):
    world['routes'] = {('1', '2'): ['1', '4', '2']}
    s = snap({ME: {'1': fleet(1, 1000)}, TIYANKI: {'100': fleet(2, 200)}, AMOEBA: {'110': fleet(4, 900)}})
    r = actions_fleets._hunt_monsters(Ctx(s), target_ids=[100])
    assert r['orders'] == [] and 'hostile fleets on the way' in r['not_hunted'][0]['reason']


def test_war_refuses_unless_allowed_and_filters_apply(world):
    world['wars'] = {EMPIRE}
    s = snap({ME: {'1': fleet(1, 1000), '2': fleet(1, 1000)}, TIYANKI: {'100': fleet(2, 200)}, AMOEBA: {'110': fleet(3, 100)}})
    r = actions_fleets._hunt_monsters(Ctx(s))
    assert r['ok'] is False and 'at war' in r['refused'] and world['calls'] == []
    r = actions_fleets._hunt_monsters(Ctx(s), allow_in_war=True, fleet_ids='2', target_ids='[110]')
    assert [(o['fleet_id'], o['target']['fleet_id']) for o in r['orders']] == [(2, 110)]


def test_tick_monsters_line():
    data = {'monsters': {'beatable': [{'fleet_id': i, 'name': f'T{i}', 'type': 'tiyanki', 'power': 10, 'system': 'Sol'}
                                      for i in range(8)]}}
    line = T._monsters_line(data)
    assert line.startswith('MONSTERS beatable (run_action hunt_monsters') and '(+2 more)' in line and "'T5'" in line
    assert T._monsters_line({'monsters': {'beatable': []}}) == 'MONSTERS beatable: none'
    assert 'monsters' in T.DOMAIN_CALLS['fleet'] and T.CALLS['monsters'][1]['name'] == 'beatable_monsters'
