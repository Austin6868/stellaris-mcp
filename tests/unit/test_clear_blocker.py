"""Clearing planet blockers (minister request, campaign 10): list_blockers / clear_blocker. The game's command check covers
can_be_cleared and "already queued"; what the planet view would not offer is refused in Python before the pipe is touched."""
from types import SimpleNamespace

import pytest

from stellaris_mcp import actions_expansion, actions_government, config, events_db
from stellaris_mcp import actions_planets as ap

BLOCKER = {'blocker': True, 'days': 360.0, 'cost': {'energy': 500.0}, 'prerequisites': ['tech_x'],
           'planet_modifier': {'planet_max_districts_add': -2.0}, 'never_clearable': False}
DEFS = {'d_wild': BLOCKER, 'd_never': {**BLOCKER, 'never_clearable': True, 'prerequisites': []},
        'd_free': {**BLOCKER, 'prerequisites': [], 'planet_modifier': {'pop_growth': -0.1}}, 'd_farm': {'category': 'farm'}}


class Snap:
    def __init__(self, colony=None):
        self.sections = {
            'planets': {'planet': {'7': {'owner': 0, 'colony': 3, 'deposits': [1, 2, 3, 4, 5], 'name': 'Home'},
                                   '8': {'owner': 9, 'colony': 4, 'deposits': [6]}, '9': {'owner': 0, 'deposits': [6]}}},
            'colony': {'3': colony or {}, '4': {}},
            'deposit': {'1': {'type': 'd_wild'}, '2': {'type': 'd_never'}, '3': {'type': 'd_free'}, '4': {'type': 'd_farm'},
                        '5': {'type': 'd_free'}, '6': {'type': 'd_free'}},
            'construction': {'item_mgr': {'items': {'0': {'buildable_clear_deposit_blocker': {'deposit': 5, 'planet': 7}}, '1': 'none'}}}}

    def _section(self, name):
        return self.sections[name]

    def player_country_id(self):
        return 0


@pytest.fixture
def run(monkeypatch):
    monkeypatch.setattr(actions_expansion, '_deposit_defs', lambda: DEFS)
    calls = []

    def go(fn, *a, techs=(), colony=None, ok=True, **kw):
        monkeypatch.setattr(actions_government, '_CountryTriggers', lambda s: SimpleNamespace(techs=set(techs)))

        def request(op, **args):
            calls.append((op, args))
            return {'game_ok': ok, 'output': 'game text'}
        return fn(SimpleNamespace(snapshot=lambda age: Snap(colony), pipe=lambda: SimpleNamespace(request=request)), *a, **kw)
    go.calls = calls
    return go


def test_list_gives_a_status_for_every_blocker(run):
    r = run(ap._list_blockers)
    assert r['colonies_checked'] == 1 and [p['planet_id'] for p in r['planets']] == [7]
    rows = {b['deposit_id']: b for b in r['planets'][0]['blockers']}
    assert {k: v['status'] for k, v in rows.items()} == {1: 'locked_by_tech', 2: 'cannot_be_cleared', 3: 'can_clear', 5: 'queued'}
    assert rows[1]['districts_blocked'] == 2 and rows[1]['missing_tech'] == ['tech_x']
    assert rows[3]['districts_blocked'] == 0 and rows[3]['other_effects_while_present'] == {'pop_growth': -0.1}
    assert run.calls == [('clear_blocker', {'planet_id': 7, 'deposit_id': 3, 'dry_run': True})]


def test_list_with_the_tech_and_a_game_refusal(run):
    rows = {b['deposit_id']: b for b in run(ap._list_blockers, 7, techs=['tech_x'], ok=False)['planets'][0]['blockers']}
    assert rows[1]['status'] == 'refused' and rows[1]['ok'] is False and rows[1]['detail'] == 'game text'


def test_a_bridge_error_is_not_a_game_refusal(run, monkeypatch):
    monkeypatch.setattr(actions_expansion, '_deposit_defs', lambda: {'d_free': DEFS['d_free']})
    monkeypatch.setattr(events_db, 'table', lambda: {'d_free': '£blocker£\xa0§GWild§! Land'})
    monkeypatch.setattr(actions_government, '_CountryTriggers', lambda s: SimpleNamespace(techs=set()))
    pipe = SimpleNamespace(request=lambda op, **a: {'ok': False, 'error': 'unknown op: clear_blocker', 'output': 'bridge error: unknown op: clear_blocker'})
    r = ap._list_blockers(SimpleNamespace(snapshot=lambda age: Snap(), pipe=lambda: pipe), 7)
    row = next(b for b in r['planets'][0]['blockers'] if b['deposit_id'] == 3)
    assert row['status'] == 'not_checked' and row['ok'] is False and row['name'] == 'Wild Land'


def test_nothing_is_offered_during_colonization(run):
    rows = run(ap._list_blockers, 7, colony={'colonizing_species': 1})['planets'][0]['blockers']
    assert {b['status'] for b in rows} == {'queued', 'planet_under_colonization'} and not run.calls


@pytest.mark.parametrize('planet, deposit, colony, text', [
    (8, 6, None, 'not one of our colonies'), (9, 6, None, 'not one of our colonies'), (7, 4, None, 'not a blocker'),
    (7, 6, None, 'not a blocker'), (7, 5, None, 'already in the construction queue'), (7, 2, None, 'cannot be cleared'),
    (7, 1, None, 'tech_x'), (7, 3, {'colonizing_species': 1}, 'under colonization')])
def test_refused_before_the_game_is_asked(run, planet, deposit, colony, text):
    for dry in (True, False):
        with pytest.raises(ValueError, match=text):
            run(ap._clear_blocker, planet, deposit, dry, colony=colony)
    assert not run.calls


def test_order_goes_through_and_keeps_the_game_text(run):
    r = run(ap._clear_blocker, 7, 3)
    assert r['ok'] is True and r['output'] == 'game text' and run.calls == [('clear_blocker', {'planet_id': 7, 'deposit_id': 3, 'dry_run': False})]
    assert run(ap._clear_blocker, 7, 3, True, ok=False)['ok'] is False


def test_definitions_are_read_from_the_game_files(monkeypatch, tmp_path):
    for sub, text in (('deposit_categories', 'cat_block = { blocker = yes }\ncat_farm = { blocker = no }\n'),
                      ('deposits', '@t = 360\nd_a = { category = cat_block time = @t resources = { category = x cost = { energy = 500 } }\n'
                                   ' prerequisites = { "tech_x" } planet_modifier = { planet_max_districts_add = -3 } }\n'
                                   'd_b = { category = cat_block time = 10 can_be_cleared = { always = no } }\nd_c = { category = cat_farm }\n')):
        (tmp_path / 'common' / sub).mkdir(parents=True)
        (tmp_path / 'common' / sub / '00.txt').write_text(text)
    monkeypatch.setattr(config, 'GAME_DIR', tmp_path)
    monkeypatch.setattr(actions_expansion, '_DEPOSIT_DEFS', {})
    d = actions_expansion._deposit_defs()
    assert d['d_a']['days'] == 360 and d['d_a']['cost'] == {'energy': 500} and d['d_a']['prerequisites'] == ['tech_x']
    assert d['d_a']['planet_modifier'] == {'planet_max_districts_add': -3} and d['d_a']['never_clearable'] is False
    assert d['d_b']['never_clearable'] is True and 'blocker' not in d['d_c']


@pytest.mark.game_files
def test_real_files_have_blockers():
    b = [v for v in actions_expansion._deposit_defs().values() if v.get('blocker')]
    assert len(b) > 50 and any(v['prerequisites'] for v in b) and any(v['days'] for v in b)
