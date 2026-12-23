"""Tool gap the minister reported at 2377.12 (campaign 9): fleet 727's refit order still targets a design the
auto-designer has replaced, the ships wait for alloys, and upgrade_fleet is refused "This Fleet is already being
upgraded." The game has no cancel command for it: a non-append order replaces the fleet's order (re_notes
2026-12-17), so cancel_fleet_upgrade gives the in-place move a UI player would, and upgrade_fleet replace=true cancels
first, then re-orders."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import actions_combat as c  # noqa: E402
from stellaris_mcp import actions_core as core  # noqa: E402
from stellaris_mcp import actions_war as w  # noqa: E402

NONE = '4294967295'
REFUSED = 'This Fleet is already being upgraded.'
COSTS = {'section': {'BOW_OLD': {'alloys': 240.0}, 'BOW_NEW': {'alloys': 240.0}, 'STERN': {'alloys': 240.0}},
         'component': {'LASER': {'alloys': 220.0}, 'ARMOR': {'alloys': 30.0}}, 'unresolved': []}


def _design(bow, comps):
    return {'name': {'key': bow}, 'role': 'artillery', 'growth_stages': {'ship_size': 'cruiser', 'section': [
        {'template': bow, 'slot': 'bow', 'component': [{'slot': f'S{i}', 'template': t} for i, t in enumerate(comps)]},
        {'template': 'STERN', 'slot': 'stern', 'component': {'slot': 'X', 'template': 'ARMOR'}}]}}


def _sections(with_order=True, origin='4', bqi=NONE, status='upgrade_waiting'):
    fleet = {'ships': ['11'], 'movement_manager': {'state': 'move_idle', 'coordinate': {'origin': origin}}}
    if with_order:
        fleet['current_order'] = {'upgrade_design_at_orbitable_fleet_order': {
            'orbitable': {'starbase': '0'}, 'queue': '3', 'self_upgrading': 'no', 'can_reach': 'yes',
            'status': [{'ship': '11', 'upgrade_implementation': {'design': '20'}, 'build_queue_item': bqi,
                        'value': '54.4', 'status': status}]}}
    return {'ships': {'11': {'fleet': '727', 'ship_design_implementation': {'design': '10', 'upgrade': '30'}}},
            'fleet': {'727': fleet},
            'ship_design': {'10': _design('BOW_OLD', ['ARMOR']), '20': _design('BOW_NEW', ['LASER', 'LASER', 'ARMOR']),
                            '30': _design('BOW_OLD', ['LASER', 'ARMOR'])},
            'construction': {'item_mgr': {'items': {}}},
            'galactic_object': {'4': {'planet': ['41', '40']}},
            'planets': {'planet': {'40': {'orbit': '0'}, '41': {'orbit': '1'}}},
            'starbase_mgr': {'starbases': {'0': {'station': '99', 'owner': '0'}}},
            'country': {'0': {'ship_design_collection': {'ship_design': ['10', '30']},
                              'modules': {'standard_economy_module': {'resources': {'alloys': '1338'}}}}}}


class _Snap:
    date = '2377.12.01'

    def __init__(self, sec):
        self._s = sec

    def _section(self, k):
        return self._s.get(k)

    def country(self, _cid):
        return '0', self._s['country']['0']


class _Pipe:
    def __init__(self, upgrade_answers):
        self.calls, self.upgrade_answers = [], list(upgrade_answers)

    def request(self, op, **kw):
        self.calls.append((op, kw))
        if op == 'fleet_move':
            return {'game_ok': True, 'output': 'ok'}
        ok, text = self.upgrade_answers.pop(0) if len(self.upgrade_answers) > 1 else self.upgrade_answers[0]
        return {'game_ok': ok, 'output': text}


class _Ctx:
    def __init__(self, sec, pipe):
        self.s, self.p = _Snap(sec), pipe

    def snapshot(self, _age):
        return self.s

    def pipe(self):
        return self.p


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setitem(c._CACHE, 'part_costs', COSTS)
    monkeypatch.setattr(w, '_shipyard_queue', lambda s, sb: 3)
    monkeypatch.setattr(w.time if hasattr(w, 'time') else __import__('time'), 'sleep', lambda _x: None)


def test_cancel_moves_in_place_to_the_star_without_append():
    p = _Pipe([(True, '')])
    r = w._cancel_fleet_upgrade(_Ctx(_sections(), p), 727, dry_run=True)
    assert r['ok'] and r['target_planet_id'] == 40
    assert p.calls == [('fleet_move', {'fleet_id': 727, 'target_id': 40, 'target_type': 1, 'append': False, 'dry_run': True})]
    assert r['old_refit']['ships'][0]['to_design_id'] == 20
    assert 'post_check' not in r  # dry run: nothing to read back


def test_cancel_refuses_a_fleet_without_refit_order_and_one_on_a_hyperlane():
    p = _Pipe([(True, '')])
    assert w._cancel_fleet_upgrade(_Ctx(_sections(with_order=False), p), 727)['ok'] is False
    r = w._cancel_fleet_upgrade(_Ctx(_sections(origin=NONE), p), 727)
    assert r['ok'] is False and 'hyperlane' in r['output']
    assert p.calls == []


def test_cancel_warns_about_ships_in_the_shipyard_and_reads_the_order_back():
    p = _Pipe([(True, '')])
    r = w._cancel_fleet_upgrade(_Ctx(_sections(bqi='77', status='upgrade_upgrading'), p), 727)
    assert 'in the shipyard' in r['warning']
    assert r['post_check'] == {'check': 'refit_cancel', 'fleet_id': 727}
    assert 'refit_cancel' in core._POST_CHECKS
    assert w.refit_cancel_post_check(_Snap(_sections(with_order=False)), 727) == {'refit_order_gone': True}
    assert 'refit_cancel_dropped_warning' in w.refit_cancel_post_check(_Snap(_sections()), 727)


def test_replace_dry_run_checks_the_cancel_and_shows_the_new_target_cost():
    p = _Pipe([(False, REFUSED)])
    r = w._upgrade_fleet(_Ctx(_sections(), p), 727, starbase_id=0, dry_run=True, replace=True)
    assert r['ok'] is True and r['dry_run'] is True
    assert [op for op, _ in p.calls] == ['fleet_upgrade', 'fleet_move']
    assert all(kw['dry_run'] for _, kw in p.calls)
    assert r['new_targets'] == [{'ship_id': 11, 'to_design_id': 30, 'to_role': 'artillery',
                                 'refit_cost_estimate': {'alloys': 220.0}}]
    assert r['old_refit']['ships'][0]['target_outdated'] is True


def test_replace_cancels_then_retries_the_order_until_the_old_one_has_ended():
    p = _Pipe([(False, REFUSED), (False, REFUSED), (True, 'ordered')])
    r = w._upgrade_fleet(_Ctx(_sections(), p), 727, starbase_id=0, replace=True)
    assert r['ok'] is True and r['output'] == 'ordered'
    ops = [(op, kw['dry_run']) for op, kw in p.calls]
    assert ops == [('fleet_upgrade', True), ('fleet_move', False), ('fleet_upgrade', False), ('fleet_upgrade', False)]


def test_replace_reports_a_cancelled_order_when_the_new_one_is_refused():
    p = _Pipe([(False, REFUSED), (False, 'Not enough alloys')])
    r = w._upgrade_fleet(_Ctx(_sections(), p), 727, starbase_id=0, replace=True)
    assert r['ok'] is False and 'no refit order' in r['warning']


def test_replace_without_an_old_order_is_the_plain_order():
    p = _Pipe([(True, 'ok')])
    r = w._upgrade_fleet(_Ctx(_sections(with_order=False), p), 727, starbase_id=0, replace=True)
    assert r['ok'] is True
    assert [(op, kw['dry_run']) for op, kw in p.calls] == [('fleet_upgrade', True), ('fleet_upgrade', False)]


def test_cancel_is_a_write_action_with_fleet_and_queue_facts():
    assert core._FACT_GROUPS_BY_ACTION['cancel_fleet_upgrade'] == ('fleets', 'queue')
