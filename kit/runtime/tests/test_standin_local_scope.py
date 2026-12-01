"""The stand-in's local scope and limits (agents/settings/decider.json, what the dashboard's Stand-in
panel writes): the local `may` is the list of kinds it takes alone on this machine, also a kind
beyond the layer's #:may, never a #:never kind; the local `per_run` and `per_hour` take the place
of #:max-actions-per-run and #:max-per-hour. The loop (standin.consider), decide.eligible and the
registry all read them. Git is real, the agent is the mock, nothing is spawned."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_decide import ADW, ADW_ID, PROMPT, _layer  # noqa: E402
from test_standin import (declared, decider, item_for, no_settings_of_the_person, run, set_ir, spawned,  # noqa: E402,F401
                          start_in_process, stopped_run)

from adw_modules import decide, ir, registry, standin, state as state_module  # noqa: E402
from adw_modules.errors import LayerError  # noqa: E402
from adw_modules.state import ADWState  # noqa: E402

SETTING = decide.SETTINGS_FILE


def again(layer_dir: Path) -> None:
    """Forget that the stand-in looked at this stop, so the next proposal is judged afresh."""
    for path in (layer_dir / "agents" / "stand-in" / "log.jsonl", layer_dir / "agents" / ADW_ID / "decisions.jsonl",
                 layer_dir / "agents" / ADW_ID / decide.CLAIM_FILE):
        path.unlink(missing_ok=True)


def test_local_per_run_one_acts_once_then_refuses_on_that_run(make_layer, tmp_path, monkeypatch):
    layer_dir = stopped_run(make_layer, tmp_path, stand_in=declared("auto", may=["restart"], maxActionsPerRun=2))
    decide.write_setting(layer_dir, per_run=1)
    scope = standin.scope(ir.load(layer_dir))
    assert (scope["per_run"], scope["per_run_source"]) == (1, "local setting")
    assert scope["declared_limits"] == {"per_run": 2, "per_hour": 12}
    assert (scope["per_hour"], scope["per_hour_source"]) == (12, "layer")
    decider(layer_dir, "restart")
    started = start_in_process(monkeypatch)                    # `ready` never appears: the restart stops again
    result = standin.consider(ir.load(layer_dir), item_for())
    assert result["status"] == "acted", result
    current = started[-1][started[-1].index("--adw-id") + 1]
    result = standin.consider(ir.load(layer_dir), item_for(current))
    assert result["status"] == "escalated"
    assert result["entry"]["reason"] == "the stand-in acted 1 times on this run (limit 1)"
    assert len(started) == 1
    # the declaration applies again once the local limit is dropped
    decide.write_setting(layer_dir, per_run=None)
    scope = standin.scope(ir.load(layer_dir))
    assert (scope["per_run"], scope["per_run_source"]) == (2, "layer") and not (layer_dir / SETTING).exists()


def test_local_per_hour_is_honoured(make_layer, tmp_path, spawned):
    layer_dir = stopped_run(make_layer, tmp_path, stand_in=declared("auto", may=["settle"], maxPerHour=12))
    os.environ["AL_DECIDER"] = "off"
    try:
        assert run(layer_dir, adw_id="dec1de02") == 1
    finally:
        del os.environ["AL_DECIDER"]
    decide.write_setting(layer_dir, per_hour=1)
    decider(layer_dir, "settle")
    layer = ir.load(layer_dir)
    scope = standin.scope(layer)
    assert (scope["per_hour"], scope["per_hour_source"], scope["per_run_source"]) == (1, "local setting", "layer")
    assert standin.consider(layer, item_for())["status"] == "acted"
    result = standin.consider(layer, item_for("dec1de02"))
    assert (result["status"], result["entry"]["reason"]) == ("escalated", "the stand-in acted 1 times this hour (limit 1)")
    assert not (layer_dir / "agents" / "dec1de02" / "settlement.json").exists()


def test_a_locally_allowed_kind_is_taken_and_a_not_allowed_kind_is_proposed(make_layer, tmp_path, spawned):
    layer_dir = stopped_run(make_layer, tmp_path, stand_in=declared("auto", may=["resume"]))
    decider(layer_dir, "restart")
    # not in the local list: proposed only
    decide.write_setting(layer_dir, may=["resume"])
    result = standin.consider(ir.load(layer_dir), item_for())
    assert (result["status"], result["action"]) == ("suggested", "restart") and spawned == []
    # allowed on this machine, beyond the layer's #:may: taken
    again(layer_dir)
    decide.write_setting(layer_dir, may=["resume", "restart"])
    scope = standin.scope(ir.load(layer_dir))
    assert scope["may"] == ["resume", "restart"] and scope["beyond"] == ["restart"] and scope["offered"] == ["resume"]
    assert scope["may_source"] == "local setting" and "restart" not in scope["suggests"]
    result = standin.consider(ir.load(layer_dir), item_for())
    assert (result["status"], result["action"]) == ("acted", "restart"), result
    assert [kind for kind, _argv in spawned] == ["start"] and result["entry"]["auto"] is True


def test_a_never_kind_is_neither_taken_nor_proposed_whatever_the_local_file_says(make_layer, tmp_path, spawned):
    layer_dir = _layer(make_layer, tmp_path)
    set_ir(layer_dir, standIn=declared("auto", may=["resume"], never=["settle"]))
    (tmp_path / "ready").touch()
    os.environ["AL_DECIDER"] = "off"
    try:
        assert run(layer_dir) == 0                                 # a finished run: settle is its one decision
    finally:
        del os.environ["AL_DECIDER"]
    (layer_dir / SETTING).parent.mkdir(parents=True, exist_ok=True)
    (layer_dir / SETTING).write_text(json.dumps({"version": 1, "may": ["settle"]}))      # written by hand
    layer = ir.load(layer_dir)
    scope = standin.scope(layer)
    assert "settle" not in scope["may"] and "settle" not in scope["suggests"] and scope["never"] == ["settle"]
    assert scope["may"] == [] and scope["beyond"] == []
    decider(layer_dir, "settle")
    calls = len(state_module.load(layer_dir, ADW_ID).agent_calls)
    result = standin.consider(layer, item_for())
    assert (result["status"], result["entry"]["reason"]) == ("skipped", standin.NEVER_ALL), result
    assert len(state_module.load(layer_dir, ADW_ID).agent_calls) == calls and spawned == []
    assert not (layer_dir / "agents" / ADW_ID / "settlement.json").exists()
    with pytest.raises(ValueError, match="#:never"):
        standin.set_local(layer, may=["settle"])
    with pytest.raises(ValueError, match="unknown decision kind"):
        standin.set_local(layer, may=["bless"])
    assert json.loads((layer_dir / SETTING).read_text()) == {"version": 1, "may": ["settle"]}
    # a kind beyond the declaration is set without a refusal
    assert standin.set_local(layer, may=["resume", "land"])["may"] == ["resume", "land"]


def test_limits_are_bounded_persisted_and_reset(make_layer, tmp_path):
    layer_dir = _layer(make_layer, tmp_path)
    set_ir(layer_dir, standIn=declared("auto", maxActionsPerRun=4, maxPerHour=9))
    for bad in (0, 21, True, "3", 2.5, -1):
        with pytest.raises(ValueError, match="per_run must be a whole number from 1 to 20"):
            decide.write_setting(layer_dir, per_run=bad)
    for bad in (0, 1001, False, "12"):
        with pytest.raises(ValueError, match="per_hour must be a whole number from 1 to 1000"):
            decide.write_setting(layer_dir, per_hour=bad)
    assert not (layer_dir / SETTING).exists()
    decide.write_setting(layer_dir, per_run=20, per_hour=1000)
    assert json.loads((layer_dir / SETTING).read_text()) == {"version": 1, "per_run": 20, "per_hour": 1000}
    found = decide.read_setting(layer_dir)
    assert (found["mode"], found["may"], found["per_run"], found["per_hour"]) == ("", None, 20, 1000)
    layer = ir.load(layer_dir)
    assert decide.per_run(layer) == 20 and decide.declared_per_run(layer) == 4
    assert decide.mode_for(layer, None) == ("auto", "layer")      # a file with limits only sets no mode
    decide.write_setting(layer_dir, mode="suggest")               # the other keys keep the limits
    assert json.loads((layer_dir / SETTING).read_text()) == {"version": 1, "mode": "suggest", "per_run": 20, "per_hour": 1000}
    decide.write_setting(layer_dir, mode="")
    decide.write_setting(layer_dir, per_run=None)
    assert json.loads((layer_dir / SETTING).read_text()) == {"version": 1, "per_hour": 1000}
    decide.write_setting(layer_dir, per_run=None, per_hour=None)  # nothing else is set: the file goes
    assert not (layer_dir / SETTING).exists()
    assert decide.render_setting("auto") == '{\n  "mode": "auto",\n  "version": 1\n}\n'   # the file of before
    # a value out of bounds written by hand: the file is broken, the declaration's limit still answers
    (layer_dir / SETTING).write_text(json.dumps({"version": 1, "per_run": 99}))
    with pytest.raises(LayerError, match='"per_run": per_run must be a whole number from 1 to 20, got 99'):
        decide.read_setting(layer_dir)
    assert decide.per_run(layer) == 4
    view = standin.status(layer)
    assert (view["source"], view["per_run"], view["per_run_source"], view["beyond"]) == ("error", 4, "default", [])
    assert view["bounds"] == {"per_run": [1, 20], "per_hour": [1, 1000]}


def test_decide_eligible_reads_the_local_per_run(make_layer, tmp_path):
    layer_dir = _layer(make_layer, tmp_path)
    set_ir(layer_dir, standIn=declared("auto", maxActionsPerRun=2))
    layer = ir.load(layer_dir)
    state = ADWState(adw_id=ADW_ID, adw="demo", prompt=PROMPT, status="failed",
                     ship={"action": "handoff", "stopped_at": "test", "target": "agents/x/PR.md"})
    state.decision = {"rounds": 1}
    assert decide.eligible(layer, state, ADW, mode="auto") == ""
    decide.write_setting(layer_dir, per_run=1)
    assert decide.eligible(layer, state, ADW, mode="auto") == "auto rounds used up"
    decide.write_setting(layer_dir, per_run=None)
    assert decide.eligible(layer, state, ADW, mode="auto") == ""


def test_a_setting_without_a_mode_is_no_registry_problem(tmp_path):
    path = tmp_path / SETTING
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"version": 1, "per_run": 3}))
    assert registry.decider_mode(tmp_path) == ("off", "")
    path.write_text(json.dumps({"version": 1, "mode": "auto", "per_run": 3}))
    assert registry.decider_mode(tmp_path) == ("auto", "")
    path.write_text(json.dumps({"version": 1, "mode": "always"}))
    assert registry.decider_mode(tmp_path)[1] != ""               # any other value stays a problem
