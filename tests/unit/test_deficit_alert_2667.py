"""Minister 2667.10: a rare crystals deficit reached deficit_third (energy weapons -70%, job output -15%, sensors -2) and no
hook line said so; fleets lost power with no battle. The hook gets a [Resource deficit] block, collect() a HIGH
alert_deficit_situation, war_map a non-ALERT note naming the ship penalties."""
from __future__ import annotations

import pytest

from stellaris_mcp import actions_alerts, actions_economy, actions_government

STAGES = [
    {'stage': 'deficit_first', 'end': 25, 'modifier': {'planet_jobs_produces_mult': '-0.05',
                                                       'weapon_type_energy_weapon_damage_mult': '-0.3', 'ship_sensor_range_add': '-1'},
     'triggered': []},
    {'stage': 'deficit_second', 'end': 50, 'modifier': {'planet_jobs_produces_mult': '-0.1',
                                                        'weapon_type_energy_weapon_damage_mult': '-0.5', 'ship_sensor_range_add': '-1'},
     'triggered': []},
    {'stage': 'deficit_third', 'end': 75, 'modifier': {'planet_jobs_produces_mult': '-0.15',
                                                       'weapon_type_energy_weapon_damage_mult': '-0.7', 'ship_sensor_range_add': '-2'},
     'triggered': [{'potential': {'has_civic': 'civic_never_here'}, 'modifier': {'army_damage_mult': -0.5}},
                   {'potential': None, 'modifier': {'planet_artisans_produces_mult': -0.1}}]},
    {'stage': 'deficit_fourth', 'end': 100, 'modifier': {'planet_jobs_produces_mult': '-0.2'}, 'triggered': []},
]
DEFS = {'situation_rare_crystals_deficit': {
    'stages': STAGES,
    'approaches': [{'name': 'deficit_approach_do_nothing', 'modifier': None},
                   {'name': 'deficit_approach_recycling', 'modifier': {'planet_structures_cost_mult': '0.5'}}]}}


class _CT:
    def block(self, pot):
        return False  # the civic in the first triggered modifier is not ours


class _Snap:
    date = '2667.10.01'

    def __init__(self, situations):
        self._sits = situations

    def player_country_id(self):
        return 0

    def _section(self, name):
        return {'situations': self._sits} if name == 'situations' else {}


def _state(stock, net, trades=None):
    return {'stock': stock, 'net': net, 'monthly_trades_effect': trades or {}}


@pytest.fixture(autouse=True)
def _defs(monkeypatch):
    monkeypatch.setattr(actions_government, '_situation_defs', lambda: DEFS)
    monkeypatch.setattr(actions_government, '_CountryTriggers', lambda s: _CT())


def _crystal_sit(stage=2, progress=65, rate=4.2, approach='deficit_approach_recycling', country=0):
    return {'7': {'type': 'situation_rare_crystals_deficit', 'country': country, 'stage': stage, 'progress': progress,
                  'last_month_progress': rate, 'approach': approach}}


def test_deficit_resource_names():
    assert actions_alerts.deficit_resource('situation_mineral_deficit') == 'minerals'
    assert actions_alerts.deficit_resource('situation_rare_crystals_deficit') == 'rare_crystals'
    assert actions_alerts.deficit_resource('situation_consumer_goods_deficit') == 'consumer_goods'
    assert actions_alerts.deficit_resource('situation_revolt') is None


def test_active_deficit_row_names_stage_penalties_and_fleet_cut(monkeypatch):
    monkeypatch.setattr(actions_economy, 'economy_state', lambda s: _state({'rare_crystals': 0}, {'rare_crystals': -156}))
    rows = actions_alerts.deficit_situations(_Snap(_crystal_sit()))
    assert len(rows) == 1
    d = rows[0]
    assert d['resource'] == 'rare_crystals' and d['stage'] == 'deficit_third' and d['stage_no'] == 3
    assert d['stage_end'] == 75 and d['months_to_next'] == pytest.approx(2.4, abs=0.1)
    assert d['military_penalties'] == {'weapon_type_energy_weapon_damage_mult': -0.7, 'ship_sensor_range_add': -2.0}
    # the triggered modifier whose potential is false for us is not a penalty; the unconditional one is
    mods = [p['modifier'] for p in d['penalties']]
    assert {'army_damage_mult': -0.5} not in mods and {'planet_artisans_produces_mult': -0.1} in mods
    assert d['approach_modifier'] == {'planet_structures_cost_mult': 0.5}
    t = d['text']
    assert 'weapon_type_energy_weapon_damage_mult -70%' in t and 'FLEETS:' in t and 'stage 3/4 deficit_third' in t
    assert 'actual deficit' in t and 'planet_structures_cost_mult +50%' in t


def test_recovery_and_stock_trend_texts(monkeypatch):
    monkeypatch.setattr(actions_economy, 'economy_state',
                        lambda s: _state({'rare_crystals': 0}, {'rare_crystals': -10}, {'rare_crystals': 30}))
    d = actions_alerts.deficit_situations(_Snap(_crystal_sit(rate=-5)))[0]
    assert d['net'] == 20 and 'falls 5 a month' in d['trend'] and d['months_to_next'] is None
    monkeypatch.setattr(actions_economy, 'economy_state', lambda s: _state({'rare_crystals': 500}, {'rare_crystals': -50}))
    d = actions_alerts.deficit_situations(_Snap(_crystal_sit(rate=-1)))[0]
    assert 'progress -1 a month' in d['trend'] and '~10 months' in d['trend']
    assert d['months_to_end'] is None and 'grows again' in d['trend']


def test_end_eta(monkeypatch):
    # minister 2667.11: progress 65 at -5 a month -> ends in ~13 months, back to deficit_second (ends at 50) in ~3
    monkeypatch.setattr(actions_economy, 'economy_state',
                        lambda s: _state({'rare_crystals': 0}, {'rare_crystals': -10}, {'rare_crystals': 30}))
    d = actions_alerts.deficit_situations(_Snap(_crystal_sit(rate=-5)))[0]
    assert d['months_to_end'] == 13 and d['months_to_lower_stage'] == 3
    assert 'ends in ~13 months' in d['trend'] and 'back to deficit_second in ~3' in d['trend']
    d = actions_alerts.deficit_situations(_Snap(_crystal_sit(stage=0, progress=10, rate=-5)))[0]
    assert d['months_to_end'] == 2 and d['months_to_lower_stage'] is None
    # a stock that outlasts the progress: -1 a month ends the situation first
    monkeypatch.setattr(actions_economy, 'economy_state', lambda s: _state({'rare_crystals': 500}, {'rare_crystals': -50}))
    d = actions_alerts.deficit_situations(_Snap(_crystal_sit(stage=0, progress=8, rate=-1)))[0]
    assert d['months_to_end'] == 8 and 'ends in ~8 months before the stock runs out' in d['trend']


def test_other_countries_and_other_situations_ignored(monkeypatch):
    monkeypatch.setattr(actions_economy, 'economy_state', lambda s: _state({}, {}))
    sits = dict(_crystal_sit(country=3))
    sits['8'] = {'type': 'situation_revolt', 'country': 0, 'stage': 0, 'progress': 10}
    assert actions_alerts.deficit_situations(_Snap(sits)) == []


def test_hook_block_lists_deficit_and_zero_strategic_stock(monkeypatch):
    monkeypatch.setattr(actions_economy, 'economy_state', lambda s: _state(
        {'rare_crystals': 0, 'volatile_motes': 0, 'exotic_gases': 0.4},
        {'rare_crystals': -156, 'volatile_motes': 2, 'exotic_gases': -3}))
    txt = actions_alerts.deficit_text(_Snap(_crystal_sit()))
    lines = txt.splitlines()
    assert lines[0].startswith('[Resource deficit] snapshot 2667.10.01')
    assert len(lines) == 3
    assert 'rare_crystals deficit (situation 7)' in lines[1]
    # exotic gases: stock 0, negative net, no situation yet; volatile motes: positive net -> not listed; crystals: has one
    assert lines[2].startswith('  ! exotic_gases: stock 0') and 'volatile_motes' not in txt


def test_hook_block_empty_without_deficits(monkeypatch):
    monkeypatch.setattr(actions_economy, 'economy_state', lambda s: _state({'rare_crystals': 100}, {'rare_crystals': 5}))
    assert actions_alerts.deficit_text(_Snap({})) == ''


def test_war_map_note_only_for_ship_penalties(monkeypatch):
    monkeypatch.setattr(actions_economy, 'economy_state', lambda s: _state({'rare_crystals': 0}, {'rare_crystals': -156}))
    note = actions_alerts.deficit_fleet_note(_Snap(_crystal_sit()))
    assert note.startswith('NOTE fleet power is cut by resource deficits') and 'ALERT' not in note
    assert 'weapon_type_energy_weapon_damage_mult -70%' in note
    # stage 4 of this fake has no ship modifier -> no note
    assert actions_alerts.deficit_fleet_note(_Snap(_crystal_sit(stage=3, progress=80))) == ''


def test_war_map_lines_show_the_note_without_alert():
    from stellaris_mcp import actions_war
    m = {'at_war': True, 'alerts': [], 'deficit_note': 'NOTE fleet power is cut by resource deficits (not by battle): x'}
    assert m['deficit_note'] in actions_war.war_map_lines(m)


def test_alert_registered_as_important_and_covered():
    assert 'alert_deficit_situation' in actions_alerts.IMPORTANT
    assert actions_alerts.ALERT_COVERAGE['alert_deficit_situation'][0] == 'derived'


def test_hook_kind_is_loud():
    import importlib.util
    import pathlib
    p = pathlib.Path(__file__).resolve().parents[2] / 'tools' / 'watchlist.py'
    spec = importlib.util.spec_from_file_location('watchlist_tool_2667', p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod._kind_of('[Resource deficit] snapshot 2667.10.01 (x)')[1] == 'deficit alert'
    assert '[Resource deficit] snapshot'.startswith(mod._LOUD)
