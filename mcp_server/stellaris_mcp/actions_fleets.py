"""Fleets: orders, move / merge, starbases, templates, command limit, positions, pursuit leashes, live memory reads, escorts.

Split out of actions_registry.py (2026-12-02); see actions_registry.py for how the parts are loaded."""
from __future__ import annotations

from . import actions_reports, actions_war
from .actions_core import READ_AGAIN, _as_list_any, _designs_of, _f_float, _no_design_error, _system_controller, _system_controllers, _visible_systems, action, fleet_system_id
from .gamestate import combat_opponents


@action('fleet_orders', '我方所有舰队（含空间站）当前在执行什么指令；带领袖。科学船没有科学家时标 warning（不会勘测 / 自动化不动）',
        params={'include_stations': '是否包含空间站，默认 false',
                'fleet_id': 'only these fleets: one id, a list or a comma-separated string; a station asked for by id is included '
                            'even with include_stations false; ids that are not ours are listed in not_found',
                'max_age_s': 'oldest acceptable snapshot in seconds, default 30; 0 = read the game now'})
def _fleet_orders(ctx, include_stations: bool = False, fleet_id=None, max_age_s: float | None = None) -> dict:
    s = ctx.snapshot(max_age_s)
    me = s.player_country_id()
    fleets_sec = s._section('fleet')
    # 领袖岗位：location {type: ship, id: 船 ID}（指挥官挂旗舰、科学家挂科学船）
    by_ship = {}
    for lid, l in (s._section('leaders') or {}).items():
        loc = l.get('location') if isinstance(l, dict) else None
        if isinstance(loc, dict) and loc.get('type') == 'ship' and str(l.get('country')) == str(me):
            by_ship[str(loc.get('id'))] = (int(lid), l.get('class'))
    out = []
    wanted = None
    if fleet_id is not None:
        parts = fleet_id if isinstance(fleet_id, (list, tuple, set)) else str(fleet_id).split(',')
        wanted = [str(x).strip() for x in parts if str(x).strip()]
    for f in s.fleets_of(me, include_stations=bool(include_stations) or wanted is not None):
        if wanted is not None and str(f['fleet_id']) not in wanted:
            continue
        row = {k: f[k] for k in ('fleet_id', 'name', 'class', 'order', 'sub_order', 'heading_to')}
        row.update({k: f[k] for k in ('order_target', 'queued_orders_n', 'queued_orders', 'queued_orders_rest', 'mia',
                                           'movement', 'arrives', 'arrives_in_days', 'position') if k in f})
        ships = (fleets_sec.get(str(f['fleet_id'])) or {}).get('ships') or []
        ships = ships if isinstance(ships, (list, tuple)) else [ships]
        lead = next((by_ship[str(x)] for x in ships if str(x) in by_ship), None)
        row['leader_id'] = lead[0] if lead else None
        if row.get('mia'):
            m = row['mia']
            at = f" at {m['returns_to']}" if m['returns_to'] else ''
            row['warning'] = (f"MIA ({m['what']}): not on the map, orders do nothing until it is back"
                              + ((f" (return date {m['back_on']} has passed, still missing{at})" if m.get('overdue')
                                  else f" (expected {m['back_on']}{at})") if m['back_on'] else ''))
        elif f['class'] == 'shipclass_science_ship' and not lead:
            row['warning'] = '没有科学家：不会勘测，自动化也不动。list_leaders 找科学家 → assign_leader'
        elif f['class'] == 'shipclass_military' and not lead:
            row['warning'] = '没有指挥官（不影响行动，只是少了加成）'
        out.append(row)
    res = {'snapshot_date': s.date, 'fleets': out}
    if wanted is not None:
        have = {str(r['fleet_id']) for r in out}
        res['not_found'] = [w for w in dict.fromkeys(wanted) if w not in have]
    res.update(_outpost_facts(s, out))
    return res


def _outpost_facts(s, rows) -> dict:
    """Read-only extras for the status tick: `system_id` on every outpost build order (current target and queued rows; the order rows
    carry only the system name), `owned_system_ids` (systems with a starbase of ours: the ownership test for "outpost built"),
    `price` / `jumps` on every queued outpost (estimate for its distance when its turn comes), and `outpost_price`
    {resources, kind, source}: the best known price of one more outpost next to our border - kind
    'paid_now' (an order of this snapshot that was just paid), 'last_paid' (the last paid order, civilian_orders.json) or
    'base' (game files EXPANSION_COST_BASE + @outpost_cost; cost modifiers change both)."""
    out = {}
    try:
        planets = (s._section('planets') or {}).get('planet') or {}

        def stamp(o):
            if isinstance(o, dict) and o.get('class') == 'shipclass_starbase' and o.get('planet_id') is not None:
                sid = ((planets.get(str(o['planet_id'])) or {}).get('coordinate') or {}).get('origin')
                if sid not in (None, '4294967295'):
                    o['system_id'] = str(sid)

        any_outpost = False
        for r in rows:
            stamp(r.get('order_target'))
            for q in r.get('queued_orders') or []:
                stamp(q)
            any_outpost = any_outpost or any(isinstance(o, dict) and o.get('class') == 'shipclass_starbase'
                                             for o in [r.get('order_target')] + list(r.get('queued_orders') or []))
        out['owned_system_ids'] = sorted(s.owned_system_ids())
        if any_outpost:
            from . import actions_alerts
            price, kind, source = actions_alerts.outpost_border_price(s)
            by_system = {(o['fleet_id'], o['system_id']): o for o in actions_alerts.queued_build_costs(s)['outposts']}
            for r in rows:
                for q in r.get('queued_orders') or []:
                    o = by_system.get((str(r.get('fleet_id')), q.get('system_id'))) if isinstance(q, dict) else None
                    if o and q.get('class') == 'shipclass_starbase':
                        q['price'], q['jumps'] = o['price'], o['jumps']
            out['outpost_price'] = {'resources': {k: round(v, 1) for k, v in price.items()}, 'kind': kind, 'source': source}
    except Exception as e:  # noqa: BLE001 - extras only; the fleet list must not fail on them
        out['outpost_facts_error'] = f'{type(e).__name__}: {e}'[:160]
    return out


# ---------------- 舰队：移动 / 合并（命令层，和界面右键 / 合并按钮一样） + 周边舰队情报（只读） ----------------

def _system_target_planet(s, system_id) -> int:
    """星系 → 用来当移动目标的星球：轨道 0 的那颗（恒星 / 黑洞等），没有就取第一颗。"""
    g = s._section('galactic_object').get(str(system_id))
    if not isinstance(g, dict):
        raise ValueError(f'没有星系 {system_id}')
    ids = g.get('planet')
    ids = list(ids) if isinstance(ids, (list, tuple)) else ([ids] if ids is not None else [])
    if not ids:
        raise ValueError(f'星系 {system_id} 里没有可作目标的天体')
    pl = s._section('planets').get('planet') or {}
    for p in ids:
        if str((pl.get(str(p)) or {}).get('orbit')) == '0':
            return int(p)
    return int(ids[0])


@action('move_fleet', '【会改动游戏】移动舰队——和地图上右键移动一样（游戏校验）。给 system_id（去该星系）或 planet_id（去该星球轨道）其一。'
        '攻击：军舰在"进攻姿态"下进入有敌人的星系会自动交战。append=true 追加到指令队列末尾（相当于按住 Shift）',
        params={'fleet_id': '我方舰队 ID', 'system_id': '目标星系 ID', 'planet_id': '目标星球 ID',
                'append': '追加到队列，默认 false（替换当前指令）', 'dry_run': '只校验，默认 false',
                'force': 'send even when the route check finds no route, or the transport route-danger check refuses '
                         '(transports / warfleets < 1000 power into / next to hostile fleets or through enemy-held systems), default false'})
def _move_fleet(ctx, fleet_id, system_id=None, planet_id=None, append: bool = False, dry_run: bool = False,
                force: bool = False) -> dict:
    if (system_id is None) == (planet_id is None):
        raise ValueError('system_id 和 planet_id 必须给且只给一个')
    s = ctx.snapshot(120)
    explicit_planet = planet_id is not None
    if planet_id is None:
        planet_id = _system_target_planet(s, system_id)
    # 游戏的移动校验不查目标、也不查路线：没路时命令被接下、寻路失败后悄悄取消（2264 年大臣 4 支舰队去 Iflore 全停在 Sol）。先按航道 + 边境查一遍
    f = s._section('fleet').get(str(int(fleet_id))) or {}
    auto = automation_of(s, fleet_id) if append else None
    if auto and not dry_run:  # minister 2247.10.11: a move appended behind fleet automation never ran
        return {'ok': False, 'refused_by_tool': True, 'dry_run': False, 'automated': True,
                'output': automation_block_text(fleet_id, auto), 'hint': 'move without append (a plain order replaces the automation), or run stop_fleet first'}
    if explicit_planet and not append and not force and _orbits_idle(f, planet_id):
        return already_in_orbit_refusal(s, f, fleet_id, planet_id, dry_run)
    src = ((f.get('movement_manager') or {}).get('coordinate') or {}).get('origin')
    dst = ((s._section('planets')['planet'].get(str(int(planet_id))) or {}).get('coordinate') or {}).get('origin')
    in_transit = str(src) == '4294967295'
    if in_transit:
        # On a hyperlane between systems (origin 4294967295): no start system to route from. The check used to report
        # "closed borders, no route" for such fleets (minister 2437.06); skip it - the game routes from where the fleet is.
        src = None
    path = None
    if src is not None and dst is not None and str(src) != str(dst) and not (append and not force):
        path, blocked, _ = actions_war._route(s, src, dst)
        if path is None and not force:
            from .localisation import render
            who = [render((s.countries().get(str(o)) or {}).get('name')) for o in blocked]
            return {'ok': False, 'dry_run': bool(dry_run), 'target_planet_id': int(planet_id),
                    'output': f'没有可走的航道：{s._system_name(src)} → {s._system_name(dst)} 被关闭的边境挡住（{"、".join(map(str, who))}）。'
                              '游戏会接下命令但寻路失败后悄悄取消，所以没有下令。查路线用 find_route；确实要试用 force=true'}
    warnings = ['fleet is on a hyperlane: route not pre-checked (find_route once it arrives)'] if in_transit else []
    if auto:
        warnings.append(automation_block_text(fleet_id, auto))
    note = _target_owner_note(s, f, dst)
    if note:
        warnings.append(note)
    if system_id is not None and dst is not None:
        try:
            bomb = _bombard_hint(s, dst, fleet_id)
        except Exception:  # noqa: BLE001 - a hint, never fail the order on it
            bomb = None
        if bomb:
            warnings.append(bomb)
    # Transports / weak warfleets: refuse a route into or next to hostile fleets or through enemy-held systems without an
    # escort (emperor 2458.12.23: TF21 / TF22 routed Rasalas -> Fuelia onto Werewolf 83889471, 6.3k). Append: from where it is.
    if dst is not None and str(src) != str(dst):
        try:
            danger = actions_war.transport_route_danger(s, fleet_id, dst)
        except Exception:  # noqa: BLE001 - a guard, never fail the order on a bug in it
            danger = None
        if danger and not force:
            return dict(actions_war.route_danger_refusal(danger), dry_run=bool(dry_run), target_planet_id=int(planet_id))
        if danger:
            warnings.append('force=true over route danger: ' + actions_war.route_danger_text(danger))
        elif path:
            try:
                foes = actions_war.route_hostiles(s, path)
                if foes:
                    warnings.append(actions_war.route_hostiles_text(s, path, foes))
            except Exception:  # noqa: BLE001 - a hint, never fail the order on it
                pass
    # An explicit move to another system drops the fleet's pursuit leash: otherwise war_loop's live leash enforcement keeps
    # ordering it back (minister 2411: fleet 3 leashed to Sirius never left, every move_fleet was undone within 2 game days)
    if not dry_run:
        L = _load_leashes()
        if str(int(fleet_id)) in L and dst is not None and str(L[str(int(fleet_id))]) != str(dst):
            _set_pursuit_leash(ctx, int(fleet_id), remove=True)
            warnings.append(f'这支舰队原来拴在 {s._system_name(L[str(int(fleet_id))])}（追击拴绳），已自动解除，否则 war_loop 会把它拉回去')
    # 交战中的舰队：移动命令会被接下但打完之前不执行（大臣 2411 报：打恒星基地时移动命令"悄悄不动"）
    icw, gone = combat_opponents(f, s._section('fleet'))
    if icw:
        warnings.append(f'这支舰队正在交战（对手舰队 {icw}）：移动命令要等战斗结束 / 脱离后才执行')
    elif gone:
        # minister 2449.07: a combat record against fleets no longer in the save stayed for 50 days
        warnings.append(f'stale combat record: opponent fleet(s) {gone} are gone from the save, so this is not a live battle '
                        'and the move should run; if the fleet has not left by the next snapshot, report it')
    # 运兵舰：目的地没有我方军舰护航（路线上的危险由上面的 transport_route_danger 拒绝）
    if f.get('ship_class') == 'shipclass_transport' and src is not None and dst is not None:
        me = str(s.player_country_id())
        escort = [x for x in s.fleets_of(me, _skip_fog=True) if x.get('class') == 'shipclass_military'
                  and str(((s._section('fleet').get(str(x['fleet_id'])) or {}).get('movement_manager') or {}).get('coordinate', {}).get('origin')) == str(dst)]
        if not escort and str(_system_controllers(s).get(str(dst))) != me:
            warnings.append('目的地不是我方星系、现在也没有我方军舰：运兵舰会独自在那里（入侵前先让舰队清场；停靠用 park_fleet）')
    r = ctx.pipe().request('fleet_move', fleet_id=int(fleet_id), target_id=int(planet_id), target_type=1,
                           append=bool(append), dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'target_planet_id': int(planet_id), 'dry_run': bool(dry_run)}
    if warnings:
        out['warnings'] = warnings
    if out['ok'] and not dry_run and dst is not None:
        # The game accepts a move and may drop it when its own pathing fails (minister 2392.04: Transport Fleet 17 came back
        # ok + confirmed and sat idle at Bidiza with no order). The confirmation layer reads the fleet back (move_post_check).
        try:
            bfs = actions_war._route(s, src, dst)[0] if src is not None else None
            out['post_check'] = {'check': 'move', 'fleet_id': int(fleet_id), 'dst': str(dst), 'append': bool(append),
                                 'reasons': _move_drop_reasons(s, f, bfs), 'bfs': bfs,
                                 **({'planet_id': int(planet_id)} if explicit_planet else {})}
        except Exception:  # noqa: BLE001 - an extra check, never fail the order on it
            pass
    return out


def _orbits_idle(f, planet_id) -> bool:
    """The fleet sits in orbit of planet_id and is not moving (movement_manager.state move_idle or missing)."""
    from .actions_alerts import fleet_orbit_planet
    mm = (f or {}).get('movement_manager') or {}
    return fleet_orbit_planet(f) == str(int(planet_id)) and mm.get('state') in (None, 'move_idle')


def bombard_state(s, f, planet_id) -> dict | None:
    """For an enemy colony (owner or controller at war with us): planet, last_bombardment and whether this fleet bombards it
    now (actions_alerts.fleet_bombards: a bombard order on it, or in orbit with a last_bombardment <= 5 days old). None for any
    other planet. Fog: only called for the planet the fleet itself orbits or was sent to."""
    from . import actions_alerts
    from .localisation import render
    P = (s._section('planets') or {}).get('planet') or {}
    p = P.get(str(int(planet_id))) or {}
    at_war = _at_war_with(s)
    if p.get('colony') is None or not ({str(p.get('owner')), str(p.get('controller'))} & at_war):
        return None
    last = str(p.get('last_bombardment') or '')
    return {'planet_id': int(planet_id), 'planet': render(p.get('name')) or str(planet_id),
            'last_bombardment': None if not last or last.startswith('0.') else last,
            'bombarding': str(int(planet_id)) in actions_alerts.fleet_bombards(f, P, s.date)}


# minister 2667.07: 1st / 2nd Fleet (100665484, 150997438) orbited Gal'Karaska 5893 (NEX, our ground battle running) under
# aggressive_stance_fleet_order {return_coordinate {type 2 id 5893}}, the in-orbit order that bombarded in the 2662.11 dump;
# move_fleet planet_id 5893 came back confirmed and changed nothing, no bombardment since 2667.04.17. Why it stopped: TODO(RE).
# Same dump 2667.08.01: planet 188 was bombarded that day while a ground battle ran on it, so a ground battle alone does not
# stop bombardment. No bombard command is known (docs/command_catalog.md).
BOMBARD_STOPPED_TEXT = (
    'a fleet already in orbit gets no new order from move_fleet onto the same planet, and that move did not restart a '
    'stopped bombardment (minister 2667.07). Why the bombardment stopped is not known (TODO(RE)): the in-orbit '
    'aggressive_stance_fleet_order is normal (it bombarded in the 2662.11 dump) and a ground battle alone does not stop it '
    '(2667.08.01, another planet). No bombard command is known. bombardment_status shows the policy and stances; if you '
    'try something (another planet in the system and back, a stance change), compare last_bombardment before and after and '
    'tell the tool maker what worked')


def already_in_orbit_refusal(s, f, fleet_id, planet_id, dry_run) -> dict:
    """move_fleet refusal for a fleet that already sits idle in orbit of planet_id (the order would change nothing)."""
    from .localisation import render
    P = (s._section('planets') or {}).get('planet') or {}
    pname = render((P.get(str(int(planet_id))) or {}).get('name')) or str(planet_id)
    co = f.get('current_order') if isinstance(f.get('current_order'), dict) else {}
    out = {'ok': False, 'refused_by_tool': True, 'dry_run': bool(dry_run), 'target_planet_id': int(planet_id), 'already_in_orbit': True,
           'current_order': next(iter(co), None)}
    msg = (f'not sent: fleet {int(fleet_id)} is already in orbit of {pname} ({int(planet_id)}) and not moving; the game gives '
           'it no new order for that (minister 2667.07: confirmed, no change). force=true sends it anyway')
    b = bombard_state(s, f, planet_id)
    if b:
        out['bombardment'] = b
        if b['bombarding']:
            msg += f". It bombards {pname} now (last bombardment {b['last_bombardment']})"
        else:
            msg += (f". It does NOT bombard {pname}: last bombardment {b['last_bombardment'] or 'never'}. "
                    + BOMBARD_STOPPED_TEXT)
    out['output'] = msg
    return out


def _bombard_hint(s, dst, fleet_id) -> str | None:
    """A move to a system (not a planet) holding colonies of an empire at war with us: bombarding needs the fleet at the planet,
    so name the planets. Fog: only systems in our vision / already known, the same rule as enemy_targets."""
    at_war = _at_war_with(s)
    if not at_war:
        return None
    from . import actions_combat
    from .localisation import render
    if str(dst) not in actions_combat._vision(s) and str(dst) not in s.known_system_ids():
        return None
    P = (s._section('planets') or {}).get('planet') or {}
    g = (s._section('galactic_object') or {}).get(str(dst)) or {}
    rows = [(int(pid), render((P.get(str(pid)) or {}).get('name')) or str(pid)) for pid in _as_list_any(g.get('planet'))
            if (P.get(str(pid)) or {}).get('colony') is not None and str((P.get(str(pid)) or {}).get('owner')) in at_war]
    if not rows:
        return None
    names = ', '.join(f'{n} ({i})' for i, n in rows)
    return (f'enemy colony planet(s) in this system: {names}. To bombard, move to the planet: '
            f'move_fleet {{fleet_id: {int(fleet_id)}, planet_id: {rows[0][0]}}}')


def _target_owner_note(s, f, dst) -> str | None:
    """Wartime, warfleet: 'target owner: X (not at war)' when the target system is held / owned by an empire we are not at
    war with (minister 2459: a warfleet sent to a neutral's system to 'attack' it sat there; enemy_targets lists real targets)."""
    if dst is None or f.get('ship_class') != 'shipclass_military':
        return None
    at_war = _at_war_with(s)
    if not at_war:
        return None
    me = str(s.player_country_id())
    holder, owner = _system_controllers(s).get(str(dst)), actions_war._system_owners(s).get(str(dst))
    others = [c for c in dict.fromkeys((holder, owner)) if c is not None and c != me and c not in at_war]
    if not others or holder in at_war:
        return None
    from .localisation import render
    who = ', '.join(f'{render((s.countries().get(c) or {}).get("name")) or c} ({c})' for c in others)
    return (f'target owner: {who} (not at war with us): the fleet will not fight there; enemy_targets lists the systems of '
            'the empires we are at war with')


def _move_drop_reasons(s, f, path) -> list[str]:
    """Likely reasons the game would drop a move order of fleet f along `path` (our BFS route), for the warning text."""
    reasons = []
    owners = _system_controllers(s)  # occupied systems count for the occupier (minister 2394.06)
    at_war = _at_war_with(s)
    if path:
        war_sys = [s._system_name(x) for x in path[1:] if str(owners.get(str(x))) in at_war]
        if war_sys:
            reasons.append(f'route passes systems of empires at war with us: {war_sys} (enemy starbases block / civilian '
                           'pathing avoids them)')
        try:
            hz = actions_war._enemy_warfleets(s, {str(x) for x in path})
        except Exception:  # noqa: BLE001
            hz = []
        if hz:
            reasons.append(f'hostile fleets on the route: {[(h["name"], h["system"]) for h in hz]}')
    icw, gone = combat_opponents(f, s._section('fleet'))
    if icw:
        reasons.append('the fleet is in combat (a move waits until the battle ends)')
    elif gone:
        reasons.append(f'stale combat record vs gone fleet(s) {gone} (not a live battle; if the game still holds the move '
                       'on it, that is a game-side record the tool cannot clear)')
    return reasons


MOVE_DROPPED_MEMORY_DAYS = 60  # enemy_targets ranks a target last for a fleet whose move to it the game dropped this recently


def _dropped_moves_path():
    import os
    import tempfile
    from pathlib import Path
    return Path(os.environ.get('LOCALAPPDATA') or tempfile.gettempdir()) / 'stellaris_mcp' / 'moves_dropped.json'


def _dropped_moves_load() -> dict:
    import json
    try:
        v = json.loads(_dropped_moves_path().read_text('utf-8'))
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError):
        return {}


def _note_move_result(fleet_id, dst, date, dropped: bool) -> None:
    """Memory of dropped moves per fleet and target system (minister 2468.05: enemy_targets ranked Uprfarvis first for 1st
    Fleet while every move there was dropped). A kept move to the same target clears it. Local file, never fails the order."""
    import json
    try:
        mem = _dropped_moves_load()
        row = mem.setdefault(str(int(fleet_id)), {})
        if dropped:
            prev = row.get(str(dst)) or {}
            row[str(dst)] = {'date': date, 'count': int(prev.get('count') or 0) + 1, 'first': prev.get('first') or date}
        elif str(dst) in row:
            del row[str(dst)]
        else:
            return
        p = _dropped_moves_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(mem), 'utf-8')
    except Exception:  # noqa: BLE001
        pass


def dropped_moves(fleet_id, date, within_days: int = MOVE_DROPPED_MEMORY_DAYS) -> dict:
    """{target system id: {'date', 'count', 'first'}} of the fleet's moves the game dropped within_days before date."""
    today = actions_war._date_days(date)
    row = _dropped_moves_load().get(str(int(fleet_id))) or {}
    return {k: v for k, v in row.items() if isinstance(v, dict) and 0 <= today - actions_war._date_days(v.get('date')) <= within_days}


def move_post_check(s, fleet_id, dst, append=False, reasons=(), bfs=None, planet_id=None, final=False, **_) -> dict:
    """Read a move order back from the save: {} plus game_route / game_eta / game_eta_days when the game holds it,
    order_dropped_warning when the fleet has no order towards dst. The order can be in the save before its path is (minister
    2299.07: Susquehanna to Sterope, confirmed, no date and no word about it): then READ_AGAIN asks for a fresher save, and
    with final=True the answer gives the rough route estimate or says the arrival is unknown. Run by actions_core._with_confirmation on the snapshot taken after the order.
    planet_id (given only when the caller named the planet): a fleet idle in orbit of an enemy colony it does not bombard
    gets bombard_warning (minister 2667.07: the move came back confirmed and changed nothing)."""
    out = _move_post_check(s, fleet_id, dst, append, reasons, bfs)
    if _move_date_missing(s, fleet_id, dst, append, out):
        if final:
            out.update(_move_estimate(s, fleet_id, bfs))
        else:
            out[READ_AGAIN] = True
    if planet_id is not None and not append:
        f = (s._section('fleet') or {}).get(str(int(fleet_id))) or {}
        if _orbits_idle(f, planet_id):
            b = bombard_state(s, f, planet_id)
            if b and not b['bombarding']:
                out['bombardment'] = b
                out['bombard_warning'] = (f"fleet {int(fleet_id)} is in orbit of {b['planet']} and does NOT bombard it: last "
                                          f"bombardment {b['last_bombardment'] or 'never'}. " + BOMBARD_STOPPED_TEXT)
    return out


def _move_date_missing(s, fleet_id, dst, append, out) -> bool:
    """A plain move to another system that the game holds without an arrival date. Not for append (the date of a queued leg
    comes only when it starts) and not for a fleet already in the target system."""
    if append or out.get('game_eta') or 'order_dropped_warning' in out:
        return False
    f = (s._section('fleet') or {}).get(str(int(fleet_id))) or {}
    return str(((f.get('movement_manager') or {}).get('coordinate') or {}).get('origin')) != str(dst)


def _move_estimate(s, fleet_id, bfs) -> dict:
    """What a move's answer says when the game gave no arrival date: the rough route estimate, else 'unknown'."""
    from . import actions_design
    est = {}
    if bfs and len(bfs) > 1:
        try:
            est = actions_design.route_estimate(s, str(int(fleet_id)), [str(x) for x in bfs], actions_design.travel_calibration(s))
        except Exception:  # noqa: BLE001 - an estimate, never fail the order on it
            est = {}
    again = f'Read fleet_orders {{fleet_id: {int(fleet_id)}}} later for the real date'
    if est.get('days_est') is None:
        return {'eta_note': f'arrival date UNKNOWN: the game has not written one yet and there is no estimate. {again}'}
    return {'days_est': est['days_est'], 'days_basis': est['days_basis'],
            'eta_note': f"the game has not written an arrival date yet: about {est['days_est']} days by the rough route estimate. {again}"}


def _move_post_check(s, fleet_id, dst, append, reasons, bfs) -> dict:
    from .gamestate import _days_until, fleet_arrival
    f = (s._section('fleet') or {}).get(str(int(fleet_id))) or {}
    mm = f.get('movement_manager') or {}
    at = str((mm.get('coordinate') or {}).get('origin'))
    nodes = (mm.get('path') or {}).get('node') if mm.get('state') not in (None, 'move_idle') else None  # idle: an old path
    route = [str(((n.get('coordinate') or {}).get('origin'))) for n in _as_list_any(nodes) if isinstance(n, dict)]
    targets = {str((mm.get('target_coordinate') or {}).get('origin')), str(((mm.get('target') or {}).get('coordinate') or {}).get('origin'))}
    out = {}
    if route:
        out['game_route'] = [s._system_name(x) or x for x in route]
        eta = fleet_arrival(s.date, mm)
        if eta:
            out['game_eta'], out['game_eta_days'] = eta, _days_until(s.date, eta)
        if bfs and [str(x) for x in bfs] != route:
            out['route_note'] = (f'the game routes by travel time, find_route counts jumps: find_route said '
                                 f'{[s._system_name(x) or x for x in bfs]}')
    has_order = bool(f.get('current_order'))
    kept = at == str(dst) or str(dst) in targets or (route and route[-1] == str(dst)) or (append and (has_order or bool(f.get('order'))))
    if not append:
        _note_move_result(fleet_id, dst, s.date, dropped=not kept)
    if not kept:
        why = list(reasons or ())
        co = f.get('current_order') if isinstance(f.get('current_order'), dict) else {}
        okey = next(iter(co), None)
        body = co.get(okey) if okey and isinstance(co.get(okey), dict) else {}
        ret = ((body.get('return_coordinate') or {}).get('target') or {}) if isinstance(body.get('return_coordinate'), dict) else {}
        # Always echoed on a drop, also when the fleet holds no order at all (minister 2458.03: passive 727 had none)
        out['game_order'] = {'order': okey, 'fleet_stance': f.get('fleet_stance') or 'passive',
                             'order_id': f.get('order_id'), 'state': mm.get('state'),
                             **({'target': body.get('target')}
                                if str(body.get('target')) not in ('None', '4294967295') else {}),
                             **({'returns_to': f"{'planet' if str(ret.get('type')) == '2' else 'object'} {ret.get('id')}"}
                                if ret.get('id') else {})}
        # minister 2457.09 / 2458.03: 2nd Fleet 727 and Tsunami 251661517 at Avar (2) were ordered into Navi (310, enemy
        # starhold 41, direct lane): every move rc=1 and dropped, first under aggressive_stance_fleet_order, then with the
        # fleet set passive first (no order at all, 55 days). attack_fleet on a hostile fleet elsewhere (follow_order) moved
        # it at once, through enemy Furud. So the stance is not the cause; why the game drops the move is TODO(RE).
        why.append(('otherwise: ' if why else '') + 'the game drops some moves for a reason the tool cannot see (TODO(RE); seen 2457-2458: 727 / Tsunami into '
                   'Navi, aggressive and passive alike). What worked there: attack_fleet on a hostile fleet (the game paths to '
                   'it); also try a move to a neighbouring system first. Changing the stance did not help')
        out['ok'] = False  # the game holds no move to dst: not a success (minister 2459, 727 -> Gutkow)
        enemy = _at_war_with(s)
        owners = _system_controllers(s)
        hop = next((x for x in reversed([str(x) for x in (bfs or [])][1:-1]) if str(owners.get(x)) not in enemy and x != at), None)
        out['error'] = ('game dropped the move: the fleet holds no move order to ' + str(s._system_name(dst) or dst) +
                        (f'; try the last hop of the route that no enemy holds: move_fleet {{fleet_id: {int(fleet_id)}, '
                         f'system_id: {hop}}}' if hop else ''))
        if hop:
            out['suggested_move'] = f'move_fleet {{fleet_id: {int(fleet_id)}, system_id: {hop}}}'
        rec = dropped_moves(fleet_id, s.date).get(str(dst)) or {}
        if rec.get('count'):
            out['dropped_before'] = rec
            out['error'] += (f"; dropped {rec['count']}x since {rec.get('first')}: enemy_targets now ranks this target last "
                             f"for fleet {int(fleet_id)} for {MOVE_DROPPED_MEMORY_DAYS} days")
        out['order_dropped_warning'] = (
            'the game accepted the move but the fleet holds no order towards the target (' +
            ('current order: ' + str(okey) if has_order else 'no current order') +
            '). Possible causes: ' + '; '.join(why) +
            '. If it moves after unpausing anyway, tell the tool maker')
    return out


def _at_war_with(s) -> set:
    """和我方交战的国家 ID（存档 war 段：我方在攻方则守方全部，反之亦然）。"""
    me = str(s.player_country_id())
    out = set()
    for w in (s._section('war') or {}).values():
        if not isinstance(w, dict):
            continue
        att = [str(a.get('country')) for a in _as_list_any(w.get('attackers')) if isinstance(a, dict)]
        dfn = [str(a.get('country')) for a in _as_list_any(w.get('defenders')) if isinstance(a, dict)]
        if me in att:
            out.update(dfn)
        elif me in dfn:
            out.update(att)
    # a participant that died or was absorbed stays listed in the war block (minister 2411: Othari 16777225)
    alive = s.countries()
    return {c for c in out if c in alive}


@action('park_fleet', '【会改动游戏】把舰队（多用于运兵舰）停到某颗星球轨道并设为被动姿态——不追敌、不逃跑（躲避姿态的运兵舰会往敌方出口跳点跑，大臣 2411 报）',
        params={'fleet_id': '我方舰队 ID', 'planet_id': '停靠的星球 ID（最好是有我方恒星基地 / 舰队的星系）', 'dry_run': '只校验，默认 false',
                'force': 'send even when the route-danger check refuses (see move_fleet), default false'})
def _park_fleet(ctx, fleet_id, planet_id, dry_run: bool = False, force: bool = False) -> dict:
    # Route danger first: the stance change below is a side effect and must not happen for a refused move
    if not force:
        s = ctx.snapshot(120)
        f = s._section('fleet').get(str(int(fleet_id))) or {}
        dst = ((s._section('planets')['planet'].get(str(int(planet_id))) or {}).get('coordinate') or {}).get('origin')
        try:
            danger = actions_war.transport_route_danger(s, fleet_id, dst) if dst is not None and str(actions_war._fleet_at(f)) != str(dst) else None
        except Exception:  # noqa: BLE001
            danger = None
        if danger:
            return dict(actions_war.route_danger_refusal(danger), dry_run=bool(dry_run))
    # Stance first, then move: a stance change issued after a move in the same pause cancelled the move (minister 2410.06)
    st = None if dry_run else ctx.pipe().request('fleet_stance', fleet_id=int(fleet_id), stance=0)
    mv = _move_fleet(ctx, fleet_id, planet_id=planet_id, dry_run=dry_run, force=force)
    out = {'ok': bool(mv.get('ok')) and (dry_run or bool((st or {}).get('game_ok'))), 'move': mv,
           'stance': (st or {}).get('output') if st else ('dry run' if dry_run else None), 'dry_run': bool(dry_run)}
    if 'post_check' in mv:  # lift the move's read-back so the confirmation layer runs it (it only looks at the top level)
        out['post_check'] = mv.pop('post_check')
    return out


def _id_list(v) -> list[int]:
    return [int(x) for x in (str(v).split(',') if not isinstance(v, (list, tuple)) else v)]


_STANCES = {'passive': 0, 'aggressive': 1, 'evasive': 2}


@action('set_fleet_stance', '【会改动游戏】设置舰队姿态——和舰队界面姿态按钮一样（游戏校验）。【坑】同一暂停里先 move_fleet 再改姿态，移动令会被取消（大臣 2410.06）——先改姿态再移动。aggressive = 主动攻击敌舰和敌方恒星基地；'
        'passive = 不主动交战（存档里不写 fleet_stance 就是它；游牧事件送的舰队默认被动）；evasive = 躲避战斗。'
        '舰队在敌方星系不开打时先检查这个',
        params={'fleet_ids': '舰队 ID（一个或 "a,b"）', 'fleet_id': 'same as fleet_ids (one fleet)', 'stance': 'aggressive / passive / evasive',
                'dry_run': '只校验，默认 false', 'force': 'evasive 对军事舰队也照发（实测不生效，见说明），默认 false'})
def _set_fleet_stance(ctx, fleet_ids=None, stance: str = None, dry_run: bool = False, force: bool = False, fleet_id=None) -> dict:
    if fleet_ids is None:
        fleet_ids = fleet_id  # minister 2392.04: {fleet_id} was refused as an unknown param
    if fleet_ids is None:
        raise ValueError('fleet_ids (or fleet_id) is required')
    if stance not in _STANCES:
        raise ValueError('stance 只能是 aggressive / passive / evasive')
    s = ctx.snapshot(120)
    F = s._section('fleet')
    pipe = ctx.pipe()
    out = []
    for fid in _id_list(fleet_ids):
        before = (F.get(str(fid)) or {}).get('fleet_stance') or 'passive'
        if stance == 'evasive' and (F.get(str(fid)) or {}).get('ship_class') == 'shipclass_military' and not force:
            # Observed 2342.05 -> 2343.05: evasive (2) sent to 1st / 2nd Fleet came back "stance set to 2" with confirmed=false,
            # and both stayed aggressive for a year (then met a 3.7k Cardorth fleet). Civilian ships are evasive by default; the
            # UI only cycles through the stances a fleet may use, our command skips that list. Not reverse-engineered: TODO(RE).
            out.append({'fleet_id': fid, 'was': before, 'ok': False, 'refused_by_tool': True,
                        'output': 'evasive is not applied to military fleets (observed 2342-43); use passive (no engagement on '
                                  'its own) and move the fleet away, or force=true to send it anyway'})
            continue
        r = pipe.request('fleet_stance', fleet_id=int(fid), stance=_STANCES[stance], dry_run=bool(dry_run))
        out.append({'fleet_id': fid, 'was': before, 'ok': bool(r.get('game_ok')), 'output': r.get('output'),
                    'already': before == stance})
    res = {'results': out, 'dry_run': bool(dry_run), 'ok': bool(out) and all(o.get('ok') for o in out),
           'output': '; '.join(f"{o['fleet_id']}: {o.get('output') or '(no output)'}" for o in out)}
    if not dry_run and any(not o.get('output') and not o.get('refused_by_tool') for o in out):
        res['ok'] = False  # the bridge returns the game's text for every stance command; none = it did not run
    if all(o.get('already') for o in out):
        res['already_in_state'] = True  # 本来就是这个姿态：存档不会有变化，核对层别报"没变化"
    if out and all(o.get('refused_by_tool') for o in out):
        res['refused_by_tool'] = True  # nothing was sent: skip the save comparison
    return res


@action('disband_fleet', '【会改动游戏，不可逆】解散我方舰队（整支舰队的船全部拆掉）——和舰队界面"解散"一样（游戏校验）。'
        '用来把海军容量压回上限、省维护费。拆单艘船用 disband_ship',
        params={'fleet_ids': '舰队 ID（一个或 "a,b"）', 'dry_run': '只校验，默认 false'})
def _disband_fleet(ctx, fleet_ids, dry_run: bool = False) -> dict:
    s = ctx.snapshot(120)
    own = {str(f['fleet_id']): f for f in s.fleets_of(s.player_country_id())}
    ids = _id_list(fleet_ids)
    for i in ids:
        f = own.get(str(i))
        if not f:
            raise ValueError(f'舰队 {i} 不是我方舰队')
        if f.get('class') in s._STATION_CLASSES:
            raise ValueError(f'舰队 {i} 是 {f.get("class")}（恒星基地 / 平台），不解散')
    r = ctx.pipe().request('disband', what='fleets', ids=','.join(map(str, ids)), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}


@action('disband_ship', '【会改动游戏，不可逆】拆掉我方的单艘船——和舰船界面"解散"一样（游戏校验）。船 ID 在存档 fleet.ships 里（fleet_orders / query_gamestate 可查）',
        params={'ship_ids': '船 ID（一个或 "a,b"）', 'dry_run': '只校验，默认 false'})
def _disband_ship(ctx, ship_ids, dry_run: bool = False) -> dict:
    ids = _id_list(ship_ids)
    r = ctx.pipe().request('disband', what='ships', ids=','.join(map(str, ids)), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}


@action('merge_fleets', '【会改动游戏】合并舰队——和舰队界面"合并"一样（须同属我方、在同一处，由游戏判断）。'
        '【坑】合并在下一帧执行、会清掉同一暂停里给这几支舰队下的移动令（大臣 2410：合并后再 move_fleet，舰队在天狼星停了 5 个月）——'
        '要合并后移动就用 then_move_to：工具等合并落地（读内存），再给留下的那支下移动令',
        params={'fleet_ids': '舰队 ID 列表（≥2），如 [3, 386] 或 "3,386"', 'dry_run': '只校验，默认 false',
                'then_move_to_system': '合并落地后移动到这个星系（可选）', 'then_move_to_planet': '或：移动到这颗星球（可选）'})
def _merge_fleets(ctx, fleet_ids, dry_run: bool = False, then_move_to_system=None, then_move_to_planet=None) -> dict:
    import time
    ids = [int(x) for x in (fleet_ids.split(',') if isinstance(fleet_ids, str) else fleet_ids)]
    if len(ids) < 2:
        raise ValueError('至少两支舰队')
    pipe = ctx.pipe()
    r = pipe.request('fleet_merge', fleet_ids=','.join(map(str, ids)), dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}
    if dry_run or not out['ok'] or (then_move_to_system is None and then_move_to_planet is None):
        return out
    # Commands run on the next frame even while paused: poll the live fleet table until only one of the merged fleets
    # is left, then give the move order to that survivor (a move issued before the merge lands is wiped by it).
    survivor = None
    for _ in range(30):
        time.sleep(0.25)
        mine = {int(f['id']) for f in (pipe.request('fleets_live', systems='').get('fleets') or [])}
        left = [i for i in ids if i in mine]
        if len(left) == 1:
            survivor = left[0]
            break
    out['merged_into'] = survivor
    if survivor is None:
        # Minister 2410 (paused game): the merge only landed after unpausing, so no move was issued. Likely the command just
        # marks the fleets and the real merge happens on the next game day (inferred, not verified). Register the move;
        # war_loop's 2-day live check (enforce_merge_moves_live) issues it once only one of the fleets is left.
        moves = _load_merge_moves()
        entry = {'fleet_ids': ids, 'system_id': then_move_to_system, 'planet_id': then_move_to_planet}
        try:  # minister 2469: an entry without a date stayed "pending merge-move" for 2 years (stale / expiry never counted)
            since = ctx.console.exec_lines(['effect log = "merge_move_probe"']).game_date
            if since:
                entry['since'] = since
        except Exception:  # noqa: BLE001 - active_merge_move_fleets stamps it on the next alert check instead
            pass
        moves.append(entry)
        _merge_moves_path().write_text(__import__('json').dumps(moves), 'utf-8')
        out['pending_move'] = True
        out['warning'] = ('7 秒内没看到合并落地（游戏暂停时合并要等下一个游戏日）：移动令已登记，合并落地后 war_loop 每 2 个游戏日的实时检查会补发；'
                          '不跑 war_loop 时手动 run_action enforce_merge_moves')
        return out
    mv = _move_fleet(ctx, survivor, system_id=then_move_to_system, planet_id=then_move_to_planet)
    out['move'] = mv
    return out


def automation_of(s, fleet_id) -> dict | None:
    """The fleet's automation order (current_order.automate_fleet_order) as {'sub_order': [kinds]}; None = not automated.
    Minister 2247.10.11: constructor 1636 ran automate_fleet_order (sub_order build_orbital_station_order); outposts queued
    with append never started and a move was queued behind it. Only the Stop command (stop_fleet) ends it."""
    raw = (s._section('fleet') or {}).get(str(int(fleet_id))) or {}
    cur = raw.get('current_order')
    if not isinstance(cur, dict) or 'automate_fleet_order' not in cur:
        return None
    auto = cur.get('automate_fleet_order')
    sub = auto.get('sub_order') if isinstance(auto, dict) else None
    return {'sub_order': sorted(sub) if isinstance(sub, dict) else []}


def automation_block_text(fleet_id, auto: dict) -> str:
    doing = f' (now: {", ".join(auto["sub_order"])})' if auto.get('sub_order') else ''
    return (f'fleet {fleet_id} runs fleet automation{doing}: an order appended behind it never starts (new construction '
            'ships start out automated). Give the order without append instead: it replaces the automation, as a plain '
            'right-click does (minister 2247.10: outpost replace_queue=true on constructor 16778626 started at once). Or run '
            f'stop_fleet {{fleet_ids: {fleet_id}}} first (the fleet panel\'s Stop button: ends the automation and every '
            'queued order)')


def _fleet_orders_left(s, fid) -> dict:
    raw = (s._section('fleet') or {}).get(str(int(fid))) or {}
    cur = raw.get('current_order')
    queued = sum(len(_as_list_any(v)) for v in (raw.get('order') or {}).values()) if isinstance(raw.get('order'), dict) else 0
    return {'current_order': next(iter(cur), None) if isinstance(cur, dict) and cur else None, 'queued': queued}


@action('stop_fleet', '【会改动游戏】Stop fleets - the fleet panel\'s Stop button ("Stop and remove all actions for selected '
        'fleets"): every current and queued order goes, fleet automation included (game-checked). Then reads the orders '
        'back from a fresh save (orders_after, stopped_confirmed)',
        params={'fleet_ids': 'our fleet ids (one, "a,b" or a list)', 'dry_run': 'only ask the game, default false'})
def _stop_fleet(ctx, fleet_ids, dry_run: bool = False) -> dict:
    import time
    ids = [int(x) for x in (str(fleet_ids).replace('[', '').replace(']', '').split(',') if not isinstance(fleet_ids, list)
                            else fleet_ids) if str(x).strip()]
    if not ids:
        raise ValueError('no fleet ids')
    s = ctx.snapshot(120)
    own = {str(f['fleet_id']) for f in s.fleets_of(s.player_country_id(), include_stations=False, _skip_fog=True)}
    foreign = [i for i in ids if str(i) not in own]
    if foreign:
        raise ValueError(f'not our fleets (or starbases): {foreign}')
    before = {i: {**_fleet_orders_left(s, i), 'automated': automation_of(s, i) is not None} for i in ids}
    r = ctx.pipe().request('fleet_stop', fleet_ids=','.join(map(str, ids)), dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run), 'orders_before': before}
    if all(not b['current_order'] and not b['queued'] for b in before.values()):
        out['already_in_state'] = True  # nothing to stop: the save comparison will show no change
    if dry_run or not out['ok']:
        return out
    after = {}
    for i in range(3):  # the command runs on the next frame, paused or not
        if i:
            time.sleep(0.5)
        s2 = ctx.snapshot(0)
        after = {f: {**_fleet_orders_left(s2, f), 'automated': automation_of(s2, f) is not None} for f in ids}
        if all(not a['current_order'] and not a['queued'] for a in after.values()):
            break
    out['orders_after'] = after
    left = {f: a for f, a in after.items() if a['current_order'] or a['queued']}
    out['stopped_confirmed'] = not left
    if left:
        out['warning'] = (f'the save still shows orders on {sorted(left)} after the Stop command: {left}. '
                          'Check list_fleets; report this to the tool maker')
    return out


_MONSTER_TYPES = {'tiyanki', 'amoeba', 'crystal', 'drone', 'vluur', 'shroud', 'global_event', 'tiyanki_garrison',
                  'amoeba_garrison', 'crystal_garrison', 'drone_garrison', 'amoeba_faction', 'crystal_faction', 'drone_faction'}


@action('nearby_fleets', '周边舰队情报（只读，近似战争迷雾）：我方星系、离我方星系 sensor_jumps 跳以内、我方舰队所在星系里，'
        '别国 / 怪物 / 海盗的舰队和战力。未接触的国家只标"未知势力"。空间站默认不列',
        params={'sensor_jumps': '我方星系外多少跳算"看得见"，默认 1（近似恒星基地传感器）', 'include_stations': '默认 false',
                'max_age_s': '快照最大陈旧秒数，默认 60'})
def _nearby_fleets(ctx, sensor_jumps: int = 1, include_stations: bool = False, max_age_s: float = 60) -> dict:
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    me = s.player_country_id()
    fleets = s._section('fleet')
    seen = _visible_systems(s, sensor_jumps)
    _, mine = s.country(me)
    my_power = 0.0
    for ref in (mine.get('fleets_manager') or {}).get('owned_fleets') or []:
        fid = ref.get('fleet') if isinstance(ref, dict) else ref
        f = fleets.get(str(fid))
        if isinstance(f, dict):
            loc = fleet_system_id(f)
            if loc is not None and loc not in seen:
                seen[loc] = 'fleet'
            if f.get('ship_class') == 'shipclass_military':
                my_power = max(my_power, float(f.get('military_power') or 0))
    countries = s.countries()
    owner = {}
    for cid, c in countries.items():
        if isinstance(c, dict):
            for ref in (c.get('fleets_manager') or {}).get('owned_fleets') or []:
                owner[str(ref.get('fleet') if isinstance(ref, dict) else ref)] = cid
    known = s.known_country_ids()
    pre = s.pre_communications_ids()
    out = []
    for fid, f in fleets.items():
        if not isinstance(f, dict):
            continue
        o = owner.get(fid)
        if o == me:
            continue
        cls = f.get('ship_class')
        if cls in s._STATION_CLASSES and not include_stations:
            continue
        loc = fleet_system_id(f)
        if loc is None or loc not in seen:
            continue
        c = countries.get(o) if o else None
        ctype = c.get('type') if isinstance(c, dict) else None
        is_empire = ctype in ('default', 'fallen_empire')
        if is_empire:
            who = render(c.get('name')) if (o in known or o in pre) else '未知势力（未接触）'  # pre: the alias
            kind = '帝国' if ctype == 'default' else '堕落帝国'
        elif ctype == 'pirate':
            who, kind = '海盗', '海盗'
        elif ctype in _MONSTER_TYPES:
            who, kind = ctype, '太空生物 / 怪物'
        else:
            who = kind = ctype or '未知'
        ships = f.get('ships')
        power = float(f.get('military_power') or 0)
        where = seen[loc]
        out.append({'fleet_id': fid, 'owner': who, 'owner_id': o if (not is_empire or o in known) else None,
                    'kind': kind, 'class': cls, 'ships': len(ships) if isinstance(ships, (list, tuple)) else 1,
                    'military_power': round(power, 1),
                    'vs_my_strongest_fleet': round(power / my_power, 2) if my_power else None,
                    'system_id': loc, 'system': s._system_name(loc),
                    'jumps_from_border': '我方舰队所在' if where == 'fleet' else where})
    out.sort(key=lambda x: -x['military_power'])
    return {'snapshot_date': s.date, 'my_strongest_fleet_power': round(my_power, 1), 'fleets': out,
            'note': '战力 = 存档 military_power。是否敌对看外交（get_diplomacy）；怪物多数原地不动，进攻姿态的舰队进入其星系会开战。'
                    'Fleets between two systems or missing in action are in no system and are not listed'}


# ---------------- Monster hunting (minister 2258.11, emperor: "can we auto clean these?") ----------------
# Space fauna we may clear like any player does. A positive list: empires, fallen empires, guardians (Vluur, Dragon, ...),
# shroud and event countries (asteroid_faction: an asteroid on its way to a planet) are never targets. drone_faction,
# crystal_faction and amoeba_faction are ordinary drones / crystals / amoebas that an event or anomaly spawned under a country
# of their own; the game's is_drone_country_type etc. count them with their family (minister 2305.01: mining drones 3055).
HUNT_TYPES = frozenset({'tiyanki', 'tiyanki_garrison', 'amoeba', 'amoeba_borderless', 'amoeba_garrison', 'amoeba_faction',
                        'crystal', 'crystal_faction', 'drone', 'drone_faction', 'cloud', 'voidworms', 'frenzied_voidworms', 'cutholoids', 'feral_prethoryn', 'feral_prethoryn_infighting'})
HUNT_RATIO = 0.5        # a target is beatable when its power <= this x the hunter's (the strongest fleet for the list)
HUNT_ROUTE_RATIO = 0.5  # hostile fleets in one system on the way stronger together than this x the hunter refuse the hunt
# A target 1 jump from the border can still be 7 jumps / ~620 days from the hunter (minister 2259.09: 1st Fleet after
# Shardlings 1393, ETA 2261.01). A real hunt reads the game's own arrival date back and stops a hunter that would arrive
# later than this. The date can be missing right after the order (minister 2290.03: 9 jumps, null, really ~600 days):
# then the rough route estimate (actions_design.route_estimate) decides, and without one the answer says 'not checked'.
HUNT_MAX_TRAVEL_DAYS = 180
HUNT_ETA_WAIT_S = 0.5   # the order runs on the next frame: pause between the read-backs
HUNT_ETA_TRIES = 5
_FE_TYPES = ('fallen_empire', 'awakened_fallen_empire')


def _fleet_owners(s) -> dict:
    out = {}
    for cid, c in s.countries().items():
        if isinstance(c, dict):
            for ref in _as_list_any((c.get('fleets_manager') or {}).get('owned_fleets')):
                out[str(ref.get('fleet') if isinstance(ref, dict) else ref)] = str(cid)
    return out


def _our_military(s) -> list:
    """Our military fleets, not MIA: [{id, name, power, at, dest, in_combat, order}]."""
    from .gamestate import missing_in_action
    from .localisation import render
    F = s._section('fleet') or {}
    _, c = s.country(str(s.player_country_id()))
    out = []
    for ref in _as_list_any(((c or {}).get('fleets_manager') or {}).get('owned_fleets')):
        fid = str(ref.get('fleet')) if isinstance(ref, dict) else str(ref)
        f = F.get(fid)
        if not isinstance(f, dict) or f.get('ship_class') != 'shipclass_military' or missing_in_action(f):
            continue
        out.append({'id': fid, 'name': render(f.get('name')) or fid, 'power': _f_float(f.get('military_power')),
                    'at': actions_war._fleet_at(f), 'dest': actions_war._fleet_dest(f),
                    'in_combat': actions_war._fleet_in_combat(f, F), 'order': f.get('current_order')})
    return out


def _hunter_busy(s, o) -> str | None:
    """Why one of our fleets (_our_military row) cannot hunt now, None = idle. A fleet standing still keeps an order: its
    stance (aggressive_stance_fleet_order), a finished orbit or move (minister 2287.06) - no task, unless it bombards."""
    from . import actions_alerts
    if o['in_combat']:
        return 'in combat'
    if o['at'] is None:
        return 'no position'
    if o['dest'] is not None:
        return f"moving to {s._system_name(str(o['dest']))}"
    f = (s._section('fleet') or {}).get(o['id']) or {}
    kind = actions_war._fleet_order(f)[0]
    if actions_war._fleet_order_kind(kind) != 'idle':
        return f'order {kind}'
    if f.get('order'):
        return 'has queued orders'
    P = (s._section('planets') or {}).get('planet') or {}
    # an orbit order names its planet at peace too: only an enemy colony makes it a bombardment
    at_war = _at_war_with(s)
    for pid in sorted(actions_alerts.fleet_bombards(f, P, s.date)):
        p = P.get(pid) or {}
        if {str(p.get('owner')), str(p.get('controller'))} & at_war:
            return f'bombarding planet {pid}'
    return None


def _hunter_eta(s, fid) -> tuple:
    """(arrival date, days from the snapshot date) of one of our fleets, from the game's own path; (None, None) when idle."""
    from .gamestate import _days_until, fleet_arrival
    f = (s._section('fleet') or {}).get(str(fid)) or {}
    eta = fleet_arrival(s.date, f.get('movement_manager'))
    return eta, (_days_until(s.date, eta) if eta else None)


def _monster_scan(s, ratio: float = HUNT_RATIO) -> dict:
    """Huntable monster fleets inside our borders or 1 jump out: {my_power, beatable: [...], skipped: [...]}.
    Never an empire's fleet (HUNT_TYPES is a positive list); systems next to / held by a fallen empire are skipped."""
    from .gamestate import missing_in_action
    from .localisation import render
    F = s._section('fleet') or {}
    me = str(s.player_country_id())
    seen = _visible_systems(s, 1)
    countries = s.countries()
    owner = _fleet_owners(s)
    ctrl = {str(k): str(v) for k, v in _system_controllers(s).items()}
    ours = _our_military(s)
    my_power = max([o['power'] for o in ours], default=0.0)
    by_system = _hostile_by_system(s, _hunt_sight(s, ours), owner, _hunt_hostile(s))
    beatable, skipped = [], []
    for fid, f in F.items():
        o = owner.get(str(fid))
        if not isinstance(f, dict) or o is None or o == me or f.get('ship_class') != 'shipclass_military':
            continue
        ctype = (countries.get(o) or {}).get('type')
        if ctype not in HUNT_TYPES or missing_in_action(f):
            continue
        loc = actions_war._fleet_at(f)
        if loc is None or str(loc) not in seen:
            continue
        loc = str(loc)
        power = _f_float(f.get('military_power'))
        if power <= 0:
            continue
        row = {'fleet_id': int(fid), 'name': render(f.get('name')) or str(fid), 'type': ctype, 'power': round(power),
               'vs_strongest': round(power / my_power, 2) if my_power else None, 'system_id': int(loc),
               'system': s._system_name(loc), 'jumps_from_border': seen[loc]}
        fe = [] if (countries.get(ctrl.get(loc)) or {}).get('type') not in _FE_TYPES else ['system held by a fallen empire']
        try:
            fe += [f"next to fallen empire {x.get('name')} ({x.get('fe_system')})" for x in s.fallen_empire_border(loc)]
        except Exception:  # noqa: BLE001 - no game files: no border check, the list stays usable
            pass
        if fe:
            skipped.append(dict(row, reason='; '.join(fe)))
        elif not my_power or power > ratio * my_power:
            skipped.append(dict(row, reason=f'too strong: {round(power)} > {ratio} x our strongest fleet {round(my_power)}'))
        elif pack := _route_threats(s, [loc], my_power, fid, by_system, max(ratio, HUNT_ROUTE_RATIO)):
            skipped.append(dict(row, reason=f"not alone: {len(pack[0]['fleets'])} hostile fleets there, power {pack[0]['power']} together"
                                            f' > {max(ratio, HUNT_ROUTE_RATIO)} x our strongest fleet {round(my_power)}'))
        else:
            beatable.append(row)
    # jumps_from_border is 'fleet' for a system seen only through one of our fleets: sort it with the border (0)
    beatable.sort(key=lambda r: (r['jumps_from_border'] if isinstance(r['jumps_from_border'], int) else 0, -r['power']))
    return {'my_strongest_fleet_power': round(my_power), 'ratio': ratio, 'beatable': beatable, 'skipped': skipped}


@action('beatable_monsters', 'Space monsters we can clear now (read-only): huntable fauna fleets (Tiyanki, amoebas, crystals, '
        'drones, voidworms, ...) inside our borders or 1 jump out whose power is <= ratio x our strongest fleet. Never an '
        "empire's fleet; guardians (Vluur, Dragon, ...) and systems next to a fallen empire are left out. hunt_monsters sends "
        'the fleets',
        params={'ratio': f'target power / our strongest fleet, default {HUNT_RATIO}', 'max_age_s': 'snapshot age, default 60'})
def _beatable_monsters(ctx, ratio: float = HUNT_RATIO, max_age_s: float = 60) -> dict:
    s = ctx.snapshot(max_age_s)
    return dict(_monster_scan(s, float(ratio)), snapshot_date=s.date,
                note='power = save military_power. Guardians, shroud, event and empire fleets are never listed')


def _why_no_target(s, tid: str, owner: dict, sight: dict) -> dict:
    """A target_ids entry that the monster scan does not list: {fleet_id, reason, + what nearby_fleets shows of it}.
    Fog of war: a fleet we do not see and a fleet that does not exist get the same answer."""
    from .gamestate import missing_in_action
    from .localisation import render
    f = (s._section('fleet') or {}).get(tid)
    row = {'fleet_id': int(tid)}
    o = owner.get(tid)
    if isinstance(f, dict) and o == str(s.player_country_id()):
        return dict(row, reason='our own fleet')
    loc = actions_war._fleet_at(f) if isinstance(f, dict) else None
    if loc is None or str(loc) not in sight or missing_in_action(f):
        return dict(row, reason='no such fleet in sight (our systems, 1 jump out, and where our warfleets are)')
    loc = str(loc)
    ctype = (s.countries().get(o) or {}).get('type')
    power = _f_float(f.get('military_power'))
    row.update(type=ctype, power=round(power), system_id=int(loc), system=s._system_name(loc))
    if ctype not in HUNT_TYPES:
        return dict(row, reason=f'owner type {ctype or "unknown"} is not huntable fauna: the hunt leaves it alone (attack_fleet '
                                'orders a single attack)')
    row['name'] = render(f.get('name')) or tid
    if f.get('ship_class') != 'shipclass_military':
        return dict(row, reason=f"not a warfleet ({f.get('ship_class')})")
    if power <= 0:
        return dict(row, reason='no military power')
    return dict(row, reason='seen only through one of our fleets, more than 1 jump outside our borders: out of the hunt area')


def _hunt_hostile(s) -> set:
    """Country ids whose warfleets a hunter must not run into: hostile to us, or huntable fauna."""
    return {str(c) for c in actions_war.hostile_to_us(s)} | {
        str(cid) for cid, c in s.countries().items() if isinstance(c, dict) and c.get('type') in HUNT_TYPES}


def _hunt_sight(s, ours) -> dict:
    """Systems we see: our borders + 1 jump, and wherever a warfleet of ours is ('fleet')."""
    seen = dict(_visible_systems(s, 1))
    for o in ours:
        if o['at'] is not None:
            seen.setdefault(str(o['at']), 'fleet')
    return seen


def _hostile_by_system(s, seen, owner, hostile) -> dict:
    """{system id: {fleet id: power}} of the hostile / huntable warfleets in systems we see (fog of war: never elsewhere)."""
    from .gamestate import missing_in_action
    out = {}
    for fid, f in (s._section('fleet') or {}).items():
        if not isinstance(f, dict) or f.get('ship_class') != 'shipclass_military' or owner.get(str(fid)) not in hostile \
                or missing_in_action(f):
            continue
        loc, p = actions_war._fleet_at(f), _f_float(f.get('military_power'))
        if loc is not None and str(loc) in seen and p > 0:
            out.setdefault(str(loc), {})[str(fid)] = p
    return out


def _route_threats(s, path, hunter_power: float, target_id, by_system: dict, ratio: float = HUNT_ROUTE_RATIO) -> list:
    """Systems on the path whose hostile fleets TOGETHER are stronger than ratio x the hunter (by_system: _hostile_by_system).
    The target counts with its company; a system with the target alone is no threat (its own ratio check did that)."""
    out = []
    for sid in dict.fromkeys(str(x) for x in path):
        here = by_system.get(sid) or {}
        total = sum(here.values())
        if set(here) - {str(target_id)} and total > ratio * hunter_power:
            out.append({'system': s._system_name(sid), 'system_id': int(sid), 'power': round(total),
                        'fleets': sorted(int(x) for x in here)})
    return out


def risky_hunts(s) -> list:
    """Our fleets following a monster into trouble: [{fleet_id, fleet, target_id, system_id, why, arrives, text}].
    A hunt is a follow order: when the target jumps away the hunter goes after it, wherever that is (minister 2292.01: the
    1st Fleet followed one Tiyanki herd into the whales' home system, 13 herds, ~12x its power). That system was outside our
    sight, so its strength may not be told; our own fleet's destination is ours to know, and it had changed a year before.
    why: 'unseen' (the hunt leads to a system we do not see) or 'outnumbered' (what we see on the way is too strong)."""
    ours = _our_military(s)
    F = s._section('fleet') or {}
    hunts = []
    owner = countries = None
    for o in ours:
        if actions_war._fleet_order_kind(actions_war._fleet_order({'current_order': o['order']})[0]) != 'follow':
            continue
        if owner is None:
            owner, countries = _fleet_owners(s), s.countries()
        tid = next((t for t, cid in owner.items() if t in F and (countries.get(cid) or {}).get('type') in HUNT_TYPES
                    and actions_war._mentions_id(o['order'], t)), None)
        if tid is not None:
            hunts.append((o, tid))
    if not hunts:
        return []
    seen = _hunt_sight(s, ours)
    by_system = _hostile_by_system(s, seen, owner, _hunt_hostile(s))
    out = []
    for o, tid in hunts:
        goal = str(o['dest'] if o['dest'] is not None else o['at'])
        mm = (F.get(o['id']) or {}).get('movement_manager') or {}
        path = [str((n.get('coordinate') or {}).get('origin')) for n in _as_list_any((mm.get('path') or {}).get('node'))
                if isinstance(n, dict)]
        path = [x for x in path if x not in ('4294967295', 'None')] + ([goal] if goal != 'None' else [])
        eta = _hunter_eta(s, o['id'])[0]
        row = {'fleet_id': int(o['id']), 'fleet': o['name'], 'target_id': int(tid), 'arrives': eta}
        threats = _route_threats(s, path, o['power'], tid, by_system)
        stop = f"stop_fleet {o['id']} calls it off"
        when = f', arrives {eta}' if eta else ''
        if threats:
            what = '; '.join(f"{t['system']} ({t['system_id']}): {len(t['fleets'])} fleets, power {t['power']} together" for t in threats)
            sid = threats[-1]['system_id']
            out.append(dict(row, why='outnumbered', system_id=sid, threats=threats,
                            text=f"{o['name']} (power {o['power']:.0f}) hunts monster {tid} into {what}{when} - {stop}"))
        elif goal != 'None' and goal not in seen:
            out.append(dict(row, why='unseen', system_id=int(goal),
                            text=f"{o['name']} (power {o['power']:.0f}) follows monster {tid} to {s._system_name(goal)} ({goal}), which we "
                                 f'do not see: the target moved on, what waits there is unknown{when} - {stop}'))
    return out


@action('hunt_monsters', '【会改动游戏】Send our idle warfleets after the beatable_monsters targets: one follow-and-attack '
        'order per target (attack_fleet, game-checked), from the nearest idle fleet at least 1/ratio as strong. A fleet that '
        'moves, fights, bombards, has a task or is missing is not used (a stance alone is no task); a route or target system whose hostile fleets together are > 0.5 x the hunter is refused; never an '
        'empire fleet. Refused while we are at war unless allow_in_war. Each pick shows its route jumps and a '
        "rough days_est; a real run reads the game's arrival date back and stops (Stop button) a hunter arriving later than "
        "max_travel_days. No date yet: days_est decides; no estimate either: limit_checked=false. Targets already "
        "hunted show the hunter's ETA. A hunter FOLLOWS a target that moves: risky_hunts lists running hunts that now lead to a "
        "system we do not see or to stronger company (also alert hunt_at_risk). Default dry_run=true: shows the picks",
        params={'dry_run': 'only pick and ask the game, default true', 'fleet_ids': 'only these fleets of ours may hunt',
                'target_ids': 'only these monster fleets; one that is no target comes back in not_hunted or '
                              'too_strong_or_skipped with the reason', 'ratio': f'target power / hunter power, default {HUNT_RATIO}',
                'allow_in_war': 'hunt while at war, default false',
                'max_travel_days': f'stop a hunter whose game ETA (days_est when the game has none yet) is further away, default {HUNT_MAX_TRAVEL_DAYS}'})
def _hunt_monsters(ctx, dry_run: bool = True, fleet_ids=None, target_ids=None, ratio: float = HUNT_RATIO,
                   allow_in_war: bool = False, max_travel_days: float = HUNT_MAX_TRAVEL_DAYS) -> dict:
    from . import actions_design

    def ids(v):
        if v is None or v == '':
            return None
        items = v if isinstance(v, list) else str(v).replace('[', '').replace(']', '').split(',')
        return {str(int(x)) for x in items if str(x).strip()}
    s = ctx.snapshot(60)
    ratio, max_days = float(ratio), float(max_travel_days)
    wars = _at_war_with(s)
    if wars and not allow_in_war:
        return {'ok': False, 'dry_run': bool(dry_run),
                'refused': f'at war with {sorted(wars)}: fleets stay on the war (allow_in_war=true to hunt anyway)'}
    scan = _monster_scan(s, ratio)
    want_t, want_f = ids(target_ids), ids(fleet_ids)
    targets = [t for t in scan['beatable'] if want_t is None or str(t['fleet_id']) in want_t]
    ours = _our_military(s)
    hunted = {str(t['fleet_id']): [o for o in ours if actions_war._mentions_id(o['order'], str(t['fleet_id']))]
              for t in scan['beatable'] + scan['skipped']}
    hunted = {k: v for k, v in hunted.items() if v}
    may = [o for o in ours if want_f is None or o['id'] in want_f]
    busy = {o['id']: _hunter_busy(s, o) for o in may}
    free = [o for o in may if busy[o['id']] is None]
    owner = _fleet_owners(s)
    countries = s.countries()
    by_system = _hostile_by_system(s, _hunt_sight(s, ours), owner, _hunt_hostile(s))
    used, orders, left, tc = set(), [], [], None
    if want_t:  # a named target never just disappears from the answer (minister 2305.01)
        listed = {str(t['fleet_id']) for t in scan['beatable'] + scan['skipped']}
        sight = _hunt_sight(s, ours)
        left += [_why_no_target(s, tid, owner, sight) for tid in sorted(want_t - listed, key=int)]
    for t in sorted(targets, key=lambda r: -r['power']):
        tid = str(t['fleet_id'])
        if tid in hunted:
            row = dict(t, reason='one of our fleets already has an order on it', hunters=[])
            for o in hunted[tid]:
                eta, days = _hunter_eta(s, o['id'])
                row['hunters'].append({'fleet_id': int(o['id']), 'fleet': o['name'], 'eta': eta, 'eta_days': days})
                if days is not None and days > max_days:
                    row['too_far'] = (f"{o['name']} arrives {eta}, {days} days away (> {max_days:g}): "
                                      f"stop_fleet {o['id']} frees it for something nearer")
            left.append(row)
            continue
        # a guard of its own: the owner must still be a huntable type (never an empire)
        if (countries.get(owner.get(tid)) or {}).get('type') not in HUNT_TYPES:
            left.append(dict(t, reason='owner is not a huntable monster type'))
            continue
        best, why_not = None, []
        for h in free:
            if h['id'] in used:
                continue
            if t['power'] > ratio * h['power']:
                continue
            route = actions_war._route(s, h['at'], t['system_id'])[0]
            if route is None:
                why_not.append(f"{h['name']}: no route (closed borders)")
                continue
            threats = _route_threats(s, route[:-1], h['power'], tid, by_system) + _route_threats(
                s, route[-1:], h['power'], tid, by_system, max(ratio, HUNT_ROUTE_RATIO))
            if threats:
                why_not.append(f"{h['name']}: hostile fleets on the way {threats}")
                continue
            key = (len(route), -h['power'])
            if best is None or key < best[0]:
                best = (key, h, route)
        if best is None:
            tied = [f"{o['name']}: {'already picked for another target' if o['id'] in used else busy[o['id']]}" for o in may
                    if (busy[o['id']] or o['id'] in used) and t['power'] <= ratio * o['power']]
            left.append(dict(t, reason='; '.join(why_not) or f'no idle fleet of ours has {round(t["power"] / ratio)}+ power'
                             + (f" (strong enough but busy: {'; '.join(tied)})" if tied else '')))
            continue
        _, h, route = best
        used.add(h['id'])
        tc = tc or actions_design.travel_calibration(s)
        est = actions_design.route_estimate(s, h['id'], route, tc)
        r = actions_war._attack_fleet(ctx, int(h['id']), int(tid), dry_run=bool(dry_run))
        orders.append({'fleet_id': int(h['id']), 'fleet': h['name'], 'power': round(h['power']), 'target': t,
                       'jumps': len(route) - 1, 'days_est': est['days_est'], 'days_basis': est['days_basis'],
                       'ok': bool(r.get('ok')), 'result': r})
    warnings = []
    if not dry_run and any(o['ok'] for o in orders):
        warnings = _hunt_eta_check(ctx, orders, left, max_days)
    out = {'ok': all(o['ok'] or o.get('cancelled_too_far') for o in orders), 'dry_run': bool(dry_run), 'orders': orders,
           'not_hunted': left, 'too_strong_or_skipped': scan['skipped'], 'snapshot_date': s.date,
           'max_travel_days': max_days,
           'note': 'nothing to do' if not orders and not left else
           (f'dry run: days_est is rough, the game sets the arrival date once the order is given; a real run stops a hunter '
            f'arriving more than {max_days:g} days out' if dry_run else 'check list_fleets for the follow orders')}
    if risky := risky_hunts(s):  # hunts already running (dry run or not): snapshot of the call's start
        warnings = [r['text'] for r in risky] + warnings
        out['risky_hunts'] = risky
    if warnings:
        out['warnings'] = warnings
    if not orders and left:
        out['note'] = 'no order to send: not_hunted gives the reason for each target'
    if not orders and not dry_run:
        out['no_command_sent'] = True  # minister 2260.10: else the wrapper warns "the game took it but nothing changed"
    return out


def _hunt_eta_check(ctx, orders, left, max_days: float) -> list:
    """Read the game's arrival date of each new hunter; stop the ones arriving later than max_days. No date after the
    re-reads: the route estimate decides. limit_checked: what the limit was checked against (False = not checked)."""
    import time
    sent = [o for o in orders if o['ok']]
    s2 = None
    for i in range(HUNT_ETA_TRIES):  # the order runs on the next frame, paused or not
        if i:
            time.sleep(HUNT_ETA_WAIT_S)
        s2 = ctx.snapshot(0)
        if all(_hunter_eta(s2, o['fleet_id'])[0] for o in sent if o['jumps']):
            break
    warnings = []
    for o in sent:
        eta, days = _hunter_eta(s2, o['fleet_id'])
        o['eta'], o['eta_days'] = eta, days
        when = f'{eta}, {days} days away'
        o['limit_checked'] = 'game arrival date'
        if days is None:
            who = f"{o['fleet']} ({o['fleet_id']}): no arrival date in the save yet"
            if not o['jumps']:
                o['limit_checked'] = 'target in the same system'
                continue
            days = o['days_est']
            if days is None:
                o['limit_checked'] = False
                warnings.append(f"{who} and no estimate: max_travel_days={max_days:g} was NOT checked for this "
                                f"{o['jumps']}-jump trip. Read fleet_orders again, stop_fleet {o['fleet_id']} if it is too far")
                continue
            o['limit_checked'] = 'rough estimate (days_est)'
            when = f'in about {days} days by the rough route estimate (the game gave no date yet)'
            if days <= max_days:
                warnings.append(f'{who}: judged by the rough estimate, ~{days} days (limit {max_days:g}). '
                                'Read fleet_orders again for the real date')
        if days > max_days:
            stop = _stop_fleet(ctx, [o['fleet_id']])
            o['ok'] = False
            o['cancelled_too_far'] = {'stopped': bool(stop.get('stopped_confirmed')), 'stop': stop}
            left.append(dict(o['target'], reason=f"{o['fleet']} would arrive {when} (> {max_days:g}): "
                                                 'order stopped (max_travel_days to allow)'))
            if not stop.get('stopped_confirmed'):
                warnings.append(f"{o['fleet']} ({o['fleet_id']}): the Stop after a too-far hunt is not confirmed: {stop}")
    return warnings


# ---------------- 恒星基地：模块 / 建筑 / 升级（命令层，和恒星基地界面点按钮一样，进恒星基地建造队列） ----------------

_SB_DEFS: dict = {}


def _starbase_defs() -> dict:
    """读游戏定义：等级（next_level、模块槽数、建筑槽数）、全部模块键、全部建筑键。"""
    if _SB_DEFS:
        return _SB_DEFS
    from . import config
    from .clausewitz import parse_script

    def load(folder):
        out = {}
        for f in sorted((config.GAME_DIR / 'common' / folder).glob('*.txt')):
            try:
                d = parse_script(f.read_bytes())
            except Exception:  # noqa: BLE001
                continue
            if isinstance(d, dict):
                for k, v in d.items():
                    if isinstance(v, dict) and not k.startswith('@'):
                        out[k] = v
        return out

    lv = load('starbase_levels')
    _SB_DEFS['levels'] = {k: {'next': v.get('next_level'),
                              'modules': len(v['module_slots']) if isinstance(v.get('module_slots'), (list, tuple)) else 0,
                              'buildings': len(v['building_slots']) if isinstance(v.get('building_slots'), (list, tuple)) else 0}
                          for k, v in lv.items()}
    _SB_DEFS['modules'] = sorted(load('starbase_modules'))
    _SB_DEFS['buildings'] = sorted(load('starbase_buildings'))
    return _SB_DEFS


def _our_starbases(s) -> dict:
    """我方恒星基地：{starbase_id: {system_id, 存档条目}}: starbases in systems we hold now (star controller), so occupied
    enemy starbases count and our occupied ones do not (minister 2394.06: Brius / Twaxdar missing). Whether the game lets us
    build there is the game's call (dry run)."""
    go = s._section('galactic_object')
    sm = (s._section('starbase_mgr') or {}).get('starbases') or {}
    me = str(s.player_country_id())
    held = {str(x) for x in s.owned_system_ids() if _system_controller(s, x) in (None, me)}
    held |= {k for k, v in _system_controllers(s).items() if str(v) == me}
    out = {}
    for sysid in sorted(held):
        for sb in (go.get(sysid) or {}).get('starbases') or []:
            if str(sb) in sm:
                out[str(sb)] = {'system_id': sysid, 'entry': sm[str(sb)]}
    return out


def _slots(entry: dict, key: str, n: int) -> tuple[dict, list[int]]:
    used = entry.get(key) or {}
    used = {int(k): v for k, v in used.items()} if isinstance(used, dict) else {}
    return used, [i for i in range(n) if i not in used]


# Game file common/static_modifiers/00_static_modifiers.txt (4.6.2): over_starbase_capacity = { starbases_upkeep_mult = 0.25 }.
# It is starbase upkeep (energy), not influence as older texts here said. How the engine scales it with the number of
# starbases over the limit is not in the script files: TODO(RE), unverified.
OVER_CAPACITY_NOTE = ('game modifier over_starbase_capacity = starbase upkeep +25% (energy, not influence); the files do not '
                      'say whether that is once or per starbase over the limit - unverified')


def starbase_queue(s, mine: dict) -> dict:
    """Starbase construction in progress, from the save: {starbase_id: [{item_id, kind, type, slot?, progress, days_left,
    cost?}]}. item_id = the construction.item_mgr key = the id the queue commands take (starbase_queue_cancel).
    construction.item_mgr.items.*.buildable_starbase_module / _building {starbase_<kind>, slot, starbase} and
    buildable_starbase_upgrade {starbase_upgrade, starbase}. The game refuses another order on a slot that has one
    ("Slot has already a queued construction"), so such a slot is not free."""
    out: dict = {}
    for iid, it in (((s._section('construction') or {}).get('item_mgr') or {}).get('items') or {}).items():
        if not isinstance(it, dict):
            continue
        for kind in ('module', 'building', 'upgrade'):
            b = it.get('buildable_starbase_' + kind)
            if not isinstance(b, dict) or str(b.get('starbase')) not in mine:
                continue
            done, need = _f_float(it.get('progress')), _f_float(it.get('progress_needed'))
            row = {'item_id': str(iid), 'kind': kind, 'type': b.get('starbase_' + kind), 'progress': f'{done:g}/{need:g}',
                   'days_left': max(0, round(need - done))}
            res = it.get('resources')
            if isinstance(res, dict) and res:
                row['cost'] = {k: _f_float(v) for k, v in res.items()}
            if kind != 'upgrade':
                row['slot'] = int(b.get('slot') or 0)
            out.setdefault(str(b.get('starbase')), []).append(row)
    return out


def _unaffordable_only(msg: str) -> bool:
    """True when resources are the only thing in the way. The game reports the cost shortfall together with its other
    refusals ('Failed potential check', 'Failed fit check', 'Slot has already a queued construction'): those are not
    options to save up for."""
    return msg.startswith('not enough resources') and 'Failed ' not in msg and 'already a queued' not in msg


@action('list_starbase_options', '恒星基地（只读，游戏校验）：我方每个恒星基地的等级、已装模块 / 建筑、空槽，以及现在能装的模块 / 建筑'
        '（在第一个空槽上 dry-run，带花费）和能否升级到下一级',
        params={'starbase_id': '只看这一个（默认全部我方恒星基地）',
                'include_unaffordable': '也列出游戏认可但现在付不起的（含要稀有资源的方舟 / 考古 / 灵能类），默认 false，只给计数',
                'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_starbase_options(ctx, starbase_id=None, include_unaffordable: bool = False, max_age_s: float = 60) -> dict:
    s = ctx.snapshot(max_age_s)
    defs = _starbase_defs()
    mine = _our_starbases(s)
    if starbase_id is not None:
        if str(starbase_id) not in mine:
            raise ValueError(f'恒星基地 {starbase_id} 不是我方的（我方：{sorted(mine)}）')
        mine = {str(starbase_id): mine[str(starbase_id)]}
    pipe = ctx.pipe()
    queued = starbase_queue(s, mine)
    out = []
    for sid, info in sorted(mine.items(), key=lambda x: int(x[0])):
        e = info['entry']
        lvl = e.get('level')
        ld = defs['levels'].get(lvl, {})
        mods, free_m = _slots(e, 'modules', ld.get('modules', 0))
        blds, free_b = _slots(e, 'buildings', ld.get('buildings', 0))
        q = queued.get(sid) or []
        free_m = [i for i in free_m if not any(x['kind'] == 'module' and x.get('slot') == i for x in q)]
        free_b = [i for i in free_b if not any(x['kind'] == 'building' and x.get('slot') == i for x in q)]
        row = {'starbase_id': int(sid), 'system_id': info['system_id'], 'system': s._system_name(info['system_id']),
               'level': lvl, 'next_level': ld.get('next'), 'modules': mods, 'free_module_slots': free_m,
               'buildings': blds, 'free_building_slots': free_b}
        if q:
            row['under_construction'] = q

        def opts(kind, keys, slot, sid=sid):
            res = pipe.request('build_dry_batch', kind=kind, keys=','.join(keys), starbase_id=int(sid), zone_id=slot)
            got, poor = [], 0
            for k, v in (res.get('results') or {}).items():
                msg = v.get('msg', '')
                if v.get('ok'):
                    got.append({'type': k, 'cost': msg.split('cost: ', 1)[-1]})
                elif _unaffordable_only(msg):
                    poor += 1
                    if include_unaffordable:
                        got.append({'type': k, 'ok_now': False, 'msg': msg})
            return got, poor

        if free_m:
            row['module_options'], row['modules_unaffordable_count'] = opts('sb_module', defs['modules'], free_m[0])
        if free_b:
            row['building_options'], row['buildings_unaffordable_count'] = opts('sb_building', defs['buildings'], free_b[0])
        if ld.get('next'):
            r = pipe.request('build_dry_batch', kind='sb_upgrade', keys=ld['next'], starbase_id=int(sid))
            v = (r.get('results') or {}).get(ld['next']) or {}
            row['upgrade'] = {'to': ld['next'], 'ok_now': bool(v.get('ok')), 'msg': v.get('msg')}
        out.append(row)
    cap = starbase_capacity(s)
    cap['free'] = cap['limit'] - cap['used'] - cap['queued_from_outpost']
    return {'snapshot_date': s.date, 'starbase_capacity': cap, 'starbases': out,
            'note': 'starbase_capacity: only starbases above outpost count; free = limit - used - queued outpost upgrades, and '
                    'starbase_build refuses an outpost upgrade past the limit unless allow_over_capacity=true. '
                    'Order: run_action starbase_build {starbase_id, kind: module|building|upgrade, type?, slot?}. Slots count '
                    'from 0; only empty slots by default, replacing needs replace=true. under_construction = already ordered '
                    '(save snapshot): that slot is not free and the game refuses a second order on it; take one back with '
                    'starbase_queue_cancel {starbase_id, item_id}. *_unaffordable_count = options blocked by resources alone'}


@action('starbase_build', '【会改动游戏】恒星基地建造——和恒星基地界面点按钮一样（游戏校验、扣资源、进恒星基地建造队列）。'
        'kind=module / building：type 为模块 / 建筑键，slot 默认第一个空槽，占用的槽须 replace=true；kind=upgrade：升到下一级（type 可省略）',
        params={'starbase_id': '我方恒星基地 ID（list_starbase_options 里的）', 'kind': 'module | building | upgrade',
                'type': '模块 / 建筑键，如 anchorage、crew_quarters', 'slot': '槽位（0 起），默认第一个空槽',
                'replace': '允许替换已占用的槽，默认 false', 'dry_run': '只校验，默认 false',
                'allow_over_capacity': 'upgrade an outpost although that puts the empire over its starbase capacity '
                                       '(refused by default), default false'})
def _starbase_build(ctx, starbase_id, kind: str, type: str | None = None, slot=None, replace: bool = False,  # noqa: A002
                    dry_run: bool = False, allow_over_capacity: bool = False) -> dict:
    s = ctx.snapshot(300)
    defs = _starbase_defs()
    mine = _our_starbases(s)
    sid = str(starbase_id)
    if sid not in mine:
        raise ValueError(f'恒星基地 {starbase_id} 不是我方的（我方：{sorted(mine)}）')
    e = mine[sid]['entry']
    ld = defs['levels'].get(e.get('level'), {})
    if kind == 'upgrade':
        nxt = ld.get('next')
        if not nxt:
            raise ValueError(f'{e.get("level")} 已是最高级（或不能升级）')
        if type and type != nxt:
            raise ValueError(f'只能升到下一级 {nxt}，不能跳级到 {type}')
        type, slot = nxt, 0  # noqa: A001
        if e.get('level') == 'starbase_level_outpost':
            # Minister 2220 (6/4) and 2226 (5/4): the game takes the order over capacity like the UI does, so the check
            # is here and runs before anything is sent. Only an outpost upgrade adds a starbase to the count.
            cap_now = starbase_capacity(s)
            cap_after = cap_now['used'] + cap_now['queued_from_outpost'] + 1
            if cap_after > cap_now['limit'] and not allow_over_capacity:
                raise ValueError(
                    f"refused: starbase capacity would be {cap_after:g}/{cap_now['limit']:g} (used {cap_now['used']:g} + "
                    f"{cap_now['queued_from_outpost']} queued outpost upgrades + this one). Nothing was sent. Over capacity "
                    f"costs upkeep for every starbase ({OVER_CAPACITY_NOTE}). Raise the limit first, or pass "
                    'allow_over_capacity=true if it is worth the price')
    elif kind in ('module', 'building'):
        if not type:
            raise ValueError('需要 type（模块 / 建筑键）')
        used, free = _slots(e, kind + 's', ld.get(kind + 's', 0))
        busy = {x['slot']: x for x in starbase_queue(s, mine).get(sid) or [] if x['kind'] == kind}
        free = [i for i in free if i not in busy]
        if slot is None:
            if not free:
                raise ValueError(f'no free {kind} slot (installed: {used}; under construction: {busy}); to replace give slot '
                                 'and replace=true')
            slot = free[0]
        slot = int(slot)
        if slot in busy:
            b = busy[slot]
            raise ValueError(f"slot {slot} already has {b['type']} under construction (progress {b['progress']}, "
                             f"{b['days_left']} days left): the game refuses a second order on it")
        if slot in used and not replace:
            raise ValueError(f'槽 {slot} 已有 {used[slot]}；替换须 replace=true')
    else:
        raise ValueError('kind 只能是 module / building / upgrade')
    r = ctx.pipe().request('starbase_build', kind=kind, starbase_id=int(sid), type=type, slot=int(slot), dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'kind': kind, 'type': type, 'slot': slot,
           'dry_run': bool(dry_run)}
    if out['ok'] and not dry_run:
        from . import actions_advisor
        actions_advisor.invalidate_upgrade_cache()
    if kind == 'upgrade' and e.get('level') == 'starbase_level_outpost':
        out['starbase_capacity'] = dict(cap_now, after_this=cap_after)
        if cap_after > cap_now['limit']:
            out['warning'] = (f"starbase capacity {'would be' if dry_run else 'will be'} {cap_after:g}/{cap_now['limit']:g} "
                              f"(allow_over_capacity): {OVER_CAPACITY_NOTE}. starbase_queue_cancel takes the order back "
                              'while it is in the queue, downgrade_starbase after it is built')
    return out


@action('starbase_queue_cancel', '【会改动游戏】Cancel one item of a starbase build queue (module, building or level upgrade) - the '
        'same as the X on the queue row in the starbase view (the game validates). What the game gives back shows as the '
        'stockpile lines in `changes` (paused game only); progress on the item is lost. Item ids: list_starbase_options '
        'under_construction rows',
        params={'starbase_id': 'our starbase', 'item_id': 'queue item id (under_construction[].item_id)',
                'dry_run': 'validate only, default false'})
def _starbase_queue_cancel(ctx, starbase_id, item_id, dry_run: bool = False) -> dict:
    s = ctx.snapshot(30)
    mine = _our_starbases(s)
    sid = str(int(starbase_id))
    if sid not in mine:
        raise ValueError(f'starbase {sid} is not ours (ours: {sorted(mine, key=int)})')
    rows = starbase_queue(s, mine).get(sid) or []
    row = next((r for r in rows if r['item_id'] == str(item_id)), None)
    if row is None:
        raise ValueError(f"item {item_id} is not in the build queue of starbase {sid} (queue: "
                         f"{[(r['item_id'], r['type']) for r in rows]})")
    r = ctx.pipe().request('queue_item', item_id=int(item_id), move='remove', dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run), 'starbase_id': int(sid),
            'item_id': str(item_id), 'cancelled': {k: row.get(k) for k in ('kind', 'type', 'slot', 'progress', 'cost')},
            'note': '`cost` is what was paid when the item was queued; the refund is the stockpile change in `changes` '
                    '(only measured while the game is paused)'}


def expansion_targets(s) -> dict:
    """{construction item id: target planet id} of our queued colony ships. Save (dump 2497.06): country.<us>.modules.
    standard_expansion_module.expansion_list = [{colonization_data, ship_design_implementation, target_planet,
    construction_queue, construction_queue_item}] - the expansion plan; the queue item itself does not name the planet."""
    c = s.countries().get(str(s.player_country_id())) or {}
    el = ((c.get('modules') or {}).get('standard_expansion_module') or {}).get('expansion_list')
    out = {}
    for e in _as_list_any(el):
        if isinstance(e, dict) and e.get('construction_queue_item') is not None and e.get('target_planet') is not None:
            out[str(e['construction_queue_item'])] = str(e['target_planet'])
    return out


def victory_end_days(s) -> int | None:
    """Day number (360-day years) of the game end: galaxy.victory_year (years after 2200; 300 = 2500.01.01), None when the
    save has none."""
    vy = (s._section('galaxy') or {}).get('victory_year')
    try:
        return (2200 + int(vy)) * 360 if vy is not None else None
    except (TypeError, ValueError):
        return None


def game_end_days(s) -> int | None:
    """The end date late orders are judged against: victory_end_days while it is still ahead, None once the game is past
    it (the game keeps running while a crisis country lives - victory_status victory_blocked_by - and there is no fixed
    end any more; minister 2527.09: colonize refused a ship landing 2529 as 'after the game end 2500.01.01')."""
    from .gamestate import _date_days
    end, today = victory_end_days(s), _date_days(s.date)
    if end is None or (today is not None and today >= end):
        return None
    return end


def shipyard_parallel(s, queue_id, entry=None) -> int:
    """How many items a shipyard builds at once: the queue's own `simultaneous` (dump 2497.06: Sol queue 3 simultaneous=2,
    2 shipyard modules, the first 2 items progressing), else the number of shipyard modules, at least 1."""
    cons = s._section('construction') or {}
    q = ((cons.get('queue_mgr') or {}).get('queues') or {}).get(str(queue_id)) or {}
    n = int(_f_float(q.get('simultaneous')))
    if n <= 0 and isinstance((entry or {}).get('modules'), dict):
        n = sum(1 for v in entry['modules'].values() if v == 'shipyard')
    return max(1, n)


def shipyard_queue_rows(s, queue_id, parallel: int = 1, src_system=None, flight_rate=None) -> list[dict]:
    """What one shipyard queue holds, in queue order. Save: construction.queue_mgr.queues.<qid>.items = item ids in order
    (no items key when empty); construction.item_mgr.items.<id> = 'none' (placeholder) or {progress, progress_needed,
    resources, buildable_<kind> {...}}. buildable_ship {ship_design_implementation {design}, orbitable {starbase}};
    buildable_colony_ship (dump 2497.06) adds colonization_data {species}, the target planet is in expansion_targets.
    Other kinds (reinforcement) are listed with their kind only. eta_days: rough finish, `parallel` items at a time in queue
    order at 1 progress a day (progress_needed of a colony ship = 360 = days at base speed; build speed modifiers ignored).
    With src_system (the shipyard's system) and flight_rate (colony_flight_rate) a colony row also gets its route,
    flight_days and arrival_days = eta_days + flight_days; after_game_end then means the landing, not the launch."""
    from .gamestate import _date_days
    from .localisation import render
    cons = s._section('construction') or {}
    q = ((cons.get('queue_mgr') or {}).get('queues') or {}).get(str(queue_id)) or {}
    items = (cons.get('item_mgr') or {}).get('items') or {}
    designs = s._section('ship_design') or {}
    targets = expansion_targets(s)
    planets = (s._section('planets') or {}).get('planet') or {}
    today, end = _date_days(s.date), game_end_days(s)
    slots = [0.0] * max(1, int(parallel))
    rows = []
    for iid in _as_list_any(q.get('items')):
        it = items.get(str(iid))
        if not isinstance(it, dict):
            continue
        kind = next((k for k in it if k.startswith('buildable_')), None)
        done, need = _f_float(it.get('progress')), _f_float(it.get('progress_needed'))
        row = {'position': len(rows) + 1, 'item_id': str(iid), 'kind': (kind or 'unknown')[len('buildable_'):],
               'progress': f'{done:g}/{need:g}'}
        b = it.get(kind) if kind else None
        did = ((b or {}).get('ship_design_implementation') or {}).get('design') if isinstance(b, dict) else None
        if did is not None:
            d = designs.get(str(did)) or {}
            st = _as_list_any(d.get('growth_stages'))
            row.update(design_id=str(did), design=render(d.get('name')) if d.get('name') is not None else None,
                       ship_size=(st[0] if st and isinstance(st[0], dict) else d).get('ship_size'))
        if kind == 'buildable_colony_ship':
            pid = targets.get(str(iid))
            sp = ((b or {}).get('colonization_data') or {}).get('species') if isinstance(b, dict) else None
            if sp is not None:
                row['species_id'] = str(sp)
            if pid is not None:
                p = planets.get(pid) or {}
                row.update(target_planet_id=int(pid), target_planet=render(p.get('name')) if p.get('name') is not None else None)
        res = it.get('resources')
        if isinstance(res, dict) and res:
            row['cost'] = {k: _f_float(v) for k, v in res.items()}
        if need > 0:
            i = slots.index(min(slots))
            slots[i] += max(0.0, need - done)
            row['eta_days'] = round(slots[i])
            finish = slots[i]
            if row.get('target_planet_id') is not None and src_system is not None:
                fl = colony_flight(s, src_system, row['target_planet_id'], rate=flight_rate)
                row.update({k: v for k, v in fl.items() if k != 'flight_basis'})
                if fl.get('flight_days') is not None:
                    finish += fl['flight_days']
                    row['arrival_days'] = round(finish)
                    if today is not None:
                        row['arrival_date'] = actions_war._days_to_date(int(round(today + finish)))
            if today is not None and end is not None and today + finish >= end:
                row['after_game_end'] = True
        rows.append(row)
    return rows


def lane_route(s, src, dst) -> tuple[list | None, float | None]:
    """(systems, total lane length) of the shortest route by lane length from src to dst through systems our ships may
    enter (actions_war._passable), (None, None) when there is none. The game paths by distance; wormholes / gateways are
    not counted."""
    import heapq
    G = s._section('galactic_object') or {}
    ok = actions_war._passable(s)
    src, dst = str(src), str(dst)
    best, prev, todo = {src: 0.0}, {src: None}, [(0.0, src)]
    while todo:
        d, cur = heapq.heappop(todo)
        if cur == dst:
            break
        if d > best.get(cur, float('inf')):
            continue
        for h in _as_list_any((G.get(cur) or {}).get('hyperlane')):
            if not isinstance(h, dict):
                continue
            nxt = str(h.get('to'))
            nd = d + max(0.0, _f_float(h.get('length')))
            if nd < best.get(nxt, float('inf')) and (nxt == dst or ok(nxt)):
                best[nxt], prev[nxt] = nd, cur
                heapq.heappush(todo, (nd, nxt))
    if dst not in prev:
        return None, None
    path, cur = [], dst
    while cur is not None:
        path.append(cur)
        cur = prev[cur]
    return path[::-1], best[dst]


def colony_flight_rate(s, tc: dict | None = None) -> tuple[float | None, str]:
    """(days per lane length unit, basis) for a new colony ship (actions_design.class_rate). Rough: wind-up and in-system
    travel are folded in."""
    from . import actions_design
    return actions_design.class_rate(tc if tc is not None else actions_design.travel_calibration(s), 'shipclass_colonizer')


def colony_flight(s, src_system, planet_id, tc: dict | None = None, rate=None) -> dict:
    """Route of a new colony ship from the shipyard's system to the planet: {route_jumps, route_length, flight_days,
    flight_basis}; flight_days None when there is no route or no rate. Minister 2499.02: build time alone said 'before the
    game end' while 7 of 8 colony ships landed after 2500.01.01 (11 jumps took 629 days)."""
    p = ((s._section('planets') or {}).get('planet') or {}).get(str(planet_id)) or {}
    dst = (p.get('coordinate') or {}).get('origin')
    if dst is None or src_system is None:
        return {'flight_days': None, 'flight_basis': 'planet or shipyard system unknown'}
    path, length = lane_route(s, src_system, dst)
    if path is None:
        return {'flight_days': None, 'flight_basis': 'no route our ships may take (closed borders on every way)'}
    basis = None
    if rate is None:
        rate, basis = colony_flight_rate(s, tc)
    out = {'route_jumps': len(path) - 1, 'route_length': round(length, 1)}
    out['flight_days'] = round(length * rate) if rate is not None else None
    out['flight_basis'] = basis or 'given rate'
    return out


def soonest_landing_shipyard(s, planet_id, need: float = 360, rate=None) -> tuple[int, float, dict]:
    """(starbase id, build eta days, colony_flight row) of our free shipyard whose colony ship queued now would land on the
    planet first (build queue + flight); yards without a route or a rate rank after the others by build time alone; ties
    go to the capital (0), then the lowest id. Minister 2499.02: the soonest-built ship was 11 jumps (629 days) away."""
    mine = _our_starbases(s)
    best = None
    for sid, entry in actions_war._free_shipyards(s).items():
        eta = new_item_eta_days(s, entry, need)
        if eta is None:
            continue
        fl = colony_flight(s, (mine.get(str(sid)) or {}).get('system_id'), planet_id, rate=rate)
        fd = fl.get('flight_days')
        key = (fd is None, eta + (fd or 0), sid != 0, sid)
        if best is None or key < best[0]:
            best = (key, sid, eta, fl)
    if best is None:
        raise ValueError('no shipyard of ours in a system we control')
    return best[1], best[2], best[3]


def new_item_eta_days(s, entry, need: float = 360) -> float | None:
    """Rough days until an item of `need` progress queued now at this shipyard would be done (behind everything queued,
    same model as shipyard_queue_rows); None without a shipyard."""
    if not actions_war.has_shipyard(entry):
        return None
    q = entry['shipyard_build_queue']
    par = shipyard_parallel(s, q, entry)
    slots = [0.0] * par
    cons = s._section('construction') or {}
    items = (cons.get('item_mgr') or {}).get('items') or {}
    for iid in _as_list_any((((cons.get('queue_mgr') or {}).get('queues') or {}).get(str(q)) or {}).get('items')):
        it = items.get(str(iid))
        if isinstance(it, dict) and _f_float(it.get('progress_needed')) > 0:
            i = slots.index(min(slots))
            slots[i] += max(0.0, _f_float(it.get('progress_needed')) - _f_float(it.get('progress')))
    return min(slots) + need


@action('shipyard_queue', 'Starbase shipyards (read-only, save snapshot): what each of OUR shipyards is building - ship design, '
        'progress, cost and position in the queue. No starbase_id: every own shipyard with a non-empty queue (empty ones are '
        'listed in empty_shipyards with their parallel_builds). An empty queue is shown as queue: []. Colony ships name their '
        'target planet; eta_days / after_game_end flag what would not finish before the victory year.',
        params={'starbase_id': 'our starbase (list_starbase_options); default all own shipyards with something queued',
                'max_age_s': 'max snapshot age in seconds, default 60'})
def _shipyard_queue_action(ctx, starbase_id=None, max_age_s: float = 60) -> dict:
    s = ctx.snapshot(max_age_s)
    mine = _our_starbases(s)
    if starbase_id is not None:
        sid = str(int(starbase_id))
        if sid not in mine:
            raise ValueError(f'starbase {starbase_id} is not ours (ours: {sorted(mine, key=int)})')
        ids = [sid]
    else:
        ids = sorted(mine, key=int)
    out, empty = [], []
    rate = basis = None
    if expansion_targets(s):
        rate, basis = colony_flight_rate(s)
    for sid in ids:
        info = mine[sid]
        e = info['entry'] or {}
        row = {'starbase_id': int(sid), 'system_id': info['system_id'], 'system': s._system_name(info['system_id']),
               'level': e.get('level')}
        if not actions_war.has_shipyard(e):
            if starbase_id is None:
                continue
            row.update(shipyard=False, queue=[], note='this starbase has no shipyard module')
        else:
            par = shipyard_parallel(s, e['shipyard_build_queue'], e)
            rows = shipyard_queue_rows(s, e['shipyard_build_queue'], par, src_system=info['system_id'], flight_rate=rate)
            if not rows and starbase_id is None:
                empty.append({'starbase_id': int(sid), 'system': row['system'], 'parallel_builds': par})
                continue
            row.update(parallel_builds=par, queue=rows, queue_length=len(rows))
            late = [r['item_id'] for r in rows if r.get('after_game_end')]
            if late:
                row['after_game_end'] = late
        out.append(row)
    res = {'snapshot_date': s.date, 'starbases': out,
           'note': 'queue = items in the order the save lists them (position 1 first); an empty queue is queue: [] (nothing is '
                   'being built there). parallel_builds = items built at once (the queue\'s simultaneous count); eta_days = rough '
                   'finish at 1 progress a day in queue order (build speed modifiers ignored). Colony ships name target_planet '
                   '(the expansion plan) and the flight: route_jumps / route_length (shortest passable lanes), flight_days, '
                   'arrival_days = eta_days + flight_days, arrival_date. after_game_end = would finish (colony ship: land) '
                   'after the victory year. shipyard_cancel removes an item. Data is the save snapshot, so an order placed in '
                   'the last seconds may not show yet.'}
    if basis:
        res['flight_basis'] = basis
    end, vend = game_end_days(s), victory_end_days(s)
    from .actions_war import _days_to_date
    if end is not None:
        res['game_end'] = _days_to_date(end)
    elif vend is not None:
        res['game_end'] = (f'none: the victory year {_days_to_date(vend)} has passed and the game runs on (victory_status '
                           'victory_blocked_by); after_game_end is not judged')
    if starbase_id is None:
        res['empty_shipyards'] = empty
        if not out:
            res['note'] = 'all own shipyards have an empty queue (see empty_shipyards). ' + res['note']
    return res


@action('shipyard_cancel', '【会改动游戏】Cancel one item of a starbase SHIPYARD queue (warship, colony ship, ...) - the same as the X '
        'on the row in the shipyard view (the game validates). What the game gives back shows as the stockpile lines in '
        '`changes` (paused game only); progress on the item is lost. A cancelled colony ship should leave the expansion plan '
        '(check with colonize dry_run before re-ordering it at another shipyard). Item ids: shipyard_queue',
        params={'starbase_id': 'our starbase whose shipyard holds the item', 'item_id': 'queue item id (shipyard_queue queue[].item_id)',
                'dry_run': 'validate only, default false'})
def _shipyard_cancel(ctx, starbase_id, item_id, dry_run: bool = False) -> dict:
    s = ctx.snapshot(30)
    mine = _our_starbases(s)
    sid = str(int(starbase_id))
    if sid not in mine:
        raise ValueError(f'starbase {sid} is not ours (ours: {sorted(mine, key=int)})')
    e = mine[sid]['entry'] or {}
    if not actions_war.has_shipyard(e):
        raise ValueError(f'starbase {sid} has no shipyard; a module / building / upgrade order is starbase_queue_cancel')
    rows = shipyard_queue_rows(s, e['shipyard_build_queue'])
    row = next((r for r in rows if r['item_id'] == str(item_id)), None)
    if row is None:
        hint = ' (a module / building / upgrade order is starbase_queue_cancel)' if any(
            r['item_id'] == str(item_id) for r in starbase_queue(s, mine).get(sid) or []) else ''
        raise ValueError(f"item {item_id} is not in the shipyard queue of starbase {sid}{hint} (queue: "
                         f"{[(r['item_id'], r['kind']) for r in rows]})")
    r = ctx.pipe().request('queue_item', item_id=int(item_id), move='remove', dry_run=bool(dry_run))
    keep = ('kind', 'design', 'target_planet_id', 'target_planet', 'progress', 'cost')
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run), 'starbase_id': int(sid),
           'item_id': str(item_id), 'cancelled': {k: row[k] for k in keep if k in row},
           'note': '`cost` is what was paid when the item was queued; the refund is the stockpile change in `changes` '
                   '(only measured while the game is paused)'}
    if row.get('target_planet_id') is not None:
        out['next'] = (f"colonize {{planet_id: {row['target_planet_id']}, starbase_id: <another shipyard>, dry_run: true}} to "
                       're-order it elsewhere (shipyard_queue empty_shipyards lists free yards)')
    return out


def starbase_capacity(s) -> dict:
    """Starbase capacity from the save (country starbase_capacity_used / starbase_capacity; only starbases above outpost count)
    plus our queued outpost -> starport upgrades (construction item buildable_starbase_upgrade on one of our starbases)."""
    _, c = s.country(None)
    mine = _our_starbases(s)
    queued = 0
    for it in (((s._section('construction') or {}).get('item_mgr') or {}).get('items') or {}).values():
        u = (it or {}).get('buildable_starbase_upgrade') if isinstance(it, dict) else None
        if isinstance(u, dict) and str(u.get('starbase')) in mine                 and (mine[str(u.get('starbase'))]['entry'] or {}).get('level') == 'starbase_level_outpost':
            queued += 1
    return {'used': _f_float(c.get('starbase_capacity_used')), 'limit': _f_float(c.get('starbase_capacity')),
            'queued_from_outpost': queued}


@action('downgrade_starbase', '【会改动游戏】降级恒星基地——和恒星基地界面的降级按钮一样（游戏校验：我方、不在战斗中、不是最低级）。'
        '超出恒星基地容量时用来去掉恒星基地维护费加成（+25% 能量维护，不是影响力）；降级会拆掉超出新等级槽位的模块 / 建筑',
        params={'starbase_id': '我方恒星基地 ID', 'dry_run': '只校验，默认 false'})
def _downgrade_starbase(ctx, starbase_id, dry_run: bool = False) -> dict:
    s = ctx.snapshot(60)
    mine = _our_starbases(s)
    sid = str(int(starbase_id))
    if sid not in mine:
        raise ValueError(f'starbase {sid} is not ours')
    e = mine[sid]['entry'] or {}
    r = ctx.pipe().request('starbase_downgrade', starbase_id=int(sid), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run), 'level_before': e.get('level'),
            'modules': e.get('modules'), 'buildings': e.get('buildings'), 'starbase_capacity': starbase_capacity(s)}


# ---------------- 舰队模板（2026-12-02，静态分析；大臣优先级第一） ----------------
# 命令 0x264d898（signatures.h kFleetTemplateAdd）：模板加 N 艘某设计；模板 = 存档 fleet_template.<ID>
# {fleet, home_base: {orbitable: {starbase}}, fleet_template_design: [{ship_design_implementation: {design, upgrade, growth_stage}, count}],
#  all_queued, fleet_size}；国家 fleet_template_manager.fleet_template = 本国模板 ID 列表。

def _our_templates(s) -> dict:
    _, c = s.country(None)
    ids = [str(x) for x in _as_list_any((c.get('fleet_template_manager') or {}).get('fleet_template'))]
    ft = s._section('fleet_template') or {}
    return {i: ft.get(i) for i in ids if isinstance(ft.get(i), dict)}


@action('list_fleet_templates', '舰队模板（只读）：我方每支舰队的模板——对应舰队、母港恒星基地、每种设计的目标艘数、舰队实际规模、排队中的补员',
        params={'max_age_s': '快照最大陈旧秒数，默认 60'})
def _list_fleet_templates(ctx, max_age_s: float = 60) -> dict:
    s = ctx.snapshot(max_age_s)
    sd = dict(_designs_of(s))
    fl = s._section('fleet') or {}
    rows = []
    for tid, t in _our_templates(s).items():
        designs = []
        for e in _as_list_any(t.get('fleet_template_design')):
            if not isinstance(e, dict):
                continue
            impl = e.get('ship_design_implementation') or {}
            did = impl.get('design')
            designs.append({'design_id': int(did) if str(did).isdigit() else did, 'ship_size': sd.get(int(did)) if str(did).isdigit() else None,
                            'count': int(e.get('count') or 0), 'upgrade': impl.get('upgrade')})
        f = fl.get(str(t.get('fleet'))) or {}
        rows.append({'template_id': int(tid), 'fleet_id': t.get('fleet'), 'fleet_name': s._fleet_name(str(t.get('fleet'))) if hasattr(s, '_fleet_name') else None,
                     'home_starbase': ((t.get('home_base') or {}).get('orbitable') or {}).get('starbase'),
                     'designs': designs, 'fleet_size': t.get('fleet_size'), 'ships_now': len(_as_list_any(f.get('ships'))),
                     'queued': t.get('all_queued')})
    return {'templates': rows, 'note': '加船：run_action add_to_fleet_template {fleet_id | template_id, ship_size | design_id, count}。'
                                       '模板变大后游戏在母港排补员（扣合金）；实际有没有自动排，第一次实投后核对 queued / 建造队列'}


@action('add_to_fleet_template', '【会改动游戏】舰队模板加 / 减船——和舰队管理器里点"+" / "−"一样（游戏校验，带原因）。模板加了之后游戏在母港补造；'
        'remove=true 是减（0x264d898，"Cannot remove N ships" = 减多了）',
        params={'fleet_id': '舰队 ID（或给 template_id）', 'template_id': '模板 ID', 'ship_size': '舰船尺寸（corvette 等，取最新设计）',
                'design_id': '或直接给设计 ID', 'count': '几艘（1–10），默认 1', 'remove': '减船，默认 false（加）', 'dry_run': '只校验，默认 false',
                'force': '加完超过估算的指挥上限也照样加，默认 false'})
def _add_to_fleet_template(ctx, fleet_id=None, template_id=None, ship_size=None, design_id=None, count: int = 1, remove: bool = False,
                           dry_run: bool = False, force: bool = False) -> dict:
    s = ctx.snapshot(60)
    temps = _our_templates(s)
    if template_id is None:
        if fleet_id is None:
            raise ValueError('给 fleet_id 或 template_id')
        template_id = next((tid for tid, t in temps.items() if str(t.get('fleet')) == str(int(fleet_id))), None)
        if template_id is None:
            raise ValueError(f'舰队 {fleet_id} 没有我方模板（list_fleet_templates）')
    elif str(int(template_id)) not in temps:
        raise ValueError(f'模板 {template_id} 不是我方的')
    designs = _designs_of(s)
    picked_from = None
    if design_id is None:
        if not ship_size:
            raise ValueError('给 ship_size 或 design_id')
        # 先用模板里现有的同尺寸设计（大臣 2245.07 报：按"最新设计"减船，模板里实际是自动升级后的另一个设计 ID，补员照旧按原数造，超了海军容量）
        sizes = dict(designs)
        sd_sec = s.gs.section('ship_design')

        def _size_of(did):
            if int(did) in sizes:
                return sizes[int(did)]
            d0 = sd_sec.get(str(did)) or {}
            gs = d0.get('growth_stages') if isinstance(d0, dict) else None
            gs = gs[0] if isinstance(gs, list) and gs else (gs if isinstance(gs, dict) else {})
            return gs.get('ship_size')
        in_tpl = [str((e.get('ship_design_implementation') or {}).get('design'))
                  for e in _as_list_any(temps[str(int(template_id))].get('fleet_template_design')) if isinstance(e, dict)]
        in_tpl = [d for d in in_tpl if _size_of(d) == ship_size]
        if in_tpl:
            design_id, picked_from = int(in_tpl[0]), 'template'
        else:
            if remove:
                raise ValueError(f'模板 {template_id} 里没有 {ship_size}，没得减')
            ds = [d for d, sz in designs if sz == ship_size]
            if not ds:
                raise _no_design_error(ship_size, designs)
            design_id, picked_from = ds[-1], 'newest_design'
    elif int(design_id) not in {d for d, _ in designs}:
        raise ValueError(f'设计 {design_id} 不在本国设计里')
    if not 1 <= int(count) <= 10:
        # 游戏"加船"校验不查舰队容量（2210 dry-run：一次加 50 也接受；界面步长 sub_1711d10 自己按容量封顶）——一次最多 10，防手滑
        raise ValueError('count 一次 1–10（游戏校验不查舰队容量，多了会一口气排很多补员）')
    # 指挥上限：加船校验不查，但补员（reinforce）会拒 "larger than the current Command Limit"（大臣 2213.12 实测：模板 9→11 后补不了）
    cap = _template_command_check(s, str(int(template_id)), temps[str(int(template_id))], int(design_id), int(count), bool(remove))
    if not remove and cap.get('over') and not force:
        return {'ok': False, 'refused_by_tool': True, 'command_limit': cap,
                'output': f"加完模板规模 {cap['size_after']} > 估算指挥上限 {cap['limit']}：游戏会接受加船，但补员会被拒"
                          f"（Cannot reinforce a template which is larger than the current Command Limit）。确认估算有误再给 force=true"}
    # 海军容量：模板变大后补员会把多出来的船都造出来，超容量 = 全部舰船维护费上涨（大臣 2245.07：140/120）
    naval = None
    if not remove:
        try:
            st = actions_war._empire_stats(ctx)  # 已用量来自存档 used_naval_capacity，上限来自游戏实时计算
            used, mx = _f_float(st.get('naval_capacity_used')), _f_float(st.get('naval_capacity_max'))
            per = cap.get('per_ship') or 0
            naval = {'used': used, 'max': mx, 'adds': per * int(count), 'after_reinforce': used + per * int(count)}
            if mx and naval['after_reinforce'] > mx:
                naval['warning'] = f"补员后海军容量 {naval['after_reinforce']:.0f} / {mx:.0f}，超了（超容量全部舰船维护费上涨）"
        except Exception as e:  # noqa: BLE001
            naval = {'error': str(e)}
    r = ctx.pipe().request('fleet_template_add', template_id=int(template_id), design_id=int(design_id), count=int(count),
                           remove=bool(remove), dry_run=bool(dry_run))
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run), 'template_id': int(template_id),
           'design_id': int(design_id), 'design_picked_from': picked_from, 'command_limit': cap, 'naval_capacity': naval}
    if naval and naval.get('warning'):
        out['warning'] = naval['warning']
    return out


# ---------------- 指挥上限估算（2026-12-02，大臣：模板超指挥上限后补员被拒） ----------------
_SVARS: dict = {}


def _svar_num(v):
    """数值或 @变量 → float（变量按 common/scripted_variables 全局表；解不出返回 None）。"""
    try:
        return float(v)
    except (TypeError, ValueError):
        pass
    if not _SVARS:
        import re
        from . import config
        num = re.compile(r'^(@\w+)\s*=\s*(-?[\d.]+)', re.M)
        for f in sorted((config.GAME_DIR / 'common' / 'scripted_variables').glob('*.txt')):
            _SVARS.update(dict(num.findall(f.read_bytes().decode('utf-8-sig', errors='ignore'))))
    x = _SVARS.get(str(v))
    return float(x) if x is not None else None


def _ship_size_cost(size):
    """舰船尺寸占用（ship_sizes 的 size_multiplier：护卫舰 5、驱逐舰 10、巡洋舰 20、战列舰 40）。"""
    for cat, key, val in actions_reports._modifier_index().get('size_multiplier', []):
        if cat == 'ship_sizes' and key == size:
            return _svar_num(val)
    return None


def _command_limit_estimate(s, fleet_id=None) -> dict:
    """指挥上限 ≈ COMMAND_LIMIT_BASE 50 + 本国科技 / 传统 / 天赋 / 公民性 的 command_limit_add + 该舰队指挥官特质的 command_limit_add，
    再 ×(1 + command_limit_mult)。银河设置的指挥上限倍率按 1 算。估算，不是游戏实时值。"""
    _, c = s.country(None)
    have = set()
    ts = c.get('tech_status') or {}
    have |= {str(x) for x in _as_list_any(ts.get('technology'))}
    have |= {str(x) for x in _as_list_any(c.get('traditions'))}
    have |= {str(x) for x in _as_list_any(c.get('ascension_perks'))}
    have |= {str(x) for x in _as_list_any((c.get('government') or {}).get('civics'))}
    traits = set()
    if fleet_id is not None:
        ships = {str(x) for x in _as_list_any(((s._section('fleet') or {}).get(str(fleet_id)) or {}).get('ships'))}
        for l in (s._section('leaders') or {}).values():
            loc = l.get('location') if isinstance(l, dict) else None
            if isinstance(loc, dict) and loc.get('type') == 'ship' and str(loc.get('id')) in ships:
                traits |= {str(x) for x in _as_list_any(l.get('traits'))}
    idx = actions_reports._modifier_index()
    add, mult, src, unk = 0.0, 0.0, [], []
    for mod in ('command_limit_add', 'command_limit_mult'):
        for cat, key, val in idx.get(mod, []):
            if key in have or (cat == 'traits' and key in traits):
                v = _svar_num(val)
                if v is None:
                    unk.append(f'{key}:{mod}={val}')
                    continue
                if mod == 'command_limit_add':
                    add += v
                else:
                    mult += v
                src.append({'source': key, 'category': cat, 'modifier': mod, 'value': v})
    # Galaxy setting (save galaxy.command_limit_galaxy_mult, 1 by default; defines COMMAND_LIMIT_MULT_DEFAULT 1.0, range 0.5-5).
    # Applied to the whole total here; whether the game scales only the base: TODO(RE) (only matters when it is not 1).
    gm = _f_float((s._section('galaxy') or {}).get('command_limit_galaxy_mult')) or 1.0
    return {'limit': round((50 + add) * (1 + mult) * gm, 1), 'base': 50, 'galaxy_mult': gm, 'sources': src, 'unresolved': unk}


def _fleet_command_size(s, fleet_id, sizes=None) -> float:
    """Command points the fleet's ships take now: sum of size_multiplier of each ship's design size (ships.<id>.
    ship_design_implementation.design -> ship_design growth_stages ship_size). Unknown designs count 0."""
    sizes = dict(_designs_of(s)) if sizes is None else sizes
    SH = s._section('ships') or {}
    sd = s._section('ship_design')
    total = 0.0
    for sid in _as_list_any(((s._section('fleet') or {}).get(str(fleet_id)) or {}).get('ships')):
        did = ((SH.get(str(sid)) or {}).get('ship_design_implementation') or {}).get('design')
        try:
            sz = sizes.get(int(did))
        except (TypeError, ValueError):
            sz = None
        if sz is None:
            d = sd.get(str(did)) or {}
            gs = d.get('growth_stages') if isinstance(d, dict) else None
            gs = gs[0] if isinstance(gs, list) and gs else (gs if isinstance(gs, dict) else {})
            sz = gs.get('ship_size')
        total += (_ship_size_cost(sz) or 0) if sz else 0
    return total


# ---------------- Merge exemptions (minister / emperor 2026-12-20: merging same-system fleets is a rule, pickets are exempt) ----
def _merge_exempt_path():
    from pathlib import Path
    return Path(__file__).resolve().parents[2] / '.claude' / 'skills' / 'stellaris-minister' / 'merge_exempt.json'


def _load_merge_exempt() -> dict:
    import json
    try:
        v = json.loads(_merge_exempt_path().read_text('utf-8'))
        return {str(k): str(n) for k, n in v.items()} if isinstance(v, dict) else {}
    except (OSError, ValueError):
        return {}


@action('merge_exempt', 'Exempt fleets from the "merge fleets that can be merged" rule on purpose (pickets, escorts, a fleet held apart '
        'for a reason). Exempt fleets get no merge line in the hook. Local file only, does not change the game (只记在本地文件). '
        'No fleet_ids = list the exemptions',
        params={'fleet_ids': 'fleet id(s): [12, 40] or "12,40" (optional; empty = list)', 'note': 'why (required when adding)',
                'remove': 'true = take the exemption away'})
def _merge_exempt(ctx, fleet_ids=None, note: str = '', remove: bool = False) -> dict:
    import json
    E = _load_merge_exempt()
    if fleet_ids not in (None, '', []):
        ids = [str(int(x)) for x in (str(fleet_ids).strip('[] ').split(',') if isinstance(fleet_ids, (str, int)) else fleet_ids)
               if str(x).strip()]
        if remove:
            for i in ids:
                E.pop(i, None)
        else:
            if not str(note or '').strip():
                raise ValueError('give a note: why are these fleets kept apart (picket, escort, ...)?')
            for i in ids:
                E[i] = str(note).strip()
        path = _merge_exempt_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(E, ensure_ascii=False, indent=1), 'utf-8')
    return {'ok': True, 'exempt': E, 'file': str(_merge_exempt_path())}


def _template_command_check(s, tid, t, design_id, count, remove) -> dict:
    sizes = dict(_designs_of(s))
    sd = s.gs.section('ship_design')

    def size_of(did):
        try:
            sz = sizes.get(int(did))
        except (TypeError, ValueError):
            sz = None
        if sz is None:
            d = sd.get(str(did)) or {}
            gs = d.get('growth_stages') if isinstance(d, dict) else None
            gs = gs[0] if isinstance(gs, list) and gs else (gs if isinstance(gs, dict) else {})
            sz = gs.get('ship_size')
        return sz, (_ship_size_cost(sz) if sz else None)

    now = 0.0
    for e in _as_list_any(t.get('fleet_template_design')):
        if isinstance(e, dict):
            _, cst = size_of((e.get('ship_design_implementation') or {}).get('design'))
            now += (cst or 0) * float(e.get('count') or 0)
    sz, cst = size_of(design_id) if count else (None, 0)
    after = now + (-1 if remove else 1) * (cst or 0) * count
    lim = _command_limit_estimate(s, t.get('fleet'))
    return {'size_now': now, 'size_after': after, 'ship_size': sz, 'per_ship': cst, 'limit': lim['limit'],
            'limit_sources': lim['sources'], 'unresolved': lim['unresolved'], 'over': after > lim['limit'],
            'note': '指挥上限是估算（基础 50 + 已有科技 / 传统 / 天赋 / 公民性 / 指挥官特质）'}


@action('fleet_command_limits', '舰队指挥上限（只读，估算）：每个模板现在多大 / 指挥上限多少 / 还能加几艘各尺寸的船。模板超上限时补员（reinforce_fleets）会被游戏拒',
        params={'max_age_s': '快照最大陈旧秒数，默认 60'})
def _fleet_command_limits(ctx, max_age_s: float = 60) -> dict:
    s = ctx.snapshot(max_age_s)
    rows = []
    for tid, t in _our_templates(s).items():
        chk = _template_command_check(s, tid, t, 0, 0, False)
        room = chk['limit'] - chk['size_now']
        can = {}
        for sz in ('corvette', 'destroyer', 'cruiser', 'battleship'):
            c = _ship_size_cost(sz)
            if c:
                can[sz] = int(room // c)
        rows.append({'template_id': int(tid), 'fleet_id': t.get('fleet'), 'size': chk['size_now'], 'command_limit': chk['limit'],
                     'room': room, 'can_add': can, 'limit_sources': chk['limit_sources'], 'unresolved': chk['unresolved']})
    return {'snapshot_date': s.date, 'templates': rows,
            'note': '估算：基础 50 + 科技 / 传统 / 天赋 / 公民性 / 指挥官特质的 command_limit_add；游戏实时值以 reinforce 拒绝原因为准'}


# ---------------- 星系内位置 / 距离（2026-12-02，大臣 2411 战争：要坐标、跳点、距离，原来只能 fog=False 读原始存档） ----------------
def _jump_points(s) -> dict:
    """{(星系, 去向星系): (x, y)}：从所有舰队路径的节点推出跳点位置（节点 i 在 A、节点 i+1 在 B → A 里通往 B 的跳点 ≈ 节点 i 坐标）。
    跳点是地图几何，不是舰队情报；只对看得见的星系输出。"""
    out = {}
    for f in (s._section('fleet') or {}).values():
        if not isinstance(f, dict):
            continue
        nodes = _as_list_any(((f.get('movement_manager') or {}).get('path') or {}).get('node'))
        for a, b in zip(nodes, nodes[1:]):
            ca, cb = (a or {}).get('coordinate') or {}, (b or {}).get('coordinate') or {}
            oa, ob = str(ca.get('origin')), str(cb.get('origin'))
            if oa != ob and (oa, ob) not in out:
                out[(oa, ob)] = (round(_f_float(ca.get('x')), 1), round(_f_float(ca.get('y')), 1))
    return out


@action('fleet_positions', '星系内位置（只读，按近似视野——我方星系 +1 跳 + 我方舰队所在星系，看不见的敌舰不列）：每个有我方军舰 / 运兵舰的星系里，'
        '我方舰队和看得见的他国舰队的星系内坐标、战力、是否在交战；同星系我方 ↔ 他方的距离和粗估到达天数；'
        '每条航道的跳点坐标（从舰队航线推出，没观测到时给方位角）',
        params={'system_id': '只看这个星系（可选；默认所有有我方军舰 / 运兵舰的星系）', 'max_age_s': '快照最大陈旧秒数，默认 30'})
def _fleet_positions(ctx, system_id=None, max_age_s: float = 30) -> dict:
    import math
    from .gamestate import missing_in_action
    from .localisation import render
    s = ctx.snapshot(max_age_s)
    me = str(s.player_country_id())
    F = s._section('fleet') or {}
    SH = s._section('ships') or {}
    GO = s._section('galactic_object') or {}
    vis = {str(k) for k in _visible_systems(s, 1)}
    owner = {}
    for cid, c in s.countries().items():
        if isinstance(c, dict):
            for ref in _as_list_any((c.get('fleets_manager') or {}).get('owned_fleets')):
                owner[str(ref.get('fleet') if isinstance(ref, dict) else ref)] = str(cid)
    known = {str(x) for x in s.known_country_ids()}
    pre = s.pre_communications_ids()
    at_war = _at_war_with(s)
    sysowner = _system_controllers(s)  # occupied systems are enemy_held for the occupier (minister 2394.06)

    def pos(f):
        co = (f.get('movement_manager') or {}).get('coordinate') or {}
        return fleet_system_id(f), _f_float(co.get('x')), _f_float(co.get('y'))

    def speed(f):
        sp = [_f_float((SH.get(str(x)) or {}).get('speed')) for x in _as_list_any(f.get('ships'))]
        sp = [v for v in sp if v > 0]
        return min(sp) if sp else None

    by_sys = {}
    for fid, f in F.items():
        if not isinstance(f, dict):
            continue
        sid, x, y = pos(f)
        if sid is not None:
            by_sys.setdefault(sid, []).append((fid, f, x, y))
    for fid, f, _, _ in [t for v in by_sys.values() for t in v]:
        if owner.get(fid) == me:
            vis.add(pos(f)[0])
    warfleets = {fid: f for fid, f in F.items() if isinstance(f, dict) and owner.get(fid) == me
                 and f.get('ship_class') in ('shipclass_military', 'shipclass_transport')}
    # in no system: no coordinates and no sight, so not a row under 'systems'
    no_system = []
    for fid, f in warfleets.items():
        if pos(f)[0] is None:
            mia, nxt = missing_in_action(f), actions_war._fleet_at(f)
            no_system.append({'fleet_id': int(fid), 'name': render(f.get('name')), 'missing_in_action': mia,
                              'next_system_id': int(nxt) if nxt and not mia else None})
    if system_id is not None:
        targets = [str(int(system_id))]
    else:
        targets = sorted({pos(f)[0] for f in warfleets.values()} - {None})
    jp = _jump_points(s)
    out = []
    for sid in targets:
        if sid not in vis:
            out.append({'system_id': int(sid), 'visible': False})
            continue
        ours, others = [], []
        for fid, f, x, y in by_sys.get(sid, []):
            icw = [str(z.get('fleet')) for z in _as_list_any((f.get('combat') or {}).get('in_combat_with')) if isinstance(z, dict)]
            row = {'fleet_id': int(fid), 'name': render(f.get('name')), 'class': f.get('ship_class'), 'x': round(x, 1), 'y': round(y, 1),
                   'military_power': round(_f_float(f.get('military_power')), 1), 'in_combat_with': icw or None}
            o = owner.get(fid)
            if o == me:
                if f.get('ship_class') in ('shipclass_mining_station', 'shipclass_research_station', 'shipclass_observation_station'):
                    continue
                row['speed'] = speed(f)
                ours.append(row)
            elif f.get('ship_class') not in ('shipclass_mining_station', 'shipclass_research_station', 'shipclass_observation_station'):
                row['owner'] = render((s.countries().get(o) or {}).get('name')) if (o in known or o in pre) else '未知势力'
                row['at_war'] = o in at_war
                others.append(row)
        pairs = []
        for a in ours:
            for b in others:
                if not (b['at_war'] or b['class'] == 'shipclass_military'):
                    continue
                d = math.hypot(a['x'] - b['x'], a['y'] - b['y'])
                pairs.append({'ours': a['fleet_id'], 'other': b['fleet_id'], 'distance': round(d, 1),
                              'eta_days_est': round(d / a['speed'], 1) if a.get('speed') else None})
        go = GO.get(sid) or {}
        cx, cy = _f_float((go.get('coordinate') or {}).get('x')), _f_float((go.get('coordinate') or {}).get('y'))
        lanes = []
        for h in _as_list_any(go.get('hyperlane')):
            to = str((h or {}).get('to'))
            t = (GO.get(to) or {}).get('coordinate') or {}
            bearing = round(math.degrees(math.atan2(_f_float(t.get('y')) - cy, _f_float(t.get('x')) - cx)), 0)
            lanes.append({'to': int(to), 'to_system': s._system_name(to), 'to_owner': sysowner.get(to),
                          'enemy_held': str(sysowner.get(to)) in at_war, 'jump_point': jp.get((sid, to)), 'bearing_deg_galaxy': bearing})
        out.append({'system_id': int(sid), 'system': s._system_name(sid), 'owner': sysowner.get(sid), 'ours': ours, 'others': others,
                    'distances': sorted(pairs, key=lambda r: r['distance']), 'lanes': lanes, 'radius': _f_float(go.get('outer_radius'))})
    return {'snapshot_date': s.date, 'systems': out, 'our_fleets_in_no_system': no_system,
            'note': ('坐标是星系内坐标（星系中心 0,0）。eta_days_est = 距离 / 我方最慢船的 speed（存档 ships.speed，单位按"每天"估，未实测）。'
                     '跳点坐标从当前各舰队航线推出，没观测到时只有银河方位角（跳点大致在那个方向的星系边缘）。'
                     '视野近似：我方星系 +1 跳 + 我方舰队所在星系；看不见的星系 visible=false')}


# ---------------- 追击拴绳（2026-12-02，大臣 2411 报：attack_fleet 的跟随把舰队拖进敌方要塞星系） ----------------
def _leash_path():
    from . import config
    return config.PROJECT_ROOT / '.claude' / 'skills' / 'stellaris-minister' / 'leashes.json' if hasattr(config, 'PROJECT_ROOT') else \
        __import__('pathlib').Path(__file__).resolve().parents[2] / '.claude' / 'skills' / 'stellaris-minister' / 'leashes.json'


def _load_leashes() -> dict:
    import json
    try:
        return json.loads(_leash_path().read_text('utf-8'))
    except (OSError, ValueError):
        return {}


@action('set_pursuit_leash', '给舰队拴上星系"拴绳"：之后每次 enforce_pursuit_leashes（war_loop.py 每步自动调）发现它往别的星系走或已离开，就命令它回到这个星系。'
        '用法：attack_fleet 追敌前先拴在当前星系，敌人逃进要塞星系时不跟进去。只记在本地文件，不改游戏',
        params={'fleet_id': '我方舰队 ID', 'system_id': '拴在哪个星系（默认舰队当前所在星系）', 'remove': 'true = 解除拴绳'})
def _set_pursuit_leash(ctx, fleet_id, system_id=None, remove: bool = False) -> dict:
    import json
    L = _load_leashes()
    fid = str(int(fleet_id))
    if remove:
        L.pop(fid, None)
    else:
        if system_id is None:
            f = (ctx.snapshot(60)._section('fleet') or {}).get(fid) or {}
            system_id = ((f.get('movement_manager') or {}).get('coordinate') or {}).get('origin')
            if system_id is None:
                raise ValueError(f'找不到舰队 {fid}')
        L[fid] = str(int(system_id))
    path = _leash_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(L, ensure_ascii=False, indent=1), 'utf-8')
    return {'ok': True, 'leashes': L, 'file': str(path)}


@action('enforce_pursuit_leashes', '【会改动游戏】检查所有拴绳：拴住的舰队正往别的星系走（目的地在拴绳星系外）或已经离开，就下令回到拴绳星系（替换当前指令，'
        '包括跟随攻击）。war_loop.py 每步自动调用',
        params={'dry_run': '只报告不下令，默认 false'},
        skip_verify_if=lambda ctx, *a, **k: not _load_leashes())
def _enforce_pursuit_leashes(ctx, dry_run: bool = False) -> dict:
    L = _load_leashes()
    if not L:
        return {'ok': True, 'checked': 0, 'actions': []}
    s = ctx.snapshot(30)
    F = s._section('fleet') or {}
    acts = []
    for fid, sid in L.items():
        f = F.get(fid)
        if not isinstance(f, dict):
            acts.append({'fleet_id': fid, 'status': 'fleet gone'})
            continue
        mm = f.get('movement_manager') or {}
        here = str((mm.get('coordinate') or {}).get('origin'))
        dest = str(((mm.get('target') or {}).get('coordinate') or {}).get('origin'))
        leaving = here != sid or (dest not in ('None', '4294967295', sid) and mm.get('state') != 'move_idle')
        if not leaving:
            continue
        row = {'fleet_id': fid, 'leash_system': s._system_name(sid), 'at': s._system_name(here), 'heading': s._system_name(dest)}
        try:
            r = _move_fleet(ctx, int(fid), system_id=int(sid), dry_run=dry_run)
            row['ordered_back'] = r.get('ok')
            row['output'] = r.get('output')
        except Exception as e:  # noqa: BLE001
            row['error'] = str(e)
        acts.append(row)
    return {'ok': True, 'checked': len(L), 'actions': acts, 'dry_run': bool(dry_run)}


# ---------------- 舰队实时状态（读内存，毫秒级；2026-12-02 皇帝："查几个数应该是毫秒级"） ----------------
_LIVE_CACHE: dict = {}


def fleets_live(ctx, base=None) -> dict:
    """实时读内存的舰队状态（管道 op fleets_live），按近似视野过滤：我方全部舰队 + 视野内星系里的别国舰队。
    视野 = 上一份快照的我方星系 +1 跳，加上我方舰队"现在"所在星系及其相邻（航道图来自快照，不会变）。
    舰队类别 / 名字来自快照（快照之后新出现的舰队类别标 None）。base = 现成快照（不传就用缓存的，不导出）。"""
    import time as _t
    from .localisation import render
    s = base or ctx.snapshot(None)
    me = str(s.player_country_id())
    GO = s._section('galactic_object') or {}
    F = s._section('fleet') or {}

    def nb(sid):
        return {str((h or {}).get('to')) for h in _as_list_any((GO.get(str(sid)) or {}).get('hyperlane')) if (h or {}).get('to') is not None}
    # 视野 / 已接触国家按快照缓存（每次重算要 2 秒多；实时读本身只要几毫秒）
    key = (id(s), s.date)
    if _LIVE_CACHE.get('key') != key:
        _LIVE_CACHE.clear()
        _LIVE_CACHE.update(key=key, vis={str(k) for k in _visible_systems(s, 1)}, known={str(x) for x in s.known_country_ids()},
                           at_war=_at_war_with(s))
    vis = set(_LIVE_CACHE['vis'])
    pipe = ctx.pipe()
    t0 = _t.time()
    r = pipe.request('fleets_live', systems=','.join(sorted(vis)))
    fl = r.get('fleets') or []
    extra = set()
    for f in fl:
        if str(f['owner']) == me and int(f['system']) != 4294967295:
            extra |= {str(f['system'])} | nb(f['system'])
    if extra - vis:
        vis |= extra
        r = pipe.request('fleets_live', systems=','.join(sorted(vis)))
        fl = r.get('fleets') or []
    ms = round((_t.time() - t0) * 1000, 1)
    known = _LIVE_CACHE['known']
    out = []
    for f in fl:
        own = str(f['owner'])
        if int(f['system']) == 4294967295:
            f['system'] = None  # 在超空间航道上（两星系之间）
        if own != me and (f['system'] is None or str(f['system']) not in vis):
            continue
        raw = F.get(str(f['id'])) or {}
        f['class'] = raw.get('ship_class')
        f['name'] = render(raw.get('name')) if raw else None
        f['owner_name'] = render((s.countries().get(own) or {}).get('name')) if (own == me or own in known) else '未知势力'
        out.append(f)
    return {'fleets': out, 'visible_systems': vis, 'ms': ms, 'base_snapshot_date': s.date}


@action('list_fleets_live', '舰队实时状态（只读，读内存，几毫秒，不导出存档）：我方全部舰队 + 视野内（我方星系 +1 跳、我方舰队所在及相邻星系）的别国舰队：'
        '所在星系、星系内坐标、艘数、军力、正在和谁交战。类别 / 名字来自上一份快照',
        params={'system_id': '只看这个星系（可选）', 'military_only': '只列军舰 / 恒星基地 / 运兵舰，默认 true'})
def _list_fleets_live(ctx, system_id=None, military_only: bool = True) -> dict:
    r = fleets_live(ctx)
    rows = r['fleets']
    if system_id is not None:
        rows = [f for f in rows if str(f['system']) == str(int(system_id))]
    if military_only:
        rows = [f for f in rows if f.get('class') in (None, 'shipclass_military', 'shipclass_starbase', 'shipclass_transport')]
    return {'fleets': rows, 'read_ms': r['ms'], 'visible_systems': len(r['visible_systems']), 'base_snapshot_date': r['base_snapshot_date'],
            'note': '实时值来自游戏内存（军力 / 艘数 / 坐标 / 交战对手）；类别为 None 的是快照之后新出现的舰队'}


def enforce_leashes_live(ctx, base, live=None) -> list:
    """拴绳的实时版（war_loop 每 2 个游戏日调）：读内存里拴住的舰队现在在哪，不在拴绳星系（含在航道上）就直接下令回去。
    不导出存档：目标星球用 base 快照算，命令直接走管道（_move_fleet 会因快照过旧而导出）。"""
    L = _load_leashes()
    if not L:
        return []
    live = live or fleets_live(ctx, base)
    where = {str(f['id']): f['system'] for f in live['fleets']}
    pipe = ctx.pipe()
    acts = []
    for fid, sid in L.items():
        if fid not in where:
            continue
        here = where[fid]
        if here is not None and str(here) == sid:
            continue
        try:
            planet = _system_target_planet(base, sid)
            r = pipe.request('fleet_move', fleet_id=int(fid), target_id=int(planet), target_type=1, append=False, dry_run=False)
            acts.append({'fleet_id': fid, 'at': base._system_name(here) if here is not None else 'in transit',
                         'leash_system': base._system_name(sid), 'ordered_back': bool(r.get('game_ok')), 'output': r.get('output')})
        except Exception as e:  # noqa: BLE001
            acts.append({'fleet_id': fid, 'error': str(e)})
    return acts


def _merge_moves_path():
    from pathlib import Path
    return Path(__file__).resolve().parents[2] / '.claude' / 'skills' / 'stellaris-minister' / 'merge_moves.json'


def _ground_seen_path():
    """war_loop's "ground combat already reported" set, kept across runs (each restart used to re-stop for the same planet)."""
    from pathlib import Path
    return Path(__file__).resolve().parents[2] / '.claude' / 'skills' / 'stellaris-minister' / 'ground_seen.json'


def _load_merge_moves() -> list:
    import json
    try:
        v = json.loads(_merge_moves_path().read_text('utf-8'))
        return v if isinstance(v, list) else []
    except (OSError, ValueError):
        return []


MERGE_MOVE_STALE_DAYS = 14   # a pending merge-move this old no longer exempts its fleets from idle / merge alerts
MERGE_MOVE_EXPIRE_DAYS = 30  # ... and this old with the merge still not landed it is dropped (the fleets are idle again)


def merge_move_active(m, today) -> bool:
    """A pending merge-move entry younger than MERGE_MOVE_STALE_DAYS (an entry without a date counts as active until
    war_loop's live check stamps one). Before this, a merge that never landed kept its fleets exempt from idle alerts forever."""
    since = m.get('since') if isinstance(m, dict) else None
    if not since or not today:
        return True
    return actions_war._date_days(today) - actions_war._date_days(since) < MERGE_MOVE_STALE_DAYS


def active_merge_move_fleets(today) -> set:
    """Fleet ids (str) named in an active pending merge-move. An entry without a date gets today's (saved), so the
    MERGE_MOVE_STALE_DAYS clock runs even when war_loop's enforce never stamps it (minister 2469: TF31 sat 'pending
    merge-move' in the stall bar from 2467.12 on, its merge never landing)."""
    moves = _load_merge_moves()
    if today and any(isinstance(m, dict) and not m.get('since') for m in moves):
        for m in moves:
            if isinstance(m, dict) and not m.get('since'):
                m['since'] = today
        try:
            _merge_moves_path().write_text(__import__('json').dumps(moves), 'utf-8')
        except OSError:
            pass
    return {str(i) for m in moves if merge_move_active(m, today) for i in (m.get('fleet_ids') or [])}


def enforce_merge_moves_live(ctx, base=None, live=None) -> list:
    """Issue moves registered by merge_fleets {then_move_to_*} whose merge has landed (exactly one of the fleets left).
    Reads the live fleet table (memory); entries whose fleets are all gone are dropped, and so are entries older than
    MERGE_MOVE_EXPIRE_DAYS (by the base snapshot's date, which also stamps entries that have none)."""
    moves = _load_merge_moves()
    if not moves:
        return []
    mine = {int(f['id']) for f in (live['fleets'] if live else (ctx.pipe().request('fleets_live', systems='').get('fleets') or []))}
    today = getattr(base, 'date', None)
    keep, acts = [], []
    for m in moves:
        left = [i for i in m['fleet_ids'] if i in mine]
        if len(left) > 1:
            if today and not m.get('since'):
                m['since'] = today
            age = actions_war._date_days(today) - actions_war._date_days(m['since']) if today and m.get('since') else 0
            if age >= MERGE_MOVE_EXPIRE_DAYS:
                acts.append({'fleet_ids': m['fleet_ids'], 'status': f'merge never landed in {age} days, move dropped: '
                             'the fleets are free again (merge_fleets them again if still wanted)'})
                continue
            keep.append(m)
            continue
        if not left:
            acts.append({'fleet_ids': m['fleet_ids'], 'status': 'all merged fleets gone, move dropped'})
            continue
        try:
            mv = _move_fleet(ctx, left[0], system_id=m.get('system_id'), planet_id=m.get('planet_id'))
            acts.append({'fleet_id': left[0], 'to': m.get('system_id') or m.get('planet_id'), 'ok': mv.get('ok'),
                         'output': mv.get('output')})
        except Exception as e:  # noqa: BLE001
            acts.append({'fleet_id': left[0], 'error': str(e)})
    _merge_moves_path().write_text(__import__('json').dumps(keep), 'utf-8')
    return acts


@action('enforce_merge_moves', '【会改动游戏】补发 merge_fleets {then_move_to_*} 登记的移动令：合并已落地（只剩一支）的就下移动令。'
        'war_loop 每 2 个游戏日自动调；不跑 war_loop、合并完（取消暂停过一天）后手动调一次', params={},
        skip_verify_if=lambda ctx, *a, **k: not _load_merge_moves())
def _enforce_merge_moves(ctx) -> dict:
    acts = enforce_merge_moves_live(ctx)
    return {'ok': all(a.get('ok', True) and not a.get('error') for a in acts), 'actions': acts, 'pending': len(_load_merge_moves())}


# ---------------- Emergency FTL (2026-12-03, minister: 1st Fleet combat-locked at the Firam starhold, move_fleet cannot leave) ----------------
@action('emergency_retreat', '【会改动游戏】紧急超光速跳跃（Emergency FTL）——和舰队界面的紧急撤退按钮一样：脱离战斗、离开星系，舰队进入"失踪"（MIA）'
        '一段时间后回到最近的我方星系，代价是可能损失 / 损伤部分船（游戏规则）。交战中 move_fleet 走不掉时用。游戏校验：不能移动、冷却中、无处可逃会被拒并给原因',
        params={'fleet_id': '我方舰队 ID', 'dry_run': '只校验，默认 false'})
def _emergency_retreat(ctx, fleet_id, dry_run: bool = False) -> dict:
    s = ctx.snapshot(60)
    fid = str(int(fleet_id))
    _, mc = s.country(str(s.player_country_id()))
    if fid not in {str(x.get('fleet')) for x in _as_list_any((mc.get('fleets_manager') or {}).get('owned_fleets')) if isinstance(x, dict)}:
        raise ValueError(f'舰队 {fid} 不是我方舰队')
    r = ctx.pipe().request('fleet_emergency_ftl', fleet_id=int(fid), dry_run=bool(dry_run))
    return {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run)}


# ---------------- Split ships off a fleet (2026-12-02, minister: detach a small escort from the main stack) ----------------
def _ship_size_of(s, ship_id) -> str | None:
    sh = (s._section('ships') or {}).get(str(ship_id)) or {}
    d = (s._section('ship_design') or {}).get(str((sh.get('ship_design_implementation') or {}).get('design'))) or {}
    st = _as_list_any(d.get('growth_stages'))
    return (st[0] if st and isinstance(st[0], dict) else d).get('ship_size')


@action('split_fleet', '【会改动游戏】从舰队里拆出几艘船组成新舰队——和舰队界面选中船点"新舰队"一样（命令 0x2560150，游戏校验：跃迁中 / 不允许离队的船会被拒）。'
        '三选一：ship_ids（指定船）/ count（任意 N 艘）/ ship_size + count（N 艘某尺寸，如 destroyer）。返回新舰队 ID（读内存等拆分落地）',
        params={'fleet_id': '原舰队 ID', 'ship_ids': '要拆出的船 ID 列表（可选）', 'count': '拆出几艘（可选）',
                'ship_size': '只拆这个尺寸的船（可选，配合 count）',
                'into_fleet_id': '可选：不建新舰队，把这些船转进这支现有舰队（同星系）', 'dry_run': '只校验，默认 false'})
def _split_fleet(ctx, fleet_id, ship_ids=None, count=None, ship_size=None, into_fleet_id=None, dry_run: bool = False) -> dict:
    import time
    s = ctx.snapshot(60)
    fid = str(int(fleet_id))
    me = str(s.player_country_id())
    _, mc = s.country(me)
    if fid not in {str(x.get('fleet')) for x in _as_list_any((mc.get('fleets_manager') or {}).get('owned_fleets')) if isinstance(x, dict)}:
        raise ValueError(f'舰队 {fid} 不是我方舰队')
    ships = [str(x) for x in _as_list_any(((s._section('fleet') or {}).get(fid) or {}).get('ships'))]
    if ship_ids is not None:
        want = [str(int(x)) for x in (ship_ids.split(',') if isinstance(ship_ids, str) else ship_ids)]
        bad = [x for x in want if x not in ships]
        if bad:
            raise ValueError(f'这些船不在舰队 {fid} 里：{bad}')
    else:
        if count is None:
            raise ValueError('要给 ship_ids，或 count（可加 ship_size）')
        pool = [x for x in ships if ship_size is None or _ship_size_of(s, x) == ship_size]
        if len(pool) < int(count):
            raise ValueError(f'舰队 {fid} 里{ship_size or ""}船只有 {len(pool)} 艘，不够 {count}')
        want = pool[:int(count)]
    if len(want) >= len(ships):
        raise ValueError('要拆出全部船等于没拆：至少留一艘在原舰队（整支调动用 move_fleet）')
    pipe = ctx.pipe()
    extra = {'into_fleet_id': int(into_fleet_id)} if into_fleet_id is not None else {}
    r = pipe.request('fleet_split', fleet_id=int(fid), ship_ids=','.join(want), dry_run=bool(dry_run), **extra)
    out = {'ok': bool(r.get('game_ok')), 'output': r.get('output'), 'dry_run': bool(dry_run), 'ship_ids': [int(x) for x in want]}
    if dry_run or not out['ok'] or into_fleet_id is not None:
        return out
    # The new fleet appears once the command executes: poll the live fleet table, then confirm with a dump
    before = {str(f['id']) for f in pipe.request('fleets_live', systems='').get('fleets') or []}
    for _ in range(20):
        time.sleep(0.3)
        now = {str(f['id']): f for f in pipe.request('fleets_live', systems='').get('fleets') or []}
        new = [k for k in now if k not in before and str(now[k].get('owner')) == me]
        if new:
            break
    s2 = ctx.snapshot(0)
    F2 = s2._section('fleet') or {}
    holder = next((k for k, f in F2.items() if isinstance(f, dict) and want[0] in {str(x) for x in _as_list_any(f.get('ships'))}), None)
    out['new_fleet_id'] = int(holder) if holder and holder != fid else None
    if out['new_fleet_id'] is None:
        out['warning'] = '没在存档里看到新舰队（游戏暂停时命令要到下一帧 / 下一天才执行？）——用 list_fleets 核对'
    return out


# ---------------- Escorts: a transport follows a given warfleet (2026-12-02: transports kept ending up a jump behind) ----------------
def _escort_path():
    from pathlib import Path
    return Path(__file__).resolve().parents[2] / '.claude' / 'skills' / 'stellaris-minister' / 'escorts.json'


_ESCORT_ORDERED: dict = {}  # follower -> destination system already ordered (war_loop process memory; avoids re-ordering)


def _load_escorts() -> dict:
    import json
    try:
        return json.loads(_escort_path().read_text('utf-8'))
    except (OSError, ValueError):
        return {}


@action('set_escort', '让运兵舰（或任何我方舰队）跟随一支军舰舰队：war_loop 每 2 个游戏日实时检查一次（enforce_escorts_live），'
        '护航舰队在别的星系就把它调过去（被动姿态）；护航舰队在航道上或正在交战时先不动，等它到了 / 打完再跟。只记在本地文件，不改游戏',
        params={'fleet_id': '跟随的舰队（运兵舰）', 'escort_fleet_id': '被跟随的军舰舰队', 'remove': 'true = 取消跟随（只给 fleet_id）'})
def _set_escort(ctx, fleet_id, escort_fleet_id=None, remove: bool = False) -> dict:
    import json
    E = _load_escorts()
    fid = str(int(fleet_id))
    if remove:
        E.pop(fid, None)
    else:
        if escort_fleet_id is None:
            raise ValueError('给 escort_fleet_id')
        E[fid] = str(int(escort_fleet_id))
    path = _escort_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(E, ensure_ascii=False, indent=1), 'utf-8')
    return {'ok': True, 'escorts': E, 'file': str(path)}


def enforce_escorts_live(ctx, base, live=None) -> list:
    """Live escort enforcement: a follower goes (passive) to its escort's destination while the escort moves, or to the
    escort's system when it is stationary; one order per target change. Reads memory only, never dumps."""
    E = _load_escorts()
    if not E:
        return []
    live = live or fleets_live(ctx, base)
    where = {str(f['id']): f['system'] for f in live['fleets']}
    # Only a fight against real warships blocks following. Minister 2410.03: 3rd Fleet spent three months "in combat" with enemy
    # transports at Annawan, which kept the transports waiting forever. Opponent class comes from the base snapshot.
    F = base._section('fleet') or {}
    fighting = set()
    for f in live['fleets']:
        for opp in f.get('combat') or []:
            cls = (F.get(str(opp)) or {}).get('ship_class')
            if cls in (None, 'shipclass_military', 'shipclass_starbase'):
                fighting.add(str(f['id']))
                break
    pipe = ctx.pipe()
    acts = []
    for fid, eid in E.items():
        if fid not in where or eid not in where:
            acts.append({'fleet_id': fid, 'status': 'fleet or escort gone'})
            continue
        es, fs = where[eid], where[fid]
        # One target per escort state: a moving escort (between systems, or passing through one with a target elsewhere) ->
        # its final destination; a stationary escort -> its system. Only re-order when that target changes.
        # Minister 2415: Transport Fleet 3 sat 4+ months at Dirmius - the old code alternated between "escort's current
        # system" and "escort's destination" every 2 game days, and every new move order restarts the FTL wind-up.
        emm = (F.get(eid) or {}).get('movement_manager') or {}
        dest = (emm.get('target_coordinate') or {}).get('origin')
        moving = es is None or (dest is not None and str(dest) != str(es))
        want = str(dest) if moving and dest is not None else (str(es) if es is not None else None)
        if want is None:
            continue
        if fs is not None and str(fs) == want:
            _ESCORT_ORDERED.pop(fid, None)
            continue  # already there
        if not moving and eid in fighting:
            # Do not send transports into an ongoing fight with warships / a starbase; follow once it is over
            acts.append({'fleet_id': fid, 'status': 'escort in combat, waiting', 'escort': eid})
            continue
        fmm = (F.get(fid) or {}).get('movement_manager') or {}
        own_target = (fmm.get('target_coordinate') or {}).get('origin')
        if _ESCORT_ORDERED.get(fid) == want or (own_target is not None and str(own_target) == want):
            continue  # already ordered there in this run, or the follower is already heading there (e.g. after a restart)
        try:
            planet = _system_target_planet(base, want)
            st = pipe.request('fleet_stance', fleet_id=int(fid), stance=0)  # stance before move (stance after a move cancels it)
            r = pipe.request('fleet_move', fleet_id=int(fid), target_id=int(planet), target_type=1, append=False, dry_run=False)
            if r.get('game_ok'):
                _ESCORT_ORDERED[fid] = want
            acts.append({'fleet_id': fid, 'to': base._system_name(want), 'escort': eid, 'ordered': bool(r.get('game_ok')),
                         'output': r.get('output'), 'stance': st.get('output'),
                         'why': 'escort moving: its destination' if moving else 'escort stationary: its system'})
        except Exception as e:  # noqa: BLE001
            acts.append({'fleet_id': fid, 'error': str(e)})
    return acts


@action('enforce_escorts', '【会改动游戏】立刻检查一次所有护航（set_escort）：跟随舰队不在护航舰队所在星系就调过去（被动）。war_loop 每 2 个游戏日自动调',
        params={},
        skip_verify_if=lambda ctx, *a, **k: not _load_escorts())
def _enforce_escorts(ctx) -> dict:
    return {'ok': True, 'actions': enforce_escorts_live(ctx, ctx.snapshot(None))}
