"""从 gamestate dump 里做按需查询 + 摘要。输出永远是小 dict，绝不把整段 gamestate 丢给模型。

战争迷雾（fog=True，默认）：大臣只能看到玩家帝国按游戏规则能看到的东西。
- 只列已接触的国家（玩家 relations_manager 里 contact=yes）；未接触的国家不出现，连数量也不给。
- 已接触的他国只给外交界面级信息：国名、类型、政体、思潮、理念、与我方关系、相对军力档位。不给库存、收支、政策、精确实力。
- 他国星球、舰队、内政：拒绝。query_gamestate 只能下钻我方自己的对象。
注意：迷雾只管"看到什么"；控制台作弊命令（cash 等）不归它管。

数据结构说明（v4.6.0，2026-11-29 对真实 dump 核对过）：
- country.capital / owned_planets / 星系 colonies 里是【殖民地 ID】（colony 表的键），不是星球 ID；星球自己有 colony 字段指过去。
- 人口数（num_pops / pop_group.size / 岗位 workforce）是游戏内部数值（4.x 人口组制，地球开局 5200），与界面显示的换算未核实。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from .clausewitz import GamestateFile
from .localisation import render, table


# Yes/no keys of one `relation` entry that say how two countries stand (save key names, seen in real saves). Our own
# rivalry is `is_rival=yes` in OUR entry about them; there is no key called `rivalry`.
RELATION_FLAGS = ('defensive_pact', 'research_agreement', 'commercial_pact', 'non_aggression_pledge', 'embassy',
                  'migration_access', 'guarantee', 'alliance', 'closed_borders', 'is_rival', 'subject', 'hostile')


class FogError(PermissionError):
    """战争迷雾拒绝：玩家帝国按游戏规则看不到这条信息。"""


def _f(x, default=None):
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def _as_list(x) -> list:
    if x is None:
        return []
    if isinstance(x, list):
        return list(x)
    return [x]


def _resources(d) -> dict[str, float]:
    if not isinstance(d, dict):
        return {}
    return {k: round(_f(v, 0.0), 2) for k, v in d.items() if _f(v) is not None}


def _loc(key: str | None, *prefixes: str) -> str | None:
    """本地化一个 key；可以给几个前缀依次尝试（如岗位 'civilian' → 'job_civilian'）。查不到返回原 key。"""
    if not key:
        return key
    t = table()
    for p in ('',) + prefixes:
        v = t.get(p + key)
        if v:
            return v
    return key


def _power_bucket(theirs: float | None, ours: float | None) -> str | None:
    """相对实力档位（迷雾模式下替代精确数字）。"""
    if theirs is None or ours is None or ours <= 0:
        return None
    r = theirs / ours
    if r >= 2.0:
        return '远强于我'
    if r >= 1.2:
        return '略强于我'
    if r > 0.83:
        return '与我相当'
    if r > 0.5:
        return '略弱于我'
    return '远弱于我'


_REQUIRED_SECTIONS = ('date', 'player', 'country')
_LOAD_TRIES = 8


def _days_until(now, then) -> int | None:
    """Game days from `now` to `then` ('Y.M.D', 12 months of 30 days); None when either is not a date."""
    try:
        a, b = ([int(x) for x in str(d).split('.')] for d in (now, then))
        if len(a) != 3 or len(b) != 3:
            return None
        return (b[0] - a[0]) * 360 + (b[1] - a[1]) * 30 + (b[2] - a[2])
    except (TypeError, ValueError):
        return None


def fleet_arrival(today, mm) -> str | None:
    """Expected arrival date of a fleet (movement_manager): path.date while the fleet moves and the date lies ahead, else None.
    An idle fleet keeps the date of its last path (minister 2392.07: Transport Fleet 17 idle at Bidiza showed "arrives 2390.09.01")."""
    mm = mm if isinstance(mm, dict) else {}
    if not mm.get('state') or mm.get('state') == 'move_idle':
        return None
    date = (mm.get('path') or {}).get('date')
    left = _days_until(today, date)
    return date if left is not None and left > 0 else None


STALL_DAYS_PER_LENGTH = 10.0  # healthy journeys measure ~0.5-3 days per lane length unit, wind-up included
# Sublight legs inside systems (fleet position -> jump point, arrival point -> target) dominate short trips: 2451.11 one-jump
# trips measured 94 days for lane 41 + sublight 691 and 60 days for 46 + 468, an 11-jump trip 469 days for 241 + 4112 (about
# 0.11-0.14 days per sublight unit overall). Lane length alone flagged one-jump trips as stalled (minister 2450.12, 1st / 2nd Fleet).
STALL_DAYS_PER_SUBLIGHT = 0.5
STALL_MIN_DAYS = 120
# A partial path (the save holds long trips in pieces, see move_stall) is extended to the target by the shortest lane route;
# its sublight legs are unknown and counted as this much per jump (2451.11: 4112 sublight over 11 jumps).
STALL_SUBLIGHT_PER_JUMP = 400.0


def _lane_route(G: dict, src: str, dst: str) -> tuple | None:
    """(lane length, jumps) of the shortest hyperlane route src -> dst (Dijkstra, no borders), or None."""
    import heapq
    src, dst = str(src), str(dst)
    best, todo = {src: 0.0}, [(0.0, 0, src)]
    while todo:
        d, j, cur = heapq.heappop(todo)
        if cur == dst:
            return d, j
        if d > best.get(cur, float('inf')):
            continue
        for h in _as_list((G.get(cur) or {}).get('hyperlane')):
            if not isinstance(h, dict):
                continue
            try:
                nd = d + float(h.get('length') or 0)
            except (TypeError, ValueError):
                continue
            nxt = str(h.get('to'))
            if nd < best.get(nxt, float('inf')):
                best[nxt] = nd
                heapq.heappush(todo, (nd, j + 1, nxt))
    return None


def _path_distances(mm: dict, G: dict) -> tuple:
    """(systems, lane length or None when a lane is unknown, sublight distance inside systems) of a movement_manager path."""
    import math
    start = mm.get('coordinate') or {}
    pts = [start] + [n.get('coordinate') or {} for n in _as_list((mm.get('path') or {}).get('node')) if isinstance(n, dict)]
    pts = [p for p in pts if str(p.get('origin')) not in ('4294967295', 'None')]
    systems, lane, sub = [], 0.0, 0.0
    for p in pts:
        if str(p.get('origin')) not in systems:
            systems.append(str(p.get('origin')))
    for a, b in zip(pts, pts[1:]):
        oa, ob = str(a.get('origin')), str(b.get('origin'))
        if oa == ob:
            try:
                sub += math.hypot(float(a.get('x')) - float(b.get('x')), float(a.get('y')) - float(b.get('y')))
            except (TypeError, ValueError):
                pass
        elif lane is not None:
            h = next((h for h in _as_list((G.get(oa) or {}).get('hyperlane')) if isinstance(h, dict) and str(h.get('to')) == ob), None)
            try:
                lane += float(h.get('length') or 0) if h else float('nan')
            except (TypeError, ValueError):
                lane = None
            if lane is not None and lane != lane:
                lane = None
    return systems, lane, sub


def move_stall(s, fid) -> dict | None:
    """{why, days_left, length, path_end, target} when one of our fleets holds a move order the game is not carrying out, else None.

    Minister 2408.04: fleets 727 / 1514 sat at Feggor for 5 months in state move_wind_up; path.date lay 4 years ahead for a
    path of lane length 22 (65.9 days per unit; healthy trips measure 0.5-3), the path ended at Furud while the target was
    Nomotar, and every days_est calibrated on them came out ~100x too slow. The game's reason is not known (TODO(RE))."""
    F = s._section('fleet') or {}
    f = F.get(str(fid)) or {}
    mm = f.get('movement_manager') or {}
    if not mm.get('state') or mm.get('state') == 'move_idle':
        return None
    # minister 2459 (Entropy's Maw 276): a fleet held in a live battle (a hostile starbase) or between systems it has left
    # is not a stalled order; "re-issue move_fleet" would be wrong advice there.
    if str((mm.get('coordinate') or {}).get('origin')) in ('4294967295', 'None') or combat_opponents(f, F)[0]:
        return None
    left = _days_until(s.date, (mm.get('path') or {}).get('date'))
    if left is None or left < STALL_MIN_DAYS:
        return None
    G = s._section('galactic_object') or {}
    systems, length, sub = _path_distances(mm, G)
    target = str((mm.get('target_coordinate') or {}).get('origin'))
    end = systems[-1] if systems else None
    partial = None
    if length is not None and end and target not in ('4294967295', 'None') and end != target:
        # minister 2454: 2nd Fleet 727 showed STALLED on a healthy long trip. The save holds long trips in pieces (dump
        # 2454.08.19: 6 fleets in move_wind_up with a one-jump path to targets 5-17 jumps out) while path.date is for the
        # whole trip: count the rest of the way by the shortest lane route; no route = lanes unknown.
        rest = _lane_route(G, end, target)
        if rest is None:
            length = None
        else:
            partial = rest
            length += rest[0]
            sub += STALL_SUBLIGHT_PER_JUMP * rest[1]
    if length is None:
        if left < 720:
            return None  # lanes unknown: only a two-year eta counts as stalled
        allowed = None
    else:
        allowed = STALL_DAYS_PER_LENGTH * length + STALL_DAYS_PER_SUBLIGHT * sub
        if left <= allowed:
            return None
    why = (f"the game's arrival date is {left} days away for {length:.0f} lane length + {sub:.0f} sublight distance (at most "
           f"{allowed:.0f} days expected; healthy trips take 0.5-3 days per lane unit + ~0.15 per sublight unit)"
           if allowed is not None else f"the game's arrival date is {left} days away")
    if end and target not in ('4294967295', 'None') and end != target:
        why += (f'; the saved path ends at {s._system_name(end) or end}'
                + (f' and {partial[1]} more jump(s) to the target {s._system_name(target) or target} are counted'
                   if partial else f', not at the target {s._system_name(target) or target}'))
    why += f" (state {mm.get('state')})"
    return {'why': why, 'days_left': left, 'length': length, 'sublight': round(sub), 'path_end': end, 'target': target}


def combat_opponents(f: dict, fleets: dict) -> tuple[list, list]:
    """(live, gone): opponent fleet ids in a fleet's combat.in_combat_with; gone = ids no longer in the save's fleet section.

    Minister 2449.07-08: fleets 50334637 / 727 at Saphiban showed in combat vs 16777532 for 50 days after that fleet had left
    the save; move_fleet warned "the move waits until the battle ends" and war_guard / war_map treated them as busy. Only live
    opponents mean a fight. Whether the game itself still holds a move back on such a record is not known (TODO(RE))."""
    fleets = fleets if isinstance(fleets, dict) else {}
    live, gone = [], []
    for x in _as_list(((f or {}).get('combat') or {}).get('in_combat_with')):
        o = x.get('fleet') if isinstance(x, dict) else x
        if o is None or str(o) in ('4294967295', 'None', ''):
            continue
        (live if isinstance(fleets.get(str(o)), dict) else gone).append(str(o))
    return live, gone


def is_federation_fleet(f: dict, ships: dict, designs: dict) -> bool:
    """True when every ship of the fleet uses a design with ship_owner_type = federation (a federation fleet).

    Minister 2454: merge_fleets [33555151, 150998267] was refused by the game: "You cannot merge your own fleets with
    Federation fleets." The fleet, its owned_fleets entry and its ships carry no owner / federation key; the design does.
    Dump 2454.08.19: Typhoon, Tsunami, 100666675 and 150998267 are all-federation designs, our own fleets have none.
    Verified on that one refusal; whether two federation fleets merge with each other is not tested (TODO(RE))."""
    ids = _as_list((f or {}).get('ships'))
    if not ids or not isinstance(ships, dict) or not isinstance(designs, dict):
        return False
    for i in ids:
        d = str(((ships.get(str(i)) or {}).get('ship_design_implementation') or {}).get('design'))
        if (designs.get(d) or {}).get('ship_owner_type') != 'federation':
            return False
    return True


def missing_in_action(f: dict) -> dict | None:
    """{type, back_on} for a fleet that is off the map after a retreat, else None. The one place that decides this.

    Neither sign is enough alone: mia_type stays in the save for good after the fleet is back, and a fleet between two
    systems of an ordinary hyperlane jump (state move_galaxy) is in no system either (origin 4294967295). In 92 saves all
    34 such jumps had no return_date and all 412 missing fleets had one. return_date is the day it comes back;
    movement_manager.path.date is the plan of the journey before, up to three years earlier (live dump 2255.01.01)."""
    mm = f.get('movement_manager') or {}
    if not f.get('mia_type') or str((mm.get('coordinate') or {}).get('origin')) not in ('4294967295', 'None'):
        return None
    if mm.get('state') == 'move_galaxy' and not f.get('return_date'):
        return None
    return {'type': f['mia_type'], 'back_on': f.get('return_date')}


def stale_mia_record(f: dict) -> str | None:
    """The mia_type a fleet still carries although it is back on the map (missing_in_action says no), else None.
    Common and normally harmless; repair_status lists it as one candidate when a fleet does not repair."""
    return f.get('mia_type') if f.get('mia_type') and missing_in_action(f) is None else None


STUCK_COMBAT_MIN_DAYS = 30


def _date_days(d) -> int | None:
    try:
        y, m, dd = (int(x) for x in str(d).split('.'))
        return y * 360 + (m - 1) * 30 + (dd - 1)
    except (TypeError, ValueError):
        return None


def stuck_combat_record(f: dict, fleets: dict, today) -> dict | None:
    """{start_date, start_system, days} for a fleet whose combat record never closed, else None.

    An ordinary fight resets fleet.combat.start_date to 0.01.01 when it ends. Campaign 9 (dump 2451.05.18): Black Tide kept
    start_date 2441.04.27 (begun in system 472, now at Sol), Typhoon 2434.02.15, 3rd Fleet 2449.12.15, with no opponent in
    in_combat_with, and none of them regained hull or armor for years, not even component regen, while Storm Surge beside
    them (start 0.01.01) did. Correlation only: that the record is what blocks repair is TODO(RE). A record younger than
    STUCK_COMBAT_MIN_DAYS or with a live opponent is a battle, not a stuck record."""
    c = (f or {}).get('combat') or {}
    sd = c.get('start_date')
    start, now = _date_days(sd), _date_days(today)
    if start is None or start <= 0 or now is None or now - start < STUCK_COMBAT_MIN_DAYS:
        return None
    if combat_opponents(f, fleets)[0]:
        return None
    o = str((c.get('start_coordinate') or {}).get('origin'))
    return {'start_date': sd, 'start_system': int(o) if o.isdigit() and o != '4294967295' else None, 'days': now - start}


def research_queue(c: dict) -> dict:
    """What each research field of a country is working on, front first; None = nothing chosen (the key is absent then).
    tech_status.<area>_queue items are { technology="tech_x" progress= date= } (verified 2026-11-29) or
    { special_project=<id> progress= date= }: a special project that needs no ship is researched by the field itself. It is
    the FIRST item; the technology keeps its place behind it with its progress frozen and advances again once the project is
    gone (92 saves scanned and campaign 9's autosaves followed 2240.01 - 2242.06, 2026-12-18)."""
    ts = c.get('tech_status') or {}
    names = {str(p.get('id')): p.get('special_project')
             for p in _as_list((c.get('events') or {}).get('special_project')) if isinstance(p, dict)}
    out = {}
    for a in ('physics', 'society', 'engineering'):
        rows, behind = [], False
        for x in _as_list(ts.get(f'{a}_queue')):
            if not isinstance(x, dict):
                continue
            prog = _f(x.get('progress'))
            if x.get('special_project') is not None:
                pid = str(x['special_project'])
                row = {'key': f'special_project:{pid}', 'name': names.get(pid) or f'special project {pid}',
                       'kind': 'special_project', 'special_project_id': int(pid), 'since': x.get('date')}
                behind = True
            else:
                row = {'key': x.get('technology'), 'name': _loc(x.get('technology')), 'since': x.get('date')}
                if behind:
                    row['waiting_behind_special_project'] = True
            if prog is not None:
                row['progress'] = round(prog, 1)
            rows.append(row)
        out[a] = rows or None
    return out


class Snapshot:
    def __init__(self, path: str | Path, fog: bool = True):
        # A dump read while the game is rewriting it lacks its first sections (minister 2284.03: no 'player', date None ->
        # KeyError in ground_combat_status and war_loop exited). Re-read until the required sections are there.
        import time
        for i in range(_LOAD_TRIES):
            self.gs = GamestateFile.load(path)
            missing = [k for k in _REQUIRED_SECTIONS if k not in self.gs.index]
            if not missing:
                break
            if i == _LOAD_TRIES - 1:
                raise RuntimeError(f'gamestate dump {path} is incomplete after {_LOAD_TRIES} reads (missing {missing}); '
                                   'the game may still be writing it - export again')
            time.sleep(0.5)
        self.path = Path(path)
        self.fog = fog

    # ---------------- 基础 ----------------
    @property
    def date(self) -> str | None:
        return self.gs.scalar('date')

    def player_country_id(self) -> str | None:
        for entry in _as_list(self.gs.section('player')):
            if isinstance(entry, dict) and 'country' in entry:
                return entry['country']
        return None

    def countries(self) -> dict:
        self._pre_communications()
        return self.gs.section('country')

    def _pre_communications(self) -> dict:
        """{country id: the name the game shows for it} for empires we have contact with but no communications yet (first
        contact in progress or aborted). Save of 2224.01.01: such a relation of ours has contact=yes, no communications
        and pre_communications_name (e.g. { key="Werewolves" }, the name of the first contact). Under fog the country's
        name and adjective are replaced by that name in the parsed section itself, so no reader can print the real one
        (minister 2224: a popup and list_first_contacts named an empire the game still listed as "Werewolves").
        Primitives carry the same fields but have no first contact; what the UI calls them before communications is
        not verified, so they are left as they were. TODO(RE): species / flag / government of such an empire are still
        in the dict; tools reach them only through known_country_ids, which leaves these empires out."""
        pc = getattr(self, '_pre_comm', None)
        if pc is None:
            pc = {}
            C = self.gs.section('country')
            pid = self.player_country_id()
            me = C.get(pid) if pid is not None else None
            rels = ((me.get('relations_manager') or {}).get('relation')) if isinstance(me, dict) else None
            for r in _as_list(rels):
                if (not isinstance(r, dict) or r.get('contact') != 'yes' or r.get('communications') == 'yes'
                        or r.get('country') is None):
                    continue
                cid = str(r['country'])
                c = C.get(cid)
                if not isinstance(c, dict) or c.get('type') == 'primitive':
                    continue
                pc[cid] = r.get('pre_communications_name') or {'key': 'Unknown aliens'}
                if self.fog:
                    C[cid] = {**c, 'name': pc[cid], 'adjective': pc[cid]}
            self._pre_comm = pc
        return pc

    def pre_communications_ids(self) -> set[str]:
        """Empires we have found but cannot talk to yet: only their pre-communications name is known."""
        return set(self._pre_communications())

    def _section(self, key: str) -> dict:
        if key == 'country':
            return self.countries()
        try:
            v = self.gs.section(key)
        except KeyError:
            return {}
        return v if isinstance(v, dict) else {}

    def country(self, cid: str | None) -> tuple[str, dict]:
        cid = str(cid or self.player_country_id())
        c = self.countries().get(cid)
        if not isinstance(c, dict):
            raise KeyError(f'没有 id={cid} 的国家')
        return cid, c

    def country_or_empty(self, cid) -> dict:
        """The block of another country, {} when the save no longer has it: a country that died or was absorbed stays
        in war participant lists and stored records (minister 2411: Othari 16777225 vanished, the stall hook raised)."""
        c = self.countries().get(str(cid)) if cid is not None else None
        return c if isinstance(c, dict) else {}

    def _relations(self, cid: str) -> list[dict]:
        _, c = self.country(cid)
        return [r for r in _as_list((c.get('relations_manager') or {}).get('relation')) if isinstance(r, dict)]

    def known_country_ids(self) -> set[str]:
        """Countries the player knows (itself included): contact=yes, minus the empires without communications yet
        (pre_communications_ids) - the game shows those under an alias and opens no diplomacy, intel or war screen
        for them."""
        pid = self.player_country_id()
        known = {pid}
        for r in self._relations(pid):
            if r.get('contact') == 'yes' and r.get('country'):
                known.add(str(r['country']))
        return known - self.pre_communications_ids()

    def _require_own(self, cid: str, what: str) -> None:
        if self.fog and cid != self.player_country_id():
            raise FogError(f'战争迷雾：看不到他国的{what}（只能查询我方）')

    def _require_known(self, cid: str) -> None:
        if self.fog and cid not in self.known_country_ids():
            raise FogError('战争迷雾：没有与这个国家接触过，无从知晓')

    def _system_name(self, sid) -> str | None:
        s = self._section('galactic_object').get(str(sid))
        return render(s.get('name')) if isinstance(s, dict) else None

    def _leader_name(self, lid) -> str | None:
        ld = self._section('leaders').get(str(lid))
        if not isinstance(ld, dict):
            return None
        n = ld.get('name')
        return render(n.get('full_names') if isinstance(n, dict) and 'full_names' in n else n)

    def _colony_to_planet(self) -> dict[str, str]:
        if not hasattr(self, '_c2p'):
            self._c2p = {str(p['colony']): pid for pid, p in (self._section('planets').get('planet') or {}).items()
                         if isinstance(p, dict) and p.get('colony')}
        return self._c2p

    def _military_power(self, cid: str) -> float | None:
        c = self.countries().get(cid)
        return _f(c.get('military_power')) if isinstance(c, dict) else None

    # ---------------- 帝国概况 ----------------
    def empire_summary(self, cid: str | None = None) -> dict:
        cid, c = self.country(cid)
        pid = self.player_country_id()
        gov = c.get('government') or {}
        base = {
            'country_id': cid,
            'name': render(c.get('name')),
            'date': self.date,
            'is_player': cid == pid,
            'type': c.get('type'),
            'government': gov.get('type'),
            'authority': gov.get('authority'),
            'civics': _as_list(gov.get('civics')),
            'origin': gov.get('origin'),
            'ethics': _as_list((c.get('ethos') or {}).get('ethics')),
        }
        if cid != pid:
            self._require_known(cid)
            if self.fog:
                base['military_power_vs_us'] = _power_bucket(self._military_power(cid), self._military_power(pid))
                base['_fog'] = '迷雾模式：他国只显示外交界面级信息'
                return base
        budget = (c.get('budget') or {}).get('current_month') or {}
        econ = ((c.get('modules') or {}).get('standard_economy_module') or {}).get('resources')
        fleets = self.fleets_of(cid, include_stations=True, _skip_fog=True)
        policies = {p.get('policy'): p.get('selected') for p in _as_list(c.get('active_policies')) if isinstance(p, dict)}
        balance = {k: v for k, v in _resources(_flatten_budget(budget.get('balance'))).items() if v}
        trades = monthly_trade_effect(budget, self._section('market').get('monthly_trades'), cid)
        base.update({
            'stockpile': _resources(econ),
            # monthly_balance = the budget's own balance: jobs, upkeep, stations. The monthly market orders are NOT in it
            # (minister, campaign 9 2207: energy printed +47.9 while the stock fell 16 a month) - monthly_net has both.
            'monthly_balance': balance,
            'monthly_trades': trades,
            'monthly_net': {k: round(balance.get(k, 0.0) + trades.get(k, 0.0), 2)
                            for k in list(balance) + [t for t in trades if t not in balance]},
            'military_power': _f(c.get('military_power')),
            'tech_power': _f(c.get('tech_power')),
            'victory_rank': c.get('victory_rank'),
            'naval_capacity_used': c.get('used_naval_capacity'),
            'empire_size': c.get('empire_size'),
            'pops_internal': c.get('num_sapient_pops'),
            'num_planets': len(self.planets_of(cid, _skip_fog=True)),
            'num_military_fleets': sum(1 for f in fleets if f['class'] == 'shipclass_military'),
            'num_fleets_all': len(fleets),
            'ruler': self._leader_name(c.get('ruler')),
            'policies': policies,
            'next_election': c.get('next_election'),
            '_notes': 'pops_internal 是游戏内部人口数值；num_fleets_all 含科研船、工程船、恒星基地和各类空间站',
        })
        return base

    def list_countries(self, include_non_default: bool = False) -> list[dict]:
        out = []
        pid = self.player_country_id()
        known = self.known_country_ids() if self.fog else None
        pre = self.pre_communications_ids() if self.fog else set()
        ours = self._military_power(pid)
        for cid, c in self.countries().items():
            if not isinstance(c, dict):
                continue
            if known is not None and cid not in known and cid not in pre:
                continue
            ctype = c.get('type')
            if not include_non_default and ctype != 'default':
                continue
            if cid in pre:
                out.append({'country_id': cid, 'name': render(c.get('name')), 'type': ctype, 'is_player': False,
                            'communications': False, 'note': 'first contact in progress: only this name is known'})
                continue
            row = {'country_id': cid, 'name': render(c.get('name')), 'type': ctype, 'is_player': cid == pid}
            if self.fog and cid != pid:
                row['military_power_vs_us'] = _power_bucket(_f(c.get('military_power')), ours)
            else:
                row.update({'military_power': _f(c.get('military_power')), 'tech_power': _f(c.get('tech_power')),
                            'victory_rank': c.get('victory_rank')})
            out.append(row)
        return out

    # ---------------- 星球 ----------------
    def planets_of(self, cid: str, _skip_fog: bool = False) -> list[dict]:
        if not _skip_fog:
            self._require_own(cid, '星球')
        planets = self._section('planets').get('planet') or {}
        colonies = self._section('colony')
        out = []
        # Speed: with a lazily parsed planet map, pre-filter on the raw owner line (planet fields sit at 3 tabs) instead of
        # parsing all ~6400 planets; the parsed owner is still checked below
        if hasattr(planets, 'keys_matching'):
            rx = re.compile(rb'\n\t\t\towner=' + str(cid).encode() + rb'\r?\n')
            pairs = [(pid, planets.get(pid)) for pid in planets.keys_matching(rx)]
        else:
            pairs = planets.items()
        for pid, p in pairs:
            if isinstance(p, dict) and p.get('owner') == str(cid):
                col = colonies.get(str(p.get('colony'))) or {}
                out.append({'planet_id': pid, 'name': render(p.get('name')),
                            'class': _loc(p.get('planet_class')), 'size': p.get('planet_size'),
                            'system': self._system_name((p.get('coordinate') or {}).get('origin')),
                            'designation': _loc(col.get('final_designation')),
                            'stability': _f(col.get('stability')),
                            'pops_internal': col.get('num_pops')})
        return out

    def ownerless_colony(self, planet_id) -> dict | None:
        """A planet that keeps a colony but has no owner and no controller, in a system we own (the planet view shows it);
        None for any other planet. Minister campaign 10, 2235.01: San Lucas 401 after the abandoned-terraforming mutants won
        (events colony.105 / colony.113): the mutant faction country is gone, colony 69 stayed with no owner and no pops.
        The game refuses to land armies there ("Planet must be colonized before armies can land",
        FLEETORDER_LAND_ARMIES_COLONIZE_FIRST: its land check wants an owner) and colonize refuses a planet with a colony."""
        p = ((self._section('planets') or {}).get('planet') or {}).get(str(planet_id))
        if not isinstance(p, dict) or p.get('colony') is None or p.get('owner') is not None \
                or p.get('controller') is not None:
            return None
        flags = sorted(p['flags']) if isinstance(p.get('flags'), dict) else []
        if 'pre_sapient_planet' in flags:  # pre-sapients also keep an ownerless colony (2235.07 dump: 973, 1390, 2939, 4306)
            return None
        sysid = str((p.get('coordinate') or {}).get('origin'))
        if self.fog and sysid not in self.owned_system_ids():
            return None
        col = self._section('colony').get(str(p.get('colony'))) or {}
        groups = self._section('pop_groups')
        sizes = [_f((groups.get(str(g)) or {}).get('size')) for g in _as_list(col.get('pop_groups'))]
        oo = p.get('original_owner')
        out = {'planet_id': str(planet_id), 'name': render(p.get('name')), 'system_id': sysid,
               'system': self._system_name(sysid), 'class': _loc(p.get('planet_class')), 'size': p.get('planet_size'),
               'ownerless_colony': True, 'colony_id': str(p.get('colony')), 'owner': None, 'controller': None,
               'original_owner': oo, 'original_owner_is_us': oo is not None and str(oo) == str(self.player_country_id()),
               'pop_groups': len(sizes), 'pops_internal': round(sum(sizes), 2),
               'housing_usage': _f(col.get('housing_usage')), 'purge': col.get('purge'),
               'designation': _loc(col.get('final_designation')), 'planet_flags': flags}
        text = (f'{out["name"]} ({out["system"]}) keeps colony {out["colony_id"]} but has no owner and no controller '
                f'({len(sizes)} pop groups). The game refuses to land armies on a planet with no owner ("Planet must be '
                'colonized before armies can land"), and colonize refuses a planet that has a colony: no player command is '
                'known that takes it.')
        if 'terraforming_mutants_won' in flags:
            text += (' Planet flag terraforming_mutants_won (event colony.113, the abandoned terraforming project): the game '
                     'hands it back through colony.114 when the planet is conquered, which needs an owner to invade.')
        out['text'] = text
        return out

    def planet_detail(self, planet_id: str) -> dict:
        p = (self._section('planets').get('planet') or {}).get(str(planet_id))
        if not isinstance(p, dict):
            raise KeyError(f'没有 id={planet_id} 的星球')
        owner = p.get('owner')
        if self.fog and owner != self.player_country_id():
            oc = self.ownerless_colony(planet_id)
            if oc:
                return oc
            raise FogError('战争迷雾：只能查看我方星球的内部情况')
        col = self._section('colony').get(str(p.get('colony'))) or {}
        districts = self._section('districts')
        buildings = self._section('buildings')
        jobs = self._section('pop_jobs')
        groups = self._section('pop_groups')
        species = self._section('species_db')

        d_list = []
        for did in _as_list(col.get('districts')):
            d = districts.get(str(did))
            if isinstance(d, dict):
                d_list.append({'type': _loc(d.get('type')), 'level': d.get('level')})
        b_list = []
        for bid in _as_list(col.get('buildings_cache')):
            b = buildings.get(str(bid))
            if isinstance(b, dict):
                b_list.append(_loc(b.get('type')))
        j_list = []
        for jid in _as_list(col.get('pop_jobs')):
            j = jobs.get(str(jid))
            if not isinstance(j, dict):
                continue
            wf, mx = _f(j.get('workforce'), -1), _f(j.get('max_workforce'), -1)
            if wf > 0 or mx > 0:
                j_list.append({'job': _loc(j.get('type'), 'job_'), 'workforce': wf, 'max_workforce': mx if mx >= 0 else None})
        g_list = []
        for gid in _as_list(col.get('pop_groups')):
            g = groups.get(str(gid))
            if not isinstance(g, dict):
                continue
            key = g.get('key') or {}
            sp = species.get(str(key.get('species'))) or {}
            g_list.append({'species': render(sp.get('name')), 'stratum': key.get('category'),
                           'size_internal': _f(g.get('size')), 'happiness': _f(g.get('happiness')),
                           'growth_last_month': _f(g.get('last_month_growth'))})

        q_list = self.build_queue_rows(p, planet_id)
        return {
            'planet_id': str(planet_id), 'name': render(p.get('name')),
            'class': _loc(p.get('planet_class')), 'size': p.get('planet_size'),
            'system': self._system_name((p.get('coordinate') or {}).get('origin')),
            'designation': _loc(col.get('final_designation')),
            'governor': self._leader_name(col.get('governor')),
            'stability': _f(col.get('stability')), 'crime': _f(col.get('crime')),
            'free_amenities_internal': _f(col.get('free_amenities')),
            'housing_internal': {'used': _f(col.get('housing_usage')), 'total': _f(col.get('total_housing'))},
            'pops_internal': _f(col.get('num_pops')),
            'districts': d_list, 'buildings': b_list, 'jobs': j_list, 'pop_groups': g_list,
            'build_queue': q_list,
            '_notes': '*_internal 为游戏内部数值（4.x 人口组制），与界面显示的换算未核实',
        }

    def build_queue_rows(self, p: dict, planet_id) -> list[dict]:
        """A planet's build queue in build order (campaign 9, 2207: the minister read the old list, which came out in
        item-id order, as the build order and planned around a factory that was in fact second in line).
        The order is `construction.queue_mgr.queues[<build_queue>].items`; an item's own entry does not carry it.
        Timing assumes one progress point per day and `simultaneous` items at a time (not verified against
        build-speed modifiers), so the fields are named *_days_est."""
        queue_id = str(p.get('build_queue')) if p.get('build_queue') else None
        if not queue_id:
            return []
        return self.queue_item_rows(queue_id, p, planet_id)

    def army_queue_ids(self, planet_id) -> list[str]:
        """Our army recruitment queue(s) at a planet. Recruiting does not use the planet's build_queue: each planet has its
        own `construction.queue_mgr.queues` entry with type=army, location {type=2 id=<planet id>} (dump 2662.09: Hope 6238
        -> queue 7037, Foosh'ro 267 -> queue 117; minister 2662.09 read planet_queue, saw nothing, and thought 40 recruits
        were lost)."""
        me = str(self.player_country_id())
        queues = ((self._section('construction') or {}).get('queue_mgr') or {}).get('queues') or {}
        return [str(q) for q, v in queues.items() if isinstance(v, dict) and v.get('type') == 'army'
                and str(v.get('owner')) == me and str((v.get('location') or {}).get('type')) == '2'
                and str((v.get('location') or {}).get('id')) == str(planet_id)]

    def army_queue_rows(self, p: dict, planet_id) -> list[dict]:
        """Rows of our army recruitment queue(s) at a planet, in build order (same row shape as build_queue_rows)."""
        rows: list[dict] = []
        for q in self.army_queue_ids(planet_id):
            for r in self.queue_item_rows(q, p, planet_id):
                r['position'] = len(rows) + 1
                rows.append(r)
        return rows

    def queue_item_rows(self, queue_id: str, p: dict, planet_id) -> list[dict]:
        con = self._section('construction') or {}
        items = (con.get('item_mgr') or {}).get('items') or {}
        queue = ((con.get('queue_mgr') or {}).get('queues') or {}).get(queue_id)
        order = [str(i) for i in _as_list((queue or {}).get('items'))] if isinstance(queue, dict) else []
        # an item the queue entry does not list (should not happen) still shows, after the ordered ones
        order += [str(i) for i, it in items.items() if isinstance(it, dict) and str(it.get('queue')) == queue_id and str(i) not in order]
        try:
            parallel = max(1, int(float((queue or {}).get('simultaneous') or 1)))
        except (TypeError, ValueError):
            parallel = 1
        rows, lanes = [], [0.0] * parallel
        for iid in order:
            it = items.get(iid)
            if not isinstance(it, dict):
                continue
            what = {k[len('buildable_'):]: (dict(v) if isinstance(v, dict) else v) for k, v in it.items() if k.startswith('buildable_')}
            key = zone = None
            for v in what.values():
                if isinstance(v, dict):
                    # the save's "planet" in a buildable is the colony id (Concord: planet 216 / colony 60): show the planet id
                    if str(v.get('planet')) == str(p.get('colony')):
                        v['planet'] = str(planet_id)
                    key = key or next((str(v[k]) for k in ('building', 'district', 'zone_type', 'type', 'army', 'army_type')
                                       if isinstance(v.get(k), str)), None)
                    zone = zone or v.get('zone')
            done, need = _f(it.get('progress')) or 0.0, _f(it.get('progress_needed')) or 0.0
            left = max(0.0, need - done)
            lane = min(range(parallel), key=lanes.__getitem__)
            start = lanes[lane]
            lanes[lane] = start + left
            rows.append({'position': len(rows) + 1, 'item_id': iid, 'kind': next(iter(what), None), 'key': key,
                         'name': _loc(key) if key else None, 'zone': str(zone) if zone is not None else None,
                         'what': what, 'progress': f"{it.get('progress')}/{it.get('progress_needed')}",
                         'in_progress': done > 0, 'remaining_days_est': round(left), 'starts_in_days_est': round(start),
                         'done_in_days_est': round(start + left), 'cost': _resources(it.get('resources'))})
        return rows

    # ---------------- 舰队 ----------------
    _STATION_CLASSES = {'shipclass_starbase', 'shipclass_mining_station', 'shipclass_research_station',
                        'shipclass_observation_station'}

    _QUEUE_SHOWN = 8

    @staticmethod
    def build_order_progress(node: dict) -> dict:
        """building / can_reach / progress / cost / paid of a build_orbital_station_order node (meaning: see _order_row)."""
        row = {'building': node.get('in_progress') == 'yes' or (_f(node.get('progress')) or 0) > 0}
        if node.get('can_reach') in ('yes', 'no'):
            row['can_reach'] = node['can_reach'] == 'yes'
        if node.get('progress') not in (None, '0', 0) and _f(node.get('progress')):
            row['progress'] = _f(node['progress'])
        if node.get('cost') not in (None, '0', 0) and _f(node.get('cost')):
            row['cost'] = _f(node['cost'])
        if isinstance(node.get('resources'), dict) and node['resources']:
            row['paid'] = {k: _f(v) for k, v in node['resources'].items()}
        return row

    def _project_target(self, project_id: int) -> dict:
        """{project_id, project, system} of one of our special projects, as the situation log names it."""
        if getattr(self, '_project_rows', None) is None:
            from .actions_expansion import _special_projects
            self._project_rows = {p['project_id']: p for p in _special_projects(self)}
        p = self._project_rows.get(project_id) or {}
        row = {'project_id': project_id, 'project': p.get('title') or p.get('what'), 'system': p.get('system')}
        return {k: v for k, v in row.items() if v is not None}

    def _order_row(self, name: str, node) -> dict:
        """One order as the fleet view's order list shows it: what, and on which planet / in which system.
        The target sits on the order itself or on one of its nested sub_orders (walked with a loop, never recursion)."""
        row = {'order': name}
        if isinstance(node, dict) and node.get('class'):
            row['class'] = node['class']  # build_orbital_station_order: shipclass_starbase / _mining_station / ...
        if name == 'build_orbital_station_order' and isinstance(node, dict):
            # Save fields of a build order (campaign 9 dumps, 2247): in_progress yes|no, progress, cost, resources = what
            # was paid, can_reach. The save has NO start date and no days left. Observed: orders at progress 9 -> 13, 28
            # and 29 all still had in_progress=no and cost=0 (in_progress=yes was never seen), so in_progress alone would
            # call a build that is under way "not started": building = progress > 0 or in_progress. The unit of
            # progress is not established (probably days), so it is passed on raw, never converted.
            row.update(Snapshot.build_order_progress(node))
        elif name == 'build_megastructure_fleet_order' and isinstance(node, dict):
            # same fields as a station order; here progress IS days: habitat 76 -> 256 -> 436 -> 616 over four
            # half-yearly autosaves (180 days apart, campaign 9, 2330.07 to 2332.01)
            row['type'] = node.get('type')
            row.update(Snapshot.build_order_progress(node))
        if isinstance(node, dict) and str(node.get('special_project')).isdigit():
            row.update(self._project_target(int(node['special_project'])))  # collect_data_fleet_order: the project id only
            return row
        planet_id = system_id = None
        for _ in range(6):
            if not isinstance(node, dict):
                break
            dh = node.get('deposit_holder')
            if isinstance(dh, dict) and str(dh.get('type')) == '0' and dh.get('id') is not None:
                planet_id = dh['id']  # verified 2205.07: type 0 = planet id (Procyon A for a starbase order)
            elif isinstance(node.get('orbitable'), dict) and node['orbitable'].get('planet') is not None:
                planet_id = node['orbitable']['planet']
            elif node.get('planet') is not None and not isinstance(node.get('planet'), (dict, list)):
                planet_id = node['planet']
            elif isinstance(node.get('coordinate'), dict) and node['coordinate'].get('origin') is not None:
                system_id = node['coordinate']['origin']
            if planet_id is not None or system_id is not None:
                break
            so = node.get('sub_order')
            node = next(iter(so.values()), None) if isinstance(so, dict) and so else None
        if planet_id is not None:
            pl = (self._section('planets').get('planet') or {}).get(str(planet_id))
            row['planet_id'] = int(planet_id) if str(planet_id).isdigit() else planet_id
            if isinstance(pl, dict):
                row['planet'] = render(pl.get('name'))
                system_id = (pl.get('coordinate') or {}).get('origin')
        if system_id not in (None, '4294967295'):
            row['system'] = self._system_name(system_id)
        return row

    def _queued_orders(self, f: dict) -> list[dict]:
        """Orders appended behind the current one (Shift-click in the UI). The save keeps them in the fleet's
        `order` block, one key per order kind with repeats as a list, so the sequence is rebuilt from order_id."""
        q = f.get('order')
        if not isinstance(q, dict):
            return []
        rows = []
        for name, nodes in q.items():
            for n in _as_list(nodes):
                if isinstance(n, dict):
                    oid = str(n.get('order_id'))
                    rows.append((int(oid) if oid.isdigit() else 1 << 30, len(rows), name, n))
        rows.sort(key=lambda r: r[:2])
        return [self._order_row(name, n) for _, _, name, n in rows]

    @staticmethod
    def _queue_rest(rows: list[dict]) -> list[str]:
        """The orders after the listed ones, in sequence: neighbours of the same kind in the same system become one line."""
        runs = []
        for r in rows:
            what = r['order'] + (f" ({r['class']})" if r.get('class') else '') + (f" in {r['system']}" if r.get('system') else '')
            if runs and runs[-1][1] == what:
                runs[-1][0] += 1
            else:
                runs.append([1, what])
        return [f'{n}x {what}' for n, what in runs]

    _MIA_WHAT = {'mia_emergency_ftl': 'emergency FTL', 'mia_return_home': 'returning home after a retreat'}

    def fleets_of(self, cid: str, include_stations: bool = False, _skip_fog: bool = False) -> list[dict]:
        if not _skip_fog:
            self._require_own(cid, '舰队')
        _, c = self.country(cid)
        fleets = self._section('fleet')
        out = []
        for ref in _as_list((c.get('fleets_manager') or {}).get('owned_fleets')):
            fid = ref.get('fleet') if isinstance(ref, dict) else ref
            f = fleets.get(str(fid))
            if not isinstance(f, dict):
                continue
            cls = f.get('ship_class')
            if cls in self._STATION_CLASSES and not include_stations:
                continue
            mm = f.get('movement_manager') or {}
            loc = (mm.get('coordinate') or {}).get('origin')
            order = f.get('current_order')
            order_name = next(iter(order), None) if isinstance(order, dict) and order else None
            sub = None
            if order_name and isinstance(order.get(order_name), dict):
                so = order[order_name].get('sub_order')
                sub = next(iter(so), None) if isinstance(so, dict) and so else None
            dest = ((mm.get('target') or {}).get('coordinate') or {}).get('origin')
            # 【已核对 2411.10】正在交战的舰队存档里有 combat.in_combat_with = [{fleet: 对方舰队}]（交战结束就没有；combat.start_date 战后重置为 0.01.01，一直不重置的见 stuck_combat_record）
            # an opponent that left the save is a stale record, not a fight (combat_opponents, minister 2449.08)
            icw, stale = combat_opponents(f, fleets)
            out.append({'fleet_id': fid, 'name': render(f.get('name')), 'class': cls, 'in_combat_with': icw or None,
                        **({'stale_combat_with': stale} if stale else {}),
                        'ships': len(_as_list(f.get('ships'))),
                        'military_power': _f(f.get('military_power')),
                        'system': self._system_name(loc),
                        # 【已验证】自动化 = automate_fleet_order，修前哨 = build_orbital_station_order；None = 无指令
                        'order': order_name, 'sub_order': sub,
                        'heading_to': self._system_name(dest) if dest not in (None, '4294967295') else None})
            # Under way (saves 2238.07 - 2240.08, colony ship 1924): movement_manager.state is not move_idle and
            # path.date is the expected arrival at the end of the whole route (it held 2240.11.01 for 19 months). An idle
            # fleet keeps the date of an old path, so the date counts only while the fleet moves and lies ahead.
            mstate = mm.get('state')
            if mstate and mstate != 'move_idle':
                if mstate == 'move_wind_up' and mm.get('ftl_total_windup'):
                    out[-1]['movement'] = f"charging hyperlane jump ({mm.get('ftl_windup')}/{mm.get('ftl_total_windup')})"
                else:
                    out[-1]['movement'] = {'move_system': 'flying'}.get(mstate, mstate)
                # Where it is now (system id, in-system x / y): two snapshots with the same position and the same jump
                # charge are the only stall signature the save offers; every moving fleet of 2239.01 - 2241.01 changed one.
                co = mm.get('coordinate') or {}
                out[-1]['position'] = [None if loc is None else str(loc)] + [
                    None if co.get(k) is None else round(_f(co.get(k)), 2) for k in ('x', 'y')]
                left = _days_until(self.date, (mm.get('path') or {}).get('date'))
                if left is not None and left > 0:
                    out[-1]['arrives'] = mm['path']['date']
                    out[-1]['arrives_in_days'] = left
            # Missing in action: the system it returns to = movement_manager.target
            gone = missing_in_action(f)
            if gone:
                out[-1]['mia'] = {'type': gone['type'], 'what': self._MIA_WHAT.get(gone['type'], gone['type']),
                                  'back_on': gone['back_on'], 'returns_to': out[-1]['heading_to']}
                # a date in the past is not an expected return (saves of 2498: due 2495.11.19, still off the map)
                late = _days_until(self.date, gone['back_on'])
                if late is not None and late < 0:
                    out[-1]['mia']['overdue'] = True
            if order_name:
                tgt = self._order_row(order_name, order[order_name])
                tgt.pop('order', None)
                if tgt:
                    out[-1]['order_target'] = tgt
            queued = self._queued_orders(f)
            if queued:
                # the whole queue can be 20 survey orders: the count is exact, the list is the next few
                out[-1]['queued_orders_n'] = len(queued)
                out[-1]['queued_orders'] = queued[:self._QUEUE_SHOWN]
                if len(queued) > self._QUEUE_SHOWN:
                    out[-1]['queued_orders_rest'] = self._queue_rest(queued[self._QUEUE_SHOWN:])
        return out

    # ---------------- 领土 / 前哨目标 ----------------
    def system_owner_map(self) -> dict:
        """System -> owner country ID (owner of the system's starbase: station ship -> fleet -> country fleets_manager). Cached."""
        if getattr(self, '_sys_owner_cache', None) is not None:
            return self._sys_owner_cache
        fleet_owner = {}
        for cid, c in self.countries().items():
            if isinstance(c, dict):
                for ref in (c.get('fleets_manager') or {}).get('owned_fleets') or []:
                    fleet_owner[str(ref.get('fleet') if isinstance(ref, dict) else ref)] = str(cid)
        ships = self._section('ships') or {}
        sm = (self._section('starbase_mgr') or {}).get('starbases') or {}
        out = {}
        for sysid, g in (self._section('galactic_object') or {}).items():
            if not isinstance(g, dict):
                continue
            for sb in _as_list(g.get('starbases')):
                st = (sm.get(str(sb)) or {}).get('station')
                o = fleet_owner.get(str((ships.get(str(st)) or {}).get('fleet')))
                if o is not None:
                    out[str(sysid)] = o
                    break
        self._sys_owner_cache = out
        return out

    def known_system_ids(self) -> set:
        """Systems on our map: owned, discovery contains us, or visited by our ships (country visited_objects)."""
        me = self.player_country_id()
        _, c = self.country(me)
        out = set(self.owned_system_ids()) | {str(x) for x in _as_list((c or {}).get('visited_objects'))}
        for sid, g in (self._section('galactic_object') or {}).items():
            if isinstance(g, dict) and me in [str(x) for x in _as_list(g.get('discovery'))]:
                out.add(str(sid))
        return out

    def fallen_empire_border(self, system_id) -> list:
        """Fallen / awakened empires owning a known system one hyperlane away from `system_id`: [{country_id, name, type,
        personality, demands_clear_borders, opinion_of_us, fe_system_id, fe_system}].

        Minister 2423.06: an outpost at Kazon 537 (next to Hiffnar Vestige's Iflore 191) brought fallen_empires.7. The rule
        (events/fallen_empire_events.txt fallen_empires.3 -> .7): a fallen empire whose personality has demands_clear_borders
        (fallen_empire_xenophobe) and whose opinion of us is < -99 demands that we abandon every system with a hyperlane to
        its own systems; accepting runs fallen_empire_cleanse_border_worlds_effect (destroys our non-capital colonies and our
        starbases in those systems, subjects too) + fallen_empire_humiliate_effect (10 years humiliated); refusing angers it."""
        import re
        from . import config
        if getattr(self, '_fe_clear_cache', None) is None:
            clear = set()
            for f in (config.GAME_DIR / 'common' / 'personalities').glob('*.txt'):
                txt = f.read_text(encoding='utf-8-sig', errors='replace')
                heads = list(re.finditer(r'^(\w+)\s*=\s*\{', txt, re.M))
                for i, m in enumerate(heads):
                    body = txt[m.end():heads[i + 1].start() if i + 1 < len(heads) else len(txt)]
                    if re.search(r'demands_clear_borders\s*=\s*yes', body):
                        clear.add(m.group(1))
            self._fe_clear_cache = clear
        me = self.player_country_id()
        go = self._section('galactic_object') or {}
        owners = self.system_owner_map()
        known = self.known_system_ids()
        out = []
        for h in _as_list((go.get(str(system_id)) or {}).get('hyperlane')):
            t = str(h.get('to')) if isinstance(h, dict) else None
            if not t or t not in known:
                continue
            o = owners.get(t)
            _, c = self.country(o) if o is not None else (None, None)
            if not isinstance(c, dict) or c.get('type') not in ('fallen_empire', 'awakened_fallen_empire'):
                continue
            op = None
            for r in _as_list((c.get('relations_manager') or {}).get('relation')):
                if isinstance(r, dict) and str(r.get('country')) == me:
                    op = r.get('relation_current')
            out.append({'country_id': o, 'name': render(c.get('name')), 'type': c.get('type'), 'personality': c.get('personality'),
                        'demands_clear_borders': c.get('personality') in self._fe_clear_cache,
                        'opinion_of_us': float(op) if op is not None else None, 'fe_system_id': t, 'fe_system': self._system_name(t)})
        return out

    def fallen_empire_text(self, system_id) -> str | None:
        """One-line warning for tools, or None."""
        fe = self.fallen_empire_border(system_id)
        if not fe:
            return None
        parts = []
        for x in fe:
            if x['demands_clear_borders']:
                parts.append(f"borders {x['name']}'s {x['fe_system']} ({x['personality']}, opinion of us {x['opinion_of_us']}): it demands "
                             "that we abandon such systems (fallen_empires.7, sent when its opinion of us < -99) - accepting destroys our "
                             "non-capital colonies and starbases in every system adjacent to it + 10 years humiliated; refusing angers it")
            else:
                parts.append(f"borders {x['name']}'s {x['fe_system']} ({x['type']}, {x['personality']}, opinion of us {x['opinion_of_us']}) - "
                             'no clear-borders demand for this personality, but a fallen empire next door')
        return 'FALLEN EMPIRE: ' + '; '.join(parts)

    def owned_system_ids(self) -> set[str]:
        """我方拥有的星系 = 我方恒星基地舰队所在的星系（避开 starbase_mgr 结构未核实的问题）。"""
        pid = self.player_country_id()
        _, c = self.country(pid)
        fleets = self._section('fleet')
        out = set()
        for ref in _as_list((c.get('fleets_manager') or {}).get('owned_fleets')):
            fid = ref.get('fleet') if isinstance(ref, dict) else ref
            f = fleets.get(str(fid))
            if isinstance(f, dict) and f.get('ship_class') == 'shipclass_starbase':
                sid = ((f.get('movement_manager') or {}).get('coordinate') or {}).get('origin')
                if sid is not None:
                    out.add(str(sid))
        return out

    def jumps_from(self, sources, max_jumps: int | None = None) -> dict[str, int]:
        """{system_id: hyperlane jumps from the nearest of `sources`} (breadth first, the sources themselves = 0)."""
        go = self._section('galactic_object')
        dist = {str(s): 0 for s in sources}
        frontier = list(dist)
        while frontier:
            nxt = []
            for sid in frontier:
                if max_jumps is not None and dist[sid] >= max_jumps:
                    continue
                for h in _as_list((go.get(sid) or {}).get('hyperlane')):
                    t = str(h.get('to')) if isinstance(h, dict) else None
                    if t and t not in dist:
                        dist[t] = dist[sid] + 1
                        nxt.append(t)
            frontier = nxt
        return dist

    def outpost_targets(self, max_jumps: int = 2) -> list[dict]:
        """从我方星系沿超空间航道 BFS，列出 max_jumps 跳以内、还没有恒星基地的星系。
        能不能真的修（是否已勘测、是否被别人占、钱够不够）以游戏的检查为准。"""
        go = self._section('galactic_object')
        dist = self.jumps_from(self.owned_system_ids(), max_jumps)
        from . import actions_alerts  # lazy: actions_alerts sits above this module
        ordered = actions_alerts.outpost_orders_by_system(self)
        border = actions_alerts.outpost_border_price(self)[0]
        out = []
        for sid, d in sorted(dist.items(), key=lambda x: (x[1], x[0])):
            if d == 0:
                continue
            g = go.get(sid) or {}
            starbases = [x for x in _as_list(g.get('starbases')) if x not in (None, '4294967295')]
            if starbases:
                continue
            done, total = self.survey_progress(sid)
            row = {'system_id': sid, 'name': render(g.get('name')), 'jumps': d,
                   'planets': total, 'surveyed_planets': done, 'fully_surveyed': total > 0 and done == total,
                   'star_class': g.get('star_class')}
            if border.get('influence'):
                row['influence_estimate'] = actions_alerts._price_at(border, d)['influence']
            fe = self.fallen_empire_text(sid)
            if fe:
                row['fallen_empire_border'] = fe
            if sid in ordered:  # one of our constructors is on its way / building here, or has it queued
                row['outpost_ordered'] = ordered[sid]
            out.append(row)
        return out

    def planet_surveyed_hint(self, p: dict) -> bool:
        """Save-based guess whether a planet counts as surveyed for us. The save's `surveyed_by` holds ONE country (the first
        surveyor; 2422.12: 5872 planets with one value, none with more), and the game answers "Already surveyed!" for planets
        another empire surveyed first (survey dry-run over every system, 2422.12). So: surveyed by anyone, or ours.
        The authoritative answer is the game's survey check (actions_expansion._game_survey_status)."""
        return bool(_as_list(p.get('surveyed_by'))) or str(p.get('owner')) == self.player_country_id()

    def planet_first_surveyed_by_other(self, p: dict) -> bool:
        """True when the save names a surveyor and it is not us (and the planet is not ours). The save holds only the FIRST
        surveyor, so for such a planet the save cannot say whether WE surveyed it too: planet_surveyed_hint counts it as
        surveyed, the game may still want our survey (Uzun, 2229.11: 17 bodies first surveyed by another empire, the game
        refused an outpost "not fully surveyed" and accepted a survey order)."""
        by = [str(x) for x in _as_list(p.get('surveyed_by'))]
        me = self.player_country_id()
        return bool(by) and me not in by and str(p.get('owner')) != me

    def survey_progress(self, system_id: str) -> tuple[int, int]:
        """Planets that count as surveyed (planet_surveyed_hint) / planets in the system."""
        planets = self._section('planets').get('planet') or {}
        ids = _as_list((self._section('galactic_object').get(str(system_id)) or {}).get('planet'))
        done = sum(1 for p in ids if self.planet_surveyed_hint(planets.get(str(p)) or {}))
        return done, len(ids)

    def outpost_precheck(self, fleet_id: str | None, system_id: str) -> dict:
        """修前哨前的预检。blockers = 基本确定会被游戏拒绝的原因；warnings = 可能有问题。最终以游戏检查为准。"""
        pid = self.player_country_id()
        blockers, warnings = [], []
        mine = {f['fleet_id']: f for f in self.fleets_of(pid, include_stations=True, _skip_fog=True)} if fleet_id is not None else {}
        f = mine.get(str(fleet_id))
        if fleet_id is None:
            pass  # system-level question only: no fleet checks
        elif not f:
            blockers.append(f'舰队 {fleet_id} 不是我方舰队')
        elif f['class'] != 'shipclass_constructor':
            blockers.append(f"舰队 {fleet_id} 是 {f['class']}，只有建造船能修前哨")
        elif f.get('order'):
            warnings.append(f"建造船正在执行 {f['order']}，新命令会替换当前指令")
        g = self._section('galactic_object').get(str(system_id))
        if not isinstance(g, dict):
            blockers.append(f'没有星系 {system_id}')
        else:
            if [x for x in _as_list(g.get('starbases')) if x not in (None, '4294967295')]:
                blockers.append(f"{render(g.get('name'))} 已经有恒星基地（被占了）")
            fe = self.fallen_empire_border(str(system_id))
            if any(x['demands_clear_borders'] for x in fe):
                blockers.append(self.fallen_empire_text(str(system_id)) + ' (outpost tool refuses unless accept_fallen_empire_risk=true)')
            elif fe:
                warnings.append(self.fallen_empire_text(str(system_id)))
            done, total = self.survey_progress(str(system_id))
            if total and done < total:
                warnings.append(f"{render(g.get('name'))} may not be fully surveyed ({done}/{total} planets by the save) - the game "
                                "refuses outposts in unsurveyed systems; game_check decides")
        stock = self.empire_summary(pid).get('stockpile', {})
        try:
            from . import actions_alerts  # lazy: actions_alerts sits above this module
            price, source = actions_alerts.outpost_price(self, str(system_id))
            cost = {'price': price, 'jumps': actions_alerts.outpost_jumps(self, str(system_id)), 'source': source}
            for r, v in sorted(price.items()):
                if (stock.get(r) or 0) < v:
                    warnings.append(f'this outpost needs about {r} {v:.0f}, stock {stock.get(r) or 0:.0f}: the order is dropped '
                                    'without a message when the stock is short as it starts')
        except Exception as e:  # noqa: BLE001 - the price is a courtesy here
            cost = {'unavailable': f'{type(e).__name__}: {e}'[:120]}
        out = {'fleet_id': None if fleet_id is None else str(fleet_id), 'system_id': str(system_id), 'snapshot_date': self.date,
               'likely_ok': not blockers, 'blockers': blockers, 'warnings': warnings, 'cost': cost}
        if fleet_id is None:
            out['needs_construction_ship'] = ('no fleet_id given: only the system was checked. Whether a construction ship can '
                                              'be sent (it is ours and a constructor, a route exists, nothing else is already '
                                              'ordered) needs fleet_id; the game dry run is skipped')
        return out

    # ---------------- 科研 ----------------
    def research(self) -> dict:
        _, c = self.country(None)
        ts = c.get('tech_status') or {}
        areas = ('physics', 'society', 'engineering')
        alts = ts.get('alternatives') or {}
        points = _as_list(ts.get('stored_techpoints'))
        out = {
            'researched_count': len(_as_list(ts.get('technology'))),
            'stored_points': {a: _f(points[i]) for i, a in enumerate(areas) if i < len(points)},
            'auto_research': {a: ts.get(f'auto_researching_{a}') == 'yes' for a in areas},
            # 【已验证 2215.08】换研究后原项目进度存在 tech_status.stored_techpoints_for_tech {科技: 点数}，再选它时接着算
            'options': {a: [{'key': k, 'name': _loc(k),
                             'stored_progress': _f((ts.get('stored_techpoints_for_tech') or {}).get(k)) if isinstance(ts.get('stored_techpoints_for_tech'), dict)
                             and k in ts.get('stored_techpoints_for_tech') else None}
                            for k in _as_list(alts.get(a))] for a in areas},
        }
        current = research_queue(c)
        out['current'] = {a: current.get(a) or [] for a in areas}  # an idle area is [] - it used to be missing
        # Minister 2663.01: set_research on a busy area refuses (switch_research) - each option says its area and which tool picks it
        for a in areas:
            busy = bool(current.get(a))
            for row in out['options'][a]:
                row['area'] = a
                row['pick_with'] = 'switch_research' if busy else 'set_research'
        # Minister 2472.08: no cost or ETA anywhere - the save holds only the file cost's multiple. Estimated real cost, progress
        # and months left at this month's area research (actions_reports.tech_cost_view); a failure there never breaks this read.
        try:
            from . import actions_reports as ar
            size = _f(c.get('empire_size'))
            try:
                ar.track_research(self)  # one more sample for the measured progress rate (a record only)
            except Exception:  # noqa: BLE001
                pass
            rates, samples, track = ar._research_rates(c), ar.research_samples(), ar.research_track()
            keep = ('base_cost', 'cost_estimate', 'cost_at_least', 'progress_pct', 'eta_months', 'eta_is_lower_bound', 'repeatable')
            for a in areas:
                budget = rates.get(a) or 0.0
                rows = current.get(a) or []
                front = rows[0] if rows and rows[0].get('kind') != 'special_project' else {}
                # what actually goes into the tech per month (research speed modifiers: not the budget income)
                pr = ar.progress_rate(a, front.get('key'), front.get('progress') if front else None, getattr(self, 'date', None),
                                      budget, track, since=front.get('since'))
                for i, row in enumerate(rows):
                    if row.get('kind') == 'special_project' or not row.get('key'):
                        continue
                    v = ar.tech_cost_view(row['key'], row.get('progress') or 0, pr['per_month'] if i == 0 else 0,
                                          empire_size=size, samples=samples)
                    row.update({k: v[k] for k in keep if v.get(k) is not None})
                    if i == 0 and not row.get('waiting_behind_special_project'):
                        row.update({'points_per_month': round(budget, 1), 'progress_per_month': pr['per_month'],
                                    'rate_basis': pr['basis']})
                    elif 'eta_months' in row:
                        del row['eta_months']
                for row in out['options'][a]:
                    # the tech being researched is offered too: its progress is in the queue, not stored
                    prog = front.get('progress') if row['key'] == front.get('key') else row.get('stored_progress')
                    v = ar.tech_cost_view(row['key'], prog or 0, pr['per_month'], empire_size=size, samples=samples)
                    row.update({k: v[k] for k in keep if v.get(k) is not None and k != 'progress_pct'})
            out['empire_size'] = size
            out['cost_note'] = ar.COST_NOTE + ' (options: ETA as if picked now, at the area\'s progress_per_month)'
        except Exception as e:  # noqa: BLE001 - the estimate is extra; the research read must still work
            out['cost_note'] = f'cost estimate unavailable: {type(e).__name__}: {e}'
        # Minister 2480.08: auto-research ran the dangerous tech_jump_drive_1 to 75% unseen. Flag is_dangerous techs on the
        # queue and the options; dangerous_now = the queued ones (tick WARN, watchlist dangerous_research).
        try:
            from . import actions_reports as ar
            defs = ar._tech_defs()
            for rows in list(current.values()) + list(out['options'].values()):
                for row in rows or []:
                    if isinstance(row, dict) and row.get('kind') != 'special_project' and ar.is_dangerous_tech(row.get('key'), defs):
                        row['dangerous'] = True
            out['dangerous_now'] = ar.dangerous_research(out, defs)
            if out['dangerous_now']:
                out['dangerous_note'] = ar.DANGEROUS_NOTE
        except Exception as e:  # noqa: BLE001
            out['dangerous_note'] = f'dangerous-tech check unavailable: {type(e).__name__}: {e}'
        return out

    # ---------------- 事件与消息 ----------------
    def events(self) -> dict:
        """当前挂着的事件弹窗 + 通知消息。
        【已验证 2026-11-29】真实触发日期在关联的 EVENT_MESSAGE_TYPE 消息里（message.event = player_event.id）；
        player_event.date 比触发日期晚整 27 个月（3 个样本一致，疑似自动关闭期限）。
        【已验证】player_event = 当前打开着的事件弹窗，处理掉后从存档消失。"""
        from . import events_db  # 延迟导入：随热加载更新
        pid = self.player_country_id()
        msgs_raw = [m for m in _as_list(self._section_any('message'))
                    if isinstance(m, dict) and str(m.get('receiver')) == pid]
        by_event = {str(m['event']): m for m in msgs_raw if m.get('event') is not None}
        ev = []
        for e in _as_list(self._section_any('player_event')):
            if not isinstance(e, dict) or str(e.get('country')) != pid:
                continue
            key = e.get('event')
            d = events_db.get(key) if key else None
            m = by_event.get(str(e.get('id')))
            fired = m.get('date') if m else _minus_months(e.get('date'), 27)
            ev.append({
                'popup_id': e.get('id'), 'event': key,
                'title': (d or {}).get('title') or (_strip_fmt(m.get('text')) if m and m.get('text') else key),
                'kind': (d or {}).get('kind', 'unknown'), 'kind_reason': (d or {}).get('kind_reason'),
                'options': [o['text'] for o in (d or {}).get('options', [])],
                'fired_on': fired, 'fired_on_inferred': m is None, 'expires': e.get('date'),
                'scope': (e.get('scope') or {}).get('type'),
            })
        msgs = []
        for m in msgs_raw:
            text = _strip_fmt(m.get('text')) if m.get('text') else _loc(m.get('localization') or m.get('type'))
            msgs.append({'type': m.get('type'), 'text': text, 'date': m.get('date'), 'until': m.get('end'),
                         'event_popup_id': m.get('event')})
        return {'date': self.date, 'open_popups': ev, 'messages': msgs,
                '_notes': 'open_popups = 当前打开着、等皇帝处理的事件窗口；kind: decision 要抉择 / notification、'
                          'likely_notification 只有确认按钮 / maybe_decision 选项带条件以游戏内为准 / hidden 不弹窗。'
                          'options 是事件定义里的全部选项（带条件的可能不显示）。'}

    def _section_any(self, key: str):
        try:
            return self.gs.section(key)
        except KeyError:
            return None

    # ---------------- 外交 ----------------
    def diplomacy(self) -> dict:
        pid = self.player_country_id()
        ours = self._military_power(pid)
        rels, gone = [], []
        pre = self.pre_communications_ids() if self.fog else set()
        for r in self._relations(pid):
            cid = str(r.get('country'))
            other = self.countries().get(cid)
            if not isinstance(other, dict):  # destroyed: our relation can outlive the country (minister 2361.04)
                gone.append(cid)
                continue
            row = {'country_id': cid, 'name': render(other.get('name')), 'type': other.get('type'),
                   'contact': r.get('contact') == 'yes', 'communications': r.get('communications') == 'yes',
                   'trust': _f(r.get('trust')), 'threat': _f(r.get('threat')),
                   'shared_rivals': _f(r.get('shared_rivals')),
                   'borders': r.get('border_range') not in (None, '2147483647'),
                   'military_power_vs_us': None if cid in pre else _power_bucket(self._military_power(cid), ours)}
            # 其他标量字段（条约、意见等，开局存档里还没出现过）原样带上，避免漏信息
            extra = {k: v for k, v in r.items() if isinstance(v, str) and k not in
                     ('owner', 'country', 'contact', 'communications', 'trust', 'threat', 'shared_rivals', 'border_range')}
            if extra:
                row['other_fields'] = extra
            # 对方对我方的看法（对方国家 relations_manager 里 country=我方 的那条；外交界面"对方对你的意见"能看到，不算越过迷雾）
            row['our_view_of_them'] = _f(r.get('relation_current'))
            theirs = None if cid in pre else next(
                (x for x in _as_list((other.get('relations_manager') or {}).get('relation'))
                 if isinstance(x, dict) and str(x.get('country')) == str(pid)), None)
            if theirs:
                mods = [m for m in _as_list(theirs.get('modifier')) if isinstance(m, dict)]
                row['their_view_of_us'] = _f(theirs.get('relation_current'))
                row['their_trust_in_us'] = _f(theirs.get('trust'))
                row['their_opinion_modifiers'] = {m.get('modifier'): _f(m.get('value')) for m in mods}
            rels.append(row)
        return {
            'date': self.date,
            'relations': rels,
            **({'destroyed_country_ids': gone} if gone else {}),
            # 【未验证】战争 / 联邦 / 停战的结构：开局存档里这些段都是空的，先只报告是否有涉及我方的条目
            'wars_involving_us': self._entries_mentioning('war', pid),
            'federations_involving_us': self._entries_mentioning('federation', pid),
            'truces_involving_us': self._entries_mentioning('truce', pid),
            '_notes': '只列与我方有关系记录的国家；关系字段之外的条约/战争结构未在存档里见过，按原文透传',
        }

    def _entries_mentioning(self, section: str, cid: str) -> list:
        sec = self._section_any(section)
        if not isinstance(sec, dict):
            return []
        out = []
        for k, v in sec.items():
            if isinstance(v, dict) and _mentions_country(v, cid):
                out.append({'id': k, 'raw': json.dumps(v, ensure_ascii=False, default=str)[:600]})
        return out

    # ---------------- 原始下钻 ----------------
    def query(self, path: str, max_chars: int = 4000) -> str:
        """通用下钻：path 用点分隔，如 "country.0.budget.current_month.balance"。"""
        parts = [p for p in path.split('.') if p]
        if not parts:
            return json.dumps({'top_level_keys': self.gs.keys()}, ensure_ascii=False)
        if self.fog:
            self._check_query_fog(parts)
        node = self.gs.section(parts[0])
        for p in parts[1:]:
            if isinstance(node, dict):
                node = node[p]
            elif isinstance(node, list):
                node = node[int(p)]
            else:
                raise KeyError(p)
        return _summarize(node, max_chars)

    def _own_design_ids(self) -> set[str]:
        """The ship designs in our collection plus the older ones our ships in service still use."""
        _, c = self.country(self.player_country_id())
        ids = {str(d) for d in _as_list((c.get('ship_design_collection') or {}).get('ship_design'))}
        mine = {str(r.get('fleet') if isinstance(r, dict) else r)
                for r in _as_list((c.get('fleets_manager') or {}).get('owned_fleets'))}
        for sh in (self._section('ships') or {}).values():
            if isinstance(sh, dict) and str(sh.get('fleet')) in mine:
                ids.add(str((sh.get('ship_design_implementation') or {}).get('design')))
        return ids

    def _check_query_fog(self, parts: list[str]) -> None:
        pid = self.player_country_id()
        sec = parts[0]
        oid = parts[1] if len(parts) > 1 else None
        if sec in ('date', 'name', 'version'):
            return
        if oid is None:
            raise FogError('战争迷雾：不能整段浏览，请指定我方对象的 id（如 country.<我方id>.xxx）')
        if sec == 'country' and oid == pid:
            return
        owned_sys = self.owned_system_ids()
        if sec == 'galactic_object' and oid in owned_sys:
            return  # 我方星系（有我方恒星基地）
        if sec == 'starbase_mgr' and oid == 'starbases' and len(parts) > 2:
            go = self._section('galactic_object')
            if any(parts[2] in [str(x) for x in _as_list((go.get(s) or {}).get('starbases'))] for s in owned_sys):
                return
        if sec == 'planets' and oid == 'planet' and len(parts) > 2:
            p = (self._section('planets').get('planet') or {}).get(parts[2]) or {}
            if p.get('owner') == pid:
                return
            # 我方星系里的星球（界面上看得见）
            if str((p.get('coordinate') or {}).get('origin')) in owned_sys:
                return
        if sec == 'colony':
            planet = (self._section('planets').get('planet') or {}).get(self._colony_to_planet().get(oid, ''), {})
            if planet.get('owner') == pid:
                return
        if sec == 'fleet':
            _, c = self.country(pid)
            mine = {str(r.get('fleet') if isinstance(r, dict) else r)
                    for r in _as_list((c.get('fleets_manager') or {}).get('owned_fleets'))}
            if oid in mine:
                return
        if sec == 'ships':  # a ship of one of our fleets (minister 2373.08: refit progress per ship was refused)
            _, c = self.country(pid)
            mine = {str(r.get('fleet') if isinstance(r, dict) else r)
                    for r in _as_list((c.get('fleets_manager') or {}).get('owned_fleets'))}
            if str(((self._section('ships') or {}).get(oid) or {}).get('fleet')) in mine:
                return
        if sec == 'ship_design' and oid in self._own_design_ids():  # minister 2306.01: our new cruiser design was refused
            return
        if sec == 'construction' and len(parts) > 3:
            # our own build / army / shipyard queues and their items (minister 2662.09: construction queues were refused)
            con = self._section('construction') or {}
            queues = (con.get('queue_mgr') or {}).get('queues') or {}
            if oid == 'queue_mgr' and parts[2] == 'queues':
                if str((queues.get(parts[3]) or {}).get('owner')) == pid:
                    return
            if oid == 'item_mgr' and parts[2] == 'items':
                it = ((con.get('item_mgr') or {}).get('items') or {}).get(parts[3]) or {}
                if str((queues.get(str(it.get('queue'))) or {}).get('owner')) == pid:
                    return
            raise FogError(f'战争迷雾：construction.{".".join(parts[1:4])} is not one of our queues / items '
                           '(our queues: construction.queue_mgr.queues.<id>, items: construction.item_mgr.items.<id>)')
        if sec == 'leaders':
            ld = self._section('leaders').get(oid) or {}
            if ld.get('country') == pid:
                return
        if sec == 'federation':  # our own federation: its window shows all of it (minister 2284.01: cohesion was refused)
            fed = (self._section('federation') or {}).get(oid)
            if isinstance(fed, dict) and pid in {str(m) for m in _as_list(fed.get('members'))}:
                return
            raise FogError(f'战争迷雾：federation.{oid} is not a federation we are a member of')
        if sec == 'deposit':  # planets.planet.<id> of our systems lists these ids; the system view shows what they are
            if oid in self._own_system_deposits():
                return
            raise FogError(f'战争迷雾：deposit.{oid} is not on a surveyed body of a system we own. To see deposits use '
                           'run_action system_survey {system_id} (any system we surveyed) or habitat_targets (our systems)')
        raise FogError(f'战争迷雾：{sec}.{oid} 不是我方对象，不能下钻')

    def _own_system_deposits(self) -> set[str]:
        """Ids of the deposits on every surveyed body in the systems we own."""
        planets = self._section('planets').get('planet') or {}
        G = self._section('galactic_object')
        out: set[str] = set()
        for sid in self.owned_system_ids():
            for pid in _as_list((G.get(sid) or {}).get('planet')):
                p = planets.get(str(pid)) or {}
                if self.planet_surveyed_hint(p):
                    out.update(str(d) for d in _as_list(p.get('deposits')))
        return out


_FMT_RE = re.compile('\x11.|§.')


def _strip_fmt(s: str | None) -> str | None:
    """去掉游戏文本里的颜色控制符（\\x11X 或 §X）。"""
    return _FMT_RE.sub('', s) if isinstance(s, str) else s


def _minus_months(date: str | None, months: int) -> str | None:
    try:
        y, m, d = (int(x) for x in str(date).split('.'))
    except (ValueError, AttributeError):
        return None
    total = y * 12 + (m - 1) - months
    return f'{total // 12}.{total % 12 + 1:02d}.{d:02d}'


def date_key(date: str | None) -> tuple:
    try:
        return tuple(int(x) for x in str(date).split('.'))
    except (ValueError, AttributeError):
        return (0, 0, 0)


def _mentions_country(node, cid: str) -> bool:
    """Does any country-ish field (country / owner / leader / members / attackers / defenders) within 6 levels name cid?
    Iterative depth-first walk (explicit stack)."""
    stack = [(node, 0)]
    while stack:
        cur, depth = stack.pop()
        if depth > 6:
            continue
        if isinstance(cur, dict):
            for k, v in cur.items():
                if k in ('country', 'owner', 'leader', 'members', 'attackers', 'defenders') and \
                        (v == cid or (isinstance(v, list) and cid in v)):
                    return True
                stack.append((v, depth + 1))
        elif isinstance(cur, list):
            stack.extend((x, depth + 1) for x in cur)
    return False


def monthly_trade_effect(budget, market_orders, cid) -> dict:
    """What a country's monthly market orders did on the 1st of this month: budget.current_month.trade_balance.monthly_trades
    = {resource: signed amount, 'trade': net trade value}. An order removed since the 1st still shows in the budget, so
    only resources with a standing order count; the trade value row stays as executed while any order stands (its split
    per order is not in the save)."""
    done = _resources(((budget or {}).get('trade_balance') or {}).get('monthly_trades'))
    standing = {(t.get('trade_data') or {}).get('resource') for t in _as_list(market_orders)
                if isinstance(t, dict) and str((t.get('trade_data') or {}).get('country')) == str(cid)}
    return {k: v for k, v in done.items() if v and standing and (k == 'trade' or k in standing)}


def _flatten_budget(balance) -> dict:
    """budget.balance 是 {来源: {资源: 数值}}，按资源求和。"""
    total: dict[str, float] = {}
    if not isinstance(balance, dict):
        return total
    for src in balance.values():
        if isinstance(src, dict):
            for k, v in src.items():
                fv = _f(v)
                if fv is not None:
                    total[k] = total.get(k, 0.0) + fv
    return total


def _summarize(node, max_chars: int) -> str:
    s = json.dumps(node, ensure_ascii=False, default=str)
    if len(s) <= max_chars:
        return s
    if isinstance(node, dict):
        preview = {k: (v if isinstance(v, str) else f'<{type(v).__name__} len={len(v)}>') for k, v in node.items()}
        s = json.dumps({'_truncated': True, '_num_keys': len(node), 'keys': preview}, ensure_ascii=False)
    elif isinstance(node, list):
        s = json.dumps({'_truncated': True, '_len': len(node), 'head': node[:20]}, ensure_ascii=False, default=str)
    return s[:max_chars] + ('…' if len(s) > max_chars else '')
