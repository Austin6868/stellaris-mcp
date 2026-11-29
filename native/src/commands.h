#pragma once
// 玩家命令录制器（命令层逆向的第一步）。
// 游戏里所有玩家操作（选研究、自动探索、建前哨……）都会构造一个命令对象并交给 PostCommand（v4.6.0 RVA 0x68d690，
// 600 处调用 / 515 个函数），由它校验后入队、联机同步、执行。钩住它就能看到每个操作对应的命令类和对象内容。
// 录制默认关闭（AI 也可能走这里，避免日志暴涨），经 IPC 打开。
#include <cstdint>
#include <string>

namespace bridge::commands {

bool init();                              // 解特征码 + 挂钩子（DllMain 里调用）
void set_recording(bool on, int max);     // 开 / 关录制；max = 本次最多记多少条
std::string recent_json(int max_items);   // 最近的录制结果（JSON 数组）

// 不论录制开关，每次入队都计数并记下虚表：调用游戏自己的"构造 + 校验 + 投递"函数后，用它判断命令有没有真的入队。
uint64_t enqueue_count();
const void* last_enqueued_vtbl();

}  // namespace bridge::commands
