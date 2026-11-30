#pragma once
// 市场买卖（命令层）：和市场界面点 +100 / -100 按钮一样，走游戏自己的检查和命令（扣贸易值 / 资源由游戏负责）。
// 【只能在主线程调用】
#include <cstdint>
#include <string>

namespace bridge::market {

bool init(void* alloc, void* post, void** resource_db);

// resource = 资源名（minerals / food / energy / alloys / consumer_goods …）；lots = 手数（每手数量见资源 market_amount，
// 矿物 / 食物 / 能量 100，合金 25）；sell = 卖出（否则买入）；dry_run = 只问游戏能不能成交。
bool trade(const std::string& resource, int lots, bool sell, bool dry_run, std::string& out);

}  // namespace bridge::market
