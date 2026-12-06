"""Older runs of one request (the same adw and prompt_sha, launch.request_guard's rule) under Running and
Needs you name the newest one (`duplicate_of` of attention()), and a run's detail carries its start
record from agents/starts.json (who started it and how)."""
from __future__ import annotations

import json
from pathlib import Path

import dashboard as d
import fixtures

SHA, OTHER_SHA = "a" * 64, "b" * 64


def _row(run_id: str, status: str, started: float, sha: str = SHA, **extra) -> dict:
    return {"key": f"l/{run_id}", "layer": "l", "id": run_id, "status": status, "started": started,
            "ended": started + 60, "outcome": {}, "adw": "zte", "prompt_sha": sha, **extra}


def test_attention_marks_older_runs_of_the_same_request():
    ir = {"codebase": {"defaultBranch": "main"}}
    older, newer = _row("11111111", "failed", 100), _row("22222222", "failed", 200)
    other = _row("33333333", "failed", 300, sha=OTHER_SHA)
    got = d.attention([older, newer, other], {}, ir)
    assert got["l/11111111"]["bucket"] == "needs-you" and got["l/11111111"]["duplicate_of"] == "22222222"
    assert got["l/22222222"]["duplicate_of"] == "" and got["l/33333333"]["duplicate_of"] == ""
    first, second = _row("44444444", "running", 100), _row("55555555", "running", 200)
    got = d.attention([second, first], {}, ir)
    assert got["l/44444444"]["bucket"] == "running" and got["l/44444444"]["duplicate_of"] == "55555555"
    assert got["l/55555555"]["duplicate_of"] == ""
    landed = _row("66666666", "handed-over", 50, settlement={"as": "landed", "by": "abc1234"})
    got = d.attention([landed, older, newer], {}, ir)
    assert got["l/66666666"]["bucket"] not in ("running", "needs-you") and got["l/66666666"]["duplicate_of"] == ""
    assert got["l/11111111"]["duplicate_of"] == "22222222"
    lone = _row("77777777", "failed", 100, sha="")   # no request recorded: never marked
    assert d.attention([lone, _row("88888888", "failed", 200, sha="")], {}, ir)["l/77777777"]["duplicate_of"] == ""


def test_run_detail_carries_the_start_record(tmp_path: Path):
    fixtures.build(tmp_path / "fx")
    layer_dir = tmp_path / "fx" / "demo-shop.al"
    run_id = "a1000001"
    (layer_dir / "agents" / "starts.json").write_text(json.dumps({"version": 1, "starts": {
        "assign-a1000001-1": {"run_id": run_id, "target": "workflow:zte", "prompt_sha": SHA, "at": 1790000000.0,
                              "issue": None, "by": "assign", "who": "decider", "via": "assign give --by decider"}}}),
        encoding="utf-8")
    layer = d.load_layer(layer_dir, set())
    assert layer is not None
    detail = d.RunModel(layer, run_id, d.AggCache()).detail()
    assert detail["start"] == {"by": "assign", "who": "decider", "via": "assign give --by decider", "again": False,
                               "at": 1790000000.0}
    assert detail["summary"]["prompt_sha"]
    assert d.RunModel(layer, "a1000002", d.AggCache()).detail()["start"] is None
