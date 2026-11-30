"""开新局时点游戏界面按钮（主菜单 New Game → 选帝国 Select → 游戏设置 Play）。

为什么要点界面：前端"开新局"标志（DLL launch_new_game）能直接让游戏开局，但玩家帝国是在选帝国界面点 Select 时才写进游戏设置的，
这一步的函数还没逆向出来（TODO(RE)：CSelectEmpireDesignView 的 "next" 按钮回调）。直接置位开出来的是没有玩家的观察者局（2026-11-30 实测）。
所以这里用鼠标点这三个按钮，每步之后用管道核对结果。

坐标是游戏客户区的比例，2026-11-30 在本机 3440x1440 无边框窗口、默认界面缩放下量的（电脑操控截图）。
换分辨率 / 界面缩放后要重新量。游戏设置（难度、铁人、星系大小、胜利年份）沿用上次开局时界面里的选择（游戏自己记住），
帝国用选帝国列表默认选中的那个（列表第一项 = 联合国 UNE）。
"""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

from . import keyboard

user32 = ctypes.windll.user32

# 客户区比例（x, y）
NEW_GAME_BUTTON = (0.0408, 0.3155)   # 主菜单左侧 "New Game"
SELECT_BUTTON = (0.6384, 0.7256)     # 选帝国对话框右下 "Select"
PLAY_BUTTON = (0.6384, 0.7256)       # 游戏设置对话框右下 "Play"（和 Select 同一位置）

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000


def _client_to_screen(hwnd: int, fx: float, fy: float) -> tuple[int, int]:
    r = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(r))
    p = wintypes.POINT(int(r.right * fx), int(r.bottom * fy))
    user32.ClientToScreen(hwnd, ctypes.byref(p))
    return p.x, p.y


def _mouse(flags: int, x: int = 0, y: int = 0) -> keyboard.INPUT:
    inp = keyboard.INPUT()
    inp.type = 0  # INPUT_MOUSE
    inp.u.mi = keyboard.MOUSEINPUT(x, y, 0, flags, 0, 0)
    return inp


def click(hwnd: int, fx: float, fy: float) -> None:
    """把游戏窗口切到前台，在客户区比例 (fx, fy) 处左键单击。前台不是游戏就抛 FocusLost。"""
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass
    if not keyboard.focus(hwnd):
        raise keyboard.FocusLost('could not bring the game window to the front')
    x, y = _client_to_screen(hwnd, fx, fy)
    vx, vy = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)    # SM_XVIRTUALSCREEN / SM_YVIRTUALSCREEN
    vw, vh = user32.GetSystemMetrics(78), user32.GetSystemMetrics(79)    # SM_CXVIRTUALSCREEN / SM_CYVIRTUALSCREEN
    ax = int((x - vx) * 65535 / max(vw - 1, 1))
    ay = int((y - vy) * 65535 / max(vh - 1, 1))
    absf = MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
    keyboard._send([_mouse(MOUSEEVENTF_MOVE | absf, ax, ay)])
    time.sleep(0.15)
    if user32.GetForegroundWindow() != hwnd:
        raise keyboard.FocusLost('game window lost focus before the click')
    keyboard._send([_mouse(MOUSEEVENTF_LEFTDOWN | absf, ax, ay)])
    time.sleep(0.08)
    keyboard._send([_mouse(MOUSEEVENTF_LEFTUP | absf, ax, ay)])


def new_game_from_menu(pipe, wait_s: float = 120.0) -> dict:
    """在主菜单里开新局：New Game → Select → Play，然后等游戏进局并确认有玩家国家。返回步骤记录。"""
    steps = []

    def state() -> str:
        import json
        out = pipe.request('lifecycle_status').get('output') or '{}'
        return json.loads(out).get('state', 'unknown')

    if state() != 'front_end':
        raise RuntimeError('not in the main menu (run exit_to_menu first)')
    hwnd = keyboard.find_game_window()
    if not hwnd:
        raise RuntimeError('game window not found')
    for name, (fx, fy), pause in (('New Game', NEW_GAME_BUTTON, 4.0), ('Select', SELECT_BUTTON, 4.0), ('Play', PLAY_BUTTON, 0.5)):
        click(hwnd, fx, fy)
        steps.append(f'clicked {name}')
        time.sleep(pause)
    t0 = time.time()
    while time.time() - t0 < wait_s:
        time.sleep(2)
        try:
            if state() == 'in_game':
                break
        except Exception:  # 载入期间管道可能暂时不响应
            pass
    else:
        return {'ok': False, 'steps': steps, 'error': 'game did not start within %ds (a click may have missed; check the screen)' % wait_s}
    steps.append('in game after %.0fs' % (time.time() - t0))
    time.sleep(3)
    info = pipe.request('game_info')
    return {'ok': True, 'steps': steps, 'game_info': info.get('output')}
