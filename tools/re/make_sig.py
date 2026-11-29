"""从一段代码生成 AOB 特征码：rip 相对位移 / call rel32 等会随版本变化的字节一律打成 ??，然后检查唯一性。

用法：python make_sig.py <exe> <起始RVA> <结束RVA>
输出：特征码字符串、匹配次数、每条 call/lea rip 的偏移（相对特征码起点）及其目标 RVA。
"""
import sys

import capstone

from pe_tools import PE


def make(pe: PE, start: int, end: int):
    cs = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    cs.detail = True
    code = pe.read(start, end - start)
    out, refs = [], []
    for ins in cs.disasm(code, start):
        b = list(ins.bytes)
        mask = [False] * len(b)
        # rip 相对内存操作数：把 disp32 打掉
        if ins.disp_offset and any(op.type == capstone.x86.X86_OP_MEM and op.mem.base == capstone.x86.X86_REG_RIP
                                   for op in ins.operands):
            # rip 相对寻址的位移固定 4 字节（Capstone 对部分 SSE 指令报告的 disp_size 不对）
            for k in range(ins.disp_offset, ins.disp_offset + 4):
                mask[k] = True
            tgt = ins.address + ins.size + ins.disp
            refs.append((ins.address - start, ins.disp_offset, ins.mnemonic, ins.op_str, tgt))
        # 相对跳转 / 调用：把 imm 打掉
        if ins.group(capstone.CS_GRP_CALL) or ins.group(capstone.CS_GRP_JUMP):
            if ins.imm_offset and ins.imm_size:
                for k in range(ins.imm_offset, ins.imm_offset + ins.imm_size):
                    mask[k] = True
                if ins.mnemonic == 'call':
                    refs.append((ins.address - start, ins.imm_offset, 'call', ins.op_str, int(ins.op_str, 16)))
        out += ['??' if m else f'{x:02X}' for x, m in zip(b, mask)]
    return ' '.join(out), refs


if __name__ == '__main__':
    exe, s, e = sys.argv[1], int(sys.argv[2], 16), int(sys.argv[3], 16)
    pe = PE(exe)
    sig, refs = make(pe, s, e)
    hits = pe.count_pattern(sig, limit=5)
    print('SIG =', sig)
    print('len =', len(sig.split()), 'bytes; matches =', [hex(h) for h in hits])
    for insn_off, field_off, mn, ops, tgt in refs:
        print(f'  +{insn_off:#05x} (field +{insn_off + field_off:#05x}) {mn:5s} -> {tgt:#x}  [{ops}]')
