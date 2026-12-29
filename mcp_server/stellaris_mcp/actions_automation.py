"""Built-in game automation: planet automation, auto research, fleet automation, automation resources.

Split out of actions_registry.py (2026-12-02); see actions_registry.py for how the parts are loaded."""
from __future__ import annotations

import time

from . import actions_diplomacy
from .actions_core import _as_list_any, action


# ---------------- 星球自动化 / 自动研究 / 议会（2026-12-02，录制 + 静态分析；见 CLAUDE.md） ----------------

def _our_colonies(s) -> list[tuple[int, dict, str]]:
    """[(星球 ID, 星球, 殖民地 ID)]，我方已殖民的星球。"""
    me = str(s.player_country_id())
    out = []
    for pid, p in (s._section('planets')['planet']).items():
        if isinstance(p, dict) and str(p.get('owner')) == me and p.get('colony') is not None:
            out.append((int(pid), p, str(p['colony'])))
    return out


@action('list_planet_automation', '星球自动化（只读，读游戏实时状态）：每颗我方殖民地的星球自动化（Planetary Automation）开关、规划方向；'
        '以及三个领域的自动研究开关',
        params={'max_age_s': '快照最大陈旧秒数，默认 120'})
def _list_planet_automation(ctx, max_age_s: float = 120) -> dict:
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    cols = _our_colonies(s)
    r = ctx.pipe().request('automation_state', colony_ids=','.join(c for _, _, c in cols))
    live = r.get('automation') or {}
    C = s._section('colony') or {}
    rows = []
    for pid, p, cid in cols:
        col = C.get(cid) or {}
        st = live.get(cid)
        rows.append({'planet_id': pid, 'name': render(p.get('name')), 'colony_id': int(cid),
                     'automation': None if st is None or st < 0 else bool(st),
                     'designation': col.get('final_designation'),
                     'automation_settings': (col.get('automation') or {}).get('settings')})
    bits = r.get('auto_research_bits')
    areas = ('physics', 'society', 'engineering')
    auto = {a: bool(bits >> i & 1) for i, a in enumerate(areas)} if isinstance(bits, int) and bits >= 0 else None
    return {'colonies': rows, 'auto_research': auto,
            'note': '自动化按每颗星球自己的"Automation Settings"勾选项（默认全勾：防赤字、按规划方向建造、升级建筑、宜居、住房、犯罪…）'
                    '自动排建造；开关：set_planet_automation。自动研究：set_auto_research'}


@action('set_planet_automation', '【会改动游戏】星球自动化开关——和星球界面"Automation Settings"右上角按钮一样（Shift = 本星区、Ctrl = 全国）。'
        '给 planet_id 只动这一颗；all=true 一键对全部殖民地',
        params={'planet_id': '星球 ID', 'all': '对全国所有殖民地（同界面 Ctrl+点），默认 false',
                'sector': '对这颗星球所在星区的所有殖民地（同 Shift+点），默认 false',
                'on': 'true 开 / false 关', 'dry_run': '只校验，默认 false'})
def _set_planet_automation(ctx, on, planet_id=None, all: bool = False, sector: bool = False, dry_run: bool = False) -> dict:  # noqa: A002
    s = ctx.snapshot(300)
    cols = _our_colonies(s)
    if not cols:
        raise ValueError('没有我方殖民地')
    if planet_id is None:
        if not all:
            raise ValueError('给 planet_id，或 all=true')
        pid, _, cid = next(((pid, p, c) for pid, p, c in cols if pid == 3), cols[0])
    else:
        hit = next(((pid, p, c) for pid, p, c in cols if pid == int(planet_id)), None)
        if hit is None:
            raise ValueError(f'星球 {planet_id} 不是我方殖民地')
        pid, _, cid = hit
    scope = 2 if all else (1 if sector else 0)
    on = on if isinstance(on, bool) else str(on).lower() in ('1', 'true', 'yes', 'on')
    r = ctx.pipe().request('planet_automation', colony_id=int(cid), on=bool(on), scope=scope, dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run), 'scope': ('colony', 'sector', 'empire')[scope]}
    if out['ok'] and not dry_run:
        import time
        time.sleep(0.6)
        st = ctx.pipe().request('automation_state', colony_ids=','.join(c for _, _, c in cols)).get('automation') or {}
        out['now_on'] = sorted(pid for pid, _, c in cols if st.get(c) == 1)
        out['now_off'] = sorted(pid for pid, _, c in cols if st.get(c) == 0)
        meant = {p for p, _, _ in cols} if scope == 2 else {pid}
        if meant <= set(out['now_on' if on else 'now_off']):
            out['read_back_confirmed'] = f"read back from the game: automation is {'on' if on else 'off'} for planet(s) {sorted(meant)}"
    return out


@action('set_auto_research', '【会改动游戏】自动研究开关——和研究界面每个领域右边的齿轮按钮一样（开了游戏自动从三选一里挑）',
        params={'area': 'physics / society / engineering / all', 'on': 'true 开 / false 关', 'dry_run': '只校验，默认 false'})
def _set_auto_research(ctx, area, on, dry_run: bool = False) -> dict:
    areas = ('physics', 'society', 'engineering')
    want = areas if str(area) == 'all' else (str(area),)
    if any(a not in areas for a in want):
        raise ValueError(f'area 只能是 {areas} 或 all')
    on = on if isinstance(on, bool) else str(on).lower() in ('1', 'true', 'yes', 'on')
    pipe = ctx.pipe()
    res = {a: pipe.request('auto_research', area=areas.index(a), on=bool(on), dry_run=bool(dry_run)) for a in want}
    out = {'ok': all(r.get('game_ok') for r in res.values()), 'output': {a: r.get('output') for a, r in res.items()}, 'dry_run': bool(dry_run)}
    if not dry_run:
        import time
        time.sleep(0.6)
        bits = pipe.request('automation_state', colony_ids='').get('auto_research_bits')
        if isinstance(bits, int) and bits >= 0:
            out['auto_research_now'] = {a: bool(bits >> i & 1) for i, a in enumerate(areas)}
    return out


_COUNCILOR_CLASSES: dict = {}


def _councilor_classes() -> dict:
    """common/governments/councilors：席位类型 -> 可任职业（leader_class）。"""
    if _COUNCILOR_CLASSES:
        return _COUNCILOR_CLASSES
    import re
    from . import config
    for f in sorted((config.GAME_DIR / 'common' / 'governments' / 'councilors').glob('*.txt')):
        txt = f.read_text(encoding='utf-8-sig', errors='replace')
        heads = list(re.finditer(r'^([A-Za-z0-9_]+)\s*=\s*\{', txt, re.M))
        for i, m in enumerate(heads):
            body = txt[m.end():heads[i + 1].start() if i + 1 < len(heads) else len(txt)]
            lc = re.search(r'leader_class\s*=\s*\{([^}]*)\}', body)
            _COUNCILOR_CLASSES[m.group(1)] = lc.group(1).split() if lc else []
    return _COUNCILOR_CLASSES


# ---------------- 自动化全家（2026-12-02，皇帝："整个帝国都有自动化的工具 都可加以利用 但不要放松监管"） ----------------
# 舰队自动化勾选项（exe 字符串 AUTOMATION_* + 本地化 *_TT 说明）。**游戏校验不按船种限制勾选项**（2207 dry-run：军舰勾采矿站也接受），
# 这里按功能分：科学船 / 建造船；DLC 专用的按本机 dlc/ 过滤。
_FLEET_AUTOMATION = {
    'shipclass_science_ship': {
        'explore': ('AUTOMATION_EXPLORE', None, '探索未知星系'),
        'survey': ('AUTOMATION_SURVEY', None, '勘测星系'),
        'anomalies': ('AUTOMATION_ANOMALIES', None, '调查异常'),
        'special_projects': ('AUTOMATION_COMPLETE_SPECIAL_PROJECTS', None, '完成特殊项目'),
        'digsites': ('AUTOMATION_DIGSITES', None, '考古发掘'),
        'astral_rifts': ('AUTOMATION_ASTRAL_RIFTS', 'has_astral_planes_dlc', '星界裂隙'),
        'gravity_snares': ('AUTOMATION_SEND_GRAVITY_SNARES', 'has_grand_archive_dlc', '部署引力陷阱捕捉太空生物'),
    },
    'shipclass_constructor': {
        'mining_stations': ('AUTOMATION_MINING_STATIONS', None, '在境内资源点自动建采矿站'),
        'research_stations': ('AUTOMATION_RESEARCH_STATIONS', None, '在境内研究资源点自动建研究站'),
        'observation_posts': ('AUTOMATION_OBSERVATION_POSTS', None, '在境内前超光速文明上空自动建观察站'),
    },
}


# Tick box -> the yes / no setting the game writes into current_order.automate_fleet_order (all ten are always written)
_AUTOMATION_SAVE_KEYS = {
    'AUTOMATION_EXPLORE': 'settings_explore',
    'AUTOMATION_SURVEY': 'settings_survey',
    'AUTOMATION_ANOMALIES': 'settings_anomalies',
    'AUTOMATION_ASTRAL_RIFTS': 'settings_astral_rifts',
    'AUTOMATION_DIGSITES': 'settings_digsites',
    'AUTOMATION_SEND_GRAVITY_SNARES': 'settings_gravity_snares',
    'AUTOMATION_COMPLETE_SPECIAL_PROJECTS': 'do_special_projects',
    'AUTOMATION_MINING_STATIONS': 'construct_mining_stations',
    'AUTOMATION_RESEARCH_STATIONS': 'construct_research_stations',
    'AUTOMATION_OBSERVATION_POSTS': 'construct_observation_posts',
}


def _automation_settings(s, fleet_id) -> list[str] | None:
    """The options a fleet's automation order runs with now (internal names); None = no automation order."""
    raw = (s._section('fleet') or {}).get(str(int(fleet_id))) or {}
    cur = raw.get('current_order')
    auto = cur.get('automate_fleet_order') if isinstance(cur, dict) else None
    if not isinstance(auto, dict):
        return None
    return [name for name, key in _AUTOMATION_SAVE_KEYS.items() if auto.get(key) == 'yes']


def _read_back_automation(ctx, fleet_id, wanted: list[str], table: dict) -> dict:
    """Compare the settings in a fresh save with the choice. 2254.04: the game took the order and ran other options."""
    short = {v[0]: k for k, v in table.items()}
    now = None
    for i in range(2):              # the command runs in the next frame, paused or not
        if i:
            time.sleep(0.5)
        now = _automation_settings(ctx.snapshot(0), fleet_id)
        if now is not None and set(now) == set(wanted):
            break
    names = None if now is None else [short.get(n, n) for n in now]
    out = {'settings_now': names, 'settings_confirmed': now is not None and set(now) == set(wanted)}
    if out['settings_confirmed']:
        out['read_back_confirmed'] = f'the automation order in the save runs with exactly: {", ".join(names)}'
    elif now is None:
        out['settings_warning'] = 'the save shows no automation order on this fleet after the command: check list_fleets'
    else:
        out['settings_warning'] = (f'the automation runs with {", ".join(names) or "nothing"}, not with the chosen '
                                   f'{", ".join(short.get(n, n) for n in wanted)}: report this to the tool maker')
    return out


@action('list_fleet_automation_options', '舰队自动化可选项（只读）：按船种列出勾选项（科学船 / 建造船）、说明、本机是否可用（DLC）',
        params={})
def _list_fleet_automation_options(ctx) -> dict:
    out = {}
    for cls, opts in _FLEET_AUTOMATION.items():
        out[cls] = [{'option': k, 'internal': v[0], 'what': v[2], 'available': (v[1] is None or actions_diplomacy._dlc_trigger_installed(v[1])),
                     'requires_dlc': v[1]} for k, v in opts.items()]
    return {'options': out, 'note': '开：run_action automate_fleet {fleet_id, options: [..], dry_run}。开了以后舰队原有指令会被自动化接管；'
                                    'off: automate_fleet {fleet_id, off: true} or stop_fleet (the fleet panel Stop button). '
                                    'A move or build appended behind the automation never starts (minister 2247.10.11)'}


@action('automate_fleet', '【会改动游戏】舰队自动化——和舰队面板"自动化"一样（科学船：探索 / 勘测 / 异常…；建造船：自动建采矿站 / 研究站 / 观察站）。'
        '游戏校验不按船种限制勾选项，这里只放行该船种的项。下令后从存档读回实际生效的勾选项（settings_now / settings_confirmed）',
        params={'fleet_id': '我方科学船 / 建造船舰队 ID', 'options': '勾选项列表（list_fleet_automation_options 的 option 名），'
                'options 省略时：科学船 = 探索 + 勘测 + 异常，建造船 = 采矿站 + 研究站', 'dry_run': '只校验，默认 false',
                'force': '舰队还有手动指令 / 排队指令时也照样开（会把它们清掉），默认 false',
                'off': 'true = turn the automation off: the Stop button (stop_fleet), which also drops every queued order'})
def _automate_fleet(ctx, fleet_id, options=None, dry_run: bool = False, force: bool = False, off: bool = False) -> dict:
    if off:
        from .actions_fleets import _stop_fleet
        return _stop_fleet(ctx, fleet_ids=str(int(fleet_id)), dry_run=bool(dry_run))
    s = ctx.snapshot(5)
    own = {str(f['fleet_id']): f for f in s.fleets_of(s.player_country_id(), include_stations=False, _skip_fog=True)}
    f = own.get(str(int(fleet_id)))
    if not f:
        raise ValueError(f'舰队 {fleet_id} 不是我方舰队')
    table = _FLEET_AUTOMATION.get(f.get('class'))
    if not table:
        raise ValueError(f'舰队 {fleet_id} 是 {f.get("class")}，只有科学船 / 建造船能自动化')
    if options is None:
        options = ['explore', 'survey', 'anomalies'] if f.get('class') == 'shipclass_science_ship' else ['mining_stations', 'research_stations']
    if isinstance(options, str):
        options = [x.strip() for x in options.split(',') if x.strip()]
    internal = []
    for o in options:
        key = str(o).lower().replace('automation_', '')
        hit = table.get(key) or next((v for v in table.values() if v[0] == str(o).upper()), None)
        if not hit:
            raise ValueError(f'{f.get("class")} 没有自动化项 {o}；可选：{sorted(table)}')
        if hit[1] and not actions_diplomacy._dlc_trigger_installed(hit[1]):
            raise ValueError(f'{o} 需要未安装的 DLC（{hit[1]}）')
        internal.append(hit[0])
    # Campaign 8 (2200.05, minister): turning on station automation wiped the construction ship's manual station orders
    # (Io / Jupiter) and the automation did not rebuild them. Refuse while manual orders are pending unless force.
    raw = (s._section('fleet') or {}).get(str(int(fleet_id))) or {}
    queued = sum(len(_as_list_any(v)) for v in (raw.get('order') or {}).values()) if isinstance(raw.get('order'), dict) else 0
    cur = str(f.get('order') or '')
    manual = bool(cur) and 'automate' not in cur and cur not in ('none', 'idle')
    if (manual or queued) and not force and not dry_run:
        raise ValueError(f'fleet {fleet_id} still has orders (current: {cur or "none"}, queued: {queued}); turning on automation '
                         'clears them and the automation may not redo them. Let them finish first, or pass force=true')
    r = ctx.pipe().request('automate_fleet', fleet_id=int(fleet_id), options=','.join(internal), dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run), 'options': internal,
           'fleet_class': f.get('class'), 'previous_order': f.get('order')}
    if out['ok'] and not dry_run:
        out.update(_read_back_automation(ctx, fleet_id, internal, table))
    return out


_PA_SETTING_NAMES = {
    'planet_automation_deficit_restriction': '防赤字：会造成赤字时不建',
    'planet_automation_designation_construction': '按规划方向建造区划 / 建筑',
    'planet_automation_upgrade_buildings': '自动升级建筑',
    'planet_automation_amenities': '宜居不足时建宜居设施',
    'planet_automation_rare_resources': '建战略资源建筑',
    'planet_automation_pop_assembly': '建人口组装（机器人等）',
    'planet_automation_housing': '住房不足时建住房',
    'planet_automation_crime': '犯罪高时建治安建筑',
    'planet_automation_clear_blockers': '自动清障碍',
    'planet_automation_biotrophy_management': '（生物营养体，DLC / 特定公民性）',
    'planet_automation_worm': '（虫子事件链）',
    'planet_automation_permanent_employment_center': '（永久雇佣中心，特定公民性）',
    'planet_automation_psi_corps_building': '（灵能军团，特定公民性）',
}


@action('set_planet_automation_setting', '【会改动游戏】星球自动化的单项勾选（Automation Settings 面板每一行：防赤字、按规划方向建造、升级建筑、宜居、住房、犯罪、清障碍…）。'
        '给 planet_id 只动这一颗；sector=true = 同星区（界面 Shift）；all=true = 全国（界面 Ctrl）',
        params={'setting': 'planet_automation_* 键（list_planet_automation 的 automation_settings 里）', 'on': 'true 勾 / false 取消',
                'planet_id': '星球 ID', 'sector': '同星区，默认 false', 'all': '全国，默认 false', 'dry_run': '只校验，默认 false'})
def _set_planet_automation_setting(ctx, setting, on, planet_id=None, sector: bool = False, all: bool = False, dry_run: bool = False) -> dict:  # noqa: A002
    if str(setting) not in _PA_SETTING_NAMES:
        raise ValueError(f'不认识的勾选项 {setting}；可选：{sorted(_PA_SETTING_NAMES)}')
    s = ctx.snapshot(120)
    cols = _our_colonies(s)
    if planet_id is None:
        if not all:
            raise ValueError('给 planet_id，或 all=true')
        pid, _, cid = cols[0]
    else:
        hit = next(((a, b, c) for a, b, c in cols if a == int(planet_id)), None)
        if hit is None:
            raise ValueError(f'星球 {planet_id} 不是我方殖民地')
        pid, _, cid = hit
    on = on if isinstance(on, bool) else str(on).lower() in ('1', 'true', 'yes', 'on')
    scope = 2 if all else (1 if sector else 0)
    r = ctx.pipe().request('planet_automation_setting', colony_id=int(cid), setting=str(setting), on=bool(on), scope=scope,
                           dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run), 'scope': ('colony', 'sector', 'empire')[scope]}
    if out['ok'] and not dry_run:
        import time
        time.sleep(0.6)
        C = ctx.snapshot(0)._section('colony') or {}
        out['now'] = {int(a): str(setting) in _as_list_any(((C.get(c) or {}).get('automation') or {}).get('settings')) for a, _, c in cols}
        meant = [int(a) for a, _, _ in cols] if scope == 2 else [int(pid)]
        if {out['now'].get(p) for p in meant} == {on}:      # `all` is this action's parameter
            out['read_back_confirmed'] = f"read back from the save: {setting} is {'ticked' if on else 'not ticked'} for planet(s) {sorted(meant)}"
    return out


@action('set_automation_resource', '【会改动游戏】星球自动化可以花哪些资源（面板下方 Resources Usage 的勾；**全国设置**，所有开了自动化的星球共用）',
        params={'resource': '资源键（energy / minerals / food / alloys / consumer_goods / 战略资源…；unity / influence 不能勾）',
                'allow': 'true 允许 / false 禁止', 'dry_run': '只校验，默认 false'})
def _set_automation_resource(ctx, resource, allow, dry_run: bool = False) -> dict:
    allow = allow if isinstance(allow, bool) else str(allow).lower() in ('1', 'true', 'yes', 'on')
    r = ctx.pipe().request('automation_resource', resource=str(resource), allow=bool(allow), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run),
            'note': '当前勾选状态存档里没找到对应字段（默认全勾），改完以界面为准'}


@action('list_automation_switches', '帝国全部"自动化"开关一览（只读）：每项现在有没有工具、当前状态（能读到的）、缺的按价值排',
        params={'max_age_s': '快照最大陈旧秒数，默认 120'})
def _list_automation_switches(ctx, max_age_s: float = 120) -> dict:
    s = ctx.snapshot(max_age_s)
    pa = _list_planet_automation(ctx, max_age_s)
    fleets = s.fleets_of(s.player_country_id(), include_stations=False, _skip_fog=True)
    auto_fleets = [{'fleet_id': f['fleet_id'], 'class': f.get('class'), 'order': f.get('order')} for f in fleets
                   if f.get('class') in _FLEET_AUTOMATION]
    have = [
        {'switch': '星球自动化 开 / 关（每颗 / 星区 / 全国）', 'tool': 'set_planet_automation', 'state': {r['planet_id']: r['automation'] for r in pa['colonies']}},
        {'switch': '星球自动化勾选项（防赤字 / 按方向建造 / 升级 / 宜居 / 住房 / 犯罪 / 清障碍…）', 'tool': 'set_planet_automation_setting',
         'state': '见 list_planet_automation 的 automation_settings'},
        {'switch': '星球自动化可用资源（全国）', 'tool': 'set_automation_resource', 'state': '存档里读不到，默认全勾'},
        {'switch': '自动研究（三个领域）', 'tool': 'set_auto_research', 'state': pa['auto_research']},
        {'switch': '舰队自动化：科学船（探索 / 勘测 / 异常 / 特殊项目 / 考古）、建造船（采矿站 / 研究站 / 观察站）', 'tool': 'automate_fleet',
         'state': auto_fleets},
        {'switch': '议会议程（选择；满了游戏自己启动）', 'tool': 'set_agenda', 'state': None},
        {'switch': '每月自动市场交易', 'tool': 'set_monthly_trade', 'state': '见 list_monthly_trades'},
    ]
    missing = [
        {'switch': '星区自动扩张 / 星区设置（sector_edit_view auto_expand）', 'value': '中', 'status': '未做'},
        {'switch': '舰队模板自动补员（fleet_manager reinforce）', 'value': '中', 'status': '未做'},
        {'switch': '谍报行动自动重开（espionage autolaunch_operation）', 'value': '低', 'status': '未做'},
        {'switch': '殖民时自动开自动化（colonize_planet_view automation_toggle）', 'value': '低', 'status': '可用 set_planet_automation 事后开'},
        {'switch': '领袖升级自动选特质（autoselect_traits，游戏设置项）', 'value': '低', 'status': '未做'},
    ]
    return {'have_tools': have, 'missing_by_value': missing,
            'oversight': '自动化开着也要看：growth_report（体检）、watchlist（盯办）、各星球建造队列；自动化只在勾选的资源范围内花钱'}
