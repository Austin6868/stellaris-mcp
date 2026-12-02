"""Print ranked research options for one area: python research_opts.py society"""
import asyncio, sys
sys.stdout.reconfigure(encoding='utf-8', errors='replace')
from econsum import call, ROOT
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
async def m(area):
    p = StdioServerParameters(command=str(ROOT/'.venv'/'Scripts'/'python.exe'), args=['-m','stellaris_mcp.server'], cwd=str(ROOT/'mcp_server'), env={'PYTHONPATH':str(ROOT/'mcp_server'),'PYTHONIOENCODING':'utf-8'})
    async with stdio_client(p) as (r,w):
        async with ClientSession(r,w) as s:
            await s.initialize()
            a = await call(s,'run_action',{'name':'research_advice','params':{}})
            ar = a['areas'][area]
            print('researching:', ar.get('researching'))
            for o in ar['options_ranked']:
                print(o['tech'], o['kind'], 'tier', o['tier'], 'cost', o['cost'], 'stored', o.get('stored_progress'), dict(list((o.get('unlock_refs') or {}).items())[:3]), (o.get('leads_to_economy') or [])[:3], o.get('modifier'))
asyncio.run(m(sys.argv[1]))
