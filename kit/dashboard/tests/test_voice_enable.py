"""The dashboard's Enable voice, without HTTP: what voice_enable_view offers for a layer without (voice …)
(direct: the workspace action `voice`; promotion: a run of the layer's shipping workflow) and why it is
unavailable. Every name here is invented (tests/voice_enable_fixtures.py)."""
from __future__ import annotations

from typing import Any

import pytest

import dashboard as d
import voice_enable_fixtures as vef


@pytest.fixture()
def site(tmp_path, monkeypatch) -> dict[str, Any]:
    for name in ("AL_APP_ROOT", "AL_VOICE_TOKEN", "AL_DASHBOARD_TOKEN", "FAKE_AL_FAIL"):
        monkeypatch.delenv(name, raising=False)
    return vef.build(tmp_path / "site")


def test_view_of_a_layer_without_voice(site):
    model = vef.model_for(site)
    status = d.voice_status(model.layers["parcel-desk"], model)
    view = status["enable"]
    assert status["declared"] is False
    assert view["available"] is True and view["why"] == "" and view["mode"] == "direct"
    assert view["command"] == "al voice parcel-desk enable" and view["repo"] == "parcel-desk"
    assert d.voice_status(model.layers["charts"], model)["enable"] is None
    assert d.voice_enable_view(model, model.layers["charts"]) is None


def test_view_says_why_it_is_unavailable(site):
    cases = {"the dashboard was started with --read-only": vef.model_for(site, read_only=True),
             "actions are off (--no-actions)": vef.model_for(site, no_actions=True),
             "needs the al tool; looked for: /nowhere/al": vef.model_for(site, al=None, al_looked=["/nowhere/al"])}
    no_ws = d.Model([site["parcel-desk"]], [], al=site["al"], voice_dir=site["tmp"] / "voice2")
    no_ws.discover()
    cases["the dashboard scans no workspace (start it with --workspace)"] = no_ws
    for why, model in cases.items():
        view = d.voice_enable_view(model, model.layers["parcel-desk"])
        assert view["available"] is False, why
        assert view["why"] == f"{why}; or run `al voice parcel-desk enable`", view["why"]


def test_promoted_layer_is_delivered_by_a_run(site):
    model = vef.model_for(site)
    layer = model.layers["tide-table"]
    assert d.promoted_stage(layer.ir) == {"stage": "main", "from": "integration", "branch": "main"}
    view = d.voice_enable_view(model, layer)
    assert view["mode"] == "promotion" and view["available"] is True
    assert view["workflow"] == "ship-it"
    assert "with the next promotion" in view["notice"] and "integration → main" in view["notice"]
    stopped = vef.model_for(site, no_start=True)
    blocked = d.voice_enable_view(stopped, stopped.layers["tide-table"])
    assert blocked["available"] is False and blocked["why"].startswith("the dashboard was started with --no-start")
