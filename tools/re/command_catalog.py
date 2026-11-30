"""列出 stellaris.exe 里全部"玩家命令"类（每个界面操作最终都会变成一个命令对象，经 PostCommand 入队，联机时同步）。

判据：命令类虚表共用同一组基类虚函数——槽 1 = sub_1d5f6d0、槽 2 = sub_1c2eb70（序列化相关；研究 / 传统 / 建造 / 殖民 / 市场等
已知命令全都如此，2026-11-29 v4.6.0）。对每个虚表收集：校验（槽 0x40）、执行（槽 0x48）、引用它的代码（构造处 / 界面处理函数）、
这些函数里的字符串和源码路径，用来判断命令是干什么的。

用法：python tools/re/command_catalog.py [exe] > docs/command_catalog.md
只读静态分析；RVA 仅对 v4.6.0 有效。
"""
from __future__ import annotations

import collections
import re
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pe_tools import PE  # noqa: E402

EXE = sys.argv[1] if len(sys.argv) > 1 else r'D:\SteamLibrary\steamapps\common\Stellaris\stellaris.exe'
SLOT1, SLOT2 = 0x1d5f6d0, 0x1c2eb70
POST = 0x68d690

pe = PE(EXE)
d = pe.data
rd = next(s for s in pe.sections if s.name == '.rdata')
IB = pe.image_base

# 已实现 / 已知的命令（本项目）
KNOWN = {
    0x2573238: '选研究（research）',
    0x251e0b0: '采纳传统（adopt_tradition）',
    0x251e168: '选飞升天赋（未实现）',
    0x259add0: '修前哨（build_outpost）',
    0x259a230: '舰队自动化（automate_fleet）',
    0x259aa38: '舰队移动（move_fleet）',
    0x259a8c8: '合并舰队（merge_fleets）',
    0x2571fb0: '启用法令（未实现）',
    0x2571e40: '取消法令（未实现）',
    0x25ab0c0: '升级恒星基地（未实现）',
    0x2587870: '跟随 / 攻击舰队（未实现）',
    0x258bc70: '选事件选项（answer_event）',
    0x25a2038: '加入建造队列：建筑 / 区划 / 舰船（build）',
    0x251e220: '扩张规划：殖民（colonize）',
    0x2644500: '市场买入（market buy）',
    0x25ab3a0: '市场卖出（market sell）',
    0x25aac70: '奴隶市场（未实现）',
}


def q(rva):
    return struct.unpack('<Q', pe.read(rva, 8))[0]


def code(rva):
    v = q(rva) - IB
    return v if pe.section_of(v) == '.text' else None


# 1) 找全部命令虚表
vtbls = []
blob = d[rd.raw:rd.raw + rd.rsize]
pat1 = struct.pack('<Q', IB + SLOT1)
i = blob.find(pat1)
while i >= 0:
    vt = pe.off2rva(rd.raw + i) - 8
    if code(vt + 16) == SLOT2 and code(vt) is not None:
        vtbls.append(vt)
    i = blob.find(pat1, i + 1)
vtbls = sorted(set(vtbls))

post_sites = set(pe.call_xrefs_to(POST))
src_re = re.compile(r'([a-z_0-9]+.cpp)', re.I)


def fn_info(fn):
    f = pe.function_of(fn)
    if not f:
        return None, [], set()
    strs, srcs = [], set()
    for ins in pe.disasm(f[0], f[1]):
        t = pe.describe_operand_targets(ins)
        if '"' in t:
            s = t.split(';', 1)[-1].strip().strip('"')
            m = src_re.search(s)
            if m:
                srcs.add(m.group(1))
            elif len(s) > 3 and not s.startswith('C:'):
                strs.append(s[:60])
    return f, strs, srcs


rows = []
for vt in vtbls:
    validate, execute = code(vt + 0x40), code(vt + 0x48)
    users = sorted({(pe.function_of(r) or (r,))[0] for r in pe.xrefs_to(vt)})
    posters = [u for u in users if any(u <= p < (pe.function_of(u) or (u, u))[1] for p in post_sites)]
    hints, srcs = [], set()
    for fn in [execute, validate] + users[:6]:
        if fn is None:
            continue
        _, strs, s = fn_info(fn)
        srcs |= s
        for x in strs:
            if x not in hints and not x.startswith(('Illegal call', 'Missing ')):
                hints.append(x)
    rows.append({'vtbl': vt, 'validate': validate, 'execute': execute, 'users': users, 'posters': posters,
                 'srcs': sorted(srcs), 'hints': hints[:8]})

CATS = [
    ('法令 / 政策 / 决议', r'edict|polic|decision|resolution|agenda'),
    ('外交 / 联邦 / 银河议会', r'diplo|federation|treaty|war|peace|claim|senate|galactic_community|envoy|subject|vassal|truce|alliance|pact'),
    ('舰队 / 舰船 / 军队', r'fleet|ship|army|armies|admiral|starbase|orbital|military|combat|design'),
    ('星球 / 人口 / 建造', r'planet|colony|pop_|district|building|zone|construction|terraform|sector|species|job'),
    ('领袖 / 科研 / 传统', r'leader|tech|research|tradition|ascension|council|agenda'),
    ('经济 / 市场 / 资源', r'market|resource|trade|economy|budget'),
    ('事件 / 遗迹 / 异常', r'event|archaeolog|anomaly|relic|situation'),
    ('联机 / 游戏控制', r'player|session|lobby|hotjoin|synch|chat|pause|speed|save'),
]


def category(r):
    text = ' '.join(r['hints'] + r['srcs']).lower()
    for name, pat in CATS:
        if re.search(pat, text):
            return name
    return '未分类（线索不足）'


# 2) 输出 markdown
by_src = collections.defaultdict(list)
for r in rows:
    by_src[category(r)].append(r)

print('# 群星玩家命令全表（自动生成，v4.6.0）')
print()
print(f'共 {len(rows)} 个命令类（虚表槽 1 = sub_{SLOT1:x}、槽 2 = sub_{SLOT2:x}）。'
      '每个界面操作最终都是其中一个。"已知"列是本项目已逆向 / 实现的。')
print('"线索"是执行 / 校验 / 构造函数里引用的字符串，用来判断用途；"投递处"= 同一函数里调了 PostCommand（多半是界面或 AI）。')
print()
print(f'已知：{sum(1 for r in rows if r["vtbl"] in KNOWN)} 个；带 PostCommand 投递处的：{sum(1 for r in rows if r["posters"])} 个。')
print()
for src in [c for c, _ in CATS] + ['未分类（线索不足）']:
    if src not in by_src:
        continue
    print(f'## {src}（{len(by_src[src])}）')
    print()
    print('| 虚表 | 已知 | 校验 | 执行 | 投递处 | 源码 | 线索 |')
    print('|---|---|---|---|---|---|---|')
    for r in by_src[src]:
        hint = '；'.join(h.replace('|', '/') for h in r['hints'][:5])
        print(f"| 0x{r['vtbl']:x} | {KNOWN.get(r['vtbl'], '')} | "
              f"{'0x%x' % r['validate'] if r['validate'] else ''} | {'0x%x' % r['execute'] if r['execute'] else ''} | "
              f"{', '.join('0x%x' % p for p in r['posters'][:3])} | {', '.join(x for x in r['srcs'] if x != 'onaction.cpp')} | {hint} |")
    print()
