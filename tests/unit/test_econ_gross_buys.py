"""Economy score estimate (minister 2274.05): the game counts monthly market buys gross. Buying 60 and selling 80 energy in
one month nets to -20 in budget.trade_balance; reading that dropped the buy and put the estimate 60 under the saved score."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import actions_planets  # noqa: E402

INCOME = {'jobs': {'energy': '100'}}
BALANCE = {'monthly_trades': {'energy': '-20', 'trade': '-10', 'consumer_goods': '48'}}


def _parts(month):
    return actions_planets._econ_power_parts({'economy_power': '256', 'budget': {'current_month': month, 'last_month': month}})


def test_buy_counts_even_when_the_same_resource_is_sold():
    r = _parts({'income': INCOME, 'trade_balance': BALANCE,
                'trade_income': {'monthly_trades': {'energy': '60', 'trade': '286', 'consumer_goods': '48'}},
                'trade_expenses': {'monthly_trades': {'energy': '80', 'trade': '296'}}})
    assert r['market_buys'] == {'energy': 60.0, 'consumer_goods': 48.0}      # trade value itself never scores
    assert r['market_buy_points'] == 156.0 and r['computed_last_month'] == 256.0 and r['saved_minus_last_month'] == 0.0


def test_only_sells_means_no_buys():
    r = _parts({'income': INCOME, 'trade_income': {'monthly_trades': {'trade': '80'}},
                'trade_balance': {'monthly_trades': {'energy': '-80', 'trade': '80'}}})
    assert r['market_buys'] == {} and r['computed'] == 100.0


def test_falls_back_to_the_balance_without_trade_income():
    assert _parts({'income': INCOME, 'trade_balance': BALANCE})['market_buys'] == {'consumer_goods': 48.0}
