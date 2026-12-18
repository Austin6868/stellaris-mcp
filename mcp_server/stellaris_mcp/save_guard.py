"""A save in flight must not be followed by a state dump.

The game's save call returns at once and a background task writes the file about 0.7 s later. `debug_dumpgamestate`
goes through the same save task manager: one requested within ~0.3 s of the save makes the game drop the save without
a word (2026-12-15: save_game "no file after 60 s", a dump from another client 0.37 s after it; reproduced 2026-12-17:
dump at +0.28 s -> no file in 25 s, dump at +0.63 s -> file written). Several processes send dumps (the MCP server,
the minister's scripts, the event watcher), so the signal is a marker file, not a lock in memory.
"""
from __future__ import annotations

import time
from pathlib import Path

from . import config

STALE_S = 20.0   # a marker older than this belongs to a process that died mid-save: ignore it


def marker() -> Path:
    return config.USER_DIR / 'mcp_save_in_flight'


def begin() -> None:
    try:
        marker().write_text(str(time.time()), encoding='ascii')
    except OSError:
        pass


def end() -> None:
    try:
        marker().unlink()
    except OSError:
        pass


def in_flight() -> bool:
    try:
        return time.time() - marker().stat().st_mtime < STALE_S
    except OSError:
        return False


def wait_clear(max_wait: float = STALE_S + 5.0) -> float:
    """Blocks while a save is in flight; returns the seconds waited (0.0 when there was none)."""
    if not in_flight():
        return 0.0
    t0 = time.time()
    while in_flight() and time.time() - t0 < max_wait:
        time.sleep(0.05)
    return time.time() - t0
