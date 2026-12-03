import asyncio, sys
sys.path.insert(0, __import__("os").path.dirname(__file__))
from econsum import call, ROOT
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
sys.stdout.reconfigure(encoding='utf-8', errors='replace')  # cp1252 console crashes on Chinese
# usage: joblim.py job_type jobs planet...
async def m(job, n, planets):
    p = StdioServerParameters(command=str(ROOT/'.venv'/'Scripts'/'python.exe'), args=['-m','stellaris_mcp.server'], cwd=str(ROOT/'mcp_server'), env={'PYTHONPATH':str(ROOT/'mcp_server'),'PYTHONIOENCODING':'utf-8'})
    async with stdio_client(p) as (r,w):
        async with ClientSession(r,w) as s:
            await s.initialize()
            for pl in planets:
                o = await call(s,'run_action',{'name':'set_job_limit','params':{'planet_id':int(pl),'job':job,'jobs':float(n)}})
                print(pl, o.get('ok'), (o.get('output') or o.get('error') or '')[:150], o.get('confirmed'))
asyncio.run(m(sys.argv[1], sys.argv[2], sys.argv[3:]))
