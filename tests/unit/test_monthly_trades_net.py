"""Monthly market orders are not in budget.balance (minister, campaign 9 2207.08: energy printed +47.9 while the stock fell
16 a month, 'LOW RUNWAY: none' was wrong). The summary carries them and a net; an order the game skipped is listed."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'mcp_server'))

from stellaris_mcp import actions_alerts, actions_market, gamestate  # noqa: E402


def _order(i, kind, res, amount, country=0):
    return {'trade_data': {'trade_type': kind, 'resource': res, 'country': country}, 'amount': amount, 'price': 0, 'id': i}


# The 2207.07.01 autosave: six orders, the consumer-goods buy (id 6) did not run.
ORDERS = [_order(0, 'market_sell', 'energy', 64), _order(1, 'market_buy', 'minerals', 30), _order(3, 'market_sell', 'food', 50),
          _order(4, 'market_buy', 'alloys', 5), _order(5, 'market_buy', 'alloys', 5), _order(6, 'market_buy', 'consumer_goods', 5),
          _order(7, 'market_buy', 'food', 99, country=3)]
DONE = {'energy': '-64', 'minerals': '30', 'food': '-50', 'trade': '-28', 'alloys': '10'}
BUDGET = {'balance': {'jobs': {'energy': '47.9', 'trade': '27.17'}, 'ships': {'energy': '-0.4'}},
          'income': {'jobs': {'energy': '60', 'trade': '27.17'}}, 'expenses': {'ships': {'energy': '12.5'}},
          'trade_balance': {'monthly_trades': DONE}, 'trade_expenses': {'monthly_trades': {'energy': 64, 'food': 50, 'trade': 100}}}


def test_effect_keeps_only_resources_with_a_standing_order():
    assert gamestate.monthly_trade_effect(BUDGET, ORDERS, '0') == {'energy': -64.0, 'minerals': 30.0, 'food': -50.0, 'trade': -28.0,
                                                                  'alloys': 10.0}
    left = [o for o in ORDERS if o['trade_data']['resource'] != 'minerals']
    assert 'minerals' not in gamestate.monthly_trade_effect(BUDGET, left, '0')
    # no order of ours left (country 3's order is not ours): nothing, not even the trade value row
    assert gamestate.monthly_trade_effect(BUDGET, ORDERS[-1:], '0') == {}
    assert gamestate.monthly_trade_effect({}, None, '0') == {}


class _Snap:
    date = '2207.07.01'

    def player_country_id(self):
        return '0'

    def country(self, cid=None):
        return '0', {'budget': {'current_month': BUDGET, 'last_month': BUDGET},
                     'modules': {'standard_economy_module': {'resources': {'trade': '104.07', 'energy': '255.3'}}}}

    def _section(self, key):
        return {'monthly_trades': ORDERS, 'next_monthly_trade_item_id': 8} if key == 'market' else {}


def test_skipped_order_is_listed_with_the_numbers(monkeypatch):
    monkeypatch.setattr(actions_alerts, 'new_trade_order_ids', lambda s: set())
    rows = actions_market.unfilled_monthly_trades(_Snap())
    assert [r['resource'] for r in rows] == ['consumer_goods']
    r = rows[0]
    assert r['ids'] == [6] and r['orders_standing'] == 6 and r['executed_buys_cost_trade'] == 100
    assert abs(r['trade_at_tick_start_est'] - 104.9) < 0.05  # 104.07 stock - 27.17 income + 28 trades' net
    assert 'does not cover every buy' in r['text']


def test_new_order_is_not_called_unfilled(monkeypatch):
    monkeypatch.setattr(actions_alerts, 'new_trade_order_ids', lambda s: {'6'})
    assert actions_market.unfilled_monthly_trades(_Snap()) == []


def test_tick_and_watchlist_use_the_net():
    root = Path(__file__).resolve().parents[2]
    econsum = (root / '.claude' / 'skills' / 'stellaris-minister' / 'scripts' / 'tick_lib.py').read_text(encoding='utf-8')
    assert "e.get('monthly_net')" in econsum and 'list_monthly_trades' in econsum
    assert "e.get('monthly_net')" in (root / 'mcp_server' / 'stellaris_mcp' / 'watchlist.py').read_text(encoding='utf-8')
    assert "'monthly_net'" in (root / 'mcp_server' / 'stellaris_mcp' / 'gamestate.py').read_text(encoding='utf-8')
