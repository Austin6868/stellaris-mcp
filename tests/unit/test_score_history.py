"""victory_status score history (minister 2268.10): a before / after check of two cut market buys found one history entry,
the stored score null (read before victory_status set it) and no market_buy_points. Now one full row per game month."""
import inspect
import json
from types import SimpleNamespace

from stellaris_mcp import actions_reports as ar


def _mine(score, buy_pts, buys=None):
    return {'score': score, 'federation_points': 0.0, 'subject_points': 0.0,
            'points': {'economy_power': 1600.0, 'tech_power': 300.0, 'pops': 170.0, 'colonies': 200.0, 'systems': 440.0},
            'economy_breakdown': {'points': {'energy': 480.0, 'consumer_goods': 120.0}, 'market_buy_points': buy_pts,
                                  'market_buys': buys or {}, 'saved_economy_power': 1600.0, 'computed_last_month': 1590.0}}


def _run(monkeypatch, tmp_path, date, mine, rows=0):
    monkeypatch.setattr(ar, '_SCORE_HISTORY_PATH', tmp_path / 'score_history.json')
    return ar._score_history(SimpleNamespace(date=date), mine, rows=rows)


def test_row_stores_score_and_market_buys(monkeypatch, tmp_path):
    _run(monkeypatch, tmp_path, '2268.10.01', _mine(2806.0, 142.0, {'consumer_goods': 20.0, 'food': 30.0}))
    row = json.loads((tmp_path / 'score_history.json').read_text('utf-8'))[0]
    assert row['score'] == 2806.0
    assert row['econ_market_buy_points'] == 142.0
    assert row['buy_consumer_goods'] == 20.0 and row['buy_food'] == 30.0
    assert row['econ_energy'] == 480.0 and row['econ_saved'] == 1600.0


def test_one_row_per_month_and_delta_to_previous_month(monkeypatch, tmp_path):
    _run(monkeypatch, tmp_path, '2268.10.01', _mine(2806.0, 142.0))
    _run(monkeypatch, tmp_path, '2268.10.20', _mine(2810.0, 142.0))  # same month: replaces the row
    h = _run(monkeypatch, tmp_path, '2268.11.02', _mine(2760.0, 92.0), rows=5)
    assert h['entries'] == 2
    assert h['since_previous']['from'] == '2268.10.20'
    assert h['since_previous']['score'] == -50.0
    assert h['since_previous']['econ_market_buy_points'] == -50.0
    assert [r['date'] for r in h['rows']] == ['2268.10.20', '2268.11.02']


def test_reload_drops_the_abandoned_timeline(monkeypatch, tmp_path):
    for d in ('2268.09.01', '2268.10.01', '2268.11.01'):
        _run(monkeypatch, tmp_path, d, _mine(2800.0, 100.0))
    h = _run(monkeypatch, tmp_path, '2268.10.05', _mine(2700.0, 100.0))
    assert h['entries'] == 2 and h['since_previous']['from'] == '2268.09.01'


def test_no_rows_unless_asked(monkeypatch, tmp_path):
    assert 'rows' not in _run(monkeypatch, tmp_path, '2268.10.01', _mine(2806.0, 142.0))


def test_history_is_recorded_after_the_score_is_set():
    src = inspect.getsource(ar._victory_status)
    assert src.index("'score': round(") < src.index('_score_history(s, mine')
