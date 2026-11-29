#pragma once
// M3：命名管道服务 \\.\pipe\stellaris_mcp_bridge，协议 JSON lines（一行一个请求 / 响应）。
//   请求  {"id": 1, "op": "exec_console", "line": "cash 1000", "timeout_ms": 15000}
//   响应  {"id": 1, "ok": true, "game_ok": true, "output": "...", "tid": 20836, "ms": 3.2}
//   请求  {"id": 2, "op": "ping"}
//   响应  {"id": 2, "ok": true, "bridge": "M3", "main_tid": 20836, "dispatcher_ready": true}
// 安全：PIPE_REJECT_REMOTE_CLIENTS + 默认 ACL（仅游戏进程所属用户可写）。本机以同一用户运行的任何程序都能发控制台命令。
#include <string>

namespace bridge::ipc {

constexpr const wchar_t* kPipeName = L"\\\\.\\pipe\\stellaris_mcp_bridge";

void start();  // 起后台线程（DllMain 里调用；线程在加载锁释放后才真正运行）
bool stop(unsigned timeout_ms);       // M4：停止接收、打断并等待所有管道线程退出；true = 全部退出
void set_reload_hook(void (*fn)());   // M4：reload_core 操作调用它（由加载器提供）
void set_status_json(const std::string& json);  // M4：status 操作返回的内容

}  // namespace bridge::ipc
