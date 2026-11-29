// M1：代理 version.dll。
// 职责只有两件：1) 把 version.dll 的全部导出转发给 System32 里的真 version.dll；2) 写日志证明被加载了。
// 不做任何 hook，不碰游戏内存。M2 起才在这里加特征码扫描和 hook（见 signatures.h）。
#include <windows.h>

#include "actions.h"
#include "commands.h"
#include "game.h"
#include "ipc.h"
#include "log.h"
#include "mainthread.h"

// 顺序必须和 proxy_stubs.asm 里的 STUB 序号一致
static const char* const kProxyNames[] = {
    "GetFileVersionInfoA",       "GetFileVersionInfoByHandle", "GetFileVersionInfoExA",
    "GetFileVersionInfoExW",     "GetFileVersionInfoSizeA",    "GetFileVersionInfoSizeExA",
    "GetFileVersionInfoSizeExW", "GetFileVersionInfoSizeW",    "GetFileVersionInfoW",
    "VerFindFileA",              "VerFindFileW",               "VerInstallFileA",
    "VerInstallFileW",           "VerQueryValueA",             "VerQueryValueW",
};
constexpr size_t kProxyCount = sizeof(kProxyNames) / sizeof(kProxyNames[0]);

extern "C" void* g_real[kProxyCount] = {};

static HMODULE g_real_module = nullptr;

// 找不到真函数时的兜底：返回 FALSE/0 并设置错误码，而不是跳到空指针崩掉
extern "C" static unsigned long long missing_export() {
    SetLastError(ERROR_PROC_NOT_FOUND);
    return 0;
}

static bool load_real_version_dll() {
    wchar_t path[MAX_PATH];
    UINT n = GetSystemDirectoryW(path, MAX_PATH);
    if (n == 0 || n + 13 >= MAX_PATH) return false;
    wcscat_s(path, L"\\version.dll");
    // 注意：在 DllMain 里 LoadLibrary 不是微软推荐做法；真 version.dll 只依赖 kernel32/ntdll（已加载），
    // 实践中各类代理 DLL 都这么做。若将来出现加载死锁，再改成首次调用时懒加载。
    g_real_module = LoadLibraryW(path);
    if (!g_real_module) {
        bridge::log::write("ERROR: LoadLibrary(%ls) failed, GetLastError=%lu", path, GetLastError());
        return false;
    }
    int missing = 0;
    for (size_t i = 0; i < kProxyCount; ++i) {
        FARPROC p = GetProcAddress(g_real_module, kProxyNames[i]);
        if (!p) {
            ++missing;
            bridge::log::write("WARN: real version.dll has no export %s", kProxyNames[i]);
            g_real[i] = reinterpret_cast<void*>(&missing_export);
        } else {
            g_real[i] = reinterpret_cast<void*>(p);
        }
    }
    bridge::log::write("real version.dll loaded from %ls, %zu/%zu exports resolved", path,
                       kProxyCount - missing, kProxyCount);
    return true;
}

BOOL APIENTRY DllMain(HMODULE module, DWORD reason, LPVOID reserved) {
    switch (reason) {
        case DLL_PROCESS_ATTACH: {
            DisableThreadLibraryCalls(module);
            bridge::log::init(module);
            wchar_t exe[MAX_PATH] = {};
            GetModuleFileNameW(nullptr, exe, MAX_PATH);
            bridge::log::write("==== mcp_bridge M3.2 attached (built %s %s) into %ls", __DATE__, __TIME__, exe);
            if (!load_real_version_dll()) {
                // 真 DLL 都加载不了，宁可让游戏启动失败也不要带着空跳板跑
                return FALSE;
            }
            // 只在游戏本体里挂钩子、开管道（proxy_test.exe 之类的测试进程里没有这些特征码）
            if (_wcsicmp(wcsrchr(exe, L'\\') ? wcsrchr(exe, L'\\') + 1 : exe, L"stellaris.exe") == 0) {
                // 【已验证 M2】加载本 DLL 的线程 = 游戏主线程 = 控制台执行线程
                bridge::mainthread::set_main_thread_id(GetCurrentThreadId());
                if (bridge::game::init()) {
                    if (!bridge::commands::init()) bridge::log::write("command recorder disabled (EnqueueCommand not hooked)");
                    bridge::actions::init();
                    bridge::ipc::start();
                } else {
                    bridge::log::write("game init failed; proxy keeps forwarding only, no IPC");
                }
            }
            break;
        }
        case DLL_PROCESS_DETACH:
            // reserved != NULL 表示进程正在退出（正常退出走这里）；NULL 表示被 FreeLibrary 卸载
            bridge::log::write("==== mcp_bridge detached (%s)", reserved ? "process exit" : "FreeLibrary");
            if (!reserved && g_real_module) FreeLibrary(g_real_module);
            break;
    }
    return TRUE;
}
