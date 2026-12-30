"""Tool gap the minister reported at 2370.05 (campaign 9): the monthly consumer-goods buy (order 39, 110/month) was
skipped and list_monthly_trades said "start value covered every buy, cause unknown". The check priced the buy at the
first price ever recorded for the order (3.45, from 2353) while the market stood at ~7: 110 x 7 = 770 > ~720 trade in
stock, so the known cause fitted. Budgets now use the latest recorded quote and the execution factor."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))
sys.path.insert(0, str(ROOT / 'tests' / 'unit'))

from stellaris_mcp import actions_alerts, actions_market  # noqa: E402

import test_monthly_trades_net as mt  # noqa: E402


def _rec(tmp_path, monkeypatch, recs):
    p = tmp_path / 'trade_order_prices.json'
    p.write_text(json.dumps(recs), encoding='utf-8')
    monkeypatch.setattr(actions_alerts, 'TRADE_ORDER_PRICES', p)
    monkeypatch.setattr(actions_alerts, 'new_trade_order_ids', lambda s, **k: set())
    monkeypatch.setattr(actions_market, 'UNEXPLAINED_SKIPS', tmp_path / 'skips.jsonl')
    return p


def test_order_unit_prefers_the_latest_quote():
    first_only = {'date': '2353.05.03', 'unit': 3.455}
    assert actions_market._order_unit(first_only, '2370.05.03') == (3.455, '2353.05.03', True)
    both = dict(first_only, unit_last=7.02, last_date='2370.05.01')
    assert actions_market._order_unit(both, '2370.05.03') == (7.02, '2370.05.01', False)
    old = dict(first_only, unit_last=7.02, last_date='2369.01.01')
    assert actions_market._order_unit(old, '2370.05.03')[2] is True          # older than PRICE_FRESH_DAYS
    assert actions_market._order_unit(None, '2370.05.03') == (None, None, True)


def test_skip_at_the_latest_price_is_the_known_cause(tmp_path, monkeypatch):
    # order 6 (buy 5 consumer goods) skipped; start ~104.9, other buys 100: first price 0.5 would say "covered"
    _rec(tmp_path, monkeypatch, {'6': {'date': '2200.01.01', 'unit': 0.5, 'unit_last': 3.0, 'last_date': '2207.07.01'}})
    r = actions_market.unfilled_monthly_trades(mt._Snap())[0]
    assert r['unit_price'] == 3.0 and r['price_stale'] is False and r['start_covered_buys'] is False
    assert 'does not cover every buy' in r['text'] and 'price of 2207.07.01' in r['text']
    assert not (tmp_path / 'skips.jsonl').exists()


def test_stale_price_never_logs_an_unexplained_skip(tmp_path, monkeypatch):
    _rec(tmp_path, monkeypatch, {'6': {'date': '2200.01.01', 'unit': 0.5}})   # first price only: stale
    r = actions_market.unfilled_monthly_trades(mt._Snap())[0]
    assert r['price_stale'] is True and r['start_covered_buys'] is None
    assert 'STALE' in r['text'] and 'stale' in r['text'] and 'does NOT fit' not in r['text']
    assert not (tmp_path / 'skips.jsonl').exists()


def test_execution_factor_scales_the_buys(tmp_path, monkeypatch):
    # executed buys 30 minerals + 10 alloys at 1.0 = 40, the game charged 100 -> factor 2.5
    recs = {i: {'date': '2207.01.01', 'unit': 1.0, 'unit_last': 1.0, 'last_date': '2207.07.01'} for i in ('1', '4', '5', '6')}
    _rec(tmp_path, monkeypatch, recs)
    b = actions_market.monthly_buy_budget(mt._Snap())
    assert b['buy_factor'] == 2.5 and b['stale_price_ids'] == [] and b['tight'] is False
    assert b['buys_cost_est'] == 112.5 and b['short'] is True            # (30 + 5 + 5 + 5) x 2.5 > 104.07


def test_alerts_record_the_latest_quote_and_keep_the_first(tmp_path, monkeypatch):
    p = _rec(tmp_path, monkeypatch, {'6': {'date': '2200.01.01', 'unit': 0.5}})
    monkeypatch.setattr(actions_market, '_monthly_trades',
                        lambda s: ([{'id': 6, 'side': 'buy', 'resource': 'consumer_goods', 'amount': 5.0}], 7))
    monkeypatch.setattr(actions_market, '_market_trade', lambda ctx, r, n, side, dry_run: {'ok': True, 'trade_per_unit': 3.0})
    rows = actions_alerts.trade_order_prices(None, mt._Snap())
    assert rows[0]['unit_first'] == 0.5 and rows[0]['unit_now'] == 3.0
    assert json.loads(p.read_text(encoding='utf-8'))['6'] == {'date': '2200.01.01', 'unit': 0.5, 'unit_last': 3.0,
                                                             'last_date': '2207.07.01', 'what': 'buy consumer_goods',
                                                             'month_unit': 3.0, 'month_date': '2207.07.01'}


def test_tick_shows_a_tight_budget():
    sys.path.insert(0, str(ROOT / '.claude' / 'skills' / 'stellaris-minister' / 'scripts'))
    import tick_lib
    bb = {'trade_stock': 700.0, 'buys_cost_est': 600.0, 'short': False, 'tight': True, 'stale_price_ids': [39]}
    lines = tick_lib._economy({'summary': {}, 'trades': {'buy_budget': bb}, 'growth': {}})
    assert any(x.strip().startswith('TRADE TIGHT') and '[39]' in x for x in lines)
