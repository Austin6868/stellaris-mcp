"""Minister 2265 (campaign 9), two gaps:
- an option priced in resources (`resource_stockpile_compare`) came back `enabled: null`, so answer_event refused it without
  force although we could pay. It is decided from our stockpile, but only from an export taken just now.
- set_designation and the two automation actions worked and came back `confirmed: false`: nothing they change was compared."""
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import actions_automation, actions_core, actions_events, clausewitz, config, events_db  # noqa: E402


# ---- the stockpile ----

def trig(text):
    return clausewitz.parse_text(text)['t']


class Snap:
    def __init__(self, energy='1200'):
        self.c = {'0': {'government': {'authority': 'auth_democratic'}, 'modules': {'standard_economy_module': {
            'resources': {'energy': energy, 'minerals': '40'}}}},
            '5': {'government': {'authority': 'auth_imperial'}}}

    def player_country_id(self):
        return '0'

    def countries(self):
        return self.c

    def _section(self, key):
        return {}


def holds(text, facts):
    return events_db.trigger_holds(trig(text), facts, True, 'country_event')


@pytest.mark.parametrize('cond, want', [
    ('energy value >= 1000', True), ('energy value > 1200', False), ('energy value >= 1200', True),
    ('energy value < 1000', False), ('minerals value <= 40', True), ('alloys value >= 1', False)])
def test_a_price_is_decided_from_our_stock(cond, want):
    block = 't = { resource_stockpile_compare = { resource = %s } }' % cond
    assert holds(block, events_db.our_facts(Snap(), stockpile=True)) is want
    assert holds(block, events_db.our_facts(Snap())) is None             # an older snapshot: undecided


@pytest.mark.parametrize('inner', ['resource = energy value >= @price', 'resource = energy value >= 10 mult = trigger:x',
                                   'resource = energy value = 1000', 'value >= 10'])
def test_a_price_we_cannot_read_stays_undecided(inner):
    assert holds('t = { resource_stockpile_compare = { %s } }' % inner, events_db.our_facts(Snap(), stockpile=True)) is None


def test_another_country_is_never_judged_by_our_stock():
    block = 't = { from = { resource_stockpile_compare = { resource = energy value >= 1000 } } }'
    assert holds(block, events_db.our_facts(Snap(), stockpile=True)) is None


@pytest.fixture
def priced(monkeypatch, tmp_path):
    (tmp_path / 'events').mkdir()
    (tmp_path / 'events' / 'a.txt').write_text('''namespace = st
country_event = {
	id = st.1
	title = "Offer"
	desc = "Text"
	option = { name = "Pay" allow = { resource_stockpile_compare = { resource = energy value >= 1000 } } }
	option = { name = "Leave" }
}
country_event = { id = st.2 title = "Plain" desc = "Text" option = { name = "Ok" } }
''', encoding='utf-8')
    monkeypatch.setattr(config, 'GAME_DIR', tmp_path)
    monkeypatch.setattr(config, 'TRIGGER', 'pipe')
    for f in vars(events_db).values():
        if hasattr(f, 'cache_clear'):
            f.cache_clear()
    yield
    for f in vars(events_db).values():
        if hasattr(f, 'cache_clear'):
            f.cache_clear()


def popup(key, n):      # the game gave no list of shown options: the event script decides (shown_source 'script')
    return {'player_event_id': 9, 'key': key, 'n_options': n, 'option_keys': [f'o{i}' for i in range(n)], 'shown_options': None}


def test_only_an_event_with_a_price_asks_for_an_export(priced):
    assert events_db.asks_stockpile('st.1') is True
    assert events_db.asks_stockpile('st.2') is False and events_db.asks_stockpile('no.such') is False


@pytest.mark.parametrize('energy, want', [('1200', True), ('300', False)])
def test_list_popups_decides_the_price_from_a_new_export(priced, monkeypatch, energy, want):
    taken = []
    monkeypatch.setattr(actions_core, 'repin_fresh', lambda ctx: taken.append(1) or Snap(energy))
    monkeypatch.setattr(actions_events, '_snap_at_hand', lambda ctx: Snap('999999'))      # old: must not decide
    ctx = SimpleNamespace(pipe=lambda: SimpleNamespace(list_popups=lambda: {'ok': True, 'popups': [popup('st.1', 2)]}))
    o = actions_events._list_popups(ctx)['popups'][0]['options'][0]
    assert o.get('enabled', True) is want and taken      # the row names `enabled` only when it is not True


def test_a_failed_export_leaves_the_price_undecided(priced, monkeypatch):
    def fail(ctx):
        raise RuntimeError('no export')
    monkeypatch.setattr(actions_core, 'repin_fresh', fail)
    monkeypatch.setattr(actions_events, '_snap_at_hand', lambda ctx: Snap())
    ctx = SimpleNamespace(pipe=lambda: SimpleNamespace(list_popups=lambda: {'ok': True, 'popups': [popup('st.1', 2)]}))
    assert actions_events._list_popups(ctx)['popups'][0]['options'][0]['enabled'] is None


# ---- what the planet view sets ----

def colonies(designation='col_city', ticks=('a',), theirs='col_mining'):
    sections = {'planets': {'planet': {'3': {'owner': 0, 'colony': 1}, '4': {'owner': 0}, '70': {'owner': 5, 'colony': 9}}},
                'colony': {'1': {'final_designation': designation, 'automation': {'settings': list(ticks)}},
                           '9': {'final_designation': theirs}}}
    return SimpleNamespace(player_country_id=lambda: 0, country=lambda cid=None: ('0', {}),
                           _section=lambda k: sections.get(k, {}))


def changes(action, before, after):
    groups = actions_core._FACT_GROUPS_BY_ACTION.get(action)
    return actions_core._diff_facts(actions_core._facts(before, groups), actions_core._facts(after, groups))


@pytest.mark.parametrize('action', ['set_designation', 'set_planet_automation', 'set_planet_automation_setting'])
def test_a_colony_setting_is_a_change(action):
    ch = changes(action, colonies(), colonies('col_farming'))
    assert len(ch) == 1 and 'planet 3' in ch[0] and 'col_city' in ch[0] and 'col_farming' in ch[0]
    assert len(changes(action, colonies(), colonies(ticks=('a', 'b')))) == 1
    assert changes(action, colonies(ticks=('a', 'b')), colonies(ticks=('b', 'a'))) == []


def test_another_empire_s_colony_is_not_compared():
    assert changes('set_designation', colonies(), colonies(theirs='col_city')) == []


class AutoCtx:
    """Automation as the game reports it after the order; the save's own tick list."""
    def __init__(self, on, ticks=()):
        self.state, self.ticks = on, ticks

    def pipe(self):
        return self

    def request(self, op, **kw):
        return {'automation': self.state} if op == 'automation_state' else {'game_ok': True, 'output': 'ok'}

    def snapshot(self, max_age_s=0):
        return SimpleNamespace(_section=lambda k: {c: {'automation': {'settings': list(self.ticks)}} for c in ('1', '2')})


@pytest.fixture
def two(monkeypatch):
    monkeypatch.setattr(time, 'sleep', lambda s: None)
    monkeypatch.setattr(actions_automation, '_our_colonies', lambda s: [(3, {}, '1'), (4, {}, '2')])


def test_the_automation_switch_is_read_back(two):
    run = actions_automation._set_planet_automation
    assert 'read_back_confirmed' in run(AutoCtx({'1': 1, '2': 0}), True, planet_id=3)
    assert 'read_back_confirmed' not in run(AutoCtx({'1': 1, '2': 0}), False, planet_id=3)
    assert 'read_back_confirmed' not in run(AutoCtx({'1': 1, '2': 0}), True, all=True)      # one of two did not take it
    assert 'read_back_confirmed' in run(AutoCtx({'1': 0, '2': 0}), False, all=True)


def test_an_automation_tick_is_read_back(two):
    run, key = actions_automation._set_planet_automation_setting, 'planet_automation_crime'
    assert 'read_back_confirmed' in run(AutoCtx({}, [key]), key, True, planet_id=4)
    assert 'read_back_confirmed' not in run(AutoCtx({}, [key]), key, False, planet_id=4)
    assert 'read_back_confirmed' in run(AutoCtx({}), key, False, all=True)
