"""The dashboard's twin of the runtime's state.mark_vanished (dashboard.mark_vanished): a run whose
process vanished and that nobody holds is written failed at its step, with the reason and a run.end
event, by the snapshot and by the `al runs` summary path (RunModel.collect); a live, fresh, foreign,
containerised or unprobeable run, or one seen by a read-only dashboard, is never written.
fixtures_events.e1000003 is a died run of this host (exited pid, step build running, heartbeat 300 s
old, no run.lock)."""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

import dashboard
import fixtures_events

RUN = "e1000003"
HOLD = ("import fcntl, os, sys, time\n"
        "fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o644)\n"
        "fcntl.flock(fd, fcntl.LOCK_EX)\n"
        "print('held', flush=True)\n"
        "time.sleep(600)\n")


@pytest.fixture()
def ev(tmp_path: Path) -> dict[str, Path]:
    return fixtures_events.build(tmp_path)


def _state_path(ev: dict[str, Path]) -> Path:
    return ev["agents"] / RUN / "state.json"


def _quiet(ev: dict[str, Path], **more) -> None:
    """Move the run's heartbeat 20 minutes back (its process vanished that long ago)."""
    path = _state_path(ev)
    data = json.loads(path.read_text())
    then = time.time() - 20 * 60
    data.update(heartbeat=dashboard.datetime.fromtimestamp(then, dashboard.timezone.utc).isoformat(), **more)
    path.write_text(json.dumps(data, indent=2))
    dashboard.os.utime(path, (then, then))


def _summary(ev: dict[str, Path], **kwargs) -> dict:
    return dashboard.RunModel(dashboard.load_layer(ev["layer"], set()), RUN, dashboard.AggCache(), **kwargs).summary()


def _events(ev: dict[str, Path]) -> list[dict]:
    return [json.loads(line) for line in (ev["agents"] / RUN / "events.jsonl").read_text().splitlines() if line.strip()]


def test_the_snapshot_shows_a_vanished_run_as_failed_and_writes_it(ev):
    _quiet(ev)
    before = _events(ev)
    model = dashboard.Model([ev["layer"]], [])
    model.discover()
    model.tick()
    summary = model.summaries[f"events-shop/{RUN}"]
    assert summary["status"] == "failed" and summary["failed_step"] == "build"
    data = json.loads(_state_path(ev).read_text())
    assert data["status"] == "failed" and data["ended"]
    build = next(r for r in data["steps"] if r["name"] == "build")
    assert build["status"] == "failed" and dashboard.VANISHED in build["detail"]
    after = _events(ev)
    last = after[-1]
    assert len(after) == len(before) + 1
    assert last["type"] == "run.end" and last["reason"] == dashboard.VANISHED and last["step"] == "build"
    assert last["status"] == "failed" and last["exit"] is None and last["seq"] == before[-1]["seq"] + 1


def test_al_runs_summary_sees_the_vanished_run_failed(ev):
    _quiet(ev)
    assert _summary(ev)["status"] == "failed"
    assert json.loads(_state_path(ev).read_text())["status"] == "failed"


def test_a_live_lock_holder_is_left_alone(ev):
    _quiet(ev)
    before = _state_path(ev).read_bytes()
    child = subprocess.Popen([sys.executable, "-c", HOLD, str(ev["agents"] / RUN / "run.lock")],
                             stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == "held"
        assert _summary(ev)["status"] == "died"
    finally:
        child.kill()
        child.wait(timeout=30)
        child.stdout.close()
    assert _state_path(ev).read_bytes() == before


def test_a_fresh_state_or_another_host_is_left_alone(ev):
    before = _state_path(ev).read_bytes()
    assert _summary(ev)["status"] == "died"                 # heartbeat 300 s old: within the grace
    assert _state_path(ev).read_bytes() == before
    _quiet(ev, host="elsewhere.example")
    before = _state_path(ev).read_bytes()
    _summary(ev)
    assert _state_path(ev).read_bytes() == before


def test_a_dashboard_in_a_container_never_writes(ev):
    _quiet(ev)
    before = _state_path(ev).read_bytes()
    assert _summary(ev, can_see_pids=False)["status"] != "failed"
    assert _state_path(ev).read_bytes() == before


def test_a_read_only_dashboard_never_writes(ev):
    _quiet(ev)
    state_before = _state_path(ev).read_bytes()
    events_before = (ev["agents"] / RUN / "events.jsonl").read_bytes()
    model = dashboard.Model([ev["layer"]], [], read_only=True)
    model.discover()
    model.tick()
    assert model.summaries[f"events-shop/{RUN}"]["status"] == "died"
    assert _state_path(ev).read_bytes() == state_before
    assert (ev["agents"] / RUN / "events.jsonl").read_bytes() == events_before
    assert _summary(ev, may_mark=False)["status"] == "died"
    assert _state_path(ev).read_bytes() == state_before
    assert (ev["agents"] / RUN / "events.jsonl").read_bytes() == events_before


def test_an_impossible_lock_probe_writes_nothing(ev, monkeypatch):
    _quiet(ev)
    before = _state_path(ev).read_bytes()
    events_before = (ev["agents"] / RUN / "events.jsonl").read_bytes()

    def denied(*args, **kwargs):
        raise PermissionError(13, "denied")
    monkeypatch.setattr(dashboard.fcntl, "flock", denied)
    assert _summary(ev)["status"] != "failed"
    assert _state_path(ev).read_bytes() == before
    assert (ev["agents"] / RUN / "events.jsonl").read_bytes() == events_before
