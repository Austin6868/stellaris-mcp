#include "mainthread.h"

#include <windows.h>

#include <atomic>
#include <chrono>
#include <condition_variable>
#include <deque>
#include <functional>
#include <memory>
#include <mutex>

#include "game.h"
#include "log.h"

namespace bridge::mainthread {
namespace {

struct Request {
    std::string line;
    std::function<bool(std::string&)> task;  // 非空时执行它而不是控制台命令（返回值 = 游戏是否接受，输出写进参数）
    std::mutex m;
    std::condition_variable cv;
    bool done = false;
    bool started = false;    // 主线程已取走并开始执行（此后不能再作废）
    bool cancelled = false;  // IPC 端超时后置位，主线程看到就跳过
    Result result;
};

std::mutex g_qm;
std::deque<std::shared_ptr<Request>> g_queue;

DWORD g_main_tid = 0;
std::atomic<bool> g_stopping{false};  // M4 热更换：停止中不再接管窗口、不再接新请求
HWND g_hwnd = nullptr;
WNDPROC g_orig_proc = nullptr;
UINT g_msg = 0;  // RegisterWindowMessage 得到的私有消息号

// ---- 主线程侧 ----
void run_one(Request& r) {
    if (r.task) {
        std::string out;
        bool accepted = r.task(out);  // 任务自己负责 SEH 保护
        std::lock_guard lk(r.m);
        r.result.executed = true;
        r.result.game_ok = accepted;
        r.result.output = out;
        r.result.tid = GetCurrentThreadId();
        r.done = true;
        r.cv.notify_all();
        return;
    }
    static char text[65536];  // 只在主线程用；help 等命令的输出可能很长（原 2048 会截断）
    bool game_ok = false;
    bool called = game::exec_line(r.line.c_str(), text, sizeof text, &game_ok);
    std::lock_guard lk(r.m);
    r.result.executed = called;
    r.result.game_ok = game_ok;
    r.result.output = called ? text : "";
    if (!called) r.result.error = "exception or hook not ready (see mcp_bridge.log)";
    r.result.tid = GetCurrentThreadId();
    r.done = true;
    r.cv.notify_all();
}

void drain() {
    for (;;) {
        std::shared_ptr<Request> r;
        {
            std::lock_guard lk(g_qm);
            if (g_queue.empty()) return;
            r = g_queue.front();
            g_queue.pop_front();
        }
        {
            std::lock_guard lk(r->m);
            if (r->cancelled) continue;  // 已超时作废：绝不迟到执行
            r->started = true;
        }
        run_one(*r);
    }
}

LRESULT CALLBACK subclass_proc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    if (msg == g_msg && g_msg != 0) {
        drain();
        return 0;
    }
    return CallWindowProcW(g_orig_proc, hwnd, msg, wp, lp);
}

struct FindCtx {
    DWORD pid;
    HWND found;
};

BOOL CALLBACK enum_cb(HWND hwnd, LPARAM lp) {
    auto* ctx = reinterpret_cast<FindCtx*>(lp);
    DWORD pid = 0;
    GetWindowThreadProcessId(hwnd, &pid);
    if (pid != ctx->pid || !IsWindowVisible(hwnd) || GetWindow(hwnd, GW_OWNER) != nullptr) return TRUE;
    wchar_t cls[64] = {};
    GetClassNameW(hwnd, cls, 64);
    if (wcscmp(cls, L"SDL_app") != 0) return TRUE;  // 【已验证】群星主窗口类名 SDL_app
    ctx->found = hwnd;
    return FALSE;
}

}  // namespace

void set_main_thread_id(unsigned long tid) { g_main_tid = tid; }
unsigned long main_thread_id() { return g_main_tid; }

bool ensure_installed() {
    if (g_stopping) return false;
    if (g_hwnd && IsWindow(g_hwnd) &&
        reinterpret_cast<WNDPROC>(GetWindowLongPtrW(g_hwnd, GWLP_WNDPROC)) == &subclass_proc) {
        return true;
    }
    if (!g_msg) g_msg = RegisterWindowMessageW(L"stellaris_mcp_bridge_exec");
    FindCtx ctx{GetCurrentProcessId(), nullptr};
    EnumWindows(enum_cb, reinterpret_cast<LPARAM>(&ctx));
    if (!ctx.found) return false;

    DWORD owner = GetWindowThreadProcessId(ctx.found, nullptr);
    if (owner != g_main_tid) {
        static bool warned = false;
        if (!warned) {
            bridge::log::write("ERROR: game window %p owned by tid %lu, but main/console thread is %lu -- NOT subclassing",
                               ctx.found, owner, g_main_tid);
            warned = true;
        }
        return false;
    }
    auto prev = reinterpret_cast<WNDPROC>(
        SetWindowLongPtrW(ctx.found, GWLP_WNDPROC, reinterpret_cast<LONG_PTR>(&subclass_proc)));
    if (!prev) {
        bridge::log::write("ERROR: SetWindowLongPtr failed, GetLastError=%lu", GetLastError());
        return false;
    }
    g_orig_proc = prev;
    g_hwnd = ctx.found;
    bridge::log::write("game window %p (owner tid %lu == main tid) subclassed; private msg 0x%04X", g_hwnd, owner, g_msg);
    return true;
}

static Result submit(std::shared_ptr<Request> r, unsigned timeout_ms, bool final_task);

Result execute(const std::string& line, unsigned timeout_ms) {
    auto r = std::make_shared<Request>();
    r->line = line;
    return submit(r, timeout_ms, false);
}

Result run_task(std::function<bool(std::string&)> task, unsigned timeout_ms) {
    auto r = std::make_shared<Request>();
    r->task = std::move(task);
    return submit(r, timeout_ms, false);
}

void begin_stop() { g_stopping = true; }

Result run_final_task(std::function<bool(std::string&)> task, unsigned timeout_ms) {
    auto r = std::make_shared<Request>();
    r->task = std::move(task);
    return submit(r, timeout_ms, true);
}

bool remove_subclass() {
    if (!g_hwnd) return true;
    if (!IsWindow(g_hwnd)) {
        g_hwnd = nullptr;
        return true;
    }
    auto cur = reinterpret_cast<WNDPROC>(GetWindowLongPtrW(g_hwnd, GWLP_WNDPROC));
    if (cur != &subclass_proc) {
        bridge::log::write("ERROR: window proc was re-subclassed by someone else; cannot safely unsubclass");
        return false;
    }
    SetWindowLongPtrW(g_hwnd, GWLP_WNDPROC, reinterpret_cast<LONG_PTR>(g_orig_proc));
    bridge::log::write("game window %p unsubclassed", g_hwnd);
    g_hwnd = nullptr;
    return true;
}

void fail_pending() {
    std::deque<std::shared_ptr<Request>> q;
    {
        std::lock_guard lk(g_qm);
        q.swap(g_queue);
    }
    for (auto& r : q) {
        std::lock_guard lk(r->m);
        if (r->done) continue;
        r->cancelled = true;
        r->result.error = "bridge core is being reloaded; request cancelled (it did NOT run)";
        r->done = true;
        r->cv.notify_all();
    }
}

static Result submit(std::shared_ptr<Request> r, unsigned timeout_ms, bool final_task = false) {
    auto t0 = std::chrono::steady_clock::now();
    bool installed = final_task ? (g_hwnd && IsWindow(g_hwnd) &&
                                   reinterpret_cast<WNDPROC>(GetWindowLongPtrW(g_hwnd, GWLP_WNDPROC)) == &subclass_proc)
                                : ensure_installed();
    if (!installed) {
        r->result.error = "main-thread dispatcher not installed (game window not ready?)";
        return r->result;
    }
    {
        std::lock_guard lk(g_qm);
        g_queue.push_back(r);
    }
    PostMessageW(g_hwnd, g_msg, 0, 0);

    std::unique_lock lk(r->m);
    bool ok = r->cv.wait_for(lk, std::chrono::milliseconds(timeout_ms), [&] { return r->done; });
    if (!ok) {
        if (r->started) {
            // 主线程已经在执行了：不能作废，等它做完（否则会出现"实际执行了却报超时"）
            r->cv.wait(lk, [&] { return r->done; });
        } else {
            r->cancelled = true;
            r->result.error = "timeout: main thread did not pick up the request (game busy / loading?); request cancelled, it will NOT run later";
        }
    }
    r->result.wait_ms =
        std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t0).count();
    return r->result;
}

}  // namespace bridge::mainthread
