"""A step waiting for a slot, and a run in its freshen and recheck phase, in words (queued_fixtures.py):
which slot, who holds it, since when; the commits being merged; each check re-run after that."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

import dashboard
import queued_fixtures
from queued_fixtures import AGENT_TEXT, RECHECK_TEXT


@pytest.fixture()
def q(tmp_path: Path) -> dict:
    return queued_fixtures.build(tmp_path)


def model_for(layer: Path) -> dashboard.Model:
    model = dashboard.Model([layer], [])
    model.discover()
    model.tick()
    return model


def detail(model: dashboard.Model, run: str) -> dict:
    return model.run_detail("queue-shop", run)


def step(summary: dict, name: str) -> dict:
    return next(s for s in summary["steps"] if s["name"] == name)


def test_a_step_waiting_for_an_agent_slot_names_its_holders(q):
    data = detail(model_for(q["layer"]), "3d4e5f60")
    summary = data["summary"]
    queued = summary["queued"]
    assert queued["text"] == AGENT_TEXT
    assert queued["since"] == pytest.approx(q["now"] - 360, abs=0.01)
    assert (queued["pool"], queued["limit"], queued["step"]) == ("agents", 2, "build")
    assert summary["current"]["action"] == AGENT_TEXT
    assert data["steps_detail"]["build"]["queued"]["text"] == AGENT_TEXT
    assert step(summary, "build")["status"] == "running"
    assert data["steps_detail"]["build"]["status"] == "running"
    assert summary["waiting"] == "agents"   # what layer_slots and the voice queue tool read


def test_after_slot_acquire_the_step_runs_and_the_timeline_shows_the_wait(q):
    data = detail(model_for(q["layer"]), "4e5f6071")
    summary = data["summary"]
    assert summary["queued"] is None
    assert summary["current"]["action"] != AGENT_TEXT
    assert "queued" not in data["steps_detail"]["build"]
    assert step(summary, "build")["status"] == "running"
    wait = next(b for b in data["timeline"]["bars"] if b["kind"] == "wait" and b["step"] == "build")
    assert (wait["label"], wait["waited"], wait["status"]) == ("waited 2 min for an agent slot", 125.0, "done")


def test_a_missing_or_unreadable_slot_file_is_holder_unknown(q):
    slots = q["agents"] / ".slots"
    (slots / "agents.1.lock").unlink()
    queued = model_for(q["layer"]).run_detail("queue-shop", "3d4e5f60")["summary"]["queued"]
    assert queued["text"].endswith("(2/2 busy: run 5e6f7a8b step build, holder unknown)")
    (slots / "agents.0.lock").unlink()
    (slots / "agents.0.lock").mkdir()
    queued = model_for(q["layer"]).run_detail("queue-shop", "3d4e5f60")["summary"]["queued"]
    assert queued["holders"] == ["holder unknown", "holder unknown"]
    assert queued["text"] == "waiting for an agent slot (2/2 busy: holder unknown, holder unknown)"
    shutil.rmtree(slots)
    assert dashboard.slot_holders(q["layer"], "agents", 2) == ["holder unknown", "holder unknown"]


def test_freshen_shows_the_commits_it_merges_and_marks_review(q):
    data = detail(model_for(q["layer"]), "7081920a")
    summary = data["summary"]
    phase = summary["phase"]
    assert phase["kind"] == "freshen" and phase["step"] == "freshen-review"
    assert phase["text"] == "merging 3 new integration commits"
    assert phase["since"] == pytest.approx(q["now"] - 300, abs=0.01)
    assert summary["queued"] is None
    assert summary["current"]["action"] == phase["text"]
    assert step(summary, "review")["note"] == "not started: rechecking first"
    assert step(summary, "review")["status"] == "pending"
    assert data["steps_detail"]["review"]["note"] == "not started: rechecking first"
    assert data["steps_detail"]["freshen-review"]["phase"]["text"] == phase["text"]


def test_recheck_lists_each_check_done_running_or_waiting_for_a_slot(q):
    data = detail(model_for(q["layer"]), "6f708192")
    summary = data["summary"]
    phase = summary["phase"]
    assert phase["kind"] == "recheck"
    assert phase["text"] == RECHECK_TEXT
    assert [(c["name"], c["state"]) for c in phase["checks"]] == [
        ("test-compiler", "done"), ("test-runtime", "running"), ("test-dashboard", "waiting")]
    assert phase["since"] == pytest.approx(q["now"] - 240, abs=0.01)
    assert summary["current"]["action"] == phase["text"]
    assert step(summary, "review")["note"] == "not started: rechecking first"
    assert data["steps_detail"]["review"]["note"] == "not started: rechecking first"


def test_the_normal_display_returns_when_recheck_ends(q):
    model = model_for(q["layer"])
    assert model.run_detail("queue-shop", "6f708192")["summary"]["phase"] is not None
    queued_fixtures.end_recheck(q["agents"], q["now"])
    model.tick()
    data = model.run_detail("queue-shop", "6f708192")
    summary = data["summary"]
    assert summary["phase"] is None and summary["queued"] is None
    assert "note" not in step(summary, "review")
    assert "note" not in data["steps_detail"]["review"]
    assert summary["current"]["step"] == "review"
