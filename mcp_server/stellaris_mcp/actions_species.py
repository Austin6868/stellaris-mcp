"""Species rights: citizenship, living standards and the other rights categories.

Split out of actions_registry.py (2026-12-02); see actions_registry.py for how the parts are loaded."""
from __future__ import annotations

from . import actions_diplomacy, actions_government
from .actions_core import _as_list_any, _dlc_requirements, _f_int, _leader_pool, action


# ---------------- 物种权利（物种权利界面） ----------------
# 存档：country.modules.standard_species_rights_module = {default, primary, built_species, species_rights: [..]}，每条 {species_index,
# citizenship, living_standard, military_service, slavery, purge, …, last_changed_*}；没有单独条目的物种用 default。
# 游戏的命令校验【不查】权利类型的 potential / allow（界面把关），所以下面自己查公民身份 full / limited 两种的条件
# （common/species_rights/citizenship_types/00_citizenship_types.txt，4.6）。limited 的界面说明："the species can not produce Leaders"。
_RIGHT_KEYS = ('citizenship', 'living_standard', 'military_service', 'slavery', 'purge', 'population_control',
               'colonization_control', 'migration_control', 'subspecies_integration')


def _rights_of(c: dict, species_id: str) -> tuple[dict, str]:
    m = ((c.get('modules') or {}).get('standard_species_rights_module') or {})
    for k in ('primary', 'built_species'):
        e = m.get(k)
        if isinstance(e, dict) and str(e.get('species_index')) == species_id:
            return e, k
    for e in _as_list_any(m.get('species_rights')):
        if isinstance(e, dict) and str(e.get('species_index')) == species_id:
            return e, 'species_rights'
    return (m.get('default') or {}), 'default'


def _species_pops(s, me: str) -> dict:
    # pop_groups.<id>.planet 是殖民地（colony）ID，不是星球 ID
    planets = (s._section('planets').get('planet') or {})
    c2p = s._colony_to_planet()
    out = {}
    for g in (s._section('pop_groups') or {}).values():
        if isinstance(g, dict) and str((planets.get(str(c2p.get(str(g.get('planet'))))) or {}).get('owner')) == me:
            sp = str((g.get('key') or {}).get('species'))
            out[sp] = out.get(sp, 0) + (_f_int(g.get('size')) or 0)
    return out


@action('list_species_rights', '我方各物种（只读）：名字、类别、特质、人口（游戏内部数值）、当前权利（公民身份 / 生活标准 / 兵役 …）、'
        '是否建国物种、该物种的领袖数和是否统治者物种',
        params={'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_species_rights(ctx, max_age_s: float = 60) -> dict:
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    _, c = s.country(me)
    sp_db = s._section('species_db')
    pops = _species_pops(s, me)
    mine, _ = _leader_pool(s)
    ruler = (s._section('leaders').get(str(c.get('ruler'))) or {})
    rows = []
    for sid in [str(x) for x in _as_list_any(c.get('owned_species_refs'))]:
        sp = sp_db.get(sid) or {}
        rights, src = _rights_of(c, sid)
        rows.append({'species_id': int(sid), 'name': render(sp.get('name')), 'class': sp.get('class'),
                     'traits': _as_list_any((sp.get('traits') or {}).get('trait')),
                     'pops_internal': pops.get(sid, 0), 'founder': sid == str(c.get('founder_species_ref')),
                     'rights': {k: rights.get(k) for k in _RIGHT_KEYS}, 'rights_entry': src,
                     'leaders': sum(1 for l in mine.values() if str(l.get('species')) == sid),
                     'ruler_species': str(ruler.get('species')) == sid})
    rows.sort(key=lambda r: -r['pops_internal'])
    return {'species': rows, 'note': '改公民身份：run_action set_citizenship {species_id, citizenship: full | limited, dry_run}。'
            'limited（居民）= 该物种不能产生领袖（游戏原文 "can not produce Leaders"）'}


@action('set_citizenship', '【dry_run=false 时会改动游戏】改某物种的公民身份（物种权利界面同款命令，只改这一项）：full（完全公民）/ limited（居民，'
        '不能产生领袖）。游戏命令校验不查权利条件，这里按游戏文件自己查（建国物种不能降为居民、狂热净化者 / 公民服役 / 选择性亲缘 / 排外等）',
        params={'species_id': '物种 ID（list_species_rights 里的）', 'citizenship': 'full / limited',
                'dry_run': '只校验不执行，默认 false', 'max_age_s': '快照最大陈旧秒数，默认 30'})
def _set_citizenship(ctx, species_id, citizenship: str, dry_run: bool = False, max_age_s: float = 30) -> dict:
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    _, c = s.country(me)
    sid = str(int(species_id))
    if sid not in [str(x) for x in _as_list_any(c.get('owned_species_refs'))]:
        raise ValueError(f'物种 {sid} 不在我方（list_species_rights）')
    key = {'full': 'citizenship_full', 'limited': 'citizenship_limited'}.get(str(citizenship))
    if not key:
        raise ValueError('citizenship 只支持 full / limited（其他类型的条件还没核对）')
    sp_db = s._section('species_db')
    sp = sp_db.get(sid) or {}
    founder = str(c.get('founder_species_ref'))
    fsp = sp_db.get(founder) or {}
    traits = set(_as_list_any((sp.get('traits') or {}).get('trait')))
    gov = c.get('government') or {}
    civics = set(_as_list_any(gov.get('civics')))
    ethics = set(_as_list_any((c.get('ethos') or {}).get('ethics')))
    rights, _src = _rights_of(c, sid)
    same_species = sid == founder or str(sp.get('base_ref')) == founder or str(fsp.get('base_ref')) == sid
    same_class = sp.get('class') == fsp.get('class')
    problems = []
    if gov.get('authority') in ('auth_hive_mind', 'auth_machine_intelligence'):
        problems.append('蜂巢 / 机械国家不适用')
    if any(t.startswith('trait_presapient') for t in traits) or 'trait_wilderness' in traits:
        problems.append('前智慧 / 荒野物种')
    if 'civic_fanatic_purifiers' in civics and not same_species:
        problems.append('FANATIC_PURIFIERS_MUST_PURIFY')
    if key == 'citizenship_limited':
        if same_species:
            problems.append('same_species_disallowed：建国物种不能降为居民')
        if 'civic_citizen_service' in civics and rights.get('military_service') == 'military_service_full':
            problems.append('yes_service_yes_citizenship：公民服役下，先把该物种兵役改成非完全')
        if 'civic_selective_kinship' in civics and same_class:
            problems.append('selective_kinship_must_citizen')
    else:
        if ({'ethic_xenophobe', 'ethic_fanatic_xenophobe'} & ethics) and not same_species and \
                not ('civic_selective_kinship' in civics and same_class):
            problems.append('too_alien（排外）')
        if 'civic_selective_kinship' in civics and not same_class:
            problems.append('wrong_species_class')
        if 'civic_citizen_service' in civics and rights.get('military_service') != 'military_service_full':
            problems.append('no_service_no_citizenship')
        if {'trait_mechanical', 'trait_machine_unit'} & traits:
            problems.append('ROBOTS_NO_RIGHTS（机器人要 AI 完全权利政策，这里不处理）')
    if problems:
        return {'ok': False, 'output': '条件不满足：' + '；'.join(problems), 'species_id': int(sid), 'citizenship': key}
    r = ctx.pipe().request('set_citizenship', species_id=int(sid), citizenship=key, dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'species_id': int(sid), 'citizenship': key,
           'previous': rights.get('citizenship'), 'dry_run': bool(dry_run)}
    if key == 'citizenship_limited':
        warn = ['现任领袖 / 统治者是否被撤换未核实（游戏说明只讲"不能产生领袖"）']
        if {'ethic_egalitarian', 'ethic_fanatic_egalitarian', 'ethic_xenophile', 'ethic_fanatic_xenophile'} & ethics:
            warn.append('我方是平等 / 亲外思潮：给外星物种降权会让相关派系不满、该物种幸福度下降')
        out['warnings'] = warn
    return out


# ---------------- 物种权利：生活标准 / 人口控制 / 移民控制 / 兵役 …（2026-12-02，大臣缺口 D） ----------------
# 命令同公民身份（虚表 0x25712c0），核心按键前缀找权利设置里的那一格、在公民身份库前后找该类别的类型库（运行时按首项名字核对）。
# 【已验证 dry-run 2206】人类：living_standard_* 在 +0x18、military_service_ +0x20、population_control_ +0x38、migration_control_ +0x48。
# **游戏校验不查权利类型的 potential / allow**（academic_privilege 要唯物主义，非唯物主义国家也说接受）——这里自己按游戏文件算。
_RIGHT_CATS = {'citizenship': 'citizenship_types', 'living_standard': 'living_standards', 'military_service': 'military_service_types',
               'slavery': 'slavery_types', 'purge': 'purge_types', 'population_control': 'population_controls',
               'migration_control': 'migration_controls', 'colonization_control': 'colonization_controls'}
_RIGHT_DEFS: dict = {}


def _right_defs() -> dict:
    """{类别: {键: {potential, allow, dlc_ok}}}"""
    if _RIGHT_DEFS:
        return _RIGHT_DEFS
    from . import config
    from .clausewitz import parse_script
    base = config.GAME_DIR / 'common' / 'species_rights'
    for cat, folder in _RIGHT_CATS.items():
        out = {}
        for f in sorted((base / folder).glob('*.txt')):
            try:
                d = parse_script(f.read_bytes())
            except Exception:  # noqa: BLE001
                continue
            for k, v in (d.items() if isinstance(d, dict) else []):
                if isinstance(v, dict) and str(k).startswith(cat + '_'):
                    req = _dlc_requirements(v.get('potential')) + _dlc_requirements(v.get('allow'))
                    out[k] = {'potential': v.get('potential'), 'allow': v.get('allow'), 'requires_dlc': req or None,
                              'dlc_ok': all(actions_diplomacy._dlc_trigger_installed(t) for t in req)}
        _RIGHT_DEFS[cat] = out
    return _RIGHT_DEFS


class _SpeciesTriggers:
    """物种作用域（from = 本国）的权利条件求值：True / False / None（看不懂）。fail_text 收集到 self.fails。"""

    def __init__(self, s, species_id):
        _, c = s.country(None)
        self.s, self.c = s, c
        self.sid = str(species_id)
        sp_db = s._section('species_db') or {}
        self.sp = sp_db.get(self.sid) or {}
        self.traits = set(_as_list_any((self.sp.get('traits') or {}).get('trait')))
        founder = str(c.get('founder_species_ref'))
        fsp = sp_db.get(founder) or {}
        self.same_species = self.sid == founder or str(self.sp.get('base_ref')) == founder or str(fsp.get('base_ref')) == self.sid
        self.robotic = self.sp.get('class') in ('ROBOT', 'MACHINE') or 'trait_mechanical' in self.traits or 'trait_machine_unit' in self.traits
        self.rights, _ = _rights_of(c, self.sid)
        self.ct = actions_government._CountryTriggers(s)
        self.policy_flags = set(_as_list_any(c.get('policy_flags')))
        self.civics = set(_as_list_any((c.get('government') or {}).get('civics')))
        self.fails = []

    def country(self, blk):
        """from = { … }：国家作用域。"""
        if not isinstance(blk, dict):
            return None
        items = []
        for k, v in blk.items():
            for one in (v if isinstance(v, list) else [v]):
                if k == 'has_policy_flag':
                    items.append(str(one) in self.policy_flags)
                elif k == 'is_worker_coop_empire':
                    items.append(('civic_worker_coop' in self.civics) == (str(one) == 'yes'))
                elif k in ('is_genocidal_infernal',):
                    items.append(str(one) != 'yes')  # 本机没有 Infernals DLC
                elif k in ('AND', 'OR', 'NOR', 'NAND', 'NOT'):
                    r = self.country(one)
                    items.append(r if k == 'AND' else (None if r is None else (not r) if k == 'NOT' else r) if k != 'OR' else r)
                    if k in ('OR', 'NOR', 'NAND'):
                        sub = [self.country({kk: vv}) for kk, vv in one.items()] if isinstance(one, dict) else [None]
                        items[-1] = actions_government._combine(sub, k)
                else:
                    items.append(self.ct.block({k: one}))
        return actions_government._combine(items, 'AND')

    def atom(self, k, v):
        yes = str(v) == 'yes'
        if k == 'exists':
            return True
        if k == 'has_trait':
            return str(v) in self.traits
        if k == 'is_robotic_species':
            return self.robotic == yes
        if k in ('is_cruise_passenger', 'is_shackled_robot_species_rights', 'has_resource_slavery_type'):
            return (False if not self.robotic or k != 'is_shackled_robot_species_rights' else None) == yes if not self.robotic else None
        if k == 'is_same_species':
            return self.same_species if str(v) == 'from' else None
        if k in ('has_citizenship_type', 'has_purge_type', 'has_slavery_type', 'has_living_standard', 'has_military_service_type'):
            if not isinstance(v, dict) or str(v.get('country')) != 'from':
                return None
            cat = {'has_citizenship_type': 'citizenship', 'has_purge_type': 'purge', 'has_slavery_type': 'slavery',
                   'has_living_standard': 'living_standard', 'has_military_service_type': 'military_service'}[k]
            return self.rights.get(cat) == str(v.get('type'))
        if k == 'species_rights_robot_full_rights_check':
            return None if self.robotic else (not yes)
        return None

    def block(self, blk, mode='AND'):
        if blk is None:
            return True
        if isinstance(blk, list):
            return actions_government._combine([self.block(x, 'AND') for x in blk], mode)
        if not isinstance(blk, dict):
            return None
        items = []
        keys = list(blk.items())
        i = 0
        while i < len(keys):
            k, v = keys[i]
            for one in (v if isinstance(v, list) and k not in ('if',) else [v]):
                if k in ('AND', 'OR', 'NOR', 'NAND'):
                    items.append(self.block(one, k))
                elif k == 'NOT':
                    r = self.block(one, 'AND')
                    items.append(None if r is None else not r)
                elif k in ('hidden_trigger',):
                    items.append(self.block(one, 'AND'))
                elif k == 'custom_tooltip':
                    body = {x: y for x, y in one.items() if x not in ('fail_text', 'success_text', 'text')} if isinstance(one, dict) else None
                    r = self.block(body, 'AND') if body is not None else None
                    if r is False and isinstance(one, dict) and one.get('fail_text'):
                        self.fails.append(str(one['fail_text']))
                    items.append(r)
                elif k == 'from':
                    items.append(self.country(one))
                elif k == 'if':
                    for branch in (one if isinstance(one, list) else [one]):
                        lim = self.block((branch or {}).get('limit'), 'AND') if isinstance(branch, dict) else None
                        rest = {x: y for x, y in branch.items() if x != 'limit'} if isinstance(branch, dict) else {}
                        els = dict(keys).get('else')
                        if lim is True:
                            items.append(self.block(rest, 'AND'))
                        elif lim is False:
                            items.append(self.block(els, 'AND') if els is not None else True)
                        else:
                            items.append(None)
                elif k == 'else':
                    pass  # 和 if 一起处理
                else:
                    items.append(self.atom(k, one))
            i += 1
        return actions_government._combine(items, mode)


@action('list_species_right_options', '物种权利选项（只读）：某物种每一类权利（生活标准 living_standard、兵役、人口控制、移民控制、殖民控制、'
        '公民身份…）的当前值和按游戏文件条件算出的可选项（不可选的带游戏的失败原因键）。默认建国物种',
        params={'species_id': '物种 ID（list_species_rights 里的），默认建国物种', 'category': '只看一类（如 living_standard），可选',
                'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_species_right_options(ctx, species_id=None, category=None, max_age_s: float = 60) -> dict:
    s = ctx.snapshot(max_age_s)
    _, c = s.country(None)
    sid = str(species_id if species_id is not None else c.get('founder_species_ref'))
    if sid not in [str(x) for x in _as_list_any(c.get('owned_species_refs'))]:
        raise ValueError(f'物种 {sid} 不在我方（list_species_rights）')
    out = {}
    for cat, defs in _right_defs().items():
        if category and cat != category:
            continue
        tr = _SpeciesTriggers(s, sid)
        cur = tr.rights.get(cat)
        ok, blocked, unsure = [], [], []
        for k, d in defs.items():
            if not d['dlc_ok']:
                continue
            t = _SpeciesTriggers(s, sid)
            pot = t.block(d['potential'])
            if pot is False:
                continue
            allow = t.block(d['allow'])
            if allow is False:
                blocked.append({'key': k, 'why': sorted(set(t.fails)) or None})
            elif pot is None or allow is None:
                unsure.append(k)
            else:
                ok.append(k)
        out[cat] = {'current': cur, 'allowed': ok, 'blocked': blocked, 'uncertain': unsure}
    return {'species_id': int(sid), 'rights': out,
            'note': '改：run_action set_species_right {species_id, right: 类型键, dry_run}。只放行 allowed 里的（游戏命令校验不查条件）。'
                    'uncertain = 条件里有工具看不懂的触发器，先在物种权利界面看'}


@action('set_species_right', '【会改动游戏】改某物种的一项权利（生活标准 / 兵役 / 人口控制 / 移民控制 / 殖民控制 / 公民身份…）——物种权利界面同款命令，只改这一项。'
        '游戏命令校验不查条件，这里按游戏文件算，只放行条件满足的',
        params={'species_id': '物种 ID', 'right': '类型键（list_species_right_options 的 allowed 里，如 living_standard_utopian）',
                'dry_run': '只校验，默认 false'})
def _set_species_right(ctx, species_id, right, dry_run: bool = False) -> dict:
    s = ctx.snapshot(30)
    _, c = s.country(None)
    sid = str(int(species_id))
    if sid not in [str(x) for x in _as_list_any(c.get('owned_species_refs'))]:
        raise ValueError(f'物种 {sid} 不在我方')
    key = str(right)
    cat = next((x for x in _RIGHT_CATS if key.startswith(x + '_')), None)
    if cat is None or key not in _right_defs()[cat]:
        raise ValueError(f'不认识的权利类型 {key}')
    if cat == 'citizenship':
        raise ValueError('公民身份用 set_citizenship（那边有更细的检查）')
    d = _right_defs()[cat][key]
    if not d['dlc_ok']:
        raise ValueError(f'{key} 需要未安装的 DLC：{d["requires_dlc"]}')
    t = _SpeciesTriggers(s, sid)
    if t.rights.get(cat) == key:
        raise ValueError(f'物种 {sid} 已经是 {key}')
    pot, allow = t.block(d['potential']), t.block(d['allow'])
    if pot is False or allow is False:
        raise ValueError(f'{key} 不满足条件（{"potential" if pot is False else "allow"}）：{sorted(set(t.fails)) or "无原因键"}')
    if pot is None or allow is None:
        raise ValueError(f'{key} 的条件工具判断不了，先在物种权利界面核对')
    r = ctx.pipe().request('set_citizenship', species_id=int(sid), citizenship=key, dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run), 'category': cat, 'from': t.rights.get(cat)}
