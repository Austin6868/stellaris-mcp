"""build_station without append on a planet the same constructor already holds (minister 2224.10.03, fleet 409): the
game refuses "This Ship is already performing this order", so a queue could not be rebuilt starting from a target it
contained. The UI way is a plain move (replaces the queue) and then the build order queued behind it."""
from stellaris_mcp import actions_expansion as ax

REFUSED = 'game rejected the build order: This Ship is already performing this order.'


class _Snap:
    date = '2227.01.22'

    def _section(self, name):
        if name == 'planets':
            return {'planet': {'1166': {'deposits': []}, '1156': {'deposits': []}}}
        if name == 'deposit':
            return {}
        return None


class _Pipe:
    """The game holds planet `held` for the fleet until a non-append move replaces the queue."""

    def __init__(self, held=True, move_ok=True, late=0):
        self.calls, self.held, self.move_ok, self.late = [], held, move_ok, late

    def request(self, op, **kw):
        self.calls.append((op, kw))
        if op == 'fleet_move':
            if self.move_ok and not kw['dry_run']:
                self.held = False
            return {'game_ok': self.move_ok, 'output': 'ok' if self.move_ok else 'no path'}
        if self.held or self.late > 0:
            self.late -= 0 if self.held else 1
            return {'game_ok': False, 'output': REFUSED}
        return {'game_ok': True, 'output': 'ok'}


class _Ctx:
    def __init__(self, pipe):
        self.p = pipe

    def snapshot(self, _age=None):
        return _Snap()

    def pipe(self):
        return self.p


def _orders(monkeypatch, state):
    held = {'1166': {'fleet_id': '409', 'fleet': 'UNS Adriatic', 'state': state, 'order_id': '7'}} if state else {}
    monkeypatch.setattr(ax, '_station_orders', lambda s: held)
    monkeypatch.setattr(ax, '_REISSUE_WAIT_S', 0)
    monkeypatch.setattr(ax, 'orders_a_replace_drops', lambda s, fid: [])


def test_a_build_without_append_names_the_orders_it_replaces(monkeypatch):
    _orders(monkeypatch, None)
    rows = [{'state': 'queued', 'order_id': '8', 'build': 'mining_station', 'planet_id': '1156', 'planet': 'B', 'system_id': '3'},
            {'state': 'queued', 'order_id': '9', 'build': 'mining_station', 'planet_id': '1166', 'planet': 'A', 'system_id': '3'}]
    monkeypatch.setattr(ax, 'orders_a_replace_drops', lambda s, fid: rows)
    r = ax._build_station(_Ctx(_Pipe(held=False)), 409, 1166)
    assert r['ok'] and [x['planet_id'] for x in r['dropped']] == ['1156'] and 'replaced 1 build order' in r['queue_warning']
    r = ax._build_station(_Ctx(_Pipe(held=False)), 409, 1166, append=True)
    assert 'dropped' not in r and 'queue_warning' not in r


def test_a_held_target_is_reissued_with_a_move_then_a_queued_build(monkeypatch):
    _orders(monkeypatch, 'queued')
    c = _Ctx(_Pipe())
    r = ax._build_station(c, 409, 1166)
    assert r['ok'] and r['reissued']
    ops = [(op, kw['append'], kw['dry_run']) for op, kw in c.p.calls]
    assert ops == [('fleet_target_order', False, False), ('fleet_move', False, False), ('fleet_target_order', True, False)]
    assert c.p.calls[1][1] == {'fleet_id': 409, 'target_id': 1166, 'target_type': 1, 'append': False, 'dry_run': False}


def test_the_build_is_retried_until_the_game_has_replaced_the_queue(monkeypatch):
    _orders(monkeypatch, 'queued')
    c = _Ctx(_Pipe(late=2))
    r = ax._build_station(c, 409, 1166)
    assert r['ok'] and r['reissued']
    assert [op for op, _ in c.p.calls].count('fleet_target_order') == 4


def test_dry_run_checks_the_move_only_and_changes_nothing(monkeypatch):
    _orders(monkeypatch, 'queued')
    c = _Ctx(_Pipe())
    r = ax._build_station(c, 409, 1166, dry_run=True)
    assert r['ok'] and r['dry_run'] and 'reissue' in r and c.p.held
    assert all(kw['dry_run'] for _, kw in c.p.calls)


def test_append_on_a_held_target_stays_refused_and_says_why(monkeypatch):
    _orders(monkeypatch, 'queued')
    c = _Ctx(_Pipe())
    r = ax._build_station(c, 409, 1166, append=True)
    assert not r['ok'] and len(c.p.calls) == 1
    assert 'without append' in r['hint']


def test_a_build_in_progress_is_not_restarted_unless_asked(monkeypatch):
    _orders(monkeypatch, 'building')
    c = _Ctx(_Pipe())
    r = ax._build_station(c, 409, 1166)
    assert not r['ok'] and len(c.p.calls) == 1 and 'replace_current' in r['hint']
    r = ax._build_station(c, 409, 1166, replace_current=True)
    assert r['ok'] and r['reissued']


def test_a_refused_move_leaves_the_queue_alone(monkeypatch):
    _orders(monkeypatch, 'queued')
    c = _Ctx(_Pipe(move_ok=False))
    r = ax._build_station(c, 409, 1166)
    assert not r['ok'] and 'no path' in r['output'] and c.p.held
    assert [op for op, _ in c.p.calls] == ['fleet_target_order', 'fleet_move']


def test_queue_replaced_but_build_refused_is_reported_as_such(monkeypatch):
    _orders(monkeypatch, 'queued')
    c = _Ctx(_Pipe(late=99))
    r = ax._build_station(c, 409, 1166)
    assert not r['ok'] and r['queue_replaced'] and 'append' in r['hint']


def test_another_refusal_is_passed_through(monkeypatch):
    _orders(monkeypatch, None)
    p = _Pipe()
    p.request = lambda op, **kw: (p.calls.append((op, kw)), {'game_ok': False, 'output': 'Not fully surveyed'})[1]
    r = ax._build_station(_Ctx(p), 409, 1166)
    assert not r['ok'] and len(p.calls) == 1 and 'reissued' not in r


def test_hook_advice_names_the_way_that_works():
    import inspect

    from stellaris_mcp import actions_alerts
    src = inspect.getsource(actions_alerts)
    assert 'a new order without append replaces the queue' not in src


class _RunningBuildPipe(_Pipe):
    """Minister 2254.04.14, planet 5349: the move was accepted and the queue behind was gone, but the running build stayed
    (progress 4.0, minerals still paid in the fleet's orders) and the game kept refusing the second order for it."""

    def request(self, op, **kw):
        r = super().request(op, **kw)
        self.held = True
        return r


def test_a_running_build_the_game_keeps_is_not_called_dropped(monkeypatch):
    _orders(monkeypatch, 'building')
    r = ax._build_station(_Ctx(_RunningBuildPipe()), 409, 1166, replace_current=True)
    assert not r['ok'] and r['queue_replaced']
    text = (r['note'] + r['hint']).lower()
    assert 'was dropped' not in text and 'still' in text and 'fleet_orders' in text


def test_no_text_promises_that_progress_is_dropped(monkeypatch):
    _orders(monkeypatch, 'building')
    asked = ax._build_station(_Ctx(_Pipe()), 409, 1166)
    dry = ax._build_station(_Ctx(_Pipe()), 409, 1166, replace_current=True, dry_run=True)
    done = ax._build_station(_Ctx(_Pipe()), 409, 1166, replace_current=True)
    for text in (asked['hint'], dry['reissue'], done['note']):
        assert 'progress is dropped' not in text and 'progress was dropped' not in text and 'drops its progress' not in text
