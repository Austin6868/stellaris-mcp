"""Read-only: find heap objects whose first qword is a given vtable (image base + RVA) in the running stellaris.exe.

Usage: python tools/re/vtscan.py <vtable RVA> [max_hits]
Walks committed private read/write regions with VirtualQueryEx and ReadProcessMemory (no writes, no injection).
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import struct
import sys

from peek import Proc, k32

MEM_COMMIT, MEM_PRIVATE = 0x1000, 0x20000
PAGE_RW = {0x04, 0x40}  # PAGE_READWRITE, PAGE_EXECUTE_READWRITE


class MBI(ctypes.Structure):
    _fields_ = [('BaseAddress', ctypes.c_void_p), ('AllocationBase', ctypes.c_void_p), ('AllocationProtect', wt.DWORD),
                ('PartitionId', wt.WORD), ('RegionSize', ctypes.c_size_t), ('State', wt.DWORD), ('Protect', wt.DWORD),
                ('Type', wt.DWORD)]


def scan(p: Proc, value: int, max_hits: int = 20) -> list:
    needle = struct.pack('<Q', value)
    hits, addr, mbi = [], 0, MBI()
    while addr < 0x7FFF_FFFF_FFFF and len(hits) < max_hits:
        if not k32.VirtualQueryEx(p.h, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi)):
            break
        base, size = mbi.BaseAddress or 0, mbi.RegionSize
        if mbi.State == MEM_COMMIT and mbi.Type == MEM_PRIVATE and (mbi.Protect & 0xFF) in PAGE_RW and size < 1 << 31:
            off = 0
            while off < size:
                n = min(1 << 24, size - off)
                buf = p.read(base + off, n)
                if buf:
                    i = buf.find(needle)
                    while i != -1 and len(hits) < max_hits:
                        if (base + off + i) % 8 == 0:
                            hits.append(base + off + i)
                        i = buf.find(needle, i + 1)
                off += n
        addr = base + size
    return hits


if __name__ == '__main__':
    p = Proc()
    rva = int(sys.argv[1], 16)
    for h in scan(p, p.base + rva, int(sys.argv[2]) if len(sys.argv) > 2 else 20):
        print(hex(h))
