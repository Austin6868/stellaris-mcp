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

Started by the shell app (`app/`, an Electron window that holds the chat) with `--chat-hwnd <its window>` the dock
glues the game to that window instead and lives exactly as long as it: it waits through game restarts and hands
the game back as an ordinary window when the app closes. It replaces a dock that is already running.

Deliberately NOT done with SetParent or an owner link: both attach the two processes' input queues, so every
stall of the game's main thread (loading a save, autosaves) would freeze typing in the chat as well. This is an
outside process that only watches and moves the windows.

Usage:  window_dock.py            run (one instance; a second start exits at once)
        window_dock.py --stop     end the running dock and give the game its taskbar button back
        window_dock.py --chat-hwnd N   dock to this window (the shell app's), replacing a running dock
        window_dock.py --plan     print the work area, the game size and the rect left for the chat, as JSON
"""
import argparse
import ctypes
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'mcp_server'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import window_layout as wl  # noqa: E402
from stellaris_mcp import config, game_ui, keyboard  # noqa: E402

CHAT_EXE = 'claude.exe'
MUTEX_NAME = 'stellaris_mcp_window_dock'
STOP_EVENT_NAME = 'stellaris_mcp_window_dock_stop'
POLL_S = 0.05
GAME_GONE_GRACE_S = 90.0                    # the game re-creates its window while loading: wait before giving up
LOG_MAX = 60_000                            # bytes of dock_log.txt before the older half goes
ERROR_ALREADY_EXISTS = 183
EVENT_MODIFY_STATE = 0x0002
WAIT_OBJECT_0 = 0

kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
kernel32.CreateMutexW.restype = ctypes.c_void_p
kernel32.CreateEventW.restype = ctypes.c_void_p
kernel32.OpenEventW.restype = ctypes.c_void_p
kernel32.SetEvent.argtypes = [ctypes.c_void_p]
kernel32.ResetEvent.argtypes = [ctypes.c_void_p]
kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
kernel32.CloseHandle.argtypes = [ctypes.c_void_p]


def stop_running() -> bool:
    h = kernel32.OpenEventW(EVENT_MODIFY_STATE, False, STOP_EVENT_NAME)
    if not h:
        return False
    kernel32.SetEvent(h)
    kernel32.CloseHandle(h)                     # an open handle would keep the signalled event alive for the next dock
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
    def __init__(self, chat_hwnd: int | None = None) -> None:
        self.game: int | None = None
        self.chat: int | None = chat_hwnd
        self.fixed_chat = chat_hwnd                             # the shell app's window: never look for another
        self.mode = 'free'
        self.settled: tuple[wl.Rect, wl.Rect] | None = None     # (game, chat) rects after the last glue step
        self.last_fg: int | None = None
        self.game_size: tuple[int, int] | None = None           # window size that matches the game's render size
        self.game_lost_at: float | None = None
        self.caption_checked = 0.0                              # last look at a captioned game window
        self.away = True                                        # another program is in front: game hidden (until the first look says otherwise)
        self.other_since: float | None = None
        self.repair_logged = 0.0
        self.front_key: tuple | None = None
        self.front = ''                                         # program in front at the last look, for the log
        self.published: tuple | None = None                     # what dock_state.json says
        self.state_file = wl.dock_state_file()
        self.log_file = self.state_file.with_name('dock_log.txt')

    def alive(self, hwnd: int | None) -> bool:
        return bool(hwnd) and bool(wl.user32.IsWindow(hwnd))

    def find_windows(self) -> bool:
        """Refresh both handles. False when the dock is over (wl.dock_continues)."""
        if not self.alive(self.game):
            self.game = keyboard.find_game_window() or find_game_any()
            self.mode, self.settled = 'free', None              # a new window starts undocked
            self.game_size = None
        if self.game:
            self.game_lost_at = None
        else:
            self.game_lost_at = self.game_lost_at or time.time()
        if not self.fixed_chat and not self.alive(self.chat):
            self.chat = keyboard.find_game_window(CHAT_EXE)
        gone_s = time.time() - self.game_lost_at if self.game_lost_at else 0.0
        return wl.dock_continues(bool(self.game), self.alive(self.chat), bool(self.fixed_chat), gone_s,
                                 GAME_GONE_GRACE_S)

    def log(self, text: str) -> None:
        """Mode changes and repairs with the program in front: "the game showed up" can be looked up afterwards."""
        try:
            if self.log_file.exists() and self.log_file.stat().st_size > LOG_MAX:
                self.log_file.write_bytes(self.log_file.read_bytes()[-LOG_MAX // 2:])
            with self.log_file.open('a', encoding='utf-8') as f:
                f.write(f'{time.strftime("%Y-%m-%d %H:%M:%S")} {text}\n')
        except OSError:
            pass

    def drift(self) -> str:
        """What somebody else (the game itself, another tool) changed about the window since `apply`; '' = nothing."""
        visible = bool(wl.user32.IsWindowVisible(self.game))
        if self.mode == 'hidden':
            return 'the hidden game was shown' if visible else ''
        if self.mode == 'docked':
            if not visible:
                return 'the docked game was hidden'
            return 'the docked game had its taskbar button back' if wl.has_taskbar_button(self.game) else ''
        return ''

    def apply(self, mode: str) -> None:
        if mode == self.mode:
            drift = self.drift()
            if not drift:
                return
            if time.time() - self.repair_logged > 5:            # a repair that does not hold comes back every step
                self.repair_logged = time.time()
                self.log(f'repaired: {drift}; in front: {self.front}')
        else:
            self.log(f'{self.mode} -> {mode}; in front: {self.front}')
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
            self.publish('off')
            return True
        u = wl.user32
        chat_ok = self.alive(self.chat)
        minimised = chat_ok and bool(u.IsIconic(self.chat))
        away = self.user_away()
        hold = away and keyboard.hold_left() > 0            # a tool is reading the game's pixels
        self.apply(wl.dock_mode(chat_ok and bool(u.IsWindowVisible(self.chat)), minimised, away, hold))
        if self.mode != 'docked':
            self.publish()
            return True
        self.strip_returned_caption()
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
        self.publish()
        return True

    def user_away(self) -> bool:
        """True once the user works in another program (the game is then hidden; it keeps simulating: verified
        2026-12-17, 2225.04.19 -> 05.23 in 12 s hidden)."""
        u = wl.user32
        fg = u.GetForegroundWindow()
        pid, cls = ctypes.c_uint32(), ctypes.create_unicode_buffer(128)
        ours = set()
        for hwnd in (self.game, self.chat):
            if self.alive(hwnd):
                u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                ours.add(pid.value)
        pid.value = 0
        if fg:
            u.GetWindowThreadProcessId(fg, ctypes.byref(pid))
            u.GetClassNameW(fg, cls, 128)
        kind = wl.foreground_kind(pid.value, cls.value, ours)
        if (pid.value, cls.value) != self.front_key:            # the program's name costs a process lookup
            self.front_key = (pid.value, cls.value)
            self.front = f'{kind} {keyboard._process_name(pid.value) if pid.value else "-"} {cls.value}'
        now = time.time()
        self.other_since = (self.other_since or now) if kind == 'other' else None
        self.away = wl.away_step(self.away, kind, now - self.other_since if self.other_since else 0.0)
        return self.away

    def publish(self, mode: str | None = None) -> None:
        """Tell the shell app (its lock overlay sits on the game) what the game window does, on change only."""
        mode = mode or self.mode
        state = (mode, wl.window_rect(self.game) if mode == 'docked' and self.alive(self.game) else None)
        if state == self.published:
            return
        try:
            wl.write_dock_state(self.state_file, *state)
            self.published = state
        except OSError:
            pass                                                # the next step tries again

    def strip_returned_caption(self) -> None:
        """The game makes its real window with a title bar when the launcher placed the loading window too early
        (cold start, 2026-12-17). Same call as the launcher's: the client area keeps the render size."""
        if not wl.has_caption(self.game) or time.time() - self.caption_checked < 1.0:
            return
        self.caption_checked = time.time()
        rendered = game_ui.render_size()
        if wl.caption_to_strip(True, wl.client_size(self.game), rendered):
            left, top = wl.window_rect(self.game)[:2]
            wl.place_game(self.game, (max(left, wl.work_area()[0]), top), rendered)
            self.settled, self.game_size = None, None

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
        if self.fixed_chat:                                     # the shell app: one fixed layout, nothing follows
            if self.settled == (game, chat):                    # nothing moved (also: a window that refused)
                return
            to_game, to_chat = wl.pinned_plan(wl.work_area(), self.fixed_game_size(game) or wl.size_of(game),
                                              game, chat, wl.left_button_down())
            if to_game:
                wl.set_game_rect(self.game, to_game)
            if to_chat:
                wl.set_visible_rect(self.chat, to_chat)
            if not wl.left_button_down():
                self.settled = (wl.window_rect(self.game), wl.visible_rect(self.chat))
            return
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
        self.publish('off')


def take_over(tries: int = 50) -> bool:
    """Become the one running dock; with `tries` > 1 a dock that is already running is told to stop first."""
    for i in range(tries):
        ctypes.set_last_error(0)
        mutex = kernel32.CreateMutexW(None, False, MUTEX_NAME)
        if ctypes.get_last_error() != ERROR_ALREADY_EXISTS:
            return True                                         # the handle is kept until this process ends
        kernel32.CloseHandle(mutex)
        if i + 1 < tries:
            stop_running()
            time.sleep(0.1)
    return False


def plan() -> dict:
    """What the shell app needs to place its window: all in screen pixels."""
    game = keyboard.find_game_window() or find_game_any()
    # the client area, not the window: a game that still wears its title bar loses it once the dock runs
    size = (game_ui.render_size() or wl.client_size(game)) if game else wl.current_game_size(config.USER_DIR)
    work = wl.work_area()
    return {'work': work, 'game_size': size, 'game_running': bool(game),
            'chat': wl.chat_rect_for(work, size) if size else None}


def run(chat_hwnd: int | None = None) -> int:
    if not take_over(50 if chat_hwnd else 1):
        return 0
    stop = kernel32.CreateEventW(None, True, False, STOP_EVENT_NAME)
    kernel32.ResetEvent(stop)                   # a signal still set was meant for the dock this one replaced
    dock = Dock(chat_hwnd)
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
    ap.add_argument('--chat-hwnd', type=int, default=None)
    ap.add_argument('--plan', action='store_true')
    args = ap.parse_args()
    if args.plan:
        print(json.dumps(plan()))
        return 0
    if args.stop:
        print('dock stopped' if stop_running() else 'no dock running')
        return 0
    return run(args.chat_hwnd)


if __name__ == '__main__':
    sys.exit(main())
