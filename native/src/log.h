#pragma once
// 极简日志：追加写到 DLL 所在目录（即游戏目录）下的 mcp_bridge.log。
// 只用 kernel32 的文件 API，可以在 DllMain 里安全调用。
namespace bridge::log {

void init(void* module_handle);              // 记下日志路径；DLL_PROCESS_ATTACH 时调用
void write(const char* fmt, ...);            // printf 风格，自动加时间戳、PID、TID 和换行

}  // namespace bridge::log
