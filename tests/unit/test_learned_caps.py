"""Minister 2637.10: consumer goods sat at 44,857 every month under a 50,000 cap estimate; a 500-unit buy gained 143 with no
cap_warning, and CG was missing from near_cap. Causes: the stock ledger had no record since 2586.11 (only game_alerts wrote
it, the tick calls stockpile_caps), and any record >= 1 month old counted as 'before'. Fixes: prior record only 1-3 months old,
stockpile_caps writes the month's ledger record, and a real market trade reads its gain back and learns a real cap."""
from stellaris_mcp import actions_registry  # noqa: F401  (imported first: its first import reloads the parts, dropping patches)
from stellaris_mcp import actions_alerts as aa
from stellaris_mcp import actions_core as ac
from stellaris_mcp import actions_economy as ae
from stellaris_mcp import actions_market as am


class _S:
    def __init__(self, date):
        self.date = date


def _st(stock):
    return {'stock': stock, 'net': {}, 'monthly_trades_effect': {}}


def _patch(monkeypatch, tmp_path, stock, caps=None):
    monkeypatch.setattr(aa, 'LEARNED_CAPS', tmp_path / 'learned_caps.json')
    monkeypatch.setattr(ae, 'STOCK_LEDGER', tmp_path / 'stock_ledger.json')
    monkeypatch.setattr(aa, '_resource_caps', lambda s: dict(caps or {'consumer_goods': 50000.0}))
    monkeypatch.setattr(ae, 'economy_state', lambda s: _st(dict(stock)))


def test_prior_record_must_be_one_to_three_months_old():
    ledger = [{'date': '2586.11.01', 'stock': {'consumer_goods': 44856.9}}]
    assert aa._prior_stock_record(_S('2637.10.01'), ledger) is None
    ledger.append({'date': '2637.08.01', 'stock': {'consumer_goods': 44856.9}})
    assert aa._prior_stock_record(_S('2637.10.01'), ledger)['date'] == '2637.08.01'
    assert aa._prior_stock_record(_S('2637.08.15'), ledger) is None  # same month: no baseline


def test_post_check_learns_the_real_cap_from_a_short_buy(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path, {'consumer_goods': 45000.0})
    r = am.market_cap_post_check(_S('2637.10.12'), 'consumer_goods', 44856.9, 500.0, '2637.10.12', 50000.0)
    assert r['cap_read_back']['received'] == 143.1
    assert r['cap_learned']['cap'] == 45000.0 and '45000' in r['cap_lost_warning']
    caps = aa.cap_estimates(_S('2637.10.12'), _st({'consumer_goods': 45000.0}), ledger=[])
    assert caps['consumer_goods'] == (45000.0, 45000.0)
    rows = aa.near_caps(caps, aa.learned_caps_now(_S('2637.10.12'), None, _st({'consumer_goods': 45000.0})))
    assert rows[0]['resource'] == 'consumer_goods' and rows[0]['capped'] and rows[0]['cap_source'] == 'learned'


def test_full_gain_or_a_month_change_learns_nothing(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path, {'consumer_goods': 40500.0})
    r = am.market_cap_post_check(_S('2637.10.12'), 'consumer_goods', 40000.0, 500.0, '2637.10.12', 50000.0)
    assert 'cap_learned' not in r and r['cap_read_back']['received'] == 500.0
    r = am.market_cap_post_check(_S('2637.11.01'), 'consumer_goods', 40000.0, 900.0, '2637.10.30', 50000.0)
    assert 'cap_learned' not in r and 'month passed' in r['cap_read_back']['note']
    assert not (tmp_path / 'learned_caps.json').exists()


def test_learned_cap_dropped_when_passed_or_estimate_changes(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path, {'consumer_goods': 46000.0})
    aa.learn_cap('consumer_goods', 45000.0, '2637.10.12', 50000.0)
    # the stock passed the learned cap: a new cap source, the learned one is stale
    assert aa.cap_estimates(_S('2638.01.01'), _st({'consumer_goods': 46000.0}), ledger=[])['consumer_goods'][1] == 50000.0
    # a changed estimate (new tech) re-estimates it
    monkeypatch.setattr(aa, '_resource_caps', lambda s: {'consumer_goods': 60000.0})
    assert aa.cap_estimates(_S('2638.01.01'), _st({'consumer_goods': 44990.0}), ledger=[])['consumer_goods'][1] == 60000.0
    # learned after the snapshot date (a load to an earlier save): ignored
    monkeypatch.setattr(aa, '_resource_caps', lambda s: {'consumer_goods': 50000.0})
    assert aa.cap_estimates(_S('2630.01.01'), _st({'consumer_goods': 44990.0}), ledger=[])['consumer_goods'][1] == 50000.0


def test_stockpile_caps_writes_the_months_ledger_record(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path, {'consumer_goods': 44856.9})
    monkeypatch.setattr(ae, 'paid_items', lambda s: {})

    class _Ctx:
        def __init__(self, date):
            self.s = _S(date)

        def snapshot(self, _age):
            return self.s

    ae.record_stock_ledger(_S('2637.09.01'))
    r = aa._stockpile_caps(_Ctx('2637.10.01'))
    assert [x['date'] for x in ae._load_ledger()] == ['2637.09.01', '2637.10.01']
    # a month-old stalled CG stock at >= 80% of the estimate is now the cap
    assert r['near_cap'][0]['resource'] == 'consumer_goods' and r['near_cap'][0]['capped']


def test_market_real_trade_sets_the_read_back(monkeypatch):
    monkeypatch.setattr(am, '_market_trade', lambda ctx, resource, lots, side='buy', dry_run=False:
                        {'ok': True, 'dry_run': bool(dry_run), 'units': int(lots) * 50})

    class _Ctx:
        def snapshot(self, _age):
            return _S('2637.10.12')

    monkeypatch.setattr(aa, 'cap_estimates', lambda s: {'consumer_goods': (44856.9, 50000.0)})
    monkeypatch.setattr(aa, '_resource_caps', lambda s: {'consumer_goods': 50000.0})
    res = am._market(_Ctx(), 'consumer_goods', 10, 'buy')
    assert not any(k.startswith('_') for k in res['cap_check'])
    assert res['post_check'] == {'check': 'market_cap', 'resource': 'consumer_goods', 'stock_before': 44856.9, 'adds': 500.0,
                                 'date_before': '2637.10.12', 'estimate': 50000.0}
    assert 'market_cap' in ac._POST_CHECKS
    assert 'post_check' not in am._market(_Ctx(), 'consumer_goods', 10, 'buy', dry_run=True)


def test_no_trade_in_the_save_learns_no_cap(monkeypatch, tmp_path):
    """Minister 2701.02: a trade cap learned at 117,741 when a sell's gain was short, later passed (120k). A trade the save does
    not show (neither the paid zro nor the received trade moved) is no cap: warn, learn nothing."""
    _patch(monkeypatch, tmp_path, {'trade': 117741.3, 'zro': 400.0})
    r = am.market_cap_post_check(_S('2701.02.10'), 'trade', 117741.3, 2400.0, '2701.02.10', 150000.0,
                                 paid_resource='zro', paid_before=400.0, pays=80.0)
    assert 'cap_learned' not in r and 'did not run' in r['trade_dropped_warning']
    assert r['cap_read_back']['paid'] == 0.0 and r['cap_read_back']['pays'] == 80.0
    assert not (tmp_path / 'learned_caps.json').exists()


def test_paid_but_short_trade_still_learns_the_cap(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path, {'consumer_goods': 45000.0, 'energy': 9000.0})
    r = am.market_cap_post_check(_S('2637.10.12'), 'consumer_goods', 44856.9, 500.0, '2637.10.12', 50000.0,
                                 paid_resource='energy', paid_before=10000.0, pays=1000.0)
    assert 'trade_dropped_warning' not in r and r['cap_learned']['cap'] == 45000.0
