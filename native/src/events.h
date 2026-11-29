#pragma once
// 事件弹窗推送：钩"按玩家事件开弹窗"的工厂函数（v4.6.0 sub_a3fcd0，按 event_window_type 选窗口类），每次开弹窗记一条，
// 管道 op wait_events 长轮询取走。只记录 + 原样调用原函数，不改游戏行为。
//
// 【静态】工厂函数 4 个参数、无栈参数：(UI 管理器, 玩家事件记录*, bool, void*)。
//   记录 +0x180 u32 = 玩家事件编号（调用方 sub_3c3cd0 用它和要打开的编号比对；推测 = 存档 player_event 的 id，待运行时核对）
//   记录 +0x08 → 指针 → 事件定义对象；定义对象 +0x20 = 事件 ID 的 MSVC std::string（如 "progress.2"）——
//   两处报错日志（show_sound…、attempting to fire…）都从这里读事件 ID。
#include <cstdint>
#include <string>

namespace bridge::events {

bool init();        // 解特征码 + 装钩子（核心 init 时调用）
void begin_stop();  // 热更换前：唤醒所有正在 wait 的管道线程，让它们立刻返回

// 长轮询：返回 seq > after_seq 的事件（JSON 数组），最多等 timeout_ms。boot 每次核心加载都不同，
// 客户端发现 boot 变了就该把 after_seq 归零（seq 从 1 重新数）。
std::string wait_json(uint64_t after_seq, unsigned timeout_ms);

// 替玩家选事件选项（和界面点按钮走同一个游戏函数 sub_9f3820）。index = 事件定义里全部选项的绝对序号。
// 默认只允许选界面上实际显示的选项（本核心钩到过这个弹窗开窗才知道）；force 跳过这条检查（游戏自己的校验照样生效）。
// 返回 true = 选项命令已入队。【只能在主线程调用】
bool answer(uint32_t player_event_id, int index, bool force, std::string& out);

// 当前开着的弹窗：[{player_event_id, n_options, key, shown_options|null}]。【只能在主线程调用】
std::string popups_json();

}  // namespace bridge::events
