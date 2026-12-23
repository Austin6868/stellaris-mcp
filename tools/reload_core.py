"""热更换核心：复制新的 bridge_core.dll → 经管道请求 reload_core → 等新核心上线 → 跑健康检查。

用法：.venv\\Scripts\\python tools\\reload_core.py            # 用 native\\build\\bridge_core.dll
      .venv\\Scripts\\python tools\\reload_core.py --no-copy  # 不复制，只重载游戏目录里已有的 bridge_core.dll
      Refuses a build older than native\\src (--allow-stale overrides).
退出码：0 = 新核心上线且健康检查通过。
"""
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'mcp_server'))
from stellaris_mcp.config import GAME_DIR  # noqa: E402
from stellaris_mcp.pipe import BridgeError, PipeClient  # noqa: E402


def stale_build(dll: Path, src_dir: Path) -> list[str]:
    """Source files newer than the built core: the build is stale (e.g. sources merged into the main checkout but
    built only in a worktree; on 2026-12-22 that reloaded an 8-day-old core into a running campaign)."""
    built = dll.stat().st_mtime
    return sorted(p.name for p in src_dir.glob('*') if p.suffix in ('.cpp', '.h') and p.stat().st_mtime > built)


def main() -> int:
    if '--no-copy' not in sys.argv:
        # 等价于 deploy.ps1 core：运行中加载的是 bridge_core.live<tick>.dll 副本，原文件没被锁，可以直接覆盖
        src = ROOT / 'native' / 'build' / 'bridge_core.dll'
        loader = GAME_DIR / 'version.dll'
        if not src.exists():
            print(f'没找到构建产物 {src}，先运行 native\\build.cmd')
            return 2
        newer = stale_build(src, ROOT / 'native' / 'src')
        if newer and '--allow-stale' not in sys.argv:
            print(f'{src} is older than its sources ({", ".join(newer[:5])}{" ..." if len(newer) > 5 else ""}): '
                  f'run native\\build.cmd in {ROOT} first, or run this script from the checkout that built the '
                  'core. --allow-stale overrides.')
            return 2
        if not loader.exists() or b'==== mcp_bridge M' not in loader.read_bytes():
            print('游戏目录里没有本项目的加载器，先退出游戏、deploy.ps1 install')
            return 2
        shutil.copyfile(src, GAME_DIR / 'bridge_core.dll')
        print(f'已复制核心 -> {GAME_DIR / "bridge_core.dll"}')
    before = PipeClient().ping()
    print('before:', before.get('core_build'))
    if not before.get('reloadable'):
        print('当前桥接不支持热更换（不是 M4 加载器），需要先退出游戏、deploy install、重启一次。')
        return 2
    if not before.get('dispatcher_ready'):
        # 没有主线程分发器时旧核心只能在管道线程上拆钩子，主线程可能正执行到一半
        print('The running core is not attached to the game window, so it cannot be unloaded safely: wait until '
              'ping says dispatcher_ready (bring the game into view once), then reload.')
        return 4
    print('reload_core ->', PipeClient().reload_core())
    t0 = time.time()
    after = None
    while time.time() - t0 < 30:
        time.sleep(0.5)
        try:
            p = PipeClient(connect_timeout=1.0).ping()
        except (BridgeError, OSError):
            continue  # 换核心期间管道短暂不存在
        if p.get('ok') and p.get('dispatcher_ready'):
            after = p
            break
    if not after:
        print('30 秒内新核心没上线；看 mcp_bridge.log')
        return 3
    print(f"after : {after.get('core_build')}  ({time.time() - t0:.1f}s)")
    if after.get('core_build') == before.get('core_build'):
        print('注意：core_build 没变（如果这次没改代码属正常）')
    elif str(after.get('core_build') or '') < str(before.get('core_build') or ''):
        print(f"WARNING: the new core is OLDER than the one it replaced ({before.get('core_build')}): "
              'a stale build was loaded')
    sys.stdout.flush()
    hc = subprocess.run([sys.executable, str(ROOT / 'tools' / 'health_check.py')])
    return hc.returncode


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    raise SystemExit(main())
