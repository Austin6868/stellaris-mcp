"""端到端测试：用真实 MCP 客户端（stdio）启动服务器，驱动正在运行的游戏。

前提：游戏开着一局非铁人局，控制台处于关闭状态。会改动这局的资源（+123 能量）。
运行：.venv\\Scripts\\python tests\\e2e_stdio.py
"""

import os as _os
if _os.environ.get('STELLARIS_TEST_GAME') != '1':
    raise SystemExit('这个测试会改动当前游戏（加资源等）。确认开着的是测试局后，设 STELLARIS_TEST_GAME=1 再运行。')

import asyncio
import json
import sys
import time
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]


def text_of(res) -> str:
    return '\n'.join(getattr(c, 'text', '') for c in res.content)


async def main() -> int:
    params = StdioServerParameters(
        command=sys.executable, args=['-m', 'stellaris_mcp.server'],
        cwd=str(ROOT / 'mcp_server'), env={'PYTHONPATH': str(ROOT / 'mcp_server')})
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            tools = [t.name for t in (await s.list_tools()).tools]
            print('tools:', tools)

            async def call(name, **args):
                t = time.time()
                res = await s.call_tool(name, args)
                out = text_of(res)
                print(f'\n== {name}({args}) [{time.time() - t:.1f}s] error={res.is_error}\n{out[:1200]}')
                return json.loads(out) if out.startswith(('{', '[')) else out

            before = await call('get_empire_summary', max_age_s=0)
            r1 = await call('exec_effect', script='add_resource = { energy = 123 }')
            r2 = await call('exec_effect', script='add_resource = { definitely_not_a_resource = 5 }')
            r3 = await call('eval_text', text='ruler of [Root.GetName]')
            after = await call('get_empire_summary', max_age_s=0)
            await call('list_fleets')
            await call('list_countries')
            research = await call('get_research')
            events = await call('get_events')
            diplo = await call('get_diplomacy')
            planets = (await call('list_planets'))['planets']
            planet = await call('get_planet', planet_id=planets[0]['planet_id'])
            fog_res = await s.call_tool('list_planets', {'country_id': '1'})
            fog_text = text_of(fog_res)
            print('\n== fog check list_planets(country_id=1):', fog_res.is_error, fog_text[:120])

            e0, e1 = before['stockpile']['energy'], after['stockpile']['energy']
            checks = {
                'player is country 0': before['country_id'] == '0' and after['country_id'] == '0',
                'effect ok': r1['ok'] is True,
                'energy +123': abs((e1 - e0) - 123) < 0.01,
                'bad effect reports errors': (r2['ok'] is False and len(r2['errors']) > 0),
                'eval_text returns name': any('United Nations of Earth' in l or 'of ' in l for l in r3['logs']),
                'research lists options for 3 areas': len(research['options']) == 3 and all(len(v) >= 1 for v in research['options'].values()),
                'events readable': isinstance(events.get('messages'), list),
                'diplomacy readable': isinstance(diplo.get('relations'), list),
                'planet detail has districts': len(planet.get('districts', [])) > 0,
                'fog blocks foreign planets': '"denied": true' in fog_text and '迷雾' in fog_text,
            }
            print('\nCHECKS:', json.dumps(checks, ensure_ascii=False))
            return 0 if all(checks.values()) else 1


if __name__ == '__main__':
    raise SystemExit(asyncio.run(main()))
