"""Tool gaps the minister reported at 2366.10 (campaign 9):
(a) planet_resource_deficit (456 trade/mo) had no per-planet view and no tick line;
(b) victory_status economy_breakdown compared the saved score with the current month, but the score lags one month;
(c) a consumer-goods buy was called unfilled for lack of trade value while ~1,418 trade stood in stock;
(d) five automated science ships were flagged 'stuck, re-automate' right after re-automating."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))
sys.path.insert(0, str(ROOT / '.claude' / 'skills' / 'stellaris-minister' / 'scripts'))

from stellaris_mcp import actions_alerts, actions_economy, actions_market, actions_planets  # noqa: E402

import tick_lib  # noqa: E402
import test_monthly_trades_net as mt  # noqa: E402


# ---------------------------------------------------------------- (a)
class _DefSnap:
    def country(self, cid=None):
        return '0', {'budget': {'current_month': {'expenses': {'planet_resource_deficit': {'trade': '30.0'}}}}}


def test_deficits_are_summed_per_planet(monkeypatch):
    cols = [('1', {'name': 'Earth'}, '11', {'profits': {'energy': '-40', 'volatile_motes': '-10'}}),
            ('2', {'name': 'Mars'}, '12', {'profits': {'food': '-8', 'minerals': '5'}})]
    monkeypatch.setattr(actions_economy, '_plan_colonies', lambda s: cols)
    monkeypatch.setattr(actions_economy, '_deficit_rates', lambda: {'energy': 0.125, 'food': 0.125, 'minerals': 0.125,
                                                                     'volatile_motes': 1.25})
    monkeypatch.setattr('stellaris_mcp.localisation.render', lambda x: x)
    r = actions_economy.planet_deficit_costs(_DefSnap())
    assert r['planets_paying'] == 2 and r['total_trade_per_month'] == 18.5
    assert [q['planet'] for q in r['by_planet']] == ['Earth', 'Mars']
    assert r['by_planet'][0] == {'planet_id': '1', 'planet': 'Earth', 'trade_per_month': 17.5,
                                 'resources': {'energy': 5.0, 'volatile_motes': 12.5}}


def test_tick_shows_and_alerts_planet_deficits():
    assert 'deficits' in tick_lib.DOMAIN_CALLS['economy']
    assert tick_lib.CALLS['deficits'][1]['name'] == 'deficit_costs'
    d = {'total_trade_per_month': 456.0, 'planets_paying': 9,
         'by_planet': [{'planet': 'Earth', 'trade_per_month': 120.0, 'resources': {'energy': 20.0, 'rare_crystals': 100.0}}]}
    lines = tick_lib._economy({'summary': {}, 'trades': {}, 'growth': {}, 'deficits': d})
    line = [x for x in lines if x.startswith('PLANET DEFICITS')]
    assert line and '456.0' in line[0] and "('Earth', 120.0, 'rare_crystals')" in line[0]
    keys = [a['key'] for a in tick_lib.alerts({'deficits': d})]
    assert 'planet_deficits' in keys
    small = dict(d, total_trade_per_month=40.0)
    assert 'planet_deficits' not in [a['key'] for a in tick_lib.alerts({'deficits': small})]


# ---------------------------------------------------------------- (b)
def test_economy_breakdown_compares_with_last_month():
    cur = {'income': {'jobs': {'energy': '100', 'alloys': '10'}}}
    last = {'income': {'jobs': {'energy': '90', 'alloys': '10'}}}
    c = {'economy_power': '130', 'budget': {'current_month': cur, 'last_month': last}}
    r = actions_planets._econ_power_parts(c)
    assert r['computed'] == 140.0 and r['computed_last_month'] == 130.0 and r['saved_minus_last_month'] == 0.0
    assert 'lags one month' in r['compare']


# ---------------------------------------------------------------- (c)
def _prices(tmp_path, monkeypatch, unit):
    p = tmp_path / 'trade_order_prices.json'
    p.write_text(json.dumps({'6': {'date': '2207.06.01', 'unit': unit, 'unit_last': unit, 'last_date': '2207.07.01'}}),
                 encoding='utf-8')
    monkeypatch.setattr(actions_alerts, 'TRADE_ORDER_PRICES', p)
    monkeypatch.setattr(actions_alerts, 'new_trade_order_ids', lambda s: set())
    monkeypatch.setattr(actions_market, 'UNEXPLAINED_SKIPS', tmp_path / 'skips.jsonl')


def test_short_trade_keeps_the_stock_advice(tmp_path, monkeypatch):
    _prices(tmp_path, monkeypatch, 3.0)      # 5 x 3 = 15 trade; start ~104.9 < 100 spent + 15
    r = actions_market.unfilled_monthly_trades(mt._Snap())[0]
    assert r['order_cost_est'] == 15.0 and r['start_covered_buys'] is False
    assert 'does not cover every buy' in r['text']
    assert not (tmp_path / 'skips.jsonl').exists()


def test_large_stock_says_the_cause_is_unknown_and_logs_it(tmp_path, monkeypatch):
    _prices(tmp_path, monkeypatch, 0.5)      # 2.5 trade: the start value covers 100 + 2.5
    rows = actions_market.unfilled_monthly_trades(mt._Snap())
    r = rows[0]
    assert r['start_covered_buys'] is True and 'does NOT fit' in r['text'] and 'TODO(RE)' in r['text']
    log = (tmp_path / 'skips.jsonl').read_text(encoding='utf-8').splitlines()
    assert len(log) == 1 and json.loads(log[0])['ids'] == [6]
    actions_market.unfilled_monthly_trades(mt._Snap())   # same date + order: logged once
    assert len((tmp_path / 'skips.jsonl').read_text(encoding='utf-8').splitlines()) == 1


def test_skip_log_is_not_tracked():
    rel = actions_market.UNEXPLAINED_SKIPS.relative_to(ROOT).as_posix()
    gi = (ROOT / '.gitignore').read_text(encoding='utf-8')
    assert rel in gi or 'unexplained_trade_skips' in gi


# ---------------------------------------------------------------- (d)
def test_science_without_target_is_not_told_to_re_automate(monkeypatch):
    monkeypatch.setattr(tick_lib, '_stuck', lambda data, cls: [7, 3] if cls == 'shipclass_science_ship' else [])
    data = {'fleet_orders': {}}
    al = [a for a in tick_lib.alerts(data) if a['key'].startswith('science_no_target')]
    assert len(al) == 1 and al[0]['key'] == 'science_no_target:3,7'
    assert 're-automating does not help' in al[0]['text']
