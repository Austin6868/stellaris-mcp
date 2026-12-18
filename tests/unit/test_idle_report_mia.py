"""idle_report reported a science ship that is missing in action as `science_ship_no_scientist` (the MIA warning text as the
hint), and its stale movement_manager.path.date (2247.11.25 in a 2249.03 save, time_since_last_path_update 232) made
`automation_stalled` fire as well. A missing ship takes no orders: none of the idle / stall checks apply."""
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import actions_fleets, actions_reports  # noqa: E402


def _run(monkeypatch, fleets):
    raw = {str(f['fleet_id']): {'movement_manager': {'state': 'move_idle', 'path': {'date': '2247.11.25'}}} for f in fleets}
    s = SimpleNamespace(date='2249.03.01', player_country_id=lambda: 0, _section=lambda k: raw if k == 'fleet' else {})
    ctx = SimpleNamespace(snapshot=lambda *_a, **_k: s)
    monkeypatch.setattr(actions_fleets, '_fleet_orders', lambda ctx, **kw: {'fleets': fleets})
    res = actions_reports._idle_report(ctx)
    return [t for t in res['todo'] if t.get('fleet_id') is not None]


MIA = {'fleet_id': '16777257', 'name': 'Marco Polo', 'class': 'shipclass_science_ship', 'order': 'automate_fleet_order',
       'sub_order': None, 'mia': {'type': 'mia_return_home', 'what': 'x', 'back_on': '2247.11.25', 'returns_to': None},
       'warning': 'MIA (x): not on the map'}


def test_missing_science_ship_is_not_reported_as_idle_stalled_or_scientistless(monkeypatch):
    assert _run(monkeypatch, [MIA]) == []


def test_science_ship_without_scientist_still_reported(monkeypatch):
    f = {k: v for k, v in MIA.items() if k not in ('mia', 'warning')}
    f.update(fleet_id='9', warning='没有科学家：不会勘测')
    whats = {t['what'] for t in _run(monkeypatch, [f])}
    assert 'science_ship_no_scientist' in whats
