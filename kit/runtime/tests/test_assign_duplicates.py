"""Auto-assign (`assign.py give --by decider`, the dashboard's Automatic switch) skips what the request
guard (launch.request_guard) refuses: a settled run, a run with a newer attempt, a run whose request
has another open or landed run; each with its reason. A plain failed newest attempt is still started
again, and the start record names the actor."""
from __future__ import annotations

import json
from pathlib import Path

from adw_modules import assign, decide
from assign_fixtures import PROMPT, assign_main, nothing_changed_run

NEWER, OTHER = "c0000003", "b0000002"


def _auto(layer: Path, run: str) -> None:
    """The stand-in's mode auto, and the run as one started without --decider (the fixtures pass off)."""
    decide.write_setting(layer, mode="auto")
    path = layer / "agents" / run / "state.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    state.pop("decider", None)
    path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


def _copy(layer: Path, run: str, new: str, **fields) -> None:
    """Another run of the same request: a copy of `run`'s state with `fields`, and the same request.md."""
    state = json.loads((layer / "agents" / run / "state.json").read_text(encoding="utf-8"))
    state.update(adw_id=new, pid=0, **fields)
    target = layer / "agents" / new
    target.mkdir(parents=True, exist_ok=True)
    (target / "state.json").write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    (target / "request.md").write_text(PROMPT + "\n", encoding="utf-8")


def _settle(layer: Path, run: str, as_: str, by: str = "") -> None:
    (layer / "agents" / run / "settlement.json").write_text(json.dumps(
        {"as": as_, "by": by, "note": "", "who": "Robin", "at": "2026-11-17T10:00:00Z", "via": "dashboard"}),
        encoding="utf-8")


def _runs(layer: Path) -> list[str]:
    return sorted(p.parent.name for p in (layer / "agents").glob("*/state.json"))


def _give(layer: Path, run: str, monkeypatch) -> tuple[int, str, list]:
    spawned: list = []
    monkeypatch.setattr(assign, "_spawn", lambda argv, **kw: spawned.append(argv))
    code, out = assign_main(layer, "give", run, "--by", "decider", "--detach", "--json")
    return code, out, spawned


def _refusal(out: str) -> dict:
    return json.loads(out.strip().splitlines()[0])


def _attempts(layer: Path, run: str) -> list:
    path = layer / "agents" / run / "assign.json"
    return json.loads(path.read_text(encoding="utf-8")).get("attempts", []) if path.is_file() else []


def test_auto_assign_skips_a_settled_run(make_layer, app_repo, monkeypatch):
    layer, run = nothing_changed_run(make_layer, app_repo)
    _auto(layer, run)
    _settle(layer, run, "superseded")
    before = _runs(layer)
    code, out, spawned = _give(layer, run, monkeypatch)
    assert code == 3, out
    assert _refusal(out)["reason"] == "settled"
    assert spawned == [] and _runs(layer) == before and _attempts(layer, run) == []


def test_auto_assign_skips_a_run_with_a_newer_attempt(make_layer, app_repo, monkeypatch):
    layer, run = nothing_changed_run(make_layer, app_repo)
    _auto(layer, run)
    _copy(layer, run, NEWER, replaces=run, status="failed")
    before = _runs(layer)
    code, out, spawned = _give(layer, run, monkeypatch)
    assert code == 3, out
    refusal = _refusal(out)
    assert refusal["reason"] == "duplicate" and NEWER in refusal["error"]
    assert spawned == [] and _runs(layer) == before and _attempts(layer, run) == []
    code, out = assign_main(layer, "preview", run, "--json")
    assert code == 0, out
    assert json.loads(out.strip().splitlines()[-1])["blocked"] == "duplicate"


def test_auto_assign_skips_a_run_whose_request_has_an_open_or_landed_run(make_layer, app_repo, monkeypatch):
    layer, run = nothing_changed_run(make_layer, app_repo)
    _auto(layer, run)
    _copy(layer, run, OTHER, status="running", started="2099-01-01T00:00:00+00:00", ended="")
    for case in ("running", "landed"):
        if case == "landed":
            _copy(layer, run, OTHER, status="handed-over", started="2099-01-01T00:00:00+00:00")
            _settle(layer, OTHER, "landed", "abc1234")
        before = _runs(layer)
        code, out, spawned = _give(layer, run, monkeypatch)
        assert code == 3, (case, out)
        refusal = _refusal(out)
        assert refusal["reason"] == "duplicate" and OTHER in refusal["error"], case
        assert spawned == [] and _runs(layer) == before and _attempts(layer, run) == []
        results = assign.give_all(layer, run_ids=[run], by="decider", spawn=lambda argv, **kw: spawned.append(argv))
        mine, = [r for r in results if r["run"] == run]
        assert mine["status"] == "skipped" and "duplicate:" in mine["why"], (case, mine)
        assert spawned == []


def test_auto_assign_still_starts_a_plain_failed_newest_attempt_again(make_layer, app_repo, monkeypatch):
    layer, run = nothing_changed_run(make_layer, app_repo)
    _auto(layer, run)
    code, out, spawned = _give(layer, run, monkeypatch)
    assert code == 0, out
    result = json.loads(out.strip().splitlines()[-1])
    new = result["run_id"]
    assert result["kind"] == "start-again" and new != run and len(spawned) == 1
    starts = json.loads((layer / "agents" / "starts.json").read_text(encoding="utf-8"))["starts"]
    entry, = [e for e in starts.values() if e["run_id"] == new]
    assert entry["by"] == "assign" and entry["who"] == "decider" and entry["via"].startswith("assign give")
