"""Minister 2662.09 (Emer war).

1. recruit_army "did nothing": the recruits sat in the planet's own army queue (construction.queue_mgr.queues.<id>, type army,
   location {type 2 id <planet>}), not in its build_queue, so planet_queue showed nothing. 19 assault armies at one planet
   = ~5 years (90 days each, one at a time).
2. move_fleet orbit order on Ro'Denek 6253 "dropped": once in orbit the game turns orbit_planet_order into
   aggressive_stance_fleet_order {return_coordinate {target {type 2 id 6253}}} and keeps bombarding (planet.last_bombardment
   = the snapshot date, dump 2662.11.01). war_map called those fleets NOT BOMBARDING."""
import pytest

from stellaris_mcp import actions_alerts, actions_fleets, actions_war
from stellaris_mcp.gamestate import FogError, Snapshot
from test_war_guard import ENEMY, fleet, snap, world  # noqa: F401  (world: the toy galaxy's autouse fixture)

# --- 2: the stance order in orbit keeps bombarding ---------------------------------------------------------------------

STANCE = {'aggressive_stance_fleet_order': {'target': 4294967295, 'bombard_target': 4294967295,
                                            'return_coordinate': {'target': {'type': 2, 'id': 6253}}}}


def _f(orbit=6253, order=None):
    return {'ship_class': 'shipclass_military', 'current_order': STANCE if order is None else order,
            'movement_manager': {'orbit': {'orbitable': {'planet': orbit}}, 'state': 'move_idle'}}


@pytest.mark.parametrize('last,date,hit', [
    ('2662.11.01', '2662.11.01', True),   # the 2662.11 dump
    ('2662.10.27', '2662.11.01', True),   # 4 days
    ('2662.10.20', '2662.11.01', False),  # 11 days: stopped
    (None, '2662.11.01', False),
    ('0.01.01', '2662.11.01', False),
])
def test_fleet_bombards_reads_the_planets_last_bombardment(last, date, hit):
    P = {'6253': {'last_bombardment': last} if last else {}}
    assert actions_alerts.fleet_bombards(_f(), P, date) == ({'6253'} if hit else set())


def test_fleet_bombards_keeps_the_order_rule_and_ignores_no_orbit():
    order = {'orbit_planet_order': {'orbitable': {'planet': 60}}}
    assert actions_alerts.fleet_bombards(_f(orbit=60, order=order), {}, '2662.11.01') == {'60'}
    f = _f()
    f['movement_manager']['orbit'] = {}
    assert actions_alerts.fleet_bombards(f, {'6253': {'last_bombardment': '2662.11.01'}}, '2662.11.01') == set()
    assert actions_alerts.fleet_orbit_planet({'movement_manager': {'orbit': {'orbitable': {'planet': 4294967295}}}}) is None


D0 = '2448.12.09'


def _run(last, holds=None, memory=None, date=D0):
    """test_war_map_minister2461.nb_run's world: fleet 11 in orbit of enemy colony 60 (system 6) under the stance order."""
    fl = {'11': fleet(6, 3000)}
    fl['11']['movement_manager']['orbit'] = {'orbitable': {'planet': 60}}
    fl['11']['current_order'] = {'aggressive_stance_fleet_order': {'bombard_target': 4294967295,
                                                                   'return_coordinate': {'target': {'type': 2, 'id': 60}}}}
    s = snap(fl)
    p60 = {'name': {'key': 'Kamak'}, 'colony': 7, 'owner': int(ENEMY), 'controller': int(ENEMY), 'coordinate': {'origin': 6}}
    if last:
        p60['last_bombardment'] = last
    secs = {'planets': {'planet': {'60': p60, '61': {'name': {'key': 'Rock'}, 'coordinate': {'origin': 6}}}}}
    base = s._section

    def sec(k):
        if k in secs:
            return secs[k]
        v = base(k)
        if k == 'galactic_object':
            import copy
            v = copy.deepcopy(v or {})
            v.setdefault('6', {})['planet'] = [60, 61]
        return v
    s._section = sec
    s.date = date
    return actions_war.war_map_of(s, {'wars': [{'war_id': '7'}], 'occupied_systems': []}, {}, memory, holds=holds or {})


def _alerts(m, head):
    return [a for a in m['alerts'] if a.startswith(head)]


@pytest.fixture
def at_war(monkeypatch):
    monkeypatch.setattr(actions_fleets, '_at_war_with', lambda s: {ENEMY})


def test_stance_order_in_orbit_with_a_fresh_bombardment_is_not_alerted(at_war):
    held = {'11': {'reason': 'bombard Kamak', 'until_date': '2460.01.01', 'system_id': '6', 'kind': 'bombard'}}
    m = _run(D0, holds=held)
    assert _alerts(m, 'ALERT NOT BOMBARDING') == [] and _alerts(m, 'ALERT HOLD BROKEN') == []


def test_stance_order_in_orbit_with_a_stale_bombardment_still_alerts(at_war):
    held = {'11': {'reason': 'bombard Kamak', 'until_date': '2460.01.01', 'system_id': '6', 'kind': 'bombard'}}
    m = _run('2448.11.01', holds=held)
    (hb,) = _alerts(m, 'ALERT HOLD BROKEN')
    assert 'no fresh bombardment' in hb
    nb_held = {'11': {'reason': 'bombard Kamak', 'until_date': '2460.01.01'}}  # an older hold: silences only via NOT BOMBARDING
    (nb,) = _alerts(_run('2448.11.01', holds=nb_held), 'ALERT NOT BOMBARDING')
    assert 'without an orbit_planet_order, last bombardment 2448.11.01' in nb


# --- 1: army recruitment queues ------------------------------------------------------------------------------------------

def _con():
    return {'queue_mgr': {'queues': {
        '7037': {'type': 'army', 'owner': 0, 'location': {'type': 2, 'id': 6238}, 'simultaneous': 1, 'items': [1, 2, 3]},
        '50': {'type': 'army', 'owner': 9, 'location': {'type': 2, 'id': 6238}, 'items': [9]},   # not ours
        '51': {'type': 'army', 'owner': 0, 'location': {'type': 2, 'id': 267}, 'items': [4]},    # another planet
        '77': {'type': 'planet', 'owner': 0, 'location': {'type': 2, 'id': 6238}, 'items': []}}},
        'item_mgr': {'items': {
            '1': {'queue': 7037, 'progress': 30, 'progress_needed': 90, 'buildable_army': {'army_type': 'assault_army'}},
            '2': {'queue': 7037, 'progress': 0, 'progress_needed': 90, 'buildable_army': {'army_type': 'assault_army'}},
            '3': {'queue': 7037, 'progress': 0, 'progress_needed': 90, 'buildable_army': {'army_type': 'assault_army'}},
            '4': {'queue': 51, 'progress': 0, 'progress_needed': 90, 'buildable_army': {'army_type': 'assault_army'}},
            '9': {'queue': 50, 'progress': 0, 'progress_needed': 90, 'buildable_army': {'army_type': 'assault_army'}}}}}


class _Snap(Snapshot):
    date = '2662.09.01'   # shadows the property


def _snap_con():
    s = _Snap.__new__(_Snap)
    s.fog = True
    con = _con()
    s._section = lambda name: con if name == 'construction' else {}
    s.player_country_id = lambda: '0'
    s.owned_system_ids = lambda: set()
    return s


def test_army_queue_rows_list_our_queue_at_the_planet_in_order():
    s = _snap_con()
    assert s.army_queue_ids(6238) == ['7037']
    rows = s.army_queue_rows({'colony': 1}, 6238)
    assert [r['item_id'] for r in rows] == ['1', '2', '3']
    assert [r['key'] for r in rows] == ['assault_army'] * 3
    assert [r['done_in_days_est'] for r in rows] == [60, 150, 240]
    assert s.army_queue_rows({}, 999) == []


def test_fog_allows_our_queues_and_items_and_refuses_others():
    s = _snap_con()
    s._check_query_fog(['construction', 'queue_mgr', 'queues', '7037'])
    s._check_query_fog(['construction', 'item_mgr', 'items', '2', 'progress'])
    for path in (['construction', 'queue_mgr', 'queues', '50'], ['construction', 'item_mgr', 'items', '9']):
        with pytest.raises(FogError):
            s._check_query_fog(path)


class _Ctx:
    def __init__(self, s, tmp_path):
        self.s = s
        self.config = type('C', (), {'GAME_DIR': tmp_path})

    def snapshot(self, _age):
        return self.s


def test_recruit_eta_counts_the_backlog_and_warns_when_slow(tmp_path):
    s = _snap_con()
    s._section = (lambda con: lambda name: con if name == 'construction' else
                  ({'planet': {'6238': {'colony': 1}}} if name == 'planets' else {}))(_con())
    e = actions_war._recruit_eta(_Ctx(s, tmp_path), 6238, 'assault_army', 3)
    f = e['fields']
    assert f['army_queue_ahead'] == 3 and f['days_each_est'] == 90 and f['parallel'] == 1
    assert f['first_done_in_days_est'] == 330 and f['last_done_in_days_est'] == 510
    assert 'Spread recruits over several planets' in e['slow']
    # one recruit at an empty planet: no warning
    e2 = actions_war._recruit_eta(_Ctx(s, tmp_path), 267, 'assault_army', 1, before={'backlog_n': 0, 'backlog_days': 0})
    assert e2['fields']['last_done_in_days_est'] == 90 and 'slow' not in e2


def test_army_build_days_reads_common_armies(tmp_path):
    d = tmp_path / 'common' / 'armies'
    d.mkdir(parents=True)
    (d / '01_assault_armies.txt').write_text('assault_army = {\n\tdamage = 1\n\ttime = 90\n}\n', encoding='utf-8')
    assert actions_war._army_build_days(tmp_path, 'assault_army') == 90.0
    assert actions_war._army_build_days(tmp_path, 'robotic_army') is None


# --- 2663.01: get_research options say their area and which tool picks them ----------------------------------------------

def test_research_options_carry_area_and_pick_with():
    s = Snapshot.__new__(Snapshot)
    ts = {'alternatives': {'physics': ['tech_a'], 'society': ['tech_b'], 'engineering': []},
          'physics_queue': [{'technology': 'tech_x', 'progress': 10, 'date': '2663.01.01'}]}
    s.country = lambda _cid: ('0', {'tech_status': ts})
    r = s.research()
    (pa,), (so,) = r['options']['physics'], r['options']['society']
    assert (pa['area'], pa['pick_with']) == ('physics', 'switch_research')
    assert (so['area'], so['pick_with']) == ('society', 'set_research')
