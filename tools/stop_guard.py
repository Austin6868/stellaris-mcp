"""Stop hook for the prime-minister session: a turn must not end with the game paused and nothing driving it.

  python tools/stop_guard.py stop                       # the Stop hook (reads the hook JSON payload from stdin)
  python tools/stop_guard.py hold "<reason>" [--minutes 30]   # deliberate hold: the game stays paused on purpose
  python tools/stop_guard.py release                    # end a hold early
  python tools/stop_guard.py status                     # what the hook would decide now (no payload needed)

Minister 2458.12.23: three turns in a row ended with the game paused and no war_loop / wait_month running, so the
campaign stood still until the emperor noticed. The hook blocks such a stop once with a reason; the minister then starts
war_loop (war) or wait_month (peace), writes a hold (waiting on a Tooling hot reload, on an emperor decision, ...),
or says why the game must stay paused (the second stop of that turn is let through: stop_hook_active).

Allowed without a check: tool-maker sessions (compact_hooks.role_of), no game / pipe down / front end, game running,
a war_loop.py / wait_month.py process alive, a hold younger than its expiry. The hook never fails the session.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOLD_FILE = ROOT / '.claude' / 'skills' / 'stellaris-minister' / 'hold.json'
HOLD_MINUTES = 30
DRIVERS = ('war_loop.py', 'wait_month.py')
BLOCK_REASON = ('GAME PAUSED AND NOTHING RUNNING: start war_loop (war) or wait_month (peace), or say why it must stay '
                'paused (a deliberate hold: python tools/stop_guard.py hold "<reason>", expires after 30 min).')


def game_state(connect_timeout: float = 1.0):
    """(state, paused) from the bridge's lifecycle_status (one memory read, nothing changes); (None, None) when the pipe
    is down or the answer is unreadable."""
    try:
        sys.path.insert(0, str(ROOT / 'mcp_server'))
        from stellaris_mcp.pipe import PipeClient
        ls = json.loads(PipeClient(connect_timeout=connect_timeout).request('lifecycle_status').get('output') or '{}')
    except Exception:  # noqa: BLE001 - no game, no DLL, busy pipe: the hook must not block
        return None, None
    paused = ls.get('paused')
    return ls.get('state'), paused if isinstance(paused, bool) else None


def process_command_lines(timeout: float = 8.0) -> list | None:
    """Command lines of the running python processes; None when the scan failed (then the hook allows)."""
    cmd = ("Get-CimInstance Win32_Process -Filter \"Name like 'python%'\" | ForEach-Object { $_.CommandLine }")
    try:
        r = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', cmd], capture_output=True,
                           text=True, encoding='utf-8', errors='replace', timeout=timeout,
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    return [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]


def running_drivers(lines) -> list:
    """The driver scripts (war_loop.py / wait_month.py) that appear in these command lines."""
    found = []
    for ln in lines or []:
        low = ln.replace('\\', '/').lower()
        for d in DRIVERS:
            if d in low and d not in found:
                found.append(d)
    return found


def read_hold(now: float, path: Path = HOLD_FILE):
    """The active hold ({'reason', 'since', 'until'}) or None (no file, unreadable, expired)."""
    try:
        h = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if not isinstance(h, dict) or not str(h.get('reason') or '').strip():
        return None
    try:
        until = float(h.get('until'))
    except (TypeError, ValueError):
        return None
    return h if now < until else None


def write_hold(reason: str, minutes: float, now: float, path: Path = HOLD_FILE) -> dict:
    reason = str(reason or '').strip()
    if not reason:
        raise ValueError('a hold needs a reason')
    minutes = max(1.0, min(float(minutes), float(HOLD_MINUTES)))  # never longer than the spec's 30 min
    h = {'reason': reason, 'since': now, 'until': now + minutes * 60,
         'until_local': time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(now + minutes * 60))}
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(h, ensure_ascii=False, indent=1), encoding='utf-8')
    return h


def is_minister(payload: dict) -> bool:
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import compact_hooks
        return compact_hooks.role_of(payload) == 'minister'
    except Exception:  # noqa: BLE001
        return False


def decide(payload: dict, now: float, state_fn=game_state, procs_fn=process_command_lines, hold_path: Path = HOLD_FILE,
           role_fn=is_minister) -> tuple:
    """(block: bool, why: str). why says which rule let the stop through, or is the block reason."""
    if payload.get('stop_hook_active'):
        return False, 'second stop of this turn (the minister answered the block)'
    if not role_fn(payload):
        return False, 'not the minister session'
    state, paused = state_fn()
    if state != 'in_game':
        return False, f'game not in a campaign ({state or "pipe down"})'
    if paused is not True:
        return False, 'game running' if paused is False else 'pause state unknown'
    h = read_hold(now, hold_path)
    if h:
        return False, f"hold until {h.get('until_local') or h.get('until')}: {h.get('reason')}"
    lines = procs_fn()
    if lines is None:
        return False, 'process scan failed'
    drivers = running_drivers(lines)
    if drivers:
        return False, 'running: ' + ', '.join(drivers)
    return True, BLOCK_REASON


def _read_payload() -> dict:
    try:
        raw = sys.stdin.read() if not sys.stdin.isatty() else ''
        p = json.loads(raw or '{}')
        return p if isinstance(p, dict) else {}
    except (OSError, ValueError):
        return {}


def main(argv) -> None:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    cmd = argv[1] if len(argv) > 1 else ''
    if cmd == 'stop':
        try:
            block, why = decide(_read_payload(), time.time())
            if block:
                print(json.dumps({'decision': 'block', 'reason': why}, ensure_ascii=False))
        except Exception:  # noqa: BLE001 - hooks must never fail the session
            pass
    elif cmd == 'hold':
        import argparse
        ap = argparse.ArgumentParser(prog='stop_guard.py hold')
        ap.add_argument('reason')
        ap.add_argument('--minutes', type=float, default=HOLD_MINUTES)
        a = ap.parse_args(argv[2:])
        print(json.dumps(write_hold(a.reason, a.minutes, time.time()), ensure_ascii=False))
    elif cmd == 'release':
        try:
            HOLD_FILE.unlink()
            print('hold released')
        except FileNotFoundError:
            print('no hold')
    elif cmd == 'status':
        block, why = decide({'cwd': os.getcwd()}, time.time(), role_fn=lambda p: True)
        print(('WOULD BLOCK: ' if block else 'would allow: ') + why)
    else:
        print(__doc__)


if __name__ == '__main__':
    main(sys.argv)
    sys.exit(0)
