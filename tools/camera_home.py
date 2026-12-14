"""Bring the galaxy map back to the home system while nobody is at the game.

Why: the game window sits docked beside the chat and shows whatever the last person to touch it left on screen
(a system on the far side, a close-up of a planet). The emperor wants to glance over and see the empire.

How: two posted key messages (keyboard.post_key, the game never becomes the foreground window):
  BACKSPACE = the bottom bar's home button (interface/main_bottom.gui, GOTO_HOME): system view of the capital;
  M         = back to the galaxy map, centred on that system.
The map comes back at the game's own "leave system" zoom (NCamera LEAVE_SYSTEM_ZOOM_STEP = 1, a close view of
the capital and its neighbours). A wider frame is not reachable without the focus: wheel and held keys do
nothing while the game is not the foreground window (docs/re_notes.md, "Camera home without the focus").

Keys are only posted when the game is in a game and no popup is open (an event window can bind M or BACKSPACE).

Usage (.venv\\Scripts\\python tools\\camera_home.py ...):
  (no args)        recentre once, now
  --watch          keep running (windowless is fine): recentre once each time the user has left the game for
                   --idle seconds (default 60). "Left" = the game is not the foreground window and the cursor is
                   not over it, or there has been no keyboard / mouse input at all for that long.
  --stop           end the running watcher
"""
import argparse
import ctypes
import sys
import time
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'mcp_server'))
from stellaris_mcp import keyboard, pipe  # noqa: E402

MUTEX_NAME = 'Local\\stellaris_mcp_camera_home'
STOP_EVENT_NAME = 'Local\\stellaris_mcp_camera_home_stop'
ERROR_ALREADY_EXISTS = 183
EVENT_MODIFY_STATE = 0x0002
WAIT_OBJECT_0 = 0
GA_ROOT = 2
VK_BACK, VK_M = 0x08, 0x4D
POLL_S = 5.0
RETRY_S = 30.0
SETTLE_S = 0.8            # system view needs a moment before M is read as "leave the system"

user32 = ctypes.WinDLL('user32', use_last_error=True)
kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
kernel32.CreateMutexW.restype = ctypes.c_void_p
kernel32.CreateEventW.restype = ctypes.c_void_p
kernel32.OpenEventW.restype = ctypes.c_void_p
kernel32.SetEvent.argtypes = [ctypes.c_void_p]
kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
kernel32.GetTickCount.restype = ctypes.c_uint32
user32.WindowFromPoint.argtypes = [wintypes.POINT]
user32.WindowFromPoint.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, ctypes.c_uint]
user32.GetAncestor.restype = wintypes.HWND
user32.GetForegroundWindow.restype = wintypes.HWND


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [('cbSize', ctypes.c_uint), ('dwTime', ctypes.c_uint32)]


@dataclass
class Watch:
    """When to recentre: once per episode of the user being away from the game for idle_s seconds."""
    idle_s: float
    dirty: bool = True                 # the view may be anywhere (start, new game process, the user was at the game)
    away_since: float | None = None
    retry_at: float = 0.0

    def tick(self, now: float, at_game: bool) -> bool:
        if at_game:
            self.dirty, self.away_since = True, None
            return False
        if self.away_since is None:
            self.away_since = now
        return self.dirty and now - self.away_since >= self.idle_s and now >= self.retry_at

    def done(self, now: float, ok: bool) -> None:
        if ok:
            self.dirty = False
        else:
            self.retry_at = now + RETRY_S


def input_idle_s() -> float:
    info = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
    if not user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    return ((kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000.0


def user_at_game(hwnd: int, idle_s: float) -> bool:
    """The user may be looking at / steering the game: it has the focus or the cursor is over it, and there was
    input within idle_s. (A cursor resting on the game with nobody at the desk does not count.)"""
    if input_idle_s() >= idle_s:
        return False
    if user32.GetForegroundWindow() == hwnd:
        return True
    pt = wintypes.POINT()
    if not user32.GetCursorPos(ctypes.byref(pt)):
        return False
    under = user32.WindowFromPoint(pt)
    return bool(under) and user32.GetAncestor(under, GA_ROOT) == hwnd


def recentre(hwnd: int | None = None) -> tuple[bool, str]:
    """Post BACKSPACE then M. Returns (done, reason)."""
    hwnd = hwnd or keyboard.find_game_window()
    if not hwnd:
        return False, 'no game window'
    try:
        p = pipe.PipeClient()
        state = str(p.game_info().get('output', ''))
        if not state.startswith('in game'):
            return False, f'not in a game ({state or "no answer"})'
        popups = p.list_popups().get('popups', [])
        if popups:
            return False, f'{len(popups)} popup(s) open'
    except Exception as e:  # the bridge is reloading / the game is loading: try again later
        return False, f'bridge: {e}'
    scan = lambda vk: user32.MapVirtualKeyW(vk, 0)  # noqa: E731
    keyboard.post_key(hwnd, VK_BACK, scan(VK_BACK))
    time.sleep(SETTLE_S)
    keyboard.post_key(hwnd, VK_M, scan(VK_M))
    return True, 'galaxy map centred on the home system'


def stop_running() -> bool:
    h = kernel32.OpenEventW(EVENT_MODIFY_STATE, False, STOP_EVENT_NAME)
    if not h:
        return False
    kernel32.SetEvent(h)
    return True


def watch(idle_s: float) -> int:
    kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        return 0
    stop = kernel32.CreateEventW(None, True, False, STOP_EVENT_NAME)
    state, last_hwnd, missing = Watch(idle_s), None, 0
    while kernel32.WaitForSingleObject(stop, int(POLL_S * 1000)) != WAIT_OBJECT_0:
        hwnd = keyboard.find_game_window()
        if not hwnd:
            missing += 1
            if missing * POLL_S >= 120:        # the game is gone; launch_game starts a new watcher
                break
            continue
        missing = 0
        if hwnd != last_hwnd:
            state.dirty, last_hwnd = True, hwnd
        now = time.monotonic()
        if state.tick(now, user_at_game(hwnd, idle_s)):
            ok, _ = recentre(hwnd)
            state.done(now, ok)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--watch', action='store_true')
    ap.add_argument('--idle', type=float, default=60.0)
    ap.add_argument('--stop', action='store_true')
    args = ap.parse_args()
    if args.stop:
        print('watcher stopped' if stop_running() else 'no watcher running')
        return 0
    if args.watch:
        return watch(args.idle)
    ok, why = recentre()
    print(('done: ' if ok else 'not done: ') + why)
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
