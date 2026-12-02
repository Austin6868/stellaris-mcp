"""Apply building upgrades the game accepts, filtered by target type: python upgrade_all.py --to building_capital,building_research_lab_2 planet..."""
import asyncio, sys
sys.stdout.reconfigure(encoding='utf-8', errors='replace')
from econsum import call, ROOT
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
async def m(targets, planets):
    p = StdioServerParameters(command=str(ROOT/'.venv'/'Scripts'/'python.exe'), args=['-m','stellaris_mcp.server'], cwd=str(ROOT/'mcp_server'), env={'PYTHONPATH':str(ROOT/'mcp_server'),'PYTHONIOENCODING':'utf-8'})
    async with stdio_client(p) as (r,w):
        async with ClientSession(r,w) as s:
            await s.initialize()
            for pl in planets:
                ups = await call(s,'run_action',{'name':'list_building_upgrades','params':{'planet_id':int(pl)}})
                for u in ups.get('upgrades', []):
                    if u.get('ok') and u['to'] in targets:
                        res = await call(s,'run_action',{'name':'upgrade_building','params':{'planet_id':int(pl),'building_id':int(u['building_id']),'to':u['to']}})
                        print(pl, u['planet'], u['from'], '->', u['to'], res.get('ok'), (res.get('output') or res.get('error') or '')[:120], 'confirmed', res.get('confirmed'))
args = sys.argv[1:]
assert args[0] == '--to'
asyncio.run(m(set(args[1].split(',')), args[2:]))
