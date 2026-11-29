#pragma once
// M3：把控制台命令送到游戏主线程上执行。
// 原理：子类化游戏窗口的窗口过程；IPC 线程入队后 PostMessage 一条私有消息，
// 窗口过程（由创建窗口的线程——即主线程——在泵消息时调用）出队并执行。
// IPC 线程绝不直接调用任何游戏函数。
#include <cstdint>
#include <functional>
#include <string>

namespace bridge::mainthread {

void set_main_thread_id(unsigned long tid);  // DllMain 里记下加载 DLL 的线程（= 游戏主线程）
unsigned long main_thread_id();

// 由 IPC 线程调用：找到游戏窗口并子类化（窗口还没建好时返回 false，稍后重试）。
// 会校验窗口所属线程 == 主线程，不一致则拒绝挂（返回 false 并记日志）。
bool ensure_installed();

struct Result {
    bool executed = false;    // 主线程确实执行了（false = 超时 / 未安装 / 异常）
    bool game_ok = false;     // 游戏返回的状态字节
    std::string output;       // 控制台会显示的结果文本
    std::string error;        // executed=false 时的原因
    unsigned long tid = 0;    // 实际执行线程
    double wait_ms = 0;       // 排队 + 执行耗时
};

// 由 IPC 线程调用：入队一行命令，阻塞等待主线程执行完，最多 timeout_ms。
// 超时的请求会被标记作废，之后主线程不会再执行它。
Result execute(const std::string& line, unsigned timeout_ms);

// 由 IPC 线程调用：在主线程上执行任意任务（构造并投递玩家命令等）。task 返回"游戏是否接受"，输出写进参数。
// 超时语义同 execute：未开始的作废，已开始的等它做完。
Result run_task(std::function<bool(std::string&)> task, unsigned timeout_ms);

// ---- M4 热更换 ----
void begin_stop();      // 标记停止：不再接管窗口、普通请求一律"未安装"
// 停止期间仍在主线程上执行最后的收尾任务（拆钩子、还原窗口过程）
Result run_final_task(std::function<bool(std::string&)> task, unsigned timeout_ms);
bool remove_subclass();  // 【主线程】还原窗口过程；被别人再次子类化时返回 false（此时不能卸载核心）
void fail_pending();     // 队列里还没执行的请求全部以"已作废"返回

}  // namespace bridge::mainthread
