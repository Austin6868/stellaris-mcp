"""reload_core.py refuses a core built before its sources (2026-12-22: run from the main checkout it copied an
8-day-old build while the fresh one sat in a worktree)."""
import importlib.util
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load():
    spec = importlib.util.spec_from_file_location('reload_core_under_test', ROOT / 'tools' / 'reload_core.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_stale_build_lists_newer_sources(tmp_path):
    mod = _load()
    src = tmp_path / 'src'
    src.mkdir()
    dll = tmp_path / 'bridge_core.dll'
    dll.write_bytes(b'x')
    for name in ('empire.cpp', 'signatures.h', 'notes.txt'):
        (src / name).write_text('x')
    os.utime(dll, (1000, 1000))
    os.utime(src / 'empire.cpp', (2000, 2000))
    os.utime(src / 'signatures.h', (500, 500))
    os.utime(src / 'notes.txt', (3000, 3000))
    assert mod.stale_build(dll, src) == ['empire.cpp']
    os.utime(dll, (2500, 2500))
    assert mod.stale_build(dll, src) == []
