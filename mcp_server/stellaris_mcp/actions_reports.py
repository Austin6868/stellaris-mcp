"""Read-only reports: watchlist, growth report, influence plan, idle report, victory score, research advice.

Split out of actions_registry.py (2026-12-02); see actions_registry.py for how the parts are loaded."""
from __future__ import annotations

from . import actions_economy, actions_fleets, actions_government, actions_leaders, actions_planets, building_defs
from .actions_core import _as_list_any, _f_float, _f_int, _system_owners, action


# ---------------- 盯办清单（watchlist；见 watchlist.py 文档） ----------------

@action('watchlist_add', '盯办清单加一条：要持续盯的事（每轮提醒，不盯了用 watchlist_rm 删）。check 可选（check 字段 = 类型）：'
        '{check: runway, resource, min_months} / {check: stockpile, resource, below?, above?} / '
        '{check: fleet, fleet_id, power_below?, expect_system?} / {check: pact, country_id, pact: defensive_pact|research_agreement|commercial_pact|embassy…} / '
        '{check: situation, situation_id|type, progress_above?, alert_when_gone?} / {check: war, war_id, side: ours|theirs, exhaustion_above} / '
        '{check: queued, build_kind: building|district|ship, planet_id?|starbase_id?, type?} / {check: peace, country_id, acceptance_above} / '
        '{check: dangerous_research, area?: physics|society|engineering, queued?: true}'
        '（求和 AI 接受度，读实时游戏）；不给 check = 每轮都列出的纯提醒。只记在本地文件 watchlist.json，不改游戏',
        params={'note': '这一条要盯什么（中文可）', 'check': '检查条件（dict，kind 见说明），可省略; free text = plain reminder, not evaluated', 'until': '到这个游戏日期提醒（"2295.01.01"），可省略'})
def _watchlist_add(ctx, note: str, check: dict | str | None = None, until: str | None = None) -> dict:
    from . import watchlist
    s = ctx.snapshot(None)
    item = watchlist.add(note, check, until, s.date)
    return {'added': item, 'now': watchlist.evaluate(s, item)}


@action('watchlist_edit', 'Change a watchlist entry in place (id and start date stay); only the fields you give change. '
        '只记在本地文件 watchlist.json，不改游戏',
        params={'id': 'entry id', 'note': 'new text', 'check': 'new check (same forms as watchlist_add); "none" = plain reminder',
                'until': 'new game date ("2295.01.01"); "none" = no date'})
def _watchlist_edit(ctx, id, note: str | None = None, check: dict | str | None = None, until: str | None = None) -> dict:  # noqa: A002
    from . import watchlist
    s = ctx.snapshot(None)
    item = watchlist.edit(int(id), note, check, until)
    return {'edited': item, 'now': watchlist.evaluate(s, item)}


@action('watchlist_rm', '盯办清单删一条（不盯了）。只记在本地文件 watchlist.json，不改游戏', params={'id': '条目 id'})
def _watchlist_rm(ctx, id) -> dict:  # noqa: A002
    from . import watchlist
    return {'removed': watchlist.remove(int(id)), 'remaining': len(watchlist.load())}


@action('watchlist_check', '盯办清单全部检查一遍（只读）：触发的在前、纯提醒、正常的。默认用现有快照（不导出）',
        params={'max_age_s': '快照最大陈旧秒数；省略 = 用现有快照'})
def _watchlist_check(ctx, max_age_s=None) -> dict:
    from . import watchlist
    s = ctx.snapshot(max_age_s)
    res = watchlist.check_all(s)
    return {**res, 'text': watchlist.render(res, max_quiet=50)}


# ---------------- 发展体检（growth_report；第 4 局复盘：好几年没发现的问题集中查一遍） ----------------
_ZONE_MAX_BUILDINGS: dict = {}
_DEFAULT_ZONE_BUILDINGS = 3  # common/defines/00_defines.txt DEFAULT_MAX_PLANET_BUILDINGS_PER_ZONE（4.x）


def _zone_max_buildings() -> dict:
    if _ZONE_MAX_BUILDINGS:
        return _ZONE_MAX_BUILDINGS
    import re
    from . import config
    for f in sorted((config.GAME_DIR / 'common' / 'zones').glob('*.txt')):
        txt = f.read_text(encoding='utf-8-sig', errors='replace')
        heads = list(re.finditer(r'^(zone_[A-Za-z0-9_]+)\s*=\s*\{', txt, re.M))
        for i, m in enumerate(heads):
            body = txt[m.end():heads[i + 1].start() if i + 1 < len(heads) else len(txt)]
            mb = re.search(r'^\s*max_buildings\s*=\s*(\d+)', body, re.M)
            _ZONE_MAX_BUILDINGS[m.group(1)] = int(mb.group(1)) if mb else None
    return _ZONE_MAX_BUILDINGS


_ZONE_SLOT_TECHS: dict = {}
_ZONE_SLOT_CAPITAL: set = set()  # slot types whose unlock asks for has_upgraded_capital (filled with the techs)


def _zone_slot_techs() -> dict:
    """common/zone_slots：{槽类型: [unlock 里要求的科技]}（TECH = x / has_technology = x）。"""
    if _ZONE_SLOT_TECHS:
        return _ZONE_SLOT_TECHS
    import re
    from . import config
    for f in sorted((config.GAME_DIR / 'common' / 'zone_slots').glob('*.txt')):
        txt = f.read_text(encoding='utf-8-sig', errors='replace')
        heads = list(re.finditer(r'^(slot_\w+)\s*=\s*\{', txt, re.M))
        for i, m in enumerate(heads):
            body = txt[m.end():heads[i + 1].start() if i + 1 < len(heads) else len(txt)]
            um = re.search(r'unlock\s*=\s*\{(.*)', body, re.S)
            _ZONE_SLOT_TECHS[m.group(1)] = re.findall(r'(?:TECH|has_technology)\s*=\s*(tech_\w+)', um.group(1)) if um else []
            if um and re.search(r'has_upgraded_capital\s*=\s*yes', um.group(1)):
                _ZONE_SLOT_CAPITAL.add(m.group(1))
    return _ZONE_SLOT_TECHS


def _zone_slot_lock(slot_type, techs, building_types, defs) -> str | None:
    """Why an empty slot cannot take a zone yet: the missing tech, 'capital_upgrade' (has_upgraded_capital = the colony's capital
    building has capital_tier >= 2; a fresh colony's shelter is tier 1), or None. An unknown capital is not called locked."""
    need = [t for t in _zone_slot_techs().get(str(slot_type), []) if t not in techs]
    if need:
        return need[0]
    if str(slot_type) in _ZONE_SLOT_CAPITAL:
        tiers = [_f_int((defs.get(t) or ({},))[0].get('capital_tier')) for t in building_types]
        tiers = [t for t in tiers if t is not None]
        if tiers and max(tiers) < 2:
            return 'capital_upgrade'
    return None


def _colony_building_types(s, col) -> list:
    B = s._section('buildings') or {}
    return [str((B.get(str(b)) or {}).get('type')) for b in _as_list_any(col.get('buildings_cache'))]


@action('growth_report','发展体检（只读）：每颗殖民地人口、上月增长按原因拆（增长 / 移民出入 / 晋升…）、住房 / 宜居、稳定度、平民（无业）人口、'
        '空的区域槽、区域里还有空位的建筑槽；全国：科研 / 月、殖民地数、库存超过 12 个月收入的资源、法令数、传统 / 飞升天赋（完成的传统树多于天赋 = 可能有空天赋槽）',
        params={'max_age_s': '快照最大陈旧秒数，默认 60'})
def _growth_report(ctx, max_age_s: float = 60) -> dict:
    from collections import Counter
    from .gamestate import _f
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    _, c = s.country(me)
    P = s._section('planets')['planet']
    C = s._section('colony') or {}
    G = s._section('pop_groups') or {}
    ZS = s._section('zone_slots') or {}
    Z = s._section('zones') or {}
    D = s._section('districts') or {}
    zmax = _zone_max_buildings()
    bdefs = building_defs._load(ctx.config.GAME_DIR)['defs']
    techs = actions_government._CountryTriggers(s).techs
    planets, issues = [], []
    for pid, p in P.items():
        if not isinstance(p, dict) or str(p.get('owner')) != me or p.get('colony') is None:
            continue
        col = C.get(str(p['colony'])) or {}
        growth, civ = Counter(), 0.0
        for gid in _as_list_any(col.get('pop_groups')):
            g = G.get(str(gid)) or {}
            if (g.get('key') or {}).get('category') == 'civilian':
                civ += _f(g.get('size'), 0)
            det = g.get('last_month_growth_details') or {}
            ks, vs = _as_list_any(det.get('key')), _as_list_any(det.get('value'))
            for k, v in zip(ks, vs):
                growth[str(k).replace('GROWTH_CAT_', '').lower()] += _f(v, 0)
        empty_zone_slots, free_building_slots = 0, 0
        locked, locked_by_capital, btypes = Counter(), 0, _colony_building_types(s, col)
        for did in _as_list_any(col.get('districts')):
            for slot in _as_list_any((D.get(str(did)) or {}).get('zone_slots')):
                zid = (ZS.get(str(slot)) or {}).get('zone')
                if zid is None:
                    # 【2026-12-02 大臣报误报】资源区划的槽（slot_energy / minerals / food）要科技解锁（zone_slots 文件 unlock 里的 TECH），
                    # 没科技时界面 can_build 为空——单列"缺科技"，不算待办
                    lock = _zone_slot_lock((ZS.get(str(slot)) or {}).get('zone_slot'), techs, btypes, bdefs)
                    if lock == 'capital_upgrade':
                        locked_by_capital += 1
                    elif lock:
                        locked[lock] += 1
                    else:
                        empty_zone_slots += 1
                    continue
                z = Z.get(str(zid)) or {}
                mx = zmax.get(str(z.get('type')))
                if mx is None and str(z.get('type')) in zmax:
                    mx = _DEFAULT_ZONE_BUILDINGS  # 区域文件没写 max_buildings = defines 默认（地球上 Civilian Industry 等各 3 格）
                if mx:
                    free_building_slots += max(0, mx - len(_as_list_any(z.get('buildings'))))
        row = {'planet_id': int(pid), 'name': render(p.get('name')), 'pops': _f(col.get('num_pops'), 0),
               'growth_last_month': {k: round(v, 1) for k, v in growth.items() if abs(v) >= 0.05},
               'net_growth': round(sum(growth.values()), 1), 'free_housing': _f(col.get('free_housing')),
               'free_amenities': _f(col.get('free_amenities')), 'stability': _f(col.get('stability')), 'civilians': civ,
               'empty_zone_slots': empty_zone_slots, 'zone_slots_locked_by_tech': dict(locked) or None,
               'zone_slots_locked_by_capital_upgrade': locked_by_capital or None,
               'free_building_slots_approx': free_building_slots}
        planets.append(row)
        if growth.get('emigration', 0) < 0 and row['net_growth'] <= 0:
            issues.append(f'{row["name"]}：外迁 {growth["emigration"]:.1f} 吃掉增长，净 {row["net_growth"]:+.1f}')
        if empty_zone_slots:
            issues.append(f'{row["name"]}：{empty_zone_slots} 个区域槽没建区域（build_zone）')
        if free_building_slots:
            issues.append(f'{row["name"]}：约 {free_building_slots} 个建筑空位（list_build_options）')
        if row['free_housing'] is not None and row['free_housing'] < 0:
            issues.append(f'{row["name"]}：住房不足 {row["free_housing"]:.0f}')
    e = s.empire_summary(me)
    stock, bal = e.get('stockpile') or {}, e.get('monthly_balance') or {}
    hoard = []
    for r, v in stock.items():
        inc = _f(bal.get(r), 0)
        if inc > 0 and _f(v, 0) > 12 * inc and r not in ('influence', 'unity'):
            hoard.append({'resource': r, 'stock': round(_f(v, 0)), 'months_of_income': round(_f(v, 0) / inc, 1)})
    research = sum(_f(bal.get(k), 0) for k in ('physics_research', 'society_research', 'engineering_research'))
    trads = _as_list_any(c.get('traditions'))
    finished = [t for t in trads if str(t).endswith('_finish')]
    perks = _as_list_any(c.get('ascension_perks'))
    empire = {'research_per_month': round(research, 1), 'colonies': len(planets), 'total_pops': sum(p['pops'] for p in planets),
              'stockpile_over_12_months_income': hoard, 'edicts_active': len(_as_list_any(c.get('edicts'))),
              'unity': stock.get('unity'), 'traditions': len(trads), 'finished_tradition_trees': len(finished),
              'ascension_perks': len(perks)}
    if len(finished) > len(perks):
        issues.append(f'完成了 {len(finished)} 棵传统树、只有 {len(perks)} 个飞升天赋——可能有空的天赋槽（list_ascension_perks）')
    for h in hoard:
        issues.append(f'{h["resource"]} 囤了 {h["stock"]}（{h["months_of_income"]} 个月收入）——花掉 / 卖掉')
    planets.sort(key=lambda r: -r['pops'])
    return {'snapshot_date': s.date, 'issues': issues, 'empire': empire, 'planets': planets,
            'note': '人口是游戏内部数值；建筑空位按区域定义 max_buildings 估（不含星球类型上限 / 修正）；法令容量不在存档里，只给已启用数'}



@action('close_start_screen', '【会改动游戏】关掉开局介绍窗口（"<Origin> … BEGIN!"）：往游戏窗口投递一次 RETURN（BEGIN 按钮的快捷键），不抢焦点。'
        '只在确知最上层是这个窗口时用（刚开局）——很多窗口的 RETURN 是"接受"。new_game 已自动做',
        params={})
def _close_start_screen(ctx) -> dict:
    from . import keyboard
    hwnd = keyboard.find_game_window()
    if not hwnd:
        return {'ok': False, 'error': '找不到游戏窗口'}
    keyboard.post_key(hwnd, 0x0D, 0x1C)
    return {'ok': True, 'output': 'posted RETURN to the game window', 'note': '看不到窗口状态（界面窗口不在存档里），请皇帝看一眼是否关掉'}


# ---------------- 修正来源查找 / 影响力规划（2026-12-02，大臣：影响力每月 +4.5，修前哨太慢） ----------------
_MOD_INDEX: dict = {}


def _modifier_index() -> dict:
    """扫 common/ 下全部 .txt：{修正名: [(类别目录, 顶层定义键, 值)]}。值保留原文（@变量不展开）。"""
    if _MOD_INDEX:
        return _MOD_INDEX
    import pickle
    import re
    import tempfile
    from pathlib import Path
    from . import config
    root = config.GAME_DIR / 'common'
    # Disk cache keyed by the game exe's mtime (game files change only with a game update). Speed: ~2.2 s per process /
    # hot reload otherwise (the watchlist hook refresh is a new process every time).
    try:
        stamp = (config.GAME_DIR / 'stellaris.exe').stat().st_mtime_ns
    except OSError:
        stamp = None
    cache = Path(tempfile.gettempdir()) / f'stellaris_mcp_modindex_{stamp}.pkl'
    if stamp is not None:
        try:
            _MOD_INDEX.update(pickle.loads(cache.read_bytes()))
            return _MOD_INDEX
        except (OSError, pickle.UnpicklingError, EOFError, ValueError):
            pass
    head = re.compile(r'^([A-Za-z0-9_@.\-]+)\s*=\s*\{', re.M)
    line = re.compile(r'^\s*([a-z][a-z0-9_]*)\s*=\s*(-?[\d.]+|@[\w]+)\s*(?:#.*)?$', re.M)
    for f in root.rglob('*.txt'):
        try:
            txt = f.read_text(encoding='utf-8-sig', errors='replace')
        except OSError:
            continue
        cat = f.relative_to(root).parts[0]
        heads = list(head.finditer(txt))
        for i, m in enumerate(heads):
            body = txt[m.end():heads[i + 1].start() if i + 1 < len(heads) else len(txt)]
            for lm in line.finditer(body):
                _MOD_INDEX.setdefault(lm.group(1), []).append((cat, m.group(1), lm.group(2)))
    if stamp is not None:
        try:
            tmp = cache.with_suffix('.tmp')
            tmp.write_bytes(pickle.dumps(_MOD_INDEX, protocol=pickle.HIGHEST_PROTOCOL))
            tmp.replace(cache)  # atomic: a concurrent reader never sees half a file
        except OSError:
            pass
    return _MOD_INDEX


@action('find_modifier_sources', '修正来源查找（只读，扫游戏文件）：哪些政策 / 公民性 / 传统 / 法令 / 科技 / 建筑 / 岗位 / 天赋 / 议程…带某个修正。'
        'pattern 是修正名的正则（如 influence_produces、starbase_influence_cost、research_speed）',
        params={'pattern': '修正名正则', 'category': '只看某个 common 子目录（policies / governments / traditions / edicts / technology / buildings / '
                'pop_jobs / ascension_perks / council_agendas …），可选', 'limit': '最多返回几条，默认 80'})
def _find_modifier_sources(ctx, pattern, category=None, limit: int = 80) -> dict:
    import re
    rx = re.compile(str(pattern))
    rows = []
    for mod, hits in _modifier_index().items():
        if not rx.search(mod):
            continue
        for cat, key, val in hits:
            if category and cat != category:
                continue
            rows.append({'modifier': mod, 'value': val, 'category': cat, 'source': key})
    rows.sort(key=lambda r: (r['category'], r['modifier'], r['source']))
    by_cat = {}
    for r in rows:
        by_cat[r['category']] = by_cat.get(r['category'], 0) + 1
    return {'matches': rows[:int(limit)], 'total': len(rows), 'by_category': by_cat,
            'note': '只列定义里出现的位置；条件（potential / 触发器）和 DLC 门槛另查（list_policies / list_civics / get_traditions / list_edicts …）'}


@action('influence_plan', '影响力规划（只读）：当前影响力收入 / 支出构成（存档 budget）、修前哨 / 宣称要花多少，'
        '以及能加影响力或降前哨花费的来源：现在就能改的政策选项、可加的公民性、可采纳的传统、可启用的法令，其余按游戏文件列出',
        params={'max_age_s': '快照最大陈旧秒数，默认 120'})
def _influence_plan(ctx, max_age_s: float = 120) -> dict:
    import re
    s = ctx.snapshot(max_age_s)
    _, c = s.country(None)
    cm = (c.get('budget') or {}).get('current_month') or {}
    inc = {k: round(float(v['influence']), 2) for k, v in (cm.get('income') or {}).items() if isinstance(v, dict) and 'influence' in v}
    exp = {k: round(float(v['influence']), 2) for k, v in (cm.get('expenses') or {}).items() if isinstance(v, dict) and 'influence' in v}
    stock = (s.empire_summary(s.player_country_id()).get('stockpile') or {}).get('influence')
    want = re.compile(r'(country_\w*influence_produces_(add|mult)|country_starbase_influence_cost(_distance)?_mult|country_claim_influence_cost_mult)')
    idx = _modifier_index()
    sources = {}
    for mod, hits in idx.items():
        if want.fullmatch(mod) or want.match(mod):
            for cat, key, val in hits:
                sources.setdefault(key, []).append({'modifier': mod, 'value': val, 'category': cat})
    out = {'stockpile': stock, 'income': inc, 'income_total': round(sum(inc.values()), 2), 'expenses': exp}
    # 现在能用的：政策选项 / 公民性 / 传统 / 法令 —— 用各自已有的只读工具判断可用，再和来源表求交
    avail = []
    try:
        pol = actions_government._list_policies(ctx)
        for p in pol.get('policies') or []:
            for o in p.get('can_change_to') or p.get('options') or []:
                key = o.get('option') if isinstance(o, dict) else o
                if key in sources:
                    avail.append({'kind': 'policy', 'policy': p.get('policy'), 'option': key, 'modifiers': sources[key]})
    except Exception as e:  # noqa: BLE001
        avail.append({'kind': 'policy', 'error': str(e)})
    try:
        cv = actions_government._list_civics(ctx, max_age_s, check_game=False)
        for r in cv.get('addable') or []:
            if r['civic'] in sources:
                avail.append({'kind': 'civic', 'civic': r['civic'], 'modifiers': sources[r['civic']], 'civic_points': cv.get('civic_points')})
    except Exception as e:  # noqa: BLE001
        avail.append({'kind': 'civic', 'error': str(e)})
    try:
        tr = actions_government._get_traditions(ctx)
        for t in tr.get('available_now') or []:
            key = t.get('key') or t.get('tradition') if isinstance(t, dict) else t
            if key in sources:
                avail.append({'kind': 'tradition', 'tradition': key, 'modifiers': sources[key]})
        have = []
        for tree in tr.get('adopted_trees') or []:
            for t in tree.get('adopted') or []:
                if t.get('key') in sources:
                    have.append({'kind': 'tradition', 'key': t['key'], 'modifiers': sources[t['key']]})
            for t in tree.get('remaining') or []:
                if t.get('key') in sources:
                    avail.append({'kind': 'tradition_later', 'tradition': t['key'], 'can_adopt_now': t.get('can_adopt'), 'modifiers': sources[t['key']]})
        _, c2 = s.country(None)
        for perk in _as_list_any(c2.get('ascension_perks')):
            if perk in sources:
                have.append({'kind': 'ascension_perk', 'key': perk, 'modifiers': sources[perk]})
        out['already_have'] = have
    except Exception as e:  # noqa: BLE001
        avail.append({'kind': 'tradition', 'error': str(e)})
    try:
        ed = actions_government._list_edicts(ctx)
        for e in ed.get('can_activate_now') or []:
            key = e.get('edict') if isinstance(e, dict) else e
            if key in sources:
                avail.append({'kind': 'edict', 'edict': key, 'modifiers': sources[key]})
    except Exception as e:  # noqa: BLE001
        avail.append({'kind': 'edict', 'error': str(e)})
    out['usable_now'] = avail
    cats = {}
    for key, ms in sources.items():
        for m in ms:
            cats.setdefault(m['category'], set()).add(key)
    out['other_sources_by_category'] = {k: sorted(v)[:25] for k, v in sorted(cats.items())}
    out['levers'] = [
        '飞升天赋 ap_interstellar_dominion：前哨影响力花费 −20%（要一个空天赋槽 = 采完一棵传统树）',
        '传统 tr_expansion_reach_for_the_stars：前哨花费 −10%（扩张树第一项）',
        '科技 tech_autonomous_agents：影响力 +1/月',
        '实力投射：基础 +2/月 × (1 − 海军覆盖缺口)，缺口 = 1 − 海军规模 / 帝国规模；舰队跟上扩张就拿满',
        '议员 / 元首特质：trait_ruler_deep_connections（议员 +0.5～1）等；领袖池里有这类特质的优先招进议会',
        '前哨花费随距离涨（country_starbase_influence_cost_distance_mult）：先修离首都近的']
    out['note'] = ('4.x 影响力主要来自国家级修正（基础 3、实力投射、元首 / 议员、理念、公民性、信条），没有政客岗位。'
                   '降前哨花费（country_starbase_influence_cost_mult）和加收入一样有用。usable_now 只列现在就能改 / 采 / 开的；'
                   '其他来源（科技、天赋、议程…）看 other_sources_by_category，用 find_modifier_sources 查数值')
    return out


@action('reinforce_fleets', '【会改动游戏】舰队补员——和舰队管理器"Reinforce All"一样：模板里缺的船在母港恒星基地排单（扣合金）。'
        '加船到模板（add_to_fleet_template）后游戏**不会**自动补，要调这个（2211 大臣实测）',
        params={'fleet_id': '只补这一支舰队（或给 template_id）；都不给 = 全部缺船的模板', 'template_id': '模板 ID', 'dry_run': '只校验，默认 false'})
def _reinforce_fleets(ctx, fleet_id=None, template_id=None, dry_run: bool = False) -> dict:
    s = ctx.snapshot(60)
    temps = actions_fleets._our_templates(s)
    if template_id is not None:
        if str(int(template_id)) not in temps:
            raise ValueError(f'模板 {template_id} 不是我方的')
        ids = [str(int(template_id))]
    elif fleet_id is not None:
        ids = [tid for tid, t in temps.items() if str(t.get('fleet')) == str(int(fleet_id))]
        if not ids:
            raise ValueError(f'舰队 {fleet_id} 没有我方模板')
    else:
        ids = list(temps)
    pipe = ctx.pipe()
    res = {tid: pipe.request('reinforce_template', template_id=int(tid), dry_run=bool(dry_run)) for tid in ids}
    return {'ok': any(r.get('game_ok') for r in res.values()), 'dry_run': bool(dry_run),
            'results': {tid: r.get('output') for tid, r in res.items()},
            'note': '被拒的多半是不缺船（模板和实有一致）或超了指挥上限 / 付不起'}


# ---------------- 闲置巡检（2026-12-02：建造船 Amazon 在 Ijax 闲了一阵没人发现） ----------------
@action('idle_report', '闲置巡检（只读，一次看全）：没指令的民用船（建造 / 科学 / 殖民）、没科学家的科学船、某领域没在研究也没开自动研究、'
        '付维护费却没岗位的领袖、空议会席位、已完成待启动 / 没设的议会议程、建造队列空着的殖民地、能采的传统 / 能选的天赋、待处理弹窗。每轮推进前后跑一次',
        params={'max_age_s': '快照最大陈旧秒数，默认 60'})
def _idle_report(ctx, max_age_s: float = 60) -> dict:
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    todo, errors = [], []
    build_queues = []  # colonies with a queue: length and time to finish (a 3-year serial queue went unnoticed, 2207)
    # 1) 民用船
    try:
        fo = actions_fleets._fleet_orders(ctx)
        civ = {'shipclass_science_ship': '科学船', 'shipclass_constructor': '建造船', 'shipclass_colonizer': '殖民船'}
        for f in fo.get('fleets') or []:
            kind = civ.get(f.get('class'))
            if not kind:
                continue
            if f.get('mia'):
                continue  # missing in action: takes no orders until back; its path.date is stale, its warning is the MIA text
            if f.get('order') is None:
                todo.append({'what': 'idle_ship', 'fleet_id': f['fleet_id'], 'name': f.get('name'), 'kind': kind,
                             'hint': {'建造船': 'rank_outpost_targets / list_station_targets，或 automate_fleet mining_stations,research_stations',
                                      '科学船': 'automate_science_ship / survey_system',
                                      '殖民船': 'colonize'}[kind]})
            if f.get('warning') and kind == '科学船':
                todo.append({'what': 'science_ship_no_scientist', 'fleet_id': f['fleet_id'], 'name': f.get('name'), 'hint': f['warning']})
            # 自动化挂着但什么都不做（大臣 2218 报：建造船 Ganges 2215.03 开自动化后 3 年半没修一个站，sub_order 一直空、move_idle）
            if f.get('order') == 'automate_fleet_order' and not f.get('sub_order'):
                raw = (s._section('fleet') or {}).get(str(f['fleet_id'])) or {}
                mm = raw.get('movement_manager') or {}
                last = str(((mm.get('path') or {}).get('date')) or '')
                idle_months = None
                try:
                    y1, m1 = (int(x) for x in last.split('.')[:2])
                    y2, m2 = (int(x) for x in str(s.date).split('.')[:2])
                    idle_months = (y2 - y1) * 12 + (m2 - m1)
                except ValueError:
                    pass
                if mm.get('state') == 'move_idle' and (idle_months is None or idle_months >= 6):
                    todo.append({'what': 'automation_stalled', 'fleet_id': f['fleet_id'], 'name': f.get('name'), 'kind': kind,
                                 'last_move_arrival': last or None, 'idle_months': idle_months,
                                 'hint': '自动化开着但没活干（可能资源不够它就不修 / 目标都不合它的规则）。手动下令（build_station / outpost / survey_system）'})
    except Exception as e:  # noqa: BLE001
        errors.append(f'fleets: {e}')
    # 2) 研究
    try:
        r = s.research()
        for a in ('physics', 'society', 'engineering'):
            if not (r.get('current') or {}).get(a) and not (r.get('auto_research') or {}).get(a):
                todo.append({'what': 'research_idle', 'area': a, 'options': [o['key'] for o in (r.get('options') or {}).get(a) or []],
                             'hint': 'set_research 或 set_auto_research'})
    except Exception as e:  # noqa: BLE001
        errors.append(f'research: {e}')
    # 3) 领袖 / 议会
    try:
        ll = actions_leaders._list_leaders(ctx)
        from . import actions_advisor
        envoy_work = actions_advisor.envoy_has_work(s)
        for l in ll.get('our_leaders') or []:
            if l.get('idle') and not l.get('is_ruler') and l.get('class') != 'envoy':
                todo.append({'what': 'leader_idle_paying_upkeep', 'leader_id': l['leader_id'], 'name': l.get('name'), 'class': l.get('class'),
                             'unity_upkeep_base': l.get('unity_upkeep_base'), 'hint': 'assign_leader / assign_council，用不上就 dismiss_leader'})
            elif l.get('idle') and l.get('class') == 'envoy' and envoy_work:
                todo.append({'what': 'envoy_idle', 'leader_id': l['leader_id'], 'name': l.get('name'),
                             'hint': 'assign_envoy improve / spy_network / first_contact（使节不付维护费）'})
    except Exception as e:  # noqa: BLE001
        errors.append(f'leaders: {e}')
    try:
        for p in (actions_leaders._list_council(ctx).get('positions') or []):
            if p.get('vacant'):
                todo.append({'what': 'council_vacant', 'position_id': p.get('position_id'), 'type': p.get('type'), 'classes': p.get('classes'),
                             'cost': p.get('empty_cost'), 'hint': 'assign_council'})
    except Exception as e:  # noqa: BLE001
        errors.append(f'council: {e}')
    # council agenda: launching is manual and a full agenda stops progressing (minister 2254.01: seen only by chance in peacetime)
    try:
        from .localisation import render
        key = (s.country(None)[1].get('government') or {}).get('council_agenda')
        live = actions_government.agenda_live(ctx)
        if not key:
            todo.append({'what': 'agenda_not_set', 'name': 'no council agenda is running', 'hint': 'list_agendas -> set_agenda'})
        elif live is None:
            errors.append('agenda: the live progress could not be read, so a finished agenda would not show here (list_agendas)')
        elif live['ready'] == 1:
            todo.append({'what': 'agenda_ready', 'agenda': key, 'name': render({'key': f'council_agenda_{key}_name'}) or key,
                         'progress': live.get('progress'), 'cost': live.get('cost'),
                         'hint': 'finished and no longer progressing: launch_agenda (free), then list_agendas -> set_agenda'})
    except Exception as e:  # noqa: BLE001
        errors.append(f'agenda: {e}')
    # anomalies in our systems nobody looks into (minister 2254.04: about eight station sites were blocked by them unnoticed)
    try:
        from . import actions_anomalies
        w = actions_anomalies.anomalies_waiting(s)
        if w:
            todo.append({'what': 'anomalies_waiting', 'count': w['count'], 'blocking_stations': w['blocking_stations'],
                         'name': f"{w['count']} in our systems, {w['blocking_stations']} on station sites, no science ship takes them",
                         'planets': [f"{r['planet']} ({r['planet_id']}) level {r['level']}, {r['base_days']} base days" for r in w['planets'][:8]],
                         'hint': 'list_anomalies -> research_anomaly {fleet_id, planet_id, append}, or automate_fleet with the option anomalies'})
    except Exception as e:  # noqa: BLE001
        errors.append(f'anomalies: {e}')
    # dig sites in our systems nobody works on (minister 2258: one lay in our space and no tool named it)
    try:
        from . import actions_digs
        if w := actions_digs.digs_waiting(s):
            todo.append({'what': 'dig_sites_waiting', 'count': len(w), 'name': f'{len(w)} in our systems, no science ship digs',
                         'sites': [f"{r['name']} (site {r['site_id']}) at {r['planet']}, stage {r['stage']}/{r['stages']}, "
                                   f"difficulty {r['difficulty']}" for r in w[:8]],
                         'hint': 'list_dig_sites -> excavate_site {fleet_id, site_id, append}; it binds the ship for years'})
    except Exception as e:  # noqa: BLE001
        errors.append(f'dig sites: {e}')
    # 4) 殖民地建造队列
    try:
        busy = set()
        items = ((s._section('construction') or {}).get('item_mgr') or {}).get('items') or {}
        for it in (items.values() if isinstance(items, dict) else []):
            if isinstance(it, dict):
                busy.add(str(it.get('queue')))
        from .localisation import render
        cols = s._section('colony') or {}
        for pid, p, _cid, _col in actions_economy._plan_colonies(s):  # our colonies only (not a walk over every planet)
            if isinstance(p, dict) and str(p.get('owner')) == me and p.get('colony') is not None and p.get('build_queue') is not None:
                # 殖民中（colony 带 colonizing_species）不能建造，界面报 "Planet is under colonization"——不算空闲（大臣 2213 报）
                if 'colonizing_species' in (cols.get(str(p.get('colony'))) or {}):
                    continue
                if str(p.get('build_queue')) not in busy:
                    todo.append({'what': 'colony_build_queue_empty', 'planet_id': int(pid), 'name': render(p.get('name')),
                                 'hint': 'list_build_options / growth_report 看空位'})
                else:
                    rows = s.build_queue_rows(p, pid)
                    if rows:
                        build_queues.append({'planet_id': int(pid), 'name': render(p.get('name')), 'items': len(rows),
                                             'done_in_days_est': max(r['done_in_days_est'] for r in rows),
                                             'next': [f"{r['name'] or r['key']} {r['done_in_days_est']}d" for r in rows[:3]]})
    except Exception as e:  # noqa: BLE001
        errors.append(f'build queues: {e}')
    # 5) 传统 / 天赋
    try:
        tr = actions_government._get_traditions(ctx, max_age_s=max_age_s)
        can = [x.get('key') if isinstance(x, dict) else x for x in tr.get('available_now') or []]
        for t in tr.get('adopted_trees') or []:
            can += [x['key'] for x in t.get('remaining') or [] if x.get('can_adopt')]
        if can:
            todo.append({'what': 'tradition_adoptable', 'traditions': can, 'unity': tr.get('unity'), 'cost': tr.get('next_tradition_cost'),
                         'hint': 'adopt_tradition'})
    except Exception as e:  # noqa: BLE001
        errors.append(f'traditions: {e}')
    try:
        pk = actions_government._list_ascension_perks(ctx)
        if pk.get('can_pick_now'):
            todo.append({'what': 'perk_pickable', 'perks': [x.get('perk') if isinstance(x, dict) else x for x in pk['can_pick_now']][:12],
                         'hint': 'pick_ascension_perk'})
    except Exception as e:  # noqa: BLE001
        errors.append(f'perks: {e}')
    # 5b) construction orders: dropped without being built, or queued with a cost the stock cannot pay (campaign 9, 2205:
    # a queued outpost vanished with influence 74 against 75 and the peacetime tick had no line for it)
    try:
        from . import actions_alerts
        for d in actions_alerts.dropped_civilian_orders(s):
            todo.append({'what': 'construction_order_dropped', 'fleet_id': d['fleet_id'], 'name': d['fleet'], 'kind': d['kind'],
                         'system': d['system'], 'planet_id': d['planet_id'], 'noticed': d.get('noticed'),
                         **({'taken_by': d['taken_by']} if d.get('taken_by') else {}),
                         'hint': actions_alerts.dropped_order_text(d)})
        for w in actions_alerts.queued_build_shortfalls(s):
            todo.append({'what': 'queued_builds_exceed_stock', 'resource': w['resource'], 'cost': w['cost'], 'stock': w['stock'],
                         'net_per_month': w['net'], 'cost_is_estimate': w['estimated'], 'hint': w['text']})
        for d in actions_alerts.stale_build_orders(s):
            todo.append({'what': 'queued_build_cannot_be_built', 'fleet_id': d['fleet_id'], 'name': d['fleet'],
                         'planet_id': d['planet_id'], 'planet': d['planet'], 'reason': d['reason'], 'hint': d['text']})
    except Exception as e:  # noqa: BLE001
        errors.append(f'construction orders: {e}')
    # 6) 弹窗
    try:
        pops = ctx.pipe().request('list_popups')
        n = len(pops.get('popups') or []) if isinstance(pops, dict) else 0
        if n:
            todo.append({'what': 'popups_pending', 'count': n, 'hint': 'list_popups → answer_event'})
    except Exception as e:  # noqa: BLE001
        errors.append(f'popups: {e}')
    return {'snapshot_date': s.date, 'count': len(todo), 'todo': todo, 'errors': errors, 'build_queues': build_queues,
            'note': '只读汇总；军舰闲着不算（防守待命正常）。建筑空位 / 囤积看 growth_report'}


# ---------------- 胜利分（2026-12-02：目标是普通难度按规则赢，得知道自己排第几） ----------------
_SCORE_W = {'economy_power': 1.0, 'tech_power': 0.25, 'pops': 0.02, 'colonies': 50.0, 'systems': 10.0}  # defines SCORE_*（军力 0）


def _score_parts(s, cid: str, c: dict, sys_count: dict) -> dict:
    parts = {'economy_power': _f_float(c.get('economy_power')), 'tech_power': _f_float(c.get('tech_power')),
             'pops': _f_float(c.get('num_sapient_pops')), 'colonies': len(_as_list_any(c.get('owned_planets'))),
             'systems': sys_count.get(cid, 0)}
    pts = {k: round(v * _SCORE_W[k], 1) for k, v in parts.items()}
    return {'raw': parts, 'points': pts, 'computed': round(sum(pts.values()), 1)}


_SCORE_HISTORY_PATH = None  # tests point this at a tmp file; None = the minister's skill folder in this checkout
_HISTORY_KEEP = 240  # months (one row per game month)


def _score_history_path():
    from pathlib import Path
    if _SCORE_HISTORY_PATH is not None:
        return Path(_SCORE_HISTORY_PATH)
    return Path(__file__).resolve().parents[2] / '.claude' / 'skills' / 'stellaris-minister' / 'score_history.json'


def _score_history(s, mine: dict, rows: int = 0) -> dict:
    """Keep our score parts once per game MONTH in a local file (the last call of a month wins) and return the change
    since the previous month and the first entry, so a score change can be attributed (2413 patrol: 15500 -> 14914 in
    three years and no way to tell why). Minister 2268.10: a before / after check of two cut market buys had one entry
    only, the stored score was null (read before it was set) and market_buy_points was not stored at all. `rows` > 0 also
    returns the last N monthly rows."""
    import json
    path = _score_history_path()
    try:
        hist = json.loads(path.read_text(encoding='utf-8'))
        hist = [h for h in hist if isinstance(h, dict) and h.get('date')] if isinstance(hist, list) else []
    except (OSError, ValueError):
        hist = []
    eb = mine.get('economy_breakdown') or {}
    row = {'date': s.date, 'score': mine.get('score'), 'federation': mine.get('federation_points'),
           'subjects': mine.get('subject_points'), **(mine.get('points') or {}),
           **{f'econ_{k}': v for k, v in (eb.get('points') or {}).items()},
           'econ_market_buy_points': eb.get('market_buy_points'),
           'econ_saved': eb.get('saved_economy_power'), 'econ_computed_last_month': eb.get('computed_last_month'),
           **{f'buy_{k}': round(v, 1) for k, v in (eb.get('market_buys') or {}).items()}}
    row = {k: v for k, v in row.items() if v is not None}

    def key(d):
        try:
            return tuple(int(x) for x in str(d).split('.'))
        except ValueError:
            return (0,)
    month = key(s.date)[:2]
    # A reload goes back in time: entries dated after this snapshot belong to the abandoned timeline (2419 patrol: deltas
    # were computed against an entry from before a reload). Drop them, and this month's older row.
    hist = [h for h in hist if key(h['date']) < key(s.date) and key(h['date'])[:2] != month] + [row]
    hist.sort(key=lambda h: key(h['date']))
    hist = hist[-_HISTORY_KEEP:]
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(hist, ensure_ascii=False), encoding='utf-8')
    except OSError as e:
        return {'error': f'score history not written: {e}'}

    def delta(a, b):
        return {k: round(b[k] - a[k], 1) for k in b if k != 'date' and isinstance(b.get(k), (int, float)) and isinstance(a.get(k), (int, float))
                and abs(b[k] - a[k]) >= 0.5}
    i = len(hist) - 1
    out = {'entries': len(hist), 'per': 'game month (the last call in a month replaces that month)',
           'since_previous': {'from': hist[i - 1]['date'], **delta(hist[i - 1], row)} if i > 0 else None,
           'since_first': {'from': hist[0]['date'], **delta(hist[0], row)} if i > 0 else None}
    if rows and rows > 0:
        out['rows'] = hist[-int(rows):]
    return out


# Timed victory (2026-12-24, campaign 9 ran past 2500.01.01 with no end screen): common/game_rules can_win_timed_victory =
# NOT any_country { is_crisis_faction = yes, NOT awakened_marauders } AND NOT global flag war_in_heaven_ongoing.
# is_crisis_faction is undocumented in script_documentation; read here as "country type with end_game_crisis = yes or
# mid_game_crisis = yes" (the rule's explicit awakened_marauders exception has mid_game_crisis = yes, which fits).
# TODO(RE): whether is_crisis_faction also covers a player-made crisis (Become the Crisis) - not modelled.
_CRISIS_TYPES_FALLBACK = frozenset({'swarm', 'extradimensional', 'extradimensional_2', 'extradimensional_3', 'ai_empire',
                                    'synth_queen_storm', 'synth_queen', 'awakened_synth_queen', 'the_reckoning', 'gray_goo'})
_CRISIS_TYPES: set = set()


def _crisis_country_types() -> set:
    if _CRISIS_TYPES:
        return _CRISIS_TYPES
    from . import config
    from .clausewitz import parse_script
    found = set()
    for f in sorted((config.GAME_DIR / 'common' / 'country_types').glob('*.txt')):
        try:
            d = parse_script(f.read_bytes())
        except Exception:  # noqa: BLE001
            continue
        for k, v in (d.items() if isinstance(d, dict) else ()):
            if isinstance(v, dict) and 'yes' in (v.get('end_game_crisis'), v.get('mid_game_crisis')):
                found.add(k)
    found.discard('awakened_marauders')
    _CRISIS_TYPES.update(found or _CRISIS_TYPES_FALLBACK)
    return _CRISIS_TYPES


def victory_blockers(s, known: set, crisis_types=None) -> dict:
    """What keeps the game from ending at the victory year (the game's own can_win_timed_victory rule). Crisis countries
    are named only when contacted; an uncontacted one is only counted (the game's victory tooltip shows the same refusal)."""
    types = set(crisis_types) if crisis_types is not None else _crisis_country_types()
    named, unknown = [], 0
    from .localisation import render
    for cid, c in s.countries().items():
        if not isinstance(c, dict) or c.get('type') not in types:
            continue
        if str(cid) in known:
            named.append({'country_id': int(cid), 'name': render(c.get('name')), 'type': c.get('type')})
        else:
            unknown += 1
    flags = s.gs.section('flags')
    wih = isinstance(flags, dict) and 'war_in_heaven_ongoing' in flags
    blocked = (['crisis'] if named or unknown else []) + (['war_in_heaven'] if wih else [])
    return {'victory_possible': not blocked, 'victory_blocked_by': blocked, 'crisis_countries': named,
            'uncontacted_crisis_countries': unknown, 'war_in_heaven': wih,
            'victory_rule': ('the game ends at the victory year only while no crisis country exists and no War in Heaven is '
                             'running (game_rules can_win_timed_victory); past the year it presumably ends once both are gone (not verified). '
                             'Crisis = country type with end_game_crisis / mid_game_crisis (static reading, TODO(RE))')}


def victory_years(end_year: int, date) -> dict:
    """years_left to the victory year while it is ahead; once past it (minister 2527.09: years_left -27.7 read as a deadline
    long gone) years_left None + years_past_victory_year: the game runs on until a victory is possible
    (victory_possible / victory_blocked_by) and there is no fixed end date any more."""
    y, mo = str(date).split('.')[:2]
    left = round(end_year - float(y) - (float(mo) - 1) / 12, 1)
    if left > 0:
        return {'years_left': left}
    return {'years_left': None, 'years_past_victory_year': -left, 'past_victory_year': True}


@action('victory_status', '胜利分 / 排名（只读，等同"胜利"界面）：我方名次和分数构成（经济实力 ×1、科技实力 ×0.25、人口 ×0.02、殖民地 ×50、星系 ×10，'
        '军力不计分；联邦成员额外 +0.1 × 全体成员基础分之和），已接触国家的名次和分数，胜利年份还剩几年；'
        'victory_possible / victory_blocked_by = why the game will not end at the victory year (crisis country alive, '
        'War in Heaven running), crisis_countries named only when contacted；history = 和上个月 / 第一条记录相比各项变了多少'
        '（分数历史每个游戏月一条，只记在本地文件 score_history.json，每次调用写入；history_months=N 给最近 N 个月的明细）',
        params={'max_age_s': '快照最大陈旧秒数，默认 120',
                'history_months': 'also return the last N monthly history rows (score, each part, econ_* per resource, '
                                  'econ_market_buy_points, buy_* amounts); default 0'})
def _victory_status(ctx, max_age_s: float = 120, history_months: int = 0) -> dict:
    import re as _re2
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    known = {str(x) for x in s.known_country_ids()}
    sys_count = {}
    for _sid, own in _system_owners(s).items():
        if own is not None:
            sys_count[str(own)] = sys_count.get(str(own), 0) + 1
    rows = []
    for cid, c in s.countries().items():
        # 只算参与排名的：普通帝国 + 堕落帝国。原始文明 / 海盗 / 太空生物等 rank 都是占位值 50、分数是 SCORE_NO_ECONOMY 5000 起
        if not isinstance(c, dict) or c.get('victory_score') is None or c.get('type') not in ('default', 'fallen_empire'):
            continue
        rows.append((str(cid), c))
    rows.sort(key=lambda x: -_f_float(x[1].get('victory_score')))
    _, mc = s.country(me)
    mine = _score_parts(s, me, mc, sys_count)
    mine['economy_breakdown'] = actions_planets._econ_power_parts(mc)
    # Federation term (verified 2413.08 on both members to 0.1 points): score = own base + 0.1 x (sum of every member's
    # base score, own included). Derived here from our own public score only, without the partners' numbers.
    # Subjects (defines SCORE_SUBJECTS = 0.5): + half of each subject's own score. Checked on the campaign 6 final save
    # (2500.02): 41,054.5 = base 29,017.1 + 0.5 x subject 3,093.1 + federation 10,490.9 exactly; the 3 Contingency ships we
    # killed (relation killed_ships) added nothing, so crisis kills are not that counter (Buvhondon had an unexplained +3,000).
    subj = [str(x) for x in _as_list_any(mc.get('subjects'))]
    mine['subject_points'] = round(sum(0.5 * _f_float((s.countries().get(x) or {}).get('victory_score')) for x in subj), 1)
    mine['subjects'] = len(subj)
    rest = _f_float(mc.get('victory_score')) - mine['computed'] - mine['subject_points']
    # federation share + anything not modelled (crisis kills, relics) - partners' numbers are not used (fog)
    mine['federation_points'] = round(rest, 1) if mc.get('federation') is not None else 0.0
    if mc.get('federation') is None and abs(rest) > 1:
        mine['unexplained_points'] = round(rest, 1)
    regular = [cid for cid, c in rows if c.get('type') == 'default']
    mine.update({'rank': _f_int(mc.get('victory_rank')), 'score': round(_f_float(mc.get('victory_score')), 1), 'ranked_countries': len(rows),
                 'rank_among_regular_empires': regular.index(me) + 1 if me in regular else None, 'regular_empires': len(regular),
                 'fallen_empires_ranked_above': sum(1 for _, c in rows if c.get('type') == 'fallen_empire'
                                                    and _f_float(c.get('victory_score')) > _f_float(mc.get('victory_score')))})
    # after the update: the row needs the real score (it was null when this ran before the update)
    mine['history'] = _score_history(s, mine, rows=_f_int(history_months))
    others = []
    for cid, c in rows:
        if cid == me or cid not in known:
            continue
        others.append({'country_id': int(cid), 'name': render(c.get('name')), 'type': c.get('type'), 'rank': _f_int(c.get('victory_rank')),
                       'score': round(_f_float(c.get('victory_score')), 1), 'gap_vs_us': round(_f_float(c.get('victory_score')) - mine['score'], 1)})
    out = {'snapshot_date': s.date, 'us': mine, 'known_rivals': others,
           'unknown_countries_ranked': sum(1 for cid, _ in rows if cid != me and cid not in known)}
    try:
        text = s.path.read_text('utf-8', errors='replace')
        m = _re2.search(r'\bvictory_year=(\d+)', text)
        if m:
            vy = int(m.group(1))
            end = 2200 + vy
            out['victory_year'] = end
            out.update(victory_years(end, s.date))
    except Exception as e:  # noqa: BLE001
        out['victory_year_error'] = str(e)
    try:
        out.update(victory_blockers(s, known))
    except Exception as e:  # noqa: BLE001
        out['victory_blockers_error'] = str(e)
    out['note'] = ('computed 是按 defines 权重自己算的基础分（2212 核对：普通帝国全部和存档 victory_score 差 < 0.2）；federation_points = 分数 - 基础分，'
                   '2413 核对：联邦成员分数 = 基础分 + 0.1 × 全体成员基础分之和（含自己），所以盟友变强也给我们加分。'
                   '堕落帝国分数极高（科技实力巨大）排在最前，它们算不算到期胜利没核实——先盯 rank_among_regular_empires。'
                   '殖民地一个 50 分、星系一个 10 分——扩张是最直接的加分；经济实力看经济产出')
    return out


# ---------------- 研究建议（2026-12-02：自动研究在三个领域偏军事，2214 年还没 tech_mining_1） ----------------
_TECH_DEFS: dict = {}
_TECH_REFS: dict = {}
_ECON_FOLDERS = ('buildings', 'zones', 'zone_slots', 'districts', 'pop_jobs', 'planet_classes', 'deposits', 'colony_types', 'trade_conversions')
_MIL_FOLDERS = ('component_templates', 'ship_sizes', 'starbase_modules', 'starbase_buildings', 'armies', 'section_templates')


def _tech_defs() -> dict:
    """common/technology：{键: {area, tier, category, cost, prereqs, modifier, dangerous, repeatable}}"""
    if _TECH_DEFS:
        return _TECH_DEFS
    import re
    from . import config
    from .clausewitz import parse_script
    num = re.compile(r'^(@\w+)\s*=\s*(-?[\d.]+)', re.M)
    for f in sorted((config.GAME_DIR / 'common' / 'technology').glob('*.txt')):
        raw = f.read_bytes()
        local = dict(num.findall(raw.decode('utf-8-sig', errors='ignore')))
        try:
            d = parse_script(raw)
        except Exception:  # noqa: BLE001
            continue
        for k, v in (d.items() if isinstance(d, dict) else []):
            if not isinstance(v, dict) or not str(k).startswith('tech_'):
                continue
            cost = v.get('cost')
            cv = actions_fleets._svar_num(local.get(str(cost), cost)) if not isinstance(cost, dict) else None
            cat = v.get('category')
            mod = v.get('modifier') if isinstance(v.get('modifier'), dict) else {}
            _TECH_DEFS[str(k)] = {'area': v.get('area'), 'tier': _f_int(v.get('tier')), 'category': [str(x) for x in _as_list_any(cat)],
                                  'cost': cv, 'prereqs': [str(x) for x in _as_list_any(v.get('prerequisites'))],
                                  'modifier': {str(a): b for a, b in mod.items() if not isinstance(b, dict)},
                                  'dangerous': v.get('is_dangerous') == 'yes', 'repeatable': 'repeatable' in f.name,
                                  'potential': v.get('potential') if isinstance(v.get('potential'), dict) else None}
    return _TECH_DEFS


def _tech_refs() -> dict:
    """{科技键: {common 子目录: 次数}}——哪些建筑 / 区域 / 组件 / 舰船尺寸…引用了它（解锁线索）。"""
    if _TECH_REFS:
        return _TECH_REFS
    import re
    from . import config
    rx = re.compile(r'\b(tech_[a-z0-9_]+)\b')
    root = config.GAME_DIR / 'common'
    for folder in _ECON_FOLDERS + _MIL_FOLDERS:
        for f in (root / folder).rglob('*.txt') if (root / folder).exists() else []:
            for m in rx.finditer(f.read_bytes().decode('utf-8-sig', errors='ignore')):
                d = _TECH_REFS.setdefault(m.group(1), {})
                d[folder] = d.get(folder, 0) + 1
    return _TECH_REFS


def _tech_kind(key: str) -> dict:
    d = _tech_defs().get(key) or {}
    refs = _tech_refs().get(key) or {}
    mods = d.get('modifier') or {}
    econ_mod = [m for m in mods if any(w in m for w in ('produces', 'upkeep', 'housing', 'pop_growth', 'jobs', 'amenities', 'stability',
                                                         'districts', 'building', 'research_speed', 'resource', 'admin', 'empire_size',
                                                         'leader', 'trade', 'pop_assembly', 'habitability'))]
    mil_mod = [m for m in mods if any(w in m for w in ('ship_', 'weapon', 'army', 'damage', 'fire_rate', 'naval', 'command_limit',
                                                        'starbase_', 'armor', 'shield', 'hull', 'evasion', 'speed'))]
    econ = len(econ_mod) + sum(refs.get(x, 0) for x in _ECON_FOLDERS)
    mil = len(mil_mod) + sum(refs.get(x, 0) for x in _MIL_FOLDERS)
    kind = 'economy' if econ and econ >= mil else ('military' if mil else 'other')
    return {'kind': kind, 'econ_signals': econ, 'military_signals': mil, 'unlock_refs': refs}


RESEARCH_TRACK_NAME = 'research_cost_track.json'


def _research_track_path():
    from pathlib import Path
    return Path(__file__).resolve().parents[2] / '.claude' / 'skills' / 'stellaris-minister' / RESEARCH_TRACK_NAME


def _research_rates(c) -> dict:
    """Monthly research per area from the budget (gross income of physics / society / engineering research)."""
    inc = ((c.get('budget') or {}).get('current_month') or {}).get('income') or {}
    out = {}
    for cat in inc.values():
        if isinstance(cat, dict):
            for a in ('physics', 'society', 'engineering'):
                out[a] = out.get(a, 0.0) + _f_float(cat.get(f'{a}_research'))
    return out


def track_research(s) -> None:
    """Measure the real tech cost multiplier. Minister 2204.09: society progress 1,056 on a 1,000-cost tech and still not
    done - the tech file cost is multiplied by the game (4.6 difficulty-adjusted tech cost; exact formula not modelled).
    Each pass records the tech and progress per area; when a tech leaves the queue as researched, the last progress seen
    (+ one interval of research) bounds its real cost: ratio = last progress / base cost (a lower bound)."""
    import json
    p = _research_track_path()
    try:
        d = json.loads(p.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        d = {}
    from .actions_alerts import _days
    if d.get('date') and _days(s.date) < _days(d['date']):
        if _days(d['date']) - _days(s.date) <= 90:
            return  # an older cached snapshot (get_research / research_advice also sample): skip, keep the newer pass
        # a reload: the progress seen no longer holds; completed samples and speeds stay valid
        d = {'completed': d.get('completed') or [], 'speed': d.get('speed') or {}}
    _, c = s.country(None)
    ts = c.get('tech_status') or {}
    have = {str(x) for x in _as_list_any(ts.get('technology'))}
    defs = _tech_defs()
    last = d.get('last') or {}
    done = d.get('completed') or []
    now = {}
    size = _f_float(c.get('empire_size')) if c.get('empire_size') is not None else None
    anchors, speed = d.get('anchor') or {}, d.get('speed') or {}
    rates = _research_rates(c)
    for a in ('physics', 'society', 'engineering'):
        q = [x for x in _as_list_any(ts.get(f'{a}_queue')) if isinstance(x, dict)]
        if q:
            now[a] = {'tech': q[0].get('technology'), 'progress': _f_float(q[0].get('progress'))}
        # progress rate anchor: the first pass that saw this tech in front (progress per month into the tech differs from the
        # budget's research income - research speed modifiers; minister 2473: 455/month income, ~875/month into the tech)
        an, cur = anchors.get(a), now.get(a)
        if an and (not cur or cur['tech'] != an['tech'] or cur['progress'] < an['progress']):
            days = _days(d.get('date') or s.date) - _days(an['date'])
            last_prog = (last.get(a) or {}).get('progress') if (last.get(a) or {}).get('tech') == an['tech'] else None
            if days >= _RATE_MIN_DAYS and last_prog is not None and an.get('budget_rate'):
                speed[a] = round((last_prog - an['progress']) / (days / 30) / an['budget_rate'], 3)
            an = None
        if cur and cur['tech'] and not an:
            anchors[a] = {'tech': cur['tech'], 'progress': cur['progress'], 'date': s.date,
                          'budget_rate': round(_f_float(rates.get(a)), 1)}
        elif not cur:
            anchors.pop(a, None)
        prev = last.get(a)
        if prev and prev['tech'] in have and (not q or q[0].get('technology') != prev['tech']):
            base = (defs.get(prev['tech']) or {}).get('cost')
            if base:
                row = {'tech': prev['tech'], 'tier': (defs.get(prev['tech']) or {}).get('tier'), 'base_cost': base,
                       'last_progress': round(prev['progress'], 1), 'seen': d.get('date'), 'completed_by': s.date,
                       'ratio_at_least': round(prev['progress'] / base, 3)}
                if d.get('empire_size') is not None:
                    row['empire_size'] = d['empire_size']  # the size when the last progress was seen
                done.append(row)
    try:
        p.write_text(json.dumps({'date': s.date, 'empire_size': size, 'last': now, 'anchor': anchors, 'speed': speed,
                                 'completed': done[-30:]}), encoding='utf-8')
    except OSError:
        pass


_RATE_MIN_DAYS = 60  # progress is written to the save in lumps: measure a rate over at least this long


def research_track() -> dict:
    import json
    try:
        return json.loads(_research_track_path().read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def progress_rate(area, tech, progress, date, budget_rate, track=None, since=None) -> dict:
    """Research per month going into the area's front tech: measured from the tracker's anchor (first pass that saw this
    tech in front, >= 60 days ago); else the budget income x the speed measured on the area's previous tech; else the
    average since the tech was queued (since = the queue item's date; too high if it resumed stored progress); else the
    budget income alone (research speed modifiers are not in the budget). {'per_month', 'basis'}."""
    from .actions_alerts import _days
    track = research_track() if track is None else track
    an = (track.get('anchor') or {}).get(area)
    if an and tech and an.get('tech') == tech and date and progress is not None and progress >= an['progress']:
        days = _days(date) - _days(an['date'])
        if days >= _RATE_MIN_DAYS:
            return {'per_month': round((progress - an['progress']) / (days / 30), 1),
                    'basis': f'measured: progress since {an["date"]}'}
    sp = (track.get('speed') or {}).get(area)
    if sp and budget_rate:
        return {'per_month': round(budget_rate * sp, 1),
                'basis': f'budget research x {sp} (progress / income measured on the previous {area} tech)'}
    if since and date and progress and _days(date) - _days(since) >= _RATE_MIN_DAYS:
        return {'per_month': round(progress / ((_days(date) - _days(since)) / 30), 1),
                'basis': f'average since the tech was queued {since} (too high if it resumed stored progress; '
                         'measured rate after 60 days of tracking)'}
    return {'per_month': round(budget_rate or 0.0, 1),
            'basis': 'budget research income only (not measured yet: research speed modifiers can make it faster)'}


def research_eta(base, prog: float, rate: float, mult) -> dict:
    """cost_estimate / eta_months for the tech being researched, honest about what is unknown. base = file cost, mult = measured
    real-cost multiplier (a lower bound) or None. Never prints 0 months for a tech that is not finished: when the progress
    already exceeds the cost we know, the real cost is only known to be at least the progress (cost_at_least) and eta is None."""
    real = base * mult if base and mult else None
    known = real or base
    out = {'cost_estimate': round(real) if real and real > prog else None}
    if not known or not rate:
        out['eta_months'] = None
    elif prog >= known:
        out['eta_months'] = None
        out['cost_at_least'] = round(prog)
        out['note'] = ('progress is already above the ' + ('estimated' if real else 'file') +
                       ' cost: the real cost is higher and not known (at least cost_at_least), so there is no ETA')
    else:
        out['eta_months'] = round((known - prog) / rate, 1)
        if not (real and real > prog):
            out['eta_is_lower_bound'] = True
    return out


def research_cost_mult() -> dict:
    """{'mult': best lower bound of real cost / file cost from completed techs, 'samples': n} (mult None before any)."""
    import json
    try:
        done = json.loads(_research_track_path().read_text(encoding='utf-8')).get('completed') or []
    except (OSError, ValueError):
        done = []
    r = [x['ratio_at_least'] for x in done if x.get('ratio_at_least')]
    return {'mult': max(r) if r else None, 'samples': len(r)}


_TECH_SIZE_PENALTY: list = []
_TIGHT_SAMPLE_DAYS = 60  # a completion seen within this many days of the last progress gives a close bound


def _size_factor(size) -> float | None:
    """The empire-size tech cost term: 1 + EMPIRE_SIZE_TECH_COST_PENALTY per size above EMPIRE_SIZE_BASE (defines; 4.6.2:
    0.002 and 100, the fallbacks when the game files are not readable)."""
    if size is None:
        return None
    from .actions_alerts import _define, empire_size_base
    base = empire_size_base()
    pen = _define(_TECH_SIZE_PENALTY, 'EMPIRE_SIZE_TECH_COST_PENALTY')
    return 1 + (0.002 if pen is None else pen) * max(0.0, float(size) - (100 if base is None else base))


def research_samples() -> list:
    """The completed-tech rows of research_cost_track.json ([] when there is none)."""
    import json
    try:
        return json.loads(_research_track_path().read_text(encoding='utf-8')).get('completed') or []
    except (OSError, ValueError):
        return []


def cost_multiplier(tier, empire_size=None, samples=None) -> dict:
    """Best estimate of real cost / file cost for a tech of this tier, from completed techs (research_cost_track.json).
    The save has no tech cost; the game scales the file cost (empire size, difficulty scaling, modifiers - not modelled one
    by one). A completion seen soon after its last progress pins the real cost closely (it is a lower bound, short by at
    most the research of that gap). Uses the newest such sample of the same tier, else of any tier; when the sample and
    now both carry an empire size, scales it by the empire-size cost term (defines). {'mult', 'basis', 'sample'}; mult None
    without a usable sample."""
    from .actions_alerts import _days
    if samples is None:
        samples = research_samples()
    tight = [x for x in samples if x.get('ratio_at_least') and x.get('seen') and x.get('completed_by')
             and 0 <= _days(x['completed_by']) - _days(x['seen']) <= _TIGHT_SAMPLE_DAYS]
    if not tight:
        return {'mult': None, 'basis': 'no completed tech measured closely yet', 'sample': None}
    same = [x for x in tight if x.get('tier') == tier]
    pick = max(same or tight, key=lambda x: _days(x['completed_by']))
    mult = float(pick['ratio_at_least'])
    basis = f'measured on {pick["tech"]} (tier {pick.get("tier")}, done {pick["completed_by"]})'
    if not same:
        basis += f'; no tier {tier} sample, other tiers may differ'
    then, now = _size_factor(pick.get('empire_size')), _size_factor(empire_size)
    if then and now:
        mult *= now / then
        basis += f', scaled for empire size {pick["empire_size"]:.0f} -> {empire_size:.0f}'
    return {'mult': round(mult, 3), 'basis': basis,
            'sample': {k: pick.get(k) for k in ('tech', 'tier', 'ratio_at_least', 'completed_by', 'empire_size')}}


def tech_cost_view(tech, progress, rate, tier=None, base=None, empire_size=None, samples=None) -> dict:
    """cost_estimate / progress_pct / eta_months for one tech at an area's monthly research. Never claims a finish it
    cannot know: progress at or above the estimate gives cost_at_least and no ETA (research_eta)."""
    d = _tech_defs().get(tech) or {}
    base, tier = base if base is not None else d.get('cost'), tier if tier is not None else d.get('tier')
    if d.get('repeatable'):  # each level costs more than the last (not in the save): file cost x a one-off sample misleads
        m = {'mult': None, 'basis': 'repeatable tech: cost rises with every level, not estimated; eta is a lower bound'}
    else:
        m = cost_multiplier(tier, empire_size, samples)
    prog = float(progress or 0)
    out = {'base_cost': base, 'progress': round(prog), 'cost_mult': m['mult'], **research_eta(base, prog, rate, m['mult'])}
    est = out.get('cost_estimate')
    out['progress_pct'] = round(100 * prog / est, 1) if est else None
    out['cost_basis'] = m['basis']
    if d.get('repeatable'):
        out['repeatable'] = True
    return out


COST_NOTE = ('cost / base_cost = the tech file cost. The save holds no real cost: the game scales the file cost (empire '
             'size above 100 adds 0.2% per point, plus difficulty scaling and modifiers). cost_estimate = file cost x '
             'cost_mult, measured on the newest tech of the same tier that completed soon after its progress was last seen, '
             'scaled to the current empire size; it is close but can be a little low. points_per_month = the budget\'s '
             'research income; progress_per_month = what actually goes into the tech (research speed modifiers make it '
             'higher; rate_basis says how it was measured - the save writes progress in lumps, so a measured rate needs 60 '
             'days of tracking). eta_months = (cost_estimate - progress) / progress_per_month. Progress at or above the '
             'estimate: cost_at_least, no ETA. Repeatable techs: no estimate (each level costs more)')

_RESEARCH = ('physics_research', 'society_research', 'engineering_research')


@action('research_report', '研究体检（只读）：每颗星球的研究岗位（已填 / 上限 / 我们设的上限）、实际研究产出和每个岗位的出力、平民（失业）人数；'
        '全国研究收入按来源拆分（基础值、轨道研究站、各类研究员岗位…）、科技花费倍率，以及前置已满足但还没抽到的经济科技',
        params={'max_age_s': '快照最大陈旧秒数，默认 120'})
def _research_report(ctx, max_age_s: float = 120) -> dict:
    """Minister 2220 (campaign 8): research ~92/month after 20 years, tier-1 economy techs still missing - where is it stuck?"""
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    _, c = s.country(None)
    cats = actions_economy._job_categories()
    research_cats = {'planet_physicists', 'planet_biologists', 'planet_engineers', 'planet_researchers'}
    research_jobs = {j for j, cat in cats.items() if cat in research_cats}
    by_col = {}
    for jid, j in (s._section('pop_jobs') or {}).items():
        if isinstance(j, dict):
            by_col.setdefault(str(j.get('planet')), []).append((jid, j))
    planets = []
    for pid, p, cid, col in actions_economy._plan_colonies(s):
        rows, civ = [], 0.0
        for _jid, j in by_col.get(str(cid), []):
            ty = j.get('type')
            if ty == 'civilian':
                civ += max(0.0, _f_float(j.get('workforce')))
            elif ty in research_jobs:
                mx = _f_float(j.get('max_workforce')) / 100
                lim = _f_float(j.get('workforce_limit')) / 100
                rows.append({'job': ty, 'filled': round(_f_float(j.get('workforce')) / 100, 2), 'max': round(mx, 2),
                             'our_cap': round(lim, 2) if 0 <= lim < mx - 0.01 else None})
        prod = col.get('produces') or {}
        out = {k: round(_f_float(prod.get(k)), 1) for k in _RESEARCH if _f_float(prod.get(k))}
        filled = sum(r['filled'] for r in rows)
        planets.append({'planet_id': int(pid), 'planet': render(p.get('name')), 'pops': round(_f_float(col.get('num_pops'))),
                        'unemployed_civilians': round(civ), 'research_jobs': rows, 'research_jobs_filled': round(filled, 2),
                        'research_output': out,
                        'output_per_filled_job': round(sum(out.values()) / filled, 2) if filled else None})
    planets.sort(key=lambda x: -sum(x['research_output'].values()))
    inc = ((c.get('budget') or {}).get('current_month') or {}).get('income') or {}
    sources = {}
    for src, v in inc.items():
        if isinstance(v, dict):
            got = {k: round(_f_float(v.get(k)), 1) for k in _RESEARCH if _f_float(v.get(k))}
            if got:
                sources[src] = got
    total = {k: round(sum(x.get(k, 0) for x in sources.values()), 1) for k in _RESEARCH}
    try:
        adv = _research_advice(ctx, max_age_s=max_age_s)
        missing = [{'tech': x['tech'], 'tier': x.get('tier'), 'area': x.get('area')} for x in adv.get('economy_techs_not_drawn_yet') or []][:12]
    except Exception as e:  # noqa: BLE001
        missing = f'research_advice failed: {e}'
    return {'snapshot_date': s.date, 'total_per_month': total, 'income_by_source': sources, 'planets': planets,
            'tech_cost_mult': research_cost_mult(), 'economy_techs_not_drawn_yet': missing,
            'note': ('output_per_filled_job = colony research / filled research jobs (includes building and modifier bonuses; '
                     'compare planets). More research: fill research zones (list_zone_slots / build_zone zone_research), '
                     'move unemployed civilians into research jobs, research buildings, research edicts / traditions; '
                     'find_modifier_sources {pattern: "research"} lists the sources of research modifiers')}


@action('research_advice','研究建议（只读）：三个领域当前可选项按经济价值排序——类别、花费、修正、它解锁 / 被引用的东西（建筑 / 区域 / 组件…）、'
        '它是哪些经济科技的前置；另列"已满足前置但还没抽到"的低级经济科技（如 tech_mining_1 → tech_mineral_purification_1）。'
        '胜利分里军力 0 分、科技实力 ×0.25、经济实力 ×1：和平期优先经济科技',
        params={'max_age_s': '快照最大陈旧秒数，默认 120'})
def _research_advice(ctx, max_age_s: float = 120) -> dict:
    s = ctx.snapshot(max_age_s)
    _, c = s.country(None)
    ts = c.get('tech_status') or {}
    have = {str(x) for x in _as_list_any(ts.get('technology'))}
    defs = _tech_defs()
    leads = {}
    for k, d in defs.items():
        for pr in d['prereqs']:
            leads.setdefault(pr, []).append(k)
    alts = ts.get('alternatives') or {}
    out = {'snapshot_date': s.date, 'researched': len(have), 'areas': {}}
    rank = {'economy': 0, 'other': 1, 'military': 2}
    size = _f_float(c.get('empire_size')) if c.get('empire_size') is not None else None
    rates = _research_rates(c)
    try:
        track_research(s)  # one more sample: the rate measurement needs passes (watchlist collect alone can pause for years)
    except Exception:  # noqa: BLE001 - a record only
        pass
    samples = research_samples()
    track = research_track()
    for a in ('physics', 'society', 'engineering'):
        cur = [x.get('technology') for x in _as_list_any(ts.get(f'{a}_queue')) if isinstance(x, dict) and x.get('technology')]
        q = [x for x in _as_list_any(ts.get(f'{a}_queue')) if isinstance(x, dict)]
        budget = _f_float(rates.get(a))
        front = q[0] if q and q[0].get('special_project') is None else {}
        # research per month going into a tech (not the budget income: speed modifiers), shared by the options' ETAs
        pr = progress_rate(a, front.get('technology'), _f_float(front.get('progress')) if front else None, s.date, budget,
                           track, since=front.get('date'))
        rows = []
        for k in [str(x) for x in _as_list_any(alts.get(a))]:
            d = defs.get(k) or {}
            kd = _tech_kind(k)
            nxt = [t for t in leads.get(k, []) if t not in have and _tech_kind(t)['kind'] == 'economy' and not defs[t]['repeatable']]
            _st = ts.get('stored_techpoints_for_tech')
            stored = _f_float(_st.get(k)) if isinstance(_st, dict) and k in _st else None
            if k == front.get('technology'):  # the tech being researched is offered too: its progress is in the queue
                stored = _f_float(front.get('progress'))
            cv = tech_cost_view(k, stored or 0, pr['per_month'], d.get('tier'), d.get('cost'), size, samples)
            rows.append({'tech': k, 'name': _loc_key(k), 'kind': kd['kind'], 'tier': d.get('tier'), 'category': d.get('category'),
                         'cost': d.get('cost'), 'cost_estimate': cv.get('cost_estimate'), 'stored_progress': stored,
                         'progress_pct': cv.get('progress_pct'), 'eta_months': cv.get('eta_months'),
                         'modifier': d.get('modifier'), 'unlock_refs': kd['unlock_refs'],
                         'leads_to_economy': nxt[:8], 'dangerous': d.get('dangerous'), 'researching_now': k in cur})
        rows.sort(key=lambda r: (rank[r['kind']], -len(r['leads_to_economy']), r['cost'] or 0))
        auto = ts.get(f'auto_researching_{a}') == 'yes'
        cur_kind = [_tech_kind(x)['kind'] for x in cur if x]
        warn = None
        if rows and rows[0]['kind'] == 'economy' and cur_kind and cur_kind[0] != 'economy':
            warn = (f'正在研究的 {cur[0]} 是{cur_kind[0]}类，而选项里有经济科技 {rows[0]["tech"]}'
                    + ('；自动研究开着——它按 AI 权重选，偏军事。想换就 set_auto_research {area, on:false} 再 set_research' if auto else ''))
        out['areas'][a] = {'auto_research': auto, 'researching': cur, 'options_ranked': rows, 'warning': warn,
                           'options_rate': {'per_month': pr['per_month'], 'basis': pr['basis']}}
        if q and q[0].get('special_project') is not None:
            # a special project that needs no ship is researched by the field itself: it leads the queue and the technology
            # behind it keeps its progress but does not advance (gamestate.research_queue, saves 2240.01 - 2242.06)
            from .gamestate import research_queue
            rq = research_queue(c).get(a) or []
            tech = next((x for x in rq if x.get('kind') != 'special_project'), None)
            out['areas'][a]['current'] = {
                'special_project': rq[0]['name'], 'special_project_id': rq[0]['special_project_id'],
                'progress': round(_f_float(q[0].get('progress'))),
                'points_per_month': round(_f_float((_research_rates(c)).get(a)), 1),
                'suspended_tech': {'tech': tech['key'], 'progress': round(tech.get('progress') or 0)} if tech else None,
                'note': 'the field works on the project; the technology behind it resumes when the project ends'}
        elif q:
            t = q[0].get('technology')
            d = defs.get(t) or {}
            out['areas'][a]['current'] = {'tech': t, 'since': q[0].get('date'), 'points_per_month': round(budget, 1),
                                          'progress_per_month': pr['per_month'], 'rate_basis': pr['basis'],
                                          **tech_cost_view(t, _f_float(q[0].get('progress')), pr['per_month'], d.get('tier'),
                                                           d.get('cost'), size, samples)}
    out['empire_size'] = size
    out['cost_note'] = COST_NOTE
    # 已满足前置、还没研究的低级经济科技（抽卡池里，只是还没抽到）
    pend = []
    offered = {str(x) for a in ('physics', 'society', 'engineering') for x in _as_list_any(alts.get(a))}
    ct = actions_government._CountryTriggers(s)
    for k, d in defs.items():
        if k in have or k in offered or d['repeatable'] or d.get('dangerous') or (d.get('tier') or 9) > 2 or not d['prereqs']:
            continue
        if d.get('potential') is not None:
            try:
                if ct.block(d['potential'], 'AND') is False:
                    continue  # potential 不满足（机械 / 荒野 / 缺 DLC …），永远抽不到
            except Exception:  # noqa: BLE001
                pass
        if all(p in have for p in d['prereqs']) and _tech_kind(k)['kind'] == 'economy':
            pend.append({'tech': k, 'name': _loc_key(k), 'area': d['area'], 'tier': d['tier'], 'unlock_refs': _tech_kind(k)['unlock_refs'],
                         'leads_to_economy': [t for t in leads.get(k, []) if t not in have][:6]})
    pend.sort(key=lambda r: (r['tier'] or 0, -len(r['leads_to_economy'])))
    out['economy_techs_not_drawn_yet'] = pend[:20]
    out['note'] = ('kind 是启发式（修正名 + 被建筑 / 区域 / 区划 / 岗位 vs 组件 / 舰船尺寸 / 恒星基地引用的次数），不是游戏分类。'
                   '没抽到的科技只能等它出现在三选一里（研究完一项会重抽）；DLC / potential 不满足的可能永远不出现。')
    return out


def _loc_key(k):
    try:
        from .localisation import render
        return render({'key': k})
    except Exception:  # noqa: BLE001
        return k


DANGEROUS_NOTE = ('is_dangerous tech (AI-rebellion / contingency / unbidden risk lines): auto-research picks these by AI weight '
                  'without asking (minister 2480.08: tech_jump_drive_1 to 75%). Keep it only on purpose; otherwise '
                  'set_auto_research {area, on:false} and switch_research to another option (progress is kept)')


def is_dangerous_tech(tech, defs: dict | None = None) -> bool:
    """common/technology is_dangerous = yes. Unknown key (or no game files) = False: never invent a danger."""
    try:
        d = (defs if defs is not None else _tech_defs()).get(str(tech)) or {}
    except Exception:  # noqa: BLE001
        return False
    return bool(d.get('dangerous'))


def dangerous_research(research: dict, defs: dict | None = None) -> list[dict]:
    """Dangerous techs in the research queues of the research() block: [{area, tech, name, position, auto_research,
    progress_pct?}], position 0 = being researched now (a tech waiting behind a special project counts as queued)."""
    out = []
    auto = research.get('auto_research') or {}
    for a, rows in (research.get('current') or {}).items():
        for i, row in enumerate(rows or []):
            if not isinstance(row, dict) or row.get('kind') == 'special_project' or not row.get('key'):
                continue
            if row.get('dangerous') or is_dangerous_tech(row['key'], defs):
                hit = {'area': a, 'tech': row['key'], 'name': row.get('name'), 'position': i,
                       'auto_research': bool(auto.get(a))}
                if row.get('progress_pct') is not None:
                    hit['progress_pct'] = row['progress_pct']
                out.append(hit)
    return out


def dangerous_pick_refusal(tech, allow_dangerous: bool = False, defs: dict | None = None) -> dict | None:
    """set_research / switch_research guard: a refusal dict for a dangerous tech without allow_dangerous, else None."""
    if allow_dangerous or not is_dangerous_tech(tech, defs):
        return None
    return {'ok': False, 'accepted': False, 'refused_by_tool': True, 'tech': str(tech), 'dangerous': True,
            'output': f'refused: {tech} is a dangerous tech (is_dangerous = yes in common/technology)',
            'hint': 'pick another option, or allow_dangerous=true if the emperor explicitly wants this one'}


def research_refusal_hint(research: dict, tech: str) -> str | None:
    """Why the game refused a plain research pick, as far as the snapshot's research block can tell; None when it cannot
    (never invent a cause). The game's own check wants the tech's area idle, and its refusal text does not say so."""
    options = research.get('options') or {}
    area = next((a for a, opts in options.items() if tech in [o.get('key') for o in (opts or [])]), None)
    if area is None:
        return f'{tech} is not among the current research options (get_research lists them)'
    cur = [x.get('key') for x in ((research.get('current') or {}).get(area) or []) if x.get('key')]
    if not cur:
        return None
    if cur[0] == tech:
        return f'{tech} is already being researched'
    return (f'{area} is busy with {cur[0]}: the game takes a pick only when the area is idle. '
            f'run_action switch_research {{"tech": "{tech}"}} cancels it and picks this one (progress on {cur[0]} is kept)')


@action('switch_research', '【会改动游戏】中途换研究——和科技界面先取消当前研究再点新选项一样。tech 必须在该领域当前三选一里；'
        '领域正忙时 set_research 必被拒（游戏的"能否研究"检查要求领域空着），用这个。原项目进度保留（stored_techpoints_for_tech，2215 实测）',
        params={'tech': '要换成的科技键（research_advice / get_research 的选项）', 'dry_run': '只校验，默认 false',
                'allow_dangerous': 'a dangerous tech (is_dangerous, get_research dangerous: true) is refused unless true; default false'})
def _switch_research(ctx, tech, dry_run: bool = False, allow_dangerous: bool = False) -> dict:
    refused = dangerous_pick_refusal(tech, allow_dangerous)
    if refused:
        return refused
    s = ctx.snapshot(0)
    r = s.research()
    area = next((a for a, opts in (r.get('options') or {}).items() if tech in [o['key'] for o in opts]), None)
    if area is None:
        raise ValueError(f'{tech} 不在当前任何领域的三选一里：{ {a: [o["key"] for o in v] for a, v in (r.get("options") or {}).items()} }')
    cur = [x['key'] for x in ((r.get('current') or {}).get(area) or [])]
    if not cur:
        res = ctx.pipe().research(tech) if not dry_run else {'game_ok': True, 'output': '领域空着，直接 set_research 即可'}
        return {'ok': bool(res.get('game_ok')), 'output': res.get('output'), 'area': area, 'cancelled': None, 'dry_run': bool(dry_run)}
    if cur[0] == tech:
        return {'ok': True, 'output': f'{tech} 已经在研究', 'area': area}
    res = ctx.pipe().request('research_switch', tech=tech, cancel=cur[0], dry_run=bool(dry_run))
    out = {'ok': bool(res.get('game_ok')), 'output': res.get('output'), 'area': area, 'cancelled': cur[0], 'dry_run': bool(dry_run)}
    if not dry_run and out['ok']:
        try:
            s2 = ctx.snapshot(0)
            now = [x['key'] for x in ((s2.research().get('current') or {}).get(area) or [])]
            out['researching_now'] = now
            if tech not in now:
                out['warning'] = f'读回 {area} 现在研究 {now}——新选项没上；可能要再 set_research {tech}（领域若空着）'
        except Exception as e:  # noqa: BLE001
            out['readback_error'] = str(e)
    return out


# ---------------- economy power refresh timing (minister 2497.02, plan #15 end-game buys) ----------------
ECON_TRACK_NAME = 'economy_power_track.json'


def _econ_track_path():
    from pathlib import Path
    return Path(__file__).resolve().parents[2] / '.claude' / 'skills' / 'stellaris-minister' / ECON_TRACK_NAME


def track_economy_power(s) -> dict:
    """Record when the saved economy_power / victory_score of our country change. The save does not refresh them every
    month (2478.06.05 and 07.01 had the same value), and end-game market buys only pay off if the tally reads them, so the
    refresh timing must be measured. Called on every alerts pass (war_loop) - resolution = the snapshot interval.
    File: {'last': {date, economy_power, score, budget_points}, 'changes': [{seen, last_unchanged, economy_power, score,
    budget_points}]} where budget_points = production + buys from the current month's budget (what a refresh would give)."""
    import json
    me = str(s.player_country_id())
    _, mc = s.country(me)
    p = _econ_track_path()
    try:
        d = json.loads(p.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        d = {}
    last = d.get('last') or {}
    from .actions_alerts import _days
    if last and _days(s.date) < _days(last.get('date')):
        d, last = {}, {}  # older snapshot = a reload: start over
    row = {'date': s.date, 'economy_power': round(_f_float(mc.get('economy_power')), 1),
           'score': round(_f_float(mc.get('victory_score')), 1),
           'budget_points': actions_planets._econ_power_parts(mc)['computed']}
    changes = d.get('changes') or []
    if last and last.get('date') != s.date and (row['economy_power'] != last.get('economy_power') or row['score'] != last.get('score')):
        changes.append({'seen': s.date, 'last_unchanged': last.get('date'), **{k: row[k] for k in ('economy_power', 'score', 'budget_points')},
                        'economy_power_before': last.get('economy_power'), 'score_before': last.get('score')})
    d = {'last': row, 'changes': changes[-60:]}
    try:
        p.write_text(json.dumps(d), encoding='utf-8')
    except OSError:
        pass
    return d


@action('economy_power_refresh', '经济实力 / 胜利分的刷新时机（只读；记录只在本地文件 economy_power_track.json）：存档里的 economy_power 和 victory_score '
        '不是每月刷新——每次巡检（game_alerts / war_loop）记一次，变化时记下"最后一次没变的日期 → 看到变化的日期"、变化前后的值，以及按本月预算'
        '（产出 + 买单）算出的值。用来判断 2500 结算前大额买单要挂在哪几个月',
        params={'max_age_s': '快照最大陈旧秒数，默认 120'})
def _economy_power_refresh(ctx, max_age_s: float = 120) -> dict:
    s = ctx.snapshot(max_age_s)
    d = track_economy_power(s)
    from .actions_alerts import _days
    ch = d.get('changes') or []
    gaps = [_days(b['seen']) - _days(a['seen']) for a, b in zip(ch, ch[1:])]
    return {'snapshot_date': s.date, 'now': d.get('last'), 'changes': ch[-20:],
            'days_between_changes': gaps[-19:],
            'note': 'A change lies between last_unchanged and seen (snapshot resolution). budget_points = what the save value would be '
                    'if refreshed from this month\'s budget; when economy_power jumps to it the refresh happened.'}
