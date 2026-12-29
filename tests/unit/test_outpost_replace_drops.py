"""Campaign 10, 2203.05.15 (seen once): an outpost order without append took the construction ship's other build orders
away with ok and no message. Fleet 2 kept its in-progress Proxima Centauri and lost the queued Alpha Centauri B; fleet 383 lost
a current order that was paid but not started (refunded) and its queue. The tool now lists what would go and refuses the
order unless append or replace_queue says how to handle the queue."""
from types import SimpleNamespace

import pytest

from stellaris_mcp import actions_alerts as A
from stellaris_mcp import actions_expansion as E

from test_outpost_distance_price import Snap, order


@pytest.fixture(autouse=True)
def _files(monkeypatch, tmp_path):
    monkeypatch.setattr(A, 'CIV_ORDERS', tmp_path / 'civilian_orders.json')


def ctx_for(s, calls):
    def build_outpost(fid, sid, dry_run=False):
        calls.append(('build_outpost', fid, sid, dry_run))
        return {'game_ok': True, 'output': 'ok'}

    def request(op, **kw):
        calls.append((op, kw))
        return {'game_ok': True, 'output': 'ok'}

    pipe = SimpleNamespace(build_outpost=build_outpost, request=request)
    return SimpleNamespace(snapshot=lambda *a: s, pipe=lambda: pipe)


def test_the_running_build_stays_and_the_queue_is_listed():
    s = Snap(current=order(2, 1, in_progress='yes'), queued=[order(3, 2)])
    rows = E.orders_a_replace_drops(s, '2')
    assert [(r['state'], r['planet_id'], r['system_id'], r['build']) for r in rows] == [('queued', '30', '3', 'starbase')]


def test_a_current_order_not_started_is_listed_first():
    rows = E.orders_a_replace_drops(Snap(current=order(2, 5), queued=[order(3, 6)]), '2')
    assert [r['state'] for r in rows] == ['current, not started', 'queued']
    assert E.orders_a_replace_drops(Snap(current=order(2, 5)), '99') == []


def test_an_order_that_would_drop_the_queue_is_refused():
    calls = []
    out = E._outpost(ctx_for(Snap(current=order(2, 1, in_progress='yes'), queued=[order(3, 2)]), calls), '2', '4')
    assert out['ok'] is False and out['refused_by_tool'] and calls == []
    assert out['would_drop'][0]['planet_id'] == '30' and 'append' in out['hint'] and 'replace_queue' in out['hint']
    assert 'no message' in out['output']


def test_a_dry_run_warns_and_asks_the_game():
    calls = []
    out = E._outpost(ctx_for(Snap(queued=[order(3, 2)]), calls), '2', '4', dry_run=True)
    assert out['ok'] and calls == [('build_outpost', 2, 4, True)]
    assert out['would_drop'] and 'would drop' in out['warning']


def test_append_and_replace_queue_go_through():
    calls = []
    out = E._outpost(ctx_for(Snap(queued=[order(3, 2)]), calls), '2', '4', append=True)
    assert out['ok'] and 'would_drop' not in out and 'dropped' not in out and calls[0][0] == 'fleet_target_order'
    calls.clear()
    out = E._outpost(ctx_for(Snap(queued=[order(3, 2)]), calls), '2', '4', replace_queue=True)
    assert out['ok'] and out['dropped'][0]['planet_id'] == '30' and 'replaced 1 build order' in out['warning']
    assert calls == [('build_outpost', 2, 4, False)]


def test_an_empty_queue_needs_nothing():
    calls = []
    out = E._outpost(ctx_for(Snap(current=order(2, 1, in_progress='yes')), calls), '2', '4')
    assert out['ok'] and 'warning' not in out and calls == [('build_outpost', 2, 4, False)]
