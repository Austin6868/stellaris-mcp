"""Minister 2284.02: tick estimated the monthly buys at prices recorded three years earlier, because only game_alerts wrote
trade_order_prices.json. Reading the monthly orders now quotes the market itself, once per snapshot date."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))
sys.path.insert(0, str(ROOT / 'tests' / 'unit'))

from stellaris_mcp import actions_alerts, actions_market  # noqa: E402

import test_monthly_trades_net as mt  # noqa: E402


def _setup(tmp_path, monkeypatch, quote):
    s = mt._Snap()
    orders = actions_market._monthly_trades(s)[0]
    p = tmp_path / 'trade_order_prices.json'
    p.write_text(json.dumps({str(o['id']): {'date': '2204.01.01', 'unit': 1.0, 'unit_last': 1.0, 'last_date': '2204.01.01'}
                             for o in orders}), encoding='utf-8')
    monkeypatch.setattr(actions_alerts, 'TRADE_ORDER_PRICES', p)
    monkeypatch.setattr(actions_alerts, 'TRADE_ORDERS_SEEN', tmp_path / 'seen.json')
    monkeypatch.setattr(actions_market, 'UNEXPLAINED_SKIPS', tmp_path / 'skips.jsonl')
    calls = []

    def fake(ctx, r, n, side, dry_run):
        assert dry_run is True
        calls.append((r, side))
        return quote
    monkeypatch.setattr(actions_market, '_market_trade', fake)
    return s, orders, p, calls


def test_listing_the_orders_refreshes_old_prices_once_per_date(tmp_path, monkeypatch):
    s, orders, p, calls = _setup(tmp_path, monkeypatch, {'ok': True, 'trade_per_unit': 9.0})
    b = actions_market._list_state(object(), s)['buy_budget']
    assert b['stale_price_ids'] == []
    buys = sum(o['amount'] for o in orders if o['side'] == 'buy')
    assert b['buys_cost_est'] >= round(9.0 * buys, 1)
    rec = json.loads(p.read_text(encoding='utf-8'))
    assert all(r['unit_last'] == 9.0 and r['last_date'] == s.date and r['unit'] == 1.0 for r in rec.values())
    assert sorted(calls) == sorted({(o['resource'], o['side']) for o in orders})   # one quote per resource + side
    calls.clear()
    actions_market._list_state(object(), s)
    assert calls == []


def test_a_refused_quote_keeps_the_old_price_marked_stale(tmp_path, monkeypatch):
    s, orders, p, _ = _setup(tmp_path, monkeypatch, {'ok': False})
    b = actions_market._list_state(object(), s)['buy_budget']
    assert sorted(b['stale_price_ids']) == sorted(o['id'] for o in orders if o['side'] == 'buy')
    assert all(r['unit_last'] == 1.0 for r in json.loads(p.read_text(encoding='utf-8')).values())
