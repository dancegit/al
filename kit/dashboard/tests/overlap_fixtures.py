"""A fixture layer with a run that waits for another run changing the same area (the step `overlap`,
kit/runtime/adw_modules/overlap.py). Written as code, like queued_fixtures.py; the record shapes follow
overlap.py. Run ids and areas are invented.

Runs in tide-shop.al (all running: this process's pid, a fresh heartbeat):
  1a2b3c4d  step `build`; has claimed area storefront and hot file shop/static/app.js since now-900
  2b3c4d5e  step `overlap` since now-360: waiting for 1a2b3c4d (same area: storefront)
  3c4d5e6f  step `build`; has claimed area billing since now-300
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
from fixtures import rec, state, step_run
from fixtures_events import Events

NAME = "tide-shop"
WAIT_TEXT = "waiting for 1a2b3c4d (same area: storefront)"
HOT = "shop/static/app.js"

IR = dict(fixtures.IR, name=NAME, description="Fixture layer with a run that waits for another one",
          adws=[{**fixtures.IR["adws"][0], "description": "plan, build, ship",
                 "steps": [step_run("plan", "feature"), step_run("build", "implement", args=["$plan"]),
                           {"kind": "ship", "message": "", "name": "ship"}]}])


def stamp(at: float) -> str:
    return datetime.fromtimestamp(at, timezone.utc).isoformat(timespec="milliseconds")


def build(root: Path, now: float | None = None) -> dict:
    """Write tide-shop.al below root. `now` (epoch) anchors every time; returned with the paths."""
    now = time.time() if now is None else now
    layer = Path(root) / f"{NAME}.al"
    fixtures.write(layer / "agentic-layer.json", json.dumps(IR, indent=2))
    agents = layer / "agents"
    host = socket.gethostname()

    def running(rid: str, prompt: str, records: list[dict], ev: Events, record: dict, started: float) -> None:
        run = agents / rid
        fixtures.write(run / "events.jsonl", ev.text())
        fixtures.write(run / "state.json", json.dumps(dict(
            state(rid, "zte", prompt, "running", 0, None, records), started=stamp(started), pid=os.getpid(),
            host=host, heartbeat=stamp(now - 1), overlap=record), indent=2))
        fixtures.write(run / "run.log", f"2026-11-01T10:00:00.000Z [adw {rid}] zte start: class=feature dry_run=False\n")

    def start(rid: str, at: float) -> Events:
        ev = Events()
        ev.add(stamp(at), "run.start", adw="zte", adw_id=rid, klass="feature", dry_run=False, resumed=False,
               pid=os.getpid(), host=host, fanout_parent=None)
        ev.add(stamp(at + 0.1), "slot.acquire", pool="runs", slot=0, waited=0.0, who=f"adw {rid}")
        ev.add(stamp(at + 1), "step.start", step="plan", kind="run", attempt=1)
        ev.add(stamp(at + 40), "step.end", step="plan", kind="run", status="passed", detail="ok", seconds=39.0)
        return ev

    def planned(at: float) -> dict:
        return {**rec("plan", "run", "passed", 0, 0), "started": stamp(at + 1), "ended": stamp(at + 40)}

    def building(rid: str, prompt: str, at: float, record: dict) -> None:
        ev = start(rid, at)
        ev.add(stamp(at + 41), "step.start", step="build", kind="run", attempt=1)
        records = [planned(at), {**rec("build", "run", "running", 0, None), "started": stamp(at + 41)}]
        running(rid, prompt, records, ev, record, at)

    # ---- 1a2b3c4d: changing the storefront
    building("1a2b3c4d", "Make the cart button in shop/static/app.js blue", now - 941,
             {"areas": ["storefront"], "hot": [HOT], "paths": [HOT], "claimed": stamp(now - 900)})

    # ---- 2b3c4d5e: waits for 1a2b3c4d
    rid, at = "2b3c4d5e", now - 401
    ev = start(rid, at)
    ev.add(stamp(now - 360), "step.start", step="overlap", kind="overlap", attempt=1)
    ev.add(stamp(now - 360), "slot.release", pool="runs", slot=0, held=40.0, who=f"adw {rid}")
    ev.add(stamp(now - 360), "overlap.wait", **{"for": "1a2b3c4d", "reason": "same area: storefront",
                                                 "areas": ["storefront"], "hot": [HOT]})
    records = [planned(at), {**rec("overlap", "overlap", "running", 0, None), "started": stamp(now - 360)}]
    running(rid, "Show the cart total in shop/static/app.js", records, ev,
            {"areas": ["storefront"], "hot": [HOT], "paths": [HOT], "queued": stamp(now - 360),
             "waiting": {"for": "1a2b3c4d", "reason": "same area: storefront", "since": stamp(now - 360),
                         "text": WAIT_TEXT}}, at)
    with (agents / rid / "run.log").open("a", encoding="utf-8") as log:
        log.write(f"2026-11-01T10:01:00.000Z [adw {rid}] {WAIT_TEXT}\n")

    # ---- 3c4d5e6f: changing billing, in parallel
    building("3c4d5e6f", "Round invoice totals in billing/invoice.py", now - 341,
             {"areas": ["billing"], "hot": [], "paths": ["billing/invoice.py"], "claimed": stamp(now - 300)})
    return {"layer": layer, "agents": agents, "now": now}


if __name__ == "__main__":
    print(build(Path(sys.argv[1])))
