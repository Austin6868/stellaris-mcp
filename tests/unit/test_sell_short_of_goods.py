"""A monthly sell that did not run for lack of goods was blamed on the trade value (minister 2286.10: 'sell 100 food' with ~91
food before the month's income and three times the trade value the buys needed)."""
import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'mcp_server'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_monthly_trades_net as mt  # noqa: E402

from stellaris_mcp import actions_alerts, actions_market  # noqa: E402


def _budget(sold):
    return {'income': {'jobs': {'food': '108.43', 'trade': '20'}}, 'expenses': {},
            'trade_income': {'monthly_trades': {'minerals': 30}},
            'trade_expenses': {'monthly_trades': {'trade': 425, **({'food': sold} if sold else {})}},
            'trade_balance': {'monthly_trades': {'minerals': 30, 'trade': -425, **({'food': -sold} if sold else {})}}}


def _snap(food, trade, sold=0):
    class S(mt._Snap):
        date = '2286.10.02'

        def country(self, cid=None):
            return '0', {'budget': {'last_month': _budget(100), 'current_month': _budget(sold)},
                         'modules': {'standard_economy_module': {'resources': {'food': food, 'trade': trade}}}}

        def _section(self, key):
            orders = [mt._order(5, 'market_sell', 'food', 100), mt._order(7, 'market_buy', 'minerals', 30)]
            return {'monthly_trades': copy.deepcopy(orders), 'next_monthly_trade_item_id': 8} if key == 'market' else {}
    return S()


@pytest.fixture
def log(monkeypatch, tmp_path):
    monkeypatch.setattr(actions_alerts, 'new_trade_order_ids', lambda s, **k: set())
    monkeypatch.setattr(actions_market, 'UNEXPLAINED_SKIPS', tmp_path / 'skips.jsonl')
    return tmp_path / 'skips.jsonl'


def _row(s):
    rows = actions_market.unfilled_monthly_trades(s)
    assert [r['ids'] for r in rows] == [[5]]
    return rows[0]


def test_short_stock_is_named_first(log):
    r = _row(_snap('199.25', '1092'))  # trade before the tick: 1092 - 20 + 425 = 1497
    assert r['stock_short'] is True and abs(r['stock_at_tick_start_est'] - 90.8) < 0.05
    assert 'Not enough food' in r['text'] and '~91 in stock' in r['text'] and 'rade value' not in r['text']
    assert not log.exists()  # explained: not logged as an unknown cause


def test_short_stock_wins_over_short_trade_value(log):
    assert 'Not enough food' in _row(_snap('199.25', '-100'))['text']


def test_trade_value_is_blamed_only_when_below_the_buys(log):
    r = _row(_snap('900', '-100'))  # -100 - 20 + 425 = 305 < 425
    assert r['stock_short'] is False and r['start_covered_buys'] is False and 'does not cover every buy' in r['text']
    assert not log.exists()


def test_neither_cause_is_unknown_and_logged(log):
    r = _row(_snap('900', '1092'))
    assert 'Neither known cause fits' in r['text'] and 'does not cover every buy' not in r['text']
    assert log.exists()


def test_partial_sell_adds_back_what_ran(log):
    r = _row(_snap('148.43', '1092', sold=40))  # 148.43 - 108.43 + 40 = 80
    assert r['this_month'] == -40 and abs(r['stock_at_tick_start_est'] - 80) < 0.05 and r['stock_short'] is True
