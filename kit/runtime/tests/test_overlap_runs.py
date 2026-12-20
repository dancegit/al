"""Full runs (runner.main, mock agent, real git) of a layer that declares areas and hot files in
templates/areas.json: a run whose plan names what another live run changes waits after planning and
builds on that run's result; runs in different areas, a --parallel run, a run let go with
`overlap.go` and runs of a layer without the file do not wait.

The first run is a subprocess whose check (test.sh) holds until the test creates the GO file; the
second runs in this process (overlap.POLL_SECONDS patched), a helper thread watching its state.json."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from adw_modules import overlap
from adw_modules.runner import main

RUNTIME = Path(__file__).resolve().parents[1]
RUN_CODE = ("import sys; sys.path.insert(0, sys.argv[1]); from pathlib import Path; "
            "from adw_modules.runner import main; sys.exit(main(sys.argv[2], Path(sys.argv[3]), sys.argv[4:]))")
FIRST, SECOND = "1a2b3c4d", "2b3c4d5e"
AREAS = {"version": 1, "serialize": True,
         "areas": {"storefront": ["shop/**"], "billing": ["billing/**"]}, "hot": ["shop/static/app.js"]}
DEADLINE = 60.0


def _git(repo: Path, *args: str, check: bool = True) -> str:
    result = subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.org", *args],
                            capture_output=True, text=True, timeout=60)
    if check:
        assert result.returncode == 0, result.stderr
    return result.stdout.strip() if check else str(result.returncode)


def _adw(name: str) -> dict:
    return {"name": name, "agent": "mock", "review": "policy", "environment": ["worktree"],
            "classes": ["chore", "bug", "feature"], "steps": [
                {"name": "plan", "kind": "run", "command": "plan"},
                {"name": "build", "kind": "run", "command": "build"},
                {"name": "test", "kind": "check", "cmd": "test", "resolve": "resolve-test", "retries": 0},
                {"name": "review", "kind": "review"}, {"name": "ship", "kind": "ship"}]}


def _script(layer: Path, adw: str, step: str, data: dict) -> None:
    path = layer / "mock" / adw / f"{step}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def _plans(layer: Path, adw: str, run_id: str, path: str) -> None:
    name = f"specs/plan-{run_id}.md"
    _script(layer, adw, "plan", {"layer_files": {name: f"# Plan\n\n- `{path}`: the change.\n"},
                                 "output": str(layer / name)})


def _setup(make_layer, app_repo, tmp_path, *, areas: dict | None = AREAS, second_path: str = "shop/static/app.js",
           second_builds: dict | None = None) -> tuple[Path, Path]:
    go = tmp_path / "GO"
    (app_repo / "shop" / "static").mkdir(parents=True)
    (app_repo / "billing").mkdir()
    (app_repo / "shop" / "static" / "app.js").write_text("// cart\n", encoding="utf-8")
    (app_repo / "billing" / "invoice.py").write_text("TOTAL = 0\n", encoding="utf-8")
    # the first run's build writes hold.txt: its check holds until the test creates GO
    (app_repo / "test.sh").write_text(f"#!/bin/sh\nif [ -f hold.txt ]; then\n  while [ ! -f {go} ]; do sleep 0.1; done\n"
                                      "fi\nexit 0\n", encoding="utf-8")
    _git(app_repo, "add", "-A")
    _git(app_repo, "commit", "-qm", "shop and billing")
    _git(app_repo, "checkout", "-q", "-b", "side")   # main stays free for the runs to merge into
    layer = make_layer({
        "agents": [{"id": "mock", "kind": "mock", "scriptDir": "mock", "status": "stable", "timeout": 30}],
        "commands": [{"name": n, "template": t, "modelSet": "base", "output": o} for n, t, o in (
            ("plan", "plan", "path"), ("build", "build", "text"), ("resolve-test", "resolve-test", "text"),
            ("review", "review", "json"))],
        "codebase": {"commands": [{"name": "test", "run": "./test.sh", "timeout": 120}]},
        "reviews": [{"id": "policy", "kind": "auto", "status": "stable", "command": "review", "reviewers": 1,
                     "maxRetries": 0, "artefacts": [], "allowedClasses": ["chore", "bug", "feature"],
                     "blockProtectedPaths": True, "maxDiffLines": 100, "requireChecks": ["test"], "ship": "merge",
                     "deployCmd": ""}],
        "environments": [{"id": "worktree", "kind": "worktree", "dir": "trees", "copyFiles": [],
                          "portBase": 27600, "portsPerRun": 0, "keep": "always", "status": "stable"}],
        "forge": {"id": "none", "kind": "none", "status": "stable", "remote": ""},
        "concurrency": {"maxRuns": 8, "maxAgents": 4, "maxChecks": 4, "waitSeconds": 60},
        "adws": [_adw("first"), _adw("second")],
    })
    if areas is not None:
        (layer / "templates").mkdir(exist_ok=True)
        (layer / "templates" / "areas.json").write_text(json.dumps(areas, indent=2) + "\n", encoding="utf-8")
    _plans(layer, "first", FIRST, "shop/static/app.js")
    _script(layer, "first", "build", {"files": {"shop/static/app.js": "// cart\nFIRST\n", "hold.txt": "hold\n"}})
    _plans(layer, "second", SECOND, second_path)
    _script(layer, "second", "build", {"files": second_builds or {"shop/static/second.js": "SECOND\n"}})
    return layer, go


def _state(layer: Path, run_id: str) -> dict:
    try:
        return json.loads((layer / "agents" / run_id / "state.json").read_text())
    except (OSError, ValueError):
        return {}


def _events(layer: Path, run_id: str) -> list[dict]:
    path = layer / "agents" / run_id / "events.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _until(what, why: str) -> None:
    deadline = time.monotonic() + DEADLINE
    while not what():
        assert time.monotonic() < deadline, f"timed out waiting for {why}"
        time.sleep(0.05)


def _step(state: dict, name: str) -> dict:
    return next((r for r in state.get("steps") or [] if r.get("name") == name), {})


def _start_first(layer: Path) -> subprocess.Popen:
    env = {k: v for k, v in os.environ.items() if k != "AL_APP_ROOT"}
    first = subprocess.Popen([sys.executable, "-c", RUN_CODE, str(RUNTIME), "first", str(layer),
                              "Make the cart in shop/static/app.js say FIRST", "--class", "feature",
                              "--adw-id", FIRST], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)

    def at_its_check() -> bool:
        state = _state(layer, FIRST)
        assert first.poll() is None, first.stdout.read() if first.stdout else ""
        return bool((state.get("overlap") or {}).get("claimed")) and _step(state, "test").get("status") == "running"

    if (layer / "templates" / "areas.json").is_file():
        _until(at_its_check, "the first run at its check")
    else:
        _until(lambda: _step(_state(layer, FIRST), "test").get("status") == "running", "the first run at its check")
    return first


def _finish_first(first: subprocess.Popen, go: Path) -> str:
    go.write_text("go\n")
    out, _ = first.communicate(timeout=240)
    assert first.returncode == 0, out
    return out


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(overlap, "POLL_SECONDS", 0.1)


def test_second_run_waits_for_the_first_then_builds_on_its_result(make_layer, app_repo, tmp_path, quick):
    layer, go = _setup(make_layer, app_repo, tmp_path,
                       second_builds={"shop/static/app.js": "// cart\nFIRST\nSECOND\n"})
    first = _start_first(layer)
    seen: dict = {}

    def watch() -> None:
        try:
            _until(lambda: (_state(layer, SECOND).get("overlap") or {}).get("waiting"), "the second run waiting")
            log_path = layer / "agents" / SECOND / "run.log"
            # overlap.wait saves state.json before events.say appends the line to run.log
            _until(lambda: log_path.exists() and f"waiting for {FIRST} (same area: storefront)" in log_path.read_text(),
                   "the waiting line in run.log")
            state = _state(layer, SECOND)
            seen.update(waiting=state["overlap"]["waiting"], overlap_step=_step(state, "overlap").get("status"),
                        build=_step(state, "build").get("attempts", 0),
                        first_status=_state(layer, FIRST).get("status"), first_alive=first.poll() is None,
                        log=log_path.read_text())
        finally:
            go.write_text("go\n")

    helper = threading.Thread(target=watch, daemon=True)
    helper.start()
    assert main("second", layer, ["Make the cart in shop/static/app.js say SECOND", "--class", "feature",
                                  "--adw-id", SECOND]) == 0
    helper.join(timeout=10)
    _finish_first(first, go)
    assert seen["waiting"]["for"] == FIRST and seen["waiting"]["reason"] == "same area: storefront"
    assert seen["overlap_step"] == "running" and seen["build"] == 0
    assert seen["first_status"] == "running" and seen["first_alive"]
    assert f"waiting for {FIRST} (same area: storefront)" in seen["log"]
    one, two = _state(layer, FIRST), _state(layer, SECOND)
    assert one["status"] == "passed" and two["status"] == "passed"
    refresh = two["overlap"]["refresh"]
    assert refresh["merged"] is True and refresh["behind"] >= 1
    assert _git(app_repo, "merge-base", "--is-ancestor", one["ship"]["commit"], refresh["head"], check=False) == "0"
    assert _git(app_repo, "merge-base", "--is-ancestor", refresh["head"], two["ship"]["commit"], check=False) == "0"
    assert _git(app_repo, "rev-list", "--merges", f"{refresh['head']}..{two['ship']['commit']}") == ""  # built on top
    assert _git(app_repo, "show", "main:shop/static/app.js") == "// cart\nFIRST\nSECOND"
    assert not (two.get("proof_plan") or {}).get("freshen", {}).get("review", {}).get("conflicts")
    assert not any(call.get("step") == "freshen-resolve" for call in two.get("agent_calls") or [])
    types = [event["type"] for event in _events(layer, SECOND)]
    assert "overlap.wait" in types and "overlap.go" in types and types.index("overlap.wait") < types.index("overlap.go")
    assert _step(two, "overlap")["status"] == "passed"
    assert "overlap:   area storefront, hot file shop/static/app.js; waited" in \
        (layer / "agents" / SECOND / "run.log").read_text()


def test_runs_in_different_areas_run_in_parallel(make_layer, app_repo, tmp_path, quick):
    layer, go = _setup(make_layer, app_repo, tmp_path, second_path="billing/invoice.py",
                       second_builds={"billing/invoice.py": "TOTAL = 2\n"})
    first = _start_first(layer)
    try:
        assert main("second", layer, ["Bill it", "--class", "feature", "--adw-id", SECOND]) == 0
        assert first.poll() is None and _state(layer, FIRST)["status"] == "running"
    finally:
        _finish_first(first, go)
    two = _state(layer, SECOND)
    assert two["status"] == "passed" and not _step(two, "overlap")
    assert two["overlap"]["claimed"] and two["overlap"]["areas"] == ["billing"]
    assert _state(layer, FIRST)["status"] == "passed"


def test_parallel_runs_the_second_at_once(make_layer, app_repo, tmp_path, quick):
    layer, go = _setup(make_layer, app_repo, tmp_path)
    first = _start_first(layer)
    try:
        assert main("second", layer, ["Cart", "--class", "feature", "--adw-id", SECOND, "--parallel"]) == 0
        assert first.poll() is None
    finally:
        _finish_first(first, go)
    two = _state(layer, SECOND)
    assert two["status"] == "passed" and not _step(two, "overlap")
    assert two["overlap"]["override"]["via"] == "start" and two["overlap"]["claimed"]
    assert not two["overlap"].get("waited")


def test_go_lets_a_waiting_run_continue(make_layer, app_repo, tmp_path, quick):
    layer, go = _setup(make_layer, app_repo, tmp_path)
    first = _start_first(layer)
    seen: dict = {}

    def watch() -> None:
        _until(lambda: (_state(layer, SECOND).get("overlap") or {}).get("waiting"), "the second run waiting")
        overlap.go(layer, SECOND, "pat")

    helper = threading.Thread(target=watch, daemon=True)
    helper.start()
    try:
        assert main("second", layer, ["Cart", "--class", "feature", "--adw-id", SECOND]) == 0
        seen["first_alive"] = first.poll() is None
    finally:
        helper.join(timeout=10)
        _finish_first(first, go)
    assert seen["first_alive"]
    two = _state(layer, SECOND)
    assert two["status"] == "passed" and _step(two, "overlap")["status"] == "passed"
    override = two["overlap"]["override"]
    assert override["who"] == "pat" and override["via"] == "al overlap" and override["at"]
    assert two["overlap"]["waited"][0]["for"] == FIRST


def test_a_layer_without_areas_runs_as_before(make_layer, app_repo, tmp_path, quick):
    layer, go = _setup(make_layer, app_repo, tmp_path, areas=None)
    first = _start_first(layer)
    try:
        assert main("second", layer, ["Cart", "--class", "feature", "--adw-id", SECOND]) == 0
        assert first.poll() is None
    finally:
        _finish_first(first, go)
    for run_id in (FIRST, SECOND):
        state = _state(layer, run_id)
        assert state["status"] == "passed" and "overlap" not in state and not _step(state, "overlap")
