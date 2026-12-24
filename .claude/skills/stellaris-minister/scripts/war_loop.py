"""Wartime pacing loop: the game keeps running; checks happen while it runs; it pauses only for a real event.

Usage: python war_loop.py [steps=6] [step=1|10d]

One persistent process (no mcpcall.py, no MCP server per call - the library is used in-process, talking to
the bridge pipe directly). The game is unpaused once at the start and stays running. Every step (N months or
N days of game time):
  - every POLL_DAYS (2) game days: war_watch.report_live() - live fleet read from memory (pipe op fleets_live,
    a few ms, no dump), same ALERT rules; an ALERT stops the loop right away. Also wars_live (memory): a new battle
    triggers one dump to classify it; our war exhaustion +2% between polls stops. Leashes / escorts are enforced live too.
    A transport fleet that vanished since the last poll (armies landed) triggers one dump and a ground combat check:
    stop when ground combat starts, and at every later step print both sides' army health; stop if ours < 60% of theirs.
  - at the end of the step, exactly one gamestate dump, taken while the game runs; every check below reuses it
  - pursuit leashes (run_action set_pursuit_leash) are enforced: a leashed fleet that is leaving is ordered back
  - war_watch.report() on that dump, the open popups (live, from the bridge), new battles (from the dump)
  - war_status on that dump: an OCCUPIED line (our systems / colonies held by others, foreign armies on our planets);
    a war starting or ending stops; at peace, any change in what others hold of ours stops; at war a system / colony
    of ours newly held stops (one taken back is printed only)
  - war_guard on that dump (actions_war.war_guard_of): every ALERT line stops at the end of the step - a system of ours
    held or with hostile warfleets that no fleet of ours at least that strong is in / ordered to (or to a neighbour);
    a fleet >= 2000 power idle or with a stalled move while something of ours is held / raided; such a fleet in
    foreign territory while a system of ours is unanswered. Leashed fleets are exempt. Threat lines (hostile fleets
    in / next to our territory, jumps from each strong fleet) are printed only
  - war_map on that dump (actions_war.war_map_of, move memory in war_map_last.json): its lines are printed (SEND /
    COMBINE / OUTMATCHED orders with move_fleet params, what moved, idle / stalled strong fleets); while at war a change
    of assignment_signature against the previous step (or the start) stops - a new threatened system, a different
    suggested fleet, or a status change - so the orders get re-issued
  - notification-only popups (kind notification / likely_notification with <= 1 option) are answered
    (option 0); if a popup had paused the game, it is unpaused again
The game is paused only when the loop stops:
  - a decision popup, a battle that matters (we lost ships / armies, we lost the battle, our exhaustion +0.5% or more,
    or an enemy warfleet - not just a starbase / outpost - is in that system; minor skirmishes are printed only),
    or any ALERT line from war_watch (new enemy fleet in sight, enemy fleet
    grew, enemy crossed "within 15% of our best fleet", enemy arrived in / next to a system with our fleets)
  - the game date froze for 20 s with no popup open (something paused it that the loop does not understand)
  - all steps done
Prints a STOP / DONE line saying why.
Owned by the tools session (2026-12-02; first version by the minister session).
"""
import os
import sys
import json
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "mcp_server"))
sys.path.insert(0, HERE)
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from stellaris_mcp import actions_registry as A  # noqa: E402
from stellaris_mcp import server  # noqa: E402
import war_watch  # noqa: E402
from tick_lib import peace_lines, war_lines, war_names, war_state as tick_war_state, war_state_changes  # noqa: E402
from stellaris_mcp import actions_war  # noqa: E402

STEPS = int(sys.argv[1]) if len(sys.argv) > 1 else 6
STEP = sys.argv[2] if len(sys.argv) > 2 else "1"
DAYS = int(STEP[:-1]) if STEP.endswith("d") else None
MONTHS = 0 if DAYS else int(STEP)
REUSE = 600  # max_age_s for every read after the step's single dump
POLL_DAYS = 2  # live fleet check (memory read, a few ms, no dump) every this many game days


def ym(d):
    y, m, dd = ([int(x) for x in str(d).split(".")] + [1, 1])[:3]
    return y * 360 + (m - 1) * 30 + dd if DAYS else y * 12 + m


def war_status_safe(s):
    """war_status on the step's dump; {'_error': ...} instead of raising (a broken read must not kill the loop)."""
    try:
        return A.war_status_of(s)
    except Exception as e:  # noqa: BLE001
        return {"_error": f"{type(e).__name__}: {e}"}


def war_state_of(s):
    return tick_war_state(war_status_safe(s))


def newly_held(changes: list) -> bool:
    """True when war_state_changes shows a system or colony of ours newly held by someone else."""
    from tick_lib import WAR_STATE_LABELS
    labels = (WAR_STATE_LABELS['occupied_systems'], WAR_STATE_LABELS['occupied_colonies'])
    return any(c.startswith(lb + ':') and ' +' in c[len(lb):] for c in changes for lb in labels)


def handle_popups(ctx):
    """Answer notification-only popups; return a stop reason if a decision popup is open, else None."""
    pops = A._list_popups(ctx).get("popups", []) or []
    decision = []
    for p in pops:
        opts = p.get("options") or []
        if p.get("kind") in ("notification", "likely_notification") and len(opts) == 1:
            # the option's absolute index, force when shown options are unknown, and the result checked (minister 2250: fixed
            # option 0 was wrong, 'auto-answered' was printed while the popup stayed open)
            r = A.actions_events.auto_answer_notification(ctx, p)
            if r.get("ok"):
                print(f"auto-answered notification: {p.get('title')} (option {r.get('index')})")
            else:
                decision.append(p)
                print(f"could not auto-answer {p.get('title')}: {r.get('output')}")
        else:
            # the minister's standing answer for this event (set_standing_answer), e.g. the First Contact greeting action.1
            r = A.actions_events.standing_answer(ctx, p)
            if r is not None and r.get("ok"):
                print(f"standing answer: {p.get('event')} {p.get('title')} -> option {r.get('option')}")
                continue
            if r is not None:
                print(f"standing answer failed for {p.get('event')}: {r.get('output')}")
            decision.append(p)
    if decision:
        return "decision popup: " + str([(p.get("player_event_id"), p.get("title")) for p in decision])
    return None


def war_map_step(s, ws=None):
    """war_map on this dump, move memory saved; None (with a printed reason) when it fails - never kills the loop."""
    try:
        m = actions_war.war_map_of(s, ws, memory=actions_war._war_map_load())
        actions_war._war_map_save(m.pop('_memory'))
        return m
    except Exception as e:  # noqa: BLE001
        print(f"war_map failed: {type(e).__name__}: {e}")
        return None


def assignment_changed(prev_sig, m):
    """The stop reason when the suggested assignment changed while at war, else None. prev_sig None = no baseline yet."""
    if not m or not m.get('at_war') or prev_sig is None or m.get('assignment_signature') == prev_sig:
        return None
    return ("war_map assignment changed (re-issue orders):\n" + "\n".join(actions_war.war_map_lines(m))
            + f"\nwas: {prev_sig or '(none)'}\nnow: {m.get('assignment_signature') or '(none)'}")


def main():
    ctx = server._ActionCtx()
    con = ctx.console

    def game_date():
        return con.exec_lines(['effect log = "war_loop_probe"']).game_date

    def set_paused(p):
        return con.set_paused(p).game_date

    def battles(max_age):
        """{key: info} for every battle in wars we are in (from the dump's war section).
        No list_wars here: it costs ~4 s (occupation analysis) and only the exhaustion numbers were used (now wars_live)."""
        snap = ctx.snapshot(max_age)
        me = str(snap.player_country_id())
        out = {}
        for war in (snap._section("war") or {}).values():
            if not isinstance(war, dict):
                continue
            # Our side comes from the WAR's attacker / defender lists: the battle's stats follow war sides, its own
            # attackers / defenders lists only say who initiated (see actions_war.battle_from_our_side; 2410.03.14 was
            # reported as "our losses 21, LOST" when we lost 1 ship and won)
            w_att = {str(x.get("country")) for x in A._as_list_any(war.get("attackers")) if isinstance(x, dict)}
            w_dfn = {str(x.get("country")) for x in A._as_list_any(war.get("defenders")) if isinstance(x, dict)}
            if me not in w_att and me not in w_dfn:
                continue
            side = "attacker" if me in w_att else "defender"
            for b in A._as_list_any(war.get("battles")):
                if not isinstance(b, dict):
                    continue
                key = (b.get("date"), b.get("system"), b.get("colony"), b.get("type"), b.get("attacker_losses"), b.get("defender_losses"))
                ob = A.battle_from_our_side(b, side, me)
                out[key] = {"date": b.get("date"), "type": b.get("type"), "system": b.get("system"), "colony": b.get("colony"),
                            "our_losses": ob["our_losses"], "their_losses": ob["their_losses"],
                            "our_exhaustion": ob["our_exhaustion_added_pct"] / 100, "we_won": ob["we_won"],
                            "we_fought": ob.get("we_fought", True)}
        return out, None

    def battle_matters(bi):
        """Stop only for battles that need attention (minister 2412: every 0/0 skirmish with a starbase stopped the loop)."""
        if not bi.get("we_fought", True):
            return None  # an ally's battle in a war we joined: its losses are not ours (minister 2302)
        if bi["our_losses"] > 0:
            return f"we lost {bi['our_losses']} {bi['type']}"
        if bi["our_exhaustion"] >= 0.005:
            return f"our war exhaustion +{bi['our_exhaustion'] * 100:.1f}%"
        if not bi["we_won"]:
            return "we lost the battle"
        if bi["type"] == "ships" and bi["system"] not in (None, "4294967295"):
            live = A.fleets_live(ctx, base)
            enemies = A._LIVE_CACHE.get("at_war") or set()
            war_fleets = [f for f in live["fleets"] if str(f["system"]) == str(bi["system"]) and str(f["owner"]) in enemies
                          and f.get("class") in ("shipclass_military", None) and f["power"] > 0]
            if war_fleets:
                return f"enemy warfleet in the system: {[(f['id'], round(f['power'])) for f in war_fleets]}"
        return None

    war_state = {}
    known_wars = {}   # war id -> name of the wars we are in (war_status), for the PEACE stop

    def peace_stop(snap, ws=None):
        """'PEACE: ...' when a war in known_wars is gone from war_status (checked before the ground / invasion verdicts:
        2470.08 a status-quo peace showed up as 'invasion FAILED: our armies are gone' 20 days later); keeps known_wars."""
        ws = war_status_safe(snap) if ws is None else ws
        try:
            msgs = (snap.events() or {}).get("messages") or []
        except Exception:  # noqa: BLE001
            msgs = []
        lines = peace_lines(known_wars, ws, msgs, snap.date)
        names = war_names(ws)
        if names or (isinstance(ws, dict) and "wars" in ws):
            known_wars.clear()
            known_wars.update(names)
        if not lines:
            return None
        if not names:
            lines.append("no war left: war_loop ended - back to the peacetime loop (wait_month)")
        return "\n".join(lines)

    transports = {}   # our transport fleet id -> last live system (a vanished transport = its armies landed)
    # planets where ground combat was already reported; kept in a file so a restart does not re-stop for the same fight
    # (load_game clears it)
    seen_path = A.actions_fleets._ground_seen_path()
    try:
        ground_seen = set(json.loads(seen_path.read_text("utf-8")))
    except (OSError, ValueError):
        ground_seen = set()

    def save_ground_seen():
        try:
            seen_path.write_text(json.dumps(sorted(ground_seen)), "utf-8")
        except OSError:
            pass

    def ground_report(snap, why_prefix):
        """Print ground combat lines; return a stop reason when combat newly started or we are losing it."""
        rows = A.ground_combat_status(snap)
        reasons = []
        for g in rows:
            print(f"ground combat at {g['planet']} ({g['planet_id']}): our {g['our_armies']} armies {g['our_health']:.0f}/{g['our_max']:.0f} hp"
                  f" vs their {g['their_armies']} armies {g['their_health']:.0f}/{g['their_max']:.0f} hp")
            if g['planet_id'] not in ground_seen:
                ground_seen.add(g['planet_id'])
                save_ground_seen()
                reasons.append(f"{why_prefix}ground combat started at {g['planet']}")
            elif g['their_health'] and g['our_health'] < 0.6 * g['their_health']:
                reasons.append(f"{why_prefix}losing the ground battle at {g['planet']} ({g['our_health']:.0f} vs {g['their_health']:.0f} hp)")
        for pid in list(ground_seen):
            if pid not in {g['planet_id'] for g in rows}:
                ground_seen.discard(pid)
                save_ground_seen()
                print(f"ground combat at planet {pid} is over")
        return "; ".join(reasons) or None

    def check_transports_live(d):
        """A transport fleet that vanished since the last poll most likely landed its armies: dump once and look."""
        nonlocal base
        live = A.fleets_live(ctx, base)
        now = {str(f["id"]): f["system"] for f in live["fleets"]
               if str(f["owner"]) == str(base.player_country_id()) and f.get("class") == "shipclass_transport"}
        gone = [fid for fid in transports if fid not in now]
        transports.clear()
        transports.update(now)
        if not gone:
            return None
        base = ctx.snapshot(0)
        return ground_report(base, f"(live {d}) ")

    def our_side(wid):
        w = (base._section("war") or {}).get(str(wid)) or {}
        me = str(base.player_country_id())
        att = [str(a.get("country")) for a in A._as_list_any(w.get("attackers")) if isinstance(a, dict)]
        return "attacker" if me in att else "defender"

    # Fleet engagements in progress (minister 2437.06: 1st Fleet fought for months at Jolderuun, 8207 -> 4466 power vs 4869, and
    # nothing stopped - war.battles only records a battle once it is over). Live: our military fleets with combat opponents.
    try:
        combat_seen = json.loads(A.actions_alerts.COMBAT_SEEN.read_text("utf-8"))
    except (OSError, ValueError):
        combat_seen = {}

    civ_prev = {}  # our civilian fleet id -> (system at last poll, foreign warfleets in that system then)

    def check_combat_live(d, live):
        me = str(base.player_country_id())
        power = {str(f["id"]): f["power"] for f in live["fleets"]}
        cls_of = {str(f["id"]): f.get("class") for f in live["fleets"]}
        now, reasons = {}, []
        ours_fighting = [f for f in live["fleets"] if str(f["owner"]) == me and f.get("combat")]
        owner_of = {str(f["id"]): (f.get("owner_name") or str(f["owner"]), f.get("name")) for f in live["fleets"]}
        # Short fights slip between 2-day polls (minister 2451: Magellan / Explorer emergency-FTLed with no combat seen).
        # Remember which foreign warfleets shared a system with each civilian ship; if the ship is suddenly off-system
        # (MIA / hyperlane) while such fleets were there at the last poll, name them.
        foreign_by_sys = {}
        # only fleets that can attack us: placid Tiyanki made normal hyperlane jumps look like escapes (2221 / 2223)
        hostile = {str(x) for x in A.actions_war.hostile_to_us(base)}
        for g in live["fleets"]:
            if str(g["owner"]) != me and str(g["owner"]) in hostile and g.get("power", 0) > 0 \
                    and g.get("class") in ("shipclass_military", None) and g["system"]:
                foreign_by_sys.setdefault(str(g["system"]), []).append(
                    f"{g.get('owner_name') or g['owner']} {g.get('name') or g['id']} ({g['id']}, power {g['power']:.0f})")
        for g in live["fleets"]:
            if str(g["owner"]) != me or g.get("class") in ("shipclass_military", "shipclass_starbase", None):
                continue
            prev = civ_prev.get(str(g["id"]))
            if prev and prev[0] and not g["system"] and prev[1]:
                reasons.append(f"our {g.get('class')} {g.get('name') or g['id']} ({g['id']}) left system {prev[0]} abruptly (emergency "
                               f"FTL / hyperlane) - foreign warfleets there at the last poll: " + "; ".join(prev[1]))
            civ_prev[str(g["id"])] = (str(g["system"]) if g["system"] else None, foreign_by_sys.get(str(g["system"]), []) if g["system"] else [])
        for f in live["fleets"]:
            if str(f["owner"]) != me or not f.get("combat"):
                continue
            if f.get("class") not in ("shipclass_military", None):
                # Civilian ship under attack (minister 2450: science ships kept doing emergency FTL and the save keeps no
                # record of the attacker): name the attacker now, stop once per engagement
                key = f"civ:{f['id']}:" + ",".join(str(x) for x in sorted(f["combat"]))
                now[key] = combat_seen.get(key) or {"start": 0.0, "danger": False, "halved": False}
                if key not in combat_seen:
                    who = "; ".join(f"{owner_of.get(str(x), ('?', None))[0]} {owner_of.get(str(x), (None, '?'))[1] or x} ({x}, power "
                                    f"{power.get(str(x), 0.0):.0f})" for x in f["combat"])
                    reasons.append(f"our {f.get('class')} {f.get('name') or f['id']} ({f['id']}) attacked at system {f['system']}: {who}")
                continue
            key = f"{f['id']}:" + ",".join(str(x) for x in sorted(f["combat"]))
            # Minister 2408.04: the starbase's power was added to the enemy fleets. Fleets and starbase are named apart; the
            # 1.2x check uses the fleets (the starbase only counts when no fleet is in the fight).
            sb_ids = [x for x in f["combat"] if cls_of.get(str(x)) == "shipclass_starbase"]
            fl_ids = [x for x in f["combat"] if x not in sb_ids]
            theirs_fleets = sum(power.get(str(x), 0.0) for x in fl_ids)
            theirs_sb = sum(power.get(str(x), 0.0) for x in sb_ids)
            theirs = theirs_fleets if fl_ids else theirs_sb
            # all our fleets fighting any of the same opponents count together (2437: 1st + 3rd Fleet vs one enemy fleet)
            ours = sum(g["power"] for g in ours_fighting if set(g["combat"]) & set(f["combat"]))
            rec = combat_seen.get(key) or {"start": ours, "danger": False, "halved": False}
            now[key] = rec
            vs = []
            if fl_ids:
                vs.append(f"fleets {theirs_fleets:.0f} ({', '.join(str(x) for x in fl_ids)})")
            if sb_ids:
                vs.append(f"starbase {theirs_sb:.0f} ({', '.join(str(x) for x in sb_ids)})"
                          + (" - not in the 1.2x check" if fl_ids else ""))
            line = (f"combat (live {d}): our fleet {f.get('name') or f['id']} ({f['id']}), our side power {ours:.0f} (start {rec['start']:.0f}) "
                    f"vs " + " + ".join(vs))
            print(line)
            if key not in combat_seen:
                reasons.append("fleet combat started: " + line)
            if theirs > 0 and ours < 1.2 * theirs and not rec["danger"]:
                rec["danger"] = True
                reasons.append("DANGER, our power below 1.2x theirs: " + line)
            if ours < 0.6 * rec["start"] and not rec["halved"]:
                rec["halved"] = True
                reasons.append("our fleet lost over 40% of its power in this fight: " + line)
        combat_seen.clear()
        combat_seen.update(now)  # engagements that ended are forgotten
        try:
            A.actions_alerts.COMBAT_SEEN.write_text(json.dumps(combat_seen), "utf-8")
        except OSError:
            pass
        return chr(10).join(reasons) or None

    def frozen_cause(d):
        """Why the date stopped without a player_event popup: pending diplomatic proposals, plus today's game messages."""
        out = []
        try:
            pend = [p for p in A._list_diplomatic_proposals(ctx).get("pending") or [] if p.get("awaiting_us")]
            if pend:
                out.append("diplomatic proposal(s) waiting for our answer: " + "; ".join(
                    f"{p.get('action')} from {p.get('proposer_name') or p.get('proposer')} (key {p.get('key')})" for p in pend))
        except Exception as e:  # noqa: BLE001
            print(f"diplo_pending failed: {e}")
        try:
            # Minister 2328: a notification window (Ok only, e.g. Pledge Secret Fealty) froze the game unseen
            wins = [w for w in (A._list_diplo_windows(ctx).get("windows") or []) if w.get("open") == 1]
            if wins:
                out.append("incoming diplomacy window(s) open: " + "; ".join(
                    f"#{w['seq']} {w.get('action')} from {w.get('from_name') or w.get('from')}" + (" (waits for an answer)" if w.get("pending_answer") else "")
                    for w in wins) + " - close_diplo_window {seq} / answer_proposal")
        except Exception as e:  # noqa: BLE001
            print(f"diplo_windows failed: {e}")
        try:
            snap = ctx.snapshot(0)
            msgs = [m for m in (snap.events() or {}).get("messages") or [] if m.get("date") == snap.date]
            if msgs:
                print(f"messages on {snap.date}: " + "; ".join(f"{m.get('type')}: {(m.get('text') or '')[:80]}" for m in msgs))
        except Exception as e:  # noqa: BLE001
            print(f"message read failed: {e}")
        return "; ".join(out) or None

    def check_wars_live(d):
        nonlocal base, seen_battles
        try:
            wars = (ctx.pipe().request("wars_live") or {}).get("wars") or []
        except Exception as e:  # noqa: BLE001
            print(f"wars_live failed: {e}")
            return None
        # a war we were in is gone from the live list: confirm on one dump, then stop with PEACE (minister 2470.08)
        live_ids = {str(w["id"]) for w in wars}
        if any(wid not in live_ids for wid in known_wars):
            base = ctx.snapshot(0)
            why = peace_stop(base)
            if why:
                return why
        new_battle = False
        for w in wars:
            wid = str(w["id"])
            side = our_side(wid)
            ours = w["attacker_exhaustion"] if side == "attacker" else w["defender_exhaustion"]
            old = war_state.get(wid)
            war_state[wid] = (w["battles"], ours)
            if old is None:
                continue
            if w["battles"] > old[0]:
                new_battle = True
            if ours - old[1] >= 0.02:
                return f"our war exhaustion jumped {old[1] * 100:.1f}% -> {ours * 100:.1f}% (war {wid}, live at {d})"
        if new_battle:
            base = ctx.snapshot(0)  # one dump, only because a battle happened
            b, _ = battles(REUSE)
            important = []
            for k in sorted(set(b) - set(seen_battles), key=lambda x: str(x[0])):
                why = battle_matters(b[k])
                bi = b[k]
                print(f"battle (live {d}) {bi['date']} {bi['type']} our losses {bi['our_losses']}, theirs {bi['their_losses']}"
                      + (f"  <- {why}" if why else "  (minor, continuing)"))
                if why:
                    important.append(f"{bi['date']} {bi['type']} at {bi['system']}: {why}")
            seen_battles = b
            if important:
                return "battle needs attention:" + chr(10) + chr(10).join(important)
        return None

    due = {"snap": None, "ww": None, "guard": None, "wm": None, "ws": None, "active": None, "live": None}

    def due_map():
        """war_map of this step's dump, computed once (also for a STOP that comes before the war_map section)."""
        if due["wm"] is None and due["snap"] is not None:
            due["ws"] = war_status_safe(due["snap"]) if due["ws"] is None else due["ws"]
            due["wm"] = war_map_step(due["snap"], due["ws"]) or False
            war_watch.set_war_map(due["wm"] or None)
        return due["wm"] or None

    def stop(why):
        print(f"STOP ({set_paused(True)}) {why}")
        try:  # every other ALERT due right now (not only the one that triggered the stop)
            wm = due_map()
            wm_alerts = list((wm or {}).get("alerts") or [])
            if wm:
                wm_alerts += [ln for ln in actions_war.war_map_lines(wm) if ln.startswith("ALERT")]
            hi = [f"ALERT-BAR {a['title']}: {a['detail']}" for a in due["active"] or [] if a.get("important")]
            lines = war_watch.due_alert_lines(why, [due["live"], [x for x in due["ww"] or [] if "ALERT" in x], due["guard"], wm_alerts, hi])
            if lines:
                print(f"also due ({len(lines)}):")
                print("\n".join("  " + x for x in lines))
        except Exception as e:  # noqa: BLE001
            print(f"(other due alerts not shown: {e})")
        try:  # campaign plans (actions_plans): due steps / next steps, so the plan survives the minister's context compaction
            txt = A.actions_plans.render(ctx.snapshot(REUSE))
            if txt:
                print(txt)
        except Exception as e:  # noqa: BLE001
            print(f"(plans not shown: {e})")

    def days(d):
        y, m, dd = ([int(x) for x in str(d).split(".")] + [1, 1])[:3]
        return y * 360 + (m - 1) * 30 + dd
    # Unpause first, dump after (2026-12-02, user: shorten "minister's last token -> game running"): the popup check is a
    # memory read (~0 s); the baseline dump (~1.6 s) and battle baseline are taken while the game already runs.
    why = handle_popups(ctx)
    if why:
        return stop(why)
    cur = set_paused(False)
    print(f"running from {cur}, {STEPS} steps of {STEP}")
    base = ctx.snapshot(0)
    try:  # once at the start too: a loop that stops before its first 2-day poll never ran it (minister 2469)
        for a in A.enforce_merge_moves_live(ctx, base):
            print(f"merge-move (start): {a}")
    except Exception as e:  # noqa: BLE001
        print(f"(merge-moves not checked: {e})")
    seen_battles, _ = battles(REUSE)
    ws0 = war_status_safe(base)
    war_prev = tick_war_state(ws0)
    known_wars.update(war_names(ws0))
    m0 = war_map_step(base)
    map_sig = m0.get('assignment_signature') if m0 else None
    # game alerts (actions_alerts: the top alert bar, reconstructed): list what is active at the start, no stop for those
    try:
        _new, active = A.actions_alerts.new_alerts(ctx, base)
        if active:
            print(f"alerts active at start ({len(active)}): " + "; ".join(f"{a['title']}: {a['detail']}" for a in active[:12]))
    except Exception as e:  # noqa: BLE001
        print(f"(alerts not checked: {e})")
    for i in range(STEPS):
        target = ym(cur) + (DAYS or MONTHS)
        last, last_change = cur, time.time()
        resumed_once = False
        last_poll = days(cur)
        while True:
            time.sleep(1.0)
            d = game_date()
            if d and ym(d) >= target:
                cur = d
                break
            if d and d != last:
                last, last_change = d, time.time()
                resumed_once = False
                if days(d) - last_poll >= POLL_DAYS:
                    last_poll = days(d)
                    live = war_watch.report_live(ctx, base)  # memory read, no dump
                    due.update(snap=None, ww=None, guard=None, wm=None, ws=None, active=None, live=None)  # a live stop: no stale step data
                    # live war read (a few ms): a new battle -> one dump right away to classify it; our exhaustion jump -> stop
                    why = check_combat_live(d, A.fleets_live(ctx, base)) or check_wars_live(d) or check_transports_live(d)
                    if why:
                        due["live"] = [l for l in live if "ALERT" in l]
                        return stop(why)
                    for a in A.enforce_escorts_live(ctx, base):  # transports follow their escort warfleet (set_escort)
                        if a.get("to") or a.get("error"):
                            print(f"escort (live {d}): fleet {a.get('fleet_id')} -> {a.get('to')} with {a.get('escort')}: "
                                  f"{a.get('output') or a.get('error')}")
                    for a in A.enforce_merge_moves_live(ctx, base):  # merge_fleets then_move_to: move once the merge landed
                        print(f"merge-move (live {d}): {a}")
                    for a in A.enforce_leashes_live(ctx, base):  # leashed fleet outside its system -> order it back now
                        print(f"leash (live {d}): fleet {a.get('fleet_id')} at {a.get('at')} -> back to {a.get('leash_system')}: "
                              f"{a.get('output') or a.get('error')}")
                    alerts = [l for l in live if "ALERT" in l]
                    due["live"] = alerts
                    if alerts:
                        print("\n".join(live))
                        return stop(f"alerts at {d} (live):\n" + "\n".join(alerts))
                continue
            # Date not moving for a while: usually an event popup paused the game.
            if time.time() - last_change > 5:
                if (ctx.pipe().list_popups() or {}).get("popups"):
                    why = handle_popups(ctx)
                    if why:
                        return stop(why)
                    set_paused(False)
                    last_change = time.time()
                elif time.time() - last_change > 20:
                    # Minister 2451: three "frozen, no popup" stops. Name the cause instead: a pending diplomatic proposal
                    # (2449.01), or something that paused the game without a player_event (an autopause message) - then
                    # resume once and print today's messages; stop only if the date still does not move.
                    why = frozen_cause(d or last)
                    if why or resumed_once:
                        return stop("game date frozen for 20 s with no popup open: " + (why or "still frozen after one resume"))
                    print(f"date frozen at {d or last} without a popup or proposal - resuming once")
                    set_paused(False)
                    resumed_once = True
                    last_change = time.time()
        # Pick up tool fixes made while the loop runs (2498.04: the loop kept the code it started with, so the economy power
        # tracker added later never ran in it). Same mechanism as the MCP server: modules reload in place, so A stays valid.
        try:
            server._maybe_reload()
        except Exception as e:  # noqa: BLE001
            print(f"hot reload failed, keeping the loaded code: {type(e).__name__}: {e}")
        s = base = ctx.snapshot(0)  # the step's only dump; taken while the game runs (battles, leashes, vision refresh)
        due.update(snap=s, ww=None, guard=None, wm=None, ws=None, active=None, live=None)
        lr = A._enforce_pursuit_leashes(ctx)
        for a in lr.get("actions") or []:
            print(f"leash (save {s.date}): fleet {a.get('fleet_id')} at {a.get('at')} heading {a.get('heading')} -> back to "
                  f"{a.get('leash_system')}: {a.get('output') or a.get('status') or a.get('error')}")
        # new game alerts since the last step (leader lost, hostile fleet in our space, unemployment, idle construction ship ...)
        try:
            new, _active = A.actions_alerts.new_alerts(ctx, s)
            due["active"] = _active
            for a in new:
                print(f"ALERT-BAR {'!' if a['important'] else '-'} {a['title']}: {a['detail']}")
            important = [a for a in new if a['important']]
            # the minister's standing policy (set_auto_governor): a governor's death is handled here when every vacant colony
            # got a new governor; anything else (ruler, council, commander, no candidate, no unity) still stops
            if any(a['key'] == 'leader_lost' and 'post was: governor of' in a['detail'] for a in important) \
                    and A.actions_leaders.standing_policies().get('auto_governor'):
                fill = A.actions_leaders.auto_fill_governors(ctx, s)
                for line in fill['filled']:
                    print(f"auto governor: {line}")
                if not fill['failed']:
                    important = [a for a in important if not (a['key'] == 'leader_lost' and 'post was: governor of' in a['detail'])]
                else:
                    important.append({'title': 'Auto governor failed', 'detail': '; '.join(fill['failed'])})
            if important:
                return stop("new important alerts:\n" + "\n".join(f"{a['title']}: {a['detail']}" for a in important))
        except Exception as e:  # noqa: BLE001
            print(f"(alerts not checked: {e})")
        due_map()  # war_map first: war_watch needs its 'answered' systems, and a STOP lists its ALERT lines
        ww = war_watch.report(s)
        due["ww"] = ww
        print(f"-- step {i + 1}/{STEPS} at {s.date} --")
        print("\n".join(l for l in ww if "transport x1 " not in l))
        why = handle_popups(ctx)
        if why:
            return stop(why)
        b, _ = battles(REUSE)
        for war in ctx.pipe().request("wars_live").get("wars") or []:  # memory read, ~2 ms (list_wars took ~4 s)
            print(f"war {war['id']} exhaustion attacker/defender: {war['attacker_exhaustion'] * 100:.1f}% / "
                  f"{war['defender_exhaustion'] * 100:.1f}%")
        ws = due["ws"] if due["ws"] is not None else war_status_safe(s)
        why = peace_stop(s, ws)  # before the ground report: a peace explains any invasion that stopped (minister 2470.08)
        if why:
            return stop(why)
        why = ground_report(s, "")
        if why:
            return stop(why)
        # minister 2442.12: occupation was invisible. Print what others hold of ours; a war starting / ending stops, and once
        # we are at peace any of our systems / colonies flipping control stops too (while at war it is printed only).
        for line in war_lines(ws):
            if line.startswith("OCCUPIED") or line.startswith("WAR ?"):
                print(line)
        war_now = tick_war_state(ws)
        changes = war_state_changes(war_prev, war_now)
        if war_now is not None:
            war_prev = war_now
        if changes:
            print("war / occupation changed: " + "; ".join(changes))
            if any(c.startswith("wars:") for c in changes) or not war_now["wars"] or newly_held(changes):
                return stop("war / occupation changed:\n" + "\n".join(changes + war_lines(ws)))
        # emperor 2448: strong fleets idled while CoM held three of our systems. war_guard: held / raided systems of ours
        # that no strong-enough fleet answers, idle / stalled strong fleets, strong fleets abroad meanwhile, nearby threats.
        guard_alerts = []
        try:
            g = A.war_guard_of(s, ws)
            for line in A.war_guard_lines(g):
                print(line)
            guard_alerts = list(g.get("alerts") or [])
            due["guard"] = guard_alerts
        except Exception as e:  # a guard bug must not kill the war loop
            print(f"war_guard failed: {type(e).__name__}: {e}")
        wm = due_map()
        if wm:
            for line in actions_war.war_map_lines(wm):
                print("map: " + line)
            why = assignment_changed(map_sig, wm)
            map_sig = wm.get('assignment_signature')
            if why:
                return stop(why)
        important = []
        for k in sorted(set(b) - set(seen_battles), key=lambda x: str(x[0])):
            bi = b[k]
            why = battle_matters(bi)
            line = (f"battle {bi['date']} {bi['type']} at system {bi['system'] if bi['type'] == 'ships' else 'colony ' + str(bi['colony'])}: "
                    f"our losses {bi['our_losses']}, theirs {bi['their_losses']}, {'won' if bi['we_won'] else 'LOST'}")
            print(line + (f"  <- {why}" if why else "  (allies' battle, continuing)" if not bi.get("we_fought", True) else "  (minor, continuing)"))
            if why:
                important.append(line + f" ({why})")
        seen_battles = b
        if important:
            return stop("battle needs attention:\n" + "\n".join(important))
        alerts = [l for l in ww if "ALERT" in l] + guard_alerts + list((wm or {}).get("alerts") or [])  # war_map STUCK moves
        if alerts:
            return stop("alerts:\n" + "\n".join(alerts))
    print(f"DONE ({set_paused(True)}) {STEPS} steps without alerts")
    print("LOOP ENDED - restart me (steps ran out without a stop reason; the game is paused)")


if __name__ == "__main__":
    main()
