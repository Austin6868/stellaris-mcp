"""Minister gaps 2364.05 (Othari war): offer_peace as a co-attacker came back ok:false with the game's "Only the main
attacker or defender can send offers" and nothing in list_wars said we were not the war leader; attack_fleet on a fleet
that was already fighting ours in the same system returned confirmed:false, changes:[] with no reason."""
import pytest

ME, LEAD, ENEMY = '0', '9', '16777225'


class _Snap:
    date = '2364.05.01'

    def __init__(self, wars=None, fleets=None):
        self._s = {'war': wars or {}, 'fleet': fleets or {}}

    def _section(self, name):
        return self._s.get(name, {})

    def player_country_id(self):
        return int(ME)

    def countries(self):
        return {ME: {'name': 'Us'}, LEAD: {'name': 'Nharr'}, ENEMY: {'name': 'Othari Swarm'}}

    def _system_name(self, sid):
        return f'sys{sid}'


def _war(our_call):
    return {'name': 'Swarm War', 'start_date': '2360.01.01',
            'attackers': [{'country': int(LEAD), 'call_type': 'primary'}, {'country': int(ME), 'call_type': our_call}],
            'defenders': [{'country': int(ENEMY), 'call_type': 'primary'}],
            'attacker_war_goal': {'type': 'wg_end_threat_swarm'}, 'have_defender_war_goal': 'yes',
            'defender_war_goal': {'type': 'wg_absorption'}}


class _Pipe:
    def __init__(self):
        self.calls = []

    def request(self, op, **kw):
        self.calls.append((op, kw))
        return {'game_ok': 1, 'output': 'ok'}


class _Ctx:
    def __init__(self, snap):
        self.p, self.s = _Pipe(), snap

    def pipe(self):
        return self.p

    def snapshot(self, age=60):
        return self.s


@pytest.fixture
def aw(monkeypatch):
    from stellaris_mcp import actions_war as aw
    monkeypatch.setattr(aw, '_occupation_ctx', lambda s, me: {})
    monkeypatch.setattr(aw, '_war_occupation', lambda s, me, enemies, occ: None)
    return aw


def test_list_wars_names_our_role_and_war_leader(aw):
    w = aw._list_wars(_Ctx(_Snap({'1': _war('ally')})))['wars'][0]
    assert w['our_side'] == 'attacker' and w['our_role'] == 'ally'
    assert w['our_war_leader'] == {'country_id': int(LEAD), 'name': 'Nharr'}
    assert w['defender_war_goal'] == 'wg_absorption'  # the war's own defender goal (have_defender_war_goal = yes)
    lead = aw._list_wars(_Ctx(_Snap({'1': _war('primary')})))['wars'][0]  # (two primaries is only a fixture shortcut)
    assert lead['our_role'] == 'primary' and lead['our_war_leader'] is None


def test_offer_peace_refuses_co_belligerent_without_a_command(aw):
    ctx = _Ctx(_Snap({'1': _war('ally')}))
    for term in ('status_quo', 'surrender', 'demand_surrender'):
        r = aw._offer_peace(ctx, int(ENEMY), term=term, dry_run=True)
        assert r['ok'] is False and r['refused_by_tool'] and r['our_role'] == 'ally'
        assert 'Nharr' in r['why'] and 'main attacker or defender' in r['why']
    assert ctx.p.calls == []


def _fleet(sys_id, order=None, combat=None):
    f = {'movement_manager': {'coordinate': {'origin': sys_id}}}
    if order is not None:
        f['current_order'] = order
    if combat:
        f['combat'] = {'in_combat_with': [{'fleet': c} for c in combat]}
    return f


def test_follow_context_reasons(aw):
    s = _Snap(fleets={'1514': _fleet(42, combat=[16780447]), '16780447': _fleet(42)})
    hint, already = aw._follow_context(s, 1514, 16780447)
    assert not already and 'already in combat with 16780447' in hint and 'sys42' in hint
    hint, already = aw._follow_context(_Snap(fleets={'1514': _fleet(42), '16780447': _fleet(43)}), 1514, 16780447)
    assert hint is None and not already
    hint, _ = aw._follow_context(_Snap(fleets={'1514': _fleet(42)}), 1514, 16780447)
    assert 'not in the save' in hint
    s = _Snap(fleets={'1514': _fleet(42, order={'some_follow_order': {'target': {'fleet': 16780447}}}), '16780447': _fleet(50)})
    hint, already = aw._follow_context(s, 1514, 16780447)
    assert already and 'already has an order' in hint


def test_attack_fleet_hint_rides_into_the_result(aw):
    ctx = _Ctx(_Snap(fleets={'1514': _fleet(42, combat=[16780447]), '16780447': _fleet(42)}))
    r = aw._attack_fleet(ctx, 1514, 16780447)  # @action registers and returns the plain function
    assert r['ok'] and 'already in combat' in r['unconfirmed_hint'] and 'already_in_state' not in r


def test_confirmation_wrapper_turns_hint_into_warning(monkeypatch):
    from stellaris_mcp import actions_core as ac
    monkeypatch.setattr(ac, '_before_snapshot', lambda ctx: (object(), False))
    monkeypatch.setattr(ac, '_facts', lambda s, groups=None: {})
    monkeypatch.setattr(ac, '_diff_facts', lambda a, b: [])
    monkeypatch.setattr(ac, '_queued_orders_starved', lambda a, b, s: None)
    monkeypatch.setattr(ac, '_mark_write', lambda age_dump=True: None)
    monkeypatch.setattr('time.sleep', lambda s: None)

    class C:
        def snapshot(self, age):
            return object()
    run = ac._with_confirmation(lambda ctx, **kw: {'ok': True, 'unconfirmed_hint': 'both fleets are already in sys42'}, 'attack_fleet')
    r = run(C(), fleet_id=1514)
    assert r['confirmed'] is False and 'unconfirmed_hint' not in r
    assert r['warning'].startswith('the game took the order but the save shows no change: both fleets')
