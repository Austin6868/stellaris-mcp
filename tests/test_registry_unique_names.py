"""actions_registry.py 里顶层函数 / 常量不能重名：后定义的会悄悄覆盖前一个，按名字调用的旧代码就坏了
（2026-12-01：system_survey 新加的 _founder_species(s) 覆盖了陆军用的 _founder_species(ctx)，陆军工具全挂）。"""
import re
from collections import Counter
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / 'mcp_server' / 'stellaris_mcp' / 'actions_registry.py'


def test_no_duplicate_top_level_names():
    text = SRC.read_text(encoding='utf-8')
    names = re.findall(r'^def ([A-Za-z_][A-Za-z0-9_]*)\(', text, re.M) + re.findall(r'^([A-Z_][A-Z0-9_]*)\s*[:=]', text, re.M)
    dups = [n for n, c in Counter(names).items() if c > 1]
    assert not dups, f'duplicate top-level names in actions_registry.py: {dups}'


if __name__ == '__main__':
    test_no_duplicate_top_level_names()
    print('OK: no duplicate top-level names')
