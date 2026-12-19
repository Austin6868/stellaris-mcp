"""Side-by-side desktop layout: the game in a caption-less window on the left of the work area, the Claude
desktop app tiled into the rest on the right.

The game reads its window mode and resolution at start, so the starting size is written into the two settings
files before launch. A running windowed game can be resized from outside (SetWindowPos with SWP_NOSENDCHANGING):
it re-lays out its UI for the new client size (verified on 4.6.2). Whether that size reaches the settings files
on exit is not verified.
- `settings.txt`      graphics = { size = { x y } fullScreen borderless }
- `pdx_settings.txt`  "display_mode" / "windowed_resolution" / "fullscreen_resolution"

Pure text / geometry helpers are at the top (unit-tested); the Win32 part is below.
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import sys
import tempfile
from ctypes import wintypes
from pathlib import Path

Rect = tuple[int, int, int, int]            # left, top, right, bottom

DEFAULT_CHAT_WIDTH = 1440                   # pixels left for the Claude app in the side layout
MIN_GAME_WIDTH = 1280                       # smallest game size the side layout is planned for
MIN_GAME_HEIGHT = 720
MIN_CHAT_WIDTH = 400                        # below this there is no room worth tiling the chat app into
APP_WINDOW_TITLE = 'Stellaris Minister'     # app/main.js gives its window this title
APP_WINDOW_CLASS = 'Chrome_WidgetWin_1'     # every Electron top-level window
GRIP_PROP = 'stellaris_mcp_grips'           # window property read by the bridge core: Alt-drag moves / resizes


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


def dock_mode(chat_visible: bool, chat_minimised: bool, away: bool = False, hold: bool = False) -> str:
    """What the docked game window does for a chat-window state: 'docked' (glued beside it, no taskbar button of
    its own), 'hidden' (the chat app is minimised, or the user works in another program: `away`) or 'free' (no chat
    window: an ordinary window again). `hold`: a tool reads the game's pixels and asked to keep it shown while
    the user is away (`keyboard.hold_shown`)."""
    if chat_minimised:
        return 'hidden'
    if not chat_visible:
        return 'free'
    return 'hidden' if away and not hold else 'docked'


# Foreground windows that are no program the user switched to: taskbar, Alt-Tab list, Start menu, desktop.
NEUTRAL_CLASSES = frozenset({
    'Shell_TrayWnd', 'Shell_SecondaryTrayWnd', 'XamlExplorerHostIslandWindow', 'MultitaskingViewFrame',
    'TaskSwitcherWnd', 'ForegroundStaging', 'Windows.UI.Core.CoreWindow', 'Progman', 'WorkerW',
    'NotifyIconOverflowWindow', 'TopLevelWindowForOverflowXamlIsland'})
AWAY_DELAY_S = 0.25


def foreground_kind(fg_pid: int, fg_class: str, our_pids) -> str:
    """'ours' (the game or the chat app is in front), 'other' (another program) or 'neutral' (nothing, or a piece
    of the Windows shell: no reason to change anything)."""
    if not fg_pid or fg_class in NEUTRAL_CLASSES:
        return 'neutral'
    return 'ours' if fg_pid in our_pids else 'other'


def away_step(away: bool, kind: str, other_for_s: float, delay_s: float = AWAY_DELAY_S) -> bool:
    """Whether the user is away from the game and the chat: after another program has been in front for `delay_s`
    (windows flicker through the foreground while switching); back at once when one of ours is in front."""
    if kind == 'ours':
        return False
    if kind == 'other':
        return away or other_for_s >= delay_s
    return away


def dock_state_file(env=None) -> Path:
    """Where the dock tells the shell app what the game window does (mode + rectangle, screen pixels)."""
    env = os.environ if env is None else env
    base = env.get('STELLARIS_MCP_STATE') or os.path.join(env.get('LOCALAPPDATA') or tempfile.gettempdir(),
                                                           'stellaris_mcp')
    return Path(base) / 'dock_state.json'


def write_dock_state(path: Path, mode: str, game: Rect | None) -> None:
    """Replace the state file in one step (the app polls it: it must never read half a file)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps({'mode': mode, 'game': list(game) if game else None}), encoding='utf-8')
    os.replace(tmp, path)


def dock_continues(game_alive: bool, chat_alive: bool, fixed_chat: bool, game_gone_s: float, grace_s: float) -> bool:
    """Whether the dock keeps running. Docked to the Claude app it ends once the game has been gone for longer than
    the grace period (the game re-creates its window while loading). Started by the shell app for its own window
    (`fixed_chat`) it lives exactly as long as that window, with or without a game."""
    if fixed_chat:
        return chat_alive
    return game_alive or game_gone_s < grace_s


def caption_to_strip(has_caption: bool, client: tuple[int, int], rendered: tuple[int, int] | None) -> bool:
    """True when the dock should take the game's title bar off: the game made its real window (client = render
    size) with a caption after the launcher had placed the loading window. Stripping keeps the client size."""
    return has_caption and rendered is not None and tuple(client) == tuple(rendered)


def is_app_window(title: str, class_name: str) -> bool:
    """The shell app's window (app/main.js): an Electron top-level window with exactly this title."""
    return title == APP_WINDOW_TITLE and class_name == APP_WINDOW_CLASS


def size_of(r: Rect) -> tuple[int, int]:
    return r[2] - r[0], r[3] - r[1]


def follow_left(leader_old: Rect, leader_new: Rect, follower: Rect, min_width: int, min_height: int = 0) -> Rect:
    """New rect of the window docked on the LEFT of the leader after the leader went from `leader_old` to
    `leader_new`. The pair behaves like one window with a splitter:
    - the follower always takes the leader's top and height and keeps its right edge on the leader's left edge;
    - the leader's left edge alone moved (its right edge stayed) = the splitter was dragged: the follower's far
      edge stays where it is and its width changes (never below `min_width`);
    - anything else (the leader moved, or changed on its far side) = the follower keeps its width and comes along.
    """
    top = leader_new[1]
    bottom = max(leader_new[3], top + min_height)
    right = leader_new[0]
    if leader_new[2] == leader_old[2] and leader_new[0] != leader_old[0]:
        left = min(follower[0], right - min_width)
    else:
        left = right - (follower[2] - follower[0])
    return (left, top, right, bottom)


def _mirror(r: Rect) -> Rect:
    return (-r[2], r[1], -r[0], r[3])


def follow_right(leader_old: Rect, leader_new: Rect, follower: Rect, min_width: int, min_height: int = 0) -> Rect:
    """`follow_left` for the window docked on the RIGHT of the leader (the chat app following the game)."""
    return _mirror(follow_left(_mirror(leader_old), _mirror(leader_new), _mirror(follower), min_width, min_height))


def beside_left(chat: Rect, size: tuple[int, int], bounds: Rect | None = None) -> Rect:
    """Rect of a window of fixed `size` docked on the LEFT of the chat window: right edge on the chat's left edge,
    tops aligned; moved up when it would otherwise reach below `bounds` (never above the top of `bounds`)."""
    top = chat[1]
    if bounds is not None:
        top = max(bounds[1], min(top, bounds[3] - size[1]))
    return (chat[0] - size[0], top, chat[0], top + size[1])


def dock_plan(settled: tuple[Rect, Rect] | None, game: Rect, chat: Rect, dragging: bool,
              game_size: tuple[int, int] | None = None, bounds: Rect | None = None) -> tuple[str, Rect | None]:
    """Next step of the dock: ('game' | 'chat', rect to give that window), ('none', None) or ('wait', None).

    `settled` = the (game, chat) rects after the dock's previous step, None when the pair has just been docked.
    The running game is never resized: its back buffer keeps the size it was launched with, a resize from outside
    only stretches the picture and leaves the mouse hit-testing behind (2026-12-14, docs/re_notes.md). So the game
    keeps `game_size` (the window size that matches its render size; None = the size it has) and is only moved:
    - the user Alt-dragged the game (see enable_grips): the chat window follows;
    - anything else changed (chat moved, resized, its left edge dragged): the game is put beside the chat window;
    - a game window with the wrong size gets `game_size` back, once the mouse button is released ('wait')."""
    if settled == (game, chat):                             # nothing moved (also: a window that refused its target)
        return ('none', None)
    size = game_size or size_of(game)
    if settled is not None and game != settled[0] and size_of(game) == size:
        target = follow_right(settled[0], game, chat, MIN_CHAT_WIDTH)
        return ('chat', target) if target != chat else ('none', None)
    target = beside_left(chat, size, bounds)
    if target == game:
        return ('none', None)
    if dragging and size_of(target) != size_of(game):
        return ('wait', None)
    return ('game', target)


def pinned_plan(work: Rect, game_size: tuple[int, int], game: Rect, chat: Rect,
                dragging: bool) -> tuple[Rect | None, Rect | None]:
    """The shell app's layout is fixed: the game at the work area's left / top with its own size, the chat column
    in what is left. Returns (rect to give the game, rect to give the chat window), None = leave that window.

    `dock_plan` follows whichever window moved, which is right for two free windows and wrong here: one stray
    move carried the pair to game (-673, 0), chat (1327, 302) (2026-12-17). Nothing moves while the left mouse
    button is down; the chat window is left alone when the game leaves no room for a column."""
    if dragging:
        return (None, None)
    game_home = (work[0], work[1], work[0] + game_size[0], work[1] + game_size[1])
    chat_home = chat_rect_for(work, game_size)
    return (game_home if game != game_home else None,
            chat_home if chat_home is not None and chat != chat_home else None)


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
    user32.SetPropW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.HANDLE]
    user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user32.GetAsyncKeyState.restype = ctypes.c_short
    dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]

SW_HIDE = 0
SW_SHOWNA = 8
SW_RESTORE = 9
SW_SHOWNOACTIVATE = 4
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
VK_LBUTTON = 0x01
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


def has_caption(hwnd: int) -> bool:
    return bool(user32.GetWindowLongPtrW(hwnd, GWL_STYLE) & WS_CAPTION)


def place_game(hwnd: int, origin: tuple[int, int], size: tuple[int, int]) -> Rect:
    """Restore the game window, drop its caption and put a client area of `size` at `origin`.

    SDL answers WM_WINDOWPOSCHANGING with the size it computed for a captioned window (2016x1431 for a 2000x1392
    client), so the size only sticks with SWP_NOSENDCHANGING (verified on 4.6.2)."""
    if user32.IsIconic(hwnd) or user32.IsZoomed(hwnd):
        user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)          # restore without taking the focus
    strip_caption(hwnd)
    enable_grips(hwnd)
    user32.SetWindowPos(hwnd, None, origin[0], origin[1], size[0], size[1],
                        SWP_NOZORDER | SWP_FRAMECHANGED | SWP_NOSENDCHANGING)
    return window_rect(hwnd)


def set_game_rect(hwnd: int, rect: Rect) -> None:
    """Move the game window without activating it. Only pass a new size to give the window its render size back:
    the game does not re-lay out for a size it did not choose (stretched picture, hit-testing left behind)."""
    user32.SetWindowPos(hwnd, None, rect[0], rect[1], rect[2] - rect[0], rect[3] - rect[1],
                        SWP_NOZORDER | SWP_NOACTIVATE | SWP_NOSENDCHANGING)


def set_visible_rect(hwnd: int, target: Rect) -> None:
    """Move / resize an ordinary app window so that its *visible* frame covers `target`, without activating it."""
    outer, seen = window_rect(hwnd), visible_rect(hwnd)
    dl, dt, dr, db = seen[0] - outer[0], seen[1] - outer[1], outer[2] - seen[2], outer[3] - seen[3]
    user32.SetWindowPos(hwnd, None, target[0] - dl, target[1] - dt, (target[2] - target[0]) + dl + dr,
                        (target[3] - target[1]) + dt + db, SWP_NOZORDER | SWP_NOACTIVATE)


def enable_grips(hwnd: int) -> None:
    """Mark the caption-less game window for the bridge core (native/src/mainthread.cpp): while Alt is held a drag
    moves the window (no resizing: the game cannot follow a new size while it runs)."""
    user32.SetPropW(hwnd, GRIP_PROP, 1)


def app_window() -> int | None:
    """The shell app's window while that app runs, else None."""
    found: list[int] = []
    buf = ctypes.create_unicode_buffer(256)

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        user32.GetWindowTextW(hwnd, buf, 256)
        title = buf.value
        user32.GetClassNameW(hwnd, buf, 256)
        if is_app_window(title, buf.value):
            found.append(hwnd)
            return False
        return True

    user32.EnumWindows(cb, 0)
    return found[0] if found else None


def left_button_down() -> bool:
    return bool(user32.GetAsyncKeyState(VK_LBUTTON) & 0x8000)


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


def has_taskbar_button(hwnd: int) -> bool:
    """Whether the window style gives it its own taskbar / Alt-Tab entry (see `set_taskbar_button`)."""
    ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    return not ex & WS_EX_TOOLWINDOW or bool(ex & WS_EX_APPWINDOW)


def stack_behind(hwnd: int, front: int) -> None:
    """Put hwnd directly behind `front` in the z-order, without activating it."""
    user32.SetWindowPos(hwnd, front, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOSENDCHANGING)


def place_tiled(hwnd: int, target: Rect) -> Rect:
    """Move an ordinary app window so that its *visible* frame covers `target`."""
    if user32.IsIconic(hwnd) or user32.IsZoomed(hwnd):
        user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)          # un-maximise / un-minimise, focus stays where it is
    left, top, right, bottom = target
    flags = SWP_NOZORDER | SWP_NOACTIVATE
    user32.SetWindowPos(hwnd, None, left, top, right - left, bottom - top, flags)
    outer, seen = window_rect(hwnd), visible_rect(hwnd)
    dl, dt, dr, db = seen[0] - outer[0], seen[1] - outer[1], outer[2] - seen[2], outer[3] - seen[3]
    if any((dl, dt, dr, db)):                                # grow by the invisible borders
        user32.SetWindowPos(hwnd, None, left - dl, top - dt, (right - left) + dl + dr, (bottom - top) + dt + db,
                            flags)
    return visible_rect(hwnd)
