"""assign_envoy (minister 2274.07): an envoy was pulled off improve_relations with a Fallen Empire by mistake and nothing said
it was busy. A real order now refuses a busy envoy unless allow_reassign; a dry run warns; idle envoys go as before."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import actions_leaders  # noqa: E402

_fn = getattr(actions_leaders._assign_envoy, '__wrapped__', actions_leaders._assign_envoy)
IDLE = {'type': 'none', 'assignment': 'none', 'id': '4294967295'}
IMPROVE_7 = {'type': 'empire', 'assignment': 'improve_relations', 'id': '7'}
SPY = {'type': 'spy_network', 'assignment': 'spy_network', 'id': '70'}


def _fc(st):
    return {'owner': '0', 'country': '5', 'status': st, 'leader': '4294967295', 'location': '1'}


SECTIONS = {'first_contacts': {'contacts': {'94': _fc('in_progress'), '95': dict(_fc('aborted'), country='9')}},
            'spy_networks': {'70': {'owner': '0', 'target': '7'}}}


def _run(monkeypatch, loc, other=IDLE, **kw):
    sent = []
    mine = {'33': {'class': 'envoy', 'location': loc}, '34': {'class': 'envoy', 'location': other},
            '35': {'class': 'scientist', 'location': IDLE}}
    monkeypatch.setattr(actions_leaders, '_leader_pool', lambda s: (mine, {}))
    snap = SimpleNamespace(player_country_id=lambda: 0, known_country_ids=lambda: {'0', '5', '7', '8'},
                           countries=lambda: {'7': {'name': 'Onotach'}, '5': {'name': 'Revenants'}},
                           _section=lambda n: SECTIONS.get(n), _system_name=lambda i: 'Sol', _leader_name=lambda i: f'Envoy{i}')
    pipe = SimpleNamespace(request=lambda *a, **k: sent.append(k) or {'game_ok': True, 'output': ''})
    return (lambda: _fn(SimpleNamespace(snapshot=lambda age: snap, pipe=lambda: pipe), 33, **kw)), sent


MOVES = [dict(mission='first_contact', country_id=5), dict(mission='spy_network', country_id=7),
         dict(mission='improve', country_id=8), dict(mission='harm', country_id=7)]


@pytest.mark.parametrize('kw', MOVES)
def test_busy_envoy_is_refused_and_nothing_is_sent(monkeypatch, kw):
    go, sent = _run(monkeypatch, IMPROVE_7, **kw)
    with pytest.raises(ValueError) as e:
        go()
    msg = str(e.value)
    assert not sent and 'improve_relations' in msg and 'country 7' in msg and 'Envoy34 (34)' in msg and 'allow_reassign' in msg


@pytest.mark.parametrize('kw', MOVES)
@pytest.mark.parametrize('flag', ['allow_reassign', 'dry_run'])
def test_override_and_dry_run_only_warn(monkeypatch, kw, flag):
    go, sent = _run(monkeypatch, IMPROVE_7, **kw, **{flag: True})
    assert 'is busy' in go()['reassign_warning'] and len(sent) == 1


@pytest.mark.parametrize('loc', [IDLE, None, {'type': 'first_contact_system', 'assignment': 'first_contact', 'id': '95'}])
def test_idle_or_dead_contact_envoy_goes(monkeypatch, loc):
    go, sent = _run(monkeypatch, loc, mission='improve', country_id=8)
    assert 'reassign_warning' not in go() and len(sent) == 1


@pytest.mark.parametrize('loc,kw', [
    (IMPROVE_7, dict(mission='improve', country_id=7)), (SPY, dict(mission='spy_network', country_id=7)),
    ({'type': 'first_contact_system', 'assignment': 'first_contact', 'id': '94'}, dict(mission='first_contact', country_id=5))])
def test_the_same_post_again_is_not_a_move(monkeypatch, loc, kw):
    go, sent = _run(monkeypatch, loc, **kw)
    assert 'reassign_warning' not in go() and len(sent) == 1


def test_recall_is_not_guarded(monkeypatch):
    go, sent = _run(monkeypatch, IMPROVE_7, recall=True)
    assert go()['ok'] and len(sent) == 1


def test_no_idle_envoy_is_said(monkeypatch):
    go, _ = _run(monkeypatch, IMPROVE_7, other=SPY, mission='improve', country_id=8)
    with pytest.raises(ValueError, match='No envoy is idle'):
        go()
