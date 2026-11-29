#pragma once
// M4：加载器（version.dll）与核心（bridge_core.dll）之间的接口。ABI 变了要改 kAbi，两边一起换。
#include <cstdint>

namespace bridge {

constexpr uint32_t kLoaderAbi = 1;

struct LoaderApi {
    uint32_t abi;                // = kLoaderAbi
    unsigned long main_tid;      // 加载 version.dll 的线程 = 游戏主线程（M2 验证）
    void (*request_reload)();    // 异步：停掉当前核心、加载新核心（reload_core 操作调用）
    const char* loader_build;    // 加载器编译时间
};

// 核心导出（extern "C"）：
//   int bridge_core_init(const LoaderApi*);   // 1 = 成功
//   int bridge_core_shutdown();               // 1 = 可以安全 FreeLibrary；0 = 有线程没停下 / 窗口被别人再次子类化，不要卸载
using CoreInitFn = int (*)(const LoaderApi*);
using CoreShutdownFn = int (*)();

}  // namespace bridge
