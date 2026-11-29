"""路径配置。都可以用环境变量覆盖。"""
from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from pathlib import Path


def _documents_dir() -> Path:
    # CSIDL_PERSONAL = 5；走系统 API，兼容 OneDrive 重定向的"文档"目录
    buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
    ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf)
    return Path(buf.value)


# 游戏用户目录：run / effect_file 从这里读文件，logs/ 和 save games/ 也在这里
USER_DIR = Path(os.environ.get('STELLARIS_USER_DIR') or _documents_dir() / 'Paradox Interactive' / 'Stellaris')
# 游戏安装目录：只用来读本地化文件
GAME_DIR = Path(os.environ.get('STELLARIS_GAME_DIR', r'D:\SteamLibrary\steamapps\common\Stellaris'))
# 名字显示语言：english / simp_chinese ...
LANGUAGE = os.environ.get('STELLARIS_LANGUAGE', 'english')

# 触发方式：
#   pipe     = 【默认，M3】经注入 DLL 的命名管道在游戏主线程同步执行（需要 native/ 的 version.dll 装在游戏目录）
#   keyboard = M0：程序用 SendInput 切到游戏敲 `run mcp_cmd.txt`（会抢焦点，实测会丢键）
#   manual   = M0：程序只写文件、等回执；由用户在游戏里触发 run mcp_cmd.txt
TRIGGER = os.environ.get('STELLARIS_TRIGGER', 'pipe').strip().lower()
if TRIGGER not in ('pipe', 'keyboard', 'manual'):
    raise ValueError(f'STELLARIS_TRIGGER 只能是 pipe / keyboard / manual，收到 {TRIGGER!r}')
# 超时（秒）：manual 要等人按键，放宽；pipe 是每条命令在主线程排队的上限
ACK_TIMEOUT = float(os.environ.get('STELLARIS_ACK_TIMEOUT',
                                   {'manual': '120', 'keyboard': '10', 'pipe': '15'}[TRIGGER]))

# 战争迷雾：on（默认）= 大臣只能看到玩家帝国按游戏规则能看到的信息；off = 开天眼（调试用）
FOG = os.environ.get('STELLARIS_FOG', 'on').strip().lower() not in ('off', '0', 'false', 'no')

ERROR_LOG = USER_DIR / 'logs' / 'error.log'
SAVE_DIR = USER_DIR / 'save games'
CMD_FILE_NAME = 'mcp_cmd.txt'          # 相对 USER_DIR，run 命令用
DUMP_SUFFIX = 'mcp'                     # debug_dumpgamestate mcp → save games/dump_mcp.sav.txt
