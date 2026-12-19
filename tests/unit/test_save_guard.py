"""A state dump requested within ~0.3 s of a save cancels the save (2026-12-15: save_game returned "no file after
60 s"; reproduced 2026-12-17 with save + dump at +0.28 s). Dumps wait for a save in flight; save_game asks again."""
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import actions_core, actions_lifecycle, config, console  # noqa: E402, F401


class Pipe:
    """The game's save call returns 0 = started; the file only appears from the `writes_on`-th request on."""

    def __init__(self, folder, writes_on):
        self.folder, self.writes_on, self.calls = folder, writes_on, 0

    def request(self, op, **kw):
        assert op == 'save_game'
        self.calls += 1
        if self.calls >= self.writes_on:
            (self.folder / f"{kw['name']}.sav").write_bytes(b'not a zip')
        return {'game_ok': True, 'output': '(save_game returned 0)'}


class Ctx:
    def __init__(self, pipe):
        self.p = pipe

    def pipe(self):
        return self.p


def _setup(tmp_path, monkeypatch):
    folder = tmp_path / 'save games' / 'une_1'
    folder.mkdir(parents=True)
    monkeypatch.setattr(config, 'USER_DIR', tmp_path)
    monkeypatch.setattr(config, 'SAVE_DIR', tmp_path / 'save games')
    monkeypatch.setattr(actions_lifecycle, '_SAVE_RETRY_S', 0.3)
    monkeypatch.setattr(actions_lifecycle, '_SAVE_SETTLE_S', 0.0)
    return folder


def test_save_game_asks_again_when_the_first_request_wrote_nothing(tmp_path, monkeypatch):
    folder = _setup(tmp_path, monkeypatch)
    pipe = Pipe(folder, writes_on=2)
    r = actions_lifecycle._save_game(Ctx(pipe), 'minister_c9', overwrite=True)
    assert r['ok'] is True and r['save'] == 'une_1/minister_c9.sav'
    assert pipe.calls == 2 and r['attempts'] == 2


def test_save_game_reports_one_attempt_and_still_fails_honestly(tmp_path, monkeypatch):
    folder = _setup(tmp_path, monkeypatch)
    ok = actions_lifecycle._save_game(Ctx(Pipe(folder, writes_on=1)), 'a', overwrite=True)
    assert ok['ok'] is True and ok['attempts'] == 1
    never = Pipe(folder, writes_on=99)
    bad = actions_lifecycle._save_game(Ctx(never), 'b', overwrite=True)
    assert bad['ok'] is False and never.calls == actions_lifecycle._SAVE_ATTEMPTS and 'error' in bad


def test_no_marker_is_left_behind_after_a_save(tmp_path, monkeypatch):
    from stellaris_mcp import save_guard
    folder = _setup(tmp_path, monkeypatch)
    actions_lifecycle._save_game(Ctx(Pipe(folder, writes_on=1)), 'a', overwrite=True)
    assert not save_guard.marker().exists()
    actions_lifecycle._save_game(Ctx(Pipe(folder, writes_on=99)), 'b', overwrite=True)
    assert not save_guard.marker().exists()


def test_a_dump_waits_for_a_save_in_flight(tmp_path, monkeypatch):
    from stellaris_mcp import save_guard
    monkeypatch.setattr(config, 'USER_DIR', tmp_path)
    save_guard.begin()
    threading.Timer(0.4, save_guard.end).start()
    t0 = time.time()
    waited = save_guard.wait_clear(max_wait=5.0)
    assert 0.3 < time.time() - t0 < 3.0 and waited > 0.3
    assert save_guard.wait_clear(max_wait=5.0) == 0.0  # nothing in flight: no wait at all


def test_a_marker_from_a_dead_process_does_not_block_dumps(tmp_path, monkeypatch):
    import os
    from stellaris_mcp import save_guard
    monkeypatch.setattr(config, 'USER_DIR', tmp_path)
    save_guard.begin()
    old = time.time() - save_guard.STALE_S - 5
    os.utime(save_guard.marker(), (old, old))
    t0 = time.time()
    save_guard.wait_clear(max_wait=5.0)
    assert time.time() - t0 < 0.5


def test_every_dump_request_checks_for_a_save_in_flight(monkeypatch):
    """exec_lines is the only issuer of debug_dumpgamestate (static check in test_static_pitfalls); it must wait
    before it sends one, also when the caller typed the dump command itself."""
    waits = []
    monkeypatch.setattr(console.save_guard, 'wait_clear', lambda *a, **k: waits.append(1) or 0.0)

    class Stop(Exception):
        pass

    def boom(*a, **k):
        raise Stop

    monkeypatch.setattr(console, '_stat', boom)  # first thing exec_lines does under its lock
    g = console.GameConsole()
    for lines, refresh in (([], True), (['debug_dumpgamestate mcp'], False)):
        try:
            g.exec_lines(lines, refresh_snapshot=refresh)
        except Stop:
            pass
    assert len(waits) == 2
    try:
        g.exec_lines(['game_paused true'])
    except Stop:
        pass
    assert len(waits) == 2  # no dump in the batch: no wait


def test_save_game_does_not_say_save_requested_when_the_name_is_taken(tmp_path, monkeypatch):
    """Minister, 2254.10: ok false + "already exists" next to the output "save requested: ... (game returned 1)"."""
    folder = _setup(tmp_path, monkeypatch)
    old = folder / 'minister_c9.sav'
    old.write_bytes(b'old')

    class Taken:
        def request(self, op, **kw):
            return {'game_ok': True, 'output': 'save requested: minister_c9 (game returned 1)'}

    r = actions_lifecycle._save_game(Ctx(Taken()), 'minister_c9')
    assert r['ok'] is False and r['file_written'] is False
    assert 'save requested' not in r.get('output', '') and 'overwrite=true' in r['error']
    assert old.read_bytes() == b'old'
