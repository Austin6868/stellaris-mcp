"""Build a zone (default zone_research) in the first free slot_city_01 of each planet: python zone_research.py [--zone Z] planet..."""
import asyncio, sys
sys.stdout.reconfigure(encoding='utf-8', errors='replace')
from econsum import call, ROOT
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
async def m(zone, planets):
    p = StdioServerParameters(command=str(ROOT/'.venv'/'Scripts'/'python.exe'), args=['-m','stellaris_mcp.server'], cwd=str(ROOT/'mcp_server'), env={'PYTHONPATH':str(ROOT/'mcp_server'),'PYTHONIOENCODING':'utf-8'})
    async with stdio_client(p) as (r,w):
        async with ClientSession(r,w) as s:
            await s.initialize()
            for pl in planets:
                zs = await call(s,'run_action',{'name':'list_zone_slots','params':{'planet_id':int(pl)}})
                target = None
                for d in zs.get('districts', []):
                    for sl in d['slots']:
                        if sl.get('zone_type') is None and any(c['zone'] == zone for c in (sl.get('can_build') or [])):
                            target = (d['district_id'], sl['slot_id']); break
                    if target: break
                if not target:
                    print(pl, 'no free slot for', zone); continue
                res = await call(s,'run_action',{'name':'build_zone','params':{'planet_id':int(pl),'district_id':int(target[0]),'slot_id':int(target[1]),'zone':zone}})
                print(pl, target, res.get('ok'), (res.get('output') or res.get('error') or '')[:150], 'confirmed', res.get('confirmed'))
args = sys.argv[1:]
zone = 'zone_research'
if args and args[0] == '--zone': zone = args[1]; args = args[2:]
asyncio.run(m(zone, args))
