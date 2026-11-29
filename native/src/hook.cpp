#include "hook.h"

#include <windows.h>

#include <cstdio>
#include <cstring>

#include "log.h"

namespace bridge::hook {

void* install(const char* name, uint8_t* target, const uint8_t (&expected)[15], void* detour) {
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

    uint8_t patch[15];
    memcpy(patch, jmp_abs, 6);
    uint64_t to = reinterpret_cast<uint64_t>(detour);
    memcpy(patch + 6, &to, 8);
    patch[14] = 0x90;

    DWORD old;
    if (!VirtualProtect(target, 15, PAGE_EXECUTE_READWRITE, &old)) {
        VirtualFree(tramp, 0, MEM_RELEASE);
        return nullptr;
    }
    memcpy(target, patch, 15);
    VirtualProtect(target, 15, old, &old);
    FlushInstructionCache(GetCurrentProcess(), target, 15);
    FlushInstructionCache(GetCurrentProcess(), tramp, 64);
    bridge::log::write("%s hook installed", name);
    return tramp;
}

}  // namespace bridge::hook
