"""wait_month.py must not call a running game stalled (minister, 2026-12-18: "STALLED: date frozen" while the game ran,
and the script then paused it). The date probe can come back empty (its date is read from game.log, which is given
3 s to flush), and an empty probe used to count as a frozen date. The game's own pause flag decides now."""
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / '.claude/skills/stellaris-minister/scripts'


def _load(monkeypatch):
    monkeypatch.setattr(sys, 'argv', ['wait_month.py', 'abc'])
    monkeypatch.syspath_prepend(str(SCRIPTS))
    spec = importlib.util.spec_from_file_location('wait_month_stall_under_test', SCRIPTS / 'wait_month.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_probe_without_a_date_is_not_a_frozen_date(monkeypatch):
    wm = _load(monkeypatch)
    w = wm.StallWatch('2246.11.01', now=0.0)
    for t in (5.0, 10.0, 15.0, 20.0, 25.0):
        w.observe(None, now=t)                       # five probes in a row came back without a date
        assert w.verdict(now=t, paused=False) is None


def test_running_game_with_a_slow_date_keeps_waiting(monkeypatch):
    wm = _load(monkeypatch)
    w = wm.StallWatch('2246.11.01', now=0.0)
    for t in (5.0, 10.0, 16.0, 30.0):
        w.observe('2246.11.01', now=t)               # same date read back, but the game says it is running
        assert w.verdict(now=t, paused=False) is None
    w.observe('2246.11.02', now=31.0)
    assert w.frozen_s == 0.0


def test_game_paused_by_itself_stops_within_seconds(monkeypatch):
    wm = _load(monkeypatch)
    w = wm.StallWatch('2246.11.01', now=0.0)
    w.observe('2246.11.02', now=1.0)
    w.observe('2246.11.02', now=2.0)
    assert w.verdict(now=2.0, paused=True) is None   # one second: could be the tick between two days
    w.observe('2246.11.02', now=5.0)
    assert w.verdict(now=5.0, paused=True) == 'paused'


def test_paused_game_stops_even_when_the_date_cannot_be_read(monkeypatch):
    wm = _load(monkeypatch)
    w = wm.StallWatch('2246.11.01', now=0.0)
    w.observe(None, now=3.0)
    w.observe(None, now=6.0)
    assert w.verdict(now=6.0, paused=True) == 'paused'


def test_last_resorts_are_reported_apart(monkeypatch):
    wm = _load(monkeypatch)
    w = wm.StallWatch('2246.11.01', now=0.0)
    w.observe('2246.11.01', now=100.0)
    assert w.verdict(now=100.0, paused=False) == 'frozen'      # frozen far too long for a running game
    w = wm.StallWatch('2246.11.01', now=0.0)
    w.observe(None, now=100.0)
    assert w.verdict(now=100.0, paused=False) == 'no_date'     # nothing readable: say so, do not call it frozen
    w = wm.StallWatch('2246.11.01', now=0.0)                   # pause flag unknown (old core): the old 15 s rule
    w.observe('2246.11.01', now=16.0)
    assert w.verdict(now=16.0, paused=None) == 'frozen'
    w = wm.StallWatch('2246.11.01', now=0.0)
    w.observe(None, now=16.0)
    assert w.verdict(now=16.0, paused=None) is None


def test_every_verdict_has_a_message_and_the_loop_asks_the_pause_flag(monkeypatch):
    wm = _load(monkeypatch)
    assert set(wm.STOP_NOTES) == {'paused', 'frozen', 'no_date', 'war_change', 'research_idle'}  # war_change: minister 2442.12, research_idle: 2509.12
    src = (SCRIPTS / 'wait_month.py').read_text(encoding='utf-8')
    assert 'lifecycle_status' in src
    assert 'elif time.time() - last_change > 15' not in src


def test_a_wait_that_ends_with_popups_open_says_so(monkeypatch):
    """Minister, 2026-12-18: 'paused 2250.1.2 -> 2250.4.3' with no note while popups were open. Popups that do not
    pause the game do not stop the wait, so the end line names them whatever ended the wait."""
    wm = _load(monkeypatch)
    assert wm.popup_note(None) == '' and wm.popup_note(0) == ''
    assert '2 popup' in wm.popup_note(2) and 'list_popups' in wm.popup_note(2)
    line = wm.end_line('2250.1.2', '2250.4.3', '', 2)
    assert line.startswith('paused 2250.1.2 -> 2250.4.3') and '2 popup' in line
    assert wm.end_line('2250.1.2', '2250.4.3', '', 0) == 'paused 2250.1.2 -> 2250.4.3'
    stopped = wm.end_line('2249.12.3', '2250.1.1', wm.STOP_NOTES['paused'], 1)
    assert 'STOPPED' in stopped and '1 popup' in stopped
