"""Which options a popup shows, when the game never told us (minister 2235.08.04, popup 202 first_contact_critters.15:
`shown_known: false`, every ethic variant listed, and answer_event refused with "it was opened before this core loaded"
although it was opened minutes earlier - first-contact windows do not pass the hooked window factory). Fallback: each
option's own `trigger` / `allow`, decided from the event script for our country; undecided stays undecided."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))
sys.path.insert(0, str(ROOT / 'tools'))

from stellaris_mcp import actions_events, config, events_db, localisation  # noqa: E402

EVENTS = '''
namespace = fb
first_contact_event = {
	id = fb.15
	title = fb.15.name
	desc = fb.15.desc
	option = { name = fb.15.spirit trigger = { owner = { is_spiritualist_fb = yes } } }
	option = { name = fb.15.mat trigger = { owner = { is_materialist_fb = yes } } }
	option = { name = fb.15.other trigger = { owner = { NOR = { is_spiritualist_fb = yes is_materialist_fb = yes } } } }
	option = { name = fb.15.tip trigger = { custom_tooltip = { fail_text = fb.15.fail owner = { is_materialist_fb = yes } } } }
	option = { name = fb.15.pay allow = { owner = { resource_stockpile_compare = { resource = energy value >= 100 } } } }
	option = { name = fb.15.fleet trigger = { from = { is_ship_class = shipclass_military } } }
	option = { name = fb.15.leave }
}
country_event = {
	id = fb.20
	title = fb.20.name
	desc = fb.20.desc
	option = { name = fb.20.a trigger = { has_ethic = ethic_materialist } }
	option = { name = fb.20.b exclusive_trigger = { has_ethic = ethic_xenophobe } }
}
country_event = {
	id = fb.30
	title = fb.30.name
	desc = fb.30.desc
	option = { name = fb.30.never trigger = { always = no } }
	option = { name = fb.30.ok trigger = { always = yes } }
}
country_event = {
	id = fb.40
	title = fb.40.name
	desc = fb.40.desc
	option = { name = fb.40.bad trigger = { has_ethic = ethic_materialist } add_modifier = { modifier = machine_empire_inoculations days = -1 } }
}
'''
LOC = '''l_english:
 fb.15.name:0 "Critters"
 fb.15.desc:0 "They drift."
 fb.15.spirit:0 "A sign."
 fb.15.mat:0 "Study them."
 fb.15.other:0 "Curious."
 fb.15.tip:0 "Dissect one."
 fb.15.fail:0 "Needs materialists."
 fb.15.pay:0 "Feed them."
 fb.15.fleet:0 "Open fire."
 fb.15.leave:0 "Leave them."
 fb.20.name:0 "Two"
 fb.20.desc:0 "Two."
 fb.20.a:0 "A."
 fb.20.b:0 "B."
 fb.30.name:0 "Note"
 fb.30.desc:0 "Note."
 fb.30.never:0 "Never."
 fb.30.ok:0 "OK."
 fb.40.name:0 "Bad"
 fb.40.desc:0 "Bad."
 fb.40.bad:0 "Take it."
'''
SCRIPTED = '''
is_spiritualist_fb = { OR = { has_ethic = ethic_spiritualist has_ethic = ethic_fanatic_spiritualist } }
is_materialist_fb = { OR = { has_ethic = ethic_materialist has_ethic = ethic_fanatic_materialist } }
'''


@pytest.fixture
def game(tmp_path, monkeypatch):
    (tmp_path / 'common' / 'scripted_triggers').mkdir(parents=True)
    (tmp_path / 'common' / 'scripted_triggers' / '00_fb.txt').write_text(SCRIPTED, encoding='utf-8')
    (tmp_path / 'events').mkdir()
    (tmp_path / 'events' / 'fb_events.txt').write_text(EVENTS, encoding='utf-8')
    (tmp_path / 'localisation' / 'english').mkdir(parents=True)
    (tmp_path / 'localisation' / 'english' / f'fb_l_{config.LANGUAGE}.yml').write_text(LOC, encoding='utf-8-sig')
    monkeypatch.setattr(config, 'GAME_DIR', tmp_path)
    caches = (events_db._index, events_db.get, events_db._scripted_triggers, events_db._scripted_loc,
              events_db._defined_text, localisation.table)
    for c in caches:
        c.cache_clear()
    yield
    for c in caches:
        c.cache_clear()


def _facts(*ethics):
    return events_db.country_facts({'government': {'authority': 'auth_democratic'},
                                    'ethos': {'ethics': {'_values': list(ethics)}}})


def _popup(event, n, pid=202, shown=None):
    return {'player_event_id': pid, 'key': event, 'n_options': n,
            'option_keys': [f'{event}.option.{i}' for i in range(n)], 'shown_options': shown}


MAT = ('ethic_fanatic_materialist', 'ethic_xenophile')


def test_option_state_decides_each_trigger_for_our_country(game):
    d = events_db.get('fb.15')
    st = [events_db.option_state(d, i, _facts(*MAT)) for i in range(7)]
    assert [s['shown'] for s in st] == [False, True, False, True, True, None, True]
    assert [s['enabled'] for s in st] == [True, True, True, True, None, True, True]
    spirit = [events_db.option_state(d, i, _facts('ethic_spiritualist'))['shown'] for i in range(4)]
    assert spirit == [True, False, False, False]
    # no facts: an option without a trigger is still shown, one with a trigger is undecided
    none = [events_db.option_state(d, i, None)['shown'] for i in range(7)]
    assert none == [None, None, None, None, True, None, True]
    assert events_db.option_state(d, 99, _facts(*MAT)) == {'shown': None, 'enabled': None}


def test_always_is_decided_at_any_scope(game):
    d = events_db.get('fb.30')
    assert [events_db.option_state(d, i, _facts(*MAT))['shown'] for i in range(2)] == [False, True]


def test_exclusive_trigger_decides_its_own_option_only(game):
    """2026-12-18: an exclusive option is shown when its exclusive_trigger and its trigger hold. How a holding exclusive
    option hides the others was not checked against the game (TODO(RE)): a plain option stays undecided then."""
    d = events_db.get('fb.20')
    assert [events_db.option_state(d, i, _facts(*MAT))['shown'] for i in range(2)] == [False, False]
    assert [events_db.option_state(d, i, _facts('ethic_xenophobe'))['shown'] for i in range(2)] == [None, True]
    assert events_db.option_state(d, 0, _facts('ethic_materialist'))['shown'] is True


def test_option_rows_carry_the_condition_as_text_and_stay_json(game):
    import json
    d = events_db.get('fb.15')
    json.dumps(d)
    assert 'is_spiritualist_fb = yes' in d['options'][0]['trigger']
    assert 'is_materialist_fb = yes' in d['options'][3]['trigger']      # inside custom_tooltip: still the condition
    assert 'resource_stockpile_compare' in d['options'][4]['allow']
    assert 'trigger' not in d['options'][6] and 'allow' not in d['options'][6]


def test_popup_row_falls_back_to_the_script_when_the_game_gave_no_list(game):
    v = actions_events._popup_view(_popup('fb.15', 7), _facts(*MAT))
    assert v['shown_source'] == 'script'
    assert [o['index'] for o in v['options']] == [1, 3, 4, 5, 6]         # decided-False options are dropped
    by = {o['index']: o for o in v['options']}
    assert by[1]['shown'] is True and by[5]['shown'] is None
    assert v['shown_known'] is False                                     # option 5 is undecided
    assert 'is_ship_class' in by[5]['trigger']                           # ... and says what it depends on
    assert by[4]['enabled'] is None and 'resource_stockpile_compare' in by[4]['allow']
    assert 'enabled' not in by[1]
    # every option, the hidden ones marked, for the answer action
    full = actions_events._popup_view(_popup('fb.15', 7), _facts(*MAT), keep_hidden=True)
    assert [o['shown'] for o in full['options']] == [False, True, False, True, True, None, True]


def test_popup_row_is_known_when_every_option_is_decided(game):
    v = actions_events._popup_view(_popup('fb.30', 2), _facts(*MAT))
    assert v['shown_known'] is True and v['shown_source'] == 'script'
    assert [o['index'] for o in v['options']] == [1]


def test_the_games_own_list_wins_over_the_script(game):
    v = actions_events._popup_view(_popup('fb.15', 7, shown=[0, 6]), _facts(*MAT))
    assert v['shown_known'] is True and v['shown_source'] == 'game'
    assert [o['index'] for o in v['options']] == [0, 6]
    assert 'trigger' not in v['options'][0]


def test_popup_row_without_an_event_definition_stays_unknown(game):
    v = actions_events._popup_view(_popup('nowhere.1', 2), _facts(*MAT))
    assert v['shown_known'] is False and v['shown_source'] is None
    assert [o['shown'] for o in v['options']] == [None, None]


def test_watcher_lists_only_the_options_the_script_shows(game, monkeypatch):
    import watch_events
    monkeypatch.setattr(watch_events, 'our_facts', lambda: _facts(*MAT))
    monkeypatch.setattr(watch_events, 'our_snapshot', lambda: None)
    e = watch_events.describe(_popup('fb.30', 2))
    assert e['shown_known'] is True and e['shown_source'] == 'script' and [o['index'] for o in e['options']] == [1]
    e = watch_events.describe(_popup('fb.15', 7))
    assert e['shown_known'] is False and [o['index'] for o in e['options']] == [1, 3, 4, 5, 6]
    assert e['options'][3]['shown'] is None and 'is_ship_class' in e['options'][3]['trigger']
    e = watch_events.describe(_popup('fb.15', 7, shown=[0, 6]))
    assert e['shown_known'] is True and e['shown_source'] == 'game' and [o['index'] for o in e['options']] == [0, 6]


def test_watcher_takes_the_events_the_core_really_sends(game, monkeypatch):
    """The core's popup event and the watcher's own catch-up row carry no option count and no option keys (only
    player_event_id, key, shown_options, repeat, seq...): the watcher fills them from the event definition
    (2026-12-18: the first version read p['n_options'] and would have died on every popup)."""
    import watch_events
    monkeypatch.setattr(watch_events, 'our_facts', lambda: _facts(*MAT))
    monkeypatch.setattr(watch_events, 'our_snapshot', lambda: None)
    wire = {'seq': 7, 'tick_ms': 1, 'player_event_id': 202, 'repeat': False, 'readable': True, 'caller_rva': 1,
            'key': 'fb.30', 'shown_options': None}
    e = watch_events.describe(wire)
    assert e['shown_source'] == 'script' and [o['index'] for o in e['options']] == [1]
    e = watch_events.describe({'player_event_id': 203, 'key': 'fb.15', 'shown_options': [0, 6]})
    assert e['shown_source'] == 'game' and [o['index'] for o in e['options']] == [0, 6]
    e = watch_events.describe({'player_event_id': 204, 'key': 'no.such.event', 'shown_options': None})
    assert e['event'] == 'no.such.event' and 'options' not in e


class _Snap:
    """Just enough of a snapshot for events_db.our_facts / text_scope: our country with the given ethics."""
    player_id = 0

    def __init__(self, ethics):
        self._c = {'government': {'authority': 'auth_democratic'}, 'ethos': {'ethics': {'_values': list(ethics)}}}


class _Ctx:
    def __init__(self, pops, facts, monkeypatch):
        self.pops, self.calls, self.console = pops, [], []
        monkeypatch.setattr(events_db, 'our_facts', lambda snap, **kw: facts)
        monkeypatch.setattr(events_db, 'text_scope', lambda *a, **k: None)

    def snapshot(self, max_age_s=None):
        return object()

    def pipe(self):
        return self

    def list_popups(self):
        return {'ok': True, 'popups': self.pops}

    def request(self, op, **kw):
        return {'ok': True, 'paused': True}

    def exec_console(self, cmd):
        self.console.append(cmd)
        return {'ok': True}

    def answer_event(self, pid, idx, force=False):
        self.calls.append((pid, idx, force))
        return {'ok': True, 'game_ok': True, 'output': 'ok'}


@pytest.fixture
def no_sleep(monkeypatch):
    import time
    monkeypatch.setattr(time, 'sleep', lambda s: None)


def test_answer_goes_through_when_the_script_shows_the_option(game, monkeypatch, no_sleep):
    ctx = _Ctx([_popup('fb.15', 7)], _facts(*MAT), monkeypatch)
    r = actions_events._answer_event(ctx, 202, 1)
    assert r['ok'] and ctx.calls == [(202, 1, True)]        # the native "shown" list is unknown: the tool has checked
    assert r['shown_source'] == 'script'
    ctx.calls.clear()
    assert actions_events._answer_event(ctx, 202, 'Leave them')['ok'] and ctx.calls == [(202, 6, True)]


def test_answer_refuses_an_option_the_script_hides(game, monkeypatch, no_sleep):
    ctx = _Ctx([_popup('fb.15', 7)], _facts(*MAT), monkeypatch)
    r = actions_events._answer_event(ctx, 202, 0)
    assert r['ok'] is False and r['refused_by_tool'] and ctx.calls == []
    assert 'is_spiritualist_fb' in r['output'] and 'core loaded' not in r['output']


def test_answer_refuses_what_the_script_cannot_decide_and_says_why(game, monkeypatch, no_sleep):
    ctx = _Ctx([_popup('fb.15', 7)], _facts(*MAT), monkeypatch)
    r = actions_events._answer_event(ctx, 202, 5)
    assert r['ok'] is False and r['refused_by_tool'] and ctx.calls == []
    assert 'is_ship_class' in r['output'] and 'force' in r['hint']
    r = actions_events._answer_event(ctx, 202, 4)                        # shown, but `allow` undecided
    assert r['ok'] is False and r['refused_by_tool'] and 'resource_stockpile_compare' in r['output'] and ctx.calls == []
    # the emperor has looked at the window: force still goes to the game, whose own check decides
    assert actions_events._answer_event(ctx, 202, 5, force=True)['ok'] and ctx.calls == [(202, 5, True)]


def test_answer_leaves_the_games_own_list_in_charge(game, monkeypatch, no_sleep):
    ctx = _Ctx([_popup('fb.15', 7, shown=[0, 6])], _facts(*MAT), monkeypatch)
    r = actions_events._answer_event(ctx, 202, 0)                        # the script says hidden; the game showed it
    assert r['ok'] and ctx.calls == [(202, 0, False)] and 'shown_source' not in r


def test_danger_is_still_refused_first(game, monkeypatch, no_sleep):
    ctx = _Ctx([_popup('fb.40', 1)], _facts(*MAT), monkeypatch)
    r = actions_events._answer_event(ctx, 202, 0)
    assert r['ok'] is False and r['refused_by_tool'] and 'accept_danger' in r['hint'] and ctx.calls == []


def test_single_option_notification_is_closed_from_the_script_list(game, monkeypatch, no_sleep):
    pops = [_popup('fb.30', 2)]
    ctx = _Ctx(pops, _facts(*MAT), monkeypatch)
    row = actions_events._popup_view(pops[0], _facts(*MAT))
    r = actions_events.auto_answer_notification(ctx, row)
    assert r['ok'] and r['index'] == 1 and ctx.calls == [(202, 1, True)]
