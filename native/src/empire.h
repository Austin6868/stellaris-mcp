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

}  // namespace bridge::empire
