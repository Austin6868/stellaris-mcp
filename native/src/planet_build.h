#pragma once
// 星球建造（命令层）：建区划 / 建建筑，和星球界面点按钮走同一套游戏函数（校验 + 扣资源由游戏负责）。【只能在主线程调用】
#include <cstdint>
#include <string>

namespace bridge::planet_build {

bool init(void* alloc, void* post);  // alloc / post 由 actions 模块解析后传入

// player = 当前玩家国家 ID（只允许在自己的星球上建）。dry_run = 只问游戏校验能否通过，不投递。
bool build_district(uint32_t planet_id, const std::string& district_type, uint32_t player, bool dry_run, std::string& out);
bool build_building(uint32_t planet_id, uint32_t zone_id, const std::string& building_type, uint32_t player, bool dry_run,
                    std::string& out);

// 在恒星基地造船（design_id = 国家的舰船设计 ID，见存档 country.ship_design_collection）
bool build_ship(uint32_t starbase_id, uint32_t design_id, uint32_t player, bool dry_run, std::string& out);

}  // namespace bridge::planet_build
