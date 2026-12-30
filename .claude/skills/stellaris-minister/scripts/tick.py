"""Quarter tick with progressive disclosure.

  tick.py                      full tick (every domain, the old output)
  tick.py --brief              level 0: header, stocks, one line per alert, change count
  tick.py --domain a[,b]       only those domains (economy science constructors colonies fleet diplomacy events)
  tick.py --since last|DATE    only what changed since this reader last looked (or since a stored date)
  tick.py --reader NAME        whose "last seen" pointer to use (default main); sub-agents use their own
  tick.py --set-floor energy=1200 [--set-floor food=none]   stock floors for the alerts; --floors prints them
"""
import argparse
import asyncio
import sys as _sys_utf8; _sys_utf8.stdout.reconfigure(encoding='utf-8', errors='replace')  # cp1252 console crashes on Chinese (minister 2210)

import tick_lib as T

STATE = T.STATE_FILE


def _steward_line():
    try:
        import steward_report as SR
        return SR.summary_line(SR.load())
    except Exception:  # noqa: BLE001 - the hand-back is optional
        return None


async def _run(domains):
    from mcp import ClientSession
    from mcp.client.stdio import stdio_client
    async with stdio_client(T.server_params()) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            return await T.collect(s, domains)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--brief', action='store_true')
    ap.add_argument('--domain', help='comma separated: ' + ' '.join(T.DOMAINS))
    ap.add_argument('--since', metavar='last|YYYY.MM.DD')
    ap.add_argument('--reader', default='main')
    ap.add_argument('--set-floor', action='append', metavar='RES=N|none')
    ap.add_argument('--floors', action='store_true')
    args = ap.parse_args(argv)

    state, note = T.load_state(STATE)
    if note:
        print(note)
    if args.set_floor or args.floors:
        if args.set_floor:
            try:
                T.apply_floors(state, T.parse_floors(args.set_floor))
            except ValueError as e:
                ap.error(str(e))
            T.save_state(state, STATE)
        print('FLOORS', state['floors'] or 'none')
        return 0

    domains = None
    if args.domain:
        domains = [d.strip() for d in args.domain.split(',') if d.strip()]
        bad = [d for d in domains if d not in T.DOMAINS]
        if bad:
            ap.error(f'unknown domain {bad}; choices: {", ".join(T.DOMAINS)}')
    if domains is not None and (args.brief or args.since):
        ap.error('--domain cannot be combined with --brief / --since (they need every domain)')
    if args.brief or args.since:
        domains = None

    data = asyncio.run(_run(domains))
    floors = state['floors']
    full = domains is None
    fcts = T.facts(data)
    date = fcts.get('date')
    reader = args.reader

    if args.since:
        d0, old, why = T.baseline(state, reader, args.since)
        print(f"CHANGES {d0 or '?'} -> {date} (reader {reader})")
        if old is None:
            print(why)
        else:
            lines = T.diff_facts(old, fcts)
            print('\n'.join(lines) if lines else 'no changes')
        T.record_snapshot(state, date, fcts)
        if args.since == 'last':
            T.mark_seen(state, reader, date, fcts)
        T.save_state(state, STATE)
        return 0

    if args.brief:
        sl = _steward_line()
        d0, old, _ = T.baseline(state, reader, 'last')
        n = len(T.diff_facts(old, fcts)) if old is not None else 0
        print('\n'.join(T.render_brief(data, T.alerts(data, floors, sl, old), floors, n, d0, sl)))
    else:
        if domains:
            print(T.header_line(data))
        print('\n'.join(T.render_full(data, domains)))
    if full and date:
        T.record_snapshot(state, date, fcts)
        if T.baseline(state, reader, 'last')[1] is None:
            T.mark_seen(state, reader, date, fcts)  # first look of this reader: it starts from here
        T.save_state(state, STATE)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
