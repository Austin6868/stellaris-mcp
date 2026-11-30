#pragma once
// 游戏内部的控制台执行接口（M2）。所有地址由 signatures.h 的锚点特征码解出。
#include <cstdint>

namespace bridge::game {

// 解特征码、校验、挂 Execute 钩子。DLL_PROCESS_ATTACH 时调用（此时游戏线程还没跑起来）。
bool init();

// 在【当前线程】执行一行控制台命令，等价于玩家在控制台里敲这一行。
// 只能在游戏的控制台 / 主线程上调用（M2 里只从 Execute 钩子内部调用）。
// out_text 收到控制台会显示的那行结果文本（可能为空）。返回 false 表示调用过程中出现异常（已记录日志）。
bool exec_line(const char* line, char* out_text, size_t out_cap, bool* out_ok);

// 游戏的字符串对象（0x30 字节）：用游戏自己的赋值 / 释放函数构造和销毁（内存属于游戏的分配器）。
// 只能在主线程调用；不抛异常，调用方自己做 SEH 保护。
constexpr size_t kPdxStringSize = 0x30;
void pdx_string_make(void* s, const char* text);
void pdx_string_free(void* s);
// 读出字符串对象的界面文本，去掉颜色控制符和图标标记，只留 ASCII（用于取校验的拒绝原因）
size_t pdx_string_plain(const void* s, char* out, size_t cap);

}  // namespace bridge::game
