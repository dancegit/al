"""The stand-in holds: while it is paused nothing it does starts (`give --by decider`, assign.after_run,
integrate.after_run), and a run a person stopped stays with a person (assign.plan for the stand-in,
standin.not_eligible), while a person can still resume it. Mock agent, real git, temporary repositories."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from adw_modules import assign, decide, integrate, ir, runner, standin, state as state_module
from assign_fixtures import RUN, assign_main, died_run, login_run, record, rejected_run
from integrate_fixtures import conflict_layer, events_of, handed_over_run, integration_runs, move_main


@pytest.fixture(autouse=True)
def _no_environment_mode(monkeypatch):
    monkeypatch.delenv("AL_DECIDER", raising=False)


@pytest.fixture
def spawned(monkeypatch):
    found: list[list[str]] = []
    monkeypatch.setattr(assign, "_spawn", lambda argv, **kw: found.append(argv))
    return found


def _run_flag(layer: Path, run: str) -> None:
    """Drop the run's `decider` (the fixtures start their runs with `--decider off`, which outranks the setting)."""
    path = layer / "agents" / run / "state.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    state.pop("decider", None)
    path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


def _person_stop(layer: Path, run: str) -> None:
    """What the runner writes after launch.stop or the dashboard's Stop: the failed step's detail."""
    path = layer / "agents" / run / "state.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    step = next(step for step in reversed(state["steps"]) if step["status"] == "failed")
    step["detail"] = f"{step['name']}: stopped by a person"
    path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


def _refusal(out: str) -> dict:
    return json.loads(out.strip().splitlines()[0])


def _attempt_events(layer: Path, run: str) -> list[dict]:
    path = layer / "agents" / run / "events.jsonl"
    return [event for event in events_of(layer, run) if event["type"] == "assign.attempt"] if path.is_file() else []


def test_paused_stand_in_gives_nothing(make_layer, app_repo, spawned):
    layer, run = login_run(make_layer, app_repo)
    _run_flag(layer, run)
    decide.write_setting(layer, mode="auto", paused=True)
    code, out = assign_main(layer, "give", run, "--by", "decider", "--detach", "--json")
    assert code == 3, out
    refusal = _refusal(out)
    assert refusal["reason"] == "needs-a-person" and "the stand-in is paused" in refusal["error"]
    assert spawned == [] and not (layer / "agents" / run / "assign.json").exists()
    assert _attempt_events(layer, run) == []
    decide.write_setting(layer, paused=False)
    code, out = assign_main(layer, "give", run, "--by", "decider", "--detach", "--json")
    assert code == 0, out
    result = json.loads(out.strip().splitlines()[-1])
    assert (result["status"], result["kind"]) == ("started", "resume")
    assert len(spawned) == 1
    [attempt] = record(layer)["attempts"]
    assert attempt["by"] == "decider"


def test_person_stop_stays_with_a_person(make_layer, app_repo, spawned):
    layer, run = login_run(make_layer, app_repo)
    _run_flag(layer, run)
    _person_stop(layer, run)
    decide.write_setting(layer, mode="auto")
    found = assign.plan(ir.load(layer), run, by="decider")
    assert found["kind"] == "person"
    assert found["summary"] == "stopped by a person: it stays with a person"
    assert found["blocked"] == "needs-a-person"
    code, out = assign_main(layer, "give", run, "--by", "decider", "--detach", "--json")
    assert code == 3, out
    assert _refusal(out)["reason"] == "needs-a-person"
    assert spawned == [] and not (layer / "agents" / run / "assign.json").exists()
    assert _attempt_events(layer, run) == []
    assert assign.plan(ir.load(layer), run)["kind"] == "resume"       # a person's plan is unchanged
    code, out = assign_main(layer, "give", run, "--by", "cli", "--detach", "--json")
    assert code == 0, out
    result = json.loads(out.strip().splitlines()[-1])
    assert (result["status"], result["kind"]) == ("started", "resume")
    assert len(spawned) == 1


def test_died_run_is_still_resumed_by_the_stand_in(make_layer, app_repo, spawned):
    layer, run = died_run(make_layer, app_repo)
    _run_flag(layer, run)
    decide.write_setting(layer, mode="auto")
    code, out = assign_main(layer, "give", run, "--by", "decider", "--detach", "--json")
    assert code == 0, out
    result = json.loads(out.strip().splitlines()[-1])
    assert (result["status"], result["kind"]) == ("started", "resume")
    assert len(spawned) == 1


def test_after_run_gives_nothing_while_paused(make_layer, app_repo, capsys):
    layer, run = rejected_run(make_layer, app_repo, settings={"decider": True})
    _run_flag(layer, run)
    decide.write_setting(layer, mode="auto", paused=True)
    found: list[list[str]] = []
    assign.after_run(ir.load(layer), state_module.load(layer, run), SimpleNamespace(decider=None),
                     spawn=lambda argv, **kw: found.append(argv))
    assert found == [] and integration_runs(layer) == []
    assert not (layer / "agents" / run / "assign.json").exists()
    assert "the stand-in is paused" in capsys.readouterr().out


def test_integrate_after_run_waits_while_paused(make_layer, app_repo, capsys):
    layer = conflict_layer(make_layer, app_repo, settings={"decider": True})
    handed_over_run(layer, app_repo, RUN)
    move_main(app_repo)
    decide.write_setting(layer, mode="auto", paused=True)
    found: list[list[str]] = []
    integrate.after_run(ir.load(layer), state_module.load(layer, RUN), SimpleNamespace(decider=None),
                        spawn=lambda argv, **popen: found.append(argv) or SimpleNamespace(pid=0))
    assert found == [] and integration_runs(layer) == []
    assert "the stand-in is paused" in capsys.readouterr().out


def test_model_stand_in_leaves_a_person_stop(make_layer, app_repo):
    layer, run = login_run(make_layer, app_repo)

    def why() -> str:
        loaded, state = ir.load(layer), state_module.load(layer, run)
        return standin.not_eligible(loaded, state, standin._adw_of(loaded, state), {"run": run})

    assert why() == ""
    _person_stop(layer, run)
    assert why() == "a person stopped the run: it stays with a person"


def test_person_stop_words_match_the_runner():
    assert assign.PERSON_STOP == runner.STOPPED
