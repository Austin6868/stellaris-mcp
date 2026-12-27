"""Micaw 2348.05 (minister, campaign 9): our invasion won, but the League of Tendor had 22 armies in the system and got the
planet. Third-party armies at a planet we invade are warned about (fog-limited), and the outcome of each invasion we were in is
reported: won / went_to_other / failed / owner_changed / never_landed."""
import pytest

from stellaris_mcp import actions_combat, actions_war
from stellaris_mcp.gamestate import Snapshot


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


def _snap(armies, fleets=None, owner='5', controller=None, date='2348.05.10', wars=('5',)):
    pl = {'name': {'key': 'Micaw'}, 'owner': owner, 'colony': '900', 'coordinate': {'origin': '7'}}
    if controller:
        pl['controller'] = controller
    s = Snapshot.__new__(Snapshot)
    s.fog = True
    s.gs = _GS({'date': date, 'player': [{'name': 'x', 'country': '0'}],
                'galactic_object': {'7': {'name': {'key': 'Micaw'}}, '8': {'name': {'key': 'Far'}}},
                'country': {'0': {'type': 'default', 'name': {'key': 'UNE'}},
                            '5': {'type': 'default', 'name': {'key': 'Defender'}},
                            '6': {'type': 'default', 'name': {'key': 'League of Tendor'}},
                            '9': {'type': 'default', 'name': {'key': 'Hostile Ally'}}},
                'war': {'1': {'attackers': [{'country': '0'}], 'defenders': [{'country': c} for c in wars]}},
                'planets': {'planet': {'42': pl}}, 'army': armies, 'fleet': fleets or {}})
    return s


@pytest.fixture(autouse=True)
def _vision(monkeypatch):
    vis = {'7'}
    monkeypatch.setattr(actions_combat, '_vision', lambda s: vis)
    return vis


def _army(owner, hp, colony=None, ship=None):
    a = {'owner': owner, 'health': hp, 'max_health': hp}
    if colony:
        a['colony'] = colony
    if ship:
        a['ship'] = ship
    return a


def test_third_party_armies_on_planet_in_system_and_inbound_are_counted_apart_from_defenders():
    armies = {'1': _army('5', 300, colony='900'),          # defender
              '2': _army('0', 500, colony='900'),          # ours
              '3': _army('6', 200, colony='900'),          # League on the planet
              '4': _army('6', 150, ship='71'),             # League embarked in system 7
              '5': _army('6', 100, ship='81'),             # League flying in from a visible system
              '6': _army('6', 999, ship='91')}             # League elsewhere: not counted
    fleets = {'70': {'ships': ['71'], 'movement_manager': {'coordinate': {'origin': '7'}}},
              '80': {'ships': ['81'], 'movement_manager': {'coordinate': {'origin': '7'}, 'target_coordinate': {'origin': '7'}}},
              '90': {'ships': ['91'], 'movement_manager': {'coordinate': {'origin': '8'}}}}
    fleets['80']['movement_manager']['coordinate']['origin'] = '7'
    rows = actions_war.third_party_armies(_snap(armies, fleets), 42)
    assert len(rows) == 1
    r = rows[0]
    assert r['country'] == 'League of Tendor' and r['armies'] == 3 and r['health'] == 450
    assert r['on_planet'] == 1 and r['in_system'] == 2 and r['at_war_with_us'] is False
    w = actions_war.third_party_warning(_snap(armies, fleets), 42)
    assert 'League of Tendor' in w and 'instead of us' in w


def test_inbound_counts_only_from_a_visible_system(_vision):
    armies = {'1': _army('6', 100, ship='81')}
    fleets = {'80': {'ships': ['81'], 'movement_manager': {'coordinate': {'origin': '8'}, 'target_coordinate': {'origin': '7'}}}}
    assert actions_war.third_party_armies(_snap(armies, fleets), 42) == []
    _vision.add('8')
    assert actions_war.third_party_armies(_snap(armies, fleets), 42)[0]['inbound'] == 1


def test_fog_hides_everything_when_the_planet_is_out_of_sight(_vision):
    _vision.clear()
    assert actions_war.third_party_armies(_snap({'3': _army('6', 200, colony='900')}), 42) == []


def test_third_party_at_war_with_us_is_flagged_as_extra_defenders():
    rows = actions_war.third_party_armies(_snap({'3': _army('9', 200, colony='900')}, wars=('5', '9')), 42)
    assert rows[0]['at_war_with_us'] is True
    assert 'add to the defenders' in actions_war.third_party_warning(_snap({'3': _army('9', 200, colony='900')}, wars=('5', '9')), 42)


def _battle(owner='5', controller='5'):
    return {'planet_id': 42, 'planet': 'Micaw', 'owner': owner, 'controller': controller}


def _outcome(after_kwargs, fought=True, tracked=None):
    s0 = _snap({}, date='2348.05.10')
    t = actions_war.update_invasions(s0, tracked or {}, [_battle()] if fought else [], {'7'})
    s1 = _snap({}, date='2348.05.16', **after_kwargs)
    return actions_war.update_invasions(s1, t, [], {'7'})['42']


def test_planet_going_to_a_third_party_is_reported_as_not_ours():
    e = _outcome({'controller': '6'})
    assert e['result'] == 'went_to_other' and e['controller_after_name'] == 'League of Tendor'
    assert 'NOT to us' in actions_war.invasion_outcome_text(e)


def test_won_failed_and_owner_changed():
    assert _outcome({'controller': '0'})['result'] == 'won'
    assert _outcome({'owner': '0'})['result'] == 'won'
    assert _outcome({})['result'] == 'failed'
    assert _outcome({'owner': '6', 'controller': '6'})['result'] == 'went_to_other'  # in sight: the third party got it
    s0 = _snap({}, date='2348.05.10')
    t = actions_war.update_invasions(s0, {}, [_battle()], {'7'})
    e = actions_war.update_invasions(_snap({}, date='2348.05.16', owner='6'), t, [], set())['42']
    assert e['result'] == 'owner_changed' and e['controller_after'] is None  # out of sight: only the owner is known


def test_a_battle_still_going_is_not_finished():
    s0 = _snap({}, date='2348.05.10')
    t = actions_war.update_invasions(s0, {}, [_battle()], {'7'})
    t = actions_war.update_invasions(_snap({}, date='2348.05.20'), t, [_battle()], {'7'})
    assert 'result' not in t['42'] and t['42']['fought'] is True


def test_recorded_landing_reports_a_fight_that_happened_between_snapshots():
    s0 = _snap({}, date='2348.05.10')
    tracked = {'42': actions_war._invasion_entry(s0, 42, s0._section('planets')['planet']['42'], 'land_armies')}
    # no battle ever seen; the planet flipped to us
    e = actions_war.update_invasions(_snap({}, date='2348.05.12', controller='0'), tracked, [], {'7'})['42']
    assert e['result'] == 'won'
    # nothing happened yet: still pending, then never_landed after the pending window
    e = actions_war.update_invasions(_snap({}, date='2348.06.01'), tracked, [], {'7'})['42']
    assert 'result' not in e
    e = actions_war.update_invasions(_snap({}, date='2348.08.15'), tracked, [], {'7'})['42']
    assert e['result'] == 'never_landed'


def test_out_of_sight_controller_is_not_read():
    s0 = _snap({}, date='2348.05.10')
    t = actions_war.update_invasions(s0, {}, [_battle()], {'7'})
    e = actions_war.update_invasions(_snap({}, date='2348.05.16', controller='6'), t, [], set())['42']
    assert 'result' not in e  # fog: wait rather than read the controller
    e = actions_war.update_invasions(_snap({}, date='2348.08.16', controller='6'), t, [], set())['42']
    assert e['result'] == 'unknown' and e['controller_after'] is None


def test_finished_entries_age_out():
    e = _outcome({'controller': '6'})
    t = actions_war.update_invasions(_snap({}, date='2348.07.16'), {'42': e}, [], {'7'})
    assert '42' in t
    t = actions_war.update_invasions(_snap({}, date='2349.01.01'), {'42': e}, [], {'7'})
    assert t == {}


def test_track_invasions_shows_recent_outcomes(monkeypatch):
    store = {}
    monkeypatch.setattr(actions_war, '_load_invasions', lambda: dict(store))
    monkeypatch.setattr(actions_war, '_save_invasions', lambda d: (store.clear(), store.update(d)))
    actions_war.track_invasions(_snap({}, date='2348.05.10'), [_battle()])
    shown = actions_war.track_invasions(_snap({}, date='2348.05.16', controller='6'), [])
    assert [x['result'] for x in shown] == ['went_to_other'] and 'League of Tendor' in shown[0]['text']
    assert actions_war.track_invasions(_snap({}, date='2348.07.16', controller='6'), []) == []


def test_record_landing_skips_our_own_planet(monkeypatch):
    store = {}
    monkeypatch.setattr(actions_war, '_load_invasions', lambda: dict(store))
    monkeypatch.setattr(actions_war, '_save_invasions', lambda d: store.update(d))
    actions_war.record_landing(_snap({}, owner='0'), 42)
    assert store == {}
    actions_war.record_landing(_snap({}), 42)
    assert store['42']['owner_before'] == '5' and store['42']['how'] == 'land_armies'


def test_third_party_in_a_ground_battle_with_the_owner_and_retreating_is_shown():
    """Foosh'ro 2349.07: League armies on the planet with ground_combat and retreat_date, no battle in ground_combat (none of
    ours there); the minister could not tell whether 'on planet' meant landed."""
    a = dict(_army('6', 250, colony='900'), ground_combat='553648129', retreat_date='2349.07.29')
    b = dict(_army('6', 250, colony='900'), ground_combat='553648129', retreat_date='2300.01.01')  # stale date: not retreating
    s = _snap({'1': a, '2': b}, date='2349.07.01')
    r = actions_war.third_party_armies(s, 42)[0]
    assert r['fighting'] == 2 and r['retreating'] == 1 and r['retreat_by'] == '2349.07.29'
    w = actions_war.third_party_warning(s, 42)
    assert 'in a ground battle with the owner' in w and 'retreating by 2349.07.29' in w


def _with_fleet(s, fleet):
    s.gs.data['country']['0']['fleets_manager'] = {'owned_fleets': [{'fleet': '50'}]}
    s.gs.data['fleet'] = {'50': fleet}
    return s


def _landing(date='2348.05.10'):
    s0 = _snap({}, date=date)
    return {'42': actions_war._invasion_entry(s0, 42, s0._section('planets')['planet']['42'], 'land_armies')}


def test_transport_still_on_its_way_with_orbit_and_land_order_keeps_the_landing_pending():
    # minister 2470.02: TF22 charging a jump, orbit_planet_order on Euterpe with land_armies_order queued, arrives in a month
    tf = {'ship_class': 'shipclass_transport',
          'current_order': {'orbit_planet_order': {'orbitable': {'planet': 42}, 'star': {'planet': 41}}},
          'order': {'land_armies_order': {'order_id': 7, 'planet': 42}},
          'movement_manager': {'state': 'move_wind_up', 'path': {'date': '2348.09.10'}}}
    e = actions_war.update_invasions(_with_fleet(_snap({}, date='2348.08.15'), tf), _landing(), [], {'7'})['42']
    assert 'result' not in e
    # 30+ days past its arrival with the planet unchanged: the landing really never happened
    e = actions_war.update_invasions(_with_fleet(_snap({}, date='2348.10.20'), tf), _landing(), [], {'7'})['42']
    assert e['result'] == 'never_landed' and 'orbit / land_armies order' in actions_war.invasion_outcome_text(e)


def test_queued_land_order_alone_or_an_orbit_without_a_date_counts_and_other_planets_do_not():
    only_queued = {'current_order': {'move_to_system_point_order': {'coordinate': {'origin': '7'}}},
                   'order': {'land_armies_order': [{'order_id': 3, 'planet': 99}, {'order_id': 4, 'planet': 42}]}}
    assert 'result' not in actions_war.update_invasions(_with_fleet(_snap({}, date='2348.08.15'), only_queued),
                                                        _landing(), [], {'7'})['42']
    orbiting = {'current_order': {'orbit_planet_order': {'orbitable': {'planet': 42}}}, 'movement_manager': {'state': 'move_idle'}}
    assert 'result' not in actions_war.update_invasions(_with_fleet(_snap({}, date='2348.08.15'), orbiting),
                                                        _landing(), [], {'7'})['42']
    # bounded: an order sitting there forever does not keep it pending past INVASION_ORDER_MAX_DAYS
    assert actions_war.update_invasions(_with_fleet(_snap({}, date='2349.01.15'), orbiting),
                                        _landing(), [], {'7'})['42']['result'] == 'never_landed'
    elsewhere = {'current_order': {'orbit_planet_order': {'orbitable': {'planet': 99}}}}
    assert actions_war.update_invasions(_with_fleet(_snap({}, date='2348.08.15'), elsewhere),
                                        _landing(), [], {'7'})['42']['result'] == 'never_landed'


def test_a_never_landed_entry_is_reopened_while_a_fleet_is_still_under_way():
    t = actions_war.update_invasions(_snap({}, date='2348.08.15'), _landing(), [], {'7'})
    assert t['42']['result'] == 'never_landed'
    tf = {'current_order': {'orbit_planet_order': {'orbitable': {'planet': 42}}},
          'movement_manager': {'state': 'move_wind_up', 'path': {'date': '2348.09.10'}}}
    e = actions_war.update_invasions(_with_fleet(_snap({}, date='2348.08.20'), tf), t, [], {'7'})['42']
    assert 'result' not in e and 'ended' not in e


def _at_peace(s):
    s.gs.data['war'] = {}
    return s


def test_status_quo_peace_ends_the_invasion_by_peace_and_counts_our_armies_still_aboard():
    # minister 2470.08: status-quo peace with CoM, TF22 in orbit of Euterpe with 28 armies; reported 'FAILED: our armies are gone'
    s0 = _snap({}, date='2348.05.10')
    t = actions_war.update_invasions(s0, {}, [_battle()], {'7'})
    assert t['42']['at_war'] is True
    armies = {str(i): _army('0', 100, ship='71') for i in range(3)}
    armies['9'] = _army('0', 100, colony='800')  # ours, on a planet: not aboard
    s1 = _at_peace(_snap(armies, {'70': {'ships': ['71'], 'movement_manager': {'coordinate': {'origin': '7'}}}},
                         date='2348.05.16'))
    s1.gs.data['ships'] = {'71': {'fleet': '70'}}
    e = actions_war.update_invasions(s1, t, [], {'7'})['42']
    assert e['result'] == 'ended_by_peace' and e['armies_aboard_in_system'] == 3
    txt = actions_war.invasion_outcome_text(e)
    assert 'ended by peace' in txt and 'Defender' in txt and '3 of our armies still aboard' in txt and 'FAILED' not in txt


def test_failed_with_armies_still_aboard_says_so_instead_of_armies_gone():
    s0 = _snap({}, date='2348.05.10')
    t = actions_war.update_invasions(s0, {}, [_battle()], {'7'})
    s1 = _snap({'1': _army('0', 100, ship='71')}, {'70': {'ships': ['71'], 'movement_manager': {'coordinate': {'origin': '7'}}}},
               date='2348.05.16')
    s1.gs.data['ships'] = {'71': {'fleet': '70'}}
    e = actions_war.update_invasions(s1, t, [], {'7'})['42']
    assert e['result'] == 'failed' and e['armies_aboard_in_system'] == 1
    assert 'land_armies again' in actions_war.invasion_outcome_text(e)
    assert 'our armies are gone' in actions_war.invasion_outcome_text(_outcome({}))


def test_an_invasion_never_at_war_is_not_ended_by_peace():
    s0 = _snap({}, date='2348.05.10', wars=('9',))  # target owner 5 not at war with us (e.g. pre-FTL)
    t = actions_war.update_invasions(s0, {}, [_battle()], {'7'})
    assert not t['42'].get('at_war')
    e = actions_war.update_invasions(_at_peace(_snap({}, date='2348.05.16')), t, [], {'7'})['42']
    assert e['result'] == 'failed'


# ---- minister 2666.12: 21 armies landed on Gozam II (0 defenders) while the League of Tendor, not at war with us, held it with
# 5 armies; ground_combat warned only after the landing. land_armies refuses such a planet without force, the lists flag it.
def test_third_party_controller_flags_a_holder_not_at_war_with_us(_vision):
    s = _snap({}, controller='6')
    h = actions_war.third_party_controller(s, 42)
    assert h['controller'] == 'League of Tendor' and h['controller_id'] == 6 and 'does not take it' in h['text']
    assert h['at_war_with_owner'] is False
    s.gs.data['war']['2'] = {'attackers': [{'country': '6'}], 'defenders': [{'country': '5'}]}
    h = actions_war.third_party_controller(s, 42)
    assert h['at_war_with_owner'] is True and 'their own war' in h['text']
    _vision.clear()
    assert actions_war.third_party_controller(s, 42) is None  # fog: out of sight, the controller is not read


def test_third_party_controller_is_none_for_us_the_enemy_owner_and_a_hostile_occupier():
    assert actions_war.third_party_controller(_snap({}), 42) is None                       # no controller key
    assert actions_war.third_party_controller(_snap({}, controller='5'), 42) is None       # the enemy owner holds it
    assert actions_war.third_party_controller(_snap({}, controller='0'), 42) is None       # we hold it
    assert actions_war.third_party_controller(_snap({}, controller='9', wars=('5', '9')), 42) is None  # at war with us


class _Ctx:
    def __init__(self, s):
        self.s = s

    def snapshot(self, _age):
        return self.s

    def pipe(self):
        raise AssertionError('refused before any command reaches the game')


def _land_snap(controller):
    s = _snap({}, controller=controller)
    s.fleets_of = lambda *a, **k: [{'fleet_id': 50, 'class': 'shipclass_transport'}]
    return s


def test_land_armies_refuses_a_planet_held_by_a_third_party_unless_forced(monkeypatch):
    monkeypatch.setattr(actions_war, 'transport_route_danger', lambda *a, **k: None)
    for dry in (True, False):
        r = actions_war._land_armies(_Ctx(_land_snap('6')), 50, 42, dry_run=dry)
        assert r['ok'] is False and r['refused_by_tool'] is True and r['dry_run'] is dry
        assert r['held_by_third_party']['controller'] == 'League of Tendor' and 'force=true' in r['output']

    class _Pipe:
        def request(self, op, **kw):
            return {'game_ok': True, 'output': 'ok'}

    ctx = _Ctx(_land_snap('6'))
    ctx.pipe = lambda: _Pipe()
    r = actions_war._land_armies(ctx, 50, 42, dry_run=True, force=True)
    assert r['ok'] is True and any('third-party holder' in w for w in r['warnings'])
