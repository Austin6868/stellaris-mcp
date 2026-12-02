"""Jump counts from each fleet to each target, in one MCP session.

usage: routes.py FLEET[,FLEET...] TARGET[,TARGET...]
  TARGET is s<system_id> or p<planet_id>, e.g. routes.py 2,366 s541,p3398
"""
import asyncio, json, sys
import sys as _sys_utf8; _sys_utf8.stdout.reconfigure(encoding='utf-8', errors='replace')  # cp1252 控制台遇到中文会崩（大臣 2210 报）
from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
ROOT = Path(__file__).resolve().parents[4]


async def main(fleets, targets):
    p = StdioServerParameters(command=str(ROOT / '.venv' / 'Scripts' / 'python.exe'), args=['-m', 'stellaris_mcp.server'],
                              cwd=str(ROOT / 'mcp_server'), env={'PYTHONPATH': str(ROOT / 'mcp_server'), 'PYTHONIOENCODING': 'utf-8'})
    async with stdio_client(p) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            for f in fleets:
                row = []
                for t in targets:
                    key = 'to_system' if t[0] == 's' else 'to_planet'
                    res = await s.call_tool('run_action', {'name': 'find_route', 'params': {'from_fleet': int(f), key: int(t[1:])}})
                    txt = '\n'.join(getattr(c, 'text', '') for c in res.content)
                    try:
                        j = json.loads(txt).get('jumps')
                    except Exception:
                        j = '?'
                    row.append(f'{t}:{j}')
                print(f, ' '.join(row))

if __name__ == '__main__':
    asyncio.run(main(sys.argv[1].split(','), sys.argv[2].split(',')))
