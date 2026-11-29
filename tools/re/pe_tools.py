"""静态逆向小工具（只读）：PE 解析、字符串定位、RIP 相对寻址交叉引用、.pdata 函数边界、Capstone 反汇编、特征码扫描。

用法示例：
    from pe_tools import PE
    pe = PE(r'D:\\SteamLibrary\\steamapps\\common\\Stellaris\\stellaris.exe')
    rva = pe.find_cstring('Unknown command')
    for ref in pe.xrefs_to(rva): print(hex(ref), pe.function_of(ref))
"""
from __future__ import annotations

import bisect
import re
import struct
from dataclasses import dataclass
from pathlib import Path

import capstone


@dataclass
class Section:
    name: str
    va: int
    vsize: int
    raw: int
    rsize: int


class PE:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.data = self.path.read_bytes()
        d = self.data
        pe = struct.unpack_from('<I', d, 0x3C)[0]
        fh = pe + 4
        nsec, opt_size = struct.unpack_from('<H', d, fh + 2)[0], struct.unpack_from('<H', d, fh + 16)[0]
        opt = fh + 20
        self.image_base = struct.unpack_from('<Q', d, opt + 24)[0]
        dd = opt + 112
        self.dirs = [struct.unpack_from('<II', d, dd + i * 8) for i in range(16)]
        self.sections: list[Section] = []
        for i in range(nsec):
            o = opt + opt_size + i * 40
            name = d[o:o + 8].rstrip(b'\0').decode()
            vsize, va, rsize, raw = struct.unpack_from('<IIII', d, o + 8)
            self.sections.append(Section(name, va, vsize, raw, rsize))
        self.text = next(s for s in self.sections if s.name == '.text')
        self._load_pdata()
        self._cs = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
        self._cs.detail = False

    # ---- 地址换算 ----
    def rva2off(self, rva: int) -> int | None:
        for s in self.sections:
            if s.va <= rva < s.va + max(s.vsize, s.rsize):
                return rva - s.va + s.raw
        return None

    def off2rva(self, off: int) -> int | None:
        for s in self.sections:
            if s.raw <= off < s.raw + s.rsize:
                return off - s.raw + s.va
        return None

    def section_of(self, rva: int) -> str | None:
        for s in self.sections:
            if s.va <= rva < s.va + max(s.vsize, s.rsize):
                return s.name
        return None

    def read(self, rva: int, n: int) -> bytes:
        o = self.rva2off(rva)
        return self.data[o:o + n]

    def cstring_at(self, rva: int, maxlen: int = 200) -> str:
        b = self.read(rva, maxlen)
        return b.split(b'\0', 1)[0].decode('latin1')

    # ---- .pdata：x64 每个非叶函数都有 RUNTIME_FUNCTION(begin, end, unwind) ----
    def _load_pdata(self) -> None:
        rva, size = self.dirs[3]
        o = self.rva2off(rva)
        self.funcs = sorted(struct.unpack_from('<III', self.data, o + i * 12) for i in range(size // 12))
        self._func_starts = [f[0] for f in self.funcs]

    def function_of(self, rva: int) -> tuple[int, int] | None:
        """返回包含 rva 的 (begin, end)。注意：编译器把函数拆成多个块（chained unwind）时，这里只给出所在块。"""
        i = bisect.bisect_right(self._func_starts, rva) - 1
        if i >= 0:
            b, e, _ = self.funcs[i]
            if b <= rva < e:
                return b, e
        return None

    # ---- 字符串 ----
    def find_cstring(self, s: str, section: str = '.rdata') -> list[int]:
        """精确匹配以 \\0 结尾、前一个字节也是 \\0 的字符串，返回所有 RVA。"""
        sec = next(x for x in self.sections if x.name == section)
        blob = self.data[sec.raw:sec.raw + sec.rsize]
        pat = re.compile(b'(?<=\\x00)' + re.escape(s.encode()) + b'\\x00')
        return [sec.va + m.start() for m in pat.finditer(blob)]

    # ---- 交叉引用：扫 .text 里所有 [rip+disp32] 形式的 LEA/MOV ----
    _RIPREL = re.compile(rb'[\x48\x4c]\x8d[\x05\x0d\x15\x1d\x25\x2d\x35\x3d]', re.S)

    def xrefs_to(self, target_rva: int) -> list[int]:
        """找 `lea reg, [rip+disp32]` 指向 target 的指令（返回指令 RVA）。字符串引用绝大多数是这种形式。"""
        t = self.text
        blob = self.data[t.raw:t.raw + t.rsize]
        out = []
        for m in self._RIPREL.finditer(blob):
            off = m.start()
            disp = struct.unpack_from('<i', blob, off + 3)[0]
            insn_rva = t.va + off
            if insn_rva + 7 + disp == target_rva:
                out.append(insn_rva)
        return out

    def call_xrefs_to(self, target_rva: int) -> list[int]:
        """找 `call rel32`（E8）指向 target 的指令。"""
        t = self.text
        blob = self.data[t.raw:t.raw + t.rsize]
        out = []
        i = blob.find(b'\xe8')
        while i != -1 and i + 5 <= len(blob):
            disp = struct.unpack_from('<i', blob, i + 1)[0]
            if t.va + i + 5 + disp == target_rva:
                out.append(t.va + i)
            i = blob.find(b'\xe8', i + 1)
        return out

    # ---- 反汇编 ----
    def disasm(self, start: int, end: int):
        code = self.read(start, end - start)
        return list(self._cs.disasm(code, self.image_base + start))

    def describe_operand_targets(self, insn) -> str:
        """给 rip 相对寻址 / call 目标附注字符串内容或所在函数。"""
        m = re.search(r'\[rip ([+-]) 0x([0-9a-f]+)\]', insn.op_str)
        note = ''
        if m:
            disp = int(m.group(2), 16) * (1 if m.group(1) == '+' else -1)
            tgt = insn.address + insn.size + disp - self.image_base
            sec = self.section_of(tgt)
            if sec == '.rdata':
                s = self.cstring_at(tgt, 80)
                if s and all(32 <= ord(c) < 127 for c in s):
                    note = f'  ; "{s}"'
                else:
                    note = f'  ; rdata+{tgt:#x}'
            else:
                note = f'  ; {sec} rva {tgt:#x}'
        elif insn.mnemonic == 'call' and insn.op_str.startswith('0x'):
            tgt = int(insn.op_str, 16) - self.image_base
            note = f'  ; sub_{tgt:x}'
        return note

    # ---- 特征码 ----
    def count_pattern(self, pattern: str, section: str = '.text', limit: int = 5) -> list[int]:
        """pattern 形如 '48 8B 05 ?? ?? ?? ?? 48 85 C0'，返回匹配到的 RVA（最多 limit 个）。"""
        parts = pattern.split()
        rx = b''.join(b'.' if p == '??' else re.escape(bytes([int(p, 16)])) for p in parts)
        sec = next(x for x in self.sections if x.name == section)
        blob = self.data[sec.raw:sec.raw + sec.rsize]
        out = []
        for m in re.finditer(rx, blob, re.S):
            out.append(sec.va + m.start())
            if len(out) >= limit:
                break
        return out
