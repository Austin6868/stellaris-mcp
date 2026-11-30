"""只读：从外部读运行中的 stellaris.exe 内存（ReadProcessMemory），给逆向用。不写内存、不注入。

用法：
  python tools/re/peek.py dbscan <起始RVA> <结束RVA>   # 把区间里每个 8 字节全局当作"数据库"指针，打印条数和前 3 个名字
  python tools/re/peek.py q <RVA> [n]                   # 读 n 个 qword
数据库布局（已验证，见 CLAUDE.md）：+0x58 指针数组、+0x64 条数，每项 +0x20 名字 std::string。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import struct
import sys

PROCESS_VM_READ = 0x0010
PROCESS_QUERY_INFORMATION = 0x0400
k32 = ctypes.WinDLL('kernel32', use_last_error=True)
psapi = ctypes.WinDLL('psapi', use_last_error=True)


def find_pid(name: str = 'stellaris.exe') -> int:
    arr = (wt.DWORD * 4096)()
    needed = wt.DWORD()
    psapi.EnumProcesses(arr, ctypes.sizeof(arr), ctypes.byref(needed))
    for pid in arr[: needed.value // 4]:
        h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
        if not h:
            continue
        buf = ctypes.create_unicode_buffer(260)
        if psapi.GetModuleBaseNameW(h, None, buf, 260) and buf.value.lower() == name:
            k32.CloseHandle(h)
            return pid
        k32.CloseHandle(h)
    raise SystemExit('stellaris.exe not running')


class Proc:
    def __init__(self) -> None:
        self.pid = find_pid()
        self.h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, self.pid)
        mods = (wt.HMODULE * 1)()
        needed = wt.DWORD()
        psapi.EnumProcessModules(self.h, mods, ctypes.sizeof(mods), ctypes.byref(needed))
        self.base = mods[0]

    def read(self, addr: int, n: int) -> bytes | None:
        buf = ctypes.create_string_buffer(n)
        got = ctypes.c_size_t()
        if not k32.ReadProcessMemory(self.h, ctypes.c_void_p(addr), buf, n, ctypes.byref(got)) or got.value != n:
            return None
        return buf.raw

    def q(self, addr: int) -> int | None:
        b = self.read(addr, 8)
        return struct.unpack('<Q', b)[0] if b else None

    def stdstr(self, addr: int) -> str | None:
        b = self.read(addr, 0x20)
        if not b:
            return None
        size, cap = struct.unpack('<QQ', b[0x10:0x20])
        if size > 200:
            return None
        if cap >= 16:
            p = struct.unpack('<Q', b[:8])[0]
            s = self.read(p, size)
        else:
            s = b[:size]
        return s.decode('latin1') if s is not None else None

    def db(self, glob_rva: int):
        db = self.q(self.base + glob_rva)
        if not db:
            return None
        hdr = self.read(db + 0x58, 0x10)
        if not hdr:
            return None
        arr = struct.unpack('<Q', hdr[:8])[0]
        n = struct.unpack('<i', hdr[0xc:0x10])[0]
        if not arr or n <= 0 or n > 20000:
            return None
        names = []
        for i in range(min(n, 3)):
            it = self.q(arr + 8 * i)
            names.append(self.stdstr(it + 0x20) if it else None)
        return n, names


if __name__ == '__main__':
    p = Proc()
    cmd = sys.argv[1]
    if cmd == 'dbscan':
        a, b = int(sys.argv[2], 16), int(sys.argv[3], 16)
        for rva in range(a, b, 8):
            try:
                r = p.db(rva)
            except Exception:  # noqa: BLE001
                r = None
            if r and all(isinstance(x, str) and x for x in r[1]):
                print(hex(rva), r[0], r[1])
    elif cmd == 'q':
        rva = int(sys.argv[2], 16)
        n = int(sys.argv[3]) if len(sys.argv) > 3 else 4
        for i in range(n):
            print(hex(rva + 8 * i), hex(p.q(p.base + rva + 8 * i) or 0))
