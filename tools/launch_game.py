"""Launch Stellaris and put the windows in place.

Why: started from a background process (script / terminal) stellaris.exe comes up minimised at an arbitrary
position. The game reads its window mode and resolution at start, so a layout change is written into the
settings files before launch (tools/window_layout.py). A running game keeps the size it was launched with (its
back buffer is never re-created: a window resized from outside shows a stretched picture and clicks land beside
the buttons), so every layout change needs the game closed. Nothing here takes the focus in the side layout.

Usage (.venv\\Scripts\\python tools\\launch_game.py ...):
  (no args)            launch with the layout the settings already hold, then place the windows
  --layout side        game on the left of the work area, the Claude app tiled into the 1440 px on the right
  --layout side:1200   same with another chat width
  --layout full        back to borderless full screen
  --place-only         game already running: only place the windows again
  --no-chat            leave the Claude app window alone
  --no-camera          do not start tools/camera_home.py --watch (galaxy map back on the empire when
                       nobody is at the game)
  --no-dock            side layout without the dock (tools/window_dock.py: the game follows the Claude window,
                       shares its taskbar entry and is hidden / shown with it)
"""
import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'mcp_server'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import window_dock  # noqa: E402
import window_layout as wl  # noqa: E402
from stellaris_mcp import config, game_ui, keyboard  # noqa: E402

CHAT_EXE = 'claude.exe'


def screen_size() -> tuple[int, int]:
    return wl.user32.GetSystemMetrics(0), wl.user32.GetSystemMetrics(1)


def game_running() -> bool:
    cmd = ['tasklist', '/FI', 'IMAGENAME eq stellaris.exe', '/NH']
    out = subprocess.run(cmd, capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW)
    return 'stellaris.exe' in out.stdout.lower()


def wanted_layout(spec: str) -> tuple[int, int, bool]:
    """(width, height, windowed) for a --layout value."""
    if spec == 'full':
        w, h = screen_size()
        return w, h, False
    name, _, arg = spec.partition(':')
    if name != 'side':
        raise SystemExit(f'unknown layout {spec!r} (side, side:<chat width>, full)')
    try:
        game, _chat = wl.split_work_area(wl.work_area(), int(arg) if arg else wl.DEFAULT_CHAT_WIDTH)
    except ValueError as e:
        raise SystemExit(str(e)) from e
    return game[2] - game[0], game[3] - game[1], True


def place(tile_chat: bool, timeout: float = 120.0, size: tuple[int, int] | None = None) -> bool:
    t0 = time.time()
    while time.time() - t0 < timeout:
        hwnd = keyboard.find_game_window()
        if hwnd:
            break
        time.sleep(1)
    else:
        print('timeout: no game window')
        return False
    size = size or wl.current_game_size(config.USER_DIR) or screen_size()
    work = wl.work_area()
    if size[0] >= screen_size()[0]:                       # full-screen layout: as before, no restyling
        wl.user32.ShowWindow(hwnd, wl.SW_RESTORE)
        wl.user32.SetWindowPos(hwnd, None, 0, 0, size[0], size[1], wl.SWP_NOZORDER)
        wl.user32.SetForegroundWindow(hwnd)               # full screen: the game is the only thing to look at
        rect = wl.window_rect(hwnd)
    else:
        rect = wl.place_game(hwnd, (work[0], work[1]), size)   # side layout: the focus stays with the chat
    print(f'game window {rect}, client {wl.client_size(hwnd)}, settings size {size}')
    chat = wl.chat_rect_for(work, size)
    if tile_chat and chat:
        chat_hwnd = wl.app_window() or keyboard.find_game_window(CHAT_EXE)    # the shell app, when it runs
        if chat_hwnd:
            print(f'chat window {wl.place_tiled(chat_hwnd, chat)}')
        else:
            print(f'no {CHAT_EXE} window found - chat app not tiled')
    return True


def side_layout(size: tuple[int, int] | None = None) -> bool:
    """True when the game window (`size`, default: what the settings hold) leaves room for the chat app."""
    size = size or wl.current_game_size(config.USER_DIR) or screen_size()
    return size[0] < screen_size()[0] and wl.chat_rect_for(wl.work_area(), size) is not None


def start_dock() -> None:
    """Start tools/window_dock.py detached and windowless (it exits by itself if one is already running)."""
    exe = Path(sys.executable).with_name('pythonw.exe')
    subprocess.Popen([str(exe if exe.exists() else sys.executable), str(Path(__file__).with_name('window_dock.py'))],
                     creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP, close_fds=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)
    print('window dock started (stop: tools/window_dock.py --stop)')


def start_camera_home() -> None:
    """Start tools/camera_home.py --watch detached and windowless (it exits by itself if one is already running)."""
    exe = Path(sys.executable).with_name('pythonw.exe')
    subprocess.Popen([str(exe if exe.exists() else sys.executable), str(Path(__file__).with_name('camera_home.py')), '--watch'],
                     creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print('camera home watcher started (stop: tools/camera_home.py --stop)')


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--layout', help='side | side:<chat width> | full')
    ap.add_argument('--place-only', action='store_true')
    ap.add_argument('--no-chat', action='store_true')
    ap.add_argument('--no-dock', action='store_true')
    ap.add_argument('--no-camera', action='store_true')
    args = ap.parse_args()

    running = game_running()
    live_size = game_ui.render_size() if running else None   # a running game keeps its render size
    if args.layout:
        w, h, windowed = wanted_layout(args.layout)
        if running or args.place_only:
            have = live_size or wl.current_game_size(config.USER_DIR)
            if not windowed or not side_layout(have) or have != (w, h):
                raise SystemExit(f'layout {args.layout} = {w}x{h}, the game runs at {have}: close the game first '
                                 '(window mode and resolution are read at start; a window resized from outside '
                                 'only shows a stretched picture)')
        elif wl.current_game_size(config.USER_DIR) != (w, h):
            wl.apply_display_settings(config.USER_DIR, w, h, windowed)
            print(f'display settings written: {w}x{h} {"windowed" if windowed else "borderless"}')

    if not args.place_only and not running:
        exe = config.GAME_DIR / 'stellaris.exe'
        # through explorer, like load_game: a game started as our child sits in the caller's process tree / job and
        # goes down with it (2026-12-14: closed when the Claude app updated itself; docs/re_notes.md)
        from stellaris_mcp.actions_lifecycle import _launch_detached
        print('launched', exe, '-', _launch_detached([str(exe), '-gdpr-compliant'], str(config.GAME_DIR)))
        time.sleep(5)
        # the window is re-created once while loading (the handle changes), so place again at the main menu
        place(not args.no_chat)
        time.sleep(20)
    placed = place(not args.no_chat, size=live_size)
    if placed and side_layout(live_size) and not (args.no_chat or args.no_dock):
        start_dock()
    elif window_dock.stop_running():                      # full screen or opted out: no dock
        print('window dock stopped')
    if placed and not args.no_camera:
        start_camera_home()


if __name__ == '__main__':
    if sys.stdout is None:                                # pythonw (load_game restores the layout windowless)
        sys.stdout = sys.stderr = open(os.devnull, 'w', encoding='utf-8')
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    main()
