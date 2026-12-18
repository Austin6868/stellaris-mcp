"""assign_envoy first_contact: after an accepted order the returned first_contact block says the envoy is assigned
(2026-12-18 minister report: it showed the pre-order state, envoy_id None, and looked like a failed order)."""
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import actions_leaders  # noqa: E402

FC = {'first_contact_id': 12, 'country_id': 5, 'status': 'in_progress', 'envoy_id': None}


def _run(monkeypatch, game_ok=True, dry_run=False):
    monkeypatch.setattr(actions_leaders, '_leader_pool', lambda s: ({'33': {'class': 'envoy'}}, {}))
    monkeypatch.setattr(actions_leaders, '_my_first_contacts', lambda s: [dict(FC)])
    pipe = SimpleNamespace(request=lambda *a, **k: {'game_ok': game_ok, 'output': 'ok'})
    ctx = SimpleNamespace(snapshot=lambda age: object(), pipe=lambda: pipe)
    return actions_leaders._assign_envoy.__wrapped__(ctx, 33, country_id=5, mission='first_contact', dry_run=dry_run) \
        if hasattr(actions_leaders._assign_envoy, '__wrapped__') else \
        actions_leaders._assign_envoy(ctx, 33, country_id=5, mission='first_contact', dry_run=dry_run)


def test_accepted_order_shows_assigned_envoy(monkeypatch):
    fc = _run(monkeypatch)['first_contact']
    assert fc['envoy_id'] == 33 and fc['envoy_assigned_by_this_order'] is True
    assert 'as ordered' in fc['state']


def test_refused_order_keeps_pre_order_state(monkeypatch):
    fc = _run(monkeypatch, game_ok=False)['first_contact']
    assert fc['envoy_id'] is None and 'envoy_assigned_by_this_order' not in fc


def test_dry_run_keeps_pre_order_state(monkeypatch):
    fc = _run(monkeypatch, dry_run=True)['first_contact']
    assert fc['envoy_id'] is None and 'envoy_assigned_by_this_order' not in fc
