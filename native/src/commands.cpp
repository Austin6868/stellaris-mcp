#include "commands.h"

#include <windows.h>
#include <intrin.h>

#include <atomic>
#include <cstdio>
#include <cstring>
#include <deque>
#include <mutex>

#include "actions.h"
#include "hook.h"
#include "log.h"
#include "scan.h"
#include "signatures.h"

#pragma intrinsic(_ReturnAddress)

namespace bridge::commands {
namespace {

using PostCommandFn = uint64_t(__fastcall*)(void* cmd, uint8_t force);
using EnqueueFn = uint8_t(__fastcall*)(void* session, void* cmd);
PostCommandFn g_post = nullptr;      // 未挂钩，回放时用它投递（走游戏自己的校验）
EnqueueFn g_enqueue_orig = nullptr;  // 入队函数的跳板
uint8_t* g_base = nullptr;

constexpr int kDumpBytes = 0x80;

struct Record {
    uint64_t seq;
    DWORD tid;
    ULONGLONG tick_ms;
    uintptr_t vtbl_rva;
    uintptr_t caller_rva;
    uintptr_t frames[6];  // 调用栈（RVA），frames[0] 是入队函数的直接调用方
    uint8_t force;
    bool readable;
    uint8_t bytes[kDumpBytes];
};

std::mutex g_m;
std::deque<Record> g_ring;  // 最多 256 条
std::atomic<bool> g_on{false};
std::atomic<int> g_budget{0};
std::atomic<uint64_t> g_seq{0};

uintptr_t rva_of(const void* p) {
    auto u = reinterpret_cast<uintptr_t>(p);
    auto b = reinterpret_cast<uintptr_t>(g_base);
    return (u >= b && u < b + 0x10000000) ? u - b : u;  // 不在主模块里就原样给出绝对地址
}

bool safe_copy(void* dst, const void* src, size_t n) {
    __try {
        memcpy(dst, src, n);
        return true;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return false;
    }
}

// 自动化命令的 +0x30 是一个"自动化设置"对象（0x48 字节）：+0 虚表，+0x28 字符串列表（TokenList：vtbl, data, int cap, int count；
// 元素为 0x30 字节的 PdxString，+0x10 起是 MSVC std::string），+0x40 一个字节。把它读出来记日志，供构造回放用。
void hexdump(const uint8_t* p, size_t n, char* out, size_t cap) {
    out[0] = '\0';
    __try {
        for (size_t i = 0; i < n && i * 2 + 2 < cap; ++i) snprintf(out + i * 2, 3, "%02x", p[i]);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(out, cap, "<unreadable>");
    }
}

// 指针 p 指向的东西里有没有可读字符串：直接是字符、MSVC std::string（+0 / +0x10 / +0x18 处），或再跟一层指针
void describe_ptr(const char* tag, const uint8_t* p) {
    char hex[0x40 * 2 + 1];
    hexdump(p, 0x40, hex, sizeof hex);
    bridge::log::write("      %s -> 0x%llx raw=%s", tag, (unsigned long long)rva_of(p), hex);
    for (int off : {0x0, 0x8, 0x10, 0x18, 0x20, 0x28}) {
        __try {
            const uint8_t* q = *reinterpret_cast<const uint8_t* const*>(p + off);
            if (reinterpret_cast<uintptr_t>(q) < 0x10000) continue;
            char s[64] = {};
            int n = 0;
            while (n < 60 && q[n] >= 0x20 && q[n] < 0x7f) { s[n] = static_cast<char>(q[n]); ++n; }
            if (n >= 3) bridge::log::write("        [+0x%x] -> \"%s\"", off, s);
        } __except (EXCEPTION_EXECUTE_HANDLER) {
        }
    }
}

// 自动化命令的 +0x30 是"自动化设置"对象（0x78 字节，由 sub_139c140 构造）：+0 vtbl，三个 CVector（vtbl, data, int cap, int count）
// 分别在 +0x28 / +0x40 / +0x58，+0x70 一个 u16。全部展开记日志，供构造回放用。
void dump_automation_settings(const uint8_t* cmd) {
    __try {
        auto* st = *reinterpret_cast<uint8_t* const*>(cmd + 0x30);
        if (!st) return;
        char hex[0x78 * 2 + 1];
        hexdump(st, 0x78, hex, sizeof hex);
        bridge::log::write("  automation settings obj vtbl=0x%llx u16_70=%u raw=%s",
                           (unsigned long long)rva_of(*reinterpret_cast<void* const*>(st)),
                           *reinterpret_cast<const uint16_t*>(st + 0x70), hex);
        for (int off : {0x28, 0x40, 0x58}) {
            auto* vt = *reinterpret_cast<void* const*>(st + off);
            auto* data = *reinterpret_cast<uint8_t* const*>(st + off + 8);
            int cap = *reinterpret_cast<const int32_t*>(st + off + 0x10);
            int count = *reinterpret_cast<const int32_t*>(st + off + 0x14);
            char ehex[0x100 * 2 + 1] = {};
            if (data && count > 0) hexdump(data, count * 16 > 0x100 ? 0x100 : count * 16, ehex, sizeof ehex);
            bridge::log::write("    list@+0x%x vtbl=0x%llx count=%d cap=%d data16=%s", off, (unsigned long long)rva_of(vt),
                               count, cap, ehex);
            // 【已验证】+0x58 是 TokenList（vtbl 0x24d3270），元素为 0x30 字节 PdxString（+0 kind，+0x10 std::string）
            for (int i = 0; data && off == 0x58 && i < count && i < 16; ++i) {
                const uint8_t* e = data + i * 0x30;
                uint64_t size = *reinterpret_cast<const uint64_t*>(e + 0x20);
                uint64_t scap = *reinterpret_cast<const uint64_t*>(e + 0x28);
                const char* txt =
                    scap >= 16 ? *reinterpret_cast<const char* const*>(e + 0x10) : reinterpret_cast<const char*>(e + 0x10);
                bridge::log::write("      option[%d] kind=%d \"%.*s\"", i, *reinterpret_cast<const int32_t*>(e),
                                   static_cast<int>(size > 200 ? 200 : size), txt);
            }
        }
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        bridge::log::write("  automation settings unreadable (0x%08lX)", GetExceptionCode());
    }
}

std::atomic<uint64_t> g_enq_count{0};
std::atomic<const void*> g_last_vtbl{nullptr};

uint8_t __fastcall enqueue_detour(void* session, void* cmd) {
    if (cmd) {
        void* vt = nullptr;
        if (safe_copy(&vt, cmd, sizeof vt)) g_last_vtbl = vt;
        ++g_enq_count;
    }
    if (g_on.load(std::memory_order_relaxed) && cmd) {
        if (g_budget.fetch_sub(1) > 0) {
            Record r{};
            r.seq = ++g_seq;
            r.tid = GetCurrentThreadId();
            r.tick_ms = GetTickCount64();
            void* frames[7] = {};
            USHORT n = RtlCaptureStackBackTrace(1, 7, frames, nullptr);  // 跳过本 detour 自己
            for (USHORT i = 0; i < n && i < 6; ++i) r.frames[i] = rva_of(frames[i]);
            r.caller_rva = r.frames[0];
            void* vtbl = nullptr;
            r.readable = safe_copy(&vtbl, cmd, sizeof vtbl) && safe_copy(r.bytes, cmd, kDumpBytes);
            r.vtbl_rva = rva_of(vtbl);
            {
                std::lock_guard lk(g_m);
                g_ring.push_back(r);
                if (g_ring.size() > 256) g_ring.pop_front();
            }
            bridge::log::write("cmd #%llu tid=%lu vtbl=0x%llx frames=0x%llx 0x%llx 0x%llx 0x%llx", r.seq, r.tid,
                               (unsigned long long)r.vtbl_rva, (unsigned long long)r.frames[0],
                               (unsigned long long)r.frames[1], (unsigned long long)r.frames[2],
                               (unsigned long long)r.frames[3]);
            if (vtbl && vtbl == actions::automation_vtbl()) dump_automation_settings(static_cast<uint8_t*>(cmd));
            // 大命令整块记进日志（逆向用）：扩张规划殖民命令 0x608 字节等。16 字节一行。
            if (vtbl && reinterpret_cast<uintptr_t>(vtbl) - reinterpret_cast<uintptr_t>(g_base) == 0x251e220) {
                bridge::log::write("  full dump of cmd #%llu (0x620 bytes):", r.seq);
                for (int off = 0; off < 0x620; off += 0x10) {
                    char line[0x10 * 2 + 1];
                    hexdump(static_cast<uint8_t*>(cmd) + off, 0x10, line, sizeof line);
                    bridge::log::write("    +%03x %s", off, line);
                }
            }
            // 建巨构命令（0x259a2e8，2026-11-30 逆向栖息地用）：命令 0x50 字节 + +0x48 的巨构实体（0x5d8）+ +0x28 舰队向量的数据，全记进日志
            if (vtbl && reinterpret_cast<uintptr_t>(vtbl) - reinterpret_cast<uintptr_t>(g_base) == 0x259a2e8) {
                auto dump = [&](const char* what, const uint8_t* p, int len) {
                    bridge::log::write("  %s of cmd #%llu at %p (0x%x bytes):", what, r.seq, p, len);
                    for (int off = 0; off < len; off += 0x10) {
                        uint8_t tmp[0x10];
                        if (!safe_copy(tmp, p + off, 0x10)) { bridge::log::write("    +%03x <unreadable>", off); break; }
                        char line[0x10 * 2 + 1];
                        hexdump(tmp, 0x10, line, sizeof line);
                        bridge::log::write("    +%03x %s", off, line);
                    }
                };
                auto* c8 = static_cast<uint8_t*>(cmd);
                dump("megastructure cmd", c8, 0x50);
                uint8_t* ent = nullptr;
                if (safe_copy(&ent, c8 + 0x48, sizeof ent) && ent) dump("megastructure entity", ent, 0x5d8);
                uint8_t* vec = nullptr;
                if (safe_copy(&vec, c8 + 0x30, sizeof vec) && vec) dump("fleet vector data", vec, 0x20);
            }
            // 加入建造队列命令（0x25a2038，逆向用）：+0x20 是可建造项对象，入队时还活着——连同它的虚表和前 0x60 字节一起记下
            // （招募陆军的参数在可建造项里；2026-11-30 加）。数据库项指针事后可用 tools/re/peek.py 读名字。
            if (vtbl && reinterpret_cast<uintptr_t>(vtbl) - reinterpret_cast<uintptr_t>(g_base) == 0x25a2038) {
                uint8_t* b = nullptr;
                void* bvt = nullptr;
                if (safe_copy(&b, static_cast<uint8_t*>(cmd) + 0x20, sizeof b) && b && safe_copy(&bvt, b, sizeof bvt)) {
                    bridge::log::write("  buildable of cmd #%llu: %p vtbl rva 0x%llx", r.seq, b, (unsigned long long)rva_of(bvt));
                    for (int off = 0; off < 0x60; off += 0x10) {
                        char line[0x10 * 2 + 1];
                        hexdump(b + off, 0x10, line, sizeof line);
                        bridge::log::write("    +%03x %s", off, line);
                    }
                }
            }
        } else {
            g_on = false;  // 额度用完自动关
            bridge::log::write("command recording budget exhausted, recording off");
        }
    }
    return g_enqueue_orig(session, cmd);
}

}  // namespace

bool init() {
    g_base = reinterpret_cast<uint8_t*>(GetModuleHandleW(nullptr));
    scan::Range text = scan::main_text();
    int hits = 0;
    uint8_t* p = scan::find(text, sig::kPostCommand, &hits);
    bridge::log::write("sig PostCommand: %d hit(s)%s", hits, p ? "" : " -- NOT FOUND");
    if (p && hits == 1) g_post = reinterpret_cast<PostCommandFn>(p);
    uint8_t* e = scan::find(text, sig::kEnqueueCommand, &hits);
    bridge::log::write("sig EnqueueCommand: %d hit(s)%s", hits, e ? "" : " -- NOT FOUND");
    if (!e || hits != 1) return false;
    bridge::log::write("EnqueueCommand at rva 0x%llx", (unsigned long long)(e - g_base));
    g_enqueue_orig = reinterpret_cast<EnqueueFn>(
        hook::install("EnqueueCommand", e, sig::kEnqueuePrologue, reinterpret_cast<void*>(&enqueue_detour)));
    return g_enqueue_orig != nullptr;
}

uint64_t enqueue_count() { return g_enq_count.load(); }
const void* last_enqueued_vtbl() { return g_last_vtbl.load(); }

void set_recording(bool on, int max) {
    g_budget = on ? (max > 0 ? max : 50) : 0;
    g_on = on;
    bridge::log::write("command recording %s (budget %d)", on ? "ON" : "OFF", on ? (int)g_budget : 0);
}

std::string recent_json(int max_items) {
    std::lock_guard lk(g_m);
    std::string out = "[";
    int start = static_cast<int>(g_ring.size()) - max_items;
    if (start < 0) start = 0;
    char buf[512];
    for (int i = start; i < static_cast<int>(g_ring.size()); ++i) {
        const Record& r = g_ring[i];
        snprintf(buf, sizeof buf,
                 "%s{\"seq\":%llu,\"tid\":%lu,\"tick_ms\":%llu,\"vtbl_rva\":\"0x%llx\",\"caller_rva\":\"0x%llx\","
                 "\"frames\":[\"0x%llx\",\"0x%llx\",\"0x%llx\",\"0x%llx\",\"0x%llx\",\"0x%llx\"],\"readable\":%s,\"hex\":\"",
                 i > start ? "," : "", r.seq, r.tid, r.tick_ms, (unsigned long long)r.vtbl_rva,
                 (unsigned long long)r.caller_rva, (unsigned long long)r.frames[0], (unsigned long long)r.frames[1],
                 (unsigned long long)r.frames[2], (unsigned long long)r.frames[3], (unsigned long long)r.frames[4],
                 (unsigned long long)r.frames[5], r.readable ? "true" : "false");
        out += buf;
        for (int k = 0; k < kDumpBytes; ++k) {
            snprintf(buf, 4, "%02x", r.bytes[k]);
            out += buf;
        }
        out += "\"}";
    }
    return out + "]";
}

}  // namespace bridge::commands
