"""Envoy reassignment lock (minister 2303.11): putting a second envoy on a first contact pushed out the first one, who could not
move for another 298 days and sat idle. The save's leader `cooldown` is the days left; a real order now refuses that."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import actions_leaders  # noqa: E402

_assign = getattr(actions_leaders._assign_envoy, '__wrapped__', actions_leaders._assign_envoy)
_list = getattr(actions_leaders._list_envoys, '__wrapped__', actions_leaders._list_envoys)
IDLE = {'type': 'planet', 'id': '4294967295'}
CONTACT = {'type': 'first_contact_system', 'assignment': 'first_contact', 'id': '94'}
SPY = {'type': 'spy_network', 'assignment': 'spy_network', 'id': '70'}
SECTIONS = {'first_contacts': {'contacts': {'94': {'owner': '0', 'country': '5', 'status': 'in_progress', 'leader': '34',
                                                   'location': '1'}}},
            'spy_networks': {'70': {'owner': '0', 'target': '7'}}}
TO_CONTACT = dict(mission='first_contact', country_id=5)


def _ctx(monkeypatch, mover, holder, game_ok=True):
    sent = []
    mine = {'33': {'class': 'envoy', **mover}, '34': {'class': 'envoy', **holder}}
    monkeypatch.setattr(actions_leaders, '_leader_pool', lambda s: (mine, {}))
    snap = SimpleNamespace(date='2303.11.10', player_country_id=lambda: 0, known_country_ids=lambda: {'0', '5', '7', '8'},
                           countries=lambda: {'7': {'name': 'Onotach'}, '5': {'name': 'Griffins'}},
                           _section=lambda n: SECTIONS.get(n), _system_name=lambda i: 'Sol', _leader_name=lambda i: f'Envoy{i}')
    pipe = SimpleNamespace(request=lambda *a, **k: sent.append(k) or {'game_ok': game_ok, 'output': 'x'})
    return SimpleNamespace(snapshot=lambda age: snap, pipe=lambda: pipe), sent


@pytest.mark.parametrize('post,kw', [(CONTACT, TO_CONTACT), (SPY, dict(mission='spy_network', country_id=7))])
def test_replacing_a_locked_envoy_is_refused_even_with_allow_reassign(monkeypatch, post, kw):
    ctx, sent = _ctx(monkeypatch, {'location': IDLE}, {'location': post, 'cooldown': '298'})
    with pytest.raises(ValueError) as e:
        _assign(ctx, 33, allow_reassign=True, **kw)
    msg = str(e.value)
    assert not sent and 'Envoy34 (34)' in msg and '298 days, until 2304.09.08' in msg and 'allow_strand' in msg


@pytest.mark.parametrize('flag', ['allow_strand', 'dry_run'])
def test_allow_strand_and_dry_run_only_warn(monkeypatch, flag):
    ctx, sent = _ctx(monkeypatch, {'location': IDLE}, {'location': CONTACT, 'cooldown': '298'})
    r = _assign(ctx, 33, **TO_CONTACT, **{flag: True})
    assert '298 days' in r['replaces_warning'] and '360 days' in r['lock'] and len(sent) == 1


@pytest.mark.parametrize('cd', [{}, {'cooldown': '0'}])
def test_replacing_an_envoy_who_can_move_is_only_said(monkeypatch, cd):
    ctx, sent = _ctx(monkeypatch, {'location': IDLE}, {'location': CONTACT, **cd})
    assert 'at once' in _assign(ctx, 33, **TO_CONTACT)['replaces_warning'] and len(sent) == 1


def test_a_free_post_warns_nothing(monkeypatch):
    ctx, _ = _ctx(monkeypatch, {'location': IDLE}, {'location': SPY, 'cooldown': '298'})
    assert 'replaces_warning' not in _assign(ctx, 33, **TO_CONTACT)


def test_the_holder_ordered_again_replaces_nobody(monkeypatch):
    ctx, _ = _ctx(monkeypatch, {'location': CONTACT, 'cooldown': '298'}, {'location': IDLE})
    assert 'replaces_warning' not in _assign(ctx, 33, **TO_CONTACT)


def test_a_refused_locked_envoy_gets_the_date(monkeypatch):
    ctx, _ = _ctx(monkeypatch, {'location': IDLE, 'cooldown': '298'}, {'location': IDLE}, game_ok=False)
    r = _assign(ctx, 33, mission='improve', country_id=8)
    assert not r['ok'] and r['can_move_from'] == '2304.09.08' and 'lock' not in r


def test_the_busy_text_says_an_idle_envoy_is_locked(monkeypatch):
    ctx, _ = _ctx(monkeypatch, {'location': SPY}, {'location': IDLE, 'cooldown': '298'})
    with pytest.raises(ValueError, match=r'Envoy34 \(34\) \(cannot take another post for 298 days'):
        _assign(ctx, 33, mission='improve', country_id=8)


def test_list_envoys_shows_the_lock_only_while_it_lasts(monkeypatch):
    ctx, _ = _ctx(monkeypatch, {'location': IDLE, 'cooldown': '298'}, {'location': IDLE})
    a, b = _list(ctx)['envoys']
    assert (a['locked_days'], a['can_move_from']) == (298, '2304.09.08') and 'locked_days' not in b
