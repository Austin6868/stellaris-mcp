#include "actions.h"
#include "commands.h"

#include <windows.h>

#include <cstdio>
#include <cstring>

#include "game.h"
#include "log.h"
#include "scan.h"
#include "signatures.h"

namespace bridge::actions {
namespace {

using AllocFn = void*(__fastcall*)(size_t);
using PostCommandFn = uint64_t(__fastcall*)(void* cmd, uint8_t force);
using GetPlayerFn = void*(__fastcall*)(void* mgr);
using CanResearchFn = uint8_t(__fastcall*)(void* tech_status, void* tech, uint8_t);
using ValidateFn = uint8_t(__fastcall*)(void* cmd, uint8_t);
using CloneFn = void*(__fastcall*)(void* cmd);
using VCheckFn = uint8_t(__fastcall*)(void* cmd, void* reasons);
using VDeleteFn = void(__fastcall*)(void* cmd, uint32_t);
using MakeSettingsFn = void*(__fastcall*)(void* unused, uint32_t fleet_id, void* panel_model);
using CanAdoptFn = uint8_t(__fastcall*)(void* tradition, void* country, uint8_t, uint8_t);
using CategoryPotentialFn = uint8_t(__fastcall*)(void* category, void* country);
using TraditionCostFn = void(__fastcall*)(void* bundle, void* country, uint64_t);

struct {
    // 公共
    AllocFn alloc = nullptr;
    PostCommandFn post = nullptr;
    // 研究
    void** player_mgr = nullptr;      // 全局变量地址（存的是指针）
    GetPlayerFn get_player = nullptr;
    const void* research_vtbl = nullptr;
    const void* cancel_research_vtbl = nullptr;
    void** country_tbl = nullptr;
    void** default_country = nullptr;
    CanResearchFn can_research = nullptr;
    void** tech_db = nullptr;
    // 前哨
    const void* outpost_vtbl = nullptr;
    const void* outpost_kind = nullptr;  // rdata 常量对象（建造类型 = 恒星基地）
    // 自动化
    const void* automation_vtbl = nullptr;
    void** automation_default_settings = nullptr;
    ValidateFn automation_validate = nullptr;
    CloneFn automation_clone = nullptr;
    MakeSettingsFn make_settings = nullptr;
    // fleet Repair button (kRepairBuilder): same command class as automation, with a repair order object
    const void* repair_order_vtbl = nullptr;
    void** repair_default_sub = nullptr;
    // 传统
    const void* tradition_vtbl = nullptr;
    CanAdoptFn can_adopt = nullptr;
    void** tradition_db = nullptr;
    CategoryPotentialFn category_potential = nullptr;
    TraditionCostFn tradition_cost = nullptr;
    void** resource_db = nullptr;
    const void* bundle_vtbl = nullptr;
    int stock_holder_off = -1;  // country -> resource holder, read from the kTraditionExecute match (0x2f00 -> 0x2f40 on 4.6.2)
} G;

bool g_ready_research = false, g_ready_outpost = false, g_ready_automation = false, g_ready_tradition = false,
     g_ready_repair = false;

uint8_t* find_one(const char* name, const char* pat) {
    int hits = 0;
    uint8_t* p = scan::find(scan::main_text(), pat, &hits);
    bridge::log::write("sig %s: %d hit(s)", name, hits);
    return hits == 1 ? p : nullptr;
}

// 命令对象公共头（0x20 字节），照游戏代码：+8 -1, +0xc 0, +0x10 0xffff0000, +0x14 u16 0, +0x16 u8 0, +0x18 0
void fill_header(uint8_t* c, const void* vtbl) {
    memset(c, 0, 0x20);
    *reinterpret_cast<const void**>(c) = vtbl;
    *reinterpret_cast<int32_t*>(c + 0x08) = -1;
    *reinterpret_cast<uint32_t*>(c + 0x10) = 0xffff0000u;
}

// 国家表查找（照研究命令构造代码 0x10f55a0 一段）
void* lookup_country(uint32_t cid) {
    auto* tbl = static_cast<uint8_t*>(*G.country_tbl);
    if (tbl) {
        uint32_t idx = cid & 0xffffff;
        if (idx < *reinterpret_cast<uint32_t*>(tbl + 0x20)) {
            auto* base = *reinterpret_cast<uint8_t**>(tbl + 0x18);
            auto* slot = *reinterpret_cast<uint8_t**>(base + idx * 16ull + 8);
            if (slot && *reinterpret_cast<uint32_t*>(slot + 0x20) == cid) return slot;
        }
    }
    return *G.default_country;
}

// 科技数据库线性扫描（布局来自控制台 research_technology 的内联查找 0xfd8494 一段）：
// db+0x70 条目数组（每格 64 字节），格数 = [db+0x7c] + 1 + byte[db+0x80]；条目 +4 状态字节（0xff=空），
// +0x18 MSVC std::string 键（+0x28 size，+0x30 cap），+0x38 科技对象指针；科技对象 byte[+0x71] != 0 视为无效。
void* find_tech_raw(const char* key, size_t klen) {
    auto* db = static_cast<uint8_t*>(*G.tech_db);
    if (!db) return nullptr;
    auto* base = *reinterpret_cast<uint8_t**>(db + 0x70);
    int64_t n = static_cast<int64_t>(*reinterpret_cast<int32_t*>(db + 0x7c)) + 1 + db[0x80];
    if (!base || n <= 0 || n > (1 << 20)) return nullptr;
    for (int64_t i = 0; i < n; ++i) {
        uint8_t* e = base + i * 64;
        if (e[4] == 0xff) continue;
        uint64_t size = *reinterpret_cast<uint64_t*>(e + 0x28);
        uint64_t cap = *reinterpret_cast<uint64_t*>(e + 0x30);
        if (size != klen) continue;
        const char* data = cap >= 16 ? *reinterpret_cast<const char**>(e + 0x18) : reinterpret_cast<const char*>(e + 0x18);
        if (memcmp(data, key, klen) != 0) continue;
        auto* tech = *reinterpret_cast<uint8_t**>(e + 0x38);
        return (tech && tech[0x71] == 0) ? tech : nullptr;
    }
    return nullptr;
}

// 只读探测：是否在一局游戏里（玩家国家 ID 能在国家表里查到真实对象，而不是默认国家）。主菜单里玩家管理器也存在，
// 但国家表里查不到它的国家。不调用任何游戏函数之外的写操作。
// 只读：三个研究领域的在研队列（2026-12-02，大臣：研究空转没人知道）。
// 布局来自"能否研究" sub_8f9b10：科技状态 = 国家 +0x1aa0；领域 a 的队列在 +(a+3)*0x18：+8 数据、+0x14 条数，每项 0x28、+0x18 科技对象。
// 【已验证，读内存 2284.05】a = 0 物理 / 1 社会 / 2 工程，条数与存档 tech_status.<领域>_queue 一致；科技对象 +0x20 = 键 std::string。
int research_queues_raw(int counts[3], char keys[3][96]) {
    __try {
        void* p = G.get_player(*G.player_mgr);
        if (!p) return 0;
        uint32_t cid = *reinterpret_cast<uint32_t*>(static_cast<uint8_t*>(p) + 0x20);
        auto* country = static_cast<uint8_t*>(lookup_country(cid));
        if (!country || country == *G.default_country) return 0;
        uint8_t* ts = country + 0x1aa0;
        for (int a = 0; a < 3; ++a) {
            uint8_t* q = ts + (a + 3) * 0x18;
            int n = *reinterpret_cast<int32_t*>(q + 0x14);
            counts[a] = n;
            keys[a][0] = 0;
            if (n > 0 && n < 64) {
                uint8_t* data = *reinterpret_cast<uint8_t**>(q + 8);
                uint8_t* tech = data ? *reinterpret_cast<uint8_t**>(data + 0x18) : nullptr;
                if (tech) {
                    uint64_t size = *reinterpret_cast<uint64_t*>(tech + 0x30);
                    uint64_t capy = *reinterpret_cast<uint64_t*>(tech + 0x38);
                    const char* s = capy >= 16 ? *reinterpret_cast<const char**>(tech + 0x20) : reinterpret_cast<const char*>(tech + 0x20);
                    if (size > 0 && size < 95) { memcpy(keys[a], s, size); keys[a][size] = 0; }
                }
            }
        }
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return -1;
    }
}

void** g_war_tbl = nullptr;
// country -> war ID array / war count; both read from the kWarTable match (moved by +0x40 on 4.6.2)
int g_war_list_off = -1;
int g_war_count_off = -1;

// 只读：我方参与的战争的厌战度 / 战斗数（布局见 signatures.h kWarTable）
int wars_live_raw(std::string* out) {
    __try {
        void* p = G.get_player(*G.player_mgr);
        if (!p || !g_war_tbl || !*g_war_tbl || g_war_list_off <= 0 || g_war_count_off <= 0) return 0;
        uint32_t cid = *reinterpret_cast<uint32_t*>(static_cast<uint8_t*>(p) + 0x20);
        auto* country = static_cast<uint8_t*>(lookup_country(cid));
        if (!country || country == *G.default_country) return 0;
        int n = *reinterpret_cast<int32_t*>(country + g_war_count_off);
        auto* ids = *reinterpret_cast<uint32_t**>(country + g_war_list_off);
        auto* tbl = static_cast<uint8_t*>(*g_war_tbl);
        uint32_t cnt = *reinterpret_cast<uint32_t*>(tbl + 0x20);
        auto* base = *reinterpret_cast<uint8_t**>(tbl + 0x18);
        char buf[256];
        int k = 0;
        for (int i = 0; ids && i < n && i < 64; ++i) {
            uint32_t wid = ids[i], idx = wid & 0xffffff;
            if (idx >= cnt) continue;
            uint8_t* w = *reinterpret_cast<uint8_t**>(base + idx * 16ull + 8);
            if (!w || *reinterpret_cast<uint32_t*>(w + 0x20) != wid) continue;
            int64_t ea = *reinterpret_cast<int64_t*>(w + 0x118), ed = *reinterpret_cast<int64_t*>(w + 0x120);
            int nb = *reinterpret_cast<int32_t*>(w + 0xc4);
            snprintf(buf, sizeof buf, "%s{\"id\":%u,\"attacker_exhaustion\":%.5f,\"defender_exhaustion\":%.5f,\"battles\":%d}",
                     k ? "," : "", wid, ea / 100000.0, ed / 100000.0, nb);
            *out += buf;
            ++k;
        }
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return -1;
    }
}

int game_info_raw(uint32_t* cid_out) {
    __try {
        void* p = G.get_player(*G.player_mgr);
        if (!p) return 0;
        uint32_t cid = *reinterpret_cast<uint32_t*>(static_cast<uint8_t*>(p) + 0x20);
        *cid_out = cid;
        void* c = lookup_country(cid);
        return (c && c != *G.default_country) ? 1 : 0;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return -1;
    }
}

// ---- 原始实现（不能有带析构的 C++ 对象，放进 __try） ----
int research_raw(const char* key, size_t klen, char* msg, size_t cap) {
    __try {
        void* p = G.get_player(*G.player_mgr);
        if (!p) { snprintf(msg, cap, "no player"); return 0; }
        uint32_t cid = *reinterpret_cast<uint32_t*>(static_cast<uint8_t*>(p) + 0x20);
        void* tech = find_tech_raw(key, klen);
        if (!tech) { snprintf(msg, cap, "unknown technology"); return 0; }
        auto* country = static_cast<uint8_t*>(lookup_country(cid));
        if (!G.can_research(country + 0x1aa0, tech, 0)) {
            snprintf(msg, cap, "game says this technology cannot be researched now (not one of the current options?)");
            return 0;
        }
        auto* c = static_cast<uint8_t*>(G.alloc(0x30));
        fill_header(c, G.research_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = cid;
        *reinterpret_cast<void**>(c + 0x28) = tech;
        G.post(c, 0);
        snprintf(msg, cap, "research command posted (country %u)", cid);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception 0x%08lX", GetExceptionCode());
        return -1;
    }
}

// 中途换研究：先投"取消研究"（界面 cancel_research 按钮的命令），再投"选研究"（跳过 sub_8f9b10 预检——领域此刻还忙，
// 预检必拒；命令按投递顺序执行，取消先执行）。dry：只校验取消命令 + 两项科技都存在。
int research_switch_raw(const char* cancel_key, size_t clen, const char* key, size_t klen, bool dry, char* msg, size_t cap) {
    __try {
        void* p = G.get_player(*G.player_mgr);
        if (!p) { snprintf(msg, cap, "no player"); return 0; }
        uint32_t cid = *reinterpret_cast<uint32_t*>(static_cast<uint8_t*>(p) + 0x20);
        void* old_tech = find_tech_raw(cancel_key, clen);
        void* tech = find_tech_raw(key, klen);
        if (!old_tech || !tech) { snprintf(msg, cap, "unknown technology (%s)", old_tech ? "new" : "current"); return 0; }
        alignas(16) uint8_t probe[0x30];
        memset(probe, 0, sizeof probe);
        fill_header(probe, G.cancel_research_vtbl);
        *reinterpret_cast<uint32_t*>(probe + 0x20) = cid;
        *reinterpret_cast<void**>(probe + 0x28) = old_tech;
        void** vt = *reinterpret_cast<void***>(probe);
        if (!reinterpret_cast<bool(__fastcall*)(void*)>(vt[0x40 / 8])(probe)) {
            snprintf(msg, cap, "game rejected cancelling the current research");
            return 0;
        }
        if (dry) { snprintf(msg, cap, "game accepts cancelling the current research; the new pick is posted right after it"); return 1; }
        auto* c = static_cast<uint8_t*>(G.alloc(0x30));
        memcpy(c, probe, 0x30);
        G.post(c, 0);
        auto* r = static_cast<uint8_t*>(G.alloc(0x30));
        fill_header(r, G.research_vtbl);
        *reinterpret_cast<uint32_t*>(r + 0x20) = cid;
        *reinterpret_cast<void**>(r + 0x28) = tech;
        G.post(r, 0);
        snprintf(msg, cap, "cancel + research commands posted (country %u)", cid);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception 0x%08lX", GetExceptionCode());
        return -1;
    }
}

int outpost_raw(uint32_t fleet_id, uint32_t system_id, bool dry, char* msg, size_t cap) {
    __try {
        auto* c = static_cast<uint8_t*>(G.alloc(0x40));
        fill_header(c, G.outpost_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = fleet_id;
        *reinterpret_cast<const void**>(c + 0x28) = G.outpost_kind;
        *reinterpret_cast<int32_t*>(c + 0x30) = 3;
        *reinterpret_cast<int32_t*>(c + 0x34) = -1;
        *reinterpret_cast<uint32_t*>(c + 0x38) = system_id;
        c[0x3c] = 0x0a;  // 【录制所得】UI 对象 +0x70 的值；含义未明
        c[0x3d] = 0;     // 修饰键状态（录制为 0）
        c[0x3e] = 0;
        void** vt = *reinterpret_cast<void***>(c);
        auto check = reinterpret_cast<VCheckFn>(vt[0x40 / 8]);
        // 校验第 2 参 = 原因收集对象（PdxString），拿游戏原话
        alignas(16) uint8_t rs[game::kPdxStringSize];
        char why[300];
        game::pdx_string_make(rs, "");
        bool ok = check(c, rs) != 0;
        game::pdx_string_plain(rs, why, sizeof why);
        game::pdx_string_free(rs);
        if (!ok) {
            reinterpret_cast<VDeleteFn>(vt[0])(c, 1);
            snprintf(msg, cap, "game rejected the outpost order: %s", why[0] ? why : "(no reason text)");
            return 0;
        }
        if (dry) {
            reinterpret_cast<VDeleteFn>(vt[0])(c, 1);
            snprintf(msg, cap, "game accepts the outpost order (fleet %u -> system %u)", fleet_id, system_id);
            return 1;
        }
        G.post(c, 0);
        snprintf(msg, cap, "build-outpost command posted (fleet %u -> system %u)", fleet_id, system_id);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception 0x%08lX", GetExceptionCode());
        return -1;
    }
}

// 照 0x139c440 辅助函数：伪造面板模型 → sub_139c140 造设置对象 → 栈上组装命令 → validate → clone → PostCommand。
// 命令字段（由 validate 函数 0xb58bc0 反推）：+0x20 指令模式，+0x24 国家 ID（须等于舰队所有者 fleet+0x448），+0x28 舰队 ID，
// +0x30 设置对象（vtbl[0x38] / vtbl[0xa0] 会被调用，所以不能用全局默认值）。
// model+0x30 is a u16 with one bit per tick box; the settings object gets its ten booleans from these bits, not from the names
// (static, 4.6.2). Same order as the settings_* / do_* / construct_* keys of automate_fleet_order in the save.
struct AutomationBit { const char* name; uint16_t bit; };
constexpr AutomationBit kAutomationBits[] = {
    {"AUTOMATION_EXPLORE", 0x001},
    {"AUTOMATION_SURVEY", 0x002},
    {"AUTOMATION_ANOMALIES", 0x004},
    {"AUTOMATION_ASTRAL_RIFTS", 0x008},
    {"AUTOMATION_DIGSITES", 0x010},
    {"AUTOMATION_SEND_GRAVITY_SNARES", 0x020},
    {"AUTOMATION_COMPLETE_SPECIAL_PROJECTS", 0x040},
    {"AUTOMATION_MINING_STATIONS", 0x080},
    {"AUTOMATION_RESEARCH_STATIONS", 0x100},
    {"AUTOMATION_OBSERVATION_POSTS", 0x200},
};

uint16_t automation_bit(const std::string& name) {
    for (const auto& b : kAutomationBits)
        if (name == b.name) return b.bit;
    return 0;
}

int automation_raw(uint32_t fleet_id, const char* const* opts, int n_opts, int32_t mode, uint16_t flags, char* msg,
                   size_t cap, bool dry = false) {
    alignas(16) uint8_t strs[16 * game::kPdxStringSize];
    int made = 0;
    __try {
        void* p = G.get_player(*G.player_mgr);
        if (!p) { snprintf(msg, cap, "no player"); return 0; }
        uint32_t cid = *reinterpret_cast<uint32_t*>(static_cast<uint8_t*>(p) + 0x20);

        for (; made < n_opts && made < 16; ++made) game::pdx_string_make(strs + made * game::kPdxStringSize, opts[made]);
        alignas(16) uint8_t model[0x50];
        memset(model, 0, sizeof model);
        *reinterpret_cast<uint16_t*>(model + 0x30) = flags;
        *reinterpret_cast<void**>(model + 0x40) = strs;
        *reinterpret_cast<int32_t*>(model + 0x48) = made;  // cap
        *reinterpret_cast<int32_t*>(model + 0x4c) = made;  // count
        void* settings = G.make_settings(nullptr, fleet_id, model);
        for (int i = 0; i < made; ++i) game::pdx_string_free(strs + i * game::kPdxStringSize);
        made = 0;
        if (!settings) { snprintf(msg, cap, "could not build automation settings"); return 0; }

        alignas(16) uint8_t c[0x40];
        fill_header(c, G.automation_vtbl);
        *reinterpret_cast<int32_t*>(c + 0x20) = mode;
        *reinterpret_cast<uint32_t*>(c + 0x24) = cid;
        *reinterpret_cast<uint32_t*>(c + 0x28) = fleet_id;
        *reinterpret_cast<void**>(c + 0x30) = settings;
        *reinterpret_cast<uint64_t*>(c + 0x38) = 0;
        if (!G.automation_validate(c, 0)) {
            snprintf(msg, cap, "game rejected the automation order (not our fleet / wrong ship type / no valid option?)");
            return 0;
        }
        if (dry) {
            // 设置对象（游戏 new 的 0x78 字节）不投递就不会被释放：dry-run 每次泄漏一个，可接受
            snprintf(msg, cap, "game accepts the automation order (fleet %u, %d option(s), mode %d)", fleet_id, n_opts, mode);
            return 1;
        }
        void* heap = G.automation_clone(c);
        if (!heap) { snprintf(msg, cap, "clone failed"); return 0; }
        G.post(heap, 0);
        snprintf(msg, cap, "fleet automation command posted (fleet %u, %d option(s), mode %d)", fleet_id, n_opts, mode);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception 0x%08lX", GetExceptionCode());
        return -1;
    }
}

// Fleet Repair button, replayed exactly as the click handler 0x16d60d0 does it (see kRepairBuilder): new the repair order,
// put it in the generic fleet-order command (mode 2), validate with a reason PdxString, clone + post, then destroy our
// own order the way the UI does (the clone carries its own copy). 1 = posted / accepted (dry), 0 = refused, -1 = exception.
using OrderBoolFn = uint8_t(__fastcall*)(void* self);
using OrderValidateFn = uint8_t(__fastcall*)(void* cmd, void* reason);

void destroy_repair_order(uint8_t* order) {
    if (!order) return;
    void** vt = *reinterpret_cast<void***>(order);
    if (reinterpret_cast<OrderBoolFn>(vt[0x38 / 8])(order)) reinterpret_cast<VDeleteFn>(vt[0])(order, 1);
}

int repair_raw(uint32_t fleet_id, bool dry, char* msg, size_t cap) {
    uint8_t* order = nullptr;
    __try {
        void* p = G.get_player(*G.player_mgr);
        if (!p) { snprintf(msg, cap, "no player"); return 0; }
        uint32_t cid = *reinterpret_cast<uint32_t*>(static_cast<uint8_t*>(p) + 0x20);

        order = static_cast<uint8_t*>(G.alloc(0x30));
        if (!order) { snprintf(msg, cap, "alloc failed"); return 0; }
        memset(order, 0, 0x30);
        *reinterpret_cast<const void**>(order) = G.repair_order_vtbl;
        *reinterpret_cast<void**>(order + 0x08) = *G.repair_default_sub;
        *reinterpret_cast<uint16_t*>(order + 0x10) = 0x100;
        *reinterpret_cast<int32_t*>(order + 0x12) = -1;
        *reinterpret_cast<int32_t*>(order + 0x18) = 0x3052;
        *reinterpret_cast<int32_t*>(order + 0x1c) = -1;
        order[0x20] = 0;
        order[0x28] = 0;  // modifier-key state: none
        order[0x29] = 0;

        alignas(16) uint8_t c[0x40];
        fill_header(c, G.automation_vtbl);
        *reinterpret_cast<int32_t*>(c + 0x20) = 2;  // no modifier keys
        *reinterpret_cast<uint32_t*>(c + 0x24) = cid;
        *reinterpret_cast<uint32_t*>(c + 0x28) = fleet_id;
        *reinterpret_cast<void**>(c + 0x30) = order;
        *reinterpret_cast<uint64_t*>(c + 0x38) = 0;

        alignas(16) uint8_t rs[game::kPdxStringSize];
        char why[300];
        game::pdx_string_make(rs, "");
        bool ok = reinterpret_cast<OrderValidateFn>(G.automation_validate)(c, rs) != 0;
        game::pdx_string_plain(rs, why, sizeof why);
        game::pdx_string_free(rs);
        if (!ok) {
            destroy_repair_order(order);
            snprintf(msg, cap, "game rejected the repair order: %s", why[0] ? why : "(no reason text: not our fleet / no repair dock reachable?)");
            return 0;
        }
        if (dry) {
            destroy_repair_order(order);
            snprintf(msg, cap, "game accepts the repair order (fleet %u)%s%s", fleet_id, why[0] ? ": " : "", why);
            return 1;
        }
        void* heap = G.automation_clone(c);
        if (!heap) {
            destroy_repair_order(order);
            snprintf(msg, cap, "clone failed");
            return 0;
        }
        G.post(heap, 0);
        destroy_repair_order(order);
        snprintf(msg, cap, "repair order posted (fleet %u)", fleet_id);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception 0x%08lX", GetExceptionCode());
        return -1;
    }
}

// 传统类型按名字查找（照控制台 activate_tradition 的查找循环）。只读。
void* find_tradition_raw(const char* key, size_t klen) {
    auto* db = static_cast<uint8_t*>(*G.tradition_db);
    if (!db) return nullptr;
    int n = *reinterpret_cast<int*>(db + 0x64);
    auto** arr = *reinterpret_cast<uint8_t***>(db + 0x58);
    if (!arr || n <= 0 || n > 10000) return nullptr;
    for (int i = 0; i < n; ++i) {
        uint8_t* t = arr[i];
        if (!t) continue;
        uint64_t size = *reinterpret_cast<uint64_t*>(t + 0x30);
        uint64_t cap = *reinterpret_cast<uint64_t*>(t + 0x38);
        if (size != klen) continue;
        const char* s = cap >= 16 ? *reinterpret_cast<const char**>(t + 0x20) : reinterpret_cast<const char*>(t + 0x20);
        if (memcmp(s, key, klen) != 0) continue;
        return t[0x71] == 0 ? t : nullptr;
    }
    return nullptr;
}

// 1 = 已投递（dry_run 时 = 游戏说能采纳），0 = 拒绝，-1 = 异常
int tradition_raw(const char* key, size_t klen, bool dry_run, char* msg, size_t cap) {
    __try {
        void* p = G.get_player(*G.player_mgr);
        if (!p) { snprintf(msg, cap, "no player"); return 0; }
        uint32_t cid = *reinterpret_cast<uint32_t*>(static_cast<uint8_t*>(p) + 0x20);
        void* t = find_tradition_raw(key, klen);
        if (!t) { snprintf(msg, cap, "unknown tradition"); return 0; }
        void* country = lookup_country(cid);
        void* category = *reinterpret_cast<void**>(static_cast<uint8_t*>(t) + 0x88);
        if (category && !G.category_potential(category, country)) {
            snprintf(msg, cap, "tradition tree not available to this empire (its potential / DLC requirement is not met)");
            return 0;
        }
        if (!G.can_adopt(t, country, 1, 0)) {
            snprintf(msg, cap, "game says this tradition cannot be adopted now (already adopted / tree not adopted / not enough unity / not allowed)");
            return 0;
        }
        if (dry_run) { snprintf(msg, cap, "can adopt"); return 1; }
        auto* c = static_cast<uint8_t*>(G.alloc(0x30));
        fill_header(c, G.tradition_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = cid;
        *reinterpret_cast<void**>(c + 0x28) = t;
        G.post(c, 0);
        snprintf(msg, cap, "adopt-tradition command posted (country %u)", cid);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception 0x%08lX", GetExceptionCode());
        return -1;
    }
}

// 照执行函数构造资源包，调 sub_515330 算"下一项传统"的花费。vals[i] = 第 i 种资源的原始 8 字节；names[i] = 资源名。
// 返回资源种数（0 = 失败，-1 = 异常）。只读：sub_515330 只往包里写结果（界面 tooltip 也频繁调它）。
// stock[i] = 国家库存（资源持有对象 [国家+0x2f00] 的 +0x30 数组，同一资源顺序）。数值都是定点数 ×100000
// 【已验证】库存凝聚力 31404530 = 存档 unity=314.05。
int tradition_cost_raw(uint64_t* vals, int64_t* stock, char (*names)[32], int cap) {
    __try {
        void* p = G.get_player(*G.player_mgr);
        if (!p) return 0;
        uint32_t cid = *reinterpret_cast<uint32_t*>(static_cast<uint8_t*>(p) + 0x20);
        void* country = lookup_country(cid);
        auto* db = static_cast<uint8_t*>(*G.resource_db);
        if (!db) return 0;
        int n = *reinterpret_cast<int*>(db + 0x64);
        auto** arr = *reinterpret_cast<uint8_t***>(db + 0x58);
        if (!arr || n <= 0 || n > cap) return 0;
        alignas(16) uint64_t buf[64] = {};
        alignas(16) uint8_t b[0x40] = {};
        *reinterpret_cast<void**>(b + 0x00) = b + 0x08;
        *reinterpret_cast<void**>(b + 0x08) = buf;
        *reinterpret_cast<int*>(b + 0x10) = n;
        *reinterpret_cast<int*>(b + 0x14) = n;
        *reinterpret_cast<void**>(b + 0x18) = b + 0x20;
        *reinterpret_cast<const void**>(b + 0x20) = G.bundle_vtbl;
        *reinterpret_cast<void**>(b + 0x28) = buf;
        *reinterpret_cast<int*>(b + 0x30) = n;
        G.tradition_cost(b, country, 0);
        auto* holder = *reinterpret_cast<uint8_t**>(static_cast<uint8_t*>(country) + G.stock_holder_off);
        auto* stk = holder ? *reinterpret_cast<int64_t**>(holder + 0x30) : nullptr;
        for (int i = 0; i < n; ++i) {
            vals[i] = buf[i];
            stock[i] = stk ? stk[i] : 0;
            names[i][0] = '\0';
            uint8_t* r = arr[i];
            if (!r) continue;
            uint64_t size = *reinterpret_cast<uint64_t*>(r + 0x30);
            uint64_t scap = *reinterpret_cast<uint64_t*>(r + 0x38);
            if (size == 0 || size >= 32 || size > scap) continue;
            const char* s = scap >= 16 ? *reinterpret_cast<const char**>(r + 0x20) : reinterpret_cast<const char*>(r + 0x20);
            memcpy(names[i], s, size);
            names[i][size] = '\0';
        }
        return n;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return -1;
    }
}

bool finish(int rc, const char* msg, std::string& out, const char* what) {
    out = msg;
    if (what) bridge::log::write("action %s -> rc=%d %s", what, rc, msg);  // dry_run 不记日志
    return rc == 1;
}

}  // namespace

bool init() {
    using namespace sig;
    if (uint8_t* a = find_one("ResearchBuilder", kResearchBuilder)) {
        G.player_mgr = reinterpret_cast<void**>(scan::rel32(a + kRbPlayerMgr));
        G.get_player = reinterpret_cast<GetPlayerFn>(scan::rel32(a + kRbGetPlayer));
        G.research_vtbl = scan::rel32(a + kRbVtbl);
        G.country_tbl = reinterpret_cast<void**>(scan::rel32(a + kRbCountryTbl));
        G.default_country = reinterpret_cast<void**>(scan::rel32(a + kRbDefaultCountry));
        G.can_research = reinterpret_cast<CanResearchFn>(scan::rel32(a + kRbCanResearch));
        G.alloc = reinterpret_cast<AllocFn>(scan::rel32(a + kRbAlloc));
        G.post = reinterpret_cast<PostCommandFn>(scan::rel32(a + kRbPost));
    }
    if (uint8_t* t = find_one("TechDb", kTechDb)) G.tech_db = reinterpret_cast<void**>(scan::rel32(t + kTdGlobal));
    if (uint8_t* t = find_one("CancelResearch", kCancelResearch)) G.cancel_research_vtbl = scan::rel32(t + kCrVtbl);
    if (uint8_t* t = find_one("WarTable", kWarTable)) {
        int list_off = scan::disp32(t + kWtListOff), count_off = scan::disp32(t + kWtCountOff);
        // sanity: the count is the +0xc field of the same array header (as in empire.cpp peace_raw)
        if (list_off > 0 && list_off < 0x10000 && count_off == list_off + 0xc) {
            g_war_tbl = reinterpret_cast<void**>(scan::rel32(t + kWtGlobal));
            g_war_list_off = list_off;
            g_war_count_off = count_off;
        }
        bridge::log::write("war table: list +0x%x count +0x%x %s", list_off, count_off, g_war_tbl ? "ok" : "REJECTED (unexpected layout)");
    }
    g_ready_research = G.get_player && G.tech_db && G.alloc && G.post;

    if (uint8_t* o = find_one("OutpostBuilder", kOutpostBuilder)) {
        G.outpost_vtbl = scan::rel32(o + kObVtbl);
        G.outpost_kind = scan::rel32(o + kObKind);
    }
    g_ready_outpost = G.outpost_vtbl && G.alloc && G.post;

    if (uint8_t* m = find_one("AutomationBuilder", kAutomationBuilder)) {
        G.automation_vtbl = scan::rel32(m + kAbVtbl);
        G.automation_default_settings = reinterpret_cast<void**>(scan::rel32(m + kAbDefaultSettings));
        G.automation_validate = reinterpret_cast<ValidateFn>(scan::rel32(m + kAbValidate));
        G.automation_clone = reinterpret_cast<CloneFn>(scan::rel32(m + kAbClone));
    }
    if (uint8_t* h = find_one("AutomationHelper", kAutomationHelper))
        G.make_settings = reinterpret_cast<MakeSettingsFn>(scan::rel32(h + kAhMakeSettings));
    g_ready_automation = G.automation_vtbl && G.automation_validate && G.automation_clone && G.make_settings &&
                         G.get_player && G.post;

    if (uint8_t* r = find_one("RepairBuilder", kRepairBuilder)) {
        // the repair button must post the same command class through the same functions we already resolved;
        // if a patch splits them, stay off rather than mix a repair order into a different command
        bool same = scan::rel32(r + kRpCmdVtbl) == G.automation_vtbl &&
                    scan::rel32(r + kRpValidate) == reinterpret_cast<const void*>(G.automation_validate) &&
                    scan::rel32(r + kRpClone) == reinterpret_cast<const void*>(G.automation_clone) &&
                    scan::rel32(r + kRpPost) == reinterpret_cast<const void*>(G.post) &&
                    scan::rel32(r + kRpAlloc) == reinterpret_cast<const void*>(G.alloc);
        if (same) {
            G.repair_order_vtbl = scan::rel32(r + kRpOrderVtbl);
            G.repair_default_sub = reinterpret_cast<void**>(scan::rel32(r + kRpDefaultSub));
        }
        bridge::log::write("repair builder: %s", same ? "ok" : "REJECTED (command class / functions differ from automation)");
    }
    g_ready_repair = G.repair_order_vtbl && G.repair_default_sub && G.automation_vtbl && G.automation_validate &&
                     G.automation_clone && G.get_player && G.alloc && G.post;

    if (uint8_t* ta = find_one("TraditionAdopt", kTraditionAdopt)) {
        G.tradition_vtbl = scan::rel32(ta + kTaVtbl);
        G.can_adopt = reinterpret_cast<CanAdoptFn>(scan::rel32(ta + kTaCanAdopt));
    }
    {
        int hits = 0;  // 两个控制台处理函数里各有一段，引用同一个全局，取第一处
        uint8_t* d = scan::find(scan::main_text(), kTraditionDb, &hits);
        bridge::log::write("sig TraditionDb: %d hit(s)", hits);
        if (d) G.tradition_db = reinterpret_cast<void**>(scan::rel32(d + kTdbGlobal));
    }
    if (uint8_t* te = find_one("TraditionExecute", kTraditionExecute)) {
        // the game reads the resource holder twice (test, then use): both displacements must agree, otherwise nothing that
        // needs the stockpile is enabled (resource_db stays null -> tradition_cost / player_stockpile report "not ready")
        int off = scan::disp32(te + kTeStockHolderOff), off2 = scan::disp32(te + kTeStockHolderOff2);
        if (off > 0 && off < 0x10000 && off == off2) {
            G.stock_holder_off = off;
            G.resource_db = reinterpret_cast<void**>(scan::rel32(te + kTeResourceDb));
            G.bundle_vtbl = scan::rel32(te + kTeBundleVtbl);
            G.tradition_cost = reinterpret_cast<TraditionCostFn>(scan::rel32(te + kTeCost));
        }
        bridge::log::write("stockpile holder offset: +0x%x / +0x%x %s", off, off2, G.stock_holder_off > 0 ? "ok" : "REJECTED (sites disagree)");
    }
    if (uint8_t* cp = find_one("TraditionCategoryPotential", kTraditionCategoryPotential))
        G.category_potential = reinterpret_cast<CategoryPotentialFn>(cp);
    g_ready_tradition = G.tradition_vtbl && G.can_adopt && G.tradition_db && G.category_potential && G.get_player &&
                        G.alloc && G.post;

    bridge::log::write("actions ready: research=%d outpost=%d automation=%d tradition=%d repair=%d", g_ready_research,
                       g_ready_outpost, g_ready_automation, g_ready_tradition, g_ready_repair);
    return g_ready_research || g_ready_outpost || g_ready_automation || g_ready_tradition;
}

const void* automation_vtbl() { return G.automation_vtbl; }

void* game_alloc_fn() { return reinterpret_cast<void*>(G.alloc); }
void* post_command_fn() { return reinterpret_cast<void*>(G.post); }

static uint32_t player_country_raw() {
    __try {
        void* p = G.get_player ? G.get_player(*G.player_mgr) : nullptr;
        return p ? *reinterpret_cast<uint32_t*>(static_cast<uint8_t*>(p) + 0x20) : 0xffffffffu;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return 0xffffffffu;
    }
}
uint32_t player_country_id() { return player_country_raw(); }

static void* player_object_raw() {
    __try {
        return G.get_player ? G.get_player(*G.player_mgr) : nullptr;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return nullptr;
    }
}
void* player_object() { return player_object_raw(); }
void* player_manager() { return G.player_mgr ? *G.player_mgr : nullptr; }
void** resource_db_global() { return G.resource_db; }
int stock_holder_offset() { return G.stock_holder_off; }

static int player_stockpile_raw(int64_t* stock, char (*names)[32], int cap) {
    __try {
        void* p = G.get_player(*G.player_mgr);
        if (!p || !G.resource_db) return 0;
        void* country = lookup_country(*reinterpret_cast<uint32_t*>(static_cast<uint8_t*>(p) + 0x20));
        auto* db = static_cast<uint8_t*>(*G.resource_db);
        int n = *reinterpret_cast<int*>(db + 0x64);
        auto** arr = *reinterpret_cast<uint8_t***>(db + 0x58);
        if (!arr || n <= 0 || n > cap) return 0;
        auto* holder = *reinterpret_cast<uint8_t**>(static_cast<uint8_t*>(country) + G.stock_holder_off);
        auto* stk = holder ? *reinterpret_cast<int64_t**>(holder + 0x30) : nullptr;
        for (int i = 0; i < n; ++i) {
            stock[i] = stk ? stk[i] : 0;
            names[i][0] = 0;
            uint8_t* r = arr[i];
            if (!r) continue;
            uint64_t size = *reinterpret_cast<uint64_t*>(r + 0x30), scap = *reinterpret_cast<uint64_t*>(r + 0x38);
            if (size == 0 || size >= 32 || size > scap) continue;
            const char* s = scap >= 16 ? *reinterpret_cast<const char**>(r + 0x20) : reinterpret_cast<const char*>(r + 0x20);
            memcpy(names[i], s, size);
            names[i][size] = 0;
        }
        return n;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return 0;
    }
}
int player_stockpile(int64_t* stock, char (*names)[32], int cap) { return player_stockpile_raw(stock, names, cap); }

bool game_info(std::string& out) {
    if (!g_ready_research) { out = "game_info not available (signature missing)"; return false; }
    uint32_t cid = 0xffffffff;
    int rc = game_info_raw(&cid);
    char msg[96];
    if (rc == 1) snprintf(msg, sizeof msg, "in game (player country %u)", cid);
    else if (rc == 0) snprintf(msg, sizeof msg, "no game");
    else snprintf(msg, sizeof msg, "exception");
    out = msg;
    return rc == 1;
}

bool adopt_tradition(const std::string& key, bool dry_run, std::string& out) {
    if (!g_ready_tradition) { out = "tradition action not available (signature missing)"; return false; }
    char msg[256];
    uint64_t before = commands::enqueue_count();
    int rc = tradition_raw(key.c_str(), key.size(), dry_run, msg, sizeof msg);
    if (rc == 0 && strncmp(msg, "game says", 9) == 0 && G.tradition_cost) {
        // 游戏的判断函数只回 true/false；能算出差额时把"付不起"说具体（其余原因保持原样）
        uint64_t vals[64];
        int64_t stock[64];
        char names[64][32];
        int n = tradition_cost_raw(vals, stock, names, 64);
        for (int i = 0; i < n; ++i) {
            if (vals[i] != 0 && stock[i] < static_cast<int64_t>(vals[i])) {
                snprintf(msg, sizeof msg, "not enough %s: have %.2f, need %.2f (other requirements such as prerequisites not checked separately)", names[i], stock[i] / 100000.0,
                         static_cast<int64_t>(vals[i]) / 100000.0);
                break;
            }
        }
    }
    if (rc == 1 && !dry_run && !(commands::enqueue_count() != before && commands::last_enqueued_vtbl() == G.tradition_vtbl)) {
        snprintf(msg, sizeof msg, "posted but the game did not enqueue it (rejected by PostCommand checks)");
        rc = 0;
    }
    return finish(rc, msg, out, dry_run ? "can_adopt_tradition" : "adopt_tradition");
}

bool tradition_cost(std::string& out) {
    if (!G.tradition_cost || !G.resource_db || !G.bundle_vtbl || !G.get_player) { out = "{}"; return false; }
    uint64_t vals[64];
    int64_t stock[64];
    char names[64][32];
    int n = tradition_cost_raw(vals, stock, names, 64);
    if (n <= 0) { out = n < 0 ? "exception" : "no data"; return false; }
    out = "{";
    bool first = true;
    char buf[160];
    for (int i = 0; i < n; ++i) {
        if (vals[i] == 0) continue;
        snprintf(buf, sizeof buf, "%s\"%s\":{\"cost\":%.5f,\"have\":%.5f}", first ? "" : ",", names[i],
                 static_cast<int64_t>(vals[i]) / 100000.0, stock[i] / 100000.0);
        out += buf;
        first = false;
    }
    out += "}";
    return true;
}

bool wars_live(std::string& out) {
    std::string body;
    int rc = g_ready_research ? wars_live_raw(&body) : 0;
    out = "[" + body + "]";
    return rc == 1;
}

bool research_queues(std::string& out) {
    if (!g_ready_research) { out = "{}"; return false; }
    int counts[3] = {0, 0, 0};
    char keys[3][96] = {{0}, {0}, {0}};
    int rc = research_queues_raw(counts, keys);
    if (rc != 1) { out = "{}"; return false; }
    static const char* names[3] = {"physics", "society", "engineering"};
    out = "{";
    for (int a = 0; a < 3; ++a) {
        char buf[200];
        snprintf(buf, sizeof buf, "%s\"%s\":{\"count\":%d,\"tech\":\"%s\"}", a ? "," : "", names[a], counts[a], keys[a]);
        out += buf;
    }
    out += "}";
    return true;
}

bool research(const std::string& key, std::string& out) {
    if (!g_ready_research) { out = "research action not available (signature missing)"; return false; }
    char msg[256];
    return finish(research_raw(key.c_str(), key.size(), msg, sizeof msg), msg, out, "research");
}

bool research_switch(const std::string& cancel_key, const std::string& key, bool dry, std::string& out) {
    if (!g_ready_research || !G.cancel_research_vtbl) { out = "research switch not available (signature missing)"; return false; }
    char msg[256];
    uint64_t before = commands::enqueue_count();
    int rc = research_switch_raw(cancel_key.c_str(), cancel_key.size(), key.c_str(), key.size(), dry, msg, sizeof msg);
    if (rc == 1 && !dry && commands::enqueue_count() < before + 2) { snprintf(msg, sizeof msg, "posted but the game did not enqueue both commands"); rc = 0; }
    return finish(rc, msg, out, dry ? nullptr : "research_switch");
}

bool automate_fleet(uint32_t fleet_id, const std::vector<std::string>& options, int32_t mode, std::string& out, bool dry) {
    if (!g_ready_automation) { out = "automation action not available (signature missing)"; return false; }
    if (options.empty() || options.size() > 16) { out = "need 1..16 automation options"; return false; }
    const char* opts[16];
    uint16_t flags = 0;
    for (size_t i = 0; i < options.size(); ++i) {
        uint16_t bit = automation_bit(options[i]);
        if (!bit) { out = "unknown automation option: " + options[i]; return false; }
        flags |= bit;
        opts[i] = options[i].c_str();
    }
    char msg[256];
    return finish(automation_raw(fleet_id, opts, static_cast<int>(options.size()), mode, flags, msg, sizeof msg, dry), msg, out,
                  "automate_fleet");
}

bool fleet_repair(uint32_t fleet_id, std::string& out, bool dry) {
    if (!g_ready_repair) { out = "fleet repair not available (signature missing)"; return false; }
    char msg[400];
    return finish(repair_raw(fleet_id, dry, msg, sizeof msg), msg, out, dry ? nullptr : "fleet_repair");
}

bool build_outpost(uint32_t fleet_id, uint32_t system_id, std::string& out, bool dry) {
    if (!g_ready_outpost) { out = "outpost action not available (signature missing)"; return false; }
    char msg[256];
    return finish(outpost_raw(fleet_id, system_id, dry, msg, sizeof msg), msg, out, dry ? nullptr : "build_outpost");
}

}  // namespace bridge::actions
