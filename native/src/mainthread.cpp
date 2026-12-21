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
// window property below). While Alt is held the whole window acts as a caption (drag = move); without Alt nothing
// changes for the game. There is deliberately no resize border: the game keeps the back buffer it was launched
// with, a window resized from outside only gets a stretched picture while the mouse hit-testing stays in
// back-buffer pixels (found 2026-12-14: clicks landed beside the buttons). A new size = restart with new settings.
// SDL pins a non-resizable window in WM_WINDOWPOSCHANGING (it answers with the size of a captioned window), so for
// a window with the property that message bypasses SDL's window procedure.
const wchar_t kGripProp[] = L"stellaris_mcp_grips";

bool grips_on(HWND hwnd) { return GetPropW(hwnd, kGripProp) != nullptr; }

// ---- mouse parking (2026-12-18) ----
// SDL answers WM_MOUSELEAVE by setting its mouse position to the real cursor clamped to the window, which is a point
// on the window edge, and the game edge-scrolls on that position for as long as the cursor stays away, also while the
// window is in the background (measured: the galaxy map slid to its corner in 5 s, every time the cursor went to
// the chat on the right and after every posted click, when the parked cursor jumps back). So after SDL has handled a
// leave it gets one more mouse position, the middle of the window. SDL then asks for leave tracking again, Windows
// answers at once with another WM_MOUSELEAVE because the cursor is not there, and that one is dropped.
// Main thread only (window procedure).
// 2026-12-21: the middle of the window made the game hover whatever map object lay there (a country tooltip stayed
// up with nobody touching the game). The park point is on the top bar instead (interface/main.gui "topbar": full
// width, 36 px high, a background that blocks the map, no tooltip), in the empty stretch between the resources
// (left, end near x 1040) and the clock / pause widgets (right 226 px), clear of the 3 px edge-scroll border
// (EDGE_SCROLLING_PIXELS). A window too narrow for that gap keeps the middle.
constexpr int kParkY = 18;
constexpr int kParkFromRight = 300;
constexpr int kResourcesEnd = 1100;
bool g_mouse_parked = false;    // SDL holds our parked position
bool g_leave_tracked = false;   // we asked Windows for the next WM_MOUSELEAVE

void park_mouse(HWND hwnd) {
    RECT rc{};
    if (!GetClientRect(hwnd, &rc) || rc.right <= 0 || rc.bottom <= 0) return;
    int x = rc.right - kParkFromRight, y = kParkY;
    if (x < kResourcesEnd || rc.bottom <= 2 * kParkY) {
        x = rc.right / 2;
        y = rc.bottom / 2;
    }
    g_mouse_parked = true;
    CallWindowProcW(orig_for(hwnd), hwnd, WM_MOUSEMOVE, 0, MAKELPARAM(x, y));
}

bool mouse_button_down() {
    return ((GetKeyState(VK_LBUTTON) | GetKeyState(VK_RBUTTON) | GetKeyState(VK_MBUTTON)) & 0x8000) != 0;
}

LRESULT CALLBACK subclass_proc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    if (msg == g_msg && g_msg != 0) {
        drain();
        return 0;
    }
    switch (msg) {
        case WM_NCHITTEST:
            if ((GetAsyncKeyState(VK_MENU) & 0x8000) && grips_on(hwnd)) return HTCAPTION;
            break;
        case WM_WINDOWPOSCHANGING:
            if (grips_on(hwnd)) return DefWindowProcW(hwnd, msg, wp, lp);
            break;
        case WM_MOUSEMOVE:
            // a real move (or a posted click, whose cursor is parked on the point): SDL tracks the mouse again. SDL
            // believes it is still tracking after a dropped leave, so the request for the next leave is ours.
            g_mouse_parked = false;
            if (!g_leave_tracked) {
                TRACKMOUSEEVENT t{sizeof t, TME_LEAVE, hwnd, 0};
                g_leave_tracked = TrackMouseEvent(&t) != 0;
            }
            break;
        case WM_MOUSELEAVE: {
            g_leave_tracked = false;
            if (g_mouse_parked) return 0;      // the echo of park_mouse
            if (mouse_button_down()) break;    // a drag that left the window: SDL's own handling
            LRESULT r = CallWindowProcW(orig_for(hwnd), hwnd, msg, wp, lp);
            park_mouse(hwnd);
            return r;
        }
        default:
            break;
    }
    return CallWindowProcW(orig_for(hwnd), hwnd, msg, wp, lp);
}

struct FindCtx {
    DWORD pid;
    HWND found;
    HWND hidden;  // the dock hides the game while the user is in another program
};

BOOL CALLBACK enum_cb(HWND hwnd, LPARAM lp) {
    auto* ctx = reinterpret_cast<FindCtx*>(lp);
    DWORD pid = 0;
    GetWindowThreadProcessId(hwnd, &pid);
    if (pid != ctx->pid || GetWindow(hwnd, GW_OWNER) != nullptr) return TRUE;
    wchar_t cls[64] = {};
    GetClassNameW(hwnd, cls, 64);
    if (wcscmp(cls, L"SDL_app") != 0) return TRUE;  // 【已验证】群星主窗口类名 SDL_app
    if (!IsWindowVisible(hwnd)) {
        ctx->hidden = hwnd;
        return TRUE;
    }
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
    FindCtx ctx{GetCurrentProcessId(), nullptr, nullptr};
    EnumWindows(enum_cb, reinterpret_cast<LPARAM>(&ctx));
    if (!ctx.found && ctx.hidden) {
        // At a cold start the window exists for a moment before it is shown: take a hidden one only once it has stayed hidden.
        static std::atomic<ULONGLONG> hidden_since{0};
        ULONGLONG now = GetTickCount64(), none = 0;
        hidden_since.compare_exchange_strong(none, now);
        if (now - hidden_since.load() >= 3000) ctx.found = ctx.hidden;
    }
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
    // A cursor that is already away when the subclass goes in (game start, hot reload) never produces a leave, and SDL
    // keeps the edge position it had: ask for one parking now. Posted, because this may not be the window's thread.
    POINT cur{};
    if (GetCursorPos(&cur) && WindowFromPoint(cur) != ctx.found) PostMessageW(ctx.found, WM_MOUSELEAVE, 0, 0);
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
