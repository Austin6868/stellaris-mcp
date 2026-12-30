"""Minister 2326.02: the federation representative post stood empty unnoticed, cohesion sat at -100, the federation fell below
level 3 and a monthly influence income stopped. federation_status, income_by_category and the tick lines report all of it."""
import copy
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from stellaris_mcp import actions_registry  # noqa: F401  (imported first: its first import reloads the parts)
from stellaris_mcp import actions_alerts as aa
from stellaris_mcp import actions_federation as af

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_tick_lib import T, base, keys  # noqa: E402

STARTS = {'default_federation': [0.0, 1200.0, 3600.0, 8400.0, 18000.0]}


def _fn(f):
    return getattr(f, '__wrapped__', f)


def _ctx(monkeypatch, xp=3500, level=2, cohesion=-100, leaders=None, country=None, members=('0', '5')):
    monkeypatch.setattr(af, '_FED_LEVELS', STARTS)
    fed = {'7': {'name': {'key': 'Concord'}, 'members': list(members), 'associates': ['0'], 'leader': '5', 'federation_progression': {
        'federation_type': 'default_federation', 'experience': xp, 'levels': level, 'cohesion': cohesion}}}
    c = {'federation': '7', 'owned_leaders': ['11', '12'], **(country or {})}
    sec = {'federation': fed, 'leaders': leaders or {}}
    s = SimpleNamespace(country=lambda _c: ('0', c), _section=lambda k: sec.get(k, {}), _section_any=lambda k: None, date='2326.02.01',
                        countries=lambda: {}, _leader_name=lambda i: f'L{i}')
    return SimpleNamespace(snapshot=lambda _a: s)


def _at(fid):
    return {'location': {'type': 'federation', 'assignment': 'federation', 'id': fid}, 'level': 4}


def test_level_distances_and_the_empty_post(monkeypatch):
    # 99 stands in our federation but is another member's leader; 11 is ours but stands in another one
    r = _fn(af._federation_status)(_ctx(monkeypatch, leaders={'99': _at('7'), '11': _at('8')}))
    assert r['representative_vacant'] is True and r['representative'] is None and r['cohesion'] == -100
    assert (r['level_starts_at'], r['experience_above_level_loss'], r['next_level_at'], r['experience_to_next_level']) == (1200, 2300, 3600, 100)


def test_our_representative_is_found(monkeypatch):
    r = _fn(af._federation_status)(_ctx(monkeypatch, leaders={'12': _at('7')}))
    assert r['representative'] == {'leader_id': 12, 'name': 'L12', 'level': 4} and r['representative_vacant'] is False


def test_first_and_last_level(monkeypatch):
    r = _fn(af._federation_status)(_ctx(monkeypatch, xp=10, level=1))
    assert 'experience_above_level_loss' not in r and r['experience_to_next_level'] == 1190
    r = _fn(af._federation_status)(_ctx(monkeypatch, xp=19000, level=5))
    assert r['max_level'] is True and 'experience_to_next_level' not in r and r['experience_above_level_loss'] == 1000


def test_an_associate_has_no_post_and_no_federation_is_no_error(monkeypatch):
    assert 'representative_vacant' not in _fn(af._federation_status)(_ctx(monkeypatch, members=('5',)))
    r = _fn(af._federation_status)(_ctx(monkeypatch, country={'federation': '4294967295'}))
    assert r['in_federation'] is False


@pytest.mark.game_files
def test_level_starts_from_the_game_files(monkeypatch):
    monkeypatch.setattr(af, '_FED_LEVELS', {})
    assert af._fed_level_starts('default_federation') == STARTS['default_federation']


def test_income_that_stopped_last_month(monkeypatch):
    b = {'last_month': {'income': {'federation': {'influence': 1.0}, 'planet': {'energy': 5.0, 'food': 2}}},
         'current_month': {'income': {'planet': {'energy': 4.0}, 'none': {}}}}
    ctx = _ctx(monkeypatch, country={'budget': b})
    r = _fn(aa._income_by_category)(ctx)
    assert r['income'] == {'planet': {'energy': 4.0}}
    assert r['lost_since_last_month'] == [{'category': 'federation', 'resource': 'influence', 'was': 1.0},
                                          {'category': 'planet', 'resource': 'food', 'was': 2.0}]
    r = _fn(aa._income_by_category)(ctx, resource='influence')
    assert r['income'] == {} and [x['category'] for x in r['lost_since_last_month']] == ['federation']


FD = {'in_federation': True, 'federation_id': '7', 'cohesion': -100.0, 'level': 2, 'experience': 3500.0,
      'experience_above_level_loss': 2300.0, 'experience_to_next_level': 100.0, 'representative': None, 'representative_vacant': True}


def test_tick_alerts_for_the_federation():
    d = base()
    assert not {k for k in keys(T.alerts(d)) if 'federation' in k or 'income' in k}
    d['federation'] = FD
    al = {a['key']: a['text'] for a in T.alerts(d, old={'date': '2325.07.01', 'federation': {'id': '7', 'cohesion': -88}})}
    assert 'federation_no_representative' in al
    assert 'cohesion -100 (-12 since 2325.07.01)' in al['federation_cohesion'] and '100 to level 3' in al['federation_cohesion']
    # another federation, or no earlier look: no change is claimed
    for old in (None, {'federation': {'id': '9', 'cohesion': 50}}):
        assert 'since' not in {a['key']: a['text'] for a in T.alerts(d, old=old)}['federation_cohesion']
    d['federation'] = {**FD, 'cohesion': 40.0, 'representative_vacant': False, 'representative': {'name': 'A'}}
    assert not {k for k in keys(T.alerts(d)) if 'federation' in k}


def test_tick_alert_for_lost_income():
    d = base()
    d['income']['lost_since_last_month'] = [{'category': 'federation', 'resource': 'influence', 'was': 1.0}]
    (a,) = [a for a in T.alerts(d) if a['key'] == 'income_lost']
    assert 'influence +1 from federation' in a['text']
    d = base()  # lost between two looks further apart than a month
    (a,) = [a for a in T.alerts(d, old={'income': {'federation/influence': 1.0, 'country_base/influence': 3.0}}) if a['key'] == 'income_lost']
    assert a['text'].count('from') == 1
    d['income'] = {'error': 'boom'}  # a failed report is not "all income gone"
    assert 'income_lost' not in keys(T.alerts(d, old={'income': {'federation/influence': 1.0}}))


def test_tick_facts_and_diff():
    d = base()
    d['federation'] = {**FD, 'level': 3, 'representative_vacant': False}
    d['income']['income']['federation'] = {'influence': 1.0}
    old = T.facts(d)
    new = T.facts({**copy.deepcopy(base()), 'federation': FD})
    text = '\n'.join(T.diff_facts(old, new))
    assert 'income stopped: influence +1 from federation' in text
    assert 'federation level 3 -> 2' in text and 'representative post went empty' in text
