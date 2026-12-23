"""Tool gap the minister reported at 2371.04 (campaign 9): food 386 -> 65 and minerals 350 -> 123 in one month while the
budget forecast said +26 / +124, and nothing in the budget explained it. One-off charges (queued builds) are not in the
budget; the save's construction items carry what the game took (building_clone_vats = 350 minerals + 350 food).
stock_changes keeps a ledger of stock + forecast + paid items per check and explains each interval."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import actions_economy as e  # noqa: E402


class _Snap:
    def __init__(self, date, items, planets=None):
        self.date = date
        self._s = {'construction': {'item_mgr': {'items': items}},
                   'planets': {'planet': planets or {'133': {'name': {'key': 'Seragoggh'}}}}}

    def _section(self, k):
        return self._s.get(k)

    def player_country_id(self):
        return '0'


VATS = {'queue': '7028', 'paying_country': '0', 'progress': '0', 'progress_needed': '360',
        'resources': {'minerals': '350', 'food': '350'},
        'buildable_planet_building': {'building': 'building_clone_vats', 'planet': '133', 'zone': '9'}}
OTHERS = {'paying_country': '7', 'resources': {'minerals': '900'}, 'buildable_district': {'district': 'district_city', 'planet': '5'}}
SHIP = {'paying_country': '0', 'resources': {'alloys': '120'}, 'progress': '3', 'progress_needed': '90',
        'buildable_ship': {'ship_design_implementation': {'design': '4242'}, 'orbitable': {'starbase': '17'}}}
WEIRD = {'paying_country': '0', 'resources': {'alloys': '5000'}, 'buildable_megastructure': {'megastructure': 'ring_world_0', 'starbase': '3'}}


def test_paid_items_ours_only_and_every_buildable_kind():
    it = e.paid_items(_Snap('2371.03.15', {'1': VATS, '2': OTHERS, '3': 'none', '4': SHIP, '5': WEIRD}))
    assert set(it) == {'1', '4', '5'}
    assert it['1'] == {'kind': 'planet_building', 'what': 'building_clone_vats', 'planet_id': 133, 'starbase_id': None,
                       'resources': {'minerals': 350.0, 'food': 350.0}, 'progress': 0.0, 'progress_needed': 360.0, 'queue': '7028'}
    assert it['4']['kind'] == 'ship' and it['4']['what'] == 'design 4242' and it['4']['starbase_id'] == 17
    assert it['5']['kind'] == 'megastructure' and it['5']['what'] == 'ring_world_0'


def _rec(date, stock, net, items):
    return {'date': date, 'stock': stock, 'net': net, 'items': items}


def test_interval_reproduces_the_2371_gap():
    vats = e.paid_items(_Snap('2371.03.15', {'1': VATS}))
    a = _rec('2371.03.02', {'food': 386.0, 'minerals': 350.0, 'alloys': 900.0, 'society_research': 500.0},
             {'food': 26.4, 'minerals': 124.0, 'alloys': 0.0}, {})
    b = _rec('2371.04.01', {'food': 65.0, 'minerals': 123.0, 'alloys': 900.0, 'society_research': 0.0},
             {'food': 26.4, 'minerals': 124.0}, vats)
    r = e.stock_interval(a, b, names={'133': 'Seragoggh'}, auto={133: True})
    assert r['month_starts'] == 1
    assert r['stock_change'] == {'food': -321.0, 'minerals': -227.0}       # alloys did not move; research is not a stock
    assert r['ledger_forecast'] == {'food': 26.4, 'minerals': 124.0}
    assert r['build_charges'] == {'food': -350.0, 'minerals': -350.0}
    assert r['new_builds'][0]['what'] == 'building_clone_vats' and r['new_builds'][0]['planet'] == 'Seragoggh'
    assert r['new_builds'][0]['planet_automation'] is True
    assert r['unexplained'] == {}                                           # -321 - 26.4 + 350 = 2.6: explained


def test_interval_residual_and_finished_builds():
    vats = e.paid_items(_Snap('2371.03.15', {'1': VATS}))
    a = _rec('2371.01.15', {'minerals': 1000.0, 'influence': 100.0}, {'minerals': 10.0, 'influence': 3.0}, vats)
    b = _rec('2371.03.20', {'minerals': 1020.0, 'influence': 6.0}, {}, {})
    r = e.stock_interval(a, b)
    assert r['month_starts'] == 2
    assert r['builds_gone'][0]['progress_then'] == '0.0/360.0' and r['new_builds'] == []
    assert r['unexplained'] == {'influence': -100.0}                        # an outpost / decision: not a queued build
    assert 'minerals' not in r['unexplained']


def test_ledger_resets_on_load_and_time_travel(tmp_path, monkeypatch):
    p = tmp_path / 'stock_ledger.json'
    p.write_text('{}', 'utf-8')                                             # load_game clears state files this way
    monkeypatch.setattr(e, 'STOCK_LEDGER', p)
    state = {'net': {'food': 1.0, 'physics_research': 9.0}, 'monthly_trades_effect': {'food': -2.0}, 'stock': {'food': 5.0}}
    monkeypatch.setattr(e, 'economy_state', lambda s: state)
    recs = e.record_stock_ledger(_Snap('2371.05.01', {'1': VATS}))
    assert [r['date'] for r in recs] == ['2371.05.01'] and recs[0]['net'] == {'food': -1.0}
    e.record_stock_ledger(_Snap('2371.06.01', {}))
    state['stock'] = {'food': 7.0}
    recs = e.record_stock_ledger(_Snap('2371.06.01', {}))                   # same date: replaced
    assert [r['date'] for r in recs] == ['2371.05.01', '2371.06.01'] and recs[-1]['stock'] == {'food': 7.0}
    recs = e.record_stock_ledger(_Snap('2371.05.10', {}))                   # loaded an older save: the future is gone
    assert [r['date'] for r in recs] == ['2371.05.01', '2371.05.10']
    p.write_text('not json', 'utf-8')
    assert [r['date'] for r in e.record_stock_ledger(_Snap('2371.05.11', {}))] == ['2371.05.11']
    assert json.loads(p.read_text('utf-8'))['records'][0]['items'] == {}


def test_ledger_keeps_a_bounded_history(tmp_path, monkeypatch):
    monkeypatch.setattr(e, 'STOCK_LEDGER', tmp_path / 'l.json')
    monkeypatch.setattr(e, 'economy_state', lambda s: {'net': {}, 'monthly_trades_effect': {}, 'stock': {}})
    for i in range(e.STOCK_LEDGER_KEEP + 5):
        recs = e.record_stock_ledger(_Snap(f'{2300 + i // 12}.{i % 12 + 1:02d}.01', {}))
    assert len(recs) == e.STOCK_LEDGER_KEEP and recs[-1]['date'].startswith(str(2300 + (e.STOCK_LEDGER_KEEP + 4) // 12))


class _Ctx:
    def __init__(self, s):
        self.s = s

    def snapshot(self, max_age_s):
        return self.s

    def pipe(self):
        raise RuntimeError('no game')


def test_stock_changes_skips_quiet_intervals_and_lists_the_queue(tmp_path, monkeypatch):
    p = tmp_path / 'l.json'
    monkeypatch.setattr(e, 'STOCK_LEDGER', p)
    quiet = _rec('2371.01.10', {'food': 400.0}, {'food': 0.0}, {})
    p.write_text(json.dumps({'records': [quiet, dict(quiet, date='2371.02.10'), dict(quiet, date='2371.03.02')]}), 'utf-8')
    monkeypatch.setattr(e, 'economy_state', lambda s: {'net': {'food': 0.0}, 'monthly_trades_effect': {}, 'stock': {'food': 50.0}})
    r = e._stock_changes(_Ctx(_Snap('2371.04.01', {'1': VATS})))
    assert r['quiet_intervals_skipped'] == 2 and len(r['intervals']) == 1
    iv = r['intervals'][0]
    assert iv['from'] == '2371.03.02' and iv['build_charges'] == {'food': -350.0, 'minerals': -350.0}
    assert r['in_queue_now'][0]['what'] == 'building_clone_vats' and r['in_queue_now'][0]['progress'] == '0.0/360.0'
    r = e._stock_changes(_Ctx(_Snap('2371.04.01', {'1': VATS})), since='2371.01.31')
    assert [(i['from'], i['to'], i['month_starts']) for i in r['intervals']] == [('2371.01.10', '2371.04.01', 3)]
    assert 'refused' in e._stock_changes(_Ctx(_Snap('2371.04.01', {})), since='2300.01.01')
