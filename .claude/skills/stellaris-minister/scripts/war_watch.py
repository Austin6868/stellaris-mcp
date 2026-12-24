"""Wartime situation report: our military/transport fleets and every hostile
military fleet in systems we can currently see.

Vision (approximate, fog-fair): systems where we have a fleet or station, systems
we control (occupied), and their hyperlane neighbours.  Only fleets inside that
vision are reported, and only what the map shows (owner, size, power, location,
whether it is fighting) - not where an enemy fleet is heading.
Reads the latest dump (run refresh first, e.g. mcpcall.py refresh_state '{}').

ALERT lines (war_loop.py stops on them):
  - new enemy fleet in sight / enemy fleet grew (merge, reinforcement)
  - an enemy fleet's power crossed 85% of our best fleet (ratio threshold, reported once per crossing)
  - an enemy fleet entered a system where we have a fleet, or a neighbouring system (once per arrival)
  - a move of ours stalled: the game's eta lies far beyond the path's length (once per fleet and journey)
Plain "info" lines: fleets in combat, enemy fleets that left sight.

Owned by the tools session (2026-12-02; first version written by the minister session).
Usage: python war_watch.py [--refresh]
"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "mcp_server"))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from stellaris_mcp import server  # noqa: E402
from stellaris_mcp.gamestate import Snapshot, fleet_arrival, missing_in_action, move_stall  # noqa: E402
from stellaris_mcp.localisation import render  # noqa: E402

ME = "0"
TRANSIT = "4294967295"  # movement_manager origin of a fleet between two systems
CLOSE_RATIO = 1.15  # our best / enemy below this = the enemy is within ~15% of our best fleet
MINOR_SHARE = 0.10  # new / grown enemy fleets below this share of our best fleet are info, unless near our fleets / in our space


def _level(power, my_best, where) -> str:
    """ALERT for fleets that matter (>= MINOR_SHARE of our best, or in our system / next to our fleets), info otherwise.
    Minister 2411: x1 fleets of power 32 / 152 at Deneb stopped war_loop several times a year."""
    return "ALERT" if where != "in sight" or not my_best or power >= MINOR_SHARE * my_best else "info"


def _note_ours(ours_at, sid, power, fid, name):
    """Keep the strongest of our warships per system: sid -> (power, id, name)."""
    if sid not in ours_at or power > ours_at[sid][0]:
        ours_at[sid] = (power, str(fid), name)


def _where_text(where, sid, ours_at, neighbours, sysname) -> str:
    """The [where] tag naming our fleet (minister 2451: 'next to our fleets' did not say which). The category itself stays in
    the history file, so a change of which fleet of ours is near does not re-trigger 'moved'."""
    if where == "our system" and sid in ours_at:
        _p, fid, nm = ours_at[sid]
        return f"our system: our fleet {fid} {nm}"
    if where == "next to our fleets":
        cands = [(ours_at[n], n) for n in neighbours(sid) if n in ours_at]
        if cands:
            (_p, fid, nm), n = max(cands, key=lambda c: c[0][0])
            return f"next to our fleet {fid} {nm} at {sysname(n)}"
    return where


# war_map's answer to threats, set by war_loop each step (set_war_map): systems whose assignment has status 'answered' and
# the threat fleets that moved since the last war_map call. Minister 2463.04: a STOP for an enemy fleet that had not moved
# and was already answered by orders in flight.
_WAR_MAP = {"answered": set(), "moved": {}}


def set_war_map(wm):
    """Remember which systems war_map reports as answered (status field only) and which threat fleets moved."""
    ans, moved = set(), {}
    for a in (wm or {}).get("assignments") or []:
        if a.get("status") == "answered":
            ans.add(str(a.get("system_id")))
    for t in (wm or {}).get("threats") or []:
        if t.get("fleet_id") is not None:
            moved[str(t["fleet_id"])] = t.get("moved_since_last")
    _WAR_MAP["answered"], _WAR_MAP["moved"] = ans, moved


def _answered_hold(fid, sid, old, power) -> bool:
    """True when this enemy fleet did not move, did not grow by >10%, and war_map says its system is answered."""
    return bool(old and old.get("sys") == sid and str(sid) in _WAR_MAP["answered"]
                and _WAR_MAP["moved"].get(str(fid)) is not True and power <= old["power"] * 1.1)


def _answer_gone(fid, sid, old) -> bool:
    """A threat we stopped alerting on because it was answered: the answer is no longer in war_map's assignments."""
    return bool(old and old.get("suppressed") and old.get("sys") == sid and str(sid) not in _WAR_MAP["answered"])


DUE_CAP = 15


def due_alert_lines(why, groups, cap=DUE_CAP) -> list:
    """Every ALERT line due at this moment that the STOP reason does not already show (minister 2462.06: the STOP named a trade
    alert while an ALERT IDLE FLEET of the same check only reached the player in another preview). groups = lists of lines
    (war_map / war_watch / guard ALERT lines, active HIGH game alerts), each line once, at most `cap`, then '... N more'."""
    shown = str(why or "")
    out, seen = [], set()
    for grp in groups:
        for ln in grp or []:
            one = " ".join(str(ln).split())
            if not one or one in seen or one in shown or one.removeprefix("ALERT-BAR ") in shown:
                continue
            seen.add(one)
            out.append(one)
    if len(out) > cap:
        out = out[:cap] + [f"... {len(out) - cap} more"]
    return out


def _ids(v):
    if isinstance(v, list):
        return [str(x) for x in v]
    if v is None:
        return []
    return [str(v)]


def main():
    if "--refresh" in sys.argv:
        server.refresh_state()  # type: ignore[attr-defined]
    # fog=False only to read the raw sections; everything printed below is filtered to our vision.
    for line in report(Snapshot(server.dump_path(), fog=False)):
        print(line)


def report(s) -> list:
    """Build the report lines from a snapshot (war_loop.py passes its own, already-dumped snapshot)."""
    out = []
    print = out.append  # noqa: A001 - collect lines instead of printing
    # Minister 2408.04: "at <system>" lines lagged the live position. Say where every position below comes from.
    print(f"positions below: from the save dump of {s.date} (fleets move after the dump; war_loop's 'live' lines are newer)")
    countries = s._section("country")
    fleets = s._section("fleet")
    systems = s._section("galactic_object")

    owner_of, names = {}, {}
    for cid, c in countries.items():
        if not isinstance(c, dict):
            continue
        names[cid] = render(c.get("name"))  # 2411: raw keys like %ADJ% / NAME_Deneb were printed before
        of = (c.get("fleets_manager") or {}).get("owned_fleets") or []
        for e in (of if isinstance(of, list) else [of]):
            fid = e.get("fleet") if isinstance(e, dict) else e
            if fid is not None:
                owner_of[str(fid)] = cid

    enemies = set()
    for w in (s._section("war") or {}).values():
        if not isinstance(w, dict):
            continue
        att = [str(a.get("country")) for a in (w.get("attackers") or []) if isinstance(a, dict)]
        dfn = [str(a.get("country")) for a in (w.get("defenders") or []) if isinstance(a, dict)]
        if ME in att:
            enemies.update(dfn)
        elif ME in dfn:
            enemies.update(att)

    def sysname(sid):
        o = systems.get(str(sid))
        return render(o.get("name")) if isinstance(o, dict) else str(sid)

    def loc(f):
        return str(((f.get("movement_manager") or {}).get("coordinate") or {}).get("origin"))

    def neighbours(sid):
        o = systems.get(str(sid))
        hl = (o or {}).get("hyperlane") or []
        return {str(h["to"]) for h in (hl if isinstance(hl, list) else [hl]) if isinstance(h, dict) and h.get("to") is not None}

    def combat(f):
        icw = ((f.get("combat") or {}).get("in_combat_with")) or []
        # live opponents only: a record vs a fleet gone from the save is stale (minister 2449.07, 50 days at Saphiban)
        return [str(x.get("fleet")) for x in (icw if isinstance(icw, list) else [icw])
                if isinstance(x, dict) and x.get("fleet") and isinstance(fleets.get(str(x.get("fleet"))), dict)]

    mine, seen, my_sys, ours_at = [], set(), set(), {}
    for fid, f in fleets.items():
        if not isinstance(f, dict) or owner_of.get(fid) != ME:
            continue
        sid = loc(f)
        if sid != TRANSIT:  # a fleet between two systems is in no system (minister 2400.01: the sentinel became "our system")
            seen.add(sid)
        cls = f.get("ship_class", "")
        if cls in ("shipclass_military", "shipclass_transport"):
            # only warships make "our system" / "next to our fleets" (minister 2451: a lone transport raised ALERTs)
            if sid != TRANSIT and cls == "shipclass_military":
                my_sys.add(sid)
                _note_ours(ours_at, sid, float(f.get("military_power") or 0), fid, render(f.get("name")))
            mm = f.get("movement_manager") or {}
            gone = missing_in_action(f)
            eta = gone["back_on"] if gone else fleet_arrival(s.date, mm)  # an idle fleet keeps an old path date
            mine.append((fid, cls, len(_ids(f.get("ships"))), float(f.get("military_power") or 0), sid,
                         gone["type"] if gone else None, eta, combat(f), render(f.get("name"))))
    for sid, o in systems.items():
        if isinstance(o, dict) and str(o.get("controller", "")) == ME:
            seen.add(sid)
    vis = set(seen)
    for sid in list(seen):
        vis |= neighbours(sid)
    near = set(my_sys)
    for sid in my_sys:
        near |= neighbours(sid)

    # Hull / armor / shield % (minister 2416: military_power does not drop with damage - the Deneb fortress showed 4421 for
    # three months while at hull 1 / 40000; a siege needs the HP to show progress)
    from stellaris_mcp import actions_registry as A
    our_fighting = {str(x[0]) for x in mine if x[7]}
    print(f"== our fleets (hp from the save of {s.date}; it can lag the battle screen - combat_log has the game's damage log) ==")
    for fid, cls, n, p, sid, mia, eta, icw, nm in sorted(mine, key=lambda x: -x[3]):
        tag = f" MIA({mia})" if mia else ""
        fight = f" IN COMBAT with {icw}" if icw else ""
        arr = f" arrives {eta}" if eta and eta != "0.01.01" else ""
        hp = A.actions_combat.hp_text(A.actions_combat.hp_status(s, fid)) if cls == "shipclass_military" else ""
        print(f"  {fid} {nm} {cls.replace('shipclass_', '')} x{n} power {p:.0f}{hp} {'in hyperlane transit' if sid == TRANSIT else f'at {sysname(sid)}({sid})'}{tag}{fight}{arr}")
    # Moves the game is not carrying out (minister 2408.04: 727 / 1514 sat at Feggor 5 months, eta 4 years out). ALERT once per
    # fleet and journey (war_loop stops on ALERT), a reminder line afterwards.
    stall_path = os.path.join(tempfile.gettempdir(), "war_watch_stalls.json")
    try:
        told = json.load(open(stall_path, encoding="utf-8"))
    except (OSError, ValueError):
        told = {}
    now_stalled = {}
    for fid, _cls, _n, _p, _sid, mia, _eta, _icw, nm in mine:
        st = None if mia else move_stall(s, fid)
        if not st:
            continue
        key = f"{st['target']}@{((fleets.get(fid) or {}).get('movement_manager') or {}).get('path', {}).get('date')}"
        now_stalled[fid] = key
        lead = "ALERT move stalled" if told.get(fid) != key else "move still stalled (reported)"
        print(f"  {lead}: {fid} {nm}: {st['why']} - re-issue move_fleet")
    try:
        json.dump(now_stalled, open(stall_path, "w", encoding="utf-8"))
    except OSError:
        pass
    sb_seen = set()
    for _fid, _cls, _n, _p, _sid, _mia, _eta, icw, _nm in mine:
        for opp in (icw or []):
            of = fleets.get(str(opp)) or {}
            if of.get("ship_class") == "shipclass_starbase" and str(opp) not in sb_seen:
                sb_seen.add(str(opp))
                h = A.actions_combat.hp_status(s, opp)
                state = " - KNOCKED OUT (hull ~0)" if h and h.get("hull_pct") == 0 else ""
                print(f"  enemy starbase {opp} {render(of.get('name'))} fighting us{A.actions_combat.hp_text(h)}{state}")
    print(f"== hostile fleets in sight (enemies: {', '.join(names.get(e, e) for e in sorted(enemies)) or 'none'}) ==")

    hist_path = os.path.join(tempfile.gettempdir(), "war_watch_hist.json")
    try:
        hist = json.load(open(hist_path, encoding="utf-8"))
    except Exception:
        hist = {}
    seen_now = {}
    my_best = max([x[3] for x in mine if x[1] == "shipclass_military" and not x[5]] or [0])
    any_ = False
    for fid, f in fleets.items():
        if not isinstance(f, dict):
            continue
        own = owner_of.get(fid)
        if own not in enemies or f.get("ship_class") != "shipclass_military":
            continue
        sid = loc(f)
        if sid == TRANSIT:
            # in a hyperlane jump: only the last system we saw it in is known (no destination - that would read through fog)
            old = hist.get(fid)
            if old and not old.get("gone") and old.get("sys") in vis:
                any_ = True
                seen_now[fid] = dict(old)
                print(f"  {fid} {names.get(own, own)} {render(f.get('name'))} x{len(_ids(f.get('ships')))}"
                      f" power {float(f.get('military_power') or 0):.0f} in hyperlane transit (last seen at {sysname(old['sys'])})")
            continue
        if sid not in vis:
            continue
        any_ = True
        n_ships = len(_ids(f.get("ships")))
        power = float(f.get("military_power") or 0)
        close = bool(power and my_best and my_best / power < CLOSE_RATIO)
        where = "our system" if sid in my_sys else ("next to our fleets" if sid in near else "in sight")
        seen_now[fid] = {"ships": n_ships, "power": power, "close": close, "where": where, "sys": sid}
        ratio = f" (our best {my_best / power:.2f}x)" if power > 0 and my_best else ""
        icw = combat(f)
        hp = A.actions_combat.hp_text(A.actions_combat.hp_status(s, fid)) if A.actions_combat.hp_visible(s, fid, our_fighting) else ""
        print(f"  {fid} {names.get(own, own)} {render(f.get('name'))} x{n_ships} power {power:.0f}{hp}"
              f" at {sysname(sid)}({sid}) [{_where_text(where, sid, ours_at, neighbours, sysname)}]{ratio}{' IN COMBAT' if icw else ''}")
        old = hist.get(fid)
        if old is not None and old.get("gone"):
            # seen before, out of sight for a while (or out of this view): not 'new'; alert only for a new system near us
            if old.get("sys") != sid and where != "in sight":
                print(f"  ALERT enemy fleet {fid} ({power:.0f}) re-sighted {_where_text(where, sid, ours_at, neighbours, sysname)}: {sysname(sid)}")
            old = None if old.get("sys") != sid else old
            if old is None:
                print(f"  info: enemy fleet {fid} x{n_ships} power {power:.0f} re-sighted at {sysname(sid)}")
                continue
        if old is None:
            print(f"  {_level(power, my_best, where)} new enemy fleet in sight: {fid} x{n_ships} power {power:.0f} at {sysname(sid)}")
        else:
            if n_ships > old["ships"] or power > old["power"] * 1.1:
                print(f"  {_level(power, my_best, where)} enemy fleet {fid} grew: x{old['ships']}->{n_ships}, power {old['power']:.0f}->{power:.0f} (merge/reinforce)")
            if close and not old.get("close"):
                print(f"  ALERT enemy fleet {fid} is now within 15% of our best fleet ({power:.0f} vs {my_best:.0f})")
            elif old.get("close") and not close:
                print(f"  info: enemy fleet {fid} no longer close to our best fleet ({power:.0f} vs {my_best:.0f})")
            wt = _where_text(where, sid, ours_at, neighbours, sysname)
            if _answer_gone(fid, sid, old):
                print(f"  ALERT enemy fleet {fid} ({power:.0f}) {wt}: {sysname(sid)} - war_map no longer shows it answered")
            elif where != "in sight" and (old.get("where") != where or old.get("sys") != sid):
                if _answered_hold(fid, sid, old, power):
                    seen_now[fid]["suppressed"] = True
                    print(f"  info: answered, not stopping: enemy fleet {fid} ({power:.0f}) {wt}: {sysname(sid)} has not moved, war_map ANSWERED")
                else:
                    print(f"  ALERT enemy fleet {fid} ({power:.0f}) moved {wt}: {sysname(sid)}")
            elif old.get("suppressed") and str(sid) in _WAR_MAP["answered"]:
                seen_now[fid]["suppressed"] = True
        if old is None and close:
            print(f"  ALERT enemy fleet {fid} is within 15% of our best fleet ({power:.0f} vs {my_best:.0f})")
    for fid, old in hist.items():
        if fid not in seen_now:
            if not old.get("gone"):
                print(f"  info: enemy fleet {fid} (x{old['ships']}, {old['power']:.0f}) no longer in sight")
            # keep it (marked gone): the snapshot view and the live view see slightly different systems, and a fleet that
            # dropped out of one was re-reported as 'new enemy fleet in sight' on every run (minister 2339: Cardorth 2736)
            seen_now[fid] = {**old, "gone": True}
    try:
        json.dump(seen_now, open(hist_path, "w", encoding="utf-8"))
    except Exception:
        pass
    if not any_:
        print("  none visible")
    return out


def report_live(ctx, base) -> list:
    """Same alerts as report(), from live memory (pipe op fleets_live, a few ms) instead of a dump.
    base = the last full snapshot (enemy list, names, vision, lanes). Shares the alert history file with report()."""
    from stellaris_mcp import actions_registry as A
    out = []
    print = out.append  # noqa: A001
    me = str(base.player_country_id())
    live = A.fleets_live(ctx, base)
    enemies = A._LIVE_CACHE.get("at_war") or A._at_war_with(base)
    systems = base._section("galactic_object") or {}
    print("positions below: live game memory (now); names / lanes from the save dump of " + str(base.date))

    def sysname(sid):
        if sid is None:
            return "in transit"
        o = systems.get(str(sid))
        return render(o.get("name")) if isinstance(o, dict) else str(sid)

    def neighbours(sid):
        hl = (systems.get(str(sid)) or {}).get("hyperlane") or []
        return {str(h["to"]) for h in (hl if isinstance(hl, list) else [hl]) if isinstance(h, dict) and h.get("to") is not None}
    mine = [f for f in live["fleets"] if str(f["owner"]) == me and f.get("class") in ("shipclass_military", "shipclass_transport", None)]
    # only warships make "our system" / "next to our fleets" (minister 2451: a lone transport raised ALERTs)
    ours_at = {}
    for f in mine:
        if f["system"] is not None and f.get("class") in ("shipclass_military", None):
            _note_ours(ours_at, str(f["system"]), float(f["power"] or 0), str(f["id"]), f.get("name"))
    my_sys = set(ours_at)
    near = set(my_sys)
    for sid in my_sys:
        near |= neighbours(sid)
    my_best = max([f["power"] for f in mine if f.get("class") == "shipclass_military"] or [0])
    print(f"== live ({live['ms']} ms, base dump {live['base_snapshot_date']}) ==")
    for f in sorted(mine, key=lambda x: -x["power"]):
        if f.get("class") == "shipclass_transport" and f["ships"] <= 1:
            continue
        fight = f" IN COMBAT with {f['combat']}" if f["combat"] else ""
        print(f"  ours {f['id']} {f.get('name')} x{f['ships']} power {f['power']:.0f} at {sysname(f['system'])}{fight}")
    hist_path = os.path.join(tempfile.gettempdir(), "war_watch_hist.json")
    try:
        hist = json.load(open(hist_path, encoding="utf-8"))
    except Exception:
        hist = {}
    seen_now = {}
    for f in live["fleets"]:
        own = str(f["owner"])
        if own not in enemies or f.get("class") not in ("shipclass_military", None) or f["power"] <= 0:
            continue
        fid, sid, power, n_ships = str(f["id"]), str(f["system"]), f["power"], f["ships"]  # enemies are only in visible systems (never None)
        close = bool(power and my_best and my_best / power < CLOSE_RATIO)
        where = "our system" if sid in my_sys else ("next to our fleets" if sid in near else "in sight")
        seen_now[fid] = {"ships": n_ships, "power": power, "close": close, "where": where, "sys": sid}
        print(f"  enemy {fid} {f['owner_name']} x{n_ships} power {power:.0f} at {sysname(sid)}"
              f" [{_where_text(where, sid, ours_at, neighbours, sysname)}]{' IN COMBAT' if f['combat'] else ''}")
        old = hist.get(fid)
        if old is not None and old.get("gone"):
            if old.get("sys") != sid and where != "in sight":
                print(f"  ALERT enemy fleet {fid} ({power:.0f}) re-sighted {_where_text(where, sid, ours_at, neighbours, sysname)}: {sysname(sid)}")
            elif old.get("sys") != sid:
                print(f"  info: enemy fleet {fid} x{n_ships} power {power:.0f} re-sighted at {sysname(sid)}")
            continue
        if old is None:
            print(f"  {_level(power, my_best, where)} new enemy fleet in sight: {fid} x{n_ships} power {power:.0f} at {sysname(sid)}")
            if close:
                print(f"  ALERT enemy fleet {fid} is within 15% of our best fleet ({power:.0f} vs {my_best:.0f})")
            continue
        if n_ships > old["ships"] or power > old["power"] * 1.1:
            print(f"  {_level(power, my_best, where)} enemy fleet {fid} grew: x{old['ships']}->{n_ships}, power {old['power']:.0f}->{power:.0f}")
        if close and not old.get("close"):
            print(f"  ALERT enemy fleet {fid} is now within 15% of our best fleet ({power:.0f} vs {my_best:.0f})")
        wt = _where_text(where, sid, ours_at, neighbours, sysname)
        if _answer_gone(fid, sid, old):
            print(f"  ALERT enemy fleet {fid} ({power:.0f}) {wt}: {sysname(sid)} - war_map no longer shows it answered")
        elif where != "in sight" and (old.get("where") != where or old.get("sys") != sid):
            if _answered_hold(fid, sid, old, power):
                seen_now[fid]["suppressed"] = True
                print(f"  info: answered, not stopping: enemy fleet {fid} ({power:.0f}) {wt}: {sysname(sid)} has not moved, war_map ANSWERED")
            else:
                print(f"  ALERT enemy fleet {fid} ({power:.0f}) moved {wt}: {sysname(sid)}")
        elif old.get("suppressed") and str(sid) in _WAR_MAP["answered"]:
            seen_now[fid]["suppressed"] = True
    for fid, old in hist.items():
        if fid not in seen_now:
            if not old.get("gone"):
                print(f"  info: enemy fleet {fid} (x{old['ships']}, {old['power']:.0f}) no longer in sight")
            # keep it (marked gone): the snapshot view and the live view see slightly different systems, and a fleet that
            # dropped out of one was re-reported as 'new enemy fleet in sight' on every run (minister 2339: Cardorth 2736)
            seen_now[fid] = {**old, "gone": True}
    try:
        json.dump(seen_now, open(hist_path, "w", encoding="utf-8"))
    except Exception:
        pass
    return out


if __name__ == "__main__":
    main()
