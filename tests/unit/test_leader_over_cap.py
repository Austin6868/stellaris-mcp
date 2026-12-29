"""Hires past a class's leader cap are refused before anything is sent (minister 2226.04 and 2229.04: officials over the
cap twice, unity fell to -12.9 a month; recruit_leader only warned after the unity was spent). The tick alerts while
any class is over its cap."""
import pytest

from stellaris_mcp import actions_alerts, actions_leaders


class Pipe:
    def __init__(self):
        self.calls = []

    def request(self, op, **kw):
        self.calls.append((op, kw))
        return {'game_ok': True, 'output': 'ok'}


class Snap:
    date = '2229.04.01'

    def __init__(self, officials: int, pool=(21,)):
        self.leaders = {str(i): {'class': 'official', 'country': '0', 'species': '7', 'level': '3'}
                        for i in range(11, 11 + officials)}
        self.owned = list(self.leaders)
        self.leaders.update({str(i): {'class': 'official', 'country': '0', 'species': '7', 'level': '2'} for i in pool})
        self.leaders['30'] = {'class': 'scientist', 'country': '0', 'level': '2'}
        self.owned.append('30')

    def player_country_id(self):
        return '0'

    def country(self, _cid=None):
        return '0', {'owned_leaders': self.owned, 'ruler': '99'}

    def _section(self, name):
        return {'leaders': self.leaders}.get(name, {})

    def _leader_name(self, lid):
        return f'Leader {lid}'


class Ctx:
    def __init__(self, snap):
        self.s, self.p = snap, Pipe()

    def snapshot(self, _age=0):
        return self.s

    def pipe(self):
        return self.p


@pytest.fixture(autouse=True)
def caps(monkeypatch):
    monkeypatch.setattr(actions_leaders, '_leader_caps', lambda _ctx, _s: {'max': {'official': 3, 'scientist': 3}})


@pytest.mark.parametrize('dry_run', [False, True])
def test_a_hire_past_the_cap_is_refused_before_anything_is_sent(dry_run):
    ctx = Ctx(Snap(officials=3))
    with pytest.raises(ValueError, match=r'official: 4 / 3.*accept_over_cap'):
        actions_leaders._recruit_leader(ctx, 21, dry_run=dry_run)
    assert not ctx.p.calls


def test_accept_over_cap_hires_and_still_warns():
    ctx = Ctx(Snap(officials=3))
    out = actions_leaders._recruit_leader(ctx, 21, accept_over_cap=True)
    assert [op for op, _ in ctx.p.calls] == ['recruit_leader']
    assert out['ok'] and '1 over the cap' in out['over_cap_warning']
    assert out['leader_capacity'] == {'class': 'official', 'used_now': 3, 'used_after': 4, 'max': 3}


def test_a_hire_under_the_cap_goes_through_without_warning():
    ctx = Ctx(Snap(officials=2))
    out = actions_leaders._recruit_leader(ctx, 21)
    assert out['ok'] and 'over_cap_warning' not in out and out['leader_capacity']['used_after'] == 3


def test_an_unknown_cap_does_not_block(monkeypatch):
    monkeypatch.setattr(actions_leaders, '_leader_caps', lambda _ctx, _s: {'max': None, 'why': 'probe failed'})
    ctx = Ctx(Snap(officials=5))
    assert actions_leaders._recruit_leader(ctx, 21)['ok']


def _alerts(snap):
    out = []
    actions_alerts._governance_alerts(Ctx(snap), snap, lambda key, detail, objects=None, **kw: out.append((key, detail, objects)))
    return [a for a in out if (a[2] or {}).get('kind') == 'leader']


def test_the_tick_alerts_when_a_class_is_over_its_cap():
    (key, detail, objects), = _alerts(Snap(officials=5))
    assert key == 'over_capacity' and key in actions_alerts.IMPORTANT
    assert objects == {'kind': 'leader', 'class': 'official'} and '5 / 3 (2 over the cap)' in detail and 'unity' in detail


def test_no_alert_at_the_cap():
    assert _alerts(Snap(officials=3)) == []


def test_auto_governor_hires_stop_at_the_cap(monkeypatch):
    from stellaris_mcp import actions_economy
    monkeypatch.setattr(actions_leaders, 'standing_policies', lambda: {'auto_governor': {'species': '7'}})
    monkeypatch.setattr(actions_leaders, 'governs_nothing', lambda *_a: False)
    monkeypatch.setattr(actions_economy, '_plan_colonies', lambda _s: [('3', {'name': 'A'}, 100, {}), ('4', {'name': 'B'}, 101, {})])
    monkeypatch.setattr('time.sleep', lambda _s: None)
    ctx = Ctx(Snap(officials=2, pool=(21, 22)))
    out = actions_leaders.auto_fill_governors(ctx, ctx.s)
    assert [kw['leader_id'] for op, kw in ctx.p.calls if op == 'recruit_leader'] == [21]
    assert len(out['filled']) == 1 and 'over the cap' in out['failed'][0]
