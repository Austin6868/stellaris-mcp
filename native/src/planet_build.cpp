// 星球建造：建区划 / 建建筑（CAddBuildableToQueueCommand）。照界面处理函数 sub_13337d0 / sub_16a36a0 的流程，
// 全部用游戏自己的函数造对象、校验（sub_bd48f0）、复制、投递；dry_run 只校验。见 signatures.h。
#include "planet_build.h"

#include <windows.h>

#include <cstdio>
#include <cstring>

#include "actions.h"
#include "commands.h"
#include "game.h"
#include "log.h"
#include "scan.h"
#include "signatures.h"

namespace bridge::planet_build {
namespace {

using AllocFn = void*(__fastcall*)(size_t);
using PostFn = uint64_t(__fastcall*)(void* cmd, uint8_t force);
using ValidateFn = uint8_t(__fastcall*)(void* cmd, void* unused);
using CopyFn = void*(__fastcall*)(void* dst, void* src);
using ExistingFn = void*(__fastcall*)(void* colony, void* zone, int slot, int category, uint32_t country);
using MakeCmdFn = void*(__fastcall*)(void* cmd, uint32_t country, void* colony, void* zone, void* btype, void* existing,
                                    uint8_t replace);
using OwnerFn = uint32_t*(__fastcall*)(void* self, void* tmp);
using DeleteFn = void(__fastcall*)(void* self, uint32_t flags);
using CostCheckFn = uint8_t(__fastcall*)(void* cmd, void* bundle, void* unused);
using CanBuildFn = uint8_t(__fastcall*)(void* btype, void* player, void* colony, void* zone, void* existing, uint8_t a,
                                        uint8_t b, void* c);
using MakeShipBuildableFn = void*(__fastcall*)(void** out, void* spec, void* design_ref);
using ObjFn = void(__fastcall*)(void* self);
using SetDesignFn = void(__fastcall*)(void* self, uint32_t design_id);
using SpecCopyFn = void*(__fastcall*)(void* dst, void* src);
using ColValidateFn = uint8_t(__fastcall*)(void* cmd, void* unused);
using CanColonizeFn = uint8_t(__fastcall*)(void* planet, void* player, void* reasons);
using GetPlannerFn = void*(__fastcall*)(void* player);
using PlannerHasFn = uint8_t(__fastcall*)(void* planner, void* planet);
using ReachableFn = uint8_t(__fastcall*)(void* obj);
using VGetFn = void*(__fastcall*)(void* self);
using SbSlotMakeFn = void*(__fastcall*)(void* cmd, uint32_t country, void* starbase, void* type, int slot);
using SbUpgradeMakeFn = void*(__fastcall*)(void* cmd, uint32_t country, void* starbase, void* level);
using SbPlatformMakeFn = void*(__fastcall*)(void* cmd, uint32_t country, void* starbase, void* unused, void* design_ref);
// Defense platform buildable (0x548) constructor: (this, starbase ID, design ref) - see signatures.h kPlatformBuildable.
using PlatformCtorFn = void*(__fastcall*)(void* self, uint32_t starbase_id, void* design_ref);

// Habitability as the UI shows it - see signatures.h kHabitability.
using HabitabilityFn = int64_t*(__fastcall*)(int64_t* out, void* species, void* planet, void* country, void* planet_class,
                                             void* breakdown, void* unused);

struct {
    HabitabilityFn habitability = nullptr;
    int planet_class_off = -1;
    void** species_tbl = nullptr;
    AllocFn alloc = nullptr;
    PostFn post = nullptr;
    ValidateFn validate = nullptr;
    CopyFn copy = nullptr;
    ExistingFn existing = nullptr;
    MakeCmdFn make_building_cmd = nullptr;
    const void* cmd_vtbl = nullptr;
    const void* district_vtbl = nullptr;
    const void* demolish_vtbl = nullptr;  // district demolish command (signatures.h kDistrictDemolishUi)
    void** planet_tbl = nullptr;
    void** colony_tbl = nullptr;
    void** zone_tbl = nullptr;
    void** district_db = nullptr;
    void** building_db = nullptr;
    // 校验函数 sub_bd48f0 内部：sub_bd4d20(&cmd, &资源包, 0) 做真正的检查，并把这一单的花费写进资源包
    CostCheckFn cost_check = nullptr;
    CanBuildFn can_build = nullptr;
    int building_category_off = -1;  // building type -> category, read from the kBuildingBuild / kBuildingAvailable matches
    void** resource_db = nullptr;
    const void* bundle_vtbl = nullptr;
    // 造船
    void** starbase_tbl = nullptr;
    void** design_tbl = nullptr;
    MakeShipBuildableFn make_ship_buildable = nullptr;
    const void* dr_tmp_vtbl = nullptr;
    const void* dr_vtbl = nullptr;
    ObjFn dr_ctor = nullptr;
    ObjFn dr_dtor = nullptr;
    void** dr_global_a = nullptr;
    void** dr_global_b = nullptr;
    const void* fleet_template_vtbl = nullptr;      // 减（0x264d898）
    const void* fleet_template_add_vtbl = nullptr;  // 加（0x264d7e0）
    // 殖民
    const void* colonize_vtbl = nullptr;
    ObjFn spec_ctor = nullptr;
    ObjFn spec_dtor = nullptr;
    SpecCopyFn spec_copy = nullptr;
    ColValidateFn colonize_validate = nullptr;
    void** colony_type_db = nullptr;
    CanColonizeFn can_colonize = nullptr;
    GetPlannerFn get_planner = nullptr;
    ReachableFn reachable = nullptr;
    // 恒星基地
    SbSlotMakeFn sb_module = nullptr;
    SbSlotMakeFn sb_building = nullptr;
    SbUpgradeMakeFn sb_upgrade = nullptr;
    SbPlatformMakeFn sb_platform = nullptr;
    PlatformCtorFn platform_ctor = nullptr;
    const void* army_buildable_vtbl = nullptr;
    const void* zone_buildable_vtbl = nullptr;
    const void* upgrade_buildable_vtbl = nullptr;
    const void* clear_blocker_vtbl = nullptr;
    void** zone_db = nullptr;
    void** army_db = nullptr;
    void** sb_module_db = nullptr;
    void** sb_building_db = nullptr;
    void** sb_level_db = nullptr;
    // 规划方向
    const void* desig_vtbl = nullptr;
    void** desig_default = nullptr;
    uint8_t(__fastcall* ct_potential)(void* ctype, void* scope) = nullptr;
    ObjFn scope_ctor = nullptr;
    ObjFn scope_dtor = nullptr;
    // build queue reorder / cancel: 0 remove, 1 to top, 2 up one, 3 down one, 4 to bottom
    const void* queue_vtbl[5] = {};
} G;
bool g_ready_district = false, g_ready_building = false, g_ready_ship = false, g_ready_queue = false;
bool g_ready_demolish = false;
void** g_district_candidate = nullptr;
void** g_building_candidates[16] = {};
int g_n_building_candidates = 0;
void** g_zone_candidates[16] = {};
int g_n_zone_candidates = 0;

bool db_first_name_starts(void** global, const char* prefix);

// 数据库要等游戏加载完才有内容：每次用之前补一次（已找到就不再找）
void ensure_dbs() {
    if (!G.district_db && g_district_candidate && db_first_name_starts(g_district_candidate, "district_"))
        G.district_db = g_district_candidate;
    for (int i = 0; !G.building_db && i < g_n_building_candidates; ++i)
        if (db_first_name_starts(g_building_candidates[i], "building_")) G.building_db = g_building_candidates[i];
    for (int i = 0; !G.zone_db && i < g_n_zone_candidates; ++i)
        if (db_first_name_starts(g_zone_candidates[i], "zone_")) G.zone_db = g_zone_candidates[i];
}

uint8_t* find_one(const char* name, const char* pat, int* hits_out = nullptr) {
    int hits = 0;
    uint8_t* p = scan::find(scan::main_text(), pat, &hits);
    bridge::log::write("sig %s: %d hit(s)", name, hits);
    if (hits_out) *hits_out = hits;
    return p;
}

// 通用 ID 表：表 +0x18 数据、+0x20 条数，每格 16 字节、+8 为对象指针；对象 +id_off 处是完整 ID
uint8_t* table_lookup(void** global, uint32_t id, int id_off) {
    auto* tbl = static_cast<uint8_t*>(*global);
    if (!tbl) return nullptr;
    uint32_t idx = id & 0xffffff;
    if (idx >= *reinterpret_cast<uint32_t*>(tbl + 0x20)) return nullptr;
    auto* base = *reinterpret_cast<uint8_t**>(tbl + 0x18);
    auto* e = *reinterpret_cast<uint8_t**>(base + idx * 16ull + 8);
    return (e && *reinterpret_cast<uint32_t*>(e + id_off) == id) ? e : nullptr;
}

// 数据库按名查找：+0x58 指针数组、+0x64 条数，每项 +0x20 名字 std::string
uint8_t* db_find(void** global, const char* key, size_t klen) {
    auto* db = static_cast<uint8_t*>(*global);
    if (!db) return nullptr;
    int n = *reinterpret_cast<int*>(db + 0x64);
    auto** arr = *reinterpret_cast<uint8_t***>(db + 0x58);
    if (!arr || n <= 0 || n > 20000) return nullptr;
    for (int i = 0; i < n; ++i) {
        uint8_t* t = arr[i];
        if (!t) continue;
        uint64_t size = *reinterpret_cast<uint64_t*>(t + 0x30);
        uint64_t cap = *reinterpret_cast<uint64_t*>(t + 0x38);
        if (size != klen) continue;
        const char* s = cap >= 16 ? *reinterpret_cast<const char**>(t + 0x20) : reinterpret_cast<const char*>(t + 0x20);
        if (memcmp(s, key, klen) == 0) return t;
    }
    return nullptr;
}

bool db_first_name_starts(void** global, const char* prefix) {
    __try {
        auto* db = static_cast<uint8_t*>(*global);
        if (!db) return false;
        int n = *reinterpret_cast<int*>(db + 0x64);
        auto** arr = *reinterpret_cast<uint8_t***>(db + 0x58);
        if (!arr || n <= 0 || n > 20000 || !arr[0]) return false;
        uint8_t* t = arr[0];
        uint64_t size = *reinterpret_cast<uint64_t*>(t + 0x30);
        uint64_t cap = *reinterpret_cast<uint64_t*>(t + 0x38);
        const char* s = cap >= 16 ? *reinterpret_cast<const char**>(t + 0x20) : reinterpret_cast<const char*>(t + 0x20);
        size_t pl = strlen(prefix);
        return size >= pl && memcmp(s, prefix, pl) == 0;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return false;
    }
}

void fill_header(uint8_t* c, const void* vtbl) {
    memset(c, 0, 0x30);
    *reinterpret_cast<const void**>(c) = vtbl;
    *reinterpret_cast<int32_t*>(c + 0x08) = -1;
    *reinterpret_cast<uint32_t*>(c + 0x10) = 0xffff0000u;
}

void delete_obj(void* o) {
    if (o) (*reinterpret_cast<DeleteFn*>(*reinterpret_cast<void***>(o)))(o, 1);
}

// 星球子对象（句柄解析结果）+ 所有者 + 殖民地 ID + 队列 ID
struct PlanetInfo {
    uint8_t* sub = nullptr;
    uint32_t owner = 0, colony_id = 0, queue_id = 0;
};

int planet_info_raw(uint32_t planet_id, PlanetInfo* pi, char* msg, size_t cap) {
    uint8_t* e = table_lookup(G.planet_tbl, planet_id, 0x18);
    if (!e) { snprintf(msg, cap, "no such planet %u", planet_id); return 0; }
    pi->sub = e + 0x20;
    pi->colony_id = *reinterpret_cast<uint32_t*>(pi->sub + 0xc0);
    pi->queue_id = *reinterpret_cast<uint32_t*>(pi->sub + 0xc4);
    uint8_t tmp[16] = {};
    auto get_owner = reinterpret_cast<OwnerFn>((*reinterpret_cast<void***>(pi->sub))[0x58 / 8]);
    pi->owner = *get_owner(pi->sub, tmp);
    if (pi->colony_id == 0xffffffff) { snprintf(msg, cap, "planet %u is not colonized", planet_id); return 0; }
    return 1;
}

// 照 sub_bd48f0 造资源包，调 sub_bd4d20：返回游戏的校验结果，并把花费（定点 ×100000，按资源数据库顺序）写进 cost。
// cost_n = 资源种数（0 = 拿不到花费，此时退回直接调 validate）。
// 最近一次校验的拒绝原因（校验第 3 参 = 原因收集对象 PdxString，同其他命令；2026-11-30 加，换建时游戏不给花费以外的原因才发现）
char g_why[1500];

bool validate_with_cost(uint8_t* cmd, int64_t* cost, int* cost_n) {
    *cost_n = 0;
    g_why[0] = 0;
    if (!G.cost_check || !G.resource_db || !G.bundle_vtbl) return G.validate(cmd, nullptr) != 0;
    auto* db = static_cast<uint8_t*>(*G.resource_db);
    int n = db ? *reinterpret_cast<int*>(db + 0x64) : 0;
    if (n <= 0 || n > 64) return G.validate(cmd, nullptr) != 0;
    alignas(16) int64_t buf[64] = {};
    alignas(16) uint8_t b[0x40] = {};
    *reinterpret_cast<void**>(b + 0x00) = b + 0x08;
    *reinterpret_cast<void**>(b + 0x08) = buf;
    *reinterpret_cast<int*>(b + 0x10) = n;
    *reinterpret_cast<int*>(b + 0x14) = n;
    *reinterpret_cast<void**>(b + 0x18) = b + 0x20;
    *reinterpret_cast<const void**>(b + 0x20) = G.bundle_vtbl;
    *reinterpret_cast<void**>(b + 0x28) = buf;
    *reinterpret_cast<int*>(b + 0x30) = n;
    alignas(16) uint8_t rs[game::kPdxStringSize];
    game::pdx_string_make(rs, "");
    bool ok = G.cost_check(cmd, b, rs) != 0;
    game::pdx_string_plain(rs, g_why, sizeof g_why);
    game::pdx_string_free(rs);
    for (int i = 0; i < n; ++i) cost[i] = buf[i];
    *cost_n = n;
    return ok;
}

// 把花费和库存写成 "minerals 480.00 (have 85.90)" 这样的说明；shortfall_only = 只列付不起的
void describe_cost(const int64_t* cost, int n, bool shortfall_only, char* out, size_t cap) {
    int64_t stock[64];
    char names[64][32];
    int sn = actions::player_stockpile(stock, names, 64);
    size_t used = 0;
    out[0] = 0;
    for (int i = 0; i < n && i < sn; ++i) {
        if (cost[i] <= 0) continue;
        if (shortfall_only && stock[i] >= cost[i]) continue;
        int w = snprintf(out + used, cap - used, "%s%s %.2f (have %.2f)", used ? ", " : "", names[i], cost[i] / 100000.0,
                         stock[i] / 100000.0);
        if (w < 0 || static_cast<size_t>(w) >= cap - used) break;
        used += w;
    }
}

// rc: 1 = 已投递 / dry_run 时游戏校验通过；0 = 拒绝；-1 = 异常
int district_raw(uint32_t planet_id, const char* key, size_t klen, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        PlanetInfo pi{};
        if (!planet_info_raw(planet_id, &pi, msg, cap)) return 0;
        if (pi.owner != player) { snprintf(msg, cap, "planet %u is not ours (owner %u)", planet_id, pi.owner); return 0; }
        ensure_dbs();
        if (!G.district_db) { snprintf(msg, cap, "district database not loaded yet"); return 0; }
        uint8_t* dtype = db_find(G.district_db, key, klen);
        if (!dtype) { snprintf(msg, cap, "unknown district type"); return 0; }
        auto* b = static_cast<uint8_t*>(G.alloc(0x18));
        *reinterpret_cast<const void**>(b) = G.district_vtbl;
        *reinterpret_cast<void**>(b + 8) = dtype;
        *reinterpret_cast<uint32_t*>(b + 0x10) = pi.colony_id;
        alignas(16) uint8_t c[0x30];
        fill_header(c, G.cmd_vtbl);
        *reinterpret_cast<void**>(c + 0x20) = b;
        *reinterpret_cast<uint32_t*>(c + 0x28) = pi.owner;
        *reinterpret_cast<uint32_t*>(c + 0x2c) = pi.queue_id;
        int rc;
        int64_t cost[64];
        int cn = 0;
        char cs[256];
        if (!validate_with_cost(c, cost, &cn)) {
            describe_cost(cost, cn, true, cs, sizeof cs);
            if (cs[0]) snprintf(msg, cap, "not enough resources: %s%s%s", cs, g_why[0] ? " | " : "", g_why);
            else snprintf(msg, cap, "game rejected the district: %s", g_why[0] ? g_why : "(no reason text) not allowed here");
            rc = 0;
        } else if (dry) {
            describe_cost(cost, cn, false, cs, sizeof cs);
            snprintf(msg, cap, "game accepts this district order; cost: %s", cs[0] ? cs : "?");
            rc = 1;
        } else {
            void* heap = G.alloc(0x30);
            G.copy(heap, c);
            G.post(heap, 0);
            snprintf(msg, cap, "district queued on planet %u (queue %u)", planet_id, pi.queue_id);
            rc = 1;
        }
        delete_obj(b);
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception 0x%08lX", GetExceptionCode());
        return -1;
    }
}

// Demolish one level of a district: the same command the planet view's demolish button posts after its confirmation
// dialog (signatures.h kDistrictDemolishUi). The game's validator checks neither ownership nor a null type, so both are
// checked here first. The command is plain data (no buildable object), so there is nothing to construct or free.
// rc: 1 = posted / dry run accepted by the game; 0 = refused; -1 = exception
using DemolishValidateFn = bool(__fastcall*)(void* cmd);
int demolish_district_raw(uint32_t planet_id, const char* key, size_t klen, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        PlanetInfo pi{};
        if (!planet_info_raw(planet_id, &pi, msg, cap)) return 0;
        if (pi.owner != player) { snprintf(msg, cap, "planet %u is not ours (owner %u)", planet_id, pi.owner); return 0; }
        ensure_dbs();
        if (!G.district_db) { snprintf(msg, cap, "district database not loaded yet"); return 0; }
        uint8_t* dtype = db_find(G.district_db, key, klen);
        if (!dtype) { snprintf(msg, cap, "unknown district type"); return 0; }
        alignas(16) uint8_t c[0x30];
        fill_header(c, G.demolish_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = pi.colony_id;
        *reinterpret_cast<void**>(c + 0x28) = dtype;
        auto validate = reinterpret_cast<DemolishValidateFn>(reinterpret_cast<void* const*>(G.demolish_vtbl)[8]);  // slot 0x40
        if (!validate || !validate(c)) {
            snprintf(msg, cap, "game rejected the demolish: planet %u has no %.*s", planet_id, static_cast<int>(klen), key);
            return 0;
        }
        if (dry) {
            snprintf(msg, cap, "game accepts demolishing one %.*s on planet %u", static_cast<int>(klen), key, planet_id);
            return 1;
        }
        void* heap = G.alloc(0x30);  // the UI helper fills a fresh 0x30 block with these same bytes
        memcpy(heap, c, 0x30);
        G.post(heap, 0);
        snprintf(msg, cap, "demolish of one %.*s posted on planet %u", static_cast<int>(klen), key, planet_id);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception 0x%08lX", GetExceptionCode());
        return -1;
    }
}

int building_raw(uint32_t planet_id, uint32_t zone_id, const char* key, size_t klen, uint32_t player, bool dry, char* msg,
                 size_t cap, int slot) {
    __try {
        PlanetInfo pi{};
        if (!planet_info_raw(planet_id, &pi, msg, cap)) return 0;
        if (pi.owner != player) { snprintf(msg, cap, "planet %u is not ours (owner %u)", planet_id, pi.owner); return 0; }
        uint8_t* colony = table_lookup(G.colony_tbl, pi.colony_id, 0x10);
        if (!colony) { snprintf(msg, cap, "colony %u not found", pi.colony_id); return 0; }
        uint8_t* zone = table_lookup(G.zone_tbl, zone_id, 0x8);
        if (!zone) { snprintf(msg, cap, "no such zone %u", zone_id); return 0; }
        ensure_dbs();
        if (!G.building_db) { snprintf(msg, cap, "building database not loaded yet"); return 0; }
        uint8_t* btype = db_find(G.building_db, key, klen);
        if (!btype) { snprintf(msg, cap, "unknown building type"); return 0; }
        int category = *reinterpret_cast<int*>(btype + G.building_category_off);
        // 界面 sub_16a36a0：existing = sub_ef3990(殖民地, 区域, 槽位, 类别, 国家)，替换标志 = 槽位 != -1（点已有建筑 → 替换）
        void* existing = G.existing(colony, zone, slot, category, pi.owner);
        // 界面建造列表的过滤（sub_169f320）：不在列表里的不让建
        if (!G.can_build(btype, actions::player_object(), colony, zone, existing, 1, 0, nullptr)) {
            snprintf(msg, cap, "building not available in this district (the game's build list would not offer it)");
            return 0;
        }
        alignas(16) uint8_t c[0x30];
        memset(c, 0, sizeof c);
        G.make_building_cmd(c, pi.owner, colony, zone, btype, existing, 0);  // 第 7 参是"升级"（传 1 报 "Building cannot be upgraded in this way"）
        void* b = *reinterpret_cast<void**>(c + 0x20);
        int rc;
        int64_t cost[64];
        int cn = 0;
        if (*reinterpret_cast<const void**>(c) != G.cmd_vtbl || !b) {
            snprintf(msg, cap, "could not build the order object");
            rc = 0;
        } else if (!validate_with_cost(c, cost, &cn)) {
            char cs[256];
            describe_cost(cost, cn, true, cs, sizeof cs);
            if (cs[0]) snprintf(msg, cap, "not enough resources: %s%s%s", cs, g_why[0] ? " | " : "", g_why);
            else snprintf(msg, cap, "game rejected the building: %s", g_why[0] ? g_why : "(no reason text) no suitable free slot / not allowed");
            rc = 0;
        } else if (dry) {
            char cs[256];
            describe_cost(cost, cn, false, cs, sizeof cs);
            snprintf(msg, cap, "game accepts this building order; cost: %s", cs[0] ? cs : "?");
            rc = 1;
        } else {
            void* heap = G.alloc(0x30);
            G.copy(heap, c);
            G.post(heap, 0);
            snprintf(msg, cap, "building queued on planet %u zone %u (queue %u)", planet_id, zone_id,
                     *reinterpret_cast<uint32_t*>(c + 0x2c));
            rc = 1;
        }
        delete_obj(b);
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception 0x%08lX", GetExceptionCode());
        return -1;
    }
}

// 异常过滤：记下出错指令地址（RVA）和访问地址，便于定位
uintptr_t g_fault_rva = 0, g_fault_addr = 0;
int record_fault(EXCEPTION_POINTERS* ep) {
    auto base = reinterpret_cast<uintptr_t>(GetModuleHandleW(nullptr));
    auto at = reinterpret_cast<uintptr_t>(ep->ExceptionRecord->ExceptionAddress);
    g_fault_rva = at - base;
    g_fault_addr = ep->ExceptionRecord->NumberParameters >= 2 ? ep->ExceptionRecord->ExceptionInformation[1] : 0;
    void* frames[12] = {};
    USHORT n = RtlCaptureStackBackTrace(0, 12, frames, nullptr);
    char buf[400];
    size_t used = 0;
    for (USHORT i = 0; i < n && used < sizeof buf - 24; ++i) {
        auto f = reinterpret_cast<uintptr_t>(frames[i]);
        used += snprintf(buf + used, sizeof buf - used, " 0x%llx", (unsigned long long)(f >= base && f < base + 0x10000000 ? f - base : f));
    }
    bridge::log::write("ship_raw fault at rva 0x%llx, stack:%s", (unsigned long long)g_fault_rva, buf);
    return EXCEPTION_EXECUTE_HANDLER;
}

// 舰队模板加船：在命令里就地构造设计引用（同 ship_raw），校验（带原因）→ 克隆投递 → 析构栈上的设计引用
int fleet_template_raw(uint32_t template_id, uint32_t design_id, int count, bool remove, uint32_t player, bool dry, char* msg, size_t cap) {
    int stage = 0;
    __try {
        if (!table_lookup(G.design_tbl, design_id, 0x10)) { snprintf(msg, cap, "no such ship design %u", design_id); return 0; }
        alignas(16) uint8_t c[0x570];
        memset(c, 0, sizeof c);
        fill_header(c, remove ? G.fleet_template_vtbl : G.fleet_template_add_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = template_id;
        uint8_t* d = c + 0x28;
        *reinterpret_cast<const void**>(d) = G.dr_tmp_vtbl;
        stage = 1;
        G.dr_ctor(d + 0x10);
        *reinterpret_cast<void**>(d + 0x520) = *G.dr_global_a;
        *reinterpret_cast<uint64_t*>(d + 0x528) = 0;
        *reinterpret_cast<void**>(d + 0x478) = *G.dr_global_b;
        *reinterpret_cast<const void**>(d) = G.dr_vtbl;
        *reinterpret_cast<uint64_t*>(d + 0x530) = ~0ull;
        auto set_design = reinterpret_cast<SetDesignFn>((*reinterpret_cast<void***>(d))[0x20 / 8]);
        stage = 2;
        set_design(d, design_id);
        if (remove) {
            c[0x560] = 1;
            *reinterpret_cast<int32_t*>(c + 0x564) = count;
        } else {
            *reinterpret_cast<uint32_t*>(c + 0x560) = player;
            c[0x564] = 1;
            *reinterpret_cast<int32_t*>(c + 0x568) = count;
        }
        stage = 3;
        alignas(16) uint8_t rs[game::kPdxStringSize];
        game::pdx_string_make(rs, "");
        void** vt = *reinterpret_cast<void***>(c);
        bool ok = reinterpret_cast<ValidateFn>(vt[0x40 / 8])(c, rs) != 0;
        char why[1500];
        game::pdx_string_plain(rs, why, sizeof why);
        game::pdx_string_free(rs);
        int rc;
        if (!ok) {
            snprintf(msg, cap, "game rejected the fleet template change: %s", why[0] ? why : "(no reason text)");
            rc = 0;
        } else if (dry) {
            snprintf(msg, cap, "game accepts %s %d x design %u %s fleet template %u", remove ? "removing" : "adding", count, design_id,
                     remove ? "from" : "to", template_id);
            rc = 1;
        } else {
            stage = 4;
            void* heap = reinterpret_cast<void*(__fastcall*)(void*)>(vt[0x60 / 8])(c);
            if (heap) G.post(heap, 0);
            snprintf(msg, cap, heap ? "%s %d x design %u, fleet template %u" : "clone failed", remove ? "removed" : "added", count, design_id,
                     template_id);
            rc = heap ? 1 : 0;
        }
        stage = 9;
        G.dr_dtor(d + 0x10);
        return rc;
    } __except (record_fault(GetExceptionInformation())) {
        snprintf(msg, cap, "exception at stage %d, rva 0x%llx", stage, (unsigned long long)g_fault_rva);
        return -1;
    }
}

int ship_raw(uint32_t starbase_id, uint32_t design_id, uint32_t player, bool dry, char* msg, size_t cap) {
    int stage = 0;
    __try {
        uint8_t* sb = table_lookup(G.starbase_tbl, starbase_id, 0x8);
        if (!sb) { snprintf(msg, cap, "no such starbase %u", starbase_id); return 0; }
        if (!table_lookup(G.design_tbl, design_id, 0x10)) { snprintf(msg, cap, "no such ship design %u", design_id); return 0; }
        // 设计引用对象：照 sub_296fc0 在栈上构造，再用它自己的 vtbl[0x20] 设设计 ID
        alignas(16) uint8_t d[0x540];
        memset(d, 0, sizeof d);
        *reinterpret_cast<const void**>(d) = G.dr_tmp_vtbl;
        stage = 1;
        G.dr_ctor(d + 0x10);
        *reinterpret_cast<void**>(d + 0x520) = *G.dr_global_a;
        *reinterpret_cast<uint64_t*>(d + 0x528) = 0;
        *reinterpret_cast<void**>(d + 0x478) = *G.dr_global_b;
        *reinterpret_cast<const void**>(d) = G.dr_vtbl;
        *reinterpret_cast<uint64_t*>(d + 0x530) = ~0ull;
        auto set_design = reinterpret_cast<SetDesignFn>((*reinterpret_cast<void***>(d))[0x20 / 8]);
        stage = 2;
        set_design(d, design_id);
        // 参数 = "建造地点"引用 {u32 ID, u8 类型, u8 标志, u64}：类型 1 星球 / 2 恒星基地 / 3、4 其他（sub_f55ac0 / sub_f55900 解析；
        // 传 -1 会让算花费时取到空指针而访问冲突——2026-11-29 实测）。从恒星基地造：{恒星基地 ID, 2}。
        alignas(16) uint8_t spec[0x18] = {};
        *reinterpret_cast<uint32_t*>(spec) = starbase_id;
        spec[4] = 2;
        void* b = nullptr;
        stage = 3;
        G.make_ship_buildable(&b, spec, d);
        stage = 4;
        int rc;
        int64_t cost[64];
        int cn = 0;
        char cs[256];
        if (!b) {
            snprintf(msg, cap, "the game could not make a ship order from this design");
            rc = 0;
        } else {
            alignas(16) uint8_t c[0x30];
            fill_header(c, G.cmd_vtbl);
            *reinterpret_cast<void**>(c + 0x20) = b;
            *reinterpret_cast<uint32_t*>(c + 0x28) = player;
            *reinterpret_cast<uint32_t*>(c + 0x2c) = *reinterpret_cast<uint32_t*>(sb + 0x884);
            stage = 5;
            if (!validate_with_cost(c, cost, &cn)) {
                stage = 6;
                describe_cost(cost, cn, true, cs, sizeof cs);
                if (cs[0]) snprintf(msg, cap, "not enough resources: %s%s%s", cs, g_why[0] ? " | " : "", g_why);
                else snprintf(msg, cap, "game rejected the ship (not our starbase / no shipyard / design not buildable here)");
                rc = 0;
            } else if (dry) {
                describe_cost(cost, cn, false, cs, sizeof cs);
                snprintf(msg, cap, "game accepts this ship order; cost: %s", cs[0] ? cs : "?");
                rc = 1;
            } else {
                void* heap = G.alloc(0x30);
                G.copy(heap, c);
                G.post(heap, 0);
                snprintf(msg, cap, "ship queued at starbase %u (queue %u)", starbase_id, *reinterpret_cast<uint32_t*>(c + 0x2c));
                rc = 1;
            }
            delete_obj(b);
        }
        stage = 9;
        G.dr_dtor(d + 0x10);
        return rc;
    } __except (record_fault(GetExceptionInformation())) {
        snprintf(msg, cap, "exception at stage %d, rva 0x%llx, address 0x%llx", stage, (unsigned long long)g_fault_rva,
                 (unsigned long long)g_fault_addr);
        return -1;
    }
}

// Read only. rc: 1 = *value filled, 0 = refused, -1 = exception.
int habitability_raw(uint32_t planet_id, uint32_t species_id, uint32_t player, int64_t* value, char* msg, size_t cap) {
    __try {
        uint8_t* pe = table_lookup(G.planet_tbl, planet_id, 0x18);
        if (!pe) { snprintf(msg, cap, "no such planet"); return 0; }
        uint8_t* sp = table_lookup(G.species_tbl, species_id, 0x10);
        if (!sp) { snprintf(msg, cap, "no such species"); return 0; }
        auto* me = static_cast<uint8_t*>(actions::player_object());
        if (!me || *reinterpret_cast<uint32_t*>(me + 0x20) != player) { snprintf(msg, cap, "no player country"); return 0; }
        uint8_t* planet = pe + 0x20;
        void* cls = *reinterpret_cast<void**>(planet + G.planet_class_off);
        if (!cls) { snprintf(msg, cap, "planet has no class"); return 0; }
        *value = 0;
        G.habitability(value, sp, planet, me, cls, nullptr, nullptr);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception 0x%lx", GetExceptionCode());
        return -1;
    }
}

// rc：1 = 已投递 / dry_run 时游戏校验通过；0 = 拒绝；-1 = 异常
int colonize_raw(uint32_t planet_id, uint32_t species_id, uint32_t design_id, uint32_t starbase_id, const char* ctype,
                 size_t ctlen, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        uint8_t* pe = table_lookup(G.planet_tbl, planet_id, 0x18);
        if (!pe) { snprintf(msg, cap, "no such planet %u", planet_id); return 0; }
        // 界面的把关（殖民命令自己的校验很宽松，见 signatures.h）
        if (*reinterpret_cast<uint32_t*>(pe + 0x20 + 0xc0) != 0xffffffffu) {
            snprintf(msg, cap, "planet %u is already colonized", planet_id);
            return 0;
        }
        void* me = actions::player_object();
        if (!G.can_colonize(pe, me, nullptr)) {
            snprintf(msg, cap, "game says we cannot colonize planet %u (not habitable for us / not in our borders / blocked)", planet_id);
            return 0;
        }
        if (void* planner = G.get_planner(me)) {
            auto has = reinterpret_cast<PlannerHasFn>((*reinterpret_cast<void***>(planner))[0x98 / 8]);
            if (has(planner, pe)) { snprintf(msg, cap, "planet %u is already in our expansion plan", planet_id); return 0; }
        }
        // 可达性：界面 sub_1477f10 里它只往 tooltip 加一行 EXPANSION_PLANNER_TARGET_UNREACHABLE_CURRENTLY，不影响返回值
        // （返回值只看已在计划中 + 命令校验）。2026-12-01：建成的栖息地（Sol 6084）这里一直报不可达，界面照样给 Colonize 按钮。
        // 所以只当警告。
        bool unreachable = false;
        {
            uint8_t* o = pe + 0x20;
            auto vget = reinterpret_cast<VGetFn>((*reinterpret_cast<void***>(o))[0x80 / 8]);
            unreachable = !G.reachable(vget(o));
        }
        const char* warn = unreachable ? " | warning: game marks the target 'currently unreachable' (tooltip only; the UI still allows it)" : "";
        uint8_t* sb = table_lookup(G.starbase_tbl, starbase_id, 0x8);
        if (!sb) { snprintf(msg, cap, "no such starbase %u", starbase_id); return 0; }
        if (!table_lookup(G.design_tbl, design_id, 0x10)) { snprintf(msg, cap, "no such ship design %u", design_id); return 0; }
        uint8_t* ct = nullptr;
        if (ctlen) {
            ct = db_find(G.colony_type_db, ctype, ctlen);
            if (!ct) { snprintf(msg, cap, "unknown colony designation"); return 0; }
        }
        alignas(16) uint8_t spec[0x640];
        memset(spec, 0, sizeof spec);
        G.spec_ctor(spec);
        if (ct) *reinterpret_cast<void**>(spec + 0x10) = ct;  // 不传 = 构造函数默认（界面"自动规划"）
        *reinterpret_cast<uint32_t*>(spec + 0x18) = species_id;
        auto set_design = reinterpret_cast<SetDesignFn>((*reinterpret_cast<void***>(spec + 0x20))[0x20 / 8]);
        set_design(spec + 0x20, design_id);
        *reinterpret_cast<uint32_t*>(spec + 0x558) = *reinterpret_cast<uint32_t*>(sb + 0x884);
        *reinterpret_cast<uint32_t*>(spec + 0x560) = planet_id;
        alignas(16) uint8_t c[0x640];
        memset(c, 0, sizeof c);
        fill_header(c, G.colonize_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = player;
        G.spec_copy(c + 0x28, spec);
        int rc;
        // The validator's 2nd argument is the reason collector (passed on to the cost / build-queue checks, v4.6.1
        // sub_793210): give it a PdxString so the game's own reason comes back (minister 2349: two finished habitats
        // refused with only the generic text).
        alignas(16) uint8_t rs[game::kPdxStringSize];
        game::pdx_string_make(rs, "");
        bool valid = G.colonize_validate(c, rs) != 0;
        char why[1500];
        game::pdx_string_plain(rs, why, sizeof why);
        game::pdx_string_free(rs);
        if (!valid) {
            snprintf(msg, cap, "game rejected the colonization: %s", why[0] ? why :
                     "(no reason text) planet not colonizable by this species / not in our borders / already targeted / "
                     "design not a colony ship / cannot afford");
            rc = 0;
        } else if (dry) {
            snprintf(msg, cap, "game accepts colonizing planet %u (colony ship design %u from starbase %u)%s", planet_id, design_id,
                     starbase_id, warn);
            rc = 1;
        } else {
            auto* heap = static_cast<uint8_t*>(G.alloc(0x608));
            fill_header(heap, G.colonize_vtbl);
            memset(heap + 0x20, 0, 8);
            *reinterpret_cast<uint32_t*>(heap + 0x20) = player;
            G.spec_copy(heap + 0x28, c + 0x28);
            G.post(heap, 0);
            snprintf(msg, cap, "colonization of planet %u ordered (colony ship queued at starbase %u)%s", planet_id, starbase_id, warn);
            rc = 1;
        }
        G.spec_dtor(c + 0x28);
        G.spec_dtor(spec);
        return rc;
    } __except (record_fault(GetExceptionInformation())) {
        snprintf(msg, cap, "exception at rva 0x%llx", (unsigned long long)g_fault_rva);
        return -1;
    }
}

int army_raw(uint32_t planet_id, const char* key, size_t klen, uint32_t species_id, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        PlanetInfo pi{};
        if (!planet_info_raw(planet_id, &pi, msg, cap)) return 0;
        if (pi.owner != player) { snprintf(msg, cap, "planet %u is not ours (owner %u)", planet_id, pi.owner); return 0; }
        uint8_t* col = table_lookup(G.colony_tbl, pi.colony_id, 0x10);
        if (!col) { snprintf(msg, cap, "planet %u has no colony", planet_id); return 0; }
        uint8_t* at = db_find(G.army_db, key, klen);
        if (!at) { snprintf(msg, cap, "unknown army type"); return 0; }
        // 队列（照 sub_1347050）
        uint32_t queue = *reinterpret_cast<uint32_t*>(col + 0xc0);
        if (uint8_t* y = *reinterpret_cast<uint8_t**>(pi.sub + 0x128))
            if ((*reinterpret_cast<uint32_t*>(y + 0x648) >> 18) & 1) queue = pi.queue_id;
        auto* bb = static_cast<uint8_t*>(G.alloc(0x28));
        memset(bb, 0, 0x28);
        *reinterpret_cast<const void**>(bb + 0x00) = G.army_buildable_vtbl;
        *reinterpret_cast<void**>(bb + 0x08) = at;
        *reinterpret_cast<uint32_t*>(bb + 0x10) = species_id;
        *reinterpret_cast<uint32_t*>(bb + 0x18) = pi.colony_id;
        *reinterpret_cast<int32_t*>(bb + 0x20) = -1;
        alignas(16) uint8_t c[0x30];
        fill_header(c, G.cmd_vtbl);
        *reinterpret_cast<void**>(c + 0x20) = bb;
        *reinterpret_cast<uint32_t*>(c + 0x28) = player;
        *reinterpret_cast<uint32_t*>(c + 0x2c) = queue;
        int rc;
        int64_t cost[64];
        int cn = 0;
        char cs[256];
        if (!validate_with_cost(c, cost, &cn)) {
            describe_cost(cost, cn, true, cs, sizeof cs);
            if (cs[0]) snprintf(msg, cap, "not enough resources: %s%s%s", cs, g_why[0] ? " | " : "", g_why);
            else {
                alignas(16) uint8_t rs[game::kPdxStringSize];
                char why[1500];
                game::pdx_string_make(rs, "");
                G.validate(c, rs);
                game::pdx_string_plain(rs, why, sizeof why);
                game::pdx_string_free(rs);
                snprintf(msg, cap, "game rejected the army: %s", why[0] ? why : "(no reason text)");
            }
            rc = 0;
        } else if (dry) {
            describe_cost(cost, cn, false, cs, sizeof cs);
            snprintf(msg, cap, "game accepts recruiting this army; cost: %s", cs[0] ? cs : "?");
            rc = 1;
        } else {
            void* heap = G.alloc(0x30);
            G.copy(heap, c);
            G.post(heap, 0);
            snprintf(msg, cap, "army queued on planet %u (queue %u)", planet_id, queue);
            rc = 1;
        }
        delete_obj(bb);
        return rc;
    } __except (record_fault(GetExceptionInformation())) {
        snprintf(msg, cap, "exception at rva 0x%llx", (unsigned long long)g_fault_rva);
        return -1;
    }
}

int zone_raw(uint32_t planet_id, uint32_t district_id, uint32_t slot_id, const char* key, size_t klen, uint32_t player, bool dry,
             char* msg, size_t cap) {
    __try {
        PlanetInfo pi{};
        if (!planet_info_raw(planet_id, &pi, msg, cap)) return 0;
        if (pi.owner != player) { snprintf(msg, cap, "planet %u is not ours (owner %u)", planet_id, pi.owner); return 0; }
        uint8_t* zt = db_find(G.zone_db, key, klen);
        if (!zt) { snprintf(msg, cap, "unknown zone type"); return 0; }
        auto* bb = static_cast<uint8_t*>(G.alloc(0x20));
        memset(bb, 0, 0x20);
        *reinterpret_cast<const void**>(bb + 0x00) = G.zone_buildable_vtbl;
        *reinterpret_cast<void**>(bb + 0x08) = zt;
        *reinterpret_cast<uint32_t*>(bb + 0x10) = pi.colony_id;
        *reinterpret_cast<uint32_t*>(bb + 0x14) = district_id;
        *reinterpret_cast<uint32_t*>(bb + 0x18) = slot_id;
        alignas(16) uint8_t c[0x30];
        fill_header(c, G.cmd_vtbl);
        *reinterpret_cast<void**>(c + 0x20) = bb;
        *reinterpret_cast<uint32_t*>(c + 0x28) = player;
        *reinterpret_cast<uint32_t*>(c + 0x2c) = pi.queue_id;
        int rc;
        int64_t cost[64];
        int cn = 0;
        char cs[256];
        if (!validate_with_cost(c, cost, &cn)) {
            describe_cost(cost, cn, true, cs, sizeof cs);
            if (cs[0]) snprintf(msg, cap, "not enough resources: %s%s%s", cs, g_why[0] ? " | " : "", g_why);
            else {
                alignas(16) uint8_t rs[game::kPdxStringSize];
                char why[1500];
                game::pdx_string_make(rs, "");
                G.validate(c, rs);
                game::pdx_string_plain(rs, why, sizeof why);
                game::pdx_string_free(rs);
                snprintf(msg, cap, "game rejected the zone: %s", why[0] ? why : "(no reason text)");
            }
            rc = 0;
        } else if (dry) {
            describe_cost(cost, cn, false, cs, sizeof cs);
            snprintf(msg, cap, "game accepts this zone; cost: %s", cs[0] ? cs : "?");
            rc = 1;
        } else {
            void* heap = G.alloc(0x30);
            G.copy(heap, c);
            G.post(heap, 0);
            snprintf(msg, cap, "zone queued on planet %u (district %u slot %u)", planet_id, district_id, slot_id);
            rc = 1;
        }
        delete_obj(bb);
        return rc;
    } __except (record_fault(GetExceptionInformation())) {
        snprintf(msg, cap, "exception at rva 0x%llx", (unsigned long long)g_fault_rva);
        return -1;
    }
}

int clear_blocker_raw(uint32_t planet_id, uint32_t deposit_id, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        PlanetInfo pi{};
        if (!planet_info_raw(planet_id, &pi, msg, cap)) return 0;
        if (pi.owner != player) { snprintf(msg, cap, "planet %u is not ours (owner %u)", planet_id, pi.owner); return 0; }
        auto* bb = static_cast<uint8_t*>(G.alloc(0x18));
        memset(bb, 0, 0x18);
        *reinterpret_cast<const void**>(bb + 0x00) = G.clear_blocker_vtbl;
        *reinterpret_cast<uint32_t*>(bb + 0x08) = deposit_id;
        *reinterpret_cast<uint32_t*>(bb + 0x0c) = pi.colony_id;
        alignas(16) uint8_t c[0x30];
        fill_header(c, G.cmd_vtbl);
        *reinterpret_cast<void**>(c + 0x20) = bb;
        *reinterpret_cast<uint32_t*>(c + 0x28) = player;
        *reinterpret_cast<uint32_t*>(c + 0x2c) = pi.queue_id;
        int rc;
        int64_t cost[64];
        int cn = 0;
        char cs[256];
        if (!validate_with_cost(c, cost, &cn)) {
            describe_cost(cost, cn, true, cs, sizeof cs);
            if (cs[0]) snprintf(msg, cap, "not enough resources: %s%s%s", cs, g_why[0] ? " | " : "", g_why);
            else {
                alignas(16) uint8_t rs[game::kPdxStringSize];
                char why[1500];
                game::pdx_string_make(rs, "");
                G.validate(c, rs);
                game::pdx_string_plain(rs, why, sizeof why);
                game::pdx_string_free(rs);
                snprintf(msg, cap, "game rejected clearing the blocker: %s", why[0] ? why : "(no reason text)");
            }
            rc = 0;
        } else if (dry) {
            describe_cost(cost, cn, false, cs, sizeof cs);
            snprintf(msg, cap, "game accepts clearing this blocker; cost: %s", cs[0] ? cs : "?");
            rc = 1;
        } else {
            void* heap = G.alloc(0x30);
            G.copy(heap, c);
            G.post(heap, 0);
            snprintf(msg, cap, "clearing of deposit %u queued on planet %u", deposit_id, planet_id);
            rc = 1;
        }
        delete_obj(bb);
        return rc;
    } __except (record_fault(GetExceptionInformation())) {
        snprintf(msg, cap, "exception at rva 0x%llx", (unsigned long long)g_fault_rva);
        return -1;
    }
}

int upgrade_raw(uint32_t planet_id, uint32_t building_id, const char* key, size_t klen, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        PlanetInfo pi{};
        if (!planet_info_raw(planet_id, &pi, msg, cap)) return 0;
        if (pi.owner != player) { snprintf(msg, cap, "planet %u is not ours (owner %u)", planet_id, pi.owner); return 0; }
        ensure_dbs();
        uint8_t* bt = db_find(G.building_db, key, klen);
        if (!bt) { snprintf(msg, cap, "unknown building type"); return 0; }
        auto* bb = static_cast<uint8_t*>(G.alloc(0x20));
        memset(bb, 0, 0x20);
        *reinterpret_cast<const void**>(bb + 0x00) = G.upgrade_buildable_vtbl;
        *reinterpret_cast<void**>(bb + 0x08) = bt;
        *reinterpret_cast<uint32_t*>(bb + 0x10) = pi.colony_id;
        *reinterpret_cast<int32_t*>(bb + 0x14) = -1;
        *reinterpret_cast<uint32_t*>(bb + 0x18) = building_id;
        alignas(16) uint8_t c[0x30];
        fill_header(c, G.cmd_vtbl);
        *reinterpret_cast<void**>(c + 0x20) = bb;
        *reinterpret_cast<uint32_t*>(c + 0x28) = player;
        *reinterpret_cast<uint32_t*>(c + 0x2c) = pi.queue_id;
        int rc;
        int64_t cost[64];
        int cn = 0;
        char cs[256];
        if (!validate_with_cost(c, cost, &cn)) {
            describe_cost(cost, cn, true, cs, sizeof cs);
            if (cs[0]) snprintf(msg, cap, "not enough resources: %s%s%s", cs, g_why[0] ? " | " : "", g_why);
            else {
                alignas(16) uint8_t rs[game::kPdxStringSize];
                char why[1500];
                game::pdx_string_make(rs, "");
                G.validate(c, rs);
                game::pdx_string_plain(rs, why, sizeof why);
                game::pdx_string_free(rs);
                snprintf(msg, cap, "game rejected the upgrade: %s", why[0] ? why : "(no reason text)");
            }
            rc = 0;
        } else if (dry) {
            describe_cost(cost, cn, false, cs, sizeof cs);
            snprintf(msg, cap, "game accepts this upgrade; cost: %s", cs[0] ? cs : "?");
            rc = 1;
        } else {
            void* heap = G.alloc(0x30);
            G.copy(heap, c);
            G.post(heap, 0);
            snprintf(msg, cap, "upgrade of building %u queued on planet %u", building_id, planet_id);
            rc = 1;
        }
        delete_obj(bb);
        return rc;
    } __except (record_fault(GetExceptionInformation())) {
        snprintf(msg, cap, "exception at rva 0x%llx", (unsigned long long)g_fault_rva);
        return -1;
    }
}

int platform_raw(uint32_t starbase_id, uint32_t design_id, uint32_t player, bool dry, char* msg, size_t cap) {
    int stage = 0;
    __try {
        uint8_t* sb = table_lookup(G.starbase_tbl, starbase_id, 0x8);
        if (!sb) { snprintf(msg, cap, "no such starbase %u", starbase_id); return 0; }
        if (!table_lookup(G.design_tbl, design_id, 0x10)) { snprintf(msg, cap, "no such ship design %u", design_id); return 0; }
        alignas(16) uint8_t d[0x540];
        memset(d, 0, sizeof d);
        *reinterpret_cast<const void**>(d) = G.dr_tmp_vtbl;
        stage = 1;
        G.dr_ctor(d + 0x10);
        *reinterpret_cast<void**>(d + 0x520) = *G.dr_global_a;
        *reinterpret_cast<uint64_t*>(d + 0x528) = 0;
        *reinterpret_cast<void**>(d + 0x478) = *G.dr_global_b;
        *reinterpret_cast<const void**>(d) = G.dr_vtbl;
        *reinterpret_cast<uint64_t*>(d + 0x530) = ~0ull;
        reinterpret_cast<SetDesignFn>((*reinterpret_cast<void***>(d))[0x20 / 8])(d, design_id);
        stage = 2;
        alignas(16) uint8_t c[0x30];
        fill_header(c, G.cmd_vtbl);
        // 2026-12-04 (v4.6.1): the old factory (sub_bd6140 -> sub_9d2b10 / sub_9d4450) makes the "starbase from design" buildable,
        // which rejects platform designs without a reason. The defense platform buildable is its sibling (vtable 0x258da28,
        // ctor sub_bac890; slot 0x60 checks STARBASE_DEFENSE_PLATFORM_CAPACITY_*), built like the AI does (sub_cd8e80):
        // new 0x548, ctor(this, starbase ID, design ref), queue = starbase +0x880 (module queue, not the shipyard).
        void* b = G.alloc(0x548);
        memset(b, 0, 0x548);
        G.platform_ctor(b, starbase_id, d);
        *reinterpret_cast<void**>(c + 0x20) = b;
        *reinterpret_cast<uint32_t*>(c + 0x28) = player;
        *reinterpret_cast<uint32_t*>(c + 0x2c) = *reinterpret_cast<uint32_t*>(sb + 0x880);
        stage = 3;
        int rc;
        int64_t cost[64];
        int cn = 0;
        char cs[256];
        if (!validate_with_cost(c, cost, &cn)) {
            describe_cost(cost, cn, true, cs, sizeof cs);
            if (cs[0]) snprintf(msg, cap, "not enough resources: %s%s%s", cs, g_why[0] ? " | " : "", g_why);
            else {
                // 取游戏给的原因：校验 sub_bd48f0 的第 2 参是原因收集对象（PdxString）
                alignas(16) uint8_t rs[game::kPdxStringSize];
                char why[1500];
                game::pdx_string_make(rs, "");
                G.validate(c, rs);
                game::pdx_string_plain(rs, why, sizeof why);
                game::pdx_string_free(rs);
                snprintf(msg, cap, "game rejected the platform: %s", why[0] ? why : "(no reason text)");
            }
            rc = 0;
        } else if (dry) {
            describe_cost(cost, cn, false, cs, sizeof cs);
            snprintf(msg, cap, "game accepts this defense platform; cost: %s", cs[0] ? cs : "?");
            rc = 1;
        } else {
            void* heap = G.alloc(0x30);
            G.copy(heap, c);
            G.post(heap, 0);
            snprintf(msg, cap, "defense platform queued at starbase %u (queue %u)", starbase_id, *reinterpret_cast<uint32_t*>(c + 0x2c));
            rc = 1;
        }
        delete_obj(b);
        stage = 4;
        G.dr_dtor(d + 0x10);
        return rc;
    } __except (record_fault(GetExceptionInformation())) {
        snprintf(msg, cap, "exception at stage %d, rva 0x%llx", stage, (unsigned long long)g_fault_rva);
        return -1;
    }
}

int designation_raw(uint32_t planet_id, const char* key, size_t klen, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        PlanetInfo pi{};
        if (!planet_info_raw(planet_id, &pi, msg, cap)) return 0;
        if (pi.owner != player) { snprintf(msg, cap, "planet %u is not ours (owner %u)", planet_id, pi.owner); return 0; }
        void* ct = nullptr;
        if (klen) {
            ct = db_find(G.colony_type_db, key, klen);
            if (!ct) { snprintf(msg, cap, "unknown designation"); return 0; }
        } else {
            ct = *G.desig_default;
        }
        if (klen && G.ct_potential && G.scope_ctor && G.scope_dtor) {
            alignas(16) uint8_t sc[0x200];
            memset(sc, 0, sizeof sc);
            G.scope_ctor(sc);
            *reinterpret_cast<uint64_t*>(sc + 0x08) = 2;  // 星球作用域
            *reinterpret_cast<uint32_t*>(sc + 0x10) = planet_id;
            *reinterpret_cast<uint64_t*>(sc + 0x14) = 0;
            *reinterpret_cast<uint64_t*>(sc + 0x1c) = 0;
            bool shown = G.ct_potential(ct, sc) != 0;
            G.scope_dtor(sc);
            if (!shown) { snprintf(msg, cap, "designation %s is not available on planet %u (potential)", key, planet_id); return 0; }
        }
        alignas(16) uint8_t c[0x30];
        fill_header(c, G.desig_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = pi.colony_id;
        *reinterpret_cast<uint32_t*>(c + 0x24) = player;
        *reinterpret_cast<void**>(c + 0x28) = ct;
        void** vt = *reinterpret_cast<void***>(c);
        if (!reinterpret_cast<ValidateFn>(vt[0x40 / 8])(c, nullptr)) {
            snprintf(msg, cap, "game rejected this designation for planet %u (not allowed on this planet / same as now)", planet_id);
            return 0;
        }
        if (dry) { snprintf(msg, cap, "game accepts this designation for planet %u", planet_id); return 1; }
        auto* heap = static_cast<uint8_t*>(G.alloc(0x30));
        memcpy(heap, c, 0x30);
        G.post(heap, 0);
        snprintf(msg, cap, "designation of planet %u set to %s", planet_id, klen ? key : "automatic");
        return 1;
    } __except (record_fault(GetExceptionInformation())) {
        snprintf(msg, cap, "exception at rva 0x%llx", (unsigned long long)g_fault_rva);
        return -1;
    }
}

// kind 0 模块 / 1 建筑 / 2 升级（key = 下一级等级键）。rc 同上
int starbase_raw(int kind, uint32_t starbase_id, const char* key, size_t klen, int slot, uint32_t player, bool dry, char* msg,
                 size_t cap) {
    __try {
        uint8_t* sb = table_lookup(G.starbase_tbl, starbase_id, 0x8);
        if (!sb) { snprintf(msg, cap, "no such starbase %u", starbase_id); return 0; }
        void** db = kind == 0 ? G.sb_module_db : kind == 1 ? G.sb_building_db : G.sb_level_db;
        uint8_t* t = db_find(db, key, klen);
        if (!t) { snprintf(msg, cap, "unknown starbase %s type", kind == 0 ? "module" : kind == 1 ? "building" : "level"); return 0; }
        alignas(16) uint8_t c[0x30];
        fill_header(c, G.cmd_vtbl);
        if (kind == 0) G.sb_module(c, player, sb, t, slot);
        else if (kind == 1) G.sb_building(c, player, sb, t, slot);
        else G.sb_upgrade(c, player, sb, t);
        void* b = *reinterpret_cast<void**>(c + 0x20);
        int rc;
        int64_t cost[64];
        int cn = 0;
        char cs[256];
        if (!validate_with_cost(c, cost, &cn)) {
            describe_cost(cost, cn, true, cs, sizeof cs);
            if (cs[0]) snprintf(msg, cap, "not enough resources: %s%s%s", cs, g_why[0] ? " | " : "", g_why);
            else snprintf(msg, cap, "game rejected it (not our starbase / slot taken or locked / level too low / not allowed)");
            rc = 0;
        } else if (dry) {
            describe_cost(cost, cn, false, cs, sizeof cs);
            snprintf(msg, cap, "game accepts this starbase order; cost: %s", cs[0] ? cs : "?");
            rc = 1;
        } else {
            void* heap = G.alloc(0x30);
            G.copy(heap, c);
            G.post(heap, 0);
            snprintf(msg, cap, "queued at starbase %u (queue %u)", starbase_id, *reinterpret_cast<uint32_t*>(c + 0x2c));
            rc = 1;
        }
        delete_obj(b);
        return rc;
    } __except (record_fault(GetExceptionInformation())) {
        snprintf(msg, cap, "exception at rva 0x%llx", (unsigned long long)g_fault_rva);
        return -1;
    }
}

// Build queue: reorder / cancel one queued item, the arrows and the X on a queue row (signatures.h kQueueCancelTip ...).
// op: 0 remove, 1 to top, 2 up one, 3 down one, 4 to bottom. count = how many one-step commands to post (up / down only;
// an extra step at the end of the queue does nothing in the game's execute function).
int queue_item_raw(uint32_t item_id, int op, int count, uint32_t player, bool dry, char* msg, size_t cap) {
    static const char* const kOpName[5] = {"remove", "move to top", "move up", "move down", "move to bottom"};
    __try {
        alignas(16) uint8_t c[0x30];
        fill_header(c, G.queue_vtbl[op]);
        *reinterpret_cast<uint32_t*>(c + 0x20) = player;
        *reinterpret_cast<uint32_t*>(c + 0x24) = item_id;
        alignas(16) uint8_t rs[game::kPdxStringSize];
        game::pdx_string_make(rs, "");
        void** vt = *reinterpret_cast<void***>(c);
        bool ok = reinterpret_cast<ValidateFn>(vt[0x40 / 8])(c, rs) != 0;
        char why[1500];
        game::pdx_string_plain(rs, why, sizeof why);
        game::pdx_string_free(rs);
        if (!ok) {
            snprintf(msg, cap, "game rejected %s for queue item %u: %s", kOpName[op], item_id,
                     why[0] ? why : "(no reason text) no such item / not our queue");
            return 0;
        }
        if (dry) { snprintf(msg, cap, "game accepts %s for queue item %u", kOpName[op], item_id); return 1; }
        for (int i = 0; i < count; ++i) {
            auto* heap = static_cast<uint8_t*>(G.alloc(0x28));
            memcpy(heap, c, 0x28);
            G.post(heap, 0);
        }
        snprintf(msg, cap, "queue item %u: %s posted (x%d)", item_id, kOpName[op], count);
        return 1;
    } __except (record_fault(GetExceptionInformation())) {
        snprintf(msg, cap, "exception at rva 0x%llx", (unsigned long long)g_fault_rva);
        return -1;
    }
}

bool posted_check(uint64_t before) {
    return commands::enqueue_count() != before && commands::last_enqueued_vtbl() == G.cmd_vtbl;
}

}  // namespace

bool init(void* alloc, void* post) {
    using namespace sig;
    G.alloc = reinterpret_cast<AllocFn>(alloc);
    G.post = reinterpret_cast<PostFn>(post);
    int hits = 0;
    if (uint8_t* d = find_one("DistrictBuild", kDistrictBuild, &hits); d && hits == 1) {
        G.colony_tbl = reinterpret_cast<void**>(scan::rel32(d + kDbColonyTbl));
        G.district_vtbl = scan::rel32(d + kDbDistrictVtbl);
        G.cmd_vtbl = scan::rel32(d + kDbCmdVtbl);
        G.validate = reinterpret_cast<ValidateFn>(scan::rel32(d + kDbValidate));
        G.copy = reinterpret_cast<CopyFn>(scan::rel32(d + kDbCopy));
    }
    if (uint8_t* dd = find_one("DistrictDemolishUi", kDistrictDemolishUi, &hits); dd && hits == 1)
        G.demolish_vtbl = scan::rel32(dd + kDduVtbl);
    if (auto* v = reinterpret_cast<uint8_t*>(G.validate)) {
        // sub_bd48f0：+0x16 mov rax,[rip+] 资源数据库；+0x7c lea rax,[rip+] 资源包虚表；+0xa2 call sub_bd4d20（先核对指令字节）
        if (v[0x16] == 0x48 && v[0x17] == 0x8B && v[0x18] == 0x05 && v[0x7c] == 0x48 && v[0x7d] == 0x8D && v[0x7e] == 0x05 &&
            v[0xa2] == 0xE8) {
            G.resource_db = reinterpret_cast<void**>(scan::rel32(v + 0x19));
            G.bundle_vtbl = scan::rel32(v + 0x7f);
            G.cost_check = reinterpret_cast<CostCheckFn>(scan::rel32(v + 0xa3));
        }
        bridge::log::write("build cost check: %s", G.cost_check ? "resolved" : "NOT resolved (bytes differ)");
    }
    int ba_category_off = -1;
    if (uint8_t* ba = find_one("BuildingAvailable", kBuildingAvailable, &hits); ba && hits == 1) {
        G.can_build = reinterpret_cast<CanBuildFn>(scan::rel32(ba + kBaCanBuild));
        ba_category_off = scan::disp32(ba + kBaCategoryOff);
    }
    if (uint8_t* b = find_one("BuildingBuild", kBuildingBuild, &hits); b && hits == 1) {
        // The building type's category offset moves with game patches (0x1990 -> 0x1a68 on 4.6.2): take it from the UI code,
        // and only when both call sites agree.
        int off = scan::disp32(b + kBbCategoryOff);
        if (off > 0 && off < 0x10000 && off == ba_category_off) {
            G.building_category_off = off;
            G.zone_tbl = reinterpret_cast<void**>(scan::rel32(b + kBbZoneTbl));
            G.existing = reinterpret_cast<ExistingFn>(scan::rel32(b + kBbExisting));
            G.make_building_cmd = reinterpret_cast<MakeCmdFn>(scan::rel32(b + kBbMakeCmd));
        }
        bridge::log::write("building category offset: build +0x%x available +0x%x %s", off, ba_category_off,
                           G.building_category_off > 0 ? "ok" : "REJECTED (sites disagree)");
    }
    if (uint8_t* s1 = find_one("ShipBuild", kShipBuild, &hits); s1 && hits == 1)
        G.make_ship_buildable = reinterpret_cast<MakeShipBuildableFn>(scan::rel32(s1 + kSbMakeBuildable));
    if (uint8_t* s2 = find_one("StarbaseTbl", kStarbaseTbl, &hits); s2 && hits == 1)
        G.starbase_tbl = reinterpret_cast<void**>(scan::rel32(s2 + kStbGlobal));
    if (uint8_t* s4 = find_one("DesignRefCtor", kDesignRefCtor, &hits); s4 && hits == 1) {
        G.dr_tmp_vtbl = scan::rel32(s4 + kDrTmpVtbl);
        G.dr_ctor = reinterpret_cast<ObjFn>(scan::rel32(s4 + kDrCtor));
        G.dr_global_a = reinterpret_cast<void**>(scan::rel32(s4 + kDrGlobalA));
        G.dr_global_b = reinterpret_cast<void**>(scan::rel32(s4 + kDrGlobalB));
        G.dr_vtbl = scan::rel32(s4 + kDrVtbl);
        G.dr_dtor = reinterpret_cast<ObjFn>(scan::rel32(s4 + kDrDtor));
    }
    if (uint8_t* s3 = find_one("DesignTbl", kDesignTbl, &hits); s3 && hits == 1)
        G.design_tbl = reinterpret_cast<void**>(scan::rel32(s3 + kDtGlobal));
    if (uint8_t* cc = find_one("ColonizeCmd", kColonizeCmd, &hits); cc && hits == 1) {
        G.colonize_vtbl = scan::rel32(cc + kCcVtbl);
        G.spec_copy = reinterpret_cast<SpecCopyFn>(scan::rel32(cc + kCcSpecCopy));
        G.colonize_validate = reinterpret_cast<ColValidateFn>(scan::rel32(cc + kCcValidate));
        G.spec_dtor = reinterpret_cast<ObjFn>(scan::rel32(cc + kCcSpecDtor));
    }
    if (uint8_t* cs = find_one("ColonizeSpecCtor", kColonizeSpecCtor, &hits); cs && hits == 1)
        G.spec_ctor = reinterpret_cast<ObjFn>(scan::rel32(cs + kCsCtor));
    if (uint8_t* c1 = find_one("ColCanColonize", kColCanColonize, &hits); c1 && hits == 1)
        G.can_colonize = reinterpret_cast<CanColonizeFn>(scan::rel32(c1 + kCccFn));
    if (uint8_t* c2 = find_one("ColPlanner", kColPlanner, &hits); c2 && hits == 1)
        G.get_planner = reinterpret_cast<GetPlannerFn>(scan::rel32(c2 + kCplFn));
    if (uint8_t* c3 = find_one("ColReachable", kColReachable, &hits); c3 && hits == 1)
        G.reachable = reinterpret_cast<ReachableFn>(scan::rel32(c3 + kCrFn));
    if (uint8_t* h1 = find_one("Habitability", kHabitability, &hits); h1 && hits == 1) {
        int off = scan::disp32(h1 + kHabClassOff), off2 = -1;
        if (uint8_t* h2 = find_one("HabClassCheck", kHabClassCheck, &hits); h2 && hits == 1) off2 = scan::disp32(h2 + kHabClassCheckOff);
        bool ok = off > 0 && off < 0x1000 && off == off2;
        if (ok) {
            G.planet_class_off = off;
            G.habitability = reinterpret_cast<HabitabilityFn>(scan::rel32(h1 + kHabFn));
        }
        bridge::log::write("planet class offset: +0x%x / +0x%x %s", off, off2, ok ? "ok" : "REJECTED (sites disagree)");
    }
    if (uint8_t* st = find_one("SpeciesTbl", kSpeciesTbl, &hits); st && hits == 1)
        G.species_tbl = reinterpret_cast<void**>(scan::rel32(st + kStTbl));
    if (uint8_t* cd = find_one("ColonyTypeDb", kColonyTypeDb, &hits); cd && hits == 1)
        G.colony_type_db = reinterpret_cast<void**>(scan::rel32(cd + kCtdGlobal));
    if (uint8_t* ft = find_one("FleetTemplateRemove", kFleetTemplateAdd, &hits); ft && hits == 1) G.fleet_template_vtbl = scan::rel32(ft + kFtaVtbl);
    if (uint8_t* ft = find_one("FleetTemplateAdd", kFleetTemplateAddReal, &hits); ft && hits == 1) G.fleet_template_add_vtbl = scan::rel32(ft + kFtarVtbl);
    if (uint8_t* sd = find_one("SetDesignation", kSetDesignation, &hits); sd && hits == 1) {
        G.desig_vtbl = scan::rel32(sd + kSdVtbl);
        G.desig_default = reinterpret_cast<void**>(scan::rel32(sd + kSdDefault));
    }
    if (uint8_t* cp = find_one("ColonyTypePotential", kColonyTypePotential, &hits); cp && hits == 1)
        G.ct_potential = reinterpret_cast<uint8_t(__fastcall*)(void*, void*)>(scan::rel32(cp + kCtpFn));
    if (uint8_t* s1 = find_one("ScopeCtor", kScopeCtor, &hits); s1 && hits == 1) G.scope_ctor = reinterpret_cast<ObjFn>(scan::rel32(s1 + kScFn));
    if (uint8_t* s2 = find_one("ScopeDtor", kScopeDtor, &hits); s2 && hits == 1) G.scope_dtor = reinterpret_cast<ObjFn>(scan::rel32(s2 + kSdFn));
    if (uint8_t* m1 = find_one("SbModuleMake", kSbModuleMake, &hits); m1 && hits == 1)
        G.sb_module = reinterpret_cast<SbSlotMakeFn>(scan::rel32(m1 + kSbmFn));
    if (uint8_t* m2 = find_one("SbBuildingMake", kSbBuildingMake, &hits); m2 && hits == 1)
        G.sb_building = reinterpret_cast<SbSlotMakeFn>(scan::rel32(m2 + kSbbFn));
    if (uint8_t* ub = find_one("UpgradeBuildable", kUpgradeBuildable, &hits); ub && hits == 1)
        G.upgrade_buildable_vtbl = scan::rel32(ub + kUpgradeBuildableVtbl);
    if (uint8_t* cb = find_one("ClearBlockerBuildable", kClearBlockerBuildable, &hits); cb && hits == 1)
        G.clear_blocker_vtbl = scan::rel32(cb + kClearBlockerBuildableVtbl);
    if (uint8_t* zb = find_one("ZoneBuildable", kZoneBuildable, &hits); zb && hits == 1) G.zone_buildable_vtbl = scan::rel32(zb + kZoneBuildableVtbl);
    {
        // Collect every hit of the relaxed zone-DB pattern; ensure_dbs() keeps the one whose first entry is "zone_..."
        scan::Range text = scan::main_text();
        uint8_t* end = text.begin + text.size;
        uint8_t* p = text.begin;
        while (p && p < end && g_n_zone_candidates < 16) {
            int h = 0;
            scan::Range r{p, static_cast<size_t>(end - p)};
            uint8_t* m = scan::find(r, kZoneDb, &h);
            if (!m) break;
            g_zone_candidates[g_n_zone_candidates++] = reinterpret_cast<void**>(scan::rel32(m + kZoneDbGlobal));
            p = m + 1;
        }
        bridge::log::write("zone db: %d candidate global(s)", g_n_zone_candidates);
    }
    if (uint8_t* ab = find_one("ArmyBuildable", kArmyBuildable, &hits); ab && hits == 1)
        G.army_buildable_vtbl = scan::rel32(ab + kArmyBuildableVtbl);
    if (uint8_t* adb = find_one("ArmyDb", kArmyDb, &hits); adb && hits == 1) G.army_db = reinterpret_cast<void**>(scan::rel32(adb + kAdGlobal));
    if (uint8_t* m4 = find_one("SbPlatformMake", kSbPlatformMake, &hits); m4 && hits == 1)
        G.sb_platform = reinterpret_cast<SbPlatformMakeFn>(scan::rel32(m4 + kSbpFn));
    if (uint8_t* m5 = find_one("PlatformBuildable", kPlatformBuildable, &hits); m5 && hits == 1)
        G.platform_ctor = reinterpret_cast<PlatformCtorFn>(scan::rel32(m5 + kPbCtor));
    if (uint8_t* m3 = find_one("SbUpgradeMake", kSbUpgradeMake, &hits); m3 && hits == 1)
        G.sb_upgrade = reinterpret_cast<SbUpgradeMakeFn>(scan::rel32(m3 + kSbuFn));
    if (uint8_t* d1 = find_one("SbModuleDb", kSbModuleDb, &hits); d1 && hits == 1)
        G.sb_module_db = reinterpret_cast<void**>(scan::rel32(d1 + kSbmdGlobal));
    if (uint8_t* d2 = find_one("SbBuildingDb", kSbBuildingDb, &hits); d2 && hits == 1)
        G.sb_building_db = reinterpret_cast<void**>(scan::rel32(d2 + kSbbdGlobal));
    if (uint8_t* d3 = find_one("SbLevelDb", kSbLevelDb, &hits); d3 && hits == 1)
        G.sb_level_db = reinterpret_cast<void**>(scan::rel32(d3 + kSbldGlobal));
    if (uint8_t* h = find_one("HandleResolve", kHandleResolve, &hits); h && hits == 1)
        G.planet_tbl = reinterpret_cast<void**>(scan::rel32(h + kHrPlanetTbl));
    // 区划 / 建筑数据库：只记候选全局，名字留到第一次用时再核对（ensure_dbs）——核心在游戏启动极早期就初始化，
    // 那时数据库还没加载，当场核对会失败（2026-11-29 重启游戏后踩到）。
    if (uint8_t* dd = find_one("DistrictDb", kDistrictDb))
        g_district_candidate = reinterpret_cast<void**>(scan::rel32(dd + kDdbGlobal));
    {
        scan::Range text = scan::main_text();
        uint8_t* end = text.begin + text.size;
        uint8_t* p = text.begin;
        while (p && p < end && g_n_building_candidates < 16) {
            int h = 0;
            scan::Range r{p, static_cast<size_t>(end - p)};
            uint8_t* m = scan::find(r, kDbCreateTemplate, &h);
            if (!m) break;
            g_building_candidates[g_n_building_candidates++] = reinterpret_cast<void**>(scan::rel32(m + kDctGlobal));
            p = m + 1;
        }
        bridge::log::write("building db: %d candidate global(s) from the template", g_n_building_candidates);
    }
    ensure_dbs();
    // Build queue reorder / cancel: five command vtables from three UI handlers (signatures.h). The click pattern must hit
    // exactly twice (up handler, down handler); the one-step vtable of each hit says which one it is.
    if (uint8_t* qc = find_one("QueueCancelTip", kQueueCancelTip, &hits); qc && hits == 1)
        G.queue_vtbl[0] = scan::rel32(qc + kQctVtbl);
    const void* tip_down = nullptr;
    const void* tip_up = nullptr;
    if (uint8_t* qt = find_one("QueueMoveTip", kQueueMoveTip, &hits); qt && hits == 1) {
        tip_down = scan::rel32(qt + kQmtDownVtbl);
        tip_up = scan::rel32(qt + kQmtUpVtbl);
    }
    {
        scan::Range text = scan::main_text();
        uint8_t* end = text.begin + text.size;
        uint8_t* p = text.begin;
        const void* far_v[2] = {};
        const void* step_v[2] = {};
        int n = 0;
        while (p && p < end && n < 3) {
            int h = 0;
            scan::Range r{p, static_cast<size_t>(end - p)};
            uint8_t* m = scan::find(r, kQueueMoveClick, &h);
            if (!m) break;
            if (n < 2) {
                far_v[n] = scan::rel32(m + kQmcFarVtbl);
                step_v[n] = scan::rel32(m + kQmcStepVtbl);
            }
            ++n;
            p = m + 1;
        }
        bridge::log::write("sig QueueMoveClick: %d hit(s) (2 expected: the up and the down handler)", n);
        if (n == 2 && tip_up && tip_down && tip_up != tip_down) {
            for (int i = 0; i < 2; ++i) {
                if (step_v[i] == tip_up && step_v[1 - i] == tip_down) {
                    G.queue_vtbl[1] = far_v[i];
                    G.queue_vtbl[2] = step_v[i];
                    G.queue_vtbl[3] = step_v[1 - i];
                    G.queue_vtbl[4] = far_v[1 - i];
                }
            }
        }
        // five different vtables, or none
        bool all = true;
        for (int i = 0; i < 5; ++i)
            for (int j = 0; j < 5; ++j)
                if (!G.queue_vtbl[i] || (i != j && G.queue_vtbl[i] == G.queue_vtbl[j])) all = false;
        g_ready_queue = all && G.alloc && G.post;
        bridge::log::write("build queue reorder / cancel: %s", g_ready_queue ? "resolved" : "NOT resolved");
    }
    g_ready_district = G.alloc && G.post && G.validate && G.copy && G.cmd_vtbl && G.district_vtbl && G.planet_tbl &&
                       g_district_candidate;
    g_ready_building = G.alloc && G.post && G.validate && G.copy && G.cmd_vtbl && G.planet_tbl && G.colony_tbl &&
                       G.zone_tbl && G.existing && G.make_building_cmd && g_n_building_candidates > 0 && G.can_build;
    g_ready_ship = G.alloc && G.post && G.validate && G.copy && G.cmd_vtbl && G.starbase_tbl && G.design_tbl &&
                   G.make_ship_buildable && G.dr_tmp_vtbl && G.dr_ctor && G.dr_dtor && G.dr_vtbl && G.dr_global_a &&
                   G.dr_global_b;
    g_ready_demolish = G.alloc && G.post && G.demolish_vtbl && G.planet_tbl && g_district_candidate;
    bridge::log::write("planet build ready: district=%d building=%d ship=%d demolish=%d", g_ready_district, g_ready_building,
                       g_ready_ship, g_ready_demolish);
    return g_ready_district || g_ready_building || g_ready_ship;
}

bool build_district(uint32_t planet_id, const std::string& key, uint32_t player, bool dry, std::string& out) {
    if (!g_ready_district) { out = "district building not available (signature missing)"; return false; }
    char msg[1600];
    uint64_t before = commands::enqueue_count();
    int rc = district_raw(planet_id, key.c_str(), key.size(), player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted_check(before)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    out = msg;
    if (!dry) bridge::log::write("build_district %u %s%s -> rc=%d %s", planet_id, key.c_str(), dry ? " (dry)" : "", rc, msg);
    return rc == 1;
}

bool build_building(uint32_t planet_id, uint32_t zone_id, const std::string& key, uint32_t player, bool dry,
                    std::string& out, int slot) {
    if (!g_ready_building) { out = "building construction not available (signature missing)"; return false; }
    char msg[1600];
    uint64_t before = commands::enqueue_count();
    int rc = building_raw(planet_id, zone_id, key.c_str(), key.size(), player, dry, msg, sizeof msg, slot);
    if (rc == 1 && !dry && !posted_check(before)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    out = msg;
    if (!dry) bridge::log::write("build_building %u zone %u slot %d %s%s -> rc=%d %s", planet_id, zone_id, slot, key.c_str(),
                       dry ? " (dry)" : "", rc, msg);
    return rc == 1;
}

bool build_ship(uint32_t starbase_id, uint32_t design_id, uint32_t player, bool dry, std::string& out) {
    if (!g_ready_ship) { out = "ship building not available (signature missing)"; return false; }
    char msg[1600];
    uint64_t before = commands::enqueue_count();
    int rc = ship_raw(starbase_id, design_id, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted_check(before)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    out = msg;
    if (!dry) bridge::log::write("build_ship starbase %u design %u%s -> rc=%d %s", starbase_id, design_id, dry ? " (dry)" : "", rc, msg);
    return rc == 1;
}

bool habitability(uint32_t planet_id, uint32_t species_id, uint32_t player, int64_t& value, std::string& out) {
    if (!(G.habitability && G.planet_class_off > 0 && G.species_tbl && G.planet_tbl)) {
        out = "habitability not available (signature missing)";
        return false;
    }
    char msg[120] = "";
    int rc = habitability_raw(planet_id, species_id, player, &value, msg, sizeof msg);
    if (rc < 0) bridge::log::write("habitability planet %u species %u -> %s", planet_id, species_id, msg);
    out = msg;
    return rc == 1;
}

bool colonize(uint32_t planet_id, uint32_t species_id, uint32_t design_id, uint32_t starbase_id,
              const std::string& designation, uint32_t player, bool dry, std::string& out) {
    if (!(G.colonize_vtbl && G.spec_copy && G.colonize_validate && G.spec_dtor && G.spec_ctor && G.colony_type_db &&
          G.can_colonize && G.get_planner && G.reachable &&
          G.planet_tbl && G.starbase_tbl && G.design_tbl && G.alloc && G.post)) {
        out = "colonization not available (signature missing)";
        return false;
    }
    char msg[400];
    uint64_t before = commands::enqueue_count();
    int rc = colonize_raw(planet_id, species_id, design_id, starbase_id, designation.c_str(), designation.size(), player, dry,
                          msg, sizeof msg);
    if (rc == 1 && !dry && !(commands::enqueue_count() != before && commands::last_enqueued_vtbl() == G.colonize_vtbl)) {
        snprintf(msg, sizeof msg, "posted but the game did not enqueue it");
        rc = 0;
    }
    if (!dry) bridge::log::write("colonize planet %u species %u design %u starbase %u '%s' -> rc=%d %s", planet_id, species_id,
                                 design_id, starbase_id, designation.c_str(), rc, msg);
    out = msg;
    return rc == 1;
}

bool starbase_build(int kind, uint32_t starbase_id, const std::string& key, int slot, uint32_t player, bool dry,
                    std::string& out) {
    bool ready = G.cmd_vtbl && G.validate && G.copy && G.alloc && G.post && G.starbase_tbl &&
                 (kind == 0 ? (G.sb_module && G.sb_module_db) : kind == 1 ? (G.sb_building && G.sb_building_db)
                                                                          : (G.sb_upgrade && G.sb_level_db));
    if (!ready) { out = "starbase construction not available (signature missing)"; return false; }
    char msg[2000];
    uint64_t before = commands::enqueue_count();
    int rc = starbase_raw(kind, starbase_id, key.c_str(), key.size(), slot, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted_check(before)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("starbase_build kind %d starbase %u %s slot %d -> rc=%d %s", kind, starbase_id, key.c_str(), slot, rc, msg);
    out = msg;
    return rc == 1;
}

bool fleet_template_add(uint32_t template_id, uint32_t design_id, int count, bool remove, uint32_t player, bool dry, std::string& out) {
    if (!((remove ? G.fleet_template_vtbl : G.fleet_template_add_vtbl) && G.dr_tmp_vtbl && G.dr_vtbl && G.dr_ctor && G.dr_dtor && G.dr_global_a && G.dr_global_b && G.design_tbl &&
          G.post)) {
        out = "fleet templates not available (signature missing)";
        return false;
    }
    if (count < 1 || count > 50) { out = "count must be 1..50"; return false; }
    char msg[1700];
    uint64_t before = commands::enqueue_count();
    int rc = fleet_template_raw(template_id, design_id, count, remove, player, dry, msg, sizeof msg);
    const void* vt = remove ? G.fleet_template_vtbl : G.fleet_template_add_vtbl;
    if (rc == 1 && !dry && !(commands::enqueue_count() != before && commands::last_enqueued_vtbl() == vt)) {
        snprintf(msg, sizeof msg, "posted but the game did not enqueue it");
        rc = 0;
    }
    if (!dry) bridge::log::write("fleet template %u + %d x design %u -> rc=%d %s", template_id, count, design_id, rc, msg);
    out = msg;
    return rc == 1;
}

bool set_designation(uint32_t planet_id, const std::string& key, uint32_t player, bool dry, std::string& out) {
    if (!(G.desig_vtbl && G.desig_default && G.colony_type_db && G.planet_tbl && G.colony_tbl && G.alloc && G.post)) {
        out = "planet designation not available (signature missing)";
        return false;
    }
    char msg[1600];
    uint64_t before = commands::enqueue_count();
    int rc = designation_raw(planet_id, key.c_str(), key.size(), player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !(commands::enqueue_count() != before && commands::last_enqueued_vtbl() == G.desig_vtbl)) {
        snprintf(msg, sizeof msg, "posted but the game did not enqueue it");
        rc = 0;
    }
    if (!dry) bridge::log::write("set_designation planet %u '%s' -> rc=%d %s", planet_id, key.c_str(), rc, msg);
    out = msg;
    return rc == 1;
}

bool queue_item(uint32_t item_id, int op, int count, uint32_t player, bool dry, std::string& out) {
    if (!g_ready_queue) { out = "build queue reorder / cancel not available (signature missing)"; return false; }
    if (op < 0 || op > 4) { out = "unknown queue operation"; return false; }
    if (op != 2 && op != 3) count = 1;
    if (count < 1 || count > 64) { out = "count must be 1..64"; return false; }
    char msg[1600];
    uint64_t before = commands::enqueue_count();
    int rc = queue_item_raw(item_id, op, count, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry &&
        !(commands::enqueue_count() >= before + static_cast<uint64_t>(count) && commands::last_enqueued_vtbl() == G.queue_vtbl[op])) {
        snprintf(msg, sizeof msg, "posted but the game did not enqueue it");
        rc = 0;
    }
    if (!dry) bridge::log::write("queue_item %u op %d x%d -> rc=%d %s", item_id, op, count, rc, msg);
    out = msg;
    return rc == 1;
}

bool build_platform(uint32_t starbase_id, uint32_t design_id, uint32_t player, bool dry, std::string& out) {
    if (!(G.platform_ctor && G.cmd_vtbl && G.validate && G.copy && G.alloc && G.post && G.starbase_tbl && G.design_tbl && G.dr_tmp_vtbl &&
          G.dr_ctor && G.dr_dtor && G.dr_vtbl && G.dr_global_a && G.dr_global_b)) {
        out = "defense platforms not available (signature missing)";
        return false;
    }
    char msg[1600];
    uint64_t before = commands::enqueue_count();
    int rc = platform_raw(starbase_id, design_id, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted_check(before)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("build_platform starbase %u design %u -> rc=%d %s", starbase_id, design_id, rc, msg);
    out = msg;
    return rc == 1;
}

bool build_army(uint32_t planet_id, const std::string& key, uint32_t species_id, uint32_t player, bool dry, std::string& out) {
    if (!(G.army_buildable_vtbl && G.army_db && G.colony_tbl && G.planet_tbl && G.cmd_vtbl && G.validate && G.copy &&
          G.alloc && G.post)) {
        out = "army recruitment not available (signature missing)";
        return false;
    }
    char msg[2000];
    uint64_t before = commands::enqueue_count();
    int rc = army_raw(planet_id, key.c_str(), key.size(), species_id, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted_check(before)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("build_army planet %u %s -> rc=%d %s", planet_id, key.c_str(), rc, msg);
    out = msg;
    return rc == 1;
}

bool build_zone(uint32_t planet_id, uint32_t district_id, uint32_t slot_id, const std::string& key, uint32_t player, bool dry,
                std::string& out) {
    ensure_dbs();
    if (!(G.zone_buildable_vtbl && G.zone_db && G.planet_tbl && G.cmd_vtbl && G.validate && G.copy && G.alloc && G.post)) {
        out = "zones not available (signature missing)";
        return false;
    }
    char msg[2000];
    uint64_t before = commands::enqueue_count();
    int rc = zone_raw(planet_id, district_id, slot_id, key.c_str(), key.size(), player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted_check(before)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("build_zone planet %u district %u slot %u %s -> rc=%d %s", planet_id, district_id, slot_id, key.c_str(), rc, msg);
    out = msg;
    return rc == 1;
}

bool clear_blocker(uint32_t planet_id, uint32_t deposit_id, uint32_t player, bool dry, std::string& out) {
    if (!(G.clear_blocker_vtbl && G.planet_tbl && G.cmd_vtbl && G.validate && G.copy && G.alloc && G.post)) {
        out = "clearing blockers not available (signature missing)";
        return false;
    }
    char msg[2000];
    uint64_t before = commands::enqueue_count();
    int rc = clear_blocker_raw(planet_id, deposit_id, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted_check(before)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("clear_blocker planet %u deposit %u -> rc=%d %s", planet_id, deposit_id, rc, msg);
    out = msg;
    return rc == 1;
}

bool upgrade_building(uint32_t planet_id, uint32_t building_id, const std::string& key, uint32_t player, bool dry, std::string& out) {
    if (!(G.upgrade_buildable_vtbl && G.planet_tbl && G.cmd_vtbl && G.validate && G.copy && G.alloc && G.post)) {
        out = "building upgrades not available (signature missing)";
        return false;
    }
    char msg[2000];
    uint64_t before = commands::enqueue_count();
    int rc = upgrade_raw(planet_id, building_id, key.c_str(), key.size(), player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted_check(before)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("upgrade_building planet %u building %u -> %s rc=%d %s", planet_id, building_id, key.c_str(), rc, msg);
    out = msg;
    return rc == 1;
}

bool demolish_district(uint32_t planet_id, const std::string& key, uint32_t player, bool dry, std::string& out) {
    if (!g_ready_demolish) { out = "district demolish not available (signature missing)"; return false; }
    char msg[400];
    uint64_t before = commands::enqueue_count();
    int rc = demolish_district_raw(planet_id, key.c_str(), key.size(), player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !(commands::enqueue_count() != before && commands::last_enqueued_vtbl() == G.demolish_vtbl)) {
        snprintf(msg, sizeof msg, "posted but the game did not enqueue it");
        rc = 0;
    }
    out = msg;
    if (!dry) bridge::log::write("demolish_district %u %s -> rc=%d %s", planet_id, key.c_str(), rc, msg);
    return rc == 1;
}

}  // namespace bridge::planet_build
