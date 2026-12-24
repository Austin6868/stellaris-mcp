#pragma once
// 玩家命令回放（命令层）：照抄游戏 UI 构造命令对象的代码，经 PostCommand 投递。
// 构造方式全部来自录制 + 静态分析（2026-11-29，v4.6.0，见 signatures.h / CLAUDE.md）。
// 所有函数【只能在主线程调用】（经 mainthread::run_task），全程 SEH 保护；游戏自己的合法性检查不通过就拒绝。
#include <cstdint>
#include <string>
#include <vector>

namespace bridge::actions {

bool init();  // 解特征码（DllMain 里调用）；失败的动作会在调用时报"未就绪"

// 只读：是否在一局游戏里。返回 true = 在游戏中（out = "in game (player country N)"）；主菜单 out = "no game"
bool game_info(std::string& out);

// 选研究：tech_key 如 "tech_lasers_2"。返回 true = 命令已投递；out 写结果说明 / 拒绝原因
bool research(const std::string& tech_key, std::string& out);
// 只读：三个领域在研队列 {"physics":{"count":n,"tech":"key"},...}（主线程调用）
bool research_queues(std::string& out);
// 只读：我方战争 [{id, attacker_exhaustion, defender_exhaustion, battles}]（主线程调用）
bool wars_live(std::string& out);
// 中途换研究：取消 cancel_key（该领域正在研究的）再选 tech_key
bool research_switch(const std::string& cancel_key, const std::string& tech_key, bool dry_run, std::string& out);

// 开启舰队自动化（和面板上点 Automate 一样）。options 为勾选项内部名，如 AUTOMATION_EXPLORE / AUTOMATION_SURVEY /
// AUTOMATION_ANOMALIES / ...（全表见 actions.cpp kAutomationBits；未知名字拒绝）。mode 录制为 2；勾选位由 options 推出，不由调用方传。
bool automate_fleet(uint32_t fleet_id, const std::vector<std::string>& options, int32_t mode, std::string& out,
                    bool dry_run = false);

// 采纳传统（和传统界面点"采纳"一样：游戏检查 + 扣凝聚力）。key 如 tr_discovery_adopt（= 采纳整棵树）或树里单项
// tr_discovery_to_boldly_go。dry_run = 只问游戏能不能采纳，不投递。
bool adopt_tradition(const std::string& key, bool dry_run, std::string& out);

// 下一项传统的花费（游戏自己的 sub_515330；同一时刻所有传统花费相同）。out = JSON {资源名: {raw, as_double}}，只列非 0 项。
bool tradition_cost(std::string& out);

// 建造船在目标星系修前哨（恒星基地）
bool build_outpost(uint32_t fleet_id, uint32_t system_id, std::string& out, bool dry_run = false);

// Fleet "Repair" button (same as clicking it): the game picks the repair dock, paths there and docks at the starbase.
// dry_run = only ask the game's validator (its refusal text comes back in out), nothing is posted.
bool fleet_repair(uint32_t fleet_id, std::string& out, bool dry_run = false);

// 录制器用：自动化命令的虚表地址（未解析时为 nullptr）
const void* automation_vtbl();

// 给其他模块用：游戏的 operator new / PostCommand、当前玩家国家 ID（0xffffffff = 没有）
void* game_alloc_fn();
void* post_command_fn();
uint32_t player_country_id();
void* player_object();
// 玩家管理器对象（全局 0x3340908 指向的）
void* player_manager();
void** resource_db_global();  // 资源数据库全局（0x333e858）的地址，没解析到为 nullptr  // sub_302220(玩家管理器) 的返回值（+0x20 = 国家 ID）

// country -> resource holder offset, read from the game's code (kTraditionExecute); <= 0 when not resolved
int stock_holder_offset();

// 玩家国家库存（定点 ×100000）+ 资源名，按资源数据库顺序；返回资源种数（0 = 失败）
int player_stockpile(int64_t* stock, char (*names)[32], int cap);

}  // namespace bridge::actions
