"""_mark_write ages the dump file's mtime back, so a snapshot reader cannot reuse a pre-write dump as 'fresh'
(2026-12-18 minister report: a write's `changes` compared against a dump that predated it)."""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import actions_core, config  # noqa: E402


def _setup(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'SAVE_DIR', tmp_path)
    dump = tmp_path / f'dump_{config.DUMP_SUFFIX}.sav.txt'
    dump.write_text('x')
    return dump


def test_mark_write_ages_dump(tmp_path, monkeypatch):
    dump = _setup(tmp_path, monkeypatch)
    actions_core._mark_write()
    assert dump.stat().st_mtime < time.time() - 30


def test_mark_write_without_aging_leaves_dump(tmp_path, monkeypatch):
    dump = _setup(tmp_path, monkeypatch)
    before = dump.stat().st_mtime
    actions_core._mark_write(age_dump=False)
    assert dump.stat().st_mtime == before


def test_missing_dump_is_fine(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'SAVE_DIR', tmp_path)
    actions_core._mark_write()
