"""验证：① 服务器进程第一次被调用时发 notifications/tools/list_changed；② 改了代码文件后下一次调用自动热加载。

前提：游戏开着一局（管道模式）。运行：.venv\\Scripts\\python tests\\notify_reload_test.py
"""
import asyncio
import os
import sys
import time
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / 'mcp_server' / 'stellaris_mcp'


async def main() -> int:
    seen = []

    async def on_message(msg):
        name = type(getattr(msg, 'root', msg)).__name__
        seen.append(name)

    params = StdioServerParameters(command=sys.executable, args=['-m', 'stellaris_mcp.server'],
                                   cwd=str(ROOT / 'mcp_server'), env={'PYTHONPATH': str(ROOT / 'mcp_server')})
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w, message_handler=on_message) as s:
            await s.initialize()
            r1 = await s.call_tool('get_research', {})
            await asyncio.sleep(0.5)
            notified = any('ToolListChanged' in n for n in seen)
            print('messages after 1st call:', seen)
            r2 = await s.call_tool('list_fleets', {})
            n_after_2 = sum('ToolListChanged' in n for n in seen)

            # 热加载：改一下 gamestate.py 的修改时间，下一次调用应重新加载且结果正常
            gs = PKG / 'gamestate.py'
            st = gs.stat()
            os.utime(gs, (st.st_atime, time.time() + 5))
            try:
                r3 = await s.call_tool('get_research', {})
            finally:
                os.utime(gs, (st.st_atime, st.st_mtime))
            checks = {
                'list_changed sent on first call': notified,
                'sent only once': n_after_2 == 1,
                'calls ok': not (r1.is_error or r2.is_error or r3.is_error),
                'reload call returns research': 'options' in ''.join(getattr(c, 'text', '') for c in r3.content),
            }
            print('CHECKS:', checks)
            return 0 if all(checks.values()) else 1


if __name__ == '__main__':
    raise SystemExit(asyncio.run(main()))
