"""A resource bought and sold in the same month: each side is compared on its own (minister 2279.10: the food buy did not run,
the sell did, and the netted row hid which of the two was missing)."""
import copy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))
sys.path.insert(0, str(ROOT / '.claude' / 'skills' / 'stellaris-minister' / 'scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_monthly_trades_net as mt  # noqa: E402
import tick_lib  # noqa: E402

from stellaris_mcp import actions_alerts, actions_market  # noqa: E402

ORDERS = [mt._order(0, 'market_buy', 'food', 200), mt._order(1, 'market_sell', 'food', 280), mt._order(2, 'market_buy', 'energy', 60)]


def _month(buys, sells):
    net = {r: buys.get(r, 0) - sells.get(r, 0) for r in {*buys, *sells}}
    return {**copy.deepcopy(mt.BUDGET), 'trade_income': {'monthly_trades': buys}, 'trade_expenses': {'monthly_trades': sells},
            'trade_balance': {'monthly_trades': net}}


FULL = _month({'food': 200, 'energy': 60}, {'food': 280, 'trade': 300})
NO_BUY = _month({'energy': 60}, {'food': 280, 'trade': 100})
NO_SELL = _month({'food': 200, 'energy': 60}, {'trade': 300})


def _snap(last, this, gross=True):
    class S(mt._Snap):
        def country(self, cid=None):
            i, c = super().country(cid)
            months = [copy.deepcopy(m) for m in (last, this)]
            if not gross:
                for m in months:
                    del m['trade_income']
            return i, {**c, 'budget': {'last_month': months[0], 'current_month': months[1]}}

        def _section(self, key):
            return {'monthly_trades': ORDERS, 'next_monthly_trade_item_id': 3} if key == 'market' else {}
    return S()


def _rows(last, this, gross=True):
    return {(f['resource'], f['side']): f for f in actions_market.monthly_trade_fills(_snap(last, this, gross))}


def test_both_sides_ran():
    for gross in (True, False):
        rows = _rows(FULL, FULL, gross)
        assert set(rows) == {('food', 'buy'), ('food', 'sell'), ('energy', 'buy')}
        assert [(f['ordered'], f['last_month'], f['this_month']) for f in rows.values()] == [
            (200, 200, 200), (-280, -280, -280), (60, 60, 60)]
        assert all(f['filled_last_month'] for f in rows.values())


def test_only_the_skipped_side_is_short():
    for gross in (True, False):
        rows = _rows(FULL, NO_BUY, gross)
        assert rows['food', 'buy']['this_month'] == 0 and rows['food', 'sell']['this_month'] == -280
        rows = _rows(NO_SELL, FULL, gross)
        assert not rows['food', 'sell']['filled_last_month'] and rows['food', 'sell']['last_month'] == 0
        assert rows['food', 'buy']['filled_last_month']


def test_skipped_side_reaches_the_order_lists(monkeypatch):
    monkeypatch.setattr(actions_alerts, 'new_trade_order_ids', lambda s, **k: set())
    monkeypatch.setattr(actions_market, 'UNEXPLAINED_SKIPS', Path('does_not_exist') / 'x.jsonl')
    assert [(r['ids'], r['ordered']) for r in actions_market.unfilled_monthly_trades(_snap(FULL, NO_BUY))] == [([0], 200)]
    assert [(r['ids'], r['ordered']) for r in actions_market.skipped_last_month_trades(_snap(NO_SELL, FULL))] == [([1], -280)]


def test_both_sides_skipped_are_two_tick_alerts():
    rows = [{'resource': 'food', 'ordered': 200, 'text': 'b'}, {'resource': 'food', 'ordered': -280, 'text': 's'}]
    keys = {a['key'] for a in tick_lib.alerts({'trades': {'unfilled': rows, 'skipped_last_month': rows}})}
    assert {'order_unfilled:food', 'order_unfilled:food:sell', 'order_skipped_last_month:food',
            'order_skipped_last_month:food:sell'} <= keys
