"""launch_agenda / set_agenda confirm from their own read-back (minister 2215.03: both worked, both came back
confirmed=false + "the save shows no change", because the agenda is not among the compared save facts)."""
import json

from stellaris_mcp import actions_government as G


class Pipe:
    def __init__(self, live, stuck=False, accept=True):
        self.live, self.stuck, self.accept, self.sent = dict(live), stuck, accept, []

    def request(self, op, **kw):
        self.sent.append((op, kw))
        if op == 'agenda_state':
            return {'output': json.dumps(self.live)}
        if op == 'council_agenda':
            if self.accept and kw.get('launch') and not kw.get('dry_run') and not self.stuck:
                self.live = {'progress': 0.0, 'cost': 0.0, 'ready': 0}
            return {'game_ok': self.accept, 'output': 'x'}
        raise AssertionError(op)


class Snap:
    def __init__(self, agenda):
        self.agenda = agenda

    def country(self, _):
        return '0', {'government': {'council_agenda': self.agenda}}


class Ctx:
    def __init__(self, pipe, before=None, after=None):
        self.p, self.before, self.after = pipe, before, after

    def pipe(self):
        return self.p

    def snapshot(self, max_age=0):
        return Snap(self.after if max_age == 0 else self.before)


READY = {'progress': 7381.0, 'cost': 7343.0, 'ready': 1}


def test_launch_is_confirmed_by_the_live_agenda_leaving_ready(monkeypatch):
    monkeypatch.setattr('time.sleep', lambda s: None)
    out = G._launch_agenda(Ctx(Pipe(READY)))
    assert out['ok'] and out['after'] == {'progress': 0.0, 'cost': 0.0, 'ready': 0}
    assert 'no longer ready' in out['read_back_confirmed']
    # the game kept the finished agenda: no claim of success
    out = G._launch_agenda(Ctx(Pipe(READY, stuck=True)))
    assert out['ok'] and out['after']['ready'] == 1 and 'read_back_confirmed' not in out
    # refused, or only a dry run: nothing is read back
    assert 'read_back_confirmed' not in G._launch_agenda(Ctx(Pipe(READY, accept=False)))
    out = G._launch_agenda(Ctx(Pipe(READY)), dry_run=True)
    assert 'read_back_confirmed' not in out and 'after' not in out


def _allow_everything(monkeypatch):
    monkeypatch.setattr('time.sleep', lambda s: None)
    monkeypatch.setattr(G, '_agenda_defs', lambda: {'agenda_a': {'dlc_ok': True, 'potential': None, 'allow': None}})

    class Tr:
        def __init__(self, snap):
            pass

        def block(self, b):
            return True
    monkeypatch.setattr(G, '_CountryTriggers', Tr)


def test_set_is_confirmed_by_the_agenda_in_a_fresh_dump(monkeypatch):
    _allow_everything(monkeypatch)
    out = G._set_agenda(Ctx(Pipe(READY), before=None, after='agenda_a'), 'agenda_a')
    assert out['council_agenda_now'] == 'agenda_a' and 'agenda_a' in out['read_back_confirmed']
    # the dump still shows something else: no claim of success
    out = G._set_agenda(Ctx(Pipe(READY), before='agenda_b', after='agenda_b'), 'agenda_a')
    assert out['council_agenda_now'] == 'agenda_b' and 'read_back_confirmed' not in out
    # it was the agenda already: said so, not passed off as a change
    out = G._set_agenda(Ctx(Pipe(READY), before='agenda_a', after='agenda_a'), 'agenda_a')
    assert 'already' in out['read_back_confirmed']
    assert 'read_back_confirmed' not in G._set_agenda(Ctx(Pipe(READY), after='agenda_a'), 'agenda_a', dry_run=True)
