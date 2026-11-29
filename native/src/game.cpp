// M2：照抄游戏自己的 ConsoleExecuteString 流程（v4.6.0 RVA 0x1cd5a4a 附近，见 signatures.h），在 DLL 里执行一行控制台命令。
// 数据布局全部来自对那段代码的静态分析（2026-11-29），标【推断】的是根据读写模式推出来、尚未在运行时完整验证的部分。
#include <windows.h>

#include <atomic>
#include <cstdio>
#include <cstring>

#include "game.h"
#include "log.h"
#include "scan.h"
#include "signatures.h"

namespace bridge::game {
namespace {

// 游戏的字符串对象（0x30 字节）：+0 int kind（释放时 kind==1 表示不拥有堆内存）；+0x10 起是一个 MSVC std::string
// （16 字节 SSO 缓冲 / 堆指针，+0x20 size，+0x28 capacity，capacity>=16 表示在堆上）。
struct PdxString {
    int32_t kind;
    int32_t pad;
    uint64_t unk;
    union {
        char buf[16];
        char* ptr;
    };
    uint64_t size;
    uint64_t cap;
};
static_assert(sizeof(PdxString) == 0x30);

// 参数列表（24 字节）：虚表、数据数组、容量、个数（析构函数读 +0x14 作为个数）。
struct TokenList {
    const void* vtbl;
    PdxString* data;  // 【推断】元素就是 PdxString
    int32_t cap;
    int32_t count;
};
static_assert(sizeof(TokenList) == 0x18);

// Execute 的输出对象：+0 一个字节的状态，+8 是一个 PdxString（控制台显示的结果文本）。总长约 0x38，这里给足 0x80。
struct alignas(16) ExecResult {
    uint8_t raw[0x80];
};

using StrAssignFn = void(__fastcall*)(PdxString*, const char*, size_t);
using TokenizeFn = void(__fastcall*)(PdxString*, TokenList*, char);
using FreeFn = void(__fastcall*)(void*);
using GetManagerFn = void*(__fastcall*)();
using ExecuteFn = uint64_t(__fastcall*)(void* manager, ExecResult* out, TokenList* tokens);
using TokDtorFn = void(__fastcall*)(TokenList*);

struct Api {
    StrAssignFn str_assign = nullptr;
    const void* tok_vtbl = nullptr;
    TokenizeFn tokenize = nullptr;
    FreeFn str_free = nullptr;
    GetManagerFn get_manager = nullptr;
    ExecuteFn execute = nullptr;    // 原始入口（被我们挂了钩子）
    ExecuteFn original = nullptr;   // 跳板：调用它 = 调用未被钩住的原函数
    TokDtorFn tok_dtor = nullptr;
    FreeFn tok_free = nullptr;
} g;

uint8_t* g_base = nullptr;

uintptr_t rva(const void* p) { return reinterpret_cast<const uint8_t*>(p) - g_base; }

void str_init(PdxString* s) {
    memset(s, 0, sizeof *s);
    s->cap = 15;  // 与游戏里 movdqa rdata+0x278c8b0（{0, 15}）一致
}

const char* str_data(const PdxString* s) { return s->cap >= 16 ? s->ptr : s->buf; }

void str_release(PdxString* s) {
    if (s->cap >= 16 && s->kind != 1) g.str_free(s->ptr);
}

// 读 PdxString 的文本到 out（带异常保护）
void copy_text(const PdxString* s, char* out, size_t cap) {
    if (!out || cap == 0) return;
    out[0] = '\0';
    __try {
        size_t n = s->size;
        if (n > 65535) n = 65535;
        if (n >= cap) n = cap - 1;
        memcpy(out, str_data(s), n);
        out[n] = '\0';
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(out, cap, "<unreadable 0x%08lX>", GetExceptionCode());
    }
}

// 把参数列表拼回一行（仅用于日志；布局是【推断】，所以全程异常保护）
void join_tokens(const TokenList* t, char* out, size_t cap) {
    out[0] = '\0';
    __try {
        size_t used = 0;
        int n = t->count;
        if (n < 0 || n > 64) {
            snprintf(out, cap, "<count=%d?>", n);
            return;
        }
        for (int i = 0; i < n && used + 2 < cap; ++i) {
            const PdxString* e = &t->data[i];
            size_t len = e->size > 256 ? 256 : e->size;
            if (i) out[used++] = ' ';
            if (used + len >= cap) len = cap - used - 1;
            memcpy(out + used, str_data(e), len);
            used += len;
            out[used] = '\0';
        }
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        snprintf(out, cap, "<unreadable tokens 0x%08lX>", GetExceptionCode());
    }
}

// 真正执行的部分：不能有带析构函数的 C++ 对象（要放进 __try）
bool exec_line_raw(const char* line, ExecResult* res, char* text, size_t text_cap, bool* ok) {
    PdxString src;
    str_init(&src);
    TokenList tokens{g.tok_vtbl, nullptr, 0, 0};
    __try {
        g.str_assign(&src, line, strlen(line));
        g.tokenize(&src, &tokens, ' ');
        str_release(&src);

        void* mgr = g.get_manager();
        memset(res, 0, sizeof *res);
        g.original(mgr, res, &tokens);

        if (ok) *ok = res->raw[0] != 0;
        auto* msg = reinterpret_cast<PdxString*>(res->raw + 8);
        copy_text(msg, text, text_cap);
        str_release(msg);

        tokens.vtbl = g.tok_vtbl;
        g.tok_dtor(&tokens);
        if (tokens.data) g.tok_free(tokens.data);
        return true;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        bridge::log::write("ERROR: exception 0x%08lX while executing \"%s\"", GetExceptionCode(), line);
        return false;
    }
}

// ---- Execute 钩子 ----
uint64_t __fastcall execute_detour(void* manager, ExecResult* out, TokenList* tokens) {
    char cmd[512];
    join_tokens(tokens, cmd, sizeof cmd);
    uint64_t r = g.original(manager, out, tokens);
    char text[512];
    copy_text(reinterpret_cast<PdxString*>(out->raw + 8), text, sizeof text);
    // 只记录玩家 / 游戏自己触发的控制台命令（我们经 IPC 执行的走跳板，不经过这里）
    bridge::log::write("console exec [tid %lu]: \"%s\" -> ok=%u \"%s\"", GetCurrentThreadId(), cmd, out->raw[0], text);
    return r;
}

bool install_hook(uint8_t* target, void* detour, ExecuteFn* trampoline_out) {
    if (memcmp(target, sig::kExecutePrologue, sizeof sig::kExecutePrologue) != 0) {
        char got[64] = {};
        for (int i = 0; i < 15; ++i) snprintf(got + i * 3, 4, "%02X ", target[i]);
        bridge::log::write("ERROR: Execute prologue mismatch, hook NOT installed. got: %s", got);
        return false;
    }
    // 跳板：原 15 字节 + jmp [rip+0] → target+15
    auto* tramp = static_cast<uint8_t*>(VirtualAlloc(nullptr, 64, MEM_COMMIT | MEM_RESERVE, PAGE_EXECUTE_READWRITE));
    if (!tramp) return false;
    memcpy(tramp, target, 15);
    const uint8_t jmp_abs[6] = {0xFF, 0x25, 0, 0, 0, 0};
    memcpy(tramp + 15, jmp_abs, 6);
    uint64_t back = reinterpret_cast<uint64_t>(target + 15);
    memcpy(tramp + 21, &back, 8);

    // 原入口：jmp [rip+0] → detour，再补 1 个 nop 凑满 15 字节
    uint8_t patch[15];
    memcpy(patch, jmp_abs, 6);
    uint64_t to = reinterpret_cast<uint64_t>(detour);
    memcpy(patch + 6, &to, 8);
    patch[14] = 0x90;

    DWORD old;
    if (!VirtualProtect(target, 15, PAGE_EXECUTE_READWRITE, &old)) return false;
    memcpy(target, patch, 15);
    VirtualProtect(target, 15, old, &old);
    FlushInstructionCache(GetCurrentProcess(), target, 15);
    FlushInstructionCache(GetCurrentProcess(), tramp, 64);
    *trampoline_out = reinterpret_cast<ExecuteFn>(tramp);
    return true;
}

}  // namespace

bool init() {
    g_base = reinterpret_cast<uint8_t*>(GetModuleHandleW(nullptr));
    scan::Range text = scan::main_text();
    if (!text.begin) {
        bridge::log::write("ERROR: .text not found");
        return false;
    }
    int hits = 0;
    uint8_t* a = scan::find(text, sig::kConsoleExecAnchor, &hits);
    bridge::log::write("sig ConsoleExecAnchor: %d hit(s)%s", hits, a ? "" : " -- NOT FOUND");
    if (!a || hits != 1) {
        bridge::log::write("ERROR: anchor must match exactly once (game version changed?). M2 disabled.");
        return false;
    }
    bridge::log::write("anchor at rva 0x%llx", static_cast<unsigned long long>(rva(a)));

    g.str_assign = reinterpret_cast<StrAssignFn>(scan::rel32(a + sig::kFieldStrAssign));
    g.tok_vtbl = scan::rel32(a + sig::kFieldTokVtbl);
    g.tokenize = reinterpret_cast<TokenizeFn>(scan::rel32(a + sig::kFieldTokenize));
    g.str_free = reinterpret_cast<FreeFn>(scan::rel32(a + sig::kFieldStrFree));
    g.get_manager = reinterpret_cast<GetManagerFn>(scan::rel32(a + sig::kFieldGetManager));
    auto* exec_target = scan::rel32(a + sig::kFieldExecute);
    g.execute = reinterpret_cast<ExecuteFn>(exec_target);
    g.tok_dtor = reinterpret_cast<TokDtorFn>(scan::rel32(a + sig::kFieldTokDtor));
    g.tok_free = reinterpret_cast<FreeFn>(scan::rel32(a + sig::kFieldTokFree));

    bool cross = scan::rel32(a + sig::kFieldStrFree) == scan::rel32(a + sig::kFieldStrFree2);
    bridge::log::write(
        "resolved: str_assign=0x%llx tok_vtbl=0x%llx tokenize=0x%llx str_free=0x%llx get_manager=0x%llx "
        "execute=0x%llx tok_dtor=0x%llx tok_free=0x%llx crosscheck=%s",
        (unsigned long long)rva(g.str_assign), (unsigned long long)rva(g.tok_vtbl), (unsigned long long)rva(g.tokenize),
        (unsigned long long)rva(g.str_free), (unsigned long long)rva(g.get_manager), (unsigned long long)rva(exec_target),
        (unsigned long long)rva(g.tok_dtor), (unsigned long long)rva(g.tok_free), cross ? "ok" : "FAIL");
    if (!cross) return false;

    if (!install_hook(exec_target, reinterpret_cast<void*>(&execute_detour), &g.original)) return false;
    bridge::log::write("Execute hook installed.");
    return true;
}

void pdx_string_make(void* s, const char* text) {
    auto* p = static_cast<PdxString*>(s);
    str_init(p);
    g.str_assign(p, text, strlen(text));
}

void pdx_string_free(void* s) { str_release(static_cast<PdxString*>(s)); }

bool exec_line(const char* line, char* out_text, size_t out_cap, bool* out_ok) {
    if (!g.original) return false;
    ExecResult res;
    return exec_line_raw(line, &res, out_text, out_cap, out_ok);
}

}  // namespace bridge::game
