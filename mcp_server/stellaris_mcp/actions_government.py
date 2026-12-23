"""Government: traditions, ascension perks, edicts, policies, situations, council agenda, civics / reform.

Split out of actions_registry.py (2026-12-02); see actions_registry.py for how the parts are loaded."""
from __future__ import annotations

from . import actions_diplomacy
from .actions_core import _as_list_any, _dlc_requirements, _f_int, _f_or_none, _game_keys, _strip_fmt_any, action


# ---------------- 传统：查询 / 采纳（命令层，和界面点"采纳"一样：游戏检查 + 扣凝聚力） ----------------

def _tradition_categories(game_dir) -> list[dict]:
    """读游戏定义 common/tradition_categories/*.txt：类别 → 采纳项 / 完成奖励 / 单项列表（按文件顺序）。"""
    from .clausewitz import parse_script
    out = []
    for f in sorted((game_dir / 'common' / 'tradition_categories').glob('*.txt')):
        try:
            d = parse_script(f.read_bytes())
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(d, dict):
            continue
        for key, body in d.items():
            if not isinstance(body, dict) or 'adoption_bonus' not in body:
                continue
            trs = body.get('traditions')
            trs = list(trs) if isinstance(trs, (list, tuple)) else ([trs] if isinstance(trs, str) else [])
            out.append({'category': key, 'adopt': body.get('adoption_bonus'), 'finish': body.get('finish_bonus'),
                        'traditions': [t for t in trs if isinstance(t, str)]})
    return out


def _tr_name(key: str | None) -> str | None:
    from .events_db import _loc
    return _loc(key) if key else None


@action('get_traditions', '传统概况（只读）：当前凝聚力、已采纳的传统树和单项、现在能采纳的（游戏自己判断，含是否付得起）。'
        'next_tradition_cost = 下一项的花费（同一时刻所有传统相同；unity 为游戏内存里的实时值）',
        params={'max_age_s': '快照最大陈旧秒数，默认 0（现导出）', 'all': '是否列出所有类别（含不能采纳的），默认 false'})
def _get_traditions(ctx, max_age_s: float = 0, all: bool = False) -> dict:  # noqa: A002
    s = ctx.snapshot(max_age_s)
    _, c = s.country(None)
    adopted = c.get('traditions')
    adopted = list(adopted) if isinstance(adopted, (list, tuple)) else ([adopted] if isinstance(adopted, str) else [])
    res = c.get('modules', {}).get('standard_economy_module', {}).get('resources', {})
    cats = _tradition_categories(ctx.config.GAME_DIR)
    candidates = []
    for cat in cats:
        if cat['adopt'] in adopted:
            candidates += [t for t in cat['traditions'] if t not in adopted]
        else:
            candidates.append(cat['adopt'])
    can = ctx.pipe().can_adopt_traditions(candidates).get('results', {}) if candidates else {}
    trees, available = [], []
    for cat in cats:
        in_tree = cat['adopt'] in adopted
        if in_tree:
            done = [t for t in cat['traditions'] if t in adopted]
            nxt = [{'key': t, 'name': _tr_name(t), 'can_adopt': can.get(t, {}).get('can')}
                   for t in cat['traditions'] if t not in adopted]
            trees.append({'category': cat['category'], 'name': _tr_name(cat['category']),
                          'adopted': [{'key': t, 'name': _tr_name(t)} for t in done],
                          'remaining': nxt, 'finished': cat['finish'] in adopted})
            available += [x for x in nxt if x['can_adopt']]
        else:
            r = can.get(cat['adopt'], {})
            if r.get('can') or all:
                available.append({'key': cat['adopt'], 'name': _tr_name(cat['category']), 'kind': 'adopt_tree',
                                  'can_adopt': r.get('can'), 'reason': None if r.get('can') else r.get('reason')})
    try:
        cost = ctx.pipe().tradition_cost().get('cost', {})
    except Exception:  # noqa: BLE001 —— 读花费失败不影响其余信息
        cost = {}
    unity_now = cost.get('unity', {}).get('have')
    return {'date': s.date if hasattr(s, 'date') else None,
            'unity': unity_now if unity_now is not None else float(res.get('unity', 0) or 0),
            'next_tradition_cost': {k: v.get('cost') for k, v in cost.items()},
            'adopted_trees': trees, 'available_now': available,
            'note': '采纳整棵树 = adopt_tradition 传 tree 的 key（tr_xxx_adopt）；树里单项传各自的 key。'}


@action('adopt_tradition', '【会改动游戏，须皇帝在本会话批准】采纳传统——和界面点"采纳"完全一样（游戏检查、扣凝聚力）。'
        'tradition = tr_xxx_adopt（采纳整棵树）或树里单项（如 tr_discovery_to_boldly_go）；dry_run=true 只问能不能采纳',
        params={'tradition': '传统内部名（get_traditions 里的 key）', 'dry_run': '只检查不执行，默认 false'})
def _adopt_tradition(ctx, tradition: str, dry_run: bool = False) -> dict:
    r = ctx.pipe().adopt_tradition(str(tradition).strip(), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'tradition': tradition,
            'name': _tr_name(str(tradition).strip()), 'dry_run': bool(dry_run)}


def _as_items(x) -> list:
    return list(x) if isinstance(x, (list, tuple)) else ([x] if x is not None else [])


def _active_edicts(c: dict) -> list[str]:
    """存档里已启用的法令。【已验证 2026-11-30】edicts = { {edict=research_subsidies date=-5070.07.21 perpetual=yes
    start_date=2210.12.20} }：perpetual=yes 的是常驻法令，date 是哨兵值（无到期日）。"""
    out = []
    for e in _as_items(c.get('edicts')):
        if isinstance(e, dict) and e.get('edict'):
            perpetual = e.get('perpetual') == 'yes'
            out.append({'edict': e.get('edict'), 'since': e.get('start_date'), 'perpetual': perpetual,
                        'until': None if perpetual else e.get('date')})
    return out



_EDICT_COSTS: dict = {}


def _edict_costs() -> dict:
    """The script's cost and upkeep of every edict (common/edicts/*.txt, `resources`): {edict: {'cost': [block], 'upkeep': [block],
    'length_months'}}, a block being {'amounts': {resource: base}, 'multiplier': str | None, 'if': trigger | None}.
    An edict can have several blocks (zro_crystal: unity by empire size and zro by its own formula)."""
    if _EDICT_COSTS:
        return _EDICT_COSTS
    import re
    from . import config
    from .clausewitz import parse_script
    for f in sorted((config.GAME_DIR / 'common' / 'edicts').glob('*.txt')):
        raw = f.read_bytes()
        txt = raw.decode('utf-8-sig', errors='ignore')
        vars_ = {m.group(1): float(m.group(2)) for m in re.finditer(r'^(@\w+)\s*=\s*(-?[\d.]+)', txt, re.M)}
        try:
            d = parse_script(raw)
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(d, dict):
            continue
        for k, body in d.items():
            if not isinstance(body, dict):
                continue
            res = body.get('resources') if isinstance(body.get('resources'), dict) else {}

            def blocks(raw_blocks, vars_=vars_):
                out = []
                for block in raw_blocks if isinstance(raw_blocks, list) else [raw_blocks]:
                    if not isinstance(block, dict):
                        continue
                    amounts = {}
                    for rk, rv in block.items():
                        if rk in ('multiplier', 'mult', 'trigger'):
                            continue
                        v = vars_.get(rv, rv) if isinstance(rv, str) else rv
                        try:
                            amounts[rk] = float(v)
                        except (TypeError, ValueError):
                            amounts[rk] = rv
                    out.append({'amounts': amounts, 'multiplier': block.get('multiplier', block.get('mult')), 'if': block.get('trigger')})
                return out

            length = body.get('length')
            length = vars_.get(length, length) if isinstance(length, str) else length
            _EDICT_COSTS[k] = {'cost': blocks(res.get('cost')), 'upkeep': blocks(res.get('upkeep')),
                               'length_months': None if str(length) in ('-1', '-1.0') else length}
    return _EDICT_COSTS


def _edict_size_multiplier(c: dict) -> float | None:
    """The game's `value:edict_size_effect` for this country: 1 + 0.01 per point of empire size over EMPIRE_SIZE_BASE
    (common/script_values/00_script_values.txt). None = the size or the define could not be read."""
    from .actions_alerts import empire_size_base
    size, base = _f_or_none(c.get('empire_size')), empire_size_base()
    return None if size is None or base is None else round(1 + 0.01 * max(0.0, size - base), 4)


def _edict_cost_row(key: str, size_multiplier: float | None) -> dict:
    """Cost fields of one edict for a list row, at our empire size. A multiplier we cannot work out is named, not guessed."""
    d = _edict_costs().get(key)
    if d is None:
        return {}
    row = {'cost': {}, 'upkeep_monthly': {}, 'length_months': d['length_months']}
    unscaled, conditional = {}, []
    for field, kind in (('cost', 'cost'), ('upkeep_monthly', 'upkeep')):
        for b in d[kind]:
            m = b['multiplier']
            f = size_multiplier if m == 'value:edict_size_effect' else None if m is not None else 1
            got = {r: round(v * (1 if f is None else f), 2) if isinstance(v, float) else v for r, v in b['amounts'].items()}
            if f is None:
                unscaled.update(dict.fromkeys(got, m))
            if b['if'] is not None:
                conditional.append({field: got, 'if': b['if']})
                continue
            for r, v in got.items():
                old = row[field].get(r)
                row[field][r] = round(old + v, 2) if isinstance(old, float) and isinstance(v, float) else v
    if unscaled:
        row['multiplier_not_applied'] = unscaled
    if conditional:
        row['conditional'] = conditional
    return row


def _leader_recruit_cost(level) -> float | None:
    """招募花费（凝聚力）= 50 × (等级-1)² + 25 × (等级-1) + 100（script_values leader_cost，按基础等级）。"""
    try:
        lv = int(level)
    except (TypeError, ValueError):
        return None
    return 50 * (lv - 1) ** 2 + 25 * (lv - 1) + 100


@action('list_edicts', '法令（只读，游戏判断）：已启用的、现在对本国开放且能启用的（和界面法令列表同款过滤：potential + 前置），带游戏校验结果。'
        '付不起 / 法令上限满时游戏校验会拒，msg 里能看到',
        params={'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_edicts(ctx, max_age_s: float = 60) -> dict:
    from .localisation import table
    s = ctx.snapshot(max_age_s)
    _, c = s.country(None)
    keys = _game_keys('edicts')
    res = ctx.pipe().request('build_dry_batch', kind='edict_on', keys=','.join(keys)).get('results') or {}
    loc = table()
    avail, blocked = [], []
    active = {e['edict'] for e in _active_edicts(c)}
    size_mult = _edict_size_multiplier(c)
    for k in keys:
        if k in active:
            continue
        v = res.get(k) or {}
        msg = v.get('msg', '')
        if msg.startswith('this edict is not available') or msg == 'unknown edict':
            continue
        row = {'edict': k, 'name': loc.get(f'edict_{k}') or loc.get(k), 'msg': msg, **_edict_cost_row(k, size_mult)}
        (avail if v.get('ok') else blocked).append(row)
    act = [{**e, **_edict_cost_row(e['edict'], size_mult)} for e in _active_edicts(c)]
    paid = (((c.get('budget') or {}).get('current_month') or {}).get('expenses') or {}).get('edicts')
    paid = {r: round(v, 2) for r, x in paid.items() if (v := _f_or_none(x)) is not None} if isinstance(paid, dict) else {}
    return {'snapshot_date': s.date, 'active': act, 'can_activate_now': avail,
            'empire_size': _f_or_none(c.get('empire_size')), 'size_multiplier': size_mult, 'paid_this_month': paid,
            'cost_note': 'cost / upkeep_monthly already include size_multiplier (+1% per point of empire size over 100); a resource in '
                         'multiplier_not_applied is the base amount, its multiplier is not worked out. Not included: the edict fund, '
                         'which pays part of the unity upkeep, and edict cost / upkeep modifiers. paid_this_month = what the '
                         'budget really charged for all edicts together',
            'shown_but_rejected': blocked,
            'note': '下令：run_action set_edict {edict, activate: true/false}。法令要花影响力 / 能量等，有持续时间或锁定期'}


@action('set_edict', '【会改动游戏】启用 / 取消法令——和法令界面点按钮一样（游戏校验、扣资源；取消受锁定期限制）',
        params={'edict': '法令键（list_edicts 里的）', 'activate': 'true 启用（默认）/ false 取消', 'dry_run': '只校验，默认 false'})
def _set_edict(ctx, edict: str, activate: bool = True, dry_run: bool = False) -> dict:
    r = ctx.pipe().request('edict', edict=str(edict), activate=bool(activate), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}


@action('list_ascension_perks', '飞升天赋（只读，游戏校验）：已选的、现在能选的。每采纳完一棵传统树（或其他来源）多一个天赋槽；'
        '没有空槽时全部会被拒',
        params={'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_ascension_perks(ctx, max_age_s: float = 60) -> dict:
    from .localisation import table
    s = ctx.snapshot(max_age_s)
    _, c = s.country(None)
    keys = _game_keys('ascension_perks', 'ap_')
    res = ctx.pipe().request('build_dry_batch', kind='perk', keys=','.join(keys)).get('results') or {}
    loc = table()
    ok = [{'perk': k, 'name': loc.get(k)} for k in keys if (res.get(k) or {}).get('ok')]
    taken = [x for x in _as_items(c.get('ascension_perks')) if isinstance(x, str)]
    return {'snapshot_date': s.date, 'taken': taken, 'can_pick_now': ok,
            'note': '下令：run_action pick_ascension_perk {perk}。能选的为空 = 没有空天赋槽或条件都不满足'}


@action('pick_ascension_perk', '【会改动游戏】选飞升天赋——和飞升天赋界面点选一样（游戏校验）',
        params={'perk': '天赋键（list_ascension_perks 里的，如 ap_technological_ascendancy）', 'dry_run': '只校验，默认 false'})
def _pick_ascension_perk(ctx, perk: str, dry_run: bool = False) -> dict:
    r = ctx.pipe().request('pick_perk', perk=str(perk), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}


# ---------------- 政策（policy；命令层，和政策界面选选项 + 确认一样） ----------------

def _policy_options(pipe) -> dict:
    out = {}
    for part in (pipe.request('policy_names').get('output') or '').split(';'):
        if ':' in part:
            k, v = part.split(':', 1)
            out[k] = [x for x in v.split(',') if x]
    return out


@action('list_policies', '政策（只读）：我方现行的每条政策、改的日期，以及游戏现在允许改成的选项（游戏逐个校验：potential / allow / 冷却）。'
        '改过的政策 10 年内不能再改',
        params={'include_locked': '也列出现在一个选项都改不了的政策（冷却中 / 不适用），默认 false'})
def _list_policies(ctx, include_locked: bool = False) -> dict:
    from .localisation import table
    s = ctx.snapshot(120)
    _, c = s.country(None)
    ap = c.get('active_policies') or []
    ap = ap if isinstance(ap, list) else [ap]
    cur = {a.get('policy'): a for a in ap if isinstance(a, dict)}
    pipe = ctx.pipe()
    opts = _policy_options(pipe)
    keys = [f'{p}:{o}' for p, os_ in opts.items() for o in os_ if (cur.get(p) or {}).get('selected') != o]
    res = pipe.request('build_dry_batch', kind='policy', keys=','.join(keys)).get('results') or {}
    loc = table()
    out = []
    for p, os_ in opts.items():
        a = cur.get(p) or {}
        can = [{'option': o, 'name': loc.get(o)} for o in os_ if (res.get(f'{p}:{o}') or {}).get('ok')]
        if not a and not can and not include_locked:
            continue  # 不适用于本国（如蜂巢 / 机械专用）
        row = {'policy': p, 'name': loc.get(p), 'current': a.get('selected'), 'current_name': loc.get(a.get('selected')),
               'changed': a.get('date'), 'can_change_to': can}
        if not can and not include_locked:
            row = {'policy': p, 'current': a.get('selected'), 'changed': a.get('date'), 'can_change_to': []}
        out.append(row)
    return {'policies': out, 'note': '改：run_action set_policy {policy, option}。can_change_to 为空 = 冷却中或没有别的可选项'}


@action('set_policy', '【会改动游戏】改一条政策——和政策界面点选项再确认一样（游戏校验 potential / allow / 冷却）。改后 10 年内不能再改',
        params={'policy': '政策键（list_policies 里的，如 economic_policy）', 'option': '选项键（如 economic_policy_military）',
                'dry_run': '只校验，默认 false'})
def _set_policy(ctx, policy: str, option: str, dry_run: bool = False) -> dict:
    r = ctx.pipe().request('set_policy', policy=str(policy), option=str(option), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}


# ---------------- 局势（situations：资源亏空等；界面局势日志里选"做法"） ----------------
_SITUATION_DEFS: dict = {}


def _tooltip_keys(block) -> list:
    """Localisation keys of the `custom_tooltip`s directly in a block (not inside hidden_effect or any other child)."""
    out = []
    for v in _as_list_any(block.get('custom_tooltip') if isinstance(block, dict) else None):
        k = v if isinstance(v, str) else ((v.get('text') or v.get('tooltip')) if isinstance(v, dict) else None)
        if isinstance(k, str) and k:
            out.append(k)
    return out


def _sit_num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return x


_PROGRESS_KEYS = frozenset({'desc', 'add', 'subtract', 'current_situation_approach', 'OR'})


def _progress_modifiers(mp) -> list:
    """`monthly_progress = { modifier = { current_situation_approach = X add = N } ... }` ->
    [{'approaches': [...], 'value': add - subtract or None, 'plain': the approach is its only condition}]."""
    out = []
    for m in _as_list_any(mp.get('modifier') if isinstance(mp, dict) else None):
        if not isinstance(m, dict):
            continue
        names = [x for x in _as_list_any(m.get('current_situation_approach')) if isinstance(x, str)]
        plain = set(m) <= _PROGRESS_KEYS
        for o in _as_list_any(m.get('OR')):
            if isinstance(o, dict) and set(o) == {'current_situation_approach'}:
                names += [x for x in _as_list_any(o['current_situation_approach']) if isinstance(x, str)]
            else:
                plain = False
        add, sub = _sit_num(m.get('add', 0)), _sit_num(m.get('subtract', 0))
        value = add - sub if isinstance(add, float) and isinstance(sub, float) else None
        out.append({'approaches': names, 'value': value, 'plain': plain and value is not None})
    return out


def _mod_values(m: dict, svars: dict) -> dict:
    """A modifier block with `@var` values resolved from the file's top level and numbers as floats."""
    out = {}
    for k, v in m.items():
        if isinstance(v, str) and v.startswith('@'):
            v = svars.get(v, v)
        n = _sit_num(v)
        out[k] = n if isinstance(n, float) else v
    return out


def _triggered_modifiers(stage: dict, svars: dict) -> list:
    """A stage's `triggered_modifier` blocks: [{potential, modifier}]. Two spellings in 4.6 (02_deficit_situations.txt):
    a `modifier = {...}` block next to `potential`, or the modifier keys written inline next to it (energy deficit).
    Minister 2382.09: artisans slowed while minerals stood at 0 and no tool said why - these blocks are the reason."""
    out = []
    for t in _as_list_any(stage.get('triggered_modifier')):
        if not isinstance(t, dict):
            continue
        m = t.get('modifier') if isinstance(t.get('modifier'), dict) else {k: v for k, v in t.items() if k not in ('potential', 'modifier')}
        if m:
            out.append({'potential': t.get('potential'), 'modifier': _mod_values(m, svars)})
    return out


def _stage_effects(stage: dict, ct) -> list:
    """What a stage does to us: the plain stage modifier, then each triggered_modifier with applies = True / False / None
    (its potential decided for our country by `_CountryTriggers`; None = it asks something not decided here)."""
    from .events_db import _script
    out = []
    if isinstance(stage.get('modifier'), dict) and stage['modifier']:
        out.append({'modifier': _mod_values(stage['modifier'], {}), 'applies': True, 'when': None})
    for t in stage.get('triggered') or []:
        pot = t.get('potential')
        out.append({'modifier': t['modifier'], 'applies': True if pot is None else (ct.block(pot) if ct else None),
                    'when': _script(pot) if isinstance(pot, dict) else None})
    return out


def _situation_defs() -> dict:
    """common/situations: {type: {'approaches': [...], 'stages': [...], 'progress': [...], 'on_fail': [tooltip keys],
    'on_complete': [tooltip keys]}}. Only what the situation window shows is kept: names, modifiers, resource blocks,
    `custom_tooltip` keys and the monthly-progress table. Effects (on_select, on_first_enter, hidden_effect, the
    outcome events) are not read."""
    if _SITUATION_DEFS:
        return _SITUATION_DEFS
    from . import config
    from .clausewitz import parse_script
    for f in sorted((config.GAME_DIR / 'common' / 'situations').glob('*.txt')):
        try:
            d = parse_script(f.read_bytes())
        except Exception:  # noqa: BLE001
            continue
        svars = {k: v for k, v in d.items() if isinstance(k, str) and k.startswith('@')} if isinstance(d, dict) else {}
        for k, v in (d.items() if isinstance(d, dict) else []):
            if not isinstance(v, dict):
                continue
            aps = [a for a in _as_list_any(v.get('approach')) if isinstance(a, dict) and a.get('name')]
            st = v.get('stages') if isinstance(v.get('stages'), dict) else {}
            approaches = []
            for a in aps:
                res = a.get('resources') if isinstance(a.get('resources'), dict) else {}
                blocks = [{'kind': kind, 'trigger': b.get('trigger'),
                           'amounts': {rk: _sit_num(rv) for rk, rv in b.items() if rk not in ('trigger', '_values', 'multiplier')},
                           'scaled': 'multiplier' in b}
                          for kind in ('cost', 'upkeep', 'produces') for b in _as_list_any(res.get(kind)) if isinstance(b, dict)]
                approaches.append({'name': a.get('name'), 'modifier': a.get('modifier'), 'has_potential': a.get('potential') is not None,
                                   'has_allow': a.get('allow') is not None, 'default': a.get('default') == 'yes',
                                   'potential': a.get('potential'), 'resources': blocks,
                                   'tooltips': _tooltip_keys(a.get('on_select'))})
            _SITUATION_DEFS[k] = {
                'approaches': approaches,
                'stages': [{'stage': sk, 'end': sv.get('end'), 'modifier': sv.get('modifier'), 'tooltips': _tooltip_keys(sv),
                            'triggered': _triggered_modifiers(sv, svars)}
                           for sk, sv in st.items() if isinstance(sv, dict)],
                'progress': _progress_modifiers(v.get('monthly_progress')),
                'on_fail': _tooltip_keys(v.get('on_fail')), 'on_complete': _tooltip_keys(v.get('on_progress_complete'))}
    return _SITUATION_DEFS


_LOGIC = ('AND', 'OR', 'NOT', 'NOR', 'NAND')


def _flag_trigger(trig, flags) -> bool | None:
    """A trigger made only of `has_situation_flag` and AND / OR / NOT / NOR / NAND, decided from the situation's flags in
    the save. None = it asks something else (not decided here). Explicit node list, no recursion."""
    if not isinstance(trig, dict):
        return None
    nodes = [['AND', trig, None, []]]  # op, block, parent index, results of its parts
    i = 0
    while i < len(nodes):
        blk, res = nodes[i][1], nodes[i][3]
        for k, v in blk.items():
            for one in _as_list_any(v):
                if k == 'has_situation_flag' and isinstance(one, str):
                    res.append(one in flags)
                elif k in _LOGIC and isinstance(one, dict):
                    nodes.append([k, one, i, []])
                else:
                    res.append(None)
        i += 1
    for i in range(len(nodes) - 1, -1, -1):  # a child always sits after its parent
        op, _, parent, res = nodes[i]
        if op in ('AND', 'NAND'):
            val = False if False in res else (None if None in res else True)
        else:
            val = True if True in res else (None if None in res else False)
        if op in ('NOT', 'NOR', 'NAND') and val is not None:
            val = not val
        if parent is None:
            return val
        nodes[parent][3].append(val)
    return None


def _situation_flags(v: dict) -> set:
    return set(v.get('flags')) if isinstance(v.get('flags'), dict) else set()


def _approach_offered(a: dict, flags: set) -> bool | None:
    """Does the situation window list this approach: its `potential`. True without one; None when it asks more than flags."""
    return True if a.get('potential') is None else _flag_trigger(a['potential'], flags)


def _situation_target(s, v: dict, me: str) -> dict | None:
    """What the situation is about, as its window's header names it: {'type': 'planet', planet_id, name, system...}."""
    t = v.get('target')
    if not isinstance(t, dict) or t.get('id') is None:
        return None
    tid = _f_int(t.get('id'))
    if t.get('type') != 'planet':
        out = {'type': t.get('type'), 'id': tid}
        if t.get('type') == 'country':
            out['ours'] = str(t.get('id')) == me
        return out
    from .localisation import render
    p = ((s._section('planets') or {}).get('planet') or {}).get(str(t.get('id')))
    out = {'type': 'planet', 'planet_id': tid, 'name': None, 'system_id': None, 'system': None, 'owner': None}
    if not isinstance(p, dict):
        return out
    try:
        out['name'] = render(p.get('name')) or None
    except Exception:  # noqa: BLE001
        pass
    sysid = (p.get('coordinate') or {}).get('origin') if isinstance(p.get('coordinate'), dict) else None
    out['system_id'] = _f_int(sysid)
    out['system'] = s._system_name(sysid) if sysid is not None else None
    owner = p.get('owner')
    out['owner'] = 'none' if owner is None else ('ours' if str(owner) == me else 'other')
    return out


@action('list_situations', 'Our situations (read-only, same as the situation log): type, target (planet id / name / system, ours or '
        'not), progress, last month\'s change, stage (penalty, tooltip, where it ends), current approach. Per approach: offered '
        '(the window lists it), available (the game accepts it), tooltip, upkeep that applies now (monthly), monthly_progress '
        'it adds, modifier. Outcomes the window does not show are not shown here either. Deficit situations: progress falls 5 a '
        'month only with a monthly income >= 0 of that resource; a stock with a negative income gives -1. stage_effects = what '
        'the current stage does to us: its modifier and each triggered_modifier with applies true / false / null (e.g. the '
        'mineral deficit cuts artisan / foundry workforce)',
        params={'max_age_s': 'max snapshot age in seconds, default 30',
                'approaches': 'false = skip the per-approach game checks (faster; the tick uses it), default true'})
def _list_situations(ctx, max_age_s: float = 30, approaches: bool = True) -> dict:
    from .events_db import _script
    from .gamestate import _f
    from .localisation import table
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    loc = table()

    def texts(keys):
        return [_strip_fmt_any(loc.get(k)) or k for k in keys]

    defs = _situation_defs()
    want_aps = str(approaches).lower() not in ('false', '0', 'no')
    pipe = ctx.pipe() if want_aps else None
    try:
        ct = _CountryTriggers(s)
    except Exception:  # noqa: BLE001 - a snapshot without our country still lists its situations
        ct = None
    out = []
    for sid, v in ((s._section('situations') or {}).get('situations') or {}).items():
        if not isinstance(v, dict) or str(v.get('country')) != me:
            continue
        t = v.get('type')
        d = defs.get(t, {})
        flags = _situation_flags(v)
        stage = _f_int(v.get('stage'))
        stages = d.get('stages') or []
        cur = stages[stage] if stage is not None and 0 <= stage < len(stages) else None
        prog = d.get('progress') or []
        aps = []
        for a in (d.get('approaches') or []) if want_aps else []:
            name = a['name']
            offered = _approach_offered(a, flags)
            row = {'approach': name, 'name': _strip_fmt_any(loc.get(name)), 'current': name == v.get('approach'), 'offered': offered}
            if offered is False:
                row.update(available=False, detail='not offered: the situation window does not list this approach now')
            else:
                r = pipe.request('set_situation_approach', situation_id=int(sid), approach=name, dry_run=True)
                row.update(available=bool(r.get('game_ok')), detail=None if r.get('game_ok') else r.get('output'))
                if offered is None:
                    row['offered_note'] = 'its condition asks more than the situation\'s flags: not decided here'
            row['tooltip'] = texts(a.get('tooltips') or [])
            for kind in ('cost', 'upkeep', 'produces'):
                blocks = [b for b in a.get('resources') or [] if b['kind'] == kind]
                if not blocks and kind != 'upkeep':
                    continue
                total, unknown = {}, []
                for b in blocks:
                    ok = True if b['trigger'] is None else _flag_trigger(b['trigger'], flags)
                    if ok is None or b['scaled']:  # condition not decided here, or an amount scaled by a script value
                        unknown.append({'amounts': b['amounts'],
                                        'when': _script(b['trigger']) if isinstance(b['trigger'], dict) else None,
                                        **({'scaled': True} if b['scaled'] else {})})
                    elif ok:
                        for rk, rv in b['amounts'].items():
                            total[rk] = total.get(rk, 0) + rv if isinstance(rv, float) and isinstance(total.get(rk, 0), (int, float)) else rv
                row[kind] = total
                if unknown:
                    row[f'{kind}_unknown'] = unknown
            mine = [m for m in prog if name in m['approaches']]
            plain = [m['value'] for m in mine if m['plain']]
            row['monthly_progress'] = sum(plain) if plain else None
            if len(mine) > len(plain):
                row['monthly_progress_other'] = len(mine) - len(plain)
            row['modifier'] = a['modifier']
            aps.append(row)
        one = {'situation_id': int(sid), 'type': t, 'name': _strip_fmt_any(loc.get(t)), 'target': _situation_target(s, v, me),
               'progress': _f(v.get('progress')), 'last_month_change': _f(v.get('last_month_progress')), 'stage': stage,
               'stage_key': cur['stage'] if cur else None, 'stage_ends_at': _f(cur['end']) if cur else None,
               'stage_penalty': cur['modifier'] if cur else None,
               'stage_tooltip': ' '.join(texts(cur['tooltips'])) or None if cur else None,
               'stage_effects': _stage_effects(cur, ct) if cur else [],
               'approach': v.get('approach'), 'approaches': aps if want_aps else 'not checked (approaches=false)'}
        for key, name in (('on_fail', 'on_fail_tooltip'), ('on_complete', 'on_complete_tooltip')):
            if d.get(key):
                one[name] = texts(d[key])
        out.append(one)
    return {'snapshot_date': s.date, 'situations': out,
            'note': 'Change approach: run_action set_situation_approach {situation_id, approach, dry_run}. upkeep = per month, '
                    'only the blocks that apply now (blocks behind a situation flag we do not have are left out, like in the '
                    'window); *_unknown = blocks whose condition is not decided here. monthly_progress = what the approach '
                    'itself adds per month (None = the definition names none); monthly_progress_other = further entries for '
                    'that approach behind other conditions; last_month_change is what the game actually applied.'}


@action('set_situation_approach', '【dry_run=false 时会改动游戏】Change the approach of one of our situations (the situation log\'s '
        'approach buttons, validated by the game). Own situations only, and only approaches the window offers now (the game\'s '
        'validator checks neither)',
        params={'situation_id': 'situation id (from list_situations)', 'approach': 'approach key', 'dry_run': 'validate only, default false'})
def _set_situation_approach(ctx, situation_id, approach: str, dry_run: bool = False) -> dict:
    s = ctx.snapshot(60)
    v = ((s._section('situations') or {}).get('situations') or {}).get(str(int(situation_id)))
    if not isinstance(v, dict):
        raise ValueError(f'no situation {situation_id}')
    if str(v.get('country')) != str(s.player_country_id()):
        raise ValueError(f'situation {situation_id} is not ours')
    aps = {a['name']: a for a in (_situation_defs().get(v.get('type'), {}).get('approaches') or [])}
    if str(approach) not in aps:
        raise ValueError(f'{v.get("type")} has no approach {approach}; choose from {list(aps)}')
    if _approach_offered(aps[str(approach)], _situation_flags(v)) is False:
        offered = [n for n, a in aps.items() if _approach_offered(a, _situation_flags(v)) is not False]
        raise ValueError(f'{approach} is not offered by the situation window now (its `potential` does not hold); offered: {offered}')
    r = ctx.pipe().request('set_situation_approach', situation_id=int(situation_id), approach=str(approach), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'previous': v.get('approach'), 'dry_run': bool(dry_run)}


# ---------------- 议会议程（council agenda，2026-12-02，静态分析） ----------------
_AGENDA_DEFS: dict = {}


def _agenda_defs() -> dict:
    """common/council_agendas：{键: {potential, allow, modifier, finish_modifier, dlc}}"""
    if _AGENDA_DEFS:
        return _AGENDA_DEFS
    from . import config
    from .clausewitz import parse_script
    for f in sorted((config.GAME_DIR / 'common' / 'council_agendas').glob('*.txt')):
        try:
            data = parse_script(f.read_bytes())
        except Exception:  # noqa: BLE001
            continue
        for k, v in (data.items() if isinstance(data, dict) else []):
            if not isinstance(v, dict):
                continue
            req = _dlc_requirements(v.get('potential')) + _dlc_requirements(v.get('allow'))
            _AGENDA_DEFS[k] = {'modifier': v.get('modifier'), 'finish_modifier': v.get('finish_modifier'),
                               'potential': v.get('potential'), 'allow': v.get('allow'),
                               'requires_dlc': sorted(set(req)) or None,
                               'dlc_ok': (not req) or all(actions_diplomacy._dlc_trigger_installed(t) for t in req)}
    return _AGENDA_DEFS


_ASCENSION_PERK = {'has_genetic_ascension': 'ap_engineered_evolution', 'has_cybernetic_ascension': 'ap_the_flesh_is_weak',
                   'has_synthetic_ascension': 'ap_synthetic_evolution', 'has_psionic_ascension': 'ap_mind_over_matter'}


class _CountryTriggers:
    """国家作用域常见触发器的小求值器（议程 potential / allow 用）：True / False / None（看不懂）。
    【坑】议程命令的游戏校验不查 potential / allow（2328.07 实测：psionic / 和平主义议程都说能选），界面列表才查，所以这里自己算。"""

    def __init__(self, s):
        self.s = s
        _, c = s.country(None)
        self.c = c
        gov = c.get('government') or {}
        self.authority = gov.get('authority')
        self.civics = set(_as_list_any(gov.get('civics')))
        self.origin = gov.get('origin')
        self.ethics = set(_as_list_any((c.get('ethos') or {}).get('ethics')))
        self.perks = set(_as_list_any(c.get('ascension_perks')))
        self.traditions = set(_as_list_any(c.get('traditions')))
        ts = c.get('tech_status') or {}
        self.techs = {str(t) for t in _as_list_any(ts.get('technology'))}
        self.flags = set((c.get('flags') or {}).keys()) if isinstance(c.get('flags'), dict) else set()
        tm = c.get('timed_modifier') or {}
        self.modifiers = {str(x.get('modifier')) for x in _as_list_any(tm.get('items')) if isinstance(x, dict)}

    def _consumer_goods_upkeep(self) -> float:
        ex = (((self.c.get('budget') or {}).get('current_month') or {}).get('expenses') or {})
        total = 0.0
        for cat in ex.values():
            if isinstance(cat, dict):
                n = _f_or_none(cat.get('consumer_goods'))
                total += n or 0.0
        return total

    def _ethic(self, name):
        return f'ethic_{name}' in self.ethics or f'ethic_fanatic_{name}' in self.ethics

    def atom(self, k, v):
        yes = str(v) == 'yes'
        def b(x):
            return x if yes else (not x)
        k0 = k.rstrip('?')
        if k0.startswith('has_') and k0.endswith('_dlc') or k0 == 'has_nemesis':
            return b(actions_diplomacy._dlc_trigger_installed(k0))
        if k0 == 'host_has_dlc':
            return None
        if k0 == 'is_gestalt':
            return b(self.authority in ('auth_hive_mind', 'auth_machine_intelligence'))
        if k0 == 'is_hive_empire':
            return b(self.authority == 'auth_hive_mind')
        if k0 == 'is_machine_empire':
            return b(self.authority == 'auth_machine_intelligence')
        if k0 == 'is_megacorp':
            return b(self.authority == 'auth_corporate')
        if k0 == 'is_regular_empire':
            return b(self.authority not in ('auth_hive_mind', 'auth_machine_intelligence'))
        if k0 in ('is_individual_machine', 'is_nomadic', 'is_dark_consortium_empire', 'is_wilderness_empire', 'is_natural_design_empire'):
            # 本局人类民主国家都不是；这些都有专门的起源 / 公民性，见到就看不懂
            special = any(x for x in self.civics | {self.origin or ''} if any(t in x for t in ('machine', 'nomad', 'consortium', 'wilderness', 'natural_design')))
            return None if special else b(False)
        if k0 == 'is_country_type':
            return str(v) == str(self.c.get('type') or 'default')
        if k0 == 'is_fallen_empire':  # the save's country type; awakened empires count too
            return b(str(self.c.get('type')) in ('fallen_empire', 'awakened_fallen_empire'))
        if k0 == 'is_catalytic_empire':  # common/scripted_triggers: has_valid_civic one of the four catalytic civics
            return b(any('catalytic_processing' in x for x in self.civics))
        if k0 == 'country_uses_consumer_goods':
            # The scripted trigger is an AI heuristic over pop jobs; the budget says it directly: something pays consumer goods.
            return b(self._consumer_goods_upkeep() > 0)
        if k0 == 'is_homicidal':
            return b(bool(self.civics & {'civic_fanatic_purifiers', 'civic_machine_terminator', 'civic_hive_devouring_swarm'}))
        if k0.startswith('is_') and k0[3:] in ('pacifist', 'militarist', 'xenophile', 'xenophobe', 'egalitarian', 'authoritarian',
                                                  'materialist', 'spiritualist'):
            return b(self._ethic(k0[3:]))
        if k0 in _ASCENSION_PERK:
            return b(_ASCENSION_PERK[k0] in self.perks)
        if k0 in ('has_purity_ascension', 'has_cloning_ascension', 'has_mutation_ascension'):
            return b(False) if not actions_diplomacy._dlc_trigger_installed('has_biogenesis_dlc') else None
        if k0 in ('has_civic', 'has_valid_civic'):
            return str(v) in self.civics
        if k0 == 'has_origin':
            return str(v) == self.origin
        if k0 == 'has_ethic':
            return str(v) in self.ethics
        if k0 == 'has_tradition':
            return str(v) in self.traditions
        if k0 == 'has_ascension_perk':
            return str(v) in self.perks
        if k0 == 'has_technology':
            return str(v) in self.techs
        if k0 == 'has_country_flag':
            return str(v) in self.flags
        if k0 == 'has_modifier':
            return str(v) in self.modifiers
        if k0 == 'always':
            return yes
        return None

    def block(self, blk, mode='AND'):
        """块求值：mode AND / OR / NOR / NAND。"""
        if blk is None:
            return True
        items = []
        if isinstance(blk, list):
            for x in blk:
                items.append(self.block(x, 'AND'))
        elif isinstance(blk, dict):
            for k, v in blk.items():
                vals = v if isinstance(v, list) and k not in ('if',) else [v]
                for one in vals:
                    if k in ('AND', 'OR', 'NOR', 'NAND'):
                        items.append(self.block(one, k))
                    elif k == 'NOT':
                        r = self.block(one, 'AND')
                        items.append(None if r is None else not r)
                    elif k in ('if', 'limit', 'which', 'value', '_op', '_value', '_values'):
                        items.append(None)
                    elif k in ('custom_tooltip', 'custom_tooltip_fail') and isinstance(one, dict):
                        items.append(self.block({x: y for x, y in one.items() if x not in ('fail_text', 'success_text', 'text')}, 'AND'))
                    elif k in ('fail_text', 'success_text', 'text'):
                        continue
                    elif isinstance(one, dict):
                        # ideology? = {is_pacifist = yes} 这类子作用域：只认 ideology（= 本国理念）
                        # owner = {...}: in a situation's potential the owner is our country (situations are ours only)
                        items.append(self.block(one, 'AND') if k.rstrip('?') in ('ideology', 'owner') else None)
                    else:
                        items.append(self.atom(k, one))
        else:
            return None
        def all3(xs):
            if any(x is False for x in xs):
                return False
            return None if any(x is None for x in xs) else True
        def any3(xs):
            if any(x is True for x in xs):
                return True
            return None if any(x is None for x in xs) else False
        if mode == 'AND':
            return all3(items)
        if mode == 'OR':
            return any3(items)
        if mode == 'NOR':
            r = any3(items)
            return None if r is None else not r
        if mode == 'NAND':
            r = all3(items)
            return None if r is None else not r
        return None


@action('list_agendas', '议会议程（只读）：当前议程和进度、游戏校验现在能选的议程（带效果：进行中修正 modifier、启动后修正 finish_modifier）',
        params={'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_agendas(ctx, max_age_s: float = 60) -> dict:
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    _, c = s.country(None)
    gov = c.get('government') or {}
    pipe = ctx.pipe()
    rows, unavailable = [], []
    tr = _CountryTriggers(s)
    for k, d in _agenda_defs().items():
        if not d['dlc_ok']:
            continue
        pot = tr.block(d['potential'])
        if pot is False:
            continue
        r = pipe.request('council_agenda', agenda=k, dry_run=True)
        if not r.get('game_ok'):
            continue  # 冷却中 / 不存在
        allow = tr.block(d['allow'])
        row = {'agenda': k, 'name': render({'key': f'council_agenda_{k}_name'}) or k,
               'modifier': d['modifier'], 'finish_modifier': d['finish_modifier']}
        if pot is None or allow is None:
            row['uncertain'] = '条件里有工具看不懂的触发器，界面列表里核对一下'
        (unavailable if allow is False else rows).append(row)
    return {'current': gov.get('council_agenda'), 'progress': _f_or_none(gov.get('council_agenda_progress')),
            'live': agenda_live(ctx),
            'available': rows, 'unavailable_allow_failed': [r['agenda'] for r in unavailable],
            'note': '选：run_action set_agenda {agenda}。换议程保留已有进度（游戏 effect 说明原文）；但当前议程进度已满（可启动）时界面不让换。'
                    '进度 = 每位议员每月 10 + 技能 0.5/级（defines），议员越多越快。live = 游戏实时的进度 / 花费 / 能否启动。'
                    '启动要手动（游戏提示 core.116："议程完成后在议会页启动，再选新议程"）：ready=1 时 run_action launch_agenda。'
                    '提前花凝聚力启动不提供'}


def agenda_live(ctx) -> dict | None:
    """Live {progress, cost, ready} of the current agenda from the game (pipe op agenda_state); None when unavailable."""
    import json
    try:
        r = ctx.pipe().request('agenda_state')
        d = json.loads(r.get('output') or '{}')
        return d if d.get('ready', -1) >= 0 else None
    except Exception:  # noqa: BLE001
        return None


@action('launch_agenda', '【会改动游戏】启动已完成的议会议程——和议会页"Launch Agenda"按钮一样（完成后启动免费，启动后要再选新议程）。'
        '只在进度 >= 花费时放行：游戏的启动命令本身不查进度，提前启动（界面要付凝聚力）不提供',
        params={'dry_run': '只校验，默认 false'})
def _launch_agenda(ctx, dry_run: bool = False) -> dict:
    # Minister 2226 (campaign 8): Infinite Opportunities sat finished for years - launching is manual. The DLL refuses
    # unless the game's own "ready" check (sub_6f5f90: progress >= cost) passes.
    before = agenda_live(ctx)
    r = ctx.pipe().request('council_agenda', launch=True, dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run), 'before': before}
    if out['ok'] and not dry_run:
        out['next_step'] = 'pick a new agenda: list_agendas -> set_agenda {agenda}'
        # The agenda is not among the compared save facts: confirm from the live read (minister 2215.03: a launch that
        # worked came back confirmed=false). Claimed only when the game's own "ready" flag really dropped.
        import time
        after = None
        for _ in range(6):
            time.sleep(0.25)
            after = agenda_live(ctx)
            if after and after.get('ready') == 0:
                break
        out['after'] = after
        if before and before.get('ready') == 1 and after and after.get('ready') == 0:
            out['read_back_confirmed'] = (f'launched: the live agenda is no longer ready (progress {before.get("progress")} / cost '
                                          f'{before.get("cost")} -> progress {after.get("progress")}); no agenda runs until set_agenda')
    return out


@action('set_agenda', '【会改动游戏】选议会议程——和议会界面议程列表点一项一样（游戏校验）',
        params={'agenda': '议程键（list_agendas 里的，如 agenda_evolving_society）', 'dry_run': '只校验，默认 false'})
def _set_agenda(ctx, agenda, dry_run: bool = False) -> dict:
    d = _agenda_defs().get(str(agenda))
    if d is None:
        raise ValueError(f'没有议程 {agenda}（list_agendas）')
    if not d['dlc_ok']:
        raise ValueError(f'议程 {agenda} 需要未安装的 DLC：{d["requires_dlc"]}')
    s0 = ctx.snapshot(300)
    tr = _CountryTriggers(s0)
    pot, allow = tr.block(d['potential']), tr.block(d['allow'])
    if pot is False or allow is False:
        # 游戏校验不查 potential / allow——不拦就等于选了界面不给选的议程
        raise ValueError(f'议程 {agenda} 本国不满足条件（{"potential" if pot is False else "allow"}），界面不会给选')
    r = ctx.pipe().request('council_agenda', agenda=str(agenda), dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}
    if out['ok'] and not dry_run:
        import time
        time.sleep(0.6)
        try:
            _, c = ctx.snapshot(0).country(None)
            out['council_agenda_now'] = (c.get('government') or {}).get('council_agenda')
        except Exception:  # noqa: BLE001
            pass
        # Confirmed from the fresh dump, since the agenda is not among the compared save facts (minister 2215.03)
        if out.get('council_agenda_now') == str(agenda):
            try:
                was = (s0.country(None)[1].get('government') or {}).get('council_agenda')
            except Exception:  # noqa: BLE001
                was = None
            out['read_back_confirmed'] = (f'the save already showed council agenda = {agenda} before the order (nothing to change)'
                                          if was == str(agenda) else f'a fresh save shows council agenda = {agenda}')
    return out


# ---------------- 公民性 / 政府改革（2026-12-02，静态分析 + 读内存；见 CLAUDE.md） ----------------
_CIVIC_DEFS: dict = {}


def _civic_defs() -> dict:
    """common/governments/civics（不含起源）：{键: {potential, possible, modifier, dlc_ok, requires_dlc}}"""
    if _CIVIC_DEFS:
        return _CIVIC_DEFS
    from . import config
    from .clausewitz import parse_script
    for f in sorted((config.GAME_DIR / 'common' / 'governments' / 'civics').glob('*.txt')):
        if 'origin' in f.name or 'README' in f.name:
            continue
        try:
            data = parse_script(f.read_bytes())
        except Exception:  # noqa: BLE001
            continue
        for k, v in (data.items() if isinstance(data, dict) else []):
            if not isinstance(v, dict) or not str(k).startswith('civic_'):
                continue
            import re
            req = _dlc_requirements(v.get('potential')) + _dlc_requirements(v.get('possible'))
            # playable 里的 DLC / 物种包（has_toxoids、has_infernals …）也算
            req += [t for t in re.findall(r"'(has_\w+)': 'yes'", str(v.get('playable')))
                    if t.endswith('_dlc') or t[4:] in ('toxoids', 'infernals', 'lithoids', 'plantoids', 'necroids', 'aquatics', 'humanoids', 'ancrel')]
            _CIVIC_DEFS[k] = {'potential': v.get('potential'), 'possible': v.get('possible'), 'modifier': v.get('modifier'),
                              'cost': int(float(v.get('cost') or 1)) if str(v.get('cost') or '1').replace('.', '').isdigit() else 1,
                              'modification': v.get('modification'),
                              'playable': v.get('playable'), 'requires_dlc': sorted(set(req)) or None,
                              'dlc_ok': (not req) or all(actions_diplomacy._dlc_trigger_installed(t) for t in req)}
    return _CIVIC_DEFS


class _GovCond:
    """政府条件块（civics 的 potential / possible）：ethics / authority / civics / origin = { value / NOT / OR / NOR … }。
    True / False / None（看不懂）。"""

    def __init__(self, s, civics_override=None):
        _, c = s.country(None)
        gov = c.get('government') or {}
        self.sets = {'ethics': set(_as_list_any((c.get('ethos') or {}).get('ethics'))),
                     'authority': {gov.get('authority')},
                     'civics': set(civics_override if civics_override is not None else _as_list_any(gov.get('civics'))),
                     'origin': {gov.get('origin')}}
        self.tr = _CountryTriggers(s)

    def _vals(self, cat, blk, mode='AND'):
        """类别内：value = X 表示"有 X"。"""
        have = self.sets[cat]
        items = []
        for k, v in (blk.items() if isinstance(blk, dict) else []):
            for one in (v if isinstance(v, list) else [v]):
                if k == 'value':
                    items.append(str(one) in have)
                elif k in ('AND', 'OR', 'NOR', 'NAND'):
                    items.append(self._vals(cat, one, k))
                elif k == 'NOT':
                    r = self._vals(cat, one, 'AND')
                    items.append(None if r is None else not r)
                elif k in ('text',):
                    continue
                else:
                    items.append(None)
        return _combine(items, mode)

    def block(self, blk, mode='AND'):
        if blk is None:
            return True
        items = []
        for k, v in (blk.items() if isinstance(blk, dict) else []):
            for one in (v if isinstance(v, list) else [v]):
                if k in self.sets:
                    items.append(self._vals(k, one, 'AND'))
                elif k in ('AND', 'OR', 'NOR', 'NAND'):
                    items.append(self.block(one, k))
                elif k == 'NOT':
                    r = self.block(one, 'AND')
                    items.append(None if r is None else not r)
                elif k in ('text', 'custom_tooltip'):
                    continue
                elif k == 'always':
                    items.append(str(one) == 'yes')
                elif k == 'country_type':
                    items.append(self._vals_simple(one, {'default'}))
                elif k in ('species_class', 'species_archetype'):
                    items.append(None)
                else:
                    items.append(self.tr.block({k: one}))
        return _combine(items, mode)

    @staticmethod
    def _vals_simple(blk, have):
        if isinstance(blk, dict) and 'value' in blk:
            return str(blk['value']) in have
        if isinstance(blk, dict) and 'NOT' in blk and isinstance(blk['NOT'], dict) and 'value' in blk['NOT']:
            return str(blk['NOT']['value']) not in have
        return None


def _combine(items, mode):
    def all3(xs):
        if any(x is False for x in xs):
            return False
        return None if any(x is None for x in xs) else True
    def any3(xs):
        if any(x is True for x in xs):
            return True
        return None if any(x is None for x in xs) else False
    if mode == 'AND':
        return all3(items)
    if mode == 'OR':
        return any3(items)
    if mode == 'NOR':
        r = any3(items)
        return None if r is None else not r
    if mode == 'NAND':
        r = all3(items)
        return None if r is None else not r
    return None


def _civic_points(s) -> dict:
    """公民性点数 = defines GOVERNMENT_CIVIC_POINTS_BASE (2) + max(0, country_government_civic_points_add)（civics/00_README.txt）。
    加点来源（2026-12-02 全目录 grep）：科技 tech_galactic_administration、少数公民性 / 起源的 modifier、first contact 的静态修正。"""
    import re
    from . import config
    _, c = s.country(None)
    gov = c.get('government') or {}
    tr = _CountryTriggers(s)
    add, src = 0, []
    if 'tech_galactic_administration' in tr.techs:
        add += 1
        src.append('tech_galactic_administration')
    gd = config.GAME_DIR / 'common'
    texts = {}
    for f in list((gd / 'governments' / 'civics').glob('*.txt')) + list((gd / 'static_modifiers').glob('*.txt')):
        texts[f.name] = f.read_text(encoding='utf-8-sig', errors='replace')
    owned = set(_as_list_any(gov.get('civics'))) | {gov.get('origin')} | tr.modifiers
    for txt in texts.values():
        heads = list(re.finditer(r'^(\w+)\s*=\s*\{', txt, re.M))
        for i, m in enumerate(heads):
            if m.group(1) not in owned:
                continue
            body = txt[m.end():heads[i + 1].start() if i + 1 < len(heads) else len(txt)]
            n = sum(int(x) for x in re.findall(r'country_government_civic_points_add\s*=\s*(-?\d+)', body))
            if n:
                add += n
                src.append(m.group(1))
    total = 2 + max(0, add)
    used = sum(_civic_defs().get(str(x), {}).get('cost', 1) for x in _as_list_any(gov.get('civics')))
    return {'total': total, 'used': used, 'free': total - used, 'sources': src,
            'note': '有条件的加点（科技 swap 等）按无条件算，界面"Civic Picks Left"为准'}


def _civic_ok(s, key, civics_after) -> tuple:
    """(potential, possible) 按改革后的公民性集合算。possible 里的"不能和某公民性同时选"要用改革后的集合（去掉自己）。"""
    d = _civic_defs()[key]
    g = _GovCond(s, [c for c in civics_after if c != key])
    return g.block(d['potential']), g.block(d['possible'])


@action('list_civics', '公民性（只读）：当前公民性、本国条件允许的可加公民性（带修正 modifier），以及游戏对"加这一个"的校验结果（含改革花费原因）',
        params={'max_age_s': '快照最大陈旧秒数，默认 60', 'check_game': '逐个让游戏校验（约 2–5 秒），默认 true'})
def _list_civics(ctx, max_age_s: float = 60, check_game: bool = True) -> dict:
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    _, c = s.country(None)
    gov = c.get('government') or {}
    cur = [str(x) for x in _as_list_any(gov.get('civics'))]
    live = ctx.pipe().request('reform_civics').get('civics')
    if live:
        cur = live.split(',')
    rows = []
    for k, d in _civic_defs().items():
        if k in cur or not d['dlc_ok'] or str(d.get('playable') or '').strip() == "{'always': 'no'}":
            continue
        if d.get('modification') == 'no':
            continue  # 开局后不能加 / 去（游戏文件 modification = no）
        pot, pos = _civic_ok(s, k, cur + [k])
        add = _CountryTriggers(s).block(d['modification'].get('add')) if isinstance(d.get('modification'), dict) else True
        if pot is False or pos is False or add is False:
            continue
        row = {'civic': k, 'name': render({'key': k}) or k, 'modifier': d['modifier']}
        if pot is None or pos is None or add is None:
            row['uncertain'] = '条件里有工具看不懂的部分'
        if check_game:
            r = ctx.pipe().request('reform_civics', civics=','.join(cur + [k]), dry_run=True)
            row['game_ok'] = bool(r.get('game_ok'))
            if not r.get('game_ok'):
                row['why'] = r.get('output')
        rows.append(row)
    return {'current': cur, 'civic_points': _civic_points(s), 'addable': rows,
            'note': '加：run_action add_civic {civic}（换掉一个：再给 replace）。改革花费凝聚力（录制时界面 4760，库存不够游戏会拒，原因 '
                    'GOVERNMENT_CHANGE_CANNOT_AFFORD）。空余名额数在改革界面"Civic Picks Left"，存档里没有——超出名额的组合以游戏校验为准'}


@action('add_civic', '【会改动游戏】政府改革：加一个公民性（或用 replace 换掉一个）——和改革界面选公民性后点 Reform 一样（游戏校验花费和条件，花凝聚力）',
        params={'civic': '要加的公民性键（list_civics 里的）', 'replace': '同时去掉的现有公民性（可选）', 'dry_run': '只校验，默认 false'})
def _add_civic(ctx, civic, replace=None, dry_run: bool = False) -> dict:
    d = _civic_defs().get(str(civic))
    if d is None:
        raise ValueError(f'没有公民性 {civic}')
    if not d['dlc_ok']:
        raise ValueError(f'公民性 {civic} 需要未安装的 DLC：{d["requires_dlc"]}')
    s = ctx.snapshot(120)
    pipe = ctx.pipe()
    live = pipe.request('reform_civics').get('civics') or ''
    cur = [x for x in live.split(',') if x] or [str(x) for x in _as_list_any(((s.country(None)[1]).get('government') or {}).get('civics'))]
    if str(civic) in cur:
        raise ValueError(f'已经有 {civic}')
    if d.get('modification') == 'no':
        raise ValueError(f'公民性 {civic} 开局后不能加（游戏文件 modification = no）')
    if replace is not None and _civic_defs().get(str(replace), {}).get('modification') == 'no':
        raise ValueError(f'公民性 {replace} 开局后不能去掉（modification = no）')
    if replace is not None and str(replace) not in cur:
        raise ValueError(f'现有公民性里没有 {replace}：{cur}')
    after = [x for x in cur if x != str(replace)] + [str(civic)]
    pot, pos = _civic_ok(s, str(civic), after)
    add_ok = _CountryTriggers(s).block(d['modification'].get('add')) if isinstance(d.get('modification'), dict) else True
    if pot is None or add_ok is None:
        raise ValueError(f'公民性 {civic} 的条件工具判断不了（物种类型等），先在改革界面看它在不在可选列表里')
    if add_ok is False:
        raise ValueError(f'公民性 {civic} 现在不能加（modification.add 条件不满足）')
    if pot is False or pos is False:
        # 游戏校验查 possible，但不查 potential（同议程 / 法令的坑）——这里拦
        raise ValueError(f'公民性 {civic} 本国不满足条件（{"potential" if pot is False else "possible"}），界面不会给选')
    pts = _civic_points(s)
    need = sum(_civic_defs().get(x, {}).get('cost', 1) for x in after)
    if need > pts['total']:
        # 【坑】游戏的改革校验不查公民性点数（2331.01 实测：一次加两个也说可以）——这里拦
        raise ValueError(f'公民性点数不够：改革后要 {need}，本国共 {pts["total"]}（{pts["sources"]}）。用 replace 换掉一个')
    r = pipe.request('reform_civics', civics=','.join(after), dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run), 'civics_after': after}
    if out['ok'] and not dry_run:
        import time
        time.sleep(0.6)
        out['civics_now'] = pipe.request('reform_civics').get('civics')
    return out
