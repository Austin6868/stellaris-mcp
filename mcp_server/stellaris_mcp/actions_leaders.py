"""Leaders: recruit / assign / dismiss, envoys, council seats, elections.

Split out of actions_registry.py (2026-12-02); see actions_registry.py for how the parts are loaded."""
from __future__ import annotations

from . import actions_automation, actions_government
from .actions_core import _as_list_any, _f_or_none, _leader_pool, action


# ---------------- 领袖：查看 / 从领袖池招募（命令层，和"招募领袖"界面一样） ----------------

def governed_planet(s, loc) -> str | None:
    """Planet id of the colony of OURS this post governs, else None. A governor's location.id is the COLONY id. The game
    accepts any number there: until 2304.11 of campaign 9 assign_leader sent planet ids and those governors governed nothing."""
    if not isinstance(loc, dict) or loc.get('type') != 'planet':
        return None
    pid = s._colony_to_planet().get(str(loc.get('id')))
    p = ((s._section('planets') or {}).get('planet') or {}).get(str(pid)) or {} if pid is not None else {}
    return str(pid) if p and str(p.get('owner')) == str(s.player_country_id()) else None


def _no_colony_post(s, l: dict) -> bool:
    """A governor's post that is no colony of ours."""
    loc = l.get('location')
    return isinstance(loc, dict) and loc.get('type') == 'planet' and governed_planet(s, loc) is None


def _is_our_ruler(s, lid) -> bool:
    return str(s.country(None)[1].get('ruler')) == str(lid)


def governs_nothing(s, lid, l: dict) -> bool:
    """A governor to post again. Not the ruler: a ruler cannot govern (the game refused ours for three colonies in 2305.02,
    and none of the 31 other rulers in that save does), so his left-over post is nothing anybody can act on."""
    return _no_colony_post(s, l) and not _is_our_ruler(s, lid)


def _assignment(s, loc) -> dict | None:
    """A leader's `location` as the minister can use it. For type 'planet' the save stores the COLONY id (Earth:
    2264924160 = 0x87000000, while get_planet wants 3): translate it to the planet id and keep the raw value."""
    if not isinstance(loc, dict):
        return None
    out = {'type': loc.get('type'), 'id': loc.get('id')}
    from .localisation import render
    if loc.get('type') == 'federation':
        fed = (s._section('federation') or {}).get(str(loc.get('id')))
        out['name'] = render(fed.get('name')) if isinstance(fed, dict) else None
        return out
    if loc.get('type') != 'planet':
        return out
    pid = governed_planet(s, loc)
    if pid is None:
        out['governs_nothing'] = True
        out['id_note'] = 'this post is no colony of ours, so the leader governs nothing: assign_leader {leader_id, planet_id} again'
        return out
    out['colony_id'] = loc.get('id')
    out['id'] = int(pid) if str(pid).isdigit() else pid
    try:
        out['name'] = render(((s._section('planets').get('planet') or {}).get(str(pid)) or {}).get('name')) or None
    except Exception:  # noqa: BLE001
        out['name'] = None
    return out


def _leader_row(s, lid: str, l: dict) -> dict:
    from .localisation import render
    traits = l.get('traits')
    traits = list(traits) if isinstance(traits, (list, tuple)) else ([traits] if traits else [])
    try:
        n = l.get('name')
        name = render(n.get('full_names') if isinstance(n, dict) and n.get('full_names') else n) or None
    except Exception:  # noqa: BLE001
        name = None
    return {'leader_id': int(lid), 'name': name, 'class': l.get('class'), 'level': l.get('level'),
            **_species_fields(s, l),
            'traits': [t for t in traits if isinstance(t, str)],
            'assigned_to': None if _no_colony_post(s, l) and _is_our_ruler(s, lid) else _assignment(s, l.get('location'))}


def _species_fields(s, l: dict) -> dict:
    """species_id / species (the name the player sees) / species_class of a leader entry (`species` = id into species_db).
    An id the database does not know gives the id and None, never a guess."""
    from .localisation import render
    sid = l.get('species')
    sp = ((s._section('species_db') or {}).get(str(sid)) if sid is not None else None)
    sp = sp if isinstance(sp, dict) else {}
    try:
        name = render(sp.get('name')) or None
    except Exception:  # noqa: BLE001
        name = None
    return {'species_id': int(sid) if str(sid).isdigit() else sid, 'species': name, 'species_class': sp.get('class')}


def _is_idle(s, l: dict, council_seat, is_ruler: bool) -> bool:
    """No job: no location (or a stale first-contact post, or a governor's post that is no colony of ours), no council seat,
    and not the ruler (the ruler has neither field in the save and is never idle)."""
    if is_ruler or council_seat is not None:
        return False
    return not isinstance(l.get('location'), dict) or bool(_stale_first_contact_post(s, l.get('location'))) or _no_colony_post(s, l)


# ---------------- what an empty council seat costs (00_defines *_NO_LEADER_PENALTY) ----------------
# Minister 2390.04: naval capacity fell 25% and nothing said why - the defence seat (commander) was empty. The naval one is
# confirmed (refilling the seat restored the cap); the research / diplomacy seat mapping is read from the defines'
# comment ("for not having the relevant council position") and the seat's leader class, not yet seen in game.
_SEAT_COSTS = (('councilor_defense', 'naval capacity -25% (NAVAL_CAPACITY_NO_LEADER_PENALTY)', -0.25),
               ('councilor_research', 'research speed -25% (TECH_RESEARCH_NO_LEADER_PENALTY)', -0.25),
               ('councilor_state', 'diplomatic weight -25% (DIPLOMACY_WEIGHT_NO_LEADER_PENALTY)', -0.25))


def _seat_cost(seat_type) -> str | None:
    """What leaving this council seat empty costs, or None when no penalty is known for it."""
    t = str(seat_type or '')
    for prefix, text, _ in _SEAT_COSTS:
        if t == prefix or t.startswith(prefix + '_'):
            return text
    return None


def _defense_seat(s) -> dict | None:
    """{'position_id', 'type', 'vacant', 'penalty'} for our defence seat, None when the government has none."""
    _, c = s.country(str(s.player_country_id()))
    CP = s._section('council_positions') or {}
    CP = CP.get('council_positions', CP)
    for pos in _as_list_any((c.get('government') or {}).get('council_positions')):
        cp = CP.get(str(pos)) or {}
        t = str(cp.get('type') or '')
        if t == 'councilor_defense' or t.startswith('councilor_defense_'):
            seated = cp.get('leader') is not None or any(  # same fallback as list_council: the leader's council_location
                isinstance(l, dict) and isinstance(l.get('council_location'), dict) and l['council_location'].get('type') == 'council_position'
                and str(l['council_location'].get('id')) == str(pos) for l in (s._section('leaders') or {}).values())
            return {'position_id': int(pos), 'type': t, 'vacant': not seated, 'penalty': _SEAT_COSTS[0][2]}
    return None


# ---------------- leader capacity (per class; the "3 / 3" on the leaders screen) ----------------
# Not in the save. cap = leader_capacity of the class (common/leader_classes) + country_<class>_cap_add
# + country_leader_cap_add; the two modifiers are read with console `trigger check_modifier_value` on our own country
# (read-only; whitelisted in console.py). One probe when nothing changed since the last read.
_cap_cache: dict = {}


def _class_base_caps() -> dict:
    """{class: leader_capacity} for the classes that have one (envoys have none)."""
    from . import config
    from .clausewitz import parse_script
    out: dict = {}
    for f in sorted((config.GAME_DIR / 'common' / 'leader_classes').glob('*.txt')):
        try:
            d = parse_script(f.read_bytes())
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(d, dict):
            continue
        for k, v in d.items():
            if not isinstance(v, dict) or 'leader_capacity' not in v:
                continue
            n = v['leader_capacity']
            if isinstance(n, str) and n.startswith('@'):
                n = d.get(n)
            try:
                n = int(float(n))
            except (TypeError, ValueError):
                continue
            if n > 0:
                out[k] = n
    return out


def _cap_trigger(body: str) -> str:
    return 'trigger AND = { is_scope_type = country is_ai = no ' + body + ' }'


def _cap_check(mod: str, op: str, n: int) -> str:
    return 'check_modifier_value = { modifier = %s value %s %d }' % (mod, op, n)


def _cap_true(ctx, lines: list) -> list:
    outs = ctx.console.exec_lines(lines).outputs
    if len(outs) != len(lines):
        raise RuntimeError('no console output for the capacity probes (pipe mode only)')
    return ['Trigger returned: TRUE' in (o or '') for o in outs]


_CAP_PROBE_RANGE = range(-3, 7)      # `value > k` for these k: reads -3 .. 7 exactly


def _cap_hint_path():
    import os
    import tempfile
    from pathlib import Path
    return Path(os.environ.get('LOCALAPPDATA') or tempfile.gettempdir()) / 'stellaris_mcp' / 'leader_cap_hint.json'


def _cap_hint_load(mods: list) -> dict | None:
    """Last values read, for a one-probe re-check (a wrong or foreign hint only costs the full scan again)."""
    import json
    try:
        d = json.loads(_cap_hint_path().read_text(encoding='utf-8'))
        return {m: int(d[m]) for m in mods}
    except Exception:  # noqa: BLE001
        return None


def _cap_hint_save(add: dict) -> None:
    import json
    try:
        f = _cap_hint_path()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(add), encoding='utf-8')
    except OSError:
        pass


def _leader_caps(ctx, s) -> dict:
    """{'max': {class: n}, 'source': ...} or {'max': None, 'why': ...}. Cached per game month."""
    key = (s.date or '')[:7]
    if key in _cap_cache:
        return _cap_cache[key]
    base = _class_base_caps()
    if not base:
        return {'max': None, 'why': 'no leader_capacity found in common/leader_classes'}
    mods = ['country_leader_cap_add'] + ['country_%s_cap_add' % c for c in base]
    try:
        # Each probe holds the game for ~0.3 s and the scan is 10 per modifier, so first ask one question: do the
        # values read last time (all zero when nothing is remembered, the usual case) still hold? True only when
        # every modifier equals its remembered value and the console scope is our country.
        hint = _cap_hint_load(mods) or dict.fromkeys(mods, 0)
        same = ' '.join(_cap_check(m, '>', hint[m]) + ' ' + _cap_check(m, '<', hint[m]) for m in mods)
        if _cap_true(ctx, [_cap_trigger('NOR = { ' + same + ' }')])[0]:
            add = hint
        else:
            # either a modifier changed, or the console scope is not our country (something selected in the game)
            if not _cap_true(ctx, [_cap_trigger(_cap_check(mods[0], '>', -99))])[0]:
                return {'max': None, 'why': 'the console scope is not our country right now (something is selected in '
                                            'the game window); deselect and ask again'}
            lines = [_cap_trigger(_cap_check(m, '>', k)) for m in mods for k in _CAP_PROBE_RANGE]
            hits = _cap_true(ctx, lines)
            n = len(_CAP_PROBE_RANGE)
            add = {m: _CAP_PROBE_RANGE[0] + sum(hits[i * n:(i + 1) * n]) for i, m in enumerate(mods)}
            _cap_hint_save(add)
    except Exception as e:  # noqa: BLE001
        return {'max': None, 'why': f'capacity probe failed: {type(e).__name__}: {e}'}
    res = {'max': {c: b + add['country_%s_cap_add' % c] + add['country_leader_cap_add'] for c, b in base.items()},
           'source': 'class base (game files) + country_<class>_cap_add + country_leader_cap_add (read from the game)'}
    _cap_cache.clear()
    _cap_cache[key] = res
    return res


# game rule should_count_towards_leader_cap (common/game_rules/00_rules.txt)
_CAP_FREE_TRAITS = {'leader_trait_rift_warped', 'leader_trait_spiritual_prodigy', 'leader_trait_golden_generation',
                    'leader_trait_paladin', 'leader_trait_nomadic_sage'}
_CAP_FREE_FLAGS = {'hired_admiral_merc_leader', 'temp_contestant_admiral'}
_CAP_FREE_RULER_TRAITS = {'leader_trait_ruler_machine_intelligence', 'leader_trait_ruler_hive_mind'}


def _counts_towards_cap(l: dict, is_ruler: bool) -> bool:
    traits = l.get('traits')
    traits = set(traits) if isinstance(traits, (list, tuple)) else ({traits} if traits else set())
    flags = l.get('flags')
    flags = set(flags) if isinstance(flags, dict) else set()
    if l.get('class') == 'envoy' or l.get('hidden') in ('yes', True) or l.get('tier') == 'leader_tier_legendary':
        return False
    if traits & _CAP_FREE_TRAITS or flags & _CAP_FREE_FLAGS:
        return False
    try:
        base_skill = int(l.get('level') or 0)
    except (TypeError, ValueError):
        base_skill = 0
    if 'leader_trait_eager' in traits and base_skill < 4:
        return False
    return not (is_ruler and traits & _CAP_FREE_RULER_TRAITS)


_CAP_PENALTY = ('Over the cap of a class: every leader of that class gains XP x 0.85 ^ (leaders over the cap) '
                '(define LEADER_CAPACITY_XP_SCALE) and their upkeep goes up (the amount is only in the game tooltip). '
                'Hiring is not blocked.')


def _leader_capacity(ctx, s, mine: dict) -> dict:
    """{class: {used, max, free}} for our leaders, plus who does not count."""
    _, c = s.country(None)
    ruler = str(c.get('ruler'))
    caps = _leader_caps(ctx, s)
    mx = caps.get('max') or {}
    used: dict = dict.fromkeys(mx, 0)
    exempt = []
    for lid, l in mine.items():
        cls = l.get('class')
        if cls == 'envoy':
            continue
        if _counts_towards_cap(l, str(lid) == ruler):
            used[cls] = used.get(cls, 0) + 1
        else:
            exempt.append(int(lid))
    out: dict = {'by_class': {}}
    for cls in sorted(used):
        row = {'used': used[cls], 'max': mx.get(cls)}
        if mx.get(cls) is not None:
            row['free'] = mx[cls] - used[cls]
            if row['free'] < 0:
                row['over_by'] = -row['free']
                row['xp_mult'] = round(0.85 ** -row['free'], 3)
        out['by_class'][cls] = row
    if exempt:
        out['not_counted_leader_ids'] = exempt
    if caps.get('max') is None:
        out['max_unknown_because'] = caps.get('why')
    out['note'] = _CAP_PENALTY
    return out


@action('list_leaders', '领袖（只读）：我方领袖（职业、等级、特质、当前岗位）和领袖池里可招募的人（游戏校验能否招募）',
        params={'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_leaders(ctx, max_age_s: float = 60) -> dict:
    s = ctx.snapshot(max_age_s)
    mine, pool = _leader_pool(s)
    res = ctx.pipe().request('build_dry_batch', kind='recruit', keys=','.join(pool)).get('results') or {} if pool else {}
    pool_rows = []
    for lid, l in pool.items():
        row = _leader_row(s, lid, l)
        v = res.get(lid) or {}
        row['can_recruit_now'] = bool(v.get('ok'))
        row['recruit_cost_unity'] = actions_government._leader_recruit_cost(l.get('level'))
        if l.get('class') != 'envoy' and not _counts_towards_cap(l, False):
            row['counts_towards_cap'] = False
        if not v.get('ok'):
            row['why_not'] = v.get('msg')
        pool_rows.append(row)
    _, c = s.country(None)
    ours = []
    for k, v in mine.items():
        row = _leader_row(s, k, v)
        # 维护费（inline_scripts/paragon/leader_base_upkeep）：凝聚力 2 × 等级，再乘帝国修正；使节类（can_be_envoy）不付维护费
        row['unity_upkeep_base'] = 0 if v.get('class') == 'envoy' else 2 * int(v.get('level') or 0)
        # A council seat is a job too (council_location is a separate field from location; minister 2410: three councillors
        # were reported as idle leaders paying upkeep)
        cl = v.get('council_location')
        row['council_seat'] = cl.get('id') if isinstance(cl, dict) and cl.get('type') else None
        row['is_ruler'] = str(c.get('ruler')) == str(k)
        row['idle'] = _is_idle(s, v, row['council_seat'], row['is_ruler'])
        ours.append(row)
    return {'snapshot_date': s.date, 'leader_capacity': _leader_capacity(ctx, s, mine), 'our_leaders': ours,
            'recruitable_pool': pool_rows,
            'note': '招募：run_action recruit_leader {leader_id}；指派：run_action assign_leader {leader_id, fleet_id}（指挥官→军事舰队、科学家→科学船）'}


def hire_cap_check(ctx, s, mine: dict, l: dict, extra: int = 0) -> tuple[dict | None, str | None]:
    """(leader_capacity row for the answer, over-cap text or None) for hiring leader l now; extra = hires already made
    that the snapshot does not show yet. The game does not refuse a hire over the cap, it only applies the penalty."""
    cls = l.get('class')
    if cls == 'envoy':
        return None, None
    if not _counts_towards_cap(l, False):
        return {'class': cls, 'counts_towards_cap': False,
                'why': 'exempt by the game rule should_count_towards_leader_cap (e.g. eager below skill 4)'}, None
    cap = _leader_capacity(ctx, s, mine)['by_class'].get(cls)
    if not cap:
        return None, None
    used = cap['used'] + extra
    after = used + 1
    row = {'class': cls, 'used_now': used, 'used_after': after, 'max': cap.get('max')}
    if cap.get('max') is None or after <= cap['max']:
        return row, None
    over = after - cap['max']
    return row, (f'{cls}: {after} / {cap["max"]} after this hire, {over} over the cap. Every {cls} then gains XP x '
                 f'{0.85 ** over:.2f} and costs more unity upkeep (minister 2226.04 / 2229.04: unity fell to -12.9 a month '
                 'over the cap). Raise the cap or dismiss someone first.')


@action('recruit_leader', '【会改动游戏】从领袖池招募一名领袖——和"招募领袖"界面一样（游戏校验、扣费用）。只能招领袖池里的人。'
        '超过该职业领袖上限的招募会被拒绝（游戏本身允许，但会加维护费、减经验），除非 accept_over_cap=true',
        params={'leader_id': '领袖 ID（list_leaders 的 recruitable_pool 里的）', 'dry_run': '只校验，默认 false',
                'accept_over_cap': '明知会超过领袖上限仍要招募，默认 false'})
def _recruit_leader(ctx, leader_id, dry_run: bool = False, accept_over_cap: bool = False) -> dict:
    s = ctx.snapshot(300)
    mine, pool = _leader_pool(s)
    lid = str(int(leader_id))
    if lid in mine:
        raise ValueError(f'领袖 {lid} 已经是我方领袖，不用招募')
    if lid not in pool:
        raise ValueError(f'领袖 {lid} 不在领袖池里（池里：{sorted(pool)}）')
    # checked before anything is sent: the unity is spent the moment the hire goes through
    cap_row, over = hire_cap_check(ctx, s, mine, pool[lid])
    if over and not accept_over_cap:
        raise ValueError(f'over the leader cap, not recruited: {over} To hire anyway pass accept_over_cap=true.')
    r = ctx.pipe().request('recruit_leader', leader_id=int(lid), dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}
    if cap_row:
        out['leader_capacity'] = cap_row
    if over:
        out['over_cap_warning'] = over
    if out['ok'] and not dry_run:  # read the hire back: a game_ok alone has passed for a hire that never happened
        out['post_check'] = {'check': 'recruit', 'leader_id': int(lid)}
    return out


def recruit_post_check(s, leader_id, **_) -> dict:
    """Read a hire back from the save (run by actions_core._with_confirmation after the command): the leader is in our
    country's owned_leaders. Otherwise recruit_dropped_warning. Assumes the pool leader keeps its id when hired."""
    lid = str(int(leader_id))
    mine, _ = _leader_pool(s)
    if lid in mine:
        return {'read_back_confirmed': f'leader {lid} is in our owned_leaders (read back from the save)'}
    return {'recruit_dropped_warning': f'leader {lid} is not among our leaders in the save taken after the hire: the recruit '
                                       'did not go through; check list_leaders before recruiting again'}


@action('dismiss_leader', '【会改动游戏，不可逆】解雇一名我方领袖——和领袖界面 Dismiss 一样（游戏校验、扣解雇花费）。'
        '解雇后不再付他的月维护费（领袖维护费是凝聚力）。不能解雇统治者（元首）',
        params={'leader_id': '我方领袖 ID（list_leaders 的 our_leaders 里的）', 'dry_run': '只校验，默认 false（先 dry_run 看花费）'})
def _dismiss_leader(ctx, leader_id, dry_run: bool = False) -> dict:
    s = ctx.snapshot(300)
    mine, _ = _leader_pool(s)
    lid = str(int(leader_id))
    if lid not in mine:
        raise ValueError(f'领袖 {lid} 不是我方已有领袖')
    _, c = s.country(None)
    if str(c.get('ruler')) == lid:
        raise ValueError(f'领袖 {lid} 是统治者，不能解雇')
    r = ctx.pipe().request('dismiss_leader', leader_id=int(lid), dry_run=bool(dry_run))
    if r.get('game_ok') and not dry_run:
        from . import actions_alerts
        actions_alerts.note_dismissed(lid)  # so game_alerts does not report this leader as lost
    l = mine[lid]
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run),
            'leader': {'leader_id': int(lid), 'name': s._leader_name(lid), 'class': l.get('class'), 'level': l.get('level')}}


def _own_federation(s) -> tuple[int, dict]:
    """(id, block) of the federation we are a full member of. The game's validator accepts any id, so the check is here."""
    me = s.player_country_id()
    fid = s.country(me)[1].get('federation')
    fed = (s._section('federation') or {}).get(str(fid)) if fid is not None else None
    if not isinstance(fed, dict) or str(me) not in {str(m) for m in (fed.get('members') or [])}:
        raise ValueError('we are not a member of a federation, so there is no representative post; no order was sent')
    return int(fid), fed


def _leaves_post_warning(s, lid: str, l: dict, fid: int, replace: bool, dry_run: bool) -> str | None:
    """What the federation post would pull this official away from. A council seat is a separate field and is no obstacle:
    31 of the 47 seated leaders in the save of 2283.11 hold a second post. A real order refuses unless replace=true."""
    loc = l.get('location')
    if not isinstance(loc, dict) or loc.get('type') in (None, 'none') or _no_colony_post(s, l):
        return None
    if loc.get('type') == 'federation' and str(loc.get('id')) == str(fid):
        return None
    at = _assignment(s, loc) or {}
    post = f"governor of {at.get('name')} (planet {at.get('id')})" if loc.get('type') == 'planet' else f"{loc.get('type')} {loc.get('id')}"
    text = f'{s._leader_name(lid)} ({lid}) already has a post: {post}; this order ends it'
    if replace or dry_run:
        return text
    raise ValueError(text + '. No order was sent; pick an official without a post (a council seat does not count), recruit '
                     'one, or pass replace=true')


@action('assign_leader', '【会改动游戏】指派 / 调动 / 解除领袖——和领袖指派界面一样（游戏校验职业、岗位是否有效）。四选一：'
        'fleet_id（指挥官 → 军事舰队、科学家 → 科学船，挂到第一艘船 / 旗舰）、planet_id（官员 → 我方星球当总督）、unassign=true（解除当前岗位）、'
        'federation=true (an official represents us in our own federation, which raises its cohesion every month)。'
        '只能动我方已有领袖（领袖池里的先 recruit_leader）',
        params={'leader_id': '我方领袖 ID', 'fleet_id': '目标舰队 ID', 'planet_id': '目标星球 ID（官员当总督）',
                'unassign': '解除当前岗位，默认 false',
                'replace': '目标舰队已有领袖时仍然指派（游戏自己处理原领袖），默认 false; with federation: also when the official '
                           'already holds another post',
                'federation': 'true = representative in our own federation (officials only; envoys cannot), default false',
                'dry_run': '只校验，默认 false'})
def _assign_leader(ctx, leader_id, fleet_id=None, planet_id=None, unassign: bool = False, replace: bool = False,
                   dry_run: bool = False, federation: bool = False) -> dict:
    s = ctx.snapshot(300)
    mine, pool = _leader_pool(s)
    lid = str(int(leader_id))
    if lid not in mine:
        raise ValueError(f'领袖 {lid} 不是我方已有领袖' + ('（在领袖池里，先 recruit_leader）' if lid in pool else ''))
    cls = mine[lid].get('class')
    if sum(x is not None and x is not False for x in (fleet_id, planet_id, unassign or None, federation or None)) != 1:
        raise ValueError('fleet_id / planet_id / federation / unassign 必须且只能给一个')
    task = 10
    if federation:
        # Post {6 federation, task 3, federation id}: numbers from the exe's save-token converters. The validator checks only
        # the class (official yes; commander, scientist, envoy no), not the id or the task, so membership is checked here.
        if cls != 'official':
            raise ValueError(f'a federation representative must be an official; leader {lid} is a {cls}. No order was sent')
        fid, fed = _own_federation(s)
        from .localisation import render
        ty, target, task = 6, fid, 3
        extra = {'federation_id': fid, 'federation': render(fed.get('name'))}
        w = _leaves_post_warning(s, lid, mine[lid], fid, bool(replace), bool(dry_run))
        if w:
            extra['reassign_warning'] = w
    elif unassign:
        # 【已验证 dry-run】岗位类型 0 + 目标 -1 = 解除指派
        ty, target, extra = 0, 0xffffffff, {}
    elif planet_id is not None:
        if cls != 'official':
            raise ValueError(f'星球总督要官员（official），领袖 {lid} 是 {cls}')
        p = (s._section('planets')['planet']).get(str(planet_id)) or {}
        if str(p.get('owner')) != str(s.player_country_id()):
            raise ValueError(f'星球 {planet_id} 不是我方星球')
        # type 1 takes the COLONY id, as every governor the game placed itself shows; the game accepts any number here
        col = (s._section('colony') or {}).get(str(p.get('colony'))) if p.get('colony') is not None else None
        if not isinstance(col, dict) or col.get('colonizing_species'):
            raise ValueError(f'planet {planet_id} has no finished colony, so there is nothing to govern')
        ty, target = 1, int(p['colony'])
        extra = {'planet_id': int(planet_id), 'colony_id': target}
    else:
        own = {str(f['fleet_id']): f for f in s.fleets_of(s.player_country_id())}
        f = own.get(str(fleet_id))
        if not f:
            raise ValueError(f'舰队 {fleet_id} 不是我方舰队')
        want = {'shipclass_military': 'commander', 'shipclass_science_ship': 'scientist'}.get(f['class'])
        if not want:
            raise ValueError(f'舰队 {fleet_id} 是 {f["class"]}，目前只支持军事舰队（指挥官）和科学船（科学家）')
        if cls != want:
            raise ValueError(f'{f["class"]} 要 {want}，领袖 {lid} 是 {cls}')
        ships = s._section('fleet').get(str(fleet_id), {}).get('ships') or []
        ships = list(ships) if isinstance(ships, (list, tuple)) else [ships]
        if not ships:
            raise ValueError(f'舰队 {fleet_id} 没有船')
        if not replace:
            for olid, ol in mine.items():
                loc = ol.get('location') if isinstance(ol.get('location'), dict) else {}
                if loc.get('type') == 'ship' and str(loc.get('id')) in {str(x) for x in ships} and olid != lid:
                    raise ValueError(f'舰队 {fleet_id} 已有领袖 {olid}；先 unassign 他，或 replace=true')
        ty, target, extra = 2, int(ships[0]), {'ship_id': int(ships[0])}
    r = ctx.pipe().request('assign_leader', leader_id=int(lid), type=ty, target=target, task=task, dry_run=bool(dry_run))
    if planet_id is not None and not r.get('game_ok') and _is_our_ruler(s, lid):
        extra['why_not'] = f'leader {lid} is our ruler, and a ruler cannot be a governor: pick another official'
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run), **extra}


# ---------------- 使节（envoy；就是 class=envoy 的领袖，走领袖指派命令） ----------------
# 【已验证，读内存】AI 使节的岗位结构：改善关系 = {4 empire, 任务 0, 对方国家 ID}；破坏关系 = {4, 任务 1, 国家 ID}；
# 间谍网 = {7, 任务 8, 间谍网 ID}；首次接触 = {8 first_contact_system, 任务 5, 首次接触编号}；联邦 = {6, 任务 3, 联邦 ID}，只收官员（见 assign_leader）；闲置 = {0, 10, -1}。
# 【更正 2026-11-30】首次接触的目标是存档 first_contacts.contacts 的编号，不是星系：AI 使节 location.id 与它负责的
# 首次接触记录编号逐条相等（22 → 22、28 → 28…），记录自己的 location 才是星系。
# 【坑】游戏校验连不存在的国家都放行，这里只允许已接触、非我方的国家。
_ENVOY_TASK = {'improve': 0, 'harm': 1}
_ENVOY_MISSION_ALIASES = {'improve_relations': 'improve', 'improve_relation': 'improve', 'harm_relations': 'harm',
                          'harm_relation': 'harm', 'damage_relations': 'harm', 'spy_networks': 'spy_network',
                          'build_spy_network': 'spy_network', 'first_contact_system': 'first_contact'}



def _stale_first_contact_post(s, loc) -> str | None:
    """Status of the first contact an envoy is posted to, when that contact is no longer in progress (else None).
    Campaign 8 (2220): Thek'Qlak finished first contact from their side, ours went 'aborted', and the envoy stayed posted
    to the dead record - not reported as idle."""
    if not isinstance(loc, dict) or loc.get('type') != 'first_contact_system':
        return None
    fc = ((s._section('first_contacts') or {}).get('contacts') or {}).get(str(loc.get('id')))
    st = (fc or {}).get('status') if isinstance(fc, dict) else 'missing'
    return None if st == 'in_progress' else str(st or 'missing')


def _live_envoy_post(s, leader: dict) -> dict | None:
    """The save's location block of an envoy that is working; None when idle or posted to a dead first contact."""
    loc = leader.get('location')
    if not isinstance(loc, dict) or loc.get('type') in (None, 'none') or loc.get('assignment') in (None, 'none', 'idle'):
        return None
    return None if _stale_first_contact_post(s, loc) else loc


def _envoy_post_text(s, loc: dict) -> str:
    from .localisation import render
    task, tid = loc.get('assignment'), loc.get('id')
    cid = None
    if loc.get('type') == 'empire':
        cid = tid
    elif loc.get('type') == 'first_contact_system':
        cid = next((f['country_id'] for f in _my_first_contacts(s) if str(f['first_contact_id']) == str(tid)), None)
    if cid is None:
        return f"{task} ({loc.get('type')} {tid})"
    return f"{task} with {render((s.countries().get(str(cid)) or {}).get('name'))} (country {cid})"


ENVOY_LOCK_DAYS = 360       # the game's own texts for all four posts: "unable to reassign them for 360" days


def _envoy_lock(s, leader: dict) -> dict:
    """The days until the game lets an envoy take another post (the save's `cooldown`: 360 when posted, one less each day,
    gone at 0; an envoy that is replaced or whose work ends keeps the rest of it). {} when it can move now."""
    try:
        left = int(float(leader.get('cooldown') or 0))
    except (TypeError, ValueError):
        return {}
    if left <= 0:
        return {}
    from .actions_war import _date_days, _days_to_date
    today = _date_days(getattr(s, 'date', None))
    return {'locked_days': left, 'can_move_from': _days_to_date(today + left) if today else None}


def _envoy_lock_text(s, leader: dict) -> str:
    k = _envoy_lock(s, leader)
    return f"cannot take another post for {k['locked_days']} days, until {k['can_move_from']}" if k else ''


def _envoy_displaced_warning(s, mine: dict, lid: str, post_type: str, target, allow_strand: bool, dry_run: bool) -> str | None:
    """Minister 2303.11: a second envoy on a first contact pushed the first one out, who was still locked and sat idle for
    298 days. A real order refuses that unless allow_strand; replacing an envoy who can move again is only said."""
    for k, v in mine.items():
        loc = _live_envoy_post(s, v) if k != lid and v.get('class') == 'envoy' else None
        if loc is None or loc.get('type') != post_type or str(loc.get('id')) != str(target):
            continue
        text = f'this post already has envoy {s._leader_name(k)} ({k}); this order replaces that envoy, who becomes idle'
        lock = _envoy_lock_text(s, v)
        if not lock:
            return text + ' and can take another post at once'
        text += f' and {lock}'
        if allow_strand or dry_run:
            return text
        raise ValueError(text + '. No order was sent; pass allow_strand=true to replace that envoy anyway')
    return None


def _envoy_busy_warning(s, mine: dict, lid: str, task: str, target, allow_reassign: bool, dry_run: bool) -> str | None:
    """Minister 2274.07: an envoy was pulled off improve_relations with a Fallen Empire by mistake; nothing said it was
    busy. A real order refuses unless allow_reassign; a dry run only warns. The same post again is not a move."""
    loc = _live_envoy_post(s, mine[lid])
    if loc is None or (loc.get('assignment') == task and str(loc.get('id')) == str(target)):
        return None
    def tag(v):
        lock = _envoy_lock_text(s, v)
        return f' ({lock})' if lock else ''
    idle = [f'{s._leader_name(k)} ({k}){tag(v)}' for k, v in mine.items()
            if k != lid and v.get('class') == 'envoy' and _live_envoy_post(s, v) is None]
    text = (f'envoy {s._leader_name(lid)} ({lid}) is busy: {_envoy_post_text(s, loc)}; this order ends that work. '
            + ('Idle envoys: ' + ', '.join(idle) if idle else 'No envoy is idle'))
    if allow_reassign or dry_run:
        return text
    raise ValueError(text + '. No order was sent; pass allow_reassign=true to move this one anyway')


def _my_first_contacts(s) -> list:
    """存档 first_contacts.contacts 里 owner = 我方的记录（我方对别人的首次接触进度）。"""
    me = str(s.player_country_id())
    out = []
    for k, v in ((s._section('first_contacts') or {}).get('contacts') or {}).items():
        if not isinstance(v, dict) or str(v.get('owner')) != me:
            continue
        lid = v.get('leader')
        out.append({'first_contact_id': int(k), 'country_id': int(v.get('country')), 'status': v.get('status'),
                    'stage': v.get('stage'), 'clues': v.get('clues'), 'difficulty': v.get('difficulty'),
                    'days_left': v.get('days_left'), 'started': v.get('date'),
                    'system_id': v.get('location'), 'system': s._system_name(v.get('location')),
                    'envoy_id': None if lid in (None, '4294967295') else int(lid)})
    return out


@action('list_first_contacts', '我方的首次接触（只读）：对哪个国家、进行中 / 已完成、阶段、线索、有没有使节在做。'
        '首次接触完成前和对方不能通讯（communications=false），宣称 / 外交都做不了',
        params={'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_first_contacts(ctx, max_age_s: float = 60) -> dict:
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    names = {str(k): v.get('name') for k, v in s.countries().items() if isinstance(v, dict)}
    rows = _my_first_contacts(s)
    for r in rows:
        r['country'] = render(names.get(str(r['country_id'])))
    rows.sort(key=lambda r: (r['status'] != 'in_progress', r['first_contact_id']))
    return {'first_contacts': rows,
            'note': '派使节推进：run_action assign_envoy {leader_id, mission: "first_contact", country_id 或 first_contact_id}'}


@action('list_envoys', '我方使节（只读）：每个使节现在在干什么（闲置 / 改善关系 / 破坏关系 / 间谍网 / 首次接触）、对哪个国家',
        params={'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_envoys(ctx, max_age_s: float = 60) -> dict:
    s = ctx.snapshot(max_age_s)
    mine, _ = _leader_pool(s)
    names = {str(k): v.get('name') for k, v in s.countries().items() if isinstance(v, dict)}
    out = []
    for lid, l in mine.items():
        if l.get('class') != 'envoy':
            continue
        loc = l.get('location') if isinstance(l.get('location'), dict) else {}
        row = {'leader_id': int(lid), 'name': s._leader_name(lid), 'level': l.get('level'),
               'assignment': loc.get('assignment') or 'idle', **_envoy_lock(s, l)}
        if loc.get('type') == 'empire':
            row['country_id'] = loc.get('id')
            from .localisation import render
            row['country'] = render(names.get(str(loc.get('id'))))
        elif loc.get('type') == 'first_contact_system':
            row['first_contact_id'] = loc.get('id')
            stale = _stale_first_contact_post(s, loc)
            if stale:
                row['assignment'] = f'idle (posted to a first contact that is {stale})'
            fc = next((f for f in _my_first_contacts(s) if str(f['first_contact_id']) == str(loc.get('id'))), None)
            if fc:
                from .localisation import render
                row['country_id'] = fc['country_id']
                row['country'] = render(names.get(str(fc['country_id'])))
        elif loc:
            row['target_id'] = loc.get('id')
        out.append(row)
    return {'envoys': out, 'lock_note': f'an envoy given a post cannot take another one for {ENVOY_LOCK_DAYS} days; '
                                        'locked_days / can_move_from show it, a row without them can move now',
            'note': '派遣：run_action assign_envoy {leader_id, country_id, mission: improve|harm|first_contact}；撤回：assign_envoy {leader_id, recall: true}. '
                                    'Federation representative = an official: assign_leader {leader_id, federation: true}'}


@action('assign_envoy', '【会改动游戏】派使节去某国改善关系 / 破坏关系、去做首次接触，或撤回——和外交界面派使节一样（领袖指派命令）。'
        '改善关系每月涨对方看法，也满足"有使馆 OR 有使节在改善关系"这类条件；'
        '首次接触（first_contact）= 派使节去推进首次接触，完成后才能和对方通讯（communications），之后才能宣称 / 外交',
        params={'leader_id': '我方使节 ID（list_envoys 里的）', 'country_id': '对方国家 ID（已接触；first_contact 时用它找进行中的首次接触）',
                'mission': 'improve（改善关系，默认）/ harm（破坏关系）/ first_contact（首次接触）/ spy_network（建 / 维护间谍网，提高情报等级）',
                'first_contact_id': 'first_contact 时可直接给首次接触编号（list_first_contacts 里的），代替 country_id',
                'recall': '撤回（变闲置），默认 false', 'dry_run': '只校验，默认 false',
                'allow_reassign': 'default false: an envoy that is already working elsewhere is refused (the error names its '
                                  'post and the idle envoys); true moves it anyway',
                'allow_strand': 'default false: replacing an envoy who already holds the post and is still locked is refused, '
                                'because that envoy would sit idle until the lock ends; true replaces it anyway'})
def _assign_envoy(ctx, leader_id, country_id=None, mission: str = 'improve', recall: bool = False, dry_run: bool = False,
                  first_contact_id=None, allow_reassign: bool = False, allow_strand: bool = False) -> dict:
    s = ctx.snapshot(300)
    mine, pool = _leader_pool(s)
    lid = str(int(leader_id))
    if lid not in mine:
        raise ValueError(f'领袖 {lid} 不是我方已有领袖' + ('（在领袖池里，先 recruit_leader）' if lid in pool else ''))
    if mine[lid].get('class') != 'envoy':
        raise ValueError(f'领袖 {lid} 是 {mine[lid].get("class")}，不是使节（envoy）')
    # 2026-12-24 (minister 2454): list_envoys shows the save's assignment names (improve_relations, ...); passing one
    # back raised before any order reached the game. Accept those names as aliases.
    mission = _ENVOY_MISSION_ALIASES.get(str(mission).strip().lower(), str(mission).strip().lower())
    if mission.startswith('federation'):
        raise ValueError('the federation post takes an official, not an envoy (the game refuses envoys): '
                         'assign_leader {leader_id, federation: true}; no order was sent')
    busy = None

    def guard(task_name, post_id, post_type=None):
        w = _envoy_busy_warning(s, mine, lid, task_name, post_id, bool(allow_reassign), bool(dry_run))
        d = _envoy_displaced_warning(s, mine, lid, post_type, post_id, bool(allow_strand), bool(dry_run)) if post_type else None
        return {**({'reassign_warning': w} if w else {}), **({'replaces_warning': d} if d else {})}

    def lock_facts(ok):
        """After the game's answer: the new lock, or when a refused envoy can move."""
        if recall:
            return {}
        if ok:
            return {'lock': f'once posted, this envoy cannot take another post for {ENVOY_LOCK_DAYS} days'}
        return _envoy_lock(s, mine[lid])
    if recall:
        ty, task, target = 0, 10, 0xffffffff
    else:
        if mission == 'first_contact':
            fcs = _my_first_contacts(s)
            fc = None
            if first_contact_id is not None:
                fc = next((f for f in fcs if f['first_contact_id'] == int(first_contact_id)), None)
            elif country_id is not None:
                fc = next((f for f in fcs if f['country_id'] == int(country_id) and f['status'] == 'in_progress'), None)
            else:
                raise ValueError('first_contact 要给 country_id 或 first_contact_id（list_first_contacts 里的）')
            if not fc:
                raise ValueError('没有这条进行中的首次接触（看 list_first_contacts）')
            if fc['status'] != 'in_progress':
                raise ValueError(f'首次接触 {fc["first_contact_id"]} 状态是 {fc["status"]}，不是进行中')
            ty, task, target = 8, 5, fc['first_contact_id']
            busy = guard('first_contact', target, 'first_contact_system')
            r = ctx.pipe().request('assign_leader', leader_id=int(lid), type=ty, target=target, task=task, dry_run=bool(dry_run))
            if r.get('game_ok') and not dry_run:
                # 2026-12-18: the pre-order row says envoy_id None and read as a failed order; the save shows it next read
                fc = dict(fc, envoy_id=int(lid), envoy_assigned_by_this_order=True,
                          state='as ordered; the save shows it from the next read')
            return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run), 'first_contact': fc,
                    **busy, **lock_facts(r.get('game_ok'))}
        if mission == 'spy_network':
            # 间谍网对每对国家都预先存在（存档 spy_networks.<ID> = {owner, target, leader?, power?}），派使节 = 岗位 {7, 任务 8, 间谍网 ID}
            # （AI 使节岗位同款，CLAUDE.md "使节"条）
            if country_id is None:
                raise ValueError('spy_network 要给 country_id')
            cid = str(int(country_id))
            if cid == str(s.player_country_id()) or cid not in s.known_country_ids():
                raise ValueError(f'国家 {cid} 不是已接触的他国')
            me = str(s.player_country_id())
            net = next((k for k, v in (s._section('spy_networks') or {}).items()
                        if isinstance(v, dict) and str(v.get('owner')) == me and str(v.get('target')) == cid), None)
            if net is None:
                raise ValueError(f'存档里没有我方对 {cid} 的间谍网对象')
            busy = guard('spy_network', net, 'spy_network')
            r = ctx.pipe().request('assign_leader', leader_id=int(lid), type=7, target=int(net), task=8, dry_run=bool(dry_run))
            return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run), 'spy_network_id': int(net),
                    **busy, **lock_facts(r.get('game_ok'))}
        if mission not in _ENVOY_TASK:
            raise ValueError(f'unknown mission {mission!r}: use improve / harm / first_contact / spy_network '
                             f'(improve_relations / harm_relations also accepted); no order was sent')
        if country_id is None:
            raise ValueError('give country_id (or recall=true); no order was sent')
        cid = str(int(country_id))
        if cid == str(s.player_country_id()) or cid not in s.known_country_ids():
            raise ValueError(f'国家 {cid} 不是已接触的他国')
        # Campaign 8 (2208-2213): mission defaulted to 'improve' while first contact with Thek'Qlak was still in progress, so the
        # envoy sat on improve_relations for 4.5 years and the first contact had no envoy (clues 0). Finish first contact first.
        fc = next((f for f in _my_first_contacts(s) if f['country_id'] == int(cid) and f['status'] == 'in_progress'), None)
        if fc and not dry_run:
            raise ValueError(f'first contact {fc["first_contact_id"]} with {cid} is still in progress - send the envoy with '
                             f'mission "first_contact" (first_contact_id {fc["first_contact_id"]}); improve / harm wait until it finishes')
        ty, task, target = 4, _ENVOY_TASK[mission], int(cid)
        busy = guard(f'{mission}_relations', target)
    r = ctx.pipe().request('assign_leader', leader_id=int(lid), type=ty, target=target, task=task, dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run),
           'order': {'leader_id': int(lid), 'mission': 'recall' if recall else mission,
                     'country_id': None if recall else int(target)}, **(busy or {}), **lock_facts(r.get('game_ok'))}
    if r.get('game_ok') and not dry_run:
        # list_envoys reads a snapshot: one taken before the order still shows the old post
        out['state'] = 'as ordered; list_envoys shows it from the next snapshot (max_age_s 0 forces one)'
    elif not r.get('game_ok'):
        out['state'] = 'the game refused the order; the envoy keeps its old post'
    return out


@action('list_council', '议会（只读）：元首 + 各议会席位（Head of Research 等）、现任、空缺、能任的职业和我方空闲的合适人选；当前议程进度',
        params={'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_council(ctx, max_age_s: float = 60) -> dict:
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    _, c = s.country(me)
    gov = c.get('government') or {}
    CP = s._section('council_positions') or {}
    CP = CP.get('council_positions', CP)
    mine, pool = _leader_pool(s)
    cls_of = actions_automation._councilor_classes()
    seated = {}
    for lid, l in mine.items():
        cl = l.get('council_location') if isinstance(l.get('council_location'), dict) else None
        if cl and cl.get('type') == 'council_position':
            seated[str(cl.get('id'))] = lid
    positions = []
    for pos_id in _as_list_any(gov.get('council_positions')):
        cp = CP.get(str(pos_id)) or {}
        t = cp.get('type')
        lid = str(cp.get('leader')) if cp.get('leader') is not None else seated.get(str(pos_id))
        row = {'position_id': int(pos_id), 'type': t, 'name': render({'key': t}) if t else None,
               'classes': cls_of.get(str(t), []), 'vacant': lid is None}
        if lid is None and _seat_cost(t):
            row['empty_cost'] = _seat_cost(t)
        if lid is not None:
            l = mine.get(lid) or {}
            row['leader'] = {'leader_id': int(lid), 'name': s._leader_name(lid), 'class': l.get('class'), 'level': l.get('level'),
                             **_species_fields(s, l)}
        positions.append(row)
    def busy(l):
        loc = l.get('location') if isinstance(l.get('location'), dict) else {}
        return loc.get('type') not in (None, 'none')
    free = [{'leader_id': int(lid), 'name': s._leader_name(lid), 'class': l.get('class'), 'level': l.get('level'),
             **_species_fields(s, l), 'has_other_job': busy(l)}
            for lid, l in mine.items() if not (isinstance(l.get('council_location'), dict) and l['council_location'].get('type'))
            and str(c.get('ruler')) != lid]
    ruler = c.get('ruler')
    return {'ruler': {'leader_id': int(ruler), 'name': s._leader_name(str(ruler)), 'class': (mine.get(str(ruler)) or {}).get('class'),
                      **_species_fields(s, mine.get(str(ruler)) or {})}
            if ruler is not None else None,
            'positions': positions, 'candidates_not_on_council': free,
            'pool_size': len(pool),
            'agenda': {'current': gov.get('council_agenda'), 'progress': _f_or_none(gov.get('council_agenda_progress'))},
            'note': '指派：run_action assign_council {leader_id, position}（position = position_id 或席位类型名）。'
                    '空缺席位没有合适人选：recruit_leader 先招（领袖池里有人），再 assign_council。'
                    '议程：list_agendas / set_agenda（没设议程 = 议程进度白白不涨）'}


@action('assign_council', '【会改动游戏】把我方领袖放进议会席位——和议会界面点空席位选人一样（游戏校验职业：Head of Research 要科学家等）',
        params={'leader_id': '我方领袖 ID（领袖池里的先 recruit_leader）', 'position': '席位 ID（list_council 的 position_id）或类型名（councilor_research 等）',
                'dry_run': '只校验，默认 false'})
def _assign_council(ctx, leader_id, position, dry_run: bool = False) -> dict:
    s = ctx.snapshot(300)
    mine, pool = _leader_pool(s)
    lid = str(int(leader_id))
    if lid not in mine:
        # 【坑】游戏校验允许指派领袖池里没招的人（同 assign_leader），这里拦
        raise ValueError(f'领袖 {lid} 不是我方已有领袖' + ('（在领袖池里，先 recruit_leader）' if lid in pool else ''))
    _, c = s.country(None)
    gov = c.get('government') or {}
    CP = s._section('council_positions') or {}
    CP = CP.get('council_positions', CP)
    ids = [str(x) for x in _as_list_any(gov.get('council_positions'))]
    pos = str(position)
    if pos not in ids:
        hit = [x for x in ids if (CP.get(x) or {}).get('type') == pos]
        if not hit:
            raise ValueError(f'没有席位 {position}；本国席位：' + ', '.join(f'{x}={(CP.get(x) or {}).get("type")}' for x in ids))
        pos = hit[0]
    want = actions_automation._councilor_classes().get(str((CP.get(pos) or {}).get('type')), [])
    cls = mine[lid].get('class')
    if want and cls not in want:
        raise ValueError(f'席位 {(CP.get(pos) or {}).get("type")} 要 {want}，领袖 {lid} 是 {cls}')
    # 岗位 {9 = 议会席位, 任务 10, 席位 ID}（2026-12-02 录制）
    r = ctx.pipe().request('assign_leader', leader_id=int(lid), type=9, target=int(pos), task=10, dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run), 'position_id': int(pos),
            'position_type': (CP.get(pos) or {}).get('type')}


# ---------------- Elections (2026-12-02, static; not exercised in game yet) ----------------
@action('support_candidate', '【会改动游戏】在选举中支持某位候选人（花凝聚力）——和选举界面点候选人旁的支持按钮一样（游戏校验：候选人有效、凝聚力够、在选举期）。'
        '民主制才有选举；存档 country.next_election 是下次选举日期',
        params={'leader_id': '候选人（领袖 ID）', 'dry_run': '只校验，默认 false'})
def _support_candidate(ctx, leader_id, dry_run: bool = False) -> dict:
    s = ctx.snapshot(120)
    _, c = s.country(None)
    r = ctx.pipe().request('support_candidate', leader_id=int(leader_id), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'next_election': c.get('next_election'), 'dry_run': bool(dry_run)}


# ---------------- Standing policy: fill vacant governor posts (minister 2321: four governors died in 2317-2321; each stopped
# war_loop and the fix was always the same: a pool official of the founder species -> recruit -> assign) ----------------
def _policy_path():
    from pathlib import Path
    return Path(__file__).resolve().parents[2] / '.claude' / 'skills' / 'stellaris-minister' / 'standing_policies.json'


def standing_policies() -> dict:
    import json
    try:
        return json.loads(_policy_path().read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


@action('set_auto_governor', '常备处理开关（只记在本地文件 standing_policies.json）：开着时 war_loop 发现殖民地没有总督，就从领袖池挑一个'
        '指定物种的官员（等级最高的）招募并派去，只打一行日志；没有人选或付不起凝聚力就照旧停下。元首 / 议会 / 舰队指挥官空缺不管',
        params={'on': 'true 开 / false 关', 'species_id': '物种 ID（默认建国物种）'})
def _set_auto_governor(ctx, on, species_id=None) -> dict:
    import json
    pol = standing_policies()
    if bool(on):
        if species_id is None:
            s = ctx.snapshot(600)
            _, c = s.country(None)
            species_id = c.get('founder_species_ref')
        pol['auto_governor'] = {'species': str(species_id)}
    else:
        pol.pop('auto_governor', None)
    _policy_path().write_text(json.dumps(pol, indent=1), encoding='utf-8')
    return {'ok': True, 'standing_policies': pol}


def auto_fill_governors(ctx, s) -> dict:
    """Apply the auto_governor policy to snapshot s: {'filled': [lines], 'failed': [lines]} ('failed' -> caller stops).
    Recruit and assign go straight to the pipe (the raw game commands, no save comparison); a governor's location id is
    the colony id, a vacancy is a colony that no leader of ours sits on. Governors whose post is no colony of ours are
    used first (they are already paid for)."""
    import time
    from . import actions_economy
    pol = standing_policies().get('auto_governor')
    out = {'filled': [], 'failed': []}
    if not pol:
        return out
    mine, pool = _leader_pool(s)
    on = {str((l.get('location') or {}).get('id')) for l in mine.values()
          if isinstance(l.get('location'), dict) and l['location'].get('type') == 'planet'}
    vacant = [(pid, p, cid) for pid, p, cid, _col in actions_economy._plan_colonies(s) if str(cid) not in on]
    misplaced = [lid for lid, l in mine.items() if l.get('class') == 'official' and governs_nothing(s, lid, l)]
    cands = sorted(((lid, l) for lid, l in pool.items() if l.get('class') == 'official' and str(l.get('species')) == pol['species']),
                   key=lambda x: -int(x[1].get('level') or 0))
    pipe = ctx.pipe()
    from .localisation import render
    hired = 0
    for pid, p, cid in vacant:
        name = render(p.get('name')) or pid
        if misplaced:
            lid = misplaced.pop(0)
            a = pipe.request('assign_leader', leader_id=int(lid), type=1, target=int(cid), task=10, dry_run=False)
            out['filled' if a.get('game_ok') else 'failed'].append(
                f'{s._leader_name(lid)} ({lid}) governed nothing, now governor of {name} ({pid})' if a.get('game_ok')
                else f'assign {lid} to {name}: {a.get("output")}')
            continue
        if not cands:
            out['failed'].append(f'no official of species {pol["species"]} in the leader pool for {name}')
            continue
        lid, l = cands.pop(0)
        _row, over = hire_cap_check(ctx, s, mine, l, extra=hired)
        if over:
            out['failed'].append(f'no governor hired for {name}: {over}')
            break
        r = pipe.request('recruit_leader', leader_id=int(lid), dry_run=False)
        if not r.get('game_ok'):
            out['failed'].append(f'recruit {lid} for {name}: {r.get("output")}')
            continue
        hired += 1
        time.sleep(0.3)  # the recruit executes on a later frame
        a = pipe.request('assign_leader', leader_id=int(lid), type=1, target=int(cid), task=10, dry_run=False)
        if a.get('game_ok'):
            out['filled'].append(f'{s._leader_name(lid)} ({lid}) recruited and made governor of {name} ({pid})')
        else:
            out['failed'].append(f'assign {lid} to {name}: {a.get("output")} (recruited, still unassigned)')
    return out
