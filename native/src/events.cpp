#include "events.h"

#include <windows.h>
#include <intrin.h>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdio>
#include <cstring>
#include <deque>
#include <mutex>
#include <map>
#include <set>
#include <vector>

#include "commands.h"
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

// ---- 界面实际显示的选项：钩建按钮的函数，在工厂函数执行期间（主线程）把序号记到当前弹窗名下 ----
using AddButtonFn = void*(__fastcall*)(void* ctx, int index, void* option);
AddButtonFn g_addbtn_orig = nullptr;
constexpr uint32_t kNone = 0xffffffff;
uint32_t g_cur_popup = kNone;              // 只在主线程读写
std::map<uint32_t, std::vector<int>> g_shown;  // 玩家事件编号 → 界面显示的选项序号（受 g_m 保护）
int g_stray_buttons = 0;                   // 工厂函数之外建的按钮（窗口刷新？）——只记日志

void* __fastcall addbtn_detour(void* ctx, int index, void* option) {
    if (g_cur_popup != kNone) {
        std::lock_guard lk(g_m);
        g_shown[g_cur_popup].push_back(index);
    } else if (g_stray_buttons++ < 20) {
        bridge::log::write("event option button %d built outside the popup factory (not attributed)", index);
    }
    return g_addbtn_orig(ctx, index, option);
}

void* __fastcall factory_detour(void* ui, void* rec, uint8_t flag, void* extra) {
    Item it{};
    it.tick_ms = GetTickCount64();
    it.caller_rva = reinterpret_cast<uintptr_t>(_ReturnAddress()) -
                    reinterpret_cast<uintptr_t>(GetModuleHandleW(nullptr));
    it.readable = read_event(rec, &it.player_event_id, it.key, sizeof it.key);
    {
        std::lock_guard lk(g_m);
        g_shown[it.player_event_id].clear();
    }
    // 先让游戏把窗口建完（建按钮时 addbtn_detour 会把序号记到这个弹窗名下），再发通知——这样通知里带着显示的选项
    g_cur_popup = it.player_event_id;
    void* ret = g_orig(ui, rec, flag, extra);
    g_cur_popup = kNone;
    std::string shown;
    {
        std::lock_guard lk(g_m);
        it.seq = ++g_seq;
        it.repeat = !g_seen.insert(it.player_event_id).second;
        g_items.push_back(it);
        while (g_items.size() > 128) g_items.pop_front();
        for (int i : g_shown[it.player_event_id]) shown += (shown.empty() ? "" : ",") + std::to_string(i);
    }
    g_cv.notify_all();
    bridge::log::write("event popup #%llu: player_event %u key=\"%s\" caller=0x%llx shown_options=[%s]%s%s",
                       (unsigned long long)it.seq, it.player_event_id, it.key, (unsigned long long)it.caller_rva,
                       shown.c_str(), it.readable ? "" : " (unreadable)", it.repeat ? " (repeat)" : "");
    return ret;
}

std::string shown_json(uint32_t pid) {  // 调用方持有 g_m
    auto f = g_shown.find(pid);
    if (f == g_shown.end() || f->second.empty()) return "null";  // 本核心没见过这个弹窗开窗 / 开窗时没观察到建按钮
    std::string s = "[";
    for (size_t i = 0; i < f->second.size(); ++i) s += (i ? "," : "") + std::to_string(f->second[i]);
    return s + "]";
}

// ---- 选择事件选项：调游戏自己的 sub_9f3820（和界面点按钮同一个函数） ----
using ChooseFn = void(__fastcall*)(void* rec, int index);
ChooseFn g_choose = nullptr;
void** g_player_mgr = nullptr;  // 全局变量地址
const void* g_option_vtbl = nullptr;

// 在玩家事件记录数组里按编号找记录；顺带取选项总数。只读，SEH 保护。返回 1 找到，0 没有，-1 异常。
int find_record_raw(uint32_t pid, void** rec_out, int* n_options) {
    __try {
        auto* mgr = static_cast<uint8_t*>(*g_player_mgr);
        if (!mgr) return 0;
        auto** arr = *reinterpret_cast<uint8_t***>(mgr + 0x180);
        int n = *reinterpret_cast<int*>(mgr + 0x18c);
        if (!arr || n < 0 || n > 4096) return 0;
        for (int i = 0; i < n; ++i) {
            uint8_t* rec = arr[i];
            if (!rec || *reinterpret_cast<uint32_t*>(rec + 0x180) != pid) continue;
            auto* handle = *reinterpret_cast<uint8_t**>(rec + 0x08);
            if (!handle) return 0;
            auto* ev = *reinterpret_cast<uint8_t**>(handle);
            if (!ev) return 0;
            *n_options = *reinterpret_cast<int*>(ev + 0x620 + 0x14);
            *rec_out = rec;
            return 1;
        }
        return 0;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return -1;
    }
}

struct PopupRow {
    uint32_t pid;
    int n_opts;
    uintptr_t def;  // 事件定义对象地址（调试 / 逆向用）
    char key[96];
};

// 列出玩家事件记录数组里的全部弹窗。只读，SEH 保护；返回条数（异常返回已读到的条数）。
int list_records_raw(PopupRow* rows, int cap) {
    int k = 0;
    __try {
        auto* mgr = static_cast<uint8_t*>(*g_player_mgr);
        if (!mgr) return 0;
        auto** arr = *reinterpret_cast<uint8_t***>(mgr + 0x180);
        int n = *reinterpret_cast<int*>(mgr + 0x18c);
        if (!arr || n < 0 || n > 4096) return 0;
        for (int i = 0; i < n && k < cap; ++i) {
            uint8_t* rec = arr[i];
            if (!rec) continue;
            PopupRow& r = rows[k];
            r.n_opts = -1;
            r.def = 0;
            uint32_t id = 0;
            if (!read_event(rec, &id, r.key, sizeof r.key)) r.key[0] = '\0';
            r.pid = *reinterpret_cast<uint32_t*>(rec + 0x180);
            auto* handle = *reinterpret_cast<uint8_t**>(rec + 0x08);
            auto* ev = handle ? *reinterpret_cast<uint8_t**>(handle) : nullptr;
            if (ev) r.n_opts = *reinterpret_cast<int*>(ev + 0x620 + 0x14);
            r.def = reinterpret_cast<uintptr_t>(ev);
            ++k;
        }
    } __except (EXCEPTION_EXECUTE_HANDLER) {
    }
    return k;
}

// 选项对象 +0x130 = "<事件ID>.option.<选项名>" 的 MSVC std::string（【已验证】story.1 的 11 个选项顺序与事件文件一致）。
bool read_option_key(uintptr_t ev_addr, int i, char* out, size_t cap) {
    out[0] = '\0';
    __try {
        auto* ev = reinterpret_cast<uint8_t*>(ev_addr);
        auto* data = *reinterpret_cast<uint8_t**>(ev + 0x620 + 0x08);
        auto* opt = *reinterpret_cast<uint8_t**>(data + i * 16ull);
        if (!opt) return false;
        uint64_t size = *reinterpret_cast<uint64_t*>(opt + 0x130 + 0x10);
        uint64_t scap = *reinterpret_cast<uint64_t*>(opt + 0x130 + 0x18);
        if (size == 0 || size >= cap || size > scap) return false;
        const char* s = scap >= 16 ? *reinterpret_cast<const char**>(opt + 0x130) : reinterpret_cast<const char*>(opt + 0x130);
        for (uint64_t k = 0; k < size; ++k) {
            if (s[k] < 0x20 || s[k] > 0x7e) { out[0] = '\0'; return false; }
            out[k] = s[k];
        }
        out[size] = '\0';
        return true;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        out[0] = '\0';
        return false;
    }
}

int choose_raw(void* rec, int index) {
    __try {
        g_choose(rec, index);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return -1;
    }
}

}  // namespace

bool init() {
    scan::Range text = scan::main_text();
    int hits = 0;
    uint8_t* p = scan::find(text, sig::kEventWindowFactory, &hits);
    bridge::log::write("sig EventWindowFactory: %d hit(s)%s", hits, p ? "" : " -- NOT FOUND");
    if (!p || hits != 1) return false;
    // 先装建按钮的钩子（可选：失败只是拿不到"显示了哪些选项"），再装工厂钩子
    uint8_t* b = scan::find(text, sig::kEventOptionButton, &hits);
    bridge::log::write("sig EventOptionButton: %d hit(s)%s", hits, b ? "" : " -- NOT FOUND");
    if (b && hits == 1)
        g_addbtn_orig = reinterpret_cast<AddButtonFn>(
            hook::install("EventOptionButton", b, sig::kEventOptionButtonPrologue, reinterpret_cast<void*>(&addbtn_detour)));
    uint8_t* c = scan::find(text, sig::kEventChooseOption, &hits);
    bridge::log::write("sig EventChooseOption: %d hit(s)%s", hits, c ? "" : " -- NOT FOUND");
    if (c && hits == 1) {
        g_choose = reinterpret_cast<ChooseFn>(c);
        g_player_mgr = reinterpret_cast<void**>(scan::rel32(c + sig::kEcoPlayerMgr));
        g_option_vtbl = scan::rel32(c + sig::kEcoVtbl);
    }
    g_orig = reinterpret_cast<FactoryFn>(
        hook::install("EventWindowFactory", p, sig::kEventWindowFactoryPrologue, reinterpret_cast<void*>(&factory_detour)));
    return g_orig != nullptr;
}

bool answer(uint32_t pid, int index, bool force, std::string& out) {
    if (!g_choose || !g_player_mgr) { out = "answer_event not available (signature missing)"; return false; }
    void* rec = nullptr;
    int n_opts = -1;
    int rc = find_record_raw(pid, &rec, &n_opts);
    if (rc < 0) { out = "exception while looking up the popup"; return false; }
    if (rc == 0) { out = "no open popup with player_event_id " + std::to_string(pid); return false; }
    if (index < 0 || index >= n_opts) {
        out = "option index " + std::to_string(index) + " out of range (event has " + std::to_string(n_opts) + " options)";
        return false;
    }
    {
        std::lock_guard lk(g_m);
        auto f = g_shown.find(pid);
        bool known = f != g_shown.end() && !f->second.empty();
        bool shown = known && std::find(f->second.begin(), f->second.end(), index) != f->second.end();
        if (known && !shown && !force) {
            out = "option " + std::to_string(index) + " is not shown in the game for this popup (shown: " + shown_json(pid) + ")";
            return false;
        }
        if (!known && !force) {
            out = "don't know which options the game shows for this popup (it was opened before this core loaded); "
                  "reopen it or pass force";
            return false;
        }
    }
    uint64_t before = commands::enqueue_count();
    if (choose_raw(rec, index) < 0) { out = "exception inside the game's choose-option function"; return false; }
    bool posted = commands::enqueue_count() != before && commands::last_enqueued_vtbl() == g_option_vtbl;
    out = posted ? "option " + std::to_string(index) + " chosen for player_event " + std::to_string(pid)
                 : "game rejected the option (validation failed; nothing posted)";
    bridge::log::write("answer_event %u option %d%s -> %s", pid, index, force ? " (force)" : "", out.c_str());
    return posted;
}

std::string popups_json() {
    // 当前开着的弹窗（玩家事件记录数组）+ 已知的显示选项。主线程调用。
    if (!g_player_mgr) return "[]";
    std::string out = "[";
    PopupRow rows[64];
    int n = list_records_raw(rows, 64);
    std::lock_guard lk(g_m);
    for (int i = 0; i < n; ++i) {
        char buf[128];
        snprintf(buf, sizeof buf, "%s{\"player_event_id\":%u,\"n_options\":%d,\"def_addr\":\"0x%llx\",\"key\":", i ? "," : "",
                 rows[i].pid, rows[i].n_opts, (unsigned long long)rows[i].def);
        out += buf;
        out += json::quote(rows[i].key);
        out += ",\"shown_options\":" + shown_json(rows[i].pid) + ",\"option_keys\":[";
        for (int k = 0; k < rows[i].n_opts && k < 64; ++k) {
            char okey[160];
            read_option_key(rows[i].def, k, okey, sizeof okey);
            out += (k ? "," : "") + json::quote(okey);
        }
        out += "]}";
    }
    return out + "]";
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
        out += ",\"shown_options\":" + shown_json(it.player_event_id) + "}";
        first = false;
    }
    return out + "]}";
}

}  // namespace bridge::events
