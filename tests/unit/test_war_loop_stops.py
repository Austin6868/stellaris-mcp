"""war_loop STOP text lists every due ALERT (minister 2462.06), and war_watch does not stop for an enemy fleet that has not
moved while war_map shows its system ANSWERED (minister 2463.04)."""
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / '.claude' / 'skills' / 'stellaris-minister' / 'scripts'
sys.path.insert(0, str(SCRIPTS))

import war_watch  # noqa: E402

ME, FOE = '0', '9'


# ---------------- bug 1: STOP lists every due alert ----------------
def test_due_lines_list_other_alerts_once_and_skip_the_reason():
    why = "new important alerts:\ntrade: monthly trade unaffordable"
    lines = war_watch.due_alert_lines(why, [
        ["ALERT IDLE FLEET 5 1st Fleet (900) idle 19 days"],
        ["ALERT IDLE FLEET 5 1st Fleet (900) idle 19 days", "  ALERT x"],  # duplicate across sources
        ["ALERT-BAR trade: monthly trade unaffordable"],  # already shown in the reason
        None,
    ])
    assert lines == ["ALERT IDLE FLEET 5 1st Fleet (900) idle 19 days", "ALERT x"]
    assert "trade: monthly trade unaffordable" in why  # (the reason line itself is left alone)


def test_due_lines_capped():
    lines = war_watch.due_alert_lines("why", [[f"ALERT n{i}" for i in range(20)]])
    assert len(lines) == war_watch.DUE_CAP + 1 and lines[-1] == "... 5 more"
    assert war_watch.due_alert_lines("why", [[]]) == []


# ---------------- bug 2: answered threats do not stop ----------------
@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    monkeypatch.setattr(tempfile, 'gettempdir', lambda: str(tmp_path))
    from stellaris_mcp import actions_combat
    monkeypatch.setattr(actions_combat, 'hp_visible', lambda *a: False)
    monkeypatch.setattr(actions_combat, 'hp_status', lambda *a: None)
    monkeypatch.setattr(actions_combat, 'hp_text', lambda *a: '')
    war_watch.set_war_map(None)
    yield
    war_watch.set_war_map(None)


LANES = {1: [2], 2: [1, 3], 3: [2]}


def snap(enemy_at=3, enemy_power=1000, our_at=2):
    fl = {'10': {'ship_class': 'shipclass_military', 'military_power': 5000, 'name': 'Our', 'ships': [1],
                 'movement_manager': {'coordinate': {'origin': our_at}}},
          '20': {'ship_class': 'shipclass_military', 'military_power': enemy_power, 'name': 'Foe', 'ships': [2, 3],
                 'movement_manager': {'coordinate': {'origin': enemy_at}}}}
    countries = {ME: {'name': 'Us', 'fleets_manager': {'owned_fleets': [{'fleet': 10}]}},
                 FOE: {'name': 'Foe', 'fleets_manager': {'owned_fleets': [{'fleet': 20}]}}}
    sections = {'country': countries, 'fleet': fl, 'war': {'1': {'attackers': [{'country': 0}], 'defenders': [{'country': 9}]}},
                'galactic_object': {str(k): {'name': f'S{k}', 'hyperlane': [{'to': t} for t in v],
                                   **({'controller': 0} if k == 3 else {})} for k, v in LANES.items()}}
    return SimpleNamespace(date='2463.04.09', _section=lambda k: sections.get(k, {}), fog=False, player_country_id=lambda: 0)


def wm(status='answered', sys_id=3, moved=False):
    return {'assignments': [{'system_id': sys_id, 'status': status}], 'threats': [{'fleet_id': 20, 'moved_since_last': moved}]}


def run(s, m):
    war_watch.set_war_map(m)
    return war_watch.report(s)


def alerts(lines):
    return [x for x in lines if 'ALERT enemy fleet 20' in x]


def test_answered_unmoved_threat_prints_info_not_alert():
    # the fleet sat in sight at system 3 (our fleet 2 jumps away); then our fleet moved next to it: category changes only
    run(snap(our_at=1), wm())
    out = run(snap(our_at=2), wm())
    assert not alerts(out)
    assert any('answered, not stopping' in x and 'next to our fleet 10' in x for x in out)


def test_restops_when_it_moves_grows_or_answer_is_gone():
    run(snap(our_at=1), wm())
    assert alerts(run(snap(enemy_at=2, our_at=1), wm(sys_id=2)))  # moved into our fleet's system
    run(snap(our_at=1), wm())
    assert alerts(run(snap(our_at=2), wm(moved=True)))  # war_map says it moved
    run(snap(our_at=1), wm())
    assert alerts(run(snap(our_at=2, enemy_power=1200), wm()))  # power +20%
    run(snap(our_at=1), wm())
    assert alerts(run(snap(our_at=2), wm(status='send')))  # not answered


def test_answer_removed_after_suppression_alerts_later():
    run(snap(our_at=1), wm())
    assert not alerts(run(snap(our_at=2), wm()))
    assert not alerts(run(snap(our_at=2), wm()))  # still answered: quiet
    out = run(snap(our_at=2), wm(status='send'))
    assert any('no longer shows it answered' in x for x in alerts(out))
    assert not alerts(run(snap(our_at=2), wm(status='send')))  # reported once
