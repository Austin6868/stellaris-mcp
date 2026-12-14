"""Unpause, wait until the game month changes (or N months), then pause.
Usage: python wait_month.py [months=1]   or   python wait_month.py 10d   (N days, for close combat)"""
import asyncio, json, sys, time
import sys as _sys_utf8; _sys_utf8.stdout.reconfigure(encoding='utf-8', errors='replace')  # cp1252 控制台遇到中文会崩（大臣 2210 报）
import os; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from econsum import ROOT
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ARG = sys.argv[1] if len(sys.argv) > 1 else '1'
DAYS = int(ARG[:-1]) if ARG.endswith('d') else None
MONTHS = 0 if DAYS else int(ARG)

def ym(d):
    if DAYS:
        y, m, dd = (d.split('.') + ['1'])[:3]
        return int(y) * 360 + (int(m) - 1) * 30 + int(dd)
    y, m = d.split('.')[:2]
    return int(y) * 12 + int(m)

def dn(d):
    y, m, dd = (d.split('.') + ['1'])[:3]
    return int(y) * 360 + (int(m) - 1) * 30 + int(dd)

def nap(prev, cur, target):
    """Seconds until the next date probe. Each probe holds the game's main thread ~0.33 s, so probe once a second only
    for the last days before the target; further out, sleep for about half the time left (5 s at most, so a popup
    that froze the date is still noticed within the 15 s limit)."""
    if not prev or not cur or cur[1] <= prev[1]:
        return 1.0
    rate = (cur[1] - prev[1]) / max(cur[0] - prev[0], 0.05)      # game days per second
    left = (target if DAYS else (target - 1) * 30 + 1) - cur[1]
    return min(5.0, max(1.0, (left - 3) / rate * 0.5))

async def console(s, line):
    r = await s.call_tool('exec_console', {'lines': [line]})
    t = '\n'.join(getattr(c, 'text', '') for c in r.content)
    try:
        return json.loads(t)
    except Exception:
        return {}

async def main():
    p = StdioServerParameters(command=str(ROOT / '.venv' / 'Scripts' / 'python.exe'), args=['-m', 'stellaris_mcp.server'],
                              cwd=str(ROOT / 'mcp_server'), env={'PYTHONPATH': str(ROOT / 'mcp_server'), 'PYTHONIOENCODING': 'utf-8'})
    async with stdio_client(p) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            start = (await console(s, 'game_paused false')).get('game_date', '0.0.0')
            target = ym(start) + (DAYS or MONTHS)
            t0 = time.time()
            last, last_change, stalled = start, time.time(), False
            prev = cur = None
            while time.time() - t0 < 600:
                await asyncio.sleep(nap(prev, cur, target))
                d = (await console(s, 'effect log = "mcp_month_probe"')).get('game_date')
                if d:
                    prev, cur = cur, (time.time(), dn(d))
                if d and ym(d) >= target:
                    break
                if d and d != last:
                    last, last_change = d, time.time()
                elif time.time() - last_change > 15:
                    # Date frozen: an event popup (or something else) paused the game. Stop and report.
                    stalled = True
                    break
            end = (await console(s, 'game_paused true')).get('game_date')
            print('paused', start, '->', end, '(STALLED: date frozen 15 s, check list_popups)' if stalled else '')

asyncio.run(main())
