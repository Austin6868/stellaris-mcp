"""盯办清单（watchlist）：大臣要持续盯的事，一条一条存起来，每轮对照游戏状态提醒；不盯了就删。

存储：.claude/skills/stellaris-minister/watchlist.json（和大臣的 skill 放一起）。条目：
  {id, note, check?, added_date, until?}
check（可选，按 check 字段区分类型）：
  runway        {check: runway, resource, min_months}            库存 / 月支出 < min_months 个月时提醒（月收入 >= 0 不提醒）
  stockpile     {check: stockpile, resource, below?, above?}        库存低于 / 高于
  fleet         {check: fleet, fleet_id, power_below?, expect_system?, alert_when_stalled?, stall_in_peace?}
                舰队没了 / 战力低于 / 不在指定星系 / stalled (only while at war unless stall_in_peace: true)
  pact          {check: pact, country_id, pact}   和某国的协定没了（pact = defensive_pact / research_agreement / commercial_pact / embassy …，
                                                  = 存档 relation 里的布尔字段名）
  situation     {check: situation, situation_id? | type?, progress_above?, alert_when_gone?}   局势进度超过 N / 局势结束
  war           {check: war, war_id, side: ours|theirs, exhaustion_above}   厌战度超过 N%
  queued        {check: queued, build_kind: building|district|ship, planet_id?, type?, starbase_id?}
  peace         {check: peace, country_id, acceptance_above}   对方 AI 接受"求和"的分数超过 N（游戏 dry-run action_offer_peace，读实时游戏）   排的单从建造队列里消失了（建成或悄悄失败，去核对）
  dangerous_research {check: dangerous_research, area?, queued?}   an is_dangerous tech is being researched (area = physics /
                society / engineering, default all three; queued: true also counts techs further down the queue)
  (无 check)    纯提醒：每轮都列出
until（游戏日期 "2295.01.01"）：到期提醒。
评估只读存档快照（不触发导出），结果带快照日期。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STORE = ROOT / '.claude' / 'skills' / 'stellaris-minister' / 'watchlist.json'
KINDS = ('runway', 'stockpile', 'fleet', 'pact', 'situation', 'war', 'queued', 'peace', 'dangerous_research')
RESEARCH_AREAS = ('physics', 'society', 'engineering')


def _read() -> dict:
    try:
        data = json.loads(STORE.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, ValueError):
        return {}


def load() -> list[dict]:
    return _read().get('items', [])


def _next_id(data: dict, items: list[dict]) -> int:
    """Ids are never reused: a removed entry's id stays retired (2385 an old note about #308 hit a new #308)."""
    try:
        stored = int(data.get('next_id') or 0)
    except (TypeError, ValueError):
        stored = 0
    return max([stored] + [int(i['id']) + 1 for i in items] + [1])


def save(items: list[dict], next_id: int | None = None) -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)
    old = _read()
    nid = max(next_id or 0, _next_id(old, items + list(old.get('items', []))))
    STORE.write_text(json.dumps({'items': items, 'next_id': nid}, ensure_ascii=False, indent=1), encoding='utf-8')


def _parse_check(note: str, check: dict | str | None) -> tuple[str, dict | None, str | None]:
    """(note, check, not_evaluated): a valid check dict is kept, free text moves into the note, anything else is refused."""
    not_evaluated = None
    if isinstance(check, str):          # free text: no condition a tool can test, so it is a reminder shown every round
        text = check.strip()
        note, check = (f'{note} [{text}]' if text else note), None
        if text:
            not_evaluated = ('free-text check is not evaluated: stored as a plain reminder listed every round. '
                             f"For an automatic check pass a dict whose 'check' is one of {', '.join(KINDS)}.")
    elif check is not None:
        if not isinstance(check, dict) or 'check' not in check:
            raise ValueError(f"check must be a dict with a 'check' key naming the kind ({', '.join(KINDS)}), "
                             "e.g. {'check': 'stockpile', 'resource': 'alloys', 'below': 100}; "
                             'omit check for a plain reminder')
        if check['check'] not in KINDS:
            raise ValueError(f"unknown check kind {check['check']!r}: use one of {', '.join(KINDS)}, "
                             'or omit check for a plain reminder')
        if check['check'] == 'dangerous_research' and check.get('area') not in (None, *RESEARCH_AREAS):
            raise ValueError(f"dangerous_research area must be one of {', '.join(RESEARCH_AREAS)} (or omitted for all three)")
    return note, check, not_evaluated


def add(note: str, check: dict | str | None = None, until: str | None = None, game_date: str | None = None) -> dict:
    note, check, not_evaluated = _parse_check(note, check)
    data = _read()
    items = data.get('items', [])
    nid = _next_id(data, items)
    item = {'id': nid, 'note': str(note), 'check': check, 'added_date': game_date, 'added_at': time.strftime('%Y-%m-%d %H:%M'),
            'until': until}
    if not_evaluated:
        item['not_evaluated'] = not_evaluated
    items.append(item)
    save(items, nid + 1)
    return item


def edit(item_id: int, note: str | None = None, check: dict | str | None = None, until: str | None = None) -> dict:
    """Change only the given fields of one entry; its id and start date stay. check / until = 'none' clears that field."""
    if note is None and check is None and until is None:
        raise ValueError('nothing to change: give note, check or until')
    items = load()
    item = next((i for i in items if int(i['id']) == int(item_id)), None)
    if item is None:
        raise ValueError(f"no watchlist entry {item_id}; existing ids: {', '.join(str(i['id']) for i in items) or 'none'}")
    if note is not None:
        item['note'] = str(note)
    if check is not None:
        clear = isinstance(check, str) and check.strip().lower() == 'none'
        item['note'], item['check'], why = _parse_check(item['note'], None if clear else check)
        item.pop('not_evaluated', None)
        if why:
            item['not_evaluated'] = why
    if until is not None:
        item['until'] = None if until.strip().lower() in ('', 'none') else until
    save(items)
    return item


def remove(item_id: int) -> bool:
    items = load()
    keep = [i for i in items if int(i['id']) != int(item_id)]
    save(keep)
    return len(keep) != len(items)


def _date_key(d: str | None) -> tuple:
    try:
        y, m, dd = (int(x) for x in str(d).split('.'))
        return (y, m, dd)
    except (TypeError, ValueError):
        return (0, 0, 0)


def _num(x, default=None):
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def evaluate(s, item: dict) -> dict:
    """返回 {triggered: bool, status: 一句话}。s = gamestate.Snapshot。"""
    from . import actions_registry as A
    from .gamestate import _as_list
    me = str(s.player_country_id())
    c = item.get('check') or None
    msgs, trig = [], False
    if item.get('until') and _date_key(s.date) >= _date_key(item['until']):
        trig, msgs = True, [f'到期（{item["until"]}）']
    if c is None:
        return {'triggered': True if not msgs else trig, 'status': '; '.join(msgs) or '提醒', 'reminder': not msgs}
    k = c.get('check')
    try:
        if k in ('runway', 'stockpile'):
            e = s.empire_summary(me)
            res = c.get('resource')
            stock = _num((e.get('stockpile') or {}).get(res), 0.0)
            # monthly_net = budget balance + monthly market orders (the balance alone hid a 64/month energy sell)
            monthly = _num((e.get('monthly_net') or e.get('monthly_balance') or {}).get(res), 0.0)
            if k == 'runway':
                need = _num(c.get('min_months'), 12)
                if monthly < 0:
                    months = stock / -monthly if monthly else float('inf')
                    if months < need:
                        trig = True
                    msgs.append(f'{res} 库存 {stock:.0f}，月 {monthly:+.1f}，可撑 {months:.1f} 月（要求 {need:g}）')
                else:
                    msgs.append(f'{res} 库存 {stock:.0f}，月 {monthly:+.1f}（不缺）')
            else:
                b, a = _num(c.get('below')), _num(c.get('above'))
                if b is not None and stock < b:
                    trig = True
                if a is not None and stock > a:
                    trig = True
                msgs.append(f'{res} 库存 {stock:.0f}（below {b}, above {a}）')
        elif k == 'fleet':
            fid = str(int(c['fleet_id']))
            f = (s._section('fleet') or {}).get(fid)
            owner_ok = fid in {str(r.get('fleet') if isinstance(r, dict) else r)
                               for r in _as_list((s.country(me)[1].get('fleets_manager') or {}).get('owned_fleets'))}
            if not isinstance(f, dict) or not owner_ok:
                trig = True
                msgs.append(f'舰队 {fid} 不在了')
            else:
                power = _num(f.get('military_power'), 0.0)
                loc = str(((f.get('movement_manager') or {}).get('coordinate') or {}).get('origin'))
                pb, es = _num(c.get('power_below')), c.get('expect_system')
                if pb is not None and power < pb:
                    trig = True
                if es is not None and loc != str(int(es)):
                    trig = True
                msgs.append(f'舰队 {fid} 战力 {power:.0f} 在 {s._system_name(loc)}({loc})')
                # Stall report (emperor 2417): since when the fleet has been in this system (actions_alerts position tracker)
                try:
                    from . import actions_alerts
                    p = actions_alerts.track_positions(s).get(fid) or {}
                    days = actions_alerts._days(s.date) - actions_alerts._days(p.get('since'))
                    if p.get('since') and days >= actions_alerts.STALL_DAYS:
                        msgs.append(f'自 {p["since"]} 起停在这里（{days} 天没换星系）')
                        # a stall is a war-guard signal: at peace fleets sit at home by design (minister 2470.08: WAR GUARD
                        # items kept alerting after the status-quo peace); stall_in_peace: true keeps it at peace
                        from . import actions_fleets
                        at_war = bool(actions_fleets._at_war_with(s))
                        if c.get('alert_when_stalled', True) and (at_war or c.get('stall_in_peace')):
                            trig = True
                        elif not at_war:
                            msgs.append('at peace: stall not alerted (stall_in_peace: true to alert anyway)')
                except Exception:  # noqa: BLE001
                    pass
        elif k == 'pact':
            cid, kind = str(int(c['country_id'])), str(c.get('pact'))
            r = next((r for r in s._relations(me) if str(r.get('country')) == cid), {})
            has = r.get(kind) == 'yes' or (kind in r and r.get(kind) not in (None, 'no'))
            if not has:
                trig = True
            msgs.append(f'与 {cid} 的 {kind}：{"在" if has else "没有了"}')
        elif k == 'situation':
            sits = ((s._section('situations') or {}).get('situations') or {})
            hit = None
            for sid, v in sits.items():
                if isinstance(v, dict) and str(v.get('country')) == me and (
                        (c.get('situation_id') is not None and str(sid) == str(int(c['situation_id']))) or
                        (c.get('type') and v.get('type') == c.get('type'))):
                    hit = v
                    break
            if hit is None:
                trig = bool(c.get('alert_when_gone', True))
                msgs.append('局势已结束 / 不存在')
            else:
                p = _num(hit.get('progress'), 0.0)
                pa = _num(c.get('progress_above'))
                if pa is not None and p > pa:
                    trig = True
                msgs.append(f'{hit.get("type")} 进度 {p:g}（上月 {hit.get("last_month_progress")}），做法 {hit.get("approach")}')
        elif k == 'war':
            w = (s._section('war') or {}).get(str(int(c['war_id'])))
            if not isinstance(w, dict):
                trig = True
                msgs.append('战争已结束')
            else:
                att = [str(x.get('country')) for x in _as_list(w.get('attackers')) if isinstance(x, dict)]
                ours = 'attacker' if me in att else 'defender'
                side = ours if c.get('side', 'ours') == 'ours' else ('defender' if ours == 'attacker' else 'attacker')
                ex = _num(w.get(f'{side}_war_exhaustion'), 0.0) * 100
                lim = _num(c.get('exhaustion_above'))
                if lim is not None and ex > lim:
                    trig = True
                msgs.append(f'{"我方" if side == ours else "对方"}厌战度 {ex:.1f}%（阈值 {lim}）')
        elif k == 'peace':
            from .pipe import PipeClient
            r = PipeClient().request('diplo_propose', action='action_offer_peace', target_country=int(c['country_id']), dry_run=True)
            msg, acc = A._split_acceptance(r.get('output') or r.get('error') or '')
            val = (acc or {}).get('value') if isinstance(acc, dict) else None
            lim = _num(c.get('acceptance_above'), 0)
            if val is not None and val > lim:
                trig = True
            msgs.append(f'对 {c["country_id"]} 求和：AI 接受度 {val}（阈值 {lim:g}）' + ('' if val is not None else f'；{msg}'))
        elif k == 'queued':
            bk = c.get('build_kind')
            n = A._queued_count(s, bk, c.get('planet_id'), None, c.get('type'), c.get('starbase_id'))
            if n == 0:
                trig = True
                msgs.append(f'{c.get("type") or bk} 已不在建造队列（建成了？还是悄悄失败？去核对）')
            else:
                msgs.append(f'{c.get("type") or bk} 仍在队列（{n} 个）')
        elif k == 'dangerous_research':
            from . import actions_reports
            r = s.research()
            hits = r.get('dangerous_now')
            if not isinstance(hits, list):
                hits = actions_reports.dangerous_research(r)
            hits = [h for h in hits if (c.get('area') in (None, h.get('area'))) and (c.get('queued') or not h.get('position'))]
            if hits:
                trig = True
                msgs += [f"dangerous research {h['area']}: {h['tech']}"
                         + (' (being researched' if not h.get('position') else f" (queued #{h['position'] + 1}")
                         + (f", {h['progress_pct']}%" if h.get('progress_pct') is not None else '')
                         + ('; auto-research ON)' if h.get('auto_research') else ')') for h in hits]
                msgs.append('switch_research to another option (allow_dangerous only on purpose); set_auto_research on:false')
            else:
                msgs.append(f"no dangerous tech in research ({c.get('area') or 'all areas'})")
    except Exception as e:  # noqa: BLE001
        trig, msgs = True, msgs + [f'检查出错：{type(e).__name__}: {e}']
    return {'triggered': trig, 'status': '; '.join(msgs)}


def check_all(s) -> dict:
    out = []
    for it in load():
        r = evaluate(s, it)
        out.append({**it, **r})
    trig = [o for o in out if o['triggered'] and not o.get('reminder')]
    rem = [o for o in out if o.get('reminder')]
    quiet = [o for o in out if not o['triggered']]
    return {'snapshot_date': s.date, 'triggered': trig, 'reminders': rem, 'quiet': quiet}


def render(res: dict, max_quiet: int = 0) -> str:
    """给 hook 注入的短文本：触发的在前，纯提醒其次，安静的只给条数。"""
    lines = []
    if res['triggered']:
        lines.append(f'【盯办清单】快照 {res["snapshot_date"]}，{len(res["triggered"])} 条触发：')
        lines += [f'  ⚠ #{o["id"]} {o["note"]} — {o["status"]}' for o in res['triggered']]
    if res['reminders']:
        if not lines:
            lines.append(f'【盯办清单】快照 {res["snapshot_date"]}：')
        lines += [f'  • #{o["id"]} {o["note"]}' for o in res['reminders']]
    if res['quiet']:
        if not lines:
            lines.append(f'【盯办清单】快照 {res["snapshot_date"]}：无触发')
        lines.append(f'  （另有 {len(res["quiet"])} 条正常：{", ".join("#" + str(o["id"]) for o in res["quiet"][:20])}）')
        for o in res['quiet'][:max_quiet]:
            lines.append(f'    #{o["id"]} {o["note"]} — {o["status"]}')
    return '\n'.join(lines)
