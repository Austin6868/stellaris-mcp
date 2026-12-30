"""Federation laws: list_federation_laws (read + the game's own dry-run verdict per law) and set_federation_law (proposes a law
vote, like the federation screen's law buttons).

Native op `federation_law` {law, leader_country, dry_run}: action_vote_for_federation_law (id 0x4135), +0x20 = us, +0x24 = the
federation leader, +0x50 = the law (docs/re_notes.md "Federation law proposals"). A real send starts a vote among the members;
the save shows the new law only when the vote passes.
"""
from __future__ import annotations

from . import actions_diplomacy, actions_war
from .actions_core import _as_list_any, action

_FED_LAW_DEFS: dict = {}
_FED_LEVELS: dict = {}
_LEVEL_KEYS = ('experience', 'level', 'level_starts_at', 'experience_above_level_loss', 'next_level_at', 'experience_to_next_level', 'max_level')


def _fed_num(v, local: dict):
    if isinstance(v, str) and v.startswith('@'):
        v = local.get(v)
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _fed_law_defs() -> dict:
    """{'categories': {cat: {'laws': [...], 'centralization': bool, 'potential': block}}, 'laws': {law: {...}}} from
    common/federation_law_categories and common/federation_laws."""
    if _FED_LAW_DEFS:
        return _FED_LAW_DEFS
    from . import config
    from .clausewitz import parse_script
    cats, laws = {}, {}
    for f in sorted((config.GAME_DIR / 'common' / 'federation_law_categories').glob('*.txt')):
        try:
            d = parse_script(f.read_bytes())
        except Exception:  # noqa: BLE001
            continue
        for k, v in (d.items() if isinstance(d, dict) else []):
            if isinstance(v, dict) and not str(k).startswith('@'):
                ls = v.get('laws')
                ls = ls if isinstance(ls, list) else (list(ls) if isinstance(ls, dict) else [ls] if ls else [])
                cats[str(k)] = {'laws': [str(x) for x in ls if isinstance(x, str)], 'centralization': str(v.get('centralization')) == 'yes',
                                'potential': v.get('potential')}
    for f in sorted((config.GAME_DIR / 'common' / 'federation_laws').glob('*.txt')):
        try:
            d = parse_script(f.read_bytes())
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(d, dict):
            continue
        local = {k: v for k, v in d.items() if isinstance(k, str) and k.startswith('@')}
        for k, v in d.items():
            if not isinstance(v, dict) or str(k).startswith('@'):
                continue
            rc = v.get('required_centralization')
            enact = v.get('on_enact') if isinstance(v.get('on_enact'), dict) else {}
            cd_mod, cd_days = None, None
            for am in _as_list_any(enact.get('add_modifier')) + [x.get('add_modifier') for x in _as_list_any(enact.get('if'))
                                                                if isinstance(x, dict) and x.get('add_modifier')]:
                for m in _as_list_any(am):
                    if isinstance(m, dict) and str(m.get('modifier', '')).endswith('_cooldown'):
                        cd_mod, cd_days = str(m['modifier']), _fed_num(m.get('days'), local)
            laws[str(k)] = {'potential': v.get('potential'),
                            'required_centralization': _fed_num(rc.get('base') if isinstance(rc, dict) else rc, local),
                            'unlocks_centralization': _fed_num(v.get('unlocks_centralization'), local),
                            'cohesion_growth': _fed_num(v.get('cohesion_growth'), local),
                            'enact_cohesion': _fed_num(enact.get('add_cohesion'), local),
                            'cooldown_modifier': cd_mod, 'cooldown_days': cd_days,
                            'file': f.name}
    _FED_LAW_DEFS.update({'categories': cats, 'laws': laws})
    return _FED_LAW_DEFS


def _dlc_ok(name: str) -> bool:
    w = str(name).lower().replace("'", '').replace(' ', '_')
    return any(w in x or x.endswith(w) for x in actions_diplomacy._installed_dlc_folders())


def _atom(k: str, v, fed: dict) -> bool | None:
    """One trigger in a federation scope; None = this tool cannot evaluate it."""
    laws = set(((fed.get('federation_progression') or {}).get('laws') or {}).values())
    ftype = str((fed.get('federation_progression') or {}).get('federation_type') or '')
    yes = str(v) != 'no'
    if k == 'host_has_dlc':
        return _dlc_ok(v)
    if k == 'has_federation_type':
        return ftype == str(v)
    if k == 'has_federation_law':
        return str(v) in laws
    if k == 'has_any_federation_law_in_category':
        return yes
    return None


def _block_ok(block, fed: dict) -> bool | None:
    """AND of a potential block, with one level of NOT / OR / AND / NOR (iterative, no recursion). None = not evaluable."""
    if not block:
        return True
    unknown = False
    for k, v in (block.items() if isinstance(block, dict) else []):
        for item in _as_list_any(v) if k in ('NOT', 'OR', 'AND', 'NOR') else [v]:
            if k in ('NOT', 'OR', 'AND', 'NOR'):
                vals = [_atom(a, b, fed) for a, bs in (item.items() if isinstance(item, dict) else []) for b in _as_list_any(bs)]
                if any(x is None for x in vals):
                    unknown = True
                    continue
                r = {'NOT': not any(vals), 'NOR': not any(vals), 'OR': any(vals), 'AND': all(vals)}[k]
            else:
                r = _atom(k, item, fed)
                if r is None:
                    unknown = True
                    continue
            if not r:
                return False
    return None if unknown else True


def _hidden_why(block, fed: dict) -> str:
    """Why a law's potential fails: a missing DLC first (the UI does not show the law at all), else the failing trigger."""
    for k, v in (block.items() if isinstance(block, dict) else []):
        for item in _as_list_any(v):
            if k == 'host_has_dlc' and not _dlc_ok(item):
                return f'needs the {item} DLC (not installed): the federation screen does not offer it'
    return 'its potential fails for this federation (type or other laws): the federation screen does not offer it'


def law_alternatives(fed: dict, category: str) -> list | None:
    """The laws of a category, other than the current one, whose potential does not fail for this federation (what the federation
    screen offers). None = the game files could not be read."""
    try:
        defs = _fed_law_defs()
    except Exception:  # noqa: BLE001 - a hint must not break declare_war
        return None
    cd = defs.get('categories', {}).get(category)
    if not cd:
        return None
    cur = str(((fed.get('federation_progression') or {}).get('laws') or {}).get(category) or '')
    return [x for x in cd['laws'] if x != cur and _block_ok((defs['laws'].get(x) or {}).get('potential'), fed) is not False]


def _our_federation(s) -> tuple[str, dict | None, str]:
    me, c = s.country(None)
    fid = c.get('federation')
    fed = (s._section('federation') or {}).get(str(fid)) if fid is not None else None
    return (str(fid) if fid is not None else None), (fed if isinstance(fed, dict) else None), str(me)


def _cooldowns(fed: dict) -> dict:
    """{modifier: days left} from the federation's timed modifiers."""
    fp = fed.get('federation_progression') or {}
    out = {}
    for src in (fp.get('timed_modifier'), fed.get('timed_modifier')):
        for it in _as_list_any((src or {}).get('items') if isinstance(src, dict) else None):
            if isinstance(it, dict) and it.get('modifier'):
                try:
                    out[str(it['modifier'])] = int(float(it.get('days')))
                except (TypeError, ValueError):
                    pass
    return out


def _fed_level_starts(ftype: str) -> list[float]:
    """[0, 1200, 3600, ...]: the experience at which level 1, 2, 3 ... of this federation type starts. The file gives each level's
    own span ("experience until next rank"); the save's experience is cumulative (docs/re_notes.md 2326.02). [] = not readable."""
    if not _FED_LEVELS:
        from . import config
        from .clausewitz import parse_script
        for f in sorted((config.GAME_DIR / 'common' / 'federation_types').glob('*.txt')):
            try:
                d = parse_script(f.read_bytes())
            except Exception:  # noqa: BLE001
                continue
            local = {k: v for k, v in (d.items() if isinstance(d, dict) else []) if isinstance(k, str) and k.startswith('@')}
            for k, v in (d.items() if isinstance(d, dict) else []):
                lv = v.get('levels') if isinstance(v, dict) else None
                if not isinstance(lv, dict):
                    continue
                starts, n = [0.0], 1
                while isinstance(lv.get(f'level_{n}'), dict):
                    span = _fed_num(lv[f'level_{n}'].get('experience'), local)
                    if span is None or f'level_{n + 1}' not in lv:
                        break
                    starts.append(starts[-1] + span)
                    n += 1
                _FED_LEVELS[str(k)] = starts
    return _FED_LEVELS.get(str(ftype)) or []


def federation_state(s) -> dict | None:
    """Our federation's cohesion, experience, level and our own representative; None = we are in no federation."""
    fid, fed, me = _our_federation(s)
    if fed is None:
        return None
    fp = fed.get('federation_progression') or {}
    num = lambda k: _fed_num(fp.get(k), {})  # noqa: E731
    xp, level = num('experience'), num('levels')
    full = me in {str(m) for m in _as_list_any(fed.get('members'))}
    out = {'in_federation': True, 'federation_id': fid, 'federation': actions_war._plain_name(fed.get('name')),
           'federation_type': fp.get('federation_type'), 'full_member': full, 'we_are_president': str(fed.get('leader')) == me,
           'cohesion': num('cohesion'), 'experience': xp, 'level': int(level) if level is not None else None}
    starts = _fed_level_starts(fp.get('federation_type'))
    if xp is not None and level is not None and 1 <= int(level) <= len(starts):
        n = int(level)
        out['level_starts_at'] = starts[n - 1]
        if n > 1:
            out['experience_above_level_loss'] = round(xp - starts[n - 1], 1)
        if n < len(starts):
            out['next_level_at'] = starts[n]
            out['experience_to_next_level'] = round(starts[n] - xp, 1)
        else:
            out['max_level'] = True
    if full:
        # only OUR leaders: another member's representative stands in the same federation
        _, c = s.country(None)
        owned = {str(x) for x in _as_list_any(c.get('owned_leaders'))}
        rep = None
        for lid, l in (s._section('leaders') or {}).items():
            loc = l.get('location') if isinstance(l, dict) and str(lid) in owned else None
            if isinstance(loc, dict) and loc.get('type') == 'federation' and str(loc.get('id')) == fid:
                rep = {'leader_id': int(lid), 'name': s._leader_name(str(lid)), 'level': l.get('level')}
                break
        out['representative'] = rep
        out['representative_vacant'] = rep is None
    return out


@action('federation_status', 'Our federation (read-only): cohesion, experience, level, experience to the next level and above the loss '
        'of this one, and our representative (representative_vacant = nobody holds the post: assign_leader {leader_id, federation: true})',
        params={'max_age_s': 'oldest snapshot accepted, seconds, default 60'})
def _federation_status(ctx, max_age_s: float = 60) -> dict:
    s = ctx.snapshot(max_age_s)
    r = federation_state(s)
    if r is None:
        return {'in_federation': False, 'snapshot_date': getattr(s, 'date', None)}
    r['snapshot_date'] = getattr(s, 'date', None)
    r['note'] = ('experience is cumulative; negative cohesion lowers it every month. The save has no monthly cohesion change: '
                 'compare two dates (tick.py does). Perks of a lost level run on for a few months.')
    return r


@action('list_federation_laws', '我方联邦的法律（只读）：每个类别的现行法律、可选法律（游戏逐个干跑校验，带被拒原因原话）、'
        '集权要求、改法冷却剩余天数、颁布扣的凝聚力',
        params={'category': '只看一个类别（如 law_category_war_declaration_vote），默认全部'})
def _list_federation_laws(ctx, category: str | None = None) -> dict:
    s = ctx.snapshot(120)
    fid, fed, me = _our_federation(s)
    if fed is None:
        raise ValueError('we are not in a federation')
    defs = _fed_law_defs()
    if not defs.get('laws'):
        raise ValueError('could not read common/federation_laws from the game folder')
    fp = fed.get('federation_progression') or {}
    cur = {str(k): str(v) for k, v in (fp.get('laws') or {}).items()}
    centr = (defs['laws'].get(cur.get('law_category_centralization', '')) or {}).get('unlocks_centralization')
    cds = _cooldowns(fed)
    leader = str(fed.get('leader')) if fed.get('leader') is not None else None
    pipe = ctx.pipe()
    native = True
    cats = []
    for cat, cd in defs['categories'].items():
        if category and cat != category:
            continue
        if cat not in cur and _block_ok(cd['potential'], fed) is False:
            continue
        options, hidden = [], []
        for law in cd['laws']:
            ld = defs['laws'].get(law) or {}
            pot = _block_ok(ld.get('potential'), fed)
            if pot is False and law != cur.get(cat):
                hidden.append({'law': law, 'why': _hidden_why(ld.get('potential'), fed)})
                continue
            row = {'law': law, 'current': law == cur.get(cat)}
            if ld.get('required_centralization'):
                row['required_centralization'] = ld['required_centralization']
                if centr is not None and centr < ld['required_centralization']:
                    row['centralization_too_low'] = True
            for k in ('cohesion_growth', 'enact_cohesion', 'unlocks_centralization'):
                if ld.get(k) is not None:
                    row[k] = ld[k]
            if pot is None:
                row['potential_unchecked'] = True
            if not row['current'] and native and leader is not None:
                try:
                    r = pipe.request('federation_law', law=law, leader_country=int(leader), dry_run=True)
                except Exception as e:  # noqa: BLE001 - an old core has no such op
                    r = {'error': f'{type(e).__name__}: {e}'}
                if r.get('error') or r.get('game_ok') is None:
                    native = False
                else:
                    row['can_propose'] = bool(r.get('game_ok'))
                    if not r.get('game_ok'):
                        row['refused'] = str(r.get('output') or '').replace('game rejected the law proposal: ', '')
            options.append(row)
        cool = next((ld.get('cooldown_modifier') for ld in (defs['laws'].get(x) or {} for x in cd['laws']) if ld.get('cooldown_modifier')), None)
        crow = {'category': cat, 'current': cur.get(cat), 'options': options}
        if hidden:
            crow['not_offered'] = hidden
        if cool:
            crow['cooldown_modifier'] = cool
            days = next((ld['cooldown_days'] for ld in (defs['laws'].get(x) or {} for x in cd['laws']) if ld.get('cooldown_days')), None)
            if days:
                crow['cooldown_after_change_days'] = int(days)
            if cool in cds:
                crow['law_change_cooldown_days_left'] = cds[cool]
        cats.append(crow)
    if category and not cats:
        raise ValueError(f'unknown or unavailable law category {category!r}; known: {", ".join(defs["categories"])}')
    out = {'federation_id': fid, 'federation': actions_war._plain_name(fed.get('name')),
           'federation_type': fp.get('federation_type'), 'cohesion': fp.get('cohesion'),
           **{k: v for k, v in (federation_state(s) or {}).items() if k in _LEVEL_KEYS}, 'centralization': centr,
           'we_are_president': leader == me, 'leader_country': int(leader) if leader is not None else None,
           'members': [int(m) for m in _as_list_any(fed.get('members'))], 'categories': cats,
           'note': 'can_propose / refused = the game\'s own check of a proposal (dry run); the members still vote on it. '
                   'Propose: run_action set_federation_law {law}. enact_cohesion = cohesion the federation loses when the law passes.'}
    if not native:
        out['native_check'] = 'unavailable: the loaded core has no federation_law op (needs a core reload); options are from the game files only'
    return out


@action('set_federation_law', '【会改动游戏】提议一条联邦法律（和联邦界面点法律一样）：游戏校验后发起成员投票，投票通过才生效',
        params={'law': '法律键（list_federation_laws 的 options，如 declare_war_president_vote）', 'dry_run': '只校验，默认 false'})
def _set_federation_law(ctx, law: str, dry_run: bool = False) -> dict:
    s = ctx.snapshot(120)
    fid, fed, me = _our_federation(s)
    if fed is None:
        return {'ok': False, 'refused_by_tool': True, 'output': 'we are not in a federation'}
    defs = _fed_law_defs()
    law = str(law)
    cat = next((c for c, cd in defs.get('categories', {}).items() if law in cd['laws']), None)
    if cat is None:
        return {'ok': False, 'refused_by_tool': True, 'output': f'unknown federation law {law!r} (list_federation_laws lists them)'}
    fp = fed.get('federation_progression') or {}
    cur = str((fp.get('laws') or {}).get(cat) or '')
    if cur == law:
        return {'ok': False, 'refused_by_tool': True, 'output': f'{law} is already the law of {cat}'}
    if _block_ok((defs['laws'].get(law) or {}).get('potential'), fed) is False:
        # the UI does not list a law whose potential fails; the validator may be looser
        return {'ok': False, 'refused_by_tool': True, 'output': f'{law} is not available to this federation (its potential fails)'}
    leader = fed.get('leader')
    if leader is None:
        return {'ok': False, 'refused_by_tool': True, 'output': 'the federation has no leader in the save'}
    r = ctx.pipe().request('federation_law', law=law, leader_country=int(leader), dry_run=bool(dry_run))
    if r.get('error'):
        return {'ok': False, 'refused_by_tool': True, 'output': f'native op failed: {r.get("error")} (core reload needed?)'}
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run), 'category': cat,
           'current_law': cur or None, 'we_are_president': str(leader) == me}
    if out['ok']:
        out['outcome'] = ('dry run: the game would start a federation law vote' if dry_run else
                          'a federation law vote was started: the members decide; list_federation_laws shows the law once it passed')
        if not dry_run:
            out['unconfirmed_hint'] = out['outcome']
    return out
