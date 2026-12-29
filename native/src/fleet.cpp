// 舰队命令：移动（虚表 0x259aa38）、合并（虚表 0x259a8c8）。布局和来历见 signatures.h。
#include "fleet.h"

#include <windows.h>

#include <cstdio>
#include <cstring>

#include "commands.h"
#include "game.h"
#include "log.h"
#include "scan.h"
#include "signatures.h"

namespace bridge::fleet {
namespace {

using AllocFn = void*(__fastcall*)(size_t);
using PostFn = uint64_t(__fastcall*)(void* cmd, uint8_t force);
using ValidateFn = uint8_t(__fastcall*)(void* cmd, void* reasons);
using CloneFn = void*(__fastcall*)(void* self);
using DeleteFn = void(__fastcall*)(void* self, uint32_t flags);
using VecAssignFn = void(__fastcall*)(void* vec, uint64_t unused, const uint32_t* data, int count);

struct {
    AllocFn alloc = nullptr;
    PostFn post = nullptr;
    const void* move_vtbl = nullptr;
    ValidateFn move_validate = nullptr;
    void** fleet_tbl = nullptr;
    void** planet_tbl = nullptr;
    const void* merge_vtbl = nullptr;
    const void* vec_vtbl = nullptr;
    const void* mega_vtbl = nullptr;
    void (__fastcall* mega_ctor)(void* ent, void* type, void* planet, uint32_t x) = nullptr;
    void** mega_db = nullptr;
    VecAssignFn vec_assign = nullptr;
    const void* build_vtbl = nullptr;
    const void* survey_vtbl = nullptr;
    const void* target_vtbl = nullptr;
    const void* follow_vtbl = nullptr;
    const void* upgrade_vtbl = nullptr;
    const void* land_vtbl = nullptr;
    const void* stance_vtbl = nullptr;
    const void* split_vtbl = nullptr;
    const void* emergency_vtbl = nullptr;
    const void* stop_vtbl = nullptr;
    const void* stop_vec_vtbl = nullptr;
    VecAssignFn stop_vec_assign = nullptr;
    const void* project_vtbl = nullptr;
    const void* project_start_vtbl = nullptr;
    const void* anomaly_vtbl = nullptr;
    const void* excavate_vtbl = nullptr;
    const void* colonize_vtbl = nullptr;
    const void* colonize_sub_vtbl1 = nullptr;
    const void* colonize_sub_vtbl2 = nullptr;
} G;

uint8_t* find_first(const char* name, const char* pat) {
    int hits = 0;
    uint8_t* p = scan::find(scan::main_text(), pat, &hits);
    bridge::log::write("sig %s: %d hit(s)", name, hits);
    return p;
}

uint8_t* table_lookup(void** global, uint32_t id, int id_off) {
    auto* tbl = static_cast<uint8_t*>(*global);
    if (!tbl) return nullptr;
    uint32_t idx = id & 0xffffff;
    if (idx >= *reinterpret_cast<uint32_t*>(tbl + 0x20)) return nullptr;
    auto* base = *reinterpret_cast<uint8_t**>(tbl + 0x18);
    auto* e = *reinterpret_cast<uint8_t**>(base + idx * 16ull + 8);
    return (e && *reinterpret_cast<uint32_t*>(e + id_off) == id) ? e : nullptr;
}

void fill_header(uint8_t* c, const void* vtbl) {
    memset(c, 0, 0x20);
    *reinterpret_cast<const void**>(c) = vtbl;
    *reinterpret_cast<int32_t*>(c + 0x08) = -1;
    *reinterpret_cast<uint32_t*>(c + 0x10) = 0xffff0000u;
}

void** vt(void* o) { return *reinterpret_cast<void***>(o); }

// 调游戏校验并取回拒绝原因：校验第 2 参是"原因收集对象"= 游戏字符串对象 PdxString（0x30；sub_2d5450 换行、sub_1ce2220 追加，
// 同 sub_50ef20 的用法）。原因文本带颜色控制符（\x11 + 字母、§X）和本地化键，这里只去掉控制符。
uint8_t* db_find_key(void** global, const char* key, size_t klen) {
    auto* db = global ? static_cast<uint8_t*>(*global) : nullptr;
    if (!db) return nullptr;
    int n = *reinterpret_cast<int*>(db + 0x64);
    auto** arr = *reinterpret_cast<uint8_t***>(db + 0x58);
    if (!arr || n <= 0 || n > 20000) return nullptr;
    for (int i = 0; i < n; ++i) {
        uint8_t* t = arr[i];
        if (!t) continue;
        uint64_t size = *reinterpret_cast<uint64_t*>(t + 0x30), cap = *reinterpret_cast<uint64_t*>(t + 0x38);
        if (size != klen) continue;
        const char* s = cap >= 16 ? *reinterpret_cast<const char**>(t + 0x20) : reinterpret_cast<const char*>(t + 0x20);
        if (memcmp(s, key, klen) == 0) return t;
    }
    return nullptr;
}

bool validate_with_reason(void* cmd, char* why, size_t cap) {
    alignas(16) uint8_t rs[game::kPdxStringSize];
    game::pdx_string_make(rs, "");
    bool ok = reinterpret_cast<ValidateFn>(vt(cmd)[0x40 / 8])(cmd, rs) != 0;
    game::pdx_string_plain(rs, why, cap);
    game::pdx_string_free(rs);
    return ok;
}

// 舰队所有者在舰队对象 +0x448（舰队自动化命令的校验 sub_b58bc0 就比对这个）
bool check_fleet(uint32_t fid, uint32_t player, char* msg, size_t cap) {
    uint8_t* f = table_lookup(G.fleet_tbl, fid, 0x30);
    if (!f) { snprintf(msg, cap, "no such fleet %u", fid); return false; }
    if (*reinterpret_cast<uint32_t*>(f + 0x448) != player) { snprintf(msg, cap, "fleet %u is not ours", fid); return false; }
    return true;
}

int move_raw(uint32_t fid, uint32_t target, uint8_t ttype, bool append, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        if (!check_fleet(fid, player, msg, cap)) return 0;
        if (ttype != 1) { snprintf(msg, cap, "only target_type 1 (planet) is supported"); return 0; }
        if (!table_lookup(G.planet_tbl, target, 0x18)) { snprintf(msg, cap, "no such planet %u", target); return 0; }
        alignas(16) uint8_t c[0x48];
        memset(c, 0, sizeof c);
        fill_header(c, G.move_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = fid;
        *reinterpret_cast<uint32_t*>(c + 0x28) = target;
        c[0x2c] = ttype;
        c[0x40] = append ? 1 : 0;
        char why[300];
        if (!validate_with_reason(c, why, sizeof why)) {
            snprintf(msg, cap, "game rejected moving fleet %u: %s", fid, why[0] ? why : "(no reason text)");
            return 0;
        }
        if (dry) { snprintf(msg, cap, "game accepts moving fleet %u to planet %u", fid, target); return 1; }
        void* heap = reinterpret_cast<CloneFn>(vt(c)[0x60 / 8])(c);
        if (!heap) { snprintf(msg, cap, "clone failed"); return 0; }
        G.post(heap, 0);
        snprintf(msg, cap, "fleet %u ordered to %s planet %u", fid, append ? "queue a move to" : "move to", target);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the move command");
        return -1;
    }
}

// 建造船在星球处建巨构（栖息地等）：堆上建命令（同界面），不通过 / dry_run 时用命令析构一并删掉实体和向量
int mega_raw(uint32_t fid, uint32_t planet, const char* key, size_t klen, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        if (!check_fleet(fid, player, msg, cap)) return 0;
        uint8_t* pl = table_lookup(G.planet_tbl, planet, 0x18);
        if (!pl) { snprintf(msg, cap, "no such planet %u", planet); return 0; }
        uint8_t* type = db_find_key(G.mega_db, key, klen);
        if (!type) { snprintf(msg, cap, "unknown megastructure type %.*s", static_cast<int>(klen), key); return 0; }
        auto* ent = static_cast<uint8_t*>(G.alloc(0x5d8));
        memset(ent, 0, 0x5d8);
        G.mega_ctor(ent, type, pl, 0);
        auto* c = static_cast<uint8_t*>(G.alloc(0x50));
        memset(c, 0, 0x50);
        fill_header(c, G.mega_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = 2;
        *reinterpret_cast<const void**>(c + 0x28) = G.vec_vtbl;
        G.vec_assign(c + 0x28, 0, &fid, 1);
        *reinterpret_cast<uint32_t*>(c + 0x40) = player;
        *reinterpret_cast<uint8_t**>(c + 0x48) = ent;
        char why[300];
        bool ok = validate_with_reason(c, why, sizeof why);
        if (!ok || dry) {
            reinterpret_cast<DeleteFn>(vt(c)[0])(c, 1);
            if (!ok) snprintf(msg, cap, "game rejected the megastructure: %s", why[0] ? why : "(no reason text)");
            else snprintf(msg, cap, "game accepts building %.*s at planet %u with fleet %u%s%s", static_cast<int>(klen), key, planet, fid,
                          why[0] ? " | " : "", why);
            return ok ? 1 : 0;
        }
        G.post(c, 0);
        snprintf(msg, cap, "fleet %u ordered to build %.*s at planet %u", fid, static_cast<int>(klen), key, planet);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the megastructure command");
        return -1;
    }
}

int merge_raw(const uint32_t* ids, int n, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        for (int i = 0; i < n; ++i)
            if (!check_fleet(ids[i], player, msg, cap)) return 0;
        auto* c = static_cast<uint8_t*>(G.alloc(0x48));
        memset(c, 0, 0x48);
        fill_header(c, G.merge_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = player;
        *reinterpret_cast<const void**>(c + 0x28) = G.vec_vtbl;
        G.vec_assign(c + 0x28, 0, ids, n);
        char why[300];
        bool ok = validate_with_reason(c, why, sizeof why);
        if (!ok || dry) {
            reinterpret_cast<DeleteFn>(vt(c)[0])(c, 1);
            if (!ok) snprintf(msg, cap, "game rejected the merge: %s", why[0] ? why : "(no reason text)");
            else snprintf(msg, cap, "game accepts merging %d fleets into %u", n, ids[0]);
            return ok ? 1 : 0;
        }
        G.post(c, 0);
        snprintf(msg, cap, "merging %d fleets (into %u)", n, ids[0]);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the merge command");
        return -1;
    }
}

// The fleet panel's Stop button (kFleetStopCmd): 0x40 bytes, header, +0x20 player, +0x28 fleet-id vector.
int stop_raw(const uint32_t* ids, int n, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        for (int i = 0; i < n; ++i)
            if (!check_fleet(ids[i], player, msg, cap)) return 0;
        auto* c = static_cast<uint8_t*>(G.alloc(0x40));
        memset(c, 0, 0x40);
        fill_header(c, G.stop_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = player;
        *reinterpret_cast<const void**>(c + 0x28) = G.stop_vec_vtbl;
        G.stop_vec_assign(c + 0x28, 0, ids, n);
        char why[300];
        bool ok = validate_with_reason(c, why, sizeof why);
        if (!ok || dry) {
            reinterpret_cast<DeleteFn>(vt(c)[0])(c, 1);
            if (!ok) snprintf(msg, cap, "game rejected stopping: %s", why[0] ? why : "(no reason text)");
            else snprintf(msg, cap, "game accepts stopping %d fleet(s) (first %u)", n, ids[0]);
            return ok ? 1 : 0;
        }
        G.post(c, 0);
        snprintf(msg, cap, "stopped %d fleet(s) (first %u): all orders and queued orders removed", n, ids[0]);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the stop command");
        return -1;
    }
}

int split_raw(uint32_t src, uint32_t dest, const uint32_t* ids, int n, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        if (!check_fleet(src, player, msg, cap)) return 0;
        if (dest != 0xFFFFFFFFu && !check_fleet(dest, player, msg, cap)) return 0;
        auto* c = static_cast<uint8_t*>(G.alloc(0x78));
        memset(c, 0, 0x78);
        fill_header(c, G.split_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = player;
        *reinterpret_cast<const void**>(c + 0x28) = G.vec_vtbl;
        G.vec_assign(c + 0x28, 0, ids, n);
        *reinterpret_cast<uint32_t*>(c + 0x40) = dest;  // -1 = new fleet
        *reinterpret_cast<uint64_t*>(c + 0x70) = 15;  // empty std::string name (SSO, size 0 already zeroed)
        char why[300];
        bool ok = validate_with_reason(c, why, sizeof why);
        if (!ok || dry) {
            reinterpret_cast<DeleteFn>(vt(c)[0])(c, 1);
            if (!ok) snprintf(msg, cap, "game rejected the split: %s", why[0] ? why : "(no reason text)");
            else if (dest == 0xFFFFFFFFu) snprintf(msg, cap, "game accepts moving %d ship(s) out of fleet %u into a new fleet", n, src);
            else snprintf(msg, cap, "game accepts moving %d ship(s) from fleet %u into fleet %u", n, src, dest);
            return ok ? 1 : 0;
        }
        G.post(c, 0);
        snprintf(msg, cap, "splitting %d ship(s) out of fleet %u", n, src);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the split command");
        return -1;
    }
}

int target_raw(bool survey, uint32_t fid, int32_t ttype, int32_t tid, int32_t sys, uint8_t kind, bool append, uint32_t player,
               bool dry, char* msg, size_t cap) {
    __try {
        if (!check_fleet(fid, player, msg, cap)) return 0;
        auto* c = static_cast<uint8_t*>(G.alloc(0x40));
        memset(c, 0, 0x40);
        fill_header(c, survey ? G.survey_vtbl : G.build_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = fid;
        *reinterpret_cast<const void**>(c + 0x28) = G.target_vtbl;
        *reinterpret_cast<int32_t*>(c + 0x30) = ttype;
        *reinterpret_cast<int32_t*>(c + 0x34) = tid;
        *reinterpret_cast<int32_t*>(c + 0x38) = sys;
        // The two commands differ from here on. Build: +0x3c kind, +0x3d append. Survey has no kind: +0x3c append (its
        // execute clears the orders when it is 0), +0x3d another modifier key of the UI (TODO(RE), 0 = not held).
        c[0x3c] = survey ? (append ? 1 : 0) : kind;
        c[0x3d] = !survey && append ? 1 : 0;
        char why[300];
        bool ok = validate_with_reason(c, why, sizeof why);
        if (!ok || dry) {
            reinterpret_cast<DeleteFn>(vt(c)[0])(c, 1);
            if (!ok) snprintf(msg, cap, "game rejected the %s order: %s", survey ? "survey" : "build", why[0] ? why : "(no reason text)");
            else snprintf(msg, cap, "game accepts this %s order", survey ? "survey" : "build");
            return ok ? 1 : 0;
        }
        G.post(c, 0);
        snprintf(msg, cap, "%s order posted for fleet %u%s", survey ? "survey" : "build", fid, append ? " (behind its queue)" : "");
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the order");
        return -1;
    }
}

int stance_raw(uint32_t fid, int stance, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        if (!check_fleet(fid, player, msg, cap)) return 0;
        alignas(16) uint8_t c[0x30];
        memset(c, 0, sizeof c);
        fill_header(c, G.stance_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = fid;
        *reinterpret_cast<int32_t*>(c + 0x24) = stance;
        char why[300];
        if (!validate_with_reason(c, why, sizeof why)) {
            snprintf(msg, cap, "game rejected the stance change: %s", why[0] ? why : "(no reason text)");
            return 0;
        }
        if (dry) { snprintf(msg, cap, "game accepts setting fleet %u stance to %d", fid, stance); return 1; }
        void* heap = reinterpret_cast<CloneFn>(vt(c)[0x60 / 8])(c);
        if (!heap) { snprintf(msg, cap, "clone failed"); return 0; }
        G.post(heap, 0);
        snprintf(msg, cap, "fleet %u stance set to %d", fid, stance);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the stance command");
        return -1;
    }
}

// Situation Log "Research" on a project that needs no ship (signatures.h kSpecialProjectStartCmd). The validator takes the
// command only and writes no reason; the extra argument validate_with_reason passes is ignored by it.
int project_start_raw(uint32_t project_id, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        alignas(16) uint8_t c[0x30];
        memset(c, 0, sizeof c);
        fill_header(c, G.project_start_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = player;
        *reinterpret_cast<uint32_t*>(c + 0x24) = project_id;
        *reinterpret_cast<int32_t*>(c + 0x28) = 1;  // as the game's own builder sends
        c[0x2c] = 0;                                // 0 = start only, no fleet gets a research order
        char why[300];
        if (!validate_with_reason(c, why, sizeof why)) {
            snprintf(msg, cap, "game rejected starting special project %u%s%s", project_id, why[0] ? ": " : "", why);
            return 0;
        }
        if (dry) { snprintf(msg, cap, "game accepts starting special project %u", project_id); return 1; }
        void* heap = reinterpret_cast<CloneFn>(vt(c)[0x60 / 8])(c);
        if (!heap) { snprintf(msg, cap, "clone failed"); return 0; }
        G.post(heap, 0);
        snprintf(msg, cap, "special project %u started", project_id);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the special project start command");
        return -1;
    }
}

int project_raw(uint32_t fid, uint32_t project_id, uint32_t player, bool append, bool dry, char* msg, size_t cap) {
    __try {
        if (!check_fleet(fid, player, msg, cap)) return 0;
        alignas(16) uint8_t c[0x30];
        memset(c, 0, sizeof c);
        fill_header(c, G.project_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = fid;
        *reinterpret_cast<uint32_t*>(c + 0x24) = 0xffffffffu;
        *reinterpret_cast<uint32_t*>(c + 0x28) = project_id;
        *reinterpret_cast<uint32_t*>(c + 0x2c) = append ? 1 : 2;  // 1 behind the queue, 2 replaces (as recorded from the UI)
        char why[600];
        if (!validate_with_reason(c, why, sizeof why)) {
            snprintf(msg, cap, "game rejected the research order: %s", why[0] ? why : "(no reason text)");
            return 0;
        }
        if (dry) { snprintf(msg, cap, "game accepts: fleet %u researches special project %u", fid, project_id); return 1; }
        void* heap = reinterpret_cast<CloneFn>(vt(c)[0x60 / 8])(c);
        if (!heap) { snprintf(msg, cap, "clone failed"); return 0; }
        G.post(heap, 0);
        snprintf(msg, cap, "fleet %u: research of special project %u %s", fid, project_id, append ? "queued" : "ordered");
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the research order");
        return -1;
    }
}

// Right-click "Research Anomaly" (signatures.h kAnomalyResearchCmd)
int anomaly_raw(uint32_t fid, uint32_t planet_id, uint32_t player, bool append, bool dry, char* msg, size_t cap) {
    __try {
        if (!check_fleet(fid, player, msg, cap)) return 0;
        alignas(16) uint8_t c[0x30];
        memset(c, 0, sizeof c);
        fill_header(c, G.anomaly_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = fid;
        *reinterpret_cast<uint32_t*>(c + 0x24) = planet_id;
        *reinterpret_cast<uint32_t*>(c + 0x28) = append ? 1 : 2;  // 2 = replace the orders, 1 = behind them
        char why[600];
        if (!validate_with_reason(c, why, sizeof why)) {
            snprintf(msg, cap, "game rejected the anomaly order: %s", why[0] ? why : "(no reason text)");
            return 0;
        }
        if (dry) { snprintf(msg, cap, "game accepts: fleet %u researches the anomaly on planet %u", fid, planet_id); return 1; }
        void* heap = reinterpret_cast<CloneFn>(vt(c)[0x60 / 8])(c);
        if (!heap) { snprintf(msg, cap, "clone failed"); return 0; }
        G.post(heap, 0);
        snprintf(msg, cap, "fleet %u: research of the anomaly on planet %u %s", fid, planet_id, append ? "queued" : "ordered");
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the anomaly order");
        return -1;
    }
}

// "Excavate" in the window of an archaeological site (signatures.h kExcavateSiteCmd)
int excavate_raw(uint32_t fid, uint32_t site_id, uint32_t player, bool append, bool dry, char* msg, size_t cap) {
    __try {
        if (!check_fleet(fid, player, msg, cap)) return 0;
        alignas(16) uint8_t c[0x30];
        memset(c, 0, sizeof c);
        fill_header(c, G.excavate_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = fid;
        *reinterpret_cast<uint32_t*>(c + 0x24) = site_id;
        *reinterpret_cast<uint32_t*>(c + 0x28) = append ? 1 : 2;  // 2 = replace the orders, 1 = behind them
        char why[600];
        if (!validate_with_reason(c, why, sizeof why)) {
            snprintf(msg, cap, "game rejected the dig order: %s", why[0] ? why : "(no reason text)");
            return 0;
        }
        if (dry) { snprintf(msg, cap, "game accepts: fleet %u digs at site %u", fid, site_id); return 1; }
        void* heap = reinterpret_cast<CloneFn>(vt(c)[0x60 / 8])(c);
        if (!heap) { snprintf(msg, cap, "clone failed"); return 0; }
        G.post(heap, 0);
        snprintf(msg, cap, "fleet %u: dig at site %u %s", fid, site_id, append ? "queued" : "ordered");
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the dig order");
        return -1;
    }
}

// Colonize with a colony ship that is already built (signatures.h kColonizeFleetCmd). Stack command like the game's AI builder
// sub_d57290: validate, heap clone, post, then destroy the stack copy (slot 0, flag 0 = destroy the sub-object, do not free).
int colonize_fleet_raw(uint32_t fid, uint32_t planet_id, uint32_t player, bool append, bool dry, char* msg, size_t cap) {
    __try {
        if (!check_fleet(fid, player, msg, cap)) return 0;
        if (!table_lookup(G.planet_tbl, planet_id, 0x18)) { snprintf(msg, cap, "no such planet %u", planet_id); return 0; }
        alignas(16) uint8_t c[0x88];
        memset(c, 0, sizeof c);
        fill_header(c, G.colonize_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = fid;
        *reinterpret_cast<uint32_t*>(c + 0x24) = planet_id;
        c[0x28] = append ? 1 : 0;  // 0 = replace the fleet's orders
        c[0x29] = 0;
        uint8_t* s = c + 0x30;  // default sub-object, as the factory sub_b6d9a0 builds it
        *reinterpret_cast<const void**>(s) = G.colonize_sub_vtbl1;
        *reinterpret_cast<uint64_t*>(s + 0x30) = 0xf;
        *reinterpret_cast<const void**>(s + 0x40) = G.colonize_sub_vtbl2;
        char why[600];
        bool ok = validate_with_reason(c, why, sizeof why);
        int rc = 0;
        if (!ok) {
            snprintf(msg, cap, "game rejected the colonize order: %s",
                     why[0] ? why : "(no reason text - silent refusal: the fleet is busy or the planet is not colonizable for us)");
        } else if (dry) {
            snprintf(msg, cap, "game accepts: fleet %u colonizes planet %u", fid, planet_id);
            rc = 1;
        } else if (void* heap = reinterpret_cast<CloneFn>(vt(c)[0x60 / 8])(c)) {
            G.post(heap, 0);
            snprintf(msg, cap, "fleet %u: colonization of planet %u %s", fid, planet_id, append ? "queued" : "ordered");
            rc = 1;
        } else {
            snprintf(msg, cap, "clone failed");
        }
        reinterpret_cast<DeleteFn>(vt(c)[0])(c, 0);
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the colonize order");
        return -1;
    }
}

// Does the function in vtable slot `slot_off` call `target` (call rel32) within its first `len` bytes? (SEH-guarded reads)
bool slot_calls(const void* vtbl, size_t slot_off, size_t len, const uint8_t* target) {
    __try {
        const uint8_t* fn = *reinterpret_cast<const uint8_t* const*>(static_cast<const uint8_t*>(vtbl) + slot_off);
        if (!fn) return false;
        for (size_t i = 0; i + 5 <= len; ++i)
            if (fn[i] == 0xE8 && fn + i + 5 + *reinterpret_cast<const int32_t*>(fn + i + 1) == target) return true;
        return false;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return false;
    }
}

int emergency_raw(uint32_t fid, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        if (!check_fleet(fid, player, msg, cap)) return 0;
        alignas(16) uint8_t c[0x28];
        memset(c, 0, sizeof c);
        fill_header(c, G.emergency_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = fid;
        char why[600];
        if (!validate_with_reason(c, why, sizeof why)) {
            snprintf(msg, cap, "game rejected the emergency FTL: %s", why[0] ? why : "(no reason text)");
            return 0;
        }
        if (dry) { snprintf(msg, cap, "game accepts an emergency FTL jump for fleet %u", fid); return 1; }
        void* heap = reinterpret_cast<CloneFn>(vt(c)[0x60 / 8])(c);
        if (!heap) { snprintf(msg, cap, "clone failed"); return 0; }
        G.post(heap, 0);
        snprintf(msg, cap, "fleet %u: emergency FTL jump ordered", fid);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the emergency FTL command");
        return -1;
    }
}

int land_raw(uint32_t fid, uint32_t target, bool append, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        if (!check_fleet(fid, player, msg, cap)) return 0;
        alignas(16) uint8_t c[0x30];
        memset(c, 0, sizeof c);
        fill_header(c, G.land_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = fid;
        *reinterpret_cast<uint32_t*>(c + 0x24) = target;
        c[0x28] = append ? 1 : 0;
        char why[300];
        if (!validate_with_reason(c, why, sizeof why)) {
            snprintf(msg, cap, "game rejected landing: %s", why[0] ? why : "(no reason text)");
            return 0;
        }
        if (dry) { snprintf(msg, cap, "game accepts fleet %u landing armies on %u", fid, target); return 1; }
        void* heap = reinterpret_cast<CloneFn>(vt(c)[0x60 / 8])(c);
        if (!heap) { snprintf(msg, cap, "clone failed"); return 0; }
        G.post(heap, 0);
        snprintf(msg, cap, "fleet %u ordered to land armies on %u", fid, target);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the land-armies command");
        return -1;
    }
}

int upgrade_raw(uint32_t fid, uint32_t starbase, bool append, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        if (!check_fleet(fid, player, msg, cap)) return 0;
        alignas(16) uint8_t c[0x30];
        memset(c, 0, sizeof c);
        fill_header(c, G.upgrade_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = player;
        *reinterpret_cast<uint32_t*>(c + 0x24) = fid;
        *reinterpret_cast<uint32_t*>(c + 0x28) = starbase;
        c[0x2c] = append ? 1 : 0;
        char why[300];
        if (!validate_with_reason(c, why, sizeof why)) {
            snprintf(msg, cap, "game rejected the upgrade: %s", why[0] ? why : "(no reason text)");
            return 0;
        }
        if (dry) { snprintf(msg, cap, "game accepts upgrading fleet %u at starbase %u", fid, starbase); return 1; }
        void* heap = reinterpret_cast<CloneFn>(vt(c)[0x60 / 8])(c);
        if (!heap) { snprintf(msg, cap, "clone failed"); return 0; }
        G.post(heap, 0);
        snprintf(msg, cap, "fleet %u ordered to upgrade at starbase %u", fid, starbase);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the upgrade command");
        return -1;
    }
}

int follow_raw(uint32_t fid, uint32_t target, bool append, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        if (!check_fleet(fid, player, msg, cap)) return 0;
        if (!table_lookup(G.fleet_tbl, target, 0x30)) { snprintf(msg, cap, "no such fleet %u", target); return 0; }
        alignas(16) uint8_t c[0x30];
        memset(c, 0, sizeof c);
        fill_header(c, G.follow_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = fid;
        *reinterpret_cast<uint32_t*>(c + 0x24) = target;
        *reinterpret_cast<uint16_t*>(c + 0x28) = 1;
        c[0x2a] = append ? 1 : 0;
        char why[300];
        if (!validate_with_reason(c, why, sizeof why)) {
            snprintf(msg, cap, "game rejected follow/attack: %s", why[0] ? why : "(no reason text)");
            return 0;
        }
        if (dry) { snprintf(msg, cap, "game accepts fleet %u following / attacking fleet %u", fid, target); return 1; }
        void* heap = reinterpret_cast<CloneFn>(vt(c)[0x60 / 8])(c);
        if (!heap) { snprintf(msg, cap, "clone failed"); return 0; }
        G.post(heap, 0);
        snprintf(msg, cap, "fleet %u ordered to follow and attack fleet %u", fid, target);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the follow/attack command");
        return -1;
    }
}

// ---- 只读：舰队实时状态（2026-12-02，皇帝："查几个数应该是毫秒级"） ----
// 舰队对象偏移【全部读内存核对过，2412.05】（舰队表 G.fleet_tbl：+0x18 数据、+0x20 条数、每格 16 字节 +8 指针）：
//   +0x30 ID、+0x448 所有者（旧已知）；+0x308 军力 int64（1/32768 定点：4097.0625 → 134252544）；+0x320 舰船 ID 数组指针、+0x32c 艘数（24）；
//   +0x590 / +0x598 星系内 x / y（int64，×100000：129.36791 → 12936791）、+0x5a8 所在星系（183）；
//   +0x8e0 交战对手舰队 ID 数组（u32）、+0x8ec 条数——与存档 combat.in_combat_with 8 支交战舰队逐一相同（数组容量里可能残留旧 ID，按条数读）。
int fleets_live_raw(const uint32_t* systems, int nsys, uint32_t owner_always, std::string* out) {
    __try {
        auto* tbl = static_cast<uint8_t*>(*G.fleet_tbl);
        if (!tbl) return 0;
        uint32_t n = *reinterpret_cast<uint32_t*>(tbl + 0x20);
        auto* base = *reinterpret_cast<uint8_t**>(tbl + 0x18);
        char buf[512];
        int count = 0;
        for (uint32_t i = 0; i < n && i < (1u << 24); ++i) {
            uint8_t* f = *reinterpret_cast<uint8_t**>(base + i * 16ull + 8);
            if (!f) continue;
            uint32_t id = *reinterpret_cast<uint32_t*>(f + 0x30);
            if ((id & 0xffffff) != i) continue;
            uint32_t owner = *reinterpret_cast<uint32_t*>(f + 0x448);
            uint32_t sys = *reinterpret_cast<uint32_t*>(f + 0x5a8);
            bool want = owner == owner_always;
            for (int k = 0; !want && k < nsys; ++k) want = systems[k] == sys;
            if (!want) continue;
            int64_t power = *reinterpret_cast<int64_t*>(f + 0x308);
            int ships = *reinterpret_cast<int32_t*>(f + 0x32c);
            int64_t x = *reinterpret_cast<int64_t*>(f + 0x590), y = *reinterpret_cast<int64_t*>(f + 0x598);
            int ncomb = *reinterpret_cast<int32_t*>(f + 0x8ec);
            snprintf(buf, sizeof buf, "%s{\"id\":%u,\"owner\":%u,\"system\":%u,\"x\":%.2f,\"y\":%.2f,\"ships\":%d,\"power\":%.1f,\"combat\":[",
                     count ? "," : "", id, owner, sys, x / 100000.0, y / 100000.0, ships, power / 32768.0);
            *out += buf;
            if (ncomb > 0 && ncomb < 64) {
                auto* ids = *reinterpret_cast<uint32_t**>(f + 0x8e0);
                for (int k = 0; ids && k < ncomb; ++k) {
                    snprintf(buf, sizeof buf, "%s%u", k ? "," : "", ids[k]);
                    *out += buf;
                }
            }
            *out += "]}";
            ++count;
        }
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return -1;
    }
}

bool posted(uint64_t before, const void* vtbl) {
    return commands::enqueue_count() != before && commands::last_enqueued_vtbl() == vtbl;
}

}  // namespace

bool init(void* alloc, void* post) {
    using namespace sig;
    G.alloc = reinterpret_cast<AllocFn>(alloc);
    G.post = reinterpret_cast<PostFn>(post);
    int hits = 0;
    if (uint8_t* m = find_first("FleetMoveCmd", kFleetMoveCmd)) {
        G.move_vtbl = scan::rel32(m + kFmVtbl);
        G.move_validate = reinterpret_cast<ValidateFn>(scan::rel32(m + kFmValidate));
    }
    if (uint8_t* t = find_first("FleetTbl", kFleetTbl)) G.fleet_tbl = reinterpret_cast<void**>(scan::rel32(t + kFtGlobal));
    if (uint8_t* h = scan::find(scan::main_text(), kHandleResolve, &hits); h && hits == 1)
        G.planet_tbl = reinterpret_cast<void**>(scan::rel32(h + kHrPlanetTbl));
    if (uint8_t* g = find_first("FleetMergeCmd", kFleetMergeCmd)) {
        G.merge_vtbl = scan::rel32(g + kFgVtbl);
        G.vec_vtbl = scan::rel32(g + kFgVecVtbl);
        G.vec_assign = reinterpret_cast<VecAssignFn>(scan::rel32(g + kFgVecAssign));
    }
    if (uint8_t* o = find_first("OutpostBuilder", kOutpostBuilder)) G.build_vtbl = scan::rel32(o + kObVtbl);
    if (uint8_t* m = find_first("MegaEntityCtor", kMegaEntityCtor)) G.mega_ctor = reinterpret_cast<decltype(G.mega_ctor)>(m);
    if (uint8_t* m = find_first("MegaCmdVtbl", kMegaCmdVtbl)) G.mega_vtbl = scan::rel32(m + kMcVtbl);
    if (uint8_t* m = find_first("MegaDb", kMegaDb)) G.mega_db = reinterpret_cast<void**>(scan::rel32(m + kMdGlobal));
    if (uint8_t* sv = find_first("SurveyCmd", kSurveyCmd)) {
        G.survey_vtbl = scan::rel32(sv + kSvVtbl);
        G.target_vtbl = scan::rel32(sv + kSvTarget);
    }
    if (uint8_t* fa = find_first("FollowAttackCmd", kFollowAttackCmd)) G.follow_vtbl = scan::rel32(fa + kFaVtbl);
    if (uint8_t* fu = find_first("FleetUpgradeCmd", kFleetUpgradeCmd)) G.upgrade_vtbl = scan::rel32(fu + kFleetUpgradeVtbl);
    if (uint8_t* fl = find_first("LandArmiesCmd", kLandArmiesCmd)) G.land_vtbl = scan::rel32(fl + kLandArmiesVtbl);
    if (uint8_t* fs = find_first("FleetStanceCmd", kFleetStanceCmd)) G.stance_vtbl = scan::rel32(fs + kFleetStanceVtbl);
    if (uint8_t* sp = find_first("FleetSplitCmd", kFleetSplitCmd)) G.split_vtbl = scan::rel32(sp + kFsVtbl);
    if (uint8_t* ef = find_first("EmergencyFtlCmd", kEmergencyFtlCmd)) G.emergency_vtbl = scan::rel32(ef + kEfVtbl);
    if (uint8_t* st = find_first("FleetStopCmd", kFleetStopCmd)) {
        G.stop_vtbl = scan::rel32(st + kFstVtbl);
        G.stop_vec_vtbl = scan::rel32(st + kFstVecVtbl);
        G.stop_vec_assign = reinterpret_cast<VecAssignFn>(scan::rel32(st + kFstVecAssign));
        bridge::log::write("fleet stop command: vec matches merge %d/%d", G.stop_vec_vtbl == G.vec_vtbl,
                           G.stop_vec_assign == G.vec_assign);
    }
    if (uint8_t* ps = find_first("SpecialProjectStartCmd", kSpecialProjectStartCmd)) G.project_start_vtbl = scan::rel32(ps + kSpsVtbl);
    if (uint8_t* ar = find_first("AnomalyResearchCmd", kAnomalyResearchCmd)) G.anomaly_vtbl = scan::rel32(ar + kAnomalyVtbl);
    if (uint8_t* ex = find_first("ExcavateSiteCmd", kExcavateSiteCmd)) G.excavate_vtbl = scan::rel32(ex + kExcavateVtbl);
    if (uint8_t* co = find_first("ColonizeFleetCmd", kColonizeFleetCmd)) {
        G.colonize_vtbl = scan::rel32(co + kColonizeVtbl);
        G.colonize_sub_vtbl1 = scan::rel32(co + kColonizeSubVtbl1);
        G.colonize_sub_vtbl2 = scan::rel32(co + kColonizeSubVtbl2);
    }
    if (uint8_t* reach = find_first("SpecialProjectReach", kSpecialProjectReach)) {
        // several command classes share the clone template; keep the one whose validate (slot 0x40) calls the reach check
        scan::Range text = scan::main_text();
        uint8_t* end = text.begin + text.size;
        uint8_t* p = text.begin;
        int n = 0;
        while (p && p < end && n < 16) {
            int h = 0;
            scan::Range r{p, static_cast<size_t>(end - p)};
            uint8_t* m = scan::find(r, kCmdClone30, &h);
            if (!m) break;
            ++n;
            const void* vtbl = scan::rel32(m + kCc30Vtbl);
            if (slot_calls(vtbl, 0x40, 0x900, reach)) G.project_vtbl = vtbl;
            p = m + 1;
        }
        bridge::log::write("special project command: %d clone candidates, resolved=%d", n, G.project_vtbl != nullptr);
    }
    bool ok = G.alloc && G.post && G.move_vtbl && G.move_validate && G.fleet_tbl && G.planet_tbl && G.merge_vtbl && G.vec_vtbl &&
              G.vec_assign;
    bridge::log::write("fleet commands ready: %d", ok);
    return ok;
}

bool move(uint32_t fleet_id, uint32_t target_id, uint8_t target_type, bool append, uint32_t player, bool dry, std::string& out) {
    if (!(G.move_vtbl && G.move_validate && G.fleet_tbl && G.planet_tbl && G.post)) {
        out = "fleet move not available (signature missing)";
        return false;
    }
    char msg[256];
    uint64_t before = commands::enqueue_count();
    int rc = move_raw(fleet_id, target_id, target_type, append, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.move_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("fleet move %u -> %u (type %u, append %d) rc=%d %s", fleet_id, target_id, target_type, append, rc, msg);
    out = msg;
    return rc == 1;
}

bool build_megastructure(uint32_t fleet_id, uint32_t planet_id, const std::string& key, uint32_t player, bool dry, std::string& out) {
    if (!(G.alloc && G.post && G.fleet_tbl && G.planet_tbl && G.vec_vtbl && G.vec_assign && G.mega_vtbl && G.mega_ctor && G.mega_db)) {
        out = "megastructure building not available (signature missing)";
        return false;
    }
    char msg[600];
    uint64_t before = commands::enqueue_count();
    int rc = mega_raw(fleet_id, planet_id, key.c_str(), key.size(), player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.mega_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("build_megastructure %s fleet %u planet %u -> rc=%d %s", key.c_str(), fleet_id, planet_id, rc, msg);
    out = msg;
    return rc == 1;
}

bool merge(const std::vector<uint32_t>& ids, uint32_t player, bool dry, std::string& out) {
    if (!(G.merge_vtbl && G.vec_vtbl && G.vec_assign && G.fleet_tbl && G.alloc && G.post)) {
        out = "fleet merge not available (signature missing)";
        return false;
    }
    if (ids.size() < 2 || ids.size() > 64) { out = "need 2..64 fleet ids"; return false; }
    char msg[256];
    uint64_t before = commands::enqueue_count();
    int rc = merge_raw(ids.data(), static_cast<int>(ids.size()), player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.merge_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("fleet merge %zu fleets (first %u) rc=%d %s", ids.size(), ids[0], rc, msg);
    out = msg;
    return rc == 1;
}

bool stop(const std::vector<uint32_t>& ids, uint32_t player, bool dry, std::string& out) {
    if (!(G.stop_vtbl && G.stop_vec_vtbl && G.stop_vec_assign && G.fleet_tbl && G.alloc && G.post)) {
        out = "fleet stop not available (signature missing)";
        return false;
    }
    if (ids.empty() || ids.size() > 64) { out = "need 1..64 fleet ids"; return false; }
    char msg[256];
    uint64_t before = commands::enqueue_count();
    int rc = stop_raw(ids.data(), static_cast<int>(ids.size()), player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.stop_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("fleet stop %zu fleets (first %u) rc=%d %s", ids.size(), ids[0], rc, msg);
    out = msg;
    return rc == 1;
}

bool start_special_project(uint32_t project_id, uint32_t player, bool dry, std::string& out) {
    if (!(G.project_start_vtbl && G.post)) { out = "special project start not available (signature missing)"; return false; }
    char msg[400];
    uint64_t before = commands::enqueue_count();
    int rc = project_start_raw(project_id, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.project_start_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("start special project %u rc=%d %s", project_id, rc, msg);
    out = msg;
    return rc == 1;
}

bool research_project(uint32_t fid, uint32_t project_id, uint32_t player, bool append, bool dry, std::string& out) {
    if (!(G.project_vtbl && G.fleet_tbl && G.post)) { out = "special project research not available (signature missing)"; return false; }
    char msg[800];
    uint64_t before = commands::enqueue_count();
    int rc = project_raw(fid, project_id, player, append, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.project_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("fleet %u research project %u append=%d rc=%d %s", fid, project_id, append, rc, msg);
    out = msg;
    return rc == 1;
}

bool research_anomaly(uint32_t fid, uint32_t planet_id, uint32_t player, bool append, bool dry, std::string& out) {
    if (!(G.anomaly_vtbl && G.fleet_tbl && G.post)) { out = "anomaly research not available (signature missing)"; return false; }
    char msg[800];
    uint64_t before = commands::enqueue_count();
    int rc = anomaly_raw(fid, planet_id, player, append, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.anomaly_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("fleet %u research anomaly on %u append=%d rc=%d %s", fid, planet_id, append, rc, msg);
    out = msg;
    return rc == 1;
}

bool excavate_site(uint32_t fid, uint32_t site_id, uint32_t player, bool append, bool dry, std::string& out) {
    if (!(G.excavate_vtbl && G.fleet_tbl && G.post)) { out = "excavation not available (signature missing)"; return false; }
    char msg[800];
    uint64_t before = commands::enqueue_count();
    int rc = excavate_raw(fid, site_id, player, append, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.excavate_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("fleet %u excavate site %u append=%d rc=%d %s", fid, site_id, append, rc, msg);
    out = msg;
    return rc == 1;
}

bool colonize_with_fleet(uint32_t fid, uint32_t planet_id, uint32_t player, bool append, bool dry, std::string& out) {
    if (!(G.colonize_vtbl && G.colonize_sub_vtbl1 && G.colonize_sub_vtbl2 && G.fleet_tbl && G.planet_tbl && G.post)) {
        out = "colonize with a fleet not available (signature missing)";
        return false;
    }
    char msg[800];
    uint64_t before = commands::enqueue_count();
    int rc = colonize_fleet_raw(fid, planet_id, player, append, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.colonize_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("fleet %u colonize planet %u append=%d rc=%d %s", fid, planet_id, append, rc, msg);
    out = msg;
    return rc == 1;
}

bool emergency_ftl(uint32_t fid, uint32_t player, bool dry, std::string& out) {
    if (!(G.emergency_vtbl && G.fleet_tbl && G.post)) { out = "emergency FTL not available (signature missing)"; return false; }
    char msg[700];
    uint64_t before = commands::enqueue_count();
    int rc = emergency_raw(fid, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.emergency_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("fleet %u emergency FTL rc=%d %s", fid, rc, msg);
    out = msg;
    return rc == 1;
}

bool split(uint32_t src, uint32_t dest, const std::vector<uint32_t>& ship_ids, uint32_t player, bool dry, std::string& out) {
    if (!(G.split_vtbl && G.vec_vtbl && G.vec_assign && G.fleet_tbl && G.alloc && G.post)) {
        out = "fleet split not available (signature missing)";
        return false;
    }
    if (ship_ids.empty() || ship_ids.size() > 200) { out = "need 1..200 ship ids"; return false; }
    char msg[512];
    uint64_t before = commands::enqueue_count();
    int rc = split_raw(src, dest, ship_ids.data(), static_cast<int>(ship_ids.size()), player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.split_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("fleet split %zu ships from %u rc=%d %s", ship_ids.size(), src, rc, msg);
    out = msg;
    return rc == 1;
}

bool target_order(bool survey, uint32_t fleet_id, int32_t ttype, int32_t tid, int32_t sys, uint8_t kind, bool append, uint32_t player,
                  bool dry, std::string& out) {
    if (!(G.alloc && G.post && G.fleet_tbl && G.target_vtbl && (survey ? G.survey_vtbl : G.build_vtbl))) {
        out = "targeted fleet orders not available (signature missing)";
        return false;
    }
    char msg[256];
    uint64_t before = commands::enqueue_count();
    int rc = target_raw(survey, fleet_id, ttype, tid, sys, kind, append, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, survey ? G.survey_vtbl : G.build_vtbl)) {
        snprintf(msg, sizeof msg, "posted but the game did not enqueue it");
        rc = 0;
    }
    if (!dry) bridge::log::write("%s order fleet %u target (%d,%d,%d) kind %u -> rc=%d %s", survey ? "survey" : "build", fleet_id, ttype,
                                 tid, sys, kind, rc, msg);
    out = msg;
    return rc == 1;
}

bool set_stance(uint32_t fleet_id, int stance, uint32_t player, bool dry, std::string& out) {
    if (!(G.stance_vtbl && G.fleet_tbl && G.post)) { out = "fleet stance not available (signature missing)"; return false; }
    if (stance < 0 || stance > 2) { out = "stance must be 0 passive / 1 aggressive / 2 evasive"; return false; }
    char msg[400];
    uint64_t before = commands::enqueue_count();
    int rc = stance_raw(fleet_id, stance, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.stance_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("fleet_stance fleet %u -> %d rc=%d %s", fleet_id, stance, rc, msg);
    out = msg;
    return rc == 1;
}

bool land_armies(uint32_t fleet_id, uint32_t target, bool append, uint32_t player, bool dry, std::string& out) {
    if (!(G.land_vtbl && G.fleet_tbl && G.post)) { out = "land armies not available (signature missing)"; return false; }
    char msg[400];
    uint64_t before = commands::enqueue_count();
    int rc = land_raw(fleet_id, target, append, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.land_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("land_armies fleet %u -> %u rc=%d %s", fleet_id, target, rc, msg);
    out = msg;
    return rc == 1;
}

bool upgrade(uint32_t fleet_id, uint32_t starbase_id, bool append, uint32_t player, bool dry, std::string& out) {
    if (!(G.upgrade_vtbl && G.fleet_tbl && G.post)) { out = "fleet upgrade not available (signature missing)"; return false; }
    char msg[400];
    uint64_t before = commands::enqueue_count();
    int rc = upgrade_raw(fleet_id, starbase_id, append, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.upgrade_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("fleet_upgrade fleet %u at %u rc=%d %s", fleet_id, starbase_id, rc, msg);
    out = msg;
    return rc == 1;
}

bool follow_attack(uint32_t fleet_id, uint32_t target_fleet, bool append, uint32_t player, bool dry, std::string& out) {
    if (!(G.follow_vtbl && G.fleet_tbl && G.post)) { out = "follow/attack not available (signature missing)"; return false; }
    char msg[400];
    uint64_t before = commands::enqueue_count();
    int rc = follow_raw(fleet_id, target_fleet, append, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.follow_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("follow_attack fleet %u -> %u rc=%d %s", fleet_id, target_fleet, rc, msg);
    out = msg;
    return rc == 1;
}

bool fleets_live(const std::vector<uint32_t>& systems, uint32_t owner_always, std::string& out) {
    if (!G.fleet_tbl) { out = "[]"; return false; }
    std::string body;
    body.reserve(64 * 1024);
    int rc = fleets_live_raw(systems.data(), static_cast<int>(systems.size()), owner_always, &body);
    out = "[" + body + "]";
    return rc == 1;
}

}  // namespace bridge::fleet
