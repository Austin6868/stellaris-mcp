"""Queue many buildings: python batch_build.py planet:zone:type ..."""
import asyncio, sys, json
sys.stdout.reconfigure(encoding='utf-8', errors='replace')
from econsum import call, ROOT
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
async def m(items):
    p = StdioServerParameters(command=str(ROOT/'.venv'/'Scripts'/'python.exe'), args=['-m','stellaris_mcp.server'], cwd=str(ROOT/'mcp_server'), env={'PYTHONPATH':str(ROOT/'mcp_server'),'PYTHONIOENCODING':'utf-8'})
    async with stdio_client(p) as (r,w):
        async with ClientSession(r,w) as s:
            await s.initialize()
            for it in items:
                pl, z, t = it.split(':')
                res = await call(s,'run_action',{'name':'build','params':{'kind':'building','planet_id':int(pl),'zone_id':int(z),'type':t}})
                print(it, res.get('ok'), (res.get('output') or res.get('error') or '')[:150], 'confirmed', res.get('confirmed'))
asyncio.run(m(sys.argv[1:]))
