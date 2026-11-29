#include "log.h"

#include <windows.h>

#include <cstdarg>
#include <cstdio>
#include <cstdint>
#include <ctime>

namespace bridge::log {
namespace {
wchar_t g_path[MAX_PATH] = {};
SRWLOCK g_lock = SRWLOCK_INIT;
}  // namespace

void init(void* module_handle) {
    DWORD n = GetModuleFileNameW(static_cast<HMODULE>(module_handle), g_path, MAX_PATH);
    if (n == 0 || n >= MAX_PATH) {
        g_path[0] = L'\0';
        return;
    }
    // 把 "...\version.dll" 换成 "...\mcp_bridge.log"
    wchar_t* slash = wcsrchr(g_path, L'\\');
    if (!slash || (slash - g_path) + 16 >= MAX_PATH) {
        g_path[0] = L'\0';
        return;
    }
    wcscpy_s(slash + 1, MAX_PATH - (slash + 1 - g_path), L"mcp_bridge.log");
}

void write(const char* fmt, ...) {
    if (!g_path[0]) return;

    char msg[1024];
    va_list ap;
    va_start(ap, fmt);
    int len = vsnprintf(msg, sizeof msg, fmt, ap);
    va_end(ap);
    if (len < 0) return;
    if (len >= static_cast<int>(sizeof msg)) len = sizeof msg - 1;

    SYSTEMTIME t;
    GetLocalTime(&t);
    char line[1200];
    int n = snprintf(line, sizeof line, "%04u-%02u-%02u %02u:%02u:%02u.%03u [pid %lu tid %lu] %.*s\r\n",
                     t.wYear, t.wMonth, t.wDay, t.wHour, t.wMinute, t.wSecond, t.wMilliseconds,
                     GetCurrentProcessId(), GetCurrentThreadId(), len, msg);
    if (n <= 0) return;
    if (n >= static_cast<int>(sizeof line)) n = sizeof line - 1;

    AcquireSRWLockExclusive(&g_lock);
    HANDLE h = CreateFileW(g_path, FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr,
                           OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h != INVALID_HANDLE_VALUE) {
        DWORD written = 0;
        WriteFile(h, line, static_cast<DWORD>(n), &written, nullptr);
        CloseHandle(h);
    }
    ReleaseSRWLockExclusive(&g_lock);
}

}  // namespace bridge::log

namespace bridge::log {

extern "C" IMAGE_DOS_HEADER __ImageBase;

const char* module_build_stamp() {
    static char buf[32] = {};
    if (!buf[0]) {
        auto* base = reinterpret_cast<const uint8_t*>(&__ImageBase);
        auto* nt = reinterpret_cast<const IMAGE_NT_HEADERS*>(base + __ImageBase.e_lfanew);
        __time64_t t = nt->FileHeader.TimeDateStamp;
        tm g{};
        _gmtime64_s(&g, &t);
        strftime(buf, sizeof buf, "%Y-%m-%d %H:%M:%S", &g);
    }
    return buf;
}

}  // namespace bridge::log
