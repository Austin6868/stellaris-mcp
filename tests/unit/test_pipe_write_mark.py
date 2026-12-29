"""pipe.request records an accepted direct write (set_research / build_outpost / automate_science_ship), so a dump exported
before it is not reused by any process (minister 2212.02: physics reported idle 5 s after a pick)."""
import json

import pytest

from stellaris_mcp import actions_core, pipe


class _FakePipe(pipe.PipeClient):
    def __init__(self, resp):
        super().__init__()
        self.resp = resp

    def _connect(self):
        self._f = self

    def write(self, msg):
        self.sent = json.loads(msg)

    def close(self):
        self._f = None

    def _readline(self):
        return json.dumps({'id': self.sent['id'], **self.resp})


@pytest.fixture
def marks(monkeypatch):
    calls = []
    monkeypatch.setattr(actions_core, '_mark_write', lambda age_dump=True: calls.append(age_dump))
    return calls


@pytest.mark.parametrize('op,fields,resp,want', [
    ('research', {'tech': 'tech_power_hub_1'}, {'ok': True, 'game_ok': True}, [True]),
    ('research', {'tech': 'tech_x'}, {'ok': True, 'game_ok': False, 'output': 'no'}, []),
    ('build_outpost', {'fleet_id': 1, 'system_id': 2, 'dry_run': True}, {'ok': True, 'game_ok': True}, []),
    ('build_outpost', {'fleet_id': 1, 'system_id': 2, 'dry_run': False}, {'ok': True, 'game_ok': True}, [True]),
    ('fleets_live', {}, {'ok': True, 'game_ok': True}, []),
])
def test_accepted_direct_writes_age_the_dump(marks, op, fields, resp, want):
    _FakePipe(resp).request(op, **fields)
    assert marks == want
