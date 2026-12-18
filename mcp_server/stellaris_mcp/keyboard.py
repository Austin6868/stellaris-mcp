"""M0 的"手"：用 Win32 SendInput 往游戏窗口敲键，敲完把焦点还给原窗口。

注意：
- 游戏窗口必须能切到前台（窗口化 / 无边框都行）。
- 按扫描码（scan code）发送，DirectInput / Raw Input 读键的游戏也能收到。
- 控制台开关键是 ` （扫描码 0x29）。调用前假设控制台是**关着的**；如果开着，第一下会把它关掉，
  后面的字就会被当成游戏快捷键。上层用 error.log 回执检测这种情况。
"""
from __future__ import annotations

import ctypes
import json
import os
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

user32 = ctypes.WinDLL('user32', use_last_error=True)
kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008
SW_RESTORE = 9
SW_SHOWNOACTIVATE = 4
WM_INPUTLANGCHANGEREQUEST = 0x0050
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

SC_GRAVE = 0x29
SC_LSHIFT = 0x2A
SC_ENTER = 0x1C
SC_LALT = 0x38

ULONG_PTR = ctypes.c_size_t


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [('wVk', wintypes.WORD), ('wScan', wintypes.WORD), ('dwFlags', wintypes.DWORD),
                ('time', wintypes.DWORD), ('dwExtraInfo', ULONG_PTR)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [('dx', wintypes.LONG), ('dy', wintypes.LONG), ('mouseData', wintypes.DWORD),
                ('dwFlags', wintypes.DWORD), ('time', wintypes.DWORD), ('dwExtraInfo', ULONG_PTR)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [('ki', KEYBDINPUT), ('mi', MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [('type', wintypes.DWORD), ('u', _INPUTUNION)]


user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
user32.VkKeyScanW.argtypes = (wintypes.WCHAR,)
user32.VkKeyScanW.restype = ctypes.c_short
user32.MapVirtualKeyW.argtypes = (wintypes.UINT, wintypes.UINT)
user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
user32.GetForegroundWindow.restype = wintypes.HWND
user32.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _process_name(pid: int) -> str:
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ''
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value.rsplit('\\', 1)[-1].lower()
        return ''
    finally:
        kernel32.CloseHandle(h)


GAME_EXE = 'stellaris.exe'
GAME_CLASS = 'SDL_app'


def pick_game_window(rows, exe: str) -> int | None:
    """The window of `exe` among `rows` = (hwnd, shown, exe name, has a title, class name): the first shown one with
    a title; for the game also its main window while the dock keeps it hidden (the user works in another program:
    posted keys and WM_CLOSE still reach it, only its pixels cannot be read: `hold_shown`)."""
    hidden = None
    for hwnd, shown, name, titled, cls in rows:
        if name != exe:
            continue
        if shown and titled:
            return hwnd
        if hidden is None and not shown and exe == GAME_EXE and cls == GAME_CLASS:
            hidden = hwnd
    return hidden


def find_game_window(exe: str = GAME_EXE) -> int | None:
    """The top-level window of `exe`: a shown one, or the game's main window while the dock has it hidden."""
    rows: list[tuple] = []
    cls = ctypes.create_unicode_buffer(64)

    @WNDENUMPROC
    def cb(hwnd, _):
        shown = bool(user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd))
        cls.value = ''
        if not shown:
            user32.GetClassNameW(hwnd, cls, 64)
            if cls.value != GAME_CLASS:                 # hidden helper windows: not worth a process lookup
                return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        rows.append((hwnd, shown, _process_name(pid.value), user32.GetWindowTextLengthW(hwnd) > 0, cls.value))
        return not (shown and rows[-1][2] == exe and rows[-1][3])

    user32.EnumWindows(cb, 0)
    return pick_game_window(rows, exe)


def hold_file(env=None) -> Path:
    """Where a tool asks the dock (tools/window_dock.py) to keep the game window shown; beside the dock's state."""
    env = os.environ if env is None else env
    base = env.get('STELLARIS_MCP_STATE') or os.path.join(env.get('LOCALAPPDATA') or tempfile.gettempdir(),
                                                           'stellaris_mcp')
    return Path(base) / 'dock_hold.json'


def hold_shown(seconds: float, now: float | None = None, env=None) -> None:
    """Ask the dock to keep the game window shown for `seconds` although the user works in another program (a
    hidden window prints black, so whatever reads the game's pixels holds first). 0 gives the hold back. The window
    is shown behind the user's program and never activated."""
    path = hold_file(env)
    path.parent.mkdir(parents=True, exist_ok=True)
    until = (time.time() if now is None else now) + seconds if seconds > 0 else 0.0
    path.write_text(json.dumps({'until': until}), encoding='utf-8')


def hold_left(now: float | None = None, env=None) -> float:
    """Seconds the current hold still lasts (0.0 = none)."""
    try:
        until = float(json.loads(hold_file(env).read_text(encoding='utf-8')).get('until') or 0.0)
    except (OSError, ValueError, AttributeError, TypeError):
        return 0.0
    return max(0.0, until - (time.time() if now is None else now))


def wait_shown(hwnd: int, timeout: float = 3.0) -> bool:
    """Wait until the window is on screen (the dock shows it within a poll or two of a hold)."""
    t0 = time.time()
    while not user32.IsWindowVisible(hwnd):
        if time.time() - t0 >= timeout:
            return False
        time.sleep(0.05)
    return True


def _send(inputs: list[INPUT]) -> None:
    arr = (INPUT * len(inputs))(*inputs)
    sent = user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))
    if sent != len(inputs):
        raise OSError(ctypes.get_last_error(), 'SendInput 被拦截（目标窗口权限更高，或桌面被锁）')


def _key(scan: int, up: bool) -> INPUT:
    flags = KEYEVENTF_SCANCODE | (KEYEVENTF_KEYUP if up else 0)
    return INPUT(type=INPUT_KEYBOARD, u=_INPUTUNION(ki=KEYBDINPUT(0, scan, flags, 0, 0)))


class FocusLost(RuntimeError):
    """敲键途中前台窗口变了。SendInput 只会发给前台窗口，继续敲就会敲进别的程序（比如聊天框）。"""


def _guard(hwnd: int | None) -> None:
    if hwnd is not None and user32.GetForegroundWindow() != hwnd:
        raise FocusLost('游戏窗口失去焦点，已中止按键（避免敲进其他窗口）')


# 【已验证 2026-11-29】按键按得太短（20ms）会被游戏漏掉：控制台开关键 ` 疑似按帧轮询，
# 一帧比按住时间长就看不到这次按键。漏掉 ` 之后，后面的字母全被当成游戏快捷键（实测打开了星系搜索框）。
HOLD = 0.08          # 单个键按住时长
GAP = 0.03           # 键与键之间的间隔
SC_RSHIFT = 0x36
SC_LCTRL = 0x1D


def tap(scan: int, hold: float = HOLD, hwnd: int | None = None) -> None:
    _guard(hwnd)
    _send([_key(scan, False)])
    time.sleep(hold)
    _send([_key(scan, True)])


def release_modifiers() -> None:
    """补发 Shift/Ctrl/Alt 的"松开"事件。【已验证】游戏会因为漏收松开事件而以为修饰键一直按着，
    这时 ` 不再开关控制台。对一个本来就没按下的键发"松开"是无害的。"""
    _send([_key(s, True) for s in (SC_LSHIFT, SC_RSHIFT, SC_LCTRL, SC_LALT)])


def type_text(text: str, per_key: float = GAP, hwnd: int | None = None) -> None:
    """按美式键盘布局把 ASCII 文本敲出来（带 Shift）。传 hwnd 时每个键之前都确认它仍在前台。"""
    for ch in text:
        _guard(hwnd)
        vk_shift = user32.VkKeyScanW(ch)
        if vk_shift == -1:
            raise ValueError(f'无法用键盘敲出字符 {ch!r}')
        vk, shift = vk_shift & 0xFF, bool(vk_shift & 0x100)
        scan = user32.MapVirtualKeyW(vk, 0)  # MAPVK_VK_TO_VSC
        if shift:
            _send([_key(SC_LSHIFT, False)])
            time.sleep(GAP)
        try:
            _send([_key(scan, False)])
            time.sleep(GAP)
            _send([_key(scan, True)])
        finally:
            if shift:
                time.sleep(GAP)
                _send([_key(SC_LSHIFT, True)])
        time.sleep(per_key)


def console_run_sequence(hwnd: int, line: str, settle: float = 0.3) -> None:
    """在已经是前台的游戏窗口里：清修饰键 → ` → 敲一行 → Enter → `。
    键盘模式和 F9 触发器共用这一套。"""
    _guard(hwnd)
    release_modifiers()
    time.sleep(GAP)
    tap(SC_GRAVE, hwnd=hwnd)
    time.sleep(settle)
    type_text(line, hwnd=hwnd)
    tap(SC_ENTER, hwnd=hwnd)
    time.sleep(settle)
    tap(SC_GRAVE, hwnd=hwnd)


def _is_game(hwnd: int) -> bool:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return _process_name(pid.value) == 'stellaris.exe'


def focus(hwnd: int) -> bool:
    """把窗口切到前台。Windows 限制后台进程抢焦点，先敲一下 Alt 绕过。
    【已验证】这下 Alt 绝不能敲给游戏：游戏会漏收松开事件、以为 Alt 一直按着，之后 ` 失灵。"""
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    fg = user32.GetForegroundWindow()
    if fg == hwnd:
        return True
    if not (fg and _is_game(fg)):
        tap(SC_LALT, HOLD)
    user32.SetForegroundWindow(hwnd)
    for _ in range(50):
        if user32.GetForegroundWindow() == hwnd:
            return True
        time.sleep(0.02)
    return False


def show_no_activate(hwnd: int) -> None:
    """Un-minimise the window without giving it the focus (a game launched in the background starts minimised).
    A visible window is left alone, so is one the dock has hidden on purpose."""
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)


def force_english_layout(hwnd: int) -> None:
    """让游戏窗口切到美式键盘，避免中文输入法吞掉字符。"""
    user32.PostMessageW(hwnd, WM_INPUTLANGCHANGEREQUEST, 0, 0x04090409)


def run_console_line(line: str, *, settle: float = 0.25) -> None:
    """切到游戏 → 打开控制台 → 敲一行 → 回车 → 关控制台 → 把焦点还给原窗口。"""
    hwnd = find_game_window()
    if not hwnd:
        raise RuntimeError('找不到 stellaris.exe 的窗口：游戏没开？')
    prev = user32.GetForegroundWindow()
    if not focus(hwnd):
        raise RuntimeError('无法把游戏窗口切到前台')
    try:
        force_english_layout(hwnd)
        time.sleep(settle)
        console_run_sequence(hwnd, line)
        time.sleep(0.05)
    finally:
        if prev and prev != hwnd:
            focus(prev)



def post_key(hwnd: int, vk: int, scan: int) -> None:
    """往游戏窗口直接投递按键消息（PostMessage，不抢前台焦点）。2026-12-01 实测：开局介绍窗口（start_screen_window，
    BEGIN 按钮 shortCut = "RETURN"）能用这个关掉。只在确知最上层是哪个窗口时用——很多窗口的 RETURN 是"接受"。"""
    import time
    WM_KEYDOWN, WM_KEYUP = 0x100, 0x101
    user32.PostMessageW(hwnd, WM_KEYDOWN, vk, 1 | (scan << 16))
    time.sleep(0.08)
    user32.PostMessageW(hwnd, WM_KEYUP, vk, 1 | (scan << 16) | (1 << 30) | (1 << 31))
