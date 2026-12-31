"""Minister 2397.10: an energy buy far under its limit was skipped with about 2,900 trade in stock, and the report still blamed
the trade value. The cause is now checked against last month's numbers, each skip is logged once per month, and wait_month.py
counts the skips of every month it passes."""
import asyncio
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / '.claude/skills/stellaris-minister/scripts'
sys.path.insert(0, str(ROOT / 'mcp_server'))
sys.path.insert(0, str(ROOT / 'tests' / 'unit'))

from stellaris_mcp import actions_market  # noqa: E402

import test_monthly_trades_net as mt  # noqa: E402
from test_trade_budget import ALL, _prices  # noqa: E402

FILL = {'ids': [6], 'resource': 'consumer_goods', 'side': 'buy', 'ordered': 5.0, 'last_month': 0.0, 'this_month': 5.0,
        'ordered_last_month': 5.0, 'ordered_this_month': 5.0}


class _Stock(mt._Snap):
    """Last month started with (trade - 2 x 27.17 income + 2 x 28 net trades), so about trade + 1.7; the other buys cost 100."""
    def __init__(self, trade, limit=0):
        self.trade, self.limit = trade, limit

    def country(self, cid=None):
        c = super().country(cid)[1]
        return '0', {**c, 'modules': {'standard_economy_module': {'resources': {'trade': str(self.trade)}}}}

    def _section(self, key):
        orders = [{**o, 'price': self.limit} if o['id'] == 6 else o for o in mt.ORDERS]
        return {'monthly_trades': orders, 'next_monthly_trade_item_id': 8} if key == 'market' else {}


def _skip(tmp_path, monkeypatch, trade, limit=0, units=ALL):
    _prices(tmp_path, monkeypatch, units)
    monkeypatch.setattr(actions_market, 'monthly_trade_fills', lambda s: [dict(FILL)])
    return actions_market.skipped_last_month_trades(_Stock(trade, limit))[0]


def _log(tmp_path):
    p = tmp_path / 'skips.jsonl'
    return [json.loads(x) for x in p.read_text(encoding='utf-8').splitlines()] if p.exists() else []


def test_last_month_start_value():
    c = actions_market._last_month_cover(_Stock(1000), FILL, {'unit_prev': 2.0, 'unit_last': 3.0, 'last_date': '2207.07.01'})
    assert abs(c['start'] - 1001.66) < 0.01 and c['spent'] == 100 and c['cost'] == 15 and c['covered'] is True


# the buys need 100 + 5 x 3 = 115
@pytest.mark.parametrize('trade,covered,text', [
    (2900, True, 'cause unknown: the trade value covered every buy'), (60, False, 'did not cover every buy'), (140, None, 'cause unclear')])
def test_cause_follows_the_numbers(tmp_path, monkeypatch, trade, covered, text):
    r = _skip(tmp_path, monkeypatch, trade)
    assert r['start_covered_buys'] is covered and text in r['text']
    assert ('buy_budget' in r['text']) == (covered is False)
    assert bool(_log(tmp_path)) == (covered is not False)                      # a known cause is not logged


def test_unpriced_order(tmp_path, monkeypatch):
    assert _skip(tmp_path, monkeypatch, 2900, units={})['start_covered_buys'] is True
    r = _skip(tmp_path, monkeypatch, 300, units={})
    assert r['start_covered_buys'] is None and 'unpriced' in r['text']


def test_limit_without_a_price_of_that_month_is_named(tmp_path, monkeypatch):
    assert 'the limit 2 cannot be ruled out' in _skip(tmp_path, monkeypatch, 2900, limit=2)['text']


def test_logged_once_per_month(tmp_path, monkeypatch):
    _skip(tmp_path, monkeypatch, 2900)
    actions_market.skipped_last_month_trades(_Stock(2900))
    rows = _log(tmp_path)
    assert [r['skipped_month'] for r in rows] == ['2207.06'] and rows[0]['seen'] == 'a month later' and rows[0]['date'] == '2207.07.01'


@pytest.mark.parametrize('key,extra', [('2207.06.14|6', 0), ('2207.06.14|46', 1), ('2207.05.14|6', 1)])
def test_not_logged_again_when_seen_in_its_own_month(tmp_path, monkeypatch, key, extra):
    (tmp_path / 'skips.jsonl').write_text(json.dumps({'key': key}) + '\n', encoding='utf-8')
    _skip(tmp_path, monkeypatch, 2900)
    assert len(_log(tmp_path)) == 1 + extra


def _wait_month(monkeypatch):
    monkeypatch.setattr(sys, 'argv', ['wait_month.py', 'abc'])
    monkeypatch.syspath_prepend(str(SCRIPTS))
    spec = importlib.util.spec_from_file_location('wait_month_skips_under_test', SCRIPTS / 'wait_month.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_wait_month_skip_line(monkeypatch):
    wm = _wait_month(monkeypatch)
    assert wm.skip_line({'2397.08': [], '2397.09': []}, 2) == '' and wm.skip_line({'2397.08': None}, 1) == ''
    line = wm.skip_line({'2397.07': ['buy 200 food'], '2397.08': None, '2397.09': ['buy 200 energy', 'buy 200 food']}, 3)
    assert line == ('MONTHLY ORDERS SKIPPED (2 of 3 months read): buy 200 energy in 1 (2397.09); '
                    'buy 200 food in 2 (2397.07, 2397.09)')


@pytest.mark.parametrize('reply,want', [
    ({'unfilled': [{'ordered': 200.0, 'resource': 'energy'}, {'ordered': -50.0, 'resource': 'food'}]}, ['buy 200 energy', 'sell 50 food']),
    ({'result': {'unfilled': []}}, []), ({}, None), ({'error': 'x'}, None)])
def test_wait_month_reads_the_orders(monkeypatch, reply, want):
    wm = _wait_month(monkeypatch)

    async def fake(s, tool, args):
        assert args['name'] == 'list_monthly_trades'
        return reply
    monkeypatch.setattr(wm, '_json_tool', fake)
    assert asyncio.run(wm.trade_skips(None)) == want
