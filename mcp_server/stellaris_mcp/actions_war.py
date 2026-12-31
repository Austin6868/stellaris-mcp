"""War: wars, diplomatic proposals and war declarations, peace, armies / invasion, defender war goals, ground combat.

Split out of actions_registry.py (2026-12-02); see actions_registry.py for how the parts are loaded."""
from __future__ import annotations

import functools

from . import actions_diplomacy, actions_fleets
from .actions_core import _as_list_any, _designs_of, _dlc_requirements, _no_design_error, _f_float, _game_keys, _planet_label, _strip_fmt_any, _system_controllers, _system_owners, _visible_systems, action
from .actions_core import fleet_system_id
from .actions_core import our_held_systems as _our_held_systems


# ---------------- 战争（只读）+ 外交提案（命令层，和外交界面发提案一样：游戏校验、对方决定） ----------------

# 不走 propose_diplomacy 的：宣战要战争目标、贸易协定 / 重新谈判要条款、使节类（改善 / 恶化关系、间谍网）是指派而不是提案、
# 地图上的辅助视图项。
_DIPLO_BLOCK = {'action_declare_war', 'action_start_proxy_war', 'action_offer_trade_deal', 'action_cancel_trade_deal',
                'action_negotiate_existing_agreement', 'action_improve_relation', 'action_harm_relation',
                'action_build_spy_network', 'action_manage_spy_network', 'action_offer_peace_diplomacy_view',
                'action_make_claims_diplomacy_view', 'action_accept_trade_deal_vote',
                # needs an agreement preset: propose_subjugation (always us over them); the opposite direction, asking to
                # become THEIR subject, is never sent by any tool
                'action_demand_subjugation', 'action_ask_to_become_subjugated'}


def _diplo_keys() -> list[str]:
    return [k for k in _game_keys('diplomatic_actions', 'action_') if k not in _DIPLO_BLOCK]


def _diplo_independence() -> dict[str, tuple[bool, bool]]:
    """action -> (the sender must be independent, the recipient must be independent). Both default to yes (header of
    common/diplomatic_actions/00_actions.txt); the engine checks them outside `possible`, so a refusal carries no text."""
    from . import config
    from .clausewitz import parse_script
    out = {}
    for f in sorted((config.GAME_DIR / 'common' / 'diplomatic_actions').glob('*.txt')):
        try:
            d = parse_script(f.read_bytes())
        except Exception:  # noqa: BLE001
            continue
        for k, v in (d.items() if isinstance(d, dict) else ()):
            if k.startswith('action_') and isinstance(v, dict):
                out[k] = (v.get('requires_actor_independence') != 'no', v.get('requires_recipient_independence') != 'no')
    return out


# What an agreement that is in force is called in our relations_manager row (only names seen in this campaign's save).
_NO_TEXT = '(no reason text)'  # printed by the core (propose_raw) when the validator left its reason string empty
_IN_FORCE = {'action_embassy': 'embassy', 'action_form_non_aggression_pact': 'non_aggression_pledge',
             'action_form_commercial_pact': 'commercial_pact',
             'action_form_research_agreement': 'research_agreement', 'action_form_migration_pact': 'migration_access'}

# Treaties a federation member cannot sign, and how sure we are. The guarantee: a textless `potential` rule in 00_actions.txt
# (NOT = { exists = alliance }, both sides). The pact: no script rule; inferred 2026-12-30 (docs/re_notes.md).
_NO_FEDERATION = {'action_guarantee_independence': 'the game script forbids a guarantee',
                  'action_form_non_aggression_pact': 'the game most likely forbids a non-aggression pact (inferred, no rule text found)'}


def _federation_block(s, action_key: str, cid: str) -> str | None:
    """Why federation membership blocks this treaty, or None. The game gives no text for it, and names only another obstacle
    (no embassy, low relations) when there is one, so callers show it next to a game text as well."""
    rule = _NO_FEDERATION.get(action_key)
    if not rule:
        return None
    C = s.countries()
    inside = [who for who, c in (('we are', str(s.player_country_id())), ('they are', cid)) if (C.get(c) or {}).get('federation') is not None]
    if not inside:
        return None
    return f'{" and ".join(inside)} in a federation, and {rule} then: an embassy or better relations will not help while that lasts'


def _add_our_reason(s, row: dict, msg: str, action_key: str, cid: str, rules: dict) -> None:
    """Put our own explanation of a refusal into row: likely_reason when the game gave no text, also_blocked_by when it did."""
    fed = _federation_block(s, action_key, cid)
    if _NO_TEXT not in msg:
        if fed:
            row['also_blocked_by'] = fed
        return
    why = _blank_refusal_reason(s, action_key, cid, rules) or fed
    if why:
        row['likely_reason'] = why


def _blank_refusal_reason(s, action_key: str, cid: str, rules: dict) -> str | None:
    """Our own explanation for a refusal the game gave no text for; None when we cannot tell. An overlord we have not met
    is not named."""
    from .localisation import render
    me, C = str(s.player_country_id()), s.countries()
    field = _IN_FORCE.get(action_key)
    if field and any(str(r.get('country')) == cid and r.get(field) == 'yes' for r in s._relations(me)):
        return f'already in force with this empire ({field})'
    actor, recipient = rules.get(action_key, (False, False))
    if actor and (C.get(me) or {}).get('overlord') is not None:
        return 'we are a subject, and this needs an independent sender'
    lord = (C.get(cid) or {}).get('overlord')
    if not recipient or lord is None:
        return None
    if str(lord) == me:
        who = 'our subject'
    elif str(lord) in s.known_country_ids():
        who = f"a subject of {render((C.get(str(lord)) or {}).get('name'))} ({lord})"
    else:
        who = 'a subject of an empire we have not met'
    return f'they are {who}, and this needs an independent recipient: asking again will not help while that lasts'


def battle_from_our_side(b: dict, war_side: str, me: str | None = None) -> dict:
    """One war.battles record seen from our side. war_side = our side in the WAR ('attacker' / 'defender').

    The record's attacker_* / defender_* stats (losses, war exhaustion, attacker_victory) follow the WAR's sides, not the
    battle's own attackers / defenders lists (those name who initiated the fight). Verified 2026-12-02 on war 83886081
    (we are the war attacker): battle 2410.03.14 at system 199 lists attackers=[enemy], defenders=[us],
    attacker_losses=1, defender_losses=21, attacker_victory=yes, and our military ship count went 31 -> 31 with the
    3rd Fleet 7 -> 6 ships (one new ship built meanwhile): we lost 1 and won. war_loop had used the battle lists and
    reported "our losses 21, LOST"."""
    we, they = ('attacker', 'defender') if war_side == 'attacker' else ('defender', 'attacker')

    def num(k):
        try:
            return float(b.get(k) or 0)
        except (TypeError, ValueError):
            return 0.0
    # The battle's own attackers / defenders lists name the countries that fought. When we are not among them it was an
    # ally's battle (minister 2302: as a defensive-pact member, three ally losses were reported as 'our losses 1, LOST')
    fought = {str(x) for k in ('attackers', 'defenders') for x in _as_list_any(b.get(k))}
    return {'our_losses': int(num(f'{we}_losses')), 'their_losses': int(num(f'{they}_losses')),
            'our_exhaustion_added_pct': round(num(f'{we}_war_exhaustion') * 100, 2),
            'their_exhaustion_added_pct': round(num(f'{they}_war_exhaustion') * 100, 2),
            'we_won': (b.get('attacker_victory') == 'yes') == (war_side == 'attacker'),
            'we_fought': True if me is None or not fought else str(me) in fought}


@action('list_wars', '我方参与的战争（只读）：交战双方、我方阵营、战争目标、双方厌战度（0–100%）、最近的战斗。被宣战后先看这里。'
        '求和：run_action propose_diplomacy {action:"action_offer_peace", country_id: 对方主战国}',
        params={'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_wars(ctx, max_age_s: float = 60) -> dict:
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    countries = s.countries()

    def cname(cid):
        c = countries.get(str(cid))
        return render(c.get('name')) if isinstance(c, dict) else str(cid)

    out = []
    occ = None
    for wid, w in (s._section('war') or {}).items():
        if not isinstance(w, dict):
            continue
        att = [x for x in (w.get('attackers') or []) if isinstance(x, dict)]
        dfn = [x for x in (w.get('defenders') or []) if isinstance(x, dict)]
        side = 'attacker' if any(str(x.get('country')) == me for x in att) else (
            'defender' if any(str(x.get('country')) == me for x in dfn) else None)
        if not side:
            continue

        def pct(v):
            try:
                return round(float(v) * 100, 1)
            except (TypeError, ValueError):
                return None

        battles = [b for b in (w.get('battles') or []) if isinstance(b, dict)]
        enemies = {str(x.get('country')) for x in (dfn if side == 'attacker' else att)}
        if occ is None:
            occ = _occupation_ctx(s, me)
        ours = att if side == 'attacker' else dfn
        our_role = next((x.get('call_type') for x in ours if str(x.get('country')) == me), None)
        lead = next((x.get('country') for x in ours if x.get('call_type') == 'primary'), None)
        out.append({
            'war_id': wid, 'name': render(w.get('name')), 'start_date': w.get('start_date'), 'our_side': side,
            # minister 2364.05: only the primary on each side can send peace offers (game: "Only the main attacker or
            # defender can send offers"); a co-belligerent leaves the war through its war leader
            'our_role': our_role, 'our_war_leader': None if our_role == 'primary' or lead is None else
            {'country_id': lead, 'name': cname(lead)},
            'attackers': [{'country_id': x.get('country'), 'name': cname(x.get('country')), 'role': x.get('call_type')} for x in att],
            'defenders': [{'country_id': x.get('country'), 'name': cname(x.get('country')), 'role': x.get('call_type')} for x in dfn],
            'attacker_war_goal': (w.get('attacker_war_goal') or {}).get('type'),
            'defender_war_goal': (w.get('defender_war_goal') or {}).get('type') if w.get('have_defender_war_goal') == 'yes' else None,
            'attacker_war_exhaustion_pct': pct(w.get('attacker_war_exhaustion')),
            'defender_war_exhaustion_pct': pct(w.get('defender_war_exhaustion')),
            # 存档原样字段：*_force_peace = yes 时带日期（ENFORCE_STATUS_QUO_MONTHS = 24）；哪一方能强制现状、到期后怎样，未在游戏里核实
            'force_peace': {k: w.get(k) for k in ('attacker_force_peace', 'attacker_force_peace_date',
                                                   'defender_force_peace', 'defender_force_peace_date') if w.get(k) is not None} or None,
            'battles': len(battles),
            'last_battles': [{**{k: b.get(k) for k in ('date', 'type', 'system')}, **battle_from_our_side(b, side, me)} for b in battles[-3:]],
            'occupation': _war_occupation(s, me, enemies, occ),
        })
    return {'snapshot_date': s.date, 'wars': out,
            'note': '厌战度满 100% 的一方会被迫接受现状和平（status quo）。只有主攻方 / 主守方能求和。'
                    'occupation：星系控制方（controller）= 星系恒星的 controller；没有殖民地的星系，舰队把敌方恒星基地打瘫就算占领（不用陆军），'
                    '之后基地不再开火（battles 不增加），船体会回满。有殖民地的星系要先用陆军占领殖民地。维持现状议和时，'
                    '我方占领且宣称过的星系归我方（游戏规则；本工具未实测）。'
                    'AI 接受现状求和的倾向（defines）：-75 + 100×对方厌战度，厌战度高再 +100，僵持战争再 +75'}


def _occupation_ctx(s, me: str) -> dict:
    """占领判断要的公共数据：星系 → (所有者, 控制方)；迷雾内可见星系集合。"""
    G = s._section('galactic_object') or {}
    P = (s._section('planets') or {}).get('planet') or {}
    owners = _system_owners(s)
    ctrl = {}
    for sysid, g in G.items():
        if not isinstance(g, dict):
            continue
        pl = g.get('planet')
        pl = pl if isinstance(pl, list) else ([pl] if pl is not None else [])
        if pl:
            c = (P.get(str(pl[0])) or {}).get('controller')
            if c is not None:
                ctrl[str(sysid)] = str(c)
    seen = set(map(str, _visible_systems(s, 1)))
    F = s._section('fleet') or {}
    for f in s.fleets_of(me):
        loc = fleet_system_id(F.get(str(f['fleet_id'])))
        if loc is not None:
            seen.add(loc)
            for h in (G.get(loc) or {}).get('hyperlane') or []:
                seen.add(str(h.get('to')))
    for sysid, g in G.items():
        disc = (g or {}).get('discovery') if isinstance(g, dict) else None
        disc = disc if isinstance(disc, list) else ([disc] if disc is not None else [])
        if me in map(str, disc):
            seen.add(str(sysid))
    return {'G': G, 'P': P, 'owners': owners, 'ctrl': ctrl, 'seen': seen}


def _war_occupation(s, me: str, enemies: set, occ: dict) -> dict:
    """一场战争里的占领情况（迷雾：只看我方已探索 / 视野内的星系；我方自己的星系总能看到）。"""
    G, P, owners, ctrl, seen = occ['G'], occ['P'], occ['owners'], occ['ctrl'], occ['seen']
    we_hold, they_hold, claims = [], [], []
    for sysid, c in ctrl.items():
        o = owners.get(sysid)
        if o in enemies and c == me and sysid in seen:
            we_hold.append({'system_id': int(sysid), 'system': s._system_name(sysid)})
        elif o == me and c != me:
            they_hold.append({'system_id': int(sysid), 'system': s._system_name(sysid), 'controller': c})
    for sysid, g in G.items():
        if not isinstance(g, dict) or owners.get(str(sysid)) not in enemies:
            continue
        cl = g.get('claims')
        cl = cl if isinstance(cl, list) else ([cl] if cl is not None else [])
        if any(isinstance(x, dict) and str(x.get('owner')) == me for x in cl):
            c = ctrl.get(str(sysid)) if str(sysid) in seen else None
            claims.append({'system_id': int(sysid), 'system': s._system_name(sysid),
                           'occupied_by_us': None if c is None else c == me,
                           'has_colony': any((P.get(str(q)) or {}).get('colony') is not None for q in (g.get('planet') or []))})
    cols_we, cols_they = [], []
    for pid, p in P.items():
        if not isinstance(p, dict) or p.get('colony') is None or p.get('controller') is None:
            continue
        o, c = str(p.get('owner')), str(p.get('controller'))
        sysid = str((p.get('coordinate') or {}).get('origin'))
        if o in enemies and c == me:
            cols_we.append({'planet_id': int(pid), 'system_id': int(sysid)})
        elif o == me and c != me:
            cols_they.append({'planet_id': int(pid), 'system_id': int(sysid), 'controller': c})
    known = set(map(str, s.known_country_ids()))
    for row in they_hold:
        cb = _claims_by_others(G.get(str(row['system_id'])) or {}, me, known)
        row['claimed_by'] = [x['country_id'] for x in cb]
        row['controller_claims_it'] = row['controller'] in row['claimed_by']
    return {'systems_we_occupy': we_hold, 'colonies_we_occupy': cols_we,
            'our_systems_enemy_occupies': they_hold, 'our_colonies_enemy_occupies': cols_they,
            'our_claims_in_enemy_territory': claims}


def _claims_by_others(g: dict, me: str, known: set) -> list[dict]:
    """星系上别国（我方已接触的）的宣称：[{country_id, claims, date}]。"""
    cl = g.get('claims') if isinstance(g, dict) else None
    cl = cl if isinstance(cl, list) else ([cl] if cl is not None else [])
    out = []
    for x in cl:
        if not isinstance(x, dict):
            continue
        o = str(x.get('owner'))
        if o == me or o not in known:
            continue
        try:
            n = int(float(x.get('claims')))
        except (TypeError, ValueError):
            n = None
        out.append({'country_id': o, 'claims': n, 'date': x.get('date')})
    return out


@action('list_claims_on_us', '我方星系上的他国宣称（只读，地图宣称提示同款数据）：每个被宣称 / 被占领的我方星系，'
        '谁宣称（宣称次数、日期）、现在谁控制、星系里的殖民地由谁控制，以及维持现状议和时可能被割走的星系'
        '（控制方 = 宣称方 且与我交战）。现状议和前先看这里。',
        params={'war_id': '只看这场战争的敌方（list_wars 的 war_id）；省略 = 我方所有战争的敌方',
                'only_occupied': 'true = 只列被敌方占领的星系，默认 false',
                'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_claims_on_us(ctx, war_id=None, only_occupied: bool = False, max_age_s: float = 60) -> dict:
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    countries = s.countries()

    def cname(cid):
        c = countries.get(str(cid))
        return render(c.get('name')) if isinstance(c, dict) else str(cid)

    enemies: dict[str, list] = {}
    our_wars = []
    for wid, w in (s._section('war') or {}).items():
        if not isinstance(w, dict):
            continue
        att = {str(x.get('country')) for x in (w.get('attackers') or []) if isinstance(x, dict)}
        dfn = {str(x.get('country')) for x in (w.get('defenders') or []) if isinstance(x, dict)}
        if me not in att and me not in dfn:
            continue
        our_wars.append(str(wid))
        if war_id is not None and str(wid) != str(war_id):
            continue
        for e in (dfn if me in att else att):
            enemies.setdefault(e, []).append(str(wid))
    if war_id is not None and str(war_id) not in our_wars:
        return {'error': f'war {war_id} 不是我方参与的战争', 'our_wars': our_wars}

    occ = _occupation_ctx(s, me)
    G, P, owners, ctrl = occ['G'], occ['P'], occ['owners'], occ['ctrl']
    known = set(map(str, s.known_country_ids()))
    rows = []
    for sysid, g in G.items():
        if not isinstance(g, dict) or owners.get(str(sysid)) != me:
            continue
        cb = _claims_by_others(g, me, known)
        c = ctrl.get(str(sysid))
        occupied = c is not None and c != me
        if only_occupied and not occupied:
            continue
        if not cb and not occupied:
            continue
        claimants = {x['country_id'] for x in cb}
        pl = g.get('planet')
        pl = pl if isinstance(pl, list) else ([pl] if pl is not None else [])
        cols = []
        for q in pl:
            p = P.get(str(q)) or {}
            if p.get('colony') is None:
                continue
            pc = str(p.get('controller', p.get('owner')))
            cols.append({'planet_id': int(q), 'name': render(p.get('name')), 'owner': str(p.get('owner')),
                         'controller': pc, 'controller_name': cname(pc)})
        rows.append({
            'system_id': int(sysid), 'system': s._system_name(sysid),
            'controller': c, 'controller_name': cname(c) if c is not None else None,
            'occupied_by_enemy': occupied,
            'claimed_by': [{**x, 'name': cname(x['country_id']), 'at_war_with_us': x['country_id'] in enemies}
                           for x in sorted(cb, key=lambda x: -(x['claims'] or 0))],
            'colonies': cols,
            'occupied_by_claimant': occupied and c in claimants,
            'lost_in_status_quo': occupied and c in claimants and c in enemies,
        })
    rows.sort(key=lambda r: (not r['lost_in_status_quo'], not r['occupied_by_enemy'], r['system_id']))
    lost = [r for r in rows if r['lost_in_status_quo']]
    return {
        'snapshot_date': s.date, 'war_id': war_id, 'enemies': {e: cname(e) for e in enemies},
        'systems': rows,
        'summary': {'claimed_or_occupied_systems': len(rows),
                    'occupied_by_enemy': sum(r['occupied_by_enemy'] for r in rows),
                    'lost_in_status_quo': [{'system_id': r['system_id'], 'system': r['system'],
                                            'to': r['controller_name'],
                                            'colonies': [q['planet_id'] for q in r['colonies']]} for r in lost]},
        'note': '数据 = 存档 galactic_object.claims（地图宣称提示的来源），只列我方已接触国家的宣称。'
                '维持现状议和：游戏本地化 WAROVERVIEW_STATUS_QUO_DESC 原话"无视战争目标，双方夺取已占领的宣称"，'
                '所以 lost_in_status_quo = 敌方占领着且宣称过的我方星系（与我交战的国家）。'
                '星系里殖民地是否一起割让、只占恒星基地不占殖民地时怎样，本工具未在游戏里核实。'
                '要保住一个星系：夺回它（打瘫敌方在该星系的占领 / 陆军收复殖民地）后再议和。',
    }


def _split_acceptance(msg: str) -> tuple[str, dict | None]:
    """DLL 在提案 dry-run 后附 " | AI acceptance N: 构成…"，拆成 (原话, {value, breakdown})。"""
    import re
    m = re.search(r' \| AI acceptance (-?\d+): ?(.*)$', msg or '')
    if not m:
        return msg, None
    # some values carry decimals ("Neutral attitude: -10.0 Has an Imperialist Faction: -20"): cut at the point they left
    # ".0 Has an Imperialist Faction" as the next key (minister 2302.01)
    parts = re.findall(r'([^:]+?): ([+-]\d+(?:\.\d+)?)', m.group(2))
    num = {k.strip(): float(v) for k, v in parts}
    return msg[:m.start()], {'value': int(m.group(1)), 'breakdown': {k: int(v) if v.is_integer() else v for k, v in num.items()},
                             'note': '> 0 对方 AI 大概率接受（以游戏为准）'}


@action('list_diplomatic_options', '对某个已接触国家现在能发哪些外交提案（只读，游戏逐个校验，带被拒原因原话）。宣战不在其列',
        params={'country_id': '对方国家 ID（get_diplomacy 里的）',
                'include_all': '列出全部不能发的行动（默认只列防御 / 研究 / 商业 / 互不侵犯 / 使馆等常用几项）'})
def _list_diplomatic_options(ctx, country_id, include_all: bool = False) -> dict:
    s = ctx.snapshot(300)
    cid = str(int(country_id))
    if cid not in s.known_country_ids():
        raise ValueError(f'国家 {cid} 还没接触过（战争迷雾）')
    pipe = ctx.pipe()
    ok, no = [], []
    rules = _diplo_independence()
    for k in _diplo_keys():
        r = pipe.request('diplo_propose', action=k, target_country=int(cid), dry_run=True)
        msg, acc = _split_acceptance(r.get('output') or r.get('error') or '')
        if r.get('game_ok'):
            ok.append({'action': k, 'ai_acceptance': acc} if acc else k)
        elif 'unknown diplomatic action' not in msg and 'could not create' not in msg:
            row = {'action': k, 'why_not': msg.replace('game rejected the proposal: ', '')}
            if acc:
                row['ai_acceptance'] = acc
            _add_our_reason(s, row, msg, k, cid, rules)
            no.append(row)
    sub = _subjugation_request(ctx, cid, '', True)  # its own op: the proposal carries an agreement preset
    row = {'action': 'propose_subjugation', 'preset': sub.get('preset')}
    if sub.get('ai_acceptance'):
        row['ai_acceptance'] = sub['ai_acceptance']
    if sub['ok']:
        ok.append(row)
    else:
        no.append({**row, 'why_not': sub['output'].replace('game rejected the proposal: ', '')})
    # "Requires Positive Relations OR 20 Trust"（common/diplomatic_actions/00_actions.txt 的 requires_20_trust_or_good）：
    # opinion_level { who = from level >= good }（OPINION_GOOD = 300，defines）或 from 对我方 trust >= 20。
    # 用于防御条约 / 商业协定 / 研究协议 / 移民 / 中转站条约 / 联邦准成员。另一条独立要求：有使馆 或 外交网络传统。
    gate = None
    if any('Trust' in x['why_not'] for x in no):
        rel = next((r for r in s.diplomacy()['relations'] if str(r['country_id']) == cid), {}) or {}
        gate = {'rule': 'opinion >= 300（Good 档）OR 对方对我方信任 >= 20（二者满足其一）',
                'opinion_now': rel.get('our_view_of_them'), 'their_opinion_of_us': rel.get('their_view_of_us'),
                'their_trust_in_us': rel.get('their_trust_in_us'),
                'note': '脚本写的是 opinion_level{who=from}，按惯例是我方（提案方）对对方的看法；存档里两个方向读出来目前相同。'
                        '另需：有使馆（action_embassy 被接受）或外交网络传统（tr_diplomacy_diplomatic_networking）'}
    hidden = 0
    if not include_all:
        keep = [x for x in no if x['action'] in _DIPLO_INTEREST]
        hidden = len(no) - len(keep)
        no = keep
    return {'country_id': int(cid), 'can_propose_now': ok, 'cannot': no, 'cannot_hidden': hidden, 'trust_or_good_gate': gate,
            'note': '发：run_action propose_diplomacy {action, country_id}。发出后由对方 AI 决定接不接受。'
                    '其余不能发的行动用 include_all=true 看。likely_reason = 游戏没给原因时本工具按存档和脚本推断的，不是游戏原话；also_blocked_by = 游戏给了别的原因，但还有这条它没说的障碍（同样是推断）'}


_DIPLO_INTEREST = {'action_form_defensive_pact', 'action_form_research_agreement', 'action_form_commercial_pact',
                   'action_form_non_aggression_pact', 'action_embassy', 'action_guarantee_independence', 'action_form_migration_pact',
                   'propose_subjugation'}


def _agreement_presets() -> dict[str, dict]:
    """common/agreement_presets: key -> its terms {term: value} (discrete terms and resource shares; resource shares are
    fractions paid by the subject, negative = paid by the overlord)."""
    from . import config
    from .clausewitz import parse_script
    out = {}
    for f in sorted((config.GAME_DIR / 'common' / 'agreement_presets').glob('*.txt')):
        try:
            d = parse_script(f.read_bytes())
        except Exception:  # noqa: BLE001
            continue
        for k, v in (d.items() if isinstance(d, dict) else ()):
            td = v.get('term_data') if isinstance(v, dict) else None
            if isinstance(td, dict):
                out[k] = {str(t['key']): t.get('value') for part in ('discrete_terms', 'resource_terms')
                          for t in _as_list_any(td.get(part)) if isinstance(t, dict) and 'key' in t}
    return out


def _subjugation_request(ctx, cid: str, preset: str, dry_run: bool) -> dict:
    """The native op: we are always the overlord (the core reads the direction back from the game's object and refuses otherwise)."""
    import re
    r = ctx.pipe().request('subjugate', target_country=int(cid), preset=preset, dry_run=dry_run)
    msg, acc = _split_acceptance(r.get('output') or r.get('error') or '')
    out = {'ok': bool(r.get('game_ok')), 'output': msg, 'dry_run': dry_run}
    m = re.match(r'\[preset (\w+)\] ', msg)
    if m:
        out['preset'], out['output'] = m.group(1), msg[m.end():]
    # The game's text loses the resource icon ("Lacking |1 72"). A subject agreement costs influence only (defines
    # AGREEMENT_PROPOSE_INFLUENCE_COST + loyalty change x AGREEMENT_LOYALTY_DELTA_MULT; at 28.26 influence 2302.03 the
    # game lacked 72 of 100 and 97 of 125). Two amounts would be something else: left as the game wrote them.
    out['output'] = re.sub(r'Lacking \|1 (\d+(?:\.\d+)?)(?! ?[|\d.])', r'Lacking \1 influence', out['output'])
    if acc:
        out['ai_acceptance'] = acc
    return out


@action('propose_subjugation', '【会改动游戏】要求对方成为【我方】的附庸（外交界面"要求臣服"）：我方永远是宗主，绝不会反过来。'
        '先 dry_run：返回游戏拒绝原话、对方 AI 接受度和构成、协议条款、可选的协议类型。对方决定接不接受',
        params={'country_id': '对方国家 ID', 'preset': '协议类型键（offered_presets 里的），默认用界面的默认类型',
                'dry_run': '只校验，默认 false'})
def _propose_subjugation(ctx, country_id, preset: str = '', dry_run: bool = False) -> dict:
    s = ctx.snapshot(300)
    cid = str(int(country_id))
    if cid not in s.known_country_ids():
        raise ValueError(f'国家 {cid} 还没接触过（战争迷雾）')
    offered = ctx.pipe().request('subject_presets', target_country=int(cid))
    out = _subjugation_request(ctx, cid, str(preset or ''), bool(dry_run))
    if offered.get('game_ok'):
        out['offered_presets'] = [x for x in (offered.get('output') or '').split(',') if x]
    terms = _agreement_presets().get(out.get('preset') or '')
    if terms is not None:
        out['terms'] = terms
        out['terms_note'] = 'from the preset file; resource_subsidies = share the subject pays us, negative = we pay them'
    if not out['ok'] and _NO_TEXT in out['output']:
        why = _blank_refusal_reason(s, 'action_demand_subjugation', cid, _diplo_independence())
        if why:
            out['likely_reason'] = why
    if out['ok'] and not dry_run:
        out['unconfirmed_hint'] = 'the proposal was sent: they become our subject only if they accept it; get_diplomacy shows it then'
    return out


@action('propose_diplomacy', '【会改动游戏】向已接触国家发外交提案 / 行动——和外交界面点按钮一样（游戏校验，对方 AI 决定是否接受）。'
        '（2026-11-30 修正：之前双方写反，实际是"以对方名义向我方提案"，旧的提案都无效。dry_run 带对方 AI 接受度和构成）'
        '例：action_embassy（建使馆）、action_form_non_aggression_pact、action_form_research_agreement、action_offer_peace（求和）',
        params={'action': '行动键（list_diplomatic_options 里的）', 'country_id': '对方国家 ID', 'dry_run': '只校验，默认 false'})
def _propose_diplomacy(ctx, action: str, country_id, dry_run: bool = False) -> dict:
    s = ctx.snapshot(300)
    cid = str(int(country_id))
    if cid not in s.known_country_ids():
        raise ValueError(f'国家 {cid} 还没接触过（战争迷雾）')
    if action in _DIPLO_BLOCK:
        raise ValueError(f'{action} 不走这里（宣战用 declare_war；贸易协定要条款、使节类用 assign_envoy；'
                         '要对方成为我方附庸用 propose_subjugation；请求成为对方附庸不提供）')
    r = ctx.pipe().request('diplo_propose', action=str(action), target_country=int(cid), dry_run=bool(dry_run))
    msg, acc = _split_acceptance(r.get('output') or r.get('error') or '')
    out = {'ok': bool(r.get('game_ok')), 'output': msg, 'dry_run': bool(dry_run)}
    if acc:
        out['ai_acceptance'] = acc
    if not out['ok']:
        _add_our_reason(s, out, msg, str(action), cid, _diplo_independence())
    elif not dry_run:
        out['unconfirmed_hint'] = ('the order was sent. If it needs the other side\'s consent (pacts, federation, migration ...), '
                                   'nothing changes in the save until they answer; get_diplomacy shows it once they accept')
    return out


@action('empire_stats', '实时国家数据（只读，直接读游戏内存，不用导出快照）：海军容量已用 / 上限、我方正在进行的战争数。超上限时舰船维护费按超出比例上涨',
        params={'max_age_s': '已用量取自快照，最大陈旧秒数，默认 60'})
def _empire_stats(ctx, max_age_s: float = 60) -> dict:
    r = ctx.pipe().request('empire_stats')
    s = ctx.snapshot(max_age_s)
    _, c = s.country(None)
    used = c.get('used_naval_capacity')
    mx = r.get('naval_capacity_max')
    out = {'naval_capacity_used': float(used) if used is not None else None, 'naval_capacity_max': mx,
           'wars_in_progress': r.get('wars'), 'snapshot_date': s.date}
    if out['naval_capacity_used'] is not None and mx:
        out['naval_over_cap'] = out['naval_capacity_used'] > mx
        out['naval_over_by_pct'] = round((out['naval_capacity_used'] / mx - 1) * 100, 1) if out['naval_over_cap'] else 0
    out['note'] = '上限来自游戏实时计算（sub_80e540，和顶栏一致）；提高办法：锚地模块、科技、传统、政策'
    try:  # the empty defence council seat costs -25% of the cap (00_defines NAVAL_CAPACITY_NO_LEADER_PENALTY)
        from . import actions_leaders
        ds = actions_leaders._defense_seat(s)
        if ds is not None:
            if ds['vacant'] and mx:
                ds['max_if_filled_est'] = round(mx / (1 + ds['penalty']))
            out['naval_defense_seat'] = ds
    except Exception as e:  # noqa: BLE001
        out['naval_defense_seat'] = {'error': f'{type(e).__name__}: {e}'}
    try:  # fleet command limit (per fleet): estimate from the save; an admiral's own traits add on top per fleet
        from . import actions_fleets
        est = actions_fleets._command_limit_estimate(s)
        out['fleet_command_limit_est'] = {
            'limit': est['limit'], 'galaxy_mult': est['galaxy_mult'],
            'sources': [f"{x['source']} {x['modifier']} {x['value']:+g}" for x in est['sources']],
            'unresolved': est['unresolved'],
            'note': 'estimate from the save (base 50 + techs / traditions / perks / civics), not the live game value; '
                    "an admiral's traits add per fleet (merge_fleets / alerts use the fleet's own estimate)"}
    except Exception as e:  # noqa: BLE001 - the live naval numbers above must still come back
        out['fleet_command_limit_est'] = {'error': f'{type(e).__name__}: {e}'}
    return out


# ---------------- naval capacity breakdown (minister 2390.04: the cap fell by a quarter and nothing said why) -------
# max = (NAVAL_CAPACITY_BASE + country_naval_cap_add) * (1 + country_naval_cap_mult [+ the empty seat penalty]) * galaxy
# setup multiplier. The add total is read from the game with `check_modifier_value` probes on our own country (integer
# values only: the result is the ceiling); the part from jobs comes from common/pop_jobs and the save's filled jobs.
_naval_add_cache: dict = {}
_NAVAL_ADD_RANGE = (-1000, 20000)


def _naval_history_path():
    import os
    import tempfile
    from pathlib import Path
    return Path(os.environ.get('LOCALAPPDATA') or tempfile.gettempdir()) / 'stellaris_mcp' / 'naval_history.json'


def _naval_history_load() -> dict:
    import json
    try:
        d = json.loads(_naval_history_path().read_text(encoding='utf-8'))
        return d if isinstance(d, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _naval_history_save(d: dict) -> None:
    import json
    try:
        f = _naval_history_path()
        f.parent.mkdir(parents=True, exist_ok=True)
        keep = dict(sorted(d.items())[-36:])
        f.write_text(json.dumps(keep), encoding='utf-8')
    except OSError:
        pass


def _naval_base() -> float:
    from . import config
    try:
        import re
        m = re.search(rb'NAVAL_CAPACITY_BASE\s*=\s*(-?[\d.]+)', (config.GAME_DIR / 'common' / 'defines' / '00_defines.txt').read_bytes())
        if m:
            return float(m.group(1))
    except Exception:  # noqa: BLE001
        pass
    return 50.0


@functools.lru_cache(maxsize=1)
def _job_naval_values() -> dict:
    """{job: country_naval_cap_add per filled job} from the jobs' untriggered country_modifier (common/pop_jobs)."""
    from . import config
    from .clausewitz import parse_script
    out = {}
    for f in sorted((config.GAME_DIR / 'common' / 'pop_jobs').glob('*.txt')):
        try:
            d = parse_script(f.read_bytes())
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(d, dict):
            continue
        local = {k: v for k, v in d.items() if isinstance(k, str) and k.startswith('@')}
        for job, body in d.items():
            if not isinstance(body, dict) or str(job).startswith('@'):
                continue
            mods = body.get('country_modifier')
            for m in (mods if isinstance(mods, list) else [mods]):
                v = m.get('country_naval_cap_add') if isinstance(m, dict) else None
                if isinstance(v, str) and v.startswith('@'):
                    v = local.get(v)
                try:
                    out[job] = out.get(job, 0.0) + float(v)
                except (TypeError, ValueError):
                    continue
    return out


# Where country_naval_cap_add comes from besides jobs (game files, 4.6.2 survey). category -> common/ subfolder.
_NAVAL_SOURCE_DIRS = {
    'technology': 'technology', 'traditions': 'traditions', 'ascension_perks': 'ascension_perks',
    'civics': 'governments/civics', 'starbase_modules': 'starbase_modules', 'starbase_buildings': 'starbase_buildings',
    'megastructures': 'megastructures', 'traits': 'traits', 'relics': 'relics', 'static_modifiers': 'static_modifiers',
}
_NAVAL_COND_KEYS = ('potential', 'trigger', 'triggered_modifier', 'triggered_country_modifier')


def _naval_potential(cond) -> dict:
    """A triggered block's condition -> {'starbase_building': X} when it is only has_starbase_building (resolvable from
    the save), else {'condition': short text}."""
    if isinstance(cond, dict):
        rest = {k: v for k, v in cond.items() if not (k == 'is_scope_valid' and v == 'yes')}
        if list(rest) == ['has_starbase_building'] and isinstance(rest['has_starbase_building'], str):
            return {'starbase_building': rest['has_starbase_building']}
        return {'condition': ', '.join(sorted(str(k) for k in rest))[:120] or '?'}
    return {'condition': str(cond)[:120]}


def _naval_walk(body, local: dict):
    """(fixed {block: value}, triggered [{'value', ...condition}]) for country_naval_cap_add anywhere in one definition.
    A value inside a block that has a potential / trigger, or whose block name starts with 'triggered', is triggered."""
    from .actions_fleets import _svar_num
    fixed: dict = {}
    trig: list = []
    stack = [(body, None, None)]  # (node, top block name, condition or None)
    while stack:
        node, block, cond = stack.pop()
        if isinstance(node, list):
            stack.extend((x, block, cond) for x in node)
            continue
        if not isinstance(node, dict):
            continue
        here = cond
        if here is None and block is not None:  # the definition's own potential is a build / adopt condition
            for ck in ('potential', 'trigger'):
                if ck in node:
                    here = _naval_potential(node[ck])
                    break
        for k, v in node.items():
            if k == 'country_naval_cap_add':
                for one in (v if isinstance(v, list) else [v]):
                    x = _svar_num(local.get(one, one)) if isinstance(one, str) else _svar_num(one)
                    if x is None:
                        continue
                    if here is None and not str(block or '').startswith('triggered'):
                        fixed[block or '(top)'] = fixed.get(block or '(top)', 0.0) + x
                    else:
                        trig.append({'value': x, 'block': block or '(top)', **(here or {'condition': block or '?'})})
            elif isinstance(v, (dict, list)) and k not in ('potential', 'trigger', 'allow', 'possible', 'prerequisites'):
                stack.append((v, block if block is not None else k, here))
    return fixed, trig


@functools.lru_cache(maxsize=1)
def _naval_source_defs() -> dict:
    """{category: {key: {'fixed': {block: value}, 'triggered': [...]}}} for every definition that touches
    country_naval_cap_add (game files only)."""
    from . import config
    from .clausewitz import parse_script
    out: dict = {}
    for cat, sub in _NAVAL_SOURCE_DIRS.items():
        for f in sorted((config.GAME_DIR / 'common' / sub).glob('*.txt')):
            try:
                raw = f.read_bytes()
                if b'country_naval_cap_add' not in raw:
                    continue
                d = parse_script(raw)
            except Exception:  # noqa: BLE001
                continue
            if not isinstance(d, dict):
                continue
            local = {k: v for k, v in d.items() if isinstance(k, str) and k.startswith('@')}
            for key, body in d.items():
                if str(key).startswith('@') or not isinstance(body, (dict, list)):
                    continue
                fixed, trig = _naval_walk(body, local)
                if fixed or trig:
                    out.setdefault(cat, {})[str(key)] = {'fixed': fixed, 'triggered': trig}
    return out


def _naval_add_sources(s) -> dict:
    """Additions to naval capacity we can name from the save + game files (jobs excluded: the breakdown has them).
    {'sources': [{source, category, count, each, adds}], 'total', 'unresolved': [...]}. An estimate, not the game's
    own sum: conditions other than has_starbase_building are listed, not evaluated."""
    defs = _naval_source_defs()
    _, c = s.country(str(s.player_country_id()))
    rows: list = []
    unres: list = []

    def add(cat, key, count=1, level=None, only=None, sb_buildings=None):
        d = (defs.get(cat) or {}).get(key)
        if not d or not count:
            return
        each = sum(v for b, v in d['fixed'].items() if only is None or b == only)
        mult = level if level else 1
        for t in d['triggered']:
            if only is not None and t['block'] != only:
                continue
            b = t.get('starbase_building')
            if b is not None and sb_buildings is not None:
                n = sum(1 for bs in sb_buildings if b in bs)
                if n:
                    rows.append({'source': f'{key} with {b}', 'category': cat, 'count': n, 'each': t['value'],
                                 'adds': round(n * t['value'], 1)})
            else:
                unres.append({'source': key, 'category': cat, 'value_if_active': t['value'], 'count': count,
                              'condition': t.get('condition') or f'has_starbase_building = {b}'})
        if each:
            row = {'source': key, 'category': cat, 'count': count, 'each': each, 'adds': round(count * mult * each, 1)}
            if level:
                row['level'] = level
            rows.append(row)

    ts = c.get('tech_status') or {}
    techs = [str(x) for x in _as_list_any(ts.get('technology'))]
    levels = _as_list_any(ts.get('level'))
    for i, t in enumerate(techs):
        lv = None
        if 'repeatable' in t and len(levels) == len(techs):
            try:
                lv = int(levels[i])
            except (TypeError, ValueError):
                lv = None
        add('technology', t, level=lv)
    for x in _as_list_any(c.get('traditions')):
        add('traditions', str(x))
    for x in _as_list_any(c.get('ascension_perks')):
        add('ascension_perks', str(x))
    gov = c.get('government') or {}
    for x in [*_as_list_any(gov.get('civics')), *([gov['origin']] if gov.get('origin') else [])]:
        add('civics', str(x))
    # Seated councillors: a trait's councilor_modifier applies while the leader sits on the council.
    CP = s._section('council_positions') or {}
    CP = CP.get('council_positions', CP)
    pos = {str(p) for p in _as_list_any(gov.get('council_positions'))}
    seated = {str((CP.get(p) or {}).get('leader')) for p in pos if (CP.get(p) or {}).get('leader') is not None}
    L = s._section('leaders') or {}
    for lid, ld in L.items():
        if not isinstance(ld, dict):
            continue
        cl = ld.get('council_location')
        if str(lid) in seated or (isinstance(cl, dict) and cl.get('type') == 'council_position' and str(cl.get('id')) in pos):
            for tr in _as_list_any(ld.get('traits')):
                add('traits', str(tr), only='councilor_modifier')
    # Our starbases: modules and buildings, with the has_starbase_building conditions checked per starbase.
    sm = (s._section('starbase_mgr') or {}).get('starbases') or {}
    go = s._section('galactic_object') or {}
    mods: dict = {}
    blds: dict = {}
    per_sb_mods: dict = {}
    for sysid in s.owned_system_ids():
        for sb in _as_list_any((go.get(sysid) or {}).get('starbases')):
            e = sm.get(str(sb))
            if not isinstance(e, dict):
                continue
            ms = [str(v) for v in ((e.get('modules') or {}).values() if isinstance(e.get('modules'), dict) else [])]
            bs = {str(v) for v in ((e.get('buildings') or {}).values() if isinstance(e.get('buildings'), dict) else [])}
            for m in ms:
                mods[m] = mods.get(m, 0) + 1
                per_sb_mods.setdefault(m, []).append(bs)
            for b in bs:
                blds[b] = blds.get(b, 0) + 1
    for m, n in mods.items():
        add('starbase_modules', m, count=n, sb_buildings=per_sb_mods[m])
    for b, n in blds.items():
        add('starbase_buildings', b, count=n)
    MS = s._section('megastructures') or {}
    types: dict = {}
    for mid in _as_list_any(c.get('owned_megastructures')):
        t = (MS.get(str(mid)) or {}).get('type')
        if t:
            types[str(t)] = types.get(str(t), 0) + 1
    for t, n in types.items():
        add('megastructures', t, count=n)
    for x in _as_list_any(c.get('relics') or c.get('owned_relics')):
        add('relics', str(x))
    tm = [str(it.get('modifier')) for it in _as_list_any((c.get('timed_modifier') or {}).get('items')) if isinstance(it, dict)]
    for x in tm:
        add('static_modifiers', x)
    rows.sort(key=lambda r: -abs(r['adds']))
    return {'sources': rows, 'total': round(sum(r['adds'] for r in rows), 1), 'unresolved': unres}


@functools.lru_cache(maxsize=1)
def _fed_contribution_laws() -> dict:
    """{law: federation_fleet_contribution_factor, '@cooldown': days} from common/federation_laws (fleet contribution laws).
    Each member transfers factor x its naval capacity to the federation fleet (loc: "Members transfer 10% of their Naval
    Capacity to the federation")."""
    from . import config
    from .clausewitz import parse_script
    out: dict = {}
    for f in sorted((config.GAME_DIR / 'common' / 'federation_laws').glob('*.txt')):
        try:
            d = parse_script(f.read_bytes())
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(d, dict):
            continue
        local = {k: v for k, v in d.items() if isinstance(k, str) and k.startswith('@')}
        for law, body in d.items():
            if not isinstance(body, dict) or str(law).startswith('@'):
                continue
            for m in _as_list_any(body.get('modifier')):
                v = m.get('federation_fleet_contribution_factor') if isinstance(m, dict) else None
                if v is None:
                    continue
                if isinstance(v, str) and v.startswith('@'):
                    v = local.get(v)
                try:
                    out[str(law)] = float(v)
                except (TypeError, ValueError):
                    continue
                if '@cooldown' in local and '@cooldown' not in out:
                    try:
                        out['@cooldown'] = int(float(local['@cooldown']))
                    except (TypeError, ValueError):
                        pass
    return out


def _days_to_date(n: int) -> str:
    return f'{n // 360}.{(n % 360) // 30 + 1:02d}.{n % 30 + 1:02d}'


def _fed_contribution(s, c) -> dict | None:
    """Our federation's fleet contribution law: the share of our naval capacity transferred to the federation."""
    fid = c.get('federation')
    fed = (s._section('federation') or {}).get(str(fid)) if fid is not None else None
    if not isinstance(fed, dict):
        return None
    fp = fed.get('federation_progression') or {}
    laws = fp.get('laws') if isinstance(fp.get('laws'), dict) else (fed.get('laws') if isinstance(fed.get('laws'), dict) else {})
    defs = _fed_contribution_laws()
    law = laws.get('law_category_fleet_contribution')
    law = str(law) if law is not None else next((str(v) for v in laws.values() if str(v) in defs), None)
    if law is None:
        return None
    factor = defs.get(law)
    row = {'federation_id': str(fid), 'name': _plain_name(fed.get('name')), 'law': law, 'factor': factor,
           'members': [str(m) for m in _as_list_any(fed.get('members'))]}
    tm = (fp.get('timed_modifier') or fed.get('timed_modifier') or {}).get('items')
    for it in _as_list_any(tm):
        if isinstance(it, dict) and it.get('modifier') == 'federation_law_category_fleet_contribution_cooldown':
            try:
                left = int(float(it.get('days')))
            except (TypeError, ValueError):
                break
            row['law_change_cooldown_days_left'] = left
            cd = defs.get('@cooldown')
            if cd and s.date:
                row['enacted_est'] = _days_to_date(_date_days(s.date) - (cd - left))
            break
    return row


def _plain_name(n):
    try:
        from .localisation import render
        r = render(n)
        if r:
            return r
    except Exception:  # noqa: BLE001
        pass
    return n.get('key') if isinstance(n, dict) else n


def _naval_add_probe(ctx, hint) -> int | str:
    """Ceiling of our country_naval_cap_add, or a reason string. Two probes when the hint still holds."""
    from .actions_leaders import _cap_check, _cap_trigger, _cap_true
    mod = 'country_naval_cap_add'

    def gt(k: int) -> bool:
        return _cap_true(ctx, [_cap_trigger(_cap_check(mod, '>', k))])[0]
    if isinstance(hint, int):
        a, b = _cap_true(ctx, [_cap_trigger(_cap_check(mod, '>', hint - 1)), _cap_trigger(_cap_check(mod, '>', hint))])
        if a and not b:
            return hint
    lo, hi = _NAVAL_ADD_RANGE
    if not gt(lo):
        return ('the console scope is not our country right now (something is selected in the game window); '
                'deselect and ask again')
    while hi - lo > 1:  # invariant: add > lo, not (add > hi)
        mid = (lo + hi) // 2
        if gt(mid):
            lo = mid
        else:
            hi = mid
    return hi


@action('naval_capacity_breakdown', 'Naval capacity, read-only: why the cap is what it is. Live cap and used, base, '
        'the total country_naval_cap_add read from the game (a few console trigger probes; integer ceiling), the part '
        'from filled jobs (soldiers ...), the empty defence council seat penalty (-25%), the federation fleet contribution '
        'law (share of our cap transferred to the federation fleet), the implied multiplier, and what '
        'changed since the last recorded month. Cached per game month.',
        params={'max_age_s': 'snapshot age limit for used / jobs / council, default 60'})
def _naval_capacity_breakdown(ctx, max_age_s: float = 60) -> dict:
    from . import actions_economy, actions_leaders
    s = ctx.snapshot(max_age_s)
    month = (s.date or '')[:7]
    live = ctx.pipe().request('empire_stats')
    mx = live.get('naval_capacity_max')
    _, c = s.country(str(s.player_country_id()))
    used = c.get('used_naval_capacity')
    out = {'max': mx, 'used': float(used) if used is not None else None, 'base': _naval_base(), 'snapshot_date': s.date}
    hist = _naval_history_load()
    prev_month = max((m for m in hist if m < month), default=None)
    prev = hist.get(prev_month) if prev_month else None
    if month in _naval_add_cache:
        add = _naval_add_cache[month]
    else:
        hint = (hist.get(month) or prev or {}).get('add')
        try:
            add = _naval_add_probe(ctx, hint if isinstance(hint, int) else None)
        except Exception as e:  # noqa: BLE001
            add = f'probe failed: {type(e).__name__}: {e}'
        if isinstance(add, int):
            _naval_add_cache.clear()
            _naval_add_cache[month] = add
    out['modifier_add_total'] = add if isinstance(add, int) else None
    if not isinstance(add, int):
        out['modifier_add_why'] = add
    # jobs (pop_jobs.planet is the COLONY id; 100 workforce = 1 filled job)
    per = _job_naval_values()
    ours = {str(col_id) for _, _, col_id, _ in actions_economy._plan_colonies(s)}
    by = {}
    for j in (s._section('pop_jobs') or {}).values():
        if not isinstance(j, dict) or str(j.get('planet')) not in ours or j.get('type') not in per:
            continue
        row = by.setdefault(j['type'], {'filled': 0.0, 'per_job': per[j['type']], 'adds': 0.0})
        row['filled'] += float(j.get('workforce') or 0) / 100
    for row in by.values():
        row['filled'] = round(row['filled'], 2)
        row['adds'] = round(row['filled'] * row['per_job'], 1)
    jt = round(sum(r['adds'] for r in by.values()), 1)
    out['jobs'] = {'total': jt, 'by_job': by}
    if isinstance(add, int):
        out['other_add_est'] = round(add - jt, 1)
    try:
        src = _naval_add_sources(s)
        out['other_sources'] = src['sources']
        out['other_sources_total'] = src['total']
        out['other_sources_unresolved'] = src['unresolved']
        if isinstance(add, int):
            out['unexplained'] = round(add - jt - src['total'], 1)
    except Exception as e:  # noqa: BLE001 - the probed numbers above must still come back
        out['other_sources'] = {'error': f'{type(e).__name__}: {e}'}
        src = None
    ds = actions_leaders._defense_seat(s)
    out['defense_seat'] = ds
    vacant = bool(ds and ds['vacant'])
    out['max_if_seat_filled_est'] = round(mx / (1 + ds['penalty'])) if vacant and mx else None
    try:
        fc = _fed_contribution(s, c)
    except Exception as e:  # noqa: BLE001
        fc = {'error': f'{type(e).__name__}: {e}'}
    out['federation_contribution'] = fc
    fac = fc.get('factor') if isinstance(fc, dict) else None
    gross = mx
    if fac and mx and 0 < fac < 1:
        gross = mx / (1 - fac)
        fc['max_before_contribution_est'] = round(gross)
        fc['transferred_est'] = round(gross - mx)
    if isinstance(add, int) and gross and out['base'] + add > 0:
        out['implied_mult'] = round(gross / (out['base'] + add) - 1, 3)
    ex = [f"cap {mx} = (base {out['base']:g} + additions {add if isinstance(add, int) else '?'}) x (1 + multipliers) "
          'x galaxy setup multiplier x (1 - federation contribution); implied_mult is the multipliers and galaxy setup '
          'together (the federation share is taken out first)']
    if isinstance(fc, dict) and fac:
        ex.append(f"federation {fc.get('name')} (id {fc['federation_id']}) law {fc['law']}: {fac * 100:g}% of our naval "
                  f"capacity is transferred to the federation fleet, ~{fc.get('transferred_est')} of "
                  f"~{fc.get('max_before_contribution_est')}" + (f"; enacted ~{fc['enacted_est']}" if fc.get('enacted_est') else '')
                  + (f"; the law category can change again in {fc['law_change_cooldown_days_left']} days"
                     if fc.get('law_change_cooldown_days_left') else '') + ' (a federation law vote)')
    elif isinstance(fc, dict) and fc.get('law'):
        ex.append(f"federation law {fc['law']}: no naval capacity transferred")
    if vacant:
        ex.append(f"the defence council seat (commander, position {ds['position_id']}) is EMPTY: -25% of the cap "
                  f"(NAVAL_CAPACITY_NO_LEADER_PENALTY); ~{out['max_if_seat_filled_est']} once filled (assign_council)")
    elif ds is None:
        ex.append('no defence council seat in this government')
    else:
        ex.append('the defence council seat is filled (no empty-seat penalty)')
    ex.append(f"filled jobs add {jt:g} (soldiers etc.)")
    if src:
        top = ', '.join(f"{r['source']} {r['adds']:+g}" for r in src['sources'][:6])
        ex.append(f"named other sources add {src['total']:g} (estimate from the save + game files): {top or 'none'}")
        if 'unexplained' in out:
            ex.append(f"unexplained {out['unexplained']:+g}: conditional bonuses (other_sources_unresolved), federation "
                      'perks, resolutions, events and job extras the save does not name')
    out['explain'] = ex
    if prev:
        out['since_last_record'] = {'from': prev_month, 'max': [prev.get('max'), mx], 'used': [prev.get('used'), out['used']],
                                    'modifier_add_total': [prev.get('add'), out['modifier_add_total']],
                                    'jobs_total': [prev.get('jobs'), jt], 'defense_seat_vacant': [prev.get('seat_vacant'), vacant],
                                    'federation_contribution': [prev.get('fed_factor'), fac]}
    hist[month] = {'max': mx, 'used': out['used'], 'add': out['modifier_add_total'], 'jobs': jt, 'seat_vacant': vacant,
                   'fed_factor': fac}
    _naval_history_save(hist)
    out['note'] = ('read-only. max is the live game value (same as the top bar); additions are probed on our country; '
                   'the job part is from the game files and the save')
    return out


def _mentions_id(node, wanted: str, depth: int = 0) -> bool:
    """True when the id appears as a value anywhere in a (small) save block such as current_order (depth-bounded walk)."""
    stack = [(node, depth)]
    while stack:
        n, d = stack.pop()
        if isinstance(n, dict):
            stack.extend((v, d + 1) for v in n.values() if d < 6)
        elif isinstance(n, (list, tuple)):
            stack.extend((v, d + 1) for v in n if d < 6)
        elif str(n) == wanted:
            return True
    return False


def _follow_context(s, fleet_id, target_fleet_id) -> tuple[str | None, bool]:
    """Why a follow-and-attack order may leave the save unchanged (minister 2364.05: fleet 1514 already sat in the target's
    system and fought it on its own; attack_fleet came back confirmed:false, changes:[] and no reason).
    Returns (hint, already): already = our current order already names the target fleet (the follow key name in the save
    is TODO(RE), so any value equal to the target id inside current_order counts)."""
    fleets = s._section('fleet') or {}
    fid, tid = str(int(fleet_id)), str(int(target_fleet_id))
    f, t = fleets.get(fid), fleets.get(tid)
    if not isinstance(f, dict):
        return f'fleet {fid} is not in the save (destroyed or merged?)', False
    if not isinstance(t, dict):
        return f'target fleet {tid} is not in the save any more: destroyed, merged or disbanded', False
    if _mentions_id(f.get('current_order'), tid):
        return f'fleet {fid} already has an order on fleet {tid}: nothing new to store', True
    bits = []
    from .gamestate import combat_opponents
    icw = set(combat_opponents(f, fleets)[0])  # live opponents only: a record vs a gone fleet is no fight (minister 2449.07)
    if tid in icw:
        bits.append(f'fleet {fid} is already in combat with {tid}')
    elif icw:
        bits.append(f'fleet {fid} is in combat with {sorted(icw)}; the fight runs on, a new order does not pull it out')

    def loc(x):
        return str(((x.get('movement_manager') or {}).get('coordinate') or {}).get('origin'))
    if loc(f) == loc(t) and loc(f) not in ('None', '4294967295'):
        bits.append(f'both fleets are already in system {s._system_name(loc(f))}: a hostile fleet there is engaged on its own '
                    '(aggressive / passive stance decides it), so the game may not store a follow order')
    if not bits:
        return None, False
    return '; '.join(bits) + '. Check list_fleets (order / in_combat_with) before re-issuing', False


@action('attack_fleet','【会改动游戏】让我方舰队跟随并攻击另一支舰队——和地图上右键敌舰"跟随并攻击"一样（游戏校验）。'
        '【未实测】对 3 跳外的天马鲸守卫 dry-run 被拒（游戏不给原因，可能是看不见 / 不敌对），对真正的敌方舰队还没试过',
        params={'fleet_id': '我方军事舰队 ID', 'target_fleet_id': '目标舰队 ID（nearby_fleets 里的）',
                'append': '追加到指令队列，默认 false', 'dry_run': '只校验，默认 false',
                'force': 'send even when the route-danger check refuses (transports / warfleets < 1000 power: other hostile '
                         'fleets on the way, or a target stronger than the attacker), default false'})
def _attack_fleet(ctx, fleet_id, target_fleet_id, append: bool = False, dry_run: bool = False, force: bool = False) -> dict:
    danger = None
    try:
        s0 = ctx.snapshot(120)
        F0 = s0._section('fleet') or {}
        me_f, tg = F0.get(str(int(fleet_id))) or {}, F0.get(str(int(target_fleet_id))) or {}
        tsys = _fleet_at(tg)
        if tsys is not None and route_guarded(me_f):
            weaker = _f_float(tg.get('military_power')) <= _f_float(me_f.get('military_power'))
            danger = transport_route_danger(s0, fleet_id, tsys, follow_target=target_fleet_id,
                                            ignore_fleets=[target_fleet_id] if weaker else None)
    except Exception:  # noqa: BLE001 - a guard, never fail the order on a bug in it
        danger = None
    if danger and not force:
        return dict(route_danger_refusal(danger), dry_run=bool(dry_run))
    try:
        hint, already = _follow_context(ctx.snapshot(120), fleet_id, target_fleet_id)
    except Exception:  # noqa: BLE001 - an explanation only, never block the order on it
        hint, already = None, False
    r = ctx.pipe().request('fleet_follow', fleet_id=int(fleet_id), target_fleet_id=int(target_fleet_id), append=bool(append),
                           dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}
    if hint:
        out['unconfirmed_hint'] = hint  # actions_core turns it into the warning when the save shows no change
    if already and out['ok']:
        out['already_in_state'] = True
    if danger:
        out['warnings'] = ['force=true over route danger: ' + route_danger_text(danger)]
    if not out['ok']:
        # 游戏校验不给原因：按存档补一句（紧急跃迁 / 不在视野 / 是恒星基地）
        s = ctx.snapshot(120)
        t = s._section('fleet').get(str(int(target_fleet_id)))
        if isinstance(t, dict):
            if (t.get('properties') or {}).get('mia') == 'yes':
                out['why'] = f"目标正在紧急跃迁（MIA，{t.get('mia_type')}），预计 {t.get('return_date')} 返回，现在不在地图上，打不到"
            elif t.get('ship_class') == 'shipclass_starbase':
                # minister 2665.08: aggressive fleets sat for months in Gozam beside a hostile citadel and never fought it
                orb = ((t.get('movement_manager') or {}).get('orbit') or {})
                opid = (orb.get('orbitable') or {}).get('planet') if isinstance(orb, dict) else None
                tgt = f'planet_id:{opid} (the body the station orbits)' if opid is not None else 'the station position'
                out['why'] = (f'the target is a starbase: the game refuses follow/attack orders on starbases (dry runs '
                              f'2665.08 and 2666.07), so this order can never work. A fleet in the system does not '
                              f'reliably fight it either (2665.08: aggressive fleets sat for months beside a hostile '
                              f'citadel). Try move_fleet {{fleet_id, {tgt}}} (combat started once on the way, 2665.12; '
                              f'did nothing in 2666.03 - not reliable), then run_action starbase_engagement twice a few '
                              f'days apart: weapon targets, shots fired, NOT MOVED')
            else:
                loc = ((t.get('movement_manager') or {}).get('coordinate') or {}).get('origin')
                if loc is None or str(loc) not in _visible_systems(s, 1):
                    out['why'] = f'目标不在我方视野内（所在星系 {s._system_name(loc) if loc else "未知"}），先靠近或用 move_fleet'
    return out


def _shipyard_queue(s, starbase_id) -> int:
    e = actions_fleets._our_starbases(s).get(str(int(starbase_id)))
    if not e:
        raise ValueError(f'恒星基地 {starbase_id} 不是我方的')
    q = (e['entry'] or {}).get('shipyard_build_queue')
    if q is None or str(q) == '4294967295':  # 4294967295 = no shipyard module (most outposts)
        raise ValueError(f'恒星基地 {starbase_id} 没有船坞（升级舰队要去有船坞的恒星基地）')
    return int(q)


def has_shipyard(entry) -> bool:
    q = (entry or {}).get('shipyard_build_queue')
    return q is not None and str(q) != '4294967295'


def _default_shipyard(s) -> int:
    """Our starbase with a shipyard in a system we still control: the capital's (0) when free, else the first such one.
    Minister 2347: list_fleet_upgrades defaulted to starbase 0 while Sol was occupied."""
    free = _free_shipyards(s)
    return 0 if 0 in free else min(free)


def _free_shipyards(s) -> dict:
    """{starbase id: save entry} of our shipyards in systems we control; raises when there is none."""
    from . import actions_alerts
    me = str(s.player_country_id())
    free = {}
    for sb_id, e in actions_fleets._our_starbases(s).items():
        if not has_shipyard(e['entry']):
            continue
        ctrl = actions_alerts._system_controller(s, e.get('system_id'))
        if ctrl in (None, me):
            free[int(sb_id)] = e['entry']
    if not free:
        raise ValueError('no shipyard of ours in a system we control (build a shipyard module: list_starbase_options / starbase_build)')
    return free


def _soonest_shipyard(s, need: float = 360) -> tuple[int, float]:
    """(starbase id, rough eta days) of the free shipyard where an item of `need` progress queued now finishes first; ties
    go to the capital (0), then the lowest id. Minister 2497.05: colonize without starbase_id put 15 colony ships on Sol
    (2 at a time, ~8 years) with empty yards elsewhere and 2.5 years left."""
    best = None
    for sid, entry in _free_shipyards(s).items():
        eta = actions_fleets.new_item_eta_days(s, entry, need)
        key = (eta, sid != 0, sid)
        if eta is not None and (best is None or key < best[0]):
            best = (key, sid, eta)
    if best is None:
        raise ValueError('no shipyard of ours in a system we control')
    return best[1], best[2]


def upgrade_changes(s, fleet_id) -> list:
    """What an upgrade would change, from the snapshot: one row per (current design -> upgrade design) of the fleet's
    ships, with the parts that leave and arrive. The save's ship `ship_design_implementation.upgrade` is the design the
    game would refit to (4294967295 = none). Minister 2212: the auto-generated corvette design flipped PD -> third laser
    and back within months; the list said "can upgrade" and the minister could not see it was a sidegrade."""
    from collections import Counter
    from . import actions_combat
    fleet = (s._section('fleet') or {}).get(str(fleet_id)) or {}
    ships = s._section('ships') or {}
    pairs = Counter()
    for sid in _as_list_any(fleet.get('ships')):
        impl = (ships.get(str(sid)) or {}).get('ship_design_implementation') or {}
        up = str(impl.get('upgrade'))
        if up not in ('4294967295', 'None'):
            pairs[(str(impl.get('design')), up)] += 1
    rows = []
    for (cur, up), n in pairs.items():
        a, size = actions_combat._design_components(actions_combat._design(s, cur))
        b, _ = actions_combat._design_components(actions_combat._design(s, up))
        ca, cb = Counter(a), Counter(b)
        rows.append({'ships': n, 'ship_size': size, 'from_design': int(cur), 'to_design': int(up),
                     'removed': sorted((ca - cb).elements()), 'added': sorted((cb - ca).elements())})
    return rows


@action('list_fleet_upgrades', '哪些军事舰队现在能在某个恒星基地升级到最新设计（只读，游戏逐个校验：有没有可升级的、能不能到、是否已在升级）',
        params={'starbase_id': '有船坞的我方恒星基地 ID，默认 = 首都的；首都星系被占时取第一个没被占的'})
def _list_fleet_upgrades(ctx, starbase_id=None) -> dict:
    s = ctx.snapshot(120)
    if starbase_id is None:
        starbase_id = _default_shipyard(s)
    q = _shipyard_queue(s, starbase_id)
    pipe = ctx.pipe()
    out = []
    for f in s.fleets_of(s.player_country_id()):
        if f.get('class') != 'shipclass_military':
            continue
        r = pipe.request('fleet_upgrade', fleet_id=int(f['fleet_id']), starbase_id=q, dry_run=True)
        row = {'fleet_id': int(f['fleet_id']), 'name': f.get('name'), 'can_upgrade': bool(r.get('game_ok')),
               'detail': (r.get('output') or '').replace(f'starbase {q}', f'starbase {starbase_id}')}
        ch = upgrade_changes(s, f['fleet_id'])
        if ch:
            row['changes'] = ch
        out.append(row)
    return {'starbase_id': int(starbase_id), 'fleets': out, 'snapshot_date': s.date,
            'note': 'Order: run_action upgrade_fleet {fleet_id, starbase_id}; the fleet flies there and refits (alloys, charged as '
                    'in the UI). can_upgrade is the game\'s own check at this instant: the auto-generated designs are re-issued '
                    'when tech changes, so dry-run again right before ordering instead of trusting an older list. changes '
                    '(from the snapshot of snapshot_date) = parts that leave / arrive per ship; read it before paying - an '
                    'auto-design sidegrade (e.g. point defence swapped for a laser) is not worth the alloys.'}


_ALREADY_UPGRADING = 'already being upgraded'  # the game's refusal while the fleet holds a refit order (minister 2377.12)


@action('upgrade_fleet', '【会改动游戏】让舰队去某个恒星基地升级到最新设计——和舰队界面点"升级"一样（游戏校验，花合金）。'
        'replace=true: a fleet that already holds a refit order (game: "This Fleet is already being upgraded") first gets '
        'the cancel of cancel_fleet_upgrade, then the new order - re-targets an outdated refit to the current designs',
        params={'fleet_id': '我方军事舰队 ID', 'starbase_id': '有船坞的我方恒星基地 ID，默认 0（Sol）',
                'append': '追加到指令队列，默认 false', 'dry_run': '只校验，默认 false',
                'replace': 'cancel the fleet\'s current refit order first, then order the new one (default false)'})
def _upgrade_fleet(ctx, fleet_id, starbase_id=0, append: bool = False, dry_run: bool = False, replace: bool = False) -> dict:
    s = ctx.snapshot(300)
    q = _shipyard_queue(s, starbase_id)
    pipe = ctx.pipe()

    def order(dry):
        r = pipe.request('fleet_upgrade', fleet_id=int(fleet_id), starbase_id=q, append=bool(append), dry_run=bool(dry))
        return bool(r.get('game_ok')), (r.get('output') or '').replace(f'starbase {q}', f'starbase {starbase_id}')

    ok, text = order(True if replace else dry_run)
    if not (replace and not ok and _ALREADY_UPGRADING in text.lower()):
        if replace and ok and not dry_run:
            ok, text = order(False)  # nothing to replace: the plain order
        out = {'ok': ok, 'output': text, 'dry_run': bool(dry_run)}
        if dry_run:
            out.update(_refit_cost_summary(s, fleet_id))
        return out
    # The game checks "already being upgraded" before a non-append order would replace the queue, so the old refit
    # order has to end first: the same in-place move the UI player gives (see cancel_fleet_upgrade)
    rr = refit_rows(s, fleet_id)
    target, why = _cancel_target(s, fleet_id)
    if target is None:
        return {'ok': False, 'output': why, 'dry_run': bool(dry_run)}
    out = {'dry_run': bool(dry_run), 'target_planet_id': target, 'old_refit': _refit_brief(rr), 'new_targets': _retarget_costs(s, fleet_id)}
    if dry_run:
        r = pipe.request('fleet_move', fleet_id=int(fleet_id), target_id=target, target_type=1, append=False, dry_run=True)
        out.update(ok=bool(r.get('game_ok')), output=f'cancel (in-place move): {r.get("output")}',
                   note='the new upgrade order can only be checked by the game once the old one has ended; new_targets = '
                        'what each ship would refit to now and the estimated gross cost the order checks per ship '
                        '(refit_status explains the estimate)')
        return out
    r = pipe.request('fleet_move', fleet_id=int(fleet_id), target_id=target, target_type=1, append=False, dry_run=False)
    if not r.get('game_ok'):
        out.update(ok=False, output=f'cancel (in-place move) refused, old refit order kept: {r.get("output")}')
        return out
    import time
    for _ in range(12):  # a posted command runs on the game's next frame (build_station has the same retry)
        time.sleep(0.25)
        ok, text = order(False)
        if ok or _ALREADY_UPGRADING not in text.lower():
            break
    out.update(ok=ok, output=text)
    if not ok:
        out['warning'] = ('the old refit order was cancelled but the game refused the new one: the fleet now sits in '
                          'place with no refit order. Fix the cause and run upgrade_fleet again')
    return out


def _cancel_target(s, fleet_id) -> tuple[int | None, str | None]:
    """The planet of the fleet's own system (star, orbit 0) for the in-place move that ends its current order,
    or (None, reason)."""
    f = (s._section('fleet') or {}).get(str(int(fleet_id))) or {}
    if not f:
        return None, f'no fleet {fleet_id} in the snapshot of {s.date}'
    at = str(((f.get('movement_manager') or {}).get('coordinate') or {}).get('origin'))
    if at in ('4294967295', 'None'):
        return None, ('the fleet is on a hyperlane: no system to stop in. Any non-append order cancels the refit - give '
                      'it a move_fleet to where it should go instead')
    try:
        return actions_fleets._system_target_planet(s, at), None
    except ValueError as e:
        return None, str(e)


def _refit_brief(rr) -> dict | None:
    if not rr:
        return None
    return {'starbase_id': rr.get('starbase_id'), 'status_counts': rr.get('status_counts'),
            'ships': [{k: r.get(k) for k in ('ship_id', 'status', 'to_design_id', 'to_role', 'target_outdated',
                                             'build_queue_item', 'refit_cost_estimate') if r.get(k) is not None}
                      for r in rr.get('ships_to_refit') or []]}


def _refit_cost_summary(s, fleet_id) -> dict:
    """new_targets (_retarget_costs) plus their sum, for a dry run. Never fails the order's own answer."""
    try:
        rows = _retarget_costs(s, fleet_id)
    except Exception as e:  # noqa: BLE001
        return {'refit_cost_note': f'no estimate: {type(e).__name__}'}
    total: dict = {}
    for r in rows:
        for k, v in (r.get('refit_cost_estimate') or {}).items():
            if isinstance(v, (int, float)):
                total[k] = round(total.get(k, 0) + v, 2)
    missing = sum('refit_cost_estimate' not in r for r in rows)
    return {'new_targets': rows, 'refit_cost_total_estimate': total,
            'refit_cost_note': 'base cost of the added parts from the game files, before the refund of the removed parts and before our cost '
                               'modifiers' + (f'; {missing} ship(s) without an estimate are not in the total' if missing else '')}


def _retarget_costs(s, fleet_id) -> list[dict]:
    """Per ship of the fleet with a due upgrade (ship_design_implementation.upgrade): the design it would refit to now and
    refit_gross_estimate for it."""
    fleet = (s._section('fleet') or {}).get(str(int(fleet_id))) or {}
    ships = s._section('ships') or {}
    designs = s._section('ship_design') or {}
    out = []
    for sid in _as_list_any(fleet.get('ships')):
        impl = (ships.get(str(sid)) or {}).get('ship_design_implementation') or {}
        cur, up = str(impl.get('design')), str(impl.get('upgrade'))
        if up in ('4294967295', 'None'):
            continue
        row = {'ship_id': int(sid), 'to_design_id': _int_or(up), 'to_role': (designs.get(up) or {}).get('role')}
        est = refit_gross_estimate(s, cur, up)
        if est is not None:
            row['refit_cost_estimate'] = est
        out.append(row)
    return out


@action('cancel_fleet_upgrade', '【会改动游戏】End a fleet\'s refit order the way a UI player does: a non-append move to where '
        'the fleet already is (its system\'s star) replaces the order. Ships already in the shipyard lose their refit '
        'item (whether the paid alloys come back is not known). To refit to the current designs instead, use '
        'upgrade_fleet replace=true',
        params={'fleet_id': 'our fleet holding a refit order', 'dry_run': 'only check, default false'})
def _cancel_fleet_upgrade(ctx, fleet_id, dry_run: bool = False) -> dict:
    s = ctx.snapshot(120)
    rr = refit_rows(s, fleet_id)
    if rr is None:
        return {'ok': False, 'dry_run': bool(dry_run),
                'output': f'fleet {fleet_id} holds no refit order in the snapshot of {s.date} (nothing to cancel)'}
    target, why = _cancel_target(s, fleet_id)
    if target is None:
        return {'ok': False, 'dry_run': bool(dry_run), 'output': why, 'old_refit': _refit_brief(rr)}
    r = ctx.pipe().request('fleet_move', fleet_id=int(fleet_id), target_id=target, target_type=1, append=False,
                           dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run), 'target_planet_id': target,
           'old_refit': _refit_brief(rr)}
    mid = [row['ship_id'] for row in rr.get('ships_to_refit') or []
           if row.get('build_queue_item') is not None and row.get('status') not in ('upgrade_done', 'upgrade_none')]
    if mid:
        out['warning'] = (f'ships {mid} are in the shipyard: their refit items are removed when the order ends (static RE, '
                          'order end virtual). Whether the alloys already paid come back is not known')
    if out['ok'] and not dry_run:
        out['post_check'] = {'check': 'refit_cancel', 'fleet_id': int(fleet_id)}
    return out


def refit_cancel_post_check(s, fleet_id, **_) -> dict:
    """Read the cancel back from the after-snapshot: refit_cancel_dropped_warning while the fleet still holds the order."""
    if refit_rows(s, fleet_id) is None:
        return {'refit_order_gone': True}
    return {'refit_cancel_dropped_warning': 'the game accepted the move but the fleet still holds its refit order '
                                            '(read back from the save). Report it to the tool maker'}


def refit_rows(s, fleet_id) -> dict | None:
    """The refit order of one of our fleets, from the snapshot. The save keeps it as the fleet's
    current_order.upgrade_design_at_orbitable_fleet_order = {orbitable {starbase}, status {per ship: ship,
    upgrade_implementation {design}, build_queue_item, value, status}, queue, can_reach, self_upgrading}.
    Statuses seen (dump 2373.09.02): upgrade_none (nothing to refit), upgrade_waiting (refit due, no shipyard item yet).
    Minister 2373.08: the 2nd Fleet showed 'refitting' for months while the Sol shipyard queue stayed empty."""
    from .localisation import render
    fleet = (s._section('fleet') or {}).get(str(fleet_id)) or {}
    o = (fleet.get('current_order') or {}).get('upgrade_design_at_orbitable_fleet_order')
    if not isinstance(o, dict):
        return None
    ships = s._section('ships') or {}
    designs = s._section('ship_design') or {}
    items = (((s._section('construction') or {}).get('item_mgr') or {}).get('items') or {})
    queue = str(o.get('queue'))
    in_queue = [{'item_id': int(k), 'progress': _round2(v.get('progress')), 'progress_needed': _round2(v.get('progress_needed'))}
                for k, v in items.items() if isinstance(v, dict) and str(v.get('queue')) == queue]
    rows, counts = [], {}
    try:
        _, country = s.country(None)
        coll = (country or {}).get('ship_design_collection')
        collection = {str(x) for x in _as_list_any(coll.get('ship_design'))} if isinstance(coll, dict) else None
        res = (((country or {}).get('modules') or {}).get('standard_economy_module') or {}).get('resources') or {}
        stock = {r: _f_float(v) for r, v in res.items() if not isinstance(v, (dict, list))}
    except Exception:  # noqa: BLE001 - a snapshot without our country only drops the outdated / stock checks
        collection, stock = None, {}
    for e in _as_list_any(o.get('status')):
        if not isinstance(e, dict):
            continue
        st = str(e.get('status'))
        counts[st] = counts.get(st, 0) + 1
        if st == 'upgrade_none':
            continue
        sid = str(e.get('ship'))
        impl = (ships.get(sid) or {}).get('ship_design_implementation') or {}
        cur = str(impl.get('design'))
        now_up = str(impl.get('upgrade'))
        to = str((e.get('upgrade_implementation') or {}).get('design'))
        bqi = str(e.get('build_queue_item'))
        row = {'ship_id': int(sid), 'status': st,
               'from_design': render((designs.get(cur) or {}).get('name')), 'to_design': render((designs.get(to) or {}).get('name')),
               # both can render the same name (an old and a new version of one design: 2374.05 'Heraclea')
               'from_design_id': _int_or(cur), 'to_design_id': _int_or(to),
               'from_role': (designs.get(cur) or {}).get('role'), 'to_role': (designs.get(to) or {}).get('role'),
               'build_queue_item': None if bqi == '4294967295' else int(bqi),
               'value': _round2(e.get('value'))}
        # dump 2374.10: the order kept refitting to gunship 'Heraclea' 16778600 after the auto-designer replaced it
        # (no longer in our ship_design_collection); the ship's own upgrade field named artillery 'Heraclea' 50333046
        if collection is not None and to not in collection:
            row['target_outdated'] = True
        if now_up not in ('4294967295', 'None', to):
            row['current_upgrade_design_id'] = _int_or(now_up)
            row['current_upgrade_role'] = (designs.get(now_up) or {}).get('role')
        if st == 'upgrade_waiting' and row['build_queue_item'] is None:
            # minister 2375.04: 3 cruisers waited for months, fleet idle at Sol, queue empty, the dry run accepted
            est = refit_gross_estimate(s, cur, to)
            if est is not None:
                row['refit_cost_estimate'] = est
                short = {r: {'need_about': v, 'stock': round(stock.get(r, 0.0), 1)} for r, v in est.items()
                         if stock.get(r, 0.0) < v}
                row['short_of'] = short
        rows.append(row)
    sb = (o.get('orbitable') or {}).get('starbase')
    mm = fleet.get('movement_manager') or {}
    state = mm.get('state')
    # minister 2374.05: 'stalled' while the fleet was still flying to Sol (state move_system, path.date = arrival);
    # the shipyard item only appears once the fleet is there, so only an idle fleet can be stalled
    en_route = state not in (None, 'move_idle')
    arrives = (mm.get('path') or {}).get('date') if en_route and isinstance(mm.get('path'), dict) else None
    out_short = sorted({r for row in rows for r in (row.get('short_of') or {})})
    return {'fleet_id': int(fleet_id), 'starbase_id': int(sb) if str(sb).isdigit() else sb,
            'waiting_for_resources': out_short,
            'shipyard_queue': int(queue) if queue.isdigit() else queue, 'can_reach': o.get('can_reach') == 'yes',
            'self_upgrading': o.get('self_upgrading') == 'yes', 'fleet_state': state,
            'en_route': en_route, 'arrives': arrives,
            'status_counts': counts, 'ships_to_refit': rows, 'shipyard_items': in_queue,
            # minister 2374.11: an upgrade_done row keeps its old build_queue_item; it must not hide that the
            # ships still waiting have none
            'stalled': (not en_route) and any(r['status'] == 'upgrade_waiting' for r in rows)
                       and all(r['build_queue_item'] is None for r in rows if r['status'] != 'upgrade_done') and not in_queue}


def refit_gross_estimate(s, from_design, to_design) -> dict | None:
    """Base game-file cost of what one ship gains in a refit: every section whose template changes (matched by
    position) at its full cost, plus every component the new design has more of than the old one. Static RE of
    4.6.x (2026-12-23, sub_dd0d30): this gross cost, before the refund of the removed parts, is what the order
    checks against the stockpile, per ship (sub_dfc050 -> sub_89e340). Not applied: the game's cost modifier
    (x (1 + modifier 0xc5), name TODO(RE)) and a per-ship-size minimum, so it is an estimate. None when a design is
    not in the snapshot."""
    from collections import Counter

    from . import actions_combat

    def stage(did):
        d = actions_combat._design(s, did)
        if not d:
            return None
        st = (_as_list_any(d.get('growth_stages')) or [d])[0]
        return st if isinstance(st, dict) else None

    a, b = stage(from_design), stage(to_design)
    if a is None or b is None:
        return None
    costs = actions_combat.part_costs()
    sa = [x.get('template') for x in _as_list_any(a.get('section')) if isinstance(x, dict)]
    sb = [x.get('template') for x in _as_list_any(b.get('section')) if isinstance(x, dict)]
    changed = [t for i, t in enumerate(sb) if i >= len(sa) or sa[i] != t]
    ca = Counter(actions_combat._design_components(actions_combat._design(s, from_design))[0])
    cb = Counter(actions_combat._design_components(actions_combat._design(s, to_design))[0])
    total: dict = {}
    for kind, keys in (('section', changed), ('component', list((cb - ca).elements()))):
        for k in keys:
            for res, v in (costs[kind].get(k) or {}).items():
                total[res] = total.get(res, 0.0) + v
    return {r: round(v, 1) for r, v in total.items() if v}


def pending_upgrades(s, fleet_id) -> int:
    """Ships of the fleet whose ship_design_implementation.upgrade names a design (4294967295 = none)."""
    fleet = (s._section('fleet') or {}).get(str(fleet_id)) or {}
    ships = s._section('ships') or {}
    return sum(1 for sid in _as_list_any(fleet.get('ships'))
               if str(((ships.get(str(sid)) or {}).get('ship_design_implementation') or {}).get('upgrade')) not in ('4294967295', 'None'))


def _int_or(v: str):
    return int(v) if v.isdigit() else v


def _round2(x):
    try:
        return round(float(x), 2)
    except (TypeError, ValueError):
        return None


@action('refit_status', 'Refit progress of our fleets (read-only, from the snapshot): per fleet with a refit order, the '
        'starbase, each ship still to refit (status, from -> to design, its shipyard build item, value) and what is in '
        "that shipyard's queue; en_route / arrives while the fleet still flies there; stalled = the fleet is idle, "
        'ships wait but none has a build item and the queue is empty',
        params={'fleet_id': 'only this fleet (default: all our fleets with a refit order)'})
def _refit_status(ctx, fleet_id=None) -> dict:
    s = ctx.snapshot(120)
    ids = [int(fleet_id)] if fleet_id is not None else [int(f['fleet_id']) for f in s.fleets_of(s.player_country_id())]
    mine = {int(f['fleet_id']) for f in s.fleets_of(s.player_country_id())}
    if fleet_id is not None and int(fleet_id) not in mine:
        raise ValueError(f'fleet {fleet_id} is not ours')
    out, not_ordered = [], []
    for i in ids:
        r = refit_rows(s, i)
        if r:
            out.append(r)
        else:
            n = pending_upgrades(s, i)
            if n:
                not_ordered.append({'fleet_id': i, 'ships_with_upgrade_available': n})
    return {'fleets': out, 'upgradable_without_refit_order': not_ordered, 'snapshot_date': s.date,
            'note': 'fleets = fleets with a refit order now. upgradable_without_refit_order = fleets whose ships have an '
                    'upgrade design but no refit order (never ordered, or the order ended without refitting them: '
                    'minister 2373.11, 2nd Fleet). upgrade_none = nothing to refit for that ship (only counted). '
                    'upgrade_waiting = the refit is due but the shipyard has no build item for it yet (normal while '
                    'en_route: the item appears once the fleet is at the starbase). value = that ship\'s refit time in '
                    'days, set once when the order was given (static RE). How the game starts a refit (static RE of '
                    '4.6.x, 2026-12-23, not seen in game): once the fleet is at the starbase it checks each waiting ship '
                    'in turn and creates its shipyard item only when the stockpile covers THAT ship\'s full refit cost '
                    '(the price of every part it gains, before the refund for the parts it loses; all resources). '
                    'Until then the ship just keeps waiting - re-issuing the order does not help. A ship that fails '
                    'the design checks instead drops to upgrade_none. refit_cost_estimate = that cost from the game '
                    'files, WITHOUT the game\'s cost modifiers (techs / traditions that make ships cheaper), so the '
                    'real figure is usually lower; short_of = resources below it now; waiting_for_resources = the '
                    'union per fleet. The amount actually charged is lower again (refund netted). Per-ship detail '
                    'also via query_gamestate ships.<ship_id>.'
                    ' 1 upgrading + others waiting (dump 2374.10) is not a stall: the game handles the ships one '
                    'after another, each against what is left in stock (no shipyard-capacity check at that step).'
                    ' target_outdated = the order refits to a design no longer in our design list (the auto-designer '
                    'replaced it); current_upgrade_design_id / current_upgrade_role = what the game would refit that ship '
                    'to now. The order keeps its old target: to get the current one, let it finish or re-issue '
                    'upgrade_fleet (dry run first) and compare roles.'}


@action('list_invasion_targets', '交战国在我方视野内的殖民地（只读）：星球 ID、名字、所在星系、星系主人、对方地面守军（支数 / 血量），'
        '以及游戏对"现在能不能登陆"的判断（用我方一支运兵舰队 dry-run 登陆，返回游戏原话，比如恒星基地还没打瘫）。'
        '视野 = 我方星系 + 1 跳、我方舰队所在星系及其相邻星系（和游戏界面能看到的范围大致一致）',
        params={'country_id': '只看这个交战国（默认全部交战国）'})
def _list_invasion_targets(ctx, country_id=None) -> dict:
    from .localisation import render
    s = ctx.snapshot(60)
    me = str(s.player_country_id())
    _, mine = s.country(me)
    enemies = set()
    for r in (mine.get('relations_manager') or {}).get('relation') or []:
        # hostile=yes 不等于交战（停战期也是 yes，2277 实测），只认 wars
        if isinstance(r, dict) and r.get('wars') is not None:
            enemies.add(str(r.get('country')))
    if country_id is not None:
        enemies &= {str(int(country_id))}
    if not enemies:
        return {'targets': [], 'note': '没有交战国（或给的国家不在交战中）'}
    G = s._section('galactic_object')
    seen = set(map(str, _visible_systems(s, 1)))
    F = s._section('fleet')
    own_fleets = s.fleets_of(me)
    for f in own_fleets:
        loc = fleet_system_id(F.get(str(f['fleet_id'])))
        if loc is not None:
            seen.add(loc)
            for h in (G.get(loc) or {}).get('hyperlane') or []:
                seen.add(str(h.get('to')))
    transport = next((f['fleet_id'] for f in own_fleets if f.get('class') == 'shipclass_transport'), None)
    owners = _system_owners(s)
    sys_ctrl = _system_controllers(s)
    A = s._section('army') or {}
    names = s.countries()
    pipe = ctx.pipe()
    out = []
    for pid, pl in s._section('planets')['planet'].items():
        if not isinstance(pl, dict) or str(pl.get('owner')) not in enemies or pl.get('colony') is None:
            continue
        sysid = str((pl.get('coordinate') or {}).get('origin'))
        disc = (G.get(sysid) or {}).get('discovery')
        disc = disc if isinstance(disc, list) else ([disc] if disc is not None else [])
        # 迷雾：只列我方已探索过（discovery 含我方）或当前视野内的星系里的殖民地；守军只在视野内给
        if sysid not in seen and me not in map(str, disc):
            continue
        col = str(pl['colony'])
        # defenders = the owner's armies; everyone else's (not ours) are third parties, listed apart (Micaw 2348.05)
        defenders = [a for a in A.values() if isinstance(a, dict) and str(a.get('colony')) == col and str(a.get('owner')) == str(pl.get('owner'))]
        row = {'planet_id': int(pid), 'name': render(pl.get('name')), 'owner': render((names.get(str(pl.get('owner'))) or {}).get('name')),
               'controller': pl.get('controller'), 'system_id': int(sysid), 'system': s._system_name(sysid),
               'system_owner': render((names.get(str(owners.get(sysid))) or {}).get('name')) if owners.get(sysid) else None,
               'in_sight': sysid in seen}
        sc = sys_ctrl.get(sysid)
        if sc and str(sc) != str(owners.get(sysid)):
            row['system_controller'] = render((names.get(str(sc)) or {}).get('name'))  # occupied starbase (minister 2458.03)
        if sysid in seen:
            row['defenders'] = len(defenders)
            row['defender_health'] = round(sum(float(a.get('health') or 0) for a in defenders))
            tp = third_party_armies(s, pid)
            if tp:
                row['third_party'] = tp
                row['warning'] = third_party_warning(s, pid, tp)
            held = third_party_controller(s, pid)
            if held:
                row['held_by_third_party'] = held  # land_armies refuses it without force (Gozam II 2666.12)
        if transport is not None:
            r = pipe.request('fleet_land', fleet_id=int(transport), target_id=int(col), dry_run=True)
            row['can_land_now'] = bool(r.get('game_ok'))
            row['game_says'] = (r.get('output') or '').replace('game rejected landing: ', '')
        out.append(row)
    scout = []
    if not out:
        # 一个都看不到：给出边境可见的交战国星系（地图上的国界本来就可见）当侦察方向，按离我方舰队的跳数
        from collections import deque
        starts = [str(((F.get(str(f['fleet_id'])) or {}).get('movement_manager') or {}).get('coordinate', {}).get('origin'))
                  for f in own_fleets if f.get('class') == 'shipclass_military']
        dist = {x: 0 for x in starts if x != 'None'}
        q = deque(dist)
        while q:
            c = q.popleft()
            if dist[c] >= 6:
                continue
            for h in (G.get(c) or {}).get('hyperlane') or []:
                n = str(h.get('to'))
                if n not in dist:
                    dist[n] = dist[c] + 1
                    q.append(n)
        scout = sorted(({'system_id': int(k), 'system': s._system_name(k), 'owner_id': owners.get(k), 'jumps_from_our_fleets': d}
                        for k, d in dist.items() if owners.get(k) in enemies), key=lambda x: x['jumps_from_our_fleets'])[:12]
    return {'targets': out, 'checked_with_transport': transport, 'scout_these_enemy_systems': scout,
            'note': '登陆：land_armies {fleet_id: 运兵舰队, planet_id}。我方陆军总血量要明显高于 defender_health。'
                    + ('' if transport is not None else '（我方现在没有运兵舰队，can_land_now 没法判断：先 recruit_army / embark_armies）')}


@action('land_armies', '【会改动游戏】运兵舰队把陆军登陆到某颗星球——入侵敌方星球，或把陆军送回我方星球（和舰队窗口"登陆陆军"一样，游戏校验）。'
        '入侵前提（游戏原话）：先打瘫该星系的敌方恒星基地；只能对交战国。陆军总血量要压过对方守军才能占领（list_ground_forces 看我方，'
        '对方守军看不到时先少量试探）。dry_run=true 只校验',
        params={'fleet_id': '我方运兵舰队 ID（装着陆军的 shipclass_transport 舰队）', 'planet_id': '目标星球 ID（有殖民地的）',
                'append': '追加到指令队列（先飞过去再登陆），默认 false', 'dry_run': '只校验，默认 false',
                'force': 'land even when the route-danger check refuses (hostile fleets in / next to the route or the target '
                         'system, enemy-held systems on the way, no escort) or the planet is held by a country not at war '
                         'with us (an ally that occupied it first), default false'})
def _land_armies(ctx, fleet_id, planet_id, append: bool = False, dry_run: bool = False, force: bool = False) -> dict:
    s = ctx.snapshot(120)
    own = {str(f['fleet_id']): f for f in s.fleets_of(s.player_country_id())}
    f = own.get(str(int(fleet_id)))
    if not f:
        raise ValueError(f'舰队 {fleet_id} 不是我方舰队')
    if f.get('class') != 'shipclass_transport':
        raise ValueError(f'舰队 {fleet_id} 是 {f.get("class")}，要用运兵舰队（shipclass_transport）')
    pl = s._section('planets')['planet'].get(str(int(planet_id)))
    if not isinstance(pl, dict) or pl.get('colony') is None:
        raise ValueError(f'星球 {planet_id} 不存在或没有殖民地（只能登陆有殖民地的星球）')
    # Minister campaign 10, 2235.01: San Lucas 401 kept a colony with no owner; the game's refusal ("must be colonized") and
    # colonize's ("already colonized") contradicted each other. Say what the planet is, dry run too.
    oc = s.ownerless_colony(planet_id)
    if oc:
        return {'ok': False, 'refused_by_tool': True, 'dry_run': bool(dry_run), 'ownerless_colony': oc,
                'output': 'refused: ' + oc['text']}
    # Danger check (emperor: hard rules go into tools): a visible enemy warfleet in the target system and none of our warships
    warnings = []
    sysid = str((pl.get('coordinate') or {}).get('origin'))
    try:
        danger = transport_route_danger(s, fleet_id, sysid) if _fleet_at((s._section('fleet') or {}).get(str(int(fleet_id))) or {}) != sysid \
            else None
    except Exception:  # noqa: BLE001 - a guard, never fail the order on a bug in it
        danger = None
    if danger and not force:
        return dict(route_danger_refusal(danger), dry_run=bool(dry_run))
    if danger:
        warnings.append('force=true over route danger: ' + route_danger_text(danger))
    held = third_party_controller(s, planet_id)  # minister 2666.12: Gozam II held by an ally, warned only after the landing
    if held and not force:
        return {'ok': False, 'refused_by_tool': True, 'held_by_third_party': held, 'output': 'refused: ' + held['text'],
                'dry_run': bool(dry_run)}
    if held:
        warnings.append('force=true over a third-party holder: ' + held['text'])
    hz = _enemy_warfleets(s, {sysid})
    if hz:
        me = str(s.player_country_id())
        F = s._section('fleet') or {}
        ours = [x for x in s.fleets_of(me, _skip_fog=True) if x.get('class') == 'shipclass_military'
                and str(((F.get(str(x['fleet_id'])) or {}).get('movement_manager') or {}).get('coordinate', {}).get('origin')) == sysid]
        if not ours:
            warnings.append(f'目标星系 {s._system_name(sysid)} 有敌方舰队 {[(h["name"], h.get("power")) for h in hz]}，'
                            '而我方没有军舰在那里：运兵舰会在轨道上被打（先让舰队清场 / 设护航）')
    # Strength check (minister 2413.12: 8 assault armies, 1567 HP, landed on Nueva Sonora against 5 defenders with 1875 HP and
    # lost all 8). Totals as in combat_assessment's colony view: armies standing on the colony, owned by the planet's owner.
    ours_hp = sum(_f_float(a.get('health')) for a in (s._section('army') or {}).values()
                  if isinstance(a, dict) and str(a.get('ship')) in {str(x) for x in _as_list_any(((s._section('fleet') or {}).get(str(int(fleet_id))) or {}).get('ships'))})
    theirs = [a for a in (s._section('army') or {}).values()
              if isinstance(a, dict) and str(a.get('colony')) == str(pl['colony']) and str(a.get('owner')) == str(pl.get('owner'))]
    theirs_hp = sum(_f_float(a.get('health')) for a in theirs)
    # Third-party armies (Micaw 2348.05): ones at war with us fight with the defenders; the others can take the planet from us
    tp = third_party_armies(s, planet_id)
    hostile_tp = [r for r in tp if r['at_war_with_us'] and r['on_planet']]
    theirs_n = len(theirs) + sum(r['on_planet'] for r in hostile_tp)
    theirs_hp += sum(r['health'] for r in hostile_tp)
    if tp:
        warnings.append(third_party_warning(s, planet_id, tp))
    if theirs_hp and ours_hp < 1.5 * theirs_hp:
        warnings.append(f'兵力不够稳：我方这支运兵舰队陆军 {ours_hp:.0f} HP，对方守军 {theirs_n} 支 {theirs_hp:.0f} HP（低于 1.5 倍；'
                        '守军还有要塞 / 防御加成，2413 年 1567 对 1875 全军覆没）——先轰炸或多带陆军')
    # Armies only land on the world the transport ORBITS (FLEETORDER_LAND_ARMIES_NOT_IN_ORBIT / "land armies on the orbited
    # world"); the command validates without it and the order then waits forever. Minister 2413.10: Transport Fleet 1 sat 10+
    # days in Mauthula orbiting the star (move_fleet to a system targets its first body), landing on Nueva Sonora never happened.
    # So: not orbiting the target -> move into the planet's orbit first, then queue the landing behind it (Shift append).
    fl = (s._section('fleet') or {}).get(str(int(fleet_id))) or {}
    orb = ((fl.get('movement_manager') or {}).get('orbit') or {})
    orbiting = str(((orb.get('orbitable') or {}).get('planet')) if isinstance(orb, dict) else None)
    pipe = ctx.pipe()
    moved = None
    if orbiting != str(int(planet_id)):
        if dry_run:
            warnings.append(f'运兵舰现在不在这颗星球轨道上（在绕 {orbiting}）：实投时会先下令进入 {planet_id} 轨道，再排队登陆')
        else:
            mv = pipe.request('fleet_move', fleet_id=int(fleet_id), target_id=int(planet_id), target_type=1, append=bool(append), dry_run=False)
            moved = {'ok': bool(mv.get('game_ok')), 'output': mv.get('output')}
            if not moved['ok']:
                return {'ok': False, 'output': f'进入星球 {planet_id} 轨道的移动令被拒：{mv.get("output")}', 'dry_run': False, 'warnings': warnings}
            append = True  # land after arriving
    # 【已验证 dry-run】命令目标是殖民地 ID（星球 ID 会被当成别的殖民地）
    r = pipe.request('fleet_land', fleet_id=int(fleet_id), target_id=int(pl['colony']), append=bool(append), dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': (r.get('output') or '').replace(f"on {pl['colony']}", f'on planet {planet_id}'),
           'dry_run': bool(dry_run), 'orbiting_before': orbiting}
    if moved:
        out['moved_into_orbit_first'] = moved
        out['note'] = 'landing queued behind the move into orbit (Shift-append); check ground_combat once the fleet arrives'
    if out['ok'] and not dry_run:
        record_landing(s, planet_id)  # ground_combat / game_alerts then report who ended up with the planet
    if tp:
        out['third_party'] = tp
    if warnings:
        out['warnings'] = warnings
    return out


def _decision_keys(game_dir) -> list[str]:
    import re
    keys = []
    for f in sorted((game_dir / 'common' / 'decisions').glob('*.txt')):
        keys += re.findall(r'^(decision_[A-Za-z0-9_]+)\s*=\s*\{', f.read_text(encoding='utf-8-sig', errors='replace'), re.M)
    return list(dict.fromkeys(keys))


@functools.lru_cache(maxsize=4)
def _decision_costs(game_dir) -> dict:
    """{decision key: {'cost': {res: amount}, 'scaled': bool}} from common/decisions (resources.cost), parsed once.
    The game's "Lacking" refusal loses the resource icons (game text strips the icon tokens), leaving only
    "Lacking 102 / 6": the numbers are the shortfalls. Conditional costs (a list of trigger blocks) are left out; a cost
    with mult / multiplier is marked scaled (the game multiplies it: the amounts here are the base). @variables are
    looked up in common/scripted_variables and the decision files; one that is not found drops that resource."""
    from .clausewitz import parse_script
    variables: dict = {}
    blocks: dict = {}
    for folder in ('scripted_variables', 'decisions'):
        for f in sorted((game_dir / 'common' / folder).glob('*.txt')):
            try:
                d = parse_script(f.read_bytes())
            except Exception:  # noqa: BLE001
                continue
            if not isinstance(d, dict):
                continue
            for k, v in d.items():
                if k.startswith('@') and not isinstance(v, (dict, list)):
                    variables[k] = v
                elif folder == 'decisions' and isinstance(v, dict):
                    blocks.setdefault(k, v)
    out = {}
    for key, blk in blocks.items():
        res = blk.get('resources')
        cost = res.get('cost') if isinstance(res, dict) else None
        if not isinstance(cost, dict):
            continue
        amounts, scaled = {}, False
        for k, v in cost.items():
            if k in ('mult', 'multiplier'):
                scaled = True
                continue
            if isinstance(v, (dict, list)):
                continue
            v = variables.get(v, v) if isinstance(v, str) and v.startswith('@') else v
            try:
                amounts[k] = float(v)
            except (TypeError, ValueError):
                continue
        if amounts:
            out[key] = {'cost': amounts, 'scaled': scaled}
    return out


def _lacking_detail(ctx, s, decision: str, msg: str) -> dict:
    """Names the resources behind a "Lacking N / M" refusal: cost, stockpile and short per resource."""
    if 'Lacking' not in (msg or ''):
        return {}
    c = _decision_costs(ctx.config.GAME_DIR).get(decision)
    if not c:
        return {'lacking_note': 'cost not readable from the game files (conditional or scripted cost): see the decision in the game UI'}
    stock = s.empire_summary(s.player_country_id()).get('stockpile') or {}
    short = {k: round(v - float(stock.get(k) or 0), 1) for k, v in c['cost'].items() if float(stock.get(k) or 0) < v}
    out = {'cost': c['cost'], 'stockpile': {k: stock.get(k) for k in c['cost']}, 'short': short}
    names = ', '.join(f'{v:g} {k}' for k, v in short.items())
    out['lacking_note'] = (f'"Lacking" = short of {names}' if short else
                           'stockpile covers the base cost now (snapshot may be older than the refusal)')
    if c['scaled']:
        out['lacking_note'] += '; the game scales this cost (mult), amounts are the base'
    return out


@action('list_decisions', '某颗我方星球现在能执行哪些星球决议（planetary decisions，只读，游戏逐个校验）。'
        '没给 planet_id 就把我方所有星球都过一遍。被拒但有原因的（多半是缺资源，如 "Lacking ... 375"）也列出',
        params={'planet_id': '我方星球 ID（可省略）'})
def _list_decisions(ctx, planet_id=None) -> dict:
    from .localisation import table
    s = ctx.snapshot(120)
    me = str(s.player_country_id())
    P = s._section('planets')['planet']
    pids = [str(int(planet_id))] if planet_id is not None else [pid for pid, pl in P.items() if isinstance(pl, dict)
                                                                and str(pl.get('owner')) == me and pl.get('colony') is not None]
    keys = _decision_keys(ctx.config.GAME_DIR)
    loc = table()
    pipe = ctx.pipe()
    out = []
    for pid in pids:
        res = pipe.request('build_dry_batch', kind='decision', keys=','.join(keys), planet_id=int(pid)).get('results') or {}
        can = [{'decision': k, 'name': loc.get(k)} for k in keys if (res.get(k) or {}).get('ok')]
        near = [{'decision': k, 'name': loc.get(k), 'why_not': (res.get(k) or {}).get('msg', '').replace('game rejected the decision: ', '')}
                for k in keys if not (res.get(k) or {}).get('ok') and 'not available on this planet' not in (res.get(k) or {}).get('msg', '')
                and (res.get(k) or {}).get('msg')]
        for n in near:
            n.update(_lacking_detail(ctx, s, n['decision'], n['why_not']))
        out.append({'planet_id': int(pid), 'planet': _planet_label(P[pid]), 'can_enact': can, 'blocked_with_reason': near})
    return {'planets': out, 'note': 'enact: run_action enact_decision {planet_id, decision}. "Lacking N / M" = short N, M of the resources in '
                                     'the cost; cost / short / lacking_note name them (base cost from the game files; the game\'s refusal is final)'}


@action('enact_decision', '【会改动游戏】在我方星球执行星球决议——和星球界面"决议"一样（游戏校验、扣资源）',
        params={'planet_id': '我方星球 ID', 'decision': '决议键（list_decisions 里的）', 'dry_run': '只校验，默认 false'})
def _enact_decision(ctx, planet_id, decision: str, dry_run: bool = False) -> dict:
    r = ctx.pipe().request('decision', planet_id=int(planet_id), decision=str(decision), dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}
    if not out['ok'] and 'Lacking' in str(r.get('output') or ''):
        try:
            out.update(_lacking_detail(ctx, ctx.snapshot(120), str(decision), str(r.get('output'))))
        except Exception as e:  # noqa: BLE001 - the refusal itself is the answer; the detail is extra
            out['lacking_note'] = f'could not name the resources: {e}'
    return out


def _war_backers(s, cid: str) -> list[dict]:
    """对 cid 宣战时可能被拉进战争的国家（存档关系，和外交界面能看到的一致）：
    防御协定 defensive_pact、同盟 alliance、联邦成员 / 准成员、宗主 overlord、附庸 subjects；再加这些国家各自的附庸（附庸跟宗主参战）。
    游戏实际的参战规则（谁算防守方、附庸协议条款）没核对，这里列的是"有这层关系"的国家。"""
    from .localisation import render
    from .gamestate import _power_bucket
    C = s.countries()
    me = str(s.player_country_id())
    known = set(map(str, s.known_country_ids()))

    def rels(x):
        c = C.get(str(x))
        return [r for r in ((c or {}).get('relations_manager') or {}).get('relation') or [] if isinstance(r, dict)] if isinstance(c, dict) else []

    def subjects(x):
        v = (C.get(str(x)) or {}).get('subjects') if isinstance(C.get(str(x)), dict) else None
        return [str(i) for i in (v if isinstance(v, list) else ([v] if v is not None else []))]

    out = {}

    def add(x, why):
        x = str(x)
        if x in (cid, me):
            return
        out.setdefault(x, []).append(why)

    for r in rels(cid):
        if r.get('defensive_pact') == 'yes':
            add(r.get('country'), 'defensive_pact')
        if r.get('alliance') == 'yes':
            add(r.get('country'), 'alliance')
    c = C.get(cid) if isinstance(C.get(cid), dict) else {}
    if c.get('overlord') is not None:
        add(c['overlord'], 'overlord')
    for x in subjects(cid):
        add(x, 'subject')
    fid = c.get('federation')
    if fid is not None:
        f = (s._section('federation') or {}).get(str(fid)) or {}
        for x in f.get('members') or []:
            add(x, 'federation_member')
        for x in f.get('associates') or []:
            add(x, 'federation_associate')
    for x in list(out):
        for y in subjects(x):
            add(y, f'subject_of_{x}')
    res = []
    for x, why in out.items():
        cc = C.get(x) if isinstance(C.get(x), dict) else {}
        res.append({'country_id': int(x), 'name': render(cc.get('name')) if x in known else '未接触国家', 'relation': why,
                    'military_power_vs_us': _power_bucket(s._military_power(x), s._military_power(me)) if x in known else None})
    return res


@action('list_country_allies', '某国的盟友（只读）：防御协定、同盟、联邦、宗主 / 附庸，以及这些国家的附庸——对它宣战时可能一起参战的国家',
        params={'country_id': '对方国家 ID（已接触）'})
def _list_country_allies(ctx, country_id) -> dict:
    s = ctx.snapshot(120)
    cid = str(int(country_id))
    if cid not in s.known_country_ids():
        raise ValueError(f'国家 {cid} 还没接触过')
    return {'country_id': int(cid), 'likely_joiners': _war_backers(s, cid)}


_RESUBMIT_DELAY: list = []
_WAR_VOTE_RULE = {'unanimous_vote': 'every member must vote yes', 'majority_vote': 'a majority of the members must vote yes',
                  'leader': 'the federation president decides'}
_WAR_VOTE_RESULT = {'ACTION_DECLARE_WAR_VOTE_FAILED': 'failed', 'ACTION_DECLARE_WAR_VOTE_PASSED': 'passed'}


def _last_war_vote(s, me: str, cid: str, names: dict) -> dict | None:
    """Our latest federation war vote against cid, from our own messages (top-level `message`: type DIPLO_ACTION_DECLARE_WAR,
    localization ACTION_DECLARE_WAR_VOTE_FAILED / _PASSED, vote = [{country, resolution yes / no / neutral}],
    diplomatic_action_3rd_party.action_declare_war {actor, recipient, attacker_war_goal}). Seen 2700.11.10 (minister: a
    declaration in our federation came back ok and started no war)."""
    best = None
    for m in _as_list_any(s._section_any('message')):
        if not isinstance(m, dict) or m.get('type') != 'DIPLO_ACTION_DECLARE_WAR' or str(m.get('receiver')) != me:
            continue
        a = (m.get('diplomatic_action_3rd_party') or {}).get('action_declare_war') or {}
        if not isinstance(a, dict) or str(a.get('recipient')) != cid or str(a.get('actor')) != me:
            continue
        if best is not None and str(m.get('date') or '') < str(best.get('date') or ''):
            continue
        votes = [{'country_id': int(v['country']), 'name': _plain_name((names.get(str(v['country'])) or {}).get('name')),
                  'vote': v.get('resolution')} for v in _as_list_any(m.get('vote')) if isinstance(v, dict) and v.get('country') is not None]
        best = {'result': _WAR_VOTE_RESULT.get(str(m.get('localization')), m.get('localization')), 'date': m.get('date'),
                'war_goal': (a.get('attacker_war_goal') or {}).get('type') if isinstance(a.get('attacker_war_goal'), dict) else None,
                'votes': votes, 'against_us': [v['name'] or v['country_id'] for v in votes if v['vote'] == 'no'],
                'abstained': [v['name'] or v['country_id'] for v in votes if v['vote'] == 'neutral']}
    return best


def _federation_war_vote(s, cid: str) -> dict | None:
    """How our federation's law makes a declaration of war: federation_progression.action_settings.action_declare_war.vote_type
    (unanimous_vote / majority_vote / leader, set by the law_category_war_declaration_vote law). In a federation the declare
    command starts that vote instead of a war (2700.11: rc=1 'proposal sent', no war, the vote failed 9 days later)."""
    me, c = s.country(None)
    me = str(me)
    fid = c.get('federation')
    fed = (s._section('federation') or {}).get(str(fid)) if fid is not None else None
    if not isinstance(fed, dict):
        return None
    members = [str(m) for m in _as_list_any(fed.get('members'))]
    if len(members) < 2:
        return None
    fp = fed.get('federation_progression') or {}
    vt = ((fp.get('action_settings') or {}).get('action_declare_war') or {}).get('vote_type')
    if vt is None:
        return None
    names = s.countries()
    leader = str(fed.get('leader')) if fed.get('leader') is not None else None
    others = [{'country_id': int(m), 'name': _plain_name((names.get(m) or {}).get('name'))} for m in members if m != me]
    row = {'federation': _plain_name(fed.get('name')), 'vote_type': vt,
           'law': ((fp.get('laws') or {}).get('law_category_war_declaration_vote')),
           'rule': _WAR_VOTE_RULE.get(str(vt), str(vt)), 'we_are_president': leader == me, 'other_members': others}
    cds = [x for x in _as_list_any(fed.get('proposed_law_votes_cooldowns')) if isinstance(x, dict) and str(x.get('target')) == cid]
    if cds:
        row['vote_cooldown_since'] = max(str(x.get('start_date')) for x in cds)
        from . import actions_alerts     # lazy: actions_alerts imports this module
        delay = actions_alerts._define(_RESUBMIT_DELAY, 'FEDERATION_VOTE_RESUBMIT_DELAY')
        if delay is not None:
            row['resubmit_after_est'] = _days_to_date(_date_days(row['vote_cooldown_since']) + int(delay))
            row['resubmit_note'] = (f'vote_cooldown_since + FEDERATION_VOTE_RESUBMIT_DELAY ({int(delay)} days, 00_defines): the earliest '
                                    'date the same war vote may be proposed again. Unverified: not yet seen on a real resend.')
    last = _last_war_vote(s, me, cid, names)
    if last:
        row['last_vote'] = last
    if vt == 'leader' and leader == me:
        row['text'] = 'the federation president decides a declaration and we are the president (whether it declares at once is not verified)'
    else:
        from . import actions_federation     # lazy: actions_federation imports this module
        alt = actions_federation.law_alternatives(fed, 'law_category_war_declaration_vote')
        if alt is not None:
            row['law_alternatives'] = alt
        how = ('Change the war declaration law (set_federation_law: ' + ', '.join(alt) + ') or win the members over first.' if alt else
               'No other war declaration law is offered to this federation (list_federation_laws not_offered says why): win the '
               'members over, or propose again after resubmit_after_est.' if alt is not None else
               'Change the war declaration law (list_federation_laws) or win the members over first.')
        row['text'] = (f'in {row["federation"]} a declaration of war is a federation vote ({vt}: {row["rule"]}), not a war: the send '
                       f'starts the vote and the other {len(others)} members decide (it took 9 days, 2700.11). The dry run checks '
                       'only our side. ' + how)
    if last:
        row['text'] += (f' Last vote against this country: {last["result"]} on {last["date"]}'
                        + (f', no: {", ".join(map(str, last["against_us"]))}' if last['against_us'] else '')
                        + (f', abstained: {", ".join(map(str, last["abstained"]))}' if last['abstained'] else '') + '.')
    return row


@action('list_war_options', '对某国现在能用哪些战争目标宣战（只读，游戏逐个校验，带被拒原因原话：停战期、缺宣战理由等）',
        params={'country_id': '对方国家 ID（已接触）'})
def _list_war_options(ctx, country_id) -> dict:
    s = ctx.snapshot(120)
    cid = str(int(country_id))
    if cid not in s.known_country_ids():
        raise ValueError(f'国家 {cid} 还没接触过')
    pipe = ctx.pipe()
    defs = _war_goal_defs()
    if not defs:
        raise ValueError('could not read common/war_goals from the game folder: no war goal was tried')
    ok, no, silent = [], {}, []
    for g, d in sorted(defs.items()):     # every goal the game files have: a fixed list left wg_allegiance out (minister 2264)
        if not d['dlc_ok']:
            continue
        r = pipe.request('declare_war', target_country=int(cid), war_goal=g, dry_run=True)
        if r.get('game_ok'):
            ok.append(g)
        else:
            why = (r.get('output') or '').replace('game rejected the proposal: ', '')
            why = why.strip().removesuffix(' Never')      # the game's word for a goal nobody can pick: says nothing
            if 'no reason text' in why or why in ('', 'Never'):
                silent.append(g)
            elif why != 'unknown war goal':
                # one line per reason: a pact or truce refuses every goal with the same sentence, and a trigger tree runs to pages
                no.setdefault(why if len(why) <= 160 else why[:160] + '...', []).append(g)
    blanket = next((k for k in no if not ok and not silent and all(x.startswith(k) for x in no)), None)
    if blanket:     # a pact or a truce stands in front of every goal: one line, not the whole list
        no = {blanket: 'every war goal'}
    fv = _federation_war_vote(s, cid)
    return {'country_id': int(cid), 'can_declare_with': ok, 'cannot': no, 'refused_without_reason_n': len(silent),
            **({'federation_vote': fv} if fv else {}),
            'subjects_pledged_to_us': actions_diplomacy.fealty_to_us(s, overlord=cid),
            'likely_joiners': _war_backers(s, cid),
            'note': 'cannot = {被拒原因: [战争目标]}。likely_joiners = 对方的防御协定 / 同盟 / 联邦 / 宗主 / 附庸（及其附庸），宣战后多半会一起打你，先比一比军力（list_countries / get_diplomacy）。'
                    'wg_conquest = 拿走宣称过的星系（先 claim_system 宣称对方的星系）；wg_subjugation = 附庸；wg_humiliation = 羞辱（要先宣布对手 / 宿敌）。'
                    'wg_allegiance = 把向我方秘密效忠的附庸（subjects_pledged_to_us）从它的宗主手里接过来：对宗主宣战，没有这样的附庸就不能用。'
                    '宣战：run_action declare_war {country_id, war_goal}'}


@action('declare_war', '【会改动游戏，开战！】用某个战争目标对他国宣战——和外交界面"宣战"一样（游戏校验停战期、宣战理由等；工具不白送宣战理由）',
        params={'country_id': '对方国家 ID', 'war_goal': '战争目标（list_war_options 里 can_declare_with 的，如 wg_conquest）',
                'dry_run': '只校验，默认 false'})
def _declare_war(ctx, country_id, war_goal: str, dry_run: bool = False) -> dict:
    s = ctx.snapshot(300)
    cid = str(int(country_id))
    if cid not in s.known_country_ids():
        raise ValueError(f'国家 {cid} 还没接触过')
    fv = _federation_war_vote(s, cid)
    voted = fv is not None and not (fv['vote_type'] == 'leader' and fv['we_are_president'])
    r = ctx.pipe().request('declare_war', target_country=int(cid), war_goal=str(war_goal), dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}
    if fv:
        out['federation_vote'] = fv
    if voted and out['ok']:
        out['outcome'] = ('dry run: the game would start a federation war vote, not a war' if dry_run else
                          'a federation war vote was started, not a war: the members decide (list_war_options federation_vote.last_vote '
                          'gives the result once it is in)')
        if not dry_run:
            out['unconfirmed_hint'] = out['outcome']
    return out


@action('list_truces', '我方的停战期（只读）：和谁、从哪天起、类型、到哪天结束（停战期 10 年，defines TRUCE_YEARS）',
        params={})
def _list_truces(ctx) -> dict:
    from .localisation import render
    s = ctx.snapshot(120)
    _, c = s.country(None)
    T = s._section('truce') or {}
    names = s.countries()
    out = []
    for r in (c.get('relations_manager') or {}).get('relation') or []:
        if isinstance(r, dict) and r.get('truce') is not None:
            t = T.get(str(r['truce']))
            if not isinstance(t, dict):
                continue  # 停战已结束：关系里还留着编号，truce 段里已经没了
            sd = t.get('start_date') or ''
            end = None
            try:
                y, m, d = sd.split('.')
                end = f'{int(y) + 10}.{m}.{d}'
            except ValueError:
                pass
            out.append({'country_id': r.get('country'), 'country': render((names.get(str(r.get('country'))) or {}).get('name')),
                        'truce_type': t.get('truce_type'), 'start_date': sd, 'ends': end})
    return {'snapshot_date': s.date, 'truces': out, 'note': 'ends 按 10 年推算；游戏宣战校验会给出准确的截止日（list_war_options）'}


@action('list_claim_targets', '现在能宣称（claim）的星系（只读，游戏逐个校验）：只看离我方星系 max_jumps 跳以内、不是我方的星系。'
        '宣称花影响力，开战时用来要领土（战争目标），和平时也能挂着。带星系主人和跳数',
        params={'max_jumps': '最大跳数，默认 6'})
def _list_claim_targets(ctx, max_jumps: int = 6) -> dict:
    s = ctx.snapshot(120)
    own = set(map(str, s.owned_system_ids()))
    dist = _visible_systems(s, 30)
    # occupied enemy systems count as ours in _visible_systems (distance 0) but are claim targets all the same (minister 2459)
    cands = [sid for sid, d in dist.items() if isinstance(d, int) and 0 <= d <= int(max_jumps) and str(sid) not in own]
    res = ctx.pipe().request('build_dry_batch', kind='claim', keys=','.join(map(str, cands))).get('results') or {}
    out = [{'system_id': int(sid), 'system': s._system_name(sid), 'jumps': dist[sid]} for sid in cands if (res.get(str(sid)) or {}).get('ok')]
    out.sort(key=lambda x: x['jumps'])
    reasons = {}
    for v in res.values():
        if not v.get('ok'):
            k = (v.get('msg') or '').replace('game rejected the claim: ', '')[:90]
            reasons[k] = reasons.get(k, 0) + 1
    return {'claimable': out, 'checked': len(cands), 'rejected_reasons': reasons,
            'note': '宣称：run_action claim_system {system_id}（花影响力；花费以游戏界面为准，工具暂未读出）'}


@action('claim_system', '【会改动游戏】宣称一个星系——和星系界面点"宣称"一样（花影响力，游戏校验）。战时宣称的星系才能在和约里要走',
        params={'system_id': '星系 ID（list_claim_targets 里的）', 'dry_run': '只校验，默认 false'})
def _claim_system(ctx, system_id, dry_run: bool = False) -> dict:
    # Minister 2461: the dry run gives the cost estimate (the game's validator does not report the price); a real claim
    # reads the influence actually spent back from the after-save (post check claim_spent)
    est, infl = None, None
    try:
        s = ctx.snapshot(120)
        est = claim_cost_estimate(s, str(int(system_id)), _claim_jumps(s, str(int(system_id))))
        infl = _our_influence(s)
    except Exception:  # noqa: BLE001 - the estimate is extra, never fail the claim on it
        pass
    r = ctx.pipe().request('claim', system_id=int(system_id), dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run),
           'claim_cost_estimate': est,
           'claim_cost_note': 'ESTIMATE from the defines before modifiers (war_map occupied_unclaimed uses the same); the game '
                              'charges what its system view shows' + ('' if dry_run else '; influence_spent is the real cost')}
    if not dry_run and out['ok']:
        out['post_check'] = {'check': 'claim_spent', 'system_id': int(system_id), 'influence_before': infl}
    return out


def _our_influence(s) -> float | None:
    """Our influence stockpile from the country's economy module (cheap; empire_summary computes the whole overview)."""
    from .gamestate import _resources
    _, c = s.country(str(s.player_country_id()))
    econ = (((c or {}).get('modules') or {}).get('standard_economy_module') or {}).get('resources')
    v = (_resources(econ) or {}).get('influence')
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _claim_jumps(s, sid: str) -> int | None:
    """Hyperlane jumps from our nearest owned system to sid (multi-source BFS), as war_map occupied_unclaimed counts them."""
    G = s._section('galactic_object') or {}
    own = {str(x) for x in s.owned_system_ids()}
    if sid in own:
        return 0
    seen, frontier, d = set(own), list(own), 0
    while frontier:
        d += 1
        nxt = []
        for x in frontier:
            for h in _as_list_any((G.get(x) or {}).get('hyperlane')):
                t = str(h.get('to')) if isinstance(h, dict) and h.get('to') is not None else None
                if t and t not in seen:
                    if t == sid:
                        return d
                    seen.add(t)
                    nxt.append(t)
        frontier = nxt
    return None


def claim_spent_post_check(s, system_id, influence_before=None, **_) -> dict:
    """Read a real claim back from the after-snapshot: influence_spent = influence before - after (paused game: the claim is
    the only thing that moves it), claim_seen = the system lists a claim of ours."""
    me = str(s.player_country_id())
    g = (s._section('galactic_object') or {}).get(str(system_id)) or {}
    seen = any(isinstance(x, dict) and str(x.get('owner')) == me for x in _as_list_any(g.get('claims')))
    out = {'claim_seen': seen}
    after = _our_influence(s)
    if influence_before is not None and after is not None:
        out['influence_spent'] = round(float(influence_before) - after, 1)
        out['influence_after'] = round(after, 1)
    return out


def _passable(s):
    """ok(system_id) -> may our warships enter it: not held by a country with closed borders towards us (or that made us its
    rival) unless we are at war with it or it is hostile by type. Shared by find_route, war_map and war_guard jump counts."""
    me = str(s.player_country_id())
    owners = _system_controllers(s)  # who holds it now: occupation flips passability (minister 2394.06)
    closed, war = set(), set()
    for cid, c in s.countries().items():
        if not isinstance(c, dict):
            continue
        for r in (c.get('relations_manager') or {}).get('relation') or []:
            if isinstance(r, dict) and str(r.get('country')) == me:
                # 对方关闭边境，或对方把我方列为宿敌（游戏原话 "Borders are always closed towards rivals."，
                # 存档里没有 closed_borders 字段；2277 年 Union Snotalitvish 的 Istora 就是这样挡住舰队的）
                if r.get('closed_borders') == 'yes' or r.get('is_rival') == 'yes':
                    closed.add(str(cid))
    _, mine = s.country(me)
    for r in (mine.get('relations_manager') or {}).get('relation') or []:
        # hostile=yes 不等于交战（停战期也是 yes，2277 实测），只认 wars
        if isinstance(r, dict) and r.get('wars') is not None:
            war.add(str(r.get('country')))

    # Countries whose type is hostile by definition (crisis ai_empire, marauders, ...) are always fair game: their
    # "closed borders" do not keep warships out (minister 2486.09: Contingency-held Sargas 38 reported unreachable,
    # two jumps from our Ekavira)
    hostile = _hostile_owner_ids(s)

    def ok(sysid):
        o = owners.get(str(sysid))
        return o is None or o == me or o in war or o in hostile or o not in closed
    return ok


def _route(s, src, dst, avoid=frozenset()):
    """我方舰队从 src 到 dst 的超空间航道路线（BFS，按跳数）。禁行：对我方关闭边境、且没在和我方打仗的国家的星系。
    不算虫洞 / 星门 / L-gate；游戏实际按距离寻路，这里只判断"有没有路"和大致经过哪些星系。
    avoid: system ids (str) to go around; dst itself is never avoided."""
    from collections import deque
    G = s._section('galactic_object')
    owners = _system_controllers(s)
    ok = _passable(s)
    src, dst = str(src), str(dst)
    prev = {src: None}
    q = deque([src])
    blocked_by = {}
    while q:
        cur = q.popleft()
        if cur == dst:
            break
        for h in (G.get(cur) or {}).get('hyperlane') or []:
            nxt = str(h.get('to'))
            if nxt in prev or (nxt in avoid and nxt != dst):
                continue
            if not ok(nxt):
                blocked_by.setdefault(owners.get(nxt), set()).add(nxt)
                continue
            prev[nxt] = cur
            q.append(nxt)
    if dst not in prev:
        return None, {k: sorted(v) for k, v in blocked_by.items()}, owners
    path = []
    cur = dst
    while cur is not None:
        path.append(cur)
        cur = prev[cur]
    return path[::-1], {}, owners


def lane_reach(s, sources) -> set:
    """System ids (str) our fleets can reach by hyperlane from any of these systems (same rules as _route)."""
    G = s._section('galactic_object') or {}
    ok = _passable(s)
    seen = {str(x) for x in sources if str(x) in G}
    todo = list(seen)
    while todo:
        for h in _as_list_any((G.get(todo.pop()) or {}).get('hyperlane')):
            nxt = str(h.get('to')) if isinstance(h, dict) else None
            if nxt in G and nxt not in seen and ok(nxt):
                seen.add(nxt)
                todo.append(nxt)
    return seen


def route_hostiles(s, path) -> list:
    """Visible hostile warfleets and armed starbases in the systems of a route, the start left out (we are there already).
    Minister 2361.04: move_fleet said nothing about a hostile fleet half way."""
    sids = {str(x) for x in path[1:]}
    rows = _enemy_warfleets(s, sids) + _hostile_starbases(s, sids) if sids else []
    order = {str(x): i for i, x in enumerate(path)}
    return sorted(rows, key=lambda r: order.get(str(r.get('system_id')), 0))


def route_detour(s, src, dst, hostiles) -> list | None:
    """Fewest-jump route around the systems of these route_hostiles rows (the destination stays), or None."""
    avoid = {str(h['system_id']) for h in hostiles} - {str(src), str(dst)}
    return _route(s, src, dst, frozenset(avoid))[0] if avoid else None


def route_hostiles_text(s, path, hostiles) -> str:
    """One warning line for an order whose route meets hostiles, with the way around when there is one."""
    src, dst = str(path[0]), str(path[-1])
    who = '; '.join(f"{h.get('system')}({h['system_id']}): {h.get('name')} {h.get('power')}"
                    + (' starbase' if h.get('starbase') else '') + (' [destination]' if str(h['system_id']) == dst else '')
                    for h in hostiles[:6]) + (f' and {len(hostiles) - 6} more' if len(hostiles) > 6 else '')
    text = f'visible hostiles on the shortest route ({len(path) - 1} jumps; the game may take another way): {who}'
    if all(str(h['system_id']) == dst for h in hostiles):
        return text
    way = route_detour(s, src, dst, hostiles)
    if way is None:
        return text + '. No lane route goes around them'
    return text + (f'. A way around takes {len(way) - 1} jumps: ' + ' > '.join(f'{s._system_name(x)}({x})' for x in way)
                   + ' - order it leg by leg (append=true), the game picks its own way for a single order')


def resolve_system(s, ref) -> str:
    """A system given by id or by name -> its id (str). Exact name first (any case), then a part that fits one system only.
    Minister 2361.04: find_route with a name answered 'unreachable' because the name was used as an id."""
    from .localisation import render
    G = s._section('galactic_object') or {}
    q = str(ref).strip()
    if q.isdigit():
        if G and q not in G:
            raise ValueError(f'no system with id {q} (find_system searches by name)')
        return q
    named = [(str(k), str(render(g.get('name')) or '')) for k, g in G.items() if isinstance(g, dict)]
    hits = [x for x in named if x[1].lower() == q.lower()] or [x for x in named if q and q.lower() in x[1].lower()]
    if len(hits) == 1:
        return hits[0][0]
    if not hits:
        raise ValueError(f'no system named {q!r} (find_system searches by a part of the name)')
    raise ValueError(f'{q!r} fits {len(hits)} systems, give the id: ' + ', '.join(f'{n} = {k}' for k, n in hits[:8]))


@action('find_route', '我方舰队能不能从 A 星系开到 B 星系（只读）：按超空间航道 BFS，避开对我方关闭边境、又没在交战的国家的星系。'
        '有路给出经过的星系（含主人）；没路说明被哪些国家的边境挡住。A / B 可以给星系 ID，也可以给舰队 ID / 星球 ID. Lists visible hostiles on the way and a detour around them',
        params={'from_system': '起点星系 ID or name', 'to_system': '终点星系 ID or name', 'from_fleet': '或：起点 = 这支舰队所在星系',
                'to_planet': '或：终点 = 这颗星球所在星系'})
def _find_route(ctx, from_system=None, to_system=None, from_fleet=None, to_planet=None) -> dict:
    from .localisation import render
    s = ctx.snapshot(60)
    if from_fleet is not None:
        f = s._section('fleet').get(str(int(from_fleet))) or {}
        from_system = ((f.get('movement_manager') or {}).get('coordinate') or {}).get('origin')
    if to_planet is not None:
        pl = s._section('planets')['planet'].get(str(int(to_planet))) or {}
        to_system = (pl.get('coordinate') or {}).get('origin')
    if from_system is None or to_system is None:
        raise ValueError('要给 from_system / from_fleet 和 to_system / to_planet')
    if str(from_system) == '4294967295':
        raise ValueError('the start is on a hyperlane between two systems: ask again once the fleet has arrived')
    from_system, to_system = resolve_system(s, from_system), resolve_system(s, to_system)
    path, blocked, owners = _route(s, from_system, to_system)
    names = s.countries()
    cname = lambda o: render((names.get(str(o)) or {}).get('name')) if o else None  # noqa: E731
    if path is None:
        return {'reachable': False, 'from': s._system_name(from_system), 'to': s._system_name(to_system),
                'blocked_by': [{'country_id': o, 'country': cname(o), 'systems_seen': len(v)} for o, v in blocked.items()],
                'note': '没有不经过关闭边境的航道。办法：外交让对方开放边境（action_open_borders 由对方决定）/ 与其交战 / 走别的路'}
    # owners from _route are controllers (an occupied starbase counts for the occupier); show the true owner as owner and
    # the controller apart, as list_invasion_targets does (minister 2458.03: Avar 'UNE' here, 'CoM' there)
    true_owner = _system_owners(s)

    def hop(x):
        o, c = true_owner.get(str(x)), owners.get(str(x))
        return {'system_id': int(x), 'system': s._system_name(x), 'owner': cname(o),
                **({'controller': cname(c)} if str(c) != str(o) else {})}
    out = {'reachable': True, 'jumps': len(path) - 1,
           'path': [hop(x) for x in path],
           'note': 'fewest jumps; the game routes by travel time and may take another way (move_fleet reports game_route)'}
    dst_owner = owners.get(str(to_system))
    if dst_owner and dst_owner in actions_fleets._at_war_with(s) | _hostile_owner_ids(s):
        out['destination'] = f'enemy / hostile system ({cname(dst_owner)}): reachable for warships; civilian orders there are refused'
    # 路上有非帝国（怪物 / 事件 / 海盗…）的军用舰队：民用船（建造 / 科学 / 殖民）下前哨 / 建站等指令时游戏寻路会绕开，
    # 绕不开就报 "There is no route for the selected fleet to reach this system."（2226.12 大臣报：Ijax 里事件陨石 asteroid_faction
    # 挡住 Ampal Dir 唯一出口，建造船 Amazon 对 4 个目标都报没路，移动命令 dry-run 却通过、本工具也说可达）
    hz = _hostile_presence(s, set(str(x) for x in path))
    if hz:
        out['hostile_fleets_on_path'] = hz
        out['warning'] = '路上有非帝国的军用舰队：军舰能走，民用船的建造 / 勘测指令很可能报"没路"（游戏寻路避开敌对舰队）'
    try:
        foes = route_hostiles(s, path)
    except Exception:  # noqa: BLE001 - extra information, the route itself stands
        foes = []
    if foes:
        out['hostiles_on_path'] = foes
        if any(str(h['system_id']) != str(to_system) for h in foes):
            way = route_detour(s, from_system, to_system, foes)
            out['detour'] = ({'jumps': len(way) - 1, 'path': [hop(x) for x in way]} if way else
                             'none: no lane route goes around the hostile systems')
    return out


def hostile_to_us(s) -> set:
    """Country IDs whose warfleets threaten our ships: at war with us, or hostile by country type (crisis, marauders,
    amoebas ...). Placid fauna (Tiyanki: faction.hostile = no) and neutral empires are not in it. Cached per snapshot.
    Minister 2221 / 2223: war_loop stopped twice on civilian ships jumping past placid Tiyanki ('left system abruptly')."""
    cached = getattr(s, '_hostile_to_us', None)
    if cached is None:
        cached = set(actions_fleets._at_war_with(s)) | _hostile_owner_ids(s)
        try:
            s._hostile_to_us = cached
        except AttributeError:
            pass
    return cached


def _hostile_owner_ids(s) -> set:
    """Country IDs whose country type is hostile by definition (common/country_types faction.hostile = yes)."""
    from . import actions_alerts
    htypes = actions_alerts._hostile_country_types()
    return {str(cid) for cid, c in s.countries().items() if isinstance(c, dict) and c.get('type') in htypes}


def _enemy_warfleets(s, systems: set) -> list:
    """Visible hostile warfleets in these systems: fleets of countries at war with us plus non-empire hostiles
    (_hostile_presence), only in systems inside our approximate vision (fog of war)."""
    from . import actions_combat
    from .localisation import render
    vis = actions_combat._vision(s)
    sys_in = {str(x) for x in systems} & vis
    out = []
    F = s._section('fleet') or {}
    for cid in actions_fleets._at_war_with(s):
        _, c = s.country(cid)
        for ref in _as_list_any(((c or {}).get('fleets_manager') or {}).get('owned_fleets')):
            fid = str(ref.get('fleet')) if isinstance(ref, dict) else None
            f = F.get(fid) or {}
            sid = str(((f.get('movement_manager') or {}).get('coordinate') or {}).get('origin'))
            if fid and sid in sys_in and f.get('ship_class') in (None, 'shipclass_military') and _f_float(f.get('military_power')) > 0:
                out.append({'fleet_id': int(fid), 'name': render(f.get('name')) or fid, 'country': render((c or {}).get('name')),
                            'system': s._system_name(sid), 'system_id': int(sid), 'power': round(_f_float(f.get('military_power')))})
    from . import actions_alerts
    hostile_types = actions_alerts._hostile_country_types()  # placid Tiyanki etc. are not hostile (country_types faction.hostile)
    for h in _hostile_presence(s, sys_in):
        if h.get('owner_type') in hostile_types:
            out.append({**h, 'power': round(_f_float(h.get('military_power')))})
    return out


def _hostile_starbases(s, systems: set) -> list:
    """Visible armed starbases (military_power > 0) of countries hostile to us in these systems. Minister 2459 (Entropy's
    Maw 276, starbase fleet 285213299): transports were routed past a hostile starbase and war_map listed no threat there.
    Whose starbase it is = the system's controller (_system_controllers: the star's controller), not the save's
    owned_fleets owner, which keeps the de-jure owner of an occupied starbase. Rows like _enemy_warfleets plus
    starbase=True, level and de_jure_owner (when it differs)."""
    from . import actions_combat
    from .localisation import render
    vis = actions_combat._vision(s)
    me = str(s.player_country_id())
    hostile = {str(x) for x in hostile_to_us(s)}
    ctrl = {str(k): str(v) for k, v in _system_controllers(s).items()}
    owners = {str(k): str(v) for k, v in _system_owners(s).items()}
    G = s._section('galactic_object') or {}
    F = s._section('fleet') or {}
    S = s._section('ships') or {}
    SB = (s._section('starbase_mgr') or {}).get('starbases') or {}
    countries = s.countries()
    out = []
    for sid in sorted({str(x) for x in systems} & vis):
        c = ctrl.get(sid)
        if c is None or c == me or c not in hostile:
            continue
        for sb in _as_list_any((G.get(sid) or {}).get('starbases')):
            rec = SB.get(str(sb)) or {}
            fid = str((S.get(str(rec.get('station'))) or {}).get('fleet'))
            f = F.get(fid)
            if not isinstance(f, dict) or _f_float(f.get('military_power')) <= 0:
                continue
            row = {'fleet_id': int(fid), 'name': render(f.get('name')) or fid, 'country_id': c,
                   'country': render((countries.get(c) or {}).get('name')) or c, 'system': s._system_name(sid),
                   'system_id': int(sid), 'power': round(_f_float(f.get('military_power'))), 'starbase': True,
                   'level': str(rec.get('level') or '').replace('starbase_level_', '') or None}
            o = owners.get(sid)
            if o and o != c:
                row['de_jure_owner'] = render((countries.get(o) or {}).get('name')) or o
            out.append(row)
    return out


def _combat_foes(s) -> dict:
    """Fleet id -> system id of every live fleet (warfleet, starbase, monster ...) that a fleet of ours is in combat with.
    A fleet fighting ours is in sight whatever its owner; war_map / the route guard count it as danger (minister 2459)."""
    from .gamestate import combat_opponents
    F = s._section('fleet') or {}
    _, c = s.country(str(s.player_country_id()))
    mine = {str(r.get('fleet')) for r in _as_list_any(((c or {}).get('fleets_manager') or {}).get('owned_fleets'))
            if isinstance(r, dict)}
    out = {}
    for fid in mine:
        f = F.get(fid)
        if not isinstance(f, dict):
            continue
        for o in combat_opponents(f, F)[0]:
            if o not in mine:
                sid = _fleet_at(F.get(o) or {})
                if sid:
                    out[o] = sid
    return out


def _foe_row(s, fid, sid) -> dict:
    """A threat row (like _enemy_warfleets) for a fleet fighting ours: owner from owned_fleets, power, combat start."""
    from .localisation import render
    fid, sid = str(fid), str(sid)
    f = (s._section('fleet') or {}).get(fid) or {}
    owner = None
    for cid, c in s.countries().items():
        if isinstance(c, dict) and any(isinstance(r, dict) and str(r.get('fleet')) == fid for r in
                                       _as_list_any((c.get('fleets_manager') or {}).get('owned_fleets'))):
            owner = (str(cid), render(c.get('name')) or str(cid))
            break
    row = {'fleet_id': int(fid), 'name': render(f.get('name')) or fid, 'country_id': owner[0] if owner else None,
           'country': owner[1] if owner else '?', 'system': s._system_name(sid), 'system_id': int(sid),
           'power': round(_f_float(f.get('military_power'))), 'fighting_us': True,
           'combat_since': (f.get('combat') or {}).get('start_date')}
    if f.get('ship_class') == 'shipclass_starbase':
        row['starbase'] = True
    return row


FINAL_ARRIVAL_NOTE = ('final_arrival is when this fleet reaches the end of its whole trip, not the next system: it may leave '
                      'this system and pass others long before that date')


def _hostile_presence(s, systems: set) -> list:
    """这些星系里非帝国（type 不是 default）国家的军用舰队（怪物、事件陨石、海盗…）。只看存档位置，不判断外交关系。"""
    from .gamestate import fleet_arrival
    from .localisation import render
    owner = {}
    for cid, c in s.countries().items():
        if isinstance(c, dict) and c.get('type') not in ('default', None):
            for ref in _as_list_any((c.get('fleets_manager') or {}).get('owned_fleets')):
                owner[str(ref.get('fleet') if isinstance(ref, dict) else ref)] = (cid, c.get('type'), render(c.get('name')))
    out = []
    for fid, f in (s._section('fleet') or {}).items():
        if fid not in owner or not isinstance(f, dict) or f.get('ship_class') != 'shipclass_military':
            continue
        mm = f.get('movement_manager') or {}
        sysid = str((mm.get('coordinate') or {}).get('origin'))
        if sysid in systems:
            out.append({'fleet_id': int(fid), 'name': render(f.get('name')), 'owner_type': owner[fid][1], 'owner': owner[fid][2],
                        'system_id': int(sysid), 'system': s._system_name(sysid), 'military_power': _f_float(f.get('military_power')),
                        'final_arrival': fleet_arrival(s.date, mm)})
            if out[-1]['final_arrival']:
                # minister 2297.10: a crystal ship "moving until 2299.01.02" was read as due in the next system on that date;
                # it was there by 2297.12. The date is the end of its whole path, three jumps further on.
                out[-1]['final_arrival_note'] = FINAL_ARRIVAL_NOTE
    return out


@action('build_defense_platform', '【会改动游戏】在恒星基地造防御平台——和恒星基地"Defenses"页签点平台设计一样（游戏校验花费 / 平台上限，扣合金）。'
        '平台是专门的建造项（buildable_defense_platform），进恒星基地模块队列，不要船坞；游戏校验平台容量',
        params={'starbase_id': '我方恒星基地 ID', 'ship_size': 'military_station_small / medium / large，默认 small',
                'dry_run': '只校验，默认 true'})
def _build_defense_platform(ctx, starbase_id, ship_size: str = 'military_station_small', dry_run: bool = True) -> dict:
    # History: sub_bd6140 made the "starbase from design" buildable (refuses platform designs, no reason); build_ship went to
    # the shipyard queue and was refused at Sol / Rammas (minister 2241, campaign 8). The real one (2026-12-04, v4.6.1): the
    # defense platform buildable (ctor sub_bac890, like the AI), queued at starbase +0x880 - pipe op build_platform.
    designs = _designs_of(ctx.snapshot(60))
    ds = [d for d, sz in designs if sz == ship_size]
    if not ds:
        raise _no_design_error(ship_size, designs)
    r = ctx.pipe().request('build_platform', starbase_id=int(starbase_id), design_id=ds[-1], dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'design_id': ds[-1], 'dry_run': bool(dry_run)}


# War overview peace terms -> peace action +0x64 (v4.6.2 static RE: UI index 1/2/3 = force demands / status quo /
# surrender, mapped by the peace ctor to 2 / 0 / 1; 4 = none). See docs/re_notes.md "peace terms".
_PEACE_TERMS = {'status_quo': 0, 'surrender': 1, 'demand_surrender': 2}
_PEACE_TERM_TEXT = {  # the game's own WAROVERVIEW_*_DESC wording
    'status_quo': 'War Goals are disregarded and both sides seize occupied Claims.',
    'surrender': 'Allow the enemy to enforce all of their War Goal demands and seize all eligible Claims. '
                 'Ends the war at once; the enemy gets 6 months to dictate terms.',
    'demand_surrender': 'We enforce all of our War Goal demands and seize all eligible Claims (they must accept).',
}


def _war_goal_effect(key) -> dict | None:
    """A war goal's on_accept as the game words it, plus its AI surrender modifier and claim ceding rule."""
    from .localisation import _lookup
    if not key:
        return None
    d = _war_goal_defs().get(str(key)) or {}
    tips = d.get('accept_tooltips') or []
    return {'war_goal': key, 'name': _lookup(str(key)) or key,
            'on_accept': [{'key': t, 'text': _lookup(t)} for t in tips] or None,
            'cede_claims': d.get('cede_claims'),
            'surrender_acceptance': d.get('surrender_acceptance'),
            'note': 'on_accept lists every branch of the script (e.g. a fallen-empire variant); the winner gets the non-FE '
                    'branch unless the loser is a fallen empire'}


def _peace_costs(ctx, war: dict, term: str) -> dict:
    """What each peace term would hand over, from the save (fog-safe: our systems + what list_wars already shows)."""
    me_side = war['our_side']
    our_wg = war['attacker_war_goal'] if me_side == 'attacker' else war['defender_war_goal']
    their_wg = war['defender_war_goal'] if me_side == 'attacker' else war['attacker_war_goal']
    claims = _list_claims_on_us(ctx, war_id=war['war_id'], max_age_s=300)
    rows = claims.get('systems') or []
    occ = war.get('occupation') or {}

    def sysrow(r):
        return {'system_id': r['system_id'], 'system': r['system'],
                'to': [x['country_id'] for x in r['claimed_by'] if x['at_war_with_us']],
                'occupied_by_enemy': r['occupied_by_enemy'], 'colonies': [q['planet_id'] for q in r['colonies']]}

    enemy_claimed = [sysrow(r) for r in rows if any(x['at_war_with_us'] for x in r['claimed_by'])]
    our_claims = occ.get('our_claims_in_enemy_territory') or []
    if term == 'status_quo':
        return {'we_lose_systems': (claims.get('summary') or {}).get('lost_in_status_quo') or [],
                'we_gain_systems': [c for c in our_claims if c.get('occupied_by_us')],
                'war_goals': 'none enforced (both sides)'}
    if term == 'surrender':
        eff = _war_goal_effect(their_wg)
        rule = (eff or {}).get('cede_claims') or 'yes'
        lose = [] if rule == 'no' else [r for r in enemy_claimed if rule != 'occupied_only' or r['occupied_by_enemy']]
        return {'we_lose_systems': lose, 'we_gain_systems': [], 'enemy_war_goal_enforced': eff,
                'claims_rule': f'cede_claims = {rule}; which claims count as "eligible" is TODO(RE) - listed: every our '
                               'system an enemy in this war claims' + (' and occupies' if rule == 'occupied_only' else '')}
    eff = _war_goal_effect(our_wg)
    rule = (eff or {}).get('cede_claims') or 'yes'
    gain = [] if rule == 'no' else [c for c in our_claims if rule != 'occupied_only' or c.get('occupied_by_us')]
    return {'we_lose_systems': [], 'we_gain_systems': gain, 'our_war_goal_enforced': eff,
            'claims_rule': f'cede_claims = {rule}; "eligible" rule TODO(RE)'}


@action('offer_peace', '【会改动游戏】向交战主国求和——和战争界面"发送和谈提议"一样（游戏校验，对方 AI 决定接不接受）。'
        'term: status_quo（维持现状，默认）/ surrender（我方投降：对方执行它的战争目标并拿走宣称，战争立即结束）/ '
        'demand_surrender（要求对方投降：我方执行战争目标）。返回 costs：这个条款会割让 / 得到哪些星系、执行哪方战争目标。'
        '先 dry_run 看 costs；真投降要 accept_losses=true',
        params={'country_id': '对方主战国 ID（list_wars 里 role=primary 的那个）',
                'term': 'status_quo（默认）/ surrender / demand_surrender',
                'war_id': 'list_wars 的 war_id；对方是我方多场战争的主战国时必填',
                'accept_losses': '真投降（surrender 且 dry_run=false）必须为 true',
                'dry_run': '只校验并给出 costs，默认 false'})
def _offer_peace(ctx, country_id, term: str = 'status_quo', war_id=None, accept_losses: bool = False,
                 dry_run: bool = False) -> dict:
    term = str(term or 'status_quo').strip().lower()
    if term not in _PEACE_TERMS:
        raise ValueError(f'term must be one of {sorted(_PEACE_TERMS)}')
    wars = _list_wars(ctx, 300).get('wars') or []
    if not wars:
        raise ValueError('快照里我方没有战争（如果刚开战，先刷新快照）')
    cid = str(int(country_id))
    ok_targets, matching = set(), []
    for w in wars:
        enemy = w['defenders'] if w['our_side'] == 'attacker' else w['attackers']
        prim = {str(x['country_id']) for x in enemy if x.get('role') == 'primary'}
        ok_targets |= prim
        if cid in prim and (war_id is None or str(w['war_id']) == str(war_id)):
            matching.append(w)
    if cid not in ok_targets:
        raise ValueError(f'只能向交战的对方主战国求和：{sorted(ok_targets)}')
    if not matching:
        raise ValueError(f'war {war_id} is not a war where {cid} is the enemy primary; '
                         f'wars with {cid}: {[w["war_id"] for w in wars if cid in {str(x["country_id"]) for x in w["attackers"] + w["defenders"]}]}')
    if len(matching) > 1:
        raise ValueError(f'{cid} is the enemy primary in several wars {[w["war_id"] for w in matching]}: pass war_id')
    war = matching[0]
    if war.get('our_role') not in (None, 'primary'):
        lead = war.get('our_war_leader') or {}
        return {'ok': False, 'refused_by_tool': True, 'term': term, 'war_id': war['war_id'], 'war': war.get('name'),
                'our_role': war.get('our_role'), 'our_war_leader': lead or None, 'dry_run': bool(dry_run),
                'why': f'we are a co-belligerent ({war.get("our_role")}) in this war, not the main '
                       f'{war["our_side"]}: the game lets only the main attacker or defender send peace offers. '
                       f'{(lead.get("name") or lead.get("country_id")) if lead else "Our war leader"} decides the peace; '
                       'our war goal is not ours to press or concede here'}
    if term == 'surrender' and not dry_run and not accept_losses:
        raise ValueError('surrender hands the enemy its war goal and claims and ends the war at once: '
                         'run with dry_run=true to see costs, then pass accept_losses=true')
    costs = _peace_costs(ctx, war, term)
    r = ctx.pipe().request('offer_peace', target_country=int(cid), war_id=int(war['war_id']),
                           term=_PEACE_TERMS[term], dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'term': term, 'term_text': _PEACE_TERM_TEXT[term],
            'war_id': war['war_id'], 'war': war.get('name'), 'costs': costs, 'dry_run': bool(dry_run),
            'note': 'costs come from the save and the war goal scripts; the game applies the terms itself. status_quo and '
                    'demand_surrender change the game only if the AI accepts. surrender: SEND_SURRENDER_DESC says an '
                    'unconditional surrender ends the war at once (whether this offer path is that unconditional one: '
                    'not verified in game).'}


@action('list_ground_forces', '地面防御（只读）：我方每颗星球上的陆军（数量、血量、类型），已经登陆到我方星球的外国陆军，'
        '以及载在外国舰船上的陆军（运兵舰，按所在星系，只列我方视野内）。our_transports = armies on our own transports, health per fleet. 招募用 list_army_options / recruit_army',
        params={'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_ground_forces(ctx, max_age_s: float = 60) -> dict:
    from collections import defaultdict
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    planets = s._section('planets')['planet']
    col2planet = {str(p.get('colony')): (pid, p) for pid, p in planets.items()
                  if isinstance(p, dict) and p.get('colony') is not None}
    ships = s._section('ships') or {}
    fleets = s._section('fleet') or {}
    seen = _visible_systems(s, 1)
    ours = defaultdict(lambda: {'armies': 0, 'health': 0.0, 'max_health': 0.0, 'types': defaultdict(int)})
    landed, embarked = [], defaultdict(lambda: {'armies': 0, 'health': 0.0})
    aboard = defaultdict(lambda: {'armies': 0, 'health': 0.0, 'max_health': 0.0})  # our armies on our transports, by fleet
    for aid, a in (s._section('army') or {}).items():
        if not isinstance(a, dict):
            continue
        owner = str(a.get('owner'))
        hp, mx = float(a.get('health') or 0), float(a.get('max_health') or 0)
        col = str(a.get('colony')) if a.get('colony') is not None else None
        if col and col in col2planet:
            pid, p = col2planet[col]
            if owner == me:
                o = ours[pid]
                o['armies'] += 1
                o['health'] += hp
                o['max_health'] += mx
                o['types'][a.get('type')] += 1
                o['name'] = _planet_label(p)
            elif str(p.get('owner')) == me:
                landed.append({'army_id': aid, 'owner': owner, 'type': a.get('type'), 'health': hp, 'planet_id': int(pid),
                               'planet': _planet_label(p)})
        elif a.get('ship') is not None and owner == me:
            # Minister 2392.04: the health of the armies on our own transports was not shown anywhere
            o = aboard[str((ships.get(str(a.get('ship'))) or {}).get('fleet'))]
            o['armies'] += 1
            o['health'] += hp
            o['max_health'] += mx
        elif a.get('ship') is not None and owner != me:
            sh = ships.get(str(a.get('ship'))) or {}
            fl = fleets.get(str(sh.get('fleet'))) or {}
            sysid = ((fl.get('movement_manager') or {}).get('coordinate') or {}).get('origin')
            if sysid is not None and str(sysid) in seen:
                key = (owner, str(sh.get('fleet')), str(sysid))
                embarked[key]['armies'] += 1
                embarked[key]['health'] += hp
    from .localisation import render
    army_queues = []  # recruits still being trained: they are in the planet's army queue, not in planet_queue's build queue
    for pid, p in planets.items():
        if not isinstance(p, dict) or str(p.get('owner')) != me:
            continue
        rows = s.army_queue_rows(p, pid)
        if rows:
            types = defaultdict(int)
            for r in rows:
                types[r.get('key')] += 1
            army_queues.append({'planet_id': int(pid), 'name': _planet_label(p), 'queued': len(rows), 'types': dict(types),
                                'next_done_in_days_est': min(r['done_in_days_est'] for r in rows),
                                'last_done_in_days_est': max(r['done_in_days_est'] for r in rows)})
    transports = []
    for fid, o in sorted(aboard.items()):
        fl = fleets.get(fid) or {}
        sysid = ((fl.get('movement_manager') or {}).get('coordinate') or {}).get('origin')
        transports.append({'fleet_id': int(fid) if fid.isdigit() else fid, 'name': render(fl.get('name')) or fid,
                           'system': 'in transit' if str(sysid) == '4294967295' else s._system_name(sysid),
                           'armies': o['armies'], 'health': round(o['health']), 'max_health': round(o['max_health'])})
    return {
        'snapshot_date': s.date,
        'our_transports': transports,
        'our_transports_total': {'armies': sum(x['armies'] for x in transports), 'health': sum(x['health'] for x in transports),
                                 'max_health': sum(x['max_health'] for x in transports)},
        'our_planets': [{'planet_id': int(pid), 'name': o.get('name'), 'armies': o['armies'], 'health': round(o['health']),
                         'max_health': round(o['max_health']), 'types': dict(o['types'])} for pid, o in ours.items()],
        'enemy_landed_on_our_planets': landed,
        'army_queues': army_queues,
        'army_queues_total': sum(x['queued'] for x in army_queues),
        'foreign_armies_in_transports_nearby': [{'owner': k[0], 'fleet_id': k[1], 'system_id': k[2], 'system': s._system_name(k[2]),
                                                 'armies': v['armies'], 'health': round(v['health'])} for k, v in embarked.items()],
        'note': '入侵：对方陆军总血量 > 我方星球陆军总血量时容易失守。我方舰队把运兵舰打掉最有效（attack_fleet / move_fleet）',
    }


def _army_type_keys(game_dir) -> list[str]:
    """common/armies 里的陆军类型键（防御 / 突击两个文件；事件、占领陆军不能招）。"""
    import re
    keys = []
    for name in ('00_defense_armies.txt', '01_assault_armies.txt'):
        f = game_dir / 'common' / 'armies' / name
        if f.exists():
            keys += re.findall(r'^([A-Za-z0-9_]+)\s*=\s*\{', f.read_text(encoding='utf-8-sig', errors='replace'), re.M)
    return list(dict.fromkeys(keys))


def _founder_species(ctx) -> int:
    _, c = ctx.snapshot(300).country(None)
    return int(c.get('founder_species_ref') or 0)


@action('list_army_options', '某颗我方星球现在能招哪些陆军（只读，游戏校验逐个 dry-run，带花费）。兵源默认创始物种',
        params={'planet_id': '我方星球 ID', 'species_id': '兵源物种 ID，默认创始物种'})
def _list_army_options(ctx, planet_id, species_id=None) -> dict:
    sp = int(species_id) if species_id is not None else _founder_species(ctx)
    keys = _army_type_keys(ctx.config.GAME_DIR)
    pipe = ctx.pipe()
    out = []
    for k in keys:
        r = pipe.build_army(int(planet_id), k, sp, dry_run=True)
        if r.get('game_ok'):
            out.append({'type': k, 'detail': r.get('output')})
    return {'planet_id': int(planet_id), 'species_id': sp, 'recruitable': out, 'checked': len(keys),
            'note': '招募：run_action recruit_army {planet_id, army_type, count}。突击陆军（assault_army）才能上运兵船去入侵；'
                    '防御陆军只守本星球（本帝国界面目前只给突击陆军）'}


@action('embark_armies', '【会改动游戏】把我方星球地表上的突击陆军送进轨道、编成运兵舰队——和星球陆军页"Embark"一样（游戏校验；防御陆军不能上船）。'
        '之后用 move_fleet 开过去、land_armies 登陆',
        params={'planet_id': '我方星球 ID', 'count': '上几支，默认全部突击陆军', 'dry_run': '只校验，默认 false',
                'force': 'embark even with a visible hostile warfleet in the system (the transport spawns in orbit), default false'})
def _embark_armies(ctx, planet_id, count=None, dry_run: bool = False, force: bool = False) -> dict:
    here, near = _army_spawn_danger(ctx, planet_id)
    if here and not force:
        return {'ok': False, 'refused_by_tool': True, 'dry_run': bool(dry_run),
                'output': 'refused: hostile warfleet in this system - the embarked armies become a transport in orbit and are '
                          'destroyed: ' + '; '.join(f"{f['country']} {f['name']} ({f['fleet_id']}, power {f['power']})" for f in here)
                          + '. Clear the system first, or force=true'}
    s = ctx.snapshot(60)
    pl = s._section('planets')['planet'].get(str(int(planet_id))) or {}
    col = str(pl.get('colony'))
    me = str(s.player_country_id())
    ids = [k for k, a in (s._section('army') or {}).items() if isinstance(a, dict) and str(a.get('owner')) == me
           and str(a.get('colony')) == col and a.get('type') == 'assault_army']
    if not ids:
        raise ValueError(f'星球 {planet_id} 地表没有我方突击陆军')
    if count is not None:
        ids = ids[:int(count)]
    r = ctx.pipe().request('embark_armies', army_ids=','.join(ids), dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'armies': len(ids), 'dry_run': bool(dry_run),
           'note': '上船后在 list_fleets 里找新的 shipclass_transport 舰队'}
    warn = [f"force=true: hostile warfleet in this system: {'; '.join(f['name'] + ' ' + str(f['power']) for f in here)}"] if here else []
    if near:
        warn.append(f"hostile warfleets next door: {'; '.join(f['name'] + ' ' + str(f['power']) + ' at ' + str(f['system']) for f in near)}"
                    ' - move_fleet / land_armies refuse routes next to them without an escort')
    if warn:
        out['warnings'] = warn
    return out


def _army_spawn_danger(ctx, planet_id) -> tuple[list, list]:
    """(visible hostile warfleets in the planet's system, ... in adjacent systems). A finished assault army spawns in orbit as
    a transport fleet when the UI's 'Deploy In Orbit' is on (minister 2339.03: Transport Fleet 1 spawned next to Cardorth
    fleet 2736 at Fouahiri and was destroyed)."""
    s = ctx.snapshot(120)
    p = ((s._section('planets') or {}).get('planet') or {}).get(str(int(planet_id))) or {}
    sid = str((p.get('coordinate') or {}).get('origin'))
    lanes = (s._section('galactic_object') or {}).get(sid, {}).get('hyperlane') or []
    near = {str(h.get('to')) for h in _as_list_any(lanes) if isinstance(h, dict)}
    return _enemy_warfleets(s, {sid}), _enemy_warfleets(s, near)


@action('recruit_army', '【会改动游戏】招募陆军——和星球界面陆军页点招募一样：进该星球的陆军队列（一次造一支），扣矿物（突击陆军 100 矿物）。'
        '注意：界面"Deploy In Orbit"开着时，造好的突击陆军直接出现在轨道上成运兵舰队（不是守军），敌舰在场会被打掉——'
        '本星系有可见敌方军舰时工具拒绝（accept_risk=true 照样招），相邻星系有时给 warning。dry_run=true 只校验',
        params={'planet_id': '我方星球 ID', 'army_type': '陆军类型，默认 assault_army（list_army_options 里的）',
                'count': '招几支，默认 1（最多 20）', 'species_id': '兵源物种 ID，默认创始物种', 'dry_run': '只校验，默认 false',
                'accept_risk': '本星系有敌舰也照样招，默认 false'})
def _recruit_army(ctx, planet_id, army_type: str = 'assault_army', count=1, species_id=None, dry_run: bool = False,
                  accept_risk: bool = False) -> dict:
    n = int(count)
    if not 1 <= n <= 20:
        raise ValueError('count 须在 1–20 之间')
    here, near = _army_spawn_danger(ctx, planet_id)
    if here and not accept_risk and not dry_run:
        return {'ok': False, 'refused_by_tool': True,
                'output': 'refused: hostile warfleet in this system - a finished army spawns in orbit as a transport and is destroyed: '
                          + '; '.join(f"{f['country']} {f['name']} ({f['fleet_id']}, power {f['power']})" for f in here),
                'hint': 'recruit elsewhere, or accept_risk=true; a transport that already spawned can land on its own planet '
                        '(land_armies {fleet_id, planet_id}) to become garrison'}
    sp = int(species_id) if species_id is not None else _founder_species(ctx)
    pipe = ctx.pipe()
    warn = (f"hostile warfleets next door: {'; '.join(f['name'] + ' ' + str(f['power']) for f in near)} - a finished army spawns in "
            'orbit as a transport; land it on its planet right away (land_armies)') if near else None
    eta = _recruit_eta(ctx, planet_id, str(army_type), n)
    if dry_run:
        r = pipe.build_army(int(planet_id), str(army_type), sp, dry_run=True)
        out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': True, **eta.get('fields', {})}
        if here or warn:
            out['warning'] = ('hostile warfleet in this system (the real call is refused without accept_risk)' if here else warn)
        if eta.get('slow'):
            out['slow_warning'] = eta['slow']
        return out
    done, last = 0, None
    for _ in range(n):
        last = pipe.build_army(int(planet_id), str(army_type), sp, dry_run=False)
        if not last.get('game_ok'):
            break
        done += 1
    out = {'ok': done == n, 'queued': done, 'requested': n, 'output': (last or {}).get('output'), 'species_id': sp,
           **(_recruit_eta(ctx, planet_id, str(army_type), done, before=eta).get('fields', {}) if done else {}),
           'note': 'the armies come out of this planet\'s army queue one at a time: planet_queue {planet_id} army_queue, '
                   'list_ground_forces army_queues'}
    if warn:
        out['warning'] = warn
    if done and eta.get('slow'):
        out['slow_warning'] = eta['slow']
    return out


def _army_build_days(game_dir, army_type: str) -> float | None:
    """`time` of an army type in common/armies (assault_army = 90 in 4.6.2)."""
    import re
    for name in ('00_defense_armies.txt', '01_assault_armies.txt'):
        f = game_dir / 'common' / 'armies' / name
        if not f.exists():
            continue
        text = f.read_text(encoding='utf-8-sig', errors='replace')
        m = re.search(r'^' + re.escape(army_type) + r'\s*=\s*\{(.*?)^\}', text, re.M | re.S)
        if m:
            t = re.search(r'^\ttime\s*=\s*([0-9.]+)', m.group(1), re.M)
            return float(t.group(1)) if t else None
    return None


RECRUIT_SLOW_DAYS = 180


def _recruit_eta(ctx, planet_id, army_type: str, n: int, before: dict | None = None) -> dict:
    """When n more recruits of army_type at this planet come out. A planet's army queue builds `simultaneous` (1) armies at
    a time, each needs progress_needed points (assault_army 90; minister 2662.06: 20 at one planet = ~5 years, and the empty
    planet_queue made it look as if nothing had been queued). Days assume one progress point per day (*_est).
    before = the result of the call made before queuing: its backlog is used (the fresh snapshot may not have the items)."""
    try:
        s = ctx.snapshot(60)
        pid = str(int(planet_id))
        p = ((s._section('planets') or {}).get('planet') or {}).get(pid) or {}
        rows = s.army_queue_rows(p, pid)
        queues = ((s._section('construction') or {}).get('queue_mgr') or {}).get('queues') or {}
        par = max([int(float((queues.get(q) or {}).get('simultaneous') or 1)) for q in s.army_queue_ids(pid)] or [1])
    except Exception:  # noqa: BLE001 - an estimate must never break a recruit
        return {}
    per = None
    for r in rows:  # the queue's own progress_needed carries build-speed modifiers the file value lacks
        if r.get('key') == army_type:
            try:
                per = float(str(r['progress']).split('/')[1])
                break
            except (IndexError, ValueError):
                pass
    per = per or _army_build_days(ctx.config.GAME_DIR, army_type)
    if not per:
        return {}
    if before is not None:
        backlog_n, backlog_days = before['backlog_n'], before['backlog_days']
    else:
        backlog_n, backlog_days = len(rows), max((r['done_in_days_est'] for r in rows), default=0)
    import math
    first = backlog_days + per
    last = backlog_days + math.ceil(n / par) * per
    today = _date_days(s.date)
    fields = {'army_queue_ahead': backlog_n, 'days_each_est': per, 'parallel': par,
              'first_done_in_days_est': round(first), 'last_done_in_days_est': round(last),
              'last_done_date_est': _days_to_date(today + round(last)) if today else None}
    out = {'fields': fields, 'backlog_n': backlog_n, 'backlog_days': backlog_days}
    if last > RECRUIT_SLOW_DAYS:
        out['slow'] = (f'this planet recruits {par} army at a time, {per:.0f} days each: the last of these {n} comes out in '
                       f'~{last:.0f} days ({fields["last_done_date_est"]}). Spread recruits over several planets to get them '
                       'sooner (each planet has its own army queue)')
    return out


# ---------------- 防守方战争目标（宣战对话框 "Set War Goal"） ----------------
_WAR_GOAL_DEFS: dict = {}


def _war_goal_defs() -> dict:
    """common/war_goals：{键: {'requires_dlc': [...], 'dlc_ok': bool}}"""
    if _WAR_GOAL_DEFS:
        return _WAR_GOAL_DEFS
    from . import config
    from .clausewitz import parse_script
    for f in sorted((config.GAME_DIR / 'common' / 'war_goals').glob('*.txt')):
        try:
            d = parse_script(f.read_bytes())
        except Exception:  # noqa: BLE001
            continue
        for k, v in (d.items() if isinstance(d, dict) else []):
            if isinstance(v, dict) and k.startswith('wg_'):
                req = _dlc_requirements(v.get('potential')) + _dlc_requirements(v.get('possible'))
                try:
                    sa = float(v.get('surrender_acceptance'))
                except (TypeError, ValueError):
                    sa = None
                _WAR_GOAL_DEFS[k] = {'requires_dlc': sorted(set(req)) or None,
                                     'dlc_ok': (not req) or any(actions_diplomacy._dlc_trigger_installed(t) for t in req),
                                     'surrender_acceptance': sa,
                                     # default (field absent) = all eligible claims; occupied_only / no in some goals
                                     'cede_claims': str(v.get('cede_claims') or 'yes'),
                                     'accept_tooltips': _custom_tooltips(v.get('on_accept'))}
    return _WAR_GOAL_DEFS


def _custom_tooltips(node) -> list[str]:
    """custom_tooltip keys inside an on_accept block, in file order (iterative walk, no recursion)."""
    out, stack = [], [node]
    while stack:
        n = stack.pop()
        if isinstance(n, list):
            stack.extend(reversed(n))
        elif isinstance(n, dict):
            for k, v in reversed(list(n.items())):
                if k == 'custom_tooltip':
                    for t in (v if isinstance(v, list) else [v]):
                        if isinstance(t, str) and t not in out:
                            out.append(t)
                else:
                    stack.append(v)
    return out


@action('list_defender_war_goals', '防守方能设的战争目标（只读）：对全部战争目标类型逐个让游戏 dry-run（和宣战对话框 "Set War Goal" 同一条命令），'
        '列出游戏接受的，以及被拒的原因（需要没装 DLC 的不试）',
        params={'war_id': '战争 ID（list_wars 里的）', 'show_rejected': '也列出被拒的及原因，默认 true'})
def _list_defender_war_goals(ctx, war_id, show_rejected: bool = True) -> dict:
    from .localisation import table
    loc = table()
    pipe = ctx.pipe()
    ok, bad = [], []
    for k, d in sorted(_war_goal_defs().items()):
        if not d['dlc_ok']:
            continue
        r = pipe.request('set_war_goal', war_id=int(war_id), war_goal=k, dry_run=True)
        row = {'war_goal': k, 'name': _strip_fmt_any(loc.get('war_goal_' + k) or loc.get(k)),
               'desc': _strip_fmt_any(loc.get('war_goal_' + k + '_desc')), 'detail': r.get('output')}
        (ok if r.get('game_ok') else bad).append(row)
    out = {'war_id': int(war_id), 'available': ok,
           'note': '设定：run_action set_war_goal {war_id, war_goal, dry_run}。只能设一次（SET_WAR_GOAL_ALREADY_SET）'}
    if show_rejected:
        out['rejected'] = [b for b in bad if 'no reason text' not in str(b['detail'])]
        out['rejected_without_reason'] = len([b for b in bad if 'no reason text' in str(b['detail'])])
    return out


@action('set_war_goal', '【dry_run=false 时会改动游戏】防守方设定战争目标（宣战对话框 "Set War Goal" 同一条命令，游戏校验并给原因；只能设一次）',
        params={'war_id': '战争 ID', 'war_goal': '战争目标键（list_defender_war_goals 里的）', 'dry_run': '只校验，默认 false'})
def _set_war_goal(ctx, war_id, war_goal: str, dry_run: bool = False) -> dict:
    d = _war_goal_defs().get(str(war_goal))
    if d is None:
        raise ValueError(f'没有战争目标 {war_goal}')
    if not d['dlc_ok']:
        raise ValueError(f'{war_goal} 需要没装的 DLC {d["requires_dlc"]}')
    r = ctx.pipe().request('set_war_goal', war_id=int(war_id), war_goal=str(war_goal), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}


# ---------------- Ground combat status (2026-12-02, minister: war_loop missed the Theia invasion until 5 armies were lost) ----------------
def ground_combat_status(s) -> list:
    """Planets where our armies stand on a colony we do not own (= an invasion in progress), with both sides' army health.
    Save fields (checked 2410.11): army.colony = where it stands (army.ship when embarked), health / max_health, owner."""
    from .localisation import render
    import re
    me = str(s.player_country_id())
    by_col = {}
    for a in (s._section('army') or {}).values():
        if not isinstance(a, dict) or a.get('colony') is None:
            continue
        by_col.setdefault(str(a['colony']), []).append(a)
    # Only colonies where our armies stand matter; map just those to planets (speed: parsing all ~6400 planets for the
    # colony -> planet map took ~1 s per pass; the raw colony line pre-filters, the parsed value is checked)
    need = {col for col, xs in by_col.items() if any(str(a.get('owner')) == me for a in xs)}
    if not need:
        return []
    P = (s._section('planets') or {}).get('planet') or {}
    if hasattr(P, 'keys_matching'):
        rx = re.compile(rb'\n\t\t\tcolony=(?:' + b'|'.join(re.escape(c.encode()) for c in sorted(need)) + rb')\r?\n')
        cand = ((pid, P.get(pid)) for pid in P.keys_matching(rx))
    else:
        cand = P.items()
    col_planet = {str(p.get('colony')): (pid, p) for pid, p in cand
                  if isinstance(p, dict) and str(p.get('colony')) in need}
    out = []
    for col, armies in by_col.items():
        pid, p = col_planet.get(col, (None, {}))
        owner = str(p.get('owner'))
        ours = [a for a in armies if str(a.get('owner')) == me]
        if not ours or owner == me:
            continue
        theirs = [a for a in armies if str(a.get('owner')) != me]
        # Occupied planet (controller = us) with no other armies on it = our garrison, not a fight. Minister 2411: Theia
        # (owner SHS until peace, controller us, our 3 armies vs 0) stopped war_loop every run.
        if str(p.get('controller')) == me and not theirs:
            continue
        hp = lambda xs: round(sum(_f_float(a.get('health')) for a in xs), 1)  # noqa: E731
        mx = lambda xs: round(sum(_f_float(a.get('max_health')) for a in xs), 1)  # noqa: E731
        out.append({'planet_id': int(pid) if pid else None, 'planet': render(p.get('name')), 'owner': owner,
                    'controller': str(p.get('controller')),
                    'our_armies': len(ours), 'our_health': hp(ours), 'our_max': mx(ours),
                    'their_armies': len(theirs), 'their_health': hp(theirs), 'their_max': mx(theirs)})
    return out


# ---------------- Third-party armies and invasion outcomes (minister 2348.05: our invasion of Micaw won, but the League of
# Tendor had 22 armies in the system and the planet went to them; nothing had warned, and nothing said who got it) ----------
def third_party_armies(s, planet_id) -> list:
    """Armies of countries other than us and the planet's owner that stand on the planet, or ride in fleets in its system or
    flying to it. Fog of war: nothing unless the planet's system is in our vision; inbound fleets only when they are in our
    vision too. One row per country: {country_id, country, armies, health, on_planet, in_system, inbound, at_war_with_us}."""
    import re
    from . import actions_combat
    from .localisation import render
    pl = ((s._section('planets') or {}).get('planet') or {}).get(str(int(planet_id))) or {}
    if not isinstance(pl, dict) or pl.get('colony') is None:
        return []
    me, owner, col = str(s.player_country_id()), str(pl.get('owner')), str(pl['colony'])
    sysid = str((pl.get('coordinate') or {}).get('origin'))
    vis = actions_combat._vision(s)
    if sysid not in vis:
        return []
    F = s._section('fleet') or {}
    if hasattr(F, 'keys_matching'):  # raw pre-filter: fleets whose position or target names this system (parsed values checked)
        cand = ((k, F.get(k)) for k in F.keys_matching(re.compile(rb'\torigin=' + sysid.encode() + rb'\r?\n')))
    else:
        cand = F.items()
    ship_where = {}
    for _fid, f in cand:
        if not isinstance(f, dict):
            continue
        mm = f.get('movement_manager') or {}
        at = str((mm.get('coordinate') or {}).get('origin'))
        to = str((mm.get('target_coordinate') or {}).get('origin'))
        where = 'in_system' if at == sysid else ('inbound' if to == sysid and at in vis else None)
        if where:
            for sh in _as_list_any(f.get('ships')):
                ship_where[str(sh.get('ship') if isinstance(sh, dict) else sh)] = where
    war = actions_fleets._at_war_with(s)
    names = s.countries()
    rows = {}
    for a in (s._section('army') or {}).values():
        if not isinstance(a, dict):
            continue
        o = str(a.get('owner'))
        if o in (me, owner, 'None'):
            continue
        if a.get('colony') is not None and str(a.get('colony')) == col:
            where = 'on_planet'
        elif a.get('ship') is not None and str(a.get('ship')) in ship_where:
            where = ship_where[str(a.get('ship'))]
        else:
            continue
        r = rows.setdefault(o, {'country_id': int(o) if o.isdigit() else o, 'country': render((names.get(o) or {}).get('name')) or o,
                                'armies': 0, 'health': 0.0, 'on_planet': 0, 'in_system': 0, 'inbound': 0, 'fighting': 0,
                                'retreating': 0, 'at_war_with_us': o in war})
        r['armies'] += 1
        r[where] += 1
        r['health'] += _f_float(a.get('health'))
        # Foosh'ro 2349.07: landed armies in a ground battle with the owner carry ground_combat (the battle id) and, once they
        # break off, retreat_date (when they leave); ground_combat_status lists only battles with our armies in them
        if where == 'on_planet' and a.get('ground_combat') is not None:
            r['fighting'] += 1
            rd = a.get('retreat_date')
            if rd and _date_days(rd) >= _date_days(s.date):
                r['retreating'] += 1
                r['retreat_by'] = min(r.get('retreat_by') or rd, rd, key=_date_days)
    for r in rows.values():
        r['health'] = round(r['health'])
    return sorted(rows.values(), key=lambda r: -r['health'])


def third_party_warning(s, planet_id, rows=None) -> str | None:
    """One warning line for third-party armies at a planet we invade (None when there are none)."""
    rows = third_party_armies(s, planet_id) if rows is None else rows
    if not rows:
        return None
    from .localisation import render
    pl = ((s._section('planets') or {}).get('planet') or {}).get(str(int(planet_id))) or {}
    parts = []
    for r in rows:
        where = ', '.join(f'{r[k]} {k.replace("_", " ")}' for k in ('on_planet', 'in_system', 'inbound') if r[k])
        if r.get('fighting'):
            where += f", {r['fighting']} in a ground battle with the owner"
        if r.get('retreating'):
            where += f", {r['retreating']} retreating by {r['retreat_by']}"
        parts.append(f"{r['country']} {r['armies']} armies {r['health']} HP ({where}; "
                     + ('at war with us: they add to the defenders' if r['at_war_with_us'] else 'not at war with us: '
                        'if they land too, the planet can go to them instead of us') + ')')
    return (f"third-party armies at {render(pl.get('name')) or planet_id}: " + '; '.join(parts)
            + ' - Micaw 2348.05: our invasion won and the League of Tendor got the planet')


def third_party_controller(s, planet_id) -> dict | None:
    """The planet is held (controller) by a country that is neither us nor at war with us - an ally / co-belligerent that
    occupied it first, or a neutral. Landing there does not take it: our armies have nobody to fight and the occupier keeps
    it (minister 2666.12: 21 armies landed on Gozam II, 0 defenders, the League of Tendor held it with 5 armies; only
    ground_combat said so, after the landing). Fog of war: None unless the planet's system is in our vision.
    {controller_id, controller, owner_id, at_war_with_owner, text} or None."""
    from . import actions_combat
    from .localisation import render
    pl = ((s._section('planets') or {}).get('planet') or {}).get(str(int(planet_id))) or {}
    if not isinstance(pl, dict) or pl.get('controller') is None:
        return None
    me, ctrl, owner = str(s.player_country_id()), str(pl.get('controller')), str(pl.get('owner'))
    war = actions_fleets._at_war_with(s)
    if ctrl in (me, 'None') or ctrl in war:
        return None
    if str((pl.get('coordinate') or {}).get('origin')) not in actions_combat._vision(s):
        return None
    names = s.countries()
    cname = render((names.get(ctrl) or {}).get('name')) or ctrl
    their_war = set()  # is the holder at war with the planet's owner (co-belligerent / own war) - from the war section
    for w in (s._section('war') or {}).values():
        if not isinstance(w, dict):
            continue
        att = {str(a.get('country')) for a in _as_list_any(w.get('attackers')) if isinstance(a, dict)}
        dfn = {str(a.get('country')) for a in _as_list_any(w.get('defenders')) if isinstance(a, dict)}
        if ctrl in att:
            their_war |= dfn
        elif ctrl in dfn:
            their_war |= att
    pname = render(pl.get('name')) or str(planet_id)
    text = (f"{pname} is held by {cname} (controller), who is not at war with us"
            + (' (they occupied it in their own war with its owner)' if owner in their_war and ctrl != owner else '')
            + ': landing our armies does not take it - nobody to fight, the holder keeps it (Gozam II 2666.12). '
              'Pick another target, or force=true to land anyway')
    return {'controller_id': int(ctrl) if ctrl.isdigit() else ctrl, 'controller': cname,
            'owner_id': int(owner) if owner.isdigit() else owner, 'at_war_with_owner': owner in their_war, 'text': text}


INVASION_SHOW_DAYS = 30  # an outcome stays in ground_combat / game_alerts this long after the fight ended
INVASION_PENDING_DAYS = 60  # a recorded landing that never turned into a fight or an owner change is dropped after this


def _invasions_path():
    from pathlib import Path
    return Path(__file__).resolve().parents[2] / '.claude' / 'skills' / 'stellaris-minister' / 'invasions.json'


def _load_invasions() -> dict:
    import json
    try:
        v = json.loads(_invasions_path().read_text('utf-8'))
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_invasions(d: dict) -> None:
    import json
    p = _invasions_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(d, ensure_ascii=False, indent=1), 'utf-8')
    except OSError:
        pass


def _invasion_entry(s, pid, pl, how) -> dict:
    from .localisation import render
    return {'planet_id': int(pid), 'planet': render(pl.get('name')) or str(pid),
            'system_id': str((pl.get('coordinate') or {}).get('origin')),
            'owner_before': str(pl.get('owner')), 'controller_before': str(pl.get('controller')),
            'started': s.date, 'how': how, 'fought': False}


INVASION_LATE_DAYS = 30  # a fleet with an orbit / land order on the planet keeps the invasion pending until this long past its arrival
INVASION_ORDER_MAX_DAYS = 3 * INVASION_PENDING_DAYS  # ... and never longer than this after the landing was recorded (no arrival date)


def _planet_order_targets(order, kinds=('orbit_planet_order', 'land_armies_order')) -> set:
    """Planet ids of every orbit_planet_order / land_armies_order (or just `kinds`) in an order tree (orders nest through
    sub_order; the queued `order` block holds one key per kind, repeats as a list). Target: orbitable.planet or planet."""
    out, stack = set(), [order]
    while stack:
        o = stack.pop()
        if isinstance(o, list):
            stack.extend(o)
            continue
        if not isinstance(o, dict):
            continue
        for k, v in o.items():
            if k in kinds:
                for n in (v if isinstance(v, list) else [v]):
                    if not isinstance(n, dict):
                        continue
                    orb = n.get('orbitable')
                    p = orb.get('planet') if isinstance(orb, dict) else None
                    if p is None and not isinstance(n.get('planet'), (dict, list)):
                        p = n.get('planet')
                    if p is not None:
                        out.add(str(p))
            if isinstance(v, (dict, list)):
                stack.append(v)
    return out


def _invasion_still_under_way(s, planet_id, now) -> bool:
    """True when one of our fleets still has an orbit_planet_order or land_armies_order on the planet (current or queued) and
    is not more than INVASION_LATE_DAYS past its arrival date (movement_manager.path.date; no date = counted from today)."""
    F = s._section('fleet') or {}
    _, mc = s.country(str(s.player_country_id()))
    for x in _as_list_any(((mc or {}).get('fleets_manager') or {}).get('owned_fleets')):
        f = F.get(str(x.get('fleet')) if isinstance(x, dict) else None)
        if not isinstance(f, dict):
            continue
        if str(planet_id) not in (_planet_order_targets(f.get('current_order')) | _planet_order_targets(f.get('order'))):
            continue
        arr = ((f.get('movement_manager') or {}).get('path') or {}).get('date')
        if not arr or now - _date_days(arr) <= INVASION_LATE_DAYS:
            return True
    return False


def _our_armies_aboard(s) -> dict:
    """{system_id: number of our armies on our ships there} ('4294967295' = in transit). Save: army.ship when embarked."""
    ships, fleets, me = s._section('ships') or {}, s._section('fleet') or {}, str(s.player_country_id())
    out = {}
    for a in (s._section('army') or {}).values():
        if not isinstance(a, dict) or a.get('ship') is None or str(a.get('owner')) != me:
            continue
        fl = fleets.get(str((ships.get(str(a.get('ship'))) or {}).get('fleet'))) or {}
        sysid = str(((fl.get('movement_manager') or {}).get('coordinate') or {}).get('origin'))
        out[sysid] = out.get(sysid, 0) + 1
    return out


def update_invasions(s, tracked: dict, battles: list, vision: set) -> dict:
    """Pure: tracked invasions {planet_id: entry} updated from snapshot s and the current battles (ground_combat_status rows).
    A tracked planet with no battle any more gets result / ended: won (owner or controller is us), went_to_other (controller
    is a third country), owner_changed, ended_by_peace (its owner / controller was at war with us while tracked and no
    longer is: minister 2470.08 a status-quo peace was reported as 'FAILED: our armies are gone'), failed (we fought and the
    old controller still holds it), never_landed (recorded by land_armies, nothing happened for INVASION_PENDING_DAYS),
    unknown (out of sight). armies_aboard_in_system = our armies still on our ships in its system. Old finished entries
    are dropped."""
    me = str(s.player_country_id())
    P = (s._section('planets') or {}).get('planet') or {}
    now = _date_days(s.date)
    enemies = {str(x) for x in actions_fleets._at_war_with(s)}
    aboard = None
    out = {k: dict(v) for k, v in tracked.items() if isinstance(v, dict)}
    for b in battles:
        if b.get('planet_id') is None:
            continue
        k = str(b['planet_id'])
        e = out.get(k)
        if e is None or e.get('ended'):
            e = _invasion_entry(s, k, P.get(k) or {}, 'seen_in_ground_combat')
            e['owner_before'], e['controller_before'] = str(b.get('owner')), str(b.get('controller'))
        e['fought'] = True
        e['last_seen'] = s.date
        e.pop('ended', None)
        e.pop('result', None)
        out[k] = e
    live = {str(b.get('planet_id')) for b in battles}
    names = s.countries()
    from .localisation import render
    for k, e in list(out.items()):
        if e.get('ended') and e.get('result') == 'never_landed' and k not in live and \
                now - _date_days(e['started']) <= INVASION_ORDER_MAX_DAYS and _invasion_still_under_way(s, k, now):
            for x in ('result', 'ended', 'owner_after', 'controller_after', 'owner_after_name', 'controller_after_name'):
                e.pop(x, None)  # marked before the fleet-order check existed (TF22 Euterpe 2470.02): pending again
        if e.get('ended'):
            if now - _date_days(e['ended']) > 3 * INVASION_SHOW_DAYS:
                del out[k]
            continue
        pl = P.get(k) or {}
        owner, ctrl = str(pl.get('owner')), str(pl.get('controller') or pl.get('owner'))
        sides = {e.get('owner_before'), e.get('controller_before'), owner, ctrl} - {me, 'None', None}
        if sides & enemies:
            e['at_war'] = True  # its holder is at war with us now (a pre-FTL invasion never is)
        if k in live:
            continue
        seen = e.get('system_id') in vision
        if owner == me or (seen and ctrl == me):
            res = 'won'
        elif seen and ctrl not in (e['owner_before'], e['controller_before'], 'None'):
            res = 'went_to_other'
        elif owner != e['owner_before']:
            res = 'owner_changed'
        elif e.get('at_war') and not (sides & enemies):
            res = 'ended_by_peace'
        elif seen and e.get('fought'):
            res = 'failed'
        elif now - _date_days(e.get('last_seen') or e['started']) > INVASION_PENDING_DAYS:
            if now - _date_days(e['started']) <= INVASION_ORDER_MAX_DAYS and _invasion_still_under_way(s, k, now):
                continue  # minister 2470.02: TF22 still on its way with orbit + land_armies on Euterpe, arrives 2470.03.30
            res = 'unknown' if not seen else ('failed' if e.get('fought') else 'never_landed')
        else:
            continue
        if res in ('failed', 'ended_by_peace', 'never_landed'):
            aboard = _our_armies_aboard(s) if aboard is None else aboard
            e['armies_aboard_in_system'] = aboard.get(str(e.get('system_id')), 0)
        e.update(result=res, ended=s.date, owner_after=owner, controller_after=ctrl if seen else None,
                 owner_after_name=render((names.get(owner) or {}).get('name')) or owner,
                 controller_after_name=(render((names.get(ctrl) or {}).get('name')) or ctrl) if seen else None)
    return out


def invasion_outcome_text(e: dict) -> str:
    p, r = e['planet'], e.get('result')
    if r == 'won':
        return f"invasion of {p} WON: the planet is ours"
    if r == 'went_to_other':
        return (f"invasion of {p}: the planet went to {e.get('controller_after_name')} (controller), NOT to us - "
                'a third party had armies there (third_party_armies / land_armies warnings)')
    if r == 'owner_changed':
        return f"invasion of {p}: the planet now belongs to {e.get('owner_after_name')}"
    n = int(e.get('armies_aboard_in_system') or 0)
    aboard = f"; {n} of our armies still aboard transports in its system" if n else ''
    if r == 'ended_by_peace':
        return (f"invasion of {p} ended by peace: we are no longer at war with "
                f"{e.get('controller_after_name') or e.get('owner_after_name')}, who keeps it{aboard}")
    if r == 'failed':
        who = e.get('controller_after_name') or e.get('owner_after_name')
        if n:
            return f"invasion of {p} FAILED: no ground fight any more and {who} still holds it{aboard} - land_armies again?"
        return f"invasion of {p} FAILED: our armies are gone, {who} still holds it"
    if r == 'never_landed':
        return (f"landing on {p} never happened ({INVASION_PENDING_DAYS}+ days after land_armies) and no fleet of ours has an "
                f"orbit / land_armies order on it due within {INVASION_LATE_DAYS} days: transport lost or order dropped?")
    return f"invasion of {p}: outcome unknown (system out of sight); owner {e.get('owner_after_name')}"


def track_invasions(s, battles=None) -> list:
    """Load, update and save the tracked invasions (local file invasions.json); return the outcomes of fights that ended in
    the last INVASION_SHOW_DAYS game days, newest first, each with a 'text' line."""
    from . import actions_combat
    battles = ground_combat_status(s) if battles is None else battles
    old = _load_invasions()
    new = update_invasions(s, old, battles, actions_combat._vision(s))
    if new != old:
        _save_invasions(new)
    now = _date_days(s.date)
    done = [dict(e, text=invasion_outcome_text(e)) for e in new.values()
            if e.get('ended') and now - _date_days(e['ended']) <= INVASION_SHOW_DAYS]
    return sorted(done, key=lambda e: -_date_days(e['ended']))


def record_landing(s, planet_id) -> None:
    """land_armies: remember the target so the outcome is reported even when the fight starts and ends between snapshots."""
    pl = ((s._section('planets') or {}).get('planet') or {}).get(str(int(planet_id))) or {}
    if str(pl.get('owner')) == str(s.player_country_id()):
        return  # armies sent home to our own planet: not an invasion
    d = _load_invasions()
    e = d.get(str(int(planet_id)))
    if e is None or e.get('ended'):
        d[str(int(planet_id))] = _invasion_entry(s, planet_id, pl, 'land_armies')
        _save_invasions(d)


@action('ground_combat', '地面战况（只读游戏；入侵记录只记在本地文件 invasions.json）：我方陆军正站在别人星球上（=入侵进行中）的地方，双方陆军数量和总血量；'
        'third_party = 别的国家（不是我方也不是星球主人）在星球上 / 星系里 / 正飞过来的陆军（Micaw 2348.05 就是这样丢的）；'
        'finished = 最近 30 天结束的入侵和结果：won / went_to_other（星球落到第三方手里）/ failed / owner_changed / never_landed。'
        '轨道轰炸 / 再派陆军 / 撤退前先看',
        params={'max_age_s': '快照最大陈旧秒数，默认 30'})
def _ground_combat(ctx, max_age_s: float = 30) -> dict:
    s = ctx.snapshot(max_age_s)
    battles = ground_combat_status(s)
    for b in battles:
        if b.get('planet_id') is not None:
            tp = third_party_armies(s, b['planet_id'])
            if tp:
                b['third_party'] = tp
                b['warning'] = third_party_warning(s, b['planet_id'], tp)
    return {'snapshot_date': s.date, 'battles': battles, 'finished': track_invasions(s, battles)}


# ---------------- Live war numbers (2026-12-02, minister: wanted the pipe op as an action) ----------------
@action('wars_live', '我方参与的战争实时数字（只读，读游戏内存，约 2 毫秒，不导出）：每场战争的攻 / 守方厌战度（%）、战斗次数、我方是哪一方。'
        '盯厌战度、判断有没有新战斗用它；战争目标 / 占领 / 最近战斗详情用 list_wars',
        params={})
def _wars_live(ctx) -> dict:
    r = ctx.pipe().request('wars_live')
    sides = {}
    try:  # our side per war from the cached snapshot (no dump); live numbers come from memory
        s = ctx.snapshot(None)
        me = str(s.player_country_id())
        for wid, w in (s._section('war') or {}).items():
            if isinstance(w, dict):
                att = {str(x.get('country')) for x in _as_list_any(w.get('attackers')) if isinstance(x, dict)}
                sides[str(wid)] = 'attacker' if me in att else 'defender'
    except Exception:  # noqa: BLE001
        pass
    out = []
    for w in r.get('wars') or []:
        side = sides.get(str(w['id']))
        a, d = round(w['attacker_exhaustion'] * 100, 2), round(w['defender_exhaustion'] * 100, 2)
        out.append({'war_id': w['id'], 'our_side': side, 'attacker_exhaustion_pct': a, 'defender_exhaustion_pct': d,
                    'our_exhaustion_pct': (a if side == 'attacker' else d) if side else None,
                    'their_exhaustion_pct': (d if side == 'attacker' else a) if side else None, 'battles': w['battles']})
    return {'ok': True, 'wars': out}


# ---------------- War status for loops (minister gap 2442.12: tick / wait_month were blind to war and occupation) ----------------
def war_status_of(s) -> dict:
    """Wars we are in, with allies / enemies and exhaustion, plus what others hold of ours: occupied systems (star
    controller != us), occupied colonies, foreign armies landed on our planets. Only our own territory is read, which
    is always visible, so no fog pass is needed. Plain function: tick / wait_month / war_loop call it on a snapshot."""
    from collections import defaultdict

    from .localisation import render
    me = str(s.player_country_id())
    countries = s.countries()

    def cname(cid):
        c = countries.get(str(cid))
        return (render(c.get('name')) if isinstance(c, dict) else None) or str(cid)

    def pct(v):
        try:
            return round(float(v) * 100, 1)
        except (TypeError, ValueError):
            return None

    wars, ally_ids, enemy_ids = [], set(), set()
    for wid, w in (s._section('war') or {}).items():
        if not isinstance(w, dict):
            continue
        att = [x for x in _as_list_any(w.get('attackers')) if isinstance(x, dict)]
        dfn = [x for x in _as_list_any(w.get('defenders')) if isinstance(x, dict)]
        side = 'attacker' if any(str(x.get('country')) == me for x in att) else (
            'defender' if any(str(x.get('country')) == me for x in dfn) else None)
        if not side:
            continue
        ours, theirs = (att, dfn) if side == 'attacker' else (dfn, att)
        a_ex, d_ex = pct(w.get('attacker_war_exhaustion')), pct(w.get('defender_war_exhaustion'))
        allies = [{'country_id': str(x.get('country')), 'name': cname(x.get('country')), 'role': x.get('call_type')}
                  for x in ours if str(x.get('country')) != me]
        enemies = [{'country_id': str(x.get('country')), 'name': cname(x.get('country')), 'role': x.get('call_type')}
                   for x in theirs]
        ally_ids.update(a['country_id'] for a in allies)
        enemy_ids.update(e['country_id'] for e in enemies)
        wars.append({'war_id': str(wid), 'name': render(w.get('name')), 'our_side': side,
                     'our_role': next((x.get('call_type') for x in ours if str(x.get('country')) == me), None),
                     'our_exhaustion_pct': a_ex if side == 'attacker' else d_ex,
                     'their_exhaustion_pct': d_ex if side == 'attacker' else a_ex,
                     'allies': allies, 'enemies': enemies})
    G = s._section('galactic_object') or {}
    P = (s._section('planets') or {}).get('planet') or {}
    occupied = []
    for sysid, o in _system_owners(s).items():
        if str(o) != me:
            continue
        pl = _as_list_any((G.get(str(sysid)) or {}).get('planet'))
        c = (P.get(str(pl[0])) or {}).get('controller') if pl else None
        if c is not None and str(c) != me:
            occupied.append({'system_id': int(sysid), 'system': s._system_name(sysid), 'controller': str(c),
                             'controller_name': cname(c), 'at_war_with_us': str(c) in enemy_ids})
    cols, col2planet = [], {}
    for pid, p in P.items():
        if not isinstance(p, dict) or p.get('colony') is None or str(p.get('owner')) != me:
            continue
        col2planet[str(p.get('colony'))] = (pid, p)
        c = p.get('controller')
        if c is not None and str(c) != me:
            cols.append({'planet_id': int(pid), 'planet': _planet_label(p), 'controller': str(c), 'controller_name': cname(c)})
    landed = defaultdict(lambda: {'armies': 0, 'health': 0.0})
    for a in (s._section('army') or {}).values():
        if not isinstance(a, dict) or a.get('colony') is None or str(a.get('owner')) == me:
            continue
        hit = col2planet.get(str(a.get('colony')))
        if hit:
            o = landed[(hit[0], str(a.get('owner')))]
            o['armies'] += 1
            o['health'] += _f_float(a.get('health'))
    armies = [{'planet_id': int(pid), 'planet': _planet_label(P.get(pid) or {}), 'owner': owner, 'owner_name': cname(owner),
               'armies': o['armies'], 'health': round(o['health'])}
              for (pid, owner), o in sorted(landed.items())]
    return {'snapshot_date': s.date, 'at_war': bool(wars), 'wars': wars,
            'ally_ids': sorted(ally_ids), 'enemy_ids': sorted(enemy_ids),
            'occupied_systems': sorted(occupied, key=lambda r: r['system_id']),
            'occupied_colonies': sorted(cols, key=lambda r: r['planet_id']),
            'enemy_armies_landed': armies}


@action('war_status', 'War / occupation status (read-only, one save read, no fog pass): every war we are in with our side, '
        'allies, enemies and both exhaustion figures; our systems held by others (star controller); our colonies held by '
        'others; foreign armies landed on our planets. tick.py, wait_month.py, warsum.py and war_loop.py print it. '
        'War goals / battles / claims: list_wars',
        params={'max_age_s': 'max snapshot age in seconds, default 60'})
def _war_status(ctx, max_age_s: float = 60) -> dict:
    return war_status_of(ctx.snapshot(max_age_s))


# ---------------- Campaign calculator (emperor 2418: "远洋作战这些东西必须要算清楚" - long-range campaigns calculated before launch) ----
def _date_days(d) -> int:
    try:
        y, m, dd = (int(x) for x in str(d).split('.'))
        return y * 360 + (m - 1) * 30 + (dd - 1)
    except (TypeError, ValueError):
        return 0


def _fleet_route(s, fid) -> dict:
    """The game's own path for a fleet: current system, target, ETA (movement_manager.path.date), systems on the path."""
    f = (s._section('fleet') or {}).get(str(fid)) or {}
    mm = f.get('movement_manager') or {}
    nodes = [n for n in _as_list_any((mm.get('path') or {}).get('node')) if isinstance(n, dict)]
    systems = []
    for n in nodes:
        o = str((n.get('coordinate') or {}).get('origin'))
        if o not in systems and o != '4294967295':
            systems.append(o)
    return {'at': str((mm.get('coordinate') or {}).get('origin')), 'target': str((mm.get('target_coordinate') or {}).get('origin')),
            'eta': (mm.get('path') or {}).get('date'), 'path_systems': systems}


ETA_SOURCE = ("the game's own arrival date for this journey (movement_manager.path.date, the date the fleet panel shows); "
              "it moves if the fleet is held up in combat, re-routes or is re-ordered")


def _arrival_row(s, fid, tgt) -> dict:
    """campaign_plan's arrival line for one of our fleets. eta = the game's path.date, only while the fleet moves: an idle fleet
    keeps the date and target of its last journey (minister 2392.07 / 2400.01)."""
    from .gamestate import fleet_arrival, move_stall
    from .localisation import render
    r = _fleet_route(s, fid)
    f = (s._section('fleet') or {}).get(str(fid)) or {}
    row = {'fleet_id': int(fid), 'name': render(f.get('name')) or str(fid),
           'at': s._system_name(r['at']) if r['at'] != '4294967295' else 'in transit'}
    eta = fleet_arrival(s.date, f.get('movement_manager'))
    stall = move_stall(s, fid)
    if r['at'] == tgt:
        row.update(status='already there', eta=s.date)
    elif stall:
        # minister 2408.04: 727 / 1514 'heading' to Nomotar sat at Feggor 5 months with an eta 4 years out
        row.update(status='MOVE STALLED', stalled=stall['why'] + ' - re-issue move_fleet', game_eta=eta)
    elif r['target'] == tgt and eta:
        row.update(status='heading there', eta=eta, eta_source=ETA_SOURCE,
                   path_systems_known=len(r['path_systems']))  # the game may compute the path in chunks
    else:
        row.update(status='NOT ordered to the target',
                   current_target=s._system_name(r['target']) if eta and r['target'] != '4294967295' else None)
    row['_path'] = r['path_systems']
    return row


@action('campaign_plan', '远征计算（只读，守战争迷雾）：对一个目标星系，一次算清：(1) 每支舰队 / 运兵舰按游戏自己的路径和到达日期（movement_manager.path.date）'
        '什么时候到，最晚到达 = 能开打的日子；没往目标走的标出来；(2) 每艘运兵舰上的陆军血量 vs 目标每个殖民地的守军血量，比值，'
        '要到 1.5 倍 / 2 倍还差几支突击陆军（每支血量取我方现有突击陆军、花费 / 工期取游戏定义）；(3) 主力舰队打目标星堡的 combat_assessment'
        '（含护盾回复，shields_gone_day）；(4) 各舰队路上我方视野内的敌方军舰，以及护航舰队战力够不够；(5) 按目前的厌战度增速，估算最晚到达时的厌战度。'
        '看不见的目标给 unknown',
        params={'target_system_id': '目标星系 ID', 'fleet_ids': '军舰舰队 ID 列表（第一个当主力）', 'transport_fleet_ids': '运兵舰队 ID 列表',
                'max_age_s': '快照最大陈旧秒数，默认 60'})
def _campaign_plan(ctx, target_system_id, fleet_ids=None, transport_fleet_ids=None, max_age_s: float = 60) -> dict:
    import math
    from . import actions_combat
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    tgt = str(int(target_system_id))
    ids = lambda v: [str(int(x)) for x in (v.split(',') if isinstance(v, str) else (v or []))]  # noqa: E731
    fleets, transports = ids(fleet_ids), ids(transport_fleet_ids)
    me = str(s.player_country_id())
    F = s._section('fleet') or {}
    vis = actions_combat._vision(s)
    out = {'snapshot_date': s.date, 'target': s._system_name(tgt), 'target_visible': tgt in vis}
    holder = _system_controllers(s).get(tgt)
    if holder is not None and str(holder) == me:
        out['target_warning'] = 'we hold this system already'
    elif holder is not None and tgt in vis and str(holder) not in {str(x) for x in actions_fleets._at_war_with(s)}:
        # minister 2408.04: Nomotar was held by our co-belligerent, not by the enemy
        out['target_warning'] = (f"this system is held by {render((s.countries().get(str(holder)) or {}).get('name')) or holder}, "
                                 'not by a country we are at war with: enemy_targets lists the enemy-held systems')

    # (1) arrival dates from the game's own paths
    arrivals = []
    for fid in fleets + transports:
        if actions_combat._fleet_owner(s, fid) != me:
            arrivals.append({'fleet_id': int(fid), 'error': 'not our fleet'})
            continue
        row = _arrival_row(s, fid, tgt)
        row['role'] = 'warfleet' if fid in fleets else 'transport'
        arrivals.append(row)
    etas = [a['eta'] for a in arrivals if a.get('eta')]
    latest = max(etas, key=_date_days) if etas else None
    out['arrivals'] = [{k: v for k, v in a.items() if not k.startswith('_')} for a in arrivals]
    out['assault_can_start'] = latest
    out['not_heading_there'] = [a['fleet_id'] for a in arrivals if a.get('status') == 'NOT ordered to the target']
    stalled = [a['fleet_id'] for a in arrivals if a.get('status') == 'MOVE STALLED']
    if stalled:
        out['move_stalled'] = stalled
        out['assault_can_start_note'] = 'stalled fleets are not counted: re-issue their moves, then run campaign_plan again'

    # (2) armies aboard vs defenders
    A = s._section('army') or {}
    ship_of = {}
    for fid in transports:
        for sh in _as_list_any((F.get(fid) or {}).get('ships')):
            ship_of[str(sh)] = fid
    aboard = {}
    for a in A.values():
        if isinstance(a, dict) and str(a.get('owner')) == me and str(a.get('ship')) in ship_of:
            d = aboard.setdefault(ship_of[str(a['ship'])], {'armies': 0, 'hp': 0.0})
            d['armies'] += 1
            d['hp'] += _f_float(a.get('health'))
    ours_hp = sum(d['hp'] for d in aboard.values())
    assault = [a for a in A.values() if isinstance(a, dict) and str(a.get('owner')) == me and a.get('type') == 'assault_army']
    per_army = (sum(_f_float(a.get('max_health')) for a in assault) / len(assault)) if assault else None
    out['our_armies'] = {'per_transport': {k: {'armies': v['armies'], 'hp': round(v['hp'])} for k, v in aboard.items()},
                         'total_armies': sum(v['armies'] for v in aboard.values()), 'total_hp': round(ours_hp),
                         'assault_army': {'hp_each': round(per_army) if per_army else None, 'cost': {'minerals': 100}, 'build_days': 90}}
    if tgt in vis:
        d = actions_combat.system_defenses(s, tgt)
        cols = []
        for c in d.get('colonies') or []:
            if str(c.get('owner')) == me or str(c.get('controller')) == me:
                continue
            row = {'planet_id': c['planet_id'], 'planet': c['planet'], 'defender_armies': c['armies'], 'defender_hp': c['army_health'],
                   'fortification_buildings': c['fortification_buildings']}
            if c['army_health']:
                row['ratio_ours_to_theirs'] = round(ours_hp / c['army_health'], 2)
                for k in (1.5, 2.0):
                    need = max(0.0, k * c['army_health'] - ours_hp)
                    row[f'armies_missing_for_{k}x'] = math.ceil(need / per_army) if per_army else None
            cols.append(row)
        out['target_colonies'] = cols
        out['defense_note'] = 'fortification buildings add a defense bonus that is not quantified here - aim above 1.5x'
    else:
        out['target_colonies'] = 'unknown (target system outside our vision)'

    # (3) main fleet vs the target's starbase (with regen)
    if fleets:
        try:
            ca = actions_combat._combat_assessment(ctx, fleets[0], system_id=int(tgt), max_age_s=max_age_s)
            m = ca.get('matchup') or {}
            out['siege'] = {'verdict': m.get('verdict'), 'simulation': m.get('simulation'), 'unknown': ca.get('unknown'),
                            'starbase': (ca.get('system_defenses') or {}).get('starbase')}
        except ValueError as e:
            out['siege'] = f'unknown ({e})'

    # (4) enemy warfleets along each fleet's path (our vision only) vs the escort
    escort_power = sum(_f_float((F.get(f) or {}).get('military_power')) for f in fleets)
    route = []
    for a in arrivals:
        hz = _enemy_warfleets(s, set(a.get('_path') or []))
        if hz:
            route.append({'fleet_id': a['fleet_id'], 'enemies_on_path': hz,
                          'enemy_power': round(sum(h.get('power') or 0 for h in hz)), 'our_warfleets_power': round(escort_power)})
    out['route_threats'] = route or 'none visible on the paths'

    # (5) war exhaustion at the latest arrival, extrapolated from the average rate so far
    try:
        wl = _wars_live(ctx).get('wars') or []
        ex = []
        for w in wl:
            war = (s._section('war') or {}).get(str(w['war_id'])) or {}
            start = war.get('start_date') if isinstance(war, dict) else None
            months = max(1.0, (_date_days(s.date) - _date_days(start)) / 30) if start else None
            ours = w.get('our_exhaustion_pct')
            rate = ours / months if months and ours is not None else None
            ahead = (_date_days(latest) - _date_days(s.date)) / 30 if latest else None
            ex.append({'war_id': w['war_id'], 'our_exhaustion_now_pct': ours, 'their_exhaustion_now_pct': w.get('their_exhaustion_pct'),
                       'avg_rate_pct_per_month': round(rate, 2) if rate is not None else None,
                       'estimated_at_assault_pct': round(ours + rate * ahead, 1) if rate is not None and ahead is not None else None})
        out['war_exhaustion'] = ex
    except Exception as e:  # noqa: BLE001
        out['war_exhaustion'] = f'unknown ({e})'
    return out


@action('list_occupied_colonies', '我方被占领的殖民地（只读，收复用）：每颗的占领方、驻守的敌方陆军数量 / 总血量、本星系和相邻星系的敌方军舰、'
        '我方恒星基地还在不在、占领方对这个星系有没有宣称（有宣称的话，维持现状和平多半会割让），以及用我方一支运兵舰队对它 dry-run 登陆的结果',
        params={'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_occupied_colonies(ctx, max_age_s: float = 60) -> dict:
    """Minister 2345: Cardorth occupied 7 of our 17 colonies; list_invasion_targets only lists enemy-owned colonies. Our own
    colonies are always visible, so garrison numbers are not fog-limited here; enemy fleets use the usual vision."""
    from . import actions_alerts, actions_economy  # actions_alerts imports this module: import here, not at the top
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    G = s._section('galactic_object') or {}
    A = s._section('army') or {}
    names = {str(k): v.get('name') for k, v in s.countries().items() if isinstance(v, dict)}
    owners = _system_owners(s)
    transport = next((f['fleet_id'] for f in s.fleets_of(me) if f.get('class') == 'shipclass_transport'), None)
    pipe = ctx.pipe()
    rows = []
    for pid, p, cid, col in actions_economy._plan_colonies(s):
        ctrl = str(p.get('controller'))
        if p.get('controller') is None or ctrl == me:
            continue
        sid = str((p.get('coordinate') or {}).get('origin'))
        g = G.get(sid) or {}
        near = {str(h.get('to')) for h in _as_list_any(g.get('hyperlane')) if isinstance(h, dict)}
        garrison = [a for a in A.values() if isinstance(a, dict) and str(a.get('colony')) == str(cid) and str(a.get('owner')) != me]
        claims = [str(x.get('owner')) for x in _as_list_any(g.get('claims')) if isinstance(x, dict)]
        row = {'planet_id': int(pid), 'name': render(p.get('name')), 'pops': round(_f_float(col.get('num_pops'))),
               'occupier': render(names.get(ctrl)) or ctrl, 'occupier_id': ctrl, 'system_id': int(sid), 'system': s._system_name(sid),
               'our_starbase': owners.get(sid) == me,
               # an occupied starbase of ours counts as hostile: "Hostile Starbase in X prevents planetary invasion" until a
               # warfleet takes the system back (2345.05: all 7 landings refused this way)
               # controller of the star; the starbase can still be hostile (Alpha Centauri 2345: star ours, landing refused by
               # a hostile starbase) - can_land_now / game_says is what counts
               'star_controller': (render(names.get(str(actions_alerts._system_controller(s, sid)))) or
                                     actions_alerts._system_controller(s, sid)),
               'occupier_armies': len(garrison), 'occupier_army_health': round(sum(_f_float(a.get('health')) for a in garrison)),
               'occupier_claims_system': ctrl in claims,
               'enemy_warfleets_here': _enemy_warfleets(s, {sid}), 'enemy_warfleets_next_door': _enemy_warfleets(s, near)}
        if transport is not None:
            r = pipe.request('fleet_land', fleet_id=int(transport), target_id=int(cid), dry_run=True)
            row['can_land_now'] = bool(r.get('game_ok'))
            row['game_says'] = (r.get('output') or '').replace('game rejected landing: ', '')
        rows.append(row)
    rows.sort(key=lambda r: (bool(r['enemy_warfleets_here']), -r['pops']))
    return {'snapshot_date': s.date, 'occupied': rows, 'transport_used_for_dry_run': transport,
            'order': 'retake the system first (a warfleet beats the occupied starbase), then land armies',
            'note': 'land_armies {fleet_id, planet_id} to retake (our armies vs occupier_army_health). occupier_claims_system: '
                    'a status-quo peace likely cedes those systems (reading of the claim rules, not verified in game).'}


ENEMY_TARGETS_DEFAULT_LIMIT = 10


# ---------------- Enemy targets (minister 2400.01: country / galactic_object queries are fog-denied, so no list of what we know) --
@action('enemy_targets', '只读：交战敌国我方已知的星系（敌方持有或名义上属于敌方；在视野内，或我方探索过）- 恒星基地等级（只在视野内）、'
        '殖民地、occupied_by_us / ours_occupied 标记，以及我方每支军用舰队 / 运输舰队到那里的跳数、航道长度和天数估计'
        '（同 list_shipyards 的 days_est）。按最近跳数排序。compact (default): each row names only the nearest fleet; '
        'fleet_id: only that fleet\'s routes, its nearest targets first. Top 10 unless limit (0 = all)',
        params={'war_id': '只看这场战争的敌国（可选）', 'country_id': '只看这个敌国（可选）',
                'fleet_id': 'rank targets by this fleet of ours (route + days for it only), default top 10',
                'compact': 'true (default): per target only the nearest fleet (fleet_id, jumps, days_est); false: every '
                           'military / transport fleet\'s route',
                'limit': 'at most this many targets (default 10; 0 = all); targets_omitted says how many were cut'})
def _enemy_targets(ctx, war_id=None, country_id=None, fleet_id=None, compact: bool = True, limit=None) -> dict:
    from . import actions_combat, actions_design
    from .localisation import render
    s = ctx.snapshot(60)
    me = str(s.player_country_id())
    enemies = {}  # country id -> war ids
    for wid, w in (s._section('war') or {}).items():
        if not isinstance(w, dict) or (war_id is not None and str(wid) != str(int(war_id))):
            continue
        att = {str(x.get('country')) for x in _as_list_any(w.get('attackers')) if isinstance(x, dict)}
        dfn = {str(x.get('country')) for x in _as_list_any(w.get('defenders')) if isinstance(x, dict)}
        if me not in att | dfn:
            continue
        for cid in (dfn if me in att else att):
            enemies.setdefault(cid, []).append(int(wid))
    if country_id is not None:
        enemies = {k: v for k, v in enemies.items() if k == str(int(country_id))}
    out = {'snapshot_date': s.date,
           'enemies': [{'country_id': int(c), 'name': render((s.countries().get(c) or {}).get('name')) or c, 'war_ids': w}
                       for c, w in sorted(enemies.items(), key=lambda kv: int(kv[0]))],
           'targets': []}
    if not enemies:
        out['note'] = ('no war of ours matches' if war_id is not None or country_id is not None else 'we are at no war') + \
            ' in the snapshot (refresh it if a war just started); list_wars lists them'
        return out
    ctrl, own = _system_controllers(s), _system_owners(s)
    vis = actions_combat._vision(s)
    G = s._section('galactic_object') or {}
    P = (s._section('planets') or {}).get('planet') or {}
    sm = (s._section('starbase_mgr') or {}).get('starbases') or {}
    F = s._section('fleet') or {}
    _, c = s.country(me)
    ours = [str(x.get('fleet')) for x in _as_list_any((c.get('fleets_manager') or {}).get('owned_fleets')) if isinstance(x, dict)]
    ours = [f for f in ours if (F.get(f) or {}).get('ship_class') in ('shipclass_military', 'shipclass_transport')]
    if fleet_id is not None:
        if str(int(fleet_id)) not in ours:
            raise ValueError(f'fleet {fleet_id} is not a military / transport fleet of ours (list_fleets)')
        ours = [str(int(fleet_id))]
    # minister 2468.05: 1st Fleet's moves to Uprfarvis were dropped again and again while it stayed its first target
    dropped = {}
    if fleet_id is not None:
        from . import actions_fleets
        try:
            dropped = actions_fleets.dropped_moves(fleet_id, s.date)
        except Exception:  # noqa: BLE001 - a local memory file, never fail the read on it
            dropped = {}
    # minister 2461: enemy_targets {country_id} alone returned every known system (40+ rows): the top
    # ENEMY_TARGETS_DEFAULT_LIMIT unless a limit is given (limit=0: all)
    limit = ENEMY_TARGETS_DEFAULT_LIMIT if limit is None else int(limit)
    at = {f: actions_combat._combat_fleet_system(s, f) for f in ours}
    tc = actions_design.travel_calibration(s)
    known = s.known_system_ids()
    allies = set()
    for wid in {w for ws in enemies.values() for w in ws}:
        w = (s._section('war') or {}).get(str(wid)) or {}
        for side in ('attackers', 'defenders'):
            cs = {str(x.get('country')) for x in _as_list_any(w.get(side)) if isinstance(x, dict)}
            if me in cs:
                allies |= cs - {me}
    tiers = {cid: actions_diplomacy.military_intel_tier(s, cid) for cid in enemies}
    out['military_intel_tier'] = {int(k): v for k, v in tiers.items()}
    if allies:
        out['co_belligerents'] = [{'country_id': int(a), 'name': render((s.countries().get(a) or {}).get('name')) or a}
                                  for a in sorted(allies, key=int)]
    for sid, g in G.items():
        if not isinstance(g, dict):
            continue
        holder, owner = ctrl.get(str(sid)), own.get(str(sid))
        if holder not in enemies and owner not in enemies:
            continue
        in_sight = str(sid) in vis
        sb = next((str(x) for x in _as_list_any(g.get('starbases')) if str(x) in sm), None)
        lvl = sm[sb].get('level') if sb else None
        # Minister 2409.11: war 134217728 gave targets [] while intel_report (military tier >= 1) named the enemy's
        # starbases above outpost (Aphris starfortress, Nomotar, Aslund) - those systems are known to us through intel
        by_intel = bool(sb and tiers.get(owner, 0) >= 1 and lvl and lvl != 'starbase_level_outpost')
        # Minister 2408.04: Aphris / Hauer were left out - visited by our ships (visited_objects) but not in 'discovery'
        if not in_sight and str(sid) not in known and not by_intel:
            continue  # never explored, out of sight, not named by our intel: not known to us
        row = {'system_id': int(sid), 'system': s._system_name(sid), 'in_sight': in_sight,
               'holder_id': int(holder) if holder is not None else None, 'owner_id': int(owner) if owner is not None else None}
        if not in_sight and str(sid) not in known:
            row['known_from'] = 'military intel only (never explored)'
        if holder == me:
            row['occupied_by_us'] = True
        if owner == me and holder in enemies:
            row['ours_occupied'] = True
        if in_sight:
            row['starbase'] = {'starbase_id': int(sb), 'level': lvl} if sb else None
        elif by_intel:
            # military intel tier >= 1 shows the enemy's starbases above outpost (intel_report, the diplomacy intel page)
            row['starbase'] = {'starbase_id': int(sb), 'level': lvl, 'source': 'military intel (not in sight: defenders unknown)'}
        else:
            row['starbase'] = None
            row['starbase_note'] = ('not in sight: level unknown (system_defenses once a fleet of ours sees it)'
                                    if tiers.get(owner, 0) < 1 or not sb else
                                    'not in sight: an outpost or no starbase per our military intel')
        row['colonies'] = [{'planet_id': int(pid), 'planet': render((P.get(str(pid)) or {}).get('name')),
                            'owner_id': int((P.get(str(pid)) or {}).get('owner'))}
                           for pid in _as_list_any(g.get('planet'))
                           if (P.get(str(pid)) or {}).get('colony') is not None
                           and str((P.get(str(pid)) or {}).get('owner')) in enemies]
        routes = {}
        for f in ours:
            src = at.get(f)
            if src in (None, '4294967295'):
                routes[f] = {'error': 'fleet not in a system (moving between systems or missing)'}
                continue
            path, blocked, _ = _route(s, src, sid)
            routes[f] = actions_design.route_estimate(s, f, path, tc) if path is not None else {'error': 'no route', 'blocked_by': blocked}
        j = [r['jumps'] for r in routes.values() if 'jumps' in r]
        row['min_jumps'] = min(j) if j else None
        if fleet_id is not None:
            row['route'] = routes[ours[0]]
            d = dropped.get(str(sid))
            if d:
                row['move_dropped_recently'] = {'last': d.get('date'), 'count': d.get('count'), 'since': d.get('first')}
        elif compact:
            # Minister 2459: the per-fleet routes made the answer too long to read; the nearest fleet is what a plan needs
            best = min(((f, r) for f, r in routes.items() if 'jumps' in r),
                       key=lambda fr: (fr[1]['jumps'], fr[1].get('days_est') or 10 ** 6, int(fr[0])), default=None)
            row['nearest_fleet'] = ({'fleet_id': int(best[0]), 'fleet': render((F.get(best[0]) or {}).get('name')),
                                     'jumps': best[1]['jumps'], 'days_est': best[1].get('days_est')} if best else None)
        else:
            row['routes'] = routes
        out['targets'].append(row)
    # Smoke 2465.07: systems we already hold (0 jumps, a fleet sitting there) filled the top of the list; still targets
    # (the enemy owns them) but not the next move, so they rank after every system still held by the enemy
    out['targets'].sort(key=lambda t: (bool(t.get('occupied_by_us')), bool(t.get('move_dropped_recently')),
                                       t['min_jumps'] if t['min_jumps'] is not None else 10 ** 6, t['system_id']))
    held = sum(1 for t in out['targets'] if t.get('occupied_by_us'))
    if held:
        out['occupied_by_us_count'] = held
    nd = sum(1 for t in out['targets'] if t.get('move_dropped_recently'))
    if nd:
        out['move_dropped_note'] = (f'{nd} target(s) rank after the others: the game dropped this fleet\'s move there within '
                                    f'the last {actions_fleets.MOVE_DROPPED_MEMORY_DAYS} days (move_dropped_recently); try '
                                    'a planet_id there or a neighbouring system')
    if limit > 0 and len(out['targets']) > limit:
        out['targets_omitted'] = len(out['targets']) - limit
        out['targets'] = out['targets'][:limit]
    if actions_design.stalled_note(tc):
        out['stalled_moves'] = actions_design.stalled_note(tc)
    out['note'] = ('fewest-jumps routes (the game routes by travel time); days_est as in list_shipyards (an estimate); '
                   'move_fleet / campaign_plan give the game ETA. Starbase level and defenders only for systems in sight: '
                   'system_defenses {system_id}' + ('' if fleet_id is not None or not compact else
                                                    '. compact: nearest fleet only; fleet_id ranks targets for one fleet, '
                                                    'compact=false lists every fleet\'s route'))
    return out


@action('find_system', '只读：按名字找星系（不区分大小写，子串匹配，完全匹配排前面），也接受星系 ID。'
        '我方已知的星系（我方星系、探索过、我方舰船到过或在视野内）给持有者 / 名义所有者和视野；'
        '未知星系只给 ID 和名字（银河地图上本来就显示）',
        params={'name': '星系名或其中一段（或星系 ID）', 'limit': '最多返回几个（默认 10）'})
def _find_system(ctx, name, limit=10) -> dict:
    from . import actions_combat
    from .localisation import render
    s = ctx.snapshot(60)
    q = str(name).strip()
    if not q:
        raise ValueError('name is empty')
    G = s._section('galactic_object') or {}
    hits = []
    for sid, g in (G.items() if isinstance(G, dict) else ()):
        if not isinstance(g, dict):
            continue
        nm = render(g.get('name')) or ''
        if q.isdigit() and str(sid) == q:
            rank = 0
        elif nm.lower() == q.lower():
            rank = 1
        elif q.lower() in nm.lower():
            rank = 2
        else:
            continue
        hits.append((rank, nm, str(sid)))
    hits.sort(key=lambda h: (h[0], h[1], int(h[2])))
    known, vis = s.known_system_ids(), actions_combat._vision(s)
    ctrl, own = _system_controllers(s), _system_owners(s)
    cn = lambda c: render((s.countries().get(c) or {}).get('name')) or c if c is not None else None  # noqa: E731
    rows = []
    for _, nm, sid in hits[:max(1, int(limit))]:
        in_sight = sid in vis
        row = {'system_id': int(sid), 'system': nm, 'known': in_sight or sid in known, 'in_sight': in_sight}
        if row['known']:
            h, o = ctrl.get(sid), own.get(sid)
            row['holder'] = {'country_id': int(h), 'name': cn(h)} if h is not None else None
            if o != h:
                row['owner'] = {'country_id': int(o), 'name': cn(o)} if o is not None else None
        rows.append(row)
    out = {'snapshot_date': s.date, 'query': q, 'matches': rows, 'total_matches': len(hits)}
    if not hits:
        out['note'] = 'no system name contains this text'
    return out


# ---------------- War guard (emperor 2448: strong fleets idled while CoM held Eltheen, Li'e and Iswyria) ----------------
GUARD_STRONG = 2000  # military power from which a fleet of ours is expected to act while at war
GUARD_STAGING_JUMPS = 2  # a group gathering this close to a raided / held system answers it (war_map COMBINE rally)


def _jumps_from(G: dict, start, ok=None) -> dict:
    """{system: hyperlane jumps} from start over the lanes in the save (gateways not considered). ok (from _passable): systems
    it refuses are not entered, so closed borders count (minister 2451: a 'nearest' fleet behind a closed border)."""
    from collections import deque
    start = str(start)
    dist, q = {start: 0}, deque([start])
    while q:
        a = q.popleft()
        for h in _as_list_any((G.get(a) or {}).get('hyperlane')):
            b = str(h.get('to')) if isinstance(h, dict) and h.get('to') is not None else None
            if b is not None and b not in dist and (ok is None or ok(b)):
                dist[b] = dist[a] + 1
                q.append(b)
    return dist


def _fleet_at(f):
    """System a fleet is in; between two systems: the next node of its path (what it is on the lane towards)."""
    mm = f.get('movement_manager') or {}
    at = str((mm.get('coordinate') or {}).get('origin'))
    if at in ('4294967295', 'None'):
        nodes = [str((n.get('coordinate') or {}).get('origin')) for n in _as_list_any((mm.get('path') or {}).get('node'))
                 if isinstance(n, dict)]
        at = next((n for n in nodes if n not in ('4294967295', 'None')), None)
    return at


def _fleet_watch(s, G, F, c) -> dict:
    """{system id: {our fleet ids}} for each of our warfleets / transports (not starbases, not MIA): the system the fleet
    is in and its hyperlane neighbours. A hostile fleet there is a threat even far from our territory (minister 2459)."""
    from .gamestate import missing_in_action
    out = {}
    for ref in _as_list_any(((c or {}).get('fleets_manager') or {}).get('owned_fleets')):
        fid = str(ref.get('fleet')) if isinstance(ref, dict) else None
        f = F.get(fid) if fid else None
        if (not isinstance(f, dict) or f.get('ship_class') not in ('shipclass_military', 'shipclass_transport')
                or missing_in_action(f)):
            continue
        at = _fleet_at(f)
        if not at or at in ('4294967295', 'None'):
            continue
        for sid in {at} | {str(h.get('to')) for h in _as_list_any((G.get(at) or {}).get('hyperlane'))
                           if isinstance(h, dict) and h.get('to') is not None}:
            out.setdefault(sid, set()).add(fid)
    return out


def _planets_held_systems(s) -> set:
    """Systems with a planet we control (our colonies, and colonies we occupied)."""
    me = str(s.player_country_id())
    return {str((p.get('coordinate') or {}).get('origin')) for p in ((s._section('planets') or {}).get('planet') or {}).values()
            if isinstance(p, dict) and str(p.get('controller') or p.get('owner')) == me
            and (p.get('coordinate') or {}).get('origin') is not None}


def _fleet_in_transit(f) -> bool:
    return str(((f.get('movement_manager') or {}).get('coordinate') or {}).get('origin')) in ('4294967295', 'None')


def _fleet_dest(f):
    mm = f.get('movement_manager') or {}
    if not mm.get('state') or mm.get('state') == 'move_idle':
        return None
    d = str((mm.get('target_coordinate') or (mm.get('target') or {}).get('coordinate') or {}).get('origin'))
    return None if d in ('4294967295', 'None') else d


def _fleet_in_combat(f, fleets) -> bool:
    """In a live battle: an opponent still in the save. A record vs gone fleets is stale (minister 2449.07, 50 days)."""
    from .gamestate import combat_opponents
    return bool(combat_opponents(f, fleets)[0])


def _stale_combat(f, fleets) -> list:
    """Opponent ids of a combat record that are gone from the save, when no live opponent is left; else []."""
    from .gamestate import combat_opponents
    live, gone = combat_opponents(f, fleets)
    return [] if live else gone


# ---------------- Transport route danger (emperor 2458.12.23: TF21 / TF22 routed Rasalas -> Fuelia onto Werewolf 6.3k) ------
ROUTE_WEAK_POWER = 1000     # a military fleet under this much power is guarded like a transport
ROUTE_ESCORT_JUMPS = 8      # escort suggestion: our strongest warfleet within this many jumps of the staging system


def route_guarded(f) -> str | None:
    """'transport' / 'weak warfleet' when a move of fleet f goes through the route-danger check, else None (civilian ships,
    warfleets >= ROUTE_WEAK_POWER)."""
    if not isinstance(f, dict):
        return None
    if f.get('ship_class') == 'shipclass_transport':
        return 'transport'
    if f.get('ship_class') == 'shipclass_military' and _f_float(f.get('military_power')) < ROUTE_WEAK_POWER:
        return 'weak warfleet'
    return None


def _own_warfleets(s) -> list:
    """Our military fleets >= ROUTE_WEAK_POWER, not MIA: {id, name, power, at, dest}."""
    from .gamestate import missing_in_action
    from .localisation import render
    F = s._section('fleet') or {}
    _, c = s.country(str(s.player_country_id()))
    out = []
    for ref in _as_list_any(((c or {}).get('fleets_manager') or {}).get('owned_fleets')):
        fid = str(ref.get('fleet')) if isinstance(ref, dict) else None
        f = F.get(fid) if fid else None
        if not isinstance(f, dict) or f.get('ship_class') != 'shipclass_military' or missing_in_action(f):
            continue
        p = _f_float(f.get('military_power'))
        if p >= ROUTE_WEAK_POWER:
            out.append({'id': fid, 'name': render(f.get('name')) or fid, 'power': p, 'at': _fleet_at(f), 'dest': _fleet_dest(f)})
    return out


def transport_route_danger(s, fleet_id, dst, path=None, src=None, follow_target=None, ignore_fleets=None) -> dict | None:
    """Danger on the route of a transport / weak warfleet (route_guarded) to system dst, or None.

    A system on the path (the start excluded) is dangerous when (a) a visible hostile warfleet is in it, (b) it is next to a
    visible warfleet of an empire at war with us, or (c) a country at war with us controls it. (b) and (c) are cleared where
    one of our warfleets (>= ROUTE_WEAK_POWER; for b at least as strong as the neighbour) is or is heading; (a) only by an
    escort: our warfleet in the same system ordered to the same destination, or follow_target being our own warfleet.
    When the start system itself is in danger the order is an escape: rule (b) is dropped (retreat through the neighbourhood).
    ignore_fleets: hostile fleet ids left out (attack_fleet's target when it is not stronger than the attacker).
    Returns {kind, src, dst, danger: [{system_id, system, why, fleets}], staging, escort} when anything is dangerous."""
    from .localisation import render
    F = s._section('fleet') or {}
    f = F.get(str(int(fleet_id))) or {}
    kind = route_guarded(f)
    if not kind or dst is None:
        return None
    src = str(src) if src is not None else _fleet_at(f)
    dst = str(dst)
    if src is None:
        return None
    if path is None:
        path = _route(s, src, dst)[0] if src != dst else [src]
    # the save's path.node repeats a system (several nodes inside one system; live 2458.12.23: Rasalas twice): keep each once
    path = list(dict.fromkeys(str(x) for x in (path or []) if str(x) not in ('4294967295', 'None')))
    if not path:
        return None
    if path[0] != src:
        path = [src] + path
    G = s._section('galactic_object') or {}
    countries = s.countries()

    def nbrs(sid):
        return {str(h.get('to')) for h in _as_list_any((G.get(str(sid)) or {}).get('hyperlane'))
                if isinstance(h, dict) and h.get('to') is not None}

    at_war = {str(x) for x in actions_fleets._at_war_with(s)}
    ctrl = {str(k): str(v) for k, v in _system_controllers(s).items()}
    me = str(s.player_country_id())
    foes = {}
    skip = {str(x) for x in (ignore_fleets or ())}
    for h in _enemy_warfleets(s, set(G)):
        if str(h.get('fleet_id')) in skip:
            continue
        foes.setdefault(str(h.get('system_id')), []).append(h)
    # minister 2459 (Entropy's Maw 276): a hostile starbase shoots at a transport in its system, and so does whatever is
    # already fighting one of our fleets there (any owner: monsters, starbases). Both count like rule (a), not (b).
    listed = {str(h['fleet_id']) for v in foes.values() for h in v}
    bases = {}
    for h in _hostile_starbases(s, set(G)):
        if str(h['fleet_id']) not in skip:
            bases.setdefault(str(h['system_id']), []).append(h)
            listed.add(str(h['fleet_id']))
    fights = {}
    for fid, sid in _combat_foes(s).items():
        if fid not in skip and fid not in listed:
            fights.setdefault(str(sid), []).append(_foe_row(s, fid, sid))
    ours = _own_warfleets(s)
    escorted = (follow_target is not None and any(o['id'] == str(follow_target) for o in ours)) or any(
        o['at'] == src and o['dest'] == dst for o in ours)

    def cover(sid):
        return max([o['power'] for o in ours if sid in (o['at'], o['dest'])], default=0)

    def why_at(sid, escape):
        why, fl = [], []
        here = foes.get(sid) or []
        if here:
            why.append('hostile warfleet in the system')
            fl += here
        for h in bases.get(sid) or []:
            why.append(f"hostile starbase in the system ({h.get('level') or 'starbase'}, power {h['power']}; system controlled "
                       f"by {h['country']}" + (f", de jure {h['de_jure_owner']}" if h.get('de_jure_owner') else '') + ')')
            fl.append(h)
        if fights.get(sid):
            why.append('fighting our fleet(s) here')
            fl += fights[sid]
        if not escape:
            nxt = [h for n in sorted(nbrs(sid)) for h in foes.get(n) or [] if 'owner_type' not in h and not h.get('starbase')]
            if nxt and cover(sid) < max(h['power'] for h in nxt):
                why.append('next to an enemy warfleet')
                fl += nxt
        c = ctrl.get(sid)
        if c in at_war and c != me and not cover(sid):
            why.append(f"controlled by {render((countries.get(c) or {}).get('name')) or c} (at war with us)")
        return why, fl

    escape = bool(why_at(src, False)[0])
    danger = []
    for sid in path[1:]:
        why, fl = why_at(sid, escape)
        if escorted:
            why = []  # an escort moving with it / a follow on our own warfleet
        if why:
            danger.append({'system_id': int(sid), 'system': s._system_name(sid), 'why': why,
                           'fleets': [{'fleet_id': h['fleet_id'], 'name': h.get('name'), 'country': h.get('country') or h.get('owner'),
                                       'system': h.get('system'), 'power': h.get('power')} for h in fl]})
    if not danger:
        return None
    first = path.index(str(danger[0]['system_id']))
    staging = None
    for sid in reversed(path[:first]):
        if ctrl.get(sid) == me and not why_at(sid, False)[0]:
            staging = sid
            break
    if staging is None:
        ok = _passable(s)
        for sid, _j in sorted(_jumps_from(G, src, ok).items(), key=lambda kv: kv[1]):
            if ctrl.get(sid) == me and not why_at(sid, False)[0]:
                staging = sid
                break
    escort = None
    base = staging or src
    reach = _jumps_from(G, base, _passable(s))
    cands = [o for o in ours if o['at'] in reach and reach[o['at']] <= ROUTE_ESCORT_JUMPS]
    if cands:
        o = max(cands, key=lambda o: o['power'])
        escort = {'fleet_id': int(o['id']), 'name': o['name'], 'power': round(o['power']), 'at': s._system_name(o['at']),
                  'system_id': int(o['at']), 'jumps_to_staging': reach[o['at']]}
    return {'kind': kind, 'fleet_id': int(fleet_id), 'src': s._system_name(src), 'dst': s._system_name(dst),
            'path': [s._system_name(x) for x in path], 'danger': danger, 'escape': escape,
            'staging': {'system_id': int(staging), 'system': s._system_name(staging)} if staging else None, 'escort': escort}


def route_danger_text(d: dict) -> str:
    """One line for a refusal / warning / alert from transport_route_danger's result."""
    parts = []
    for x in d['danger'][:3]:
        fl = ', '.join(f"{h['name']} {h['fleet_id']} ({h['country']}, {h['power']}) at {h['system']}" for h in x['fleets'][:3])
        parts.append(f"{x['system']}({x['system_id']}): {'; '.join(x['why'])}" + (f" [{fl}]" if fl else ''))
    more = f" (+{len(d['danger']) - 3} more)" if len(d['danger']) > 3 else ''
    st = d.get('staging')
    es = d.get('escort')
    tip = (f"stage at {st['system']}({st['system_id']})" if st else 'no safe own system found to stage at') + (
        f", escort with {es['name']} {es['fleet_id']} (power {es['power']}, at {es['at']}, {es['jumps_to_staging']} jumps): "
        f"move it with the {d['kind']} (same system, same destination) or clear the route first" if es
        else ', no own warfleet >= 1000 power within 8 jumps to escort')
    return f"{d['kind']} {d['fleet_id']} route {d['src']} -> {d['dst']} is dangerous: " + ' | '.join(parts) + more + f". Suggestion: {tip}"


def route_danger_refusal(d: dict) -> dict:
    return {'ok': False, 'refused_by_tool': True, 'route_danger': d,
            'output': 'refused: ' + route_danger_text(d) + '. force=true sends it anyway',
            'note': 'positions are from the last snapshot; if an escort already moves with it, re-run after a fresh snapshot'}


def war_guard_of(s, ws: dict | None = None, leashes: dict | None = None) -> dict:
    """Deterministic wartime checks on one save (war_loop stops on every ALERT line; warsum prints them).

    (a) at war, something of ours is held / has hostile fleets in it, and a fleet of ours with power >= GUARD_STRONG is idle
        (no move order, not in combat) or its move stalled: ALERT with the nearest such system and its jump count.
        Idle in a system a hostile country owns or holds counts as on the offensive (see d).
    (b) one of our systems is occupied or holds hostile warfleets, and no fleet of ours with power >= the hostile power there
        sits in it or is ordered to it or a neighbour: ALERT with the system, the hostile power and where our fleets go.
    (d) while (b) holds: a strong fleet of ours in another country's territory: ALERT.
    (e) hostile warfleets in or next to our territory (in sight): a threat line with the jumps from each strong fleet.
    Leashed fleets (set_pursuit_leash) are exempt from (a) and (d). Jumps are hyperlane counts. Hostile power counts
    fleets only (no starbases / defense platforms). Newly occupied systems, (c), are war_loop's war_state_changes."""
    from .gamestate import missing_in_action, move_stall
    from .localisation import render
    ws = ws if isinstance(ws, dict) else war_status_of(s)
    leashes = actions_fleets._load_leashes() if leashes is None else leashes
    me = str(s.player_country_id())
    G = s._section('galactic_object') or {}
    F = s._section('fleet') or {}
    countries = s.countries()
    owners = {str(k): str(v) for k, v in _system_owners(s).items()}
    holders = {str(k): str(v) for k, v in _system_controllers(s).items()}
    hostile = {str(x) for x in hostile_to_us(s)}
    at_war = bool(ws.get('wars'))
    out = {'snapshot_date': s.date, 'at_war': at_war, 'alerts': [], 'threats': [], 'info': []}
    if not at_war:
        return out

    def name(sid):
        return f"{s._system_name(sid)}({sid})"

    def cname(cid):
        c = countries.get(str(cid))
        return (render(c.get('name')) if isinstance(c, dict) else None) or str(cid)

    def nbrs(sid):
        return {str(h.get('to')) for h in _as_list_any((G.get(str(sid)) or {}).get('hyperlane'))
                if isinstance(h, dict) and h.get('to') is not None}

    loc, dest = _fleet_at, _fleet_dest

    def in_combat(f):
        return _fleet_in_combat(f, F)

    def military(fid):
        f = F.get(str(fid))
        return f if isinstance(f, dict) and f.get('ship_class') == 'shipclass_military' and not missing_in_action(f) else None

    _, c = s.country(me)
    mine = []
    for ref in _as_list_any(((c or {}).get('fleets_manager') or {}).get('owned_fleets')):
        fid = str(ref.get('fleet')) if isinstance(ref, dict) else None
        f = military(fid) if fid else None
        if f:
            mine.append({'id': fid, 'name': render(f.get('name')) or fid, 'power': _f_float(f.get('military_power')),
                         'at': loc(f), 'dest': dest(f), 'combat': in_combat(f), 'stale': _stale_combat(f, F), 'f': f})
    # An info line, not an ALERT: the fleet now counts as free, so (a) idle / stalled and war_map's STUCK catch it when it
    # matters; an ALERT would stop war_loop on every step for as long as the game keeps the record.
    for m in mine:
        if m['stale']:
            out['info'].append(f"fleet {m['id']} {m['name']} at {name(m['at']) if m['at'] else '?'}: stale combat record vs gone "
                               f"fleet(s) {', '.join(m['stale'])}, not a live battle (treated as free)")
    strong = [m for m in mine if m['power'] >= GUARD_STRONG]
    ok = _passable(s)  # jumps our warships can actually make (closed borders refused)
    dist = {m['id']: _jumps_from(G, m['at'], ok) if m['at'] else {} for m in strong}

    from . import actions_combat
    vis = actions_combat._vision(s)
    hostile_in = {}  # system -> [(fid, owner, power)] visible hostile warfleets
    for owner in hostile:
        for ref in _as_list_any(((countries.get(owner) or {}).get('fleets_manager') or {}).get('owned_fleets')):
            fid = str(ref.get('fleet')) if isinstance(ref, dict) else None
            f = F.get(fid) if fid else None
            if not isinstance(f, dict) or f.get('ship_class') != 'shipclass_military' or missing_in_action(f):
                continue
            sid = loc(f)
            p = _f_float(f.get('military_power'))
            if sid in vis and p > 0:
                hostile_in.setdefault(sid, []).append((fid, owner, p))
    ours = {sid for sid, o in owners.items() if o == me}
    occupied = {str(o.get('system_id')) for o in ws.get('occupied_systems') or []}
    targets = {}  # own system held by others or with hostile fleets in it -> hostile power there
    for sid in sorted(ours, key=lambda x: int(x) if x.isdigit() else 0):
        hp = sum(p for _, _, p in hostile_in.get(sid, []))
        if sid in occupied or hp > 0:
            targets[sid] = hp
    uncovered = []
    staging = set()  # fleets gathering near a target (war_map COMBINE rally): exempt from (a) and (d)
    held_hostile = {k for k, v in holders.items() if v in hostile}
    for sid, hp in targets.items():
        reach = {sid} | nbrs(sid)
        cover = [m for m in mine if m['power'] >= max(hp, 1) and (m['at'] == sid or m['dest'] in reach)]
        if cover:
            out['info'].append(f"{name(sid)} answered: " + ', '.join(
                f"{m['id']} ({m['power']:.0f}) {'there' if m['at'] == sid else 'heading to ' + name(m['dest'])}" for m in cover))
            continue
        # minister 2449: a war_map COMBINE gathers at a safe system <= GUARD_STAGING_JUMPS from the target first. Fleets
        # there or ordered there (not into another hostile-held / raided system) answer it together while one still moves.
        zone = {x for x, d in _jumps_from(G, sid).items() if d <= GUARD_STAGING_JUMPS
                and (x == sid or (x not in held_hostile and x not in hostile_in))}
        group = [m for m in mine if not m['combat'] and (m['dest'] in zone or (m['dest'] is None and m['at'] in zone))]
        if group and any(m['dest'] for m in group) and sum(m['power'] for m in group) >= max(hp, 1):
            staging.update(m['id'] for m in group)
            out['info'].append(f"{name(sid)} answered by a gathering group ({sum(m['power'] for m in group):.0f} power): " + ', '.join(
                f"{m['id']} ({m['power']:.0f}) " + (f"heading to {name(m['dest'])}" if m['dest'] else f"waiting at {name(m['at'])}")
                for m in group))
            continue
        uncovered.append(sid)
        why = ' and '.join(x for x in ['held by ' + cname(holders.get(sid)) if sid in occupied else '',
                                       f"hostile fleets {hp:.0f} power" if hp else ''] if x)
        nearest = sorted(strong, key=lambda m: (dist[m['id']].get(sid, 10 ** 6), -m['power']))[:3]
        goes = '; '.join(f"{m['id']} {m['name']} ({m['power']:.0f}) at {name(m['at']) if m['at'] else '?'} "
                         + (f"-> {name(m['dest'])}" if m['dest'] else 'idle')
                         + f", {dist[m['id']].get(sid, '?')} jumps"
                         for m in nearest) or 'none >= ' + str(GUARD_STRONG)
        out['alerts'].append(f"ALERT {name(sid)} {why}: no fleet of ours >= {max(hp, 1):.0f} power there or ordered to it / "
                             f"a neighbour. Nearest strong fleets: {goes}")
    for m in strong:
        if m['id'] in leashes or m['id'] in staging or m['combat'] or not m['at']:
            continue
        stall = move_stall(s, m['id'])
        idle = m['dest'] is None
        here_hostile = owners.get(m['at']) in hostile or holders.get(m['at']) in hostile
        head = f"fleet {m['id']} {m['name']} ({m['power']:.0f}) at {name(m['at'])}" + (
            f" [stale combat record vs gone fleet(s) {', '.join(m['stale'])}: not a battle]" if m['stale'] else '')
        reasons = []  # (a) and (d) of one fleet share one ALERT line
        if (idle and not here_hostile) or stall:
            near = min(targets, key=lambda t: dist[m['id']].get(t, 10 ** 6)) if targets else None
            what = 'move stalled (' + stall['why'] + ')' if stall else 'idle (no move order)'
            if near is None:
                out['info'].append(f"{head} {what}; nothing of ours is held")
            else:
                reasons.append(f"{what} while {name(near)} is {'held' if near in occupied else 'raided'}, "
                           f"{dist[m['id']].get(near, '?')} jumps away")
        o = owners.get(m['at'])
        if uncovered and o not in (None, me):
            t = min(uncovered, key=lambda u: dist[m['id']].get(u, 10 ** 6))
            reasons.append(f"in {cname(o)} territory while {name(t)} is unanswered, {dist[m['id']].get(t, '?')} jumps away")
        if reasons:
            out['alerts'].append(f"ALERT {head}: " + '; '.join(reasons) + " - move it, or set_pursuit_leash to hold it")
    held_sys = _our_held_systems(s) - ours  # minister 2459: occupied Navi counts (Werewolf next to it was not listed)
    edge = ours | held_sys
    for sid in ours | held_sys:
        edge |= nbrs(sid)
    for sid in sorted(set(hostile_in) & edge, key=lambda x: int(x) if x.isdigit() else 0):
        for fid, owner, p in hostile_in[sid]:
            far = ', '.join(f"{m['id']} {dist[m['id']].get(sid, '?')}" for m in sorted(strong, key=lambda m: -m['power']))
            where = ('in our territory' if sid in ours else 'in a system we hold' if sid in held_sys
                     else 'next to our territory' if nbrs(sid) & ours else 'next to a system we hold')
            out['threats'].append(f"threat: {cname(owner)} fleet {fid} ({p:.0f}) at {name(sid)} "
                                  f"[{where}]; jumps from our fleets: {far or 'none strong'}")
    return out


def war_guard_lines(g: dict) -> list:
    """What loops print: ALERT lines first, then threats, then the answered / idle info lines."""
    if not g.get('at_war'):
        return []
    return list(g.get('alerts') or []) + list(g.get('threats') or []) + [f"guard: {x}" for x in g.get('info') or []]


@action('war_guard', 'Wartime checks (read-only, one save read): our systems held by others or with hostile fleets in them '
        'that no fleet of ours strong enough is in or ordered to (or to a neighbour); strong fleets (>= 2000 power) idle or '
        'with a stalled move while something of ours is held; strong fleets in foreign territory meanwhile; hostile '
        'fleets in / next to our territory with the jumps from our strong fleets. war_loop.py stops on its ALERT lines; '
        'leashed fleets (set_pursuit_leash) count as deliberately held',
        params={'max_age_s': 'max snapshot age in seconds, default 60'})
def _war_guard(ctx, max_age_s: float = 60) -> dict:
    g = war_guard_of(ctx.snapshot(max_age_s))
    g['lines'] = war_guard_lines(g)
    return g


# ---------------- War map (minister 2449: one call for threats, what moved, our strong fleets, suggested orders) ----------------
WAR_MAP_REACH = 3      # hostile fleets within this many jumps of our territory are listed
WAR_MAP_MARGIN = 1.5   # a threat is answered by fleets with power >= margin x its visible power
WAR_MAP_SLOW_ETA_DAYS = 120  # a fleet on the way that arrives later than this does not answer a threat (picks a nearer one)
WAR_MAP_VERY_SLOW_ETA_DAYS = 180  # any move arriving later than this: ALERT SLOW MOVE (minister 2459)
WAR_MAP_SLOW_REALERT_DAYS = 30  # the same fleet + destination is alerted again only after this long (war_loop stops)
WAR_MAP_STUCK_DAYS = 20  # ordered elsewhere but in the same system this long between snapshots: ALERT STUCK (minister 2449.07)
WAR_MAP_ETA_SLIP_DAYS = 30  # ... and only if the game's arrival date slipped this much (or half the wait) - minister 2451
WAR_MAP_BAD_ROUTE_DAYS = 90  # a suggested move whose path ended short / stalled is not suggested again for this long
WAR_MAP_HYSTERESIS_JUMPS = 2  # last run's holder of a threat keeps it unless another fleet is more than this much nearer
WAR_MAP_FAR = 10      # a send / combine whose fleets are further than this gets a far_jumps flag (minister 2449: 18-26 jump picks)
WAR_MAP_MAX_JUMPS = 20  # fleets further than this are never picked (minister 2449: Typhoon suggested for a raid 31 jumps away)
WAR_MAP_DAMAGED_PCT = 50  # fleets below this % of their max hit points are not picked (military_power ignores damage)
WAR_MAP_REPAIR_PCT = 90  # uncommitted fleets below this % that are not repairing get a REPAIR line (minister 2450.12)
# minister 2450.06: 2nd Fleet (18k, 2 jumps) answered a 431 raid 15 jumps away while a 9.9k pair sat in our Peudeanus as
# "OUTMATCHED none free". A fleet committed to a threat this many times smaller, or this many times farther, is reassigned.
WAR_MAP_REASSIGN_SMALLER = 4
WAR_MAP_REASSIGN_FARTHER = 3
# minister 2457.09: 2nd Fleet 727 / Tsunami sat at Avar for weeks next to weaker hostile fleets while their moves were dropped.
WAR_MAP_IDLE_NEAR_DAYS = 7   # a strong fleet idle longer than this with a no-stronger hostile fleet <= 1 jump: ALERT IDLE
WAR_MAP_IDLE_REALERT_DAYS = 30  # the same fleet + hostile fleet pair is alerted again only after this long
WAR_MAP_NEAR_MIN_POWER = 300  # ALERT HOSTILE NEAR: hostile warfleets at least this strong within 1 jump of us (minister 2459)
# emperor 2459.04.08: fleets of every size sat idle for months in wartime (no order, a finished move, a follow order that
# went nowhere, parked abroad). ALERT IDLE FLEET, at war only, for any military fleet of ours that is not federation-owned
# and not on fleet_hold (fleet_holds.json, reason + expiry required):
WAR_MAP_FLEET_IDLE_DAYS = 30     # (a) no real order for this long in one system (leashed fleets exempt)
WAR_MAP_FOLLOW_STALL_DAYS = 10   # (b) a follow / attack order whose fleet has not changed system for this long
WAR_MAP_IDLE_ABROAD_DAYS = 7     # (c) no real order this long outside our territory (leashed fleets exempt)
WAR_MAP_FLEET_IDLE_REALERT_DAYS = 15  # the same fleet + kind + system is alerted again only after this long (war_loop stops)
_IDLE_ORDERS = {None, 'orbit_planet_order', 'move_to_system_point_order'}  # plus *_stance_fleet_order: no task of its own


def _fleet_order(f) -> tuple:
    """(order name, sub-order name) from a fleet's current_order, as list_fleets shows them."""
    co = f.get('current_order') if isinstance(f, dict) else None
    order = next(iter(co), None) if isinstance(co, dict) and co else None
    sub = None
    if order and isinstance(co.get(order), dict):
        so = co[order].get('sub_order')
        sub = next(iter(so), None) if isinstance(so, dict) and so else None
    return order, sub


def _fleet_order_kind(order) -> str:
    """'idle' (no task: none, stance only, a finished orbit / move), 'follow' (follow / attack a fleet) or 'busy'."""
    if order in _IDLE_ORDERS or str(order).endswith('_stance_fleet_order'):
        return 'idle'
    return 'follow' if 'follow' in str(order) else 'busy'


def _fleet_holds_path():
    from pathlib import Path
    return Path(__file__).resolve().parents[2] / '.claude' / 'skills' / 'stellaris-minister' / 'fleet_holds.json'


def _fleet_holds_load() -> dict:
    import json
    try:
        v = json.loads(_fleet_holds_path().read_text('utf-8'))
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError):
        return {}


def _active_holds(holds: dict, date: str) -> dict:
    """Holds whose until_date has not passed on this snapshot date."""
    return {str(k): v for k, v in (holds or {}).items()
            if isinstance(v, dict) and _date_days(v.get('until_date')) >= _date_days(date)}


WAR_MAP_HOLD_BROKEN_REALERT_DAYS = 30


HOLD_KINDS = ('park', 'bombard')


def _hold_system_planets(s, hs) -> set:
    return {str(x) for x in _as_list_any(((s._section('galactic_object') or {}).get(str(hs)) or {}).get('planet'))}


def _enemy_colonies_in(s, planets) -> set:
    """Planets of `planets` that are colonies of a country we are at war with."""
    from . import actions_fleets
    enemies = {str(x) for x in (actions_fleets._at_war_with(s) or ())}
    P = (s._section('planets') or {}).get('planet') or {}
    return {pid for pid in planets if isinstance(P.get(pid), dict) and P[pid].get('colony') is not None
            and str(P[pid].get('owner')) in enemies}


def hold_kind(s, f, hold) -> str:
    """'park' (sits there on purpose: only leaving the hold system breaks it), 'bombard' (an orbit order keeps it there) or
    'transport' (held transports wait for a bombardment). Stored kind wins; an older hold without one is a park when its
    system has no enemy colony (minister 2470.07: federation fleets parked at home got HOLD BROKEN for having no orbit)."""
    k = str((hold or {}).get('kind') or '')
    if k in HOLD_KINDS:
        return k
    hs = str((hold or {}).get('system_id') or '')
    if not _enemy_colonies_in(s, _hold_system_planets(s, hs)):
        return 'park'
    return 'transport' if isinstance(f, dict) and f.get('ship_class') == 'shipclass_transport' else 'bombard'


def hold_broken(s, f, hold) -> str | None:
    """Why an active fleet_hold no longer holds the fleet in place, or None (minister 2468: a fleet held "bombarding" had
    lost its orbit order and the hold kept every alert about it quiet). Broken: the fleet is neither at nor heading to the
    hold's system, or (kind bombard) it is there without an orbit_planet_order on a planet of that system (an orbit order is
    what keeps a fleet - and a bombardment - in place). A park hold breaks only by leaving its system (hold_kind). A hold
    with no system_id (older entries) is never broken here."""
    from . import actions_alerts
    hs = str((hold or {}).get('system_id') or '')
    if not hs or hs == 'None' or not isinstance(f, dict):
        return None
    at, dest = _fleet_at(f), _fleet_dest(f)
    order, _ = _fleet_order(f)
    if str(at) != hs:
        if str(dest) == hs or _fleet_in_combat(f, s._section('fleet') or {}):
            return None
        return f"left its hold system {s._system_name(hs) or hs} (order {order or 'none'})"
    kind = hold_kind(s, f, hold)
    if kind == 'park':
        return None
    planets = _hold_system_planets(s, hs)
    P = (s._section('planets') or {}).get('planet') or {}
    if kind == 'bombard' and f.get('ship_class') != 'shipclass_transport':
        if actions_alerts.fleet_bombards(f, P, s.date) & planets:
            return None
        return f"order {order or 'none'}, no orbit_planet_order on a planet here and no fresh bombardment of the planet it orbits"
    # minister 2468.09: transports held "until 727's bombardment drops the defenders" stay put by themselves; their hold is
    # broken when no warfleet of ours bombards an enemy colony of the hold system (fleet_bombards: the bombardment stopped)
    colonies = _enemy_colonies_in(s, planets)
    if not colonies:
        return None
    F = s._section('fleet') or {}
    _, mc = s.country(str(s.player_country_id()))
    for x in _as_list_any(((mc or {}).get('fleets_manager') or {}).get('owned_fleets')):
        g = F.get(str(x.get('fleet')) if isinstance(x, dict) else None)
        if isinstance(g, dict) and g.get('ship_class') == 'shipclass_military' and \
                actions_alerts.fleet_bombards(g, P, s.date) & colonies:
            return None
    from .localisation import render
    names = ', '.join(f"{render(P[pid].get('name'))} {pid}" for pid in sorted(colonies))
    return (f"waits here but no warfleet of ours bombards enemy colony {names} (no orbit_planet_order, no fresh "
            "last_bombardment) - the bombardment it waits for stopped")


def _war_map_hold_broken(s, out, new_mem, mem, mine, holds, name) -> dict:
    """ALERT HOLD BROKEN for held fleets (hold_broken), at most every WAR_MAP_HOLD_BROKEN_REALERT_DAYS per fleet and hold
    system (memory hold_broken_alerted). Returns the holds still in force: a broken hold no longer silences ALERT IDLE FLEET
    / ALERT NOT BOMBARDING."""
    old, keep, kept = dict(mem.get('hold_broken_alerted') or {}), {}, dict(holds)
    today = _date_days(s.date)
    from .localisation import render
    F = s._section('fleet') or {}
    _, mc = s.country(str(s.player_country_id()))
    ours = {str(x.get('fleet')) for x in _as_list_any(((mc or {}).get('fleets_manager') or {}).get('owned_fleets'))
            if isinstance(x, dict)}
    listed = {m['id'] for m in mine}
    # war_map's `mine` holds warfleets only; held transports (minister 2468.09) are checked from the fleet section
    extra = [{'id': fid, 'name': render(F[fid].get('name')) or fid, 'at': _fleet_at(F[fid]), 'f': F[fid]}
             for fid in sorted(holds) if fid not in listed and fid in ours and isinstance(F.get(fid), dict)
             and F[fid].get('ship_class') == 'shipclass_transport']
    for m in list(mine) + extra:
        h = holds.get(m['id'])
        why = hold_broken(s, m['f'], h) if h else None
        if not why:
            continue
        kept.pop(m['id'], None)
        key = f"{m['id']}@{h.get('system_id')}"
        a = old.get(key)
        if a and a != s.date and today - _date_days(a) < WAR_MAP_HOLD_BROKEN_REALERT_DAYS:
            keep[key] = a
            continue
        keep[key] = s.date
        out['alerts'].append(f"ALERT HOLD BROKEN {m['id']} {m['name']} at {name(m.get('at')) if m.get('at') else 'in transit'}: "
                             f"{why} (hold \"{h.get('reason')}\" until {h.get('until_date')}) - re-issue the orbit "
                             + ("(move_fleet {fleet_id: <bombarding warfleet>, planet_id})" if why.startswith('waits here')
                                else f"(move_fleet {{fleet_id:{m['id']}, planet_id}})")
                             + " or clear the hold (fleet_hold remove:true); "
                             "war_map ignores the hold meanwhile")
    new_mem['hold_broken_alerted'] = keep
    return kept


def _war_map_path():
    from pathlib import Path
    return Path(__file__).resolve().parents[2] / '.claude' / 'skills' / 'stellaris-minister' / 'war_map_last.json'


def _war_map_load() -> dict:
    import json
    try:
        v = json.loads(_war_map_path().read_text('utf-8'))
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError):
        return {}


def _war_map_save(d: dict) -> None:
    import json
    p = _war_map_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(d, ensure_ascii=False, indent=1), 'utf-8')
    except OSError:
        pass


def _war_map_memory(mem: dict, date: str, cur: dict) -> tuple[dict, dict, str | None]:
    """(new memory, previous positions, previous date). Keyed by snapshot date: a new date shifts cur to prev; the same
    date compares with the same prev again, so the hook, war_loop and repeated calls on one snapshot agree."""
    mem = mem if isinstance(mem, dict) else {}
    if mem.get('date') == date:
        prev, prev_date = mem.get('prev') or {}, mem.get('prev_date')
    else:
        prev, prev_date = mem.get('cur') or {}, mem.get('date')
    new = dict(mem, date=date, cur=cur, prev=prev, prev_date=prev_date)
    return new, prev, prev_date


def war_map_of(s, ws: dict | None = None, leashes: dict | None = None, memory: dict | None = None,
               holds: dict | None = None) -> dict:
    """Wartime map from one save. Pure: memory (war_map_last.json content) goes in, out['_memory'] is what to store.

    threats: visible hostile military fleets and transports in our territory or <= WAR_MAP_REACH jumps of it, with system,
    owner, power, moved since the last snapshot (and from where), the lane it is on when in transit (that much the map
    shows; the final destination is not given: the UI does not show it either), jumps from each strong fleet of ours.
    strong: our fleets >= GUARD_STRONG: where, order, destination, ETA, foreign territory, idle / stalled since.
    assignments: per threatened system (visible hostile power summed; our territory first, then power) the nearest unused,
    unleashed fleet of ours not in combat with power >= WAR_MAP_MARGIN x ('send'; equal jumps: the weakest that wins);
    fleets already in it or ordered into it that reach it are 'answered' (not one bound for a neighbour: minister 2461). Otherwise the nearest fleets that
    together reach it ('combine'), else 'outmatched' / 'no_free_fleet'. Never picked (listed as skipped_damaged /
    skipped_too_far): fleets below WAR_MAP_DAMAGED_PCT of their max hit points, fleets > WAR_MAP_MAX_JUMPS out. A lone
    winner > WAR_MAP_FAR jumps out gives way to a combine of nearer fleets when those together are enough.
    holdings: our occupied systems / colonies with the nearest hostile fleet and the nearest strong fleet of ours.
    Jumps from our fleets are hyperlane counts over passable systems (_passable: closed borders / war / hostile, as find_route).
    Not new picks: fleets that are stalled, stuck (ETA slipping) or ordered without a path (skipped_stuck), and a fleet whose
    earlier suggested move to a threat ended short / stalled (skipped_bad_route, WAR_MAP_BAD_ROUTE_DAYS). Last run's holder
    of a threat keeps it unless another fleet is more than WAR_MAP_HYSTERESIS_JUMPS nearer."""
    from collections import deque

    from . import actions_combat
    from .gamestate import fleet_arrival, is_federation_fleet, missing_in_action, move_stall
    from .localisation import render
    ws = ws if isinstance(ws, dict) else war_status_of(s)
    leashes = actions_fleets._load_leashes() if leashes is None else leashes
    me = str(s.player_country_id())
    G = s._section('galactic_object') or {}
    F = s._section('fleet') or {}
    P = (s._section('planets') or {}).get('planet') or {}
    countries = s.countries()
    owners = {str(k): str(v) for k, v in _system_owners(s).items()}
    hostile = {str(x) for x in hostile_to_us(s)}
    at_war = bool(ws.get('wars'))
    out = {'snapshot_date': s.date, 'at_war': at_war, 'threats': [], 'strong': [], 'assignments': [], 'holdings': [],
           'alerts': [], 'assignment_signature': '', 'positions_from': 'snapshot (save dump), not live memory'}
    if not at_war:
        out['_memory'] = memory if isinstance(memory, dict) else {}
        return out
    # minister 2667.10: fleets lost power with no battle - a rare crystals deficit cut energy weapons by 70%. Not an ALERT
    # (war_loop does not stop for it every step; the hook's [Resource deficit] block and alert_deficit_situation do that).
    from . import actions_alerts
    out['deficit_note'] = actions_alerts.deficit_fleet_note(s) or None

    def name(sid):
        return f"{s._system_name(sid)}({sid})" if sid else '?'

    def cname(cid):
        c = countries.get(str(cid))
        return (render(c.get('name')) if isinstance(c, dict) else None) or str(cid)

    def nbrs(sid):
        return {str(h.get('to')) for h in _as_list_any((G.get(str(sid)) or {}).get('hyperlane'))
                if isinstance(h, dict) and h.get('to') is not None}

    def days_between(a, b):
        return max(0, _date_days(b) - _date_days(a)) if a and b else None

    _, c = s.country(me)
    ships_sec, designs = s._section('ships') or {}, s._section('ship_design') or {}
    mine = []
    for ref in _as_list_any(((c or {}).get('fleets_manager') or {}).get('owned_fleets')):
        fid = str(ref.get('fleet')) if isinstance(ref, dict) else None
        f = F.get(fid) if fid else None
        if not isinstance(f, dict) or f.get('ship_class') != 'shipclass_military' or missing_in_action(f):
            continue
        p = _f_float(f.get('military_power'))
        if p <= 0:
            continue
        h = actions_combat.hp_status(s, fid)  # weak fleets too: a combine may pick them (minister 2449: Black Tide)
        mx = sum((h or {}).get(k + '_max') or 0 for k in ('hull', 'armor', 'shields'))
        cond = round(100 * sum((h or {}).get(k) or 0 for k in ('hull', 'armor', 'shields')) / mx) if mx else None
        mine.append({'id': fid, 'name': render(f.get('name')) or fid, 'power': p, 'at': _fleet_at(f), 'dest': _fleet_dest(f),
                     'combat': _fleet_in_combat(f, F), 'stale': _stale_combat(f, F), 'leashed': fid in leashes, 'condition_pct': cond,
                     'fed': is_federation_fleet(f, ships_sec, designs), 'f': f})
    ok = _passable(s)  # minister 2451: jumps through closed borders made a fleet that cannot get there the 'nearest'
    dist = {m['id']: _jumps_from(G, m['at'], ok) if m['at'] else {} for m in mine}
    strong = [m for m in mine if m['power'] >= GUARD_STRONG]

    ours = {sid for sid, o in owners.items() if o == me}
    held_sys = _our_held_systems(s) - ours  # minister 2459: Navi held (not owned) -> Werewolf at Almach next to it not listed
    near = {sid: 0 for sid in ours | held_sys}  # multi-source BFS: jumps from our territory, up to WAR_MAP_REACH
    q = deque(near)
    while q:
        a = q.popleft()
        if near[a] >= WAR_MAP_REACH:
            continue
        for b in nbrs(a):
            if b not in near:
                near[b] = near[a] + 1
                q.append(b)
    by_fleet = _fleet_watch(s, G, F, c)  # system -> our fleet ids there / one jump away

    vis = actions_combat._vision(s)
    cur_pos, seen = {}, []
    for owner in sorted(hostile):
        for ref in _as_list_any(((countries.get(owner) or {}).get('fleets_manager') or {}).get('owned_fleets')):
            fid = str(ref.get('fleet')) if isinstance(ref, dict) else None
            f = F.get(fid) if fid else None
            if not isinstance(f, dict) or missing_in_action(f):
                continue
            kind = {'shipclass_military': 'military', 'shipclass_transport': 'transport'}.get(f.get('ship_class'))
            sid = _fleet_at(f)
            if not kind or sid not in vis or (sid not in near and sid not in by_fleet):
                continue
            cur_pos[fid] = sid
            seen.append((fid, owner, kind, sid, f))
    # minister 2459 (Entropy's Maw 276): a hostile starbase our fleet fights, sits with or is heading to was no threat row.
    # Starbases are kind 'starbase' (no HOSTILE NEAR / IDLE alert: they do not move); whatever fights a fleet of ours is
    # listed whoever owns it (fighting_us).
    foes = _combat_foes(s)
    ours_at = {x for m in mine for x in (m['at'], m['dest']) if x}
    listed = {x[0] for x in seen}
    for h in _hostile_starbases(s, set(G)):
        fid, sid = str(h['fleet_id']), str(h['system_id'])
        if fid not in listed and (fid in foes or sid in ours_at):
            listed.add(fid)
            seen.append((fid, h['country_id'], 'starbase', sid, F.get(fid) or {}))
    for fid, sid in foes.items():
        if fid not in listed:
            r = _foe_row(s, fid, sid)
            listed.add(fid)
            seen.append((fid, r['country_id'], 'starbase' if r.get('starbase') else 'military', str(sid), F.get(fid) or {}))

    mem = memory if isinstance(memory, dict) else {}
    ours_now = {m['id']: m['at'] for m in strong}
    new_mem, prev, prev_date = _war_map_memory(mem, s.date, cur_pos)

    def last(key):  # the previous run's value, same-date rule of _war_map_memory (repeated calls on one dump agree)
        v = mem.get('prev_' + key) if mem.get('date') == s.date else mem.get(key)
        return v if isinstance(v, dict) else {}
    prev_suggested, prev_assign = last('suggested'), last('assign')
    idle_alerted = dict(mem.get('idle_alerted') or {})

    def idle_due(fid, r):  # never alerted, alerted on this same snapshot date (hook / war_loop / repeats agree), or long ago
        a = idle_alerted.get(f"{fid}>{r['fleet_id']}")
        return not a or a == s.date or (days_between(a, s.date) or 0) >= WAR_MAP_IDLE_REALERT_DAYS
    stall_since = dict(mem.get('stall_since') or {})
    move_since = dict(mem.get('move_since') or {})
    slow_alerted, slow_seen = dict(mem.get('slow_move_alerted') or {}), set()
    bad_route = {k: v for k, v in (mem.get('bad_route') or {}).items()
                 if (days_between(v, s.date) or 0) < WAR_MAP_BAD_ROUTE_DAYS}
    by_id = {m['id']: m for m in mine}

    # Moves of every fleet of ours (minister 2451: STUCK fired on fleets in a long but healthy sublight wind-up, and missed
    # orders the game holds no path for). Not a new pick (m['stuck']): no path, stalled, or sitting while the game's own
    # arrival date slips / has passed / the path ends where it is.
    out['short_paths'] = []
    for m in mine:
        f, mm = m['f'], m['f'].get('movement_manager') or {}
        m['stall'] = move_stall(s, m['id'])
        m['eta'] = fleet_arrival(s.date, mm)
        nodes = [str((n.get('coordinate') or {}).get('origin')) for n in _as_list_any((mm.get('path') or {}).get('node'))
                 if isinstance(n, dict)]
        nodes = [n for n in nodes if n not in ('4294967295', 'None')]
        m['path_end'] = nodes[-1] if nodes else None
        m['eta_days'] = days_between(s.date, m['eta']) if m['eta'] else None
        if (m['eta_days'] or 0) > WAR_MAP_VERY_SLOW_ETA_DAYS and m['dest'] and m['dest'] != m['at'] and not m['combat']:
            # minister 2459: very long trips went unnoticed until the fleet arrived far too late
            k = f"{m['id']}>{m['dest']}"
            a = slow_alerted.get(k)
            if not a or a == s.date or (days_between(a, s.date) or 0) >= WAR_MAP_SLOW_REALERT_DAYS:
                slow_alerted[k] = s.date
                hops = len(_route(s, m['at'], m['dest'])[0] or [None]) - 1 if m['at'] else None
                out['alerts'].append(
                    f"ALERT SLOW MOVE fleet {m['id']} {m['name']} at {name(m['at']) if m['at'] else 'in transit'} -> "
                    f"{name(m['dest'])} arrives {m['eta']} ({m['eta_days']} days"
                    + (f", {hops} jumps" if hops and hops > 0 else '') + "): a nearer fleet, a closer target or "
                    "a faster route (gateway / wormhole) may serve better - re-check before it commits")
            slow_seen.add(k)
        m['stuck'], m['stuck_days'], m['path_ends_short'] = ('move stalled' if m['stall'] else None), None, None
        if not (m['at'] and m['dest'] and m['dest'] != m['at']) or m['combat']:
            move_since.pop(m['id'], None)
            continue
        if not nodes:
            if not _fleet_in_transit(f):
                m['stuck'] = 'no path'
                out['alerts'].append(f"ALERT STUCK fleet {m['id']} {m['name']} at {name(m['at'])} ordered to {name(m['dest'])} "
                                     "but the game holds no path for it: check find_route, then re-issue move_fleet")
            move_since.pop(m['id'], None)
            continue
        # minister 2454 (Tsunami / 2nd Fleet): the save holds long trips in pieces - dump 2454.08.19 had 6 fleets in
        # move_wind_up with a one-jump path to targets 5-17 jumps out and path.date for the whole trip. A short path is only
        # news when no route goes on from its end to the target (closed borders).
        if m['path_end'] != m['dest'] and _route(s, m['path_end'], m['dest'])[0] is None:
            m['path_ends_short'] = m['path_end']
            out['short_paths'].append({'fleet_id': int(m['id']), 'name': m['name'], 'at': name(m['at']),
                                       'destination': name(m['dest']), 'path_ends_at': name(m['path_end'])})
        if _fleet_in_transit(f) or m['stall']:  # between systems it has left; a stall has its own STALLED line
            move_since.pop(m['id'], None)
            continue
        mkey = f"{m['id']}@{m['at']}>{m['dest']}"
        old = str(move_since.get(m['id']) or '')
        if old.startswith(mkey + '|'):
            parts = old.split('|')
            since = parts[1]
            first_eta = (parts[2] if len(parts) > 2 else m['eta']) or None  # an entry from before 2451 has no eta: start now
            move_since[m['id']] = f"{mkey}|{since}|{first_eta or ''}"
        else:
            since, first_eta = s.date, m['eta']
            move_since[m['id']] = f"{mkey}|{since}|{first_eta or ''}"
        dwell = days_between(since, s.date) or 0
        why = None
        if dwell >= WAR_MAP_STUCK_DAYS:
            if m['path_end'] == m['at']:
                why = 'its path ends where it is'
            elif m['eta'] is None:
                why = "the game's arrival date has passed"
            elif first_eta and (days_between(first_eta, m['eta']) or 0) >= max(WAR_MAP_ETA_SLIP_DAYS, dwell / 2):
                why = f"its arrival date slipped from {first_eta} to {m['eta']}"
        if why:
            m['stuck'], m['stuck_days'] = why, dwell
            out['alerts'].append(
                f"ALERT STUCK fleet {m['id']} {m['name']} at {name(m['at'])} ordered to {name(m['dest'])} for {dwell} days and "
                f"has not left: {why}" + (f" (stale combat record vs gone fleet(s) {', '.join(m['stale'])})" if m['stale'] else '')
                + ": re-issue move_fleet; if it still sits there next snapshot, report it to Tooling")
    # A move war_map suggested last time whose path now ends short of it / stalls / is missing: that fleet does not get that
    # target again for WAR_MAP_BAD_ROUTE_DAYS (minister 2451: the same unreachable pick every snapshot).
    for key, target in prev_suggested.items():
        fid, _, to = str(key).partition('>')
        m = by_id.get(fid)
        if m and m['dest'] == to and (m['stall'] or m['path_ends_short'] or m['stuck'] == 'no path'):
            bad_route.setdefault(f"{fid}>{target}", s.date)

    for fid, owner, kind, sid, f in seen:
        p = _f_float(f.get('military_power'))
        was = prev.get(fid)
        moved = None if not prev_date else ('new in sight' if was is None else (False if was == sid else was))
        row = {'fleet_id': int(fid), 'name': render(f.get('name')) or fid, 'country_id': owner, 'country': cname(owner),
               'kind': kind, 'power': round(p), 'system_id': int(sid), 'system': s._system_name(sid),
               'system_owner': cname(owners[sid]) if owners.get(sid) else None,
               'where': ('our territory' if sid in ours else 'a system we hold' if sid in held_sys
                         else f"{near[sid]} jump(s) from our territory" if sid in near
                         else 'next to our fleet(s) ' + ', '.join(sorted(by_fleet[sid])) if sid in by_fleet
                         else 'on the way of our fleet(s)'),
               'in_transit_to': name(sid) if _fleet_in_transit(f) else None,
               'moved_since_last': moved if moved in (None, False, 'new in sight') else True,
               'moved_from': name(was) if moved not in (None, False, 'new in sight') else None,
               'jumps_from_strong': {m['id']: dist[m['id']].get(sid) for m in strong}}
        if fid in foes:
            row['fighting_us'] = True
            row['combat_since'] = (f.get('combat') or {}).get('start_date')
        if kind == 'starbase':
            row['where'] = 'starbase in ' + ('our way' if row['where'] == 'on the way of our fleet(s)' else row['where'])
        out['threats'].append(row)
    out['threats'].sort(key=lambda r: (r['system_id'] not in {int(x) for x in ours}, -r['power']))
    out['memory'] = {'compared_with': prev_date, 'note': 'moved = position differs from the previous snapshot date seen by '
                     'war_map (war_map_last.json); the same date compares with the same earlier one again'}

    near_alerted = set()  # fleets with an ALERT IDLE (next to a weaker hostile fleet) this run: no second idle line
    # One idle clock (minister 2461: 727's strong entry said idle since 07.29 / 74 days, its ALERT IDLE FLEET "since 09.14
    # (29 days)"): the strong entries, ALERT IDLE and ALERT IDLE FLEET all read quiet_since of fleet_positions.
    pos, quiet = fleet_positions(s, mine, mem)
    for m in strong:
        f, stall = m['f'], m['stall']
        if stall:
            stall_since.setdefault(m['id'], s.date)
        else:
            stall_since.pop(m['id'], None)
        idle_from = str(quiet.get(m['id']) or '').partition('|')[2] or None
        o = owners.get(m['at'])
        out['strong'].append({
            'fleet_id': int(m['id']), 'name': m['name'], 'power': round(m['power']), 'at': name(m['at']),
            'order': (f.get('movement_manager') or {}).get('state') or 'move_idle', 'destination': name(m['dest']) if m['dest'] else None,
            'eta': m['eta'], 'in_combat': m['combat'], 'leashed': m['leashed'],
            'condition_pct': m['condition_pct'],
            'territory': 'ours' if o == me else (cname(o) if o else 'unclaimed'), 'foreign_territory': o not in (None, me),
            'idle_since': idle_from, 'idle_days': days_between(idle_from, s.date) if idle_from else None,
            'stalled': stall['why'] if stall else None, 'stalled_since': stall_since.get(m['id']),
            'stalled_days': days_between(stall_since.get(m['id']), s.date) if stall else None,
            **({'stuck_days': m['stuck_days'], 'stuck_why': m['stuck']} if m['stuck_days'] else {}),
            **({'path_ends_short': name(m['path_ends_short'])} if m['path_ends_short'] else {}),
            **({'stale_combat_with': m['stale']} if m['stale'] else {})})
        idays = days_between(idle_from, s.date) if idle_from else None
        cond_ok = m['condition_pct'] is None or m['condition_pct'] >= WAR_MAP_DAMAGED_PCT
        if idays is None or idays <= WAR_MAP_IDLE_NEAR_DAYS or not cond_ok or stall:
            continue
        near_t = [r for r in out['threats'] if r['kind'] == 'military' and r['power'] <= m['power']
                  and r['jumps_from_strong'].get(m['id']) in (0, 1)]
        if not any(idle_due(m['id'], r) for r in near_t):
            continue
        for r in near_t:
            if idle_due(m['id'], r):
                idle_alerted[f"{m['id']}>{r['fleet_id']}"] = s.date
        co = f.get('current_order') if isinstance(f.get('current_order'), dict) else {}
        okey = next(iter(co), None)
        # attack_fleet moved 727 when its moves were dropped (minister 2458.03); passive -> move did not help
        hint = 'attack_fleet the target (if a move_fleet there gets dropped, attack_fleet still works)'
        thr = ', '.join(f"{r['name']} {r['fleet_id']} ({r['country']}, {r['power']}) at {r['system']}"
                        f"{' (same system)' if r['jumps_from_strong'].get(m['id']) == 0 else ' (1 jump)'}" for r in near_t)
        out['alerts'].append(
            f"ALERT IDLE fleet {m['id']} {m['name']} ({round(m['power'])}"
            f"{', ' + str(m['condition_pct']) + '%' if m['condition_pct'] is not None else ''}) idle {idays} days at "
            f"{name(m['at'])}{' (leashed)' if m['leashed'] else ''}, game order {okey or 'none'}, next to no-stronger hostile "
            f"fleet(s) {thr}: {hint}")
        near_alerted.add(m['id'])
    # Transports / weak warfleets under way on a dangerous route (emperor 2458.12.23: TF21 / TF22 onto Werewolf 6.3k at Fuelia):
    # the rest of the save path from where the fleet is, extended by a route when that leg ends short of the destination
    for ref in _as_list_any(((c or {}).get('fleets_manager') or {}).get('owned_fleets')):
        fid = str(ref.get('fleet')) if isinstance(ref, dict) else None
        f = F.get(fid) if fid else None
        if not isinstance(f, dict) or not route_guarded(f) or missing_in_action(f):
            continue
        at, dest = _fleet_at(f), _fleet_dest(f)
        if not at or not dest or str(at) == str(dest):
            continue
        nodes = [str((n.get('coordinate') or {}).get('origin')) for n in _as_list_any(((f.get('movement_manager') or {}).get('path') or {})
                 .get('node')) if isinstance(n, dict)]
        nodes = [n for n in nodes if n not in ('4294967295', 'None')]
        path = nodes[nodes.index(str(at)):] if str(at) in nodes else [str(at)]
        if path[-1] != str(dest):
            more = _route(s, path[-1], dest)[0]
            path += [str(x) for x in (more or [])[1:]]
        try:
            d = transport_route_danger(s, fid, dest, path=path, src=at)
        except Exception:  # noqa: BLE001 - one alert, never the whole map
            d = None
        if d:
            out['alerts'].append('ALERT TRANSPORT DANGER ' + route_danger_text(d)
                                 + ' - stop it (move_fleet to the staging system) or send the escort now')
    ids = {m['id'] for m in mine}
    seen_ids = {str(r['fleet_id']) for r in out['threats']}
    new_mem['idle_alerted'] = {k: v for k, v in idle_alerted.items()
                               if k.partition('>')[0] in ours_now and k.partition('>')[2] in seen_ids}
    new_mem['move_since'] = {k: v for k, v in move_since.items() if k in ids}
    new_mem['slow_move_alerted'] = {k: v for k, v in slow_alerted.items() if k in slow_seen}  # move done / changed: forget
    new_mem['stall_since'] = {k: v for k, v in stall_since.items() if k in ours_now}
    new_mem['bad_route'] = {k: v for k, v in bad_route.items() if k.partition('>')[0] in ids}

    groups = {}
    for r in out['threats']:
        g = groups.setdefault(str(r['system_id']), {'power': 0, 'fleets': [], 'transports': 0})
        g['fleets'].append(r['fleet_id'])
        if r['kind'] == 'military':
            g['power'] += r['power']
        else:
            g['transports'] += 1
    order = sorted(groups, key=lambda sid: (sid not in ours, -groups[sid]['power']))
    held_by_hostile = {str(k) for k, v in _system_controllers(s).items() if str(v) in hostile}
    used = set()
    # a fleet sitting in / ordered to a threatened system is that system's answer, not a pick for another one
    committed = {m['id']: t for t in order for m in mine if t in (m['at'], m['dest'])}
    holder = dict(committed)  # fleet -> the threatened system it answers (committed, or picked below)
    for sid in order:
        g = groups[sid]
        need = max(WAR_MAP_MARGIN * g['power'], 1)
        free = [m for m in mine if m['id'] not in used and not m['leashed'] and not m['combat'] and m['at']
                and dist[m['id']].get(sid) is not None and committed.get(m['id'], sid) == sid]
        # minister 2451: a move war_map suggested before whose path ends short / stalls is not suggested again
        bad = [m for m in free if f"{m['id']}>{sid}" in bad_route and m['at'] != sid]
        free = [m for m in free if m not in bad]
        # minister 2454: our fleets already fighting AT the threat are its answer (they got a second SEND before); no move for them
        fighting = [m for m in mine if m['combat'] and m['at'] == sid and m['id'] not in used and not m['leashed']]
        # only a fleet in the system or ordered INTO it answers it (minister 2461: ANSWERED while the fleet counted was heading
        # to a neighbour / elsewhere and nothing went there); a fleet bound next door is a pick like any other
        heading = fighting + [m for m in free if m['at'] == sid or m['dest'] == sid]
        # a fleet on the way that arrives after WAR_MAP_SLOW_ETA_DAYS keeps its order but does not answer the threat: the
        # assignment looks for a nearer one (minister 2459)
        slow = [m for m in heading if m not in fighting and m['at'] != sid
                and (m.get('eta_days') or 0) > WAR_MAP_SLOW_ETA_DAYS]
        heading = [m for m in heading if m not in slow]
        free = [m for m in free if m not in slow]
        used.update(m['id'] for m in slow)
        # a fleet that is stuck / stalled / has no path keeps its place when already on the way, but is no new pick
        stuck = [m for m in free if m not in heading and m['stuck']]
        free = [m for m in free if m not in stuck]

        def sk(m, sid=sid):  # hysteresis: last run's holder keeps the threat unless another is > 2 jumps nearer (2451)
            d = dist[m['id']][sid]
            return d - WAR_MAP_HYSTERESIS_JUMPS if prev_assign.get(m['id']) == sid else d
        # minister 2449: badly damaged fleets (power ignores damage) and fleets 20+ jumps out are not new picks
        damaged = [m for m in free if m not in heading and (m['condition_pct'] or 100) < WAR_MAP_DAMAGED_PCT]
        too_far = [m for m in free if m not in heading and m not in damaged and dist[m['id']][sid] > WAR_MAP_MAX_JUMPS]
        rest = sorted((m for m in free if m not in heading and m not in damaged and m not in too_far),
                      key=lambda m: (sk(m), -m['power']))
        # one fleet alone: the nearest; on equal jumps the weakest that still wins (keeps the big stacks free). A damaged
        # fleet counts here only with its power scaled by its condition (3rd Fleet at 36% still beats a 431 raid 2 jumps away)
        solo = sorted([m for m in rest if m['power'] >= need]
                      + [m for m in damaged if dist[m['id']][sid] <= WAR_MAP_MAX_JUMPS
                         and m['power'] * m['condition_pct'] / 100 >= need],
                      key=lambda m: (sk(m), m['power']))
        a = {'system_id': int(sid), 'system': s._system_name(sid), 'in_our_territory': sid in ours,
             'hostile_power': g['power'], 'hostile_fleets': g['fleets'], 'transports': g['transports'], 'need_power': round(need)}
        if slow:
            a['slow_responders'] = [{'fleet_id': int(m['id']), 'name': m['name'], 'power': round(m['power']),
                                     'arrives': m['eta'], 'days': m['eta_days']} for m in slow]
        if stuck:
            a['skipped_stuck'] = [{'fleet_id': int(m['id']), 'name': m['name'], 'why': m['stuck']} for m in stuck]
        if bad:
            a['skipped_bad_route'] = [{'fleet_id': int(m['id']), 'name': m['name'], 'since': bad_route[f"{m['id']}>{sid}"]}
                                      for m in bad]
        if too_far:
            a['skipped_too_far'] = [{'fleet_id': int(m['id']), 'name': m['name'], 'jumps': dist[m['id']][sid]} for m in too_far]
        have = sum(m['power'] for m in heading)
        pick, status = [], None
        near_tot = have + sum(m['power'] for m in rest if dist[m['id']][sid] <= WAR_MAP_FAR)
        if heading and have >= need:
            pick, status = heading, 'answered'
        else:
            one = solo[0] if solo else None
            if one and dist[one['id']][sid] > WAR_MAP_FAR and near_tot >= need:
                one = None  # the only lone winner is far away but nearer fleets together win: combine them instead
            if one:  # one fleet alone beats it: send it and leave the weaker ones already on the way free
                pick, status = [one], 'send'
            else:
                pick, tot = list(heading), have
                for m in rest:
                    if tot >= need:
                        break
                    pick.append(m)
                    tot += m['power']
                status = 'combine' if tot >= need else ('outmatched' if free else 'no_free_fleet')
        used.update(m['id'] for m in pick)
        if [m for m in damaged if m not in pick]:
            a['skipped_damaged'] = [{'fleet_id': int(m['id']), 'name': m['name'], 'condition_pct': m['condition_pct']}
                                    for m in damaged if m not in pick]
        a.update(status=status, our_power=round(sum(m['power'] for m in pick)),
                 fleets=[{'fleet_id': int(m['id']), 'name': m['name'], 'power': round(m['power']), 'at': name(m['at']),
                          'jumps': dist[m['id']].get(sid), 'already_there_or_ordered': m in heading} for m in pick],
                 move_fleet=[{'fleet_id': int(m['id']), 'system_id': int(sid)} for m in pick if m not in heading])
        if status == 'combine':
            # minister 2449: fleets 6-11 jumps away sent straight at the target arrive one at a time and die one at a time.
            # Gather first: the safe system <= 2 jumps from the target that the slowest-to-arrive fleet reaches soonest.
            gather = [m for m in pick if m not in fighting]  # a fleet in battle at the target stays there
            rally, rally_d = _war_map_rally(G, sid, gather, dist, set(groups), held_by_hostile, ours) if gather else (None, None)
            if rally:
                # minister 2454: the game refuses to merge our own fleets with federation fleets: one merge per kind
                merges = [[int(m['id']) for m in gather if m['fed'] == fed] for fed in (False, True)]
                then = [{'action': 'merge_fleets', 'fleet_ids': ids} for ids in merges if len(ids) > 1]
                a['rally'] = {'system_id': int(rally), 'system': s._system_name(rally), 'jumps_to_target': rally_d,
                              'slowest_arrival_jumps': max(dist[m['id']][rally] for m in gather),
                              'then': then + [{'action': 'move_fleet', 'system_id': int(sid)}]}
                a['move_fleet'] = [{'fleet_id': int(m['id']), 'system_id': int(rally)} for m in gather
                                   if m['at'] != rally and m['dest'] != rally]
                a['note'] = (f"gather at {a['rally']['system']}({rally}) first (fleets arriving one by one get beaten one by one), "
                             + ('then merge_fleets and move to the target' if then else 'then move to the target together')
                             + ('; own and federation fleets merge separately (the game refuses a mixed merge)'
                                if all(merges) else ''))
            else:
                a['note'] = 'no safe rally system within 2 jumps: the fleets arrive one by one - consider holding back'
        far = max((dist[m['id']][sid] for m in pick if m not in heading), default=0)
        if status in ('send', 'combine') and far > WAR_MAP_FAR:
            a['far_jumps'] = far
            a['far_note'] = (f'{far} jumps away: the threat will likely have moved or finished by then; '
                             'prefer a closer defence (starbase, a nearer fleet) unless the target is worth the trip')
        if status == 'no_free_fleet':
            a['note'] = 'every fleet of ours is busy (assigned above, in combat or leashed)'
        elif status == 'outmatched':
            a['note'] = (f"all free fleets together {a['our_power']} < {round(need)}: combine them, defend at a starbase, "
                         "or leave it")
        out['assignments'].append(a)
        holder.update({m['id']: sid for m in pick})
    _war_map_reassign(s, out['assignments'], mine, dist, holder, ours, need_of=lambda a: max(WAR_MAP_MARGIN * a['hostile_power'], 1))
    new_mem['prev_suggested'], new_mem['prev_assign'] = prev_suggested, prev_assign
    new_mem['suggested'] = {f"{o['fleet_id']}>{o['system_id']}": str(a['system_id'])
                            for a in out['assignments'] for o in a['move_fleet']}
    new_mem['assign'] = {fid: t for fid, t in holder.items() if fid in ids}
    sig =[f"{a['system_id']}:{a['status']}:" + ','.join(sorted(str(x['fleet_id']) for x in a['fleets']))
           for a in out['assignments']]
    out['assignment_signature'] = ';'.join(sig)
    _war_map_hostile_near(s, out, new_mem, mem, mine, near, held_sys, by_fleet, nbrs, name, days_between)

    hostile_at = {}
    for r in out['threats']:
        if r['kind'] == 'military':
            hostile_at.setdefault(str(r['system_id']), []).append(r)
    held = [('system', str(o['system_id']), o.get('system') or s._system_name(o['system_id']), o.get('controller_name')) for o in ws.get('occupied_systems') or []]
    for col in ws.get('occupied_colonies') or []:
        sid = str(((P.get(str(col['planet_id'])) or {}).get('coordinate') or {}).get('origin'))
        held.append(('colony', sid, col.get('planet'), col.get('controller_name')))
    for kind, sid, label, by in held:
        d = _jumps_from(G, sid)
        h = min(hostile_at, key=lambda x: (d.get(x, 10 ** 6), x), default=None)
        best = min(strong, key=lambda m: (dist[m['id']].get(sid, 10 ** 6), -m['power']), default=None)
        out['holdings'].append({
            'kind': kind, 'what': label, 'system': name(sid), 'held_by': by,
            'nearest_hostile': (f"{sum(r['power'] for r in hostile_at[h])} power at {name(h)}, {d.get(h)} jumps" if h else None),
            'nearest_strong': (f"{best['id']} {best['name']} ({best['power']:.0f}) at {name(best['at'])}, "
                               f"{dist[best['id']].get(sid, '?')} jumps" if best else None)})
    # minister 2450.12: damaged fleets sat for years without repairing (stuck combat record, outpost / no dock). Fleets that
    # an assignment uses stay where it sends them; the rest below WAR_MAP_REPAIR_PCT that the game rule says do not repair.
    docks = None
    out['repair'] = []
    for m in mine:
        if (m['combat'] or m['leashed'] or m['id'] in holder or m['condition_pct'] is None
                or m['condition_pct'] >= WAR_MAP_REPAIR_PCT):
            continue
        if docks is None:
            docks = actions_combat._starbase_docks(s)
        g = actions_combat.repair_gap(s, m['f'], F, docks)
        if g:
            out['repair'].append({'fleet_id': int(m['id']), 'name': m['name'], 'condition_pct': m['condition_pct'],
                                  'at': name(m['at']), 'why': g['why'], 'stuck_combat_record': g['stuck'],
                                  'nearest_repair_dock': g['dock'], 'as_of': g.get('as_of'),
                                  'send_to_repair': {'fleet_id': int(m['id'])}})
    out['repair'].sort(key=lambda r: (r['condition_pct'], r['fleet_id']))
    active_holds = _active_holds(_fleet_holds_load() if holds is None else holds, s.date)
    try:
        active_holds = _war_map_hold_broken(s, out, new_mem, mem, mine, active_holds, name)
    except Exception as e:  # noqa: BLE001 - advisory, as the sections below
        out.setdefault('section_errors', {})['hold_broken'] = f'{type(e).__name__}: {e}'
    _war_map_idle_fleets(s, out, new_mem, mem, mine, dist, holder, near_alerted, me, owners, hostile, docks, cname,
                         active_holds, name, pos, quiet)
    for sec, fn in (('occupied_unclaimed', lambda: _war_map_unclaimed(s, out, new_mem, mem, me, name, cname)),
                     ('bombard_stalled', lambda: _war_map_bombard_stalled(s, out, new_mem, mine, me, name, cname, c)),
                     ('not_bombarding', lambda: _war_map_not_bombarding(s, out, new_mem, mem, mine, active_holds, pos, name)),
                     ('starbase_not_engaged', lambda: _war_map_starbase_not_engaged(s, out, new_mem, mem, mine, name)),
                     ('landing_stalled', lambda: _war_map_landing_stalled(s, out, new_mem, mem, name, c, F)),
                     ('idle_constructors', lambda: _war_map_idle_constructors(s, out, new_mem, mem, name, c, F))):
        try:  # advisory sections: a fault in one is reported, war_map (and war_loop's stop rules) carry on
            fn()
        except Exception as e:  # noqa: BLE001
            out.setdefault('section_errors', {})[sec] = f'{type(e).__name__}: {e}'
    out['_memory'] = new_mem
    return out


_CLAIM_DEFINES: dict = {}
WAR_MAP_CLAIM_REALERT_DAYS = 30


def _claim_define(n: str) -> float | None:
    from . import actions_alerts
    return actions_alerts._define(_CLAIM_DEFINES.setdefault(n, []), n)


def claim_cost_estimate(s, sid: str, jumps: int | None, attacker: bool = False) -> int | None:
    """Estimated influence a claim on system sid costs, from the game's defines: CLAIM_COST_BASE, + CLAIM_COST_STARBASE
    when its starbase is above an outpost, + CLAIM_COST_COLONY when it has a colony, + CLAIM_COST_DISTANCE per jump
    (TODO(RE): jumps from where; here from our nearest owned system), capped at CLAIM_COST_MAX. Not in it:
    country_claim_influence_cost_mult and the rival discount. None when a define is missing.
    Minister 2461: the estimate used to multiply by (1 + CLAIM_COST_MULT_OFFENSIVE_WAR) = 2 when we attack the owner and
    said 350 for occupied Furud 292 (colony + starhold + 3 jumps) while the game charged 180 - the undoubled 175 is within
    3%. So the offensive-war multiplier is not applied (TODO(RE): when the game applies it; perhaps not to systems we
    occupy). attacker is kept for the callers and ignored."""
    base, sb, col, dist = (_claim_define(n) for n in ('CLAIM_COST_BASE', 'CLAIM_COST_STARBASE', 'CLAIM_COST_COLONY',
                                                       'CLAIM_COST_DISTANCE'))
    if None in (base, sb, col, dist):
        return None
    G = s._section('galactic_object') or {}
    P = (s._section('planets') or {}).get('planet') or {}
    sm = (s._section('starbase_mgr') or {}).get('starbases') or {}
    g = G.get(str(sid)) or {}
    cost = base
    if any(str((sm.get(str(b)) or {}).get('level') or 'starbase_level_outpost') != 'starbase_level_outpost'
           for b in _as_list_any(g.get('starbases'))):
        cost += sb
    if any((P.get(str(q)) or {}).get('colony') is not None for q in _as_list_any(g.get('planet'))):
        cost += col
    cost += dist * (jumps or 0)
    cap = _claim_define('CLAIM_COST_MAX')
    return round(min(cost, cap) if cap else cost)


def _war_map_unclaimed(s, out, new_mem, mem, me, name, cname):
    """Minister 2459: enemy systems we occupy but never claimed go back at a status-quo peace (only occupied systems we
    claim change hands). out['occupied_unclaimed'] lists them with a claim cost estimate (claim_cost_estimate) and our
    influence; ALERT CLAIM AFFORDABLE (war_loop stops) when the influence covers the estimate, once per system per
    WAR_MAP_CLAIM_REALERT_DAYS. Fog: only systems we have explored / see, as list_wars occupation."""
    from . import actions_fleets
    enemies = {str(x) for x in actions_fleets._at_war_with(s)} - {me}
    old = dict(mem.get('claim_affordable_alerted') or {})
    new_mem['claim_affordable_alerted'] = {}
    if not enemies:
        return
    occ = _occupation_ctx(s, me)
    G, owners, ctrl, seen = occ['G'], {str(k): str(v) for k, v in occ['owners'].items()}, occ['ctrl'], occ['seen']
    attacked = set()  # owners we attack (we are on the attacker side of a war they defend in)
    for w in (s._section('war') or {}).values():
        if not isinstance(w, dict):
            continue
        att = {str(x.get('country')) for x in _as_list_any(w.get('attackers')) if isinstance(x, dict)}
        dfn = {str(x.get('country')) for x in _as_list_any(w.get('defenders')) if isinstance(x, dict)}
        if me in att:
            attacked |= dfn
    own = {str(x) for x in s.owned_system_ids()}
    rows = []
    for sid, c in ctrl.items():
        sid = str(sid)
        o = owners.get(sid)
        if str(c) != me or o not in enemies or sid not in seen:
            continue
        cl = _as_list_any((G.get(sid) or {}).get('claims'))
        if any(isinstance(x, dict) and str(x.get('owner')) == me for x in cl):
            continue
        rows.append({'system_id': int(sid), 'system': s._system_name(sid), 'owner': cname(o), 'owner_id': int(o)})
    if not rows:
        return
    # jumps from our nearest owned system (multi-source BFS over hyperlanes)
    jumps = {sid: 0 for sid in own}
    frontier = list(own)
    while frontier:
        nxt = []
        for x in frontier:
            for h in _as_list_any((G.get(x) or {}).get('hyperlane')):
                t = str(h.get('to')) if isinstance(h, dict) and h.get('to') is not None else None
                if t and t not in jumps:
                    jumps[t] = jumps[x] + 1
                    nxt.append(t)
        frontier = nxt
    infl = (s.empire_summary(s.player_country_id()).get('stockpile') or {}).get('influence')
    try:
        infl = float(infl) if infl is not None else None
    except (TypeError, ValueError):
        infl = None
    for r in rows:
        sid = str(r['system_id'])
        r['jumps_from_our_space'] = jumps.get(sid)
        r['claim_cost_estimate'] = claim_cost_estimate(s, sid, jumps.get(sid), r['owner_id'] in {int(x) for x in attacked})
        r['claim_system'] = {'system_id': r['system_id'], 'dry_run': True}
    rows.sort(key=lambda r: (r['claim_cost_estimate'] if r['claim_cost_estimate'] is not None else 10 ** 6, r['system_id']))
    out['occupied_unclaimed'] = rows
    out['occupied_unclaimed_note'] = (
        'enemy systems we occupy with no claim of ours: a status-quo peace gives back every one of them (only occupied systems '
        'we claim change hands). claim_cost_estimate is an ESTIMATE from the defines before modifiers (country_claim_influence_cost_mult, '
        'rival discount; the distance term counts jumps from our nearest owned system, TODO(RE); no offensive-war x2: '
        'Furud 2461 estimate 175, the game charged 180); the game charges what its system view shows. '
        'claim_system {system_id, dry_run:true} first, then without dry_run (it reports influence_spent)')
    out['influence'] = infl
    if infl is None:
        return
    today = _date_days(s.date)
    for r in rows:
        k, cost = str(r['system_id']), r['claim_cost_estimate']
        if cost is None or infl < cost:
            continue
        a = old.get(k)
        if a and a != s.date and today - _date_days(a) < WAR_MAP_CLAIM_REALERT_DAYS:
            new_mem['claim_affordable_alerted'][k] = a
            continue
        new_mem['claim_affordable_alerted'][k] = a if a == s.date else s.date
        out['alerts'].append(
            f"ALERT CLAIM AFFORDABLE {name(k)} (occupied, owner {r['owner']}, unclaimed): influence {infl:.0f} >= estimate "
            f"{cost} (an estimate before modifiers); a status-quo peace returns it unclaimed -> claim_system {{system_id:{k}, dry_run:true}}, "
            f"then without dry_run")


WAR_MAP_BOMBARD_STALL_DAYS = 30  # our warfleet orbits an enemy colony this long ...
WAR_MAP_BOMBARD_GAP_DAYS = 15  # ... and the planet's last_bombardment is older than this (or never): bombard stalled


def _war_map_bombard_stalled(s, out, new_mem, mine, me, name, cname, country):
    """Minister 2459: a warfleet sat in orbit of an enemy colony for months and nothing said the bombardment was not
    happening. out['bombard_stalled']: our warfleets orbiting an enemy colony >= WAR_MAP_BOMBARD_STALL_DAYS (in that system
    since, memory pos_since) whose planet has no bombardment within WAR_MAP_BOMBARD_GAP_DAYS (planet.last_bombardment), with
    what the save shows next to it: the fleet in combat, a hostile starbase in the system, fleet_stance, the empire's
    orbital_bombardment policy. Which of these stops a bombardment is not verified (TODO(RE)); not an alert."""
    from . import actions_alerts, actions_fleets
    from .localisation import render
    enemies = {str(x) for x in actions_fleets._at_war_with(s)} - {me}
    if not enemies:
        return
    P = (s._section('planets') or {}).get('planet') or {}
    pos = new_mem.get('pos_since') or {}
    today = _date_days(s.date)
    pol = next((x.get('selected') for x in _as_list_any((country or {}).get('active_policies'))
                if isinstance(x, dict) and x.get('policy') == 'orbital_bombardment'), None)
    starbase_at = {str(t['system_id']) for t in out.get('threats') or [] if t.get('kind') == 'starbase'}
    rows = []
    for m in mine:
        orb = (m['f'].get('movement_manager') or {}).get('orbit') or {}
        pid = (orb.get('orbitable') or {}).get('planet') if isinstance(orb, dict) else None
        p = P.get(str(pid)) if pid is not None else None
        if not isinstance(p, dict) or str(p.get('owner')) not in enemies or p.get('colony') is None:
            continue
        since = str(pos.get(m['id']) or '').partition('|')[2]
        if not since or today - _date_days(since) < WAR_MAP_BOMBARD_STALL_DAYS:
            continue
        last = str(p.get('last_bombardment') or '')
        last = None if not last or last.startswith('0.') else last
        if last and today - _date_days(last) <= WAR_MAP_BOMBARD_GAP_DAYS:
            continue
        sid = m['at']
        rows.append({'fleet_id': int(m['id']), 'name': m['name'], 'planet_id': int(pid), 'planet': render(p.get('name')) or str(pid),
                     'owner': cname(p.get('owner')), 'system': name(sid), 'in_system_since': since, 'last_bombardment': last,
                     'orbital_devastation': round(_f_float(p.get('orbital_devastation')), 1), 'in_combat': bool(m.get('combat')),
                     'hostile_starbase_in_system': str(sid) in starbase_at,
                     'fleet_stance': m['f'].get('fleet_stance') or 'passive', 'policy_orbital_bombardment': pol,
                     'bombard_order': str(pid) in actions_alerts.bombard_order_planets(m['f'].get('current_order'))})
    if rows:
        out['bombard_stalled'] = rows
        out['bombard_stalled_note'] = (
            'our warfleets orbiting an enemy colony with no bombardment in the save for a while (planet.last_bombardment). '
            'bombard_order false is normal once the fleet is in orbit: the game turns the move into '
            'aggressive_stance_fleet_order, which bombarded in the 2662.11 dump; move_fleet onto the planet the fleet already '
            'orbits gives no new order and did not restart a stopped bombardment (minister 2667.07), move_fleet now refuses it. '
            'Why a bombardment stops is not known (TODO(RE)); a ground battle alone does not stop it (2667.08.01). '
            'Shown next to it, not verified as the cause: in_combat, hostile_starbase_in_system, fleet_stance, the empire '
            'policy. bombardment_status for the policy and the stances; set_fleet_stance / set_policy to change them')


WAR_MAP_NOT_BOMBARDING_REALERT_DAYS = 30


def _last_bombardment_text(last) -> str:
    """planet.last_bombardment for alert text: 'never' for missing / 0.01.01."""
    last = str(last or '')
    return 'never' if not last or last.startswith('0.') else last


def _war_map_not_bombarding(s, out, new_mem, mem, mine, holds, pos, name):
    """ALERT NOT BOMBARDING (minister 2461: a fleet fleet_hold-ed "bombarding" sat at the system's star and bombarded
    nothing - a fleet bombards the planet it orbits, as in _war_map_bombard_stalled / bombardment_status). Our warfleet,
    not in transit / combat, in a system with a colony of an empire we are at war with (not controlled by us), not orbiting
    one of those colonies, and either fleet_hold-ed with a reason that mentions bombard, or (no hold) in that system for
    WAR_MAP_IDLE_ABROAD_DAYS (memory pos_since). A hold for another reason is left alone. The same fleet in the same system
    is alerted again after WAR_MAP_NOT_BOMBARDING_REALERT_DAYS (memory not_bombarding_alerted)."""
    from . import actions_alerts, actions_fleets
    from .localisation import render
    me = str(s.player_country_id())
    enemies = {str(x) for x in actions_fleets._at_war_with(s)} - {me}
    old = dict(mem.get('not_bombarding_alerted') or {})
    keep = {}
    if not enemies:
        new_mem['not_bombarding_alerted'] = keep
        return
    P = (s._section('planets') or {}).get('planet') or {}
    colonies = {}  # system id -> [(planet id, planet)] enemy colonies there, held by an enemy
    third = {}  # system id -> [(planet id, planet, holder id)] enemy colonies an ally / neutral occupies: not bombardable
    for pid, p in P.items():
        if not (isinstance(p, dict) and p.get('colony') is not None and str(p.get('owner')) in enemies):
            continue
        ctrl = str(p.get('controller', p.get('owner')))
        sysid = str((p.get('coordinate') or {}).get('origin'))
        if ctrl in enemies:
            colonies.setdefault(sysid, []).append((str(pid), p))
        elif ctrl not in (me, 'None'):  # minister 2667.11: Gozam II, held by the League of Tendor, was the suggested target
            third.setdefault(sysid, []).append((str(pid), p, ctrl))
    today = _date_days(s.date)
    live_bases = {}  # system id -> live hostile starbases, filled lazily
    for m in mine:
        f, sid = m['f'], m.get('at')
        if not sid or str(sid) not in colonies or m.get('combat') or _fleet_in_transit(f) or m.get('dest') not in (None, sid):
            continue
        orb = (f.get('movement_manager') or {}).get('orbit') or {}
        opid = (orb.get('orbitable') or {}).get('planet') if isinstance(orb, dict) else None
        here = sorted(colonies[str(sid)], key=lambda x: int(x[0]) if x[0].isdigit() else 0)
        # minister 2468 / 2662.09: in orbit of the colony counts as bombarding with an orbit_planet_order on it, or when the
        # planet's last_bombardment is fresh (the game turns the orbit order into aggressive_stance_fleet_order in orbit)
        if actions_alerts.fleet_bombards(f, P, s.date) & {pid for pid, _ in here}:
            continue
        hold = holds.get(m['id'])
        since = str(pos.get(m['id']) or '').partition('|')[2] or None
        days = today - _date_days(since) if since else None
        if hold:
            if 'bombard' not in str(hold.get('reason') or '').lower():
                continue
            why = f"fleet_hold says \"{hold.get('reason')}\""
        elif days is not None and days >= WAR_MAP_IDLE_ABROAD_DAYS:
            why = f"in the system since {since} ({days} days)"
        else:
            continue
        key = f"{m['id']}@{sid}"
        a = old.get(key)
        if a and a != s.date and today - _date_days(a) < WAR_MAP_NOT_BOMBARDING_REALERT_DAYS:
            keep[key] = a
            continue
        keep[key] = s.date
        pid, p = here[0]
        op = P.get(str(opid)) if opid is not None else None
        where = ('orbiting the star, not a planet' if opid is None
                 else f"in orbit of {render((op or {}).get('name')) or opid}, last bombardment "
                      f"{_last_bombardment_text((op or {}).get('last_bombardment'))}"
                 if str(opid) in {x for x, _ in here}
                 else f"orbiting {render((op or {}).get('name')) or opid}, not an enemy colony")
        others = ', '.join(f"{render(q.get('name')) or x}({x})" for x, q in here[1:])
        more = f" (other enemy colonies here: {others})" if others else ''
        if third.get(str(sid)):
            names = s.countries()
            more += ' (not suggested, held by a country not at war with us: ' + ', '.join(
                f"{render(q.get('name')) or x}({x}) by {render((names.get(c) or {}).get('name')) or c}"
                for x, q, c in third[str(sid)]) + ')'
        # minister 2666.02: this alert told a fleet to leave the star for a colony while STARBASE NOT ENGAGED told it to
        # stay on the star - name the conflict, the fleet has one job at a time
        if str(sid) not in live_bases:
            live_bases[str(sid)] = _live_hostile_starbases(s, {str(sid)}).get(str(sid)) or []
        sb = (live_bases[str(sid)] or [None])[0]
        clash = (f"; NOTE {sb['country']} starbase {sb['fleet_id']} here is not disabled - fighting it means the station's "
                 f"orbit body {sb.get('orbit_planet')} (HOSTILE STARBASE NOT ENGAGED), bombarding means leaving it: pick one "
                 f"job for this fleet") if sb else ''
        out['alerts'].append(
            f"ALERT NOT BOMBARDING {m['id']} {m['name']} at {name(sid)}: {where} - move_fleet {{fleet_id:{m['id']}, "
            f"planet_id:{pid}}} ({render(p.get('name')) or pid}){more}; {why}{clash}")
    new_mem['not_bombarding_alerted'] = keep


WAR_MAP_STARBASE_IDLE_DAYS = 10
WAR_MAP_STARBASE_IDLE_REALERT_DAYS = 30


def _war_map_starbase_not_engaged(s, out, new_mem, mem, mine, name):
    """ALERT HOSTILE STARBASE NOT ENGAGED (minister 2665.08: 1st / 2nd / 3rd Fleet, aggressive, sat in Gozam 554 beside the
    NEX citadel at 80000/80000 for months with no combat; the citadel's system saw combat only while a NEX warship was
    there). Our warfleet, not in transit / combat, in a system with a hostile armed starbase that is not disabled
    (_hostile_starbases: visible, controller hostile to us), for >= WAR_MAP_STARBASE_IDLE_DAYS counted from the later of
    the day war_map first saw it in the system (memory pos_since) and its ships' last_combat_activity. Alerted again
    after WAR_MAP_STARBASE_IDLE_REALERT_DAYS (memory starbase_idle_alerted). Why an aggressive fleet does not engage a
    lone starbase it sits beside is not known (TODO(RE)). Moving toward the station's orbit body opened contact once
    (minister 2665.12: 2nd Fleet ordered to planet 5890 fought the citadel while still moving inside the system) but did
    not the next time (2666.03: 1st Fleet moved onto the star, no combat), and a fleet parked at that body stopped firing
    (2666.02). Dump 2666.04: no weapon of ours aimed at the station, all held destroyed / elsewhere targets (stale
    targeting, see starbase_engagement). So the move is suggested as something to try (not reliable), with
    starbase_engagement to see what the weapons aim at."""
    from . import actions_combat
    old = dict(mem.get('starbase_idle_alerted') or {})
    keep = {}
    pos = new_mem.get('pos_since') or {}
    here = {str(m['at']) for m in mine if m.get('at')}
    bases = _live_hostile_starbases(s, here)
    P = (s._section('planets') or {}).get('planet') or {}
    today = _date_days(s.date)
    for m in mine:
        sid = str(m.get('at') or '')
        if sid not in bases or m.get('combat') or _fleet_in_transit(m['f']) or m.get('dest') not in (None, m.get('at')):
            continue
        since = str(pos.get(m['id']) or '').partition('|')[2] or None
        last = actions_combat.ships_last_combat(s, m['id'])
        ref = max((d for d in (since, last) if d), key=_date_days, default=None)
        if ref is None or today - _date_days(ref) < WAR_MAP_STARBASE_IDLE_DAYS:
            continue
        key = f"{m['id']}@{sid}"
        a = old.get(key)
        if a and a != s.date and today - _date_days(a) < WAR_MAP_STARBASE_IDLE_REALERT_DAYS:
            keep[key] = a
            continue
        keep[key] = s.date
        b = bases[sid][0]
        bop = b.get('orbit_planet')
        if bop is not None and str(_fleet_orbit_planet(m['f'])) == str(bop):
            other = _other_body(P, sid, bop)
            todo = (f"it is already on the station's orbit body {bop}: a parked fleet stopped firing again (2666.02) - move it "
                    f"to another body (move_fleet {{fleet_id:{m['id']}, planet_id:{other if other else '<another body here>'}}}) "
                    f"and back to {bop} to reopen contact (not verified)")
        else:
            move = (f"move_fleet {{fleet_id:{m['id']}, planet_id:{bop}}} (the body the station orbits)"
                    if bop is not None else 'move_fleet onto the station')
            todo = (f"try {move}: moving in opened contact once (2665.12) and failed once (2666.03), not reliable; a fleet "
                    f"parked there stopped firing (2666.02), so this alert comes back after {WAR_MAP_STARBASE_IDLE_DAYS} quiet days")
        out['alerts'].append(
            f"ALERT HOSTILE STARBASE NOT ENGAGED {m['id']} {m['name']} at {name(sid)}: {b['country']} starbase "
            f"{b['fleet_id']} ({b.get('level') or '?'}, power {b['power']}) is here and not disabled, no combat for "
            f"{today - _date_days(ref)} days (in system since {since or '?'}, last ship combat {last or 'none'}); an aggressive "
            f"stance alone does not start this fight - {todo}; run_action starbase_engagement {{system_id:{sid}}} shows what "
            f"our weapons aim at and whether they fire (call it again a few days later)")
    new_mem['starbase_idle_alerted'] = keep


def _fleet_orbit_planet(f):
    orb = ((f or {}).get('movement_manager') or {}).get('orbit') or {}
    return (orb.get('orbitable') or {}).get('planet') if isinstance(orb, dict) else None


def _other_body(P, sid, not_pid):
    """Lowest-id planet in system sid other than not_pid (for a move-away-and-back), or None."""
    ids = [int(pid) for pid, p in P.items() if isinstance(p, dict) and str(pid).isdigit() and str(pid) != str(not_pid)
           and str((p.get('coordinate') or {}).get('origin')) == str(sid)]
    return min(ids) if ids else None


def _live_hostile_starbases(s, systems):
    """{system id: [hostile armed starbase not disabled, with orbit_planet]} for the given systems (_hostile_starbases)."""
    bases = {}
    if not systems:
        return bases
    S = s._section('ships') or {}
    F = s._section('fleet') or {}
    for h in _hostile_starbases(s, systems):
        sf = F.get(str(h['fleet_id'])) or {}
        st = [S.get(str(x)) for x in _as_list_any(sf.get('ships'))]
        if any(isinstance(x, dict) and x.get('disabled') == 'yes' for x in st):
            continue
        bases.setdefault(str(h['system_id']), []).append({**h, 'orbit_planet': _fleet_orbit_planet(sf)})
    return bases


WAR_MAP_LANDING_STALL_DAYS = 5
WAR_MAP_LANDING_STALL_REALERT_DAYS = 10


def _war_map_landing_stalled(s, out, new_mem, mem, name, country, F):
    """ALERT LANDING STALLED (minister 2470.04: TF22 reached Euterpe 03.30 with a land_armies_order queued behind its orbit
    and did not land for 12 days; re-issuing land_armies landed it). Our transport, not in transit / moving / in combat,
    with a land_armies_order (current or queued) on planet X in the system it is in, X neither owned nor controlled by us,
    no ground battle on X (ground_combat_status), for >= WAR_MAP_LANDING_STALL_DAYS since war_map first saw it so (memory
    landing_wait_since, "planet|date"; the arrival date path.date is only shown: a fleet that sat here before the order
    was given would alert at once). Alerted again after WAR_MAP_LANDING_STALL_REALERT_DAYS (memory
    landing_stalled_alerted). Why the game sits on the order is not known (TODO(RE))."""
    from .localisation import render
    me = str(s.player_country_id())
    wait_old, old = dict(mem.get('landing_wait_since') or {}), dict(mem.get('landing_stalled_alerted') or {})
    wait, keep = {}, {}
    new_mem['landing_wait_since'], new_mem['landing_stalled_alerted'] = wait, keep
    P = (s._section('planets') or {}).get('planet') or {}
    today = _date_days(s.date)
    battles = None
    kinds = ('land_armies_order',)
    for ref in _as_list_any(((country or {}).get('fleets_manager') or {}).get('owned_fleets')):
        fid = str(ref.get('fleet')) if isinstance(ref, dict) else None
        f = F.get(fid) if fid else None
        if not isinstance(f, dict) or f.get('ship_class') != 'shipclass_transport':
            continue
        at = _fleet_at(f)
        if not at or _fleet_in_transit(f) or _fleet_dest(f) not in (None, at) or _fleet_in_combat(f, F):
            continue
        cur = _planet_order_targets(f.get('current_order'), kinds)
        queued = _planet_order_targets(f.get('order'), kinds) - cur
        for pid in sorted(cur | queued, key=lambda x: int(x) if x.isdigit() else 0):
            p = P.get(pid)
            if not isinstance(p, dict) or str((p.get('coordinate') or {}).get('origin')) != str(at):
                continue
            if me in (str(p.get('owner')), str(p.get('controller', p.get('owner')))):
                continue
            if battles is None:
                battles = {str(b.get('planet_id')) for b in ground_combat_status(s)}
            if pid in battles:
                continue
            seen_pid, _, seen = str(wait_old.get(fid, '')).partition('|')
            since = seen if seen_pid == pid and seen else s.date
            wait[fid] = f"{pid}|{since}"
            days = today - _date_days(since)
            if days < WAR_MAP_LANDING_STALL_DAYS:
                break
            key = f"{fid}>{pid}"
            a = old.get(key)
            if a and a != s.date and today - _date_days(a) < WAR_MAP_LANDING_STALL_REALERT_DAYS:
                keep[key] = a
                break
            keep[key] = s.date
            arr = ((f.get('movement_manager') or {}).get('path') or {}).get('date')
            arr_s = f", arrived {arr}" if arr and _date_days(arr) <= today else ''
            state = ('active' if pid in cur
                     else f"queued behind {_fleet_order(f)[0] or 'another order'}")
            out['alerts'].append(
                f"ALERT LANDING STALLED {fid} {render(f.get('name')) or fid} at {name(at)}: land_armies_order on "
                f"{render(p.get('name')) or pid} {pid} {state}, waiting since {since} ({days} days{arr_s}), no ground "
                f"battle - re-issue land_armies {{fleet_id:{fid}, planet_id:{pid}}}")
            break  # one planet per transport


WAR_MAP_CONSTRUCTOR_IDLE_DAYS = 30


def _war_map_idle_constructors(s, out, new_mem, mem, name, country, F):
    """Minister 2459: in wartime war_loop runs instead of the tick, whose IDLE civil ships line then is never seen; six
    constructors sat idle for months. out['idle_constructors']: our constructors in one system with no order (or automated
    with no target: automate_fleet_order without a sub-order) for >= WAR_MAP_CONSTRUCTOR_IDLE_DAYS (memory
    constructor_idle_since, "system|date"). Missing in action and in-transit ships are left out. Not an alert."""
    from .gamestate import missing_in_action
    from .localisation import render
    old = dict(mem.get('constructor_idle_since') or {})
    keep, rows = {}, []
    today = _date_days(s.date)
    for ref in _as_list_any(((country or {}).get('fleets_manager') or {}).get('owned_fleets')):
        fid = str(ref.get('fleet')) if isinstance(ref, dict) else None
        f = F.get(fid) if fid else None
        if not isinstance(f, dict) or f.get('ship_class') != 'shipclass_constructor' or missing_in_action(f):
            continue
        at = _fleet_at(f)
        if not at or _fleet_in_transit(f) or _fleet_dest(f) not in (None, at):
            continue
        order, sub = _fleet_order(f)
        automated = order == 'automate_fleet_order'
        if not (_fleet_order_kind(order) == 'idle' or (automated and not sub)):
            continue
        key = f"{at}|"
        since = old[fid] if str(old.get(fid, '')).startswith(key) else key + s.date
        keep[fid] = since
        d = since.partition('|')[2]
        if today - _date_days(d) >= WAR_MAP_CONSTRUCTOR_IDLE_DAYS:
            rows.append({'fleet_id': int(fid), 'name': render(f.get('name')) or fid, 'at': name(at), 'idle_since': d,
                         'automated_no_target': automated})
    new_mem['constructor_idle_since'] = keep
    if rows:
        out['idle_constructors'] = sorted(rows, key=lambda r: (r['idle_since'], r['fleet_id']))


def fleet_positions(s, mine: list, mem: dict) -> tuple[dict, dict]:
    """(pos_since, quiet_since) for our fleets: {fid: "system|date"} since the fleet is in that system / in it with no real
    order (_fleet_order_kind 'idle', not moving, not fighting). A fleet in transit has no system. Same snapshot date: same answer."""
    pos_old, quiet_old = dict(mem.get('pos_since') or {}), dict(mem.get('quiet_since') or {})
    pos, quiet = {}, {}
    for m in mine:
        f = m['f']
        if _fleet_in_transit(f) or not m.get('at'):
            continue
        key = f"{m['at']}|"
        pos[m['id']] = pos_old[m['id']] if str(pos_old.get(m['id'], '')).startswith(key) else key + s.date
        moving = m.get('dest') not in (None, m['at'])
        if not moving and not m.get('combat') and _fleet_order_kind(_fleet_order(f)[0]) == 'idle':
            quiet[m['id']] = quiet_old[m['id']] if str(quiet_old.get(m['id'], '')).startswith(key) else key + s.date
    return pos, quiet


def _war_map_hostile_near(s, out, new_mem, mem, mine, near, held_sys, by_fleet, nbrs, name, days_between):
    """ALERT HOSTILE NEAR (minister 2459: Werewolf 5.9k at Almach, 1 jump from our occupied Navi, never surfaced): a visible
    hostile warfleet >= WAR_MAP_NEAR_MIN_POWER next to our territory, in / next to a system we hold, or next to a fleet of
    ours (in our own territory war_guard (b) alerts); a hostile
    transport in / next to a system with a planet we hold. Not when its system's assignment is already 'answered'. The same
    hostile fleet in the same system is alerted again only after WAR_MAP_IDLE_REALERT_DAYS (memory hostile_near_alerted)."""
    status = {str(a['system_id']): a for a in out['assignments']}
    planets = _planets_held_systems(s)
    planet_near = set(planets) | {b for p in planets for b in nbrs(p)}
    done = dict(mem.get('hostile_near_alerted') or {})
    by_id = {m['id']: m for m in mine}
    keep = {}
    for r in out['threats']:
        sid, fid = str(r['system_id']), str(r['fleet_id'])
        if r['kind'] == 'military':  # in our own territory war_guard (b) alerts already
            own = near.get(sid) == 0 and sid not in held_sys
            close = not own and r['power'] >= WAR_MAP_NEAR_MIN_POWER and (near.get(sid, 99) <= 1 or sid in by_fleet)
        else:
            close = sid in planet_near
        if not close:
            continue
        key = f"{fid}>{sid}"
        keep[key] = done.get(key, s.date)
        a = status.get(sid) or {}
        if a.get('status') == 'answered':
            continue
        prev = done.get(key)
        if prev and prev != s.date and (days_between(prev, s.date) or 0) < WAR_MAP_IDLE_REALERT_DAYS:
            continue
        keep[key] = s.date
        local = {sid} | nbrs(sid)
        here = [m for m in mine if m['at'] in local]
        ours_p = round(sum(m['power'] for m in here))
        what = ('our territory' if near.get(sid) == 0 and sid not in held_sys else 'a system we hold' if sid in held_sys
                else '1 jump from our territory / holdings' if near.get(sid) == 1 else None)
        fl = sorted(by_fleet.get(sid) or ())
        where = ', '.join(x for x in (what, ('next to our fleet(s) ' + ', '.join(
            f"{x} {by_id[x]['name']}" if x in by_id else x for x in fl)) if fl else None) if x)
        if r['kind'] == 'transport':
            hp = [p for p in planets if p in local]
            body = (f"hostile transport {r['name']} {fid} ({r['country']}) at {name(sid)} next to planet(s) we hold in "
                    f"{', '.join(name(p) for p in hp)}: invasion risk - get a warfleet there or the transport intercepted")
        else:
            cmp_ = ('stronger' if ours_p > r['power'] else 'weaker' if ours_p else 'none')
            body = (f"hostile fleet {r['name']} {fid} ({r['country']}, {r['power']}) at {name(sid)} - {where}; our fleets "
                    f"within 1 jump: {ours_p} ({cmp_})")
        plan = a.get('status')
        if plan in ('send', 'combine'):
            body += f"; war_map plan: {plan} " + ', '.join(f"{o['fleet_id']} {o['name']}" for o in a.get('fleets') or [])
        elif plan:
            body += f"; war_map plan: {plan}"
        out['alerts'].append('ALERT HOSTILE NEAR ' + body)
    new_mem['hostile_near_alerted'] = keep


def _war_map_idle_fleets(s, out, new_mem, mem, mine, dist, holder, near_alerted, me, owners, hostile, docks, cname, holds, name,
                         pos=None, quiet=None):
    """ALERT IDLE FLEET lines (emperor 2459.04.08), see WAR_MAP_FLEET_IDLE_DAYS. Memory: pos_since / quiet_since /
    idle_fleet_alerted. Each line says the next order: attack the nearest no-stronger hostile warfleet, else join the nearest
    fleet of ours, else go to the nearest dock. pos / quiet: fleet_positions of this run (war_map_of passes the ones its strong
    entries' idle_since came from, so both say the same date). Federation fleets are alerted too (minister 2461: Tsunami
    251661517, a federation fleet we command, sat 29 days abroad unalerted); their join hint names a federation fleet only."""
    from . import actions_combat
    if pos is None or quiet is None:
        pos, quiet = fleet_positions(s, mine, mem)
    new_mem['pos_since'], new_mem['quiet_since'] = pos, quiet
    alerted_old = dict(mem.get('idle_fleet_alerted') or {})
    alerted = {}

    def since(v):
        d = str(v or '').partition('|')[2]
        return (d, max(0, _date_days(s.date) - _date_days(d))) if d else (None, None)
    P = (s._section('planets') or {}).get('planet') or {}
    hostile_planet = {str((p.get('coordinate') or {}).get('origin')) for p in P.values()
                      if isinstance(p, dict) and str(p.get('controller', p.get('owner'))) in hostile}
    threats = [r for r in out['threats'] if r['kind'] == 'military']
    enemy_held = None  # system id -> holder, systems known to us held by an empire we are at war with (lazy)
    for m in mine:
        fid, f = m['id'], m['f']
        if fid in holds or m['combat'] or fid in near_alerted or not m.get('at'):
            continue
        if holder.get(fid) == m['at']:  # sits at the threat war_map gives it
            continue
        order, sub = _fleet_order(f)
        kind = _fleet_order_kind(order)
        q_from, q_days = since(quiet.get(fid))
        p_from, p_days = since(pos.get(fid))
        abroad = owners.get(m['at']) != me
        why = None
        if (kind == 'follow' and sub is None and not _fleet_in_transit(f) and not m['stuck'] and not m['stall']
                and p_days is not None and p_days >= WAR_MAP_FOLLOW_STALL_DAYS):
            why = ('follow', f"on {order} with no sub-order and has not left since {p_from} ({p_days} days)")
        elif q_days is not None and not m['leashed']:
            if abroad and q_days >= WAR_MAP_IDLE_ABROAD_DAYS:
                o = owners.get(m['at'])
                where = "unclaimed space" if not o else f"territory of {cname(o)}"
                why = ('abroad', f"idle in {where} since {q_from} ({q_days} days)")
            elif q_days >= WAR_MAP_FLEET_IDLE_DAYS:
                why = ('idle', f"idle since {q_from} ({q_days} days)")
        if not why:
            continue
        akey = f"{fid}>{why[0]}@{m['at']}"
        a = alerted_old.get(akey)
        if a and a != s.date and _date_days(s.date) - _date_days(a) < WAR_MAP_FLEET_IDLE_REALERT_DAYS:
            alerted[akey] = a
            continue
        alerted[akey] = a if a == s.date else s.date
        d = dist.get(fid) or {}
        hint = None
        if why[0] == 'follow':
            od = (f.get('current_order') or {}).get(order) or {}  # dump 2459: follow_order = { fleet=<target> coordinate ... }
            tf = od.get('fleet') if isinstance(od, dict) else None
            tf = str(tf) if tf is not None and str(tf) != '4294967295' else None
            seen_t = {str(r['fleet_id']): str(r['system_id']) for r in out['threats']}  # fog: only a target we can see
            tsid = seen_t.get(tf) or next((x['at'] for x in mine if x['id'] == tf), None) if tf else None
            if tsid and tsid != m['at']:
                hint = f"move_fleet {{fleet_id:{fid}, system_id:{tsid}}} (where its target {tf} is), then attack_fleet again"
        if not hint and fid in holder:
            hint = f"move_fleet {{fleet_id:{fid}, system_id:{holder[fid]}}} (its war_map assignment {name(holder[fid])})"
        if not hint:
            t = min((r for r in threats if r['power'] <= m['power'] and d.get(str(r['system_id'])) is not None
                     and d[str(r['system_id'])] <= WAR_MAP_MAX_JUMPS),
                    key=lambda r: (d[str(r['system_id'])], -r['power']), default=None)
            if t:
                hint = (f"attack_fleet {{fleet_id:{fid}, target_fleet_id:{t['fleet_id']}}} ({t['name']} {t['country']} "
                        f"{t['power']} at {t['system']}, {d[str(t['system_id'])]}j)")
        if not hint and abroad and (m['condition_pct'] is None or m['condition_pct'] >= WAR_MAP_DAMAGED_PCT):
            # Minister 2459: a strong fleet idle in enemy space got "join a fleet of ours" when the next enemy system was
            # next door. Nearest system held by an empire at war with us that we know of (explored / in sight).
            if enemy_held is None:
                enemy_held = _war_map_enemy_held(s, me)
            t = min((sid for sid in enemy_held if sid != m['at'] and d.get(sid) is not None and d[sid] <= WAR_MAP_MAX_JUMPS),
                    key=lambda sid: (d[sid], int(sid)), default=None)
            if t:
                hint = (f"move_fleet {{fleet_id:{fid}, system_id:{t}}} (next target {name(t)}, held by {cname(enemy_held[t])}, "
                        f"{d[t]}j; enemy_targets {{fleet_id:{fid}}} ranks more)")
        if not hint:
            # the game refuses a mixed own / federation merge (minister 2454): join a fleet of the same kind
            o = min((x for x in mine if x['id'] != fid and x['fed'] == m['fed'] and x.get('at') and d.get(x['at']) is not None),
                    key=lambda x: (d[x['at']], -x['power']), default=None)
            if o:
                hint = (f"move_fleet {{fleet_id:{fid}, system_id:{o['at']}}} then merge_fleets {{fleet_ids:[{o['id']}, {fid}]}} "
                        f"({o['name']} {round(o['power'])} at {name(o['at'])}, {d[o['at']]}j)")
        if not hint:
            docks = actions_combat._starbase_docks(s) if docks is None else docks
            dk = min((sid for sid, v in docks.items() if v.get('can_repair') and d.get(str(sid)) is not None),
                     key=lambda sid: d[str(sid)], default=None)
            if dk is not None and m['condition_pct'] is not None and m['condition_pct'] < WAR_MAP_REPAIR_PCT:
                hint = f"send_to_repair {{fleet_id:{fid}}} (nearest dock {name(dk)}, {d[str(dk)]}j)"
            elif dk is not None:
                hint = f"move_fleet {{fleet_id:{fid}, system_id:{dk}}} (nearest dock of ours, {d[str(dk)]}j)"
        hint = hint or 'give it an order (no target, fleet or dock of ours in reach)'
        note = ' (hostile planet here: if bombarding for an invasion, fleet_hold it)' if m['at'] in hostile_planet else ''
        out['alerts'].append(
            f"ALERT IDLE FLEET {fid} {m['name']} ({round(m['power'])}"
            f"{', ' + str(m['condition_pct']) + '%' if m['condition_pct'] is not None else ''}) at {name(m['at'])}"
            f"{' [abroad]' if abroad else ''}{' [federation]' if m['fed'] else ''}, game order {order or 'none'}: "
            f"{why[1]}{note} -> {hint}; "
            f"or fleet_hold {{fleet_id:{fid}, reason, until_date}} if it is there on purpose")
    new_mem['idle_fleet_alerted'] = {k: v for k, v in alerted.items() if k.partition('>')[0] in pos}


def _war_map_enemy_held(s, me: str) -> dict:
    """{system id: holder id} for systems held (controller) by an empire at war with us that we know of (explored / visited /
    in sight): the next-target hint of ALERT IDLE FLEET. Fog as in enemy_targets."""
    from . import actions_combat, actions_fleets
    at_war = actions_fleets._at_war_with(s) - {me}
    if not at_war:
        return {}
    known = set(map(str, s.known_system_ids())) | set(map(str, actions_combat._vision(s)))
    return {str(sid): str(c) for sid, c in _system_controllers(s).items() if str(c) in at_war and str(sid) in known}


def _war_map_reassign(s, assignments: list, mine: list, dist: dict, holder: dict, ours: set, need_of) -> None:
    """In place: an 'outmatched' / 'no_free_fleet' threat in our territory takes fleets committed to another threat when
    that one is WAR_MAP_REASSIGN_SMALLER x smaller, or the fleet is WAR_MAP_REASSIGN_FARTHER x farther from it than from
    this one (nearest first, until the 1.5x margin is met; nothing moves when even then it is not met). The fleet leaves
    the other assignment, which turns 'outmatched' when what is left no longer wins. Status 'reassign', with
    reassigned_from per fleet (minister 2450.06, Peudeanus)."""
    by_sid = {str(a['system_id']): a for a in assignments}
    info = {m['id']: m for m in mine}
    for a in assignments:
        sid = str(a['system_id'])
        if a['status'] not in ('outmatched', 'no_free_fleet') or sid not in ours:
            continue
        need, have = need_of(a), a['our_power']
        cands = []
        for fid, other in holder.items():
            m, o = info.get(fid), by_sid.get(other)
            if (other == sid or not m or o is None or o['status'] == 'reassign' or m['leashed'] or m['combat'] or not m['at']
                    or m.get('stuck')):
                continue
            here, there = dist[fid].get(sid), dist[fid].get(other)
            if here is None or here > WAR_MAP_MAX_JUMPS or (m['condition_pct'] or 100) < WAR_MAP_DAMAGED_PCT:
                continue
            smaller = o['hostile_power'] * WAR_MAP_REASSIGN_SMALLER <= a['hostile_power']
            farther = there is not None and there >= WAR_MAP_REASSIGN_FARTHER * max(here, 1)
            if smaller or farther:
                cands.append((here, -m['power'], fid, other, there, 'smaller' if smaller else 'farther'))
        take, tot = [], have
        for c in sorted(cands):
            if tot >= need:
                break
            take.append(c)
            tot += info[c[2]]['power']
        if tot < need or not take:
            continue
        a['reassigned_from'] = []
        for here, _, fid, other, there, why in take:
            m, o = info[fid], by_sid[other]
            o['fleets'] = [x for x in o['fleets'] if str(x['fleet_id']) != fid]
            o['move_fleet'] = [x for x in o['move_fleet'] if str(x['fleet_id']) != fid]
            o['our_power'] = round(sum(x['power'] for x in o['fleets']))
            if o.get('rally'):
                for st in o['rally']['then']:
                    if st.get('action') == 'merge_fleets':
                        st['fleet_ids'] = [x for x in st['fleet_ids'] if str(x) != fid]
                o['rally']['then'] = [st for st in o['rally']['then']
                                      if st.get('action') != 'merge_fleets' or len(st['fleet_ids']) > 1]
            o.setdefault('released', []).append({'fleet_id': int(fid), 'to_system_id': a['system_id'], 'to_system': a['system']})
            if o['status'] in ('answered', 'send', 'combine') and o['our_power'] < need_of(o):
                o['status'] = 'outmatched'
                o.pop('rally', None)
                o['note'] = (f"fleet(s) {', '.join(str(x['fleet_id']) for x in o['released'])} reassigned to "
                             f"{a['system']}({a['system_id']}); what is left ({o['our_power']}) < {round(need_of(o))}")
            holder[fid] = sid
            a['fleets'].append({'fleet_id': int(fid), 'name': m['name'], 'power': round(m['power']),
                                'at': s._system_name(m['at']) + f"({m['at']})", 'jumps': here,
                                'already_there_or_ordered': m['at'] == sid or m['dest'] == sid})
            if not (m['at'] == sid or m['dest'] == sid):
                a['move_fleet'].append({'fleet_id': int(fid), 'system_id': a['system_id']})
            a['reassigned_from'].append({'fleet_id': int(fid), 'from_system_id': o['system_id'], 'from_system': o['system'],
                                         'from_hostile_power': o['hostile_power'], 'jumps_there': there, 'jumps_here': here,
                                         'why': f"{why}: {o['hostile_power']} power {there} jumps away vs "
                                                f"{a['hostile_power']} here {here} jumps away"})
        a['status'], a['our_power'] = 'reassign', round(tot)
        a.pop('note', None)
        spread = [x['jumps'] for x in a['fleets'] if not x['already_there_or_ordered'] and x['jumps'] is not None]
        if len(spread) > 1 and max(spread) - min(spread) > 2:
            a['note'] = 'the fleets arrive at different times: consider merging them on the way'


def _war_map_rally(G, target: str, pick: list, dist: dict, threat_systems: set, held_by_hostile: set, ours: set):
    """Gathering system for a 'combine' group: <= 2 jumps from the target, not the target, no visible hostile group in it,
    not held by a hostile; minimises the latest arrival (max jumps over the picked fleets), then prefers our own territory,
    then nearness to the target. (system, jumps to target), or (None, None) when no system is reachable by every picked fleet."""
    near = _jumps_from(G, target)
    best = None
    for sid, d in near.items():
        sid = str(sid)
        if sid == target or d > 2 or sid in threat_systems or sid in held_by_hostile:
            continue
        legs = [dist[m['id']].get(sid) for m in pick]
        if any(x is None for x in legs):
            continue
        key = (max(legs), sid not in ours, d, sid)
        if best is None or key < best[0]:
            best = (key, sid)
    return (best[1], best[0][2]) if best else (None, None)


def war_map_lines(m: dict, limit: int = 10) -> list:
    """About ten lines for the prompt hook and war_loop: suggested orders first, then threats and what moved, then idle /
    stalled strong fleets."""
    if not m.get('at_war'):
        return []
    lines = [x.replace('ALERT ', '', 1) for x in m.get('alerts') or []]  # STUCK moves first
    if m.get('deficit_note'):
        lines.append(m['deficit_note'])
    for a in m.get('assignments') or []:
        where = f"{a['system']}({a['system_id']}) {'[ours]' if a['in_our_territory'] else '[near]'} hostile {a['hostile_power']}"
        where += f" +{a['transports']} transport(s)" if a['transports'] else ''
        fl = ', '.join(f"{x['fleet_id']}({x['power']}, {x['jumps']}j)" for x in a['fleets']) or 'none free'
        orders = ' '.join(f"move_fleet {{fleet_id:{o['fleet_id']}, system_id:{o['system_id']}}}" for o in a['move_fleet'])
        rally = a.get('rally')
        merges = [st['fleet_ids'] for st in (rally or {}).get('then', []) if st.get('action') == 'merge_fleets']
        then = (f"; then {' + '.join(f'merge_fleets {{fleet_ids:{ids}}}' for ids in merges) or 'together'} at "
                f"{rally['system']}({rally['system_id']}) and move_fleet to {a['system_id']}") if rally else ''
        if a['status'] == 'combine' and not rally:
            then = '; no safe rally within 2 jumps: they arrive one by one'
        far = f" FAR {a['far_jumps']}j" if a.get('far_jumps') else ''
        skip = [f"{x['fleet_id']} damaged {x['condition_pct']}%" for x in a.get('skipped_damaged') or []]
        skip += [f"{x['fleet_id']} {x['jumps']}j" for x in a.get('skipped_too_far') or []]
        skip += [f"{x['fleet_id']} stuck: {x['why']}" for x in a.get('skipped_stuck') or []]
        skip += [f"{x['fleet_id']} no route (since {x['since']})" for x in a.get('skipped_bad_route') or []]
        if skip and (a['status'] in ('combine', 'outmatched', 'no_free_fleet') or a.get('far_jumps')):
            then += f" (not picked: {', '.join(skip[:4])})"  # only where a skipped fleet would have changed the answer
        if a.get('slow_responders'):  # on the way but too late to count (always shown: it explains a SEND next to a heading fleet)
            then += ' (too slow: ' + ', '.join(f"{x['fleet_id']} arrives {x['arrives']} ({x['days']}d)"
                                               for x in a['slow_responders'][:3]) + ')'
        if a.get('reassigned_from'):
            then += ' (' + '; '.join(f"{x['fleet_id']} off {x['from_system']}({x['from_system_id']}) hostile "
                                     f"{x['from_hostile_power']}, {x['jumps_there']}j" for x in a['reassigned_from']) + ')'
        if a.get('released'):
            then += ' (gave ' + ', '.join(f"{x['fleet_id']} to {x['to_system']}({x['to_system_id']})" for x in a['released']) + ')'
        lines.append(f"{a['status'].upper()}{far} {where}: {fl}" + (f" -> {orders}" if orders else '') + then)
    for p in (m.get('short_paths') or [])[:3]:  # not an alert either
        lines.append(f"PATH SHORT {p['fleet_id']} {p['name']} at {p['at']} ordered to {p['destination']}: the game's path ends at "
                     f"{p['path_ends_at']} and no route of ours goes on from there (closed border?) - check find_route")
    for r in (m.get('repair') or [])[:3]:  # not an alert: war_loop does not stop on these
        dock = r.get('nearest_repair_dock')
        to = (f", nearest dock of ours {dock['system']}({dock['system_id']}) {dock['jumps']}j" if dock
              else ', no repairing starbase of ours reachable (the game may still find one)')
        asof = f" [as of {r['as_of']}]" if r.get('as_of') else ''
        lines.append(f"REPAIR {r['fleet_id']} {r['name']} {r['condition_pct']}% at {r['at']}: {r['why']}{to}{asof}"
                     f" -> send_to_repair {{fleet_id:{r['fleet_id']}}}")
    uc = m.get('occupied_unclaimed') or []
    if uc:  # not an alert (ALERT CLAIM AFFORDABLE is): a status-quo peace returns these
        infl = m.get('influence')
        lines.append(f"OCCUPIED UNCLAIMED {len(uc)}: " + ', '.join(
            f"{r['system']}({r['system_id']}) ~{r['claim_cost_estimate'] if r['claim_cost_estimate'] is not None else '?'}"
            for r in uc[:5]) + f" influence (estimate before modifiers); we have {'?' if infl is None else round(infl)}"
            " -> claim_system {system_id, dry_run:true}; unclaimed occupations go back at a status-quo peace")
    for b in (m.get('bombard_stalled') or [])[:3]:  # not an alert
        seen = [x for x in ('in-orbit stance order (normal; re-sending move_fleet does not restart it)' if b.get('bombard_order') is False else None,
                            'in combat' if b['in_combat'] else None,
                            'hostile starbase in system' if b['hostile_starbase_in_system'] else None,
                            f"fleet_stance {b['fleet_stance']}", f"policy {b['policy_orbital_bombardment'] or '?'}") if x]
        lines.append(f"BOMBARD STALLED {b['fleet_id']} {b['name']} orbits {b['planet']}({b['planet_id']}, {b['owner']}) in "
                     f"{b['system']} since {b['in_system_since']}, last bombardment {b['last_bombardment'] or 'never'}, "
                     f"devastation {b['orbital_devastation']}; save shows: {', '.join(seen)} -> bombardment_status")
    ic = m.get('idle_constructors') or []
    if ic:  # not an alert: the tick's IDLE civil ships line, which war_loop replaces in wartime
        lines.append(f"IDLE CONSTRUCTORS {len(ic)} (no order {WAR_MAP_CONSTRUCTOR_IDLE_DAYS}d+): " + ', '.join(
            f"{r['fleet_id']} {r['name']} at {r['at']} since {r['idle_since']}" + (' (automated, no target)' if r['automated_no_target'] else '')
            for r in ic[:6]) + ' -> list_outpost_targets / build_outpost, list_station_targets, fleet_orders')
    for sec, err in (m.get('section_errors') or {}).items():
        lines.append(f"WAR_MAP SECTION ERROR {sec}: {err} (tool bug - report it to the tools session)")
    for t in [t for t in m.get('threats') or [] if t['kind'] == 'starbase'][:3]:  # not an alert: war_loop stops on combat itself
        lines.append(f"STARBASE {t['country']} {t['fleet_id']} ({t['power']}) at {t['system']}({t['system_id']}): "
                     + (f"fighting our fleet(s) since {t.get('combat_since') or '?'}" if t.get('fighting_us')
                        else 'our fleet(s) there or heading there') + '; transports are refused through it without escort')
    moved = [t for t in m.get('threats') or [] if t.get('moved_since_last') and t['kind'] != 'starbase']
    for t in moved[:4]:
        frm = f" from {t['moved_from']}" if t.get('moved_from') else ' (new in sight)'
        lines.append(f"moved: {t['country']} {t['kind']} {t['fleet_id']} ({t['power']}) now {t['system']}({t['system_id']}){frm}")
    for x in m.get('strong') or []:
        if x['leashed'] or x['in_combat']:
            continue
        if x.get('stalled'):
            lines.append(f"STALLED {x['fleet_id']} {x['name']} ({x['power']}) at {x['at']} since {x['stalled_since']}: re-issue move_fleet")
        elif x.get('destination') is None and m.get('assignments') and not any(
                x['fleet_id'] in [f['fleet_id'] for f in a['fleets']] for a in m['assignments']):
            lines.append(f"idle {x['fleet_id']} {x['name']} ({x['power']}) at {x['at']} for {x.get('idle_days') or 0} days")
    return lines[:limit]


@action('war_map', 'War map (read-only on the game, one save read; move memory 只记在本地文件 war_map_last.json): visible hostile '
        'warfleets and transports in our territory or within 3 jumps, with power, owner of their system, moved since the last '
        'snapshot (and from where), the lane they are on when in transit, jumps from each fleet of ours >= 2000; our strong '
        'fleets with location, order, destination, ETA, foreign territory, idle / stalled since; a deterministic suggested '
        'assignment per threatened system (nearest fleet >= 1.5x the hostile power, or the fleets to combine) with move_fleet '
        'params ready to send; our occupied systems / colonies with the nearest hostile and strong fleet. war_loop.py stops '
        'when assignment_signature changes; the prompt hook shows its lines every turn while at war',
        params={'max_age_s': 'max snapshot age in seconds, default 60'})
def _war_map(ctx, max_age_s: float = 60) -> dict:
    m = war_map_of(ctx.snapshot(max_age_s), memory=_war_map_load())
    _war_map_save(m.pop('_memory'))
    m['lines'] = war_map_lines(m)
    return m


@action('fleet_hold', 'Mark a fleet of ours as idle on purpose (bombarding for an invasion, guarding a choke, waiting for a '
        'refit): war_map then gives it no ALERT IDLE FLEET until until_date. 只记在本地文件 fleet_holds.json, '
        'the game is not changed. reason and until_date (game date YYYY.MM.DD) are both required; remove=true clears it',
        params={'fleet_id': 'our fleet id', 'reason': 'why it sits there (shown in fleet_roster)',
                'until_date': 'game date the hold ends, e.g. 2460.01.01 (an expired hold no longer counts)',
                'remove': 'true = clear the hold',
                'kind': 'park = parked on purpose, only leaving the system breaks the hold; bombard = the hold needs an '
                        'orbit_planet_order on a planet here (HOLD BROKEN when it drops). Default: bombard when the fleet '
                        'has such an orbit order now, else park'})
def _fleet_hold(ctx, fleet_id, reason: str = '', until_date: str = '', remove: bool = False, kind: str = '') -> dict:
    import json
    import re
    fid = str(int(fleet_id))
    H = _fleet_holds_load()
    if remove:
        old = H.pop(fid, None)
    else:
        if not str(reason or '').strip():
            raise ValueError('reason is required: say why the fleet sits there')
        if not re.fullmatch(r'\d{4}\.\d{2}\.\d{2}', str(until_date or '')):
            raise ValueError('until_date is required as a game date YYYY.MM.DD (holds expire; renew one if still needed)')
        s = ctx.snapshot(300)
        f = (s._section('fleet') or {}).get(fid)
        _, c = s.country(str(s.player_country_id()))
        owned = {str(r.get('fleet')) for r in _as_list_any(((c or {}).get('fleets_manager') or {}).get('owned_fleets'))
                 if isinstance(r, dict)}
        if not isinstance(f, dict) or fid not in owned:
            raise ValueError(f'fleet {fid} is not one of ours')
        if _date_days(until_date) < _date_days(s.date):
            raise ValueError(f'until_date {until_date} is before the snapshot date {s.date}')
        kind = str(kind or '').strip().lower()
        if kind and kind not in HOLD_KINDS:
            raise ValueError(f'kind must be one of {", ".join(HOLD_KINDS)} (or empty for the default)')
        if not kind:
            from . import actions_alerts
            here = _hold_system_planets(s, _fleet_at(f))
            P = (s._section('planets') or {}).get('planet') or {}
            kind = 'bombard' if actions_alerts.fleet_bombards(f, P, s.date) & here else 'park'
        old = H.get(fid)
        H[fid] = {'reason': str(reason).strip(), 'until_date': str(until_date), 'set_on': s.date,
                  'system_id': _fleet_at(f), 'kind': kind}
    p = _fleet_holds_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(H, ensure_ascii=False, indent=1), 'utf-8')
    return {'ok': True, 'fleet_id': int(fid), 'hold': H.get(fid), 'previous': old, 'holds': len(H),
            'file': 'fleet_holds.json (local, not the game)'}


def fleet_roster_of(s, memory: dict | None = None, holds: dict | None = None) -> dict:
    """Every military fleet of ours: power, system, its owner, game order / sub-order, heading to, days in this system /
    with no real order (memory pos_since / quiet_since, also updated here), federation flag, hold. Pure; '_memory' out."""
    from .gamestate import is_federation_fleet, missing_in_action
    from .localisation import render
    me = str(s.player_country_id())
    F = s._section('fleet') or {}
    owners = {str(k): str(v) for k, v in _system_owners(s).items()}
    countries = s.countries()
    holds = _fleet_holds_load() if holds is None else holds
    active = _active_holds(holds, s.date)
    _, c = s.country(me)
    ships_sec, designs = s._section('ships') or {}, s._section('ship_design') or {}
    mine = []
    for ref in _as_list_any(((c or {}).get('fleets_manager') or {}).get('owned_fleets')):
        fid = str(ref.get('fleet')) if isinstance(ref, dict) else None
        f = F.get(fid) if fid else None
        if not isinstance(f, dict) or f.get('ship_class') != 'shipclass_military' or missing_in_action(f):
            continue
        mine.append({'id': fid, 'name': render(f.get('name')) or fid, 'power': _f_float(f.get('military_power')),
                     'at': _fleet_at(f), 'dest': _fleet_dest(f), 'combat': _fleet_in_combat(f, F),
                     'fed': is_federation_fleet(f, ships_sec, designs), 'f': f})
    mem = memory if isinstance(memory, dict) else {}
    pos, quiet = fleet_positions(s, mine, mem)

    def cname(cid):
        x = countries.get(str(cid))
        return (render(x.get('name')) if isinstance(x, dict) else None) or str(cid)

    def days(v):
        d = str(v or '').partition('|')[2]
        return max(0, _date_days(s.date) - _date_days(d)) if d else None
    rows = []
    for m in mine:
        order, sub = _fleet_order(m['f'])
        o = owners.get(m['at']) if m['at'] else None
        h = holds.get(m['id'])
        rows.append({'fleet_id': int(m['id']), 'name': m['name'], 'power': round(m['power']),
                     'system': f"{s._system_name(m['at'])}({m['at']})" if m['at'] else None,
                     'in_transit': _fleet_in_transit(m['f']),
                     'territory': 'ours' if o == me else (cname(o) if o else 'unclaimed'),
                     'order': order, 'sub_order': sub, 'order_kind': _fleet_order_kind(order),
                     'heading_to': f"{s._system_name(m['dest'])}({m['dest']})" if m['dest'] and m['dest'] != m['at'] else None,
                     'in_combat': m['combat'], 'days_in_system': days(pos.get(m['id'])),
                     'days_without_order': days(quiet.get(m['id'])), 'federation': m['fed'],
                     'hold': (dict(h, active=m['id'] in active,
                                   **({'broken': hold_broken(s, m['f'], h)} if m['id'] in active and hold_broken(s, m['f'], h) else {}))
                              if isinstance(h, dict) else None)})
    rows.sort(key=lambda r: -r['power'])
    new_mem = dict(mem, pos_since=pos, quiet_since=quiet)
    return {'snapshot_date': s.date, 'fleets': rows, 'count': len(rows), '_memory': new_mem,
            'note': 'days_* count from the first snapshot war_map / fleet_roster saw the fleet there (memory '
                    'war_map_last.json); a fleet in transit has no system day count'}


@action('fleet_roster', 'Every military fleet of ours in one table (read-only on the game; 只记在本地文件: the position memory '
        'war_map_last.json): power, system, whose territory, game order / sub-order, heading to, days in this system, days '
        'without a real order, federation fleet, fleet_hold. war_map alerts ALERT IDLE FLEET from the same memory in wartime',
        params={'max_age_s': 'max snapshot age in seconds, default 60'})
def _fleet_roster(ctx, max_age_s: float = 60) -> dict:
    r = fleet_roster_of(ctx.snapshot(max_age_s), memory=_war_map_load())
    _war_map_save(r.pop('_memory'))
    return r


WAR_MAP_HEADER = '【WAR MAP】'


def war_map_hook_text(s, limit: int = 10) -> str:
    """The prompt hook's war block ('' at peace): header + indented war_map lines, never empty while at war. The move memory
    is saved (keyed by snapshot date, so repeated prompts on the same dump compare with the same previous snapshot)."""
    if s is None:
        return ''
    m = war_map_of(s, memory=_war_map_load())
    _war_map_save(m.pop('_memory'))
    if not m.get('at_war'):
        return ''
    lines = war_map_lines(m, limit=limit) or ['no visible hostile fleet in or within 3 jumps of our territory']
    return (f"{WAR_MAP_HEADER} snapshot {m['snapshot_date']} - suggested orders (1.5x margin), what moved, idle strong fleets; "
            'run_action war_map for the full map' + '\n' + '\n'.join('  ' + x for x in lines))
