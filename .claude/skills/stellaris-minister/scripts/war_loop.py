"""Wartime pacing loop: advance in small steps, watch both sides, stop only when a decision is needed.

Usage: python war_loop.py [steps=6] [step=1|10d]

Each step: wait_month.py <step> -> refresh_state -> war_watch.py -> list_popups -> list_wars.
- Notification-only popups (kind notification / likely_notification with one shown option) are answered
  automatically (option 0) and the loop continues; the game is re-paused afterwards.
- Stops on: a decision popup, a new battle in list_wars, or any ALERT line from war_watch
  (new enemy fleet in sight, enemy fleet grew/merged, enemy fleet crossed into "within 15% of our best fleet",
  enemy fleet arrived in / next to a system with our fleets).
- Pursuit leashes (run_action set_pursuit_leash): after each step, a leashed fleet that left its system is ordered back.
Owned by the tools session (2026-12-02; first version written by the minister session).
Prints a STOP line saying why.
"""
import json
import os
import subprocess
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
PY = os.path.join(HERE, "..", "..", "..", "..", ".venv", "Scripts", "python.exe")
STEPS = int(sys.argv[1]) if len(sys.argv) > 1 else 6
STEP = sys.argv[2] if len(sys.argv) > 2 else "1"


def run(*args, timeout=900):
    r = subprocess.run([PY, *args], cwd=HERE, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout)
    return (r.stdout or "") + (r.stderr or "")


def mcp(tool, params):
    out = run("mcpcall.py", tool, json.dumps(params))
    i = out.find("{")
    try:
        return json.loads(out[i:]) if i >= 0 else {}
    except Exception:
        return {"raw": out}


def battles():
    w = mcp("run_action", {"name": "list_wars", "params": {"max_age_s": 0}})
    out = []
    for war in w.get("wars", []) if isinstance(w, dict) else []:
        for b in war.get("last_battles", []) or []:
            out.append((b.get("date"), b.get("system"), b.get("attacker_losses"), b.get("defender_losses")))
    return set(out), w


def main():
    seen_battles, _ = battles()
    for i in range(STEPS):
        print(run("wait_month.py", STEP).strip().splitlines()[-1])
        mcp("refresh_state", {})
        lr = mcp("run_action", {"name": "enforce_pursuit_leashes"})
        for a in (lr.get("actions") or []) if isinstance(lr, dict) else []:
            print(f"leash: fleet {a.get('fleet_id')} at {a.get('at')} heading {a.get('heading')} -> back to {a.get('leash_system')}: {a.get('output') or a.get('status') or a.get('error')}")
        ww = run("war_watch.py")
        print("\n".join(l for l in ww.splitlines() if "transport x1 " not in l))
        pops = mcp("run_action", {"name": "list_popups"}).get("popups", [])
        decision = []
        for p in pops:
            opts = p.get("options") or []
            if p.get("kind") in ("notification", "likely_notification") and len(opts) <= 1:
                mcp("run_action", {"name": "answer_event", "params": {"player_event_id": p["player_event_id"], "option": 0}})
                print(f"auto-answered notification: {p.get('title')}")
            else:
                decision.append(p)
        mcp("exec_console", {"lines": ["game_paused true"]})
        b, w = battles()
        for war in w.get("wars", []) if isinstance(w, dict) else []:
            print("exhaustion us/them:", war.get("attacker_war_exhaustion_pct"), war.get("defender_war_exhaustion_pct"))
        if decision:
            print("STOP decision popup:", [(p.get("player_event_id"), p.get("title")) for p in decision])
            return
        new = b - seen_battles
        if new:
            print("STOP new battle:", sorted(new))
            return
        # war_watch only prints the "within 15%" ALERT when the ratio crosses the threshold (2026-12-02), so it is safe to stop on it
        alerts = [l for l in ww.splitlines() if "ALERT" in l]
        if alerts:
            print("STOP alerts:\n" + "\n".join(alerts))
            return
    print("DONE", STEPS, "steps without alerts")


if __name__ == "__main__":
    main()
