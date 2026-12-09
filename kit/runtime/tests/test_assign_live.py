"""Every start that acts on a stopped run is an attempt in that run's assign.json, and a second start
is refused while one is under way: the stand-in's integrate and restart, `al assign` (assign.give) and
`al integrate` (integrate.run). On the pantry of assign_fixtures (invented names only); every process
start is stubbed and recorded."""
from __future__ import annotations

import json

import pytest

from adw_modules import assign, integrate, ir, launch, standin, state as state_module
from adw_modules.integrate import IntegrateError
from assign_fixtures import RUN, assign_main, conflict_run, record, write_attempts
from integrate_fixtures import integrate_main


@pytest.fixture()
def spawned(monkeypatch):
    """The argv of every process launch.start would start; the stand-in's checks see an untouched run."""
    calls: list[list[str]] = []
    monkeypatch.setattr(launch, "_spawn", lambda argv, **kw: calls.append(list(argv)))
    monkeypatch.setattr(standin, "touched", lambda layer, state: False)
    return calls


def _stand_in(layer, run: str, action: str) -> dict:
    return standin.apply(ir.load(layer), state_module.load(layer, run), {"action": action, "summary": "invented"},
                         "stand-in", "loop")


def _started(layer, run: str = RUN) -> str:
    [attempt] = [a for a in record(layer, run)["attempts"] if a.get("by") == "decider"]
    return attempt["run"]


def test_stand_in_integrate_is_an_attempt_and_refuses_assign(make_layer, app_repo, spawned):
    layer, run = conflict_run(make_layer, app_repo, settings={"decider": True})
    result = _stand_in(layer, run, "integrate")
    assert result["status"] == "acted", result
    new = _started(layer, run)
    [attempt] = record(layer, run)["attempts"]
    assert (attempt["by"], attempt["kind"], attempt["run"], attempt["outcome"]) == ("decider", "integrate", new, "started")
    found = assign.plan(ir.load(layer), run)
    assert found["blocked"] == "running" and new in found["blocked_why"], found["blocked_why"]
    code, out = assign_main(layer, "preview", run)
    assert f"by decider: integrate, run {new}: running" in out, out
    given = []
    with pytest.raises(assign.AssignError) as refused:
        assign.give(layer, run, by="cli", detach=True, spawn=lambda argv, **kw: given.append(argv))
    assert refused.value.reason == "running" and new in refused.value.message
    with pytest.raises(IntegrateError) as busy:
        integrate.run(layer, run, detach=True, spawn=lambda argv, **kw: given.append(argv))
    assert busy.value.reason == "already-integrating" and new in busy.value.message
    assert given == [] and len(spawned) == 1
    assert len(record(layer, run)["attempts"]) == 1


def test_assign_first_then_stand_in_does_not_start_a_second(make_layer, app_repo, spawned):
    layer, run = conflict_run(make_layer, app_repo, settings={"decider": True})
    given = []
    started = assign.give(layer, run, by="cli", detach=True, spawn=lambda argv, **kw: given.append(argv))
    new = started["run_id"]
    assert len(given) == 1 and new
    for action in ("integrate", "restart"):
        result = _stand_in(layer, run, action)
        assert result["status"] == "failed", (action, result)
        assert new in result["reason"], (action, result["reason"])
    assert spawned == []
    [attempt] = record(layer, run)["attempts"]
    assert (attempt["by"], attempt["run"]) == ("cli", new)


def test_attempt_limit_counts_every_starter(make_layer, app_repo, spawned):
    layer, run = conflict_run(make_layer, app_repo, settings={"decider": True})
    write_attempts(layer, [{"by": "dashboard", "kind": "integrate", "run": "", "outcome": "stopped"}], run)
    assert _stand_in(layer, run, "integrate")["status"] == "acted"
    new = _started(layer, run)
    path = layer / "agents" / new / "state.json"                      # the stand-in's run ended, stopped
    data = json.loads(path.read_text(encoding="utf-8"))
    data.update(status="failed", ended=state_module.now())
    path.write_text(json.dumps(data), encoding="utf-8")
    found = assign.plan(ir.load(layer), run)
    assert (found["clicks"], found["left"], found["blocked"]) == (2, 0, "limit"), found["blocked_why"]
    code, out = assign_main(layer, "preview", run)
    assert "limit:      2 of 2 used" in out, out


def test_al_integrate_records_an_attempt(make_layer, app_repo, monkeypatch):
    layer, run = conflict_run(make_layer, app_repo)
    calls: list[list[str]] = []
    monkeypatch.setattr(integrate, "_spawn", lambda argv, **kw: calls.append(list(argv)))
    monkeypatch.setitem(integrate.run.__kwdefaults__, "spawn", integrate._spawn)   # bound at definition
    code, out = integrate_main(layer, "run", run, "--detach")
    assert code == 0 and len(calls) == 1, out
    [attempt] = record(layer, run)["attempts"]
    new = calls[0][calls[0].index("--adw-id") + 1]
    assert (attempt["by"], attempt["kind"], attempt["run"], attempt["outcome"]) == ("cli", "integrate", new, "started")
    code, out = integrate_main(layer, "run", run, "--detach")
    assert code == 3 and "already-integrating" in out and new in out, out
    assert len(calls) == 1 and len(record(layer, run)["attempts"]) == 1
