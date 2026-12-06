"""The dashboard's POST /api/start and its start-again go through the layer launcher's request guard
(launch.request_guard): a request that has a run already is 409 {confirm: "again"}, "Start anyway"
(`confirm_again`) starts it and the start record says so. Real server, the layer's real launcher."""
from __future__ import annotations

import json
from pathlib import Path

from conftest import start_server, stop_server
from test_start import key, plan_build, post, run_dirs, wait_state

TEXT = "Sort the notes"
A, C = "a0000001", "c0000003"


def _run(layer: Path, run_id: str, status: str, started: str, *, replaces: str = "", settled: str = "",
         by: str = "") -> None:
    run = layer / "agents" / run_id
    run.mkdir(parents=True, exist_ok=True)
    state = {"adw_id": run_id, "adw": "plan-build", "status": status, "source": "cli", "prompt": TEXT,
             "started": started, "ended": started, "steps": []}
    if replaces:
        state["replaces"] = replaces
    (run / "state.json").write_text(json.dumps(state), encoding="utf-8")
    (run / "request.md").write_text(TEXT + "\n", encoding="utf-8")
    if settled:
        (run / "settlement.json").write_text(json.dumps({"as": settled, "by": by, "note": "", "who": "Robin",
                                                         "at": started, "via": "dashboard"}), encoding="utf-8")


def test_dashboard_start_goes_through_the_guard(start_site):
    notes = start_site["notes"]
    _run(notes, A, "handed-over", "2026-11-01T10:00:00+00:00", settled="landed", by="abc1234")
    running = start_server(["--layer", str(notes)])
    try:
        body = plan_build(TEXT)
        status, asked = post(running, body)
        assert status == 409 and asked["confirm"] == "again", asked
        assert A in asked["message"] and "landed" in asked["message"]
        assert run_dirs(notes) == [A]
        status, started = post(running, {**body, "confirm_again": True})
        assert status == 202, started
        new = started["run_id"]
        assert new != A
        starts = json.loads((notes / "agents" / "starts.json").read_text())["starts"]
        entry, = [e for e in starts.values() if e["run_id"] == new]
        assert entry["by"] == "dashboard" and entry["via"] == "start" and entry["again"] is True
        wait_state(notes, new)
    finally:
        stop_server(running)


def test_dashboard_start_again_of_an_older_attempt_is_refused(start_site):
    notes = start_site["notes"]
    _run(notes, A, "failed", "2026-11-01T10:00:00+00:00")
    _run(notes, C, "failed", "2026-11-01T11:00:00+00:00", replaces=A)
    running = start_server(["--layer", str(notes)])
    try:
        status, refused = post(running, {"layer": "notes", "again": A, "request_key": key()})
        assert status == 409, refused
        assert C in refused["error"]
        assert run_dirs(notes) == [A, C]
    finally:
        stop_server(running)
