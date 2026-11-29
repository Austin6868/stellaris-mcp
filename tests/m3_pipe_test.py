"""M3 验收：外部 Python 经命名管道发 cash 1000 能生效；游戏运行（非暂停）时连续发 100 条不崩。

前提：游戏开着一局非铁人局（M3 版 version.dll 已装）。会改动这局的资源。
运行：.venv\\Scripts\\python tests\\m3_pipe_test.py
"""

import os as _os
if _os.environ.get('STELLARIS_TEST_GAME') != '1':
    raise SystemExit('这个测试会改动当前游戏（加资源等）。确认开着的是测试局后，设 STELLARIS_TEST_GAME=1 再运行。')

import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'mcp_server'))
from stellaris_mcp.pipe import PipeClient  # noqa: E402


def stockpile(c: PipeClient, res: str) -> float | None:
    """用 trigger 的 tooltip 读库存（控制台输出现在能直接拿到）。"""
    out = c.exec_console(f'trigger resource_stockpile_compare = {{ resource = {res} value > -1 }}')['output']
    m = re.search(r'\(([\d.,]+[KM]?)\)', out)
    return out if not m else m.group(1)


def main() -> int:
    c = PipeClient()
    print('ping:', c.ping())

    print('energy before:', stockpile(c, 'energy'))
    r = c.exec_console('cash 1000')
    print('cash 1000 ->', r)
    print('energy after :', stockpile(c, 'energy'))

    print('\nunpause, 100 x effect add_resource = { minerals = 1 } ...')
    print(c.exec_console('game_paused false')['output'])
    m0 = stockpile(c, 'minerals')
    t = time.time()
    fails, tids, slow = 0, set(), []
    for i in range(100):
        r = c.exec_console('effect add_resource = { minerals = 1 }')
        if not r['ok']:
            fails += 1
            print('  FAIL', i, r)
        tids.add(r['tid'])
        slow.append(r['ms'])
    dt = time.time() - t
    print(c.exec_console('game_paused true')['output'])
    m1 = stockpile(c, 'minerals')
    slow.sort()
    print(f'100 calls in {dt:.1f}s, fails={fails}, tids={tids}, ms p50={slow[50]:.1f} p99={slow[98]:.1f} max={slow[-1]:.1f}')
    print('minerals before/after (game ran meanwhile, so monthly income may also apply):', m0, m1)
    print('ping after:', c.ping())
    return 0 if fails == 0 else 1


if __name__ == '__main__':
    raise SystemExit(main())
