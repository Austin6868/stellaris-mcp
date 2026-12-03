"""Market: one-off trades and monthly trades.

Split out of actions_registry.py (2026-12-02); see actions_registry.py for how the parts are loaded."""
from __future__ import annotations

from .actions_core import _as_list_any, _f_or_none, action


# ---------------- 市场（命令层，和市场界面点 +100 / -100 一样：花 / 得贸易值，价格随买卖浮动） ----------------

@action('market', '【dry_run=false 时会改动游戏，须皇帝在本会话批准】在内部市场买卖资源，货币是贸易值（trade）。'
        'lots = 手数：矿物 / 食物 / 能量 / 消费品每手 100，合金每手 25。dry_run=true 只问游戏能不能成交（不花钱）。'
        '返回 trade_cost / trade_gain（含 30% 手续费，卖出实得可能向下取整）和 trade_per_unit；价格随每次买卖浮动',
        params={'resource': 'minerals / food / energy / alloys / consumer_goods …', 'lots': '手数（1～1000）',
                'side': 'buy 或 sell', 'dry_run': '只检查，默认 false'})
def _market(ctx, resource: str, lots, side: str = 'buy', dry_run: bool = False) -> dict:
    side = str(side).lower()
    if side not in ('buy', 'sell'):
        raise ValueError('side 只能是 buy / sell')
    import re
    r = ctx.pipe().market_trade(str(resource), int(lots), sell=(side == 'sell'), dry_run=bool(dry_run))
    out = r.get('output') or ''
    res = {'ok': bool(r.get('game_ok')), 'output': out, 'dry_run': bool(dry_run)}
    m = re.search(r'\((\d+) units\)', out)
    if m:
        res['units'] = int(m.group(1))
    m = re.search(r'(cost|gain) ([0-9.]+) trade', out)
    if m:
        res['trade_' + m.group(1)] = float(m.group(2))  # 含 30% 市场手续费；卖出实得可能向下取整
    m = re.search(r'\(([0-9.]+) per unit', out)
    if m:
        res['trade_per_unit'] = float(m.group(1))
    return res


# ---------------- 每月自动市场交易（2026-12-02，录制 + 静态分析；大臣缺口"每月市场单"） ----------------
# 命令见 signatures.h kMonthlyTrade*。**游戏校验只查数量（0 → Invalid Amount、> 20000 → Max amount…），不查资源能不能交易、
# 也不查要改 / 删的编号存不存在**（2207 dry-run：卖 unity、删编号 5 都说接受）——这里拦。
_MARKET_BASIC = ('energy', 'minerals', 'food', 'alloys', 'consumer_goods')


def _monthly_trades(s) -> tuple:
    """(我方每月交易 [{id, side, resource, amount, price}], 下一个编号)。
    【已核对 2208，大臣实投 4 条】存档 market.monthly_trades = [{trade_data: {trade_type: market_sell|market_buy, resource, country},
    amount, price, id}]（全部国家一张表，按 country 过滤）；market.next_monthly_trade_item_id。"""
    m = s._section('market') or {}
    me = str(s.player_country_id())
    rows = []
    for t in _as_list_any(m.get('monthly_trades')):
        if not isinstance(t, dict):
            continue
        td = t.get('trade_data') or {}
        if str(td.get('country')) != me:
            continue
        rows.append({'id': int(t['id']) if str(t.get('id', '')).lstrip('-').isdigit() else t.get('id'),
                     'side': 'sell' if td.get('trade_type') == 'market_sell' else 'buy' if td.get('trade_type') == 'market_buy' else td.get('trade_type'),
                     'resource': td.get('resource'), 'amount': _f_or_none(t.get('amount')), 'price': _f_or_none(t.get('price'))})
    return rows, m.get('next_monthly_trade_item_id')


def monthly_trade_fills(s) -> list:
    """Our monthly orders vs what the game actually executed: budget.<month>.trade_balance.monthly_trades holds the executed
    amounts per resource (a resource is absent in a month whose order did not execute). Minister 2436.11: the volatile motes buy
    (42/month) executed in 2 of 4 observed months while every other order always did. Rows: {id, side, resource, ordered,
    last_month, this_month}."""
    _, c = s.country(None)
    b = c.get('budget') or {}
    done = {p: ((b.get(p) or {}).get('trade_balance') or {}).get('monthly_trades') or {} for p in ('last_month', 'current_month')}
    trades, _ = _monthly_trades(s)
    by_res = {}
    for t in trades:
        by_res.setdefault(t['resource'], []).append(t)
    out = []
    for r, ts in by_res.items():
        want = sum((t['amount'] or 0) * (1 if t['side'] == 'buy' else -1) for t in ts)
        got = {p: float(done[p].get(r, 0) or 0) for p in done}
        out.append({'ids': [t['id'] for t in ts], 'resource': r, 'ordered': want, 'last_month': got['last_month'],
                    'this_month': got['current_month'],
                    'filled_last_month': abs(got['last_month']) >= 0.95 * abs(want) if want else True})
    return out


@action('list_monthly_trades', '每月自动市场交易（只读）：现有的每月交易（存档原样）和下一个编号',
        params={'max_age_s': '快照最大陈旧秒数，默认 30'})
def _list_monthly_trades(ctx, max_age_s: float = 30) -> dict:
    s = ctx.snapshot(max_age_s)
    trades, nxt = _monthly_trades(s)
    return {'trades': trades, 'next_item_id': nxt, 'executed': monthly_trade_fills(s),
            'note': '加 / 改 / 删：run_action set_monthly_trade {action: add|update|remove, resource, side: buy|sell, amount, item_id?}。'
                    '编号从 0 开始按新建顺序递增（删掉不回收）；改 / 删要给现有交易的编号'}


@action('set_monthly_trade', '【会改动游戏】每月自动市场交易——和市场界面 Automatic Trades 的"Add new monthly trade"对话框一样（每月自动按市价买 / 卖，花贸易值）。'
        'action=add 新建；update / remove 要给 item_id（list_monthly_trades）',
        params={'action': 'add / update / remove', 'resource': 'energy / minerals / food / alloys / consumer_goods（战略资源要市场允许）',
                'side': 'buy / sell', 'amount': '每月数量（1–20000）', 'price': '价格限制（卖 = 最低价、买 = 最高价；0 = 不限，默认 0）',
                'item_id': '现有交易编号（update / remove）', 'dry_run': '只校验，默认 false'})
def _set_monthly_trade(ctx, action, resource=None, side='sell', amount=0, price=0, item_id=None, dry_run: bool = False) -> dict:  # noqa: A002
    # 注：update 不给 side 时用现有交易的方向（见下）
    act = str(action).lower()
    if act not in ('add', 'update', 'remove'):
        raise ValueError('action 只能是 add / update / remove')
    s = ctx.snapshot(30)
    if act in ('remove', 'update') and item_id is not None:
        rows, _ = _monthly_trades(s)
        hit = next((r for r in rows if str(r['id']) == str(int(item_id))), None)
        if hit is None:
            raise ValueError(f'我方没有编号 {item_id} 的每月交易；现有：{[r["id"] for r in rows]}')
        if resource is None:
            resource = hit['resource']  # 删 / 改只要编号，没给的字段照抄现有交易（大臣 2210 报：update 只给数量会报缺 resource）
        if act == 'update' and side == 'sell' and hit['side'] == 'buy':
            side = 'buy'  # side 默认值是 sell；没显式给时沿用现有方向
    if resource is None:
        raise ValueError('要给 resource（remove 给 item_id 即可）')
    res = str(resource)
    if res not in _MARKET_BASIC:
        # 战略资源：照市场工具问游戏能不能买 1 手（不能交易的会直接拒）
        r = ctx.pipe().market_trade(res, 1, sell=False, dry_run=True)
        out = (r.get('output') or '').lower()
        if not r.get('game_ok') and 'not enough' not in out and 'lacking' not in out:
            raise ValueError(f'{res} 现在不能在市场交易（{r.get("output")}）')
    if act != 'add':
        if item_id is None:
            raise ValueError('update / remove 要给 item_id')
        rows, _ = _monthly_trades(s)
        hit = next((r for r in rows if str(r['id']) == str(int(item_id))), None)
        if hit is None:
            # 游戏校验不查编号存在——这里拦
            raise ValueError(f'我方没有编号 {item_id} 的每月交易；现有：{[r["id"] for r in rows]}')
        if act == 'remove':
            # 删除时游戏用编号定位，其余字段照抄现有的（界面也是从现有交易抄进对话框）
            resource, side, amount, price = hit['resource'], hit['side'], int(hit['amount'] or 0), int(hit['price'] or 0)
    side = str(side).lower()
    if side not in ('buy', 'sell'):
        raise ValueError('side 只能是 buy / sell')
    r = ctx.pipe().request('monthly_trade', what=act, resource=res, sell=(side == 'sell'), amount=int(amount), price=int(price),
                           item_id=-1 if item_id is None else int(item_id), dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}
    if out['ok'] and not dry_run:
        import time
        time.sleep(0.6)
        out['now'] = _list_monthly_trades(ctx, 0)
    return out
