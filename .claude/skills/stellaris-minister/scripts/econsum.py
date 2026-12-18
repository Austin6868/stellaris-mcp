"""Peacetime summary: stockpiles, idle research, traditions, idle civilian ships, warnings, popups, proposals, naval cap.

Thin wrapper over tick_lib (the collection and the lines live there; `call` and `ROOT` stay importable from here)."""
import asyncio
import sys as _sys_utf8; _sys_utf8.stdout.reconfigure(encoding='utf-8', errors='replace')  # cp1252 console crashes on Chinese (minister 2210)

import tick_lib
from tick_lib import ROOT, call  # noqa: F401 - other scripts do `from econsum import call, ROOT`
from mcp import ClientSession
from mcp.client.stdio import stdio_client


async def main():
    async with stdio_client(tick_lib.server_params()) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            data = await tick_lib.collect(s, ['economy', 'science', 'fleet', 'events', 'diplomacy'])
    lines = []
    for d in ('economy', 'science', 'fleet', 'events'):
        lines += tick_lib.render_domain(data, d)
    # of the diplomacy domain this summary only ever showed the proposals
    lines += [x for x in tick_lib.render_domain(data, 'diplomacy') if x.startswith('PROPOSALS')]
    print('\n'.join(lines))

if __name__ == "__main__":
    asyncio.run(main())
