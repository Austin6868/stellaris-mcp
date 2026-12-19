"""Usage: python mcpcall.py [-c] <tool> [json_args] [<tool> [json_args] ...]
Starts a real stdio MCP client against the stellaris server, calls the tools in order, prints the text results.
-c = compact: one line per top-level key / list row (about a third shorter, still one fact per line for grep), no server log lines."""
import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[4]  # repo root


def parse(argv):
    """-> ([(tool, args), ...], compact)"""
    short = '-c' in argv
    argv = [a for a in argv if a != '-c']
    calls, i = [], 0
    while i < len(argv):
        name, args = argv[i], {}
        if i + 1 < len(argv) and argv[i + 1].lstrip().startswith('{'):
            args = json.loads(argv[i + 1])
            i += 1
        calls.append((name, args))
        i += 1
    return calls, short


def compact(text):
    """The same JSON with one top-level key per line, and one row per line inside lists / tables. Other text is returned as is."""
    try:
        data = json.loads(text)
    except ValueError:
        return text
    if not isinstance(data, dict):
        return text

    def one(v):
        return json.dumps(v, ensure_ascii=False, separators=(',', ':'))

    def block(v):
        if isinstance(v, list) and any(isinstance(r, (dict, list)) for r in v):
            return '[\n' + ',\n'.join(one(r) for r in v) + '\n]'
        if isinstance(v, dict) and v and all(isinstance(r, (dict, list)) for r in v.values()):
            return '{\n' + ',\n'.join(f'{one(k)}:{one(r)}' for k, r in v.items()) + '\n}'
        return one(v)
    return '{' + ',\n'.join(f'{one(k)}:{block(v)}' for k, v in data.items()) + '}'


async def main():
    calls, short = parse(sys.argv[1:])
    params = StdioServerParameters(
        command=str(ROOT / '.venv' / 'Scripts' / 'python.exe'), args=['-m', 'stellaris_mcp.server'],
        cwd=str(ROOT / 'mcp_server'), env={'PYTHONPATH': str(ROOT / 'mcp_server'), 'PYTHONIOENCODING': 'utf-8'})
    with open(os.devnull, 'w', encoding='utf-8') as quiet:
        async with stdio_client(params, errlog=quiet if short else sys.stderr) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                if not calls:
                    print([t.name for t in (await s.list_tools()).tools])
                    return
                for name, args in calls:
                    res = await s.call_tool(name, args)
                    text = '\n'.join(getattr(c, 'text', '') for c in res.content)
                    print(f'== {name} {json.dumps(args, ensure_ascii=False)} error={res.is_error}\n{compact(text) if short else text}\n')


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')  # a cp1252 console crashes on Chinese text (minister, 2210)
    asyncio.run(main())
