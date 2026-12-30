"""A monthly buy removed mid-month: its cost is still in this month's spend, and was spread over the remaining orders as an
execution factor, so list_monthly_trades said "short" (minister 2284.06)."""
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_monthly_trades_net as mt  # noqa: E402

from stellaris_mcp import actions_alerts, actions_market  # noqa: E402

MINERALS, ALLOYS, FOOD = mt._order(1, 'market_buy', 'minerals', 30), mt._order(4, 'market_buy', 'alloys', 10), \
    mt._order(8, 'market_buy', 'food', 50)


def _snap(orders, buys, spent, sells=None):
    month = {**copy.deepcopy(mt.BUDGET), 'trade_income': {'monthly_trades': {**buys, 'trade': 28}},
             'trade_expenses': {'monthly_trades': {**(sells or {}), 'trade': spent}},
             'trade_balance': {'monthly_trades': {**buys, 'trade': 28 - spent}}}

    class S(mt._Snap):
        def country(self, cid=None):
            i, c = super().country(cid)
            return i, {**c, 'budget': {'last_month': month, 'current_month': month}}

        def _section(self, key):
            return {'monthly_trades': orders, 'next_monthly_trade_item_id': 9} if key == 'market' else {}
    return S()


def _setup(tmp_path, monkeypatch, priced=(1, 4, 8)):
    f = tmp_path / 'prices.json'
    f.write_text(json.dumps({str(i): {'date': mt._Snap.date, 'unit': 1.0, 'unit_last': 1.0, 'last_date': mt._Snap.date}
                             for i in priced}), encoding='utf-8')
    monkeypatch.setattr(actions_alerts, 'TRADE_ORDER_PRICES', f)
    monkeypatch.setattr(actions_alerts, 'TRADE_ORDER_AMOUNTS', tmp_path / 'amounts.json')
    monkeypatch.setattr(actions_alerts, 'new_trade_order_ids', lambda s, **k: set())


RAN = {'minerals': 30, 'alloys': 10, 'food': 50}


def test_removed_order_does_not_inflate_the_factor(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    b = actions_market.monthly_buy_budget(_snap([MINERALS, ALLOYS], RAN, 120))   # 120 / 40 = 3.0 before the fix: 120 > 104.07
    assert b['buy_factor'] == 1.0 and b['buys_cost_est'] == 40 and b['short'] is False
    assert 'include food beyond the standing orders' in b['note']


def test_one_of_two_orders_for_a_resource_removed(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    b = actions_market.monthly_buy_budget(_snap([MINERALS, ALLOYS], {'minerals': 80, 'alloys': 10}, 120))
    assert b['buy_factor'] == 1.0 and b['short'] is False


def test_real_factor_still_counts(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    b = actions_market.monthly_buy_budget(_snap([MINERALS, ALLOYS, FOOD], RAN, 180))
    assert b['buy_factor'] == 2.0 and b['short'] is True and 'beyond the standing' not in b['note']


def test_removed_order_is_no_floor_for_an_unpriced_one(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, priced=(1,))
    assert actions_market.monthly_buy_budget(_snap([MINERALS, ALLOYS], RAN, 120))['short'] is None
    assert actions_market.monthly_buy_budget(_snap([MINERALS, ALLOYS, FOOD], RAN, 120))['short'] is True


def test_skipped_sell_is_not_blamed_on_the_buys(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    rows = [{'ids': [2], 'resource': 'food', 'ordered': -50.0, 'last_month': 0.0, 'this_month': -50.0,
             'ordered_last_month': -50.0, 'ordered_this_month': -50.0}]
    monkeypatch.setattr(actions_market, 'monthly_trade_fills', lambda s: rows)
    text = actions_market.skipped_last_month_trades(mt._Snap())[0]['text']
    assert 'cause unknown' in text and 'cover every buy' not in text
