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


_OLD_CORE_REFUSAL = ("the loaded bridge core reads only the category default rights, not this species' own entry "
                     "(rights_entry = species_rights): applying would copy the default's other rights onto this species. "
                     "Ask the tool maker for a core reload (2026-12-22, gap 2367.11) before changing this species")


def _send_right(ctx, sid: str, key: str, src: str, current, dry_run: bool) -> dict:
    """The species rights command, with two guards (2026-12-22, gap 2367.11):
    - a species with its own entry (src == 'species_rights') is only changed by a core that reads that entry: its messages
      end in "(own settings)" / "(default settings)"; an older core read the category default only;
    - the core says "already has" while the save shows another value -> readback_conflict warning."""
    pipe = ctx.pipe()
    if src == 'species_rights' and not dry_run:
        probe = pipe.request('set_citizenship', species_id=int(sid), citizenship=key, dry_run=True)
        text = str(probe.get('output') or '')
        if 'settings)' not in text:
            if 'rejected' in text:
                return {'ok': False, 'output': text, 'dry_run': False, 'probe': 'dry run refused, nothing sent'}
            return {'ok': False, 'output': _OLD_CORE_REFUSAL, 'probe_output': text, 'dry_run': False}
        if 'default settings)' in text:
            return {'ok': False, 'output': 'the core read the default rights although the save has an own entry for this '
                    'species; nothing sent', 'probe_output': text, 'dry_run': False}
    r = pipe.request('set_citizenship', species_id=int(sid), citizenship=key, dry_run=bool(dry_run))
    text = str(r.get('output') or '')
    out = {'ok': bool(r.get('game_ok')), 'output': text, 'dry_run': bool(dry_run)}
    if 'already has' in text and current != key:
        out['readback_conflict'] = (f'the core says the species already has {key}, the save shows {current} '
                                    f'(rights_entry {src}). ' + ('An old core reads only the default rights: ask the tool '
                                                                'maker for a core reload.' if 'settings)' not in text else
                                                                'Refresh the snapshot and check again.'))
        out['warnings'] = [out['readback_conflict']]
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
    return {'species': rows, 'note': '改公民身份：run_action set_citizenship {species_id, citizenship: full | limited | purge | …, dry_run}（条件见 list_species_right_options）。'
            'limited（居民）= 该物种不能产生领袖（游戏原文 "can not produce Leaders"）'}


@action('set_citizenship', '【dry_run=false 时会改动游戏】改某物种的公民身份（物种权利界面同款命令，只改这一项）：full（完全公民）/ limited（居民，'
        '不能产生领袖）。游戏命令校验不查权利条件，这里按游戏文件自己查（建国物种不能降为居民、狂热净化者 / 公民服役 / 选择性亲缘 / 排外等）',
        params={'species_id': '物种 ID（list_species_rights 里的）', 'citizenship': 'full / limited / purge / slave / … (citizenship_ prefix optional)',
                'dry_run': '只校验不执行，默认 false', 'max_age_s': '快照最大陈旧秒数，默认 30'})
def _set_citizenship(ctx, species_id, citizenship: str, dry_run: bool = False, max_age_s: float = 30) -> dict:
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    _, c = s.country(me)
    sid = str(int(species_id))
    if sid not in [str(x) for x in _as_list_any(c.get('owned_species_refs'))]:
        raise ValueError(f'物种 {sid} 不在我方（list_species_rights）')
    key = str(citizenship)
    key = key if key.startswith('citizenship_') else 'citizenship_' + key
    defs = _right_defs()['citizenship']
    if key not in defs:
        raise ValueError(f'unknown citizenship type {key}; known: {sorted(defs)}')
    if not defs[key]['dlc_ok']:
        raise ValueError(f'{key} needs a DLC that is not installed: {defs[key]["requires_dlc"]}')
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
    # The game files' own potential / allow (with their fail texts), on top of the hand-written checks below
    # (2026-12-22, gap 2367.11: a lonely hive-mind pop without BioGenesis may only be purged).
    t = _SpeciesTriggers(s, sid)
    pot, allow = t.block(defs[key]['potential']), t.block(defs[key]['allow'])
    if pot is False or allow is False:
        problems.append(f'{"potential" if pot is False else "allow"}: {sorted(set(t.fails)) or "no reason key"}')
    elif key not in ('citizenship_full', 'citizenship_limited') and (pot is None or allow is None):
        problems.append(f'the tool cannot decide the conditions of {key} (triggers {sorted(set(t.unknown))}); '
                        'check the species rights screen')
    if key == 'citizenship_limited':
        if same_species:
            problems.append('same_species_disallowed：建国物种不能降为居民')
        if 'civic_citizen_service' in civics and rights.get('military_service') == 'military_service_full':
            problems.append('yes_service_yes_citizenship：公民服役下，先把该物种兵役改成非完全')
        if 'civic_selective_kinship' in civics and same_class:
            problems.append('selective_kinship_must_citizen')
    elif key == 'citizenship_full':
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
    if rights.get('citizenship') == key:
        return {'ok': True, 'already_in_state': True, 'output': f'species {sid} already has {key} (save, rights_entry {_src})',
                'species_id': int(sid), 'citizenship': key}
    out = _send_right(ctx, sid, key, _src, rights.get('citizenship'), bool(dry_run))
    out.update({'species_id': int(sid), 'citizenship': key, 'previous': rights.get('citizenship')})
    if not out['ok']:
        return out
    if key == 'citizenship_limited':
        warn = ['现任领袖 / 统治者是否被撤换未核实（游戏说明只讲"不能产生领袖"）']
        if {'ethic_egalitarian', 'ethic_fanatic_egalitarian', 'ethic_xenophile', 'ethic_fanatic_xenophile'} & ethics:
            warn.append('我方是平等 / 亲外思潮：给外星物种降权会让相关派系不满、该物种幸福度下降')
        out['warnings'] = out.get('warnings', []) + warn
    return out


# ---------------- 物种权利：生活标准 / 人口控制 / 移民控制 / 兵役 …（2026-12-02，大臣缺口 D） ----------------
# 命令同公民身份（虚表 0x25712c0），核心按键前缀找权利设置里的那一格、在公民身份库前后找该类别的类型库（运行时按首项名字核对）。
# 【已验证 dry-run 2206】人类：living_standard_* 在 +0x18、military_service_ +0x20、population_control_ +0x38、migration_control_ +0x48。
# **游戏校验不查权利类型的 potential / allow**（academic_privilege 要唯物主义，非唯物主义国家也说接受）——这里自己按游戏文件算。
_RIGHT_CATS = {'citizenship': 'citizenship_types', 'living_standard': 'living_standards', 'military_service': 'military_service_types',
               'slavery': 'slavery_types', 'purge': 'purge_types', 'population_control': 'population_controls',
               'migration_control': 'migration_controls', 'colonization_control': 'colonization_controls'}
_RIGHT_DEFS: dict = {}
# Scopes whose body is not species scope: scripted triggers inside them stay as they are (the country evaluator has its own
# hand-written atoms for several country-scope scripted triggers, e.g. country_uses_consumer_goods).
_NON_SPECIES_SCOPES = {'from', 'owner', 'overlord', 'overlord?', 'root', 'prev', 'fromfrom', 'any_owned_planet', 'capital_scope'}
_SPECIES_ATOMS = {'exists', 'has_trait', 'is_robotic_species', 'is_robotic', 'is_same_species', 'species_has_happiness_with_owner',
                  'species_rights_robot_full_rights_check'}
_EXPANSION_CAP = 500


def _expand_scripted(blk, scripted: dict):
    """Copy of a species-scope trigger block with every scripted trigger `name = yes / no` replaced by its body
    (AND = body / NAND = body: `no` means not all of the body), iteratively (no recursion). Parameterised triggers ($X$) and the bodies of country-scope
    blocks stay as they are. 2026-12-22 (gap 2367.11): purge_displacement / citizenship_full need is_lonely_hive_mind_pop,
    is_disconnected_drone_pop and is_disconnected_machine_pop (common/scripted_triggers/00_scripted_triggers.txt)."""
    from .clausewitz import Repeated
    if not isinstance(blk, dict):
        return blk
    root: dict = {}
    stack = [(blk, root)]
    expansions = 0
    while stack:
        src, dst = stack.pop()
        for k, v in src.items():
            if k == '_values':
                dst[k] = v
                continue
            for one in (list(v) if isinstance(v, list) else [v]):
                key, val = k, one
                if (k in scripted and k not in _SPECIES_ATOMS and not (k.startswith('has_') and k.endswith('_dlc'))
                        and isinstance(one, str) and one in ('yes', 'no')
                        and expansions < _EXPANSION_CAP and '$' not in repr(scripted[k])):
                    expansions += 1
                    key, val = ('AND' if one == 'yes' else 'NAND'), scripted[k]
                if isinstance(val, dict) and key not in _NON_SPECIES_SCOPES:
                    new: dict = {}
                    stack.append((val, new))
                    val = new
                if key in dst:
                    cur = dst[key]
                    if not isinstance(cur, Repeated):
                        cur = dst[key] = Repeated([cur])
                    cur.append(val)
                else:
                    dst[key] = val
    return root


def _right_defs() -> dict:
    """{类别: {键: {potential, allow, dlc_ok}}}"""
    if _RIGHT_DEFS:
        return _RIGHT_DEFS
    from . import config
    from .clausewitz import parse_script
    from .events_db import _scripted_triggers
    scripted = _scripted_triggers()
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
                    out[k] = {'potential': _expand_scripted(v.get('potential'), scripted),
                              'allow': _expand_scripted(v.get('allow'), scripted), 'requires_dlc': req or None,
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
        self.unknown: list[str] = []  # trigger names this evaluator could not decide (for 'uncertain')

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
                    r = self.ct.block({k: one})
                    if r is None and not isinstance(one, dict):
                        self.unknown.append(f'from.{k}')
                    items.append(r)
        return actions_government._combine(items, 'AND')

    def atom(self, k, v):
        yes = str(v) == 'yes'
        if k == 'always':
            return yes
        if k == 'exists':
            return True
        if k == 'has_trait':
            return str(v) in self.traits
        if k in ('is_robotic_species', 'is_robotic'):
            return self.robotic == yes
        if k == 'species_has_happiness_with_owner':
            # organic species have happiness; robots only with the right policies (not modelled)
            return (not self.robotic) if str(v) == 'from' and not self.robotic else None
        if k.startswith('has_') and k.endswith('_dlc'):
            return self.ct.atom(k, v)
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
        self.unknown.append(k)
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
                    ifs = one if isinstance(one, list) else [one]
                    elifs = blk.get('else_if')
                    elifs = list(elifs) if isinstance(elifs, list) else ([] if elifs is None else [elifs])
                    els = blk.get('else')
                    if len(ifs) > 1 and (elifs or els is not None):
                        items.append(None)  # several chains in one block: the parsed dict lost their order
                        continue
                    for first in ifs:
                        chain = [first] + (elifs if len(ifs) == 1 else [])
                        res = True if els is None or len(ifs) > 1 else self.block(els, 'AND')
                        for branch in chain:
                            lim = self.block(branch.get('limit'), 'AND') if isinstance(branch, dict) else None
                            if lim is None:
                                res = None
                                break
                            if lim:
                                res = self.block({x: y for x, y in branch.items() if x != 'limit'}, 'AND')
                                break
                        items.append(res)
                elif k in ('else', 'else_if'):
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
        ok, blocked, unsure, unknown = [], [], [], {}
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
                unknown[k] = sorted(set(t.unknown)) or None
            else:
                ok.append(k)
        out[cat] = {'current': cur, 'allowed': ok, 'blocked': blocked, 'uncertain': unsure, 'uncertain_triggers': unknown}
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
    _, src = _rights_of(c, sid)
    out = _send_right(ctx, sid, key, src, t.rights.get(cat), bool(dry_run))
    out.update({'category': cat, 'from': t.rights.get(cat)})
    return out
