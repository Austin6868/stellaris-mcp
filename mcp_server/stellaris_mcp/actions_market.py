"""Market: one-off trades and monthly trades.

Split out of actions_registry.py (2026-12-02); see actions_registry.py for how the parts are loaded."""
from __future__ import annotations

import json
import re
from pathlib import Path

from .actions_core import _as_list_any, _f_float, _f_or_none, action


# ---------------- 市场（命令层，和市场界面点 +100 / -100 一样：花 / 得贸易值，价格随买卖浮动） ----------------

# Units per lot. Verified: minerals 100 (recorded +500 -> 5 lots), alloys 25 (re_notes market section), consumer_goods 50
# (2466.03.27: 2 lots bought 100 units). energy / food are listed as 100 in the notes but were not re-checked in play, and
# strategic resources use market_amount (exotic gases 10); every other resource is unverified: read `units` from a dry run.
_LOT_UNITS_VERIFIED = {'minerals': 100, 'alloys': 25, 'consumer_goods': 50}


@action('market', '【dry_run=false 时会改动游戏，须皇帝在本会话批准】在内部市场买卖资源，货币是贸易值（trade）。'
        'lots = 手数，每手单位数因资源而异：minerals 100、alloys 25、consumer_goods 50（已核对）；energy / food 记录是 100 但未逐一核对；'
        '其它资源 unverified——先 dry_run 看返回的 units / units_per_lot。'
        'dry_run=true 只问游戏能不能成交（不花钱）。'
        '返回 units（实际成交单位数）、trade_cost / trade_gain（含 30% 手续费，卖出实得可能向下取整）和 trade_per_unit；价格随每次买卖浮动。'
        'Stockpile cap check: cap_check gives the receiving stock (trade for a sell, the resource for a buy), its estimated cap, '
        'the stock after the trade and the overflow the game would throw away; cap_warning when overflow > 0 (with '
        'lots_that_fit). A real trade that overflows is refused unless allow_over_cap=true. After a real trade cap_read_back '
        'compares the gain with the trade; a short gain learns the real cap (cap_learned, cap_lost_warning)',
        params={'resource': 'minerals / food / energy / alloys / consumer_goods …',
                'lots': '手数（1～1000）；1 lot = minerals 100 / alloys 25 / consumer_goods 50 units (energy / food 100 per notes, '
                        'others unverified: dry_run first and read units)',
                'side': 'buy 或 sell', 'dry_run': '只检查，默认 false',
                'allow_over_cap': 'trade even though the receiving stock would pass its estimated cap (the overflow is lost); '
                                  'default false'})
def _market(ctx, resource: str, lots, side: str = 'buy', dry_run: bool = False, allow_over_cap: bool = False) -> dict:
    side = str(side).lower()
    if side not in ('buy', 'sell'):
        raise ValueError('side 只能是 buy / sell')
    quote = _market_trade(ctx, resource, lots, side, True) if not dry_run else None
    if quote is not None:
        check = _market_cap_guard(ctx, resource, side, int(lots), quote)
        if check.get('overflow', 0) > CAP_OVERFLOW_TOL and not allow_over_cap:
            raise ValueError(check['cap_warning'] + ' - not traded. Trade lots_that_fit, spend the stock first, or pass '
                                                    'allow_over_cap=true to trade anyway')
    res = _market_trade(ctx, resource, lots, side, dry_run)
    if quote is None:
        check = _market_cap_guard(ctx, resource, side, int(lots), res)
    res['cap_check'] = {k: v for k, v in check.items() if k != 'cap_warning' and not k.startswith('_')}
    if check.get('cap_warning'):
        res['cap_warning'] = check['cap_warning'] + (' (traded anyway: allow_over_cap)' if not dry_run else '')
    if not dry_run and res.get('ok') and check.get('_date') is not None and check.get('_estimate') is not None:
        adds = res.get('trade_gain') if side == 'sell' else res.get('units')
        if adds is not None and 'stock' in check:
            # read back what the receiving stock really gained: less than the trade means a cap the estimate missed
            res['post_check'] = {'check': 'market_cap', 'resource': check['receives'], 'stock_before': check['stock'],
                                 'adds': float(adds), 'date_before': check['_date'], 'estimate': check['_estimate']}
            pays = res.get('units') if side == 'sell' else res.get('trade_cost')
            paid_res = str(resource) if side == 'sell' else 'trade'
            if pays is not None and paid_res in (check.get('_stocks') or {}):
                # the paid side too: received ~0 AND paid ~0 = the trade never ran, not a cap (minister 2701: a sell that
                # left both stocks unchanged must not teach a trade cap of the stock at hand)
                res['post_check'].update(paid_resource=paid_res, paid_before=float(check['_stocks'][paid_res]), pays=float(pays))
    return res


def market_cap_post_check(snap, resource: str, stock_before: float, adds: float, date_before, estimate: float,
                          paid_resource: str | None = None, paid_before: float | None = None, pays: float | None = None) -> dict:
    """After a real trade: did the receiving stock gain what the trade gave? Short by more than LEARNED_CAP_TOL in the same
    game month with the stock still under the estimate = the stock hit a cap the estimate does not model; the stock after is
    learned as the real cap (actions_alerts.learn_cap; stockpile_caps / the next trade use it). Minister 2637.10: consumer
    goods sat at 44,857 under a 50,000 estimate, a 500-unit buy gained 143 - the real cap was 45,000."""
    from . import actions_alerts, actions_economy
    after = float(actions_economy.economy_state(snap)['stock'].get(resource, 0.0))
    received = after - float(stock_before)
    out = {'cap_read_back': {'resource': resource, 'stock_before': round(float(stock_before), 1), 'stock_after': round(after, 1),
                             'received': round(received, 1), 'expected': round(float(adds), 1)}}
    try:
        same_month = actions_economy._month_index(snap.date) == actions_economy._month_index(date_before)
    except (AttributeError, ValueError, TypeError):
        same_month = False
    if not same_month:
        out['cap_read_back']['note'] = 'a month passed during the trade: gain not judged'
        return out
    if paid_resource is not None and paid_before is not None and pays:
        stock_now = actions_economy.economy_state(snap)['stock']
        paid = float(paid_before) - float(stock_now.get(paid_resource, 0.0))
        out['cap_read_back'].update(paid_resource=paid_resource, paid=round(paid, 1), pays=round(float(pays), 1))
        if abs(paid) < CAP_OVERFLOW_TOL and abs(received) < CAP_OVERFLOW_TOL:
            # neither side moved: the trade is not in the save. A cap would still take the payment (2637.10: 500 CG paid,
            # 143 gained), so this is no cap and nothing is learned
            out['trade_dropped_warning'] = (
                f'the save after the trade shows neither the {float(pays):.0f} {paid_resource} paid nor the {float(adds):.0f} '
                f'{resource} received: the trade did not run. Read the stock (get_empire_summary) before trading again; '
                f'report it to the tool maker if the stock did change')
            return out
    lost = float(adds) - received
    if lost > actions_alerts.LEARNED_CAP_TOL and after < float(estimate) - CAP_OVERFLOW_TOL:
        rec = actions_alerts.learn_cap(resource, after, snap.date, estimate)
        out['cap_learned'] = rec
        out['cap_lost_warning'] = (f'{resource} gained {received:.0f} of {adds:.0f}: ~{lost:.0f} lost at a real cap of {after:.0f} '
                                   f'(the estimate said {estimate:.0f}). Learned: stockpile_caps and the next trade use '
                                   f'{after:.0f} until the stock passes it')
    return out


CAP_OVERFLOW_TOL = 0.5


def market_cap_check(resource: str, side: str, lots: int, quote: dict, stock: float, cap: float) -> dict:
    """Does the trade push the receiving stock over its cap? A sell adds trade_gain to trade, a buy adds `units` of the
    resource. The game drops what passes the cap without a word (minister 2525.09: 65,834 trade + a 9,354 gain left exactly
    70,000; an earlier 15.8k sale lost ~11k). A stock above the estimate means some cap source is not modelled: no warning then.
    lots_that_fit: buy = exact (fixed units per lot); sell = room / the average gain per lot of this quote, approximate (fewer
    lots sell at a slightly better average price) - dry-run that number before trading."""
    recv = 'trade' if side == 'sell' else str(resource)
    adds = quote.get('trade_gain') if side == 'sell' else quote.get('units')
    out = {'receives': recv, 'stock': round(stock, 1), 'cap_estimate': round(cap, 1)}
    if adds is None:
        out['note'] = 'the quote gave no amount: cap not checked'
        return out
    adds = float(adds)
    out.update(adds=round(adds, 1), after=round(stock + adds, 1))
    if stock > cap + CAP_OVERFLOW_TOL:
        out['note'] = f'{recv} {stock:.0f} is above the estimated cap {cap:.0f}: the real cap is unknown, not checked'
        return out
    over = max(0.0, stock + adds - cap)
    out['overflow'] = round(over, 1)
    if over > CAP_OVERFLOW_TOL:
        room = max(0.0, cap - stock)
        per_lot = adds / lots if lots else 0.0
        fit = int(room // per_lot) if per_lot > 0 else 0
        out['lots_that_fit'] = fit
        out['cap_warning'] = (f'{recv} {stock:.0f} + {adds:.0f} = {stock + adds:.0f} passes the cap ~{cap:.0f}: ~{over:.0f} '
                              f'{recv} would be lost; {fit} lot(s) fit' + (' (approximate: dry-run it)' if side == 'sell' else ''))
    return out


def _market_cap_guard(ctx, resource: str, side: str, lots: int, quote: dict) -> dict:
    """market_cap_check against the snapshot (60 s; a write marks it stale, so the stock after a trade is fresh)."""
    from . import actions_alerts
    recv = 'trade' if side == 'sell' else str(resource)
    try:
        s = ctx.snapshot(60)
        actions_alerts.read_game_caps(ctx, s)
        caps = actions_alerts.cap_estimates(s)
    except Exception as e:  # noqa: BLE001
        return {'receives': recv, 'note': f'cap not checked: {type(e).__name__}: {e}'}
    if recv not in caps:
        return {'receives': recv, 'note': f'no stockpile cap known for {recv}'}
    stock, cap = caps[recv]
    out = market_cap_check(resource, side, lots, quote, stock, cap)
    try:  # internal: for the read-back after a real trade (stripped from cap_check)
        out['_date'], out['_estimate'] = s.date, float(actions_alerts._resource_caps(s)[recv])
    except Exception:  # noqa: BLE001
        pass
    try:
        from . import actions_economy
        out['_stocks'] = {k: float(v) for k, v in (actions_economy.economy_state(s)['stock'] or {}).items()}
    except Exception:  # noqa: BLE001
        pass
    return out


def _market_trade(ctx, resource: str, lots, side: str = 'buy', dry_run: bool = False) -> dict:
    """One market command (or its dry run) and the parsed quote; no cap check (internal quotes: price curves, budgets)."""
    side = str(side).lower()
    if side not in ('buy', 'sell'):
        raise ValueError('side 只能是 buy / sell')
    r = ctx.pipe().market_trade(str(resource), int(lots), sell=(side == 'sell'), dry_run=bool(dry_run))
    out = r.get('output') or ''
    res = {'ok': bool(r.get('game_ok')), 'output': out, 'dry_run': bool(dry_run)}
    m = re.search(r'\((\d+) units\)', out)
    if m:
        res['units'] = int(m.group(1))
        if int(lots):
            res['units_per_lot'] = res['units'] / int(lots)
            known = _LOT_UNITS_VERIFIED.get(str(resource))
            if known and abs(res['units_per_lot'] - known) > 1e-6:
                res['lot_size_warning'] = (f'{resource}: the game traded {res["units_per_lot"]:g} units per lot, the tool table '
                                           f'says {known} - tell the tool maker')
            elif not known:
                res['lot_size_note'] = f'lot size of {resource} unverified: {res["units_per_lot"]:g} units per lot in this result'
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


def _executed_trades(month: dict, want: dict) -> dict:
    """{(resource, side): amount executed} of one budget month. trade_income.monthly_trades holds the gross buys and
    trade_expenses.monthly_trades the gross sells (re_notes 2026-12-29); trade_balance nets the two. Without the gross blocks
    the net is read: with a buy and a sell of one resource, a net above the ordered net means missing sells, below it missing buys."""
    def block(name):
        mt = (month.get(name) or {}).get('monthly_trades')
        return mt if isinstance(mt, dict) else None
    buys, sells = block('trade_income'), block('trade_expenses')
    if buys is not None and sells is not None:
        return {(r, side): abs(float((buys if side == 'buy' else sells).get(r, 0) or 0)) for r, side in want}
    out, net = {}, block('trade_balance') or {}
    for (r, side), amount in want.items():
        got = float(net.get(r, 0) or 0)
        other = want.get((r, 'sell' if side == 'buy' else 'buy'))
        if other is None:
            out[r, side] = max(0.0, got if side == 'buy' else -got)
        else:
            missing = (amount - other - got) if side == 'buy' else (got - (other - amount))
            out[r, side] = max(0.0, amount - max(0.0, missing))
    return out


AMOUNT_LAG_DAYS = 3     # a save this close after our own update may still show the old amount
AMOUNT_REWIND_DAYS = 30  # a snapshot this much older than the last one seen is another timeline, not a cached snapshot


def _order_amounts_read() -> dict:
    from . import actions_alerts
    try:
        rec = json.loads(actions_alerts.TRADE_ORDER_AMOUNTS.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return rec if isinstance(rec, dict) else {}


def _order_amounts_write(rec: dict) -> None:
    import os
    from . import actions_alerts
    path = actions_alerts.TRADE_ORDER_AMOUNTS
    tmp = path.with_name(f'{path.name}.{os.getpid()}.tmp')
    try:
        tmp.write_text(json.dumps(rec), encoding='utf-8')
        os.replace(tmp, path)
    except OSError:
        pass


def record_order_amount(item_id, old, new, date: str) -> None:
    """Our own update of a monthly order: from `date` on it stands at `new`, every earlier 1st ran with `old`."""
    from .actions_alerts import _days
    if old is None or new is None or float(old) == float(new):
        return
    rec = _order_amounts_read()
    r = rec.get(str(item_id)) or {}
    changes = [c for c in r.get('changes', []) if _days(c['date']) <= _days(date)]
    changes.append({'date': date, 'since': date, 'old': float(old), 'new': float(new), 'ours': True})
    rec[str(item_id)] = {'amount': float(new), 'seen': date, 'changes': changes[-6:]}
    _order_amounts_write(rec)


def order_amounts(s) -> dict:
    """{order id: {amount, seen, changes}} (trade_order_amounts.json), brought up to date with this snapshot: an amount that
    differs from the recorded one was changed in the game's own window some time after `seen`."""
    from .actions_alerts import _days
    rec, now = _order_amounts_read(), _days(s.date)
    out = {}
    for t in _monthly_trades(s)[0]:
        i, amount = str(t['id']), float(t['amount'] or 0)
        r = rec.get(i)
        if r and _days(r['seen']) - now > AMOUNT_REWIND_DAYS:
            r = None
        if r and _days(r['seen']) > now:
            out[i] = r  # a cached snapshot older than the record: nothing to learn from it
            continue
        changes = list(r['changes']) if r else []
        if r and amount != r['amount']:
            c = changes[-1] if changes else None
            if c and c.get('ours') and amount == c['old'] and now - _days(c['date']) <= AMOUNT_LAG_DAYS:
                out[i] = r  # the save lags behind our command
                continue
            changes.append({'date': s.date, 'since': r['seen'], 'old': r['amount'], 'new': amount})
        out[i] = {'amount': amount, 'seen': s.date, 'changes': changes[-6:]}
    if out != rec:
        _order_amounts_write(out)
    return out


def _amount_on(rec: dict | None, first: str, amount: float) -> float:
    """The amount an order stood at when the 1st `first` ran. A change dated on the 1st itself came after the run. A change
    seen only afterwards (made in the game's window between two snapshots) may lie on either side of the 1st: the smaller
    amount counts, so a real skip still shows and a raise does not."""
    from .actions_alerts import _days
    d = _days(first)
    for c in (rec or {}).get('changes', []):
        if _days(c['date']) >= d:
            return c['old'] if _days(c['since']) >= d else min(c['old'], c['new'])
    return amount


def _last_firsts(date: str) -> tuple:
    """(1st of last month, 1st of this month): the runs that budget last_month and current_month hold."""
    y, m = (int(x) for x in str(date).split('.')[:2])
    return (f'{y - 1}.12.01' if m == 1 else f'{y}.{m - 1:02d}.01'), f'{y}.{m:02d}.01'


def monthly_trade_fills(s) -> list:
    """Our monthly orders vs what the game actually executed, one row per resource and side. Minister 2436.11: the volatile motes
    buy (42/month) executed in 2 of 4 observed months while every other order always did. Minister 2279.10: food was bought and
    sold in the same month and the skipped buy did not show, because the two were compared as one net amount.
    Minister 2281.09: an order raised from 380 to 530 read as skipped, because last month's run was compared with today's
    amount. Each month is now compared with the amount in force on its own 1st (order_amounts).
    Rows: {ids, resource, side, ordered, last_month, this_month, filled_last_month, ordered_last_month, ordered_this_month,
    amount_changed (only when one of the two differs from ordered)}; sells are negative."""
    _, c = s.country(None)
    b = c.get('budget') or {}
    want, ids, want_last, want_this = {}, {}, {}, {}
    try:
        amounts, firsts = order_amounts(s), _last_firsts(s.date)
    except Exception:  # noqa: BLE001 - no usable record: today's amounts
        amounts, firsts = {}, ('', '')
    for t in _monthly_trades(s)[0]:
        if t['side'] not in ('buy', 'sell'):
            continue
        k = (t['resource'], t['side'])
        want[k] = want.get(k, 0.0) + (t['amount'] or 0)
        ids.setdefault(k, []).append(t['id'])
        for w, first in zip((want_last, want_this), firsts):
            w[k] = w.get(k, 0.0) + _amount_on(amounts.get(str(t['id'])), first, t['amount'] or 0)
    last, this = _executed_trades(b.get('last_month') or {}, want_last), _executed_trades(b.get('current_month') or {}, want_this)
    out = []
    for k, amount in want.items():
        sign = 1 if k[1] == 'buy' else -1
        row = {'ids': ids[k], 'resource': k[0], 'side': k[1], 'ordered': sign * amount, 'last_month': sign * last[k] or 0.0,
               'this_month': sign * this[k] or 0.0,
               'filled_last_month': last[k] >= 0.95 * want_last[k] if want_last[k] else True,
               'ordered_last_month': sign * want_last[k], 'ordered_this_month': sign * want_this[k]}
        if want_last[k] != amount or want_this[k] != amount:
            row['amount_changed'] = (f'the order stood at {want_last[k]:.0f} on {firsts[0]} and {want_this[k]:.0f} on {firsts[1]}, '
                                     f'now {amount:.0f}: compare each month with its own amount')
        out.append(row)
    return out


PRICE_FRESH_DAYS = 45   # a recorded unit price older than this is stale: prices move fast under our own orders
STALE_PRICE_MARGIN = 1.5  # with a stale price a buy counts as covered only with this much headroom


def _order_unit(rec: dict | None, today: str):
    """(unit price, date, stale) for one order from trade_order_prices.json: the latest quote (unit_last, written by the
    alerts check) when there is one, else the first price ever recorded (unit), which is stale by definition when no
    newer one exists. Minister 2370.05: the consumer-goods buy was priced at its first price 3.45 although the market
    stood at ~7, so a buy the trade value could not pay was reported as covered with "cause unknown"."""
    from . import actions_alerts
    if not rec:
        return None, None, True
    unit, date = (rec.get('unit_last'), rec.get('last_date')) if rec.get('unit_last') else (rec.get('unit'), rec.get('date'))
    if not unit:
        return None, None, True
    try:
        stale = not rec.get('unit_last') or actions_alerts._days(today) - actions_alerts._days(date) > PRICE_FRESH_DAYS
    except Exception:  # noqa: BLE001
        stale = True
    return float(unit), date, stale


NEAR_LIMIT = 0.05  # a quote this close to the limit can have been past it on the 1st: a price drifts back towards base daily


def _limit_state(t: dict, unit: float | None) -> str | None:
    """An order's own price limit against a unit price with the market fee in it: 'over' (a buy above its maximum, a sell under
    its minimum), 'near' (within NEAR_LIMIT on the allowed side), 'ok', or None (no limit, no price).
    Inferred, not read from the game code (TODO(RE)): 36 of the 40 skips logged as "cause unknown" by 2387.07 were buys quoted
    above their limit, often by less than the 30% fee (alloys 13.42 against 13), so the fee counts. A bigger quote hardly
    matters (motes 2388.01: 22.816 for one lot, 22.946 for three), the days between the 1st and the quote do: motes at 24.78
    on 2387.07.15 against a limit of 25 (minister)."""
    limit = float(t.get('price') or 0)
    if not limit or not unit or t.get('side') not in ('buy', 'sell'):
        return None
    past = unit / limit - 1 if t['side'] == 'buy' else 1 - unit / limit
    return 'over' if past > 0 else 'near' if past >= -NEAR_LIMIT else 'ok'


def _limit_cause(rows: list, unit: float | None, date, past_only: bool = False) -> str:
    """Text for the orders (rows of _monthly_trades) whose own price limit explains a skip; '' when none does."""
    hit = [(t, st) for t in rows for st in [_limit_state(t, unit)] if st == 'over' or (st == 'near' and not past_only)]
    if not hit:
        return ''
    buy = hit[0][0]['side'] == 'buy'
    lims = ', '.join(f"{t['price']:g} (order {t['id']})" for t, _ in hit)
    if any(st == 'over' for _, st in hit):
        return (f"Price limit reached: {unit:.2f}/unit with the fee on {date} is {'above the maximum' if buy else 'under the minimum'} "
                f"{lims}")
    return (f"Price limit probably reached on the 1st: {unit:.2f}/unit with the fee on {date} is just {'under the maximum' if buy else 'above the minimum'} "
            f"{lims}, and prices drift back towards base between the 1st and the quote")


def limit_flags(trades: list, today: str) -> list:
    """The orders with, for each one that has a price limit and a fresh quote, unit_price_now and would_run_at_price_now (False
    = the limit stops it at today's price); limit_near when the price is within NEAR_LIMIT of the limit."""
    from . import actions_alerts
    try:
        prices = json.loads(actions_alerts.TRADE_ORDER_PRICES.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        prices = {}
    out = []
    for t in trades:
        rec, row = prices.get(str(t['id'])) or {}, dict(t)
        unit, _, stale = _order_unit(rec, today)
        state = None if stale or rec.get('what', f"{t['side']} {t['resource']}") != f"{t['side']} {t['resource']}" else _limit_state(t, unit)
        if state:
            row.update(unit_price_now=round(unit, 3), would_run_at_price_now=state != 'over')
            if state == 'near':
                row['limit_near'] = True
        out.append(row)
    return out


def _buys_without_order(fills: list, month: dict) -> list:
    """Resources the game bought on this month's 1st beyond what the standing orders explain: an order that ran and was
    removed (or cut in the game's window) since. Its cost is still in the month's spend, so that spend says nothing about the
    orders that stand now. Needs the gross buys (trade_income); a budget without them gives []."""
    gross = (month.get('trade_income') or {}).get('monthly_trades') or {}
    ran = {}
    for f in fills:
        if f['ordered'] > 0 or f.get('ordered_this_month', 0) > 0:
            ran[f['resource']] = ran.get(f['resource'], 0.0) + f.get('ordered_this_month', f['ordered'])
    # 'trade' in this block is the proceeds of the sells, not a buy
    return sorted(r for r, v in gross.items() if r != 'trade' and float(v or 0) > 1.05 * ran.get(r, 0.0) + 0.5)


def _buy_factor(fills: list, prices: dict, today: str, spent: float, month: dict | None = None) -> float:
    """What the game charged for this month's executed buys / their amount x the recorded unit price (>= 1): execution
    moves the price beyond the one-lot quote (actions_economy.price_calibration does the same with live quotes).
    1.0 (not measurable) when the spend includes an order that no longer stands: its cost was spread over the remaining
    orders and list_monthly_trades said "short" after a buy was removed mid-month (minister 2284.06)."""
    if month and _buys_without_order(fills, month):
        return 1.0
    est = 0.0
    for f in fills:
        ran_with = f.get('ordered_this_month', f['ordered'])
        if ran_with > 0 and abs(f['this_month']) >= 0.95 * ran_with:
            u = _order_unit(prices.get(str(f['ids'][0])), today)[0]
            if not u:
                return 1.0
            est += ran_with * u
    return max(1.0, spent / est) if est > 1 and spent > 1 else 1.0


def unfilled_monthly_trades(s) -> list:
    """Standing orders the game skipped on the 1st of this month, each with the numbers that may explain it. Orders younger
    than the grace period are left out (a new order first runs on the next 1st).

    Cause, inferred from saves and not confirmed in the game code (TODO(RE)): the buys are paid from the trade value as it
    stands BEFORE the month's income and before the sells are credited, and an order that does not fit is skipped.
    Campaign 9, 2207.01-12: six orders stood and the newest (buy 5 consumer goods, ~13 trade) never ran: 2207.07 start ~105
    against 100 for the other buys + 13; 2207.12 ~84 against 76 + 13; 2208.01 ~86 against 65 with the order included -> ran.
    The motes buy that ran every other month in campaign 6 fits too (a skipped month refills the trade value). The other
    reading, "no more than five orders run", is ruled out: 2208.12 six orders all ran with ~155 trade in stock (minister,
    live). The row gives the numbers: the trade value at the start of the tick (estimate: stock now - this month's budget
    balance - the trades' net, exact only right after the 1st), the executed buys' cost, and the number of orders.

    A sell is checked against its own goods first, the same way (inferred from one save, TODO(RE)): 2286.10.02 'sell 100 food'
    did not run with ~91 food before the month's income and ~199 after it, while the trade value was plentiful."""
    from . import actions_alerts, actions_economy
    try:
        fresh = actions_alerts.new_trade_order_ids(s)
    except Exception:  # noqa: BLE001
        fresh = set()
    trades, _ = _monthly_trades(s)
    st = actions_economy.economy_state(s)
    b = st['budget']
    eff = st['monthly_trades_effect'].get('trade', 0.0)
    spent = float(((b.get('trade_expenses') or {}).get('monthly_trades') or {}).get('trade', 0) or 0)
    start = st['stock'].get('trade', 0.0) - st['net'].get('trade', 0.0) - eff
    try:
        prices = json.loads(actions_alerts.TRADE_ORDER_PRICES.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        prices = {}
    fills = monthly_trade_fills(s)
    factor = _buy_factor(fills, prices, s.date, spent, b)
    out = []
    for f in fills:
        if not f['ordered'] or abs(f['this_month']) >= 0.95 * abs(f['ordered_this_month']) or fresh & {str(i) for i in f['ids']}:
            continue
        zero2 = not f['this_month'] and not f['last_month']
        side = 'buy' if f['ordered'] > 0 else 'sell'
        unit, udate, stale = _order_unit(prices.get(str(f['ids'][0])), s.date) if f['ids'] else (None, None, True)
        cost = abs(f['ordered']) * unit * factor if side == 'buy' and unit else None
        # Does the inferred cause fit? Minister 2354.02: a consumer-goods buy was skipped with ~1,418 trade in stock.
        # A stale price never says "covered" (that would log a false "cause unknown"): inconclusive (None) instead.
        before = short = None
        if side == 'sell':
            want = abs(f['ordered_this_month'] or f['ordered'])
            before = (st['stock'].get(f['resource'], 0.0) - st['net'].get(f['resource'], 0.0)
                      - st['monthly_trades_effect'].get(f['resource'], 0.0))
            short = before < want
            covered = start >= spent
        elif cost is None:
            covered = True if start >= 5 * spent + 500 else None
        elif not stale:
            covered = start >= spent + cost
        else:
            covered = None if start >= spent + cost else False
        mine = [t for t in trades if t['id'] in f['ids']]
        # near the limit is only a guess: it must not replace a known cause that fits
        limit = '' if stale else _limit_cause(mine, unit, udate, past_only=bool(short) or covered is False)
        limit_kind = 'reached' if limit.startswith('Price limit reached') else 'likely' if limit else None
        price_txt = (f" at {unit * factor:.2f}/unit ({'STALE ' if stale else ''}price of {udate}"
                     + (f", x{factor:.2f} execution factor" if factor > 1 else '') + ')') if cost is not None else ''
        head = (f"{side} {abs(f['ordered']):.0f} {f['resource']} (order {', '.join(str(i) for i in f['ids'])}) ran "
                f"{f['this_month']:+.0f} this month, {f['last_month']:+.0f} last month. Trade value at the start of the "
                f"tick ~{start:.0f} (before income and sale proceeds), the other buys cost {spent:.0f}"
                + (f", this one ~{cost:.0f}{price_txt}" if cost is not None else '') + f"; {len(trades)} orders stand. ")
        if short:
            head = (f"{side} {want:.0f} {f['resource']} (order {', '.join(str(i) for i in f['ids'])}) ran {f['this_month']:+.0f} "
                    f"this month, {f['last_month']:+.0f} last month. ")
            tail = (f"Not enough {f['resource']} at the tick: ~{before:.0f} in stock before the month's income, the order sells "
                    f"{want:.0f} (estimate from the save; that the income of the 1st comes too late is inferred, not confirmed "
                    f"in the game code). Hold at least {want:.0f} {f['resource']} when the month ends, or lower the order"
                    + (f". {limit} as well" if limit else ''))
        elif limit:
            tail = (f"{limit}. The order runs again when the price comes back; to run it now, "
                    f"{'raise' if side == 'buy' else 'lower'} the limit (set_monthly_trade action=update, item_id, price; 0 = no "
                    'limit). That the limit is compared with the fee included is inferred from saves'
                    + ('. The start value did not cover every buy either: keep more trade value in stock' if covered is False else ''))
        elif covered and side == 'sell':
            tail = (f"Neither known cause fits: ~{before:.0f} {f['resource']} stood in stock before the month's income and the trade "
                    'value covered every buy. Cause unknown (TODO(RE), the row is logged for the tool maker). Check next month '
                    'whether it runs; if it stays skipped, remove and re-add the order or sell the amount one-off (market)')
        elif covered:
            tail = ('That start value covered every buy, so the known cause (not enough trade value at the tick) does NOT fit '
                    'here: cause unknown (TODO(RE), the row is logged for the tool maker). Check next month whether it runs; '
                    'if it stays skipped, remove and re-add the order or buy the amount one-off (market)')
        elif covered is None and cost is not None:
            tail = ('The recorded price is stale, so it is unclear whether the start value covered every buy; most likely '
                    'the known cause (not enough trade value at the tick). Check the price (market dry run) and keep more '
                    'trade value in stock, shrink / drop another order, or buy the amount one-off (market)')
        else:
            tail = ('An order is skipped when that start value does not cover every buy (inferred from saves, not confirmed in '
                    'the game code) - keep more trade value in stock, shrink / drop another order, or buy the amount one-off (market)')
        row = {'ids': f['ids'], 'resource': f['resource'], 'ordered': f['ordered'], 'this_month': f['this_month'],
               'last_month': f['last_month'], 'orders_standing': len(trades), 'trade_at_tick_start_est': round(start, 1),
               'executed_buys_cost_trade': round(spent, 1), 'order_cost_est': None if cost is None else round(cost, 1),
               'unit_price': unit, 'price_date': udate, 'price_stale': stale, 'buy_factor': round(factor, 3),
               'start_covered_buys': covered, 'price_limit': limit_kind, 'text': head + tail}
        if side == 'sell':
            row['stock_at_tick_start_est'], row['stock_short'] = round(before, 1), short
        if covered and not short and not limit and any(t['price'] for t in mine):
            row['text'] += ('. The price is within the limit ' + ', '.join(f"{t['price']:g}" for t in mine if t['price'])
                            + ' now; if that limit was changed after the 1st, the old one may have been the cause')
        if zero2 and limit:
            row['reason'] = 'not executed in two months: the price limit explains this month'
            row['text'] += ' [' + row['reason'] + ']'
        elif zero2:
            row['reason'] = ('not executed in two months (cause unknown; the save shows no run) - the numbers above are the '
                             'only known causes to check')
            row['text'] += ' [' + row['reason'] + ']'
        out.append(row)
        if covered and not short and limit_kind != 'reached':  # a likely one is still logged: the margin is a guess to check
            _log_unexplained_skip(s, row, trades)
    return out


def next_first(date: str) -> str:
    """The 1st of the month after `date` (Y.M.D): when a monthly order added today is first expected to run. The game executes
    monthly orders on the 1st (budget current_month holds what ran on the 1st; re_notes) - 'expected', not read from game code."""
    y, m, _ = (int(x) for x in str(date).split('.'))
    return f'{y + 1}.01.01' if m >= 12 else f'{y}.{m + 1:02d}.01'


def new_orders_pending(s) -> list:
    """Orders added within the grace period that have not run yet (0 executed this and last month). Kept out of `unfilled`:
    that list stops war_loop / raises alerts (2476.09 incident), and a new order is expected to wait for the next 1st."""
    from . import actions_alerts
    try:
        fresh = actions_alerts.new_trade_order_ids(s)
    except Exception:  # noqa: BLE001
        return []
    try:
        seen = json.loads(actions_alerts.TRADE_ORDERS_SEEN.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        seen = {}
    out = []
    for f in monthly_trade_fills(s):
        ids = [str(i) for i in f['ids']]
        if not f['ordered'] or f['this_month'] or f['last_month'] or not (fresh & set(ids)):
            continue
        first = next((seen[i] for i in ids if i in fresh and i in seen), s.date)
        out.append({'ids': f['ids'], 'resource': f['resource'], 'ordered': f['ordered'], 'first_seen': first,
                    'reason': f'new order, first run expected on {next_first(first)}'})
    return out


LAST_MONTH_GRACE_DAYS = 76  # an order must have stood over a whole previous month before "skipped last month" means anything


COVERED_MARGIN = 1.5  # last month's start value is only an estimate: "covered every buy" needs this much headroom


def _last_month_cover(s, f: dict, rec: dict) -> dict:
    """Did the trade value at the 1st of LAST month cover the executed buys plus the skipped one? The save does not hold that
    value: it is the stock now minus the balances of both budget months (one-off market deals may be missing from those).
    Minister 2397.10: an energy buy skipped with ~2,900 trade against ~504 for all buys was still blamed on the trade value.
    {start, spent, cost, covered}: covered None = too close or no price."""
    from . import actions_economy
    _, c = s.country(None)
    start = _f_float((((c.get('modules') or {}).get('standard_economy_module') or {}).get('resources') or {}).get('trade') or 0)
    spent = 0.0
    for name in ('current_month', 'last_month'):
        b = (c.get('budget') or {}).get(name) or {}
        start -= actions_economy._sum_budget(b.get('income')).get('trade', 0.0)
        start += actions_economy._sum_budget(b.get('expenses')).get('trade', 0.0)
        start -= _f_float(((b.get('trade_balance') or {}).get('monthly_trades') or {}).get('trade', 0) or 0)
        spent = _f_float(((b.get('trade_expenses') or {}).get('monthly_trades') or {}).get('trade', 0) or 0)
    unit, _, stale = _order_unit(rec, s.date)
    units = [float(u) for u in (rec.get('unit_prev'), None if stale else unit) if u]
    cost = abs(f['ordered_last_month']) * max(units) if units else None
    if cost is None:
        covered = True if start >= 5 * spent + 500 else None
    else:
        covered = True if start >= COVERED_MARGIN * (spent + cost) else False if start < spent + cost else None
    return {'start': start, 'spent': spent, 'cost': cost, 'covered': covered}


def _last_month_cause(cov: dict) -> str:
    """Text for a buy skipped last month that its price limit does not explain."""
    nums = (f"trade value at that 1st ~{cov['start']:.0f}, estimated from the save, against {cov['spent']:.0f} for the other buys"
            + (f" and ~{cov['cost']:.0f} for this one" if cov['cost'] is not None else ', this one unpriced'))
    if cov['covered']:
        return f'cause unknown: the trade value covered every buy ({nums}); logged for the tool maker'
    if cov['covered'] is False:
        return f'the inferred cause: the trade value at the 1st did not cover every buy ({nums}), see buy_budget'
    return f'cause unclear: the numbers do not settle whether the trade value covered every buy ({nums})'


def skipped_last_month_trades(s) -> list:
    """Standing orders the game skipped LAST month although they ran this month (unfilled_monthly_trades reports this
    month's skips). Minister 2382.09: the minerals buy was skipped 2382.05-07 and no tick said so, because the order ran
    again on 2382.08.01 and only this month's fills were compared. Orders younger than LAST_MONTH_GRACE_DAYS are left out."""
    from . import actions_alerts
    try:
        fresh = actions_alerts.new_trade_order_ids(s, grace_days=LAST_MONTH_GRACE_DAYS)
    except Exception:  # noqa: BLE001
        fresh = set()
    try:
        prices = json.loads(actions_alerts.TRADE_ORDER_PRICES.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        prices = {}
    trades, last_first = _monthly_trades(s)[0], _last_firsts(s.date)[0]
    out = []
    for f in monthly_trade_fills(s):
        want = abs(f['ordered_last_month'] or 0)
        if not want or abs(f['last_month']) >= 0.95 * want or abs(f['this_month']) < 0.95 * abs(f['ordered_this_month']):
            continue
        if fresh & {str(i) for i in f['ids']}:
            continue
        side = 'buy' if f['ordered'] > 0 else 'sell'
        rec, mine = prices.get(str(f['ids'][0])) or {}, [t for t in trades if t['id'] in f['ids']]
        cov = _last_month_cover(s, f, rec) if side == 'buy' else {'covered': None}
        cause = _last_month_cause(cov) if side == 'buy' else (
            'cause unknown for a sell; a stock below the amount when that month began is one known cause')
        limit = ''
        if rec.get('unit_prev') and actions_alerts._days(rec['prev_date']) >= actions_alerts._days(last_first):
            limit = _limit_cause(mine, rec['unit_prev'], rec['prev_date'], past_only=cov['covered'] is False)
            cause = limit or cause
        elif cov['covered'] is not False and any(t['price'] for t in mine):
            cause += ('; no price was recorded that month, so the limit '
                      + ', '.join(f"{t['price']:g}" for t in mine if t['price']) + ' cannot be ruled out')
        if cov['covered'] is not False and not limit.startswith('Price limit reached'):
            _log_unexplained_skip(s, {'ids': f['ids'], 'resource': f['resource'], 'ordered': f['ordered'],
                                      'this_month': f['this_month'], 'last_month': f['last_month'], 'seen': 'a month later',
                                      'start_covered_buys': cov['covered'], 'price_record': rec,
                                      **{k: round(cov[k], 1) for k in ('start', 'spent', 'cost') if cov.get(k) is not None}},
                                  trades, last_first)
        out.append({'ids': f['ids'], 'resource': f['resource'], 'ordered': f['ordered'], 'last_month': f['last_month'],
                    'this_month': f['this_month'], 'start_covered_buys': cov['covered'],
                    'text': f"{side} {want:.0f} {f['resource']} (order {', '.join(str(i) for i in f['ids'])}) ran "
                            f"{f['last_month']:+.0f} last month and {f['this_month']:+.0f} this month: the game skipped it last "
                            f"month ({cause})"})
    return out


def monthly_buy_budget(s, ctx=None, trades=None) -> dict:
    """Does the trade value in stock cover next month's buys? The buys are paid on the 1st from the trade value as it stands
    then (inferred, see unfilled_monthly_trades); the stock does not grow between two 1sts except by one-off trades, so the
    stock now is next tick's start value. Cost per buy order = amount x the latest unit price recorded in
    trade_order_prices.json (unit_last; the first price only when nothing newer exists) x the execution factor measured on
    this month's executed buys. A buy with no recorded price is quoted from the market (one-lot dry run, needs ctx); only
    when that fails too it is left out: buys_cost_est is then at least this month's actual buy spend
    (trade_expenses.monthly_trades.trade), `short` is True or None (never False) and the note says the budget is incomplete.
    A stale price (older than PRICE_FRESH_DAYS) needs STALE_PRICE_MARGIN headroom: 'tight' marks a stock that covers the
    estimate but not the margin.

    trades = the orders as they stand NOW (set_monthly_trade passes the post-change list: the save may still hold the old
    order right after the command). projected_trade_net_month = structural trade income - expenses (budget current_month,
    monthly trades excluded: economy_state net.trade) + sells (amount x price) - buys_cost_est."""
    from . import actions_alerts, actions_economy
    st = actions_economy.economy_state(s)
    stock = float(st['stock'].get('trade', 0.0) or 0.0)
    spent = float(((st['budget'].get('trade_expenses') or {}).get('monthly_trades') or {}).get('trade', 0) or 0)
    try:
        prices = json.loads(actions_alerts.TRADE_ORDER_PRICES.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        prices = {}
    fills = monthly_trade_fills(s)
    gone = _buys_without_order(fills, st['budget'])
    factor = _buy_factor(fills, prices, s.date, spent, st['budget'])
    priced, stale_cost, unpriced, stale_ids, quoted, sells, sells_unpriced = 0.0, 0.0, [], [], [], 0.0, []
    for t in (_monthly_trades(s)[0] if trades is None else trades):
        unit, _, stale = _order_unit(prices.get(str(t['id'])), s.date)
        if not unit and ctx is not None and t['side'] in ('buy', 'sell'):
            try:
                q = _market_trade(ctx, t['resource'], 1, side=t['side'], dry_run=True)
                unit, stale = (q.get('trade_per_unit') if q.get('ok') else None), False
            except Exception:  # noqa: BLE001
                unit = None
            if unit:
                quoted.append(t['id'])
        if t['side'] == 'sell':
            if unit:
                sells += (t['amount'] or 0) * unit
            else:
                sells_unpriced.append(t['id'])
            continue
        if t['side'] != 'buy':
            continue
        if unit:
            c = (t['amount'] or 0) * unit * factor
            priced += c
            if stale:
                stale_cost += c
                stale_ids.append(t['id'])
        else:
            unpriced.append(t['id'])
    cost = max(priced, spent) if unpriced and not gone else priced  # a removed order's cost is no floor for the rest
    margin_cost = cost + stale_cost * (STALE_PRICE_MARGIN - 1)
    short = True if stock < cost else (None if unpriced else False)
    net_struct = float(st['net'].get('trade', 0.0) or 0.0)
    note = ('short = the trade value now is under the monthly buys: on the 1st the game skips an order (inferred) - '
            'raise trade value, shrink / drop a buy, or add a sell. tight = covered only at a stale price '
            '(stale_price_ids): prices may have risen')
    if unpriced:
        note = f"order(s) {', '.join(str(i) for i in unpriced)} unpriced - budget incomplete (short unknown unless already true). " + note
    if gone:
        note = (f"this month's buys include {', '.join(gone)} beyond the standing orders (an order was removed or cut since the "
                f"1st): buy_factor cannot be measured until the next 1st and is taken as 1. " + note)
    return {'trade_stock': round(stock, 1), 'buys_cost_est': round(cost, 1), 'unpriced_ids': unpriced,
            'market_quoted_ids': quoted, 'stale_price_ids': stale_ids, 'buy_factor': round(factor, 3),
            'short': short, 'tight': cost <= stock < margin_cost,
            'trade_income_net_structural': round(net_struct, 1), 'sell_proceeds_est': round(sells, 1),
            'sells_unpriced_ids': sells_unpriced,
            'projected_trade_net_month': round(net_struct + sells - cost, 1),
            'projected_note': 'projected_trade_net_month = trade_income_net_structural (budget income - expenses, monthly trades '
                              'excluded) + sell_proceeds_est (sell amount x unit price) - buys_cost_est (post-change orders x '
                              'current unit price x buy_factor)' + ('; incomplete: unpriced orders' if unpriced or sells_unpriced else ''),
            'note': note}


UNEXPLAINED_SKIPS = Path(__file__).resolve().parents[2] / '.claude' / 'skills' / 'stellaris-minister' / 'unexplained_trade_skips.jsonl'


def _log_unexplained_skip(s, row: dict, trades: list, first: str | None = None) -> None:
    """One line per (date, order) the known cause cannot explain, for reverse engineering; local skill state, not tracked.
    first = the 1st of the month that was skipped when it is not this month's; such a skip is logged once, and not at all when
    that month's own look already logged it. skipped_month in each line counts the skips of a run."""
    order = ','.join(str(i) for i in row['ids'])
    month = str(first or s.date).rsplit('.', 1)[0]
    key = f'{first or s.date}|{order}'
    try:
        old = UNEXPLAINED_SKIPS.read_text(encoding='utf-8') if UNEXPLAINED_SKIPS.exists() else ''
        if f'"{key}"' in old or (first and re.search(rf'"key": "{re.escape(month)}\.\d+\|{re.escape(order)}"', old)):
            return
        with UNEXPLAINED_SKIPS.open('a', encoding='utf-8') as fh:
            fh.write(json.dumps({'key': key, 'date': s.date, 'skipped_month': month, **{k: v for k, v in row.items() if k != 'text'},
                                 'orders': trades}, ensure_ascii=False) + '\n')
    except OSError:
        pass


@action('list_monthly_trades', '每月自动市场交易（只读）：现有的每月交易（存档原样）和下一个编号',
        params={'max_age_s': '快照最大陈旧秒数，默认 30'})
def _list_monthly_trades(ctx, max_age_s: float = 30) -> dict:
    s = ctx.snapshot(max_age_s)
    return _list_state(ctx, s)


def refresh_order_prices(ctx, s) -> None:
    """Quote every standing order's unit price once per snapshot date, before a budget reads trade_order_prices.json. Only the
    alerts check wrote that file, and tick does not run it: on 2284.02.01 the buy total still used the prices of 2281.04.10
    (minister 2284.02). A refused quote keeps the old record, which _order_unit then calls stale."""
    from . import actions_alerts
    if ctx is None:
        return
    try:
        prices = json.loads(actions_alerts.TRADE_ORDER_PRICES.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        prices = {}
    if any((prices.get(str(t['id'])) or {}).get('last_date') != s.date for t in _monthly_trades(s)[0]):
        actions_alerts.trade_order_prices(ctx, s)


def order_price_changes(trades: list) -> dict:
    """What the market's price moves since last month do to each standing order's monthly trade value, at today's amounts
    (one-lot spot quotes; + = better for us). Minister 2286.06: trade income fell by 49 a month with unchanged orders, and
    nothing said which order's price had moved. Orders without a quote from an earlier month are listed in no_earlier_price."""
    from . import actions_alerts
    try:
        prices = json.loads(actions_alerts.TRADE_ORDER_PRICES.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        prices = {}
    rows, missing = [], []
    for t in trades:
        p = prices.get(str(t['id'])) or {}
        if not p.get('unit_prev') or not p.get('unit_last') or p.get('what') != f"{t['side']} {t['resource']}":
            missing.append(t['id'])
            continue
        delta = (t['amount'] or 0) * (p['unit_last'] - p['unit_prev']) * (-1 if t['side'] == 'buy' else 1)
        rows.append({'id': t['id'], 'side': t['side'], 'resource': t['resource'], 'amount': t['amount'],
                     'unit_prev': p['unit_prev'], 'prev_date': p['prev_date'], 'unit_now': p['unit_last'],
                     'now_date': p['last_date'], 'trade_per_month_change': round(delta, 1)})
    rows.sort(key=lambda x: -abs(x['trade_per_month_change']))
    return {'orders': rows, 'total_trade_per_month_change': round(sum(x['trade_per_month_change'] for x in rows), 1),
            'no_earlier_price': missing}


def _list_state(ctx, s, post=None) -> dict:
    refresh_order_prices(ctx, s)
    trades, nxt = _monthly_trades(s)
    # list_monthly_trades: 'buy_budget': monthly_buy_budget(s) - with ctx (market quote for unpriced buys) and `post` after an edit
    return {'trades': limit_flags(trades if post is None else post, s.date), 'next_item_id': nxt, 'executed': monthly_trade_fills(s),
            'unfilled': unfilled_monthly_trades(s), 'new_orders_pending': new_orders_pending(s),
            'skipped_last_month': skipped_last_month_trades(s), 'buy_budget': monthly_buy_budget(s, ctx, post),
            'price_changes': order_price_changes(trades if post is None else post),
            'note': '加 / 改 / 删：run_action set_monthly_trade {action: add|update|remove, resource, side: buy|sell, amount, item_id?}。'
                    '编号从 0 开始按新建顺序递增（删掉不回收）；改 / 删要给现有交易的编号'}


@action('set_monthly_trade', '【会改动游戏】每月自动市场交易——和市场界面 Automatic Trades 的"Add new monthly trade"对话框一样（每月自动按市价买 / 卖，花贸易值）。'
        'action=add 新建；update / remove 要给 item_id（list_monthly_trades）',
        params={'action': 'add / update / remove', 'resource': 'energy / minerals / food / alloys / consumer_goods（战略资源要市场允许）',
                'side': 'buy / sell', 'amount': '每月数量（1–20000）; update: left out = unchanged', 'price': '价格限制（卖 = 最低价、买 = 最高价；0 = 不限）. add: default 0; update: left out = the order keeps its limit, 0 clears it',
                'item_id': '现有交易编号（update / remove）', 'dry_run': '只校验，默认 false',
                'allow_duplicate': 'add a second order for a resource + side that already has one (default false: refused, '
                                   'use update on the existing order)'})
def _set_monthly_trade(ctx, action, resource=None, side='sell', amount=None, price=None, item_id=None, dry_run: bool = False,  # noqa: A002
                       allow_duplicate: bool = False) -> dict:
    # 注：update 不给 side 时用现有交易的方向（见下）
    act = str(action).lower()
    if act not in ('add', 'update', 'remove'):
        more = f'；to {act} every month: action: "add", side: "{act}"' if act in ('buy', 'sell') else ''
        raise ValueError('action 只能是 add / update / remove' + more)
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
        if act == 'update':  # minister 2361.04: an update with only an amount sent price 0 and cleared the limit
            amount = hit['amount'] if amount is None else amount
            price = hit['price'] if price is None else price
    amount, price = int(amount or 0), int(price or 0)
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
    if act == 'add' and not allow_duplicate:
        # The game accepts a second identical order; the minister placed one by accident in 2388.07 (two gas buys of 5).
        rows, _ = _monthly_trades(s)
        same = [r for r in rows if str(r.get('resource')) == res and str(r.get('side')) == side]
        if same:
            raise ValueError(f'we already {side} {res} every month: ' +
                             ', '.join(f"item_id {r['id']} amount {r.get('amount')}" for r in same) +
                             '. Change it with action update + item_id, or pass allow_duplicate=true for a second order')
    r = ctx.pipe().request('monthly_trade', what=act, resource=res, sell=(side == 'sell'), amount=int(amount), price=int(price),
                           item_id=-1 if item_id is None else int(item_id), dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}
    try:
        w = _price_push_warning(ctx, res, side, int(amount))
        if w:
            out['warning'] = w
    except Exception:  # noqa: BLE001
        pass
    if out['ok'] and not dry_run:
        import time
        time.sleep(0.6)
        s2 = ctx.snapshot(0)
        if act == 'update':
            record_order_amount(hit['id'], hit['amount'], int(amount), s2.date)
        out['now'] = _list_state(ctx, s2, _post_change_orders(_monthly_trades(s)[0], act, res, side, amount, price, item_id))
        out['now']['note_post_change'] = ('trades / buy_budget use the orders as they stand after this change (the save can lag '
                                          'a moment behind the command)')
        if act == 'add':
            out['first_run_expected'] = (f'{next_first(s.date)} (the game runs monthly orders on the 1st; expected, not read '
                                         'from the game code)')
    return out


def _post_change_orders(rows: list, act: str, res, side, amount, price, item_id) -> list:
    """The orders after the command, from the rows before it: the save may still hold the old order right after the command."""
    rows = [dict(r) for r in rows]
    if act == 'remove':
        return [r for r in rows if str(r['id']) != str(item_id)]
    if act == 'update':
        for r in rows:
            if str(r['id']) == str(item_id):
                r.update(resource=res, side=side, amount=float(amount), price=float(price))
        return rows
    rows.append({'id': 'new', 'side': side, 'resource': res, 'amount': float(amount), 'price': float(price)})
    return rows


# Monthly sizes that do not drift the INTERNAL market price (gamerofpassion's 4.6 market guide, derived from the market
# defines: the internal market moves 2x and recovers 3x slower than the galactic one). {resource class: (buy, sell)}.
# Campaign 6 went far past them (alloy sell 400 -> price 5.98 -> 0.87; CG buy 5000 -> 1.9 -> 5.6).
_SAFE_INTERNAL = {'basic': (42, 64), 'consumer_goods': (21, 32), 'alloys': (10, 16), 'strategic': (4, 6)}


def _price_push_warning(ctx, resource, side, amount) -> str | None:
    from . import actions_strategic
    cls = ('basic' if resource in ('energy', 'minerals', 'food') else resource if resource in ('consumer_goods', 'alloys')
           else 'strategic' if resource in actions_strategic.STRATEGIC_RES else None)
    if cls is None or amount <= 0:
        return None
    safe = _SAFE_INTERNAL[cls][0 if side == 'buy' else 1]
    galactic = (actions_strategic.market_state(ctx.snapshot(None)).get(resource) or {}).get('market') == 'galactic'
    limit = safe * 6 if galactic else safe  # galactic: the guide says half the push and 3x faster recovery -> x6 (our arithmetic)
    if amount <= limit:
        return None
    return (f'{side} {amount}/month is above the ~{limit}/month the {"galactic" if galactic else "internal"} market absorbs '
            'without drifting (guide estimate) - expect the price to move against us month by month; '
            'check monthly_trade_price_drift in game_alerts')


# ---------------- end-game buy planner (minister 2498.04, plan #15) ----------------
PLAN_RESOURCES = ('energy', 'minerals', 'food', 'consumer_goods', 'alloys', 'volatile_motes', 'exotic_gases', 'rare_crystals')
MONTHLY_MAX_UNITS = 20000  # game: "Max amount of 20000 per trade exceeded."


def _cost_curve(ctx, resource: str, steps: int = 30) -> list:
    """[(units, trade cost)] from whole-order market dry-runs (fee and the order's own price push included), on a grid up to
    MONTHLY_MAX_UNITS. Stops at the first refused or non-increasing quote: a dry-run above our trade stock is refused or
    capped (2497.01: energy 300 / 400 lots quoted the same 17,250), so the curve only reaches what we can pay today."""
    one = _market_trade(ctx, resource, 1, side='buy', dry_run=True)
    lot = one.get('units')
    if not one.get('ok') or not lot:
        return []
    max_lots = MONTHLY_MAX_UNITS // lot
    grid = sorted({max(1, round(max_lots * (i + 1) / steps)) for i in range(steps)})
    out, prev = [], 0.0
    for n in grid:
        m = _market_trade(ctx, resource, n, side='buy', dry_run=True)
        cost = m.get('trade_cost')
        if not m.get('ok') or cost is None or cost <= prev:
            break
        out.append((n * lot, cost))
        prev = cost
    return out


@action('final_buy_plan', '结算前最后一单规划（只读）：给定贸易值预算，按市场 dry-run 的整单报价（含手续费和这单自己把价格推高的部分），把钱分到'
        '能量 / 矿物 / 食物 / 消费品 / 合金 / 战略资源上，让经济分（买入量 × 权重）最多；给出每张单买多少、花多少、换多少分。'
        '报价只能算到现有贸易值能付得起的量（超出的游戏会拒绝），单张月度单上限 20000 个',
        params={'budget': '贸易值预算（默认 = 现有贸易值）', 'resources': '逗号分隔的资源（默认全部可买的）',
                'max_age_s': '快照最大陈旧秒数，默认 120'})
def _final_buy_plan(ctx, budget=None, resources=None, max_age_s: float = 120) -> dict:
    from . import actions_economy, actions_planets
    s = ctx.snapshot(max_age_s)
    have = actions_economy.economy_state(s)['stock'].get('trade', 0.0)
    B = float(budget) if budget is not None else have
    res = [r.strip() for r in str(resources).split(',')] if resources else list(PLAN_RESOURCES)
    W = actions_planets._ECON_W
    curves = {r: c for r in res if W.get(r) and (c := _cost_curve(ctx, r))}
    idx = {r: -1 for r in curves}  # index into the curve; -1 = nothing bought
    spent = 0.0
    while True:  # greedy on marginal points per trade (cost curves are convex: each unit costs more than the last)
        best = None
        for r, c in curves.items():
            i = idx[r] + 1
            if i >= len(c):
                continue
            u0, c0 = c[idx[r]] if idx[r] >= 0 else (0, 0.0)
            du, dc = c[i][0] - u0, c[i][1] - c0
            if spent + dc > B or dc <= 0:
                continue
            ratio = du * W[r] / dc
            if best is None or ratio > best[0]:
                best = (ratio, r, dc)
        if best is None:
            break
        idx[best[1]] += 1
        spent += best[2]
    orders = []
    for r, i in idx.items():
        if i >= 0:
            units, cost = curves[r][i]
            orders.append({'resource': r, 'units': units, 'trade_cost': round(cost), 'points': units * W[r],
                           'points_per_trade': round(units * W[r] / cost, 2), 'avg_unit_price': round(cost / units, 3)})
    orders.sort(key=lambda x: -x['points'])
    # Measured at the campaign 6 tally (2500.01.01): economy_power = the budget executed on the previous month's 1st, and
    # the tally read the (victory_year-1).12.01 budget; one-off purchases do not count. So the scoring fill is 12.01 only.
    schedule = None
    try:
        m = re.search(r'\bvictory_year=(\d+)', s.path.read_text('utf-8', errors='replace'))
        if m:
            y = 2200 + int(m.group(1)) - 1
            schedule = (f'post these monthly orders between {y}.11.02 and {y}.11.30 so they execute only on {y}.12.01 (the budget '
                        f'the tally reads), then remove them on {y}.12.02; a fill on {y}.11.01 pushes prices and drains trade for '
                        'nothing; one-off market buys do not count')
    except OSError:
        pass
    return {'snapshot_date': s.date, 'budget': round(B), 'trade_stock': round(have), 'spent': round(spent), 'schedule': schedule,
            'points': sum(o['points'] for o in orders), 'orders': orders,
            'quote_reach_units': {r: (c[-1][0] if c else 0) for r, c in curves.items()},
            'note': 'Quotes are today\'s whole-order dry-runs and reach only what today\'s trade stock can pay. A monthly order '
                    'executes again every 1st and the price recovers slowly (2498.03 test: 5000 consumer goods/month pushed the '
                    'buy price 1.9 -> 5.6; the month cost 23,265) - place it for the month(s) that count and remove it right after. '
                    'Economy power is the budget of the previous month\'s 1st (economy_power_refresh); see schedule.'}
