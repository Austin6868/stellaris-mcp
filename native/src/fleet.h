#pragma once
// 舰队命令：移动、合并。和游戏界面走同一套命令（校验由游戏负责）。【只能在主线程调用】
#include <cstdint>
#include <string>
#include <vector>

namespace bridge::fleet {

bool init(void* alloc, void* post);

// 移动到星球（target_type 1 = 星球；要去某个星系就传该星系恒星的星球 ID）。append = 追加到指令队列末尾（界面按住 Shift）。
bool move(uint32_t fleet_id, uint32_t target_id, uint8_t target_type, bool append, uint32_t player, bool dry_run,
          std::string& out);

// 合并舰队（列表里的舰队合成一支；须同属本国、在同一位置由游戏判断）
bool merge(const std::vector<uint32_t>& fleet_ids, uint32_t player, bool dry_run, std::string& out);

}  // namespace bridge::fleet
