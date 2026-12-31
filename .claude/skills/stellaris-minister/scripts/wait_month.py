"""Unpause, wait until the game month changes (or N months), then pause.
Usage: python wait_month.py [months=1]   or   python wait_month.py 10d   (N days, for close combat)"""
import asyncio, json, sys, time
import sys as _sys_utf8; _sys_utf8.stdout.reconfigure(encoding='utf-8', errors='replace')  # cp1252 控制台遇到中文会崩（大臣 2210 报）
import os; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from econsum import ROOT
from tick_lib import war_lines, war_state, war_state_changes
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

USAGE = """Usage: python wait_month.py [N | Nd] [--allow-idle]

UNPAUSES the game, lets it run, then PAUSES it again and prints 'paused <start date> -> <end date>'.

  (no argument)  wait for the game month to change once (same as 1)
  N              wait N game months, e.g. 3
  Nd             wait N game days, e.g. 10d (close combat); N must be at least 1
  --allow-idle   start although a research slot is idle (it is reported, and only slots that fall idle later stop it)
  -h, --help     print this text and exit without connecting to the game

Gives up after 600 s of real time. Stops early when the game pauses itself (its own pause flag, read a few seconds
after the date stops moving; usually an event popup: check list_popups). A date probe that comes back empty is not
a frozen date: while the game reports running the wait goes on, and only after 90 s without progress does it stop
with 'STALLED' (date read but frozen) or 'NO DATE' (nothing readable). It always ends paused.
Also stops early when the war / occupation state changes against the start (minister gap 2442.12): a war starts or
ends, one of our systems or colonies is taken or freed, or foreign armies land on one of our planets. That is read
(war_status, one state dump) at the start and at each game-month change. The end line is followed by the WAR /
OCCUPIED lines (none at peace with nothing held).
Research slots (minister gap 2509.12, physics idle two months): a slot with nothing queued while it has options that
are not dangerous is idle. Idle at the start -> nothing is waited for ('NOT STARTED', the game stays paused) unless
--allow-idle; a slot falling idle during the wait stops it at the next game-month change ('research slot idle').
A game found RUNNING at the start (someone unpaused it by hand) is paused at once and nothing is waited for
('WAS RUNNING at <date>'): time went by unseen, read the tick first.
Monthly market orders (minister gap 2397.10): each month's skipped orders are counted at every month change (the same
state dump) and printed at the end as 'MONTHLY ORDERS SKIPPED'; they never stop the wait.
A bad argument exits with status 2 without touching the game."""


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
    global DAYS, MONTHS, ALLOW_IDLE
    if any(a in ('-h', '--help') for a in argv):
        print(USAGE)
        sys.exit(0)
    ALLOW_IDLE = '--allow-idle' in argv
    argv = [a for a in argv if a != '--allow-idle']
    try:
        DAYS, MONTHS = parse_args(argv)
    except ValueError as e:
        print('wait_month.py: error: %s\n%s' % (e, USAGE), file=sys.stderr)
        sys.exit(2)
    asyncio.run(main())


DAYS, MONTHS, ALLOW_IDLE = None, 1, False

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

STOP_NOTES = {
    'paused': '(STOPPED: the game paused itself, usually an event popup - check list_popups, then list_diplo_windows)',
    'frozen': '(STALLED: the date was read but did not move for %d s although the game reports running)',
    'no_date': '(NO DATE: no date could be read for %d s; the game may have advanced - read the date before acting)',
    'war_change': '(STOPPED: war / occupation changed - %s)',
    'research_idle': '(STOPPED: research slot idle - %s; pick one with get_research / set_research)',
}


def idle_research_areas(research):
    """get_research's result -> ['physics (5 options)', ...]: areas with nothing queued (current[area] empty) that still
    have an option that is not dangerous. Pure. A slot whose only options are dangerous techs is left idle on purpose."""
    out = []
    if not isinstance(research, dict) or not isinstance(research.get('current'), dict):
        return out
    opts = research.get('options') if isinstance(research.get('options'), dict) else {}
    for area, rows in research['current'].items():
        if rows:
            continue
        ok = [o for o in (opts.get(area) or []) if not (isinstance(o, dict) and o.get('dangerous'))]
        if ok:
            out.append('%s (%d option%s)' % (area, len(ok), '' if len(ok) == 1 else 's'))
    return out


def new_idle(before, now):
    """Entries of idle_research_areas now whose area was not idle in before (same pure format)."""
    was = {x.split(' ', 1)[0] for x in before}
    return [x for x in now if x.split(' ', 1)[0] not in was]


class StallWatch:
    """Decides when a wait should give up. Pure: fed the probe results and the game's pause flag, no game access.
    Only a date that was actually read back counts as frozen; a probe without a date says nothing about the game."""

    def __init__(self, date, now):
        self.last, self.changed_at, self.read_at = date, now, now

    def observe(self, date, now):
        if not date:
            return
        if date != self.last:
            self.last, self.changed_at = date, now
        self.read_at = now

    @property
    def frozen_s(self):
        """Seconds the date is known to have stood still (between the last change and the last successful read)."""
        return self.read_at - self.changed_at

    def verdict(self, now, paused):
        """None = keep waiting, else a STOP_NOTES key. paused = the game's own flag (None when it cannot be read)."""
        if paused is True:                      # nothing will move again; 3 s so a flag caught mid-tick is not trusted
            return 'paused' if now - self.changed_at >= 3 else None
        unread_s = now - self.read_at
        if paused is None:                      # core without the flag: the old date-only rule, but only on real reads
            return 'frozen' if self.frozen_s > 15 else ('no_date' if unread_s > 90 else None)
        if self.frozen_s > 90:
            return 'frozen'
        return 'no_date' if unread_s > 90 else None


async def _json_tool(s, name, args):
    r = await s.call_tool(name, args)
    t = '\n'.join(getattr(c, 'text', '') for c in r.content)
    try:
        j = json.loads(t)
        return j if isinstance(j, dict) else {}
    except Exception:
        return {}


async def research_status(s):
    """get_research's result, {} when it cannot be read. Called right after war_status, so it reuses that fresh dump."""
    j = await _json_tool(s, 'get_research', {'max_age_s': 60})
    return j if isinstance(j.get('current'), dict) else {}


async def war_status(s):
    """The war_status action's result (fresh dump), {} when it cannot be read."""
    j = await _json_tool(s, 'run_action', {'name': 'war_status', 'params': {'max_age_s': 0}})
    if 'wars' not in j and isinstance(j.get('result'), dict):
        j = j['result']
    return j if 'wars' in j else {}


async def trade_skips(s):
    """This month's skipped orders from list_monthly_trades, or None when unread. Called right after war_status: same dump.
    The save keeps two months only, so a skip in the middle of a longer wait is gone unless each month is read."""
    j = await _json_tool(s, 'run_action', {'name': 'list_monthly_trades', 'params': {'max_age_s': 60}})
    if 'unfilled' not in j and isinstance(j.get('result'), dict):
        j = j['result']
    if not isinstance(j.get('unfilled'), list):
        return None
    return [f"{'sell' if (u.get('ordered') or 0) < 0 else 'buy'} {abs(u.get('ordered') or 0):g} {u.get('resource')}"
            for u in j['unfilled']]


def skip_line(seen, months):
    """seen: {'Y.MM': [order, ...] or None (not read)}; months = how many began during the wait -> the line, '' without a skip."""
    read = {m: v for m, v in seen.items() if v is not None}
    orders = sorted({o for v in read.values() for o in v})
    if not orders:
        return ''
    return 'MONTHLY ORDERS SKIPPED (%d of %d months read): ' % (len(read), max(months, len(read))) + '; '.join(
        '%s in %d (%s)' % (o, len(ms), ', '.join(ms)) for o in orders for ms in [[m for m, v in read.items() if o in v]])


def month_of(d):
    y, m = str(d).split('.')[:2]
    return int(y) * 12 + int(m)


async def console(s, line):
    return await _json_tool(s, 'exec_console', {'lines': [line]})


async def game_status(s):
    """(paused, open_popups, windows) from the game: its own pause flag (True / False / None when unreadable), how many
    event popups are open and the open incoming diplomacy windows (both None when unknown). Reads: ~1 ms on the main
    thread."""
    j = await _json_tool(s, 'run_action', {'name': 'lifecycle_status'})
    if 'paused' not in j and isinstance(j.get('result'), dict):
        j = j['result']
    v, n, w = j.get('paused'), j.get('open_popups'), j.get('open_diplo_windows')
    return ((v if isinstance(v, bool) else None), (n if isinstance(n, int) and not isinstance(n, bool) else None),
            (w if isinstance(w, list) else None))


async def paused_flag(s):
    return (await game_status(s))[0]


def popup_note(n):
    """Popups that do not pause the game do not stop a wait: the end line still has to name them."""
    if not n:
        return ''
    return '(%d popup%s open - check list_popups)' % (n, '' if n == 1 else 's')


def window_note(windows):
    """Open incoming diplomacy windows (a proposal, or a notice with only Ok). list_popups does not show these."""
    if not windows:
        return ''
    one = ['%s from %s%s' % (w.get('action'), w.get('from_name') or w.get('from'),
                             ', waits for an answer' if w.get('pending_answer') else '') for w in windows]
    return '(diplomacy window open: %s - check list_diplo_windows)' % '; '.join(one)


def end_line(start, end, note, popups, windows=None):
    return ' '.join(x for x in ('paused', str(start), '->', str(end), note, popup_note(popups), window_note(windows)) if x)


async def pause_if_running(s):
    """A wait must start from a paused game. Found running (a manual unpause; minister 2217.06: 20 months went by
    unseen while the minister thought no waiter ran) -> pause it now and return the alert line, else None. An
    unreadable flag (None) is left alone: the unpause below pauses again at the end anyway."""
    if await paused_flag(s) is not False:
        return None
    d = (await console(s, 'game_paused true')).get('game_date') or '?'
    return ('WAS RUNNING at %s: the game was unpaused before wait_month started (nothing of ours unpauses it). Paused '
            'it now; nothing was waited for. Read the tick before waiting again, time has passed unseen.' % d)


async def main():
    p = StdioServerParameters(command=str(ROOT / '.venv' / 'Scripts' / 'python.exe'), args=['-m', 'stellaris_mcp.server'],
                              cwd=str(ROOT / 'mcp_server'), env={'PYTHONPATH': str(ROOT / 'mcp_server'), 'PYTHONIOENCODING': 'utf-8'})
    async with stdio_client(p) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            alert = await pause_if_running(s)
            if alert:
                print(alert)
                return
            war0 = war_state(await war_status(s))   # read before the unpause: a paused game reuses its fresh dump
            idle0 = idle_research_areas(await research_status(s))
            if idle0 and not ALLOW_IDLE:
                d = (await console(s, 'effect log = "mcp_month_probe"')).get('game_date') or '?'
                print('NOT STARTED at %s (research slot idle - %s; pick one with get_research / set_research, or pass '
                      '--allow-idle). The game was not unpaused.' % (d, '; '.join(idle0)))
                return
            start = (await console(s, 'game_paused false')).get('game_date')
            for _ in range(5):                  # the unpause reply can lack the date (game.log not flushed yet)
                if start:
                    break
                await asyncio.sleep(0.5)
                start = (await console(s, 'effect log = "mcp_month_probe"')).get('game_date')
            if not start:
                end = (await console(s, 'game_paused true')).get('game_date')
                print('paused ? ->', end, '(NO DATE: the start date could not be read, nothing was waited for)')
                return
            target = ym(start) + (DAYS or MONTHS)
            checked_month, war_diff, skips = month_of(start), [], {}
            t0 = time.time()
            watch, why = StallWatch(start, t0), None
            prev = cur = None
            while time.time() - t0 < 600:
                await asyncio.sleep(nap(prev, cur, target))
                d = (await console(s, 'effect log = "mcp_month_probe"')).get('game_date')
                now = time.time()
                moved = bool(d) and d != watch.last
                watch.observe(d, now)
                if d:
                    prev, cur = cur, (now, dn(d))
                if d and ym(d) >= target:
                    break
                if d and month_of(d) != checked_month:
                    checked_month = month_of(d)
                    war_diff = war_state_changes(war0, war_state(await war_status(s)))
                    skips[d.rsplit('.', 1)[0]] = await trade_skips(s)
                    if war_diff:
                        why = 'war_change'
                        break
                    idle_now = new_idle(idle0, idle_research_areas(await research_status(s)))
                    if idle_now:
                        why = 'research_idle'
                        break
                if not moved:
                    why = watch.verdict(now, await paused_flag(s))
                    if why:
                        break
            else:
                why = 'timeout'
            end = (await console(s, 'game_paused true')).get('game_date')
            ws = await war_status(s)
            last = end or watch.last
            if last and month_of(last) != month_of(start) and skips.get(last.rsplit('.', 1)[0]) is None:
                skips[last.rsplit('.', 1)[0]] = await trade_skips(s)
            if why != 'war_change':        # a change in the last month, or under another stop
                war_diff = war_state_changes(war0, war_state(ws))
            note = ''
            if why == 'timeout':
                note = '(TIMEOUT: 600 s of real time without reaching the target date)'
            elif why == 'war_change':
                note = STOP_NOTES[why] % '; '.join(war_diff)
            elif why == 'research_idle':
                note = STOP_NOTES[why] % '; '.join(idle_now)
            elif why:
                note = STOP_NOTES[why]
                if '%d' in note:
                    note %= int(time.time() - (watch.changed_at if why == 'frozen' else watch.read_at))
            _, popups, windows = await game_status(s)
            print(end_line(start, end or watch.last, note, popups, windows))
            if war_diff and why != 'war_change':
                print('WAR CHANGE ' + '; '.join(war_diff))
            for line in war_lines(ws):
                print(line)
            skipped = skip_line(skips, month_of(last) - month_of(start)) if last else ''
            if skipped:
                print(skipped)
            if idle0:
                print('RESEARCH IDLE at the start (--allow-idle): ' + '; '.join(idle0))

if __name__ == '__main__':
    cli(sys.argv[1:])
