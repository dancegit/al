"""The standing delegation in the dashboard's model (kit/runtime/adw_modules/delegation.py): the
reserved class and the stand-in's rationale in a run's summary, the delegation and its metrics in
the Stand-in panel's view (the layers of /api/snapshot), the switch through POST /api/decider, and the loop's sweep of a delegating
layer through the layer's own adws/standin.py. No browser; the layers are start_layer's."""
from __future__ import annotations

import json
from datetime import datetime

import dashboard as d
import delegation_fixtures as df
from conftest import start_server, stop_server
from standin_fixtures import post
from test_standin_model import model_for, view_of


def test_summary_carries_reserved_class_and_rationale(start_site):
    notes = start_site["notes"]
    df.site(notes)
    model = model_for(notes, no_standin=True)
    reserved = model.summaries[f"notes/{df.RESERVED}"]
    assert (reserved["reserved"], reserved["reserved_question"]) == ("money", df.QUESTION)
    assert reserved["standin_last"]["reserved"] == "money" and reserved["standin_last"]["question"] == df.QUESTION
    decided = model.summaries[f"notes/{df.DECIDED}"]
    assert decided["reserved"] == "" and decided["reserved_question"] == ""
    last = decided["standin_last"]
    assert (last["action"], last["status"], last["why"], last["started"]) == ("bugfix", "acted", df.WHY, df.STARTED)
    assert (last["tier"], last["model"], last["summary"]) == ("heavy", "claude-opus-5-5", "A genuine defect: start a bug run.")
    detail = model.run_detail("notes", df.DECIDED)
    (entry,) = detail["decisions"]
    assert (entry["started"], entry["tier"], entry["delegated"], entry["failures"]) == (
        df.STARTED, "heavy", True, "0a1b2c3d4e5f")
    (entry,) = model.run_detail("notes", df.RESERVED)["decisions"]
    assert (entry["reserved"], entry["question"], entry["status"]) == ("money", df.QUESTION, "escalated")


def test_panel_view_has_delegation_and_metrics(start_site):
    notes = start_site["notes"]
    df.site(notes)
    running = start_server(["--layer", str(notes), "--no-stand-in"])
    try:
        view = next(item for item in running.json("/api/snapshot")["layers"] if item["key"] == "notes")["standin"]
        assert (view["delegate"], view["sweep_minutes"], view["mode"]) == (True, 30, "auto")
        assert set(view["reserved_classes"]) >= {"money", "live-trading", "credentials", "protected-path"}
        today = datetime.now().astimezone().date().isoformat()
        assert view["metrics"] == [{"day": today, "decided": 1, "escalated": 1, "failed": 1}]
    finally:
        stop_server(running)
    df.delegate(notes, on=False)
    model = model_for(notes, no_standin=True)
    assert view_of(model, "notes")["delegate"] is False and view_of(model, "notes")["sweep_minutes"] == 30


def test_decider_post_sets_delegate(start_site, monkeypatch):
    monkeypatch.delenv("AL_DECIDER", raising=False)
    notes = start_site["notes"]
    running = start_server(["--layer", str(notes)])
    setting = notes / d.DECIDER_FILE
    try:
        status, data = post(running, {"layer": "notes", "delegate": True}, path="/api/decider")
        assert status == 200, data
        assert json.loads(setting.read_text()) == {"version": 1, "delegate": True}
        assert data["standin"]["delegate"] is True
        status, data = post(running, {"layer": "notes", "sweep_minutes": 45}, path="/api/decider")
        assert status == 200 and json.loads(setting.read_text())["sweep_minutes"] == 45 and data["standin"]["sweep_minutes"] == 45
        assert post(running, {"layer": "notes", "sweep_minutes": 2}, path="/api/decider")[0] == 400
        assert post(running, {"layer": "notes", "delegate": "yes"}, path="/api/decider")[0] == 400
        assert post(running, {"layer": "notes", "delegate": True, "paused": True}, path="/api/decider")[0] == 400
        assert post(running, {"layer": "notes", "delegate": True, "extra": 1}, path="/api/decider")[0] == 400   # unknown key
        assert post(running, {"layer": "notes", "delegate": True}, path="/api/decider", X_AL_Dashboard=None)[0] == 403
        status, data = post(running, {"layer": "notes", "delegate": False}, path="/api/decider")
        assert status == 200 and json.loads(setting.read_text()) == {"version": 1, "sweep_minutes": 45}
    finally:
        stop_server(running)
    running = start_server(["--layer", str(notes), "--read-only"])
    try:
        assert post(running, {"layer": "notes", "delegate": True}, path="/api/decider")[0] in (403, 409)
    finally:
        stop_server(running)


def test_the_loop_sweeps_a_delegating_layer(start_site, monkeypatch):
    monkeypatch.delenv("AL_DECIDER", raising=False)
    notes, bare = start_site["notes"], start_site["bare"]
    df.delegate(notes)
    df.delegate(bare, on=False)                                   # auto, without a delegation
    logs = {name: df.fake_script(layer) for name, layer in (("notes", notes), ("bare", bare))}
    model = model_for(notes, bare, idle=True)                    # its first tick looked already
    queued = list(model.standin_queue.queue)
    assert ("notes", "sweep", {"run": "sweep"}) in queued
    assert not [q for q in queued if q[0] == "bare" and q[1] == "sweep"]
    model.standin_tick = 0
    model.tick_standin(model.standin_swept["notes"] + 10)       # within SWEEP_EVERY: not queued again
    assert [q for q in model.standin_queue.queue if q[1] == "sweep"] == [("notes", "sweep", {"run": "sweep"})]
    result = model.standin_handle(model.layers["notes"], "sweep", {"run": "sweep"})
    assert result["status"] == "swept"
    assert ["sweep", "--limit", "1", "--json"] in df.argvs(logs["notes"])
    assert not [argv for argv in df.argvs(logs["bare"]) if argv[:1] == ["sweep"]]
    assert "notes/sweep" not in model.standin_pending
    model.standin_tick = 0
    model.tick_standin(model.standin_swept["notes"] + d.SWEEP_EVERY + 1)   # a minute later: once more
    assert len([q for q in model.standin_queue.queue if q[1] == "sweep"]) == 2
