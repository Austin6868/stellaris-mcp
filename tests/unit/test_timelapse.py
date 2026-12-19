"""tools/timelapse.py: the parts that need neither Windows nor a running game."""
import argparse
import json
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
import timelapse as tl  # noqa: E402


def _decode_png(data: bytes):
    assert data[:8] == b'\x89PNG\r\n\x1a\n'
    pos, idat, ihdr = 8, b'', None
    while pos < len(data):
        n, tag = struct.unpack('>I4s', data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        (crc,) = struct.unpack('>I', data[pos + 8 + n:pos + 12 + n])
        assert crc == zlib.crc32(tag + body) & 0xFFFFFFFF
        if tag == b'IHDR':
            ihdr = struct.unpack('>IIBBBBB', body)
        elif tag == b'IDAT':
            idat += body
        pos += 12 + n
    w, h, depth, ctype, _, _, _ = ihdr
    assert (depth, ctype) == (8, 2)
    raw = zlib.decompress(idat)
    stride = w * 3
    rows = []
    for y in range(h):
        row = raw[y * (stride + 1):(y + 1) * (stride + 1)]
        assert row[0] == 0
        rows.append(row[1:])
    return w, h, b''.join(rows)


def test_png_round_trip():
    w, h = 7, 5
    rgb = bytes((x * 31 + y * 17 + c * 5) % 256 for y in range(h) for x in range(w) for c in range(3))
    assert _decode_png(tl.png_encode(w, h, rgb)) == (w, h, rgb)


def test_png_rejects_wrong_length():
    try:
        tl.png_encode(2, 2, b'\x00' * 11)
    except ValueError:
        return
    raise AssertionError('a short buffer must be refused')


def test_bgra_to_rgb():
    assert tl.bgra_to_rgb(bytes([1, 2, 3, 255, 4, 5, 6, 255])) == bytes([3, 2, 1, 6, 5, 4])


def test_parse_and_format_date():
    assert tl.parse_date('2243.4.3') == (2243, 4, 3)
    assert tl.format_date('2243.4.3') == '2243.04.03'
    assert tl.format_date('2243.04.03') == '2243.04.03'
    for bad in (None, '', 'x', '2243.13.01', '2243.01.31', '2243.00.10'):
        assert tl.parse_date(bad) is None


def test_day_arithmetic_uses_a_12_by_30_calendar():
    assert tl.days_between('2200.01.01', '2200.01.31') is None
    assert tl.days_between('2200.01.01', '2200.01.30') == 29
    assert tl.days_between('2200.12.30', '2201.01.01') == 1
    assert tl.days_between('2200.01.01', '2201.01.01') == 360
    assert tl.days_between('2201.01.01', '2200.01.01') == -360
    assert tl.days_between('x', '2200.01.01') is None


def test_should_capture():
    assert tl.should_capture(None, '2200.01.01', 30)
    assert not tl.should_capture(None, None, 30)
    assert not tl.should_capture('2200.01.01', None, 30)
    assert not tl.should_capture('2200.01.01', '2200.01.01', 30)
    assert not tl.should_capture('2200.01.01', '2200.01.30', 30)
    assert tl.should_capture('2200.01.01', '2200.02.01', 30)
    assert tl.should_capture('2200.12.15', '2201.01.15', 30)
    assert tl.should_capture('2200.01.01', '2200.01.02', 1)
    assert tl.should_capture('2200.05.01', '2200.01.01', 30)  # an earlier save was loaded


def test_scaled_size():
    assert tl.scaled_size(2000, 1392, 1280) == (1280, 891)
    assert tl.scaled_size(2000, 1392, 480) == (480, 334)
    assert tl.scaled_size(800, 600, 1280) == (800, 600)
    assert tl.scaled_size(2000, 1392, 0) == (2000, 1392)
    assert tl.scaled_size(2000, 1, 10) == (10, 1)


def test_frame_line_format():
    line = tl.frame_line(12, 1700000000.12345, '2243.04.06')
    assert line.endswith('\n')
    assert json.loads(line) == {'seq': 12, 'file': 'f_000012.png', 'wall': 1700000000.123, 'date': '2243.04.06',
                                'in_view': None}
    assert json.loads(tl.frame_line(1, 1.0, None))['date'] is None


def test_default_out_dir_is_outside_the_repo():
    p = tl.default_out_dir(0, {'LOCALAPPDATA': 'X:/local'})
    assert p.parent == Path('X:/local') / 'stellaris_mcp' / 'timelapse'
    assert tl.current_file({'LOCALAPPDATA': 'X:/local'}).parent == p.parent


def test_a_paused_game_gets_no_frames_in_seconds_mode():
    """2026-12-18: a fixed-interval recording of a paused game is one picture repeated; the paused flag is read from
    the core (`lifecycle_status`), never with the console line `game_paused`, which toggles the pause."""
    assert tl.seconds_due(100.0, 96.0, 3.0, False) is True
    assert tl.seconds_due(100.0, 96.0, 3.0, None) is True        # flag unreadable: keep recording
    assert tl.seconds_due(100.0, 96.0, 3.0, True) is False
    assert tl.seconds_due(100.0, 98.0, 3.0, False) is False
    src = (Path(tl.__file__)).read_text(encoding='utf-8')
    assert "exec_lines(['game_paused" not in src and "exec_console('game_paused" not in src


def test_only_a_view_of_the_empire_is_recorded():
    """2026-12-19: 357 of 400 frames showed empty space and nothing noticed."""
    galaxy = {'galaxy_map': True, 'x': 0, 'y': 0, 'height': 900}
    assert tl.view_problem(galaxy, 1.0) == ''
    assert tl.view_problem(galaxy, tl.MIN_SHARE) == ''
    assert 'empire' in tl.view_problem(galaxy, 0.0)
    assert 'system' in tl.view_problem({**galaxy, 'galaxy_map': False}, 1.0)
    assert tl.view_problem(None, None) == ''         # bridge not reachable: keep recording, as without a date
    assert tl.view_problem(galaxy, None) == ''       # no dump of the empire yet


def test_a_skipped_view_leaves_the_frame_due(tmp_path, monkeypatch):
    """The recorder writes nothing while the view is empty and takes the frame as soon as the empire is back."""
    views = iter([('the empire is out of view', 0.0), ('the empire is out of view', 0.0), ('', 0.9)])
    monkeypatch.setattr(tl.keyboard, 'find_game_window', lambda: 1)
    monkeypatch.setattr(tl, 'window_ready', lambda hwnd: (True, ''))
    monkeypatch.setattr(tl, 'read_game_date', lambda: '2287.10.01')
    monkeypatch.setattr(tl, 'check_view', lambda hwnd: next(views))
    monkeypatch.setattr(tl, 'grab_rgb', lambda hwnd, width: (1, 1, b'\x01\x02\x03'))
    monkeypatch.setattr(tl, 'current_file', lambda env=None: tmp_path / 'current.json')
    monkeypatch.setattr(tl, 'MIN_DATE_POLL_S', 0.1)
    monkeypatch.setattr(tl, 'MUTEX_NAME', 'Local\\stellaris_mcp_timelapse_test')
    monkeypatch.setattr(tl, 'STOP_EVENT_NAME', 'Local\\stellaris_mcp_timelapse_test_stop')
    args = argparse.Namespace(out=str(tmp_path / 'out'), every_days=30, every_seconds=None, width=1280, max_frames=1,
                              poll=0.1)
    assert tl.record(args) == 0
    rows = [json.loads(ln) for ln in (tmp_path / 'out' / 'frames.jsonl').read_text(encoding='utf-8').splitlines()]
    assert [(r['seq'], r['date'], r['in_view']) for r in rows] == [(1, '2287.10.01', 0.9)]
    assert next(views, None) is None
