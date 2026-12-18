"""wait_month.py: argument parsing is a pure function, --help / a bad argument exit before touching the game."""
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / '.claude/skills/stellaris-minister/scripts'


def _load(monkeypatch, argv):
    monkeypatch.setattr(sys, 'argv', argv)
    monkeypatch.syspath_prepend(str(SCRIPTS))
    spec = importlib.util.spec_from_file_location('wait_month_under_test', SCRIPTS / 'wait_month.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)           # must not parse argv or run the wait
    return mod


def test_parse_valid_forms(monkeypatch):
    wm = _load(monkeypatch, ['wait_month.py', 'abc'])      # importing with a bad argv must be harmless
    assert wm.parse_args([]) == (None, 1)
    assert wm.parse_args(['3']) == (None, 3)
    assert wm.parse_args(['10d']) == (10, 0)


def test_help_and_bad_argument_never_connect(monkeypatch, capsys):
    wm = _load(monkeypatch, ['wait_month.py', 'abc'])      # never an argv that could run a real wait
    called = []
    monkeypatch.setattr(wm.asyncio, 'run', lambda *a, **k: called.append(a))
    for flag in ('--help', '-h'):
        with pytest.raises(SystemExit) as e:
            wm.cli([flag])
        assert e.value.code == 0
    out = capsys.readouterr()
    assert 'UNPAUSES' in out.out and 'Nd' in out.out
    for bad in ('abc', '0d', 'xd', '1.5', '3 4'):
        with pytest.raises(SystemExit) as e:
            wm.cli([bad])
        assert e.value.code == 2
    err = capsys.readouterr().err
    assert "cannot parse 'abc'" in err and 'Usage' in err
    assert not called
