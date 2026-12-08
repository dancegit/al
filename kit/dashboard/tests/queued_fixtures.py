"""A fixture layer whose running runs wait: for an agent slot, or in the freshen step before review
(merging new base commits, then re-running the checks). Written as code, like fixtures_events.py;
the event shapes follow kit/runtime/adw_modules/slots.py and freshen.py. Run ids and slot holders
are invented.

Runs in queue-shop.al (all running: this process's pid, a fresh heartbeat):
  3d4e5f60  step `build` waits for an agent slot (limit 2) since now-360
  4e5f6071  step `build` waited 125 s for an agent slot, then acquired it
  6f708192  freshen-review re-runs its checks: test-compiler passed, test-runtime running,
            test-dashboard waits for a check slot
  7081920a  freshen-review merges 3 new base commits; no check has started again yet

Slot files (agents/.slots): agents.0 / agents.1 / checks.0 / checks.1, each naming the run that holds it.
"""
from __future__ import annotations

import json
import os
import socket
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import fixtures
from fixtures import rec, state, step_check, step_run
from fixtures_events import Events, MODEL

NAME = "queue-shop"
CHECKS = ("test-compiler", "test-runtime", "test-dashboard")
SLOT_FILES = {"agents.0.lock": "4101 adw 5e6f7a8b step build\n", "agents.1.lock": "4102 adw 9c0d1e2f step review\n",
              "checks.0.lock": "4103 adw 6f708192 check test-runtime\n", "checks.1.lock": "4104 adw 8091a2b3 check lint\n"}
AGENT_TEXT = "waiting for an agent slot (2/2 busy: run 5e6f7a8b step build, run 9c0d1e2f step review)"
RECHECK_TEXT = ("re-running checks after freshen: test-compiler ✓, test-runtime running, test-dashboard waiting for a "
                "check slot (2/2 busy: run 6f708192 check test-runtime, run 8091a2b3 check lint)")

IR = dict(fixtures.IR, name=NAME, description="Fixture layer with runs that wait for slots or re-check",
          codebase={**fixtures.IR["codebase"], "commands": [{"name": n, "run": f"make {n}"} for n in CHECKS]},
          adws=[{**fixtures.IR["adws"][0], "description": "build, three checks, an agent review, ship",
                 "steps": [step_run("build", "implement", args=["$plan"]), *(step_check(n, 1) for n in CHECKS),
                           {"implement": "implement", "kind": "review", "name": "review", "patch": "plan-patch"},
                           {"kind": "ship", "message": "", "name": "ship"}]}])


def stamp(at: float) -> str:
    return datetime.fromtimestamp(at, timezone.utc).isoformat(timespec="milliseconds")


def recheck(ev: Events, rid: str, name: str, start: float | None, end: float | None, exit_: int | None = 0) -> None:
    """A re-check by freshen-review (check.start at `start`, check.end at `end`; either may be None)."""
    span = {"step": name, "owner": "freshen-review", "phase": "recheck", "cmd": name, "attempt": 2,
            "log": f"agents/{rid}/checks/{name}.2.log"}
    if start is not None:
        ev.add(stamp(start), "check.start", **span)
    if end is not None:
        ev.add(stamp(end), "check.end", **span, exit=exit_, seconds=end - (start or end))


def build(root: Path, now: float | None = None) -> dict:
    """Write queue-shop.al below root. `now` (epoch) anchors every time; returned with the paths."""
    now = time.time() if now is None else now
    layer = Path(root) / f"{NAME}.al"
    fixtures.write(layer / "agentic-layer.json", json.dumps(IR, indent=2))
    agents = layer / "agents"
    host = socket.gethostname()
    for name, text in SLOT_FILES.items():
        fixtures.write(agents / ".slots" / name, text)

    def running(rid: str, prompt: str, records: list[dict], ev: Events, **extra) -> None:
        run = agents / rid
        fixtures.write(run / "events.jsonl", ev.text())
        fixtures.write(run / "state.json", json.dumps(dict(
            state(rid, "zte", prompt, "running", 0, None, records), started=stamp(now - 400), pid=os.getpid(),
            host=host, heartbeat=stamp(now - 1), **extra), indent=2))
        fixtures.write(run / "run.log", f"2026-11-01T10:00:00.000Z [adw {rid}] zte start: class=bug dry_run=False\n")

    def start(rid: str) -> Events:
        ev = Events()
        ev.add(stamp(now - 400), "run.start", adw="zte", adw_id=rid, klass="bug", dry_run=False, resumed=False,
               pid=os.getpid(), host=host, fanout_parent=None)
        ev.add(stamp(now - 399.9), "slot.acquire", pool="runs", slot=0, waited=0.0, who=f"adw {rid}")
        return ev

    def waiting_build(rid: str) -> Events:
        ev = start(rid)
        ev.add(stamp(now - 362), "step.start", step="build", kind="run", attempt=1)
        ev.add(stamp(now - 361), "agent.start", step="build", owner="build", agent="claude", agent_kind="claude-code",
               model=MODEL, model_set="heavy")
        ev.add(stamp(now - 360), "slot.wait", pool="agents", limit=2, who=f"adw {rid} step build")
        return ev

    build_running = [{**rec("build", "run", "running", 0, None), "started": stamp(now - 362)}]

    # ---- 3d4e5f60: build waits for an agent slot
    running("3d4e5f60", "Fix the cart total rounding", build_running, waiting_build("3d4e5f60"))

    # ---- 4e5f6071: build waited 125 s, then got its slot
    ev = waiting_build("4e5f6071")
    ev.add(stamp(now - 235), "slot.acquire", pool="agents", slot=0, waited=125.0, who="adw 4e5f6071 step build")
    running("4e5f6071", "Fix the coupon expiry check", build_running, ev)

    # ---- 6f708192 / 7081920a: in freshen-review
    def freshen_records() -> list[dict]:
        return [{**rec("build", "run", "passed", 0, 0), "started": stamp(now - 395), "ended": stamp(now - 340)},
                *({**rec(n, "check", "passed", 0, 0, "exit 0"), "started": stamp(now - 340 + 10 * i),
                   "ended": stamp(now - 331 + 10 * i)} for i, n in enumerate(CHECKS)),
                {**rec("freshen-review", "freshen", "running", 0, None), "started": stamp(now - 300)}]

    plan = {"freshen": {"review": {"behind": 3}}}

    rid = "6f708192"
    ev = start(rid)
    ev.add(stamp(now - 300), "step.start", step="freshen-review", kind="freshen", attempt=1)
    recheck(ev, rid, "test-compiler", now - 240, now - 200)
    recheck(ev, rid, "test-runtime", now - 199, None)
    ev.add(stamp(now - 120), "slot.wait", pool="checks", limit=2, who=f"adw {rid} check test-dashboard")
    running(rid, "Fix the stale price cache", freshen_records(), ev, proof_plan=plan)
    fixtures.write(agents / rid / "checks" / "test-compiler.2.log", "12 passed\n")
    fixtures.write(agents / rid / "checks" / "test-runtime.2.log", "collecting ...\n")

    rid = "7081920a"
    ev = start(rid)
    ev.add(stamp(now - 300), "step.start", step="freshen-review", kind="freshen", attempt=1)
    running(rid, "Fix the empty basket message", freshen_records(), ev, proof_plan=plan)
    return {"layer": layer, "agents": agents, "now": now}


def end_recheck(agents: Path, now: float) -> None:
    """6f708192 finishes its re-checks and starts review: the events and state.json say so."""
    rid, run = "6f708192", agents / "6f708192"
    ev = Events()
    recheck(ev, rid, "test-runtime", None, now - 60)   # its start is in the file already
    ev.add(stamp(now - 59), "slot.acquire", pool="checks", slot=0, waited=61.0, who=f"adw {rid} check test-dashboard")
    recheck(ev, rid, "test-dashboard", now - 59, now - 30)
    ev.add(stamp(now - 29), "step.end", step="freshen-review", kind="freshen", status="passed", detail="", seconds=271)
    ev.add(stamp(now - 28), "step.start", step="review", kind="review", attempt=1)
    with (run / "events.jsonl").open("a") as handle:
        handle.write(ev.text())
    data = json.loads((run / "state.json").read_text())
    for record in data["steps"]:
        if record["name"] == "freshen-review":
            record.update(status="passed", ended=stamp(now - 29))
    data["steps"].append({**rec("review", "review", "running", 0, None), "started": stamp(now - 28)})
    (run / "state.json").write_text(json.dumps(data, indent=2))


if __name__ == "__main__":
    print(build(Path(sys.argv[1])))
