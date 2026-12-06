"""One guard for duplicate starts: launch.start refuses a request that has a run already
(launch.request_guard), unless `again`; a start-again only of the newest attempt, and only while no
other run of the request is open or landed; every start record says who started it and how."""
from __future__ import annotations

import json
import socket
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

from adw_modules import ir, launch

TEXT = "tidy the readme"
A, B, C, D = "a0000001", "b0000002", "c0000003", "d0000004"


def _layer(make_layer) -> Path:
    return make_layer({
        "agents": [{"id": "mock", "kind": "mock", "scriptDir": "mock", "status": "stable", "timeout": 20}],
        "commands": [{"name": "plan", "template": "plan", "modelSet": "base", "output": "path"},
                     {"name": "review", "template": "review", "modelSet": "base", "output": "json"}],
        "environments": [{"id": "worktree", "kind": "worktree", "dir": "trees", "copyFiles": [],
                          "portBase": 26400, "portsPerRun": 0, "keep": "never", "status": "stable"}],
        "forge": {"id": "none", "kind": "none", "status": "stable", "remote": ""},
        "promptInputs": [{"id": "cli", "kind": "cli", "status": "stable", "allowStdin": False}],
        "adws": [{"name": "demo", "agent": "mock", "review": "auto", "environment": ["worktree"],
                  "input": ["cli"], "classes": ["chore"], "trigger": [],
                  "steps": [{"name": "plan", "kind": "run", "command": "plan"}]}],
    })


def _run(layer_dir: Path, run_id: str, status: str, started: str, *, replaces: str = "", settled: str = "",
         by: str = "", text: str = TEXT, adw: str = "demo", died: bool = False) -> None:
    """A fixture run: state.json, request.md and, when `settled`, settlement.json. A live running run
    was launched a moment ago; a `died` one says running, but its process is gone."""
    run = layer_dir / "agents" / run_id
    run.mkdir(parents=True, exist_ok=True)
    state = {"adw_id": run_id, "adw": adw, "status": status, "source": "cli", "prompt": text,
             "started": started, "ended": "" if status in launch.OPEN else started}
    if status == "running" and not died:
        state.update(heartbeat=datetime.now(timezone.utc).isoformat(), pid=0)
    if died:
        gone = subprocess.Popen(["true"])
        gone.wait()
        state.update(status="running", ended="", host=socket.gethostname(),
                     heartbeat="2026-01-01T00:00:00+00:00", pid=gone.pid)
    if replaces:
        state["replaces"] = replaces
    (run / "state.json").write_text(json.dumps(state), encoding="utf-8")
    (run / "request.md").write_text(text + "\n", encoding="utf-8")
    if settled:
        (run / "settlement.json").write_text(json.dumps({"as": settled, "by": by, "note": "", "who": "Robin",
                                                         "at": started, "via": "dashboard"}), encoding="utf-8")


class Spawn:
    def __init__(self):
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append(list(argv))
        return type("Proc", (), {"pid": 1, "wait": lambda self: 0})()


def _start(layer_dir: Path, key: str, spawn: Spawn, text: str = TEXT, target=None, **kw) -> dict:
    target = target or launch.Target("workflow", "demo")
    return launch.start(ir.load(layer_dir), target, text, request_key=key, spawn=spawn, **kw)


def _ledger(layer_dir: Path) -> dict:
    return json.loads((layer_dir / "agents" / "starts.json").read_text(encoding="utf-8"))["starts"]


@pytest.mark.parametrize("status", ["running", "waiting", "handed-over"])
def test_fresh_start_is_refused_when_the_request_has_an_open_run(make_layer, status):
    layer_dir = _layer(make_layer)
    _run(layer_dir, B, status, "2026-11-01T10:00:00+00:00")
    spawn = Spawn()
    result = _start(layer_dir, "key-0001-abcdef", spawn)
    assert result["status"] == "duplicate", result
    assert B in result["message"] and status in result["message"] and result["previous"] == B
    assert launch.EXIT["duplicate"] == 3 and spawn.calls == []
    assert sorted(p.name for p in (layer_dir / "agents").iterdir() if p.is_dir()) == [B]


def test_fresh_start_is_refused_after_a_landed_run_and_again_starts_it(make_layer):
    layer_dir = _layer(make_layer)
    _run(layer_dir, A, "handed-over", "2026-11-01T10:00:00+00:00", settled="landed", by="abc1234")
    spawn = Spawn()
    refused = _start(layer_dir, "key-0001-abcdef", spawn)
    assert refused["status"] == "duplicate" and A in refused["message"]
    assert "handed-over" in refused["message"] and "settled landed" in refused["message"] and spawn.calls == []
    started = _start(layer_dir, "key-0002-abcdef", spawn, again=True, via="al run")
    assert started["status"] == "started" and len(spawn.calls) == 1
    entry = _ledger(layer_dir)["key-0002-abcdef"]
    assert entry["run_id"] == started["run_id"] and entry["again"] is True
    assert entry["by"] == "cli" and entry["via"] == "al run"


def test_fresh_start_of_a_failed_request_points_at_starting_the_newest_again(make_layer):
    layer_dir = _layer(make_layer)
    _run(layer_dir, A, "failed", "2026-11-01T10:00:00+00:00")
    _run(layer_dir, C, "failed", "2026-11-01T11:00:00+00:00", replaces=A)
    spawn = Spawn()
    refused = _start(layer_dir, "key-0001-abcdef", spawn)
    assert refused["status"] == "duplicate" and f"start run {C} again" in refused["message"]
    assert refused["newest"] == C and spawn.calls == []


def test_start_again_must_target_the_newest_attempt(make_layer):
    layer_dir = _layer(make_layer)
    _run(layer_dir, A, "failed", "2026-11-01T10:00:00+00:00", settled="superseded", by=C)
    _run(layer_dir, C, "failed", "2026-11-01T11:00:00+00:00", replaces=A)
    _run(layer_dir, D, "failed", "2026-11-01T12:00:00+00:00", replaces=C)
    spawn = Spawn()
    for old in (A, C):   # as auto-assign passes it
        refused = _start(layer_dir, f"assign-{old}-1", spawn, replaces=old, confirm_duplicate=True)
        assert refused["status"] == "duplicate" and D in refused["message"], refused
        assert f"run {old} is not the newest attempt" in refused["message"] and refused["newest"] == D
    assert spawn.calls == []
    started = _start(layer_dir, f"assign-{D}-1", spawn, replaces=D, confirm_duplicate=True)
    assert started["status"] == "started" and len(spawn.calls) == 1


def test_start_again_is_refused_while_another_attempt_is_open(make_layer):
    layer_dir = _layer(make_layer)
    _run(layer_dir, A, "failed", "2026-11-01T10:00:00+00:00", settled="superseded", by=B)
    _run(layer_dir, B, "running", "2026-11-01T11:00:00+00:00")   # a fresh start of the same text
    spawn = Spawn()
    refused = _start(layer_dir, f"assign-{A}-1", spawn, replaces=A, confirm_duplicate=True)
    assert refused["status"] == "duplicate" and B in refused["message"] and "running" in refused["message"]
    assert spawn.calls == []


def test_a_died_newest_attempt_is_started_again(make_layer):
    layer_dir = _layer(make_layer)
    _run(layer_dir, A, "running", "2026-11-01T10:00:00+00:00", died=True)
    spawn = Spawn()
    result = _start(layer_dir, "key-died-0001", spawn, replaces=A, confirm_duplicate=True)
    assert result["status"] == "started", result
    assert len(spawn.calls) == 1
    entry = _ledger(layer_dir)["key-died-0001"]
    assert entry["run_id"] == result["run_id"] and "again" not in entry


def test_a_died_other_attempt_points_at_starting_it_again(make_layer):
    layer_dir = _layer(make_layer)
    _run(layer_dir, A, "running", "2026-11-01T10:00:00+00:00", died=True)
    spawn = Spawn()
    result = _start(layer_dir, "key-died-0002", spawn)
    assert result["status"] == "duplicate" and result["newest"] == A, result
    assert "died" in result["message"] and "again" in result["message"]
    assert "open" not in result["message"] and spawn.calls == []


def test_another_target_or_prompt_is_not_a_duplicate(make_layer):
    layer_dir = _layer(make_layer)
    _run(layer_dir, A, "running", "2026-11-01T10:00:00+00:00")
    spawn = Spawn()
    command = _start(layer_dir, "key-0001-abcdef", spawn, target=launch.Target("command", "plan"))
    assert command["status"] == "started", command
    other = _start(layer_dir, "key-0002-abcdef", spawn, text="tidy the changelog")
    assert other["status"] == "started", other
    assert len(spawn.calls) == 2


def test_start_records_carry_by_who_and_via(make_layer):
    layer_dir = _layer(make_layer)
    spawn = Spawn()
    first = _start(layer_dir, "key-0001-abcdef", spawn, text="sort the notes", by="dashboard", via="start")
    second = _start(layer_dir, "key-0002-abcdef", spawn, text="sort the shelf", by="assign", who="decider",
                    via="assign give --by decider")
    assert first["status"] == second["status"] == "started"
    starts = _ledger(layer_dir)
    assert {k: starts["key-0001-abcdef"][k] for k in ("by", "who", "via")} == {"by": "dashboard", "who": "",
                                                                               "via": "start"}
    assert {k: starts["key-0002-abcdef"][k] for k in ("by", "who", "via")} == {
        "by": "assign", "who": "decider", "via": "assign give --by decider"}
    assert "again" not in starts["key-0001-abcdef"]
    robot = _start(layer_dir, "key-0003-abcdef", spawn, text="sort the lamps", by="robot")
    assert robot["status"] == "invalid" and "by" in robot["error"] and len(spawn.calls) == 2
