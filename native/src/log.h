#pragma once
// 极简日志：追加写到 DLL 所在目录（即游戏目录）下的 mcp_bridge.log。
// 只用 kernel32 的文件 API，可以在 DllMain 里安全调用。
namespace bridge::log {

// 本模块（核心 DLL）的链接时间，"YYYY-MM-DD HH:MM:SS"（UTC）。每次重新链接都会变；
// 不用 __DATE__/__TIME__——那只在所在源文件重新编译时才更新。
const char* module_build_stamp();

void init(void* module_handle);              // 记下日志路径；DLL_PROCESS_ATTACH 时调用
void write(const char* fmt, ...);            // printf 风格，自动加时间戳、PID、TID 和换行

}  // namespace bridge::log
