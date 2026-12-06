"""A run that made no commits of its own past its start base is never proposed or written as landed:
settle_evidence offers abandoned or superseded with NO_COMMITS_WHY, write_settlement and POST
/api/settle refuse landed (unless a person's allow_no_commits, which the record keeps), while runs
whose own commits were merged or squash-merged stay landed as before. The scenario is
settle_fixtures with add_no_commit_runs (an invented orchard with real git history)."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

import dashboard as d
import settle_fixtures as sf
from conftest import start_server, stop_server
from test_start import post


@pytest.fixture(scope="module")
def scenario_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("settle-no-commits") / "s"
    sf.add_no_commit_runs(sf.build_scenario(root))
    return root


@pytest.fixture()
def scenario(tmp_path: Path, scenario_root: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    monkeypatch.delenv("AL_APP_ROOT", raising=False)
    root = tmp_path / "s"
    shutil.copytree(scenario_root, root, symlinks=True)
    return {"root": root, "repo": root / "orchard", "layer": root / "orchard.al"}


def evidence(layer: Path, run_id: str) -> dict:
    model = d.Model([layer], [])
    model.discover()
    model.tick()
    found = model.layers["orchard"]
    return d.settle_evidence(found, model._layer_summaries(found), model.landing, run_id, "landed")


def settle(layer: Path, run_id: str, as_: str, **extra) -> dict:
    repo = layer.parent / "orchard"
    return d.write_settlement(layer, run_id, as_=as_, who="Ada", via="cli", status="failed", repo=repo, **extra)


def settlement_on_disk(layer: Path, run_id: str) -> bool:
    return (layer / "agents" / run_id / d.SETTLEMENT_FILE).exists()


@pytest.mark.parametrize("run_id", sf.NO_COMMITS)
def test_zero_commit_run_evidence_offers_abandoned_or_superseded(scenario, run_id):
    found = evidence(scenario["layer"], run_id)
    assert found["found"] is False and found["no_commits"] is True
    assert found["offer"] == ["abandoned", "superseded"] and found["as"] == "abandoned"
    assert found["why"] == d.NO_COMMITS_WHY == "this run made no commits; settle it as abandoned or superseded?"
    assert found["evidence"][0] == d.NO_COMMITS_WHY


def test_zero_commit_run_landed_is_refused(scenario):
    layer = scenario["layer"]
    for run_id in sf.NO_COMMITS:
        with pytest.raises(d.SettleError) as refused:
            settle(layer, run_id, "landed")
        assert refused.value.kind == "no-commits" and str(refused.value) == d.NO_COMMITS_WHY
        assert not settlement_on_disk(layer, run_id)


def test_zero_commit_override_is_recorded(scenario):
    layer, run_id = scenario["layer"], sf.NO_COMMITS_REFLOG
    record = settle(layer, run_id, "landed", allow_no_commits=True)
    on_disk = json.loads((layer / "agents" / run_id / d.SETTLEMENT_FILE).read_text())
    assert on_disk == record
    assert record["as"] == "landed" and record["no_commits"] is True and record["override"] == "landed with no commits"
    read = d.read_settlement(layer, run_id)
    assert read["no_commits"] is True and read["override"] == "landed with no commits"


def test_zero_commit_abandoned_record_notes_no_commits(scenario):
    layer, run_id = scenario["layer"], sf.NO_COMMITS_RECORDED
    record = settle(layer, run_id, "abandoned", note="nothing was built")
    assert record["as"] == "abandoned" and record["no_commits"] is True and "override" not in record
    assert d.read_settlement(layer, run_id)["no_commits"] is True


@pytest.mark.parametrize("recorded", [False, True], ids=["reflog-base", "recorded-base"])
def test_own_commits_merged_is_landed_ancestor_as_today(scenario, recorded):
    layer, repo = scenario["layer"], scenario["repo"]
    run_id = sf.MERGED[1] if recorded else sf.MERGED[0]
    if recorded:   # the base the run started from: the commit its branch was created from
        base = sf.Git(repo)("rev-parse", f"al/{run_id}~1")
        path = layer / "agents" / run_id / "state.json"
        state = json.loads(path.read_text())
        path.write_text(json.dumps({**state, "start_base": base}, indent=2, sort_keys=True) + "\n")
    found = evidence(layer, run_id)
    assert found["found"] is True and found["as"] == "landed" and found["how"] == "ancestor"
    assert "no_commits" not in found
    record = settle(layer, run_id, "landed")
    assert record["as"] == "landed" and "no_commits" not in record and "override" not in record


def test_own_commits_squashed_same_tree_is_landed_as_today(scenario):
    layer, run_id = scenario["layer"], sf.SQUASHED[0]
    found = evidence(layer, run_id)
    assert found["found"] is True and found["as"] == "landed" and found["how"] == "patch-id"
    record = settle(layer, run_id, "landed")
    assert record["as"] == "landed" and "no_commits" not in record


def test_unknown_start_base_keeps_todays_behaviour(scenario):
    layer, run_id = scenario["layer"], sf.FAILED[0]   # its branch al/d0000001 does not exist
    assert d.own_commits(scenario["repo"], f"al/{run_id}", "", "") is None
    assert "no_commits" not in evidence(layer, run_id)
    record = settle(layer, run_id, "landed")
    assert record["as"] == "landed" and "no_commits" not in record


def test_own_commits_counts(scenario):
    repo, base = scenario["repo"], sf.Git(scenario["repo"])("rev-parse", "main~2")
    assert d.own_commits(repo, f"al/{sf.NO_COMMITS_RECORDED}", "", base) == 0
    assert d.own_commits(repo, f"al/{sf.NO_COMMITS_RECORDED}", "", "") is None   # update-ref: no creation point
    assert d.own_commits(repo, f"al/{sf.NO_COMMITS_REFLOG}", "", "") == 0
    assert d.own_commits(repo, f"al/{sf.NO_COMMITS_BASE_MERGE}", "", base) == 0
    assert d.own_commits(repo, f"al/{sf.MERGED[0]}", "", "") == 1
    assert d.own_commits(None, f"al/{sf.MERGED[0]}", "", "") is None


def test_http_settle_landed_without_commits_is_409(scenario):
    layer, run_id = scenario["layer"], sf.NO_COMMITS_REFLOG
    running = start_server(["--layer", str(layer)])
    try:
        found = running.json(f"/api/settle/evidence?layer=orchard&run={run_id}&kind=landed")
        assert found["no_commits"] is True and found["why"] == d.NO_COMMITS_WHY
        body = {"layer": "orchard", "run": run_id, "as": "landed", "who": "Ada"}
        status, data = post(running, body, "/api/settle")
        assert status == 409 and data["error"] == d.NO_COMMITS_WHY
        assert not settlement_on_disk(layer, run_id)
        status, data = post(running, {**body, "allow_no_commits": True}, "/api/settle")
        assert status == 200, data
        assert data["record"]["no_commits"] is True and data["record"]["override"] == "landed with no commits"
    finally:
        stop_server(running)
