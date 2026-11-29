// 转发正确性测试：proxy_test.exe <代理 version.dll 路径> [要读版本信息的文件...]
// 对每个文件，分别通过代理 DLL 和系统 version.dll 读 VS_FIXEDFILEINFO，结果必须完全一致。
#include <windows.h>

#include <cstdio>
#include <cstring>
#include <vector>

using SizeW = DWORD(WINAPI*)(LPCWSTR, LPDWORD);
using InfoW = BOOL(WINAPI*)(LPCWSTR, DWORD, DWORD, LPVOID);
using QueryW = BOOL(WINAPI*)(LPCVOID, LPCWSTR, LPVOID*, PUINT);
using LangW = DWORD(WINAPI*)(DWORD, LPWSTR, DWORD);

struct Api {
    SizeW size;
    InfoW info;
    QueryW query;
    LangW lang;
};

static bool load_api(HMODULE m, Api& a) {
    a.size = reinterpret_cast<SizeW>(GetProcAddress(m, "GetFileVersionInfoSizeW"));
    a.info = reinterpret_cast<InfoW>(GetProcAddress(m, "GetFileVersionInfoW"));
    a.query = reinterpret_cast<QueryW>(GetProcAddress(m, "VerQueryValueW"));
    a.lang = reinterpret_cast<LangW>(GetProcAddress(m, "VerLanguageNameW"));
    return a.size && a.info && a.query && a.lang;
}

static bool fixed_info(const Api& a, const wchar_t* file, VS_FIXEDFILEINFO& out, DWORD& size) {
    DWORD dummy = 0;
    size = a.size(file, &dummy);
    if (!size) return false;
    std::vector<unsigned char> buf(size);
    if (!a.info(file, 0, size, buf.data())) return false;
    void* p = nullptr;
    UINT len = 0;
    if (!a.query(buf.data(), L"\\", &p, &len) || len < sizeof(VS_FIXEDFILEINFO)) return false;
    memcpy(&out, p, sizeof out);
    return true;
}

int wmain(int argc, wchar_t** argv) {
    if (argc < 2) {
        fwprintf(stderr, L"usage: proxy_test <proxy version.dll> [files...]\n");
        return 2;
    }
    HMODULE proxy = LoadLibraryW(argv[1]);
    if (!proxy) {
        fwprintf(stderr, L"FAIL: LoadLibrary proxy %ls, err=%lu\n", argv[1], GetLastError());
        return 1;
    }
    wchar_t sys_path[MAX_PATH];
    GetSystemDirectoryW(sys_path, MAX_PATH);
    wcscat_s(sys_path, L"\\version.dll");
    HMODULE sys = LoadLibraryW(sys_path);
    if (!sys || sys == proxy) {
        fwprintf(stderr, L"FAIL: system version.dll not loaded separately (sys=%p proxy=%p)\n", sys, proxy);
        return 1;
    }

    // 导出表完整性：17 个名字都要在
    const char* names[] = {"GetFileVersionInfoA", "GetFileVersionInfoByHandle", "GetFileVersionInfoExA",
                           "GetFileVersionInfoExW", "GetFileVersionInfoSizeA", "GetFileVersionInfoSizeExA",
                           "GetFileVersionInfoSizeExW", "GetFileVersionInfoSizeW", "GetFileVersionInfoW",
                           "VerFindFileA", "VerFindFileW", "VerInstallFileA", "VerInstallFileW",
                           "VerLanguageNameA", "VerLanguageNameW", "VerQueryValueA", "VerQueryValueW"};
    int fails = 0;
    for (const char* n : names) {
        if (!GetProcAddress(proxy, n)) {
            printf("FAIL: proxy missing export %s\n", n);
            ++fails;
        }
    }

    Api pa{}, sa{};
    if (!load_api(proxy, pa) || !load_api(sys, sa)) {
        printf("FAIL: could not resolve API\n");
        return 1;
    }

    wchar_t lp[64] = {}, ls[64] = {};
    pa.lang(0x0409, lp, 64);
    sa.lang(0x0409, ls, 64);
    if (wcscmp(lp, ls) != 0) {
        printf("FAIL: VerLanguageNameW mismatch\n");
        ++fails;
    } else {
        wprintf(L"ok   VerLanguageNameW(0x409) = %ls\n", lp);
    }

    for (int i = 2; i < argc; ++i) {
        VS_FIXEDFILEINFO fp{}, fs{};
        DWORD szp = 0, szs = 0;
        bool okp = fixed_info(pa, argv[i], fp, szp);
        bool oks = fixed_info(sa, argv[i], fs, szs);
        if (okp != oks || szp != szs || (okp && memcmp(&fp, &fs, sizeof fp) != 0)) {
            wprintf(L"FAIL %ls (proxy ok=%d size=%lu, system ok=%d size=%lu)\n", argv[i], okp, szp, oks, szs);
            ++fails;
        } else if (okp) {
            wprintf(L"ok   %ls  version %u.%u.%u.%u\n", argv[i], HIWORD(fp.dwFileVersionMS),
                    LOWORD(fp.dwFileVersionMS), HIWORD(fp.dwFileVersionLS), LOWORD(fp.dwFileVersionLS));
        } else {
            wprintf(L"ok   %ls  (no version info on both sides)\n", argv[i]);
        }
    }
    printf(fails ? "RESULT: %d failure(s)\n" : "RESULT: all passed\n", fails);
    return fails ? 1 : 0;
}
