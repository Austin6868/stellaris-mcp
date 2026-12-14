"""Dock the game window to the Claude app window so the two behave like one window.

While this runs (started by `launch_game.py` in the side layout, windowless via pythonw):
- the game has no taskbar / Alt-Tab entry of its own;
- it stays glued to the left edge of the Claude window, tops aligned, and keeps its own size: moving or resizing
  the Claude window moves the game. The game is never resized while it runs (its picture would only be stretched
  and clicks would land beside the buttons); a new size = `launch_game.py --layout side:<chat width>`;
- Alt-drag inside the game moves the pair (bridge core, native/src/mainthread.cpp);
- minimising the Claude window hides the game, restoring it brings the game back;
- activating either window raises the other one with it.
If the Claude window goes away the game becomes an ordinary window again; the dock ends when the game exits.

Deliberately NOT done with SetParent or an owner link: both attach the two processes' input queues, so every
stall of the game's main thread (loading a save, autosaves) would freeze typing in the chat as well. This is an
outside process that only watches and moves the windows.

Usage:  window_dock.py            run (one instance; a second start exits at once)
        window_dock.py --stop     end the running dock and give the game its taskbar button back
"""
import argparse
import ctypes
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'mcp_server'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import window_layout as wl  # noqa: E402
from stellaris_mcp import game_ui, keyboard  # noqa: E402

CHAT_EXE = 'claude.exe'
MUTEX_NAME = 'stellaris_mcp_window_dock'
STOP_EVENT_NAME = 'stellaris_mcp_window_dock_stop'
POLL_S = 0.05
GAME_GONE_GRACE_S = 90.0                    # the game re-creates its window while loading: wait before giving up
ERROR_ALREADY_EXISTS = 183
EVENT_MODIFY_STATE = 0x0002
WAIT_OBJECT_0 = 0

kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
kernel32.CreateMutexW.restype = ctypes.c_void_p
kernel32.CreateEventW.restype = ctypes.c_void_p
kernel32.OpenEventW.restype = ctypes.c_void_p
kernel32.SetEvent.argtypes = [ctypes.c_void_p]
kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]


def stop_running() -> bool:
    h = kernel32.OpenEventW(EVENT_MODIFY_STATE, False, STOP_EVENT_NAME)
    if not h:
        return False
    kernel32.SetEvent(h)
    return True


def find_game_any() -> int | None:
    """The game's main window even when it is hidden (the dock hides it while the chat app is minimised)."""
    found: list[int] = []
    cls = ctypes.create_unicode_buffer(64)

    @keyboard.WNDENUMPROC
    def cb(hwnd, _):
        pid = ctypes.c_uint32()
        wl.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        wl.user32.GetClassNameW(hwnd, cls, 64)
        if cls.value == 'SDL_app' and keyboard._process_name(pid.value) == 'stellaris.exe':
            found.append(hwnd)
            return False
        return True

    wl.user32.EnumWindows(cb, 0)
    return found[0] if found else None


class Dock:
    def __init__(self) -> None:
        self.game: int | None = None
        self.chat: int | None = None
        self.mode = 'free'
        self.settled: tuple[wl.Rect, wl.Rect] | None = None     # (game, chat) rects after the last glue step
        self.last_fg: int | None = None
        self.game_size: tuple[int, int] | None = None           # window size that matches the game's render size
        self.game_lost_at: float | None = None

    def alive(self, hwnd: int | None) -> bool:
        return bool(hwnd) and bool(wl.user32.IsWindow(hwnd))

    def find_windows(self) -> bool:
        """Refresh both handles. False once the game has been gone for longer than the grace period."""
        if not self.alive(self.game):
            self.game = keyboard.find_game_window() or find_game_any()
            self.mode, self.settled = 'free', None              # a new window starts undocked
            self.game_size = None
            if not self.game:
                self.game_lost_at = self.game_lost_at or time.time()
                return time.time() - self.game_lost_at < GAME_GONE_GRACE_S
        self.game_lost_at = None
        if not self.alive(self.chat):
            self.chat = keyboard.find_game_window(CHAT_EXE)
        return True

    def apply(self, mode: str) -> None:
        if mode == self.mode:
            return
        u = wl.user32
        if mode == 'hidden':
            u.ShowWindow(self.game, wl.SW_HIDE)
        else:
            wl.set_taskbar_button(self.game, shown=(mode == 'free'))
            if not u.IsWindowVisible(self.game):
                u.ShowWindow(self.game, wl.SW_SHOWNA)
            if mode == 'docked':
                wl.enable_grips(self.game)
        self.mode, self.settled, self.last_fg = mode, None, None

    def step(self) -> bool:
        if not self.find_windows():
            return False
        if not self.game:
            return True
        u = wl.user32
        chat_ok = self.alive(self.chat)
        minimised = chat_ok and bool(u.IsIconic(self.chat))
        self.apply(wl.dock_mode(chat_ok and bool(u.IsWindowVisible(self.chat)), minimised))
        if self.mode != 'docked':
            return True
        if u.IsZoomed(self.chat):                               # a maximised chat window covers the game's place
            self.settled = None
        else:
            self.glue()
        fg = u.GetForegroundWindow()
        if fg != self.last_fg:                                  # raise the partner together with the active one
            if fg == self.chat:
                wl.stack_behind(self.game, self.chat)
            elif fg == self.game:
                wl.stack_behind(self.chat, self.game)
            self.last_fg = fg
        return True

    def fixed_game_size(self, game: wl.Rect) -> tuple[int, int] | None:
        """The window size the game must keep = its render size (system.log) plus the window frame. A size the game
        took by itself afterwards (resolution changed in its settings menu) becomes the new truth."""
        now = wl.size_of(game)
        if self.game_size is None:
            rendered = game_ui.render_size()
            if rendered:
                client = wl.client_size(self.game)
                self.game_size = (rendered[0] + now[0] - client[0], rendered[1] + now[1] - client[1])
        elif self.settled is not None and wl.size_of(self.settled[0]) == self.game_size != now:
            self.game_size = now
        return self.game_size

    def glue(self) -> None:
        game, chat = wl.window_rect(self.game), wl.visible_rect(self.chat)
        who, target = wl.dock_plan(self.settled, game, chat, wl.left_button_down(), self.fixed_game_size(game),
                                   wl.work_area())
        if who == 'wait':
            return
        if who == 'game':
            wl.set_game_rect(self.game, target)
        elif who == 'chat':
            wl.set_visible_rect(self.chat, target)
        # what the windows really took (either may refuse a size): the next step starts from the facts
        self.settled = (wl.window_rect(self.game), wl.visible_rect(self.chat))

    def release(self) -> None:
        if self.alive(self.game):
            self.apply('free')


def run() -> int:
    kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        return 0
    stop = kernel32.CreateEventW(None, True, False, STOP_EVENT_NAME)
    dock = Dock()
    try:
        while dock.step():
            if kernel32.WaitForSingleObject(stop, int(POLL_S * 1000)) == WAIT_OBJECT_0:
                break
    finally:
        dock.release()
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--stop', action='store_true')
    args = ap.parse_args()
    if args.stop:
        print('dock stopped' if stop_running() else 'no dock running')
        return 0
    return run()


if __name__ == '__main__':
    sys.exit(main())
