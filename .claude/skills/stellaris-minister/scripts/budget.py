"""Last month's budget for one resource, by category (from the gamestate snapshot).

usage: budget.py energy   (or minerals, consumer_goods, alloys, food, ...)
"""
import asyncio, json, sys
import sys as _sys_utf8; _sys_utf8.stdout.reconfigure(encoding='utf-8', errors='replace')  # cp1252 控制台遇到中文会崩（大臣 2210 报）
from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
ROOT = Path(__file__).resolve().parents[4]


def _txt(res):
    return '\n'.join(getattr(c, 'text', '') for c in res.content)


async def main(resource):
    p = StdioServerParameters(command=str(ROOT / '.venv' / 'Scripts' / 'python.exe'), args=['-m', 'stellaris_mcp.server'],
                              cwd=str(ROOT / 'mcp_server'), env={'PYTHONPATH': str(ROOT / 'mcp_server'), 'PYTHONIOENCODING': 'utf-8'})
    async with stdio_client(p) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            total = 0.0
            for side, sign in (('income', 1), ('expenses', -1)):
                top = json.loads(_txt(await s.call_tool('query_gamestate', {'path': f'country.0.budget.last_month.{side}', 'max_age_s': 600})))
                cats = top.get('keys', top)
                rows = []
                for k in cats:
                    d = json.loads(_txt(await s.call_tool('query_gamestate', {'path': f'country.0.budget.last_month.{side}.{k}', 'max_age_s': 600})))
                    d = d.get('keys', d)
                    if isinstance(d, dict) and resource in d:
                        v = round(float(d[resource]), 1)
                        rows.append((k, v))
                        total += sign * v
                rows.sort(key=lambda x: -abs(x[1]))
                print(f'{side}:', ', '.join(f'{k} {v}' for k, v in rows))
            print(f'net {round(total, 1)}')

if __name__ == '__main__':
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else 'energy'))
