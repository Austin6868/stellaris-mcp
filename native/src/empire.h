#pragma once
// 国家级命令：飞升天赋、法令。和界面同一套命令（游戏校验、扣资源）。【只能在主线程调用】
#include <cstdint>
#include <string>
#include <vector>

namespace bridge::empire {

bool init(void* alloc, void* post);

// 选飞升天赋（key = common/ascension_perks 的键，如 ap_technological_ascendancy）
// 解散舰队（ships=false，ID = 舰队）/ 拆船（ships=true，ID = 船）
bool disband(bool ships, const std::vector<uint32_t>& ids, uint32_t player, bool dry_run, std::string& out);
// 陆军上船：把星球上的陆军（ID 列表）送进轨道编成运兵舰队
bool embark_armies(const std::vector<uint32_t>& army_ids, bool dry_run, std::string& out);
// 星球决议：在我方星球上执行决议（decision_xxx）
bool enact_decision(const std::string& key, uint32_t planet_id, uint32_t player, bool dry_run, std::string& out);
// 宣战：对 target 用战争目标 war_goal（wg_conquest 等）宣战。不白送宣战理由，游戏校验决定
bool declare_war(uint32_t target, const std::string& war_goal, uint32_t player, bool dry_run, std::string& out);
// 宣称星系（花影响力，战争时用来要求领土）
bool claim_system(uint32_t system_id, uint32_t player, bool dry_run, std::string& out);
// 全部政策和选项名："policy:opt1,opt2,;policy2:…;"
bool policy_names(std::string& out);
// 改政策：policy = 政策键（economic_policy …），option = 选项键（economic_policy_military …）。游戏校验含冷却
bool set_policy(const std::string& policy, const std::string& option, uint32_t player, bool dry_run, std::string& out);
bool pick_perk(const std::string& key, uint32_t player, bool dry_run, std::string& out);

// 启用 / 取消法令（key = common/edicts 的键）
bool edict(const std::string& key, bool activate, uint32_t player, bool dry_run, std::string& out);

// 从领袖池招募（leader_id = 存档 leaders 里 country=本国但不在 owned_leaders 的那些）
bool recruit_leader(uint32_t leader_id, uint32_t player, bool dry_run, std::string& out);
// 解雇我方领袖（界面 Dismiss；游戏按领袖扣解雇花费）
bool dismiss_leader(uint32_t leader_id, uint32_t player, bool dry_run, std::string& out);
// 局势换做法（approach = common/situations 里该局势的 approach.name）
bool set_situation_approach(uint32_t situation_id, const std::string& approach, uint32_t player, bool dry_run, std::string& out);
// 防守方设定战争目标（宣战对话框 Set War Goal；key = common/war_goals 的键）
bool set_war_goal(uint32_t war_id, const std::string& key, uint32_t player, bool dry_run, std::string& out);
// 发起谍报行动（key = common/espionage_operation_types 的键，network = 我方对目标的间谍网 ID）
bool start_operation(const std::string& key, uint32_t network, uint32_t target, uint32_t player, bool dry_run, std::string& out,
                     bool auto_start = false);
// 恒星基地"升级全部防御平台"
bool upgrade_platforms(uint32_t starbase_id, uint32_t player, bool dry_run, std::string& out);
// 人口迁移：人口组 → 目标殖民地
bool resettle(uint32_t pop_group, uint32_t target_colony, uint32_t player, bool dry_run, std::string& out);
// 舰队补员（模板缺的船在母港排单）
bool reinforce_template(uint32_t template_id, uint32_t player, bool dry_run, std::string& out);
// 星球岗位上限（界面岗位 +/−）：limit_fixed = 存档单位 ×100000（100 = 1 个岗位）
bool set_job_limit(uint32_t job_id, int64_t limit_fixed, uint32_t player, bool dry_run, std::string& out);
// 收藏岗位（切换：同一岗位再投 = 取消）
bool toggle_favorite_job(uint32_t colony_id, uint32_t job_id, uint32_t player, bool dry_run, std::string& out);
// Disable / enable a building (the game's toggle command; validator gives the reason). out ends with " | disabled_before=0|1|-1".
bool toggle_building(uint32_t colony_id, uint32_t building_id, uint32_t player, bool dry_run, std::string& out);
bool downgrade_starbase(uint32_t starbase_id, uint32_t player, bool dry_run, std::string& out);
// Downgrade a building one tier (planet view's downgrade button). out ends with " | flags=<+0x1a8 or -1>".
bool downgrade_building(uint32_t colony_id, uint32_t building_id, uint32_t player, bool dry_run, std::string& out);
// Live disabled flag of a building: 1 disabled, 0 enabled, -1 unknown.
int building_state(uint32_t building_id);
// 地形改造：link_id = terraform_link 按文件名顺序的序号
bool terraform(uint32_t planet_id, uint32_t link_id, uint32_t player, bool dry_run, std::string& out);
// Election: support a leader as candidate (costs unity; game validates)
bool support_candidate(uint32_t leader_id, uint32_t player, bool dry_run, std::string& out);
// 物种公民身份（物种权利界面）：只换公民身份一格，其余权利照旧。游戏校验不查 allow，调用方先查
bool set_citizenship(uint32_t species_id, const std::string& key, uint32_t player, bool dry_run, std::string& out);
// 银河议会：what = vote_support / vote_oppose / vote_abstain（表决中的决议）、support / oppose / abstain（提案队列表态），都要 resolution_id；
// propose（type_key = common/resolutions 的键，只支持无目标决议）
bool galactic_community(const std::string& what, uint32_t resolution_id, const std::string& type_key, uint32_t player, bool dry_run,
                        std::string& out);

// 指派领袖到岗位：type 1 planet / 2 ship / 3 army / 4 empire …，task 一般 10（none），target = 船 ID / 殖民地 ID 等（见 signatures.h）
bool assign_leader(uint32_t leader_id, uint8_t type, uint32_t task, uint32_t target, uint32_t player, bool dry_run, std::string& out);

// 外交：待答复的对方提案（JSON 数组；不可用时 "null"）、答复（key 来自列表）
std::string diplo_pending_json(uint32_t player);
bool diplo_answer(uint64_t key, bool accept, bool dry_run, std::string& out);

// 发外交提案 / 行动（action = common 里的行动键，如 action_offer_peace、action_form_non_aggression_pact、action_embassy）
bool propose(const std::string& action, uint32_t target_country, uint32_t player, bool dry_run, std::string& out);
// Federation law proposal (action_vote_for_federation_law): key = common/federation_laws entry, leader = federation leader country id
bool federation_law(const std::string& key, uint32_t leader_country, bool dry_run, std::string& out);
// Demand that target becomes OUR subject (action_demand_subjugation); preset = common/agreement_presets key, "" = the game's default
bool subjugate(const std::string& preset, uint32_t target_country, uint32_t player, bool dry_run, std::string& out);
// Read-only: comma-separated agreement presets the screen offers us as overlord of target
bool subject_presets(uint32_t target_country, uint32_t player, std::string& out);

// 只读：本国正在进行的战争数，失败 -1
int war_count_raw();

// 只读：本国海军容量上限（定点 ×100000），失败 -1
int64_t naval_cap_max_raw();

// 求和（界面战争页同款；war_id < 0 = 我方第一场战争）。对方 AI 决定是否接受
bool offer_peace(int32_t war_id, uint32_t target_country, int32_t term, bool dry_run, std::string& out);

// 殖民地飞升：只读信息（JSON：perk_slots / cap / 每个殖民地的层数、下一层花费、游戏校验与原因；不可用时 "null"）、飞升（colony_id = 存档 colony 表的键）
std::string ascension_info_json(const std::vector<uint32_t>& colony_ids, uint32_t player);
bool ascend_colony(uint32_t colony_id, bool dry_run, std::string& out);

// 星球自动化开关（界面"Automation Settings"按钮）：scope 0 本殖民地 / 1 本星区 / 2 全国；状态 JSON {殖民地 ID: 0/1/-1}（不可用 "null"）
bool set_planet_automation(uint32_t colony_id, bool on, int scope, uint32_t player, bool dry_run, std::string& out);
std::string automation_state_json(const std::vector<uint32_t>& colony_ids);
// 自动研究开关（研究界面齿轮）：area 0 物理 / 1 社会 / 2 工程；返回国家当前自动研究位（bit0 物理 ...，-1 不可用）
int auto_research_bits(uint32_t player);
bool set_auto_research(int area, bool on, uint32_t player, bool dry_run, std::string& out);
// 议会议程：launch = 启动当前议程；否则选议程 key（common/council_agendas 的键）
bool council_agenda(bool launch, const std::string& key, uint32_t player, bool dry_run, std::string& out);
// Current agenda progress / cost / ready as JSON {"progress":x,"cost":y,"ready":0|1|-1}.
std::string agenda_state_json();
// 政府改革（公民性）：civics = 改革后的全部公民性键（权力类型不变）；current_civics = 当前公民性（逗号分隔，不可用为空）
std::string current_civics(uint32_t player);
bool reform_civics(const std::vector<std::string>& civics, uint32_t player, bool dry_run, std::string& out);
// 星球自动化勾选项（scope 0 本殖民地 / 1 星区 / 2 全国）；自动化可用资源（全国）
bool planet_automation_setting(uint32_t colony_id, const std::string& key, bool on, int scope, uint32_t player, bool dry_run, std::string& out);
bool automation_resource(const std::string& key, bool allow, uint32_t player, bool dry_run, std::string& out);
// 每月自动市场交易：what 0 新建 / 1 修改 / 2 删除；type 0 买 / 1 卖；price 0 = 不限；item_id = 存档 monthly_trades 的编号（新建忽略）
bool monthly_trade(int what, const std::string& key, int type, int amount, int price, int item_id, uint32_t player, bool dry_run, std::string& out);

// 游戏生命周期：状态（in_game / front_end）、存本地档（不走云）、回主菜单、开新局（前端置位，用游戏设置里现有的设置）
std::string lifecycle_status_json();
bool save_game(const std::string& name, bool overwrite, std::string& out);
bool exit_to_menu(std::string& out);
bool launch_new_game(std::string& out);

}  // namespace bridge::empire
