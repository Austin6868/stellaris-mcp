"""Side-by-side desktop layout: the game in a caption-less window on the left of the work area, the Claude
desktop app tiled into the rest on the right.

The game cannot be resized while it runs (its resolution is read at start), so the size is written into the two
settings files before launch and the running window is only moved / restyled:
- `settings.txt`      graphics = { size = { x y } fullScreen borderless }
- `pdx_settings.txt`  "display_mode" / "windowed_resolution" / "fullscreen_resolution"

Pure text / geometry helpers are at the top (unit-tested); the Win32 part is below.
"""
from __future__ import annotations

import ctypes
import re
import sys
from ctypes import wintypes
from pathlib import Path

Rect = tuple[int, int, int, int]            # left, top, right, bottom

DEFAULT_CHAT_WIDTH = 1440                   # pixels left for the Claude app in the side layout
MIN_GAME_WIDTH = 1280
MIN_CHAT_WIDTH = 400                        # below this there is no room worth tiling the chat app into


# ---------------------------------------------------------------- pure helpers

def split_work_area(work: Rect, chat_width: int = DEFAULT_CHAT_WIDTH) -> tuple[Rect, Rect]:
    """(game rect, chat rect): game on the left, chat app on the right, both the full work-area height."""
    left, top, right, bottom = work
    game_w = (right - left) - chat_width
    if game_w < MIN_GAME_WIDTH:
        raise ValueError(f'chat width {chat_width} leaves only {game_w} px for the game (min {MIN_GAME_WIDTH})')
    if chat_width < MIN_CHAT_WIDTH:
        raise ValueError(f'chat width {chat_width} is under the minimum {MIN_CHAT_WIDTH}')
    return (left, top, left + game_w, bottom), (left + game_w, top, right, bottom)


def chat_rect_for(work: Rect, game_size: tuple[int, int]) -> Rect | None:
    """Where the chat app goes for a game of this size, or None when the game fills the work area."""
    left, top, right, bottom = work
    if (right - left) - game_size[0] < MIN_CHAT_WIDTH:
        return None
    return (left + game_size[0], top, right, bottom)


def read_settings_size(text: str) -> tuple[int, int] | None:
    """The graphics size in settings.txt, or None when the block is not found."""
    m = re.search(r'\bsize\s*=\s*\{\s*x\s*=\s*(\d+)\s*y\s*=\s*(\d+)\s*\}', text)
    return (int(m.group(1)), int(m.group(2))) if m else None


def set_settings_txt(text: str, width: int, height: int, windowed: bool) -> str:
    """settings.txt with the new size; windowed -> plain window, otherwise borderless (as the game writes it)."""
    out, n = re.subn(r'(\bsize\s*=\s*\{\s*x\s*=\s*)\d+(\s*y\s*=\s*)\d+', rf'\g<1>{width}\g<2>{height}', text, count=1)
    if n != 1:
        raise ValueError('settings.txt: graphics size block not found')
    out, n1 = re.subn(r'(\bfullScreen\s*=\s*)\w+', r'\g<1>no', out, count=1)
    out, n2 = re.subn(r'(\bborderless\s*=\s*)\w+', rf'\g<1>{"no" if windowed else "yes"}', out, count=1)
    if n1 != 1 or n2 != 1:
        raise ValueError('settings.txt: fullScreen / borderless keys not found')
    return out


def set_pdx_setting(text: str, key: str, value: str) -> str:
    """Replace the value of one `"key"={ value="..." ... }` entry in pdx_settings.txt."""
    out, n = re.subn(rf'("{re.escape(key)}"\s*=\s*\{{\s*value\s*=\s*")[^"]*(")', rf'\g<1>{value}\g<2>', text, count=1)
    if n != 1:
        raise ValueError(f'pdx_settings.txt: "{key}" not found')
    return out


def set_pdx_settings(text: str, width: int, height: int, windowed: bool) -> str:
    res = f'{width}x{height}'
    out = set_pdx_setting(text, 'display_mode', 'windowed' if windowed else 'borderless_fullscreen')
    out = set_pdx_setting(out, 'windowed_resolution', res)
    if not windowed:
        out = set_pdx_setting(out, 'fullscreen_resolution', res)
    return out


def dock_mode(chat_visible: bool, chat_minimised: bool) -> str:
    """What the docked game window does for a chat-window state: 'docked' (glued beside it, no taskbar button of
    its own), 'hidden' (the chat app is minimised) or 'free' (no chat window: an ordinary window again)."""
    if chat_minimised:
        return 'hidden'
    return 'docked' if chat_visible else 'free'


def glued_origin(chat_visible: Rect, game_size: tuple[int, int]) -> tuple[int, int]:
    """Top-left of the game window when its right edge touches the chat window's visible left edge."""
    return chat_visible[0] - game_size[0], chat_visible[1]


# ---------------------------------------------------------------- settings files

def _rewrite(path: Path, fn) -> bool:
    """Apply fn to the file's text, keeping its line endings; True when the file changed."""
    raw = path.read_bytes()
    text = raw.decode('utf-8', errors='surrogateescape')
    new = fn(text)
    if new == text:
        return False
    path.write_bytes(new.encode('utf-8', errors='surrogateescape'))
    return True


def apply_display_settings(user_dir: Path, width: int, height: int, windowed: bool) -> bool:
    """Write the size / mode into both settings files. Only call while the game is not running (the game
    rewrites both files on exit). True when anything changed."""
    a = _rewrite(user_dir / 'settings.txt', lambda t: set_settings_txt(t, width, height, windowed))
    b = _rewrite(user_dir / 'pdx_settings.txt', lambda t: set_pdx_settings(t, width, height, windowed))
    return a or b


def current_game_size(user_dir: Path) -> tuple[int, int] | None:
    try:
        return read_settings_size((user_dir / 'settings.txt').read_text('utf-8', errors='replace'))
    except OSError:
        return None


# ---------------------------------------------------------------- Win32

if sys.platform == 'win32':
    user32 = ctypes.WinDLL('user32', use_last_error=True)
    dwmapi = ctypes.WinDLL('dwmapi', use_last_error=True)
    # 64-bit safe prototypes (HWND / LONG_PTR are pointer sized)
    user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, wintypes.UINT]
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    for _name in ('IsWindow', 'IsWindowVisible', 'IsIconic', 'IsZoomed'):
        getattr(user32, _name).argtypes = [wintypes.HWND]
    user32.GetForegroundWindow.restype = wintypes.HWND
    dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]

SW_HIDE = 0
SW_SHOWNA = 8
SW_RESTORE = 9
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
SWP_NOSENDCHANGING = 0x0400                 # skip WM_WINDOWPOSCHANGING: SDL uses it to force its own size back
GWL_STYLE = -16
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
WS_CAPTION = 0x00C00000
WS_THICKFRAME = 0x00040000
WS_SYSMENU = 0x00080000
WS_MINIMIZEBOX = 0x00020000
WS_MAXIMIZEBOX = 0x00010000
SPI_GETWORKAREA = 0x0030
DWMWA_EXTENDED_FRAME_BOUNDS = 9


def _tuple(r: wintypes.RECT) -> Rect:
    return (r.left, r.top, r.right, r.bottom)


def work_area() -> Rect:
    """The primary monitor minus the taskbar."""
    r = wintypes.RECT()
    user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(r), 0)
    return _tuple(r)


def window_rect(hwnd: int) -> Rect:
    r = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return _tuple(r)


def client_size(hwnd: int) -> tuple[int, int]:
    r = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(r))
    return (r.right, r.bottom)


def visible_rect(hwnd: int) -> Rect:
    """The rect the user sees (without Windows' invisible resize borders); falls back to the window rect."""
    r = wintypes.RECT()
    if dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(r), ctypes.sizeof(r)) != 0:
        return window_rect(hwnd)
    return _tuple(r)


def strip_caption(hwnd: int) -> bool:
    """Remove the title bar and frame so the client area is the whole window. True when the style changed."""
    style = user32.GetWindowLongPtrW(hwnd, GWL_STYLE)
    new = style & ~(WS_CAPTION | WS_THICKFRAME | WS_SYSMENU | WS_MINIMIZEBOX | WS_MAXIMIZEBOX)
    if new == style:
        return False
    user32.SetWindowLongPtrW(hwnd, GWL_STYLE, new)
    return True


def place_game(hwnd: int, origin: tuple[int, int], size: tuple[int, int]) -> Rect:
    """Restore the game window, drop its caption and put a client area of `size` at `origin`.

    SDL answers WM_WINDOWPOSCHANGING with the size it computed for a captioned window (2016x1431 for a 2000x1392
    client), so the size only sticks with SWP_NOSENDCHANGING (verified on 4.6.2)."""
    user32.ShowWindow(hwnd, SW_RESTORE)
    strip_caption(hwnd)
    user32.SetWindowPos(hwnd, None, origin[0], origin[1], size[0], size[1],
                        SWP_NOZORDER | SWP_FRAMECHANGED | SWP_NOSENDCHANGING)
    return window_rect(hwnd)


def move_game(hwnd: int, origin: tuple[int, int]) -> None:
    """Move the game window without activating or resizing it."""
    user32.SetWindowPos(hwnd, None, origin[0], origin[1], 0, 0,
                        SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_NOSENDCHANGING)


def set_taskbar_button(hwnd: int, shown: bool) -> bool:
    """Give the window its own taskbar / Alt-Tab entry or take it away (tool-window style). The shell only
    notices while the window is hidden, so a visible window is hidden and shown again. True when changed."""
    ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    new = (ex & ~WS_EX_TOOLWINDOW) if shown else ((ex | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW)
    if new == ex:
        return False
    visible = bool(user32.IsWindowVisible(hwnd))
    if visible:
        user32.ShowWindow(hwnd, SW_HIDE)
    user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, new)
    if visible:
        user32.ShowWindow(hwnd, SW_SHOWNA)
    return True


def stack_behind(hwnd: int, front: int) -> None:
    """Put hwnd directly behind `front` in the z-order, without activating it."""
    user32.SetWindowPos(hwnd, front, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOSENDCHANGING)


def place_tiled(hwnd: int, target: Rect) -> Rect:
    """Move an ordinary app window so that its *visible* frame covers `target`."""
    user32.ShowWindow(hwnd, SW_RESTORE)                      # un-maximise / un-minimise first
    left, top, right, bottom = target
    flags = SWP_NOZORDER | SWP_NOACTIVATE
    user32.SetWindowPos(hwnd, None, left, top, right - left, bottom - top, flags)
    outer, seen = window_rect(hwnd), visible_rect(hwnd)
    dl, dt, dr, db = seen[0] - outer[0], seen[1] - outer[1], outer[2] - seen[2], outer[3] - seen[3]
    if any((dl, dt, dr, db)):                                # grow by the invisible borders
        user32.SetWindowPos(hwnd, None, left - dl, top - dt, (right - left) + dl + dr, (bottom - top) + dt + db,
                            flags)
    return visible_rect(hwnd)
