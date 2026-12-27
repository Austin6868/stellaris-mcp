"""Minister 2665.08 (campaign 9, Gozam 554): three aggressive fleets sat beside the NEX citadel for months and never fought
it, combat_log said last_combat_date 0.01.01, and attack_fleet's starbase hint promised move_fleet would auto-engage.
1) combat_log takes last_combat_date from the ships' last_combat_activity (fleet_stats.combat_stats.date reads 0.01.01).
2) war_map ALERT HOSTILE STARBASE NOT ENGAGED: our warfleet idle >= N days in a system with a hostile, non-disabled armed
   starbase, suggesting move_fleet onto the body the station orbits (worked once 2665.12, failed 2666.03: offered as a try, not a rule)."""
from types import SimpleNamespace

import pytest

from stellaris_mcp import actions_combat, actions_war

SB_FLEET, SB_SHIP, ORBIT = '882', '2242', '5890'


class _Ctx:
    def __init__(self, s):
        self.s = s

    def snapshot(self, *_a, **_k):
        return self.s


def snap(date='2665.09.01', ship_combat=None, disabled=False, stats_date='0.01.01'):
    ships = {'1': {'fleet': '7', 'last_combat_activity': ship_combat} if ship_combat else {'fleet': '7'},
             '2': {'fleet': '7', 'last_combat_activity': '0.01.01'},
             SB_SHIP: {'fleet': SB_FLEET, **({'disabled': 'yes'} if disabled else {})}}
    fleets = {'7': {'ships': ['1', '2'], 'fleet_stats': {'combat_stats': {'date': stats_date}}},
              SB_FLEET: {'ships': [SB_SHIP], 'ship_class': 'shipclass_starbase',
                         'movement_manager': {'orbit': {'orbitable': {'planet': ORBIT}}}}}
    sec = {'ships': ships, 'fleet': fleets}
    return SimpleNamespace(date=date, _section=lambda k: sec.get(k, {}), player_country_id=lambda: 0)


def warfleet(combat=False, at='554', dest=None):
    f = {'movement_manager': {'coordinate': {'origin': at}, 'state': 'move_idle'}}
    return {'id': '7', 'name': '1st Fleet', 'at': at, 'dest': dest, 'combat': combat, 'f': f}


@pytest.fixture(autouse=True)
def base_here(monkeypatch):
    monkeypatch.setattr(actions_war, '_hostile_starbases', lambda s, systems: [
        {'fleet_id': int(SB_FLEET), 'name': 'Citadel', 'country_id': '9', 'country': 'NEX', 'system': 'Gozam',
         'system_id': 554, 'power': 52000, 'starbase': True, 'level': 'citadel'}] if '554' in systems else [])


def run(s, mine, since='554|2665.07.01', mem=None):
    out, new_mem = {'alerts': []}, {'pos_since': {m['id']: since for m in mine}}
    actions_war._war_map_starbase_not_engaged(s, out, new_mem, mem or {}, mine, lambda x: f'sys{x}')
    return out, new_mem


def test_idle_fleet_beside_a_hostile_starbase_alerts_with_the_orbit_move():
    out, mem = run(snap(ship_combat='2665.08.06'), [warfleet()])
    a = [x for x in out['alerts'] if 'HOSTILE STARBASE NOT ENGAGED' in x]
    assert len(a) == 1
    assert f'planet_id:{ORBIT}' in a[0] and 'NEX' in a[0] and '25 days' in a[0] and 'not reliable' in a[0]
    assert 'verified 2665.12' not in a[0] and 'starbase_engagement {system_id:554}' in a[0]
    assert mem['starbase_idle_alerted'] == {'7@554': '2665.09.01'}


def test_recent_ship_combat_or_arrival_holds_the_alert():
    assert not run(snap(ship_combat='2665.08.28'), [warfleet()])[0]['alerts']
    assert not run(snap(), [warfleet()], since='554|2665.08.25')[0]['alerts']


def test_disabled_station_fighting_transit_or_other_system_do_not_alert():
    assert not run(snap(disabled=True), [warfleet()])[0]['alerts']
    assert not run(snap(), [warfleet(combat=True)])[0]['alerts']
    assert not run(snap(), [warfleet(dest='600')])[0]['alerts']
    assert not run(snap(), [warfleet(at='12')], since='12|2665.01.01')[0]['alerts']


def test_realert_waits_and_keeps_the_memory():
    out, mem = run(snap(date='2665.09.20'), [warfleet()], mem={'starbase_idle_alerted': {'7@554': '2665.09.01'}})
    assert not out['alerts'] and mem['starbase_idle_alerted'] == {'7@554': '2665.09.01'}
    out, _ = run(snap(date='2665.10.05'), [warfleet()], mem={'starbase_idle_alerted': {'7@554': '2665.09.01'}})
    assert out['alerts']


def test_ships_last_combat_ignores_the_zero_date():
    assert actions_combat.ships_last_combat(snap(ship_combat='2665.08.06'), '7') == '2665.08.06'
    assert actions_combat.ships_last_combat(snap(), '7') is None


def test_combat_log_reports_the_ship_date_not_the_zero_stats_date(monkeypatch):
    s = snap(ship_combat='2665.08.06')
    monkeypatch.setattr(actions_combat, '_fleet_owner', lambda s, fid: '0')
    monkeypatch.setattr(actions_combat, 'hp_status', lambda s, fid: {})
    r = actions_combat._combat_log(_Ctx(s), fleet_id='7')
    assert r['last_combat_date'] == '2665.08.06' and r['combat_record_date'] == '0.01.01'
