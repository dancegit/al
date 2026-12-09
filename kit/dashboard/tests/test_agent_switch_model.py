"""The layer's agent switch on the dashboard's model: the Models view names the agent CLI of the
layer's claude-code agents (agents/settings/agent.json) and, when it is grok, the grok model of each
tier; a step's agent line tells a step the switch sent to grok from one that reached grok by the
usage-limit fallback (which keeps its own note)."""
from __future__ import annotations

import json
from pathlib import Path

import dashboard as d
import fixtures
from fixtures import rec, state, write
from test_fallback_model import GROK_NOTE, _build_detail, _run
from test_model_settings import _with_tiers

CHOSEN_RID = "c0ffee01"


def _layer(fx: dict[str, Path]) -> d.Layer:
    model = d.Model([_with_tiers(fx)], [])
    model.discover()
    return next(iter(model.layers.values()))


def _tier(view: dict, name: str) -> dict:
    return next(t for t in view["tiers"] if t["tier"] == name)


def _chosen_run(layer: Path, rid: str = CHOSEN_RID) -> None:
    run = layer / "agents" / rid
    records, t = fixtures.plan_records(30000)
    build = rec("build", "run", "passed", t, t + 30, "built")
    build.update(agent="grok", agent_kind="grok", model="grok-4.7", agent_from="local setting")
    records.append(build)
    write(run / "state.json", json.dumps(state(rid, "zte", "Chosen agent", "passed", 30000, t + 30, records)), t + 30)
    write(run / "run.log", f"[adw {rid}] zte start: class=bug dry_run=False\n", t + 30)


def test_models_view_default_agent_is_claude_code(fx) -> None:
    view = _layer(fx).models_view(False)
    assert view["agent"] == "claude-code" and view["agent_source"] == "default"
    assert view["agents"] == ["claude-code", "grok", "pi"]
    assert not any("grok" in t for t in view["tiers"])


def test_models_view_shows_grok_and_its_tier_models(fx) -> None:
    layer = _layer(fx)
    before = layer.models_view(False)
    d.write_agent(fx["layer"], "grok")
    view = layer.models_view(False)
    assert view["agent"] == "grok" and view["agent_source"] == "local setting"
    assert _tier(view, "base")["grok"] == d.GROK_TIERS["base"]
    assert _tier(view, "heavy")["grok"] == d.GROK_TIERS["heavy"]
    assert _tier(view, "fast")["grok"] == d.GROK_TIERS["heavy"]
    for name in ("base", "heavy", "fast"):
        assert {k: _tier(view, name)[k] for k in ("model", "source")} == {
            k: _tier(before, name)[k] for k in ("model", "source")}
    d.write_settings(fx["layer"], {"heavy": "grok-4.6"})
    view = layer.models_view(False)
    assert _tier(view, "heavy")["grok"] == "grok-4.6"
    assert (_tier(view, "heavy")["model"], _tier(view, "heavy")["source"]) == ("grok-4.6", "local setting")
    (fx["layer"] / d.AGENT_FILE).write_text("{broken")
    broken = layer.models_view(False)
    assert broken["agent"] == "claude-code" and "agents/settings/agent.json" in broken["error"]


def test_a_chosen_grok_step_has_an_agent_view_and_no_fallback(fx) -> None:
    _chosen_run(fx["layer"])
    build = _build_detail(fx["layer"], CHOSEN_RID)
    assert build["agent"] == {"id": "grok", "kind": "grok", "model": "grok-4.7", "from": "local setting",
                              "chosen": True,
                              "text": "agent grok (grok), model grok-4.7; the layer's chosen agent (local setting)"}
    assert build["fallback"] is None


def test_a_fallback_step_keeps_its_note_and_is_not_chosen(fx) -> None:
    _run(fx["layer"], GROK_NOTE)
    build = _build_detail(fx["layer"])
    assert build["fallback"]["text"] == "ran on fallback model grok (opus usage limit)"
    assert build["agent"]["chosen"] is False and build["agent"]["id"] == "grok"
    assert build["agent"]["text"] == "agent grok, model grok-test-heavy"
    assert d.agent_view({"name": "build", "kind": "run", "status": "passed"}) is None
