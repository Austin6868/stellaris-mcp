// 国家级命令：飞升天赋（虚表 0x251e168）、法令启用 / 取消（虚表 0x2571fb0 / 0x2571e40）。布局见 signatures.h。
// 通用做法：栈上组装 → 虚表槽 0x40 校验 → 槽 0x60 克隆到堆 → PostCommand。
#include "empire.h"

#include <windows.h>

#include <cstdio>
#include <cstring>
#include <map>

#include "actions.h"
#include "commands.h"
#include "game.h"
#include "json_lite.h"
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
using CanRecruitFn = uint8_t(__fastcall*)(void* country, void* leader, void* reasons);

using AgendaReadyFn = bool (*)(void* gov);
using AgendaCostFn = int64_t* (*)(void* council, int64_t* out, void* country, int zero);

struct {
    PostFn post = nullptr;
    void*(__fastcall* alloc)(size_t) = nullptr;
    const void* perk_vtbl = nullptr;
    const void* policy_vtbl = nullptr;
    const void* claim_vtbl = nullptr;
    const void* decision_vtbl = nullptr;
    const void* embark_vtbl = nullptr;
    const void* disband_fleet_vtbl = nullptr;
    const void* disband_ship_vtbl = nullptr;
    const void* u32vec_vtbl = nullptr;
    void(__fastcall* vec_push)(void* vec, const uint32_t* v) = nullptr;
    void(__fastcall* game_free)(void* p) = nullptr;
    int(__fastcall* ai_acceptance)(void* action, uint32_t x, void* reasons) = nullptr;
    void** decision_db = nullptr;
    void(__fastcall* wg_ctor)(void* out, void* type) = nullptr;
    void(__fastcall* wg_assign)(void* dst, void* src) = nullptr;
    void** wg_db = nullptr;
    void** policy_db = nullptr;
    void** perk_db = nullptr;
    const void* edict_on_vtbl = nullptr;
    const void* edict_off_vtbl = nullptr;
    void** edict_db = nullptr;
    ShownFn shown_a = nullptr;
    ShownFn shown_b = nullptr;
    ObjFn scope_ctor = nullptr;
    ObjFn scope_dtor = nullptr;
    void** leader_tbl = nullptr;
    CanRecruitFn can_recruit = nullptr;
    const void* recruit_vtbl = nullptr;
    const void* assign_vtbl = nullptr;
    const void* dismiss_vtbl = nullptr;
    const void* gc_vote_vtbl = nullptr;
    const void* gc_support_vtbl = nullptr;
    const void* gc_oppose_vtbl = nullptr;
    const void* gc_abstain_vtbl = nullptr;
    const void* gc_propose_vtbl = nullptr;
    void** resolution_db = nullptr;
    void** fed_law_db = nullptr;
    void** agreement_preset_db = nullptr;
    uint8_t* (__fastcall* preset_default)(void* db, uint32_t subject, uint32_t overlord) = nullptr;
    bool (__fastcall* preset_potential)(void* preset, uint32_t subject, uint32_t overlord) = nullptr;
    void (__fastcall* terms_assign)(void* dst, const void* src) = nullptr;
    const void* rights_vtbl = nullptr;
    void** rights_default_module = nullptr;
    void* (__fastcall* rights_get)(void* module, void* species, uint8_t* explicit_out) = nullptr;  // per-species (sub_8d8990)
    void (__fastcall* rights_ctor)(void* settings) = nullptr;
    void (__fastcall* rights_copy)(void* dst, const void* src, uint8_t a, uint8_t b) = nullptr;
    void** species_tbl = nullptr;
    int rights_module_off = -1;  // country -> species rights module, read from the kSpeciesTbl match (0x2f30 -> 0x2f70 on 4.6.2)
    void** citizenship_db = nullptr;
    const void* espop_vtbl = nullptr;
    const void* espop_vec_vtbl = nullptr;
    const void* espop_target_vtbl = nullptr;
    void** espop_db = nullptr;
    const void* setwg_vtbl = nullptr;
    const void* sitapp_vtbl = nullptr;
    const void* answer_vtbl = nullptr;
    int dl_arr_a = -1, dl_cnt_a = -1, dl_arr_b = -1, dl_cnt_b = -1;  // 国家对象里两张待答复表的偏移
    void*(__fastcall* action_factory)(int id) = nullptr;
    void** country_tbl = nullptr;
    const void* diplo_cmd_vtbl = nullptr;
    int64_t*(__fastcall* naval_cap_max)(void* country, int64_t* out, void* unused) = nullptr;
    int war_count_off = -1;
    void*(__fastcall* peace_builder)(void* view, void* out_cmd, uint32_t target) = nullptr;
    int peace_view_war_off = -1;
    int(__fastcall* save_fn)(void* mgr, void* name, bool cloud, bool overwrite) = nullptr;
    int save_mgr_off = -1;
    void** ingame_idler = nullptr;
    int paused_off = -1;  // byte on the in-game idler, 1 while paused (kGamePausedFlag)
    void** cur_idler = nullptr;
    void(__fastcall* exit_to_menu)(void* idler) = nullptr;
    int launch_flag_off = -1;
    uint8_t* frontend_update_site = nullptr;
    // 殖民地飞升
    const void* asc_vtbl = nullptr;
    void** asc_colony_tbl = nullptr;
    int asc_tier_off = -1;
    void** asc_res_db = nullptr;
    const void* asc_bag_vtbl = nullptr;
    int(__fastcall* asc_cost)(void* colony, void* bag, void* tooltip) = nullptr;
    void** asc_country_tbl = nullptr;
    int(__fastcall* asc_slots)(void* country) = nullptr;
    const int* asc_def[4] = {};  // STARTING_POINT, MIN, ASCENSION_PERKS_SLOTS, COMPLETION_BONUS
    // 星球自动化 / 自动研究
    const void* pa_vtbl = nullptr;
    void** pa_colony_tbl = nullptr;
    int pa_flag_off = -1;
    const void* ar_vtbl = nullptr;
    int ar_flag_off = -1;
    const void* agenda_launch_vtbl = nullptr;
    AgendaReadyFn agenda_ready = nullptr;  // sub_6f5f90(government): progress >= cost
    AgendaCostFn agenda_cost = nullptr;    // sub_4e5be0
    uint32_t gov_off = 0;                  // country -> government (0x1db0)
    uint8_t agenda_prog_off = 0;           // government -> progress int64 (0x68)
    const void* reform_vtbl = nullptr;
    const void* pa_set_vtbl = nullptr;
    const void* mt_new_vtbl = nullptr;
    const void* pua_vtbl = nullptr;
    const void* resettle_vtbl = nullptr;
    const void* reinforce_a_vtbl = nullptr;
    const void* job_limit_vtbl = nullptr;
    const void* fav_job_vtbl = nullptr;
    const void* bld_toggle_vtbl = nullptr;  // disable / enable building (toggle)
    const void* sb_downgrade_vtbl = nullptr;  // downgrade a starbase
    const void* bld_downgrade_vtbl = nullptr;  // downgrade a building one tier
    void** bld_tbl = nullptr;               // building table (from the command's validator; null = state not readable)
    const void* terraform_vtbl = nullptr;
    const void* election_vtbl = nullptr;
    void** job_tbl = nullptr;
    const void* reinforce_b_vtbl = nullptr;
    const void* mt_edit_vtbl = nullptr;
    const void* mt_remove_vtbl = nullptr;
    const void* mt_rec_vtbl = nullptr;
    const void* mt_resref_vtbl = nullptr;
    const void* ar_allow_vtbl = nullptr;
    const void* ar_deny_vtbl = nullptr;
    const void* civic_vec_vtbl = nullptr;
    void(__fastcall* vec_assign)(void* vec, int pos, void* const* data, int n) = nullptr;
    void** civic_db = nullptr;
    const void* agenda_set_vtbl = nullptr;
} G;

std::map<std::string, int> g_action_ids;

scan::Range section(const char* name) {
    auto* base = reinterpret_cast<uint8_t*>(GetModuleHandleW(nullptr));
    auto* dos = reinterpret_cast<IMAGE_DOS_HEADER*>(base);
    auto* nt = reinterpret_cast<IMAGE_NT_HEADERS64*>(base + dos->e_lfanew);
    auto* sec = IMAGE_FIRST_SECTION(nt);
    for (WORD i = 0; i < nt->FileHeader.NumberOfSections; ++i, ++sec)
        if (strncmp(reinterpret_cast<const char*>(sec->Name), name, 8) == 0) return {base + sec->VirtualAddress, sec->Misc.VirtualSize};
    return {};
}

// 外交行动名 → 编号：在 .rdata 找 "\0名字\0"，再在 .text 找 "4C 8D 05 rel32(→名字) BA imm32"（sub_185940 的注册写法）。-1 = 没找到
int action_id(const std::string& name) {
    auto it = g_action_ids.find(name);
    if (it != g_action_ids.end()) return it->second;
    int id = -1;
    scan::Range rd = section(".rdata"), tx = scan::main_text();
    if (rd.begin && tx.begin && !name.empty() && name.size() < 100) {
        std::string pat = std::string(1, '\0') + name + std::string(1, '\0');
        uint8_t* str = nullptr;
        for (size_t i = 0; i + pat.size() <= rd.size; ++i)
            if (rd.begin[i] == 0 && memcmp(rd.begin + i, pat.data(), pat.size()) == 0) { str = rd.begin + i + 1; break; }
        if (str) {
            for (size_t i = 0; i + 12 <= tx.size; ++i) {
                uint8_t* q = tx.begin + i;
                if (q[0] == 0x4C && q[1] == 0x8D && q[2] == 0x05 && scan::rel32(q + 3) == str && q[7] == 0xBA) {
                    memcpy(&id, q + 8, 4);
                    break;
                }
            }
        }
    }
    g_action_ids[name] = id;
    bridge::log::write("diplomatic action '%s' -> id 0x%x", name.c_str(), id);
    return id;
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

// Guarded reads of game memory for code paths outside any __try (a bad pointer returns false instead of crashing the game).
bool safe_read_ptr(const void* addr, void** out) {
    __try {
        *out = *reinterpret_cast<void* const*>(addr);
        return true;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        *out = nullptr;
        return false;
    }
}

bool safe_read_u32(const void* addr, uint32_t* out) {
    __try {
        *out = *reinterpret_cast<const uint32_t*>(addr);
        return true;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        *out = 0;
        return false;
    }
}

bool safe_read_u8(const void* addr, uint8_t* out) {
    __try {
        *out = *reinterpret_cast<const uint8_t*>(addr);
        return true;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        *out = 0;
        return false;
    }
}

uint8_t* db_find_unguarded(void** global, const char* key, size_t klen);

// Some callers (declare_war, set_species_right...) are not inside a __try, so the lookup guards itself.
uint8_t* db_find(void** global, const char* key, size_t klen) {
    __try {
        return db_find_unguarded(global, key, klen);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return nullptr;
    }
}

uint8_t* db_find_unguarded(void** global, const char* key, size_t klen) {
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

// 游戏给的拒绝原因（最近一次校验）：校验 / 判断函数的"原因收集对象"= 游戏字符串对象 PdxString（2026-11-30 实测合并舰队拿到了
// "over our Command Limit of 50"）。去掉颜色控制符（\x11 / § + 字母），换行变空格。
char g_why[1500];

void read_reason(uint8_t* rs) { game::pdx_string_plain(rs, g_why, sizeof g_why); }

const char* why_or(const char* fallback) { return g_why[0] ? g_why : fallback; }

// 校验 + （非 dry）克隆投递。rc：1 通过 / 已投递，0 拒绝（原因在 g_why）
int validate_post(uint8_t* c, bool dry) {
    alignas(16) uint8_t rs[game::kPdxStringSize];
    game::pdx_string_make(rs, "");
    bool ok = reinterpret_cast<ValidateFn>(vt(c)[0x40 / 8])(c, rs) != 0;
    read_reason(rs);
    game::pdx_string_free(rs);
    if (!ok) return 0;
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
        if (!rc) snprintf(msg, cap, "game rejected the perk: %s", why_or("no free perk slot / requirements not met / already taken"));
        else snprintf(msg, cap, dry ? "game accepts this ascension perk" : "ascension perk picked");
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the perk command");
        return -1;
    }
}

bool name_is(uint8_t* t, const char* key, size_t klen) {
    uint64_t size = *reinterpret_cast<uint64_t*>(t + 0x30);
    uint64_t cap = *reinterpret_cast<uint64_t*>(t + 0x38);
    if (size != klen) return false;
    const char* s = cap >= 16 ? *reinterpret_cast<const char**>(t + 0x20) : reinterpret_cast<const char*>(t + 0x20);
    return memcmp(s, key, klen) == 0;
}

int embark_raw(const uint32_t* ids, int n, bool dry, char* msg, size_t cap) {
    alignas(16) uint8_t c[0x40];
    memset(c, 0, sizeof c);
    fill_header(c, G.embark_vtbl);
    *reinterpret_cast<const void**>(c + 0x20) = G.u32vec_vtbl;
    int rc = 0;
    __try {
        for (int i = 0; i < n; ++i) G.vec_push(c + 0x20, &ids[i]);
        rc = validate_post(c, dry);
        if (!rc) snprintf(msg, cap, "game rejected embarking: %s", why_or("armies not on a planet we control / already embarked / not assault armies"));
        else snprintf(msg, cap, dry ? "game accepts embarking %d armies" : "%d armies ordered to embark into orbit", n);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the embark command");
        rc = -1;
    }
    void* data = *reinterpret_cast<void**>(c + 0x28);
    if (data && G.game_free) G.game_free(data);
    return rc;
}

int disband_raw(const void* vtbl, const uint32_t* ids, int n, uint32_t player, bool dry, char* msg, size_t cap) {
    alignas(16) uint8_t c[0x40];
    memset(c, 0, sizeof c);
    fill_header(c, vtbl);
    *reinterpret_cast<const void**>(c + 0x20) = G.u32vec_vtbl;
    *reinterpret_cast<uint32_t*>(c + 0x38) = player;
    int rc = 0;
    __try {
        for (int i = 0; i < n; ++i) G.vec_push(c + 0x20, &ids[i]);
        rc = validate_post(c, dry);
        if (!rc) snprintf(msg, cap, "game rejected disbanding: %s", why_or("(no reason text)"));
        else snprintf(msg, cap, dry ? "game accepts disbanding %d item(s)" : "%d item(s) disbanded", n);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the disband command");
        rc = -1;
    }
    void* data = *reinterpret_cast<void**>(c + 0x28);
    if (data && G.game_free) G.game_free(data);
    return rc;
}

int decision_raw(const char* key, size_t klen, uint32_t planet_id, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        uint8_t* d = db_find(G.decision_db, key, klen);
        if (!d) { snprintf(msg, cap, "unknown decision"); return 0; }
        alignas(16) uint8_t c[0x38];
        memset(c, 0, sizeof c);
        fill_header(c, G.decision_vtbl);
        *reinterpret_cast<void**>(c + 0x20) = d;
        *reinterpret_cast<uint64_t*>(c + 0x28) = planet_id;  // 句柄类型 0 = 星球
        *reinterpret_cast<uint32_t*>(c + 0x30) = player;
        int rc = validate_post(c, dry);
        if (!rc) snprintf(msg, cap, "game rejected the decision: %s", why_or("not available on this planet / cannot afford"));
        else snprintf(msg, cap, dry ? "game accepts enacting this decision" : "decision enacted");
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the decision command");
        return -1;
    }
}

int claim_raw(uint32_t system_id, uint32_t player, uint32_t pm_c0, bool dry, char* msg, size_t cap) {
    __try {
        alignas(16) uint8_t c[0x30];
        memset(c, 0, sizeof c);
        fill_header(c, G.claim_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = player;
        *reinterpret_cast<uint32_t*>(c + 0x24) = system_id;
        *reinterpret_cast<int32_t*>(c + 0x28) = 1;
        *reinterpret_cast<uint32_t*>(c + 0x2c) = pm_c0;
        int rc = validate_post(c, dry);
        if (!rc) snprintf(msg, cap, "game rejected the claim: %s", why_or("not enough influence / not claimable"));
        else snprintf(msg, cap, dry ? "game accepts claiming system %u" : "claimed system %u", system_id);
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the claim command");
        return -1;
    }
}

int policy_raw(const char* pol, size_t plen, const char* opt, size_t olen, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        uint8_t* p = db_find(G.policy_db, pol, plen);
        if (!p) { snprintf(msg, cap, "unknown policy"); return 0; }
        auto** opts = *reinterpret_cast<uint8_t***>(p + 0x320);
        int n = *reinterpret_cast<int*>(p + 0x32c);
        uint8_t* o = nullptr;
        for (int i = 0; opts && i < n && i < 64; ++i)
            if (opts[i] && name_is(opts[i], opt, olen)) o = opts[i];
        if (!o) { snprintf(msg, cap, "policy has no such option"); return 0; }
        alignas(16) uint8_t c[0x38];
        memset(c, 0, sizeof c);
        fill_header(c, G.policy_vtbl);
        *reinterpret_cast<void**>(c + 0x20) = p;
        *reinterpret_cast<void**>(c + 0x28) = o;
        *reinterpret_cast<uint32_t*>(c + 0x30) = player;
        if (!reinterpret_cast<ValidateFn>(vt(c)[0x40 / 8])(c, nullptr)) {
            snprintf(msg, cap, "game rejected the policy change (option not available to us, or the policy is still on its change cooldown)");
            return 0;
        }
        if (dry) { snprintf(msg, cap, "game accepts this policy change"); return 1; }
        void* heap = G.alloc(0x38);
        memcpy(heap, c, 0x38);
        G.post(heap, 0);
        snprintf(msg, cap, "policy changed");
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the policy command");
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
            snprintf(msg, cap, "game rejected %s the edict: %s", on ? "activating" : "cancelling",
                     why_or(on ? "not enough resources / edict cap reached / not allowed / already active" : "not active / still locked in"));
        else snprintf(msg, cap, "%s edict %s", dry ? "game accepts" : (on ? "activated" : "cancelled"), on ? "activation" : "cancellation");
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the edict command");
        return -1;
    }
}

int recruit_raw(uint32_t leader_id, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        uint8_t* l = table_lookup(G.leader_tbl, leader_id, 0x20);
        if (!l) { snprintf(msg, cap, "no such leader %u", leader_id); return 0; }
        void* me = actions::player_object();
        // sub_7fffd0 的两条拒绝原因（2026-11-30 静态分析）：领袖对象 +0xb80 的 u16 第 11 位 = 培训中（CANNOT_HIRE_LEADER_IN_TRAINING），
        // 否则就是付不起（CANNOT_AFFORD_TO_HIRE）。超出领袖上限不拦（界面只提示加维护费后照样能招）。
        bool training = ((*reinterpret_cast<uint16_t*>(l + 0xb80) >> 11) & 1) != 0;
        bool can = false;
        if (me) {
            alignas(16) uint8_t rs[game::kPdxStringSize];
            game::pdx_string_make(rs, "");
            can = G.can_recruit(me, l, rs) != 0;
            read_reason(rs);
            game::pdx_string_free(rs);
        }
        if (!can) {
            snprintf(msg, cap, "%s (%s)", training ? "leader is still in training" : "cannot afford to hire this leader",
                     why_or(training ? "CANNOT_HIRE_LEADER_IN_TRAINING" : "CANNOT_AFFORD_TO_HIRE"));
            return 0;
        }
        alignas(16) uint8_t c[0x28];
        memset(c, 0, sizeof c);
        fill_header(c, G.recruit_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = player;
        *reinterpret_cast<uint32_t*>(c + 0x24) = leader_id;
        int rc = validate_post(c, dry);
        if (!rc) snprintf(msg, cap, "game rejected recruiting leader %u: %s", leader_id, why_or("?"));
        else snprintf(msg, cap, dry ? "game accepts recruiting leader %u" : "leader %u recruited", leader_id);
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the recruit command");
        return -1;
    }
}

int dismiss_raw(uint32_t leader_id, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        if (!table_lookup(G.leader_tbl, leader_id, 0x20)) { snprintf(msg, cap, "no such leader %u", leader_id); return 0; }
        alignas(16) uint8_t c[0x28];
        memset(c, 0, sizeof c);
        fill_header(c, G.dismiss_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = player;
        *reinterpret_cast<uint32_t*>(c + 0x24) = leader_id;
        int rc = validate_post(c, dry);
        if (!rc) snprintf(msg, cap, "game rejected dismissing leader %u: %s", leader_id, why_or("?"));
        else snprintf(msg, cap, "%s%s%s", dry ? "game accepts dismissing leader" : "leader dismissed",
                      g_why[0] ? " | " : "", g_why);
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the dismiss command");
        return -1;
    }
}

int assign_raw(uint32_t leader_id, uint8_t type, uint32_t task, uint32_t target, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        uint8_t* l = table_lookup(G.leader_tbl, leader_id, 0x20);
        if (!l) { snprintf(msg, cap, "no such leader %u", leader_id); return 0; }
        alignas(16) uint8_t c[0x38];
        memset(c, 0, sizeof c);
        fill_header(c, G.assign_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = leader_id;
        c[0x24] = type;
        *reinterpret_cast<uint32_t*>(c + 0x28) = task;
        *reinterpret_cast<uint32_t*>(c + 0x2c) = target;
        *reinterpret_cast<uint32_t*>(c + 0x30) = 0;
        c[0x34] = 1;
        (void)player;
        int rc = validate_post(c, dry);
        if (!rc) snprintf(msg, cap, "game rejected assigning leader %u: %s", leader_id, why_or("wrong class for this post / not ours / already there / invalid target"));
        else snprintf(msg, cap, dry ? "game accepts assigning leader %u" : "leader %u assigned", leader_id);
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the assign command");
        return -1;
    }
}

struct PendingRow {
    char list;
    uint64_t key;
    int state;
    uint64_t vt_rva;
    uint32_t party_a, party_b;  // 行动对象 +0x20 / +0x24（双方国家 ID；哪个是发起方未核实）
};

// 读两张待答复表（只读内存，SEH 保护）。返回条数，-1 = 不可用
int pending_rows(PendingRow* rows, int cap) {
    int emitted = 0;
    __try {
        void* me = actions::player_object();
        if (!me || G.dl_arr_a < 0) return -1;
        auto* c = static_cast<uint8_t*>(me);
        const int arrs[2] = {G.dl_arr_a, G.dl_arr_b}, cnts[2] = {G.dl_cnt_a, G.dl_cnt_b}, strides[2] = {48, 16};
        auto base = reinterpret_cast<uintptr_t>(GetModuleHandleW(nullptr));
        for (int t = 0; t < 2; ++t) {
            int n = *reinterpret_cast<int*>(c + cnts[t]);
            auto* arr = *reinterpret_cast<uint8_t**>(c + arrs[t]);
            if (n <= 0 || n > 500 || !arr) continue;
            for (int i = 0; i < n && emitted < cap; ++i) {
                auto* o = *reinterpret_cast<uint8_t**>(arr + i * strides[t] + 8);
                if (!o) continue;
                rows[emitted++] = {t ? 'b' : 'a', *reinterpret_cast<uint64_t*>(o + 0x30), *reinterpret_cast<int*>(o + 0x28),
                                   reinterpret_cast<uintptr_t>(*reinterpret_cast<void**>(o)) - base,
                                   *reinterpret_cast<uint32_t*>(o + 0x20), *reinterpret_cast<uint32_t*>(o + 0x24)};
            }
        }
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return -1;
    }
    return emitted;
}

std::string pending_raw(uint32_t) {
    PendingRow rows[64];
    int n = pending_rows(rows, 64);
    if (n < 0) return "null";
    std::string out = "[";
    for (int i = 0; i < n; ++i) {
        char buf[260];
        snprintf(buf, sizeof buf,
                 "%s{\"list\":\"%c\",\"key\":\"%llu\",\"key_low\":%u,\"state\":%d,\"vtbl_rva\":\"0x%llx\",\"party_a\":%u,\"party_b\":%u}",
                 i ? "," : "", rows[i].list, (unsigned long long)rows[i].key, static_cast<uint32_t>(rows[i].key), rows[i].state,
                 (unsigned long long)rows[i].vt_rva, rows[i].party_a, rows[i].party_b);
        out += buf;
    }
    return out + "]";
}

int answer_raw(uint64_t key, bool accept, bool dry, char* msg, size_t cap) {
    __try {
        alignas(16) uint8_t c[0x30];
        memset(c, 0, sizeof c);
        fill_header(c, G.answer_vtbl);
        *reinterpret_cast<uint64_t*>(c + 0x20) = key;
        c[0x28] = accept ? 1 : 0;
        int rc = validate_post(c, dry);
        if (!rc) snprintf(msg, cap, "game rejected the answer: %s", why_or("no such pending proposal / already answered"));
        else snprintf(msg, cap, "%s %s", dry ? "game accepts" : "posted:", accept ? "accept" : "decline");
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the answer command");
        return -1;
    }
}

int propose_raw(int id, bool is_peace, uint32_t target, uint32_t player, bool dry, char* msg, size_t cap, void* war_goal = nullptr) {
    __try {
        uint8_t* tc = table_lookup(G.country_tbl, target, 0x20);
        if (!tc) { snprintf(msg, cap, "no such country %u", target); return 0; }
        if (target == player) { snprintf(msg, cap, "cannot target ourselves"); return 0; }
        void* me = actions::player_object();
        void* a = G.action_factory(id);
        if (!a || !me) { snprintf(msg, cap, "the game could not create this diplomatic action"); return 0; }
        // 双方：+0x20 = 发起方（我方）、+0x24 = 接收方。vtbl[0xa8] 写 +0x20、vtbl[0xb0] 写 +0x24（反汇编 sub_a496b0 / sub_a496d0）。
        // 【2026-11-30 修正】第一版照控制台 peace 写成 a8(对方)、b0(我方)，等于以对方名义向我方提案：
        // 互不侵犯报"需要使馆或使节"（查的是对方有没有使节在我国）、我方"发出"的条约提案挂在我方待答复表里没人理。
        reinterpret_cast<void(__fastcall*)(void*, void*)>(vt(a)[0xa8 / 8])(a, me);
        reinterpret_cast<void(__fastcall*)(void*, void*)>(vt(a)[0xb0 / 8])(a, tc);
        // 【2026-11-30 崩溃根因】控制台 peace 只对"求和"行动（0x90 字节）写 +0x64；第一版对所有行动都写，而 embassy 等行动对象
        // 只有 0x50 / 0x68 字节 → 堆越界写，之后存档序列化时访问冲突。只在求和时写。
        if (is_peace) *reinterpret_cast<int32_t*>(static_cast<uint8_t*>(a) + 0x64) = 0;
        if (war_goal) {
            // 只对宣战行动（照控制台 declare_war）：行动 +0x50 是 0x20 字节的战争目标对象
            alignas(16) uint8_t wg[0x40] = {};
            G.wg_ctor(wg, war_goal);
            G.wg_assign(static_cast<uint8_t*>(a) + 0x50, wg);
        }
        auto* c = static_cast<uint8_t*>(G.alloc(0x28));
        memset(c, 0, 0x28);
        fill_header(c, G.diplo_cmd_vtbl);
        *reinterpret_cast<void**>(c + 0x20) = a;
        alignas(16) uint8_t rs[game::kPdxStringSize];
        game::pdx_string_make(rs, "");
        bool ok = reinterpret_cast<ValidateFn>(vt(c)[0x40 / 8])(c, rs) != 0;
        read_reason(rs);
        game::pdx_string_free(rs);
        // 对方 AI 的接受度和构成（外交界面 tooltip 同款，只读）
        char acc[400] = "";
        if (G.ai_acceptance && !war_goal) {
            alignas(16) uint8_t ar[game::kPdxStringSize];
            game::pdx_string_make(ar, "");
            int v = G.ai_acceptance(a, *reinterpret_cast<uint32_t*>(static_cast<uint8_t*>(a) + 0x4c), ar);
            char why[300];
            game::pdx_string_plain(ar, why, sizeof why);
            game::pdx_string_free(ar);
            snprintf(acc, sizeof acc, " | AI acceptance %d: %s", v, why);
        }
        if (!ok || dry) {
            reinterpret_cast<void(__fastcall*)(void*, uint32_t)>(vt(c)[0])(c, 1);
            if (!ok) snprintf(msg, cap, "game rejected the proposal: %s%s", why_or("(no reason text)"), acc);
            else snprintf(msg, cap, "game accepts sending this proposal to country %u%s", target, acc);
            return ok ? 1 : 0;
        }
        G.post(c, 0);
        snprintf(msg, cap, "proposal sent to country %u (the other side decides)", target);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the proposal");
        return -1;
    }
}

// Federation law proposal (2026-12-28, static): action_vote_for_federation_law (id 0x4135, 0x58 bytes; the factory sub_ad1a40
// allocates 0x58 and puts a default law at +0x50). The UI (sub_16cab40, FEDERATION_PROPOSE_LAW_DESC) and the AI (sub_c9d7e0)
// both fill +0x20 = proposer (us), +0x24 = federation leader country id, +0x50 = federation_law db entry. The leader may be us
// (president), so unlike propose_raw the receiver may equal the player. Wrapped in the same diplomatic command as propose_raw.
// TODO(RE): the UI confirmation dialog's own post path (sub_13861e0) was not followed; assumed to be the diplomatic command.
int fed_law_raw(int id, const char* key, size_t klen, uint32_t leader, bool dry, char* msg, size_t cap) {
    __try {
        uint8_t* law = db_find(G.fed_law_db, key, klen);
        if (!law) { snprintf(msg, cap, "unknown federation law %.*s", static_cast<int>(klen), key); return 0; }
        void* me = actions::player_object();
        uint8_t* lc = table_lookup(G.country_tbl, leader, 0x20);
        if (!lc || !me) { snprintf(msg, cap, "no such federation leader country %u", leader); return 0; }
        void* a = G.action_factory(id);
        if (!a) { snprintf(msg, cap, "the game could not create the federation law action"); return 0; }
        reinterpret_cast<void(__fastcall*)(void*, void*)>(vt(a)[0xa8 / 8])(a, me);
        reinterpret_cast<void(__fastcall*)(void*, void*)>(vt(a)[0xb0 / 8])(a, lc);
        *reinterpret_cast<uint8_t**>(static_cast<uint8_t*>(a) + 0x50) = law;
        auto* c = static_cast<uint8_t*>(G.alloc(0x28));
        memset(c, 0, 0x28);
        fill_header(c, G.diplo_cmd_vtbl);
        *reinterpret_cast<void**>(c + 0x20) = a;
        alignas(16) uint8_t rs[game::kPdxStringSize];
        game::pdx_string_make(rs, "");
        bool ok = reinterpret_cast<ValidateFn>(vt(c)[0x40 / 8])(c, rs) != 0;
        read_reason(rs);
        game::pdx_string_free(rs);
        if (!ok || dry) {
            reinterpret_cast<void(__fastcall*)(void*, uint32_t)>(vt(c)[0])(c, 1);
            if (!ok) snprintf(msg, cap, "game rejected the law proposal: %s", why_or("(no reason text)"));
            else snprintf(msg, cap, "game accepts proposing %.*s (a federation vote follows)", static_cast<int>(klen), key);
            return ok ? 1 : 0;
        }
        G.post(c, 0);
        snprintf(msg, cap, "law proposal %.*s posted (the federation votes on it)", static_cast<int>(klen), key);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the federation law proposal");
        return -1;
    }
}

// Demand that `target` becomes OUR subject (2026-12-30, static): action_demand_subjugation, 0x1e8 bytes. The subjugation screen
// fills it through slot 0x38 (sender, recipient): +0x20 / +0x24 the two sides, +0x70 overlord and +0x74 subject when +0x50 == 0,
// loyalty at +0x1e0; the agreement terms sit at +0xc0 and are copied from the preset (+0x80). Wrapped like propose_raw.
// The direction is read back from the object before anything is validated: we must be the overlord, never the subject.
const char* preset_key(uint8_t* p) {
    return *reinterpret_cast<uint64_t*>(p + 0x38) >= 16 ? *reinterpret_cast<const char**>(p + 0x20) : reinterpret_cast<const char*>(p + 0x20);
}

bool preset_usable(uint8_t* p, uint32_t subject, uint32_t overlord) {
    return p && !p[0x71] && !p[0x231] && G.preset_potential(p, subject, overlord);
}

int subjugate_raw(int id, const char* key, size_t klen, uint32_t target, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        uint8_t* tc = table_lookup(G.country_tbl, target, 0x20);
        if (!tc) { snprintf(msg, cap, "no such country %u", target); return 0; }
        if (target == player) { snprintf(msg, cap, "cannot target ourselves"); return 0; }
        void* me = actions::player_object();
        void* db = *G.agreement_preset_db;
        if (!me || !db) { snprintf(msg, cap, "no player country or no agreement presets"); return 0; }
        uint8_t* preset = klen ? db_find(G.agreement_preset_db, key, klen) : G.preset_default(db, target, player);
        if (!preset || preset[0x71]) {
            snprintf(msg, cap, "%s %.*s", klen ? "unknown agreement preset" : "the game has no default agreement preset for this country", static_cast<int>(klen), key);
            return 0;
        }
        if (!preset_usable(preset, target, player)) {
            snprintf(msg, cap, "the diplomacy screen does not offer agreement preset %.60s for this country", preset_key(preset));
            return 0;
        }
        void* a = G.action_factory(id);
        if (!a) { snprintf(msg, cap, "the game could not create the subjugation action"); return 0; }
        const char* nm = reinterpret_cast<const char*(__fastcall*)(void*)>(vt(a)[0x70 / 8])(a);
        if (!nm || strncmp(nm, "ACTION_DEMAND_SUBJUGATION", 26) != 0) {
            snprintf(msg, cap, "the game created a different action, nothing was sent");  // layout unknown: leave the object alone
            return 0;
        }
        reinterpret_cast<void(__fastcall*)(void*, void*, void*)>(vt(a)[0x38 / 8])(a, me, tc);
        auto* o = static_cast<uint8_t*>(a);
        G.terms_assign(o + 0xc0, preset + 0x80);
        auto* c = static_cast<uint8_t*>(G.alloc(0x28));
        memset(c, 0, 0x28);
        fill_header(c, G.diplo_cmd_vtbl);
        *reinterpret_cast<void**>(c + 0x20) = a;
        auto destroy = reinterpret_cast<void(__fastcall*)(void*, uint32_t)>(vt(c)[0]);
        uint32_t sender = *reinterpret_cast<uint32_t*>(o + 0x20), receiver = *reinterpret_cast<uint32_t*>(o + 0x24);
        uint32_t overlord = *reinterpret_cast<uint32_t*>(o + 0x70), subject = *reinterpret_cast<uint32_t*>(o + 0x74);
        if (*reinterpret_cast<int32_t*>(o + 0x50) != 0 || sender != player || receiver != target || overlord != player || subject != target) {
            destroy(c, 1);
            snprintf(msg, cap, "refused: the action does not read as us (%u) over them (%u): overlord %u, subject %u", player, target, overlord, subject);
            return 0;
        }
        alignas(16) uint8_t rs[game::kPdxStringSize];
        game::pdx_string_make(rs, "");
        bool ok = reinterpret_cast<ValidateFn>(vt(c)[0x40 / 8])(c, rs) != 0;
        read_reason(rs);
        game::pdx_string_free(rs);
        char acc[2200] = "";
        if (G.ai_acceptance) {
            alignas(16) uint8_t ar[game::kPdxStringSize];
            game::pdx_string_make(ar, "");
            int v = G.ai_acceptance(a, *reinterpret_cast<uint32_t*>(o + 0x4c), ar);
            char why[2000];
            game::pdx_string_plain(ar, why, sizeof why);
            game::pdx_string_free(ar);
            snprintf(acc, sizeof acc, " | AI acceptance %d: %s", v, why);
        }
        if (!ok || dry) {
            destroy(c, 1);
            if (!ok) snprintf(msg, cap, "[preset %.60s] game rejected the proposal: %s%s", preset_key(preset), why_or("(no reason text)"), acc);
            else snprintf(msg, cap, "[preset %.60s] game accepts sending this proposal to country %u%s", preset_key(preset), target, acc);
            return ok ? 1 : 0;
        }
        G.post(c, 0);
        snprintf(msg, cap, "[preset %.60s] proposal sent to country %u (the other side decides)%s", preset_key(preset), target, acc);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the subjugation proposal");
        return -1;
    }
}

// Read-only: the presets the screen would offer us as overlord of `target`, comma separated. -1 = exception
int subject_presets_raw(uint32_t target, uint32_t player, char* buf, size_t cap) {
    __try {
        auto* db = static_cast<uint8_t*>(*G.agreement_preset_db);
        if (!db || !table_lookup(G.country_tbl, target, 0x20)) return 0;
        int n = *reinterpret_cast<int*>(db + 0x64), found = 0;
        auto** arr = *reinterpret_cast<uint8_t***>(db + 0x58);
        if (!arr || n <= 0 || n > 1000) return 0;
        size_t used = 0;
        for (int i = 0; i < n; ++i) {
            if (!preset_usable(arr[i], target, player)) continue;
            int w = snprintf(buf + used, cap - used, "%s%.60s", found ? "," : "", preset_key(arr[i]));
            if (w < 0 || static_cast<size_t>(w) >= cap - used) break;
            used += w;
            ++found;
        }
        return found;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return -1;
    }
}

// 银河议会命令。what：0 vote（表决中的决议，vote 0 支持 / 1 反对 / 2 弃权）、1/2/3 support / oppose / abstain（提案队列表态）、
// 4 propose（key = 决议类型）
int gc_raw(int what, uint32_t resolution_id, int vote, const char* key, size_t klen, uint32_t player, bool dry, char* msg,
           size_t cap, const void** vt_out) {
    __try {
        alignas(16) uint8_t c[0x38];
        memset(c, 0, sizeof c);
        const void* vt = nullptr;
        if (what == 0) {
            vt = G.gc_vote_vtbl;
            fill_header(c, vt);
            *reinterpret_cast<uint32_t*>(c + 0x20) = resolution_id;
            *reinterpret_cast<uint32_t*>(c + 0x24) = player;
            *reinterpret_cast<int32_t*>(c + 0x28) = vote;
        } else if (what >= 1 && what <= 3) {
            vt = what == 1 ? G.gc_support_vtbl : what == 2 ? G.gc_oppose_vtbl : G.gc_abstain_vtbl;
            fill_header(c, vt);
            *reinterpret_cast<uint32_t*>(c + 0x20) = resolution_id;
            *reinterpret_cast<uint32_t*>(c + 0x24) = player;
        } else {
            uint8_t* t = db_find(G.resolution_db, key, klen);
            if (!t) { snprintf(msg, cap, "unknown resolution type %.*s", static_cast<int>(klen), key); return 0; }
            vt = G.gc_propose_vtbl;
            fill_header(c, vt);
            *reinterpret_cast<uint8_t**>(c + 0x20) = t;
            *reinterpret_cast<uint32_t*>(c + 0x28) = player;
            *reinterpret_cast<uint32_t*>(c + 0x2c) = 0xffffffffu;  // 无目标（AI 投递处同款）
        }
        *vt_out = vt;
        int rc = validate_post(c, dry);
        static const char* names[] = {"vote", "support proposal", "oppose proposal", "abstain on proposal", "propose"};
        if (!rc) snprintf(msg, cap, "game rejected %s: %s", names[what], why_or("(no reason text)"));
        else snprintf(msg, cap, "%s %s%s%s", dry ? "game accepts" : "posted", names[what], g_why[0] ? " | " : "", g_why);
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the galactic community command");
        return -1;
    }
}

// 定义对象（标准数据库项）的键：+0x20 std::string
// 数据库首项名字是否以 prefix 开头（SEH 保护；用于在相邻全局里认库）
bool db_first_name_starts_e(void** global, const char* prefix) {
    __try {
        auto* db = static_cast<uint8_t*>(*global);
        if (!db) return false;
        int n = *reinterpret_cast<int*>(db + 0x64);
        auto** arr = *reinterpret_cast<uint8_t***>(db + 0x58);
        if (!arr || n <= 0 || n > 20000 || !arr[0]) return false;
        uint8_t* t = arr[0];
        uint64_t size = *reinterpret_cast<uint64_t*>(t + 0x30), cap = *reinterpret_cast<uint64_t*>(t + 0x38);
        if (size > 200) return false;
        const char* s = cap >= 16 ? *reinterpret_cast<const char**>(t + 0x20) : reinterpret_cast<const char*>(t + 0x20);
        size_t pl = strlen(prefix);
        return size >= pl && memcmp(s, prefix, pl) == 0;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return false;
    }
}

bool def_key_is(const uint8_t* d, const char* prefix) {
    uint64_t size = *reinterpret_cast<const uint64_t*>(d + 0x30), cap = *reinterpret_cast<const uint64_t*>(d + 0x38);
    if (size > 200) return false;
    const char* s = cap >= 16 ? *reinterpret_cast<const char* const*>(d + 0x20) : reinterpret_cast<const char*>(d + 0x20);
    size_t n = strlen(prefix);
    return size >= n && memcmp(s, prefix, n) == 0;
}

// 物种公民身份：复制物种当前权利设置，只换"公民身份"那一格（按定义键前缀 citizenship_ 找格），校验 + 投递
int rights_raw(uint32_t species_id, const char* key, size_t klen, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        uint8_t* sp = table_lookup(G.species_tbl, species_id, 0x10);
        if (!sp) { snprintf(msg, cap, "no such species %u", species_id); return 0; }
        uint8_t* country = table_lookup(G.country_tbl, player, 0x20);
        if (!country) { snprintf(msg, cap, "player country not found"); return 0; }
        void* module = *reinterpret_cast<void**>(country + G.rights_module_off);
        if (!(module && reinterpret_cast<uint8_t(__fastcall*)(void*)>(vt(module)[0x88 / 8])(module))) module = *G.rights_default_module;
        uint8_t explicit_entry = 0;
        void* cur = G.rights_get(module, sp, &explicit_entry);
        if (!cur) { snprintf(msg, cap, "no current rights settings for species %u", species_id); return 0; }
        // 权利类别 = 键前缀；各类别的类型库是相邻的全局（【已验证 2204，peek.py dbscan】0x333e728 purge_ … 0x333e750 citizenship_ …
        // 0x333e760 living_standard_），在公民身份库前后 ±0x40 里按首项名字前缀找，运行时核对，不写死偏移
        static const char* kCats[] = {"citizenship_", "living_standard_", "military_service_", "slavery_", "purge_",
                                      "population_control_", "migration_control_", "colonization_control_"};
        const char* cat = nullptr;
        for (const char* p : kCats)
            if (klen > strlen(p) && memcmp(key, p, strlen(p)) == 0) { cat = p; break; }
        if (!cat) { snprintf(msg, cap, "unknown species right category for %.*s", static_cast<int>(klen), key); return 0; }
        void** db = nullptr;
        for (int d = -8; d <= 8 && !db; ++d) {
            void** g = G.citizenship_db + d;
            if (db_first_name_starts_e(g, cat)) db = g;
        }
        if (!db) { snprintf(msg, cap, "could not locate the %s type database", cat); return 0; }
        uint8_t* want = db_find(db, key, klen);
        if (!want) { snprintf(msg, cap, "unknown %stype %.*s", cat, static_cast<int>(klen), key); return 0; }
        alignas(16) uint8_t c[0xf8];
        memset(c, 0, sizeof c);
        fill_header(c, G.rights_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = player;
        *reinterpret_cast<uint32_t*>(c + 0x24) = species_id;
        G.rights_ctor(c + 0x28);
        G.rights_copy(c + 0x28, cur, 1, 0);
        int slot = -1;
        for (int off = 0x10; off <= 0x50; off += 8) {
            auto* d = *reinterpret_cast<uint8_t**>(c + 0x28 + off);
            if (d && def_key_is(d, cat)) { slot = off; break; }
        }
        if (slot < 0) { snprintf(msg, cap, "could not find the %s slot in the rights settings", cat); return 0; }
        auto** field = reinterpret_cast<uint8_t**>(c + 0x28 + slot);
        if (*field == want) {
            snprintf(msg, cap, "species %u already has %.*s (%s settings)", species_id, static_cast<int>(klen), key,
                     explicit_entry ? "own" : "default");
            return 0;
        }
        *field = want;
        int rc = validate_post(c, dry);
        if (!rc) snprintf(msg, cap, "game rejected the species rights change: %s", why_or("(no reason text)"));
        else snprintf(msg, cap, "%s species right %.*s for species %u (slot +0x%x, %s settings)%s%s", dry ? "game accepts" : "posted",
                      static_cast<int>(klen), key, species_id, slot, explicit_entry ? "own" : "default", g_why[0] ? " | " : "", g_why);
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the species rights command");
        return -1;
    }
}

// 发起谍报行动（界面 Launch 同款）
int espop_raw(const char* key, size_t klen, uint32_t network, uint32_t target, uint32_t player, bool dry, char* msg, size_t cap,
              bool auto_start = false) {
    __try {
        uint8_t* op = db_find(G.espop_db, key, klen);
        if (!op) { snprintf(msg, cap, "unknown operation %.*s", static_cast<int>(klen), key); return 0; }
        alignas(16) uint8_t c[0x78];
        memset(c, 0, sizeof c);
        fill_header(c, G.espop_vtbl);
        *reinterpret_cast<uint8_t**>(c + 0x20) = op;
        *reinterpret_cast<const void**>(c + 0x28) = G.espop_vec_vtbl;
        *reinterpret_cast<uint32_t*>(c + 0x40) = player;
        *reinterpret_cast<uint32_t*>(c + 0x44) = network;
        *reinterpret_cast<const void**>(c + 0x48) = G.espop_target_vtbl;
        *reinterpret_cast<uint64_t*>(c + 0x50) = 4;
        *reinterpret_cast<uint32_t*>(c + 0x58) = target;
        *reinterpret_cast<int32_t*>(c + 0x6c) = -1;
        c[0x74] = auto_start ? 1 : 0;  // 界面"autolaunch"勾：资产 / 条件齐了自动开始
        int rc = validate_post(c, dry);
        if (!rc) snprintf(msg, cap, "game rejected the operation: %s", why_or("(no reason text)"));
        else snprintf(msg, cap, "%s operation %.*s via spy network %u%s%s", dry ? "game accepts" : "launched",
                      static_cast<int>(klen), key, network, g_why[0] ? " | " : "", g_why);
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the espionage command");
        return -1;
    }
}

// 防守方设定战争目标（宣战对话框 Set War Goal）
int setwg_raw(uint32_t war_id, const char* key, size_t klen, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        uint8_t* wg = db_find(G.wg_db, key, klen);
        if (!wg) { snprintf(msg, cap, "unknown war goal %.*s", static_cast<int>(klen), key); return 0; }
        alignas(16) uint8_t c[0x48];
        memset(c, 0, sizeof c);
        fill_header(c, G.setwg_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = player;
        *reinterpret_cast<uint32_t*>(c + 0x24) = war_id;
        G.wg_ctor(c + 0x28, wg);  // 战争目标对象就地构造（同界面 +0x480 那个对象的布局）
        int rc = validate_post(c, dry);
        if (!rc) snprintf(msg, cap, "game rejected the war goal: %s", why_or("(no reason text)"));
        else snprintf(msg, cap, "%s war goal %.*s for war %u%s%s", dry ? "game accepts" : "set", static_cast<int>(klen), key, war_id,
                      g_why[0] ? " | " : "", g_why);
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the war goal command");
        return -1;
    }
}

// 局势换做法（界面点做法）
int sitapp_raw(uint32_t situation_id, const char* approach, uint32_t player, bool dry, char* msg, size_t cap) {
    (void)player;
    alignas(16) uint8_t c[0x58];
    memset(c, 0, sizeof c);
    fill_header(c, G.sitapp_vtbl);
    *reinterpret_cast<uint32_t*>(c + 0x20) = situation_id;
    game::pdx_string_make(c + 0x28, approach);
    int rc;
    __try {
        rc = validate_post(c, dry);
        if (!rc) snprintf(msg, cap, "game rejected the approach: %s", why_or("(no reason text)"));
        else snprintf(msg, cap, "%s approach %s for situation %u%s%s", dry ? "game accepts" : "set", approach, situation_id,
                      g_why[0] ? " | " : "", g_why);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the situation command");
        rc = -1;
    }
    game::pdx_string_free(c + 0x28);
    return rc;
}

// ---- 殖民地飞升 ----
struct AscRow {
    uint32_t colony = 0;
    int found = 0, tier = -1, next = -1, can = 0, n = 0;
    char why[600] = {};
    char names[8][32] = {};
    double cost[8] = {}, have[8] = {};
};

// 只读：层数、下一层花费（游戏自己的 sub_ef8550，只往栈上的包里写）、游戏校验（dry，不投递）。
int asc_row_raw(uint32_t colony_id, uint32_t player, AscRow* row) {
    row->colony = colony_id;
    __try {
        uint8_t* col = table_lookup(G.asc_colony_tbl, colony_id, 0x10);
        if (!col) return 0;
        row->found = 1;
        row->tier = *reinterpret_cast<int*>(col + G.asc_tier_off);
        auto* db = static_cast<uint8_t*>(*G.asc_res_db);
        int n = db ? *reinterpret_cast<int*>(db + 0x64) : 0;
        auto** arr = db ? *reinterpret_cast<uint8_t***>(db + 0x58) : nullptr;
        if (arr && n > 0 && n <= 64) {
            alignas(16) uint64_t buf[64] = {};
            alignas(16) uint8_t b[0x40] = {};
            *reinterpret_cast<void**>(b + 0x00) = b + 0x08;
            *reinterpret_cast<void**>(b + 0x08) = buf;
            *reinterpret_cast<int*>(b + 0x10) = n;
            *reinterpret_cast<int*>(b + 0x14) = n;
            *reinterpret_cast<void**>(b + 0x18) = b + 0x20;
            *reinterpret_cast<const void**>(b + 0x20) = G.asc_bag_vtbl;
            *reinterpret_cast<void**>(b + 0x28) = buf;
            *reinterpret_cast<int*>(b + 0x30) = n;
            row->next = G.asc_cost(col, b, nullptr);
            uint8_t* country = table_lookup(G.asc_country_tbl, player, 0x20);
            int holder_off = actions::stock_holder_offset();  // moves with game patches: read from the game's code
            auto* holder = country && holder_off > 0 ? *reinterpret_cast<uint8_t**>(country + holder_off) : nullptr;
            auto* stk = holder ? *reinterpret_cast<int64_t**>(holder + 0x30) : nullptr;
            for (int i = 0; i < n && row->n < 8; ++i) {
                if (!buf[i]) continue;
                uint8_t* r = arr[i];
                int k = row->n++;
                row->cost[k] = static_cast<int64_t>(buf[i]) / 100000.0;
                row->have[k] = stk ? stk[i] / 100000.0 : -1;
                if (!r) continue;
                uint64_t size = *reinterpret_cast<uint64_t*>(r + 0x30);
                uint64_t scap = *reinterpret_cast<uint64_t*>(r + 0x38);
                if (size == 0 || size >= 32 || size > scap) continue;
                const char* s = scap >= 16 ? *reinterpret_cast<const char**>(r + 0x20) : reinterpret_cast<const char*>(r + 0x20);
                memcpy(row->names[k], s, size);
                row->names[k][size] = 0;
            }
        }
        alignas(16) uint8_t c[0x28];
        memset(c, 0, sizeof c);
        fill_header(c, G.asc_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = colony_id;
        row->can = validate_post(c, true);
        snprintf(row->why, sizeof row->why, "%s", g_why);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(row->why, sizeof row->why, "exception 0x%08lX", GetExceptionCode());
        return -1;
    }
}

int asc_cap_raw(uint32_t player, int* slots) {
    __try {
        uint8_t* country = table_lookup(G.asc_country_tbl, player, 0x20);
        if (!country) return -1;
        int s = G.asc_slots(country);
        *slots = s;
        int cap = s - *G.asc_def[0] + 1;
        if (cap < *G.asc_def[1]) cap = *G.asc_def[1];
        if (s >= *G.asc_def[2]) cap += *G.asc_def[3];
        return cap;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return -1;
    }
}

int ascend_raw(uint32_t colony_id, bool dry, char* msg, size_t cap) {
    __try {
        if (!table_lookup(G.asc_colony_tbl, colony_id, 0x10)) { snprintf(msg, cap, "no such colony %u", colony_id); return 0; }
        alignas(16) uint8_t c[0x28];
        memset(c, 0, sizeof c);
        fill_header(c, G.asc_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = colony_id;
        int rc = validate_post(c, dry);
        if (!rc) snprintf(msg, cap, "game rejected colony ascension: %s", why_or("(no reason text) most likely cannot afford the unity cost"));
        else snprintf(msg, cap, "%s colony %u", dry ? "game accepts ascending" : "ascension posted for", colony_id);
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the ascension command");
        return -1;
    }
}

// 星球自动化：rc 1 通过 / 已投递，0 拒绝。state_out = 当前开关（-1 读不到）
int automation_raw(uint32_t colony_id, bool on, int scope, uint32_t player, bool dry, int* state_out, char* msg, size_t cap) {
    *state_out = -1;
    __try {
        uint8_t* col = table_lookup(G.pa_colony_tbl, colony_id, 0x10);
        if (!col) { snprintf(msg, cap, "no such colony %u", colony_id); return 0; }
        *state_out = col[G.pa_flag_off] ? 1 : 0;
        alignas(16) uint8_t c[0x30];
        memset(c, 0, sizeof c);
        fill_header(c, G.pa_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = colony_id;
        *reinterpret_cast<uint32_t*>(c + 0x24) = player;
        *reinterpret_cast<uint32_t*>(c + 0x28) = static_cast<uint32_t>(scope);
        c[0x2c] = on ? 1 : 0;
        int rc = validate_post(c, dry);
        if (!rc) snprintf(msg, cap, "game rejected the planet automation toggle: %s", why_or("not our colony?"));
        else snprintf(msg, cap, "%s planet automation %s for colony %u (scope %d; was %s)", dry ? "game accepts turning" : "turned",
                      on ? "ON" : "OFF", colony_id, scope, *state_out ? "on" : "off");
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the planet automation command");
        return -1;
    }
}

int automation_state_raw(uint32_t colony_id) {
    __try {
        uint8_t* col = table_lookup(G.pa_colony_tbl, colony_id, 0x10);
        return col ? (col[G.pa_flag_off] ? 1 : 0) : -1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return -1;
    }
}

int auto_research_bits_raw(uint32_t player) {
    __try {
        uint8_t* country = table_lookup(G.asc_country_tbl, player, 0x20);
        return country ? (country[G.ar_flag_off] & 7) : -1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return -1;
    }
}

int auto_research_raw(int area, bool on, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        int bits = auto_research_bits_raw(player);
        alignas(16) uint8_t c[0x28];
        memset(c, 0, sizeof c);
        fill_header(c, G.ar_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = player;
        c[0x24] = static_cast<uint8_t>(area);
        c[0x25] = on ? 1 : 0;
        int rc = validate_post(c, dry);
        static const char* names[] = {"physics", "society", "engineering"};
        if (!rc) snprintf(msg, cap, "game rejected the auto-research toggle: %s", why_or("(no reason text)"));
        else snprintf(msg, cap, "%s auto-research %s for %s (bits before: %d)", dry ? "game accepts turning" : "turned", on ? "ON" : "OFF",
                      names[area], bits);
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the auto-research command");
        return -1;
    }
}

// Agenda progress / cost / ready for our country (x100000 fixed point -> double). Returns 0 ok, -1 unavailable / exception.
int agenda_state(double* progress, double* cost, int* ready) {
    *progress = -1; *cost = -1; *ready = -1;
    if (!(G.agenda_ready && G.agenda_cost && G.gov_off && G.agenda_prog_off)) return -1;
    __try {
        uint8_t* me = static_cast<uint8_t*>(actions::player_object());
        if (!me) return -1;
        uint8_t* gov = *reinterpret_cast<uint8_t**>(me + G.gov_off);
        if (!gov) return -1;
        *ready = G.agenda_ready(gov) ? 1 : 0;
        *progress = static_cast<double>(*reinterpret_cast<int64_t*>(gov + G.agenda_prog_off)) / 100000.0;
        void* council = *reinterpret_cast<void**>(gov + 0x60);
        void* country = *reinterpret_cast<void**>(gov + 8);
        if (council && country) {
            int64_t tmp = 0;
            int64_t* c = G.agenda_cost(council, &tmp, country, 0);
            if (c) *cost = static_cast<double>(*c) / 100000.0;
        }
        return 0;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return -1;
    }
}

// 议程：what 0 = 选议程（key），1 = 启动当前议程
int agenda_raw(int what, const char* key, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        if (what == 1) {
            // The launch command itself is free and unchecked: only launch a FINISHED agenda (early launch costs unity).
            double prog = -1, cost = -1;
            int ready = -1;
            if (agenda_state(&prog, &cost, &ready) != 0 || ready < 0) {
                snprintf(msg, cap, "cannot read the agenda progress (signature missing) - launch refused");
                return 0;
            }
            if (ready == 0) {
                snprintf(msg, cap, "agenda not finished: progress %.1f / cost %.1f (early launch costs unity and is not supported)", prog, cost);
                return 0;
            }
            alignas(16) uint8_t c[0x28];
            memset(c, 0, sizeof c);
            fill_header(c, G.agenda_launch_vtbl);
            *reinterpret_cast<uint32_t*>(c + 0x20) = player;
            int rc = validate_post(c, dry);
            if (!rc) snprintf(msg, cap, "game rejected launching the agenda: %s", why_or("(no reason text)"));
            else snprintf(msg, cap, "%s (progress %.1f / cost %.1f)", dry ? "game accepts launching the current agenda" : "council agenda launched",
                          prog, cost);
            return rc;
        }
        alignas(16) uint8_t c[0x58];
        memset(c, 0, sizeof c);
        fill_header(c, G.agenda_set_vtbl);
        game::pdx_string_make(c + 0x20, key);
        *reinterpret_cast<uint32_t*>(c + 0x50) = player;
        int rc = validate_post(c, dry);
        game::pdx_string_free(c + 0x20);
        if (!rc) snprintf(msg, cap, "game rejected agenda %s: %s", key, why_or("(no reason text) unknown / not allowed / on cooldown"));
        else snprintf(msg, cap, "%s agenda %s", dry ? "game accepts selecting" : "selected", key);
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the agenda command");
        return -1;
    }
}

bool civic_db_ok() {
    __try {
        auto* db = G.civic_db ? static_cast<uint8_t*>(*G.civic_db) : nullptr;
        if (!db) return false;
        auto** arr = *reinterpret_cast<uint8_t***>(db + 0x58);
        return arr && arr[0] && name_is(arr[0], "civic_corvee_system", 19);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return false;
    }
}

// 当前公民性键（逗号分隔）
int current_civics_raw(uint32_t player, char* out, size_t cap) {
    out[0] = 0;
    __try {
        uint8_t* country = table_lookup(G.asc_country_tbl, player, 0x20);
        if (!country) return 0;
        auto* gov = *reinterpret_cast<uint8_t**>(country + sig::kCountryGovOff);
        if (!gov) return 0;
        auto* vec = gov + sig::kGovCivicsOff;
        auto** data = *reinterpret_cast<uint8_t***>(vec + 8);
        int n = *reinterpret_cast<int*>(vec + 0x14);
        size_t used = 0;
        for (int i = 0; i < n && i < 16; ++i) {
            uint8_t* t = data[i];
            uint64_t size = *reinterpret_cast<uint64_t*>(t + 0x30);
            uint64_t scap = *reinterpret_cast<uint64_t*>(t + 0x38);
            if (size == 0 || size > 100) continue;
            const char* nm = scap >= 16 ? *reinterpret_cast<const char**>(t + 0x20) : reinterpret_cast<const char*>(t + 0x20);
            int w = snprintf(out + used, cap - used, "%s%.*s", used ? "," : "", static_cast<int>(size), nm);
            if (w < 0 || static_cast<size_t>(w) >= cap - used) break;
            used += w;
        }
        return n;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return -1;
    }
}

// 改革：把公民性整套换成 keys（权力类型不变）
int reform_raw(const char* const* keys, const size_t* klens, int n, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        uint8_t* country = table_lookup(G.asc_country_tbl, player, 0x20);
        if (!country) { snprintf(msg, cap, "no player country"); return 0; }
        auto* gov = *reinterpret_cast<uint8_t**>(country + sig::kCountryGovOff);
        if (!gov) { snprintf(msg, cap, "no government object"); return 0; }
        void* auth = *reinterpret_cast<void**>(gov + sig::kGovAuthorityOff);
        void* ptrs[16] = {};
        for (int i = 0; i < n; ++i) {
            ptrs[i] = db_find(G.civic_db, keys[i], klens[i]);
            if (!ptrs[i]) { snprintf(msg, cap, "unknown civic %.*s", static_cast<int>(klens[i]), keys[i]); return 0; }
        }
        alignas(16) uint8_t c[0x48];
        memset(c, 0, sizeof c);
        fill_header(c, G.reform_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = player;
        *reinterpret_cast<void**>(c + 0x28) = auth;
        *reinterpret_cast<const void**>(c + 0x30) = G.civic_vec_vtbl;
        G.vec_assign(c + 0x30, 0, ptrs, n);
        int rc = validate_post(c, dry);
        // 析构（槽 0，标志 0 = 只释放向量数据，不释放对象本身）
        reinterpret_cast<void(__fastcall*)(void*, uint32_t)>(vt(c)[0])(c, 0);
        if (!rc) snprintf(msg, cap, "game rejected the government reform: %s", why_or("(no reason text)"));
        else snprintf(msg, cap, dry ? "game accepts this government reform" : "government reformed");
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the reform command");
        return -1;
    }
}

// 在资源库前后 ±32 个指针里按首项名字前缀找相邻的数据库（运行时核对，不写死偏移）
void** db_near_resource(const char* prefix) {
    if (!G.asc_res_db) return nullptr;
    for (int d = -32; d <= 32; ++d)
        if (db_first_name_starts_e(G.asc_res_db + d, prefix)) return G.asc_res_db + d;
    return nullptr;
}

int pa_setting_raw(uint32_t colony_id, const char* key, size_t klen, bool on, int scope, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        if (!table_lookup(G.pa_colony_tbl, colony_id, 0x10)) { snprintf(msg, cap, "no such colony %u", colony_id); return 0; }
        void** db = db_near_resource("planet_automation_");
        if (!db) { snprintf(msg, cap, "planet automation category database not found"); return 0; }
        uint8_t* catp = db_find(db, key, klen);
        if (!catp) { snprintf(msg, cap, "unknown planet automation setting %.*s", static_cast<int>(klen), key); return 0; }
        alignas(16) uint8_t c[0x38];
        memset(c, 0, sizeof c);
        fill_header(c, G.pa_set_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = colony_id;
        *reinterpret_cast<uint32_t*>(c + 0x24) = player;
        *reinterpret_cast<void**>(c + 0x28) = catp;
        c[0x30] = on ? 1 : 0;
        c[0x31] = scope == 1 ? 1 : 0;
        c[0x32] = scope == 2 ? 1 : 0;
        int rc = validate_post(c, dry);
        if (!rc) snprintf(msg, cap, "game rejected the automation setting: %s", why_or("(no reason text)"));
        else snprintf(msg, cap, "%s %.*s %s (colony %u, scope %d)", dry ? "game accepts turning" : "turned", static_cast<int>(klen), key,
                      on ? "ON" : "OFF", colony_id, scope);
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the automation setting command");
        return -1;
    }
}

int auto_resource_raw(const char* key, size_t klen, bool allow, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        uint8_t* res = db_find(G.asc_res_db, key, klen);
        if (!res) { snprintf(msg, cap, "unknown resource %.*s", static_cast<int>(klen), key); return 0; }
        if (!res[0x280]) { snprintf(msg, cap, "resource %.*s cannot be used by planet automation", static_cast<int>(klen), key); return 0; }
        alignas(16) uint8_t c[0x30];
        memset(c, 0, sizeof c);
        fill_header(c, allow ? G.ar_allow_vtbl : G.ar_deny_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = player;
        *reinterpret_cast<void**>(c + 0x28) = res;
        int rc = validate_post(c, dry);
        if (!rc) snprintf(msg, cap, "game rejected the automation resource change: %s", why_or("(no reason text)"));
        else snprintf(msg, cap, "%s planet automation %s %.*s", dry ? "game accepts:" : "done:", allow ? "may spend" : "may NOT spend",
                      static_cast<int>(klen), key);
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the automation resource command");
        return -1;
    }
}

// 每月市场交易：what 0 新建 / 1 修改 / 2 删除
int monthly_trade_raw(int what, const char* key, size_t klen, int type, int amount, int price, int item_id, uint32_t player, bool dry,
                      char* msg, size_t cap) {
    __try {
        uint8_t* res = db_find(G.asc_res_db, key, klen);
        if (!res) { snprintf(msg, cap, "unknown resource %.*s", static_cast<int>(klen), key); return 0; }
        const void* vt = what == 0 ? G.mt_new_vtbl : what == 1 ? G.mt_edit_vtbl : G.mt_remove_vtbl;
        alignas(16) uint8_t c[0x50];
        memset(c, 0, sizeof c);
        fill_header(c, vt);
        *reinterpret_cast<const void**>(c + 0x20) = G.mt_rec_vtbl;
        *reinterpret_cast<const void**>(c + 0x28) = G.mt_resref_vtbl;
        *reinterpret_cast<void**>(c + 0x30) = res;
        *reinterpret_cast<int32_t*>(c + 0x38) = type;
        *reinterpret_cast<uint32_t*>(c + 0x3c) = player;
        *reinterpret_cast<int32_t*>(c + 0x40) = amount;
        *reinterpret_cast<int32_t*>(c + 0x44) = price;
        *reinterpret_cast<int32_t*>(c + 0x48) = what == 0 ? -1 : item_id;
        int rc = validate_post(c, dry);
        static const char* names[] = {"add", "update", "remove"};
        if (!rc) snprintf(msg, cap, "game rejected the monthly trade %s: %s", names[what], why_or("(no reason text)"));
        else snprintf(msg, cap, "%s monthly trade %s: %s %d %.*s/month (price limit %d, item %d)", dry ? "game accepts" : "posted", names[what],
                      type == 1 ? "sell" : "buy", amount, static_cast<int>(klen), key, price, what == 0 ? -1 : item_id);
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the monthly trade command");
        return -1;
    }
}

int platform_upgrade_raw(uint32_t starbase_id, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        alignas(16) uint8_t c[0x28];
        memset(c, 0, sizeof c);
        fill_header(c, G.pua_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = player;
        *reinterpret_cast<uint32_t*>(c + 0x24) = starbase_id;
        int rc = validate_post(c, dry);
        if (!rc) snprintf(msg, cap, "game rejected upgrading the platforms: %s", why_or("(no reason text)"));
        else snprintf(msg, cap, "%s all defense platforms at starbase %u", dry ? "game accepts upgrading" : "upgrading", starbase_id);
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the platform upgrade command");
        return -1;
    }
}

int resettle_raw(uint32_t pop_group, uint32_t target_colony, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        alignas(16) uint8_t c[0x30];
        memset(c, 0, sizeof c);
        fill_header(c, G.resettle_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = pop_group;
        *reinterpret_cast<uint32_t*>(c + 0x24) = target_colony;
        *reinterpret_cast<uint32_t*>(c + 0x28) = player;
        int rc = validate_post(c, dry);
        if (!rc) snprintf(msg, cap, "game rejected the resettlement: %s", why_or("(no reason text)"));
        else snprintf(msg, cap, "%s resettling pop group %u to colony %u%s%s", dry ? "game accepts" : "posted", pop_group, target_colony,
                      g_why[0] ? " | " : "", g_why);
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the resettle command");
        return -1;
    }
}

// 补员：照界面依次投 A（0x2599b98）、B（0x2599c70）；A 不过就整个拒
int reinforce_raw(uint32_t template_id, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        alignas(16) uint8_t a[0x28], b[0x28];
        memset(a, 0, sizeof a);
        memset(b, 0, sizeof b);
        fill_header(a, G.reinforce_a_vtbl);
        fill_header(b, G.reinforce_b_vtbl);
        *reinterpret_cast<uint32_t*>(a + 0x20) = player;
        *reinterpret_cast<uint32_t*>(a + 0x24) = template_id;
        *reinterpret_cast<uint32_t*>(b + 0x20) = player;
        *reinterpret_cast<uint32_t*>(b + 0x24) = template_id;
        int ra = validate_post(a, dry);
        if (!ra) { snprintf(msg, cap, "game rejected reinforcing template %u: %s", template_id, why_or("(no reason text) nothing to reinforce?")); return 0; }
        char why_a[600];
        snprintf(why_a, sizeof why_a, "%s", g_why);
        int rb = validate_post(b, dry);
        snprintf(msg, cap, "%s template %u (step A ok%s%s; step B %s%s%s)", dry ? "game accepts reinforcing" : "reinforcing", template_id,
                 why_a[0] ? ": " : "", why_a, rb ? "ok" : "rejected", (!rb && g_why[0]) ? ": " : "", rb ? "" : g_why);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the reinforce commands");
        return -1;
    }
}

int job_limit_raw(uint32_t job_id, int64_t limit_fixed, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        alignas(16) uint8_t c[0x30];
        memset(c, 0, sizeof c);
        fill_header(c, G.job_limit_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = player;
        *reinterpret_cast<uint32_t*>(c + 0x24) = job_id;
        *reinterpret_cast<int64_t*>(c + 0x28) = limit_fixed;
        int rc = validate_post(c, dry);
        if (!rc) snprintf(msg, cap, "game rejected the job limit: %s", why_or("not our colony / no such job / same as the current limit"));
        else snprintf(msg, cap, "%s job %u limit = %.2f", dry ? "game accepts" : "set", job_id, limit_fixed / 100000.0);
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the job limit command");
        return -1;
    }
}

int sb_downgrade_raw(uint32_t starbase_id, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        alignas(16) uint8_t c[0x28];
        memset(c, 0, sizeof c);
        fill_header(c, G.sb_downgrade_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = starbase_id;
        *reinterpret_cast<uint32_t*>(c + 0x24) = player;
        int rc = validate_post(c, dry);
        if (!rc) snprintf(msg, cap, "game rejected the starbase downgrade: %s", why_or("no such starbase / not ours"));
        else snprintf(msg, cap, "%s downgrade of starbase %u", dry ? "game accepts" : "posted", starbase_id);
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the starbase downgrade command");
        return -1;
    }
}

// Building disabled flag (+0x1a8 bit 1) read from the building table; -1 = unknown (no table / no such building).
int building_disabled(uint32_t building_id) {
    if (!G.bld_tbl) return -1;
    __try {
        uint8_t* tbl = static_cast<uint8_t*>(*G.bld_tbl);
        if (!tbl) return -1;
        uint32_t idx = building_id & 0xffffff;
        if (idx >= *reinterpret_cast<uint32_t*>(tbl + 0x20)) return -1;
        uint8_t* data = *reinterpret_cast<uint8_t**>(tbl + 0x18);
        uint8_t* b = *reinterpret_cast<uint8_t**>(data + idx * 16 + 8);
        if (!b || *reinterpret_cast<uint32_t*>(b + 8) != building_id) return -1;
        return (*reinterpret_cast<uint32_t*>(b + 0x1a8) & 2) ? 1 : 0;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return -1;
    }
}

// Raw building flags (+0x1a8) from the building table; -1 = unknown.
int64_t building_flags(uint32_t building_id) {
    if (!G.bld_tbl) return -1;
    __try {
        uint8_t* tbl = static_cast<uint8_t*>(*G.bld_tbl);
        if (!tbl) return -1;
        uint32_t idx = building_id & 0xffffff;
        if (idx >= *reinterpret_cast<uint32_t*>(tbl + 0x20)) return -1;
        uint8_t* data = *reinterpret_cast<uint8_t**>(tbl + 0x18);
        uint8_t* b = *reinterpret_cast<uint8_t**>(data + idx * 16 + 8);
        if (!b || *reinterpret_cast<uint32_t*>(b + 8) != building_id) return -1;
        return *reinterpret_cast<uint32_t*>(b + 0x1a8);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return -1;
    }
}

int bld_downgrade_raw(uint32_t colony_id, uint32_t building_id, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        alignas(16) uint8_t c[0x30];
        memset(c, 0, sizeof c);
        fill_header(c, G.bld_downgrade_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = colony_id;
        *reinterpret_cast<uint32_t*>(c + 0x24) = building_id;
        *reinterpret_cast<uint32_t*>(c + 0x28) = player;
        int rc = validate_post(c, dry);
        if (!rc) snprintf(msg, cap, "game rejected the building downgrade: %s", why_or("no such colony / building, or the building is not on that colony"));
        else snprintf(msg, cap, "%s downgrade of building %u on colony %u", dry ? "game accepts" : "posted", building_id, colony_id);
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the building downgrade command");
        return -1;
    }
}

int bld_toggle_raw(uint32_t colony_id, uint32_t building_id, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        alignas(16) uint8_t c[0x30];
        memset(c, 0, sizeof c);
        fill_header(c, G.bld_toggle_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = player;
        *reinterpret_cast<uint32_t*>(c + 0x24) = colony_id;
        *reinterpret_cast<uint32_t*>(c + 0x28) = building_id;
        int rc = validate_post(c, dry);
        if (!rc) snprintf(msg, cap, "game rejected the building toggle: %s", why_or("not our colony / no such building / cannot be disabled"));
        else snprintf(msg, cap, "%s toggle of building %u on colony %u", dry ? "game accepts" : "posted", building_id, colony_id);
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the building toggle command");
        return -1;
    }
}

int fav_job_raw(uint32_t colony_id, uint32_t job_id, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        uint8_t* tbl = static_cast<uint8_t*>(*G.job_tbl);
        if (!tbl) { snprintf(msg, cap, "no job table"); return 0; }
        uint32_t idx = job_id & 0xffffff;
        if (idx >= *reinterpret_cast<uint32_t*>(tbl + 0x20)) { snprintf(msg, cap, "no such job %u", job_id); return 0; }
        uint8_t* data = *reinterpret_cast<uint8_t**>(tbl + 0x18);
        uint8_t* job = *reinterpret_cast<uint8_t**>(data + idx * 16 + 8);
        if (!job || *reinterpret_cast<uint32_t*>(job + 0x10) != job_id) { snprintf(msg, cap, "no such job %u", job_id); return 0; }
        if (*reinterpret_cast<uint32_t*>(job + 0x218) != colony_id) { snprintf(msg, cap, "job %u is not on colony %u", job_id, colony_id); return 0; }
        void* jtype = *reinterpret_cast<void**>(job + 0x18);
        alignas(16) uint8_t c[0x30];
        memset(c, 0, sizeof c);
        fill_header(c, G.fav_job_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = player;
        *reinterpret_cast<uint32_t*>(c + 0x24) = colony_id;
        *reinterpret_cast<void**>(c + 0x28) = jtype;
        int rc = validate_post(c, dry);
        if (!rc) snprintf(msg, cap, "game rejected the favorite toggle: %s", why_or("this job type cannot be favorited / not our colony"));
        else snprintf(msg, cap, "%s favorite toggle for job %u on colony %u", dry ? "game accepts" : "posted", job_id, colony_id);
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the favorite job command");
        return -1;
    }
}

int terraform_raw(uint32_t planet_id, uint32_t link_id, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        alignas(16) uint8_t c[0x30];
        memset(c, 0, sizeof c);
        fill_header(c, G.terraform_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = planet_id;
        *reinterpret_cast<uint32_t*>(c + 0x24) = link_id;
        *reinterpret_cast<uint32_t*>(c + 0x28) = player;
        int rc = validate_post(c, dry);
        if (!rc) snprintf(msg, cap, "game rejected the terraforming: %s", why_or("(no reason text)"));
        else snprintf(msg, cap, "%s terraforming planet %u via link %u%s%s", dry ? "game accepts" : "posted", planet_id, link_id,
                      g_why[0] ? " | " : "", g_why);
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the terraform command");
        return -1;
    }
}

int election_raw(uint32_t leader_id, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        alignas(16) uint8_t c[0x28];
        memset(c, 0, sizeof c);
        fill_header(c, G.election_vtbl);
        *reinterpret_cast<uint32_t*>(c + 0x20) = player;
        *reinterpret_cast<uint32_t*>(c + 0x24) = leader_id;
        int rc = validate_post(c, dry);
        if (!rc) snprintf(msg, cap, "game rejected supporting leader %u: %s", leader_id, why_or("(no reason text)"));
        else snprintf(msg, cap, "%s supporting leader %u in the election%s%s", dry ? "game accepts" : "posted", leader_id,
                      g_why[0] ? " | " : "", g_why);
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the election command");
        return -1;
    }
}

bool posted(uint64_t before, const void* vtbl) {
    return commands::enqueue_count() != before && commands::last_enqueued_vtbl() == vtbl;
}

}  // namespace

bool init(void* alloc, void* post) {
    G.alloc = reinterpret_cast<void*(__fastcall*)(size_t)>(alloc);
    using namespace sig;
    G.post = reinterpret_cast<PostFn>(post);
    int hits = 0;
    if (uint8_t* p = find_first("PerkCmd", kPerkCmd, &hits); p && hits == 1) G.perk_vtbl = scan::rel32(p + kPcVtbl);
    if (uint8_t* p = find_first("EmbarkCmd", kEmbarkCmd, &hits); p && hits == 1) {
        G.embark_vtbl = scan::rel32(p + kEmbarkCmdVtbl);
        G.u32vec_vtbl = scan::rel32(p + kEmbarkVecVtbl);
        G.vec_push = reinterpret_cast<void(__fastcall*)(void*, const uint32_t*)>(scan::rel32(p + kEmbarkPush));
    }
    if (uint8_t* p = find_first("SaveGameCall", kSaveGameCall, &hits); p && hits == 1) {
        G.save_mgr_off = *reinterpret_cast<int32_t*>(p + kSaveMgrOff);
        G.save_fn = reinterpret_cast<decltype(G.save_fn)>(scan::rel32(p + kSaveFn));
    }
    if (uint8_t* p = find_first("InGameIdler", kInGameIdler, &hits); p && hits == 1)
        G.ingame_idler = reinterpret_cast<void**>(scan::rel32(p + kInGameIdlerGlobal));
    if (uint8_t* p = find_first("GamePausedFlag", kGamePausedFlag, &hits); p && hits == 1) {
        G.paused_off = scan::disp32(p + kGpFlagOff);
        if (G.paused_off <= 0 || G.paused_off > 0x4000) G.paused_off = -1;  // not a plausible field of the idler
    }
    if (uint8_t* p = find_first("ExitToMenu", kExitToMenu, &hits); p && hits == 1)
        G.exit_to_menu = reinterpret_cast<void(__fastcall*)(void*)>(scan::rel32(p + kExitToMenuFn));
    if (uint8_t* p = find_first("FrontEndLaunch", kFrontEndLaunch, &hits); p && hits == 1) {
        G.launch_flag_off = *reinterpret_cast<int32_t*>(p + kFrontEndLaunchFlag);
        G.cur_idler = reinterpret_cast<void**>(scan::rel32(p + kCurIdlerGlobal));
        G.frontend_update_site = p;
    }
    if (uint8_t* p = find_first("DisbandFleetCmd", kDisbandFleetCmd, &hits); p && hits == 1) G.disband_fleet_vtbl = scan::rel32(p + kDisbandFleetVtbl);
    if (uint8_t* p = find_first("DisbandShipCmd", kDisbandShipCmd, &hits); p && hits == 1) G.disband_ship_vtbl = scan::rel32(p + kDisbandShipVtbl);
    // 多处命中，都是 call sub_21da1ac（释放）；取第一处
    if (uint8_t* p = find_first("GameFreeCall", kGameFreeCall, &hits); p && hits >= 1)
        G.game_free = reinterpret_cast<void(__fastcall*)(void*)>(scan::rel32(p + kGameFreeFn));
    if (uint8_t* p = find_first("AiAcceptance", kAiAcceptance, &hits); p && hits == 1)
        G.ai_acceptance = reinterpret_cast<int(__fastcall*)(void*, uint32_t, void*)>(scan::rel32(p + kAiAcceptanceFn));
    if (uint8_t* p = find_first("DecisionCmd", kDecisionCmd, &hits); p && hits == 1) G.decision_vtbl = scan::rel32(p + kDecisionVtbl);
    if (uint8_t* p = find_first("DecisionDb", kDecisionDb, &hits); p && hits == 1)
        G.decision_db = reinterpret_cast<void**>(scan::rel32(p + kDecisionDbGlobal));
    if (uint8_t* p = find_first("WarGoalCtor", kWarGoalCtor, &hits); p && hits == 1)
        G.wg_ctor = reinterpret_cast<void(__fastcall*)(void*, void*)>(scan::rel32(p + kWgCtorFn));
    if (uint8_t* p = find_first("WarGoalAssign", kWarGoalAssign, &hits); p && hits == 1)
        G.wg_assign = reinterpret_cast<void(__fastcall*)(void*, void*)>(scan::rel32(p + kWgAssignFn));
    if (uint8_t* p = find_first("WarGoalDb", kWarGoalDb, &hits); p && hits == 1) G.wg_db = reinterpret_cast<void**>(scan::rel32(p + kWgDbGlobal));
    if (uint8_t* p = find_first("ClaimCmd", kClaimCmd, &hits); p && hits == 1) G.claim_vtbl = scan::rel32(p + kClaimVtbl);
    if (uint8_t* p = find_first("PolicyCmd", kPolicyCmd, &hits); p && hits == 1) G.policy_vtbl = scan::rel32(p + kPolicyCmdVtbl);
    if (uint8_t* p = find_first("PolicyDb", kPolicyDb, &hits); p && hits == 1)
        G.policy_db = reinterpret_cast<void**>(scan::rel32(p + kPolicyDbGlobal));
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
    if (uint8_t* p = find_first("LeaderRecruit", kLeaderRecruit, &hits); p && hits == 1) {
        G.leader_tbl = reinterpret_cast<void**>(scan::rel32(p + kLrTable));
        G.can_recruit = reinterpret_cast<CanRecruitFn>(scan::rel32(p + kLrCanRecruit));
        G.recruit_vtbl = scan::rel32(p + kLrVtbl);
    }
    if (uint8_t* p = find_first("LeaderAssign", kLeaderAssign, &hits); p && hits == 1) G.assign_vtbl = scan::rel32(p + kLaVtbl);
    if (uint8_t* p = find_first("LeaderDismiss", kLeaderDismiss, &hits); p && hits == 1) G.dismiss_vtbl = scan::rel32(p + kLdVtbl);
    if (uint8_t* p = find_first("GcProposalCmds", kGcProposalCmds, &hits); p && hits == 1) {
        G.gc_support_vtbl = scan::rel32(p + kGcSupportVtbl);
        G.gc_oppose_vtbl = scan::rel32(p + kGcOpposeVtbl);
        G.gc_abstain_vtbl = scan::rel32(p + kGcAbstainVtbl);
    }
    if (uint8_t* p = find_first("GcVote", kGcVote, &hits); p && hits == 1) G.gc_vote_vtbl = scan::rel32(p + kGcVoteVtbl);
    if (uint8_t* p = find_first("GcPropose", kGcPropose, &hits); p && hits == 1) G.gc_propose_vtbl = scan::rel32(p + kGcProposeVtbl);
    if (uint8_t* p = find_first("ResolutionDb", kResolutionDb, &hits); p && hits == 1)
        G.resolution_db = reinterpret_cast<void**>(scan::rel32(p + kRdGlobal));
    if (uint8_t* p = find_first("FedLawDb", kFedLawDb, &hits); p && hits == 1)
        G.fed_law_db = reinterpret_cast<void**>(scan::rel32(p + kFlGlobal));
    {
        uint8_t* fn = find_first("PresetDefault", kPresetDefault, &hits);
        if (hits != 1) fn = nullptr;
        uint8_t* use = find_first("PresetDefaultUse", kPresetDefaultUse, &hits);
        if (hits != 1) use = nullptr;
        uint8_t* asg = find_first("AgreementTermsAssign", kAgreementTermsAssign, &hits);
        if (hits != 1) asg = nullptr;
        // the subjugation screen's own call must land on the function found on its own
        bool same = fn && use && scan::rel32(use + kPuCall) == fn;
        if (same && asg) {
            G.preset_default = reinterpret_cast<uint8_t*(__fastcall*)(void*, uint32_t, uint32_t)>(fn);
            G.preset_potential = reinterpret_cast<bool(__fastcall*)(void*, uint32_t, uint32_t)>(scan::rel32(fn + kPdPotential));
            G.agreement_preset_db = reinterpret_cast<void**>(scan::rel32(use + kPuDb));
            G.terms_assign = reinterpret_cast<void(__fastcall*)(void*, const void*)>(asg);
        }
        bridge::log::write("subject agreement presets: %s", same && asg ? "ok" : "REJECTED (missing, or the two sites disagree)");
    }
    if (uint8_t* p = find_first("SpeciesRightsUi", kSpeciesRightsUi, &hits); p && hits == 1) {
        G.rights_default_module = reinterpret_cast<void**>(scan::rel32(p + kSrDefaultModule));
        // kSrGetSettings (sub_8d8ea0) only gives the category default; the per-species lookup is the third call (kSrGetSpecies)
        G.rights_get = reinterpret_cast<void*(__fastcall*)(void*, void*, uint8_t*)>(scan::rel32(p + kSrGetSpecies));
        G.rights_vtbl = scan::rel32(p + kSrVtbl);
        G.rights_ctor = reinterpret_cast<void(__fastcall*)(void*)>(scan::rel32(p + kSrCtor));
        G.rights_copy = reinterpret_cast<void(__fastcall*)(void*, const void*, uint8_t, uint8_t)>(scan::rel32(p + kSrCopy));
    }
    if (uint8_t* p = find_first("SpeciesTbl", kSpeciesTbl, &hits); p && hits == 1) {
        // the game reads the module pointer twice (test, then use): both displacements must agree
        int off = scan::disp32(p + kStRightsModuleOff), off2 = scan::disp32(p + kStRightsModuleOff2);
        if (off > 0 && off < 0x10000 && off == off2) {
            G.rights_module_off = off;
            G.species_tbl = reinterpret_cast<void**>(scan::rel32(p + kStTbl));
        }
        bridge::log::write("species rights module offset: +0x%x / +0x%x %s", off, off2, G.species_tbl ? "ok" : "REJECTED (sites disagree)");
    }
    if (uint8_t* p = find_first("CitizenshipDb", kCitizenshipDb, &hits); p && hits == 1)
        G.citizenship_db = reinterpret_cast<void**>(scan::rel32(p + kCdGlobal));
    if (uint8_t* p = find_first("EspOpCtor", kEspOpCtor, &hits); p && hits == 1) {
        G.espop_vtbl = scan::rel32(p + kEoCmdVtbl);
        G.espop_vec_vtbl = scan::rel32(p + kEoVecVtbl);
        G.espop_target_vtbl = scan::rel32(p + kEoTargetVtbl);
    }
    if (uint8_t* p = find_first("SetWarGoalUi", kSetWarGoalUi, &hits); p && hits == 1) G.setwg_vtbl = scan::rel32(p + kSwgVtbl);
    if (uint8_t* p = find_first("SituationApproach", kSituationApproach, &hits); p && hits == 1) G.sitapp_vtbl = scan::rel32(p + kSaVtbl);
    if (uint8_t* p = find_first("EspOpDb", kEspOpDb, &hits); p && hits == 1)
        G.espop_db = reinterpret_cast<void**>(scan::rel32(p + kEodGlobal));
    if (uint8_t* p = find_first("DiploAnswer", kDiploAnswer, &hits); p && hits >= 1) G.answer_vtbl = scan::rel32(p + kDaVtbl);
    if (uint8_t* p = find_first("DiploPending", kDiploPending, &hits); p && hits == 1) {
        auto* f = static_cast<uint8_t*>(scan::rel32(p + kDpFn));
        // sub_7cc750 开头：+5 "44 8B 91 disp"（表 A 条数）、+0x1a "48 8B 89 disp"（表 A 数组）、+0x3e "8B 93 disp"（表 B 条数）、
        // +0x4a "4C 8B 83 disp"（表 B 数组）。字节不符就不启用。
        if (f[5] == 0x44 && f[6] == 0x8B && f[7] == 0x91 && f[0x1a] == 0x48 && f[0x1b] == 0x8B && f[0x1c] == 0x89 && f[0x3e] == 0x8B &&
            f[0x3f] == 0x93 && f[0x4a] == 0x4C && f[0x4b] == 0x8B && f[0x4c] == 0x83) {
            G.dl_cnt_a = *reinterpret_cast<int*>(f + 8);
            G.dl_arr_a = *reinterpret_cast<int*>(f + 0x1d);
            G.dl_cnt_b = *reinterpret_cast<int*>(f + 0x40);
            G.dl_arr_b = *reinterpret_cast<int*>(f + 0x4d);
        }
        bridge::log::write("diplomacy pending lists: A +0x%x/+0x%x, B +0x%x/+0x%x", G.dl_arr_a, G.dl_cnt_a, G.dl_arr_b, G.dl_cnt_b);
    }
    if (uint8_t* p = find_first("DiploPropose", kDiploPropose, &hits); p && hits == 1) {
        G.action_factory = reinterpret_cast<void*(__fastcall*)(int)>(scan::rel32(p + kDprFactory));
        G.country_tbl = reinterpret_cast<void**>(scan::rel32(p + kDprCountryTbl));
    }
    if (uint8_t* p = find_first("DiploCmd", kDiploCmd, &hits); p && hits == 1) G.diplo_cmd_vtbl = scan::rel32(p + kDcVtbl);
    if (uint8_t* p = find_first("PeaceBuilder", kPeaceBuilder, &hits); p && hits == 1) {
        auto* f = static_cast<uint8_t*>(scan::rel32(p + kPbFn));
        // sub_1119470 +0x38: "8B 93 disp32" = mov edx,[rbx+视图里的战争 ID 偏移]
        if (f[0x38] == 0x8B && f[0x39] == 0x93) {
            G.peace_builder = reinterpret_cast<void*(__fastcall*)(void*, void*, uint32_t)>(f);
            G.peace_view_war_off = *reinterpret_cast<int*>(f + 0x3a);
        }
        bridge::log::write("peace builder: %s (view war offset 0x%x)", G.peace_builder ? "ok" : "bytes differ", G.peace_view_war_off);
    }
    if (uint8_t* p = find_first("AtWarEval", kAtWarEval, &hits); p && hits == 1) G.war_count_off = *reinterpret_cast<int*>(p + kAwCount);
    if (uint8_t* p = find_first("NavalCapMax", kNavalCapMax, &hits); p && hits == 1)
        G.naval_cap_max = reinterpret_cast<int64_t*(__fastcall*)(void*, int64_t*, void*)>(scan::rel32(p + kNcmFn));
    if (uint8_t* p = find_first("AscensionUi", kAscensionUi, &hits); p && hits == 1) {
        G.asc_vtbl = scan::rel32(p + kAuVtbl);
        G.asc_colony_tbl = reinterpret_cast<void**>(scan::rel32(p + kAuColonyTbl));
        G.asc_tier_off = *reinterpret_cast<int32_t*>(p + kAuTierOff);
    }
    if (uint8_t* p = find_first("AscensionCap", kAscensionCap, &hits); p && hits == 1) {
        G.asc_res_db = reinterpret_cast<void**>(scan::rel32(p + kAcResourceDb));
        G.asc_bag_vtbl = scan::rel32(p + kAcBagVtbl);
        G.asc_cost = reinterpret_cast<decltype(G.asc_cost)>(scan::rel32(p + kAcCostFn));
        G.asc_country_tbl = reinterpret_cast<void**>(scan::rel32(p + kAcCountryTbl));
        G.asc_slots = reinterpret_cast<decltype(G.asc_slots)>(scan::rel32(p + kAcSlotsFn));
        G.asc_def[0] = reinterpret_cast<const int*>(scan::rel32(p + kAcStart));
        G.asc_def[1] = reinterpret_cast<const int*>(scan::rel32(p + kAcMin));
        G.asc_def[2] = reinterpret_cast<const int*>(scan::rel32(p + kAcMaxSlots));
        G.asc_def[3] = reinterpret_cast<const int*>(scan::rel32(p + kAcBonus));
    }
    if (uint8_t* p = find_first("PlanetAutomation", kPlanetAutomation, &hits); p && hits == 1) {
        G.pa_colony_tbl = reinterpret_cast<void**>(scan::rel32(p + kPaColonyTbl));
        G.pa_flag_off = *reinterpret_cast<int32_t*>(p + kPaFlagOff);
        G.pa_vtbl = scan::rel32(p + kPaVtbl);
    }
    if (uint8_t* p = find_first("AutoResearch", kAutoResearch, &hits); p && hits == 1) {
        G.ar_flag_off = *reinterpret_cast<int32_t*>(p + kArFlagOff);
        G.ar_vtbl = scan::rel32(p + kArVtbl);
    }
    if (uint8_t* p = find_first("AgendaLaunch", kAgendaLaunch, &hits); p && hits == 1) G.agenda_launch_vtbl = scan::rel32(p + kAlVtbl);
    if (uint8_t* p = find_first("AgendaReady", kAgendaReady, &hits); p && hits == 1) {
        __try {
            uint8_t* fn = static_cast<uint8_t*>(scan::rel32(p + kArdCall));
            if (fn && memcmp(fn, kAgendaReadyBody, sizeof kAgendaReadyBody) == 0 && fn[kArdCostCall] == 0xE8
                    && fn[kArdProgCmp] == 0x48 && fn[kArdProgCmp + 1] == 0x39 && fn[kArdProgCmp + 2] == 0x4B) {
                G.agenda_ready = reinterpret_cast<AgendaReadyFn>(fn);
                G.agenda_cost = reinterpret_cast<AgendaCostFn>(scan::rel32(fn + kArdCostCall + 1));
                G.agenda_prog_off = fn[kArdProgCmp + 3];
                G.gov_off = *reinterpret_cast<uint32_t*>(p + kArdGovOff);
            } else {
                bridge::log::write("agenda ready: sub_6f5f90 body does not match, launch disabled");
            }
        } __except (EXCEPTION_EXECUTE_HANDLER) {
            G.agenda_ready = nullptr;
        }
    }
    if (uint8_t* p = find_first("PlanetAutoSetting", kPlanetAutoSetting, &hits); p && hits == 1) G.pa_set_vtbl = scan::rel32(p + kPasVtbl);
    if (uint8_t* p = find_first("MonthlyTradeEdit", kMonthlyTradeEdit, &hits); p && hits == 1) {
        G.mt_edit_vtbl = scan::rel32(p + kMteEditVtbl);
        G.mt_rec_vtbl = scan::rel32(p + kMteRecVtbl);
        G.mt_resref_vtbl = scan::rel32(p + kMteResRefVtbl);
        uint8_t* n = p + kMteNewLea;
        if (n[0] == 0x48 && n[1] == 0x8D && n[2] == 0x0D) G.mt_new_vtbl = scan::rel32(n + 3);
        else bridge::log::write("monthly trade: 'new' lea not where expected");
    }
    if (uint8_t* p = find_first("MonthlyTradeRemove", kMonthlyTradeRemove, &hits); p && hits == 1) G.mt_remove_vtbl = scan::rel32(p + kMtrVtbl);
    if (uint8_t* p = find_first("PlatformUpgradeAll", kPlatformUpgradeAll, &hits); p && hits == 1) G.pua_vtbl = scan::rel32(p + kPuaVtbl);
    if (uint8_t* p = find_first("Resettle", kResettle, &hits); p && hits == 1) G.resettle_vtbl = scan::rel32(p + kRsVtbl);
    if (uint8_t* p = find_first("ReinforceA", kReinforceA, &hits); p && hits == 1) G.reinforce_a_vtbl = scan::rel32(p + kRfaVtbl);
    if (uint8_t* p = find_first("JobLimit", kJobLimit, &hits); p && hits == 1) G.job_limit_vtbl = scan::rel32(p + kJlVtbl);
    if (uint8_t* p = find_first("Terraform", kTerraform, &hits); p && hits == 1) G.terraform_vtbl = scan::rel32(p + kTfVtbl);
    if (uint8_t* p = find_first("ElectionSupport", kElectionSupport, &hits); p && hits == 1) G.election_vtbl = scan::rel32(p + kEsVtbl);
    if (uint8_t* p = find_first("StarbaseDowngrade", kStarbaseDowngrade, &hits); p && hits == 1) G.sb_downgrade_vtbl = scan::rel32(p + kSbdVtbl);
    if (uint8_t* p = find_first("BuildingDowngrade", kBuildingDowngrade, &hits); p && hits == 1) G.bld_downgrade_vtbl = scan::rel32(p + kBdVtbl);
    if (uint8_t* p = find_first("BuildingToggle", kBuildingToggle, &hits); p && hits == 1) {
        G.bld_toggle_vtbl = scan::rel32(p + kBtVtbl);
        // building table: the validator (vtable slot 0x40) opens with a fixed prologue and loads it rip-relative
        __try {
            const uint8_t* v = *reinterpret_cast<uint8_t* const*>(static_cast<const uint8_t*>(G.bld_toggle_vtbl) + 0x40);
            if (v && memcmp(v, kBtValidatorPrologue, sizeof kBtValidatorPrologue) == 0)
                G.bld_tbl = reinterpret_cast<void**>(scan::rel32(const_cast<uint8_t*>(v) + sizeof kBtValidatorPrologue));
        } __except (EXCEPTION_EXECUTE_HANDLER) {
            G.bld_tbl = nullptr;
        }
    }
    if (uint8_t* p = find_first("FavoriteJob", kFavoriteJob, &hits); p && hits == 1) {
        G.fav_job_vtbl = scan::rel32(p + kFjVtbl);
        G.job_tbl = reinterpret_cast<void**>(scan::rel32(p + kFjJobTbl));
    }
    if (uint8_t* p = find_first("ReinforceB", kReinforceB, &hits); p && hits == 1) G.reinforce_b_vtbl = scan::rel32(p + kRfbVtbl);
    if (uint8_t* p = find_first("AutoResAllow", kAutoResAllow, &hits); p && hits == 1) G.ar_allow_vtbl = scan::rel32(p + kAraVtbl);
    if (uint8_t* p = find_first("AutoResDeny", kAutoResDeny, &hits); p && hits == 1) G.ar_deny_vtbl = scan::rel32(p + kArdVtbl);
    if (uint8_t* p = find_first("ReformCmd", kReformCmd, &hits); p && hits == 1) {
        G.civic_vec_vtbl = scan::rel32(p + kRfVecVtbl);
        G.vec_assign = reinterpret_cast<decltype(G.vec_assign)>(scan::rel32(p + kRfVecAssign));
        G.reform_vtbl = scan::rel32(p + kRfVtbl);
    }
    if (uint8_t* p = find_first("CivicDb", kCivicDb, &hits); p && hits == 1) G.civic_db = reinterpret_cast<void**>(scan::rel32(p + kCivicDbGlobal));
    if (uint8_t* p = find_first("AgendaSet", kAgendaSet, &hits); p && hits == 1) G.agenda_set_vtbl = scan::rel32(p + kAsVtbl);
    bridge::log::write("planet automation: %d (flag 0x%x); auto research: %d (flag 0x%x)", G.pa_vtbl != nullptr, G.pa_flag_off,
                       G.ar_vtbl != nullptr, G.ar_flag_off);
    bridge::log::write("colony ascension: cmd %d, tier offset 0x%x, cost %d", G.asc_vtbl != nullptr, G.asc_tier_off,
                       G.asc_cost != nullptr);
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

// 政策库全部政策 → 选项名（只读）。out = "policy:opt1,opt2;policy2:…"
int policy_names_raw(char* out, size_t cap) {
    size_t w = 0;
    __try {
        auto* db = static_cast<uint8_t*>(*G.policy_db);
        if (!db) return 0;
        int n = *reinterpret_cast<int*>(db + 0x64);
        auto** arr = *reinterpret_cast<uint8_t***>(db + 0x58);
        auto put = [&](uint8_t* t, char sep) {
            uint64_t size = *reinterpret_cast<uint64_t*>(t + 0x30);
            uint64_t c2 = *reinterpret_cast<uint64_t*>(t + 0x38);
            const char* s = c2 >= 16 ? *reinterpret_cast<const char**>(t + 0x20) : reinterpret_cast<const char*>(t + 0x20);
            if (size > 200 || w + size + 2 >= cap) return;
            memcpy(out + w, s, size);
            w += size;
            out[w++] = sep;
        };
        for (int i = 0; arr && i < n && i < 500; ++i) {
            uint8_t* p = arr[i];
            if (!p) continue;
            put(p, ':');
            auto** opts = *reinterpret_cast<uint8_t***>(p + 0x320);
            int k = *reinterpret_cast<int*>(p + 0x32c);
            for (int j = 0; opts && j < k && j < 64; ++j)
                if (opts[j]) put(opts[j], ',');
            if (w < cap) out[w++] = ';';
        }
    } __except (EXCEPTION_EXECUTE_HANDLER) {
    }
    if (w >= cap) w = cap - 1;
    out[w] = 0;
    return 1;
}

bool policy_names(std::string& out) {
    if (!G.policy_db) { out = "policies not available"; return false; }
    static char buf[32768];
    policy_names_raw(buf, sizeof buf);
    out = buf;
    return true;
}

bool embark_armies(const std::vector<uint32_t>& ids, bool dry, std::string& out) {
    if (!(G.post && G.embark_vtbl && G.u32vec_vtbl && G.vec_push && G.game_free)) { out = "embark not available (signature missing)"; return false; }
    if (ids.empty() || ids.size() > 200) { out = "need 1-200 army ids"; return false; }
    char msg[400];
    uint64_t before = commands::enqueue_count();
    int rc = embark_raw(ids.data(), static_cast<int>(ids.size()), dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.embark_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("embark %zu armies -> rc=%d %s", ids.size(), rc, msg);
    out = msg;
    return rc == 1;
}

bool disband(bool ships, const std::vector<uint32_t>& ids, uint32_t player, bool dry, std::string& out) {
    const void* vt = ships ? G.disband_ship_vtbl : G.disband_fleet_vtbl;
    if (!(G.post && vt && G.u32vec_vtbl && G.vec_push && G.game_free)) { out = "disband not available (signature missing)"; return false; }
    if (ids.empty() || ids.size() > 200) { out = "need 1-200 ids"; return false; }
    char msg[400];
    uint64_t before = commands::enqueue_count();
    int rc = disband_raw(vt, ids.data(), static_cast<int>(ids.size()), player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, vt)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("disband %s x%zu -> rc=%d %s", ships ? "ships" : "fleets", ids.size(), rc, msg);
    out = msg;
    return rc == 1;
}

// ---- 存档 / 回主菜单 / 开新局 ----
namespace {
uintptr_t image_base() { return reinterpret_cast<uintptr_t>(GetModuleHandleW(nullptr)); }

// 当前 idler 的虚表里有没有一项指向"前端每帧更新"函数（它包含 frontend_update_site，函数体约 0xab0 字节）
bool is_frontend(void* idler) {
    if (!idler || !G.frontend_update_site) return false;
    __try {
        auto** vt = *reinterpret_cast<uint8_t***>(idler);
        for (int i = 0; i < 128; ++i) {
            uint8_t* f = vt[i];
            if (f <= G.frontend_update_site && G.frontend_update_site - f < 0x1000) return true;
        }
    } __except (EXCEPTION_EXECUTE_HANDLER) {
    }
    return false;
}

unsigned long long vtbl_rva(void* o) {
    if (!o) return 0;
    __try {
        return (unsigned long long)(*reinterpret_cast<uintptr_t*>(o) - image_base());
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return 0;
    }
}

int save_raw(void* mgr, void* s, bool overwrite) {
    __try {
        return G.save_fn(mgr, s, false, overwrite);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return -1001;
    }
}

bool in_game(void** ig_out) {
    void* ig = G.ingame_idler ? *G.ingame_idler : nullptr;
    void* cur = G.cur_idler ? *G.cur_idler : nullptr;
    if (ig_out) *ig_out = ig;
    return ig && cur == ig;
}
}  // namespace

std::string lifecycle_status_json() {
    void* ig = G.ingame_idler ? *G.ingame_idler : nullptr;
    void* cur = G.cur_idler ? *G.cur_idler : nullptr;
    const char* state = "unknown";
    const char* paused = "null";  // known only in a game, and only when the flag's signature resolved
    if (in_game(nullptr)) {
        state = "in_game";
        uint8_t flag = 0;
        if (G.paused_off > 0 && safe_read_u8(static_cast<uint8_t*>(ig) + G.paused_off, &flag) && flag <= 1) paused = flag ? "true" : "false";
    } else if (cur && is_frontend(cur)) state = "front_end";
    char buf[440];
    snprintf(buf, sizeof buf,
             "{\"state\":\"%s\",\"paused\":%s,\"ingame_idler_vtbl\":\"0x%llx\",\"cur_idler_vtbl\":\"0x%llx\",\"save\":%s,\"exit\":%s,\"launch\":%s}",
             state, paused, vtbl_rva(ig), vtbl_rva(cur), (G.save_fn && G.ingame_idler) ? "true" : "false", G.exit_to_menu ? "true" : "false",
             (G.cur_idler && G.launch_flag_off > 0) ? "true" : "false");
    return buf;
}

bool save_game(const std::string& name, bool overwrite, std::string& out) {
    if (!(G.save_fn && G.ingame_idler && G.save_mgr_off > 0)) { out = "save not available (signature missing)"; return false; }
    if (name.empty() || name.size() > 100 || name.find_first_of("\\/:*?\"<>|") != std::string::npos) { out = "bad file name"; return false; }
    void* ig = nullptr;
    if (!in_game(&ig)) { out = "not in a game"; return false; }
    void* mgr = nullptr;
    if (!safe_read_ptr(static_cast<uint8_t*>(ig) + G.save_mgr_off, &mgr) || !mgr) { out = "save manager missing"; return false; }
    alignas(16) uint8_t s[game::kPdxStringSize];
    game::pdx_string_make(s, name.c_str());
    int rc = save_raw(mgr, s, overwrite);
    game::pdx_string_free(s);
    char msg[200];
    snprintf(msg, sizeof msg, "save requested: %s (game returned %d)", name.c_str(), rc);
    bridge::log::write("save_game %s overwrite=%d -> %d", name.c_str(), overwrite ? 1 : 0, rc);
    out = msg;
    return rc != -1001;
}

bool exit_to_menu(std::string& out) {
    if (!(G.exit_to_menu && G.ingame_idler)) { out = "exit not available (signature missing)"; return false; }
    void* ig = nullptr;
    if (!in_game(&ig)) { out = "not in a game"; return false; }
    bool ok = true;
    __try {
        G.exit_to_menu(ig);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        ok = false;
    }
    bridge::log::write("exit_to_menu -> %d", ok ? 1 : 0);
    out = ok ? "exit to main menu requested" : "exception in exit to menu";
    return ok;
}

bool launch_new_game(std::string& out) {
    if (!(G.cur_idler && G.launch_flag_off > 0)) { out = "new game not available (signature missing)"; return false; }
    void* cur = *G.cur_idler;
    if (!cur || in_game(nullptr) || !is_frontend(cur)) { out = "not in the main menu"; return false; }
    bool ok = true;
    __try {
        static_cast<uint8_t*>(cur)[G.launch_flag_off] = 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        ok = false;
    }
    bridge::log::write("launch_new_game -> %d", ok ? 1 : 0);
    out = ok ? "new game launch requested (uses the game setup's current settings)" : "exception setting launch flag";
    return ok;
}

bool enact_decision(const std::string& key, uint32_t planet_id, uint32_t player, bool dry, std::string& out) {
    if (!(G.post && G.decision_vtbl && G.decision_db)) { out = "planetary decisions not available (signature missing)"; return false; }
    char msg[400];
    uint64_t before = commands::enqueue_count();
    int rc = decision_raw(key.c_str(), key.size(), planet_id, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.decision_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("decision %s on planet %u -> rc=%d %s", key.c_str(), planet_id, rc, msg);
    out = msg;
    return rc == 1;
}

bool declare_war(uint32_t target, const std::string& war_goal, uint32_t player, bool dry, std::string& out) {
    if (!(G.wg_ctor && G.wg_assign && G.wg_db && G.action_factory && G.diplo_cmd_vtbl && G.post)) {
        out = "declare war not available (signature missing)";
        return false;
    }
    int id = action_id("action_declare_war");
    if (id < 0) { out = "action_declare_war not found"; return false; }
    uint8_t* wg = db_find(G.wg_db, war_goal.c_str(), war_goal.size());
    if (!wg) { out = "unknown war goal"; return false; }
    char msg[400];
    uint64_t before = commands::enqueue_count();
    int rc = propose_raw(id, false, target, player, dry, msg, sizeof msg, wg);
    if (rc == 1 && !dry && !posted(before, G.diplo_cmd_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("declare_war %u %s -> rc=%d %s", target, war_goal.c_str(), rc, msg);
    out = msg;
    if (rc == 1 && !dry) out = std::string("war declared on country ") + std::to_string(target) + " (" + war_goal + ")";
    else if (rc == 1) out = std::string("game accepts declaring war on country ") + std::to_string(target) + " with " + war_goal;
    return rc == 1;
}

bool claim_system(uint32_t system_id, uint32_t player, bool dry, std::string& out) {
    void* pm = actions::player_manager();
    if (!(G.post && G.claim_vtbl && pm)) { out = "claims not available (signature missing)"; return false; }
    char msg[400];
    uint64_t before = commands::enqueue_count();
    uint32_t c0 = 0;
    if (!safe_read_u32(static_cast<uint8_t*>(pm) + 0xc0, &c0)) { out = "player manager not readable"; return false; }
    int rc = claim_raw(system_id, player, c0, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.claim_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("claim system %u -> rc=%d %s", system_id, rc, msg);
    out = msg;
    return rc == 1;
}

bool set_policy(const std::string& pol, const std::string& opt, uint32_t player, bool dry, std::string& out) {
    if (!(G.post && G.alloc && G.policy_vtbl && G.policy_db)) { out = "policies not available (signature missing)"; return false; }
    char msg[256];
    uint64_t before = commands::enqueue_count();
    int rc = policy_raw(pol.c_str(), pol.size(), opt.c_str(), opt.size(), player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.policy_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("set_policy %s=%s -> rc=%d %s", pol.c_str(), opt.c_str(), rc, msg);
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

bool recruit_leader(uint32_t leader_id, uint32_t player, bool dry, std::string& out) {
    if (!(G.post && G.leader_tbl && G.can_recruit && G.recruit_vtbl)) { out = "leader recruitment not available (signature missing)"; return false; }
    char msg[256];
    uint64_t before = commands::enqueue_count();
    int rc = recruit_raw(leader_id, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.recruit_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("recruit_leader %u -> rc=%d %s", leader_id, rc, msg);
    out = msg;
    return rc == 1;
}

bool dismiss_leader(uint32_t leader_id, uint32_t player, bool dry, std::string& out) {
    if (!(G.post && G.leader_tbl && G.dismiss_vtbl)) { out = "leader dismissal not available (signature missing)"; return false; }
    char msg[2000];
    uint64_t before = commands::enqueue_count();
    int rc = dismiss_raw(leader_id, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.dismiss_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("dismiss_leader %u -> rc=%d %s", leader_id, rc, msg);
    out = msg;
    return rc == 1;
}

bool set_situation_approach(uint32_t situation_id, const std::string& approach, uint32_t player, bool dry, std::string& out) {
    if (!(G.post && G.sitapp_vtbl)) { out = "situation approach not available (signature missing)"; return false; }
    if (approach.empty() || approach.size() > 120) { out = "bad approach name"; return false; }
    char msg[2000];
    uint64_t before = commands::enqueue_count();
    int rc = sitapp_raw(situation_id, approach.c_str(), player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.sitapp_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("set_situation_approach %u %s -> rc=%d %s", situation_id, approach.c_str(), rc, msg);
    out = msg;
    return rc == 1;
}

bool set_war_goal(uint32_t war_id, const std::string& key, uint32_t player, bool dry, std::string& out) {
    if (!(G.post && G.setwg_vtbl && G.wg_ctor && G.wg_db)) { out = "set war goal not available (signature missing)"; return false; }
    char msg[2000];
    uint64_t before = commands::enqueue_count();
    int rc = setwg_raw(war_id, key.c_str(), key.size(), player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.setwg_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("set_war_goal war %u %s -> rc=%d %s", war_id, key.c_str(), rc, msg);
    out = msg;
    return rc == 1;
}

bool start_operation(const std::string& key, uint32_t network, uint32_t target, uint32_t player, bool dry, std::string& out, bool auto_start) {
    if (!(G.post && G.espop_vtbl && G.espop_vec_vtbl && G.espop_target_vtbl && G.espop_db)) {
        out = "espionage operations not available (signature missing)";
        return false;
    }
    char msg[2000];
    uint64_t before = commands::enqueue_count();
    int rc = espop_raw(key.c_str(), key.size(), network, target, player, dry, msg, sizeof msg, auto_start);
    if (rc == 1 && !dry && !posted(before, G.espop_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("start_operation %s net %u target %u -> rc=%d %s", key.c_str(), network, target, rc, msg);
    out = msg;
    return rc == 1;
}

bool set_citizenship(uint32_t species_id, const std::string& key, uint32_t player, bool dry, std::string& out) {
    if (!(G.post && G.rights_vtbl && G.rights_get && G.rights_ctor && G.rights_copy && G.species_tbl && G.citizenship_db &&
          G.country_tbl && G.rights_default_module)) {
        out = "species rights not available (signature missing)";
        return false;
    }
    char msg[2000];
    uint64_t before = commands::enqueue_count();
    int rc = rights_raw(species_id, key.c_str(), key.size(), player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.rights_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("set_species_right %u %s -> rc=%d %s", species_id, key.c_str(), rc, msg);
    out = msg;
    return rc == 1;
}

bool galactic_community(const std::string& what, uint32_t resolution_id, const std::string& type_key, uint32_t player, bool dry,
                        std::string& out) {
    int w = -1, vote = 0;
    if (what == "vote_support") w = 0, vote = 0;
    else if (what == "vote_oppose") w = 0, vote = 1;
    else if (what == "vote_abstain") w = 0, vote = 2;
    else if (what == "support") w = 1;
    else if (what == "oppose") w = 2;
    else if (what == "abstain") w = 3;
    else if (what == "propose") w = 4;
    if (w < 0) { out = "unknown galactic community action " + what; return false; }
    const void* need = w == 0 ? G.gc_vote_vtbl : w == 1 ? G.gc_support_vtbl : w == 2 ? G.gc_oppose_vtbl
                     : w == 3 ? G.gc_abstain_vtbl : G.gc_propose_vtbl;
    if (!(G.post && need && (w != 4 || G.resolution_db))) { out = "galactic community command not available (signature missing)"; return false; }
    char msg[2000];
    const void* vt = nullptr;
    uint64_t before = commands::enqueue_count();
    int rc = gc_raw(w, resolution_id, vote, type_key.c_str(), type_key.size(), player, dry, msg, sizeof msg, &vt);
    if (rc == 1 && !dry && !posted(before, vt)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("galactic_community %s %u %s -> rc=%d %s", what.c_str(), resolution_id, type_key.c_str(), rc, msg);
    out = msg;
    return rc == 1;
}

bool assign_leader(uint32_t leader_id, uint8_t type, uint32_t task, uint32_t target, uint32_t player, bool dry, std::string& out) {
    if (!(G.post && G.leader_tbl && G.assign_vtbl)) { out = "leader assignment not available (signature missing)"; return false; }
    char msg[256];
    uint64_t before = commands::enqueue_count();
    int rc = assign_raw(leader_id, type, task, target, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.assign_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("assign_leader %u type %u task %u target %u -> rc=%d %s", leader_id, type, task, target, rc, msg);
    out = msg;
    return rc == 1;
}

std::string diplo_pending_json(uint32_t player) { return pending_raw(player); }

bool diplo_answer(uint64_t key, bool accept, bool dry, std::string& out) {
    if (!(G.post && G.answer_vtbl)) { out = "diplomacy answer not available (signature missing)"; return false; }
    char msg[200];
    uint64_t before = commands::enqueue_count();
    int rc = answer_raw(key, accept, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.answer_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("diplo_answer key %llu accept %d -> rc=%d %s", (unsigned long long)key, accept, rc, msg);
    out = msg;
    return rc == 1;
}

bool propose(const std::string& action, uint32_t target, uint32_t player, bool dry, std::string& out) {
    if (!(G.post && G.alloc && G.action_factory && G.country_tbl && G.diplo_cmd_vtbl)) {
        out = "diplomatic proposals not available (signature missing)";
        return false;
    }
    int id = action_id(action);
    if (id < 0) { out = "unknown diplomatic action (expect a key like action_offer_peace)"; return false; }
    char msg[1200];
    uint64_t before = commands::enqueue_count();
    int rc = propose_raw(id, id == action_id("action_offer_peace"), target, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.diplo_cmd_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("propose %s (0x%x) -> country %u rc=%d %s", action.c_str(), id, target, rc, msg);
    out = msg;
    return rc == 1;
}

bool subjugate(const std::string& preset, uint32_t target, uint32_t player, bool dry, std::string& out) {
    if (!(G.post && G.alloc && G.action_factory && G.country_tbl && G.diplo_cmd_vtbl && G.preset_default && G.terms_assign)) {
        out = "subject agreement proposals not available (signature missing)";
        return false;
    }
    int id = action_id("action_demand_subjugation");
    if (id < 0) { out = "action_demand_subjugation not found"; return false; }
    char msg[4000];
    uint64_t before = commands::enqueue_count();
    int rc = subjugate_raw(id, preset.data(), preset.size(), target, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.diplo_cmd_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("subjugate (0x%x) preset '%s' -> country %u rc=%d %.600s", id, preset.c_str(), target, rc, msg);
    out = msg;
    return rc == 1;
}

bool subject_presets(uint32_t target, uint32_t player, std::string& out) {
    if (!(G.preset_potential && G.agreement_preset_db && G.country_tbl)) { out = "agreement presets not available (signature missing)"; return false; }
    char buf[2000] = "";
    int n = subject_presets_raw(target, player, buf, sizeof buf);
    if (n < 0) { out = "exception while reading the agreement presets"; return false; }
    out = buf;
    return true;
}

bool federation_law(const std::string& key, uint32_t leader, bool dry, std::string& out) {
    if (!(G.post && G.alloc && G.action_factory && G.country_tbl && G.diplo_cmd_vtbl && G.fed_law_db)) {
        out = "federation law proposals not available (signature missing)";
        return false;
    }
    int id = action_id("action_vote_for_federation_law");
    if (id < 0) { out = "action_vote_for_federation_law not found"; return false; }
    char msg[800];
    uint64_t before = commands::enqueue_count();
    int rc = fed_law_raw(id, key.data(), key.size(), leader, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.diplo_cmd_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("federation_law %s (0x%x) leader %u rc=%d %s", key.c_str(), id, leader, rc, msg);
    out = msg;
    return rc == 1;
}

// 只读：海军容量上限（定点 ×100000）；失败返回 -1
int64_t naval_cap_max_raw() {
    if (!G.naval_cap_max) return -1;
    __try {
        void* me = actions::player_object();
        if (!me) return -1;
        int64_t v = 0;
        G.naval_cap_max(me, &v, nullptr);
        return v;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return -1;
    }
}

// 只读：本国正在进行的战争数（is_at_war 同款字段）；失败 -1
int war_count_raw() {
    if (G.war_count_off < 0) return -1;
    __try {
        auto* me = static_cast<uint8_t*>(actions::player_object());
        if (!me) return -1;
        return *reinterpret_cast<int*>(me + G.war_count_off);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return -1;
    }
}

namespace {
int peace_raw(int32_t war_id, uint32_t target, int32_t term, bool dry, char* msg, size_t cap) {
    __try {
        auto* me = static_cast<uint8_t*>(actions::player_object());
        if (!me) { snprintf(msg, cap, "no player"); return 0; }
        if (war_id < 0) {  // 默认：我方战争列表的第一场（列表数据 = 条数字段前 0xc：+0x3030 指针、+0x303c 条数）
            int n = *reinterpret_cast<int*>(me + G.war_count_off);
            auto* arr = *reinterpret_cast<int32_t**>(me + G.war_count_off - 0xc);
            if (n <= 0 || !arr) { snprintf(msg, cap, "we are not at war"); return 0; }
            war_id = arr[0];
        }
        alignas(16) uint8_t view[0x800];
        memset(view, 0, sizeof view);
        *reinterpret_cast<int32_t*>(view + G.peace_view_war_off) = war_id;
        alignas(16) uint8_t local[0x30];
        memset(local, 0, sizeof local);
        G.peace_builder(view, local, target);
        void* a = *reinterpret_cast<void**>(local + 0x20);
        if (!a) { snprintf(msg, cap, "the game could not build a peace offer for war %d", war_id); return 0; }
        // 和谈条款 = 行动 +0x64（构造默认 4 = 未选，界面按钮另选；控制台 peace 写 0）。求和行动 0x68 字节，+0x64 在对象内。
        if (term >= 0) *reinterpret_cast<int32_t*>(static_cast<uint8_t*>(a) + 0x64) = term;
        alignas(16) uint8_t rs[game::kPdxStringSize];
        game::pdx_string_make(rs, "");
        bool ok = reinterpret_cast<uint8_t(__fastcall*)(void*, void*, void*)>(vt(a)[0x58 / 8])(a, nullptr, rs) != 0;
        read_reason(rs);
        game::pdx_string_free(rs);
        int rc = 0;
        if (!ok) {
            snprintf(msg, cap, "game rejected the peace offer: %s", why_or("(no reason text)"));
        } else if (dry) {
            snprintf(msg, cap, "game accepts offering peace to country %u (war %d)", target, war_id);
            rc = 1;
        } else {
            auto* c = static_cast<uint8_t*>(G.alloc(0x28));
            memset(c, 0, 0x28);
            fill_header(c, G.diplo_cmd_vtbl);
            *reinterpret_cast<void**>(c + 0x20) = reinterpret_cast<void*(__fastcall*)(void*)>(vt(a)[0x78 / 8])(a);
            G.post(c, 0);
            snprintf(msg, cap, "peace offer sent to country %u (war %d); they decide", target, war_id);
            rc = 1;
        }
        reinterpret_cast<void(__fastcall*)(void*, uint32_t)>(vt(a)[0])(a, 1);  // 删原件（界面同款）
        return rc;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception while building the peace offer");
        return -1;
    }
}
}  // namespace

bool offer_peace(int32_t war_id, uint32_t target, int32_t term, bool dry, std::string& out) {
    if (!(G.peace_builder && G.peace_view_war_off > 0 && G.war_count_off > 0 && G.diplo_cmd_vtbl && G.alloc && G.post)) {
        out = "peace offers not available (signature missing)";
        return false;
    }
    char msg[400];
    uint64_t before = commands::enqueue_count();
    int rc = peace_raw(war_id, target, term, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.diplo_cmd_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("offer_peace war %d term %d -> country %u rc=%d %s", war_id, term, target, rc, msg);
    out = msg;
    return rc == 1;
}

bool ascension_ready() { return G.asc_vtbl && G.asc_colony_tbl && G.asc_tier_off > 0 && G.asc_cost && G.asc_country_tbl && G.asc_slots &&
                                G.asc_res_db && G.asc_bag_vtbl && G.asc_def[3]; }

std::string ascension_info_json(const std::vector<uint32_t>& colony_ids, uint32_t player) {
    if (!ascension_ready()) return "null";
    int slots = -1;
    int cap = asc_cap_raw(player, &slots);
    char head[200];
    snprintf(head, sizeof head, "{\"perk_slots\":%d,\"cap\":%d,\"defines\":[%d,%d,%d,%d],\"colonies\":[", slots, cap, *G.asc_def[0],
             *G.asc_def[1], *G.asc_def[2], *G.asc_def[3]);
    std::string out = head;
    for (size_t i = 0; i < colony_ids.size(); ++i) {
        AscRow row;
        int rc = asc_row_raw(colony_ids[i], player, &row);
        char buf[200];
        snprintf(buf, sizeof buf, "%s{\"colony\":%u,\"found\":%s,\"tier\":%d,\"next_tier\":%d,\"can\":%s,\"error\":%s,\"cost\":{", i ? "," : "",
                 row.colony, row.found ? "true" : "false", row.tier, row.next, row.can ? "true" : "false", rc < 0 ? "true" : "false");
        out += buf;
        for (int k = 0; k < row.n; ++k) {
            snprintf(buf, sizeof buf, "%s%s:{\"cost\":%.2f,\"have\":%.2f}", k ? "," : "", json::quote(row.names[k]).c_str(), row.cost[k],
                     row.have[k]);
            out += buf;
        }
        out += "},\"why\":" + json::quote(row.why) + "}";
    }
    return out + "]}";
}

bool ascend_colony(uint32_t colony_id, bool dry, std::string& out) {
    if (!ascension_ready()) { out = "colony ascension not available (signature missing)"; return false; }
    char msg[1600];
    uint64_t before = commands::enqueue_count();
    int rc = ascend_raw(colony_id, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.asc_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("ascend colony %u -> rc=%d %s", colony_id, rc, msg);
    out = msg;
    return rc == 1;
}


bool automation_ready() { return G.post && G.pa_vtbl && G.pa_colony_tbl && G.pa_flag_off > 0; }
bool auto_research_ready() { return G.post && G.ar_vtbl && G.ar_flag_off > 0 && G.asc_country_tbl; }

bool set_planet_automation(uint32_t colony_id, bool on, int scope, uint32_t player, bool dry, std::string& out) {
    if (!automation_ready()) { out = "planet automation not available (signature missing)"; return false; }
    if (scope < 0 || scope > 2) { out = "scope must be 0 (this colony), 1 (its sector) or 2 (whole empire)"; return false; }
    char msg[1600];
    int state = -1;
    uint64_t before = commands::enqueue_count();
    int rc = automation_raw(colony_id, on, scope, player, dry, &state, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.pa_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("planet automation colony %u on=%d scope %d -> rc=%d %s", colony_id, on, scope, rc, msg);
    out = msg;
    return rc == 1;
}

std::string automation_state_json(const std::vector<uint32_t>& colony_ids) {
    if (!automation_ready()) return "null";
    std::string s = "{";
    char b[64];
    for (size_t i = 0; i < colony_ids.size(); ++i) {
        snprintf(b, sizeof b, "%s\"%u\":%d", i ? "," : "", colony_ids[i], automation_state_raw(colony_ids[i]));
        s += b;
    }
    return s + "}";
}

int auto_research_bits(uint32_t player) { return auto_research_ready() ? auto_research_bits_raw(player) : -1; }

bool set_auto_research(int area, bool on, uint32_t player, bool dry, std::string& out) {
    if (!auto_research_ready()) { out = "auto-research toggle not available (signature missing)"; return false; }
    if (area < 0 || area > 2) { out = "area must be 0 physics / 1 society / 2 engineering"; return false; }
    char msg[1600];
    uint64_t before = commands::enqueue_count();
    int rc = auto_research_raw(area, on, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.ar_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("auto research area %d on=%d -> rc=%d %s", area, on, rc, msg);
    out = msg;
    return rc == 1;
}


std::string agenda_state_json() {
    double prog = -1, cost = -1;
    int ready = -1;
    agenda_state(&prog, &cost, &ready);
    char b[160];
    snprintf(b, sizeof b, "{\"progress\":%.3f,\"cost\":%.3f,\"ready\":%d}", prog, cost, ready);
    return b;
}

bool council_agenda(bool launch, const std::string& key, uint32_t player, bool dry, std::string& out) {
    const void* vt = launch ? G.agenda_launch_vtbl : G.agenda_set_vtbl;
    if (!(G.post && vt)) { out = "council agenda command not available (signature missing)"; return false; }
    if (!launch && key.empty()) { out = "need an agenda key"; return false; }
    char msg[1600];
    uint64_t before = commands::enqueue_count();
    int rc = agenda_raw(launch ? 1 : 0, key.c_str(), player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, vt)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("council agenda launch=%d '%s' -> rc=%d %s", launch, key.c_str(), rc, msg);
    out = msg;
    return rc == 1;
}


bool reform_ready() { return G.post && G.reform_vtbl && G.civic_vec_vtbl && G.vec_assign && G.asc_country_tbl && civic_db_ok(); }

std::string current_civics(uint32_t player) {
    if (!reform_ready()) return "";
    char b[1024];
    current_civics_raw(player, b, sizeof b);
    return b;
}

bool reform_civics(const std::vector<std::string>& civics, uint32_t player, bool dry, std::string& out) {
    if (!reform_ready()) { out = "government reform not available (signature missing / civic database not loaded)"; return false; }
    if (civics.empty() || civics.size() > 16) { out = "need 1..16 civics"; return false; }
    const char* keys[16];
    size_t lens[16];
    for (size_t i = 0; i < civics.size(); ++i) { keys[i] = civics[i].c_str(); lens[i] = civics[i].size(); }
    char msg[1600];
    uint64_t before = commands::enqueue_count();
    int rc = reform_raw(keys, lens, static_cast<int>(civics.size()), player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.reform_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("reform civics (%zu) -> rc=%d %s", civics.size(), rc, msg);
    out = msg;
    return rc == 1;
}


bool planet_automation_setting(uint32_t colony_id, const std::string& key, bool on, int scope, uint32_t player, bool dry, std::string& out) {
    if (!(G.post && G.pa_set_vtbl && G.pa_colony_tbl && G.asc_res_db)) { out = "planet automation settings not available (signature missing)"; return false; }
    if (scope < 0 || scope > 2) { out = "scope must be 0 / 1 / 2"; return false; }
    char msg[1600];
    uint64_t before = commands::enqueue_count();
    int rc = pa_setting_raw(colony_id, key.c_str(), key.size(), on, scope, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.pa_set_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("planet automation setting %u %s on=%d scope %d -> rc=%d %s", colony_id, key.c_str(), on, scope, rc, msg);
    out = msg;
    return rc == 1;
}

bool automation_resource(const std::string& key, bool allow, uint32_t player, bool dry, std::string& out) {
    const void* vt = allow ? G.ar_allow_vtbl : G.ar_deny_vtbl;
    if (!(G.post && vt && G.asc_res_db)) { out = "automation resource usage not available (signature missing)"; return false; }
    char msg[1600];
    uint64_t before = commands::enqueue_count();
    int rc = auto_resource_raw(key.c_str(), key.size(), allow, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, vt)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("automation resource %s allow=%d -> rc=%d %s", key.c_str(), allow, rc, msg);
    out = msg;
    return rc == 1;
}


bool monthly_trade(int what, const std::string& key, int type, int amount, int price, int item_id, uint32_t player, bool dry, std::string& out) {
    const void* vt = what == 0 ? G.mt_new_vtbl : what == 1 ? G.mt_edit_vtbl : G.mt_remove_vtbl;
    if (!(G.post && vt && G.mt_rec_vtbl && G.mt_resref_vtbl && G.asc_res_db)) { out = "monthly market trades not available (signature missing)"; return false; }
    if (what < 0 || what > 2) { out = "what must be add / update / remove"; return false; }
    char msg[1600];
    uint64_t before = commands::enqueue_count();
    int rc = monthly_trade_raw(what, key.c_str(), key.size(), type, amount, price, item_id, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, vt)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("monthly trade %d %s type %d amount %d price %d item %d -> rc=%d %s", what, key.c_str(), type, amount, price, item_id, rc, msg);
    out = msg;
    return rc == 1;
}


bool upgrade_platforms(uint32_t starbase_id, uint32_t player, bool dry, std::string& out) {
    if (!(G.post && G.pua_vtbl)) { out = "platform upgrade not available (signature missing)"; return false; }
    char msg[1600];
    uint64_t before = commands::enqueue_count();
    int rc = platform_upgrade_raw(starbase_id, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.pua_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("upgrade platforms at starbase %u -> rc=%d %s", starbase_id, rc, msg);
    out = msg;
    return rc == 1;
}


bool resettle(uint32_t pop_group, uint32_t target_colony, uint32_t player, bool dry, std::string& out) {
    if (!(G.post && G.resettle_vtbl)) { out = "resettlement not available (signature missing)"; return false; }
    char msg[1600];
    uint64_t before = commands::enqueue_count();
    int rc = resettle_raw(pop_group, target_colony, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.resettle_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("resettle pop group %u -> colony %u -> rc=%d %s", pop_group, target_colony, rc, msg);
    out = msg;
    return rc == 1;
}


bool reinforce_template(uint32_t template_id, uint32_t player, bool dry, std::string& out) {
    if (!(G.post && G.reinforce_a_vtbl && G.reinforce_b_vtbl)) { out = "fleet reinforcement not available (signature missing)"; return false; }
    char msg[1700];
    uint64_t before = commands::enqueue_count();
    int rc = reinforce_raw(template_id, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && commands::enqueue_count() == before) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("reinforce template %u -> rc=%d %s", template_id, rc, msg);
    out = msg;
    return rc == 1;
}


bool set_job_limit(uint32_t job_id, int64_t limit_fixed, uint32_t player, bool dry, std::string& out) {
    if (!(G.post && G.job_limit_vtbl)) { out = "job limits not available (signature missing)"; return false; }
    char msg[1700];
    uint64_t before = commands::enqueue_count();
    int rc = job_limit_raw(job_id, limit_fixed, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.job_limit_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("job limit %u = %lld -> rc=%d %s", job_id, (long long)limit_fixed, rc, msg);
    out = msg;
    return rc == 1;
}


bool toggle_building(uint32_t colony_id, uint32_t building_id, uint32_t player, bool dry, std::string& out) {
    if (!(G.post && G.bld_toggle_vtbl)) { out = "building toggle not available (signature missing)"; return false; }
    char msg[1700];
    int before_state = building_disabled(building_id);
    uint64_t before = commands::enqueue_count();
    int rc = bld_toggle_raw(colony_id, building_id, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.bld_toggle_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("building toggle %u colony %u -> rc=%d %s", building_id, colony_id, rc, msg);
    // state before the toggle (the command executes on a later frame): "disabled_before":0|1|-1 for the caller
    char tail[64];
    snprintf(tail, sizeof tail, " | disabled_before=%d", before_state);
    out = std::string(msg) + tail;
    return rc == 1;
}

int building_state(uint32_t building_id) { return building_disabled(building_id); }

bool downgrade_building(uint32_t colony_id, uint32_t building_id, uint32_t player, bool dry, std::string& out) {
    if (!(G.post && G.bld_downgrade_vtbl)) { out = "building downgrade not available (signature missing)"; return false; }
    // the planet view offers DOWNGRADE only when flag bit 0 (+0x1a8 & 1) is clear; otherwise its dialog is DESTROY
    int64_t flags = building_flags(building_id);
    if (flags >= 0 && (flags & 1)) {
        out = "game rejected the building downgrade: the planet view offers no downgrade for this building (flag bit 0 set)";
        return false;
    }
    char msg[1700];
    uint64_t before = commands::enqueue_count();
    int rc = bld_downgrade_raw(colony_id, building_id, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.bld_downgrade_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("building downgrade %u colony %u -> rc=%d %s", building_id, colony_id, rc, msg);
    char tail[64];
    snprintf(tail, sizeof tail, " | flags=%lld", (long long)flags);
    out = std::string(msg) + tail;
    return rc == 1;
}

bool downgrade_starbase(uint32_t starbase_id, uint32_t player, bool dry, std::string& out) {
    if (!(G.post && G.sb_downgrade_vtbl)) { out = "starbase downgrade not available (signature missing)"; return false; }
    char msg[1700];
    uint64_t before = commands::enqueue_count();
    int rc = sb_downgrade_raw(starbase_id, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.sb_downgrade_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("starbase downgrade %u -> rc=%d %s", starbase_id, rc, msg);
    out = msg;
    return rc == 1;
}

bool toggle_favorite_job(uint32_t colony_id, uint32_t job_id, uint32_t player, bool dry, std::string& out) {
    if (!(G.post && G.fav_job_vtbl && G.job_tbl)) { out = "favorite jobs not available (signature missing)"; return false; }
    char msg[1700];
    uint64_t before = commands::enqueue_count();
    int rc = fav_job_raw(colony_id, job_id, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.fav_job_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("favorite job %u colony %u -> rc=%d %s", job_id, colony_id, rc, msg);
    out = msg;
    return rc == 1;
}


bool terraform(uint32_t planet_id, uint32_t link_id, uint32_t player, bool dry, std::string& out) {
    if (!(G.post && G.terraform_vtbl)) { out = "terraforming not available (signature missing)"; return false; }
    char msg[1700];
    uint64_t before = commands::enqueue_count();
    int rc = terraform_raw(planet_id, link_id, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.terraform_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("terraform planet %u link %u -> rc=%d %s", planet_id, link_id, rc, msg);
    out = msg;
    return rc == 1;
}


bool support_candidate(uint32_t leader_id, uint32_t player, bool dry, std::string& out) {
    if (!(G.post && G.election_vtbl)) { out = "election support not available (signature missing)"; return false; }
    char msg[1700];
    uint64_t before = commands::enqueue_count();
    int rc = election_raw(leader_id, player, dry, msg, sizeof msg);
    if (rc == 1 && !dry && !posted(before, G.election_vtbl)) { snprintf(msg, sizeof msg, "posted but the game did not enqueue it"); rc = 0; }
    if (!dry) bridge::log::write("election support leader %u -> rc=%d %s", leader_id, rc, msg);
    out = msg;
    return rc == 1;
}

}  // namespace bridge::empire
