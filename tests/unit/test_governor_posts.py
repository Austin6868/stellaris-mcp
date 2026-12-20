"""A governor sits on a COLONY, not on a planet. Campaign 9 until 2304.11: assign_leader sent the planet id, the game
accepted it (its validator takes any number), and the four governors governed nothing: no colony of ours had a
`governor`, while the colony that happened to carry the number 3 (another empire's) did. Every governor the game placed
itself (36 of 36 in that save) has location.id = the colony id."""
import json

import pytest

from stellaris_mcp import actions_advisor, actions_alerts, actions_leaders

EARTH_COLONY = 2264924160


class Pipe:
    def __init__(self, refuse=()):
        self.calls, self.refuse = [], refuse

    def request(self, op, **kw):
        self.calls.append((op, kw))
        ok = kw.get('leader_id') not in self.refuse
        return {'game_ok': ok, 'output': 'ok' if ok else 'rejected'}


class Snap:
    """Planet 3 Earth (colony 2264924160) and 239 Tau (colony 48) are ours; planet 63 is foreign and has colony 3."""
    date = '2304.11.05'

    def __init__(self, posts, pool=(), ruler=None):
        self.ruler = ruler
        self.leaders = {str(i): {'class': 'official', 'country': '0', 'species': '7', 'level': '3',
                                 **({'location': {'type': 'planet', 'assignment': 'planet', 'id': str(loc)}} if loc is not None else {})}
                        for i, loc in posts.items()}
        self.owned = list(self.leaders)
        self.leaders.update({str(i): {'class': 'official', 'country': '0', 'species': '7', 'level': '1'} for i in pool})
        self.planets = {'3': {'name': 'Earth', 'owner': '0', 'colony': str(EARTH_COLONY)},
                        '239': {'name': 'Tau', 'owner': '0', 'colony': '48'},
                        '500': {'name': 'Landing', 'owner': '0', 'colony': '70'},
                        '501': {'name': 'Rock', 'owner': '0'},
                        '63': {'name': 'Avar Prime', 'owner': '9', 'colony': '3'}}
        self.colonies = {str(EARTH_COLONY): {'stability': '20', 'num_pops': '100'}, '48': {'stability': '20', 'num_pops': '50'},
                         '70': {'colonizing_species': '7'}, '3': {}}

    def player_country_id(self):
        return '0'

    def country(self, _cid=None):
        return '0', {'owned_leaders': self.owned, 'founder_species_ref': '7', 'ruler': str(self.ruler)}

    def countries(self):
        return {'0': {}}

    def fleets_of(self, _cid):
        return []

    def _leader_name(self, lid):
        return f'Leader {lid}'

    def _colony_to_planet(self):
        return {p['colony']: pid for pid, p in self.planets.items() if p.get('colony')}

    def _section(self, name):
        return {'planets': {'planet': self.planets}, 'colony': self.colonies, 'leaders': self.leaders}.get(name, {})


class Ctx:
    def __init__(self, snap):
        self.s, self.p = snap, Pipe(refuse=(snap.ruler,))

    def snapshot(self, _age=0):
        return self.s

    def pipe(self):
        return self.p


def test_assign_leader_sends_the_colony_id():
    ctx = Ctx(Snap({11: None}))
    r = actions_leaders._assign_leader(ctx, 11, planet_id=3)
    (op, kw), = ctx.p.calls
    assert op == 'assign_leader' and kw['type'] == 1 and kw['target'] == EARTH_COLONY
    assert r['planet_id'] == 3 and r['colony_id'] == EARTH_COLONY


@pytest.mark.parametrize('pid', [501, 500, 63, 48])
def test_assign_leader_refuses_a_world_without_a_finished_colony_of_ours(pid):
    ctx = Ctx(Snap({11: None}))
    with pytest.raises(ValueError):
        actions_leaders._assign_leader(ctx, 11, planet_id=pid)
    assert not ctx.p.calls


def test_a_governor_on_our_colony_is_listed_with_its_planet():
    a = actions_leaders._assignment(Snap({}), {'type': 'planet', 'id': str(EARTH_COLONY)})
    assert a['id'] == 3 and a['name'] == 'Earth' and 'governs_nothing' not in a


@pytest.mark.parametrize('loc', ['3', '239', '77777777'])
def test_a_governor_on_something_else_is_flagged_and_no_foreign_world_is_named(loc):
    s = Snap({11: loc})
    a = actions_leaders._assignment(s, s.leaders['11']['location'])
    assert a['governs_nothing'] is True and 'assign_leader' in a['id_note']
    assert 'Avar' not in json.dumps(a)
    assert actions_leaders._is_idle(s, s.leaders['11'], None, False)
    post = actions_alerts._post(s, s.leaders['11'], {})
    assert 'governs nothing' in post and not post.startswith('governor of')


def test_the_alert_names_the_governed_planet():
    s = Snap({11: EARTH_COLONY})
    assert actions_alerts._post(s, s.leaders['11'], {}) == 'governor of Earth (3)'


def test_auto_fill_reposts_misplaced_governors_first_and_sends_colony_ids(monkeypatch):
    monkeypatch.setattr(actions_leaders, 'standing_policies', lambda: {'auto_governor': {'species': '7'}})
    monkeypatch.setattr('time.sleep', lambda _s: None)
    ctx = Ctx(Snap({11: 3}, pool=[21]))
    out = actions_leaders.auto_fill_governors(ctx, ctx.s)
    assert not out['failed'] and len(out['filled']) == 2
    sent = [(op, kw['leader_id'], kw.get('target')) for op, kw in ctx.p.calls]
    assert sent == [('assign_leader', 11, EARTH_COLONY), ('recruit_leader', 21, None), ('assign_leader', 21, 48)]


def test_vacancies_and_stability_count_only_real_governors(monkeypatch):
    monkeypatch.setattr(actions_advisor, '_stability_trend', lambda *_a: {})
    s = Snap({11: 3, 12: 48})
    v = actions_advisor.leader_vacancies(s)
    assert v['planets_without_governor'] == {'count': 1, 'largest': ['Earth #3 (100 pops)']}
    assert v['governors_governing_nothing'] == ['Leader 11 #11']
    rows = {r['planet_id']: r for r in actions_advisor.stability_rows(s)['planets']}
    assert rows[3]['governor'] is None and 'no governor' in rows[3]['causes']
    assert rows[239]['governor'] == 'Leader 12' and 'no governor' not in rows[239]['causes']


# A ruler cannot govern a world: the game refused ours for three colonies (2305.02), and none of 31 other rulers does.
def test_a_refused_ruler_is_told_why():
    r = actions_leaders._assign_leader(Ctx(Snap({11: None}, ruler=11)), 11, planet_id=3)
    assert r['ok'] is False and 'ruler' in r['why_not']
    r = actions_leaders._assign_leader(Ctx(Snap({11: None, 12: None}, ruler=12)), 11, planet_id=3)
    assert r['ok'] is True and 'why_not' not in r


def test_a_rulers_stale_post_is_not_reported(monkeypatch):
    s = Snap({11: 3, 12: 239}, ruler=11)
    assert not actions_leaders.governs_nothing(s, '11', s.leaders['11'])
    assert actions_leaders.governs_nothing(s, '12', s.leaders['12'])
    assert actions_leaders._leader_row(s, '11', s.leaders['11'])['assigned_to'] is None
    assert actions_advisor.leader_vacancies(s)['governors_governing_nothing'] == ['Leader 12 #12']


def test_auto_fill_hires_instead_of_posting_the_ruler(monkeypatch):
    monkeypatch.setattr(actions_leaders, 'standing_policies', lambda: {'auto_governor': {'species': '7'}})
    monkeypatch.setattr('time.sleep', lambda _s: None)
    ctx = Ctx(Snap({11: 3, 12: 48}, pool=[21], ruler=11))
    out = actions_leaders.auto_fill_governors(ctx, ctx.s)
    assert not out['failed'] and [kw['leader_id'] for _op, kw in ctx.p.calls] == [21, 21]
