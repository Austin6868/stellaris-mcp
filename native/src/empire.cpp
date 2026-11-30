// 国家级命令：飞升天赋（虚表 0x251e168）、法令启用 / 取消（虚表 0x2571fb0 / 0x2571e40）。布局见 signatures.h。
// 通用做法：栈上组装 → 虚表槽 0x40 校验 → 槽 0x60 克隆到堆 → PostCommand。
#include "empire.h"

#include <windows.h>

#include <cstdio>
#include <cstring>

#include "commands.h"
#include "game.h"
#include "log.h"
#include "scan.h"
#include "signatures.h"

namespace bridge::empire {
namespace {

using PostFn = uint64_t(__fastcall*)(void* cmd, uint8_t force);
using ValidateFn = uint8_t(__fastcall*)(void* cmd, void* reasons);
using CloneFn = void*(__fastcall*)(void* self);
using ShownFn = uint8_t(__fastcall*)(void* edict, void* scope);
using ObjFn = void(__fastcall*)(void* self);

struct {
    PostFn post = nullptr;
    const void* perk_vtbl = nullptr;
    void** perk_db = nullptr;
    const void* edict_on_vtbl = nullptr;
    const void* edict_off_vtbl = nullptr;
    void** edict_db = nullptr;
    ShownFn shown_a = nullptr;
    ShownFn shown_b = nullptr;
    ObjFn scope_ctor = nullptr;
    ObjFn scope_dtor = nullptr;
} G;

// 法令是否"对本国显示"（界面列表 / AI 同款过滤）；拿不到函数时当作显示（交给游戏校验）
bool edict_shown(uint8_t* e, uint32_t player) {
    if (!(G.shown_a && G.shown_b && G.scope_ctor && G.scope_dtor)) return true;
    alignas(16) uint8_t sc[0x200];
    memset(sc, 0, sizeof sc);
    G.scope_ctor(sc);
    *reinterpret_cast<uint64_t*>(sc + 0x08) = 4;
    *reinterpret_cast<uint32_t*>(sc + 0x10) = player;
    *reinterpret_cast<uint64_t*>(sc + 0x14) = 0;
    *reinterpret_cast<uint64_t*>(sc + 0x1c) = 0;
    bool ok = G.shown_a(e, sc) && G.shown_b(e, sc);
    G.scope_dtor(sc);
    return ok;
}

uint8_t* find_first(const char* name, const char* pat, int* hits) {
    uint8_t* p = scan::find(scan::main_text(), pat, hits);
    bridge::log::write("sig %s: %d hit(s)", name, *hits);
    return p;
}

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

void fill_header(uint8_t* c, const void* vtbl) {
    memset(c, 0, 0x20);
    *reinterpret_cast<const void**>(c) = vtbl;
    *reinterpret_cast<int32_t*>(c + 0x08) = -1;
    *reinterpret_cast<uint32_t*>(c + 0x10) = 0xffff0000u;
}

void** vt(void* o) { return *reinterpret_cast<void***>(o); }

// 校验 + （非 dry）克隆投递。rc：1 通过 / 已投递，0 拒绝
int validate_post(uint8_t* c, bool dry) {
    if (!reinterpret_cast<ValidateFn>(vt(c)[0x40 / 8])(c, nullptr)) return 0;
    if (dry) return 1;
    void* heap = reinterpret_cast<CloneFn>(vt(c)[0x60 / 8])(c);
    if (!heap) return 0;
    G.post(heap, 0);
    return 1;
}

int perk_raw(const char* key, size_t klen, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        uint8_t* perk = db_find(G.perk_db, key, klen);
        if (!perk) { snprintf(msg, cap, "unknown ascension perk"); return 0; }
        alignas(16) uint8_t c[0x30];
        memset(c, 0, sizeof c);
        fill_header(c, G.perk_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = player;
        *reinterpret_cast<void**>(c + 0x28) = perk;
        int rc = validate_post(c, dry);
        if (!rc) snprintf(msg, cap, "game rejected the perk (no free perk slot / requirements not met / already taken)");
        else snprintf(msg, cap, dry ? "game accepts this ascension perk" : "ascension perk picked");
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the perk command");
        return -1;
    }
}

int edict_raw(const char* key, size_t klen, bool on, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        uint8_t* e = db_find(G.edict_db, key, klen);
        if (!e) { snprintf(msg, cap, "unknown edict"); return 0; }
        if (on && !edict_shown(e, player)) { snprintf(msg, cap, "this edict is not available to our empire (potential / prerequisites)"); return 0; }
        alignas(16) uint8_t c[0x60];
        memset(c, 0, sizeof c);
        fill_header(c, on ? G.edict_on_vtbl : G.edict_off_vtbl);
        game::pdx_string_make(c + 0x20, key);
        *reinterpret_cast<uint32_t*>(c + 0x50) = player;
        int rc = validate_post(c, dry);
        game::pdx_string_free(c + 0x20);
        if (!rc)
            snprintf(msg, cap, on ? "game rejected activating the edict (not enough resources / edict cap reached / not allowed / already active)"
                                  : "game rejected cancelling the edict (not active / still in its lock-in period)");
        else snprintf(msg, cap, "%s edict %s", dry ? "game accepts" : (on ? "activated" : "cancelled"), on ? "activation" : "cancellation");
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the edict command");
        return -1;
    }
}

bool posted(uint64_t before, const void* vtbl) {
    return commands::enqueue_count() != before && commands::last_enqueued_vtbl() == vtbl;
}

}  // namespace

bool init(void*, void* post) {
    using namespace sig;
    G.post = reinterpret_cast<PostFn>(post);
    int hits = 0;
    if (uint8_t* p = find_first("PerkCmd", kPerkCmd, &hits); p && hits == 1) G.perk_vtbl = scan::rel32(p + kPcVtbl);
    if (uint8_t* p = find_first("PerkDb", kPerkDb, &hits); p && hits == 1)
        G.perk_db = reinterpret_cast<void**>(scan::rel32(p + kPdGlobal));
    if (uint8_t* p = find_first("EdictActivateCmd", kEdictActivateCmd, &hits); p && hits == 1)
        G.edict_on_vtbl = scan::rel32(p + kEaVtbl);
    if (uint8_t* p = find_first("EdictCancelCmd", kEdictCancelCmd, &hits); p && hits == 1)
        G.edict_off_vtbl = scan::rel32(p + kEcVtbl);
    if (uint8_t* p = find_first("EdictDb", kEdictDb, &hits); p && hits == 1)
        G.edict_db = reinterpret_cast<void**>(scan::rel32(p + kEdGlobal));
    if (uint8_t* p = find_first("EdictShown", kEdictShown, &hits); p && hits == 1) {
        G.shown_a = reinterpret_cast<ShownFn>(scan::rel32(p + kEsShownA));
        G.shown_b = reinterpret_cast<ShownFn>(scan::rel32(p + kEsShownB));
    }
    if (uint8_t* p = find_first("ScopeCtor", kScopeCtor, &hits); p && hits == 1)
        G.scope_ctor = reinterpret_cast<ObjFn>(scan::rel32(p + kScFn));
    if (uint8_t* p = find_first("ScopeDtor", kScopeDtor, &hits); p && hits == 1)
        G.scope_dtor = reinterpret_cast<ObjFn>(scan::rel32(p + kSdFn));
    bool ok = G.post && G.perk_vtbl && G.perk_db && G.edict_on_vtbl && G.edict_off_vtbl && G.edict_db;
    bridge::log::write("empire commands ready: %d (perk %d, edict %d)", ok, G.perk_vtbl && G.perk_db,
                       G.edict_on_vtbl && G.edict_off_vtbl && G.edict_db);
    return ok;
}

bool pick_perk(const std::string& key, uint32_t player, bool dry, std::string& out) {
    if (!(G.post && G.perk_vtbl && G.perk_db)) { out = "ascension perks not available (signature missing)"; return false; }
    char msg[256];
    uint64_t before = commands::enqueue_count();
    int rc = perk_raw(key.c_str(), key.size(), player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.perk_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("pick_perk %s -> rc=%d %s", key.c_str(), rc, msg);
    out = msg;
    return rc == 1;
}

bool edict(const std::string& key, bool activate, uint32_t player, bool dry, std::string& out) {
    if (!(G.post && G.edict_on_vtbl && G.edict_off_vtbl && G.edict_db)) { out = "edicts not available (signature missing)"; return false; }
    char msg[256];
    uint64_t before = commands::enqueue_count();
    int rc = edict_raw(key.c_str(), key.size(), activate, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, activate ? G.edict_on_vtbl : G.edict_off_vtbl)) {
        snprintf(msg, sizeof msg, "posted but the game did not enqueue it");
        rc = 0;
    }
    if (!dry) bridge::log::write("edict %s %s -> rc=%d %s", activate ? "activate" : "cancel", key.c_str(), rc, msg);
    out = msg;
    return rc == 1;
}

}  // namespace bridge::empire
