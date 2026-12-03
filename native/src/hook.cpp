#include "hook.h"

#include <windows.h>

#include <cstdio>
#include <cstring>

#include "log.h"

namespace bridge::hook {
namespace {

struct Installed {
    const char* name = nullptr;
    uint8_t* target = nullptr;
    uint8_t original[15];
    uint8_t* tramp = nullptr;
};
Installed g_hooks[16];
int g_count = 0;

bool write_code(uint8_t* at, const uint8_t* bytes, size_t n) {
    DWORD old;
    if (!VirtualProtect(at, n, PAGE_EXECUTE_READWRITE, &old)) return false;
    memcpy(at, bytes, n);
    VirtualProtect(at, n, old, &old);
    FlushInstructionCache(GetCurrentProcess(), at, n);
    return true;
}

}  // namespace

void* install(const char* name, uint8_t* target, const uint8_t (&expected)[15], void* detour) {
    if (g_count >= 16) return nullptr;
    if (memcmp(target, expected, 15) != 0) {
        char got[64] = {};
        for (int i = 0; i < 15; ++i) snprintf(got + i * 3, 4, "%02X ", target[i]);
        bridge::log::write("ERROR: %s prologue mismatch, hook NOT installed. got: %s", name, got);
        return nullptr;
    }
    auto* tramp = static_cast<uint8_t*>(VirtualAlloc(nullptr, 64, MEM_COMMIT | MEM_RESERVE, PAGE_EXECUTE_READWRITE));
    if (!tramp) return nullptr;
    const uint8_t jmp_abs[6] = {0xFF, 0x25, 0, 0, 0, 0};  // jmp [rip+0]
    memcpy(tramp, target, 15);
    memcpy(tramp + 15, jmp_abs, 6);
    uint64_t back = reinterpret_cast<uint64_t>(target + 15);
    memcpy(tramp + 21, &back, 8);
    FlushInstructionCache(GetCurrentProcess(), tramp, 64);

    uint8_t patch[15];
    memcpy(patch, jmp_abs, 6);
    uint64_t to = reinterpret_cast<uint64_t>(detour);
    memcpy(patch + 6, &to, 8);
    patch[14] = 0x90;

    Installed& h = g_hooks[g_count];
    h.name = name;
    h.target = target;
    memcpy(h.original, target, 15);
    h.tramp = tramp;
    if (!write_code(target, patch, 15)) {
        VirtualFree(tramp, 0, MEM_RELEASE);
        return nullptr;
    }
    ++g_count;
    bridge::log::write("%s hook installed", name);
    return tramp;
}

int uninstall_all() {
    int n = 0;
    for (int i = g_count - 1; i >= 0; --i) {
        Installed& h = g_hooks[i];
        if (write_code(h.target, h.original, 15)) {
            VirtualFree(h.tramp, 0, MEM_RELEASE);
            bridge::log::write("%s hook removed", h.name);
            ++n;
        } else {
            bridge::log::write("ERROR: could not restore %s (trampoline kept)", h.name);
        }
    }
    g_count = 0;
    return n;
}

}  // namespace bridge::hook
