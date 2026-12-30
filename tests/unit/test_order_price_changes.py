"""Minister 2286.06: trade income fell by 49 a month with unchanged monthly orders; the recorder kept only the latest price,
so nothing showed which order's price had moved. Each order now keeps its last quote from an earlier month."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))
sys.path.insert(0, str(ROOT / 'tests' / 'unit'))
sys.path.insert(0, str(ROOT / '.claude' / 'skills' / 'stellaris-minister' / 'scripts'))

from stellaris_mcp import actions_alerts, actions_market  # noqa: E402

import test_monthly_trades_net as mt  # noqa: E402
import tick_lib  # noqa: E402


class _At:
    """The shared fixture snapshot on another date."""
    def __init__(self, date):
        self._s, self.date = mt._Snap(), date

    def __getattr__(self, k):
        return getattr(self._s, k)


def _quote_on(monkeypatch, date, unit):
    monkeypatch.setattr(actions_market, '_market_trade', lambda ctx, r, n, side, dry_run: {'ok': True, 'trade_per_unit': unit})
    actions_alerts.trade_order_prices(object(), _At(date))


def _setup(tmp_path, monkeypatch):
    p = tmp_path / 'trade_order_prices.json'
    monkeypatch.setattr(actions_alerts, 'TRADE_ORDER_PRICES', p)
    return p, actions_market._monthly_trades(mt._Snap())[0]


def test_a_price_move_is_reported_per_order_against_last_month(tmp_path, monkeypatch):
    _, orders = _setup(tmp_path, monkeypatch)
    _quote_on(monkeypatch, '2207.06.02', 2.0)
    assert actions_market.order_price_changes(orders)['orders'] == []   # nothing to compare with yet
    _quote_on(monkeypatch, '2207.07.02', 2.5)
    _quote_on(monkeypatch, '2207.07.20', 3.0)   # a second look in the same month still compares with June
    out = actions_market.order_price_changes(orders)
    assert {r['id'] for r in out['orders']} == {o['id'] for o in orders} and out['no_earlier_price'] == []
    for r in out['orders']:
        assert (r['unit_prev'], r['prev_date'], r['unit_now']) == (2.0, '2207.06.02', 3.0)
        assert r['trade_per_month_change'] == round(r['amount'] * (-1 if r['side'] == 'buy' else 1), 1)
    assert out['total_trade_per_month_change'] == round(sum(r['trade_per_month_change'] for r in out['orders']), 1)
    line = [x for x in tick_lib._economy({'summary': {}, 'growth': {}, 'trades': {'price_changes': out}}) if 'ORDER PRICES' in x]
    assert len(line) == 1 and '2.0 on 2207.06.02 -> 3.0' in line[0]


def test_january_compares_with_december_and_a_later_date_is_no_previous_price():
    old = {'unit_last': 4.0, 'last_date': '2207.12.30'}   # a record without month_unit: the latest quote stands in
    assert actions_alerts._month_prices(old, 5.0, '2208.01.02') == {'month_unit': 5.0, 'month_date': '2208.01.02',
                                                                   'unit_prev': 4.0, 'prev_date': '2207.12.30'}
    assert actions_alerts._month_prices(old, 5.0, '2207.11.01') == {'month_unit': 5.0, 'month_date': '2207.11.01'}


def test_a_mid_month_look_does_not_shorten_the_comparison(tmp_path, monkeypatch):
    """Minister 2286.08.03: a popup pause on 07.20 made the August line cover two weeks instead of the month."""
    _, orders = _setup(tmp_path, monkeypatch)
    for date, unit in (('2207.07.02', 2.0), ('2207.07.20', 2.9), ('2207.08.03', 3.0)):
        _quote_on(monkeypatch, date, unit)
    out = actions_market.order_price_changes(orders)['orders']
    assert out and all((r['unit_prev'], r['prev_date'], r['unit_now']) == (2.0, '2207.07.02', 3.0) for r in out)


def test_an_order_changed_to_another_resource_starts_over(tmp_path, monkeypatch):
    p, orders = _setup(tmp_path, monkeypatch)
    _quote_on(monkeypatch, '2207.06.02', 2.0)
    rec = json.loads(p.read_text(encoding='utf-8'))
    oid = str(orders[0]['id'])
    rec[oid]['what'] = 'buy something_else'
    p.write_text(json.dumps(rec), encoding='utf-8')
    _quote_on(monkeypatch, '2207.07.02', 3.0)
    out = actions_market.order_price_changes(orders)
    assert out['no_earlier_price'] == [orders[0]['id']]
    assert json.loads(p.read_text(encoding='utf-8'))[oid]['unit'] == 3.0


def test_tick_stays_quiet_when_no_price_moved():
    pc = {'orders': [], 'total_trade_per_month_change': 0, 'no_earlier_price': [1]}
    assert not [x for x in tick_lib._economy({'summary': {}, 'growth': {}, 'trades': {'price_changes': pc}}) if 'ORDER PRICES' in x]
