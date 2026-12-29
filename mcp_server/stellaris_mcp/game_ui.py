"""Start a new game through the front-end UI (main menu New Game -> Select -> Play) without taking the focus.

Why the UI at all: the front-end "new game" flag (DLL launch_new_game) starts a game directly, but the player empire
is only written into the game setup when Select is pressed in the empire dialog, and that callback is not reverse
engineered (TODO(RE): the "next" button of CSelectEmpireDesignView). Setting the flag alone gives an observer game
without a player (verified 2026-11-30). So the three buttons are operated and every step is checked.

Input model (verified 2026-12-14 on 4.6.2 at the main menu, docs/re_notes.md "Focus-free input"):
- Keys: posted WM_KEYDOWN / WM_KEYUP reach the game while another window has the focus (keyboard.post_key).
  RETURN = Select in the empire dialog and Play in the game-details dialog, ESCAPE = back. The main menu's
  New Game button has no shortcut, so that one needs the mouse.
- Mouse: the engine polls the real cursor position; posted button messages are accepted without focus as long as
  the real cursor is on the target. A click = park the cursor, post MOVE / DOWN / UP, put the cursor back
  (about half a second). The foreground window never changes, so the user's typing is not interrupted.
- Coordinates: the game hit-tests in back-buffer pixels. The back buffer is created at launch (`Resolution=WxH`
  in logs/system.log) and does NOT follow a later resize of the window from outside: the picture is stretched,
  the hit-testing is not. Clicks are therefore only issued while the client area equals the render size.

Game settings (difficulty, ironman, galaxy size, victory year) are whatever the game remembers from the last
setup; the empire is the one selected by default in the list (first entry = United Nations of Earth).
"""
from __future__ import annotations

import ctypes
import re
import struct
import time
from ctypes import wintypes

from . import config, keyboard

u32 = ctypes.WinDLL('user32', use_last_error=True)       # own handles: argtypes set here stay local to this module
gdi32 = ctypes.WinDLL('gdi32', use_last_error=True)
for _f in (u32.GetDC, gdi32.CreateCompatibleDC, gdi32.CreateCompatibleBitmap, gdi32.SelectObject):
    _f.restype = ctypes.c_void_p
u32.GetDC.argtypes = [ctypes.c_void_p]
u32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
u32.PrintWindow.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
u32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
u32.GetClientRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.RECT)]
u32.ClientToScreen.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.POINT)]
u32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
u32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
u32.WindowFromPoint.argtypes = [wintypes.POINT]
u32.WindowFromPoint.restype = ctypes.c_void_p
u32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
u32.GetAncestor.restype = ctypes.c_void_p
u32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
u32.GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
u32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
u32.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
u32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
gdi32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
gdi32.CreateCompatibleBitmap.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
gdi32.DeleteDC.argtypes = [ctypes.c_void_p]
gdi32.GetDIBits.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p,
                            ctypes.c_void_p, ctypes.c_uint]

WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP = 0x0200, 0x0201, 0x0202
MK_LBUTTON = 0x0001
PW_FULL = 3                              # PW_CLIENTONLY | PW_RENDERFULLCONTENT: works for a covered D3D window
VK_RETURN, SC_RETURN = 0x0D, 0x1C
VK_ESCAPE, SC_ESCAPE = 0x1B, 0x01
GA_ROOT = 2
GWL_EXSTYLE = -20
WS_EX_TRANSPARENT, WS_EX_LAYERED = 0x20, 0x80000
LOCK_OVERLAY_TITLE = 'Stellaris Minister lock'      # app/overlay.html <title>: lies on the game while locked

# Main menu (interface/frontend: CENTER_LEFT anchored, gui scale 1.0): the New Game button's centre is 140 px from
# the left edge and 266 px above the vertical middle. Checked at 3440x1440 (140, 454) and 2000x1392 (140, 430).
NEW_GAME_X = 140
NEW_GAME_ABOVE_MIDDLE = 266
# Empire dialog: the list is anchored to the top left corner; rows are 70 px high, below Random and Create New.
# The list remembers the row that was selected last (2026-12-14: a test click on Voor Technocracy was still
# selected the next time the dialog opened), so the first row is clicked every time.
EMPIRE_ROW_X = 150
FIRST_EMPIRE_ROW_Y = 262

HOVER_S = 0.15                           # cursor parked -> the engine has seen the hover (it polls once per frame)
PRESS_S = 0.10
RELEASE_S = 0.20
SCREEN_CHANGED = 8.0                     # mean abs pixel difference of the middle of the screen; the animated menu
#                                          background alone gives about 1.6, a dialog opening well over 10


def client_size(hwnd: int) -> tuple[int, int]:
    r = wintypes.RECT()
    u32.GetClientRect(hwnd, ctypes.byref(r))
    return r.right, r.bottom


def parse_render_size(log_text: str) -> tuple[int, int] | None:
    """The last `Resolution=WxH` of a system.log text: the back-buffer size of that run of the game."""
    found = re.findall(r'\bResolution=(\d+)x(\d+)', log_text)
    return (int(found[-1][0]), int(found[-1][1])) if found else None


def render_size() -> tuple[int, int] | None:
    """Back-buffer size of the running game (logs/system.log is rewritten at every launch). None when unknown."""
    try:
        return parse_render_size((config.USER_DIR / 'logs' / 'system.log').read_text('utf-8', errors='replace'))
    except OSError:
        return None


def grab(hwnd: int) -> tuple[bytes, int, int]:
    """The game's client area as BGRA bytes (PrintWindow: needs neither focus nor an uncovered window)."""
    w, h = client_size(hwnd)
    sdc = u32.GetDC(None)
    mdc = gdi32.CreateCompatibleDC(sdc)
    bmp = gdi32.CreateCompatibleBitmap(sdc, w, h)
    try:
        gdi32.SelectObject(mdc, bmp)
        u32.PrintWindow(hwnd, mdc, PW_FULL)
        header = struct.pack('<IiiHHIIiiII', 40, w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        buf = ctypes.create_string_buffer(w * h * 4)
        gdi32.GetDIBits(mdc, bmp, 0, h, buf, header, 0)
    finally:
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mdc)
        u32.ReleaseDC(None, sdc)
    return buf.raw, w, h


def middle_difference(a: tuple[bytes, int, int], b: tuple[bytes, int, int]) -> float:
    """Mean absolute difference of the middle third x middle half of two grabs (sampled). 255 when sizes differ."""
    (pa, w, h), (pb, w2, h2) = a, b
    if (w, h) != (w2, h2) or not w or not h:
        return 255.0
    x0, x1 = w // 3, 2 * w // 3
    total = count = 0
    for y in range(h // 4, 3 * h // 4, 4):
        ra, rb = pa[(y * w + x0) * 4:(y * w + x1) * 4:7], pb[(y * w + x0) * 4:(y * w + x1) * 4:7]
        total += sum(abs(p - q) for p, q in zip(ra, rb))
        count += len(ra)
    return total / max(count, 1)


def wait_screen_change(hwnd: int, before: tuple[bytes, int, int], timeout_s: float) -> bool:
    """True as soon as the middle of the game's picture differs clearly from `before` (a dialog opened / changed)."""
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        time.sleep(0.3)
        if middle_difference(before, grab(hwnd)) > SCREEN_CHANGED:
            return True
    return False


class CoveredError(RuntimeError):
    """Another window lies on the game at the point of a click: the engine would not see the cursor there."""


def _root_at(sx: int, sy: int) -> int:
    """The top-level window under screen point (sx, sy) (WindowFromPoint skips click-through windows)."""
    hit = u32.WindowFromPoint(wintypes.POINT(sx, sy))
    return int(u32.GetAncestor(hit, GA_ROOT) or 0) if hit else 0


def _window_title(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    u32.GetWindowTextW(hwnd, buf, 256)
    return buf.value


def _get_exstyle(hwnd: int) -> int:
    return int(u32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE))


def _set_exstyle(hwnd: int, style: int) -> None:
    u32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, style)


def uncover(game: int, sx: int, sy: int, *, root_at=_root_at, title=_window_title, get_style=_get_exstyle,
            set_style=_set_exstyle, sleep=time.sleep) -> list[tuple[int, int]]:
    """Make the point (sx, sy) of the game reachable for a click. The shell app's lock overlay (app/main.js, title
    LOCK_OVERLAY_TITLE) lies on the docked game and takes the mouse while the minister plays: it is made click-through
    the way Electron's setIgnoreMouseEvents does it (WS_EX_TRANSPARENT | WS_EX_LAYERED) until `restore` is called.
    Any other window on the point raises CoveredError, naming it. Returns what `restore` needs."""
    changed: list[tuple[int, int]] = []
    try:
        for _ in range(4):
            root = root_at(sx, sy)
            if root == game or not root:
                return changed
            name = title(root)
            if name != LOCK_OVERLAY_TITLE or any(h == root for h, _ in changed):
                raise CoveredError(f'the window "{name or "(no title)"}" lies on the game at screen point '
                                   f'({sx}, {sy}): a click there would not reach the game')
            old = get_style(root)
            set_style(root, old | WS_EX_TRANSPARENT | WS_EX_LAYERED)
            changed.append((root, old))
            sleep(0.05)
        raise CoveredError(f'screen point ({sx}, {sy}) is still covered after making the lock overlay click-through')
    except BaseException:
        restore(changed, set_style=set_style)
        raise


def restore(changed: list[tuple[int, int]], *, set_style=_set_exstyle) -> None:
    """Give back the window styles `uncover` changed (the lock overlay takes the user's mouse again)."""
    for hwnd, old in reversed(changed):
        try:
            set_style(hwnd, old)
        except Exception:  # noqa: BLE001  (the shell app may have closed meanwhile)
            pass


def click(hwnd: int, x: int, y: int) -> None:
    """Left click at client pixel (x, y) of the game without activating it: the real cursor is parked on the point
    for about half a second (the engine reads the real cursor position) and then put back where it was. The lock
    overlay of the shell app lets the click through meanwhile; another window on the point raises CoveredError."""
    p = wintypes.POINT(x, y)
    u32.ClientToScreen(hwnd, ctypes.byref(p))
    old = wintypes.POINT()
    u32.GetCursorPos(ctypes.byref(old))
    lp = (y << 16) | (x & 0xFFFF)
    changed = uncover(hwnd, p.x, p.y)
    try:
        u32.SetCursorPos(p.x, p.y)
        u32.PostMessageW(hwnd, WM_MOUSEMOVE, 0, lp)
        time.sleep(HOVER_S)
        u32.SetCursorPos(p.x, p.y)                       # the user may have nudged the mouse meanwhile
        u32.PostMessageW(hwnd, WM_MOUSEMOVE, 0, lp)
        u32.PostMessageW(hwnd, WM_LBUTTONDOWN, MK_LBUTTON, lp)
        time.sleep(PRESS_S)
        u32.PostMessageW(hwnd, WM_LBUTTONUP, 0, lp)
        time.sleep(RELEASE_S)
    finally:
        u32.SetCursorPos(old.x, old.y)
        restore(changed)


def new_game_from_menu(pipe, wait_s: float = 120.0) -> dict:
    """Main menu -> New Game -> Select -> Play, then wait until the game is running. Returns the step log.
    Never takes the focus; the mouse cursor jumps into the game window twice for about half a second (New Game,
    then the first empire of the list = United Nations of Earth while no custom empire is listed above it)."""
    steps: list[str] = []

    def state() -> str:
        import json
        out = pipe.request('lifecycle_status').get('output') or '{}'
        return json.loads(out).get('state', 'unknown')

    def fail(error: str) -> dict:
        return {'ok': False, 'steps': steps, 'error': error}

    if state() != 'front_end':
        raise RuntimeError('not in the main menu (run exit_to_menu first)')
    hwnd = keyboard.find_game_window()
    if not hwnd:
        raise RuntimeError('game window not found')
    try:
        u32.SetProcessDPIAware()
    except Exception:  # noqa: BLE001
        pass
    keyboard.hold_shown(wait_s + 60.0)       # the dock hides the game while the user works elsewhere
    try:
        keyboard.show_no_activate(hwnd)
        if not keyboard.wait_shown(hwnd, 3.0):
            return fail('the game window is hidden and did not come back (is the chat app minimised? restore it: '
                        'the menu cannot be read from a hidden window)')
        size, rendered = client_size(hwnd), render_size()
        if rendered and rendered != size:
            return fail(f'the game window is {size[0]}x{size[1]} but the game renders {rendered[0]}x{rendered[1]}: its '
                        'picture is stretched and clicks would land beside the buttons. Give the window its render size '
                        'back (the dock, tools/window_dock.py, does that) or restart the game with tools/launch_game.py')

        menu = grab(hwnd)
        for attempt in (1, 2):
            click(hwnd, NEW_GAME_X, size[1] // 2 - NEW_GAME_ABOVE_MIDDLE)
            if wait_screen_change(hwnd, menu, 5.0):
                steps.append('clicked New Game' + (' (second try)' if attempt == 2 else ''))
                break
        else:
            return fail('the empire dialog did not open after two clicks on New Game (is the game window hidden, or is '
                        'another dialog open in the menu?)')
        time.sleep(1.0)
        click(hwnd, EMPIRE_ROW_X, FIRST_EMPIRE_ROW_Y)
        steps.append('clicked the first empire of the list')
        time.sleep(0.8)
        empire_dialog = grab(hwnd)
        keyboard.post_key(hwnd, VK_RETURN, SC_RETURN)
        if not wait_screen_change(hwnd, empire_dialog, 6.0):
            keyboard.post_key(hwnd, VK_ESCAPE, SC_ESCAPE)
            return fail('RETURN did not take the empire dialog to the game details (closed the dialog again)')
        steps.append('Select (RETURN)')
        time.sleep(1.0)
        keyboard.post_key(hwnd, VK_RETURN, SC_RETURN)
        steps.append('Play (RETURN)')
        t0 = time.time()
        while time.time() - t0 < wait_s:
            time.sleep(2)
            try:
                if state() == 'in_game':
                    break
            except Exception:  # noqa: BLE001  (the pipe may not answer while the game loads)
                pass
        else:
            return fail('the game did not start within %ds after Play' % wait_s)
        steps.append('in game after %.0fs' % (time.time() - t0))
        time.sleep(3)
        info = pipe.request('game_info')
        return {'ok': True, 'steps': steps, 'game_info': info.get('output')}
    except CoveredError as exc:
        return fail(str(exc))
    finally:
        keyboard.hold_shown(0.0)
