"""Minister 2525.09: a market sell ignored the 70,000 trade cap (65,834 trade + a 9,354 gain left exactly 70,000, the rest
lost without a word). market gives cap_check / cap_warning and refuses an overflowing real trade unless allow_over_cap;
stockpile_caps lists near_cap stocks and the tick prints a STOCK CAPS line."""
import re
import sys
from pathlib import Path

import pytest

from stellaris_mcp import actions_registry  # noqa: F401  (imported first: its first import reloads the parts, dropping patches)
from stellaris_mcp import actions_alerts as aa
from stellaris_mcp import actions_market as am

SCRIPTS = Path(__file__).resolve().parents[2] / '.claude' / 'skills' / 'stellaris-minister' / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import tick_lib as T  # noqa: E402

PKG = Path(__file__).resolve().parents[2] / 'mcp_server' / 'stellaris_mcp'


def test_sell_overflowing_the_trade_cap_warns_with_the_loss():
    c = am.market_cap_check('alloys', 'sell', 100, {'trade_gain': 9354.0}, 65834.0, 70000.0)
    assert c['receives'] == 'trade' and c['after'] == 75188.0 and c['overflow'] == 5188.0
    assert c['lots_that_fit'] == int(4166 // 93.54)
    assert '5188' in c['cap_warning'] and 'approximate' in c['cap_warning']


def test_buy_that_fits_and_buy_that_overflows():
    ok = am.market_cap_check('minerals', 'buy', 5, {'units': 500}, 20000.0, 30000.0)
    assert ok['overflow'] == 0.0 and 'cap_warning' not in ok
    over = am.market_cap_check('minerals', 'buy', 5, {'units': 500}, 29800.0, 30000.0)
    assert over['overflow'] == 300.0 and over['lots_that_fit'] == 2 and 'approximate' not in over['cap_warning']


def test_stock_above_the_estimate_is_not_checked():
    c = am.market_cap_check('energy', 'sell', 10, {'trade_gain': 500.0}, 41000.0, 40000.0)
    assert 'cap_warning' not in c and 'overflow' not in c and 'unknown' in c['note']


def test_quote_without_amount_is_not_checked():
    c = am.market_cap_check('alloys', 'sell', 10, {}, 69000.0, 70000.0)
    assert 'cap_warning' not in c and 'not checked' in c['note']


class _Ctx:
    def snapshot(self, _max_age):
        return object()


def _fake_trade(calls):
    def f(ctx, resource, lots, side='buy', dry_run=False):
        calls.append(bool(dry_run))
        return {'ok': True, 'dry_run': bool(dry_run), 'units': int(lots) * 25, 'trade_gain': 93.54 * int(lots)}
    return f


def test_real_sell_over_the_cap_is_refused(monkeypatch):
    calls = []
    monkeypatch.setattr(am, '_market_trade', _fake_trade(calls))
    monkeypatch.setattr(aa, 'cap_estimates', lambda s: {'trade': (65834.0, 70000.0)})
    with pytest.raises(ValueError, match='not traded'):
        am._market(_Ctx(), 'alloys', 100, 'sell')
    assert calls == [True]  # only the quote, no real trade


def test_allow_over_cap_trades_and_reports(monkeypatch):
    calls = []
    monkeypatch.setattr(am, '_market_trade', _fake_trade(calls))
    monkeypatch.setattr(aa, 'cap_estimates', lambda s: {'trade': (65834.0, 70000.0)})
    r = am._market(_Ctx(), 'alloys', 100, 'sell', allow_over_cap=True)
    assert calls == [True, False]
    assert r['cap_check']['overflow'] > 5000 and 'traded anyway' in r['cap_warning']


def test_dry_run_warns_but_never_raises(monkeypatch):
    calls = []
    monkeypatch.setattr(am, '_market_trade', _fake_trade(calls))
    monkeypatch.setattr(aa, 'cap_estimates', lambda s: {'trade': (65834.0, 70000.0)})
    r = am._market(_Ctx(), 'alloys', 100, 'sell', dry_run=True)
    assert calls == [True] and 'traded anyway' not in r['cap_warning'] and r['cap_check']['lots_that_fit'] == 44


def test_trade_that_fits_goes_through(monkeypatch):
    calls = []
    monkeypatch.setattr(am, '_market_trade', _fake_trade(calls))
    monkeypatch.setattr(aa, 'cap_estimates', lambda s: {'trade': (10000.0, 70000.0)})
    r = am._market(_Ctx(), 'alloys', 100, 'sell')
    assert calls == [True, False] and 'cap_warning' not in r and r['cap_check']['overflow'] == 0.0


def test_cap_estimate_failure_never_blocks(monkeypatch):
    calls = []
    monkeypatch.setattr(am, '_market_trade', _fake_trade(calls))

    def boom(s):
        raise RuntimeError('no snapshot')
    monkeypatch.setattr(aa, 'cap_estimates', boom)
    r = am._market(_Ctx(), 'alloys', 1, 'buy')
    assert calls == [True, False] and 'cap not checked' in r['cap_check']['note']


def test_near_caps_sorted_and_capped_flag():
    rows = aa.near_caps({'trade': (70000.0, 70000.0), 'alloys': (33000.0, 35000.0), 'food': (1000.0, 20000.0)})
    assert [r['resource'] for r in rows] == ['trade', 'alloys']
    assert rows[0]['capped'] is True and rows[1]['capped'] is False


def test_tick_stock_caps_line():
    data = {'summary': {}, 'caps': {'resources': [], 'near_cap': [
        {'resource': 'trade', 'stock': 70000, 'cap_estimate': 70000, 'share': 1.0, 'capped': True},
        {'resource': 'alloys', 'stock': 33000, 'cap_estimate': 35000, 'share': 0.943, 'capped': False}]}}
    assert T.near_cap_text(data) == 'trade: 70000/70000 CAPPED; alloys: 33000/35000'
    line = [x for x in T._economy(data) if x.startswith('STOCK CAPS')]
    assert line and 'trade: 70000/70000 CAPPED' in line[0]
    assert not [x for x in T._economy({'summary': {}, 'caps': {'resources': []}}) if x.startswith('STOCK CAPS')]


def test_internal_quotes_skip_the_cap_check():
    """Price curves and budgets quote through _market_trade: going through _market would run the cap check (and refuse)."""
    for f in PKG.glob('actions_*.py'):
        bad = [m.group(0) for m in re.finditer(r'(?<!def )\b_market\(ctx', f.read_text(encoding='utf-8'))]
        assert not bad, f'{f.name}: internal market quote via _market'
