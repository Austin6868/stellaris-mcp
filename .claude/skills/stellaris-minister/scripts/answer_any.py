"""Answer a popup by trying each option index until the game accepts one.
Use ONLY for result/notification popups whose options are all the same single "OK"
(e.g. operation.7000 "Mission accomplished."). Never use it on events with real choices:
force=true skips the "shown in the UI" check, so it could pick a hidden option (unfair) or
blindly take option 0. For real choices, read list_popups + the event file and pick the
option the player would actually see.
Usage: python answer_any.py <player_event_id> [max_options=20]"""
import asyncio, json, os, sys
import sys as _sys_utf8; _sys_utf8.stdout.reconfigure(encoding='utf-8', errors='replace')  # cp1252 控制台遇到中文会崩（大臣 2210 报）
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from econsum import call, ROOT
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

async def main():
    pid, n = int(sys.argv[1]), int(sys.argv[2]) if len(sys.argv) > 2 else 20
    p = StdioServerParameters(command=str(ROOT / '.venv' / 'Scripts' / 'python.exe'), args=['-m', 'stellaris_mcp.server'],
                              cwd=str(ROOT / 'mcp_server'), env={'PYTHONPATH': str(ROOT / 'mcp_server'), 'PYTHONIOENCODING': 'utf-8'})
    async with stdio_client(p) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            for i in range(n):
                res = await call(s, 'run_action', {'name': 'answer_event', 'params': {'player_event_id': pid, 'option': i, 'force': True}})
                if res.get('ok'):
                    print('answered with option', i, res.get('option', {}).get('key'))
                    return
            print('no option accepted')

asyncio.run(main())
