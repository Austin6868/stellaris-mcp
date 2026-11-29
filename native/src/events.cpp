#include "events.h"

#include <windows.h>
#include <intrin.h>

#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdio>
#include <cstring>
#include <deque>
#include <mutex>
#include <set>

#include "hook.h"
#include "json_lite.h"
#include "log.h"
#include "scan.h"
#include "signatures.h"

#pragma intrinsic(_ReturnAddress)

namespace bridge::events {
namespace {

using FactoryFn = void*(__fastcall*)(void* ui, void* player_event, uint8_t flag, void* extra);
FactoryFn g_orig = nullptr;

struct Item {
    uint64_t seq;
    ULONGLONG tick_ms;
    uint32_t player_event_id;
    bool repeat;         // 本核心生命周期内这个编号已经报过（多半是玩家从事件列表重新打开）
    bool readable;
    uintptr_t caller_rva;  // 谁开的弹窗（sub_3c3cd0 / sub_3beda0 里的调用点），用来区分"新触发"和"读档 / 重新打开"
    char key[96];        // 事件 ID，如 "progress.2"
};

std::mutex g_m;
std::condition_variable g_cv;
std::deque<Item> g_items;  // 最多 128 条
std::set<uint32_t> g_seen;
uint64_t g_seq = 0;
std::atomic<bool> g_stopping{false};
const ULONGLONG g_boot = GetTickCount64();

// 只读：从玩家事件记录里取编号和事件 ID。全程 SEH 保护，读不到就标 readable=false。
bool read_event(void* rec, uint32_t* id, char* key, size_t cap) {
    key[0] = '\0';
    __try {
        auto* r = static_cast<uint8_t*>(rec);
        *id = *reinterpret_cast<uint32_t*>(r + 0x180);
        auto* handle = *reinterpret_cast<uint8_t**>(r + 0x08);
        if (!handle) return false;
        auto* ev = *reinterpret_cast<uint8_t**>(handle);
        if (!ev) return false;
        uint64_t size = *reinterpret_cast<uint64_t*>(ev + 0x30);
        uint64_t scap = *reinterpret_cast<uint64_t*>(ev + 0x38);
        if (size == 0 || size >= cap || size > scap) return false;
        const char* s = scap >= 16 ? *reinterpret_cast<const char**>(ev + 0x20) : reinterpret_cast<const char*>(ev + 0x20);
        for (uint64_t i = 0; i < size; ++i) {
            char c = s[i];
            if (c < 0x20 || c > 0x7e) return false;  // 事件 ID 只会是可打印 ASCII
            key[i] = c;
        }
        key[size] = '\0';
        return true;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        key[0] = '\0';
        return false;
    }
}

void* __fastcall factory_detour(void* ui, void* rec, uint8_t flag, void* extra) {
    Item it{};
    it.tick_ms = GetTickCount64();
    it.caller_rva = reinterpret_cast<uintptr_t>(_ReturnAddress()) -
                    reinterpret_cast<uintptr_t>(GetModuleHandleW(nullptr));
    it.readable = read_event(rec, &it.player_event_id, it.key, sizeof it.key);
    {
        std::lock_guard lk(g_m);
        it.seq = ++g_seq;
        it.repeat = !g_seen.insert(it.player_event_id).second;
        g_items.push_back(it);
        while (g_items.size() > 128) g_items.pop_front();
    }
    g_cv.notify_all();
    bridge::log::write("event popup #%llu: player_event %u key=\"%s\" caller=0x%llx%s%s", (unsigned long long)it.seq,
                       it.player_event_id, it.key, (unsigned long long)it.caller_rva, it.readable ? "" : " (unreadable)", it.repeat ? " (repeat)" : "");
    return g_orig(ui, rec, flag, extra);
}

}  // namespace

bool init() {
    scan::Range text = scan::main_text();
    int hits = 0;
    uint8_t* p = scan::find(text, sig::kEventWindowFactory, &hits);
    bridge::log::write("sig EventWindowFactory: %d hit(s)%s", hits, p ? "" : " -- NOT FOUND");
    if (!p || hits != 1) return false;
    g_orig = reinterpret_cast<FactoryFn>(
        hook::install("EventWindowFactory", p, sig::kEventWindowFactoryPrologue, reinterpret_cast<void*>(&factory_detour)));
    return g_orig != nullptr;
}

void begin_stop() {
    g_stopping = true;
    g_cv.notify_all();
}

std::string wait_json(uint64_t after_seq, unsigned timeout_ms) {
    std::unique_lock lk(g_m);
    auto deadline = std::chrono::steady_clock::now() + std::chrono::milliseconds(timeout_ms);
    g_cv.wait_until(lk, deadline, [&] { return g_stopping.load() || g_seq > after_seq; });
    std::string out = "{\"boot\":" + std::to_string(g_boot) + ",\"last_seq\":" + std::to_string(g_seq) +
                      ",\"stopping\":" + (g_stopping ? "true" : "false") + ",\"events\":[";
    bool first = true;
    char buf[200];
    for (const Item& it : g_items) {
        if (it.seq <= after_seq) continue;
        snprintf(buf, sizeof buf, "%s{\"seq\":%llu,\"tick_ms\":%llu,\"player_event_id\":%u,\"repeat\":%s,\"readable\":%s,\"caller_rva\":%llu,\"key\":",
                 first ? "" : ",", (unsigned long long)it.seq, (unsigned long long)it.tick_ms, it.player_event_id,
                 it.repeat ? "true" : "false", it.readable ? "true" : "false",
                 (unsigned long long)it.caller_rva);
        out += buf;
        out += json::quote(it.key);
        out += "}";
        first = false;
    }
    return out + "]}";
}

}  // namespace bridge::events
