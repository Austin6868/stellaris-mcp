#include <windows.h>

#include <cstring>

#include "scan.h"

namespace bridge::scan {

Range main_text() {
    auto* base = reinterpret_cast<uint8_t*>(GetModuleHandleW(nullptr));
    auto* dos = reinterpret_cast<IMAGE_DOS_HEADER*>(base);
    auto* nt = reinterpret_cast<IMAGE_NT_HEADERS64*>(base + dos->e_lfanew);
    auto* sec = IMAGE_FIRST_SECTION(nt);
    for (WORD i = 0; i < nt->FileHeader.NumberOfSections; ++i, ++sec) {
        if (memcmp(sec->Name, ".text", 6) == 0) {
            return {base + sec->VirtualAddress, sec->Misc.VirtualSize};
        }
    }
    return {};
}

namespace {
int hexval(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}
}  // namespace

uint8_t* find(Range r, const char* pattern, int* count) {
    // 解析成 (字节, 是否通配) 数组；特征码不超过 512 字节
    uint8_t bytes[512];
    bool wild[512];
    size_t n = 0;
    for (const char* p = pattern; *p && n < 512;) {
        if (*p == ' ') {
            ++p;
            continue;
        }
        if (p[0] == '?') {
            wild[n] = true;
            bytes[n++] = 0;
            p += (p[1] == '?') ? 2 : 1;
            continue;
        }
        int hi = hexval(p[0]), lo = hexval(p[1]);
        if (hi < 0 || lo < 0) break;
        wild[n] = false;
        bytes[n++] = static_cast<uint8_t>(hi * 16 + lo);
        p += 2;
    }
    if (count) *count = 0;
    if (n == 0 || r.size < n) return nullptr;

    // 首字节非通配时用 memchr 加速
    uint8_t* first = nullptr;
    uint8_t* end = r.begin + r.size - n;
    for (uint8_t* p = r.begin; p <= end; ++p) {
        if (!wild[0]) {
            p = static_cast<uint8_t*>(memchr(p, bytes[0], static_cast<size_t>(end - p) + 1));
            if (!p) break;
        }
        size_t k = 0;
        while (k < n && (wild[k] || p[k] == bytes[k])) ++k;
        if (k == n) {
            if (!first) first = p;
            if (count && ++*count >= 2) break;
            if (!count) break;
        }
    }
    return first;
}

}  // namespace bridge::scan
