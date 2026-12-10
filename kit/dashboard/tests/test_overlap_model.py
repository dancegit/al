"""A run waiting for another run that changes the same area (overlap_fixtures.py): the summary's
`queued` (pool `overlap`) and `overlap` say which run and why, over the model and over HTTP; the runs
that hold an area are not queued; an overlap wait is never counted as a wait for a slot."""
from __future__ import annotations

from pathlib import Path

import pytest

import dashboard
import overlap_fixtures
from conftest import start_server, stop_server
from overlap_fixtures import WAIT_TEXT


@pytest.fixture()
def o(tmp_path: Path) -> dict:
    return overlap_fixtures.build(tmp_path)


def model_for(layer: Path) -> dashboard.Model:
    model = dashboard.Model([layer], [])
    model.discover()
    model.tick()
    return model


def test_a_waiting_run_says_which_run_and_why(o):
    data = model_for(o["layer"]).run_detail("tide-shop", "2b3c4d5e")
    summary = data["summary"]
    queued = summary["queued"]
    assert queued["text"] == WAIT_TEXT
    assert (queued["pool"], queued["step"]) == ("overlap", "overlap")
    assert queued["since"] == pytest.approx(o["now"] - 360, abs=0.01)
    assert summary["current"]["action"] == WAIT_TEXT
    assert data["steps_detail"]["overlap"]["queued"]["text"] == WAIT_TEXT
    assert summary["overlap"]["waiting"]["for"] == "1a2b3c4d"
    assert summary["overlap"]["waiting"]["reason"] == "same area: storefront"
    assert summary["waiting"] == ""


def test_a_run_that_holds_the_area_is_not_queued(o):
    model = model_for(o["layer"])
    first = model.run_detail("tide-shop", "1a2b3c4d")["summary"]
    assert first["queued"] is None
    assert first["overlap"]["areas"] == ["storefront"] and first["overlap"]["hot"] == ["shop/static/app.js"]
    assert first["overlap"]["claimed"] == pytest.approx(o["now"] - 900, abs=0.01)
    assert first["overlap"]["waiting"] is None
    third = model.run_detail("tide-shop", "3c4d5e6f")["summary"]
    assert third["queued"] is None and third["overlap"]["areas"] == ["billing"] and third["overlap"]["claimed"]


def test_the_api_carries_the_wait(o):
    running = start_server(["--layer", str(o["layer"])])
    try:
        detail = running.json("/api/run?layer=tide-shop&run=2b3c4d5e")
        assert detail["summary"]["queued"]["text"] == WAIT_TEXT
        assert detail["summary"]["overlap"]["waiting"]["reason"] == "same area: storefront"
        row = next(r for r in running.json("/api/snapshot")["runs"] if r["id"] == "2b3c4d5e")
        assert row["queued"]["text"] == WAIT_TEXT
        assert row["overlap"]["waiting"]["reason"] == "same area: storefront"
    finally:
        stop_server(running)


def test_an_overlap_wait_is_not_counted_as_a_slot_wait(o):
    model = model_for(o["layer"])
    assert model.slots["tide-shop"]["waiting"] == []
    runs = [s for s in model.summaries.values() if s["layer"] == "tide-shop"]
    inferred = dashboard.layer_slots(dashboard.load_layer(o["layer"].resolve(), set()), runs, None, in_container=True)
    assert inferred["waiting"] == []
    assert sorted(h["run"] for h in inferred["pools"]["runs"]["holders"]) == ["1a2b3c4d", "3c4d5e6f"]
