"""Minister 2256: research_project had no `append`, so a special project could not be queued behind a science ship's other
orders. The command carries the same mode field as the anomaly order (+0x2c: 1 = behind the queue, 2 = replace)."""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import actions_expansion as ax  # noqa: E402


class _Pipe:
    def __init__(self):
        self.calls = []

    def request(self, op, **kw):
        self.calls.append((op, kw))
        return {'ok': True, 'game_ok': True, 'output': 'fine'}


class _Ctx:
    def __init__(self):
        self.p = _Pipe()

    def pipe(self):
        return self.p


def test_append_reaches_the_game_and_the_default_replaces():
    ctx = _Ctx()
    r = ax._research_project(ctx, '3', '8', append=True, dry_run=True)
    assert r['ok'] and r['append'] is True and r['dry_run'] is True
    assert ax._research_project(ctx, 3, 8)['append'] is False
    assert ctx.p.calls == [
        ('fleet_research_project', {'fleet_id': 3, 'project_id': 8, 'append': True, 'dry_run': True}),
        ('fleet_research_project', {'fleet_id': 3, 'project_id': 8, 'append': False, 'dry_run': False})]


def test_core_writes_the_mode_field():
    src = (ROOT / 'native' / 'src' / 'fleet.cpp').read_text(encoding='utf-8')
    body = src[src.index('int project_raw('):src.index('int anomaly_raw(')]
    assert re.search(r'c \+ 0x2c\) = append \? 1 : 2;', body)
    ipc = (ROOT / 'native' / 'src' / 'ipc.cpp').read_text(encoding='utf-8')
    op = ipc[ipc.index('"fleet_research_project")'):ipc.index('"fleet_research_anomaly")')]
    assert 'req.find("append")' in op
