"""A run whose process vanished (SIGKILL, OOM, a reboot) is ended by whoever sees it first:
state.mark_vanished marks it failed at the step it was in, with the reason and one run.end event,
only when its state is quiet, of this host, no recorded pid lives and run.lock can be taken. A
resume then continues from that step instead of refusing a run that "is running"."""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_decide import ADW_ID  # noqa: E402
from test_run_owner import held_by_child, run_events, strictly_increasing  # noqa: E402
from test_standin import no_settings_of_the_person, stopped_run  # noqa: E402,F401 — the same autouse fixture

from adw_modules import assign, ir, launch, runner, state as state_module  # noqa: E402

QUIET = 20 * 60


def _state_path(layer_dir: Path) -> Path:
    return state_module.run_dir(layer_dir, ADW_ID) / "state.json"


def _exited_pid() -> int:
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait(timeout=30)
    return child.pid


def _vanish(layer_dir: Path, step: str, **more) -> dict:
    """The run's state as a SIGKILL during `step` leaves it: running, the step running, the pid gone,
    and nothing written for 20 minutes."""
    path = _state_path(layer_dir)
    data = json.loads(path.read_text(encoding="utf-8"))
    for record in data["steps"]:
        if record["name"] == step:
            record.update(status="running", ended="", detail="")
    then = time.time() - QUIET
    data.update(status="running", ended="", pid=_exited_pid(), host=socket.gethostname(),
                heartbeat=datetime.fromtimestamp(then, timezone.utc).isoformat())
    data.update(more)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.utime(path, (then, then))
    return data


def _on_disk(layer_dir: Path) -> dict:
    return json.loads(_state_path(layer_dir).read_text(encoding="utf-8"))


def _step(data: dict, name: str) -> dict:
    return next(record for record in data["steps"] if record["name"] == name)


def test_a_vanished_run_is_marked_failed_at_its_step(make_layer, tmp_path):
    layer_dir = stopped_run(make_layer, tmp_path)
    before = _vanish(layer_dir, "test")
    assert state_module.mark_vanished(layer_dir, ADW_ID) == "dead"
    data = _on_disk(layer_dir)
    assert data["status"] == "failed" and data["ended"]
    failed = _step(data, "test")
    assert failed["status"] == "failed" and state_module.VANISHED in failed["detail"] and failed["ended"]
    for record in before["steps"]:
        if record["name"] != "test":
            assert _step(data, record["name"]) == record
    found = run_events(layer_dir)
    last = found[-1]
    assert last["type"] == "run.end" and last["status"] == "failed" and last["step"] == "test"
    assert last["reason"] == state_module.VANISHED and last["at"] and last["exit"] is None
    assert strictly_increasing(found)


def test_a_second_reader_finds_it_already_marked(make_layer, tmp_path):
    layer_dir = stopped_run(make_layer, tmp_path)
    _vanish(layer_dir, "test")
    assert state_module.mark_vanished(layer_dir, ADW_ID) == "dead"
    assert state_module.mark_vanished(layer_dir, ADW_ID) == ""
    assert len([e for e in run_events(layer_dir) if e.get("reason") == state_module.VANISHED]) == 1


def test_a_resume_continues_from_the_step_the_run_vanished_in(make_layer, tmp_path):
    layer_dir = stopped_run(make_layer, tmp_path)
    before = _vanish(layer_dir, "test")
    runner.main("demo", layer_dir, ["--resume", "--adw-id", ADW_ID])
    found = run_events(layer_dir)
    vanished = next(i for i, e in enumerate(found) if e["type"] == "run.end" and e.get("reason") == state_module.VANISHED)
    assert any(e["type"] == "run.start" and e.get("resumed") is True for e in found[vanished + 1:])
    after = _on_disk(layer_dir)
    for name in ("plan", "build"):
        assert _step(after, name)["attempts"] == _step(before, name)["attempts"]
    assert _step(after, "test")["attempts"] == _step(before, "test")["attempts"] + 1


def test_launch_resumes_a_vanished_run_instead_of_refusing_it(make_layer, tmp_path):
    layer_dir = stopped_run(make_layer, tmp_path)
    _vanish(layer_dir, "build")
    started: list[tuple[list[str], dict]] = []

    def spawn(argv, **kw):
        started.append((list(argv), _on_disk(layer_dir)))
    result = launch.resume(ir.load(layer_dir), ADW_ID, spawn=spawn)
    assert result["status"] == "resumed", result
    assert len(started) == 1
    argv, seen = started[0]
    assert argv[-3:] == ["--resume", "--adw-id", ADW_ID]
    assert state_module.VANISHED in _step(seen, "build")["detail"]
    assert any(e.get("reason") == state_module.VANISHED for e in run_events(layer_dir))


def test_a_live_lock_holder_leaves_the_run_running(make_layer, tmp_path):
    layer_dir = stopped_run(make_layer, tmp_path)
    _vanish(layer_dir, "test")
    before = _state_path(layer_dir).read_bytes()
    with held_by_child(layer_dir):
        assert state_module.mark_vanished(layer_dir, ADW_ID) == "alive"
    assert _state_path(layer_dir).read_bytes() == before


def test_a_live_lease_pid_leaves_the_run_running(make_layer, tmp_path):
    layer_dir = stopped_run(make_layer, tmp_path)
    _vanish(layer_dir, "test")
    (layer_dir / "agents" / ".ports.json").write_text(json.dumps({ADW_ID: {"ports": [], "pid": os.getpid()}}))
    before = _state_path(layer_dir).read_bytes()
    assert state_module.mark_vanished(layer_dir, ADW_ID) == "alive"
    assert _state_path(layer_dir).read_bytes() == before


def test_a_state_written_a_moment_ago_is_left_running(make_layer, tmp_path):
    layer_dir = stopped_run(make_layer, tmp_path)
    _vanish(layer_dir, "test")
    os.utime(_state_path(layer_dir))
    assert state_module.mark_vanished(layer_dir, ADW_ID) == "unknown"
    assert _on_disk(layer_dir)["status"] == "running"


def test_a_run_of_another_host_is_left_running(make_layer, tmp_path):
    layer_dir = stopped_run(make_layer, tmp_path)
    _vanish(layer_dir, "test", host="elsewhere.example")
    before = _state_path(layer_dir).read_bytes()
    assert state_module.mark_vanished(layer_dir, ADW_ID) == "unknown"
    assert _state_path(layer_dir).read_bytes() == before


def test_an_impossible_lock_probe_is_unknown(make_layer, tmp_path, monkeypatch):
    layer_dir = stopped_run(make_layer, tmp_path)
    _vanish(layer_dir, "test")
    before = _state_path(layer_dir).read_bytes()

    def denied(*args, **kwargs):
        raise PermissionError(13, "denied")
    with monkeypatch.context() as patch:
        patch.setattr(state_module.fcntl, "flock", denied)
        assert state_module.mark_vanished(layer_dir, ADW_ID) == "unknown"
    assert _state_path(layer_dir).read_bytes() == before
    real_open = os.open

    def no_lock_file(path, *args, **kwargs):
        if str(path).endswith(state_module.RUN_LOCK):
            raise PermissionError(13, "denied")
        return real_open(path, *args, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(state_module.os, "open", no_lock_file)
        assert state_module.mark_vanished(layer_dir, ADW_ID) == "unknown"
    assert _state_path(layer_dir).read_bytes() == before


def test_the_deciders_poll_marks_a_vanished_run(make_layer, tmp_path):
    layer_dir = stopped_run(make_layer, tmp_path)
    _vanish(layer_dir, "test")
    assert ADW_ID in assign.stopped_runs(ir.load(layer_dir))
    data = _on_disk(layer_dir)
    assert data["status"] == "failed" and state_module.VANISHED in _step(data, "test")["detail"]
