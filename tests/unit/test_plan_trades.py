"""economy_plan must not sell more per month than the structural surplus (minister 2432.08: a food sell of 353/month planned
against +83 net emptied the stock)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'mcp_server'))

from stellaris_mcp import actions_economy as E  # noqa: E402


def test_monthly_sells_never_exceed_structural_surplus():
    st = {'net': {'food': 83.0, 'energy': -400.0, 'trade': 0.0}, 'stock': {'food': 11700.0, 'energy': 100.0, 'trade': 0.0},
          'expenses': {}}
    quotes = {'food': {'buy': 1.5, 'sell': 1.0}, 'energy': {'buy': 1.2, 'sell': 0.8}}
    plan = E.plan_trades(st, quotes, months_target=12, floors={})
    for r, amt in plan['sell'].items():
        assert amt <= max(0.0, st['net'].get(r, 0.0)) + 1e-6, (r, amt)
