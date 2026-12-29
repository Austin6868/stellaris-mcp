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
// The fleet panel's Stop button: removes every current and queued order (automation included) of the listed fleets.
bool stop(const std::vector<uint32_t>& fleet_ids, uint32_t player, bool dry_run, std::string& out);
// Emergency FTL jump (fleet panel button): disengage from combat, fleet goes MIA
bool emergency_ftl(uint32_t fleet_id, uint32_t player, bool dry_run, std::string& out);
// Science ship researches the anomaly on a planet (append = behind its current orders)
bool research_anomaly(uint32_t fleet_id, uint32_t planet_id, uint32_t player, bool append, bool dry_run, std::string& out);
// Science ship digs at an archaeological site (the caller checks that our country knows the site)
bool excavate_site(uint32_t fleet_id, uint32_t site_id, uint32_t player, bool append, bool dry_run, std::string& out);
bool colonize_with_fleet(uint32_t fleet_id, uint32_t planet_id, uint32_t player, bool append, bool dry_run, std::string& out);
bool research_project(uint32_t fleet_id, uint32_t project_id, uint32_t player, bool append, bool dry_run, std::string& out);
// Situation Log "Research" on a special project that needs no ship (the caller checks that it needs none)
bool start_special_project(uint32_t project_id, uint32_t player, bool dry_run, std::string& out);
// Move ship_ids out of fleet src into a new fleet (dest = 0xFFFFFFFF) or into the existing fleet dest
bool split(uint32_t src, uint32_t dest, const std::vector<uint32_t>& ship_ids, uint32_t player, bool dry_run, std::string& out);
// 建造船在星球处建巨构（key = common/megastructures 的键，如 habitat_central_complex）。游戏校验位置 / 花费
bool build_megastructure(uint32_t fleet_id, uint32_t planet_id, const std::string& key, uint32_t player, bool dry_run, std::string& out);

// 带目标的指令：survey=false 建造（前哨：ttype 3, tid -1, sys 星系；星球空间站：ttype/tid 见 signatures.h，kind = 空间站种类），
// survey=true 勘测（星系：3, -1, 星系 ID）
bool target_order(bool survey, uint32_t fleet_id, int32_t ttype, int32_t tid, int32_t sys, uint8_t kind, bool append, uint32_t player,
                  bool dry_run, std::string& out);

// 跟随并攻击另一支舰队（界面右键敌舰"跟随并攻击"）
// 舰队姿态：0 passive / 1 aggressive / 2 evasive
bool set_stance(uint32_t fleet_id, int stance, uint32_t player, bool dry_run, std::string& out);
// 登陆陆军：运兵舰队把陆军登陆到目标星球（入侵敌方星球 / 回到我方星球）
bool land_armies(uint32_t fleet_id, uint32_t target, bool append, uint32_t player, bool dry_run, std::string& out);
// 升级舰队：去 starbase_id 的恒星基地换装到最新设计（游戏校验：有没有可升级、能不能到、是否已在升级）
bool upgrade(uint32_t fleet_id, uint32_t starbase_id, bool append, uint32_t player, bool dry_run, std::string& out);
bool follow_attack(uint32_t fleet_id, uint32_t target_fleet, bool append, uint32_t player, bool dry_run, std::string& out);
// 只读：舰队实时状态（所在星系在 systems 里、或所有者 = owner_always）→ JSON 数组 [{id, owner, system, x, y, ships, power, combat:[对手]}]
bool fleets_live(const std::vector<uint32_t>& systems, uint32_t owner_always, std::string& out);

}  // namespace bridge::fleet
