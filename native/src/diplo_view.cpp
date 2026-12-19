#include "diplo_view.h"

#include <windows.h>

#include <cstdio>
#include <deque>
#include <mutex>

#include "hook.h"
#include "log.h"
#include "scan.h"
#include "signatures.h"

namespace bridge::diplo_view {
namespace {

using OpenFn = void*(__fastcall*)(void* ui, void* action, uint8_t flag, void* extra);
using BoolMethod = bool(__fastcall*)(void* self);
using VoidMethod = void(__fastcall*)(void* self);
OpenFn g_orig = nullptr;

struct Rec {
    uint64_t seq = 0;
    void* view = nullptr;
    const void* view_vtbl = nullptr;
    void* action = nullptr;
    const void* action_vtbl = nullptr;
    uint32_t from = 0xffffffffu;  // read before the window was built: the game frees the action of an Ok-only window
    uint32_t to = 0xffffffffu;
    uint64_t key = 0;
};

std::mutex g_m;
std::deque<Rec> g_recs;  // newest last, at most 32
uint64_t g_seq = 0;

uintptr_t exe_base() { return reinterpret_cast<uintptr_t>(GetModuleHandleW(nullptr)); }

const void* read_vtbl(void* obj) {
    __try {
        return obj ? *reinterpret_cast<const void* const*>(obj) : nullptr;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return nullptr;
    }
}

// sender +0x20, recipient +0x24, status +0x28, pending-table key +0x30; untouched outputs when unreadable
bool read_fields(const void* action, uint32_t* from, uint32_t* to, uint32_t* status, uint64_t* key) {
    __try {
        if (!action) return false;
        auto* a = static_cast<const uint8_t*>(action);
        const uint32_t f = *reinterpret_cast<const uint32_t*>(a + 0x20), t = *reinterpret_cast<const uint32_t*>(a + 0x24);
        const uint32_t st = *reinterpret_cast<const uint32_t*>(a + 0x28);
        const uint64_t k = *reinterpret_cast<const uint64_t*>(a + 0x30);
        *from = f;
        *to = t;
        *status = st;
        *key = k;
        return true;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return false;
    }
}

void* __fastcall open_detour(void* ui, void* action, uint8_t flag, void* extra) {
    Rec r{};
    uint32_t status = 0xffffffffu;
    r.action = action;
    r.action_vtbl = read_vtbl(action);
    read_fields(action, &r.from, &r.to, &status, &r.key);
    void* view = g_orig(ui, action, flag, extra);
    r.view = view;
    r.view_vtbl = read_vtbl(view);
    {
        std::lock_guard lk(g_m);
        r.seq = ++g_seq;
        g_recs.push_back(r);
        while (g_recs.size() > 32) g_recs.pop_front();
    }
    bridge::log::write("incoming diplomacy view #%llu: view vtbl rva 0x%llx, action vtbl rva 0x%llx, from %u to %u, status %d",
                       (unsigned long long)r.seq,
                       (unsigned long long)(r.view_vtbl ? reinterpret_cast<uintptr_t>(r.view_vtbl) - exe_base() : 0),
                       (unsigned long long)(r.action_vtbl ? reinterpret_cast<uintptr_t>(r.action_vtbl) - exe_base() : 0), r.from, r.to,
                       (int)status);
    return view;
}

// 1 = still our window and shown, 0 = gone / hidden, -1 = unreadable
int is_open(const Rec& r) {
    __try {
        if (!r.view || !r.view_vtbl || *reinterpret_cast<const void* const*>(r.view) != r.view_vtbl) return 0;
        auto shown = reinterpret_cast<BoolMethod>((*reinterpret_cast<void* const* const*>(r.view))[0x70 / 8]);
        return shown(r.view) ? 1 : 0;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return -1;
    }
}

// The action's status now. False when the object is gone (the game frees it, sometimes before the window closes) or its
// memory holds another action; the caller then has no status, never the one from the moment the window opened.
bool live_status(const Rec& r, uint32_t* status, uint64_t* key) {
    uint32_t from = 0xffffffffu, to = 0xffffffffu;
    if (!r.action || !r.action_vtbl || read_vtbl(r.action) != r.action_vtbl) return false;
    if (!read_fields(r.action, &from, &to, status, key)) return false;
    return from == r.from && to == r.to;
}

// view->vtbl[0x38](view) under SEH (kept apart: __try cannot share a function with objects that need unwinding)
bool call_close(void* view) {
    __try {
        auto close_fn = reinterpret_cast<VoidMethod>((*reinterpret_cast<void* const* const*>(view))[0x38 / 8]);
        close_fn(view);
        return true;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return false;
    }
}

}  // namespace

bool init() {
    int hits = 0;
    uint8_t* p = scan::find(scan::main_text(), sig::kDiploViewOpen, &hits);
    bridge::log::write("sig DiploViewOpen: %d hit(s)%s", hits, p ? "" : " -- NOT FOUND");
    if (!p || hits != 1) return false;
    g_orig = reinterpret_cast<OpenFn>(
        hook::install("DiploViewOpen", p, sig::kDiploViewOpenPrologue, reinterpret_cast<void*>(&open_detour)));
    return g_orig != nullptr;
}

std::string list_json() {
    std::deque<Rec> recs;
    {
        std::lock_guard lk(g_m);
        recs = g_recs;
    }
    std::string s = "[";
    bool first = true;
    for (const Rec& r : recs) {
        uint32_t status_now = 0xffffffffu;
        uint64_t key_now = 0;
        const bool live = live_status(r, &status_now, &key_now);
        const uint32_t status = live ? status_now : 0xffffffffu;
        const uint64_t key = live ? key_now : r.key;
        char b[400];
        snprintf(b, sizeof b,
                 "%s{\"seq\":%llu,\"open\":%d,\"view_vtbl_rva\":%llu,\"action_vtbl_rva\":%llu,\"from\":%lld,\"to\":%lld,"
                 "\"status\":%lld,\"key\":%llu}",
                 first ? "" : ",", (unsigned long long)r.seq, is_open(r),
                 (unsigned long long)(r.view_vtbl ? reinterpret_cast<uintptr_t>(r.view_vtbl) - exe_base() : 0),
                 (unsigned long long)(r.action_vtbl ? reinterpret_cast<uintptr_t>(r.action_vtbl) - exe_base() : 0),
                 r.from == 0xffffffffu ? -1LL : (long long)r.from, r.to == 0xffffffffu ? -1LL : (long long)r.to,
                 status == 0xffffffffu ? -1LL : (long long)status, (unsigned long long)key);
        s += b;
        first = false;
    }
    return s + "]";
}

bool close(uint64_t seq, std::string& out) {
    if (!g_orig) { out = "incoming diplomacy hook not installed (signature missing)"; return false; }
    Rec target{};
    bool found = false;
    {
        std::lock_guard lk(g_m);
        for (auto it = g_recs.rbegin(); it != g_recs.rend(); ++it) {
            if (seq ? it->seq == seq : is_open(*it) == 1) {
                target = *it;
                found = true;
                break;
            }
        }
    }
    if (!found) { out = seq ? "no such recorded window" : "no recorded incoming diplomacy window is open"; return false; }
    if (is_open(target) != 1) { out = "that window is no longer open"; return false; }
    if (!call_close(target.view)) { out = "exception while closing the window"; return false; }
    char b[120];
    snprintf(b, sizeof b, "closed incoming diplomacy window #%llu", (unsigned long long)target.seq);
    out = b;
    bridge::log::write("%s", b);
    return true;
}

}  // namespace bridge::diplo_view
