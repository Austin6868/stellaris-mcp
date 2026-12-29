"""Campaign 11, 2271.05 -> 2273.07: Maaz was queued on construction ship 2091 behind a habitat when ship 1636 was sent there
too, on the belief that the queued copy would lapse. It did not: 2091 started it and was charged for it. The outpost order
answered ok with no word about the other ship. A real order for such a system is now refused and names the other ship."""
import pytest

from stellaris_mcp import actions_alerts as A
from stellaris_mcp import actions_expansion as E

from test_outpost_distance_price import Snap, order
from test_outpost_replace_drops import ctx_for


@pytest.fixture(autouse=True)
def _files(monkeypatch, tmp_path):
    monkeypatch.setattr(A, 'CIV_ORDERS', tmp_path / 'civilian_orders.json')


def two_ships(**kw):
    """Fleet 2 holds the orders in kw, fleet 7 is a second, idle construction ship of ours."""
    s = Snap(**kw)
    s._data['fleet']['7'] = {'ship_class': 'shipclass_constructor', 'name': {'key': 'D'}}
    s.country = lambda _cid: ('0', {'fleets_manager': {'owned_fleets': [{'fleet': '2'}, {'fleet': '7'}]}})
    return s


def test_rows_name_the_other_ship_current_first():
    s = two_ships(current=order(3, 1), queued=[order(4, 2), order(3, 5)])
    assert [(r['fleet_id'], r['state'], r['order_id']) for r in E.other_outpost_orders(s, 7, 3)] == [
        ('2', 'under way', '1'), ('2', 'queued', '5')]
    assert E.other_outpost_orders(s, '2', '3') == []  # its own order is not a duplicate of another ship's
    assert E.other_outpost_orders(s, '7', '5') == []


def test_a_mining_station_in_the_system_is_not_a_duplicate():
    s = two_ships(queued=[dict(order(3, 2), **{'class': 'shipclass_mining_station'})])
    assert E.other_outpost_orders(s, '7', '3') == []


@pytest.mark.parametrize('append', [False, True])
def test_a_real_order_is_refused_and_nothing_is_sent(append):
    calls = []
    out = E._outpost(ctx_for(two_ships(queued=[order(3, 2)]), calls), '7', '3', append=append)
    assert out['ok'] is False and out['refused_by_tool'] and calls == []
    assert out['duplicate_of'][0]['fleet_id'] == '2' and 'fleet 2' in out['output'] and 'does not lapse' in out['output']
    assert 'allow_duplicate' in out['hint']


def test_a_dry_run_and_allow_duplicate_go_through_with_a_warning():
    for kw in ({'dry_run': True}, {'allow_duplicate': True}):
        calls = []
        out = E._outpost(ctx_for(two_ships(queued=[order(3, 2)]), calls), '7', '3', **kw)
        assert out['ok'] and calls == [('build_outpost', 7, 3, bool(kw.get('dry_run')))]
        assert out['duplicate_of'] and 'does not lapse' in out['warning']


def test_another_system_needs_nothing():
    calls = []
    out = E._outpost(ctx_for(two_ships(queued=[order(3, 2)]), calls), '7', '4')
    assert out['ok'] and 'duplicate_of' not in out and 'warning' not in out and len(calls) == 1
