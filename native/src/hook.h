#pragma once
// 极简 x64 入口钩子：目标函数开头 15 字节必须是不含 rip 相对寻址、不含跳转的完整指令（调用方提供期望字节逐一比对）。
// 原入口写 14 字节绝对跳转 + 1 个 nop；跳板 = 原 15 字节 + 跳回 target+15。
// 热更换（M4）：所有装过的钩子都记在表里，uninstall_all() 还原原字节、释放跳板——【必须在主线程调用】。
#include <cstdint>

namespace bridge::hook {

// 成功返回跳板地址（调用它 = 调用未被钩住的原函数），失败返回 nullptr 并记日志
void* install(const char* name, uint8_t* target, const uint8_t (&expected_prologue)[15], void* detour);

// 还原全部钩子（原入口写回原 15 字节，释放跳板）。返回还原的个数。
int uninstall_all();

}  // namespace bridge::hook
