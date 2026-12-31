"""Minister 2387.07: a motes buy with limit 25 was skipped at 24.78/unit and the tool said "cause unknown ... remove and re-add".
36 of the 40 skips logged that way were buys quoted above their own limit: the text names the limit, and each standing order says
whether its limit stops it at today's price."""
import copy
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))
sys.path.insert(0, str(ROOT / 'tests' / 'unit'))

from stellaris_mcp import actions_alerts, actions_market  # noqa: E402

import test_monthly_trades_net as mt  # noqa: E402
from test_trade_budget import ALL, _prices  # noqa: E402


@pytest.mark.parametrize('side,limit,unit,want', [
    ('buy', 25, 25.4, 'over'), ('buy', 25, 24.783, 'near'), ('buy', 25, 22.8, 'ok'), ('buy', 0, 99, None), ('buy', 25, None, None),
    ('sell', 2, 1.9, 'over'), ('sell', 2, 2.05, 'near'), ('sell', 2, 3.0, 'ok'), ('sell', 0, 0.1, None)])
def test_limit_state(side, limit, unit, want):
    assert actions_market._limit_state({'side': side, 'price': limit}, unit) == want


class _Rich(mt._Snap):
    """Enough trade value for every buy, so the known cause does not fit; order 6 (buy 5 consumer goods) did not run."""
    def __init__(self, limit):
        self.orders = copy.deepcopy(mt.ORDERS)
        next(o for o in self.orders if o['id'] == 6)['price'] = limit

    def country(self, cid=None):
        c = copy.deepcopy(super().country(cid)[1])
        c['modules']['standard_economy_module']['resources']['trade'] = '5000'
        return '0', c

    def _section(self, key):
        return {'monthly_trades': self.orders, 'next_monthly_trade_item_id': 8} if key == 'market' else {}


def _row(tmp_path, monkeypatch, limit):
    _prices(tmp_path, monkeypatch, ALL)                                        # consumer goods 3.0/unit
    return actions_market.unfilled_monthly_trades(_Rich(limit))[0]


def test_buy_over_its_limit(tmp_path, monkeypatch):
    r = _row(tmp_path, monkeypatch, 2.5)
    assert r['price_limit'] == 'reached' and 'Price limit reached: 3.00/unit' in r['text'] and '2.5 (order 6)' in r['text']
    assert 'remove and re-add' not in r['text'] and 'cause unknown' not in r['text'].lower()
    assert not (tmp_path / 'skips.jsonl').exists()                             # explained: not in the tool maker's log


def test_buy_just_under_its_limit(tmp_path, monkeypatch):
    r = _row(tmp_path, monkeypatch, 3.05)
    assert r['price_limit'] == 'likely' and 'probably reached on the 1st' in r['text']
    assert (tmp_path / 'skips.jsonl').exists()                                 # a guess: the evidence is still kept


@pytest.mark.parametrize('limit', [0, 9])
def test_limit_that_does_not_explain_it(tmp_path, monkeypatch, limit):
    r = _row(tmp_path, monkeypatch, limit)
    assert r['price_limit'] is None and 'cause unknown' in r['text'] and (tmp_path / 'skips.jsonl').exists()
    assert ('within the limit 9' in r['text']) == bool(limit)


def test_likely_limit_does_not_hide_missing_trade_value(tmp_path, monkeypatch):
    _prices(tmp_path, monkeypatch, ALL)
    s = _Rich(3.05)
    s.country = lambda cid=None: mt._Snap.country(s, cid)                      # 104 trade in stock: the known cause fits
    r = actions_market.unfilled_monthly_trades(s)[0]
    assert r['price_limit'] is None and 'does not cover every buy' in r['text']


def test_flag_on_each_order(tmp_path, monkeypatch):
    _prices(tmp_path, monkeypatch, {'1': 26.0, '2': 24.5, '3': 1.0, '4': 9.0})
    rows = [{'id': i, 'side': sd, 'resource': 'x', 'amount': 1.0, 'price': p}
            for i, sd, p in ((1, 'buy', 25), (2, 'buy', 25), (3, 'sell', 2), (4, 'buy', 0), ('new', 'buy', 5))]
    out = {r['id']: r for r in actions_market.limit_flags(rows, '2207.07.02')}
    assert out[1]['would_run_at_price_now'] is False and out[1]['unit_price_now'] == 26.0
    assert out[2]['would_run_at_price_now'] is True and out[2]['limit_near'] is True
    assert out[3]['would_run_at_price_now'] is False
    assert 'would_run_at_price_now' not in out[4] and 'would_run_at_price_now' not in out['new']
    assert 'would_run_at_price_now' not in actions_market.limit_flags(rows, '2212.07.02')[0]   # a stale quote says nothing


def test_skipped_last_month_names_the_limit(tmp_path, monkeypatch):
    _prices(tmp_path, monkeypatch, ALL)
    p = json.loads(actions_alerts.TRADE_ORDER_PRICES.read_text(encoding='utf-8'))
    p['6'].update(unit_prev=3.4, prev_date='2207.06.02')
    actions_alerts.TRADE_ORDER_PRICES.write_text(json.dumps(p), encoding='utf-8')
    fill = {'ids': [6], 'resource': 'consumer_goods', 'side': 'buy', 'ordered': 5.0, 'last_month': 0.0, 'this_month': 5.0,
            'ordered_last_month': 5.0, 'ordered_this_month': 5.0}
    monkeypatch.setattr(actions_market, 'monthly_trade_fills', lambda s: [fill])
    assert 'Price limit reached: 3.40/unit' in actions_market.skipped_last_month_trades(_Rich(3.2))[0]['text']
    assert 'cause unknown' in actions_market.skipped_last_month_trades(_Rich(0))[0]['text']   # 5000 trade in stock
