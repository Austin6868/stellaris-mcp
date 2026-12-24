"""Minister 2489.02: alloys sat at their 35k cap for six months during a 6-month background wait (the at-cap alert waits 90 days
at the cap). stockpile_caps / cap_forecast give months_to_cap, the tick shows CAP AHEAD and alerts cap_ahead:<resource> when a
stock is at its cap or reaches it within CAP_AHEAD_MONTHS."""
import sys
from pathlib import Path

from stellaris_mcp import actions_registry  # noqa: F401  (imported first: its first import reloads the parts, dropping patches)
from stellaris_mcp import actions_alerts as aa

SCRIPTS = Path(__file__).resolve().parents[2] / '.claude' / 'skills' / 'stellaris-minister' / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import tick_lib as T  # noqa: E402


def _st(stock, net, trades=None):
    return {'stock': stock, 'net': net, 'monthly_trades_effect': trades or {}}


def test_cap_forecast_months_and_skips_falling_stocks(monkeypatch):
    monkeypatch.setattr(aa, '_resource_caps', lambda s: {'alloys': 35000.0, 'minerals': 30000.0, 'energy': 30000.0})
    st = _st({'alloys': 32000, 'minerals': 4500, 'energy': 30000.2}, {'alloys': 335, 'minerals': -162, 'energy': 50})
    rows = {r['resource']: r for r in aa.cap_forecast(None, st, ledger=[])}
    assert 'minerals' not in rows
    assert rows['alloys']['at_cap'] is False and rows['alloys']['months_to_cap'] == round(3000 / 335, 1)
    assert rows['energy']['at_cap'] is True and rows['energy']['months_to_cap'] == 0.0


def test_cap_forecast_counts_monthly_trades_and_round_5000(monkeypatch):
    monkeypatch.setattr(aa, '_resource_caps', lambda s: {'alloys': 40000.0, 'food': 25000.0})
    # a monthly sell that outweighs the net -> falling -> no row; food parked on 20000 under a 25000 estimate = the real cap
    st = _st({'alloys': 39000, 'food': 20000}, {'alloys': 300, 'food': 10}, {'alloys': -400})
    rows = {r['resource']: r for r in aa.cap_forecast(None, st, ledger=[])}
    assert 'alloys' not in rows
    assert rows['food']['at_cap'] is True and rows['food']['cap_estimate'] == 20000


class _S:
    date = '2490.02.01'


def _ledger(stock, date='2490.01.01'):
    return [{'date': '2489.12.01', 'stock': {}}, {'date': date, 'stock': stock}, {'date': '2490.02.01', 'stock': {}}]


def test_rising_stock_near_the_estimate_is_not_at_cap(monkeypatch):
    """Minister 2490.02: alloys 34188 -> 34524 at +335/mo under a 35000 estimate printed AT CAP (old 95% band)."""
    monkeypatch.setattr(aa, '_resource_caps', lambda s: {'alloys': 35000.0, 'energy': 40000.0})
    st = _st({'alloys': 34524, 'energy': 30000}, {'alloys': 335.6, 'energy': 120})
    rows = {r['resource']: r for r in aa.cap_forecast(_S(), st, ledger=_ledger({'alloys': 34188, 'energy': 29880}))}
    assert rows['alloys']['at_cap'] is False and rows['alloys']['months_to_cap'] == round(476 / 335.6, 1)
    # passing a round 5000 while still rising is not a cap either
    assert rows['energy']['at_cap'] is False and rows['energy']['cap_estimate'] == 40000


def test_stalled_stock_under_the_estimate_is_the_real_cap(monkeypatch):
    monkeypatch.setattr(aa, '_resource_caps', lambda s: {'alloys': 35000.0, 'minerals': 30000.0})
    st = _st({'alloys': 33210, 'minerals': 12000}, {'alloys': 335, 'minerals': 50})
    rows = {r['resource']: r for r in aa.cap_forecast(_S(), st, ledger=_ledger({'alloys': 33210, 'minerals': 12000}))}
    assert rows['alloys']['at_cap'] is True and rows['alloys']['cap_estimate'] == 33210
    # stalled far below the estimate (spent as fast as it comes in): not a cap
    assert rows['minerals']['at_cap'] is False


def test_same_month_ledger_record_is_not_a_baseline(monkeypatch):
    monkeypatch.setattr(aa, '_resource_caps', lambda s: {'alloys': 35000.0})
    st = _st({'alloys': 33210}, {'alloys': 335})
    rows = aa.cap_forecast(_S(), st, ledger=[{'date': '2490.02.01', 'stock': {'alloys': 33210}}])
    assert rows[0]['at_cap'] is False


def _data(rows):
    return {'caps': {'resources': rows}}


def test_tick_caps_ahead_alert_and_line():
    rows = [{'resource': 'alloys', 'stock': 32000, 'cap_estimate': 35000, 'net_per_month': 335.0, 'at_cap': False, 'months_to_cap': 9.0},
            {'resource': 'energy', 'stock': 29000, 'cap_estimate': 30000, 'net_per_month': 200.0, 'at_cap': False, 'months_to_cap': 5.0},
            {'resource': 'food', 'stock': 20000, 'cap_estimate': 20000, 'net_per_month': 10.0, 'at_cap': True, 'months_to_cap': 0.0}]
    keys = [a['key'] for a in T.alerts(_data(rows)) if a['key'].startswith('cap_ahead')]
    assert keys == ['cap_ahead:energy', 'cap_ahead:food']
    texts = [a['text'] for a in T.alerts(_data(rows)) if a['key'] == 'cap_ahead:food']
    assert 'AT CAP' in texts[0]
    line = [x for x in T._economy({**_data(rows), 'summary': {}}) if x.startswith('CAP AHEAD')]
    assert line and 'energy' in line[0] and 'alloys' not in line[0]


def test_tick_economy_calls_include_caps():
    assert 'caps' in T.calls_for(['economy'])
    assert T.CALLS['caps'][1]['name'] == 'stockpile_caps'
