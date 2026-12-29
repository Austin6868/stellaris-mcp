"""Frame the empire's territory on the galaxy map while nobody is at the game.

Why: the game window sits docked beside the chat and shows whatever the last person to touch it left on screen
(a system on the far side, a close-up of a planet). The emperor wants to glance over and see the whole empire.

How: the owned systems come from the newest gamestate dump (the player's own territory, nothing fogged); the box
around them, plus the reach of the border, is turned into a camera target and height that fit the part of the
window the HUD leaves free; the core's `camera_frame` op writes them into the galaxy camera's target fields and
the game's own per-frame smoothing glides there (docs/re_notes.md, "Galaxy camera"). Nothing is posted or
clicked for that, the game never becomes the foreground window, and the camera is not game state.
Only when the game is inside a system view, one M key is posted first (keyboard.post_key, no focus) to get back to
the galaxy map - and only while no popup is open (an event window can bind M).

Usage (.venv\\Scripts\\python tools\\camera_home.py ...):
  (no args)        frame the territory once, now
  --watch          keep running (windowless is fine): frame once each time the user has left the game for
                   --idle seconds (default 60). "Left" = the game is not the foreground window and the cursor is
                   not over it, or there has been no keyboard / mouse input at all for that long. While the user
                   stays away it also looks every 30 s and frames again when the map slid off the empire.
  --stop           end the running watcher
"""
import argparse
import ctypes
import json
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
VK_M = 0x4D
POLL_S = 5.0
RETRY_S = 30.0
SLID_CHECK_S = 30.0       # how often to look whether a framed map slid away
SLID_SHARE = 0.5          # framed = every system in view; under this share the map has slid
SETTLE_S = 0.8            # the game needs a moment to leave a system view after M
# Measured on campaign 9 (window 2000x1392, camera height 400 and 328, 2026-12-14); save units unless noted.
BORDER_PAD = 13.0         # how far the drawn border reaches past the outermost stars (seen: 5 to 15)
CAMERA_PER_SAVE = 2.0     # camera units per save unit: the galaxy map is drawn at twice the save's coordinates
KX, KY = 3.28, 2.70       # pixels per save unit = K * window height / camera height (the view is tilted: KY < KX)
MARGIN = 1.25             # air around the border
NEAR_BIAS = 0.09          # the near (bottom) half is drawn larger: aim this share of the box height lower
# The part of the window the HUD leaves free, as fractions (left, top, right, bottom): top bar, outliner, bottom bar.
FREE = (0.02, 0.045, 0.865, 0.96)
# ASSUMED, not measured (the running game is never resized): the scale follows the window height (a fixed vertical
# field of view), and the HUD keeps these proportions at other window sizes.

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
    check_at: float = 0.0

    def tick(self, now: float, at_game: bool) -> bool:
        if at_game:
            self.dirty, self.away_since = True, None
            return False
        if self.away_since is None:
            self.away_since = now
        return self.dirty and now - self.away_since >= self.idle_s and now >= self.retry_at

    def check_due(self, now: float, at_game: bool) -> bool:
        """Time to look whether the map we framed is still on the empire (never while the user is at the game)."""
        if at_game or self.dirty or now < self.check_at:
            return False
        self.check_at = now + SLID_CHECK_S
        return True

    def done(self, now: float, ok: bool) -> None:
        if ok:
            self.dirty, self.check_at = False, now + SLID_CHECK_S
        else:
            self.retry_at = now + RETRY_S


def territory_frame(points: list[tuple[float, float]], pad: float = BORDER_PAD) -> tuple[float, float, float, float]:
    """(centre x, centre y, width, height) of the box around the owned systems, in the save's galaxy coordinates.
    pad = how far a system's border reaches past its star (the map draws territory, not points)."""
    xs, ys = [x for x, _ in points], [y for _, y in points]
    return ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, max(xs) - min(xs) + 2 * pad, max(ys) - min(ys) + 2 * pad)


def camera_for(points: list[tuple[float, float]], win_w: int, win_h: int) -> tuple[float, float, float]:
    """(target x, target y, height) in camera units that put the territory in the free part of a win_w x win_h
    window. Screen x runs against the save's x, screen y with the save's y."""
    cx, cy, bw, bh = territory_frame(points)
    left, top, right, bottom = FREE
    height = MARGIN * max(bw * KX * win_h / ((right - left) * win_w), bh * KY / (bottom - top))
    px_x, px_y = KX * win_h / height, KY * win_h / height            # pixels per save unit at that height
    off_x = ((left + right) / 2 - 0.5) * win_w                       # centre of the free area, from the window centre
    off_y = ((top + bottom) / 2 - 0.5) * win_h
    return ((cx + off_x / px_x) * CAMERA_PER_SAVE, (cy - off_y / px_y + NEAR_BIAS * bh) * CAMERA_PER_SAVE, height)


def project(points: list[tuple[float, float]], x: float, y: float, height: float, win_w: int,
            win_h: int) -> list[tuple[float, float]]:
    """Window pixels of save-coordinate points for a camera at (x, y, height): the scale camera_for uses, without
    the perspective (the near half is drawn somewhat larger), so good enough to say what is in view, not to click."""
    k = win_h / height
    return [(win_w / 2 + (x / CAMERA_PER_SAVE - px) * KX * k, win_h / 2 + (py - y / CAMERA_PER_SAVE) * KY * k)
            for px, py in points]


def share_in_view(points: list[tuple[float, float]], x: float, y: float, height: float, win_w: int,
                  win_h: int) -> float | None:
    """Share (0..1) of the points inside the window for a camera at (x, y, height); None when there is nothing to judge."""
    if not points or height <= 0:
        return None
    inside = [0 <= sx <= win_w and 0 <= sy <= win_h for sx, sy in project(points, x, y, height, win_w, win_h)]
    return sum(inside) / len(inside)


def owned_systems(dump: Path | None = None) -> dict[str, tuple[float, float]]:
    """{system id: (x, y)} of the player's systems, read from the newest gamestate dump (the player's own territory:
    nothing fogged). Empty when there is no dump yet or it cannot be read."""
    from stellaris_mcp import config
    from stellaris_mcp.gamestate import Snapshot
    dump = dump or config.SAVE_DIR / f'dump_{config.DUMP_SUFFIX}.sav.txt'
    try:
        snap = Snapshot(dump)
        objects = snap._section('galactic_object')
        out = {}
        for sid in snap.owned_system_ids():
            c = (objects.get(sid) or {}).get('coordinate') or {}
            out[sid] = (float(c['x']), float(c['y']))
        return out
    except Exception:  # no dump, a dump being written, a layout this reader does not know
        return {}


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


def _frame(p: pipe.PipeClient, x: float, y: float, height: float) -> dict:
    r = p.camera_frame(x, y, height)
    try:
        return json.loads(r.get('output') or '{}')
    except ValueError:
        return {'reason': str(r.get('error') or r.get('output') or 'no answer')[:120]}


_framed: list[tuple[float, float]] = []      # the systems of the last successful recentre


def slid_away(hwnd: int) -> bool:
    """The galaxy map no longer shows the systems we framed. The game edge-scrolls into a corner while it is the
    foreground window and the cursor is off it (docs/re_notes.md, 2026-12-18). One camera read, nothing is moved;
    False when it cannot be told (system view, camera busy, bridge reloading)."""
    rc = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rc))
    try:
        view = json.loads(pipe.PipeClient().camera_frame().get('output') or '{}')
        if not view.get('galaxy_map') or view.get('busy'):
            return False
        share = share_in_view(_framed, view['x'], view['y'], view['height'], rc.right, rc.bottom)
    except Exception:  # the bridge is reloading / the game is loading: look again later
        return False
    return share is not None and share < SLID_SHARE


def recentre(hwnd: int | None = None) -> tuple[bool, str]:
    """Frame the territory. Returns (done, reason)."""
    hwnd = hwnd or keyboard.find_game_window()
    if not hwnd:
        return False, 'no game window'
    rc = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rc))
    if rc.right < 200 or rc.bottom < 200:
        return False, 'the game window is minimised'
    points = list(owned_systems().values())
    if not points:
        return False, 'no gamestate dump with the empire\'s systems yet'
    x, y, height = camera_for(points, rc.right, rc.bottom)
    try:
        p = pipe.PipeClient()
        state = str(p.game_info().get('output', ''))
        if not state.startswith('in game'):
            return False, f'not in a game ({state or "no answer"})'
        view = _frame(p, x, y, height)
        if not view.get('wrote') and view.get('galaxy_map') is False:
            popups = p.list_popups().get('popups', [])
            if popups:
                return False, f'in a system view, {len(popups)} popup(s) open'
            keyboard.post_key(hwnd, VK_M, user32.MapVirtualKeyW(VK_M, 0))
            time.sleep(SETTLE_S)
            view = _frame(p, x, y, height)
    except Exception as e:  # the bridge is reloading / the game is loading: try again later
        return False, f'bridge: {e}'
    if not view.get('wrote'):
        why = view.get('reason') or ('camera busy' if view.get('busy') else 'not on the galaxy map')
        return False, f'camera not moved: {why}'
    _framed[:] = points
    return True, f'{len(points)} systems framed at ({x:.0f}, {y:.0f}), height {height:.0f}'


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
    state, last_hwnd = Watch(idle_s), None
    while kernel32.WaitForSingleObject(stop, int(POLL_S * 1000)) != WAIT_OBJECT_0:
        hwnd = keyboard.find_game_window()
        if not hwnd:
            # keep waiting while the game is gone: it used to quit after 120 s, and the watcher launch_game started for
            # the relaunched game had already exited on the mutex the old one held (2026-12-29, the user: the camera
            # did not land on the empire after the load_game relaunch; no watcher was running)
            continue
        if hwnd != last_hwnd:
            state.dirty, last_hwnd = True, hwnd
        now, at_game = time.monotonic(), user_at_game(hwnd, idle_s)
        if state.check_due(now, at_game) and slid_away(hwnd):
            state.dirty = True
        if state.tick(now, at_game):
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
