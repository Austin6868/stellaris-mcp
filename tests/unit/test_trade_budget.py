"""Minister trade-budget gaps (2462-2466): buys_cost_est must follow an edit, an unpriced buy must never give short:false,
a new order must be explained, and the market lot sizes must not be guessed."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))
sys.path.insert(0, str(ROOT / 'tests' / 'unit'))

from stellaris_mcp import actions_alerts, actions_market  # noqa: E402

import test_monthly_trades_net as mt  # noqa: E402


def _prices(tmp_path, monkeypatch, units, seen=None):
    p = tmp_path / 'trade_order_prices.json'
    p.write_text(json.dumps({k: {'date': '2207.07.01', 'unit': u, 'unit_last': u, 'last_date': '2207.07.01'}
                             for k, u in units.items()}), encoding='utf-8')
    monkeypatch.setattr(actions_alerts, 'TRADE_ORDER_PRICES', p)
    monkeypatch.setattr(actions_alerts, 'new_trade_order_ids', lambda s, **k: set())
    monkeypatch.setattr(actions_market, 'UNEXPLAINED_SKIPS', tmp_path / 'skips.jsonl')


ALL = {'1': 2.0, '4': 4.0, '5': 4.0, '6': 3.0}


def test_buys_cost_follows_an_amount_change(tmp_path, monkeypatch):
    _prices(tmp_path, monkeypatch, ALL)
    s = mt._Snap()
    before = actions_market.monthly_buy_budget(s)
    rows = actions_market._monthly_trades(s)[0]
    post = actions_market._post_change_orders(rows, 'update', 'minerals', 'buy', 10, 0, 1)   # minerals 30 -> 10
    after = actions_market.monthly_buy_budget(s, None, post)
    assert before['buys_cost_est'] - after['buys_cost_est'] == pytest.approx(40.0, abs=0.2)   # 20 x 2.0, factor 1.0
    gone = actions_market.monthly_buy_budget(s, None, actions_market._post_change_orders(rows, 'remove', 'minerals', 'buy', 0, 0, 1))
    assert gone['buys_cost_est'] < after['buys_cost_est']


def test_projected_net_uses_income_sells_and_buys(tmp_path, monkeypatch):
    _prices(tmp_path, monkeypatch, dict(ALL, **{'0': 1.0, '3': 2.0}))
    b = actions_market.monthly_buy_budget(mt._Snap())
    # structural trade 27.17 + sells (energy 64 x 1.0 + food 50 x 2.0 = 164) - buys 115
    assert b['sell_proceeds_est'] == 164.0
    assert b['projected_trade_net_month'] == pytest.approx(27.17 + 164.0 - b['buys_cost_est'], abs=0.2)
    assert 'trade_income_net_structural' in b


def test_unpriced_buy_is_quoted_from_the_market(tmp_path, monkeypatch):
    _prices(tmp_path, monkeypatch, {'1': 2.0, '4': 4.0, '5': 4.0})            # order 6 (CG 5) has no price
    calls = []

    def fake(ctx, r, n, side, dry_run):
        calls.append((r, side))
        return {'ok': True, 'trade_per_unit': 9.0}
    monkeypatch.setattr(actions_market, '_market_trade', fake)
    b = actions_market.monthly_buy_budget(mt._Snap(), object())
    assert b['unpriced_ids'] == [] and 6 in b['market_quoted_ids'] and ('consumer_goods', 'buy') in calls
    assert b['buys_cost_est'] == pytest.approx(60 + 20 + 20 + 45, abs=0.2) and b['short'] is True


def test_unpriced_buy_never_reports_short_false(tmp_path, monkeypatch):
    _prices(tmp_path, monkeypatch, {'1': 2.0, '4': 1.0, '5': 1.0})
    monkeypatch.setattr(actions_market, '_market_trade', lambda *a, **k: {'ok': False})
    b = actions_market.monthly_buy_budget(mt._Snap(), object())
    assert b['unpriced_ids'] == [6] and b['short'] is None
    assert 'order(s) 6 unpriced - budget incomplete' in b['note']
    b = actions_market.monthly_buy_budget(mt._Snap())                         # no ctx: same
    assert b['short'] is None


def test_new_order_pending_and_unfilled_reason(tmp_path, monkeypatch):
    _prices(tmp_path, monkeypatch, ALL)
    seen = tmp_path / 'seen.json'
    seen.write_text(json.dumps({'6': '2207.06.20'}), encoding='utf-8')
    monkeypatch.setattr(actions_alerts, 'TRADE_ORDERS_SEEN', seen)
    monkeypatch.setattr(actions_alerts, 'new_trade_order_ids', lambda s, **k: {'6'})
    rows = actions_market.new_orders_pending(mt._Snap())
    assert rows and rows[0]['ids'] == [6] and rows[0]['reason'] == 'new order, first run expected on 2207.07.01'
    assert actions_market.unfilled_monthly_trades(mt._Snap()) == []           # a new order must not stop war_loop
    monkeypatch.setattr(actions_alerts, 'new_trade_order_ids', lambda s, **k: set())
    r = actions_market.unfilled_monthly_trades(mt._Snap())[0]
    assert r['reason'].startswith('not executed in two months (cause unknown; the save shows no run)')


def test_next_first():
    assert actions_market.next_first('2464.05.08') == '2464.06.01'
    assert actions_market.next_first('2464.12.30') == '2465.01.01'


class _Pipe:
    def __init__(self, per_lot):
        self.per_lot = per_lot

    def market_trade(self, resource, lots, sell=False, dry_run=False):
        return {'game_ok': True, 'output': f'buy ok ({lots * self.per_lot} units) cost 10.0 trade ({0.1} per unit)'}


class _Ctx:
    def __init__(self, per_lot):
        self._p = _Pipe(per_lot)

    def pipe(self):
        return self._p


def test_market_lot_sizes():
    r = actions_market._market(_Ctx(50), 'consumer_goods', 2)
    assert r['units'] == 100 and r['units_per_lot'] == 50 and 'lot_size_warning' not in r
    assert 'lot_size_warning' in actions_market._market(_Ctx(100), 'consumer_goods', 2)   # table would be wrong
    assert 'unverified' in actions_market._market(_Ctx(10), 'exotic_gases', 3)['lot_size_note']
    doc = (ROOT / 'mcp_server' / 'stellaris_mcp' / 'actions_market.py').read_text(encoding='utf-8')
    assert 'consumer_goods 50' in doc and '矿物 / 食物 / 能量 / 消费品每手 100' not in doc
