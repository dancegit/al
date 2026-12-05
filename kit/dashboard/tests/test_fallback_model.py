"""The step page's fallback note: a step whose agent call ran on the fallback model after a usage
limit (`ranOnFallback` on its record, a dict for the Opus hop or the string for the Grok hop) says
so; a record without it has none."""
from __future__ import annotations

import json
from pathlib import Path

import dashboard as d
import fixtures
from fixtures import rec, state, write

RID = "fa11b0c1"
FALLBACK = {"from": "claude-fable-5-2", "to": "claude-opus-5-5", "reason": "limit:seven_day"}
GROK_NOTE = "grok (opus usage limit)"


def _run(layer: Path, fallback: dict | str | None, *, rid: str = RID) -> None:
    run = layer / "agents" / rid
    records, t = fixtures.plan_records(30000)
    build = rec("build", "run", "passed", t, t + 30, "built")
    if isinstance(fallback, str):
        build["ranOnFallback"] = GROK_NOTE
        build["agent"] = "grok"
        build["model"] = "grok-test-heavy"
    elif fallback is not None:
        build["ranOnFallback"] = fallback
        build["model"] = fallback["to"]
    records.append(build)
    write(run / "state.json", json.dumps(state(rid, "zte", "Fallback case", "passed", 30000, t + 30, records)), t + 30)
    write(run / "run.log", f"[adw {rid}] zte start: class=bug dry_run=False\n", t + 30)


def _build_detail(layer: Path, rid: str = RID) -> dict:
    model = d.Model([layer], [])
    model.discover()
    model.tick()
    return model.run_detail("demo-shop", rid)["steps_detail"]["build"]


def test_a_step_that_ran_on_the_fallback_says_so(fx) -> None:
    _run(fx["layer"], FALLBACK)
    assert _build_detail(fx["layer"])["fallback"] == {
        **FALLBACK, "text": "ran on fallback model Opus 5.5 (Fable usage limit)"}


def test_a_step_that_ran_on_grok_says_so(fx) -> None:
    _run(fx["layer"], GROK_NOTE)
    assert _build_detail(fx["layer"])["fallback"] == {
        "from": "claude-opus-5-5", "to": "grok", "reason": "limit",
        "text": "ran on fallback model grok (opus usage limit)"}


def test_records_without_fallback_have_none(fx) -> None:
    _run(fx["layer"], None)
    assert _build_detail(fx["layer"])["fallback"] is None
    assert d.fallback_view({"name": "build", "kind": "run", "status": "passed"}) is None
