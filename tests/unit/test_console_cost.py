"""Console commands are expensive (each `effect` / `trigger` holds the game's main thread ~0.33 s): the paths that
used to send more of them than needed stay lean."""
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import actions_leaders, config, console  # noqa: E402


class FakePipe:
    def __init__(self):
        self.sent = []

    def exec_console(self, line, timeout_ms=0):
        self.sent.append(line)
        return {'ok': True, 'game_ok': True, 'output': 'Executing effect script.'}


def _run(monkeypatch, lines):
    fake = FakePipe()
    monkeypatch.setattr(config, 'TRIGGER', 'pipe')
    monkeypatch.setattr(console, '_pipe', lambda: fake)
    monkeypatch.setattr(console, '_size', lambda p: 0)

    def read(p, off):
        acks = [c for c in fake.sent if 'mcp_ack_' in c]
        if p == console.GAME_LOG and acks:
            return '[12:00:00][effect_impl.cpp:1]: [2209.01.02] Log effect, file:  line: 1. ' + acks[-1].split('"')[1]
        return ''
    monkeypatch.setattr(console, '_read_from', read)
    return fake, console.GameConsole().exec_lines(lines)


def test_a_date_probe_costs_one_effect_not_two(monkeypatch):
    for probe in ('mcp_month_probe', 'mcp_before_probe', 'war_loop_probe'):
        fake, res = _run(monkeypatch, [f'effect log = "{probe}"'])
        assert len(fake.sent) == 1 and 'mcp_ack_' in fake.sent[0], fake.sent
        assert res.game_date == '2209.01.02' and res.ok
        assert len(res.outputs) == 1          # still one output per line sent


def test_other_effects_are_still_sent(monkeypatch):
    fake, res = _run(monkeypatch, ['effect log = "[Root.GetName]"', 'game_paused true'])
    assert fake.sent[:2] == ['effect log = "[Root.GetName]"', 'game_paused true'] and len(fake.sent) == 3
    assert len(res.outputs) == 2


class Ctx:
    def __init__(self, add):
        self.add, self.lines = add, []
        self.console = self

    def exec_lines(self, lines):
        import re
        self.lines += lines
        outs = []
        for ln in lines:
            checks = re.findall(r'modifier = (\w+) value ([<>]) (-?\d+)', ln)
            vals = [(self.add[m] > int(k)) if op == '>' else (self.add[m] < int(k)) for m, op, k in checks]
            ok = not any(vals) if 'NOR' in ln else all(vals)
            outs.append('Trigger returned: ' + ('TRUE' if ok else 'FALSE'))
        return type('R', (), {'outputs': outs})()


def test_leader_cap_reread_is_one_probe_when_nothing_changed(monkeypatch, tmp_path):
    monkeypatch.setattr(actions_leaders, '_cap_hint_path', lambda: tmp_path / 'hint.json')
    monkeypatch.setattr(actions_leaders, '_class_base_caps', lambda: {'commander': 3, 'scientist': 3})
    add = {'country_leader_cap_add': 0, 'country_commander_cap_add': 1, 'country_scientist_cap_add': 2}
    snap = type('S', (), {'date': '2209.01.01'})()

    actions_leaders._cap_cache.clear()
    first = Ctx(add)
    assert actions_leaders._leader_caps(first, snap)['max'] == {'commander': 4, 'scientist': 5}
    assert len(first.lines) > 20                      # the full scan, once

    actions_leaders._cap_cache.clear()                # next month, or a fresh server process
    again = Ctx(add)
    assert actions_leaders._leader_caps(again, snap)['max'] == {'commander': 4, 'scientist': 5}
    assert len(again.lines) == 1, again.lines         # "same as last time?"
    console.check_fair(again.lines)                   # and it stays inside the fair-play whitelist

    actions_leaders._cap_cache.clear()                # a value changed: the hint is refused and the scan runs again
    changed = Ctx(dict(add, country_scientist_cap_add=3))
    assert actions_leaders._leader_caps(changed, snap)['max'] == {'commander': 4, 'scientist': 6}
    assert len(changed.lines) > 20


def test_wait_month_probes_rarely_when_the_target_is_far(monkeypatch):
    monkeypatch.setattr(sys, 'argv', ['wait_month.py', '3'])
    src = (ROOT / '.claude/skills/stellaris-minister/scripts/wait_month.py').read_text(encoding='utf-8')
    ns: dict = {'sys': sys}
    exec(compile(src.split('async def console')[0].split('from mcp.client.stdio import stdio_client')[1], 'wm', 'exec'), ns)
    nap, dn = ns['nap'], ns['dn']
    target = 2209 * 12 + 4                                           # 2209.04
    assert nap(None, None, target) == 1.0
    assert nap((0.0, dn('2209.01.01')), (1.0, dn('2209.01.03')), target) == 5.0      # 88 days out at 2 days/s
    assert nap((0.0, dn('2209.03.27')), (1.0, dn('2209.03.29')), target) == 1.0      # 2 days out
    assert nap((0.0, dn('2209.02.10')), (5.0, dn('2209.02.10')), target) == 1.0      # frozen date: keep watching
    assert importlib.util.find_spec('stellaris_mcp') is not None
