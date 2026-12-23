"""Tool gaps the minister reported at 2382.09 (campaign 9):
(a) the tick's VICTORY line cut the economy breakdown off before computed_last_month / saved_minus_last_month;
(b) the standing minerals buy was skipped 2382.05-07 (trade ~845 against ~900 of buys) and the tick never said so;
(c) strategic resources were missing from the tick's balance lines;
(d) nothing explained why artisans slowed down while minerals stood at 0 (the deficit situation's triggered_modifier
    stage penalties were not read)."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))
sys.path.insert(0, str(ROOT / '.claude' / 'skills' / 'stellaris-minister' / 'scripts'))

from stellaris_mcp import actions_alerts, actions_government, actions_market, config  # noqa: E402

import tick_lib  # noqa: E402
import test_monthly_trades_net as mt  # noqa: E402


# ---------------------------------------------------------------- (a)
VICTORY = {'snapshot_date': '2382.09.01', 'years_left': 17.7, 'known_rivals': [{'country_id': 4, 'rank': 1, 'score': 31000.0}],
           'us': {'rank': 3, 'score': 20000.0, 'points': {'economy': 5000.0, 'colonies': 2500.0},
                  'economy_breakdown': {'saved_economy_power': 5000.0, 'computed': 5100.0, 'computed_last_month': 5010.0,
                                        'saved_minus_last_month': -10.0, 'compare': 'x' * 300, 'points': {'energy': 1.0}},
                  'history': {'since_previous': {'from': '2382.08.01', 'score': 12.0}}}}


def test_victory_line_keeps_the_last_month_comparison():
    line = [x for x in tick_lib._diplomacy({'victory': VICTORY}) if x.startswith('VICTORY')][0]
    for want in ('rank 3', 'score 20000', 'computed_last_month 5010', 'saved_minus_last_month -10', 'years_left 17.7',
                 "'score': 12.0"):
        assert want in line, (want, line)
    assert 'x' * 50 not in line  # the long compare text stays out


# ---------------------------------------------------------------- (b)
class _SkipSnap(mt._Snap):
    """Minerals (order 1) ran this month but not last month."""

    def country(self, cid=None):
        last = dict(mt.BUDGET, trade_balance={'monthly_trades': {k: v for k, v in mt.DONE.items() if k != 'minerals'}})
        return '0', {'budget': {'current_month': mt.BUDGET, 'last_month': last},
                     'modules': {'standard_economy_module': {'resources': {'trade': '104.07', 'energy': '255.3'}}}}


def _prices(tmp_path, monkeypatch, units):
    p = tmp_path / 'trade_order_prices.json'
    p.write_text(json.dumps({k: {'date': '2207.01.01', 'unit': u} for k, u in units.items()}), encoding='utf-8')
    monkeypatch.setattr(actions_alerts, 'TRADE_ORDER_PRICES', p)
    monkeypatch.setattr(actions_alerts, 'new_trade_order_ids', lambda s, **k: set())
    monkeypatch.setattr(actions_market, 'UNEXPLAINED_SKIPS', tmp_path / 'skips.jsonl')


def test_order_skipped_last_month_is_listed(tmp_path, monkeypatch):
    _prices(tmp_path, monkeypatch, {})
    rows = actions_market.skipped_last_month_trades(_SkipSnap())
    assert [r['resource'] for r in rows] == ['minerals']
    assert rows[0]['ids'] == [1] and rows[0]['last_month'] == 0 and 'last month' in rows[0]['text']
    # an order that is unfilled this month is reported there, not twice
    assert actions_market.skipped_last_month_trades(mt._Snap()) == []


def test_young_order_is_not_called_skipped_last_month(tmp_path, monkeypatch):
    _prices(tmp_path, monkeypatch, {})
    seen = {}
    def fresh(s, grace_days=None):
        seen['grace'] = grace_days
        return {'1'}
    monkeypatch.setattr(actions_alerts, 'new_trade_order_ids', fresh)
    assert actions_market.skipped_last_month_trades(_SkipSnap()) == []
    assert seen['grace'] and seen['grace'] > actions_alerts.NEW_ORDER_GRACE_DAYS


def test_buy_budget_says_when_the_trade_value_is_short(tmp_path, monkeypatch):
    # buys: 1 minerals 30 x 2 = 60, 4 / 5 alloys 5 x 4 = 20 each, 6 consumer goods 5 x 3 = 15 -> 115 > 104.07
    _prices(tmp_path, monkeypatch, {'1': 2.0, '4': 4.0, '5': 4.0, '6': 3.0})
    b = actions_market.monthly_buy_budget(mt._Snap())
    assert b['trade_stock'] == 104.1 and b['buys_cost_est'] == 115.0 and b['unpriced_ids'] == [] and b['short'] is True
    # executed buys 30 x 2 + 10 x 4 = 100 = what the game charged: execution factor 1.0
    _prices(tmp_path, monkeypatch, {'1': 2.0, '4': 4.0, '5': 4.0, '6': 0.5})
    b = actions_market.monthly_buy_budget(mt._Snap())
    assert b['buy_factor'] == 1.0 and b['buys_cost_est'] == 102.5 and b['short'] is False
    assert b['tight'] is True and b['stale_price_ids'] == [1, 4, 5, 6]   # only first prices: stale, no headroom


def test_buy_budget_without_prices_uses_this_months_spend(tmp_path, monkeypatch):
    _prices(tmp_path, monkeypatch, {})
    b = actions_market.monthly_buy_budget(mt._Snap())
    assert b['unpriced_ids'] == [1, 4, 5, 6] and b['buys_cost_est'] == 100.0  # trade_expenses.monthly_trades.trade


def test_list_monthly_trades_carries_both():
    src = (ROOT / 'mcp_server' / 'stellaris_mcp' / 'actions_market.py').read_text(encoding='utf-8')
    assert "'skipped_last_month': skipped_last_month_trades(s)" in src and "'buy_budget': monthly_buy_budget(s)" in src


TRADES = {'trades': [], 'unfilled': [],
          'skipped_last_month': [{'ids': [55], 'resource': 'minerals', 'ordered': 64.0, 'last_month': 0.0, 'this_month': 0.0,
                                  'text': 'buy 64 minerals (order 55) ran +0 last month'}],
          'buy_budget': {'trade_stock': 845.0, 'buys_cost_est': 900.0, 'unpriced_ids': [], 'short': True}}
SUMMARY = {'stockpile': {'minerals': 72.0}, 'monthly_net': {'minerals': -30.0}}


def test_tick_alerts_on_last_months_skip_and_a_short_trade_value():
    al = {a['key']: a for a in tick_lib.alerts({'trades': TRADES, 'summary': SUMMARY})}
    assert 'order_skipped_last_month:minerals' in al
    assert 'minerals 72' in al['order_skipped_last_month:minerals']['text']
    assert 'trade_short_for_buys' in al and '845' in al['trade_short_for_buys']['text'] and '900' in al['trade_short_for_buys']['text']
    ok = dict(TRADES, skipped_last_month=[], buy_budget=dict(TRADES['buy_budget'], short=False))
    keys = [a['key'] for a in tick_lib.alerts({'trades': ok, 'summary': SUMMARY})]
    assert 'trade_short_for_buys' not in keys and not any(k.startswith('order_skipped') for k in keys)


def test_tick_economy_lines_and_diff_name_the_skip():
    lines = tick_lib._economy({'summary': SUMMARY, 'trades': TRADES, 'growth': {}, 'deficits': {}})
    assert any(x.startswith('  SKIPPED LAST MONTH') for x in lines)
    assert any(x.startswith('  TRADE SHORT') for x in lines)
    old = tick_lib.facts({'trades': dict(TRADES, skipped_last_month=[], buy_budget={'short': False})})
    new = tick_lib.facts({'trades': TRADES})
    d = tick_lib.diff_facts(old, new)
    assert any('monthly order skipped' in x and 'minerals' in x for x in d)
    assert any('trade value under the monthly buys' in x for x in d)


# ---------------------------------------------------------------- (c)
def test_strategic_resources_get_balance_lines():
    e = {'stockpile': {'energy': 5.0, 'rare_crystals': 120.0, 'zro': 0.0, 'physics_research': 300.0},
         'monthly_net': {'rare_crystals': -2.5, 'volatile_motes': 1.0, 'physics_research': 100.0}}
    lines = tick_lib._economy({'summary': e, 'trades': {}, 'growth': {}, 'deficits': {}})
    assert '  rare_crystals: 120 (-2.5/mo)' in lines
    assert '  volatile_motes: 0 (+1.0/mo)' in lines
    assert not any(x.startswith('  zro') or x.startswith('  physics_research') for x in lines)


# ---------------------------------------------------------------- (d)
SIT = b"""@stage_1_workforce_penalty = -0.33
situation_mineral_deficit = {
    stages = {
        deficit_first = {
            end = 25
            triggered_modifier = {
                potential = { owner = { is_hive_empire = yes } }
                modifier = { pop_calculator_physicist_bonus_workforce_mult = @stage_1_workforce_penalty }
            }
            triggered_modifier = {
                potential = { owner = { country_uses_consumer_goods = yes is_gestalt = no is_catalytic_empire = no } }
                modifier = { pop_artisan_bonus_workforce_mult = @stage_1_workforce_penalty }
            }
            triggered_modifier = {
                potential = { owner = { is_gestalt = no is_catalytic_empire = no } }
                pop_foundry_bonus_workforce_mult = @stage_1_workforce_penalty
            }
            triggered_modifier = {
                potential = { owner = { is_lithoid_empire = yes } }
                modifier = { bonus_pop_growth_mult = -0.2 }
            }
            modifier = { planet_pop_assembly_reduction = 0.1 }
        }
    }
}
"""


class _CSnap:
    def country(self, cid=None):
        return '0', {'government': {'authority': 'auth_democratic', 'civics': ['civic_idealistic_foundation']},
                     'budget': {'current_month': {'expenses': {'pop_category_workers': {'consumer_goods': '40'}}}}}


def _defs(tmp_path, monkeypatch):
    d = tmp_path / 'common' / 'situations'
    d.mkdir(parents=True)
    (d / '02_deficit_situations.txt').write_bytes(SIT)
    monkeypatch.setattr(config, 'GAME_DIR', tmp_path)
    monkeypatch.setattr(actions_government, '_SITUATION_DEFS', {})
    return actions_government._situation_defs()


def test_triggered_stage_modifiers_are_read_with_their_variables(tmp_path, monkeypatch):
    st = _defs(tmp_path, monkeypatch)['situation_mineral_deficit']['stages'][0]
    mods = [t['modifier'] for t in st['triggered']]
    assert {'pop_artisan_bonus_workforce_mult': -0.33} in mods
    assert {'pop_foundry_bonus_workforce_mult': -0.33} in mods  # written without a modifier block
    assert {'pop_calculator_physicist_bonus_workforce_mult': -0.33} in mods


def test_stage_effects_say_which_apply_to_us(tmp_path, monkeypatch):
    st = _defs(tmp_path, monkeypatch)['situation_mineral_deficit']['stages'][0]
    eff = actions_government._stage_effects(st, actions_government._CountryTriggers(_CSnap()))
    by = {next(iter(e['modifier'])): e['applies'] for e in eff}
    assert by['pop_artisan_bonus_workforce_mult'] is True
    assert by['pop_foundry_bonus_workforce_mult'] is True
    assert by['pop_calculator_physicist_bonus_workforce_mult'] is False
    assert by['bonus_pop_growth_mult'] is None          # lithoid: not decided here
    assert by['planet_pop_assembly_reduction'] is True  # the plain stage modifier


def test_list_situations_has_a_light_mode():
    src = (ROOT / 'mcp_server' / 'stellaris_mcp' / 'actions_government.py').read_text(encoding='utf-8')
    assert "'approaches': 'false =" in src and "'stage_effects'" in src
    assert tick_lib.CALLS['situations'] == ('run_action', {'name': 'list_situations', 'params': {'approaches': False}})
    assert 'situations' in tick_lib.DOMAIN_CALLS['economy']


SITS = {'situations': [{'situation_id': 7, 'type': 'situation_mineral_deficit', 'stage': 0, 'stage_key': 'deficit_first',
                        'progress': 22.0, 'last_month_change': 3.0, 'stage_ends_at': 25.0,
                        'stage_effects': [{'modifier': {'pop_artisan_bonus_workforce_mult': -0.33}, 'applies': True},
                                          {'modifier': {'pop_foundry_bonus_workforce_mult': -0.33}, 'applies': True},
                                          {'modifier': {'pop_calculator_physicist_bonus_workforce_mult': -0.33}, 'applies': False}]},
                       {'situation_id': 8, 'type': 'situation_something_else', 'stage': 1, 'progress': 40.0, 'stage_effects': []}]}


def test_tick_names_the_jobs_a_deficit_slows():
    al = {a['key']: a for a in tick_lib.alerts({'situations': SITS})}
    t = al['deficit_situation:situation_mineral_deficit']['text']
    assert 'artisan workforce -33%' in t and 'foundry workforce -33%' in t and 'physicist' not in t
    assert '22' in t and 'income >= 0' in t
    assert not any('something_else' in k for k in al)
    lines = tick_lib._economy({'summary': {}, 'trades': {}, 'growth': {}, 'deficits': {}, 'situations': SITS})
    assert any(x.startswith('DEFICIT SITUATIONS') and 'artisan workforce -33%' in x for x in lines)
