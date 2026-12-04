"""Campaign plans: multi-step plans with dates / conditions that survive the minister's context compaction.

Minister 2026-12-02 (emperor: "上下文记忆问题能扔给工具的就扔给工具"): war plans like "after 2410.03.10 the detachment is gone
-> fleet to Theia orbit -> land" were lost whenever the minister's context was compacted.

Store: .claude/skills/stellaris-minister/plans.json  {next_id, plans: [{id, title, created, steps: [{n, do, after?, when?,
done, done_date?, note?}]}]}. A step is due when its `after` game date has passed and its `when` condition is met: a positive
condition {cond: fleet_in_system | no_enemy_fleets_in | stock_at_least, ...} or a watchlist alarm {check: ...} that fires; steps are shown in order, the first
undone step is the plan's "next". Shown: run_action plan_show, the watchlist hook (every minister turn) and war_loop STOPs.
Plans are kept across load_game on purpose (a reload usually replays the same plan).
"""
from __future__ import annotations

import json
from pathlib import Path

from .actions_core import _as_list_any, _f_float, _visible_systems, action

STORE = Path(__file__).resolve().parents[2] / '.claude' / 'skills' / 'stellaris-minister' / 'plans.json'


def load() -> dict:
    try:
        d = json.loads(STORE.read_text(encoding='utf-8'))
        return d if isinstance(d, dict) and isinstance(d.get('plans'), list) else {'next_id': 1, 'plans': []}
    except (OSError, ValueError):
        return {'next_id': 1, 'plans': []}


def save(d: dict) -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)
    STORE.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding='utf-8')


def _date_key(d) -> tuple:
    try:
        return tuple(int(x) for x in str(d).split('.'))
    except ValueError:
        return (0,)


CONDS = ('fleet_in_system', 'no_enemy_fleets_in', 'stock_at_least', 'net_at_least', 'country_gone', 'system_owner_not')


def _fleet_system(s, fid) -> str | None:
    f = (s._section('fleet') or {}).get(str(fid))
    if not isinstance(f, dict):
        return None
    return str(((f.get('movement_manager') or {}).get('coordinate') or {}).get('origin'))


def _cond(s, c: dict) -> tuple:
    """Positive plan conditions -> (met, text). Enemy fleets are only judged in systems inside our approximate vision
    (our systems + 1 jump + where our fleets are), like the other war tools (fog of war)."""
    k = c.get('cond')
    if k == 'fleet_in_system':
        at = _fleet_system(s, c['fleet_id'])
        if at is None:
            return False, f'fleet {c["fleet_id"]} not found'
        return at == str(c['system_id']), f'fleet {c["fleet_id"]} is in {s._system_name(at)}({at})'
    if k == 'no_enemy_fleets_in':
        sid = str(c['system_id'])
        me = str(s.player_country_id())
        _, mc = s.country(me)
        ours = {str(x.get('fleet')) for x in _as_list_any((mc.get('fleets_manager') or {}).get('owned_fleets')) if isinstance(x, dict)}
        vis = set(_visible_systems(s, 1)) | {_fleet_system(s, f) for f in ours}
        if sid not in vis:
            return False, f'{s._system_name(sid)}({sid}) is outside our vision - cannot confirm'
        from . import actions_fleets
        enemies = actions_fleets._at_war_with(s)
        F = s._section('fleet') or {}
        hostile = []
        for cid in enemies:
            _, ec = s.country(cid)
            for x in _as_list_any(((ec or {}).get('fleets_manager') or {}).get('owned_fleets')):
                fid = str(x.get('fleet')) if isinstance(x, dict) else None
                f = F.get(fid) or {}
                if (fid and f.get('ship_class') in (None, 'shipclass_military') and _f_float(f.get('military_power')) > 0
                        and _fleet_system(s, fid) == sid):
                    hostile.append(fid)
        return not hostile, (f'{len(hostile)} enemy warfleet(s) in {s._system_name(sid)}' if hostile
                             else f'no enemy warfleets seen in {s._system_name(sid)}')
    if k == 'stock_at_least':
        _, mc = s.country(str(s.player_country_id()))
        have = _f_float((((mc.get('modules') or {}).get('standard_economy_module') or {}).get('resources') or {}).get(c['resource']))
        return have >= float(c['amount']), f'{c["resource"]} {have:.0f} (need {c["amount"]})'
    if k == 'net_at_least':
        # structural monthly net (budget income - expenses, monthly market trades excluded; minister 2467: plan #13 waits for
        # consumer goods net >= +800, which a stock check cannot express); with_trades=true includes the standing trades
        from . import actions_economy
        st = actions_economy.economy_state(s)
        net = st['net'].get(c['resource'], 0.0) + (st['monthly_trades_effect'].get(c['resource'], 0.0) if c.get('with_trades') else 0.0)
        return net >= float(c['amount']), f'{c["resource"]} net {net:+.0f}/month (need {float(c["amount"]):+.0f})'
    if k == 'country_gone':
        # Minister 2470 (plan #14: wait for the Contingency 536870944 to be destroyed). A destroyed country is dropped from the
        # save or keeps no planets / fleets; only countries we have met are reported on (fog).
        cid = str(c['country_id'])
        cc = (s._section('country') or {}).get(cid)
        if not isinstance(cc, dict):
            return True, f'country {cid} no longer exists'
        alive = bool(_as_list_any(cc.get('owned_planets'))) or bool(_as_list_any((cc.get('fleets_manager') or {}).get('owned_fleets')))
        return (not alive), (f'country {cid} has no planets or fleets left' if not alive else f'country {cid} still exists')
    if k == 'system_owner_not':
        # system no longer owned by country_id (default: anyone - "becomes unowned"); owner = the system's starbase owner,
        # only for systems on our map
        sid = str(c['system_id'])
        if sid not in s.known_system_ids():
            return False, f'system {sid} is not on our map'
        o = s.system_owner_map().get(sid)
        who = c.get('country_id')
        ok = (o is None) if who is None else (str(o) != str(who))
        return ok, f'{s._system_name(sid)} owner now {o or "none"}'
    raise ValueError(f'unknown cond {k!r}; use one of {CONDS} or a watchlist {{check: ...}} alarm')


def step_status(s, step: dict) -> dict:
    """{'due': bool, 'why': text} for one undone step against snapshot s (None = dates / conditions unknown)."""
    from . import watchlist
    why = []
    if step.get('after'):
        if s is None or _date_key(s.date) < _date_key(step['after']):
            return {'due': False, 'why': f'waiting until {step["after"]}'}
        why.append(f'after {step["after"]} (passed)')
    if step.get('when'):
        if s is None:
            return {'due': False, 'why': 'condition not checked (no snapshot)'}
        try:
            if step['when'].get('cond'):
                met, text = _cond(s, step['when'])
            else:  # a watchlist alarm: due when the alarm fires
                r = watchlist.evaluate(s, {'check': step['when']})
                met, text = bool(r.get('triggered')), r.get('status')
        except Exception as e:  # noqa: BLE001
            return {'due': False, 'why': f'condition check failed: {e}'}
        if not met:
            return {'due': False, 'why': f'condition not met yet: {text}'}
        why.append(f'condition met: {text}')
    return {'due': True, 'why': '; '.join(why) or 'no date / condition: do it now'}


def overview(s) -> list:
    """Active plans with every undone step's status; the first undone step is marked next."""
    out = []
    for p in load()['plans']:
        steps = [st for st in p.get('steps') or [] if not st.get('done')]
        if not steps:
            continue
        rows = []
        for i, st in enumerate(steps):
            rows.append({'n': st['n'], 'do': st['do'], 'next': i == 0, **step_status(s, st),
                         **({'note': st['note']} if st.get('note') else {})})
        out.append({'id': p['id'], 'title': p['title'], 'done_steps': len(p['steps']) - len(steps), 'steps': rows})
    return out


def render(s) -> str:
    """Short text for the hook / war_loop: due steps first, then each plan's next step."""
    ov = overview(s)
    if not ov:
        return ''
    date = s.date if s is not None else '?'
    lines = [f'【作战 / 施政计划】快照 {date}（plan_show 看全部；做完 plan_step {{plan_id, step}}）']
    for p in ov:
        due = [st for st in p['steps'] if st['due']]
        nxt = p['steps'][0]
        lines.append(f'  #{p["id"]} {p["title"]}（已完成 {p["done_steps"]} 步）')
        for st in due:
            lines.append(f'    ▶ 第 {st["n"]} 步到期：{st["do"]} — {st["why"]}')
        if not nxt['due']:
            lines.append(f'    · 下一步 {nxt["n"]}：{nxt["do"]} — {nxt["why"]}')
    return '\n'.join(lines)


def _norm_steps(steps) -> list:
    if not isinstance(steps, list) or not steps:
        raise ValueError('steps 要是非空列表：[{do, after?, when?}]（do = 要做什么；after = 游戏日期；when = watchlist 的 check dict）')
    out = []
    for i, st in enumerate(steps, 1):
        if isinstance(st, str):
            st = {'do': st}
        if not isinstance(st, dict) or not st.get('do'):
            raise ValueError(f'第 {i} 步缺 do：{st}')
        w = st.get('when')
        if w is not None and not (isinstance(w, dict) and (w.get('cond') in CONDS or w.get('check'))):
            raise ValueError(f'第 {i} 步的 when 要是 {{cond: {"/".join(CONDS)}, ...}} 或 watchlist 的 {{check: ...}}（到警报触发时到期）')
        fl = st.get('fleet_ids')
        fl = [int(x) for x in (fl.split(',') if isinstance(fl, str) else (fl if isinstance(fl, list) else [fl]))] if fl not in (None, '', []) else []
        out.append({'n': i, 'do': str(st['do']), **({'after': str(st['after'])} if st.get('after') else {}),
                    **({'when': w} if w else {}), **({'fleet_ids': fl} if fl else {}), 'done': False})
    return out


def fleet_steps() -> dict:
    """{fleet_id: (plan_id, plan title, step n, step text)} - the first undone step of any plan that names the fleet
    (step field fleet_ids). Lets the fleet monitor show intentional holds (minister 2418: Transport Fleet 3 held at Najaga
    until the drones on its route are cleared, plan 7)."""
    out = {}
    for p in load()['plans']:
        for st in p.get('steps') or []:
            if st.get('done'):
                continue
            for fid in st.get('fleet_ids') or []:
                out.setdefault(int(fid), (p['id'], p['title'], st['n'], st['do']))
    return out


@action('plan_add', '新建一个多步计划（作战 / 施政），存在本地文件 plans.json，跨上下文压缩保留：每轮（watchlist hook）和 war_loop 每次 STOP 都会列出'
        '到期的步骤和下一步。步骤按顺序：{do: 要做什么, after?: 游戏日期, when?: 条件, fleet_ids?: [涉及的舰队]}（带 fleet_ids 的步骤会显示在战时舰队监控里）。条件：{cond: fleet_in_system, fleet_id, system_id} / '
        '{cond: no_enemy_fleets_in, system_id}（只看我方视野内）/ {cond: stock_at_least, resource, amount} / {cond: net_at_least, resource, amount, '
        'with_trades?}（结构月净收入，默认不含每月市场单）/ {cond: country_gone, country_id}（该国灭亡：存档里没了或没有星球和舰队）/ '
        '{cond: system_owner_not, system_id, country_id?}（星系不再属于该国；不给 country_id = 变成无主），或 watchlist 的 {check: ...}（警报触发时到期）。'
        '只记在本地文件，不改游戏',
        params={'title': '计划名', 'steps': '[{do, after?, when?}] 或字符串列表'})
def _plan_add(ctx, title: str, steps) -> dict:
    d = load()
    p = {'id': d['next_id'], 'title': str(title), 'created': None, 'steps': _norm_steps(steps)}
    try:
        p['created'] = ctx.snapshot(None).date
    except Exception:  # noqa: BLE001
        pass
    d['plans'].append(p)
    d['next_id'] += 1
    save(d)
    return {'ok': True, 'plan': p}


@action('plan_step', '标记计划的某一步完成（done=false 撤销），可附 note。只记在本地文件，不改游戏',
        params={'plan_id': '计划 id', 'step': '第几步（n）', 'done': '默认 true', 'note': '备注（可选）'})
def _plan_step(ctx, plan_id, step, done: bool = True, note: str | None = None) -> dict:
    d = load()
    p = next((x for x in d['plans'] if x['id'] == int(plan_id)), None)
    if p is None:
        raise ValueError(f'没有计划 {plan_id}；现有：{[x["id"] for x in d["plans"]]}')
    st = next((x for x in p['steps'] if x['n'] == int(step)), None)
    if st is None:
        raise ValueError(f'计划 {plan_id} 没有第 {step} 步（共 {len(p["steps"])} 步）')
    st['done'] = bool(done)
    if done:
        try:
            st['done_date'] = ctx.snapshot(None).date
        except Exception:  # noqa: BLE001
            pass
    if note:
        st['note'] = str(note)
    save(d)
    left = [x['n'] for x in p['steps'] if not x['done']]
    return {'ok': True, 'plan_id': p['id'], 'step': st, 'remaining_steps': left}


@action('plan_edit', '改计划：追加步骤（add_steps）、或整份替换步骤（replace_steps，已完成的标记会丢）、改标题。只记在本地文件，不改游戏',
        params={'plan_id': '计划 id', 'add_steps': '[{do, after?, when?}] 追加到末尾（可选）', 'replace_steps': '整份替换（可选）',
                'title': '新标题（可选）'})
def _plan_edit(ctx, plan_id, add_steps=None, replace_steps=None, title: str | None = None) -> dict:
    d = load()
    p = next((x for x in d['plans'] if x['id'] == int(plan_id)), None)
    if p is None:
        raise ValueError(f'没有计划 {plan_id}')
    if replace_steps is not None:
        p['steps'] = _norm_steps(replace_steps)
    if add_steps is not None:
        extra = _norm_steps(add_steps)
        base = len(p['steps'])
        for st in extra:
            st['n'] += base
        p['steps'] += extra
    if title:
        p['title'] = str(title)
    save(d)
    return {'ok': True, 'plan': p}


@action('plan_rm', '删除一个计划（放弃或全部完成后）。只记在本地文件，不改游戏', params={'plan_id': '计划 id'})
def _plan_rm(ctx, plan_id) -> dict:
    d = load()
    n = len(d['plans'])
    d['plans'] = [x for x in d['plans'] if x['id'] != int(plan_id)]
    save(d)
    return {'ok': len(d['plans']) < n, 'remaining': [x['id'] for x in d['plans']]}


@action('plan_show', '计划（只读）：每个计划未完成的步骤、哪些到期（日期已过且条件满足）、下一步；all=true 连已完成的一起给',
        params={'all': 'true = 原样返回全部计划（含已完成步骤）'})
def _plan_show(ctx, all: bool = False) -> dict:  # noqa: A002
    if all:
        return load()
    try:
        s = ctx.snapshot(None)
    except Exception:  # noqa: BLE001
        s = None
    return {'snapshot_date': s.date if s is not None else None, 'plans': overview(s), 'text': render(s)}
