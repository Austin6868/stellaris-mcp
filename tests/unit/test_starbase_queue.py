"""A starbase slot with a queued construction is not free (minister 2212.12: the second Ysum anchorage was half built,
the tool showed the slot as free with no module options and 58 'unaffordable' ones)."""
from stellaris_mcp import actions_fleets


class _Snap:
    def __init__(self, items):
        self._items = items

    def _section(self, name):
        return {'item_mgr': {'items': self._items}} if name == 'construction' else None


ITEMS = {
    '50331648': 'none',
    '285212674': {'queue': '6335', 'progress': '90', 'progress_needed': '180', 'resources': {'alloys': '50'},
                  'buildable_starbase_module': {'starbase_module': 'anchorage', 'slot': '1', 'starbase': '56'}},
    '167772169': {'queue': '6425', 'progress': '0', 'progress_needed': '180',
                  'buildable_starbase_building': {'starbase_building': 'hydroponics_bay', 'slot': '0', 'starbase': '127'}},
    '268435464': {'queue': '6416', 'progress': '120', 'progress_needed': '360',
                  'buildable_starbase_upgrade': {'starbase_upgrade': 'starbase_level_starport', 'starbase': '47'}},
}


def test_queue_lists_our_starbases_only():
    q = actions_fleets.starbase_queue(_Snap(ITEMS), {'56': {}, '47': {}})
    assert q == {
        '56': [{'item_id': '285212674', 'kind': 'module', 'type': 'anchorage', 'progress': '90/180', 'days_left': 90,
                'cost': {'alloys': 50.0}, 'slot': 1}],
        '47': [{'item_id': '268435464', 'kind': 'upgrade', 'type': 'starbase_level_starport', 'progress': '120/360',
                'days_left': 240}],
    }


def test_unaffordable_means_resources_are_the_only_obstacle():
    f = actions_fleets._unaffordable_only
    assert f('not enough resources: alloys 500.00 (have 241.91) | Lacking |1 259')
    assert not f('not enough resources: sr_zro 100.00 (have 0.00) | Lacking |1 100 Failed potential check')
    assert not f('not enough resources: alloys 5000.00 (have 241.91) | Lacking |1 4759 Failed fit check')
    assert not f('not enough resources: alloys 500.00 (have 1.00) | Lacking |1 499 Slot has already a queued construction.')
    assert not f('game rejected it (not our starbase / slot taken or locked / level too low / not allowed)')


# ---- minister 2226: an outpost upgrade went through at 5/4 capacity and could not be taken back ----
class _Pipe:
    def __init__(self):
        self.calls = []

    def request(self, op, **kw):
        self.calls.append((op, kw))
        return {'game_ok': True, 'output': 'ok'}


class _Game:
    """Two owned systems: starbase 252 is an outpost, 47 a starport with an upgrade in the queue."""

    date = '2226.12.01'

    def __init__(self, used, limit, items=None):
        self._c = {'starbase_capacity_used': str(used), 'starbase_capacity': str(limit)}
        self._items = ITEMS if items is None else items

    def _section(self, name):
        if name == 'construction':
            return {'item_mgr': {'items': self._items}}
        if name == 'galactic_object':
            return {'10': {'starbases': ['252']}, '11': {'starbases': ['47']}}
        if name == 'starbase_mgr':
            return {'starbases': {'252': {'level': 'starbase_level_outpost'}, '47': {'level': 'starbase_level_starport'}}}
        return None

    def countries(self):
        return {}

    def owned_system_ids(self):
        return ['10', '11']

    def country(self, _cid):
        return '0', self._c

    def player_country_id(self):
        return '0'

    def _system_name(self, sysid):
        return f'System {sysid}'


class _Ctx:
    def __init__(self, snap):
        self._s, self.p = snap, _Pipe()

    def snapshot(self, _age=None):
        return self._s

    def pipe(self):
        return self.p


def _defs(monkeypatch):
    monkeypatch.setattr(actions_fleets, '_SB_DEFS', {
        'levels': {'starbase_level_outpost': {'next': 'starbase_level_starport', 'modules': 0, 'buildings': 0},
                   'starbase_level_starport': {'next': 'starbase_level_starhold', 'modules': 2, 'buildings': 1}},
        'modules': ['anchorage'], 'buildings': ['hydroponics_bay']})


def test_outpost_upgrade_over_capacity_is_refused_before_anything_is_sent(monkeypatch):
    import pytest
    _defs(monkeypatch)
    ctx = _Ctx(_Game(used=4, limit=4, items={}))
    for dry in (False, True):
        with pytest.raises(ValueError, match=r'5/4.*allow_over_capacity'):
            actions_fleets._starbase_build(ctx, 252, 'upgrade', dry_run=dry)
    assert ctx.p.calls == []


def test_outpost_upgrade_over_capacity_goes_through_when_asked_for(monkeypatch):
    _defs(monkeypatch)
    ctx = _Ctx(_Game(used=4, limit=4, items={}))
    out = actions_fleets._starbase_build(ctx, 252, 'upgrade', allow_over_capacity=True)
    assert [c[0] for c in ctx.p.calls] == ['starbase_build']
    assert out['starbase_capacity']['after_this'] == 5 and 'warning' in out


def test_upgrade_inside_capacity_and_upgrade_of_a_starport_are_not_capacity_checked(monkeypatch):
    _defs(monkeypatch)
    ctx = _Ctx(_Game(used=3, limit=4, items={}))
    assert actions_fleets._starbase_build(ctx, 252, 'upgrade')['ok']
    ctx = _Ctx(_Game(used=9, limit=4, items={}))          # a starport already counts: its upgrade adds nothing
    assert actions_fleets._starbase_build(ctx, 47, 'upgrade')['ok']


def test_queued_outpost_upgrades_count_towards_the_refusal(monkeypatch):
    import pytest
    _defs(monkeypatch)
    items = {'9': {'queue': '1', 'progress': '0', 'progress_needed': '360',
                   'buildable_starbase_upgrade': {'starbase_upgrade': 'starbase_level_starport', 'starbase': '252'}}}
    game = _Game(used=3, limit=4, items=items)
    game._section_orig = game._section
    # a second outpost (253) of ours, the first one's upgrade is already queued: 3 + 1 queued + this one = 5/4
    game._section = lambda n: ({'10': {'starbases': ['252', '253']}, '11': {'starbases': ['47']}} if n == 'galactic_object' else
                               {'starbases': {'252': {'level': 'starbase_level_outpost'}, '253': {'level': 'starbase_level_outpost'},
                                              '47': {'level': 'starbase_level_starport'}}} if n == 'starbase_mgr'
                               else game._section_orig(n))
    ctx = _Ctx(game)
    with pytest.raises(ValueError, match='5/4'):
        actions_fleets._starbase_build(ctx, 253, 'upgrade')
    assert ctx.p.calls == []


def test_starbase_queue_cancel_sends_the_remove_for_an_item_of_that_starbase():
    ctx = _Ctx(_Game(used=4, limit=4))
    out = actions_fleets._starbase_queue_cancel(ctx, 47, 268435464, dry_run=True)
    assert ctx.p.calls == [('queue_item', {'item_id': 268435464, 'move': 'remove', 'dry_run': True})]
    assert out['ok'] and out['cancelled']['type'] == 'starbase_level_starport' and out['starbase_id'] == 47


def test_starbase_queue_cancel_refuses_items_of_other_queues():
    import pytest
    ctx = _Ctx(_Game(used=4, limit=4))
    for sid, item, text in ((47, 285212674, 'not in the build queue of starbase 47'),     # starbase 56 is not ours
                            (252, 268435464, 'not in the build queue of starbase 252'),    # item of our other starbase
                            (56, 285212674, 'not ours')):
        with pytest.raises(ValueError, match=text):
            actions_fleets._starbase_queue_cancel(ctx, sid, item)
    assert ctx.p.calls == []


def test_starbase_options_show_capacity_up_front(monkeypatch):
    _defs(monkeypatch)
    ctx = _Ctx(_Game(used=4, limit=4, items={}))
    ctx.p.request = lambda op, **kw: {'results': {}}
    out = actions_fleets._list_starbase_options(ctx)
    assert out['starbase_capacity'] == {'used': 4.0, 'limit': 4.0, 'queued_from_outpost': 0, 'free': 0.0}
