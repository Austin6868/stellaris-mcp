"""One resource's monthly budget by category (from the gamestate snapshot): this month next to last month.

usage: budget.py energy   (or minerals, consumer_goods, alloys, food, ...)

`this month` is the month the tick's "own" figure and get_empire_summary's monthly_balance use; `last month` is the one
before it. The monthly market orders are in neither. (Minister 2282.01: this script printed only last month, unlabelled,
so consumer goods read -48 here and -30 in the tick after the artisans had grown.)
"""
import asyncio, json, sys
import sys as _sys_utf8; _sys_utf8.stdout.reconfigure(encoding='utf-8', errors='replace')  # cp1252 控制台遇到中文会崩（大臣 2210 报）
from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
ROOT = Path(__file__).resolve().parents[4]
MONTHS = (('current_month', 'this month'), ('last_month', 'last month'))
SIDES = (('income', 1), ('expenses', -1))


def _txt(res):
    return '\n'.join(getattr(c, 'text', '') for c in res.content)


def report(resource: str, date, budget: dict) -> list[str]:
    """budget = {'current_month': {'income': {category: amount}, 'expenses': {...}}, 'last_month': {...}}."""
    def net(m):
        return round(sum(sign * v for side, sign in SIDES for v in budget[m][side].values()), 1)
    now, before = budget['current_month'], budget['last_month']
    out = [f'{resource} at {date}, market orders not included:']
    for side, _ in SIDES:
        rows = sorted(now[side].items(), key=lambda x: -abs(x[1]))
        out.append(f"{side} this month: " + (', '.join(f'{k} {round(v, 1)}' for k, v in rows) or 'none'))
    out.append(f"net this month {net('current_month'):+} (same month as the tick's own figure), last month {net('last_month'):+}")
    moved = []
    for side, sign in SIDES:
        for k in sorted(set(now[side]) | set(before[side])):
            a, b = before[side].get(k, 0.0), now[side].get(k, 0.0)
            if abs(b - a) >= 0.5:
                moved.append((sign * (b - a), f'{k} {round(sign * (b - a), 1):+} ({side} {round(a, 1)} -> {round(b, 1)})'))
    moved.sort(key=lambda x: -abs(x[0]))
    out.append('changed since last month: ' + (', '.join(t for _, t in moved) or 'nothing by 0.5 or more'))
    return out


async def main(resource):
    p = StdioServerParameters(command=str(ROOT / '.venv' / 'Scripts' / 'python.exe'), args=['-m', 'stellaris_mcp.server'],
                              cwd=str(ROOT / 'mcp_server'), env={'PYTHONPATH': str(ROOT / 'mcp_server'), 'PYTHONIOENCODING': 'utf-8'})
    async with stdio_client(p) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()

            async def read(path):
                text = _txt(await s.call_tool('query_gamestate', {'path': path, 'max_age_s': 600}))
                try:
                    return json.loads(text)
                except ValueError:
                    raise SystemExit(f'budget.py: cannot read {path}: {text[:300]}') from None

            summary = json.loads(_txt(await s.call_tool('get_empire_summary', {'max_age_s': 600})))
            date, budget = summary.get('result', summary).get('snapshot_date'), {}
            for month, _ in MONTHS:
                budget[month] = {}
                for side, _ in SIDES:
                    top = await read(f'country.0.budget.{month}.{side}')
                    rows = budget[month][side] = {}
                    for k in top.get('keys', top):
                        d = await read(f'country.0.budget.{month}.{side}.{k}')
                        d = d.get('keys', d) if isinstance(d, dict) else d
                        if isinstance(d, dict) and resource in d:
                            rows[k] = float(d[resource])
            print('\n'.join(report(resource, date or 'the last snapshot', budget)))

if __name__ == '__main__':
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else 'energy'))
