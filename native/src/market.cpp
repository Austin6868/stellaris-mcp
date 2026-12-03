// 市场买卖。照市场界面处理函数 sub_1699ad0（2026-11-29 录制 + 静态分析，见 signatures.h kMarketBuy / kMarketSell）。
#include "market.h"

#include <windows.h>

#include <cstdio>
#include <cstring>

#include "actions.h"
#include "commands.h"
#include "game.h"
#include "log.h"
#include "scan.h"
#include "signatures.h"

namespace bridge::market {
namespace {

using AllocFn = void*(__fastcall*)(size_t);
using PostFn = uint64_t(__fastcall*)(void* cmd, uint8_t force);
using CheckFn = uint8_t(__fastcall*)(void* market, void* resource_ref, int lots, void* unused);
using CloneFn = void*(__fastcall*)(void* cmd);
using PriceFn = void*(__fastcall*)(void* market, int64_t* out, int64_t amount_fixed, void* resource_ref, uint8_t buying);

struct {
    AllocFn alloc = nullptr;
    PostFn post = nullptr;
    void** resource_db = nullptr;
    void** player_mgr = nullptr;  // 全局 0x3340908：玩家管理器，+0x950 = 市场对象
    const void* buy_vtbl = nullptr;
    const void* sell_vtbl = nullptr;
    const void* ref_vtbl = nullptr;  // 命令 +0x20 处"资源引用"子对象的虚表（0x250e5f0）
    CheckFn can_buy = nullptr;
    CheckFn can_sell = nullptr;
    CloneFn clone_sell = nullptr;
    PriceFn price = nullptr;  // sub_a04f20：成交总价（贸易值，定点 ×100000）
} G;
bool g_ready = false;

uint8_t* find_one(const char* name, const char* pat) {
    int hits = 0;
    uint8_t* p = scan::find(scan::main_text(), pat, &hits);
    bridge::log::write("sig %s: %d hit(s)", name, hits);
    return hits == 1 ? p : nullptr;
}

uint8_t* resource_by_name(const char* key, size_t klen) {
    auto* db = static_cast<uint8_t*>(*G.resource_db);
    if (!db) return nullptr;
    int n = *reinterpret_cast<int*>(db + 0x64);
    auto** arr = *reinterpret_cast<uint8_t***>(db + 0x58);
    for (int i = 0; arr && i < n && i < 256; ++i) {
        uint8_t* r = arr[i];
        if (!r) continue;
        uint64_t size = *reinterpret_cast<uint64_t*>(r + 0x30), cap = *reinterpret_cast<uint64_t*>(r + 0x38);
        if (size != klen) continue;
        const char* s = cap >= 16 ? *reinterpret_cast<const char**>(r + 0x20) : reinterpret_cast<const char*>(r + 0x20);
        if (memcmp(s, key, klen) == 0) return r;
    }
    return nullptr;
}

// rc：1 = 已投递 / dry_run 时游戏说能成交；0 = 拒绝；-1 = 异常
int trade_raw(const char* key, size_t klen, int lots, bool sell, uint32_t player, bool dry, char* msg, size_t cap) {
    __try {
        uint8_t* res = resource_by_name(key, klen);
        if (!res) { snprintf(msg, cap, "unknown resource"); return 0; }
        auto* mgr = static_cast<uint8_t*>(*G.player_mgr);
        void* market = mgr ? *reinterpret_cast<void**>(mgr + 0x950) : nullptr;
        if (!market) { snprintf(msg, cap, "no market"); return 0; }
        double lot = *reinterpret_cast<int64_t*>(res + 0x190) / 100000.0;  // 每手数量（定点 ×100000）
        // 命令（0x40 字节）：公共头 + {+0x20 资源引用虚表, +0x28 资源类型, +0x30 0=买 / 1=卖, +0x34 国家, +0x38 手数}
        alignas(16) uint8_t c[0x40];
        memset(c, 0, sizeof c);
        *reinterpret_cast<const void**>(c) = sell ? G.sell_vtbl : G.buy_vtbl;
        *reinterpret_cast<int32_t*>(c + 0x08) = -1;
        *reinterpret_cast<uint32_t*>(c + 0x10) = 0xffff0000u;
        *reinterpret_cast<const void**>(c + 0x20) = G.ref_vtbl;
        *reinterpret_cast<void**>(c + 0x28) = res;
        *reinterpret_cast<uint32_t*>(c + 0x30) = sell ? 1 : 0;
        *reinterpret_cast<uint32_t*>(c + 0x34) = player;
        *reinterpret_cast<int32_t*>(c + 0x38) = lots;
        // 【静态分析，未逐字段验证】可交易判断 sub_a04a00：资源自身可交易（sub_9b26f0）+ 前置条件（sub_9b27c0，不过则写
        // "RESOURCE_TRADEABLE"）；之后不在银河市场时，看国家 +0x23d0 表里该资源 > 0（推测 = 月收入），否则若资源 +0x460 类别是 1/2
        // 再看 +0x23f0 表——这两步失败不写原因。实测（2228）：有 tech_exotic_gases、无奇异气体产出时买奇异气体就是无原因拒绝。
        // 第 4 个参数 = 原因收集对象（PdxString，和命令校验同一种；sub_a05790 里不可交易时走 sub_2d5450 追加
        // "RESOURCE_TRADEABLE"、贸易值不够时追加 "TRADE_MISSING_RESOURCE"）。传空指针时游戏只回真假。
        alignas(16) uint8_t rs[game::kPdxStringSize];
        game::pdx_string_make(rs, "");
        bool ok = sell ? G.can_sell(market, c + 0x20, lots, rs) : G.can_buy(market, c + 0x20, lots, rs);
        char why[300] = "";
        game::pdx_string_plain(rs, why, sizeof why);
        game::pdx_string_free(rs);
        if (!ok) {
            snprintf(msg, cap, "game refuses: %s %d lot(s) of %.*s (%.0f units): %s", sell ? "sell" : "buy", lots,
                     static_cast<int>(klen), key, lots * lot,
                     why[0] ? why
                             : "(no reason text) resource not tradable for us here — on the Internal Market a strategic resource "
                               "seems to unlock only once we produce it (positive monthly income), see CLAUDE.md");
            return 0;
        }
        // 报价：游戏自己的 sub_a04f20（买入检查里就是用它算总价再和贸易值比）。
        char q[200] = "";
        if (G.price) {
            alignas(16) int64_t out[8] = {};
            int64_t amount = static_cast<int64_t>(lots) * *reinterpret_cast<int64_t*>(res + 0x190);
            // 最后一个参数 = 是否计入市场手续费（30%）。【已验证】买：报价 145.60 = 实扣 145.60；卖：标志 1 报 69.58 / 69.16，
            // 实得都是 69.00（卖出所得似乎向下取整到整数）；标志 0 是不扣手续费的毛价（99.40 / 98.80），不用。
            G.price(market, out, amount, c + 0x20, 1);
            double total = out[0] / 100000.0;
            snprintf(q, sizeof q, "; %s %.2f trade%s (%.3f per unit, incl. market fee)", sell ? "gain" : "cost", total,
                     sell ? " (actual gain may round down to a whole number)" : "", lots * lot > 0 ? total / (lots * lot) : 0.0);
        }
        if (dry) {
            snprintf(msg, cap, "game accepts: %s %d lot(s) of %.*s (%.0f units)%s", sell ? "sell" : "buy", lots,
                     static_cast<int>(klen), key, lots * lot, q);
            return 1;
        }
        void* heap = nullptr;
        if (sell) {
            heap = G.clone_sell(c);  // 界面卖出分支用 sub_cf5c20 复制到堆
        } else {
            heap = G.alloc(0x40);    // 界面买入分支手动分配 0x40 字节再逐字段复制
            memcpy(heap, c, 0x40);
        }
        G.post(heap, 0);
        snprintf(msg, cap, "%s %d lot(s) of %.*s (%.0f units) posted%s", sell ? "sell" : "buy", lots, static_cast<int>(klen),
                 key, lots * lot, q);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(msg, cap, "exception 0x%08lX", GetExceptionCode());
        return -1;
    }
}

}  // namespace

bool init(void* alloc, void* post, void** resource_db) {
    using namespace sig;
    G.alloc = reinterpret_cast<AllocFn>(alloc);
    G.post = reinterpret_cast<PostFn>(post);
    G.resource_db = resource_db;
    if (uint8_t* b = find_one("MarketBuy", kMarketBuy)) {
        G.player_mgr = reinterpret_cast<void**>(scan::rel32(b + kMbPlayerMgr));
        G.buy_vtbl = scan::rel32(b + kMbVtbl);
        G.ref_vtbl = scan::rel32(b + kMbRefVtbl);
        G.can_buy = reinterpret_cast<CheckFn>(scan::rel32(b + kMbCheck));
        // sub_a05790 +0xa4：call sub_a04f20（先核对字节：E8 call，前面是 mov byte [rsp+20h],1 / mov r9,rbx / lea rdx,[rsp+30h] / mov rcx,rbp）
        auto* f = reinterpret_cast<uint8_t*>(G.can_buy);
        static const uint8_t expect[] = {0xC6, 0x44, 0x24, 0x20, 0x01, 0x4C, 0x8B, 0xCB, 0x48, 0x8D, 0x54, 0x24, 0x30, 0x48, 0x8B, 0xCD, 0xE8};
        if (memcmp(f + 0x94, expect, sizeof expect) == 0) G.price = reinterpret_cast<PriceFn>(scan::rel32(f + 0xa5));
        bridge::log::write("market price function: %s", G.price ? "resolved" : "NOT resolved (bytes differ)");
    }
    if (uint8_t* s = find_one("MarketSell", kMarketSell)) {
        G.sell_vtbl = scan::rel32(s + kMsVtbl);
        G.can_sell = reinterpret_cast<CheckFn>(scan::rel32(s + kMsCheck));
        G.clone_sell = reinterpret_cast<CloneFn>(scan::rel32(s + kMsClone));
    }
    g_ready = G.alloc && G.post && G.resource_db && G.player_mgr && G.buy_vtbl && G.sell_vtbl && G.ref_vtbl && G.can_buy &&
              G.can_sell && G.clone_sell;
    bridge::log::write("market ready: %d", g_ready);
    return g_ready;
}

bool trade(const std::string& resource, int lots, bool sell, bool dry, std::string& out) {
    if (!g_ready) { out = "market not available (signature missing)"; return false; }
    if (lots <= 0 || lots > 1000) { out = "lots must be 1..1000"; return false; }
    char msg[400];
    uint64_t before = commands::enqueue_count();
    int rc = trade_raw(resource.c_str(), resource.size(), lots, sell, actions::player_country_id(), dry, msg, sizeof msg);
    if (rc == 1 && !dry) {
        const void* want = sell ? G.sell_vtbl : G.buy_vtbl;
        if (!(commands::enqueue_count() != before && commands::last_enqueued_vtbl() == want)) {
            snprintf(msg, sizeof msg, "posted but the game did not enqueue it");
            rc = 0;
        }
        bridge::log::write("market %s %d x %s -> rc=%d %s", sell ? "sell" : "buy", lots, resource.c_str(), rc, msg);
    }
    out = msg;
    return rc == 1;
}

}  // namespace bridge::market
