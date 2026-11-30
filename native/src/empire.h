#pragma once
// 国家级命令：飞升天赋、法令。和界面同一套命令（游戏校验、扣资源）。【只能在主线程调用】
#include <cstdint>
#include <string>

namespace bridge::empire {

bool init(void* alloc, void* post);

// 选飞升天赋（key = common/ascension_perks 的键，如 ap_technological_ascendancy）
bool pick_perk(const std::string& key, uint32_t player, bool dry_run, std::string& out);

// 启用 / 取消法令（key = common/edicts 的键）
bool edict(const std::string& key, bool activate, uint32_t player, bool dry_run, std::string& out);

// 从领袖池招募（leader_id = 存档 leaders 里 country=本国但不在 owned_leaders 的那些）
bool recruit_leader(uint32_t leader_id, uint32_t player, bool dry_run, std::string& out);

// 指派领袖到岗位：type 1 planet / 2 ship / 3 army / 4 empire …，task 一般 10（none），target = 船 ID / 殖民地 ID 等（见 signatures.h）
bool assign_leader(uint32_t leader_id, uint8_t type, uint32_t task, uint32_t target, uint32_t player, bool dry_run, std::string& out);

}  // namespace bridge::empire
