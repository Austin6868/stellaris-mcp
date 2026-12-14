"""Campaign 9, 2213.12 - 2214.03: `outpost append` named influence only in its payment note, 275 alloys then went into
starbase_build without a word, and the game dropped the queued outpost for alloys when its turn came."""
from stellaris_mcp import actions_alerts as A
from stellaris_mcp import actions_core, actions_expansion


class Snap:
    date = '2213.12.01'

    def __init__(self, order=None):
        self._order = order

    def player_country_id(self):
        return 0

    def country(self, _cid):
        return '0', {'fleets_manager': {'owned_fleets': [{'fleet': '2'}]}}

    def _section(self, name):
        return {'2': {'ship_class': 'shipclass_constructor', 'order': self._order}} if name == 'fleet' else {}


def _setup(monkeypatch, tmp_path, stock):
    monkeypatch.setattr(A, 'CIV_ORDERS', tmp_path / 'civilian_orders.json')
    monkeypatch.setattr(A, '_EXPANSION_BASE', [75.0])
    monkeypatch.setattr(A, '_OUTPOST_ALLOYS', [100.0])
    monkeypatch.setattr(A.actions_economy, 'economy_state',
                        lambda s: {'stock': dict(stock), 'net': {'influence': 3.9, 'alloys': 29.0}, 'monthly_trades_effect': {}})


QUEUED = {'build_orbital_station_order': {'deposit_holder': {'type': '0', 'id': '316'}, 'order_id': '7',
                                          'class': 'shipclass_starbase'}}


def test_appended_outpost_payment_names_alloys(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, {'influence': 90.0, 'alloys': 25.0})
    out = actions_expansion._queued_outpost_payment(Snap())
    assert out['payment']['this_outpost_cost'] == {'influence': 75.0, 'alloys': 100.0}
    assert out['payment']['stock'] == {'influence': 90.0, 'alloys': 25.0}
    w = out['queue_payment_warning']
    assert 'alloys 100 needed, stock 25' in w and 'influence' not in w.split('holds:')[1].split('. An order')[0]


def test_appended_outpost_payment_uses_the_last_paid_price_and_the_whole_queue(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, {'influence': 160.0, 'alloys': 150.0})
    (tmp_path / 'civilian_orders.json').write_text(
        '{"_date": "2213.11.01", "_price": {"shipclass_starbase": {"influence": 75.0, "alloys": 90.0}}}', encoding='utf-8')
    out = actions_expansion._queued_outpost_payment(Snap(QUEUED))  # one outpost queued already + this one
    assert out['payment']['this_outpost_cost'] == {'influence': 75.0, 'alloys': 90.0}
    assert out['payment']['queue_total_cost'] == {'influence': 150.0, 'alloys': 180.0}
    assert 'alloys 180 needed, stock 150' in out['queue_payment_warning']
    assert 'influence 150 needed' not in out['queue_payment_warning']


def test_no_warning_when_the_stock_covers_it(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, {'influence': 90.0, 'alloys': 300.0})
    assert 'queue_payment_warning' not in actions_expansion._queued_outpost_payment(Snap())


def test_a_spend_that_starves_a_queued_order_is_reported_with_the_action(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, {'influence': 90.0, 'alloys': 25.0})
    before, after = {'stockpile': {'alloys': 300.0, 'influence': 90.0}}, {'stockpile': {'alloys': 25.0, 'influence': 90.0}}
    w = actions_core._queued_orders_starved(before, after, Snap(QUEUED))
    assert len(w) == 1 and w[0].startswith('this action spent alloys') and 'stock 25' in w[0] and 'outpost' in w[0]
    assert actions_core._queued_orders_starved(before, before, Snap(QUEUED)) == [], 'nothing spent = no warning'
    assert actions_core._queued_orders_starved(before, after, Snap()) == [], 'nothing queued = no warning'
