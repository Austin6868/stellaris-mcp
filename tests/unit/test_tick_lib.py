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
                                    {'fleet_id': 372, 'name': 'S1', 'class': SCI, 'order': 'automate_fleet_order', 'sub_order': 'survey'}],
                         'owned_system_ids': ['1', '2']},
        'leaders': {'our_leaders': [{'leader_id': 11, 'name': 'Gov One', 'class': 'official', 'assigned_to': {'type': 'planet', 'id': '1'}, 'council_seat': None}]},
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
        'federation': {'in_federation': False},
        'income': {'income': {'country_base': {'influence': 3.0}}, 'lost_since_last_month': []},
    }


def keys(al):
    return {a['key'] for a in al}


# ------------------------------------------------------------------ collection
def test_domain_calls_cover_every_call_and_header_is_always_collected():
    used = {c for v in T.DOMAIN_CALLS.values() for c in v}
    assert used == set(T.CALLS)
    assert T.calls_for(['events']) == ['summary', 'lifecycle', 'stats', 'war', 'popups']
    assert T.calls_for(None) and set(T.calls_for(None)) == set(T.CALLS)


def test_collect_only_calls_the_requested_domain():
    seen = []

    async def fake(s, tool, args):
        seen.append((tool, args.get('name', tool)))
        return {}
    asyncio.run(T.collect(None, ['constructors'], call_fn=fake))
    names = {n for _, n in seen}
    assert names == {'get_empire_summary', 'lifecycle_status', 'empire_stats', 'war_status', 'fleet_orders', 'list_outpost_targets',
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
    assert any(x.startswith('COUNCIL VACANT') and "(3, 'x', " in x for x in col)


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
                 'science_no_target:3', 'constructor_stalled:4', 'fleet_warn:5', 'outposts_ready', 'idle:envoy_idle', 'council:1', 'popup:193',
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


def test_fleet_warning_without_commander_is_one_no_commander_alert_only():
    d = base()
    d['fleet_orders']['fleets'].append({'fleet_id': 8, 'name': 'Home Fleet', 'class': 'shipclass_military', 'warning': '没有指挥官（不影响行动）'})
    al = T.alerts(d, {})
    assert keys(al) == {'no_commander:8'}  # not also a generic fleet_warn
    assert al[0]['domain'] == 'fleet' and 'Home Fleet' in al[0]['text'] and al[0]['drill']
    assert any('NO COMMANDER' in x and 'Home Fleet' in x for x in T.render_domain(d, 'fleet'))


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


# ------------------------------------------------------------------ queued outposts, leaders, commanders
def outpost_row(fid, cur_sys=None, queued=()):
    """A constructor with a current outpost order and queued ones; targets are (system_id, system name)."""
    r = {'fleet_id': str(fid), 'name': f'UNS C{fid}', 'class': CON, 'order': 'build_orbital_station_order', 'leader_id': None}
    if cur_sys:
        r['order_target'] = {'class': 'shipclass_starbase', 'planet_id': 1, 'planet': cur_sys[1], 'system': cur_sys[1], 'system_id': cur_sys[0]}
    r['queued_orders'] = [{'order': 'build_orbital_station_order', 'class': 'shipclass_starbase', 'planet_id': 2, 'planet': n, 'system': n,
                           'system_id': i} for i, n in queued]
    r['queued_orders_n'] = len(r['queued_orders'])
    return r


def with_outposts(d, price=None, kind='base', **kw):
    d['fleet_orders']['fleets'].append(outpost_row(5, **kw))
    d['fleet_orders']['owned_system_ids'] = ['1', '2']
    d['fleet_orders']['outpost_price'] = {'resources': price or {'influence': 100, 'alloys': 40}, 'kind': kind, 'source': 'src'}
    return d


def test_constructors_lists_queued_outposts_with_honest_cost_label():
    d = with_outposts(base(), cur_sys=('77', 'Zoldiore'), queued=[('88', 'Iram')])
    text = '\n'.join(T.render_domain(d, 'constructors'))
    assert 'OUTPOSTS on order (2)' in text
    assert 'Zoldiore' in text and 'Iram' in text and '88' in text and 'UNS C5' in text
    assert 'base' in text and 'distance adds' in text  # base price, not claimed as the exact price
    assert 'influence 100' in text and 'alloys 40' in text
    assert 'not started yet' in text.split('Zoldiore')[1].split('Iram')[0]  # a current order is not asked about affordability
    assert 'IDLE civil ships' in text
    assert 'OUTPOSTS on order (0)' in '\n'.join(T.render_domain(base(), 'constructors'))


def test_constructors_shows_outpost_under_way_as_paid():
    # minister 2217.02: Stratal at progress 83, paid influence 67 + alloys 90, read as "paid when it starts"
    d = with_outposts(base(), cur_sys=('485', 'Stratal'))
    d['fleet_orders']['fleets'][-1]['order_target'].update(building=True, progress=83, paid={'influence': 67.0, 'alloys': 90.0})
    line = next(x for x in T.render_domain(d, 'constructors') if 'Stratal' in x)
    assert 'under way' in line and 'progress 83' in line and 'alloys 90' in line and 'influence 67' in line
    assert 'when' not in line and 'affordable' not in line


def test_affordability_no_when_base_not_covered_unknown_otherwise():
    d = with_outposts(base(), queued=[('88', 'Iram')])  # influence 40 < 100
    text = '\n'.join(T.render_domain(d, 'constructors'))
    assert 'affordable now: no' in text and 'influence' in text
    d['summary']['stockpile'].update(influence=500, alloys=500)
    text = '\n'.join(T.render_domain(d, 'constructors'))
    assert 'affordable now: unknown' in text and 'affordable now: no' not in text
    d['fleet_orders'].pop('outpost_price')  # an older server: no price at all
    text = '\n'.join(T.render_domain(d, 'constructors'))
    assert 'affordable now: unknown' in text and 'cost unknown' in text


def test_a_queued_outpost_with_its_own_price_is_judged_by_it():
    d = with_outposts(base(), price={'influence': 60, 'alloys': 40}, kind='last_paid', queued=[('88', 'Iram')])
    d['summary']['stockpile'].update(influence=150, alloys=500)
    q = d['fleet_orders']['fleets'][-1]['queued_orders'][0]
    q.update(price={'influence': 180, 'alloys': 40}, jumps=3)
    text = '\n'.join(T.render_domain(d, 'constructors'))
    assert 'influence 180' in text and '3 jumps' in text and 'affordable now: no (influence 150 < 180)' in text
    assert any('Iram' in a['text'] and 'influence 150 < 180' in a['text'] for a in T.alerts(d) if 'outpost_unaffordable' in a['key'])


def test_last_paid_price_is_labelled_as_last_paid():
    d = with_outposts(base(), kind='last_paid', queued=[('88', 'Iram')])
    assert 'last paid' in '\n'.join(T.render_domain(d, 'constructors'))


def test_unaffordable_queued_outpost_is_a_constructors_alert_with_drill():
    d = with_outposts(base(), queued=[('88', 'Iram')])
    al = [a for a in T.alerts(d, {}) if a['key'].startswith('outpost_unaffordable')]
    assert len(al) == 1 and al[0]['domain'] == 'constructors' and 'Iram' in al[0]['text'] and al[0]['drill']
    d['summary']['stockpile'].update(influence=500, alloys=500)
    assert not [a for a in T.alerts(d, {}) if a['key'].startswith('outpost_unaffordable')]
    cur = with_outposts(base(), cur_sys=('77', 'Zoldiore'))  # a started order was paid already
    assert not [a for a in T.alerts(cur, {}) if a['key'].startswith('outpost_unaffordable')]


def test_diff_queued_outpost_dropped_or_built():
    def old():
        return with_outposts(base(), queued=[('88', 'Iram'), ('99', 'Vega')])

    def new(owned):
        d = base()
        d['fleet_orders']['fleets'].append(outpost_row(5))
        d['fleet_orders']['owned_system_ids'] = owned
        return d
    lines = T.diff_facts(T.facts(old()), T.facts(new(['1', '2', '99'])))
    assert any('queued outpost at Iram' in x and 'order dropped' in x for x in lines)
    assert any('outpost built at Vega' in x for x in lines)
    assert not any('Vega' in x and 'dropped' in x for x in lines)
    # still queued: nothing
    assert T.diff_facts(T.facts(old()), T.facts(old())) == []


def test_diff_started_outpost_that_left_the_queue_is_not_called_dropped():
    old = with_outposts(base(), cur_sys=('77', 'Zoldiore'))
    new = base()
    new['fleet_orders']['owned_system_ids'] = ['1', '2']
    assert [x for x in T.diff_facts(T.facts(old), T.facts(new)) if 'ship' not in x] == []


def test_old_snapshot_without_the_new_facts_prints_nothing_new():
    old = T.facts(base())
    for k in ('outposts_q', 'owned_systems', 'leaders', 'commanders'):
        assert k in old
        old.pop(k)
    new = with_outposts(base(), queued=[('88', 'Iram')])
    new['leaders']['our_leaders'].append({'leader_id': 12, 'name': 'New', 'class': 'scientist'})
    new['fleet_orders']['fleets'].append({'fleet_id': '3', 'name': 'F3', 'class': 'shipclass_military', 'leader_id': None})
    ships = lambda ls: [x for x in ls if 'ship' not in x]  # noqa: E731 - the extra constructor is a civil-ship line
    assert ships(T.diff_facts(old, T.facts(new))) == []
    # and the other way round (a snapshot older than the reader): nothing as well
    assert ships(T.diff_facts(T.facts(new), old)) == []


def leader(i, name, cls, at=None, seat=None):
    return {'leader_id': i, 'name': name, 'class': cls, 'assigned_to': at, 'council_seat': seat}


def test_diff_leaders_recruited_gone_assigned_and_council():
    def add(b):
        b['leaders']['our_leaders'].append(leader(12, 'Ada Lovelace', 'scientist'))
    assert 'new leader: Ada Lovelace (scientist)' in mut(add)
    lines = mut(lambda b: b['leaders'].update(our_leaders=[]))
    assert any(x.startswith('leader gone: Gov One') for x in lines) and not any('dead' in x or 'died' in x for x in lines)
    assert any('Gov One' in x and 'planet:1' in x and 'planet:9' in x for x in mut(
        lambda b: b['leaders']['our_leaders'][0].update(assigned_to={'type': 'planet', 'id': '9'})))
    assert any('Gov One' in x and 'council' in x for x in mut(lambda b: b['leaders']['our_leaders'][0].update(council_seat='5')))
    # an envoy moving between jobs is not news
    a, b = base(), base()
    a['leaders']['our_leaders'].append(leader(30, 'Env', 'envoy', {'type': 'empire', 'id': '1'}))
    b['leaders']['our_leaders'].append(leader(30, 'Env', 'envoy', {'type': 'country', 'id': '16'}))
    assert T.diff_facts(T.facts(a), T.facts(b)) == []


def mil(fid, lead):
    return {'fleet_id': str(fid), 'name': f'F{fid}', 'class': 'shipclass_military', 'leader_id': lead}


def test_diff_fleet_commander_lost_gained_changed():
    def setup(lead):
        d = base()
        d['leaders']['our_leaders'] += [leader(21, 'Cmdr A', 'commander'), leader(22, 'Cmdr B', 'commander')]
        d['fleet_orders']['fleets'].append(mil(3, lead))
        return d
    f = lambda a, b: T.diff_facts(T.facts(setup(a)), T.facts(setup(b)))  # noqa: E731
    assert any('F3' in x and 'lost its commander' in x and 'Cmdr A' in x for x in f(21, None))
    assert any('F3' in x and 'now commanded by Cmdr A' in x for x in f(None, 21))
    assert any('F3' in x and 'Cmdr A' in x and 'Cmdr B' in x for x in f(21, 22))
    assert f(21, 21) == []
    # a commander moving between ships is reported once, by the fleet lines, not also as an assignment change
    a, b = setup(21), setup(21)
    a['leaders']['our_leaders'][1].update(assigned_to={'type': 'ship', 'id': '3'})
    b['leaders']['our_leaders'][1].update(assigned_to={'type': 'ship', 'id': '4'})
    assert T.diff_facts(T.facts(a), T.facts(b)) == []


def test_no_commander_alert_skips_stations_civilians_and_missing_ships():
    d = base()
    d['fleet_orders']['fleets'] += [
        {'fleet_id': 1, 'name': 'Starbase', 'class': 'shipclass_starbase', 'warning': '没有指挥官'},
        {'fleet_id': 2, 'name': 'Transport', 'class': 'shipclass_transport', 'warning': '没有指挥官'},
        {'fleet_id': 3, 'name': 'Lost', 'class': 'shipclass_military', 'warning': '没有指挥官', 'mia': {'what': 'ftl', 'back_on': 'x', 'returns_to': 'y'}},
        {'fleet_id': 4, 'name': 'Ok', 'class': 'shipclass_military', 'leader_id': '9'}]
    assert not [a for a in T.alerts(d, {}) if a['key'].startswith('no_commander')]


def test_header_says_paused_or_running_from_the_lifecycle_read():
    """lifecycle_status carries the game's own paused flag (2026-12-18): the header no longer prints 'pause=?'.
    An older core sends no flag (None): only then the header admits it does not know."""
    d = base()
    d['lifecycle'] = {'state': 'in_game', 'paused': True}
    assert ' paused ' in T.header_line(d) and 'pause=?' not in T.header_line(d)
    d['lifecycle'] = {'state': 'in_game', 'paused': False}
    assert ' running ' in T.header_line(d)
    d['lifecycle'] = {'state': 'in_game', 'paused': None}
    assert 'pause=?' in T.header_line(d)
    d['lifecycle'] = {'state': 'main_menu', 'paused': None}
    assert ' main_menu ' in T.header_line(d)


# ------------------------------------------------------------------ under way vs stalled (2240.08, colony ship 1924)
def _trip(b, pos, movement='flying', date=None):
    b['fleet_orders']['fleets'].append({'fleet_id': 1924, 'name': 'Ark', 'class': 'shipclass_colonizer', 'order': 'colonize_planet_order',
                                        'heading_to': 'Zoldiore', 'movement': movement, 'arrives': '2240.11.01',
                                        'arrives_in_days': 88, 'position': pos})
    if date:
        b['summary']['date'] = date


def _two(pos_a, pos_b, mv_a='flying', mv_b='flying', date_b='2231.04.03'):
    a, b = base(), base()
    _trip(a, pos_a, mv_a)
    _trip(b, pos_b, mv_b, date_b)
    return T.diff_facts(T.facts(a), T.facts(b))


def test_fleet_domain_lists_ships_under_way_with_arrival():
    b = base()
    _trip(b, ['77', 10.9, -90.63], 'charging hyperlane jump (138/150)')
    line = next(x for x in T.render_domain(b, 'fleet') if x.startswith('UNDER WAY'))
    assert '1924' in line and 'charging hyperlane jump (138/150)' in line and '2240.11.01' in line and 'Zoldiore' in line
    assert any(x.startswith('UNDER WAY') and 'none' in x for x in T.render_domain(base(), 'fleet'))


def test_a_ship_that_moved_or_charged_between_snapshots_is_not_flagged():
    assert not [x for x in _two(['77', 10.9, -90.63], ['53', 170.25, 55.52]) if 'not moved' in x]
    assert not [x for x in _two(['77', 10.9, -90.63], ['77', 44.0, -60.0]) if 'not moved' in x]
    same = ['77', 10.9, -90.63]
    assert not [x for x in _two(same, same, 'charging hyperlane jump (100/150)', 'charging hyperlane jump (138/150)') if 'not moved' in x]


def test_a_ship_under_way_that_did_not_move_for_a_month_is_flagged():
    same = ['77', 10.9, -90.63]
    hit = [x for x in _two(same, same) if 'not moved' in x]
    assert len(hit) == 1 and '1924 Ark' in hit[0] and '2231.02.03' in hit[0]
    # two snapshots a few days apart prove nothing (a charge counter of unknown unit, a paused game)
    assert not [x for x in _two(same, same, date_b='2231.02.20') if 'not moved' in x]
    # a row without a position (older server) is never compared
    assert not [x for x in _two(None, None) if 'not moved' in x]
