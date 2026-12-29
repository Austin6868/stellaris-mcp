"""A native error response carries its text in 'output', where the actions read the refusal (minister 2205.05)."""
import json

from stellaris_mcp import pipe


class _FakeFile:
    def __init__(self, reply: dict):
        self.reply = reply
        self.sent = b''

    def write(self, b):
        self.sent += b

    def read(self, n):
        rid = json.loads(self.sent.decode())['id']
        return (json.dumps({'id': rid, **self.reply}) + '\n').encode()

    def close(self):
        pass


def _client(reply):
    c = pipe.PipeClient()
    c._connect = lambda: setattr(c, '_f', _FakeFile(reply))
    return c


def test_error_is_copied_into_output():
    r = _client({'ok': False, 'error': 'unknown op: fleet_colonize'}).request('fleet_colonize', fleet_id=1)
    assert r['output'] == 'bridge error: unknown op: fleet_colonize'
    assert r['ok'] is False


def test_game_output_is_kept():
    r = _client({'ok': True, 'game_ok': False, 'output': 'NOT_ENOUGH', 'error': 'x'}).request('op')
    assert r['output'] == 'NOT_ENOUGH'


def test_plain_success_untouched():
    r = _client({'ok': True, 'game_ok': True}).request('op')
    assert 'output' not in r
