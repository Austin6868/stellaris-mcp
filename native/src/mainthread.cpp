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
// 子类化过的全部窗口和各自的原窗口过程（2026-12-02）：游戏启动时会先后出现两个 SDL_app 窗口（日志每次都有两行 "subclassed"），
// 原来只记最后一个，卸载时只还原它；前一个窗口若还活着（或被别人在我们之上再子类化），旧核心卸载后它的消息会调进已释放的代码
// ——2026-12-02 00:48 游戏运行中热更换崩溃（调用地址 0、栈顶旧核心）的嫌疑。现在全部记下、逐个还原，还原不了就报"不安全"让加载器保留旧核心。
struct Subclassed {
    HWND hwnd;
    WNDPROC orig;
};
Subclassed g_all[8];
int g_nall = 0;

WNDPROC orig_for(HWND h) {
    for (int i = 0; i < g_nall; ++i)
        if (g_all[i].hwnd == h) return g_all[i].orig;
    return g_orig_proc;
}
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

// ---- window grips (2026-12-14) ----
// In the side layout the game window has no caption and no frame (tools/window_layout.py strips them and sets the
// window property below). While Alt is held the whole window acts as a caption (drag = move) and a band along its
// edges as a resize border; without Alt nothing changes for the game. SDL pins a non-resizable window to its own
// size, so for a window with the property WM_GETMINMAXINFO / WM_WINDOWPOSCHANGING bypass SDL's window procedure.
// The game follows the new size by itself (it re-lays out its UI on SDL's resize event; verified on 4.6.2).
const wchar_t kGripProp[] = L"stellaris_mcp_grips";
const int kGripBand = 16;
const LONG kMinTrackW = 1280;
const LONG kMinTrackH = 720;

bool grips_on(HWND hwnd) { return GetPropW(hwnd, kGripProp) != nullptr; }

LRESULT grip_hit(HWND hwnd, LPARAM lp) {
    RECT r{};
    if (!GetWindowRect(hwnd, &r)) return HTCLIENT;
    const int x = static_cast<short>(LOWORD(lp));
    const int y = static_cast<short>(HIWORD(lp));
    const bool left = x < r.left + kGripBand;
    const bool right = x >= r.right - kGripBand;
    const bool top = y < r.top + kGripBand;
    const bool bottom = y >= r.bottom - kGripBand;
    if (top) return left ? HTTOPLEFT : right ? HTTOPRIGHT : HTTOP;
    if (bottom) return left ? HTBOTTOMLEFT : right ? HTBOTTOMRIGHT : HTBOTTOM;
    if (left) return HTLEFT;
    if (right) return HTRIGHT;
    return HTCAPTION;
}

LRESULT CALLBACK subclass_proc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    if (msg == g_msg && g_msg != 0) {
        drain();
        return 0;
    }
    switch (msg) {
        case WM_NCHITTEST:
            if ((GetAsyncKeyState(VK_MENU) & 0x8000) && grips_on(hwnd)) return grip_hit(hwnd, lp);
            break;
        case WM_GETMINMAXINFO:
            if (grips_on(hwnd)) {
                DefWindowProcW(hwnd, msg, wp, lp);
                auto* info = reinterpret_cast<MINMAXINFO*>(lp);
                info->ptMinTrackSize.x = kMinTrackW;
                info->ptMinTrackSize.y = kMinTrackH;
                return 0;
            }
            break;
        case WM_WINDOWPOSCHANGING:
            if (grips_on(hwnd)) return DefWindowProcW(hwnd, msg, wp, lp);
            break;
        default:
            break;
    }
    return CallWindowProcW(orig_for(hwnd), hwnd, msg, wp, lp);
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
    bool known = false;
    for (int i = 0; i < g_nall; ++i)
        if (g_all[i].hwnd == ctx.found) { g_all[i].orig = prev; known = true; }
    if (!known && g_nall < 8) g_all[g_nall++] = {ctx.found, prev};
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
    if (g_nall == 0 && g_hwnd) g_all[g_nall++] = {g_hwnd, g_orig_proc};
    bool safe = true;
    for (int i = 0; i < g_nall; ++i) {
        HWND h = g_all[i].hwnd;
        if (!IsWindow(h)) continue;  // 窗口已销毁：没有东西会再调我们
        auto cur = reinterpret_cast<WNDPROC>(GetWindowLongPtrW(h, GWLP_WNDPROC));
        if (cur == &subclass_proc) {
            SetWindowLongPtrW(h, GWLP_WNDPROC, reinterpret_cast<LONG_PTR>(g_all[i].orig));
            bridge::log::write("game window %p unsubclassed", h);
        } else {
            // 别人在我们之上又子类化了：它会把消息转给 subclass_proc，不能卸载旧核心
            bridge::log::write("ERROR: window %p proc was re-subclassed by someone else (cur %p); keeping this core loaded", h, cur);
            safe = false;
        }
    }
    if (safe) {
        g_nall = 0;
        g_hwnd = nullptr;
    }
    return safe;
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
