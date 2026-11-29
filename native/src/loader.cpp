// M4：加载器 version.dll（尽量不再改动）。职责：
//   1) 把 version.dll 的全部导出转发给 System32 里的真 version.dll（M1）；
//   2) 在游戏进程里加载核心 bridge_core.dll——先复制成 bridge_core.live<tick>.dll 再加载，原文件随时可被覆盖；
//   3) 热更换：核心经 LoaderApi::request_reload 请求 → 本加载器在自己的线程里 shutdown 旧核心 → FreeLibrary → 加载新核心。
// 全部游戏相关逻辑都在核心里；改核心不用重启游戏。只有本文件 / proxy_stubs.asm / version.def 变了才需要重启。
#include <windows.h>

#include <cstdio>

#include "loader_api.h"
#include "log.h"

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

// ---------------- 核心管理 ----------------
static wchar_t g_dir[MAX_PATH] = {};        // 游戏目录（= 本 DLL 所在目录）
static HMODULE g_core = nullptr;
static wchar_t g_core_path[MAX_PATH] = {};  // 当前加载的临时副本
static bridge::CoreShutdownFn g_core_shutdown = nullptr;
static volatile LONG g_reloading = 0;
static bridge::LoaderApi g_api = {};
static const char kLoaderBuild[] = __DATE__ " " __TIME__;

static void request_reload();

static void cleanup_old_copies() {
    wchar_t pat[MAX_PATH];
    swprintf_s(pat, L"%s\\bridge_core.live*.dll", g_dir);
    WIN32_FIND_DATAW fd;
    HANDLE h = FindFirstFileW(pat, &fd);
    if (h == INVALID_HANDLE_VALUE) return;
    do {
        wchar_t full[MAX_PATH];
        swprintf_s(full, L"%s\\%s", g_dir, fd.cFileName);
        if (_wcsicmp(full, g_core_path) != 0) DeleteFileW(full);  // 正在用的删不掉，忽略
    } while (FindNextFileW(h, &fd));
    FindClose(h);
}

static bool load_core() {
    wchar_t src[MAX_PATH], dst[MAX_PATH];
    swprintf_s(src, L"%s\\bridge_core.dll", g_dir);
    swprintf_s(dst, L"%s\\bridge_core.live%llu.dll", g_dir, static_cast<unsigned long long>(GetTickCount64()));
    if (!CopyFileW(src, dst, FALSE)) {
        bridge::log::write("loader: copy %ls -> %ls failed (GetLastError=%lu)", src, dst, GetLastError());
        return false;
    }
    HMODULE m = LoadLibraryW(dst);
    if (!m) {
        bridge::log::write("loader: LoadLibrary(%ls) failed (GetLastError=%lu)", dst, GetLastError());
        DeleteFileW(dst);
        return false;
    }
    auto init = reinterpret_cast<bridge::CoreInitFn>(GetProcAddress(m, "bridge_core_init"));
    auto shut = reinterpret_cast<bridge::CoreShutdownFn>(GetProcAddress(m, "bridge_core_shutdown"));
    if (!init || !shut) {
        bridge::log::write("loader: %ls lacks bridge_core_init/shutdown exports", dst);
        FreeLibrary(m);
        DeleteFileW(dst);
        return false;
    }
    g_core = m;
    g_core_shutdown = shut;
    wcscpy_s(g_core_path, dst);
    int rc = init(&g_api);
    bridge::log::write("loader: core %ls loaded, init rc=%d", dst, rc);
    return rc == 1;
}

static DWORD WINAPI reload_thread(LPVOID) {
    bridge::log::write("loader: ---- reload begin ----");
    if (g_core) {
        int safe = g_core_shutdown ? g_core_shutdown() : 0;
        Sleep(300);  // 让主线程彻底离开旧核心代码（窗口过程刚还原，可能还在返回途中）
        if (safe) {
            FreeLibrary(g_core);
            DeleteFileW(g_core_path);
            bridge::log::write("loader: old core unloaded");
        } else {
            bridge::log::write("loader: old core NOT unloaded (unsafe); leaking it and loading the new one anyway");
        }
        g_core = nullptr;
        g_core_shutdown = nullptr;
        g_core_path[0] = L'\0';
    }
    bool ok = load_core();
    cleanup_old_copies();
    bridge::log::write("loader: ---- reload %s ----", ok ? "done" : "FAILED (no core running; fix bridge_core.dll and reload again)");
    InterlockedExchange(&g_reloading, 0);
    return 0;
}

static void request_reload() {
    if (InterlockedCompareExchange(&g_reloading, 1, 0) != 0) return;  // 已在热更换中
    HANDLE t = CreateThread(nullptr, 0, reload_thread, nullptr, 0, nullptr);
    if (t) {
        CloseHandle(t);
    } else {
        InterlockedExchange(&g_reloading, 0);
    }
}

BOOL APIENTRY DllMain(HMODULE module, DWORD reason, LPVOID reserved) {
    switch (reason) {
        case DLL_PROCESS_ATTACH: {
            DisableThreadLibraryCalls(module);
            bridge::log::init(module);
            wchar_t exe[MAX_PATH] = {};
            GetModuleFileNameW(nullptr, exe, MAX_PATH);
            bridge::log::write("==== mcp_bridge M4 loader attached (built %s) into %ls", kLoaderBuild, exe);
            if (!load_real_version_dll()) {
                // 真 DLL 都加载不了，宁可让游戏启动失败也不要带着空跳板跑
                return FALSE;
            }
            // 只在游戏本体里加载核心（proxy_test.exe 之类的测试进程里没有这些特征码）
            if (_wcsicmp(wcsrchr(exe, L'\\') ? wcsrchr(exe, L'\\') + 1 : exe, L"stellaris.exe") == 0) {
                GetModuleFileNameW(module, g_dir, MAX_PATH);
                if (wchar_t* slash = wcsrchr(g_dir, L'\\')) *slash = L'\0';
                // 【已验证 M2】加载本 DLL 的线程 = 游戏主线程 = 控制台执行线程
                g_api = {bridge::kLoaderAbi, GetCurrentThreadId(), &request_reload, kLoaderBuild};
                cleanup_old_copies();
                if (!load_core()) bridge::log::write("loader: no core running (proxy keeps forwarding only)");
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
