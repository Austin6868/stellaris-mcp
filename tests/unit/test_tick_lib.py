"""tick_lib: collection by domain, full render labels, alerts, brief, delta facts, state file. Hand-built dicts only."""
import asyncio
import copy
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / '.claude' / 'skills' / 'stellaris-minister' / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import tick_lib as T  # noqa: E402

CON, SCI = 'shipclass_constructor', 'shipclass_science_ship'


def base() -> dict:
    """A calm empire: every call present, nothing to do."""
    return {
        'summary': {'date': '2231.02.03', 'victory_rank': 5, 'military_power': 1234.5, 'tech_power': 99, 'pops_internal': 10,
                    'num_planets': 4, 'snapshot_age_s': 4,
                    'stockpile': {'energy': 1578, 'minerals': 900, 'influence': 40},
                    'monthly_net': {'energy': 20, 'minerals': 5, 'influence': 1}, 'monthly_balance': {'energy': 20},
                    'monthly_trades': {}},
        'lifecycle': {'state': 'in_game'},
        'stats': {'wars_in_progress': 0, 'naval_capacity_used': 10, 'naval_capacity_max': 40},
        'trades': {'trades': [{'id': 1, 'side': 'buy', 'resource': 'food', 'amount': 5}], 'unfilled': []},
        'growth': {'planets': [{'planet_id': 1, 'name': 'Earth', 'civilians': 10}], 'empire': {'stockpile_over_12_months_income': []}},
        'research': {'current': {'physics': [{'key': 'x'}], 'society': [{'key': 'y'}], 'engineering': [{'key': 'z'}]}, 'options': {}},
        'traditions': {'unity': 100, 'next_tradition_cost': 500, 'available_now': [], 'adopted_trees': [{'adopted': [{'key': 'tr_a'}]}]},
        'fleet_orders': {'fleets': [{'fleet_id': 409, 'name': 'C1', 'class': CON, 'order': 'build_station'},
                                    {'fleet_id': 372, 'name': 'S1', 'class': SCI, 'order': 'automate_fleet_order', 'sub_order': 'survey'}]},
        'idle_report': {'todo': []},
        'outposts': {'targets': []},
        'stations': {'targets': [], 'stations_ordered': {'building': 1, 'queued': 0, 'total': 1}},
        'colony_targets': {'targets': [], 'need_outpost_first': []},
        'countries': {'countries': [{'country_id': 1, 'name': 'Me', 'is_player': True},
                                    {'country_id': 16, 'name': 'Old Folks', 'military_power_vs_us': 'equal'}]},
        'victory': {'score': 1},
        'proposals': {'pending': []},
        'galcom': {'voting': [], 'passed': [], 'proposed': []},
        'popups': {'popups': []},
    }


def keys(al):
    return {a['key'] for a in al}


# ------------------------------------------------------------------ collection
def test_domain_calls_cover_every_call_and_header_is_always_collected():
    used = {c for v in T.DOMAIN_CALLS.values() for c in v}
    assert used == set(T.CALLS)
    assert T.calls_for(['events']) == ['summary', 'lifecycle', 'stats', 'popups']
    assert T.calls_for(None) and set(T.calls_for(None)) == set(T.CALLS)


def test_collect_only_calls_the_requested_domain():
    seen = []

    async def fake(s, tool, args):
        seen.append((tool, args.get('name', tool)))
        return {}
    asyncio.run(T.collect(None, ['constructors'], call_fn=fake))
    names = {n for _, n in seen}
    assert names == {'get_empire_summary', 'lifecycle_status', 'empire_stats', 'fleet_orders', 'list_outpost_targets',
                     'list_station_targets', 'idle_report'}
    assert len(seen) == len(names)  # nothing twice


def test_collect_all_calls_each_once_and_survives_a_failing_call():
    seen = []

    async def fake(s, tool, args):
        seen.append(args.get('name', tool))
        if tool == 'list_popups' or args.get('name') == 'list_popups':
            raise RuntimeError('boom')
        return {}
    data = asyncio.run(T.collect(None, None, call_fn=fake))
    assert len(seen) == len(set(seen)) == len(T.CALLS)
    assert '_error' in data['popups']


def test_server_params_uses_the_running_interpreter():
    p = T.server_params()
    assert p.command == sys.executable


# ------------------------------------------------------------------ full render
LEGACY = ['LOW RUNWAY', 'MONTHLY ORDERS', 'RESEARCH idle', 'TRADITION', 'IDLE civil ships', 'SCIENCE stuck',
          'CONSTRUCTOR automation stalled', 'MISSING IN ACTION', 'WARN', 'POPUPS', 'PROPOSALS to answer', 'NAVAL',
          'OUTPOST ready', 'STATIONS unbuilt', 'COUNTRIES', 'VICTORY', 'IDLE REPORT', 'COUNCIL VACANT', 'COLONY TARGETS',
          'UNEMPLOYED', 'STOCKPILE >12mo', 'GALCOM', 'DATE', '  energy:']


def test_full_render_has_every_legacy_label():
    text = '\n'.join(T.render_full(base()))
    for lab in LEGACY:
        assert lab in text, lab


def test_domain_render_splits_the_mixed_lines():
    d = base()
    d['idle_report']['todo'] = [{'what': 'idle_ship', 'fleet_id': 409}, {'what': 'research_idle'}, {'what': 'council_vacant', 'position_id': 3, 'type': 'x'}]
    con, sci, col = (T.render_domain(d, x) for x in ('constructors', 'science', 'colonies'))
    assert any('IDLE civil ships' in x for x in con) and any('IDLE civil ships' in x for x in sci)
    assert any('IDLE REPORT' in x and 'idle_ship' in x for x in con)
    assert not any('idle_ship' in x for x in sci)
    assert any('IDLE REPORT' in x and 'research_idle' in x for x in sci)
    assert any(x.startswith('COUNCIL VACANT') and "(3, 'x')" in x for x in col)


def test_runway_and_mia_render():
    d = base()
    d['summary']['stockpile']['energy'] = 100
    d['summary']['monthly_net']['energy'] = -20
    d['fleet_orders']['fleets'].append({'fleet_id': 7, 'name': 'Lost', 'class': SCI, 'mia': {'what': 'ftl', 'back_on': '2231.03.01', 'returns_to': 'Sol'}})
    text = '\n'.join(T.render_full(d))
    assert 'energy 100 (-20' in text and '~5 mo' in text
    assert "'ftl'" in text


# ------------------------------------------------------------------ alerts
def test_calm_empire_has_no_alerts():
    assert T.alerts(base(), {}) == []


def test_every_alert_has_a_drill():
    d = base()
    d['summary']['stockpile']['energy'] = 100
    d['summary']['monthly_net']['energy'] = -20
    d['trades']['unfilled'] = [{'resource': 'food', 'text': 'no stock'}]
    d['research']['current']['physics'] = []
    d['traditions'].update({'unity': 600, 'available_now': [{'key': 'tr_b'}]})
    d['fleet_orders']['fleets'] += [{'fleet_id': 1, 'class': CON, 'order': None}, {'fleet_id': 2, 'class': SCI, 'order': None},
                                    {'fleet_id': 3, 'class': SCI, 'order': 'automate_fleet_order'},
                                    {'fleet_id': 4, 'class': CON, 'order': 'automate_fleet_order'},
                                    {'fleet_id': 5, 'class': 'shipclass_military', 'warning': 'engine broken'}]
    d['outposts']['targets'] = [{'fully_surveyed': True, 'system_id': 1, 'name': 'A', 'jumps': 2}]
    d['idle_report']['todo'] = [{'what': 'council_vacant', 'position_id': 1, 'type': 'x'}, {'what': 'envoy_idle', 'name': 'E'}]
    d['popups']['popups'] = [{'player_event_id': 193, 'event': 'ev'}]
    d['proposals']['pending'] = [{'key': 'p1', 'action': 'ally', 'awaits': 1, 'awaiting_us': True}]
    d['galcom']['voting'] = [{'resolution_id': 9, 'type': 't', 'our_vote': None}]
    d['stats'].update({'wars_in_progress': 1, 'naval_capacity_used': 50})
    d['growth']['planets'][0]['civilians'] = 500
    d['growth']['empire']['stockpile_over_12_months_income'] = [{'resource': 'minerals', 'stock': 9999}]
    al = T.alerts(d, {'minerals': 2000}, steward_line='STEWARD REPORT unread: x')
    assert al and all(a['drill'] and a['text'] and a['key'] and a['domain'] for a in al)
    k = keys(al)
    for want in ('runway:energy', 'floor:minerals', 'order_unfilled:food', 'research_idle:physics', 'tradition', 'idle_ship:1', 'idle_ship:2',
                 'science_stuck:3', 'constructor_stalled:4', 'fleet_warn:5', 'outposts_ready', 'idle:envoy_idle', 'council:1', 'popup:193',
                 'proposal:p1', 'galcom_vote:9', 'war', 'naval_over', 'unemployed:1', 'stockpile12', 'steward_unread'):
        assert want in k, want
    assert [a['drill'] for a in al if a['key'] == 'war'] == ['warsum.py']


def test_alert_rules_are_silent_without_their_condition():
    d = base()
    d['traditions'].update({'unity': 600, 'available_now': []})  # affordable but nothing to adopt
    d['traditions']['unity'] = 10  # cheaper than cost
    d['traditions']['available_now'] = [{'key': 'x'}]
    d['proposals']['pending'] = [{'key': 'p', 'awaiting_us': False}]
    d['galcom']['voting'] = [{'resolution_id': 1, 'our_vote': 'yes'}]
    d['outposts']['targets'] = [{'fully_surveyed': False}]
    assert T.alerts(d, {'energy': 100}) == []


def test_missing_in_action_raises_no_alert_and_no_stuck():
    d = base()
    d['fleet_orders']['fleets'].append({'fleet_id': 7, 'class': SCI, 'order': 'automate_fleet_order', 'warning': 'lost',
                                        'mia': {'what': 'ftl', 'back_on': 'x', 'returns_to': 'y'}})
    assert T.alerts(d, {}) == []


def test_fleet_warning_without_commander_is_not_an_alert():
    d = base()
    d['fleet_orders']['fleets'].append({'fleet_id': 8, 'class': 'shipclass_military', 'warning': '没有指挥官'})
    assert T.alerts(d, {}) == []


def test_alerts_only_look_at_collected_domains():
    d = {k: v for k, v in base().items() if k in ('summary', 'lifecycle', 'stats', 'popups')}
    d['popups'] = {'popups': [{'player_event_id': 1, 'event': 'e'}]}
    assert keys(T.alerts(d, {})) == {'popup:1'}


# ------------------------------------------------------------------ brief
def test_brief_without_alerts_is_short():
    d = base()
    L = T.render_brief(d, T.alerts(d, {}), {}, 0, None)
    assert len(L) <= 4 and L[0].startswith('TICK 2231.02.03') and 'peace' in L[0] and 'rank 5' in L[0]
    assert L[1] == 'STOCKS ok'
    assert not any('{' in x for x in L)


def test_brief_stocks_line_lists_only_negative_or_under_floor():
    d = base()
    d['summary']['monthly_net'] = {'energy': -27, 'minerals': 5, 'food': 3, 'influence': 1}
    d['summary']['stockpile'] = {'energy': 1578, 'minerals': 900, 'food': 50, 'influence': 40}
    line = T.stocks_line(d, {'energy': 1200, 'food': 100})
    assert 'energy 1578 (-27/mo, floor 1200)' in line
    assert 'food 50 (+3/mo, floor 100)' in line
    assert 'minerals' not in line and 'influence' not in line


def test_brief_has_one_line_per_alert_changes_and_steward():
    d = base()
    d['popups']['popups'] = [{'player_event_id': 193, 'event': 'ev'}]
    L = T.render_brief(d, T.alerts(d, {}, 'STEWARD REPORT unread: n'), {}, 3, '2230.11.05', 'STEWARD REPORT unread: n')
    assert 'ALERTS 1:' in L
    assert '- [events] popup 193 ev -> run_action list_popups' in L
    assert 'STEWARD REPORT unread: n' in L
    assert 'CHANGES since 2230.11.05: 3 -> tick.py --since last' in L


# ------------------------------------------------------------------ delta
def mut(fn):
    a, b = base(), base()
    fn(b)
    return T.diff_facts(T.facts(a), T.facts(b))


def test_identical_facts_have_no_lines():
    assert T.diff_facts(T.facts(base()), T.facts(copy.deepcopy(base()))) == []


def test_diff_new_and_gone_country_and_tier():
    def add(b):
        b['countries']['countries'].append({'country_id': 17, 'name': 'Nharr Star Cooperative', 'military_power_vs_us': 'weaker'})
    assert 'new country: 17 Nharr Star Cooperative' in mut(add)
    a, b = base(), base()
    b['countries']['countries'].pop()
    assert 'country gone: 16 Old Folks' in T.diff_facts(T.facts(a), T.facts(b))
    assert any('power vs us' in x and 'equal -> stronger' in x for x in mut(lambda b: b['countries']['countries'][1].update(military_power_vs_us='stronger')))


def test_diff_war_rank_popup_proposal():
    assert any('war started' in x for x in mut(lambda b: b['stats'].update(wars_in_progress=1)))
    a, b = base(), base()
    a['stats']['wars_in_progress'] = 1
    assert 'war ended' in T.diff_facts(T.facts(a), T.facts(b))
    assert 'rank 5 -> 4' in mut(lambda b: b['summary'].update(victory_rank=4))
    assert 'new popup: 193 ev' in mut(lambda b: b['popups'].update(popups=[{'player_event_id': 193, 'event': 'ev'}]))
    assert 'new proposal to answer: p1 ally' in mut(lambda b: b['proposals'].update(pending=[{'key': 'p1', 'action': 'ally', 'awaiting_us': True}]))


def test_diff_research_tradition():
    def r(b):
        b['research']['current']['physics'] = [{'key': 'tech_b'}]
    a = base()
    a['research']['current']['physics'] = [{'key': 'tech_a'}]
    b = base()
    r(b)
    assert 'research physics: tech_a -> tech_b' in T.diff_facts(T.facts(a), T.facts(b))
    assert 'tradition adopted: tr_b' in mut(lambda b: b['traditions']['adopted_trees'][0]['adopted'].append({'key': 'tr_b'}))


def test_diff_civil_ships_and_colonies_and_council():
    def drop(b):
        b['fleet_orders']['fleets'][0]['order'] = None
    assert 'civil ship order dropped: 409 C1' in mut(drop)
    assert any(x.startswith('new ship: 500') for x in mut(lambda b: b['fleet_orders']['fleets'].append({'fleet_id': 500, 'name': 'N', 'class': CON, 'order': 'x'})))
    assert 'ship lost: 372 S1' in mut(lambda b: b['fleet_orders']['fleets'].pop())
    assert 'colony added: 2 Mars' in mut(lambda b: b['growth']['planets'].append({'planet_id': 2, 'name': 'Mars'}))
    assert 'colony lost: 1 Earth' in mut(lambda b: b['growth'].update(planets=[]))
    assert any('council seat vacated' in x for x in mut(lambda b: b['idle_report'].update(todo=[{'what': 'council_vacant', 'position_id': 1, 'type': 'x'}])))


def test_diff_trades_galcom_stations():
    assert any(x.startswith('monthly trades changed') for x in mut(lambda b: b['trades'].update(trades=[])))
    assert 'galactic community: new vote 9' in mut(lambda b: b['galcom'].update(voting=[{'resolution_id': 9}]))
    assert any('resolution passed' in x for x in mut(lambda b: b['galcom'].update(passed=['res_x'])))
    assert 'stations on order 1 -> 3' in mut(lambda b: b['stations'].update(stations_ordered={'total': 3}))


def test_diff_ignores_sections_missing_on_one_side():
    full, part = T.facts(base()), T.facts({k: v for k, v in base().items() if k in ('summary', 'stats')})
    assert T.diff_facts(full, part) == []


# ------------------------------------------------------------------ state
def test_state_history_cap_and_same_date_replace():
    st = T.empty_state()
    for i in range(20):
        T.record_snapshot(st, f'2231.01.{i + 1:02d}', {'n': i})
    assert len(st['history']) == T.HISTORY_CAP and st['history'][0]['date'] == '2231.01.05'
    T.record_snapshot(st, '2231.01.20', {'n': 'again'})
    assert len(st['history']) == T.HISTORY_CAP and st['history'][-1]['facts'] == {'n': 'again'}


def test_state_reader_pointers_are_separate_and_survive_replacement():
    st = T.empty_state()
    T.record_snapshot(st, '2231.01.01', {'v': 1})
    T.mark_seen(st, 'main', '2231.01.01', {'v': 1})
    T.record_snapshot(st, '2231.01.01', {'v': 2})  # same date replaced: main still compares against what it saw
    assert T.baseline(st, 'main', 'last')[1] == {'v': 1}
    assert T.baseline(st, 'sub', 'last')[1] is None
    T.mark_seen(st, 'sub', '2231.01.01', {'v': 2})
    assert T.baseline(st, 'sub', 'last')[1] == {'v': 2} and T.baseline(st, 'main', 'last')[1] == {'v': 1}


def test_state_since_date_uses_the_nearest_snapshot_before():
    st = T.empty_state()
    for d in ('2231.01.01', '2231.03.01'):
        T.record_snapshot(st, d, {'d': d})
    assert T.baseline(st, 'main', '2231.02.15')[0] == '2231.01.01'
    assert T.baseline(st, 'main', '2230.01.01')[1] is None
    assert 'main' not in st['readers']  # a date baseline never moves a pointer


def test_state_file_roundtrip_corrupt_and_missing(tmp_path):
    p = tmp_path / 'tick_state.json'
    st, note = T.load_state(p)
    assert note is None and st == T.empty_state()
    T.apply_floors(st, T.parse_floors(['energy=1200', 'food=300']))
    T.apply_floors(st, T.parse_floors(['food=none']))
    T.save_state(st, p)
    assert T.load_state(p)[0]['floors'] == {'energy': 1200.0}
    p.write_text('{not json', encoding='utf-8')
    st2, note2 = T.load_state(p)
    assert st2 == T.empty_state() and note2 and '\n' not in note2
    assert not list(tmp_path.glob('*.tmp'))


def test_parse_floors_rejects_garbage():
    import pytest
    with pytest.raises(ValueError):
        T.parse_floors(['energy'])
