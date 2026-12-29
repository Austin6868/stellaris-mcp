"""A hire is read back from the save (minister 2265: a recruit_leader reported done, the leader was not ours). game_ok alone
is not proof; the leader must be in our owned_leaders after the command."""
import pytest

from stellaris_mcp import actions_core, actions_leaders


class Pipe:
    def __init__(self):
        self.calls = []

    def request(self, op, **kw):
        self.calls.append((op, kw))
        return {'game_ok': True, 'output': 'ok'}


class Snap:
    def __init__(self, owned):
        self.leaders = {'11': {'class': 'official', 'country': '0'}, '21': {'class': 'scientist', 'country': '0'}}
        self.owned = list(owned)

    def player_country_id(self):
        return '0'

    def country(self, _cid=None):
        return '0', {'owned_leaders': self.owned}

    def _section(self, name):
        return {'leaders': self.leaders}.get(name, {})


class Ctx:
    def __init__(self, snap):
        self.s, self.p = snap, Pipe()

    def snapshot(self, _age=0):
        return self.s

    def pipe(self):
        return self.p


def _no_cap(monkeypatch):
    monkeypatch.setattr(actions_leaders, 'hire_cap_check', lambda *_a: (None, None))


def test_a_real_hire_asks_for_the_read_back(monkeypatch):
    _no_cap(monkeypatch)
    out = actions_leaders._recruit_leader(Ctx(Snap(['11'])), 21)
    assert out['post_check'] == {'check': 'recruit', 'leader_id': 21}


def test_a_dry_run_has_no_read_back(monkeypatch):
    _no_cap(monkeypatch)
    assert 'post_check' not in actions_leaders._recruit_leader(Ctx(Snap(['11'])), 21, dry_run=True)


def test_the_leader_in_owned_leaders_confirms():
    r = actions_leaders.recruit_post_check(Snap(['11', '21']), leader_id=21)
    assert 'read_back_confirmed' in r and 'recruit_dropped_warning' not in r


def test_the_leader_still_in_the_pool_warns():
    r = actions_leaders.recruit_post_check(Snap(['11']), leader_id=21)
    assert 'recruit_dropped_warning' in r and 'list_leaders' in r['recruit_dropped_warning']


def test_the_check_is_registered_and_runs(monkeypatch):
    monkeypatch.setattr('time.sleep', lambda _s: None)
    res = {'ok': True, 'post_check': {'check': 'recruit', 'leader_id': 21}}
    assert actions_core._apply_post_check(Ctx(Snap(['11'])), res, Snap(['11'])) is True
    assert 'recruit_dropped_warning' in res
    res = {'ok': True, 'post_check': {'check': 'recruit', 'leader_id': 21}}
    assert actions_core._apply_post_check(Ctx(Snap(['11'])), res, Snap(['11', '21'])) is False
    assert 'read_back_confirmed' in res


@pytest.mark.parametrize('running', [False, True])
def test_a_hire_that_did_not_land_is_never_confirmed(monkeypatch, running):
    """Even with save changes (pool churn shows up in the 'leaders' facts) the read-back decides; running or paused."""
    _no_cap(monkeypatch)
    monkeypatch.setattr('time.sleep', lambda _s: None)
    ac = actions_core
    monkeypatch.setattr(ac, '_before_snapshot', lambda ctx: (object(), running))
    monkeypatch.setattr(ac, '_facts', lambda s, groups=None: {})
    monkeypatch.setattr(ac, '_diff_facts', lambda a, b: ['leaders: pool changed'])
    monkeypatch.setattr(ac, '_mark_write', lambda age_dump=True: None)
    wrapped = ac._with_confirmation(actions_leaders._recruit_leader, 'recruit_leader')
    r = wrapped(Ctx(Snap(['11'])), leader_id=21)
    assert r['confirmed'] is False and 'recruit_dropped_warning' in r
    assert 'not verified' not in str(r.get('note', ''))
    r = wrapped(_HiredCtx(), leader_id=21)
    assert r['confirmed'] is True and 'recruit_dropped_warning' not in r


class _HiredCtx(Ctx):
    """Before the hire leader 21 is in the pool, every later snapshot has it in owned_leaders."""
    def __init__(self):
        super().__init__(Snap(['11']))
        self.n = 0

    def snapshot(self, _age=0):
        self.n += 1
        return Snap(['11']) if self.n == 1 else Snap(['11', '21'])
