"""A monthly order whose amount changed is compared with the amount in force on each month's 1st (minister 2281.09: a sell
raised from 380 to 530 read as skipped, because last month's run was compared with today's amount)."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_monthly_trades_net as mt  # noqa: E402
import test_monthly_trades_sides as sides  # noqa: E402

from stellaris_mcp import actions_alerts, actions_lifecycle, actions_market  # noqa: E402


def _snap(date, amount, last, this, kind='market_sell', res='food', oid=5):
    def month(done):
        return sides._month(*(({res: done}, {}) if kind == 'market_buy' else ({}, {res: done})))
    orders = [mt._order(oid, kind, res, amount)]

    class S(type(sides._snap(month(last), month(this)))):
        def _section(self, key):
            return {'monthly_trades': orders, 'next_monthly_trade_item_id': oid + 1} if key == 'market' else {}
    S.date = date
    return S()


def _row(*a, **k):
    return actions_market.monthly_trade_fills(_snap(*a, **k))[0]


def test_sell_raised_by_command_is_not_skipped():
    actions_market.record_order_amount(5, 380, 530, '2281.08.06')
    r = _row('2281.09.07', 530, 380, 530)
    assert r['filled_last_month'] and (r['ordered'], r['ordered_last_month'], r['ordered_this_month']) == (-530, -380, -530)
    assert '380 on 2281.08.01' in r['amount_changed'] and '530 on 2281.09.01' in r['amount_changed']
    assert actions_market.skipped_last_month_trades(_snap('2281.09.07', 530, 380, 530)) == []


def test_change_between_two_ticks_counts_for_neither_month():
    # 2280.03.28: raised that very day, both runs were still at 340
    actions_market.record_order_amount(5, 340, 440, '2280.03.28')
    r = _row('2280.03.28', 440, 340, 340, res='minerals')
    assert r['filled_last_month'] and r['ordered_last_month'] == r['ordered_this_month'] == -340


def test_buy_raised_after_both_ticks(monkeypatch):
    monkeypatch.setattr(actions_alerts, 'new_trade_order_ids', lambda s: set())
    actions_market.record_order_amount(3, 31, 33, '2282.04.10')
    a = ('2282.04.10', 33, 31, 31)
    k = {'kind': 'market_buy', 'res': 'consumer_goods', 'oid': 3}
    assert _row(*a, **k)['filled_last_month']
    assert actions_market.unfilled_monthly_trades(_snap(*a, **k)) == []


def test_real_skip_after_a_change_still_shows():
    actions_market.record_order_amount(5, 380, 530, '2281.08.06')
    assert not _row('2281.09.07', 530, 0, 530)['filled_last_month']
    # a month later the old amount no longer applies
    r = _row('2281.10.05', 530, 380, 530)
    assert not r['filled_last_month'] and r['ordered_last_month'] == -530 and 'amount_changed' not in r


def test_change_made_in_the_games_window_is_seen():
    assert _row('2281.08.20', 380, 380, 380)['filled_last_month']  # the baseline
    r = _row('2281.09.07', 530, 380, 530)
    # between 08.20 and 09.07: last month ran at 380 for certain, this month at either (the smaller counts)
    assert r['filled_last_month'] and (r['ordered_last_month'], r['ordered_this_month']) == (-380, -380)
    actions_alerts.TRADE_ORDER_AMOUNTS.unlink()
    _row('2281.08.20', 380, 380, 380)
    assert not _row('2281.09.07', 530, 0, 530)['filled_last_month']  # a skip


def test_save_lagging_behind_our_command_is_not_a_second_change():
    actions_market.record_order_amount(5, 380, 530, '2281.08.06')
    _row('2281.08.06', 380, 380, 380)
    rec = json.loads(actions_alerts.TRADE_ORDER_AMOUNTS.read_text(encoding='utf-8'))['5']
    assert rec['amount'] == 530 and len(rec['changes']) == 1


def test_cached_snapshot_and_reload():
    actions_market.record_order_amount(5, 380, 530, '2281.08.06')
    _row('2281.07.25', 380, 380, 380)  # a cached snapshot from before the command teaches nothing
    assert json.loads(actions_alerts.TRADE_ORDER_AMOUNTS.read_text(encoding='utf-8'))['5']['amount'] == 530
    r = _row('2280.02.03', 380, 380, 380)  # an earlier save: the later change is gone
    assert r['filled_last_month'] and 'amount_changed' not in r
    rec = json.loads(actions_alerts.TRADE_ORDER_AMOUNTS.read_text(encoding='utf-8'))['5']
    assert rec == {'amount': 380.0, 'seen': '2280.02.03', 'changes': []}


def test_firsts_across_new_year_and_load_clears_the_file():
    assert actions_market._last_firsts('2282.01.15') == ('2281.12.01', '2282.01.01')
    assert 'actions_alerts.TRADE_ORDER_AMOUNTS' in Path(actions_lifecycle.__file__).read_text(encoding='utf-8')


def test_strategic_alert_uses_the_amount_that_ran():
    f = {'resource': 'volatile_motes', 'ids': [1], 'ordered': 40, 'ordered_last_month': 10, 'last_month': 10, 'this_month': 10}
    assert actions_alerts.strategic_buy_short_text(f, {}, set()) is None
    assert 'monthly buy +10' in actions_alerts.strategic_buy_short_text({**f, 'last_month': 0}, {}, set())
