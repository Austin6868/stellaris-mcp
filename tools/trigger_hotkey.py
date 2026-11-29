"""manual 模式的触发器（不用装 AutoHotkey）：注册全局热键 F9，
只在 Stellaris 是前台窗口时，往控制台敲 ` → "run mcp_cmd.txt" → Enter → `。

为什么不用 ↑ 调历史命令：【已验证】↑ 能调出上一条，但只要手动敲过别的控制台命令或某次输入出过错，
调出来的就是错的（实测调出过 "run mcp_cmd.txte"）。每次完整敲一遍更可靠。

运行（开一个终端挂着，Ctrl+C 退出）：
    .venv\\Scripts\\python tools\\trigger_hotkey.py
注意：
- 按 F9 前确认控制台是关着的，游戏里也没有输入框拿着焦点（如星系搜索框、改名框）。
- 程序运行期间 F9 被全局占用；游戏不在前台时按 F9 什么都不做。
"""
import ctypes
import sys
import time
from ctypes import wintypes
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'mcp_server'))
from stellaris_mcp import config, keyboard  # noqa: E402

user32 = ctypes.WinDLL('user32', use_last_error=True)
WM_HOTKEY = 0x0312
VK_F9 = 0x78
HOTKEY_ID = 0x5354


def fire() -> None:
    hwnd = keyboard.find_game_window()
    if not hwnd or user32.GetForegroundWindow() != hwnd:
        print('F9：Stellaris 不在前台，忽略')
        return
    while user32.GetAsyncKeyState(VK_F9) & 0x8000:  # 等 F9 松开，免得和后面的键叠在一起
        time.sleep(0.01)
    try:
        keyboard.console_run_sequence(hwnd, 'run ' + config.CMD_FILE_NAME)
        print(time.strftime('%H:%M:%S'), '已触发 run', config.CMD_FILE_NAME)
    except keyboard.FocusLost as e:
        print('中止：', e)


def main() -> None:
    if not user32.RegisterHotKey(None, HOTKEY_ID, 0x4000, VK_F9):  # MOD_NOREPEAT
        raise SystemExit('注册 F9 失败（可能被别的程序占用了）')
    print('F9 触发器已启动：在 Stellaris 里按 F9 执行 mcp_cmd.txt。Ctrl+C 退出。')
    msg = wintypes.MSG()
    try:
        while True:
            # PeekMessage 轮询，让 Ctrl+C 能打断
            if user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):  # PM_REMOVE
                if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                    fire()
            else:
                time.sleep(0.02)
    except KeyboardInterrupt:
        pass
    finally:
        user32.UnregisterHotKey(None, HOTKEY_ID)


if __name__ == '__main__':
    main()
