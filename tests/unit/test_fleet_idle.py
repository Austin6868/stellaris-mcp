"""ALERT IDLE FLEET in war_map, fleet_hold and fleet_roster (emperor 2459.04.08: fleets sat for months with no order)."""
import json

import pytest

from stellaris_mcp import actions_war, gamestate
from test_war_guard import fleet, snap, world  # noqa: F401  (world: the toy galaxy's autouse fixture)

CALM = {'wars': [{'war_id': '7'}], 'occupied_systems': []}  # at war, nothing of ours held: no holdings to assign
D0 = '2448.12.09'


def ordered(f, order, **body):
    f['current_order'] = {order: body}
    return f


def run(fleets, memory=None, date=D0, holds=None, leashes=None, enemy_fleets=(), extra=None):
    s = snap(fleets, enemy_fleets=enemy_fleets)
    s.date = date
    if extra:
        s._section('fleet').update(extra)
    return actions_war.war_map_of(s, CALM, leashes or {}, memory, holds=holds or {})


def idle_alerts(m, fid=None):
    return [a for a in m['alerts'] if a.startswith('ALERT IDLE FLEET' + (f' {fid} ' if fid else ''))]


def two_runs(fleets, date, **kw):
    """First run starts the clocks (empty memory: nothing to alert yet), the second is on `date`."""
    first = run(fleets, **kw)
    assert idle_alerts(first) == []
    return run(fleets, memory=first['_memory'], date=date, **kw)


def test_idle_at_home_alerts_after_30_days_with_a_join_hint():
    fl = {'11': fleet(1, 3000), '12': fleet(3, 4000)}
    early = two_runs(fl, '2449.01.01')  # 22 days
    assert idle_alerts(early) == []
    m = two_runs(fl, '2449.01.19')  # 40 days
    a11 = idle_alerts(m, '11')
    assert len(a11) == 1 and 'idle since 2448.12.09 (40 days)' in a11[0] and '[abroad]' not in a11[0]
    assert 'move_fleet {fleet_id:11, system_id:3} then merge_fleets {fleet_ids:[12, 11]}' in a11[0]
    assert a11[0].endswith('or fleet_hold {fleet_id:11, reason, until_date} if it is there on purpose')
    assert m['_memory']['quiet_since']['11'] == '1|2448.12.09'


def test_idle_abroad_alerts_after_7_days():
    m = two_runs({'11': fleet(5, 3000)}, '2448.12.17')  # 8 days in the neutral's system 5
    a = idle_alerts(m, '11')
    assert len(a) == 1 and '[abroad]' in a[0] and 'idle in territory of Neutral since 2448.12.09 (8 days)' in a[0]
    assert 'give it an order' in a[0]  # no target, no other fleet, no dock in this toy galaxy
    unclaimed = two_runs({'11': fleet(4, 3000)}, '2448.12.17')
    assert 'idle in unclaimed space' in idle_alerts(unclaimed, '11')[0]


def test_a_moving_fleet_or_one_with_a_real_order_is_not_idle():
    fl = {'11': fleet(1, 3000, dest=3), '12': ordered(fleet(1, 3000), 'merge_fleet_order')}
    assert idle_alerts(two_runs(fl, '2449.03.01')) == []
    # a stance order alone is no task: still idle
    st = {'11': ordered(fleet(1, 3000), 'aggressive_stance_fleet_order')}
    assert len(idle_alerts(two_runs(st, '2449.03.01'), '11')) == 1


def test_a_fleet_that_moves_restarts_its_clock():
    first = run({'11': fleet(1, 3000)})
    moved = run({'11': fleet(3, 3000)}, memory=first['_memory'], date='2449.01.19')
    assert idle_alerts(moved) == [] and moved['_memory']['quiet_since']['11'] == '3|2449.01.19'


def test_follow_order_stuck_alerts_after_10_days_and_points_at_a_visible_target():
    fl = {'11': ordered(fleet(1, 3000), 'follow_order', fleet=12), '12': fleet(3, 4000, dest=2)}
    assert idle_alerts(two_runs(fl, '2448.12.15')) == []  # 6 days
    a = idle_alerts(two_runs(fl, '2448.12.20'), '11')  # 11 days
    assert len(a) == 1 and 'on follow_order with no sub-order and has not left since 2448.12.09 (11 days)' in a[0]
    assert 'move_fleet {fleet_id:11, system_id:3} (where its target 12 is), then attack_fleet again' in a[0]


def test_follow_target_we_cannot_see_gives_no_position():
    fl = {'11': ordered(fleet(1, 3000), 'follow_order', fleet=99), '12': fleet(3, 4000)}
    m = two_runs(fl, '2448.12.20', extra={'99': fleet(6, 1000)})  # 99 is nobody's fleet we track: fog
    a = idle_alerts(m, '11')
    assert len(a) == 1 and 'where its target' not in a[0] and 'Sys6' not in a[0]
    assert 'merge_fleets {fleet_ids:[12, 11]}' in a[0]


def test_next_to_a_target_the_older_alert_idle_line_is_the_only_one():
    enemy = {'21': fleet(6, 1000)}
    m = two_runs({'11': fleet(5, 3000)}, '2448.12.17', enemy_fleets=('21',), extra=enemy)
    assert idle_alerts(m) == []
    assert any(a.startswith('ALERT IDLE fleet 11 ') and 'attack_fleet' in a for a in m['alerts'])


def test_a_fleet_away_from_its_war_map_assignment_is_pointed_there():
    enemy = {'21': fleet(3, 1000)}  # a raid in our system 3, 2 jumps from 5: war_map SENDs 11 there
    m = two_runs({'11': fleet(5, 3000)}, '2448.12.17', enemy_fleets=('21',), extra=enemy)
    assert m['assignments'][0]['move_fleet'] == [{'fleet_id': 11, 'system_id': 3}]
    a = idle_alerts(m, '11')
    assert len(a) == 1 and 'move_fleet {fleet_id:11, system_id:3} (its war_map assignment Sys3(3))' in a[0]


def test_hold_leash_and_federation_exemptions(monkeypatch):
    fl = {'11': fleet(1, 3000)}
    held = {'11': {'reason': 'bombarding', 'until_date': '2460.01.01'}}
    assert idle_alerts(two_runs(fl, '2449.01.19', holds=held)) == []
    expired = {'11': {'reason': 'bombarding', 'until_date': '2449.01.01'}}
    assert len(idle_alerts(two_runs(fl, '2449.01.19', holds=expired))) == 1
    assert idle_alerts(two_runs(fl, '2449.01.19', leashes={'11': '1'})) == []
    # a leash does not excuse a stuck follow order
    fo = {'11': ordered(fleet(1, 3000), 'follow_order', fleet=12), '12': fleet(3, 4000, dest=2)}
    assert len(idle_alerts(two_runs(fo, '2448.12.20', leashes={'11': '1'}), '11')) == 1
    # minister 2461: federation fleets idle too (Tsunami 251661517 was never alerted); tagged, not skipped
    monkeypatch.setattr(gamestate, 'is_federation_fleet', lambda f, ships, designs: True)
    a = idle_alerts(two_runs(fl, '2449.01.19'))
    assert len(a) == 1 and '[federation]' in a[0]


def test_realert_after_15_days_and_same_date_repeats():
    fl = {'11': fleet(5, 3000)}
    first = run(fl)
    m1 = run(fl, memory=first['_memory'], date='2448.12.17')
    assert len(idle_alerts(m1)) == 1
    again = run(fl, memory=m1['_memory'], date='2448.12.17')  # the same snapshot again: same answer
    assert len(idle_alerts(again)) == 1
    m2 = run(fl, memory=again['_memory'], date='2448.12.25')
    assert idle_alerts(m2) == []
    m3 = run(fl, memory=m2['_memory'], date='2449.01.03')  # 16 days after the first alert
    assert len(idle_alerts(m3)) == 1


def test_hostile_planet_note():
    fl = {'11': fleet(6, 3000)}
    planets = {'planet': {'50': {'coordinate': {'origin': 6}, 'owner': 9}}}  # 9 = the enemy

    def run2(memory=None, date=D0):
        s = snap(fl, enemy_fleets=())
        s.date = date
        base = s._section
        s._section = lambda k: planets if k == 'planets' else base(k)
        return actions_war.war_map_of(s, CALM, {}, memory, holds={})
    m = run2(run2()['_memory'], '2448.12.17')
    a = idle_alerts(m, '11')
    assert len(a) == 1 and 'hostile planet here: if bombarding for an invasion, fleet_hold it' in a[0]


# ---------------- fleet_hold / fleet_roster ----------------
class Ctx:
    def __init__(self, s):
        self.s = s

    def snapshot(self, max_age_s=60):
        return self.s


@pytest.fixture
def local_files(monkeypatch, tmp_path):
    monkeypatch.setattr(actions_war, '_fleet_holds_path', lambda: tmp_path / 'fleet_holds.json')
    monkeypatch.setattr(actions_war, '_war_map_path', lambda: tmp_path / 'war_map_last.json')
    return tmp_path


def test_fleet_hold_needs_reason_and_date_and_our_fleet(local_files):
    ctx = Ctx(snap({'11': fleet(1, 3000)}))
    with pytest.raises(ValueError, match='reason'):
        actions_war._fleet_hold(ctx, 11, until_date='2449.06.01')
    with pytest.raises(ValueError, match='until_date'):
        actions_war._fleet_hold(ctx, 11, reason='bombarding')
    with pytest.raises(ValueError, match='not one of ours'):
        actions_war._fleet_hold(ctx, 21, reason='x', until_date='2449.06.01')
    with pytest.raises(ValueError, match='before the snapshot date'):
        actions_war._fleet_hold(ctx, 11, reason='x', until_date='2448.01.01')
    r = actions_war._fleet_hold(ctx, 11, reason='bombarding Sys1', until_date='2449.06.01')
    assert r['hold'] == {'reason': 'bombarding Sys1', 'until_date': '2449.06.01', 'set_on': D0, 'system_id': '1',
                         'kind': 'park'}  # no orbit order on a planet here: parked
    assert json.loads((local_files / 'fleet_holds.json').read_text('utf-8'))['11']['reason'] == 'bombarding Sys1'
    with pytest.raises(ValueError, match='kind must be'):
        actions_war._fleet_hold(ctx, 11, reason='x', until_date='2449.06.01', kind='camp')
    assert actions_war._fleet_hold(ctx, 11, reason='x', until_date='2449.06.01', kind='Bombard')['hold']['kind'] == 'bombard'
    assert actions_war._fleet_hold(ctx, 11, remove=True)['holds'] == 0


def test_fleet_roster_lists_orders_days_and_holds(local_files):
    fl = {'11': ordered(fleet(5, 3000), 'orbit_planet_order'), '12': fleet(1, 4000, dest=3), '13': fleet(1, 0)}
    fl['14'] = dict(fleet(1, 100), ship_class='shipclass_constructor')
    ctx = Ctx(snap(fl))
    actions_war._fleet_hold(ctx, 11, reason='guarding the choke', until_date='2449.06.01')
    r = actions_war._fleet_roster(ctx)
    assert [x['fleet_id'] for x in r['fleets']] == [12, 11, 13]  # by power; civilians left out
    f11 = r['fleets'][1]
    assert f11['territory'] == 'Neutral' and f11['order'] == 'orbit_planet_order' and f11['order_kind'] == 'idle'
    assert f11['days_in_system'] == 0 and f11['days_without_order'] == 0
    assert f11['hold']['reason'] == 'guarding the choke' and f11['hold']['active'] is True
    f12 = r['fleets'][0]
    assert f12['territory'] == 'ours' and f12['heading_to'] == 'Sys3(3)' and f12['days_without_order'] is None
    saved = json.loads((local_files / 'war_map_last.json').read_text('utf-8'))
    assert saved['quiet_since']['11'] == '5|' + D0
    ctx.s.date = '2449.01.09'
    later = actions_war._fleet_roster(ctx)
    assert next(x for x in later['fleets'] if x['fleet_id'] == 11)['days_without_order'] == 30



# ---------------- next-target hint (minister 2459: strong fleets idle in enemy space) ----------------
def _idle_with(monkeypatch, known, vision):
    from stellaris_mcp import actions_combat, actions_fleets
    monkeypatch.setattr(actions_fleets, '_at_war_with', lambda s: {'9'})
    monkeypatch.setattr(actions_combat, '_vision', lambda s: set(vision))
    fl = {'11': fleet(5, 3000)}
    mem = None
    for date in (D0, '2448.12.17'):
        s = snap(fl, enemy_fleets=())
        s.date, s.known_system_ids = date, (lambda: set(known))
        m = actions_war.war_map_of(s, CALM, {}, mem, holds={})
        mem = m['_memory']
    return idle_alerts(m, '11')


def test_idle_abroad_at_war_points_at_the_nearest_known_enemy_held_system(monkeypatch):
    a = _idle_with(monkeypatch, known=set(), vision={'5', '6'})
    assert len(a) == 1 and 'move_fleet {fleet_id:11, system_id:6} (next target Sys6(6), held by CoM, 1j' in a[0]
    a = _idle_with(monkeypatch, known={'2'}, vision={'5'})  # 6: out of sight, never explored - the hint skips it (fog)
    assert 'move_fleet {fleet_id:11, system_id:2} (next target Sys2(2), held by CoM, 3j' in a[0]


def test_idle_abroad_at_peace_has_no_target_hint():
    fl = {'11': fleet(5, 3000)}
    first = run(fl)
    assert 'next target' not in idle_alerts(run(fl, memory=first['_memory'], date='2448.12.17'), '11')[0]
