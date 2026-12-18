"""`_mark_write` sets the dump's mtime an hour back. Another process that is waiting for its own export must not take that
backwards step for the finished export and read the pre-order dump."""
import os
import threading
import time

import pytest
from stellaris_mcp import console


@pytest.fixture
def dump(tmp_path, monkeypatch):
    p = tmp_path / 'dump.sav.txt'
    p.write_text('old', encoding='utf-8')
    monkeypatch.setattr(console, 'dump_path', lambda: p)
    return p


def _age(p):
    t = time.time() - 3600
    os.utime(p, (t, t))


def test_an_aged_dump_is_not_a_finished_export(dump):
    before = console._stat(dump)
    _age(dump)
    with pytest.raises(console.ConsoleError):
        console._wait_dump_written(before, 1.0)


def test_a_new_export_is_still_seen_after_ageing(dump):
    before = console._stat(dump)
    _age(dump)
    timer = threading.Timer(0.5, lambda: dump.write_text('new', encoding='utf-8'))    # same size as the old one
    timer.start()
    console._wait_dump_written(before, 5.0)
    timer.join()
    assert dump.read_text(encoding='utf-8') == 'new'


def test_an_export_aged_right_after_it_was_written_counts(dump):
    before = console._stat(dump)
    dump.write_text('a longer new dump', encoding='utf-8')
    _age(dump)
    console._wait_dump_written(before, 3.0)
