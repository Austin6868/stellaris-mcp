#pragma once
// 星球建造（命令层）：建区划 / 建建筑，和星球界面点按钮走同一套游戏函数（校验 + 扣资源由游戏负责）。【只能在主线程调用】
#include <cstdint>
#include <string>

namespace bridge::planet_build {

bool init(void* alloc, void* post);  // alloc / post 由 actions 模块解析后传入

// player = 当前玩家国家 ID（只允许在自己的星球上建）。dry_run = 只问游戏校验能否通过，不投递。
bool build_district(uint32_t planet_id, const std::string& district_type, uint32_t player, bool dry_run, std::string& out);
// Demolish one level of a district of this type on our planet (the planet view's demolish button + confirm). The game's
// validator only checks that the colony has such a district; ownership is checked here, `can_demolish` in Python.
bool demolish_district(uint32_t planet_id, const std::string& district_type, uint32_t player, bool dry_run, std::string& out);
// slot：-1 = 建在空槽；>=0 = 替换该区域里这个位置（存档 buildings.<id>.position）的现有建筑（同界面点已有建筑换建）
bool build_building(uint32_t planet_id, uint32_t zone_id, const std::string& building_type, uint32_t player, bool dry_run,
                    std::string& out, int slot = -1);

// 在恒星基地造船（design_id = 国家的舰船设计 ID，见存档 country.ship_design_collection）
bool build_ship(uint32_t starbase_id, uint32_t design_id, uint32_t player, bool dry_run, std::string& out);

// 殖民（和扩张规划界面"Colonize"一样：在 starbase 的船坞排殖民船，造好后自动去殖民）。designation 空 = 自动规划；
// 否则为殖民地类型键（col_mining / col_city …）。species_id = 殖民物种（通常 founder_species_ref）。
bool colonize(uint32_t planet_id, uint32_t species_id, uint32_t design_id, uint32_t starbase_id,
              const std::string& designation, uint32_t player, bool dry_run, std::string& out);

// Read only: habitability of a species on a planet for our country, as the planet view shows it (100000 = 100%).
// Works for any planet ID: the caller must only ask about planets we have surveyed (fog of war, Python layer).
bool habitability(uint32_t planet_id, uint32_t species_id, uint32_t player, int64_t& value, std::string& out);

// 建筑升级：把星球上 building_id 这座建筑升级成 key（如 building_colony_shelter → building_capital）
bool upgrade_building(uint32_t planet_id, uint32_t building_id, const std::string& key, uint32_t player, bool dry_run, std::string& out);
// Clear a planet blocker (deposit_id = the blocker's ID in the save's deposit section): queued in the planet's build queue
bool clear_blocker(uint32_t planet_id, uint32_t deposit_id, uint32_t player, bool dry_run, std::string& out);
// 区域（区划专精）：在 district_id 的区域槽 slot_id 上建区域 key（zone_factory 等），进星球建造队列
bool build_zone(uint32_t planet_id, uint32_t district_id, uint32_t slot_id, const std::string& zone_type, uint32_t player, bool dry_run,
                std::string& out);
// 招募陆军：在我方星球排一支陆军（key = common/armies 的键，如 defense_army / assault_army；species_id = 兵源物种，界面默认创始物种）
bool build_army(uint32_t planet_id, const std::string& army_type, uint32_t species_id, uint32_t player, bool dry_run, std::string& out);

// 防御平台：在恒星基地造（design_id = 本国 military_station_* 设计），进恒星基地建造队列
bool build_platform(uint32_t starbase_id, uint32_t design_id, uint32_t player, bool dry_run, std::string& out);

// 星球规划方向：key = 殖民地类型键（col_mining / col_research …），空串 = 自动
bool set_designation(uint32_t planet_id, const std::string& key, uint32_t player, bool dry_run, std::string& out);

// Build queue row: op 0 remove (the X), 1 to top, 2 up one, 3 down one, 4 to bottom; item_id = the save's
// construction.item_mgr key. count = number of one-step commands (up / down only). The game checks the queue is ours.
bool queue_item(uint32_t item_id, int op, int count, uint32_t player, bool dry_run, std::string& out);

// 舰队模板加船（舰队管理器"+"）：模板 ID = 存档 fleet_template 的键
bool fleet_template_add(uint32_t template_id, uint32_t design_id, int count, bool remove, uint32_t player, bool dry_run, std::string& out);

// 恒星基地：kind 0 = 模块（key = common/starbase_modules 的键，slot = 模块槽位）、1 = 建筑（common/starbase_buildings，slot = 建筑槽位）、
// 2 = 升级（key = 下一级 starbase_level_* 键，slot 不用）。和恒星基地界面点按钮一样进恒星基地建造队列。
bool starbase_build(int kind, uint32_t starbase_id, const std::string& key, int slot, uint32_t player, bool dry_run,
                    std::string& out);

}  // namespace bridge::planet_build
