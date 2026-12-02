"""List empty zone slots (and what the game would accept there) on each planet: python empty_slots.py planet..."""
import asyncio, sys
sys.stdout.reconfigure(encoding='utf-8', errors='replace')
from econsum import call, ROOT
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
async def m(planets):
    p = StdioServerParameters(command=str(ROOT/'.venv'/'Scripts'/'python.exe'), args=['-m','stellaris_mcp.server'], cwd=str(ROOT/'mcp_server'), env={'PYTHONPATH':str(ROOT/'mcp_server'),'PYTHONIOENCODING':'utf-8'})
    async with stdio_client(p) as (r,w):
        async with ClientSession(r,w) as s:
            await s.initialize()
            for pl in planets:
                zs = await call(s,'run_action',{'name':'list_zone_slots','params':{'planet_id':int(pl)}})
                for d in zs.get('districts', []):
                    for sl in d['slots']:
                        if sl.get('zone_type') is None:
                            print(pl, d['district_id'], d['district_type'], sl['slot_id'], sl['slot_type'], [c['zone'] for c in (sl.get('can_build') or [])])
asyncio.run(m(sys.argv[1:]))
