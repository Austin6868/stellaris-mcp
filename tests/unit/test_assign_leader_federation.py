"""assign_leader federation=true (minister 2283.08): an official represents us in our own federation, post {6, task 3, id}."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import actions_leaders  # noqa: E402

_assign = getattr(actions_leaders._assign_leader, '__wrapped__', actions_leaders._assign_leader)
_envoy = getattr(actions_leaders._assign_envoy, '__wrapped__', actions_leaders._assign_envoy)
IDLE = {'type': 'none', 'assignment': 'none', 'id': '4294967295'}
EARTH = {'type': 'planet', 'assignment': 'none', 'id': '5'}
IN_FED = {'type': 'federation', 'assignment': 'federation', 'id': '0'}
OURS = {'0': {'name': 'Galactic Partnership', 'members': ['0', '7']}}


def _run(monkeypatch, loc=IDLE, fed='0', feds=OURS, game_ok=True, cls='official', governed='5', **leader):
    sent = []
    mine = {'33': {'class': cls, 'location': loc, **leader}}
    monkeypatch.setattr(actions_leaders, '_leader_pool', lambda s: (mine, {}))
    monkeypatch.setattr(actions_leaders, 'governed_planet', lambda s, x: governed)
    snap = SimpleNamespace(player_country_id=lambda: 0, known_country_ids=lambda: {'0', '7'},
                           country=lambda i: ('0', {'federation': fed} if fed is not None else {}),
                           planet=lambda i: {'name': 'Earth'}, planets=lambda: {'5': {'name': 'Earth'}},
                           _section=lambda n: feds if n == 'federation' else {},
                           _leader_name=lambda i: f'Leader{i}')
    pipe = SimpleNamespace(request=lambda *a, **k: sent.append((a, k)) or {'game_ok': game_ok, 'output': ''})
    return SimpleNamespace(snapshot=lambda age: snap, pipe=lambda: pipe), sent


@pytest.mark.parametrize('leader', [{}, {'council_location': {'type': 'council_position', 'id': '3'}}])
def test_idle_official_goes_even_from_the_council(monkeypatch, leader):
    ctx, sent = _run(monkeypatch, **leader)
    out = _assign(ctx, 33, federation=True)
    assert sent == [(('assign_leader',), {'leader_id': 33, 'type': 6, 'target': 0, 'task': 3, 'dry_run': False})]
    assert out['ok'] and out['federation'] == 'Galactic Partnership' and 'reassign_warning' not in out


@pytest.mark.parametrize('cls', ['envoy', 'commander', 'scientist'])
def test_only_officials(monkeypatch, cls):
    ctx, sent = _run(monkeypatch, cls=cls)
    with pytest.raises(ValueError, match='must be an official'):
        _assign(ctx, 33, federation=True)
    assert not sent


@pytest.mark.parametrize('fed,feds', [(None, OURS), ('4294967295', OURS), ('0', None),
                                      ('0', {'0': {'name': 'Theirs', 'members': ['7', '8']}})])
def test_no_membership_no_order(monkeypatch, fed, feds):
    ctx, sent = _run(monkeypatch, fed=fed, feds=feds)
    with pytest.raises(ValueError, match='not a member of a federation'):
        _assign(ctx, 33, federation=True)
    assert not sent


def test_a_governor_needs_replace(monkeypatch):
    monkeypatch.setattr(actions_leaders, '_assignment', lambda s, loc: {'type': 'planet', 'id': 5, 'name': 'Earth'})
    ctx, sent = _run(monkeypatch, loc=EARTH)
    with pytest.raises(ValueError, match='governor of Earth'):
        _assign(ctx, 33, federation=True)
    assert not sent
    assert 'governor of Earth' in _assign(ctx, 33, federation=True, dry_run=True)['reassign_warning']
    assert 'governor of Earth' in _assign(ctx, 33, federation=True, replace=True)['reassign_warning']
    assert [k['dry_run'] for _, k in sent] == [True, False]


def test_a_left_over_post_and_the_same_post_are_no_conflict(monkeypatch):
    ctx, sent = _run(monkeypatch, loc=EARTH, governed=None)
    assert 'reassign_warning' not in _assign(ctx, 33, federation=True)
    ctx, sent = _run(monkeypatch, loc=IN_FED)
    assert 'reassign_warning' not in _assign(ctx, 33, federation=True) and len(sent) == 1


def test_exactly_one_target(monkeypatch):
    ctx, sent = _run(monkeypatch)
    for kw in ({}, {'federation': True, 'planet_id': 5}, {'federation': True, 'unassign': True}):
        with pytest.raises(ValueError):
            _assign(ctx, 33, **kw)
    assert not sent


def test_other_posts_keep_task_10_and_a_refusal_is_not_ok(monkeypatch):
    ctx, sent = _run(monkeypatch)
    _assign(ctx, 33, unassign=True)
    assert sent[0][1]['task'] == 10
    ctx, _ = _run(monkeypatch, game_ok=False)
    assert _assign(ctx, 33, federation=True)['ok'] is False


def test_assign_envoy_points_to_assign_leader(monkeypatch):
    ctx, sent = _run(monkeypatch, cls='envoy')
    with pytest.raises(ValueError, match='federation: true'):
        _envoy(ctx, 33, mission='federation')
    assert not sent


def test_the_post_is_shown_by_name(monkeypatch):
    ctx, _ = _run(monkeypatch)
    assert actions_leaders._assignment(ctx.snapshot(0), IN_FED)['name'] == 'Galactic Partnership'
