"""assign_envoy improve / harm (minister 2454): list_envoys shows the save's assignment names (improve_relations);
passing one back raised before any order reached the game and looked like a silent no-op. The save's names are
aliases now, a bad mission says no order was sent, and an accepted order echoes what was ordered."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import actions_leaders  # noqa: E402

_fn = getattr(actions_leaders._assign_envoy, '__wrapped__', actions_leaders._assign_envoy)


def _run(monkeypatch, mission, game_ok=True):
    sent = []
    monkeypatch.setattr(actions_leaders, '_leader_pool', lambda s: ({'33': {'class': 'envoy'}}, {}))
    monkeypatch.setattr(actions_leaders, '_my_first_contacts', lambda s: [])
    snap = SimpleNamespace(player_country_id=lambda: 0, known_country_ids=lambda: {'0', '5'})
    pipe = SimpleNamespace(request=lambda *a, **k: sent.append(k) or {'game_ok': game_ok, 'output': ''})
    ctx = SimpleNamespace(snapshot=lambda age: snap, pipe=lambda: pipe)
    return _fn(ctx, 33, country_id=5, mission=mission), sent


@pytest.mark.parametrize('mission,task', [('improve_relations', 0), ('Improve', 0), ('harm_relations', 1)])
def test_save_assignment_names_are_accepted(monkeypatch, mission, task):
    r, sent = _run(monkeypatch, mission)
    assert sent and sent[0]['task'] == task and sent[0]['type'] == 4 and sent[0]['target'] == 5
    assert r['order']['country_id'] == 5 and 'as ordered' in r['state']


def test_unknown_mission_says_no_order_was_sent(monkeypatch):
    with pytest.raises(ValueError, match='no order was sent'):
        _run(monkeypatch, 'befriend')


def test_refused_order_says_so(monkeypatch):
    r, _ = _run(monkeypatch, 'improve', game_ok=False)
    assert r['ok'] is False and 'refused' in r['state']
