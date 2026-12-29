"""wait_month.py: a game found running at the start is paused and nothing is waited for (minister 2217.06: a manual
unpause let 20 months go by while the minister thought no waiter ran)."""
import asyncio
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / '.claude/skills/stellaris-minister/scripts'


def _load(monkeypatch):
    monkeypatch.setattr(sys, 'argv', ['wait_month.py', '1'])
    monkeypatch.syspath_prepend(str(SCRIPTS))
    spec = importlib.util.spec_from_file_location('wait_month_running_under_test', SCRIPTS / 'wait_month.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _stub(monkeypatch, wm, paused):
    sent = []

    async def flag(s):
        return paused

    async def console(s, line):
        sent.append(line)
        return {'game_date': '2219.02.20'}

    monkeypatch.setattr(wm, 'paused_flag', flag)
    monkeypatch.setattr(wm, 'console', console)
    return sent


def test_running_game_is_paused_and_alerted(monkeypatch):
    wm = _load(monkeypatch)
    sent = _stub(monkeypatch, wm, False)
    alert = asyncio.run(wm.pause_if_running(None))
    assert sent == ['game_paused true']
    assert alert.startswith('WAS RUNNING at 2219.02.20') and 'nothing was waited for' in alert


def test_paused_or_unknown_game_is_left_alone(monkeypatch):
    wm = _load(monkeypatch)
    for flag in (True, None):
        sent = _stub(monkeypatch, wm, flag)
        assert asyncio.run(wm.pause_if_running(None)) is None and sent == []


def test_main_checks_before_anything_else(monkeypatch):
    wm = _load(monkeypatch)
    src = (SCRIPTS / 'wait_month.py').read_text(encoding='utf-8')
    body = src[src.index('async def main():'):]
    assert body.index('pause_if_running(s)') < body.index('war_status(s)') < body.index("'game_paused false'")
    assert 'WAS RUNNING' in wm.USAGE
