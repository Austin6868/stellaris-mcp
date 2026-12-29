"""Game speed through the game's own speed keys (numpad + / -), posted to the game window without taking the focus.

Why keys: the console command `speed <n>` (help text in the binary) answers "Unknown command" in 4.6.2 (minister,
campaign 10, 2200.01.01), and the top bar's speed buttons (interface/main.gui increase_speed / decrease_speed) have
no shortCut in the .gui, so the engine's built-in keys are used. Speeds are 1..5 (localisation GAME_SPEED_1..5:
Slowest, Slow, Normal speed, Fast, Fastest); the game clamps at both ends, so four presses of minus reach speed 1
from anywhere and target - 1 presses of plus then give the target. The current speed is not read from memory
(TODO(RE)); while the game runs, the action measures game days per real second before and after instead.
"""
from __future__ import annotations

import time

VK_ADD, SC_ADD = 0x6B, 0x4E               # numpad +
VK_SUBTRACT, SC_SUBTRACT = 0x6D, 0x4A     # numpad -
SPEED_NAMES = {1: 'Slowest', 2: 'Slow', 3: 'Normal speed', 4: 'Fast', 5: 'Fastest'}
KEY_GAP_S = 0.15                           # the engine reads input once a frame: one key per frame at least


def key_plan(target: int) -> list[str]:
    """Keys that bring any speed to `target`: '-' x4 (clamped at 1), then '+' x (target - 1)."""
    if target not in SPEED_NAMES:
        raise ValueError(f'speed must be 1..5 ({SPEED_NAMES}), not {target!r}')
    return ['-'] * 4 + ['+'] * (target - 1)


def normalize_date(value) -> str | None:
    """'2200.1.5' or '2200.01.05' -> '2200.01.05'; None for anything else."""
    parts = str(value or '').strip().split('.')
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        return None
    return f'{int(parts[0])}.{int(parts[1]):02d}.{int(parts[2]):02d}'


def date_days(date: str) -> int:
    """'2200.01.05' -> days since year 0 on the game's 360-day calendar."""
    y, m, d = (int(x) for x in date.split('.'))
    return y * 360 + (m - 1) * 30 + d


def measure_rate(read_date, seconds: float, *, sleep=time.sleep, clock=time.time) -> dict:
    """Game days per real second over `seconds` (two date reads). rate is None when a date could not be read."""
    a, t0 = read_date(), clock()
    sleep(seconds)
    b, t1 = read_date(), clock()
    if not a or not b or t1 <= t0:
        return {'from': a, 'to': b, 'days_per_s': None}
    return {'from': a, 'to': b, 'days_per_s': round((date_days(b) - date_days(a)) / (t1 - t0), 2)}


def set_speed(target: int, *, post, read_date=None, paused=None, measure_s: float = 6.0, sleep=time.sleep,
              clock=time.time) -> dict:
    """Post the key plan for `target`. `post(key)` sends '+' or '-'. With read_date and a running game (paused() is
    False), the days per second before and after are measured and `changed` says whether the rate moved."""
    keys = key_plan(target)
    out: dict = {'ok': True, 'speed': target, 'speed_name': SPEED_NAMES[target], 'keys': ''.join(keys)}
    running = read_date is not None and paused is not None and paused() is False
    before = measure_rate(read_date, measure_s, sleep=sleep, clock=clock) if running else None
    for k in keys:
        post(k)
        sleep(KEY_GAP_S)
    if not running:
        out['verified'] = False
        out['note'] = ('the game is paused: the keys were sent, the new speed shows once it runs (top bar text '
                       'under the date). Call again unpaused to have the rate measured')
        return out
    sleep(0.5)
    after = measure_rate(read_date, measure_s, sleep=sleep, clock=clock)
    out.update({'before': before, 'after': after})
    rb, ra = before.get('days_per_s'), after.get('days_per_s')
    # Something else (a month-end script, a popup, the emperor) may pause the game inside a window: a stopped date is
    # not a speed (minister 2200.11.26: wait_month paused at the month end, after read 0.0, reported changed:true).
    if paused() is not False or rb == 0 or ra == 0:
        out['verified'] = False
        out['paused_during_measurement'] = True
        out['note'] = ('the game was paused during the measurement (the date stopped): the keys were sent, the rate '
                       'could not be compared. Call again while it runs to measure')
    elif rb is None or ra is None:
        out['verified'] = False
        out['note'] = 'a date read failed: the rate could not be compared'
    else:
        out['verified'] = True
        out['changed'] = abs(ra - rb) >= max(0.3, 0.15 * max(rb, ra))
        if not out['changed']:
            out['note'] = ('the days per second did not move: either the speed already was this one, or the keys did '
                           'not reach the game (is a text field or the console open in the game?)')
    return out
