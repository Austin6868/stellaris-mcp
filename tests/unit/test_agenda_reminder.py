"""Minister, 2254.01 (campaign 9): a finished council agenda was noticed only because the agenda list was opened. The
`agenda_ready` alert existed, but only war_loop printed it: the peacetime summary (tick.py) reads idle_report, which had
no agenda check. A failed agenda read was silent as well."""
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))
sys.path.insert(0, str(ROOT / '.claude' / 'skills' / 'stellaris-minister' / 'scripts'))

import tick_lib as T  # noqa: E402
from stellaris_mcp import actions_fleets, actions_government, actions_reports  # noqa: E402


def _report(monkeypatch, live, agenda='agenda_open_arms'):
    gov = {'council_agenda': agenda} if agenda else {}
    s = SimpleNamespace(date='2254.01.02', player_country_id=lambda: 0, _section=lambda k: {},
                        country=lambda _i: ('0', {'government': gov}))
    monkeypatch.setattr(actions_fleets, '_fleet_orders', lambda ctx, **kw: {'fleets': []})
    monkeypatch.setattr(actions_government, 'agenda_live', lambda ctx: live)
    return actions_reports._idle_report(SimpleNamespace(snapshot=lambda *_a, **_k: s))


def _agenda(rep):
    return [t for t in rep['todo'] if t['what'].startswith('agenda')]


def test_finished_agenda_is_in_the_idle_report_and_the_peacetime_alerts(monkeypatch):
    rep = _report(monkeypatch, {'progress': 7381.0, 'cost': 7343.0, 'ready': 1})
    (item,) = _agenda(rep)
    assert item['what'] == 'agenda_ready' and 'launch_agenda' in item['hint'] and item['name']
    (alert,) = [a for a in T.alerts({'idle_report': {'todo': [item]}}) if 'agenda' in a['key']]
    assert 'None' not in alert['text'] and 'launch_agenda' in alert['drill']


def test_agenda_in_progress_is_not_reported(monkeypatch):
    rep = _report(monkeypatch, {'progress': 100.0, 'cost': 7343.0, 'ready': 0})
    assert _agenda(rep) == [] and not any('agenda' in e for e in rep['errors'])


def test_no_agenda_running_is_reported(monkeypatch):
    (item,) = _agenda(_report(monkeypatch, {'progress': 0.0, 'cost': 0.0, 'ready': 0}, agenda=None))
    assert item['what'] == 'agenda_not_set' and 'set_agenda' in item['hint']
    (alert,) = [a for a in T.alerts({'idle_report': {'todo': [item]}}) if 'agenda' in a['key']]
    assert 'None' not in alert['text'] and 'set_agenda' in alert['drill']


def test_unreadable_agenda_is_an_error_not_silence(monkeypatch):
    rep = _report(monkeypatch, None)
    assert _agenda(rep) == [] and any('agenda' in e for e in rep['errors'])


def test_failed_idle_checks_show_in_the_peacetime_alerts(monkeypatch):
    rep = _report(monkeypatch, None)
    (alert,) = [a for a in T.alerts({'idle_report': {'todo': [], 'errors': rep['errors']}}) if a['key'] == 'idle_report_errors']
    assert 'agenda' in alert['text'] and alert['drill']
    assert T.alerts({'idle_report': {'todo': [], 'errors': []}}) == []
