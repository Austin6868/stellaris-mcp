"""Wartime situation report: our military/transport fleets and every hostile
military fleet in systems we can currently see.

Vision (approximate, fog-fair): systems where we have a fleet or station, systems
we control (occupied), and their hyperlane neighbours.  Reads the latest dump
(run refresh first, e.g. mcpcall.py refresh_state '{}').

Usage: python war_watch.py [--refresh]
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "mcp_server"))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from stellaris_mcp import server  # noqa: E402
from stellaris_mcp.gamestate import Snapshot  # noqa: E402

ME = "0"


def _ids(v):
    if isinstance(v, list):
        return [str(x) for x in v]
    if v is None:
        return []
    return [str(v)]


def main():
    if "--refresh" in sys.argv:
        server.refresh_state()  # type: ignore[attr-defined]
    s = Snapshot(server.dump_path(), fog=False)
    countries = s._section("country")
    fleets = s._section("fleet")
    systems = s._section("galactic_object")

    owner_of = {}
    names = {}
    for cid, c in countries.items():
        if not isinstance(c, dict):
            continue
        n = c.get("name")
        names[cid] = n.get("key") if isinstance(n, dict) else str(n)
        fm = c.get("fleets_manager") or {}
        of = fm.get("owned_fleets") or []
        if isinstance(of, dict):
            of = [of]
        for e in of:
            fid = e.get("fleet") if isinstance(e, dict) else e
            if fid is not None:
                owner_of[str(fid)] = cid

    enemies = set()
    wars = s._section("war") or {}
    for w in wars.values():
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
        if not isinstance(o, dict):
            return str(sid)
        n = o.get("name")
        return n.get("key") if isinstance(n, dict) else str(n)

    def loc(f):
        co = (f.get("movement_manager") or {}).get("coordinate") or {}
        return str(co.get("origin"))

    mine, seen = [], set()
    for fid, f in fleets.items():
        if not isinstance(f, dict) or owner_of.get(fid) != ME:
            continue
        sid = loc(f)
        seen.add(sid)
        cls = f.get("ship_class", "")
        if cls in ("shipclass_military", "shipclass_transport"):
            mm = f.get("movement_manager") or {}
            mine.append((fid, cls, len(_ids(f.get("ships"))), f.get("military_power"),
                         sid, f.get("mia_type"), (mm.get("path") or {}).get("date")))
    for sid, o in systems.items():
        if isinstance(o, dict) and str(o.get("controller", "")) == ME:
            seen.add(sid)
    vis = set(seen)
    for sid in list(seen):
        o = systems.get(sid)
        if isinstance(o, dict):
            for h in o.get("hyperlane") or []:
                if isinstance(h, dict) and h.get("to") is not None:
                    vis.add(str(h["to"]))

    print("== our fleets ==")
    for fid, cls, n, p, sid, mia, eta in sorted(mine, key=lambda x: -float(x[3] or 0)):
        tag = f" MIA({mia})" if mia else ""
        print(f"  {fid} {cls.replace('shipclass_', '')} x{n} power {float(p or 0):.0f} at {sysname(sid)}({sid}){tag} eta {eta}")
    print(f"== hostile fleets in sight (enemies: {', '.join(names.get(e, e) for e in sorted(enemies)) or 'none'}) ==")
    # History of enemy military fleets (all enemy fleets, not only visible ones, are NOT used:
    # only fleets seen in sight are compared, so merges/growth show up as ALERT lines).
    import json, tempfile
    hist_path = os.path.join(tempfile.gettempdir(), "war_watch_hist.json")
    try:
        hist = json.load(open(hist_path, encoding="utf-8"))
    except Exception:
        hist = {}
    seen_now = {}
    my_best = max([float(x[3] or 0) for x in mine if x[1] == "shipclass_military" and not x[5]] or [0])
    any_ = False
    for fid, f in fleets.items():
        if not isinstance(f, dict):
            continue
        own = owner_of.get(fid)
        if own not in enemies or f.get("ship_class") != "shipclass_military":
            continue
        sid = loc(f)
        if sid not in vis:
            continue
        any_ = True
        tgt = ((f.get("movement_manager") or {}).get("target") or {}).get("coordinate") or {}
        n_ships = len(_ids(f.get('ships')))
        power = float(f.get('military_power') or 0)
        seen_now[fid] = {"ships": n_ships, "power": power}
        ratio = f" (our best {my_best / power:.2f}x)" if power > 0 and my_best else ""
        print(f"  {fid} {names.get(own, own)} x{n_ships} power {power:.0f}"
              f" at {sysname(sid)}({sid}) heading {sysname(tgt.get('origin'))}{ratio}")
        old = hist.get(fid)
        if old is None:
            print(f"  ALERT new enemy fleet in sight: {fid} x{n_ships} power {power:.0f}")
        elif n_ships > old["ships"] or power > old["power"] * 1.1:
            print(f"  ALERT enemy fleet {fid} grew: x{old['ships']}->{n_ships}, power {old['power']:.0f}->{power:.0f} (merge/reinforce)")
        if power and my_best and my_best / power < 1.15:
            print(f"  ALERT enemy fleet {fid} within 15% of our best fleet ({power:.0f} vs {my_best:.0f})")
    for fid, old in hist.items():
        if fid not in seen_now:
            print(f"  note: enemy fleet {fid} (x{old['ships']}, {old['power']:.0f}) no longer in sight")
    try:
        json.dump(seen_now, open(hist_path, "w", encoding="utf-8"))
    except Exception:
        pass
    if not any_:
        print("  none visible")


if __name__ == "__main__":
    main()
