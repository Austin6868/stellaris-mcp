"""Minister gaps 2421.07: offer_peace could only send status quo (no surrender option, no view of what each term costs), and
nothing reported hostile fleets bombarding our own planets (Earth: orbital_devastation 69 with the enemy in orbit)."""
import json

import pytest

WAR = {'war_id': '150994944', 'name': 'The Euterpe Uprising', 'our_side': 'attacker',
       'attackers': [{'country_id': 0, 'role': 'primary'}], 'defenders': [{'country_id': 12, 'role': 'primary'}],
       'attacker_war_goal': 'wg_humiliation', 'defender_war_goal': 'wg_test_occ',
       'occupation': {'our_claims_in_enemy_territory': [{'system_id': 7, 'occupied_by_us': True},
                                                        {'system_id': 8, 'occupied_by_us': False}]}}
CLAIMS = {'summary': {'lost_in_status_quo': [{'system_id': 2}]},
          'systems': [{'system_id': 1, 'system': 'Sol', 'claimed_by': [{'country_id': 12, 'at_war_with_us': True}],
                       'occupied_by_enemy': False, 'colonies': [{'planet_id': 3}]},
                      {'system_id': 2, 'system': 'Two', 'claimed_by': [{'country_id': 12, 'at_war_with_us': True}],
                       'occupied_by_enemy': True, 'colonies': []},
                      {'system_id': 4, 'system': 'Four', 'claimed_by': [{'country_id': 99, 'at_war_with_us': False}],
                       'occupied_by_enemy': False, 'colonies': []}]}


class _Pipe:
    def __init__(self):
        self.calls = []

    def request(self, op, **kw):
        self.calls.append((op, kw))
        return {'game_ok': 1, 'output': 'ok'}


class _Ctx:
    def __init__(self):
        self.p = _Pipe()

    def pipe(self):
        return self.p


@pytest.fixture
def war(monkeypatch):
    from stellaris_mcp import actions_war as aw
    monkeypatch.setattr(aw, '_list_wars', lambda ctx, age=60: {'wars': [WAR]})
    monkeypatch.setattr(aw, '_list_claims_on_us', lambda ctx, **kw: CLAIMS)
    monkeypatch.setattr(aw, '_WAR_GOAL_DEFS', {
        'wg_humiliation': {'cede_claims': 'yes', 'surrender_acceptance': -25.0, 'accept_tooltips': ['tip_a']},
        'wg_test_occ': {'cede_claims': 'occupied_only', 'surrender_acceptance': 0.0, 'accept_tooltips': []}})
    return aw


def test_term_mapping_matches_peace_ctor():
    from stellaris_mcp import actions_war as aw
    assert aw._PEACE_TERMS == {'status_quo': 0, 'surrender': 1, 'demand_surrender': 2}
    assert set(aw._PEACE_TERM_TEXT) == set(aw._PEACE_TERMS)


def test_real_surrender_needs_accept_losses(war):
    ctx = _Ctx()
    with pytest.raises(ValueError, match='accept_losses'):
        war._offer_peace(ctx, 12, term='surrender')
    assert ctx.p.calls == []
    r = war._offer_peace(ctx, 12, term='surrender', dry_run=True)
    assert ctx.p.calls[-1] == ('offer_peace', {'target_country': 12, 'war_id': 150994944, 'term': 1, 'dry_run': True})
    assert r['dry_run'] and r['term'] == 'surrender'
    war._offer_peace(ctx, 12, term='surrender', accept_losses=True)
    assert ctx.p.calls[-1][1]['term'] == 1 and ctx.p.calls[-1][1]['dry_run'] is False


def test_bad_term_and_wrong_country(war):
    with pytest.raises(ValueError, match='term must be'):
        war._offer_peace(_Ctx(), 12, term='white_peace')
    with pytest.raises(ValueError):
        war._offer_peace(_Ctx(), 5)


def test_costs_per_term(war):
    sq = war._peace_costs(None, WAR, 'status_quo')
    assert sq['we_lose_systems'] == [{'system_id': 2}] and [c['system_id'] for c in sq['we_gain_systems']] == [7]
    su = war._peace_costs(None, WAR, 'surrender')  # enemy goal cedes occupied claims only
    assert [r['system_id'] for r in su['we_lose_systems']] == [2]
    assert su['enemy_war_goal_enforced']['cede_claims'] == 'occupied_only'
    ds = war._peace_costs(None, WAR, 'demand_surrender')  # our humiliation cedes all eligible claims
    assert [c['system_id'] for c in ds['we_gain_systems']] == [7, 8]
    assert ds['our_war_goal_enforced']['surrender_acceptance'] == -25.0
    assert ds['our_war_goal_enforced']['on_accept'][0]['key'] == 'tip_a'


def test_custom_tooltips_walk():
    from stellaris_mcp import actions_war as aw
    node = {'if': {'limit': {'x': 'yes'}, 'custom_tooltip': 'a'}, 'else': [{'custom_tooltip': ['b', 'a']}, {'y': {'custom_tooltip': 'c'}}]}
    assert aw._custom_tooltips(node) == ['a', 'b', 'c']
    assert aw._custom_tooltips(None) == []


class _Snap:
    def __init__(self, date, planets, fleets, countries):
        self.date, self._p, self._f, self._c = date, planets, fleets, countries

    def player_country_id(self):
        return 0

    def countries(self):
        return self._c

    def _section(self, name):
        return {'fleet': self._f}.get(name)

    def _system_name(self, sid):
        return f'sys{sid}'


def _bomb_setup(monkeypatch, tmp_path, date, devastation, pops):
    from stellaris_mcp import actions_alerts as aa
    monkeypatch.setattr(aa, 'BOMBARDED', tmp_path / 'bombarded.json')
    monkeypatch.setattr(aa.actions_war, 'hostile_to_us', lambda s: {'12'})
    planets = {'3': {'name': 'Earth', 'last_bombardment': date, 'orbital_devastation': devastation, 'coordinate': {'origin': 1}},
               '9': {'name': 'Quiet', 'last_bombardment': '0.01.01', 'coordinate': {'origin': 5}},
               '10': {'name': 'Old', 'last_bombardment': '2400.01.01', 'coordinate': {'origin': 6}}}
    monkeypatch.setattr(aa.actions_economy, '_plan_colonies',
                        lambda s: [(pid, p, 0, {'num_pops': pops}) for pid, p in planets.items()])
    fleets = {'500': {'name': 'Raider', 'ship_class': 'shipclass_military', 'military_power': 1234.4, 'ground_support_stance': 'selective',
                      'movement_manager': {'orbit': {'orbitable': {'planet': 3}}}},
              '501': {'name': 'Ours', 'ship_class': 'shipclass_military', 'movement_manager': {'orbit': {'orbitable': {'planet': 9}}}}}
    countries = {'0': {'name': 'Us', 'fleets_manager': {'owned_fleets': [{'fleet': 501}]}},
                 '12': {'name': 'Them', 'fleets_manager': {'owned_fleets': [{'fleet': 500}]}}}
    return aa, _Snap(date, planets, fleets, countries)


def test_hostile_bombardment_lists_and_tracks(monkeypatch, tmp_path):
    aa, s = _bomb_setup(monkeypatch, tmp_path, '2421.07.01', 60.0, 9400)
    rows = aa.hostile_bombardment(s)
    assert [r['planet_id'] for r in rows] == [3]  # Quiet has only our fleet, Old was bombarded long ago
    r = rows[0]
    assert r['hostile_fleets_in_orbit'][0]['fleet_id'] == 500 and r['hostile_fleets_in_orbit'][0]['military_power'] == 1234
    assert r['change_since_last'] is None and r['orbital_devastation'] == 60.0
    aa2, s2 = _bomb_setup(monkeypatch, tmp_path, '2421.08.01', 69.0, 9317)
    r2 = aa2.hostile_bombardment(s2)[0]
    assert r2['change_since_last'] == {'from': '2421.07.01', 'pops_internal': -83.0, 'devastation': 9.0}
    hist = json.loads((tmp_path / 'bombarded.json').read_text(encoding='utf-8'))
    assert hist['_date'] == '2421.08.01' and len(hist['3']) == 2


def test_recent_bombardment_without_fleet_still_listed(monkeypatch, tmp_path):
    aa, s = _bomb_setup(monkeypatch, tmp_path, '2421.07.01', 10.0, 100)
    s._c['12']['fleets_manager']['owned_fleets'] = []
    s._p['3']['last_bombardment'] = '2421.06.20'
    rows = aa.hostile_bombardment(s)
    assert [r['planet_id'] for r in rows] == [3] and rows[0]['hostile_fleets_in_orbit'] == []


def test_planet_bombarded_is_important():
    from stellaris_mcp import actions_alerts as aa
    assert 'planet_bombarded' in aa.IMPORTANT
