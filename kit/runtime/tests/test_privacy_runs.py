"""The privacy gate at every place a run pushes: ship, the handoff, the stage push, a promotion, an
approved ship, a host's push and `al cycle --push`. Git is real, the remote is a bare repository,
gitleaks is a stand-in and the denylist holds invented words."""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import adw_modules
import privacy_fixtures
from adw_modules import delivery, ir, privacy, runner, selfrun, shipapproval, ship
from adw_modules import state as state_module
from adw_modules.errors import LayerError, StepFailed
from adw_modules.runner import main
from promotion_fixtures import SPRINT, decide, deliver, github_forge, promote, sprint_layer, state_of

WORD = "zorblat"
RUN = "5ca70001"
REMOTE_FORGE = {"id": "none", "kind": "none", "status": "stable", "remote": "origin"}
FORGEJO = {"id": "forgejo", "kind": "forgejo", "status": "stable", "remote": ""}


def _git(repo: Path, *args: str, check: bool = True) -> str:
    result = subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.org", *args],
                            capture_output=True, text=True, timeout=30)
    if check:
        assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def _origin(app: Path, *branches: str) -> Path:
    bare = app.parent / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True, capture_output=True)
    _git(app, "remote", "add", "origin", str(bare))
    _git(app, "push", "-q", "origin", "main", *branches)
    _git(app, "fetch", "-q", "origin")
    return bare


def _refs(repo: Path) -> str:
    return _git(repo, "for-each-ref", "--format=%(refname) %(objectname)")


def _deny(tmp_path: Path, monkeypatch, *patterns: str) -> None:
    monkeypatch.setenv("AL_PRIVATE_DENYLIST", str(privacy_fixtures.denylist(tmp_path / "deny", *patterns)))


def _layer(make_layer, *, forge=None, test_cmd="./test.sh") -> Path:
    return make_layer({
        "agents": [{"id": "mock", "kind": "mock", "scriptDir": "mock", "status": "stable", "timeout": 20}],
        "commands": [{"name": name, "template": name, "modelSet": "base", "output": output}
                     for name, output in (("plan", "path"), ("build", "text"), ("resolve-test", "text"), ("review", "json"))],
        "codebase": {"commands": [{"name": "test", "run": test_cmd, "timeout": 5}]},
        "reviews": [{"id": "policy", "kind": "auto", "status": "stable", "command": "review", "reviewers": 1,
                     "maxRetries": 0, "artefacts": [], "allowedClasses": ["chore", "bug"],
                     "blockProtectedPaths": True, "maxDiffLines": 100, "requireChecks": ["test"], "ship": "merge"}],
        "environments": [{"id": "worktree", "kind": "worktree", "dir": "trees", "copyFiles": [],
                          "portBase": 26400, "portsPerRun": 0, "keep": "always", "status": "stable"}],
        "forge": forge or REMOTE_FORGE,
        "adws": [{"name": "demo", "agent": "mock", "review": "policy", "environment": ["worktree"],
                  "classes": ["chore", "bug"], "steps": [
                      {"name": "plan", "kind": "run", "command": "plan"},
                      {"name": "build", "kind": "run", "command": "build"},
                      {"name": "test", "kind": "check", "cmd": "test", "resolve": "resolve-test", "retries": 1},
                      {"name": "review", "kind": "review"}, {"name": "ship", "kind": "ship"}]}],
    })


def _build(layer: Path, files: dict[str, str]) -> None:
    path = layer / "mock" / "demo" / "build.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"files": files}), encoding="utf-8")


def _state(layer: Path, run: str = RUN) -> dict:
    return json.loads((layer / f"agents/{run}/state.json").read_text())


def _run_files(layer: Path, run: str = RUN) -> str:
    """Everything the run wrote about itself (state, log, events, prompts, check logs), as one text.
    Not the agents' transcripts (raw.jsonl): the mock agent's holds its own script, the files it wrote."""
    return "".join(path.read_text(encoding="utf-8", errors="replace")
                   for path in sorted((layer / "agents" / run).rglob("*")) if path.is_file() and path.name != "raw.jsonl")


# ---------------------------------------------------------------- ship

def test_ship_is_refused_before_anything_is_pushed(make_layer, app_repo, tmp_path, monkeypatch, capsys):
    bare = _origin(app_repo)
    layer = _layer(make_layer)
    _build(layer, {"report.py": f"TITLE = 'weekly'\nOWNER = '{WORD.upper()}'\n"})
    _deny(tmp_path, monkeypatch, WORD)
    before, main_before = _refs(bare), _git(app_repo, "rev-parse", "refs/heads/main")
    assert main("demo", layer, ["Add the weekly report", "--adw-id", RUN]) == 1
    state = _state(layer)
    assert state["status"] == "failed"
    ship_step = next(step for step in state["steps"] if step["name"] == "ship")
    assert ship_step["status"] == "failed"
    assert "privacy-scan: refused: denylist line 1 at report.py:2 (commit " in ship_step["detail"]
    assert state["privacy"]["status"] == "refused"
    assert state["privacy"]["scans"][-1]["findings"][0]["rule"] == "denylist line 1"
    assert _refs(bare) == before, "nothing reached the remote"
    assert _git(app_repo, "rev-parse", "refs/heads/main") == main_before
    assert "handoff" not in state["ship"].get("action", ""), "a failing ship step is not handed over"
    events = [json.loads(line) for line in (layer / f"agents/{RUN}/events.jsonl").read_text().splitlines()]
    [scan] = [event for event in events if event["type"] == "privacy.scan"]
    assert (scan["step"], scan["what"], scan["status"], scan["commits"], scan["patterns"]) == ("ship", "ship", "refused", 1, 1)
    out = capsys.readouterr()
    shown = out.out + out.err + _run_files(layer)
    assert "privacy-scan: refused: denylist line 1 at report.py:2" in shown
    assert WORD not in shown.lower(), "the matched text is in no output, state, log or event"


def test_ship_passes_and_records_the_scan(make_layer, app_repo, tmp_path, monkeypatch):
    bare = _origin(app_repo)
    layer = _layer(make_layer)
    _build(layer, {"report.py": "TITLE = 'weekly'\n"})
    _deny(tmp_path, monkeypatch, WORD)
    assert main("demo", layer, ["Add the weekly report", "--adw-id", RUN]) == 0
    line = "privacy-scan: passed (gitleaks 1 commits, denylist 1 patterns)"
    state = _state(layer)
    assert state["status"] == "passed" and state["ship"]["shipped"] is True
    assert state["privacy"]["summary"] == line and state["privacy"]["status"] == "passed"
    loaded = state_module.load(layer, RUN)
    lines = runner.summary_lines(ir.load(layer), loaded)
    assert line in lines and lines.index(line) == lines.index(next(x for x in lines if x.startswith("ship:"))) + 1
    log = (layer / f"agents/{RUN}/run.log").read_text()
    assert line in log[log.index("=== ADW summary ==="):]
    assert _git(bare, "show", "main:report.py") == "TITLE = 'weekly'"


def test_request_title_match_refuses_the_ship(make_layer, app_repo, tmp_path, monkeypatch):
    bare = _origin(app_repo)
    layer = _layer(make_layer)
    _build(layer, {"report.py": "TITLE = 'weekly'\n"})
    _deny(tmp_path, monkeypatch, WORD)
    before = _refs(bare)
    assert main("demo", layer, [f"Add the {WORD} report", "--adw-id", RUN]) == 1
    state = _state(layer)
    assert WORD in state["branch"], "the branch name comes from the request"
    found = state["privacy"]["scans"][-1]["findings"]
    assert {"branch name", "PR title", "commit subject"} <= {item["where"] for item in found}
    assert all(WORD not in json.dumps(item) for item in found)
    detail = next(step for step in state["steps"] if step["name"] == "ship")["detail"]
    assert "privacy-scan: refused: " in detail and "denylist line 1 at branch name" in detail and WORD not in detail
    assert _refs(bare) == before, "nothing reached the remote"


def test_handoff_is_skipped_when_the_scan_refuses(make_layer, app_repo, tmp_path, monkeypatch):
    bare = _origin(app_repo)
    layer = _layer(make_layer, forge=FORGEJO, test_cmd="exit 2")
    _build(layer, {"report.py": f"OWNER = '{WORD}'\n"})
    _deny(tmp_path, monkeypatch, WORD)
    created: list = []

    class FakeForge:
        kind, can_attach = "forgejo", False

        def create_pr(self, *args, **kwargs):
            created.append(args)
            return {"number": 7, "url": "https://forge.invalid/pulls/7"}

    fake_module = SimpleNamespace(get_client=lambda _layer, *_args: FakeForge())
    monkeypatch.setitem(sys.modules, "adw_modules.forge", fake_module)
    monkeypatch.setattr(adw_modules, "forge", fake_module, raising=False)
    before = _refs(bare)
    assert main("demo", layer, ["Add the weekly report", "--adw-id", RUN]) == 1
    state = _state(layer)
    assert state["status"] == "failed"
    assert [step["name"] for step in state["steps"] if step["status"] == "failed"] == ["test"]
    assert state["ship"]["handoff_skipped"].startswith("privacy-scan: refused: denylist line 1 at report.py:1")
    assert state["ship"].get("action") != "handoff" and not state["ship"].get("pr")
    assert created == [], "no pull request"
    assert _refs(bare) == before, "no branch on the remote"
    assert state["privacy"]["scans"][-1]["step"] == "handoff"
    log = (layer / f"agents/{RUN}/run.log").read_text()
    assert "handoff: none: privacy-scan: refused" in log and "handoff:   none (privacy-scan: refused" in log
    assert WORD not in _run_files(layer)


def test_handoff_goes_on_when_the_scan_passes(make_layer, app_repo, tmp_path, monkeypatch):
    bare = _origin(app_repo)
    layer = _layer(make_layer, forge=FORGEJO, test_cmd="exit 2")
    _build(layer, {"report.py": "TITLE = 'weekly'\n"})
    created: list = []
    fake = SimpleNamespace(kind="forgejo", can_attach=False,
                           create_pr=lambda *args, **kwargs: created.append(args) or {"number": 7, "url": "u"})
    fake_module = SimpleNamespace(get_client=lambda _layer, *_args: fake)
    monkeypatch.setitem(sys.modules, "adw_modules.forge", fake_module)
    monkeypatch.setattr(adw_modules, "forge", fake_module, raising=False)
    assert main("demo", layer, ["Add the weekly report", "--adw-id", RUN]) == 1
    state = _state(layer)
    assert state["ship"]["action"] == "handoff" and len(created) == 1
    assert _git(bare, "rev-parse", f"refs/heads/{state['branch']}") == state["ship"]["commit"]
    assert state["privacy"]["status"] == "passed" and state["privacy"]["scans"][-1]["step"] == "handoff"


def test_private_forge_run_ships_and_records_skipped(make_layer, app_repo, tmp_path, monkeypatch):
    bare = _origin(app_repo)
    layer = _layer(make_layer, forge={**REMOTE_FORGE, "visibility": "private"})
    _build(layer, {"report.py": f"OWNER = '{WORD}'\n"})
    monkeypatch.setenv("AL_GITLEAKS", str(tmp_path / "no-gitleaks-here"))
    monkeypatch.setenv("AL_PRIVATE_DENYLIST", str(tmp_path / "no-denylist-here.txt"))
    assert main("demo", layer, ["Add the weekly report", "--adw-id", RUN]) == 0
    line = "privacy-scan: skipped (the forge is declared private (#:visibility private))"
    state = _state(layer)
    assert state["status"] == "passed" and state["privacy"]["summary"] == line
    assert line in runner.summary_lines(ir.load(layer), state_module.load(layer, RUN))
    assert _git(bare, "show", "main:report.py") == f"OWNER = '{WORD}'"


def test_a_layer_that_pushes_nowhere_is_not_gated(make_layer, app_repo, tmp_path, monkeypatch):
    layer = _layer(make_layer, forge={"id": "none", "kind": "none", "status": "stable", "remote": ""})
    _build(layer, {"report.py": f"OWNER = '{WORD}'\n"})
    monkeypatch.setenv("AL_GITLEAKS", str(tmp_path / "no-gitleaks-here"))
    _deny(tmp_path, monkeypatch, WORD)
    assert main("demo", layer, ["Add the weekly report", "--adw-id", RUN]) == 0
    assert "privacy" not in _state(layer), "nothing leaves this machine: no scan, no record"


# ---------------------------------------------------------------- the other push sites

def test_stage_push_is_gated(app_repo, tmp_path, monkeypatch):
    bare = _origin(app_repo)
    _git(app_repo, "checkout", "-q", "-b", "sprint")
    (app_repo / "notes.txt").write_text(f"from {WORD}\n")
    _git(app_repo, "add", "-A")
    _git(app_repo, "commit", "-q", "-m", "notes")
    _deny(tmp_path, monkeypatch, WORD)
    layer = SimpleNamespace(ir={"forge": {"kind": "github", "pullRequests": False}}, app_root=app_repo,
                            layer_dir=tmp_path / "layer", default_branch="sprint")
    state = state_module.ADWState(adw_id=RUN, adw="demo")
    state.delivery = {"branch": "sprint", "head": _git(app_repo, "rev-parse", "HEAD")}
    before = _refs(bare)
    with pytest.raises(StepFailed) as raised:
        delivery._push_stage(layer, state, "origin")
    assert raised.value.step == "ship"
    assert raised.value.reason.startswith("privacy-scan: refused: denylist line 1 at notes.txt:1 (commit ")
    pushed = state.delivery["pushed"]
    assert pushed["ok"] is False and pushed["branch"] == "sprint" and pushed["error"].startswith("privacy-scan: refused")
    assert _state(tmp_path / "layer")["delivery"]["pushed"]["ok"] is False
    assert _refs(bare) == before
    _deny(tmp_path, monkeypatch, privacy_fixtures.NEVER_MATCHES)       # a clean scan lets the same push through
    delivery._push_stage(layer, state, "origin")
    assert state.delivery["pushed"]["ok"] is True
    assert _git(bare, "rev-parse", "refs/heads/sprint") == _git(app_repo, "rev-parse", "refs/heads/sprint")


def test_promotion_push_is_gated(make_layer, app_repo, tmp_path, monkeypatch):
    layer = sprint_layer(make_layer, app_repo, extra={"forge": github_forge()})   # a forge without pull requests
    bare = _origin(app_repo, SPRINT)
    # delivered (and pushed with the stage) while nothing matched; the changelog entry the promotion writes
    # from the run's title is new, and is what the promotion's own push would add to the remote
    deliver(layer, app_repo, "9d0000a1", {"cart.py": "CART = 1\n"}, prompt=f"Add a {WORD} cart")
    assert promote(layer, "sprint", "main")[0] == 75
    code, out = decide(layer, "sprint", "main", "approve", "--by", "Ada Example")
    assert code == 0, out
    _deny(tmp_path, monkeypatch, WORD)        # from here on the promoted commits hold a finding
    before = _refs(bare)
    code, out = promote(layer, "sprint", "main")
    assert code == 1, out
    pid = json.loads((layer / "agents/promotions/sprint-main.json").read_text())["id"]
    state = state_of(layer, pid)
    failed = [step for step in state["steps"] if step["status"] == "failed"]
    assert [step["name"] for step in failed] == ["version"], "the step that pushes"
    assert re.search(r"privacy-scan: refused: denylist line 1 at CHANGELOG\.md:\d+ \(commit [0-9a-f]{12}\)", failed[0]["detail"])
    assert state["privacy"]["scans"][-1]["what"] == "push of branch name"
    assert _refs(bare) == before, "no branch of the remote moved"
    assert WORD not in json.dumps(state["privacy"]) and WORD not in failed[0]["detail"]


def test_approved_ship_push_is_gated(make_layer, app_repo, tmp_path, monkeypatch):
    bare = _origin(app_repo)
    layer = ir.load(_layer(make_layer, forge={"id": "github", "kind": "github", "status": "stable",
                                             "host": "github.com", "repo": "acme/shop", "tokenEnv": "GITHUB_TOKEN",
                                             "botMarker": "[ADW-BOT]"}))
    branch = f"chore/{RUN}-add-the-report"
    _git(app_repo, "checkout", "-q", "-b", branch)
    (app_repo / "report.py").write_text(f"OWNER = '{WORD}'\n")
    _git(app_repo, "add", "-A")
    _git(app_repo, "commit", "-q", "-m", "report")
    _git(app_repo, "checkout", "-q", "main")
    calls: list = []
    fake = SimpleNamespace(kind="github", find_prs=lambda *a: calls.append(("find_prs", a)) or [],
                           create_pr=lambda *a, **k: calls.append(("create_pr", a)) or {"number": 3, "url": "u"})
    monkeypatch.setattr(ship, "_forge_client", lambda _layer: fake)
    state = state_module.ADWState(adw_id=RUN, adw="demo", prompt="Add the report", branch=branch)
    _deny(tmp_path, monkeypatch, WORD)
    before = _refs(bare)
    with pytest.raises(StepFailed) as raised:
        shipapproval._open_pr(layer, state, "main")
    assert raised.value.step == "ship" and raised.value.reason.startswith("privacy-scan: refused: denylist line 1 at report.py:1")
    assert calls == [] and _refs(bare) == before, "refused before the push and before create_pr"
    _deny(tmp_path, monkeypatch, privacy_fixtures.NEVER_MATCHES)
    assert shipapproval._open_pr(layer, state, "main") == {"number": 3, "url": "u"}
    assert _git(bare, "rev-parse", f"refs/heads/{branch}") == _git(app_repo, "rev-parse", f"refs/heads/{branch}")


def test_host_push_is_gated(make_layer, app_repo, tmp_path, monkeypatch):
    source = tmp_path / "source.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(source)], check=True, capture_output=True)
    _git(app_repo, "push", "-q", str(source), "main")
    monkeypatch.setenv("AL_GIT_SOURCE", str(source))
    layer = ir.load(_layer(make_layer))
    base = _git(app_repo, "rev-parse", "HEAD")
    branch = f"chore/{RUN}-add-the-report"
    _git(app_repo, "checkout", "-q", "-b", branch)
    (app_repo / "report.py").write_text(f"OWNER = '{WORD}'\n")
    _git(app_repo, "add", "-A")
    _git(app_repo, "commit", "-q", "-m", "report")
    sha = _git(app_repo, "rev-parse", "HEAD")
    state = state_module.ADWState(adw_id=RUN, adw="demo", branch=branch)
    state.remote = {"host": "build-1", "base": base}
    _deny(tmp_path, monkeypatch, WORD)
    before = _refs(source)
    with pytest.raises(StepFailed) as raised:
        selfrun.push(layer, state, sha, "deliver", "delivered")
    assert raised.value.step == "deliver"
    assert raised.value.reason == f"privacy-scan: refused: denylist line 1 at report.py:1 (commit {sha[:12]})"
    assert _refs(source) == before and "pushed" not in state.remote, "the source has no branch"
    _deny(tmp_path, monkeypatch, privacy_fixtures.NEVER_MATCHES)
    selfrun.push(layer, state, sha, "deliver", "delivered")
    assert _git(source, "rev-parse", f"refs/heads/{branch}") == sha
    assert state.privacy["scans"][-1]["commits"] == 1, "the commits after the run's base"


def test_cycle_start_push_is_gated(make_layer, app_repo, tmp_path, monkeypatch):
    layer_dir = sprint_layer(make_layer, app_repo, extra={"forge": REMOTE_FORGE}, open_cycle=False)
    bare = _origin(app_repo)
    _git(app_repo, "push", "-q", "origin", "work")
    _git(app_repo, "fetch", "-q", "origin")
    layer = ir.load(layer_dir)
    _deny(tmp_path, monkeypatch, WORD)
    before = _refs(bare)
    with pytest.raises(LayerError) as raised:
        delivery.cycle_start(layer, name=f"2026-{WORD}", push=True)
    assert str(raised.value) == "privacy-scan: refused: denylist line 1 at branch name"
    assert _refs(bare) == before, "nothing pushed"
    started = delivery.cycle_start(layer, name="2026-s48", push=True)
    assert started["pushed"] == "origin"
    assert _git(bare, "rev-parse", "refs/heads/sprint/2026-s48")
