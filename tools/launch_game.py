"""启动 Stellaris 并把窗口摆好（还原 + 放到左上角 (0,0)，大小用游戏设置里的 windowed_resolution）。

为什么需要：从后台进程（脚本 / 终端）启动 stellaris.exe 时，Windows 会让它最小化启动，窗口位置也不固定；
窗口模式和分辨率本身存在 Documents/Paradox Interactive/Stellaris/pdx_settings.txt（display_mode=windowed），不用管。

用法：.venv\\Scripts\\python tools\\launch_game.py            # 启动并摆窗口
      .venv\\Scripts\\python tools\\launch_game.py --place-only  # 游戏已开着，只摆窗口
"""
import ctypes
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'mcp_server'))
from stellaris_mcp import config, keyboard  # noqa: E402

user32 = ctypes.WinDLL('user32', use_last_error=True)
SW_RESTORE = 9
SWP_NOZORDER = 0x0004


def windowed_size() -> tuple[int, int]:
    """从 pdx_settings.txt 读 windowed_resolution（读不到就用主屏大小）。"""
    try:
        text = (config.USER_DIR / 'pdx_settings.txt').read_text('utf-8', errors='replace')
        i = text.index('"windowed_resolution"')
        v = text[i:].split('value="', 1)[1].split('"', 1)[0]
        w, h = v.lower().split('x')
        return int(w), int(h)
    except Exception:
        return user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


def place(timeout: float = 120.0) -> bool:
    t0 = time.time()
    while time.time() - t0 < timeout:
        hwnd = keyboard.find_game_window()
        if hwnd:
            w, h = windowed_size()
            user32.ShowWindow(hwnd, SW_RESTORE)
            user32.SetWindowPos(hwnd, None, 0, 0, w, h, SWP_NOZORDER)
            user32.SetForegroundWindow(hwnd)
            r = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            print(f'窗口已摆好：({r.left},{r.top})-({r.right},{r.bottom})')
            return True
        time.sleep(1)
    print('超时：没等到游戏窗口')
    return False


def main() -> None:
    if '--place-only' not in sys.argv:
        exe = config.GAME_DIR / 'stellaris.exe'
        subprocess.Popen([str(exe), '-gdpr-compliant'], cwd=str(config.GAME_DIR))
        print('已启动', exe)
        time.sleep(5)
    # 加载期间窗口会重建一次（实测句柄会变），所以等主菜单出来后再摆一遍
    place()
    time.sleep(20)
    place()


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    main()
