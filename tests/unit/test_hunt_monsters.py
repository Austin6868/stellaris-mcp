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
DRONES, ASTEROID = '23', '24'
TYPES = {ME: 'default', TIYANKI: 'tiyanki', AMOEBA: 'amoeba', VLUUR: 'guardian_vluur', FE: 'fallen_empire', EMPIRE: 'default',
         DRONES: 'drone_faction', ASTEROID: 'asteroid_faction'}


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
    monkeypatch.setattr(actions_fleets, 'HUNT_ETA_WAIT_S', 0)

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


def moving(f, eta):
    f['movement_manager'].update(state='move_galaxy', path={'date': eta})
    return f


def test_real_hunt_reads_the_game_eta_and_stops_a_too_far_hunter(world, monkeypatch):
    s = snap({ME: {'2': fleet(3, 500), '3': fleet(1, 500)}, TIYANKI: {'100': fleet(2, 200), '101': fleet(4, 100)}})
    after = snap({ME: {'2': moving(fleet(3, 500), '2259.01.01'), '3': moving(fleet(1, 500), '2261.01.25')},
                  TIYANKI: {'100': fleet(2, 200), '101': fleet(4, 100)}})
    stops = []
    monkeypatch.setattr(actions_fleets, '_stop_fleet', lambda ctx, ids, dry_run=False: stops.append(ids) or
                        {'stopped_confirmed': True})

    class Ctx2(Ctx):
        def snapshot(self, max_age_s=60):
            return self.s if max_age_s else after
    r = actions_fleets._hunt_monsters(Ctx2(s), dry_run=False, max_travel_days=180)
    by = {o['fleet_id']: o for o in r['orders']}
    assert by[2]['eta'] == '2259.01.01' and by[2]['eta_days'] == 60 and by[2]['ok']
    assert by[3]['eta_days'] > 180 and by[3]['cancelled_too_far']['stopped'] and not by[3]['ok']
    assert stops == [[3]] and r['ok'] is True
    assert [x['fleet_id'] for x in r['not_hunted']] == [by[3]['target']['fleet_id']]
    assert 'order stopped' in r['not_hunted'][0]['reason']
    # the same run with a looser limit keeps both
    stops.clear()
    r = actions_fleets._hunt_monsters(Ctx2(s), dry_run=False, max_travel_days=900)
    assert stops == [] and all(o['ok'] for o in r['orders'])


@pytest.mark.parametrize('est, limit, stopped, checked', [
    (600, 180, True, 'rough estimate (days_est)'), (100, 180, False, 'rough estimate (days_est)'),
    (600, 900, False, 'rough estimate (days_est)'), (None, 180, False, False)])
def test_no_game_date_yet_falls_back_to_the_estimate_or_says_unchecked(world, monkeypatch, est, limit, stopped, checked):
    """Minister 2290.03.08: a 9-jump hunt came back ok with eta null; the game date was ~600 days off, the limit 180."""
    from stellaris_mcp import actions_design
    monkeypatch.setattr(actions_design, 'route_estimate', lambda s, f, path, tc: {'days_est': est, 'days_basis': 'test'})
    stops = []
    monkeypatch.setattr(actions_fleets, '_stop_fleet', lambda ctx, ids, dry_run=False: stops.append(ids) or
                        {'stopped_confirmed': True})
    s = snap({ME: {'2': fleet(3, 500)}, TIYANKI: {'100': fleet(2, 200)}})
    r = actions_fleets._hunt_monsters(Ctx(s), dry_run=False, max_travel_days=limit)
    o = r['orders'][0]
    assert o['eta'] is None and o['eta_days'] is None and o['days_est'] == est and o['limit_checked'] == checked
    assert stops == ([[2]] if stopped else []) and o['ok'] is not stopped
    if stopped:
        assert 'rough route estimate' in r['not_hunted'][0]['reason'] and 'None' not in r['not_hunted'][0]['reason']
    else:
        assert ('NOT checked' if est is None else 'rough estimate') in r['warnings'][0]


def test_a_date_that_comes_late_is_still_read(world, monkeypatch):
    s = snap({ME: {'2': fleet(3, 500)}, TIYANKI: {'100': fleet(2, 200)}})
    after = snap({ME: {'2': moving(fleet(3, 500), '2259.01.01')}, TIYANKI: {'100': fleet(2, 200)}})
    reads = []

    class Late(Ctx):
        def snapshot(self, max_age_s=60):
            if max_age_s:
                return self.s
            reads.append(1)
            return after if len(reads) >= actions_fleets.HUNT_ETA_TRIES else self.s
    o = actions_fleets._hunt_monsters(Late(s), dry_run=False)['orders'][0]
    assert o['eta'] == '2259.01.01' and o['limit_checked'] == 'game arrival date'


def test_a_target_in_the_same_system_needs_no_limit(world):
    world['routes'] = {('2', '2'): ['2']}
    s = snap({ME: {'2': fleet(2, 500)}, TIYANKI: {'100': fleet(2, 200)}})
    r = actions_fleets._hunt_monsters(Ctx(s), dry_run=False)
    assert r['orders'][0]['limit_checked'] == 'target in the same system' and 'warnings' not in r


def test_dry_run_reads_no_eta_and_says_so(world):
    s = snap({ME: {'2': fleet(3, 500)}, TIYANKI: {'100': fleet(2, 200)}})
    r = actions_fleets._hunt_monsters(Ctx(s))
    assert 'eta' not in r['orders'][0] and 'days_est' in r['orders'][0] and 'arrival date' in r['note'] and r['max_travel_days'] == 180


def test_existing_hunt_shows_the_hunter_eta_and_flags_too_far(world):
    s = snap({ME: {'1': fleet(1, 2000), '3': moving(fleet(1, 2000, order={'follow': {'target': 100}}), '2261.01.25')},
              TIYANKI: {'100': fleet(2, 200)}})
    r = actions_fleets._hunt_monsters(Ctx(s))
    row = r['not_hunted'][0]
    assert row['hunters'] == [{'fleet_id': 3, 'fleet': '3', 'eta': '2261.01.25', 'eta_days': 804}]
    assert 'stop_fleet 3' in row['too_far']


def test_busy_fleets_are_not_used(world):
    s = snap({ME: {'1': fleet(1, 2000, dest=4), '2': fleet(1, 2000, order={'move': {'target': 7}}),
                   '3': fleet(1, 1, ship_class='shipclass_constructor')},
              TIYANKI: {'100': fleet(2, 200)}})
    r = actions_fleets._hunt_monsters(Ctx(s))
    assert r['orders'] == [] and world['calls'] == []
    assert ids(r['not_hunted']) == [100] and 'no idle fleet' in r['not_hunted'][0]['reason']


STANCE = {'aggressive_stance_fleet_order': {'target': 4294967295, 'bombard_target': 4294967295}}


@pytest.mark.parametrize('order', [STANCE, {'orbit_planet_order': {'orbitable': {'planet': 7}}},
                                   {'move_to_system_point_order': {}}])
def test_a_fleet_standing_still_under_a_stance_order_hunts(world, order):
    """Minister 2287.06.18: both fleets stood still at Awarth under aggressive_stance_fleet_order, 'no idle fleet'."""
    s = snap({ME: {'1': fleet(1, 2000, order=order)}, TIYANKI: {'100': fleet(2, 200)}})
    r = actions_fleets._hunt_monsters(Ctx(s))
    assert [(o['fleet_id'], o['target']['fleet_id']) for o in r['orders']] == [(1, 100)]


def test_a_stance_fleet_with_something_to_do_is_not_used_and_the_reason_says_what(world):
    world['wars'] = {EMPIRE}
    bomb = fleet(1, 2000, order=STANCE)
    bomb['movement_manager']['orbit'] = {'orbitable': {'planet': 7}}
    queued = dict(fleet(1, 2000, order=STANCE), order=[{'move_to_system_point_order': {}}])
    s = snap({ME: {'1': bomb, '2': queued, '3': fleet(1, 2000, order={'repair_fleet_order': {}}),
                   '4': fleet(1, 2000, order=STANCE, dest=4), '5': fleet(1, 10)}, TIYANKI: {'100': fleet(2, 200)}})
    planets = {'planet': {'7': {'owner': int(EMPIRE), 'last_bombardment': s.date}}}
    inner = s._section
    s._section = lambda k: planets if k == 'planets' else inner(k)
    r = actions_fleets._hunt_monsters(Ctx(s), allow_in_war=True)
    why = r['not_hunted'][0]['reason']
    assert r['orders'] == [] and world['calls'] == []
    assert '1: bombarding planet 7' in why and '2: has queued orders' in why and '3: order repair_fleet_order' in why
    assert '4: moving to Sys4' in why and '5:' not in why  # 5 is too weak anyway


def test_target_already_ordered_is_left_alone(world):
    s = snap({ME: {'1': fleet(1, 2000), '2': fleet(1, 2000, dest=2, order={'follow': {'target': 100}})},
              TIYANKI: {'100': fleet(2, 200)}})
    r = actions_fleets._hunt_monsters(Ctx(s))
    assert r['orders'] == [] and 'already has an order' in r['not_hunted'][0]['reason']


@pytest.mark.parametrize('running', [False, True])
def test_real_run_with_no_order_gets_no_unconfirmed_warning(world, monkeypatch, running):
    """Minister 2260.10.18: every target already hunted, orders [] -> confirmed false plus the long 'game accepted the
    command but nothing changed... don't re-issue' warning, though nothing was posted."""
    from stellaris_mcp import actions_core as ac
    s = snap({ME: {'1': fleet(1, 2000), '2': fleet(1, 2000, dest=2, order={'follow': {'target': 100}})},
              TIYANKI: {'100': fleet(2, 200)}})
    raw = actions_fleets._hunt_monsters(Ctx(s), dry_run=False)
    assert raw['orders'] == [] and raw['no_command_sent'] is True and 'no order to send' in raw['note']
    assert 'no_command_sent' not in actions_fleets._hunt_monsters(Ctx(s))  # a dry run carries no marker
    monkeypatch.setattr(ac, '_before_snapshot', lambda ctx: (object(), running))
    monkeypatch.setattr(ac, '_facts', lambda s, groups=None: {})
    monkeypatch.setattr(ac, '_diff_facts', lambda a, b: [])
    monkeypatch.setattr(ac, '_mark_write', lambda age_dump=True: None)
    r = ac._with_confirmation(lambda ctx, **kw: actions_fleets._hunt_monsters(Ctx(s), **kw), 'hunt_monsters')(Ctx(s), dry_run=False)
    assert r['confirmed'] is None and 'warning' not in r and 'no_command_sent' not in r and 'changes' not in r
    assert 'no order to send' in r['note']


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


def test_event_spawned_fauna_is_hunted_but_not_the_event_asteroid(world):
    """Minister 2305.01.03: Ancient Mining Drones 3055 (drone_faction, 0.19x) never showed up."""
    s = snap({ME: {'1': fleet(1, 1000)}, DRONES: {'3055': fleet(4, 190)}, ASTEROID: {'500': fleet(3, 10)}})
    assert ids(actions_fleets._monster_scan(s)['beatable']) == [3055]
    r = actions_fleets._hunt_monsters(Ctx(s), target_ids=[3055])
    assert [(o['fleet_id'], o['target']['fleet_id']) for o in r['orders']] == [(1, 3055)] and r['not_hunted'] == []
    assert {'crystal_faction', 'amoeba_faction'} <= actions_fleets.HUNT_TYPES


def test_a_named_target_that_is_filtered_out_comes_back_with_the_reason(world):
    s = snap({ME: {'1': fleet(1, 1000), '2': fleet(9, 10)},
              TIYANKI: {'100': fleet(2, 200), '101': fleet(2, 0), '102': fleet(2, 5, 'shipclass_transport'), '103': fleet(5, 900)},
              VLUUR: {'200': fleet(3, 100)}, ASTEROID: {'500': fleet(3, 10)}})
    r = actions_fleets._hunt_monsters(Ctx(s), target_ids=[1, 100, 101, 102, 103, 200, 500])
    why = {x['fleet_id']: x['reason'] for x in r['not_hunted']}
    assert sorted(why) == [1, 101, 102, 200, 500]  # 100 is ordered, 103 (too strong) is in too_strong_or_skipped
    assert ids(r['too_strong_or_skipped']) == [103] and [o['target']['fleet_id'] for o in r['orders']] == [100]
    assert why[1] == 'our own fleet' and 'guardian_vluur' in why[200] and 'asteroid_faction' in why[500]
    assert why[101] == 'no military power' and 'not a warfleet' in why[102]
    r = actions_fleets._hunt_monsters(Ctx(s), target_ids=[200])
    assert r['orders'] == [] and 'not_hunted' in r['note']
    assert actions_fleets._hunt_monsters(Ctx(s))['not_hunted'] == []  # nobody asked: no extra rows


def test_an_unseen_target_tells_nothing_about_itself(world):
    """Fog of war: a fleet out of sight and an id that does not exist read the same."""
    s = snap({ME: {'1': fleet(1, 1000)}, TIYANKI: {'101': fleet(50, 50)}, EMPIRE: {'400': fleet(50, 77)}})
    rows = actions_fleets._hunt_monsters(Ctx(s), target_ids=[101, 400, 999])['not_hunted']
    assert ids(rows) == [101, 400, 999]
    assert all(set(x) == {'fleet_id', 'reason'} for x in rows) and len({x['reason'] for x in rows}) == 1


def test_tick_monsters_line():
    data = {'monsters': {'beatable': [{'fleet_id': i, 'name': f'T{i}', 'type': 'tiyanki', 'power': 10, 'system': 'Sol'}
                                      for i in range(8)]}}
    line = T._monsters_line(data)
    assert line.startswith('MONSTERS beatable (run_action hunt_monsters') and '(+2 more)' in line and "'T5'" in line
    assert T._monsters_line({'monsters': {'beatable': []}}) == 'MONSTERS beatable: none'
    assert 'monsters' in T.DOMAIN_CALLS['fleet'] and T.CALLS['monsters'][1]['name'] == 'beatable_monsters'


# ---- a hunt follows its target (minister 2292.01: the 1st Fleet followed one herd into the whales' home system) ----
def follow(tid):
    return {'follow_order': {'fleet': int(tid), 'attack_when_in_range': True}}


def test_a_hunt_led_out_of_our_sight_is_risky_and_tells_no_hidden_strength(world):
    s = snap({ME: {'1': moving(fleet(1, 2000, order=follow(100), dest=50), '2259.10.30')},
              TIYANKI: {'100': fleet(50, 500), '101': fleet(50, 4780), '102': fleet(50, 3333)}})
    [r] = actions_fleets.risky_hunts(s)
    assert (r['fleet_id'], r['target_id'], r['system_id'], r['why'], r['arrives']) == (1, 100, 50, 'unseen', '2259.10.30')
    assert 'do not see' in r['text'] and 'stop_fleet 1' in r['text']
    assert not any(x in str(r) for x in ('4780', '3333', '8613', '101', '102'))  # fog of war
    out = actions_fleets._hunt_monsters(Ctx(s))
    assert [x['fleet_id'] for x in out['risky_hunts']] == [1] and r['text'] in out['warnings']


def test_a_hunt_into_a_visible_pack_is_risky_but_a_lone_target_is_not(world):
    ours = {'1': fleet(1, 2000, order=follow(100), dest=2)}
    lone = snap({ME: ours, TIYANKI: {'100': fleet(2, 900)}})
    assert actions_fleets.risky_hunts(lone) == []
    pack = snap({ME: ours, TIYANKI: {'100': fleet(2, 500), '101': fleet(2, 400), '102': fleet(2, 300)}})
    [r] = actions_fleets.risky_hunts(pack)
    assert r['why'] == 'outnumbered' and r['threats'][0]['power'] == 1200 and r['threats'][0]['fleets'] == [100, 101, 102]


def test_other_orders_and_followed_non_monsters_are_no_hunts(world):
    s = snap({ME: {'1': fleet(1, 2000, dest=50, order={'move_to_system_point_order': {'system': 50}}),
                   '2': fleet(1, 2000, dest=50, order=follow(1)), '3': fleet(1, 2000)},
              TIYANKI: {'100': fleet(50, 500)}})
    assert actions_fleets.risky_hunts(s) == []


def test_small_fleets_that_are_too_strong_together_refuse_the_hunt(world):
    # each herd alone is within the ratio, the three together are not
    s = snap({ME: {'1': fleet(1, 1000)}, TIYANKI: {'100': fleet(2, 200), '101': fleet(2, 200), '102': fleet(2, 200)}})
    r = actions_fleets._monster_scan(s)
    assert r['beatable'] == [] and all('not alone' in x['reason'] for x in r['skipped']) and len(r['skipped']) == 3
    world['routes'] = {('1', '2'): ['1', '4', '2']}
    s = snap({ME: {'1': fleet(1, 1000)}, TIYANKI: {'100': fleet(2, 200)}, AMOEBA: {'101': fleet(4, 300), '102': fleet(4, 300)}})
    r = actions_fleets._hunt_monsters(Ctx(s), target_ids=[100])
    assert r['orders'] == [] and 'hostile fleets on the way' in str(r)
