"""Unpause, wait until the game month changes (or N months), then pause.
Usage: python wait_month.py [months=1]   or   python wait_month.py 10d   (N days, for close combat)"""
import asyncio, json, sys, time
import sys as _sys_utf8; _sys_utf8.stdout.reconfigure(encoding='utf-8', errors='replace')  # cp1252 控制台遇到中文会崩（大臣 2210 报）
import os; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from econsum import ROOT
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

USAGE = """Usage: python wait_month.py [N | Nd]

UNPAUSES the game, lets it run, then PAUSES it again and prints 'paused <start date> -> <end date>'.

  (no argument)  wait for the game month to change once (same as 1)
  N              wait N game months, e.g. 3
  Nd             wait N game days, e.g. 10d (close combat); N must be at least 1
  -h, --help     print this text and exit without connecting to the game

Gives up after 600 s of real time, and stops early (still pausing) when the date stays frozen for 15 s,
usually an event popup: check list_popups. A bad argument exits with status 2 without touching the game."""


def parse_args(argv):
    """argv without the program name -> (DAYS or None, MONTHS). Pure: no game access. Raises ValueError on a bad argument."""
    if len(argv) > 1:
        raise ValueError('expected at most one argument, got %d' % len(argv))
    arg = argv[0] if argv else '1'
    try:
        if arg.endswith('d'):
            days = int(arg[:-1])
            if days < 1:
                raise ValueError
            return days, 0
        return None, int(arg)
    except ValueError:
        raise ValueError('cannot parse %r as N months or Nd days' % arg) from None


def cli(argv):
    """Entry point: sets the DAYS / MONTHS globals the helpers read, then runs the wait. --help / bad argument exit first."""
    global DAYS, MONTHS
    if any(a in ('-h', '--help') for a in argv):
        print(USAGE)
        sys.exit(0)
    try:
        DAYS, MONTHS = parse_args(argv)
    except ValueError as e:
        print('wait_month.py: error: %s\n%s' % (e, USAGE), file=sys.stderr)
        sys.exit(2)
    asyncio.run(main())


DAYS, MONTHS = None, 1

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

if __name__ == '__main__':
    cli(sys.argv[1:])
