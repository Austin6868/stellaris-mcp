"""Campaign 9, 2254: check_outpost quoted 60 influence for every system, the price of the last outpost paid (next to our
border), but one three jumps out was charged 180. The game charges per hyperlane jump from our nearest system
(EXPANSION_COST_BASE for the first, EXPANSION_COST_DISTANCE for each further one), times the country's cost modifier."""
import json
from types import SimpleNamespace

import pytest

from stellaris_mcp import actions_alerts as A
from stellaris_mcp import actions_expansion, actions_fleets, gamestate


class Snap(gamestate.Snapshot):
    """Systems 1-2-3-4-5 in a line, only 1 is ours; star of system n = planet 10n."""
    date = '2254.10.01'

    def __init__(self, current=None, queued=(), owned=('1',), influence=200.0):  # no super().__init__: nothing is read from disk
        self._owned, self._influence = set(owned), influence
        order = [{'build_orbital_station_order': o} for o in queued]
        fleet = {'ship_class': 'shipclass_constructor', 'name': {'key': 'C'}, 'order': order}
        if current:
            fleet['current_order'] = {'build_orbital_station_order': current}
        self._data = {
            'galactic_object': {str(n): {'name': {'key': f'S{n}'}, 'planet': [str(10 * n)],
                                         'hyperlane': [{'to': str(m)} for m in (n - 1, n + 1) if 1 <= m <= 5]} for n in range(1, 6)},
            'planets': {'planet': {str(10 * n): {'coordinate': {'origin': str(n)}, 'surveyed_by': '0'} for n in range(1, 6)}},
            'fleet': {'2': fleet}}

    def _section(self, name):
        return self._data.get(name, {})

    def player_country_id(self):
        return '0'

    def country(self, _cid):
        return '0', {'fleets_manager': {'owned_fleets': [{'fleet': '2'}]}}

    def owned_system_ids(self):
        return set(self._owned)

    def fallen_empire_border(self, _sid):
        return []

    def fallen_empire_text(self, _sid):
        return ''

    def empire_summary(self, _pid):
        return {'stockpile': {'alloys': 500.0, 'influence': self._influence}}


def order(system, oid, **kw):
    return {'deposit_holder': {'type': '0', 'id': str(10 * system)}, 'order_id': str(oid), 'class': 'shipclass_starbase', **kw}


@pytest.fixture(autouse=True)
def _files(monkeypatch, tmp_path):
    monkeypatch.setattr(A, 'CIV_ORDERS', tmp_path / 'civilian_orders.json')
    monkeypatch.setattr(A, '_EXPANSION_BASE', [75.0])
    monkeypatch.setattr(A, '_EXPANSION_DISTANCE', [75.0])
    monkeypatch.setattr(A, '_OUTPOST_ALLOYS', [100.0])
    monkeypatch.setattr(A.actions_economy, 'economy_state', lambda s: {
        'stock': {'influence': s._influence, 'alloys': 500.0}, 'net': {'influence': 4.0, 'alloys': 29.0}, 'monthly_trades_effect': {}})


def remember(**extra):
    A.CIV_ORDERS.write_text(json.dumps({'_date': '2254.07.01', '_price': {
        'shipclass_starbase': {'influence': 60.0, 'alloys': 90.0}}, **extra}), encoding='utf-8')


def influence(s, system):
    return A.outpost_price(s, str(system))[0]['influence']


def test_the_price_grows_with_the_jumps_and_the_alloys_do_not():
    remember()
    s = Snap()
    assert [influence(s, n) for n in (2, 3, 4)] == [60.0, 120.0, 180.0]
    price, source = A.outpost_price(s, '4')
    assert price['alloys'] == 90.0 and '3 jumps' in source and 'estimate' in source


def test_base_values_grow_too_when_nothing_was_paid_yet():
    assert [influence(Snap(), n) for n in (2, 4)] == [75.0, 225.0]


def test_a_distant_order_that_was_paid_gives_the_price_per_jump():
    s = Snap(current=order(4, 1, resources={'influence': '180', 'alloys': '90'}))
    assert influence(s, 2) == 60.0 and influence(s, 3) == 120.0
    A.dropped_civilian_orders(s)  # remembers the price with its distance
    later = Snap(owned=('1', '2', '3', '4'))
    assert influence(later, 5) == 60.0


def test_the_distance_of_a_paid_order_is_the_one_it_was_paid_at():
    paid = order(4, 1, resources={'influence': '180', 'alloys': '90'})
    A.dropped_civilian_orders(Snap(current=paid))
    grown = Snap(current=paid, owned=('1', '2', '3'))  # the border moved while the ship was on its way
    grown.date = '2254.11.01'
    A.dropped_civilian_orders(grown)
    assert influence(grown, 5) == 120.0


def test_an_old_remembered_price_above_the_base_is_not_taken_for_a_border_price():
    A.CIV_ORDERS.write_text(json.dumps({'_date': '2254.07.01', '_price': {
        'shipclass_starbase': {'influence': 180.0, 'alloys': 90.0}}}), encoding='utf-8')
    price, _ = A.outpost_price(Snap(), '2')
    assert price == {'influence': 75.0, 'alloys': 90.0}


def test_check_outpost_quotes_the_distance_and_warns_when_the_stock_is_short():
    remember()
    s = Snap(influence=150.0)
    pipe = SimpleNamespace(build_outpost=lambda *a, **k: {'game_ok': True, 'output': 'ok'})
    ctx = SimpleNamespace(snapshot=lambda *a: s, pipe=lambda: pipe)
    for fleet in (None, '2'):
        s.fleets_of = lambda *a, **k: [{'fleet_id': '2', 'class': 'shipclass_constructor'}]
        out = actions_expansion._check_outpost(ctx, fleet, '4')
        assert out['cost']['price'] == {'influence': 180.0, 'alloys': 90.0} and out['cost']['jumps'] == 3
        assert any('influence 180' in w and '150' in w for w in out['warnings'])
    out = actions_expansion._check_outpost(ctx, None, '3')
    assert out['cost']['price']['influence'] == 120.0 and not any('influence' in w for w in out['warnings'])


def test_an_appended_outpost_is_priced_for_its_own_target():
    remember()
    out = actions_expansion._queued_outpost_payment(Snap(influence=150.0), '2', '4')
    assert out['payment']['this_outpost_cost'] == {'influence': 180.0, 'alloys': 90.0}
    assert 'influence 180 needed, stock 150' in out['queue_payment_warning']


def test_a_queue_that_walks_outward_is_one_jump_per_order():
    """One ship builds its queue in order, so the border has moved by the time a later order is paid."""
    remember()
    s = Snap(queued=[order(3, 8), order(2, 7)])  # the save does not keep them in order
    qb = A.queued_build_costs(s)
    assert qb['cost'] == {'influence': 120.0, 'alloys': 180.0}
    assert [(o['system_id'], o['jumps']) for o in qb['outposts']] == [('2', 1), ('3', 1)]
    pay = actions_expansion._queued_outpost_payment(s, '2', '4')['payment']
    assert pay['this_outpost_cost']['influence'] == 60.0 and pay['queue_total_cost']['influence'] == 180.0
    far = A.queued_build_costs(Snap(queued=[order(4, 7)]))
    assert far['cost']['influence'] == 180.0 and 'shipclass_starbase' in far['estimated']


def test_target_lists_and_fleet_orders_carry_the_price():
    remember()
    rows = {t['system_id']: t for t in Snap().outpost_targets(3)}
    assert [rows[n]['influence_estimate'] for n in '234'] == [60.0, 120.0, 180.0]
    s = Snap(queued=[order(4, 7)])
    row = {'fleet_id': '2', 'queued_orders': [{'class': 'shipclass_starbase', 'planet_id': 40}]}
    out = actions_fleets._outpost_facts(s, [row])
    assert out['outpost_price']['resources']['influence'] == 60.0
    assert row['queued_orders'][0]['price'] == {'influence': 180.0, 'alloys': 90.0} and row['queued_orders'][0]['jumps'] == 3


def test_a_queued_outpost_in_a_system_that_is_already_ours_is_stale_and_not_counted():
    """Campaign 9, 2254.11: a constructor still had an outpost queued for a system we had taken; its price was counted."""
    remember()
    s = Snap(queued=[order(1, 1), order(2, 2)])
    qb = A.queued_build_costs(s)
    assert [(d['order_id'], d['reason']) for d in qb['stale']] == [('1', 'already_ours')]
    assert qb['cost']['influence'] == 60.0 and [o['system_id'] for o in qb['outposts']] == ['2']
    assert 'already ours' in A.stale_build_orders(s)[0]['text']
