"""wait_month.py: an idle research slot stops the wait (minister gap 2509.12: physics idle for two months)."""
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / '.claude/skills/stellaris-minister/scripts'


def _load(monkeypatch):
    monkeypatch.setattr(sys, 'argv', ['wait_month.py', 'abc'])
    monkeypatch.syspath_prepend(str(SCRIPTS))
    spec = importlib.util.spec_from_file_location('wait_month_idle_under_test', SCRIPTS / 'wait_month.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _rs(current, options):
    return {'current': current, 'options': options}


def test_idle_only_with_a_safe_option(monkeypatch):
    wm = _load(monkeypatch)
    rs = _rs({'physics': [], 'society': [{'key': 'a'}], 'engineering': []},
             {'physics': [{'key': 'p1'}, {'key': 'p2'}], 'society': [{'key': 's1'}],
              'engineering': [{'key': 'tech_jump_drive_1', 'dangerous': True}]})
    assert wm.idle_research_areas(rs) == ['physics (2 options)']   # engineering: only a dangerous option
    rs['options']['engineering'].append({'key': 'e1'})
    assert wm.idle_research_areas(rs) == ['physics (2 options)', 'engineering (1 option)']
    assert wm.idle_research_areas(_rs({'physics': []}, {'physics': []})) == []   # nothing left to research
    assert wm.idle_research_areas({}) == [] and wm.idle_research_areas(None) == []


def test_special_project_counts_as_busy(monkeypatch):
    wm = _load(monkeypatch)
    rs = _rs({'physics': [{'kind': 'special_project', 'key': None}]}, {'physics': [{'key': 'p1'}]})
    assert wm.idle_research_areas(rs) == []


def test_new_idle_ignores_slots_idle_at_start(monkeypatch):
    wm = _load(monkeypatch)
    assert wm.new_idle(['physics (2 options)'], ['physics (3 options)', 'society (1 option)']) == ['society (1 option)']
    assert wm.new_idle([], ['physics (2 options)']) == ['physics (2 options)']


def test_allow_idle_flag_is_stripped(monkeypatch):
    wm = _load(monkeypatch)
    monkeypatch.setattr(wm.asyncio, 'run', lambda coro: coro.close())
    wm.cli(['3', '--allow-idle'])
    assert (wm.DAYS, wm.MONTHS, wm.ALLOW_IDLE) == (None, 3, True)
    wm.cli(['10d'])
    assert (wm.DAYS, wm.MONTHS, wm.ALLOW_IDLE) == (10, 0, False)
    assert 'research_idle' in wm.STOP_NOTES and '--allow-idle' in wm.USAGE
