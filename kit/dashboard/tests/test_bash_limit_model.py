"""The step page's Bash limit note: a step whose agent is Claude Code carries `bashLimit` on its record
(written by agents.run_prompt from bashlimit.resolve); the step detail says the maximum, the default
and where each came from. A record without it, or with a malformed one, has none."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import dashboard as d
import fixtures
from fixtures import rec, state, write

RID = "ba5411a1"
BUILTIN = {"maxMs": 2700000, "defaultMs": 600000, "maxFrom": "built-in default", "defaultFrom": "built-in default"}
TEXT = "Bash limit: max 45 min, default 10 min (built-in default)"


def _run(layer: Path, limit: dict | None, *, rid: str = RID) -> None:
    run = layer / "agents" / rid
    records, t = fixtures.plan_records(30000)
    build = rec("build", "run", "passed", t, t + 30, "built")
    if limit is not None:
        build["bashLimit"] = limit
    records.append(build)
    write(run / "state.json", json.dumps(state(rid, "zte", "Bash limit case", "passed", 30000, t + 30, records)), t + 30)
    write(run / "run.log", f"[adw {rid}] zte start: class=bug dry_run=False\n", t + 30)


def _build_detail(layer: Path, rid: str = RID) -> dict:
    model = d.Model([layer], [])
    model.discover()
    model.tick()
    return model.run_detail("demo-shop", rid)["steps_detail"]["build"]


def test_a_step_says_its_bash_limit_and_where_it_came_from(fx) -> None:
    _run(fx["layer"], BUILTIN)
    assert _build_detail(fx["layer"])["bash_limit"] == {
        "max_min": 45, "default_min": 10, "max_from": "built-in default", "default_from": "built-in default",
        "text": TEXT}


@pytest.mark.parametrize("limit, expected", [
    ({"maxMs": 5400000, "defaultMs": 900000, "maxFrom": "step", "defaultFrom": "layer"},
     {"max_min": 90, "default_min": 15, "max_from": "step", "default_from": "layer",
      "text": "Bash limit: max 90 min (step), default 15 min (layer)"}),
    ({"maxMs": 1200000, "defaultMs": None, "maxFrom": "built-in default", "defaultFrom": ""},
     {"max_min": 20, "default_min": None, "max_from": "built-in default", "default_from": "",
      "text": "Bash limit: max 20 min (built-in default); default: Claude Code's own"}),
    ({"maxMs": 5400000, "defaultMs": 90000, "maxFrom": "environment", "defaultFrom": "environment"},
     {"max_min": 90, "default_min": 1.5, "max_from": "environment", "default_from": "environment",
      "text": "Bash limit: max 90 min, default 1.5 min (environment)"}),
], ids=["step-and-layer", "no-default", "environment"])
def test_sources_that_differ_are_named_each(limit, expected) -> None:
    view = d.bash_limit_view({"name": "build", "kind": "run", "status": "passed", "bashLimit": limit})
    assert view == expected
    assert isinstance(view["max_min"], int)


def test_records_without_a_limit_have_none(fx) -> None:
    _run(fx["layer"], None)
    assert _build_detail(fx["layer"])["bash_limit"] is None
    assert d.bash_limit_view({"name": "build", "kind": "run", "status": "passed"}) is None
    for bad in ("45 min", [2700000], {"maxMs": 0}, {"maxMs": -5}, {"maxMs": True}, {"maxMs": "2700000"},
                {"maxMs": None}, {"defaultMs": 600000}, {}):
        assert d.bash_limit_view({"bashLimit": bad}) is None, bad
    # a default that is no positive number is no default
    for bad in (0, -1, True, "600000", None):
        view = d.bash_limit_view({"bashLimit": {"maxMs": 1200000, "defaultMs": bad, "maxFrom": "layer",
                                                "defaultFrom": "layer"}})
        assert view["default_min"] is None, bad
        assert view["text"] == "Bash limit: max 20 min (layer); default: Claude Code's own", bad
    # an unknown source word is shown as it is, cut to 40 characters
    word = "somewhere-" * 6
    view = d.bash_limit_view({"bashLimit": {"maxMs": 2700000, "defaultMs": 600000, "maxFrom": word,
                                            "defaultFrom": "<b>layer</b>"}})
    assert view["max_from"] == word[:40] and len(view["max_from"]) == 40
    assert view["default_from"] == "<b>layer</b>"
    assert view["text"] == f"Bash limit: max 45 min ({word[:40]}), default 10 min (<b>layer</b>)"
