"""Usage: python mcpcall.py <tool> [json_args] [<tool> [json_args] ...]
Starts a real stdio MCP client against the stellaris server, calls the tools in order, prints the text results."""
import asyncio, json, sys
import sys as _sys_utf8; _sys_utf8.stdout.reconfigure(encoding='utf-8', errors='replace')  # cp1252 控制台遇到中文会崩（大臣 2210 报）
from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[4]  # repo root


def parse(argv):
    calls, i = [], 0
    while i < len(argv):
        name, args = argv[i], {}
        if i + 1 < len(argv) and argv[i + 1].lstrip().startswith('{'):
            args = json.loads(argv[i + 1]); i += 1
        calls.append((name, args)); i += 1
    return calls


async def main():
    calls = parse(sys.argv[1:])
    params = StdioServerParameters(
        command=str(ROOT / '.venv' / 'Scripts' / 'python.exe'), args=['-m', 'stellaris_mcp.server'],
        cwd=str(ROOT / 'mcp_server'), env={'PYTHONPATH': str(ROOT / 'mcp_server'), 'PYTHONIOENCODING': 'utf-8'})
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            if not calls:
                print([t.name for t in (await s.list_tools()).tools]); return
            for name, args in calls:
                res = await s.call_tool(name, args)
                text = '\n'.join(getattr(c, 'text', '') for c in res.content)
                print(f'== {name} {json.dumps(args, ensure_ascii=False)} error={res.is_error}\n{text}\n')

asyncio.run(main())
