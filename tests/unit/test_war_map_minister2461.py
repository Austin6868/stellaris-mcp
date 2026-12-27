"""Minister 2461 war_map gaps: idle alerts for every idle warfleet (federation ones too) dated like the strong entry,
ANSWERED only for fleets at / ordered into the threatened system, ALERT NOT BOMBARDING, enemy_targets default limit, and the
claim cost estimate without the offensive-war x2 (Furud 292: estimate 350, the game charged 180)."""
import copy
from types import SimpleNamespace

import pytest

from stellaris_mcp import actions_combat, actions_core, actions_fleets, actions_war, gamestate
from test_fleet_idle import idle_alerts, run, two_runs
from test_minister_gaps_2400 import _OUR_FLEETS, _Ctx, _snap
from test_war_guard import ENEMY, fleet, snap, wmap, world  # noqa: F401  (world: the toy galaxy's autouse fixture)


@pytest.fixture
def fed(monkeypatch):
    """Fleets carrying 'fed' in the toy data count as federation fleets."""
    monkeypatch.setattr(gamestate, 'is_federation_fleet', lambda f, ships, designs: bool(f.get('fed')))


# --- 1 / 2: every idle fleet alerted, alert date = the strong entry's idle_since / idle_days -------------------------------

def test_two_idle_fleets_in_one_system_both_alert_federation_included(fed):
    f12 = fleet(1, 4000)
    f12['fed'] = True
    m = two_runs({'11': fleet(1, 3000), '12': f12}, '2449.01.19')  # 40 days at home
    a11, a12 = idle_alerts(m, '11'), idle_alerts(m, '12')
    assert len(a11) == 1 and len(a12) == 1
    assert '[federation]' in a12[0] and '[federation]' not in a11[0]
    # a federation fleet is not merged into one of ours (and vice versa)
    assert 'merge_fleets' not in a11[0] and 'merge_fleets' not in a12[0]


def test_alert_date_equals_the_strong_entry():
    first = run({'11': fleet(1, 3000)})
    # a stale idle clock from an older memory must not leak into the alert: both come from quiet_since
    mem = dict(first['_memory'], idle_since={'11': '2440.01.01'})
    m = run({'11': fleet(1, 3000)}, memory=mem, date='2449.01.19')
    e = next(x for x in m['strong'] if x['fleet_id'] == 11)
    a = idle_alerts(m, '11')
    assert e['idle_since'] == '2448.12.09' and e['idle_days'] == 40
    assert len(a) == 1 and f"idle since {e['idle_since']} ({e['idle_days']} days)" in a[0]


# --- 3: ANSWERED only at / ordered into the threatened system -------------------------------------------------------------

def test_a_fleet_heading_to_a_neighbour_does_not_answer_the_threat():
    m = wmap({'11': fleet(5, 10000, dest=4), '12': fleet(1, 9000)})  # threat in 3; 11 goes to the neighbour 4
    a = m['assignments'][0]
    assert a['status'] == 'send' and a['move_fleet'] and all(x['system_id'] == 3 for x in a['move_fleet'])


def test_a_fleet_ordered_into_the_threatened_system_answers():
    m = wmap({'11': fleet(5, 10000, dest=3), '12': fleet(1, 9000)})
    a = m['assignments'][0]
    assert a['status'] == 'answered' and a['move_fleet'] == [] and [f['fleet_id'] for f in a['fleets']] == [11]


# --- 4: ALERT NOT BOMBARDING ---------------------------------------------------------------------------------------------

D0 = '2448.12.09'


def nb_run(fl, holds=None, memory=None, date=D0, orbit=None, order=None):
    """Fleet 11 sits in the enemy's system 6, where the enemy colony planet 60 is (and planet 61, no colony)."""
    s = snap(fl)
    secs = {'planets': {'planet': {'60': {'name': {'key': 'Kamak'}, 'colony': 7, 'owner': int(ENEMY), 'controller': int(ENEMY),
                                          'coordinate': {'origin': 6}},
                                   '61': {'name': {'key': 'Rock'}, 'coordinate': {'origin': 6}}}}}
    base = s._section
    s._section = lambda k: secs[k] if k in secs else base(k)
    s.date = date
    if orbit is not None:
        fl['11']['movement_manager']['orbit'] = {'orbitable': {'planet': orbit}}
    if order is not None:
        fl['11']['current_order'] = {'orbit_planet_order': {'orbitable': {'planet': order}, 'star': {'planet': 59}}}
    return actions_war.war_map_of(s, {'wars': [{'war_id': '7'}], 'occupied_systems': []}, {}, memory, holds=holds or {})


def nb_alerts(m):
    return [a for a in m['alerts'] if a.startswith('ALERT NOT BOMBARDING')]


@pytest.fixture
def at_war(monkeypatch):
    monkeypatch.setattr(actions_fleets, '_at_war_with', lambda s: {ENEMY})


def test_not_bombarding_with_a_bombard_hold_alerts_at_once(at_war):
    held = {'11': {'reason': 'Bombarding Kamak', 'until_date': '2460.01.01'}}
    a = nb_alerts(nb_run({'11': fleet(6, 3000)}, holds=held))
    assert len(a) == 1 and a[0].startswith('ALERT NOT BOMBARDING 11 ')
    assert 'orbiting the star, not a planet - move_fleet {fleet_id:11, planet_id:60} (Kamak)' in a[0]
    assert 'fleet_hold says "Bombarding Kamak"' in a[0]


def test_not_bombarding_without_hold_after_7_days(at_war):
    fl = {'11': fleet(6, 3000)}
    first = nb_run(fl)
    assert nb_alerts(first) == []
    assert nb_alerts(nb_run(fl, memory=first['_memory'], date='2448.12.14')) == []  # 5 days
    a = nb_alerts(nb_run(fl, memory=first['_memory'], date='2448.12.17'))  # 8 days
    assert len(a) == 1 and 'in the system since 2448.12.09 (8 days)' in a[0]


def test_not_bombarding_skips_other_holds_and_a_fleet_orbiting_the_colony(at_war):
    other = {'11': {'reason': 'guarding the chokepoint', 'until_date': '2460.01.01'}}
    assert nb_alerts(nb_run({'11': fleet(6, 3000)}, holds=other)) == []
    bomb = {'11': {'reason': 'bombard', 'until_date': '2460.01.01'}}
    assert nb_alerts(nb_run({'11': fleet(6, 3000)}, holds=bomb, orbit=60, order=60)) == []
    # minister 2468 (727): in orbit of the colony with no orbit_planet_order (stance change) bombards nothing
    bare = nb_alerts(nb_run({'11': fleet(6, 3000)}, holds=bomb, orbit=60))
    assert len(bare) == 1 and 'in orbit of Kamak without an orbit_planet_order' in bare[0]
    rock = nb_alerts(nb_run({'11': fleet(6, 3000)}, holds=bomb, orbit=61))
    assert len(rock) == 1 and 'orbiting Rock, not an enemy colony' in rock[0]


def test_not_bombarding_realerts_after_30_days(at_war):
    held = {'11': {'reason': 'bombard', 'until_date': '2460.01.01'}}
    fl = {'11': fleet(6, 3000)}
    m1 = nb_run(fl, holds=held)
    assert len(nb_alerts(m1)) == 1 and m1['_memory']['not_bombarding_alerted'] == {'11@6': D0}
    m2 = nb_run(fl, holds=held, memory=m1['_memory'], date='2448.12.29')  # 20 days: quiet
    assert nb_alerts(m2) == [] and m2['_memory']['not_bombarding_alerted'] == {'11@6': D0}
    m3 = nb_run(fl, holds=held, memory=m2['_memory'], date='2449.01.10')  # 32 days
    assert len(nb_alerts(m3)) == 1 and m3['_memory']['not_bombarding_alerted'] == {'11@6': '2449.01.10'}


# --- 6: enemy_targets default limit 10 ------------------------------------------------------------------------------------

def test_enemy_targets_country_id_only_returns_ten_of_forty(monkeypatch):
    monkeypatch.setattr(actions_combat, '_vision', lambda _s: {'1', '2', '3'})
    s = _snap(_OUR_FLEETS, owned=['7', '8'])
    G = s.gs.data['galactic_object'] = copy.deepcopy(s.gs.data['galactic_object'])
    P = s.gs.data['planets']['planet']
    extra = [str(200 + i) for i in range(38)]  # Brius and Dimm + 38 more known Othari systems behind Dimm = 40
    for sid in extra:
        G[sid] = {'name': {'key': f'X{sid}'}, 'planet': [f'9{sid}'], 'hyperlane': [{'to': '4', 'length': 50}], 'discovery': ['0', '5']}
        G['4']['hyperlane'].append({'to': sid, 'length': 50})
        P[f'9{sid}'] = {'name': {'key': f'P{sid}'}, 'controller': '5', 'owner': '5', 'colony': f'8{sid}', 'coordinate': {'origin': sid}}
    holders = {'1': '0', '3': '5', '4': '5', '5': '5', **{x: '5' for x in extra}}  # (the war_guard toy owners are autouse here)
    monkeypatch.setattr(actions_war, '_system_owners', lambda s_: dict(holders))
    monkeypatch.setattr(actions_war, '_system_controllers', lambda s_: dict(holders))
    r = actions_war._enemy_targets(_Ctx(s), country_id=5)
    assert len(r['targets']) == 10 and r['targets_omitted'] == 30
    assert len(actions_war._enemy_targets(_Ctx(s), country_id=5, limit=0)['targets']) == 40


# --- 5: claim cost estimate ---------------------------------------------------------------------------------------------

DEFINES = {'CLAIM_COST_BASE': 50.0, 'CLAIM_COST_STARBASE': 25.0, 'CLAIM_COST_COLONY': 25.0, 'CLAIM_COST_DISTANCE': 25.0,
           'CLAIM_COST_MULT_OFFENSIVE_WAR': 1.0, 'CLAIM_COST_MAX': 1000.0}


def claim_snap(influence=300.0):
    """Lanes 1-2-3-4, we own 1; system 4 has a colony and a starhold (Furud 292 as in 2461: 3 jumps)."""
    G = {str(k): {'hyperlane': [{'to': t} for t in v]} for k, v in {1: [2], 2: [1, 3], 3: [2, 4], 4: [3]}.items()}
    G['4'].update(planet=[40], starbases=[400])
    sections = {'galactic_object': G, 'planets': {'planet': {'40': {'colony': 7}}},
                'starbase_mgr': {'starbases': {'400': {'level': 'starbase_level_starhold'}}}}
    econ = {'influence': influence}
    countries = {'0': {'modules': {'standard_economy_module': {'resources': econ}}}}
    return SimpleNamespace(date='2461.01.01', player_country_id=lambda: 0, owned_system_ids=lambda: ['1'],
                           _section=lambda k: sections.get(k, {}), country=lambda c: (str(c), countries.get(str(c))),
                           econ=econ)


@pytest.fixture
def defines(monkeypatch):
    monkeypatch.setattr(actions_war, '_claim_define', lambda n: DEFINES.get(n))
    monkeypatch.setattr(gamestate, '_resources', lambda d: dict(d or {}))


def test_claim_estimate_has_no_offensive_war_doubling(defines):
    s = claim_snap()
    # 50 + 25 starhold + 25 colony + 3 x 25 = 175 for attacker and defender alike (the game charged 180 for Furud)
    assert actions_war.claim_cost_estimate(s, '4', 3, True) == 175 == actions_war.claim_cost_estimate(s, '4', 3, False)
    assert actions_war._claim_jumps(s, '4') == 3 and actions_war._claim_jumps(s, '1') == 0


class _Pipe:
    def __init__(self):
        self.calls = []

    def request(self, op, **kw):
        self.calls.append((op, kw))
        return {'game_ok': True, 'output': 'ok'}


def test_claim_system_dry_run_gives_the_estimate_and_a_real_claim_reads_the_spend(defines):
    s, pipe = claim_snap(300.0), _Pipe()
    ctx = SimpleNamespace(snapshot=lambda *_a, **_k: s, pipe=lambda: pipe)
    fn = actions_war._claim_system.__wrapped__ if hasattr(actions_war._claim_system, '__wrapped__') else actions_war._claim_system
    r = fn(ctx, 4, dry_run=True)
    assert r['ok'] and r['claim_cost_estimate'] == 175 and 'ESTIMATE' in r['claim_cost_note'] and 'post_check' not in r
    r = fn(ctx, 4)
    assert r['post_check'] == {'check': 'claim_spent', 'system_id': 4, 'influence_before': 300.0}
    assert 'claim_spent' in actions_core._POST_CHECKS
    # after the claim: influence 120, our claim on the system
    s.econ['influence'] = 120.0
    s._section('galactic_object')['4']['claims'] = [{'owner': 0, 'level': 1}]
    res = dict(r)
    assert actions_core._apply_post_check(ctx, res, s) is False
    assert res['influence_spent'] == 180.0 and res['claim_seen'] is True and 'post_check' not in res


# --- minister 2468: HOLD BROKEN -----------------------------------------------------------------------------------------

def hb_run(fl, hold_sys=6, order=None, memory=None, date=D0, reason='bombard Kamak', kind=None):
    """nb_run's world, system 6 lists planets 60 / 61; fleet 11 held there."""
    if order is not None:
        fl['11']['current_order'] = order
    s = snap(fl)
    secs = {'planets': {'planet': {'60': {'name': {'key': 'Kamak'}, 'colony': 7, 'owner': int(ENEMY), 'controller': int(ENEMY),
                                          'coordinate': {'origin': 6}},
                                   '61': {'name': {'key': 'Rock'}, 'coordinate': {'origin': 6}}}}}
    base = s._section

    def sec(k):
        if k in secs:
            return secs[k]
        v = base(k)
        if k == 'galactic_object':
            v = copy.deepcopy(v or {})
            v.setdefault('6', {})['planet'] = [60, 61]
        return v
    s._section = sec
    s.date = date
    held = {'11': {'reason': reason, 'until_date': '2460.01.01', 'system_id': str(hold_sys), **({'kind': kind} if kind else {})}}
    return actions_war.war_map_of(s, {'wars': [{'war_id': '7'}], 'occupied_systems': []}, {}, memory, holds=held)


def hb_alerts(m):
    return [a for a in m['alerts'] if a.startswith('ALERT HOLD BROKEN')]


ORBIT60 = {'orbit_planet_order': {'orbitable': {'planet': 60}, 'star': {'planet': 59}}}


def test_hold_with_its_orbit_order_is_kept(at_war):
    m = hb_run({'11': fleet(6, 3000)}, order=copy.deepcopy(ORBIT60))
    assert hb_alerts(m) == [] and nb_alerts(m) == []


def test_hold_without_an_orbit_order_is_broken_and_stops_silencing(at_war):
    m = hb_run({'11': fleet(6, 3000)})
    (a,) = hb_alerts(m)
    assert a.startswith('ALERT HOLD BROKEN 11 ') and 'no orbit_planet_order' in a and 'fleet_hold remove:true' in a
    # the hold no longer silences NOT BOMBARDING; the reason line is the time in system, not the hold
    assert len(nb_alerts(m)) == 0 or 'fleet_hold says' not in nb_alerts(m)[0]
    later = hb_run({'11': fleet(6, 3000)}, memory=m['_memory'], date='2448.12.20')
    assert hb_alerts(later) == []  # 11 days: deduped
    nb = nb_alerts(later)
    assert len(nb) == 1 and 'in the system since' in nb[0]
    again = hb_run({'11': fleet(6, 3000)}, memory=later['_memory'], date='2449.01.12')
    assert len(hb_alerts(again)) == 1


def test_hold_left_behind_is_broken_unless_heading_back(at_war):
    (a,) = hb_alerts(hb_run({'11': fleet(5, 3000)}))
    assert 'left its hold system' in a
    assert hb_alerts(hb_run({'11': fleet(5, 3000, dest=6)})) == []


def test_fleet_roster_flags_a_broken_hold(at_war):
    s = snap({'11': fleet(6, 3000)})
    held = {'11': {'reason': 'guard', 'until_date': '2460.01.01', 'system_id': '6', 'kind': 'bombard'}}
    r = actions_war.fleet_roster_of(s, holds=held)
    h = next(x for x in r['fleets'] if x['fleet_id'] == 11)['hold']
    assert h['active'] and 'no orbit_planet_order' in h['broken']
    # an older hold entry without system_id is never broken
    r = actions_war.fleet_roster_of(s, holds={'11': {'reason': 'guard', 'until_date': '2460.01.01'}})
    assert 'broken' not in next(x for x in r['fleets'] if x['fleet_id'] == 11)['hold']


# --- minister 2470.07: parked holds -------------------------------------------------------------------------------------
# federation fleets 50332321 / 134220014 were held "deliberately parked" at home, never had an orbit order, and got HOLD BROKEN
# and IDLE FLEET. A park hold breaks only by leaving its system.

def test_park_hold_without_orbit_is_kept_and_silences_idle(at_war):
    m = hb_run({'11': fleet(6, 3000)}, kind='park', reason='federation fleet, deliberately parked')
    assert hb_alerts(m) == []
    later = hb_run({'11': fleet(6, 3000)}, kind='park', memory=m['_memory'], date='2449.06.01')
    assert hb_alerts(later) == [] and idle_alerts(later) == []
    # leaving the hold system still breaks a park hold
    (a,) = hb_alerts(hb_run({'11': fleet(5, 3000)}, kind='park'))
    assert 'left its hold system' in a


def test_older_hold_without_kind_in_a_system_with_no_enemy_colony_is_a_park(at_war):
    s = snap({'11': fleet(6, 3000)})  # system 6 has no enemy colony here
    hold = {'reason': 'federation fleet, parked', 'until_date': '2460.01.01', 'system_id': '6'}
    assert actions_war.hold_kind(s, s._section('fleet')['11'], hold) == 'park'
    r = actions_war.fleet_roster_of(s, holds={'11': hold})
    assert 'broken' not in next(x for x in r['fleets'] if x['fleet_id'] == 11)['hold']
    # with an enemy colony there, an older hold still expects the orbit (minister 2468)
    (a,) = hb_alerts(hb_run({'11': fleet(6, 3000)}))
    assert 'no orbit_planet_order' in a


def test_fleet_hold_default_kind_follows_the_orbit_order(at_war, monkeypatch, tmp_path):
    from types import SimpleNamespace
    monkeypatch.setattr(actions_war, '_fleet_holds_path', lambda: tmp_path / 'fleet_holds.json')
    s = snap({'11': dict(fleet(6, 3000), current_order=copy.deepcopy(ORBIT60))})
    base = s._section

    def sec(k):
        v = base(k)
        if k == 'galactic_object':
            v = copy.deepcopy(v or {})
            v.setdefault('6', {})['planet'] = [60, 61]
        return v
    s._section = sec
    ctx = SimpleNamespace(snapshot=lambda *_a, **_k: s)
    assert actions_war._fleet_hold(ctx, 11, reason='bombard', until_date='2460.01.01')['hold']['kind'] == 'bombard'


# minister 2468.09: the held fleets were transports waiting for warfleet 727's bombardment of Nugaan II; 727 lost its orbit
# order and the transports' holds kept quiet. A held transport needs no orbit itself: its hold breaks when no warfleet of ours
# keeps an orbit_planet_order on an enemy colony of the hold system.

def test_held_transport_is_kept_while_a_warfleet_bombards(at_war):
    tr = fleet(6, 0, ship_class='shipclass_transport')
    m = hb_run({'11': tr, '12': dict(fleet(6, 3000), current_order=copy.deepcopy(ORBIT60))})
    assert hb_alerts(m) == []


def test_held_transport_breaks_when_the_bombardment_stops(at_war):
    tr = fleet(6, 0, ship_class='shipclass_transport')
    m = hb_run({'11': tr, '12': dict(fleet(6, 3000), current_order={'aggressive_stance_fleet_order': {}})})
    (a,) = hb_alerts(m)
    assert 'no warfleet of ours bombards enemy colony Kamak 60 (no orbit_planet_order, no fresh last_bombardment)' in a
    assert '<bombarding warfleet>' in a
    # the warfleet itself, unheld, gets NOT BOMBARDING once it has sat there a while
    fl = {'11': fleet(6, 0, ship_class='shipclass_transport'),
          '12': dict(fleet(6, 3000), current_order={'aggressive_stance_fleet_order': {}})}
    later = hb_run(fl, memory=m['_memory'], date='2448.12.20')
    assert any(x.startswith('ALERT NOT BOMBARDING 12 ') for x in nb_alerts(later))


# --- minister 2470.04: LANDING STALLED ----------------------------------------------------------------------------------
# TF22 reached Euterpe with a land_armies_order queued behind its orbit and did not land for 12 days; re-issuing landed it.

LAND60 = {'land_armies_order': {'planet': 60}}


def ls_alerts(m):
    return [a for a in m['alerts'] if a.startswith('ALERT LANDING STALLED')]


def transport(at=6, current=None, queued=None):
    tr = fleet(at, 0, ship_class='shipclass_transport')
    if current is not None:
        tr['current_order'] = copy.deepcopy(current)
    if queued is not None:
        tr['order'] = copy.deepcopy(queued)
    return tr


def test_landing_stalled_after_5_days_and_dedupe(at_war):
    first = nb_run({'11': transport(current=ORBIT60, queued=LAND60)})
    assert ls_alerts(first) == [] and first['_memory']['landing_wait_since'] == {'11': f'60|{D0}'}
    m4 = nb_run({'11': transport(current=ORBIT60, queued=LAND60)}, memory=first['_memory'], date='2448.12.13')
    assert ls_alerts(m4) == []
    m5 = nb_run({'11': transport(current=ORBIT60, queued=LAND60)}, memory=m4['_memory'], date='2448.12.14')
    (a,) = ls_alerts(m5)
    assert a.startswith('ALERT LANDING STALLED 11 ') and 'Kamak 60 queued behind orbit_planet_order' in a
    assert f'waiting since {D0} (5 days)' in a and 're-issue land_armies {fleet_id:11, planet_id:60}' in a
    m9 = nb_run({'11': transport(current=ORBIT60, queued=LAND60)}, memory=m5['_memory'], date='2448.12.18')
    assert ls_alerts(m9) == []  # 4 days after the alert
    m15 = nb_run({'11': transport(current=ORBIT60, queued=LAND60)}, memory=m9['_memory'], date='2448.12.24')
    assert len(ls_alerts(m15)) == 1


def test_landing_stalled_active_order_and_what_is_left_alone(at_war, monkeypatch):
    m = nb_run({'11': transport(current=LAND60)}, memory={'landing_wait_since': {'11': '60|2448.12.01'}})
    (a,) = ls_alerts(m)
    assert 'Kamak 60 active' in a and '(8 days)' in a
    old = {'landing_wait_since': {'11': '60|2448.12.01'}}
    # a warfleet, a transport elsewhere / moving, a landing order on another system's planet: no alert
    assert ls_alerts(nb_run({'11': dict(fleet(6, 3000), current_order=copy.deepcopy(LAND60))}, memory=old)) == []
    assert ls_alerts(nb_run({'11': transport(at=5, current=LAND60)}, memory=old)) == []
    moving = transport(current=LAND60)
    moving['movement_manager'] = fleet(5, 0, dest=6)['movement_manager']
    assert ls_alerts(nb_run({'11': moving}, memory=old)) == []
    # a ground battle on the planet: landed
    monkeypatch.setattr(actions_war, 'ground_combat_status', lambda s: [{'planet_id': 60}])
    m = nb_run({'11': transport(current=LAND60)}, memory=old)
    assert ls_alerts(m) == [] and m['_memory']['landing_wait_since'] == {}


def test_landing_stalled_memory_resets_on_a_new_target(at_war):
    m = nb_run({'11': transport(current=LAND60)}, memory={'landing_wait_since': {'11': '61|2448.11.01'}})
    assert ls_alerts(m) == [] and m['_memory']['landing_wait_since'] == {'11': f'60|{D0}'}
