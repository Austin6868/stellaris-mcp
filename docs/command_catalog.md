# 群星玩家命令全表（自动生成，v4.6.0）

共 376 个命令类（虚表槽 1 = sub_1d5f6d0、槽 2 = sub_1c2eb70）。每个界面操作最终都是其中一个。"已知"列是本项目已逆向 / 实现的。
"线索"是执行 / 校验 / 构造函数里引用的字符串，用来判断用途；"投递处"= 同一函数里调了 PostCommand（多半是界面或 AI）。

已知：17 个；带 PostCommand 投递处的：271 个。

## 法令 / 政策 / 决议（10）

| 虚表 | 已知 | 校验 | 执行 | 投递处 | 源码 | 线索 |
|---|---|---|---|---|---|---|
| 0x256ff70 |  | 0x77e8e0 | 0x77e090 | 0x13356f0, 0x1943ad0 | commands_planet.cpp | on_decision_enacted；Could not find on action '%s'；CONSTRUCTION_NOT_OWNER |
| 0x2571e40 | 取消法令（未实现） | 0x78bc90 | 0x78bb80 | 0x16d2310 | ai_interior_minister.cpp | EDICT_LOCK_IN_PERIOD_REMAINING；MONTHS |
| 0x2571fb0 | 启用法令（未实现） | 0x78b710 | 0x78b600 | 0x16d2310 | ai_interior_minister.cpp | HEADER；CLICK_TO_ADD_EDICT；CLICK_TO_REMOVE_EDICT；EDICT_CANNOT_CANCEL |
| 0x2572f58 |  | 0x789290 | 0x788c50 | 0x14c5be0 | commands_country.cpp, pdx_audio.cpp | on_agenda_finished_early；ed_early；Could not find on action '%s'；on_agenda_finished；CAN_NOT_AFFORD_AGENDA_COST |
| 0x2573010 |  | 0x788bd0 | 0x7886a0 | 0x14bfdf0, 0x197ac20 | commands_country.cpp, pdx_audio.cpp | on_agenda_finished；Could not find on action '%s'；par_ui_agenda；genda |
| 0x259ffd8 |  | 0xb9d590 | 0xb9d410 | 0x7cdf77, 0x10a02e0 |  | IS_NOT_GALACTIC_COMMUNITY_MEMBER；COUNTRY；RESOLUTION_NOT_PROPOSED；ALREADY_ABSTAINING；SUPPORT_PROPOSED |
| 0x25a04e0 |  | 0xba0470 | 0xba0290 | 0x10a1b30 | galactic_community.cpp | MESSAGE_CAN_END_SENATE_SESSION_DESC；SENATE_SESSION_DESC；MESSAGE_CAN_END_SENATE_SESSION；SENATE_SESSION；ESSION |
| 0x25a0598 |  | 0xb9a540 | 0xb9a2a0 | 0x10a19e0 |  | NONE_LIKELY_TO_SUPPORT；EMPIRES_LIKELY_TO_SUPPORT；ACTIVE_RESOLUTION；PASSED；PROPOSED_RESOLUTION |
| 0x25a0938 |  | 0xb9c540 | 0xb9c3c0 | 0x7cdf77, 0xcf17a0, 0x10a02e0 |  | IS_NOT_GALACTIC_COMMUNITY_MEMBER；COUNTRY；RESOLUTION_NOT_PROPOSED；ALREADY_SUPPORTING；SUPPORT_PROPOSED |
| 0x25a09f0 |  | 0xb9cdf0 | 0xb9cc70 | 0x7cdf77, 0xcf17a0, 0x10a02e0 |  | IS_NOT_GALACTIC_COMMUNITY_MEMBER；COUNTRY；RESOLUTION_NOT_PROPOSED；ALREADY_OPPOSING；SUPPORT_PROPOSED |

## 外交 / 联邦 / 银河议会（16）

| 虚表 | 已知 | 校验 | 执行 | 投递处 | 源码 | 线索 |
|---|---|---|---|---|---|---|
| 0x2571098 |  | 0x797840 | 0x797a20 |  | ai_country.cpp, commands_country.cpp | Origin country isn't valid；Action isn't in origin country list；AI for Country %u, requesting Strategic Update；Requesting a strategy update；C %u Removing Diploaction %s targeting %u: %s |
| 0x2571378 |  | 0x794760 | 0x794ab0 | 0x1080210 |  | CANNOT_REMOVE_CLAIMS_TOO_MANY；CANNOT_REMOVE_CLAIMS_AT_WAR |
| 0x2571430 |  | 0x794130 | 0x794140 | 0x1080210, 0x11a7c10 |  | NUM_CLAIMS；VALUE |
| 0x2571880 |  | 0x78f380 | 0x78f270 | 0x9a9fa0, 0xa29080, 0xa2e090 | commands_country.cpp | on_arkship_encamped；on_arkship_mobile；on_custom_diplomacy |
| 0x2571aa8 |  | 0x7907a0 | 0x791140 |  | ai_country.cpp, commands_country.cpp | AI for Country %u, requesting Strategic Update；Requesting a strategy update；C %u Removing Diploaction %s targeting %u: %s |
| 0x2571b60 |  | 0x7907a0 | 0x791190 |  | ai_country.cpp, commands_country.cpp | Country [%u]: creating strategic war data；Country [%u] military minister: creating strategic data；AI for Country %u, requesting Strategic Update；Requesting a strategy update；C %u Removing Diploaction %s targeting %u: %s |
| 0x2572438 |  | 0x78dba0 | 0x78dad0 | 0x16ee430 |  | CREATE_VASSAL_MUST_CHOOSE_NAME；create_button；utton |
| 0x2596110 |  | 0xaf97d0 | 0xaf96c0 | 0xafa3f0, 0xfe0b70, 0x11195f0 | commands_diplomacy.cpp | local_num_attackers；on_proxy_war_started；Could not find on action '%s'；Posted Peace Offer Command；er Command |
| 0x2596280 |  | 0xaf9980 | 0xaf9840 | 0x3c1d10, 0x12b1f00, 0x12b1f80 | pdx_audio.cpp | dismiss_notification；tion；empire_government_type；empire_personality_type；confirm_button |
| 0x2596338 |  | 0xafb300 | 0xafa3f0 | 0x12e3450 | commands_diplomacy.cpp | local_num_attackers；on_proxy_war_started；Could not find on action '%s' |
| 0x25963f0 |  | 0xaf9e90 | 0xaf9d20 |  |  | ACTION_OFFER_PEACE_NOT_AT_WAR；SET_WAR_GOAL_NOT_MAIN_DEFENDER；SET_WAR_GOAL_ALREADY_SET；SET_WAR_GOAL_NOT_SET |
| 0x259aff8 |  | 0xb50a50 | 0xb50740 | 0x1056f90, 0x117e020, 0x117eb00 | pdx_audio.cpp | FLEETORDER_CULTURAL_ENVOY_CONVERT_NO_TARGETS；click_decline_action；click_move_fleet；FLEETORDER_FOLLOW_AND_ATTACK_DESC；FLEETORDER_FOLLOW_AND_ATTACK_TITLE |
| 0x259eab0 |  | 0xb8fb70 | 0xb8fa00 | 0xfc89a0, 0x1188600, 0x13f94c0 |  | on_custom_diplomacy |
| 0x25a0090 |  | 0xb9dca0 | 0xb9dbb0 | 0x1092e60 |  | ACTION_ACTOR_MUST_BE_AT_PEACE；JOIN_RECENTLY_LEFT |
| 0x25a0148 |  | 0xb9e290 | 0xb9e170 | 0xcf17a0, 0x10a1cb0 |  | CANNOT_LEAVE_GALACTIC_COMMUNITY_IS_CUSTODIAN；CANNOT_LEAVE_GALACTIC_EMPIRE_IS_EMPEROR；CANNOT_LEAVE_CALACTIC_EMPIRE；header；tab_community |
| 0x25a0880 |  | 0xb9b9e0 | 0xb9b890 | 0xcf17a0, 0x1093650, 0x1093740 |  | IS_NOT_GALACTIC_COMMUNITY_MEMBER；COUNTRY；CANNOT_VOTE_UNTIL；ALREADY_ABSTAINING；ALREADY_OPPOSING |

## 舰队 / 舰船 / 军队（34）

| 虚表 | 已知 | 校验 | 执行 | 投递处 | 源码 | 线索 |
|---|---|---|---|---|---|---|
| 0x255f670 |  | 0xb5c570 | 0xb5c4c0 | 0x1056f90, 0x105a99a, 0x116b710 | pdx_audio.cpp | click_decline_action；click_move_fleet；FLEETORDER_FOLLOW_AND_ATTACK_DESC；FLEETORDER_FOLLOW_AND_ATTACK_TITLE |
| 0x255f728 |  | 0xb62130 | 0xb620e0 |  | fleet_orders.cpp | Finished BuildOrbitalStationFleetOrder for fleet %u on %s ( ；built_starbase；num_starbases；starbase_id；built_station |
| 0x255fdb8 |  | 0xb4d290 | 0xb4d000 | 0x1603ad0 | fleet.cpp | Fleet %u - Arrival effect cleared |
| 0x255fe70 |  | 0xb53ab0 | 0xb53200 | 0x15ff580 | commands_ship.cpp | on_fleet_disbanded；Could not find on action '%s' |
| 0x255ff28 |  | 0xb52d90 | 0xb52ba0 |  |  | RED_COLOR；NOT_ALLOWED_TO_LEAVE_FLEET；FLEET_IN_FTL |
| 0x2560150 |  | 0xb55370 | 0xb54c70 | 0x13a0040, 0x13a2d00, 0x16cb750 |  | NOT_ALLOWED_TO_LEAVE_FLEET；RED_COLOR；FLEET_IN_FTL |
| 0x2587870 | 跟随 / 攻击舰队（未实现） | 0xb5f730 | 0xb5f890 | 0x119c0f0, 0x127c0b0 |  | FLEET_TIP_CLICK_TO_FOLLOW；FLEET_TIP_CLICK_TO_ATTACK；HOME_BASE_CLICK_TO_SET |
| 0x2598d30 |  | 0xb63f10 | 0xb63da0 | 0x11a13d0 |  | click_move_fleet；click_decline_action |
| 0x2598de8 |  | 0xb64120 | 0xb64060 | 0x11a1870 |  | click_move_fleet；click_decline_action |
| 0x2598ea0 |  | 0xb64260 | 0xb641c0 | 0x139fc90 |  | FLEETORDER_ARMADA_INVALID_FLEET；FLEETORDER_NOT_FLAG_SHIP |
| 0x2599180 |  | 0xb60650 | 0xb5fe90 | 0x1176460, 0x18d9450 | commands_ship.cpp, pdx_audio.cpp | on_cloaking_activated；vated；Could not find on action '%s'；fc_cloaking_activation_button；vation_button |
| 0x2599238 |  | 0xb60f10 | 0xb60720 | 0xd93390, 0xe8eb10, 0x1176460 | commands_ship.cpp, pdx_audio.cpp | on_cloaking_deactivated；tivated；Could not find on action '%s'；MESSAGE_FLEET_FORCED_TO_DECLOAK；RCED_TO_DECLOAK |
| 0x25992f0 |  | 0xb61610 | 0xb61080 | 0x1052d60, 0x119e230 |  | UNKNOWN_SYSTEM；UNKNOWN_FLEET；NO_ANOMALIES_IN_SYSTEM；SYSTEM；click_decline_action |
| 0x25993a8 |  | 0xb61dc0 | 0xb61c00 | 0x117a500, 0x117a5d0, 0x11a0120 |  | ACTIVE_RECONNAISSANCE_ORDER；HEADER；ACTIVE_RECONNAISSANCE_ORDER_PLANET_DESC；PLANET；TOOLTIP_TEXT |
| 0x2599460 |  | 0xb62310 | 0xb621c0 | 0xd5e000, 0x1052d60, 0x119e660 |  | click_decline_action；click_move_fleet |
| 0x2599688 |  | 0xb63080 | 0xb62f50 | 0x119f4e0 |  | FLEETORDER_SEND_SNARE_NAME；NAME |
| 0x2599748 |  | 0xb636b0 | 0xb635c0 |  | fleet_orders.cpp, pdx_audio.cpp | ga_gravity_snare_launch；_launch；on_snare_sent；_sent |
| 0x259a2e8 |  | 0xb592b0 | 0xb59150 | 0x1155f50, 0x11577a0, 0x1157f40 |  | on_army_recruited |
| 0x259a530 |  | 0xb5b790 | 0xb5b5e0 | 0x1056f90, 0x1178d50, 0x1178ea0 | pdx_audio.cpp | FLEETORDER_ASSIST_CLOAKING_DETECTION_NOT_CONTROLLER；STATION；TOOLTIP_TEXT；FLEETORDER_ASSIST_CLOAKING_DETECTION_NOT_STARBASE；RED_COLOR |
| 0x259a810 |  | 0xb54810 | 0xb53ff0 | 0x1189e40, 0x118a220 | commands_ship.cpp | on_ship_disbanded；Could not find on action '%s' |
| 0x259a8c8 | 合并舰队（merge_fleets） | 0xb56060 | 0xb55f00 | 0xcb1c50 |  | RED_COLOR；FLEET_MERGE_INVALID_COUNTRY；FLEET_MERGE_INVALID_FLEET；FLEET_IS_WINDING_DOWN；FLEET_IS_UPGRADING |
| 0x259aaf0 |  | 0xb4dc90 | 0xb4da10 | 0x116c511, 0x118e430, 0x1347dc0 |  | FLEETORDER_LAND_ARMIES_NOT_IN_ORBIT |
| 0x259aba8 |  | 0xb4e060 | 0xb4ddb0 | 0xcc8780, 0x118ed50, 0x1601360 |  | NO_UPGRADE_AVAILABLE；FLEETORDER_UPGRADE_ALREADY_UPGRADING；NO_UPGRADE_REACHABLE；UPGRADE_NOT_OWNER；ship_upgrades |
| 0x25a5910 |  | 0xc1e8e0 | 0xc1e700 | 0x175ac60 |  | STARBASE_DISMANTLE_COMPONENT_DIALOG_DESC；NAME；STARBASE_DISMANTLE_COMPONENT_DIALOG_TITLE；standard_dialog；_dialog |
| 0x25ab008 |  | 0x1ec0c30 | 0x1ec0bc0 |  |  | STARBASE_DISMANTLE_NO_STARBASE_IN_SYSTEM；STARBASE_RETURN_CONTROL_DIALOG_DESC；STARBASE_RETURN_CONTROL_DIALOG_TITLE；standard_dialog；_dialog |
| 0x25ab0c0 | 升级恒星基地（未实现） | 0x1ec1970 | 0x1ec1710 | 0x1631690 |  | STARBASE_BUILD_NOT_AN_OWNER；PLATFORMS_NONE_TO_UPGRADE；NO_SHIP_TO_UPGRADE；CANT_AFFORD_UPGRADE；COST |
| 0x25ac380 |  | 0x1ebcc30 | 0x1ebc5e0 |  | commands_designers.cpp | on_ship_designed；Could not find on action '%s'；SHIP_DESIGNER_NAME_USED；DESIGN_ALREADY_EXISTS；CANT_MAKE_CHANGES_AUTO_GEN |
| 0x25ac438 |  | 0x1ecfa60 | 0x1ecf0d0 | 0x131cb10, 0x131cef0, 0x1345870 | commands_army.cpp | Embarking %d armies, IsRetrat: %s；CMoveArmyToOrbitCommand is attempting to embark an empty set；MESSAGE_LOST_ARMY；About to embark army %u from colony %u；NAME |
| 0x25e7ac0 |  | 0x1ebe090 | 0x1ebdfa0 | 0x11cb300 |  | SHIPDESIGNER_SAVEFAIL_POWER |
| 0x263d188 |  | 0x1ec0e90 | 0x1ec0dd0 |  |  | STARBASE_DOWNGRADE_DIALOG_DESC；STARBASE_NONORBITAL_DOWNGRADE_DIALOG_DESC；DOWNGRADE_DESIGN；STARBASE_DOWNGRADE_DIALOG_TITLE；standard_dialog |
| 0x264d898 |  | 0x1ed0a70 | 0x1ed09d0 | 0x1714d90, 0x1714f40 |  | FLEET_TEMPLATE_COMMAND_MIN_MULTIPLE |
| 0x278b188 |  | 0x1ec0970 | 0x1ec08f0 |  |  | STARBASE_DISMANTLE_NO_STARBASE_IN_SYSTEM；STARBASE_RETURN_CONTROL_DIALOG_DESC；STARBASE_RETURN_CONTROL_DIALOG_TITLE；standard_dialog；_dialog |
| 0x278b240 |  | 0x1ec1180 | 0x1ec1110 |  |  | STARBASE_DISMANTLE_NO_STARBASE_IN_SYSTEM |
| 0x278ba78 |  | 0x1ecee70 | 0x1ece5d0 | 0x12b6ed0 | army.cpp, commands_army.cpp | on_army_disbanded；Could not find on action '%s'；A%u TBK；DISBAND_DESC；DISBAND_TITLE |

## 星球 / 人口 / 建造（26）

| 虚表 | 已知 | 校验 | 执行 | 投递处 | 源码 | 线索 |
|---|---|---|---|---|---|---|
| 0x251ddd0 |  | 0x781090 | 0x780f90 | 0x1331080 |  | TERRAFORM_CANNOT_BE_CANCELLED |
| 0x251de88 |  | 0x793110 | 0x793350 |  | commands_country.cpp | Country %u setting default species command %s |
| 0x251df40 |  | 0x793960 | 0x793b50 |  |  | species_rights_settings_item |
| 0x256f788 |  | 0x7819d0 | 0x781b90 | 0x11a8f80 | pdx_audio.cpp | Specialize planets district -> building；Specialize planets building -> district；ui_demolish_building_district |
| 0x256f840 |  | 0x781cc0 | 0x781c50 | 0x11a91c0 | pdx_audio.cpp | Specialize planets district -> building；Specialize planets building -> district；ui_demolish_building_district |
| 0x256f8f8 |  | 0x783190 | 0x782b70 |  | commands_planet.cpp | on_colony_ascension_tier_increased；ion_tier_increased；Could not find on action '%s'；PLANET_ASCENSION_TIER_UPGRADE_CONFIRM_DESC；PLANET_ASCENSION_TIER_UPGRADE |
| 0x256f9b0 |  | 0x782850 | 0x782800 | 0x133e1d0, 0x13409e0 |  | CLICK_TO_FAVORITE_CANNOT；job_swap.；HEADER；JOB_EFFECTIVE_WORKFORCE；WORKFORCE |
| 0x256fb20 |  | 0x780500 | 0x780880 | 0x16b0a60 |  | WE_DO_NOT_CONTROL_PLANET |
| 0x256fbd8 |  | 0x780500 | 0x780260 | 0x134ba40 |  | WE_DO_NOT_CONTROL_PLANET |
| 0x256fd48 |  | 0x7819d0 | 0x781910 | 0x11a8ca0 | pdx_audio.cpp | ui_demolish_building_district |
| 0x256fe00 |  | 0x781370 | 0x781280 | 0x16a1c90 | commands_planet.cpp | CANNOT_DISABLE_BUILDING_NOT_VALID；CANNOT_DISABLE_BUILDING_NOT_OWNER；CANNOT_DISABLE_BUILDING_WRONG_TYPE；CANNOT_DISABLE_BUILDING_RUINED |
| 0x2570028 |  | 0x77fd60 | 0x77fcd0 | 0x11a5960 |  | BUILDING_CONSTRUCTION_DOES_NOT_OWN_BRANCH_OFFICE |
| 0x25712c0 |  | 0x792d30 | 0x792e30 | 0x165b580 | commands_country.cpp | Country %u setting species command %s；reset_rights_button；RESET_RIGHTS_FOUNDER；RESET_RIGHTS_ROBOT；RESET_RIGHTS |
| 0x2571cd0 |  | 0x78cda0 | 0x78c530 | 0x12c1450 |  | Wrapping array growing, GetSize(): %d GetCapacity(): %d；selected_species_icon；selected_species_population_icon；_population_icon；selected_species_amount |
| 0x259a5e8 |  | 0xb52050 | 0xb515f0 | 0x115b6e0, 0x115b8e0, 0x1195b90 |  | Wrapping array growing, GetSize(): %d GetCapacity(): %d；SURVEY_ORDER；HEADER；SURVEY_ORDER_PLANET_DESC；PLANET |
| 0x259add0 | 修前哨（build_outpost） | 0xb4ef70 | 0xb4eb00 | 0x1160400, 0x1160580, 0x11915e0 |  | CANT_BUILD_OTHER_BORDERS；NO_STATIONS_BUILDABLE_NO_PLANETS；RED_COLOR |
| 0x25a20f0 |  | 0xbd57a0 | 0xbd5a00 | 0x16c0060 |  | CANNOT_CHANGE_BUILDING_PRIO_NOT_OURS |
| 0x25a21a8 |  | 0xbd57a0 | 0xbd56d0 | 0x16c0060 |  | CANNOT_CHANGE_BUILDING_PRIO_NOT_OURS |
| 0x25a2260 |  | 0xbd5330 | 0xbd5590 | 0x16bfee0 |  | CANNOT_CHANGE_BUILDING_PRIO_NOT_OURS |
| 0x25a2318 |  | 0xbd5330 | 0xbd5260 | 0x16bfee0 |  | CANNOT_CHANGE_BUILDING_PRIO_NOT_OURS |
| 0x25a3158 |  | 0xbeebe0 | 0xbeeb10 |  |  | COUNTRY_CAPITAL；ALREADY_SECTOR_CAPITAL；NOT_OWNED_PLANET |
| 0x25a34f0 |  | 0xbef550 | 0xbef4f0 |  |  | CANNOT_DELETE_CORE_SECTOR；DELETE_SECTOR；CANNOT_DELETE_SECTOR；DELETE_SECTOR_CONFIRM_DESC；DELETE_SECTOR_CONFIRM_NAME |
| 0x25a35a8 |  | 0xbef130 | 0xbef0a0 | 0x13573d0 | country.cpp | NOT_OWNED_PLANET；TOO_CLOSE_TO_ANOTHER_SECTOR_CAPITAL；Setting the capital to a colony whose planet class (%s) has ；on_capital_changed；MOVE_SECTOR_CAPITAL |
| 0x25aac70 | 奴隶市场（未实现） | 0x1ecb1e0 | 0x1ecb980 | 0x16906d0 | commands_market.cpp | MESSAGE_SLAVE_SOLD_ON_MARKET；LD_ON_MARKET；RKET；MESSAGE_TYPE_SLAVE_SOLD_ON_MARKET；VE_SOLD_ON_MARKET |
| 0x25aad28 |  | 0x1ecaa10 | 0x1ecb0a0 | 0x1437a10 |  | INVALID_POP；POP_ALREADY_ON_MARKET；NOT_OWNER_OF_POP；GALACTIC_MARKET_ACCESS；TOO_MANY_SLAVES |
| 0x25aade0 |  | 0x1ebf830 | 0x1ebef00 | 0x1430670 | commands_pops.cpp | GROWTH_CAT_RESETTLE；local_pop_amount；on_pop_group_resettled；CANNOT_AFFORD；INVALID_POP |

## 领袖 / 科研 / 传统（9）

| 虚表 | 已知 | 校验 | 执行 | 投递处 | 源码 | 线索 |
|---|---|---|---|---|---|---|
| 0x251e0b0 | 采纳传统（adopt_tradition） | 0x792830 | 0x7928a0 | 0x12f5740, 0x1425d10 |  | COST_VALUE；VALUE；TRADITION_ADOPT_CONFIRM_DESC；COST；TRADITION |
| 0x251e168 | 选飞升天赋（未实现） | 0x792a40 | 0x792ab0 | 0x1426470 | pdx_audio.cpp | choose_ascension_perk；_perk；SELECT_ASCENSION_PERK；header_line；ascension_perk_button |
| 0x251e220 | 扩张规划：殖民（colonize） | 0x791b90 | 0x791a70 | 0x147eb40 |  | COLONIZABLE_MISSING_TECH；TECHNAME；HABITABILTIY_TOO_LOW；EXPANSION_PLANNER_ALREADY_HAD_EXPANSION_ENTRY；EXPANSION_PLANNER_TARGET_UNREACHABLE_CURRENTLY |
| 0x2572528 |  | 0x78b010 | 0x78ae70 | 0x13cfe60 |  | SELECT_LEADER；RED_COLOR；NOT_ENOUGH_UNITY；election_cost；unity |
| 0x2572750 |  | 0x78a3c0 | 0x78a240 |  |  | DISMISS_LEADER_COST；COST；CAN_NOT_AFFORD_DISMISSING_LEADER；LEADER_UI_DISMISS_ENABLED；LEADER_NAME |
| 0x2572978 |  | 0x789790 | 0x7895c0 | 0x14bcaf0 | pdx_audio.cpp | INACTIVE_CIVIC；CIVIC；par_ui_holograph_unlocked；_unlocked；UNLOCK_COUNCIL_POSITION_TOOLTIP |
| 0x2572de8 |  | 0x786be0 | 0x786a30 | 0x10f3cc0 |  | cancel_research；esearch |
| 0x2572ea0 |  | 0x786e90 | 0x786c60 | 0x10f3cc0 |  | cancel_research；esearch |
| 0x25ab620 |  | 0x1ec3e70 | 0x1ec3990 | 0x10f9cd0 | pdx_audio.cpp | leader_trait_picked；game_year；leader_class；level；trait_chosen |

## 经济 / 市场 / 资源（2）

| 虚表 | 已知 | 校验 | 执行 | 投递处 | 源码 | 线索 |
|---|---|---|---|---|---|---|
| 0x25fce80 |  | 0x1ec9d40 | 0x1eca540 | 0x12ec530 |  | TRADE_TYPE_NOT_SELCTED；RESOURCE_NOT_SELECTED；INVALID_AMOUNT；INVALID_AMOUNT_ABOVE_MAX；MAX_AMOUNT |
| 0x2643ff0 |  | 0x1ecc1e0 | 0x1ecc570 | 0x16907a0 |  | NOT_OWNER_OF_POP；GALACTIC_MARKET_ACCESS |

## 事件 / 遗迹 / 异常（7）

| 虚表 | 已知 | 校验 | 执行 | 投递处 | 源码 | 线索 |
|---|---|---|---|---|---|---|
| 0x2570ad8 |  | 0x796510 | 0x7963e0 |  | archaeological_site.cpp | Stage；Excavator；Serial；.visible；arc_site. |
| 0x2570c48 |  | 0x795150 | 0x795100 | 0x1266410 |  | selected_event_option；save_game_id；game_year；event_key；option_id |
| 0x2570d00 |  | 0x795370 | 0x795310 | 0x126fc00 |  | selected_event_option；save_game_id；game_year；event_key；option_id |
| 0x258bbb8 |  | 0xaa7790 | 0xaa7100 | 0x9f3820 | eventcommands.cpp | Event %s added info about event selection. human %d, playerE；Event %s already selected. duplicate command by human %d, pl；Event %s by human %d, PlayerEventId %i；Event %s don't remove for human %d, PlayerEventId %d；Event %s removed from open player event : human %d, PlayerEv |
| 0x258bc70 | 选事件选项（answer_event） | 0xaa6f40 | 0xaa6260 | 0x9f3820, 0x1266410, 0x126fc00 | eventcommands.cpp | Event %s added info about event selection. selectedOption %d；Event %s selecting option %d by human %d, playerEventId %d, ；Event %s don't remove for human %d. selection %d, by human %；Event %s already selected. option %d, duplicate command by h；Null Event : option %d by human %d |
| 0x25f5210 |  | 0x1ed62e0 | 0x1ed60c0 | 0x1277bc0 |  | selected_event_option；save_game_id；game_year；event_key；option_id |
| 0x2615288 |  | 0x1ed2a00 | 0x1ed29b0 | 0x144c0c0 |  | selected_event_option；save_game_id；game_year；event_key；option_id |

## 联机 / 游戏控制（27）

| 虚表 | 已知 | 校验 | 执行 | 投递处 | 源码 | 线索 |
|---|---|---|---|---|---|---|
| 0x251bd40 |  | 0x1c8350 | 0x68d8c0 | 0x68f990 |  | Client ； Has Synched Out! ( |
| 0x2567078 |  | 0x1c8350 | 0x68f990 |  |  | Client ； Has Synched Out! ( |
| 0x2582de0 |  | 0x1c8350 | 0x1c504a0 |  |  | CHAT_ERROR_CREATE_MISSINGARG |
| 0x25894e0 |  | 0x1c8350 | 0xa634f0 |  |  | EXECUTING_POST_HOTJOIN_COMMANDS；Post hotjoin-commands executed.；mands executed.；ecuted. |
| 0x2589598 |  | 0xa62760 | 0xa63010 |  |  | EXECUTING_POST_HOTJOIN_COMMANDS；Post hotjoin-commands executed.；mands executed.；ecuted. |
| 0x2589708 |  | 0x1c8350 | 0xa63bc0 | 0xb8b370, 0xb8e050, 0xc31e00 | gamesetup.cpp | Adding Human: ；uman: ；, Hotjoin: ；EXECUTING_POST_HOTJOIN_LOAD_SYNC_COMMANDS；NAME |
| 0x2589878 |  | 0x1c8350 | 0xa63d20 | 0xb8e050 |  | EXECUTING_POST_HOTJOIN_LOAD_SYNC_COMMANDS；NAME |
| 0x2589c48 |  | 0x1c8350 | 0xa628f0 |  | ingamempcommands.cpp | True；False；Using Randomlog: ；Using Deep Scans: ；Using Saved Random:  |
| 0x259ec20 |  | 0xb8ce10 | 0xb8d820 | 0xb81dc0, 0xb8ce80, 0xc33360 | gui.cpp, oos_commands.cpp | RESYNC_STARTING!；ingame_lobby_window；Tried to get gui_type [%s] which does not exist；ok_popup_window；Tried to replace the non-existent gui_type with [%s] which a |
| 0x259ed90 |  | 0x1c8350 | 0xb8ea60 | 0xb8e050 |  | EXECUTING_POST_HOTJOIN_LOAD_SYNC_COMMANDS；NAME |
| 0x259ee48 |  | 0x78e2c0 | 0xb8e740 | 0xb8e050 |  | EXECUTING_POST_HOTJOIN_LOAD_SYNC_COMMANDS；NAME |
| 0x259efb8 |  | 0xb8f0a0 | 0xb8eea0 | 0xfd5680 |  | Game Over for ；r for ；No valid Player! |
| 0x259f070 |  | 0x1c8350 | 0xb8f0c0 | 0xb8b370, 0xb8e050, 0xc31e00 | gamecontrolcommands.cpp, gamesetup.cpp | Executing ；Adding Human: ；uman: ；, Hotjoin: ；EXECUTING_POST_HOTJOIN_LOAD_SYNC_COMMANDS |
| 0x259f1e0 |  | 0x1c8350 | 0xb8ae00 | 0xc322e0 | gamesetup.cpp | True；False；Using Randomlog: ；RECEIVED_GAMESERVER_ID；SERVERID |
| 0x259f298 |  | 0x1c8350 | 0xb8af50 | 0xb83f80, 0xc334d0 | gamesetup.cpp, ingamelobby.cpp | Player removed ；RemPlr: Local player is ； session id is ；multiplayer_list；Player  |
| 0x259f350 |  | 0xb8ba30 | 0xb8b370 |  |  | Adding Human: ；uman: ；, Hotjoin:  |
| 0x259f540 |  | 0xb8caf0 | 0xb8c680 | 0xb83f80, 0xb88310, 0xc1b8d0 | ingamelobby.cpp | Removing Human! Name: ；Name: ；, ID: ；Player removed ；RemPlr: Local player is  |
| 0x25a55b0 |  | 0x1c8350 | 0xa63600 |  | ingamempcommands.cpp, session.cpp | HOTJOIN_STARTING!；SERVER_HOTJOIN；are_you_sure_ban_long_desc；NAME；are_you_sure |
| 0x25a7670 |  | 0x1c8350 | 0xb8e050 | 0xc30950 |  | EXECUTING_POST_HOTJOIN_LOAD_SYNC_COMMANDS；NAME |
| 0x25a7dc0 |  | 0xc33d40 | 0xc33c60 | 0xb8b370 |  | Adding Human: ；uman: ；, Hotjoin:  |
| 0x25ecb78 |  | 0x1c8350 | 0x1c50f10 | 0x1204110, 0x1421010 |  | BASECHAT；mp_gamesetup_channel_window；mp_gamesetup_chat_entry；chat_inbox_window；ingame_mp_lobby_chat_channel_window |
| 0x275bf38 |  | 0x1c8350 | 0x1c4f860 |  |  | CHAT_ERROR_REPLY_MISSINGUSER；CHAT_ERROR_REPLY_MISSINGARG |
| 0x275bff0 |  | 0x1c4ff70 | 0x1c4fe80 | 0xb83f80, 0xc1b8d0, 0x1200730 | chat.cpp, ingamelobby.cpp | ChatUserLeftCommand invalid due to no chat instance!；Player removed ；RemPlr: Local player is ； session id is ；multiplayer_list |
| 0x275c0a8 |  | 0x1c4fd40 | 0x1c4fc40 |  | chat.cpp | ChatUserJoinedCommand invalid due to no chat instance! |
| 0x275c160 |  | 0x1c8350 | 0x1c502e0 |  |  | CHAT_ERROR_KICK_MISSINGARG；CHAT_ERROR_KICK_GLOBAL_CHAT；CHAT_ERROR_UNKNOWNUSER；NAME；CHAT_ERROR_KICK_NOTTHERE |
| 0x275c218 |  | 0x1c8350 | 0x1c50100 |  |  | CHAT_ERROR_INVITE_MISSINGARG；CHAT_ERROR_UNKNOWNUSER；NAME；CHAT_ERROR_INVITE_ALREADYTHERE；CHAT_BETWEEN_X_AND_Y |
| 0x275c658 |  | 0x1c553c0 | 0x1c55b70 | 0xc1b8d0 |  | PLAYER_LOST_DESC；playername；Title；PLAYER_LOST_TITLE；Description |

## 未分类（线索不足）（245）

| 虚表 | 已知 | 校验 | 执行 | 投递处 | 源码 | 线索 |
|---|---|---|---|---|---|---|
| 0x251dd18 |  | 0x77de20 | 0x77dca0 | 0x135a720 |  |  |
| 0x251dff8 |  | 0x7924f0 | 0x792590 | 0x140d390 |  | _selected；MEGASTRUCTURE_TOOLTIP_OVERCLOCK_COST_HEADER；_COST_HEADER；MEGASTRUCTURE_TOOLTIP_；ICON_VALUE_POSITIVE |
| 0x251e2d8 |  | 0x791ee0 | 0x791e10 | 0x14b3270, 0x14b73e0 |  | EXPANSION_PLANNER_CANCEL_EXPANSION_ENTRY_DESC；EXPANSION_PLANNER_CANCEL_EXPANSION_ENTRY |
| 0x251e390 |  | 0x7921e0 | 0x792280 | 0x14120f0 | megastructure_view.cpp | Clicked on the Megastructure upgrade button but there was no；Tried to upgrade a megastructure but it isn't possible；MEGASTRUCTURE_OVERCLOCKING_TAB；_TAB；MEGASTRUCTURE_ |
| 0x251e480 |  | 0x7919b0 | 0x7918c0 | 0x132dd30 |  |  |
| 0x251e538 |  | 0x791300 | 0x7912b0 | 0x13ae660 |  |  |
| 0x251e5f0 |  | 0x791770 | 0x7916c0 | 0x148cc70 |  |  |
| 0x251e6a8 |  | 0x791560 | 0x791510 | 0x13727d0 |  |  |
| 0x251e760 |  | 0x790350 | 0x790300 | 0x1292ed0 |  |  |
| 0x251e818 |  | 0x790cb0 | 0x790bf0 | 0x1491460 |  | EMERGENCY_ELECTION_BAD_GOVERNMENT_TYPE；EMERGENCY_ELECTION_CANT_AFFORD；CURRENT；REQUIRED；ELECTION_ALREADY_ONGOING |
| 0x251e8d0 |  | 0x7907a0 | 0x790740 |  |  |  |
| 0x251e988 |  | 0x7907a0 | 0x790840 | 0xcc8780 |  |  |
| 0x251ea40 |  | 0x7901d0 | 0x790180 | 0x1295100 |  |  |
| 0x251eaf8 |  | 0x790580 | 0x790440 | 0xcb3020, 0x13c4cf0 |  |  |
| 0x251fad0 |  | 0x2d33e0 | 0x21dc2d0 | 0x87af00, 0xa29080, 0xa31680 |  |  |
| 0x255f5b8 |  | 0xb5cac0 | 0xb5c970 | 0x1155f50 |  |  |
| 0x255f7e0 |  | 0xb5d990 | 0xb5d890 | 0x119b110, 0x142ada0 |  |  |
| 0x255fd00 |  | 0xb4d410 | 0xb4d370 | 0x10ed7c0, 0x1162ed0, 0x1165cb0 |  |  |
| 0x255ffe0 |  | 0xb53f50 | 0xb53f00 |  |  |  |
| 0x2560098 |  | 0xb53db0 | 0xb53c30 |  |  |  |
| 0x2560208 |  | 0xb5c2e0 | 0xb5c190 | 0x1281500 |  |  |
| 0x25602c0 |  | 0xb5bff0 | 0xb5be80 | 0x13b0910 |  |  |
| 0x2566e50 |  | 0x1c8350 | 0x68fde0 |  | oos_commands.cpp | RESYNC_STARTING! |
| 0x2566f08 |  | 0x690130 | 0x690090 |  |  |  |
| 0x2566fc0 |  | 0x1c8350 | 0x68dd80 |  |  |  |
| 0x2567130 |  | 0x1c8350 | 0xb8f850 |  | gamecontrolcommands.cpp | Executing  |
| 0x256f4a8 |  | 0x782620 | 0x782550 | 0x133de60 |  |  |
| 0x256f560 |  | 0x782060 | 0x782000 | 0x131c9a0 |  |  |
| 0x256f618 |  | 0x7822b0 | 0x7821e0 | 0x133d130, 0x133da00, 0x133db40 |  |  |
| 0x256f6d0 |  | 0x781e90 | 0x781e30 | 0xf1d340 |  |  |
| 0x256fa68 |  | 0x780e30 | 0x780c80 | 0x134b1b0 |  |  |
| 0x256fc90 |  | 0x780060 | 0x77ffe0 | 0x13367b0 |  |  |
| 0x256feb8 |  | 0x780f80 | 0x780c80 |  |  |  |
| 0x25700e0 |  | 0x77f140 | 0x77efd0 | 0x11a5500 |  | standard_dialog；_dialog；ESTABLISH_BRANCH_OFFICE_TITLE；ESTABLISH_BRANCH_OFFICE_CRIMINAL_SYNDICATE_DESC；ESTABLISH_BRANCH_OFFICE_DESC |
| 0x2570968 |  | 0x799530 | 0x799470 | 0x12c3030 |  |  |
| 0x2570a20 |  | 0x795cd0 | 0x795880 | 0x168c780 | commands_country.cpp | artifact_action.；.ai_weight |
| 0x2570b90 |  | 0x7955f0 | 0x795530 | 0x12654c0 |  |  |
| 0x2570db8 |  | 0x794e30 | 0x794f80 | 0x167e9f0 |  |  |
| 0x2570e70 |  | 0x798000 | 0x7980c0 | 0x1700e60 |  |  |
| 0x2570f28 |  | 0x798fe0 | 0x798770 | 0x1678690 | commands_country.cpp | astral_action.；ction.；.ai_weight |
| 0x2570fe0 |  | 0x78e2c0 | 0x797c50 |  |  |  |
| 0x2571150 |  | 0x786e90 | 0x797b80 | 0x13fe640, 0x13feb60, 0x13ff200 |  | Wrapping array growing, GetSize(): %d GetCapacity(): %d |
| 0x2571208 |  | 0x796f40 | 0x7974b0 | 0xcf17a0, 0x12ef630 |  | CALL_IN_FAVORS_RESOULTION_CAP |
| 0x25714e8 |  | 0x78e2c0 | 0x793eb0 | 0x16e2150 |  |  |
| 0x25715a0 |  | 0x793110 | 0x7931b0 |  |  |  |
| 0x2571658 |  | 0x793870 | 0x7938d0 |  |  |  |
| 0x2571710 |  | 0x78fdb0 | 0x78fd30 |  |  |  |
| 0x25717c8 |  | 0x786e90 | 0x78ffe0 |  |  |  |
| 0x2571938 |  | 0x78e2c0 | 0x78ef20 |  |  |  |
| 0x25719f0 |  | 0x78e2c0 | 0x78e900 |  | ai_country.cpp |  |
| 0x2571c18 |  | 0x790930 | 0x7908b0 |  |  |  |
| 0x2571d88 |  | 0x78c2d0 | 0x78c280 | 0x11a42b0 |  |  |
| 0x2571ef8 |  | 0x78c070 | 0x78bf60 | 0x14bc540, 0x14c56e0 |  |  |
| 0x2572068 |  | 0x78e6d0 | 0x78e5a0 | 0x10e9920 |  |  |
| 0x2572158 |  | 0x78e2c0 | 0x78e180 | 0x13d2d30 |  |  |
| 0x2572210 |  | 0x786e90 | 0x78e410 |  |  |  |
| 0x25722c8 |  | 0x78e010 | 0x78df80 | 0x13bfee0 |  |  |
| 0x2572380 |  | 0x786e90 | 0x78d7c0 |  |  |  |
| 0x25725e0 |  | 0x78ac80 | 0x78ac30 | 0x13ccc10, 0x13ccd50 |  |  |
| 0x2572698 |  | 0x786e90 | 0x78a9c0 | 0xa31680 |  |  |
| 0x2572808 |  | 0x789fa0 | 0x789e80 | 0x11a6fc0 |  |  |
| 0x25728c0 |  | 0x789cd0 | 0x789c00 | 0x11a6fc0, 0x1250be0 |  |  |
| 0x2572a30 |  | 0x789b50 | 0x789a50 |  |  |  |
| 0x2572ae8 |  | 0x786e90 | 0x78a8a0 | 0x7b6270, 0x10fb300, 0x1102a70 |  |  |
| 0x2572bc0 |  | 0x786e90 | 0x787530 | 0x10da430 |  |  |
| 0x2572c78 |  | 0x787440 | 0x787240 | 0x17032f0 |  |  |
| 0x2572d30 |  | 0x787080 | 0x786ef0 | 0x17034b0 |  |  |
| 0x25730c8 |  | 0x788650 | 0x7884c0 |  |  |  |
| 0x2573180 |  | 0x787a70 | 0x7876e0 |  |  | REFORM_IMPOSSIBLE；AUTH；TRIGGER_FAIL；TRIGGER_HAS_GOVERNMENT_AUTHORITY；TRIGGER_HAS_CIVIC |
| 0x2573238 | 选研究（research） | 0x7869c0 | 0x7868a0 | 0x10f5510 |  |  |
| 0x2578240 |  | 0xb93fc0 | 0xb93d00 | 0x87af00, 0x87bb90, 0x1681ea0 |  |  |
| 0x25877b8 |  | 0xb4ccf0 | 0xb4c820 | 0x9c8480, 0x1052d60, 0x118c7e0 |  | Wrapping array growing, GetSize(): %d GetCapacity(): %d |
| 0x2588268 |  | 0x1c8350 | 0xa6a0a0 | 0xa3e2d0 |  |  |
| 0x25883a0 |  | 0x1c8350 | 0xa6a790 |  |  |  |
| 0x2588458 |  | 0x1c8350 | 0xa6a800 |  |  |  |
| 0x2588510 |  | 0x1c8350 | 0xa6a870 |  |  |  |
| 0x2589200 |  | 0xa64180 | 0xa64390 | 0xbefe40 |  |  |
| 0x25892b8 |  | 0xa64180 | 0xa63db0 | 0xa321e0 |  |  |
| 0x2589370 |  | 0xa642e0 | 0xa641d0 | 0xa63db0 |  |  |
| 0x2589428 |  | 0xa642e0 | 0xa647e0 | 0xa64390 |  |  |
| 0x2589650 |  | 0xa63ba0 | 0xa63ac0 | 0x2ecf40 | gamestate.cpp | It is a new day: ；Performance run took ；Run Finished |
| 0x25897c0 |  | 0x1c8350 | 0xa63880 |  |  | GAME_RESUME_IN；VALUE |
| 0x2589930 |  | 0xa62760 | 0xa63d30 | 0xfe16f0 |  | Berserk AI is now ON；w ON；Berserk AI is now OFF；w OFF |
| 0x25899e8 |  | 0xa62760 | 0xa63c70 | 0xfe19a0 |  | AI anomalies for Humans are now ON； Humans are now ON；AI anomalies for Humans are now OFF； Humans are now OFF |
| 0x2589aa0 |  | 0xa62760 | 0xa63d10 | 0xfe1c70 |  | Human anomalies for AI are now ON；for AI are now ON；Human anomalies for AI are now OFF；for AI are now OFF |
| 0x2589b58 |  | 0xa62760 | 0xa62570 |  |  |  |
| 0x2589d00 |  | 0x1c8350 | 0xa6acb0 |  |  |  |
| 0x2589db8 |  | 0x1c8350 | 0xa6a960 |  |  |  |
| 0x25961c8 |  | 0xaf9cb0 | 0xaf9a60 | 0x12a95b0, 0x12ad9b0, 0x12ada50 |  |  |
| 0x2598bc0 |  | 0xb5cca0 | 0xb639a0 |  |  | Wrapping array growing, GetSize(): %d GetCapacity(): %d |
| 0x2598c78 |  | 0xb63c00 | 0xb63ad0 | 0x11a0fe8, 0x11a11bc |  |  |
| 0x2598f58 |  | 0x78e2c0 | 0xb64560 | 0x139c9d0 |  |  |
| 0x2599010 |  | 0xb5f160 | 0xb5f3c0 |  |  |  |
| 0x25990c8 |  | 0xb5fd00 | 0xb5fb80 |  |  |  |
| 0x2599518 |  | 0xb62740 | 0xb62590 | 0x11a0be0 |  |  |
| 0x25995d0 |  | 0xb62b90 | 0xb629c0 | 0x11a0d80 |  |  |
| 0x2599800 |  | 0xb5cca0 | 0xb5cc30 | 0x1603e10 |  |  |
| 0x25998b8 |  | 0xb5cca0 | 0xb5ccf0 |  |  |  |
| 0x2599970 |  | 0xb5d0b0 | 0xb5d340 | 0x11938b0 |  |  |
| 0x2599a28 |  | 0xb5d620 | 0xb5d560 | 0x1199d10 |  |  |
| 0x2599ae0 |  | 0xb5de40 | 0xb5dc20 |  |  |  |
| 0x2599b98 |  | 0xb5df80 | 0xb5e520 | 0x125dd00, 0x16ced70 |  | Wrapping array growing, GetSize(): %d GetCapacity(): %d；COMMAND_LIMIT_VALUE；CURRENT；LIMIT |
| 0x2599c70 |  | 0xb5e9b0 | 0xb5ea60 | 0x125dd00, 0x16010c0 |  | Wrapping array growing, GetSize(): %d GetCapacity(): %d |
| 0x2599d28 |  | 0xb5e9b0 | 0xb5ed80 | 0x16050d0 |  |  |
| 0x2599de0 |  | 0xb5cca0 | 0xb5eeb0 |  |  |  |
| 0x2599e98 |  | 0xb5cca0 | 0xb5f010 |  |  |  |
| 0x2599f50 |  | 0xb5f160 | 0xb5f1b0 |  |  |  |
| 0x259a008 |  | 0xb582f0 | 0xb581a0 | 0xd5de80, 0x1198bf0, 0x12684a0 |  |  |
| 0x259a0c0 |  | 0xb585f0 | 0xb585a0 | 0xcc8780, 0x115a070 |  |  |
| 0x259a178 |  | 0xb587f0 | 0xb58790 | 0x1159500 |  |  |
| 0x259a230 | 舰队自动化（automate_fleet） | 0xb58bc0 | 0xb58ae0 | 0xcc8780, 0x1165cb0, 0x1171400 |  | Wrapping array growing, GetSize(): %d GetCapacity(): %d |
| 0x259a3a0 |  | 0xb5ae70 | 0xb59910 | 0x1165690, 0x1190050 |  |  |
| 0x259a478 |  | 0xb5b410 | 0xb5b310 | 0x1177500 |  |  |
| 0x259a6a0 |  | 0xb52830 | 0xb524e0 | 0x10ed9f0, 0x1196dfc, 0x179bb70 |  |  |
| 0x259a758 |  | 0xb52a30 | 0xb529c0 | 0x1158910 |  |  |
| 0x259a980 |  | 0xb57930 | 0xb57010 | 0xcc8780, 0xd5ca2e, 0x115daf4 |  |  |
| 0x259aa38 | 舰队移动（move_fleet） | 0xb4d990 | 0xb4d660 | 0x1052d60, 0x10553c0, 0x105aadd |  |  |
| 0x259ac60 |  | 0xb4e6c0 | 0xb4e630 |  |  |  |
| 0x259ad18 |  | 0xb4ea80 | 0xb4e7f0 |  |  |  |
| 0x259ae88 |  | 0xb50230 | 0xb4ff20 | 0x134c090, 0x147eb40 |  |  |
| 0x259af40 |  | 0xb50590 | 0xb504c0 | 0x147f560 |  |  |
| 0x259eb68 |  | 0xb8d750 | 0xb8ce80 | 0xc31190, 0xfccb80, 0xfcd210 |  | on_new_country_selected；elected；Could not find on action '%s'；Please specify ID of the country；D of the country |
| 0x259ecd8 |  | 0x1c8350 | 0xb8dab0 | 0x1208b20, 0x157f280, 0x1580740 |  |  |
| 0x259ef00 |  | 0xb8ee20 | 0xb8ec50 | 0x1230680 |  |  |
| 0x259f128 |  | 0xb8f4d0 | 0xb8f2b0 | 0x10222b0 | gamecontrolcommands.cpp | button_effect.；ffect.；.effect |
| 0x259f448 |  | 0xb8ba30 | 0xb8be80 |  | gamecontrolcommands.cpp | ', with machine id: ；Sending sync response, machine id:  |
| 0x259f5f8 |  | 0xb8ce10 | 0xb8cbc0 |  |  |  |
| 0x259f798 |  | 0xb94ca0 | 0xb94b00 | 0x16822a0 |  | SPECIMEN_STORAGE_COOLDOWN_ACTIVE_TT；DAYS；DATE |
| 0x259f850 |  | 0xb951a0 | 0xb950d0 | 0x16826c0 |  |  |
| 0x259f908 |  | 0xb953a0 | 0xb954b0 | 0x168a350 | pdx_audio.cpp | ga_vivarium_cull |
| 0x259f9c0 |  | 0xb95690 | 0xb95740 | 0x1686c70, 0x1686dc0 |  |  |
| 0x259fa78 |  | 0xb95690 | 0xb958e0 | 0x167f650 |  |  |
| 0x259fb30 |  | 0xb94470 | 0xb943d0 | 0x1681ea0 | pdx_audio.cpp | ga_exhibition_unlock；lock |
| 0x259fbe8 |  | 0xb948f0 | 0xb945c0 | 0x16831a0 | pdx_audio.cpp | ga_specimen_sell |
| 0x25a0200 |  | 0xb9eba0 | 0xb9ea00 | 0x10a02e0 |  | SUPPORT_PROPOSED；OPPOSE_PROPOSED；ABSTAIN_PROPOSED；VETO_HIGHLIGHTED；COST |
| 0x25a02b8 |  | 0xb9f440 | 0xb9f370 | 0x10a02e0 |  | EMERGENCY_MEASURE_COOLDOWN；DAYS；EMERGENCY_MEASURE_ALREADY_VOTING；SUPPORT_PROPOSED；OPPOSE_PROPOSED |
| 0x25a0370 |  | 0xb9fc30 | 0xb9fb40 | 0xcf17a0, 0x10a02e0 |  | SUPPORT_PROPOSED；OPPOSE_PROPOSED；ABSTAIN_PROPOSED；VETO_HIGHLIGHTED；COST |
| 0x25a0428 |  | 0xb9ff70 | 0xb9fd50 | 0x10a02e0 |  | SUPPORT_PROPOSED；OPPOSE_PROPOSED；ABSTAIN_PROPOSED；VETO_HIGHLIGHTED；COST |
| 0x25a0650 |  | 0xb9b1c0 | 0xb9b120 | 0x10932b0 |  |  |
| 0x25a0708 |  | 0xb9b4d0 | 0xb9b310 | 0x1094620 |  |  |
| 0x25a07c8 |  | 0xb9b1c0 | 0xb9b790 | 0x1093480 |  |  |
| 0x25a1ca0 |  | 0xbd6710 | 0x21dc2d0 |  |  |  |
| 0x25a1d58 |  | 0xbd6710 | 0x21dc2d0 |  |  |  |
| 0x25a1e10 |  | 0xbd6710 | 0x21dc2d0 |  |  |  |
| 0x25a1ec8 |  | 0xbd6710 | 0x21dc2d0 |  |  |  |
| 0x25a1f80 |  | 0xbd6710 | 0x21dc2d0 |  |  |  |
| 0x25a2038 | 加入建造队列：建筑 / 区划 / 舰船（build） | 0xbd48f0 | 0xbd49b0 | 0x13314c0, 0x13337d0, 0x1337e20 |  |  |
| 0x25a23d0 |  | 0xbd5100 | 0xbd5040 | 0xcd08f0, 0x16bfc20, 0x1717cd0 |  |  |
| 0x25a3210 |  | 0xbee970 | 0xbee920 | 0x1434570 |  |  |
| 0x25a32c8 |  | 0xbee620 | 0xbee840 | 0x1433be0, 0x1787f50 |  |  |
| 0x25a3380 |  | 0xbee620 | 0xbee400 | 0x1433be0, 0x1787f50 |  |  |
| 0x25a3438 |  | 0xbee1a0 | 0xbee130 | 0x13b0ca0 |  | INVALID_NAME |
| 0x25a59c8 |  | 0xc1e290 | 0xc1e080 |  |  |  |
| 0x25a5a80 |  | 0xc1de50 | 0xc1de00 | 0xa40b90 |  |  |
| 0x25a79d8 |  | 0x1c8350 | 0xb8c4d0 | 0xc334d0 | gamecontrolcommands.cpp, gamesetup.cpp | Sending sync response, machine id: ；CGameSetup::SyncConfiguration() |
| 0x25a7ae0 |  | 0xc342b0 | 0xc34290 |  |  | Removing Human! Name: ；Name: ；, ID:  |
| 0x25a7b98 |  | 0xc344c0 | 0xc34380 |  |  |  |
| 0x25a7c50 |  | 0xc33fc0 | 0xc33fa0 | 0x1205273 |  |  |
| 0x25a7d08 |  | 0xc340d0 | 0xc340b0 |  |  |  |
| 0x25a7e78 |  | 0xc33eb0 | 0xc33da0 |  |  |  |
| 0x25a7f30 |  | 0xc35a90 | 0xc35f50 | 0xc35bb0 |  |  |
| 0x25a7fe8 |  | 0x1c8350 | 0xc36240 |  |  |  |
| 0x25a80a0 |  | 0x1c8350 | 0xc35bb0 |  |  |  |
| 0x25a8190 |  | 0xc352a0 | 0xc35200 |  |  |  |
| 0x25a8248 |  | 0xc35a90 | 0xc358c0 |  |  |  |
| 0x25aaa48 |  | 0x1ecc9a0 | 0x1ecc950 | 0x12ea090 |  | pickup_invalid_operator；pickup_invalid_contract；pickup_already_by_other；pickup_operator_max_capacity_reached；MAX_AMOUNT |
| 0x25aab00 |  | 0x1ecdd50 | 0x1ecdbe0 | 0x1533210, 0x1539a40, 0x19475b0 |  | Invalid: Type is not a contract；cancel_contract_available_in_years；TIME；DATE；cancel_contract_not_available |
| 0x25aabb8 |  | 0x1ec9450 | 0x1ec9250 |  |  |  |
| 0x25aae98 |  | 0x1ec4b00 | 0x1ec4a70 | 0x156b2c0 |  |  |
| 0x25aaf50 |  | 0x1ec4d40 | 0x1ec4cf0 | 0x170b270 |  | ACCORD_NOT_UNLOCKED；active_accord.；ccord.；.ai_will_do |
| 0x25ab178 |  | 0x1ec5cf0 | 0x1ec5600 | 0x16e6c80 | commands_ideology.cpp | ideology_action.；.ai_weight；.cancel_ai_weight |
| 0x25ab230 |  | 0x1ec53f0 | 0x1ec5330 | 0x16e6c80 | commands_ideology.cpp | ideology_action.；.ai_weight；.cancel_ai_weight |
| 0x25ab2e8 |  | 0x1ec6e70 | 0x1ec6ce0 | 0x145cc00 |  | ONLY_IDEOLOGY_CUSTODIAN_CAN_SELECT_TENET；INVALID_TENET_GIVEN；TENET；TIER；SELECTED_TENETS_MAX_AMOUNT_REACHED |
| 0x25ab3a0 | 市场卖出（market sell） | 0x1ec9a20 | 0x1ec9aa0 | 0x1699ad0 |  |  |
| 0x25ab458 |  | 0x1ec22d0 | 0x1ec2260 |  |  | MEGASTRUCTURE_UPGRADE_REMAINING；DAYS；MEGASTRUCTURE_DISMANTLE_DIALOG_DESC；MEGASTRUCTURE_DISMANTLE_DIALOG_TITLE；standard_dialog |
| 0x25ab6d8 |  | 0x1ec3850 | 0x1ec37c0 | 0x14de6f0 |  |  |
| 0x25ab790 |  | 0x1ec35e0 | 0x1ec3580 | 0x14d4cd0 |  |  |
| 0x25ab848 |  | 0x1ec8b00 | 0x1ec8b90 | 0x1665390 |  |  |
| 0x25ab900 |  | 0x1ec88d0 | 0x1ec8980 | 0x16650d0 |  |  |
| 0x25ab9b8 |  | 0x1ec33a0 | 0x1ec3090 | 0x14d4cd0, 0x14d5b50, 0x14de6f0 |  | TWO_NAMES_FORMAT；first；second |
| 0x25aba70 |  | 0x1ec3030 | 0x1ec2fe0 |  |  |  |
| 0x25abb28 |  | 0x1ec2e20 | 0x1ec2db0 | 0x1107170, 0x1330b70, 0x1395dc0 |  |  |
| 0x25abbe0 |  | 0x1ec8b00 | 0x1ec8d40 | 0x1665530 |  |  |
| 0x25ac2c8 |  | 0x1ed10a0 | 0x1ed0fa0 |  |  |  |
| 0x25ac4f0 |  | 0x1ebdd40 | 0x1ebdcb0 |  |  |  |
| 0x25ad2e8 |  | 0x1ed26d0 | 0x1ed21a0 | 0x14473b0 | commands_espionage.cpp | on_operation_cancelled；celled；Could not find on action '%s'；ESPIONAGE_OPERATION_NOT_OWNER；GFX_ |
| 0x25d2d00 |  | 0x1ec4400 | 0x1ec43a0 |  | pdx_audio.cpp | click_decline_action；tion |
| 0x25e1358 |  | 0x1ec42c0 | 0x1ec41a0 | 0x1198bf0, 0x119e660, 0x1265290 |  |  |
| 0x25f3238 |  | 0x786e90 | 0x1ecff40 | 0x125ed80 |  |  |
| 0x25f6ca8 |  | 0x1ed6530 | 0x1ed64e0 | 0x1292090 |  | waystation_wrong_owner；INVALID_NAME |
| 0x25fa3a0 |  | 0x1ecfb50 | 0x1ecfb00 | 0x12b67f0 |  |  |
| 0x25fc6a8 |  | 0x1ecd850 | 0x1ecd0d0 | 0x12e5e30 | gamestate.cpp | CIssueContractCommand；mmand；Mission type has location but the mission has no location se；issue_system_issuer_full；issue_system_all_full |
| 0x25fcd10 |  | 0x1eca630 | 0x1eca7d0 | 0x12ec530 |  |  |
| 0x25fcdc8 |  | 0x1c8350 | 0x1eca5b0 | 0x12ec430, 0x169b2b0 |  |  |
| 0x2604a88 |  | 0x1ed6a10 | 0x1ed68f0 | 0x132f4d0 |  |  |
| 0x26119c0 |  | 0x1ec24c0 | 0x1ec2450 | 0x14126a0 |  | MEGASTRUCTURE_UPGRADE_REMAINING；DAYS |
| 0x26151d0 |  | 0x1ed2cb0 | 0x1ed2c50 | 0x1447510 |  |  |
| 0x2615340 |  | 0x1ed18f0 | 0x1ed16d0 | 0x1445fe0 |  | autolaunch_area；ch_area；checked |
| 0x2616000 |  | 0x1ec7af0 | 0x1ec7900 | 0x145ca50, 0x16e8580 |  | ONLY_IDEOLOGY_CUSTODIAN_CAN_REROLL_TENET；IDEOLOGY_REROLL_TENET_COOLDOWN；DAYS；REROLL_TENET；HEADER |
| 0x26163c0 |  | 0x1ec6590 | 0x1ec6530 | 0x145dba0 |  | CANNOT_CUSTOMIZE_IDEOLOGY |
| 0x2616478 |  | 0x1ec5e80 | 0x1ec5e10 | 0x145dba0 |  | CANNOT_RENAME_IDEOLOGY；RENAME_NAME_EMPTY_DESC |
| 0x2625018 |  | 0x1ed6cc0 | 0x1ed6c50 | 0x1526b00 |  |  |
| 0x26250d0 |  | 0x21dc2d0 | 0x21dc2d0 |  |  |  |
| 0x2625188 |  | 0x21dc2d0 | 0x21dc2d0 |  |  |  |
| 0x2625240 |  | 0x1ed6dd0 | 0x1ed6d80 | 0x1529170 |  | FOCUS_CARD_CANNOT_AFFORD_DISMISS_COST；COST；FOCUS_CARD_CANNOT_AFFORD_DISMISS_COOLDOWN；TIME；DATE |
| 0x2625ae8 |  | 0x1534290 | 0x15341f0 | 0x16ff3b0 |  |  |
| 0x2625ba0 |  | 0x152fa10 | 0x152fcd0 | 0x16fe790 |  |  |
| 0x2625c98 |  | 0x1533f10 | 0x1533e50 | 0x1531c10, 0x1541700, 0x1702da0 |  |  |
| 0x2625d50 |  | 0x15340c0 | 0x1534060 | 0x15316c0, 0x153fb30, 0x1542c60 |  |  |
| 0x2625e08 |  | 0x152fa10 | 0x152fab0 | 0x1542850 |  |  |
| 0x2627028 |  | 0x15448c0 | 0x1544830 | 0x153bfd0 |  |  |
| 0x26270e0 |  | 0x15445f0 | 0x1544590 | 0x153ca40 |  |  |
| 0x2627198 |  | 0x15445f0 | 0x1544730 | 0x153c8d0 |  |  |
| 0x2627250 |  | 0x1544320 | 0x1544460 | 0x153d3a0 |  |  |
| 0x2627308 |  | 0x1544320 | 0x1544290 | 0x153d510 |  |  |
| 0x26273c0 |  | 0x1544050 | 0x1543ff0 | 0x153e860 |  |  |
| 0x2627478 |  | 0x1544050 | 0x1544190 | 0x153e6f0 |  |  |
| 0x2627530 |  | 0x15340c0 | 0x1543ef0 | 0x153fc80 |  |  |
| 0x26275e8 |  | 0x1533f10 | 0x1543d90 | 0x15417f0 |  |  |
| 0x26276b0 |  | 0x15448c0 | 0x1544a00 | 0x153be60 |  |  |
| 0x262c1a0 |  | 0x1ec49b0 | 0x1ec4820 | 0x156ae30 |  |  |
| 0x262c258 |  | 0x1ec50e0 | 0x1ec5030 | 0x156da60 |  |  |
| 0x2637f90 |  | 0xb5e9b0 | 0x1ed0070 | 0x1604f90 |  |  |
| 0x2644500 | 市场买入（market buy） | 0x1ec96b0 | 0x1ec9720 | 0x1699ad0 |  |  |
| 0x2645d18 |  | 0x1ed8c30 | 0x21dc2d0 |  |  |  |
| 0x2645dd0 |  | 0x1ed8c30 | 0x1ed8b10 | 0x16b1530 | pdx_audio.cpp | invalid_action；action |
| 0x2645e88 |  | 0x1ed8c30 | 0x21dc2d0 |  |  |  |
| 0x2645f40 |  | 0x1ed8c30 | 0x1ed8bd0 | 0x16b1530 | pdx_audio.cpp | invalid_action；action |
| 0x264b650 |  | 0x1ed74c0 | 0x1ed7310 |  |  | FOCUS_PRIORITY_SET_CURRENT_MESSAGE；CATEGORY；FOCUS_PRIORITY_SET_CURRENT_QUESTION；FOCUS_PRIORITY_SET_CURRENT_TITLE；HEADER |
| 0x264b9c8 |  | 0x1534290 | 0x1ed7810 | 0x16ff3b0 |  |  |
| 0x264d7e0 |  | 0x1ed0650 | 0x1ed05b0 | 0x1714ba0, 0x1716430 |  |  |
| 0x2758ca8 |  | 0x1c0f220 | 0x1c0f010 |  | largefile.cpp | received chunk ；, for id ；, progress ；missing large file handle (chunk received)；send received chunk  |
| 0x2758d60 |  | 0x1c0e7a0 | 0x1c0e490 |  | largefile.cpp | CStartFileTransfer Name: ；, size: ；, checksum: ；missing large file handle (CStartFileTransfer::Execute)；Appending # |
| 0x2758e18 |  | 0x1c0ece0 | 0x1c0eb70 |  | largefile.cpp | CSendChunk Execute: chunk ；CSendChunk Execute FAIL: chunk ；Sending blob size ；, chunk ；, to id  |
| 0x275bc68 |  | 0x1c8350 | 0x1c50b90 |  |  |  |
| 0x275c710 |  | 0x1c553c0 | 0x1c55810 |  |  |  |
| 0x278af48 |  | 0x1ebda80 | 0x1ebd8d0 | 0x11d09d0 |  |  |
| 0x278b2f8 |  | 0x1ec13d0 | 0x1ec1320 |  |  |  |
| 0x278b3b0 |  | 0x1ec4640 | 0x1ec45f0 | 0xf9e3f0 |  |  |
| 0x278b5b0 |  | 0x1ec9170 | 0x1ec8f20 |  |  |  |
| 0x278bb30 |  | 0x1ed0380 | 0x1ed02f0 | 0x15ff580 |  |  |
| 0x278bd28 |  | 0x1ed45b0 | 0x1ed4550 |  |  |  |
| 0x278bde0 |  | 0x1ed45b0 | 0x1ed46a0 |  |  |  |
| 0x278be98 |  | 0x1ed3ff0 | 0x1ed3ed0 |  |  |  |
| 0x278bf50 |  | 0x690130 | 0x1ed4310 | 0xf9e3f0, 0xf9f2f0 |  |  |

