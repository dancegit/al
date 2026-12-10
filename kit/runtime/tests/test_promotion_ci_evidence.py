"""The `checks` step of a promotion takes a green forge CI run on the exact commit instead of the local
check matrix: full runs (promotion.main, mock agent, real git) on a GitHub forge whose workflow runs are
answered by FakeGitHubActions (it replaces forge.http_request), plus the verdict rules of
forge.ci_evidence and the token handling of GitHubForge.workflow_runs on their own."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from adw_modules import forge
from promotion_fixtures import (SPRINT, FakeGitHubActions, commit_on, decide, deliver, git, github_forge, open_id,
                                promote, refs, sprint_layer, state_of, with_origin)
from fake_exec import write_executable

SHA = "a" * 40
OTHER = "b" * 40
TOKEN = "s3cret-token"


@pytest.fixture(autouse=True)
def forge_ci_offline():
    """Overrides the conftest fixture of the same name: this module answers the forge with its own double."""


def _run(run_id=101, jobs=(("runtime", "completed", "success"), ("tools (3.12)", "completed", "success")),
         status="completed", conclusion="success", workflow_id=7, event="push", name="CI"):
    return {"id": run_id, "name": name, "workflow_id": workflow_id, "event": event, "status": status,
            "conclusion": conclusion, "jobs": list(jobs)}


def _evidence_run(sha=SHA, **kw):
    run = _run(**kw)
    return {**run, "head_sha": sha, "url": f"https://github.com/acme/webshop/actions/runs/{run['id']}",
            "jobs": [{"name": n, "status": s, "conclusion": c, "url": ""} for n, s, c in run["jobs"]]}


# ---------------------------------------------------------------- the verdict and the client

def test_ci_evidence_rules():
    assert forge.ci_evidence([], SHA)["outcome"] == "missing"
    other = forge.ci_evidence([_evidence_run(sha=OTHER)], SHA)
    assert other["outcome"] == "missing" and other["runs"] == [] and other["commit"] == SHA

    passed = forge.ci_evidence([_evidence_run()], SHA)
    assert passed["outcome"] == "passed"
    assert passed["runs"] == [{"id": 101, "name": "CI", "event": "push", "conclusion": "success",
                               "url": "https://github.com/acme/webshop/actions/runs/101"}]
    assert passed["jobs"] == [{"name": "runtime", "conclusion": "success", "run": 101},
                              {"name": "tools (3.12)", "conclusion": "success", "run": 101}]
    assert passed["failed"] == passed["pending"] == passed["missing"] == []

    skipped = forge.ci_evidence([_evidence_run(jobs=(("runtime", "completed", "success"),
                                                     ("deploy", "completed", "skipped")))], SHA)
    assert skipped["outcome"] == "passed"
    only_skipped = forge.ci_evidence([_evidence_run(jobs=(("deploy", "completed", "skipped"),))], SHA, ["deploy"])
    assert only_skipped["missing"] == []  # a skipped job is not required

    failed = forge.ci_evidence([_evidence_run(conclusion="failure", jobs=(
        ("runtime", "completed", "success"), ("tools (3.12)", "completed", "failure")))], SHA)
    assert failed["outcome"] == "failed" and failed["failed"] == ["tools (3.12) (run 101)"]

    pending = forge.ci_evidence([_evidence_run(status="in_progress", conclusion="", jobs=(
        ("runtime", "in_progress", ""), ("docs", "completed", "success")))], SHA)
    assert pending["outcome"] == "pending" and pending["pending"] == ["runtime (run 101)"]
    assert {"name": "runtime", "conclusion": "pending", "run": 101} in pending["jobs"]
    queued = forge.ci_evidence([_evidence_run(status="queued", conclusion="", jobs=())], SHA)
    assert queued["outcome"] == "pending" and queued["pending"] == ["CI (run 101)"]

    no_job = forge.ci_evidence([_evidence_run(jobs=())], SHA)
    assert no_job["outcome"] == "failed" and no_job["failed"] == ["no job (run 101)"]

    # a green pull_request run beside a cancelled push run of the same workflow: the green one decides
    cancelled = _evidence_run(run_id=205, conclusion="cancelled", jobs=(("runtime", "completed", "cancelled"),))
    green_pr = _evidence_run(run_id=201, event="pull_request")
    both = forge.ci_evidence([cancelled, green_pr], SHA)
    assert both["outcome"] == "passed" and [r["id"] for r in both["runs"]] == [201]
    assert both["runs"][0]["event"] == "pull_request"
    # without a green one the newest run of the workflow decides
    older_red = _evidence_run(run_id=150, conclusion="failure", jobs=(("runtime", "completed", "failure"),))
    assert forge.ci_evidence([cancelled, older_red], SHA)["failed"] == ["runtime (run 205)"]

    second = _evidence_run(run_id=300, workflow_id=8, name="Lint", conclusion="failure",
                           jobs=(("lint", "completed", "timed_out"),))
    two = forge.ci_evidence([_evidence_run(), second], SHA)
    assert two["outcome"] == "failed" and two["failed"] == ["lint (run 300)"]
    assert [r["id"] for r in two["runs"]] == [101, 300]

    absent = forge.ci_evidence([_evidence_run()], SHA, required=["docs"])
    assert absent["outcome"] == "missing" and absent["missing"] == ["docs"]
    matrix = forge.ci_evidence([_evidence_run()], SHA, required=["tools", "runtime"])
    assert matrix["outcome"] == "passed" and matrix["missing"] == []


def test_github_workflow_runs_sends_the_token_only_as_a_header():
    fake = FakeGitHubActions(rule=lambda sha: [_run()])
    client = forge.GitHubForge(github_forge(), env={"GH_TOKEN": TOKEN})
    original = forge.http_request
    forge.http_request = fake
    try:
        runs = client.workflow_runs(SHA)
    finally:
        forge.http_request = original
    assert fake.urls[0] == f"https://api.github.com/repos/acme/webshop/actions/runs?head_sha={SHA}&per_page=100"
    assert fake.urls[1].startswith("https://api.github.com/repos/acme/webshop/actions/runs/101/jobs")
    assert fake.calls == [("GET", "/actions/runs"), ("GET", "/actions/runs/101/jobs")]
    assert [h.get("Authorization") for h in fake.headers] == [f"Bearer {TOKEN}"] * 2
    assert all(h["Accept"] == "application/vnd.github+json" and h["User-Agent"] == "al" for h in fake.headers)
    assert runs == [{"id": 101, "name": "CI", "workflow_id": 7, "event": "push", "status": "completed",
                     "conclusion": "success", "head_sha": SHA,
                     "url": "https://github.com/acme/webshop/actions/runs/101",
                     "jobs": [{"name": "runtime", "status": "completed", "conclusion": "success",
                               "url": "https://github.com/acme/webshop/actions/runs/101/job/1"},
                              {"name": "tools (3.12)", "status": "completed", "conclusion": "success",
                               "url": "https://github.com/acme/webshop/actions/runs/101/job/2"}]}]
    assert TOKEN not in json.dumps(runs)

    def second_call_fails(method, url, headers, body, timeout=30.0):
        if "/jobs" in url:  # a server that echoes the request it refused
            raise forge.ForgeError(f"{method} {url} -> HTTP 502: bad gateway; sent {dict(headers)}")
        return fake(method, url, headers, body, timeout)

    forge.http_request = second_call_fails
    try:
        with pytest.raises(forge.ForgeError) as caught:
            client.workflow_runs(SHA)
    finally:
        forge.http_request = original
    assert "HTTP 502" in str(caught.value) and TOKEN not in str(caught.value)


def test_github_workflow_runs_without_a_token_is_unauthenticated(monkeypatch):
    fake = FakeGitHubActions(rule=lambda sha: [_run()])
    monkeypatch.setattr(forge, "http_request", fake)
    client = forge.GitHubForge(github_forge(), env={})
    runs = client.workflow_runs(SHA)
    assert len(fake.headers) == 2 and all("Authorization" not in h for h in fake.headers)
    assert [r["id"] for r in runs] == [101] and [j["name"] for j in runs[0]["jobs"]] == ["runtime", "tools (3.12)"]
    enterprise = forge.GitHubForge({**github_forge(), "host": "git.example.org"}, env={})
    enterprise.workflow_runs(SHA)
    assert fake.urls[-1].startswith("https://git.example.org/api/v3/repos/acme/webshop/actions/runs/101/jobs")
    for kind in (forge.NoneForge({"kind": "none"}), forge.ForgejoForge({"host": "https://f.example.org", "repo": "a/b"})):
        with pytest.raises(forge.ForgeError, match="has no workflow runs"):
            kind.workflow_runs(SHA)


# ---------------------------------------------------------------- the promotion's `checks` step

def _green(sha):
    return [_run()]


def _red(sha):
    return [_run(conclusion="failure", jobs=(("runtime", "completed", "success"),
                                             ("tools (3.12)", "completed", "failure")))]


def _in_progress(sha):
    return [_run(status="in_progress", conclusion="", jobs=(("runtime", "in_progress", ""),
                                                            ("tools (3.12)", "completed", "success")))]


def _setup(make_layer, app_repo, tmp_path, monkeypatch, fake, *, smoke=True, bin_al=True):
    """A sprint layer on a GitHub forge (no pull requests) with two delivered changes. The app's test.sh
    (the full form of cmd `test`) appends to tmp_path/full-ran; the marker is removed after the
    deliveries, so it exists again only when a promotion ran the full form."""
    marker = tmp_path / "full-ran"
    (app_repo / "test.sh").write_text(f"#!/bin/sh\necho ran >> '{marker}'\nexit 0\n", encoding="utf-8")
    test_cmd = {"name": "test", "run": "./test.sh", "timeout": 20,
                **({"smoke": "echo smoke-ran; printenv PYTEST_ADDOPTS"} if smoke else {})}
    layer = sprint_layer(make_layer, app_repo, extra={"forge": github_forge(), "codebase": {"commands": [
        test_cmd, {"name": "deploy", "run": "./deploy.sh", "timeout": 20}]}})
    with_origin(app_repo, tmp_path)
    monkeypatch.setattr(forge, "http_request", fake)
    for name in ("AL_PROMOTE_CHECKS", "AL_PROMOTE_CI_JOBS", "GH_TOKEN", "GITHUB_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    if bin_al:
        tool = layer / "bin" / "al"
        tool.parent.mkdir(parents=True, exist_ok=True)
        write_executable(tool, f"#!/bin/sh\necho \"$@\" >> '{layer / 'al-calls.txt'}'\nexit 0\n")
    deliver(layer, app_repo, "ce000001", {"cart.py": "CART = 1\n"}, prompt="Add a cart")
    deliver(layer, app_repo, "ce000002", {"search.py": "SEARCH = 1\n"}, prompt="Add search")
    assert marker.exists()  # the deliveries ran the full form
    marker.unlink()
    assert fake.calls == []  # a delivery never asks for workflow runs
    return layer, marker


def _pinned(app_repo):
    return git(app_repo, "rev-parse", f"refs/heads/{SPRINT}")


def _source(layer):
    return state_of(layer, open_id(layer))["promotion"]["checks_source"]


def _summary(layer):
    return (layer / "artefacts" / open_id(layer) / "pack" / "summary.md").read_text(encoding="utf-8")


def test_green_ci_on_the_exact_sha_takes_the_ci_path(make_layer, app_repo, tmp_path, monkeypatch):
    fake = FakeGitHubActions(rule=_green)
    layer, marker = _setup(make_layer, app_repo, tmp_path, monkeypatch, fake)
    pinned = _pinned(app_repo)
    code, out = promote(layer, "sprint", "main")
    assert code == 75, out
    assert (f"checks on {SPRINT} at {pinned[:7]}: forge CI passed (run 101; 2 jobs); smoke: al check=0, test=0"
            in out.splitlines())
    pid = open_id(layer)
    state = state_of(layer, pid)
    source = state["promotion"]["checks_source"]
    assert state["promotion"]["promoted"] == pinned
    assert (source["path"], source["mode"], source["commit"], source["not_run"]) == ("ci", "ci-or-local", pinned, [])
    assert [r["id"] for r in source["ci"]["runs"]] == [101]
    assert source["ci"]["jobs"] == [{"name": "runtime", "conclusion": "success", "run": 101},
                                    {"name": "tools (3.12)", "conclusion": "success", "run": 101}]
    assert fake.queried == [pinned]
    assert state["outputs"]["checks"] == "forge CI passed (run 101; 2 jobs); smoke: al check=0, test=0"
    assert (layer / "al-calls.txt").read_text(encoding="utf-8").splitlines() == [f"check {layer}"]
    logs = state["promotion"]["check_logs"]
    assert list(logs) == ["al check", "test"] and all(d["depth"] == "smoke" for d in logs.values())
    assert logs["al check"]["log"] == f"agents/{pid}/checks/al-check.1.log"
    smoke_log = (layer / logs["test"]["log"]).read_text(encoding="utf-8")
    assert "smoke-ran" in smoke_log
    assert f"--basetemp={layer / 'agents' / pid / 'smoke-tmp' / 'test'}" in smoke_log
    assert "tmp_path_retention_count=1" in smoke_log and "tmp_path_retention_policy=failed" in smoke_log
    assert not marker.exists()  # the full form did not run
    assert not (layer / "agents" / pid / "smoke-tmp").exists()
    summary = _summary(layer)
    assert (f"Check evidence: forge CI on `{pinned[:12]}` — run 101 (CI, push): runtime=success, "
            "tools (3.12)=success; local smoke only.") in summary
    index = (layer / "artefacts" / pid / "pack" / "index.html").read_text(encoding="utf-8")
    assert f"Check evidence: forge CI on <code>{pinned[:12]}</code>" in index
    assert "https://github.com/acme/webshop/actions/runs/101" in index and "tools (3.12)" in index
    assert "The local checks ran as a smoke only." in index
    events = [json.loads(line) for line in (layer / "agents" / pid / "events.jsonl").read_text().splitlines()]
    seen = [e for e in events if e["type"] == "promotion.ci-evidence"]
    assert [(e["commit"], e["mode"], e["outcome"], e["runs"]) for e in seen] == [(pinned, "ci-or-local", "passed", [101])]


def test_green_ci_without_a_smoke_form_runs_only_al_check(make_layer, app_repo, tmp_path, monkeypatch):
    fake = FakeGitHubActions(rule=_green)
    layer, marker = _setup(make_layer, app_repo, tmp_path, monkeypatch, fake, smoke=False)
    code, out = promote(layer, "sprint", "main")
    assert code == 75, out
    assert "forge CI passed (run 101; 2 jobs); smoke: al check=0" in out
    state = state_of(layer, open_id(layer))
    assert list(state["promotion"]["check_logs"]) == ["al check"]
    assert state["promotion"]["checks_source"]["path"] == "ci"
    assert state["promotion"]["checks_source"]["not_run"] == ["test"]
    assert not marker.exists()


def test_green_ci_without_bin_al_says_so(make_layer, app_repo, tmp_path, monkeypatch):
    fake = FakeGitHubActions(rule=_green)
    layer, marker = _setup(make_layer, app_repo, tmp_path, monkeypatch, fake, bin_al=False)
    code, out = promote(layer, "sprint", "main")
    assert code == 75, out
    assert "smoke: al check not run (this layer has no bin/al: run al gen)" in out
    assert "forge CI passed (run 101; 2 jobs); smoke: test=0" in out
    assert not marker.exists()


def test_failing_al_check_stops_the_ci_path(make_layer, app_repo, tmp_path, monkeypatch):
    fake = FakeGitHubActions(rule=_green)
    layer, marker = _setup(make_layer, app_repo, tmp_path, monkeypatch, fake)
    (layer / "bin" / "al").write_text("#!/bin/sh\necho 'agentic-layer.json is stale'\nexit 1\n", encoding="utf-8")
    code, out = promote(layer, "sprint", "main")
    assert code == 1, out
    pid = open_id(layer)
    assert f"promotion:checks-failed: smoke on {SPRINT}: al check=1 (log agents/{pid}/checks/al-check.1.log)" in out
    assert "is stale" in (layer / "agents" / pid / "checks" / "al-check.1.log").read_text(encoding="utf-8")
    assert not (layer / "agents" / pid / "smoke-tmp").exists() and not marker.exists()


def test_green_run_on_another_sha_falls_back_to_the_local_checks(make_layer, app_repo, tmp_path, monkeypatch):
    holder = {}
    fake = FakeGitHubActions(rule=lambda sha: [] if sha == holder["pinned"] else [_run()])
    layer, marker = _setup(make_layer, app_repo, tmp_path, monkeypatch, fake)
    pinned = holder["pinned"] = _pinned(app_repo)
    code, out = promote(layer, "sprint", "main")
    assert code == 75, out
    lines = out.splitlines()
    assert f"forge CI on {pinned[:7]}: no workflow run reported; running the local checks" in lines
    assert f"checks on {SPRINT} at {pinned[:7]}: test=0" in lines
    source = _source(layer)
    assert (source["path"], source["mode"], source["commit"]) == ("local", "ci-or-local", pinned)
    assert source["ci"]["outcome"] == "missing" and source["ci"]["runs"] == []
    assert marker.exists() and fake.queried == [pinned]
    assert not (layer / "al-calls.txt").exists()
    assert f"Check evidence: local checks (forge CI on `{pinned[:12]}`: no workflow run reported)." in _summary(layer)


@pytest.mark.parametrize("mode", ["ci-or-local", "ci-required"])
def test_failed_required_job_falls_back_or_refuses(make_layer, app_repo, tmp_path, monkeypatch, mode):
    fake = FakeGitHubActions(rule=_red)
    layer, marker = _setup(make_layer, app_repo, tmp_path, monkeypatch, fake)
    pinned, before = _pinned(app_repo), refs(app_repo)
    code, out = promote(layer, "sprint", "main", *(["--checks", mode] if mode == "ci-required" else []))
    words = "failed: tools (3.12) (run 101)=failure"
    if mode == "ci-or-local":
        assert code == 75, out
        assert f"forge CI on {pinned[:7]}: {words}; running the local checks" in out.splitlines()
        assert f"checks on {SPRINT} at {pinned[:7]}: test=0" in out.splitlines()
        assert marker.exists() and _source(layer)["path"] == "local"
        assert _source(layer)["ci"]["failed"] == ["tools (3.12) (run 101)"]
        assert f"Check evidence: local checks (forge CI on `{pinned[:12]}`: {words})." in _summary(layer)
        return
    assert code == 1, out
    reason = state_of(layer, open_id(layer))["promotion"]["stopped"]["reason"]
    for text in (out, reason):
        assert "promotion:ci-required" in text and pinned[:12] in text and "run 101" in text and words in text
        assert "no local check was run" in text
    assert _source(layer) ["path"] == "none" and _source(layer)["mode"] == "ci-required"
    assert not marker.exists() and not (layer / "al-calls.txt").exists()
    assert refs(app_repo) == before


@pytest.mark.parametrize("mode", ["ci-or-local", "ci-required"])
def test_pending_run_falls_back_or_refuses(make_layer, app_repo, tmp_path, monkeypatch, mode):
    fake = FakeGitHubActions(rule=_in_progress)
    layer, marker = _setup(make_layer, app_repo, tmp_path, monkeypatch, fake)
    pinned = _pinned(app_repo)
    code, out = promote(layer, "sprint", "main", "--checks", mode)
    if mode == "ci-or-local":
        assert code == 75, out
        assert f"forge CI on {pinned[:7]}: pending: runtime (run 101); running the local checks" in out.splitlines()
        assert marker.exists() and _source(layer)["path"] == "local"
        return
    assert code == 1, out
    assert f"promotion:ci-required: the promotion requires a green forge CI on {pinned[:12]} ({SPRINT}): " \
           "pending: runtime (run 101); no local check was run" in out
    assert not marker.exists()


@pytest.mark.parametrize("mode", ["ci-or-local", "ci-required"])
def test_missing_declared_job_is_not_the_ci_path(make_layer, app_repo, tmp_path, monkeypatch, mode):
    fake = FakeGitHubActions(rule=_green)
    layer, marker = _setup(make_layer, app_repo, tmp_path, monkeypatch, fake)
    pinned = _pinned(app_repo)
    code, out = promote(layer, "sprint", "main", "--checks", mode, "--ci-jobs", "docs, tools")
    assert state_of(layer, open_id(layer))["definition"]["promotion"]["ciJobs"] == ["docs", "tools"]
    if mode == "ci-or-local":
        assert code == 75, out
        assert f"forge CI on {pinned[:7]}: missing jobs: docs; running the local checks" in out.splitlines()
        assert marker.exists() and _source(layer)["path"] == "local" and _source(layer)["ci"]["missing"] == ["docs"]
        return
    assert code == 1, out
    assert "promotion:ci-required" in out and "missing jobs: docs;" in out and not marker.exists()


def test_declared_jobs_from_the_environment_that_are_there_take_the_ci_path(make_layer, app_repo, tmp_path,
                                                                             monkeypatch):
    fake = FakeGitHubActions(rule=_green)
    layer, marker = _setup(make_layer, app_repo, tmp_path, monkeypatch, fake)
    monkeypatch.setenv("AL_PROMOTE_CI_JOBS", "tools,runtime")
    code, out = promote(layer, "sprint", "main")
    assert code == 75, out
    assert _source(layer)["path"] == "ci" and not marker.exists()
    assert state_of(layer, open_id(layer))["definition"]["promotion"]["ciJobs"] == ["tools", "runtime"]


@pytest.mark.parametrize("mode", ["ci-or-local", "ci-required"])
def test_no_network_counts_as_ci_missing(make_layer, app_repo, tmp_path, monkeypatch, mode):
    error = "GET https://api.github.com/repos/acme/webshop/actions/runs failed: Network is unreachable"
    fake = FakeGitHubActions(fail=forge.ForgeError(error))
    layer, marker = _setup(make_layer, app_repo, tmp_path, monkeypatch, fake)
    pinned = _pinned(app_repo)
    code, out = promote(layer, "sprint", "main", "--checks", mode)
    if mode == "ci-or-local":
        assert code == 75, out
        assert f"forge CI on {pinned[:7]}: no workflow run reported ({error}); running the local checks" in out
        assert f"checks on {SPRINT} at {pinned[:7]}: test=0" in out.splitlines()
        assert marker.exists() and _source(layer)["path"] == "local"
        return
    assert code == 1, out
    assert "promotion:ci-required" in out and f"no workflow run reported ({error})" in out
    assert not marker.exists()


def _files_with(root: Path, text: str) -> list[str]:
    return [str(path) for path in root.rglob("*") if path.is_file()
            and text.encode() in path.read_bytes()]


def test_token_is_never_logged(make_layer, app_repo, tmp_path, monkeypatch):
    fake = FakeGitHubActions(rule=_green)
    layer, _marker = _setup(make_layer, app_repo, tmp_path, monkeypatch, fake)
    monkeypatch.setenv("GITHUB_TOKEN", TOKEN)
    code, out = promote(layer, "sprint", "main")
    assert code == 75, out
    assert _source(layer)["path"] == "ci"
    assert fake.headers and all(h.get("Authorization") == f"Bearer {TOKEN}" for h in fake.headers)
    pid = open_id(layer)
    assert TOKEN not in out
    assert _files_with(layer / "agents" / pid, TOKEN) == []
    assert _files_with(layer / "artefacts" / pid, TOKEN) == []


def test_token_from_the_layer_env_file_is_used(make_layer, app_repo, tmp_path, monkeypatch):
    fake = FakeGitHubActions(rule=_green)
    layer, _marker = _setup(make_layer, app_repo, tmp_path, monkeypatch, fake)
    (layer / "local.env").write_text(f"GH_TOKEN={TOKEN}\n", encoding="utf-8")
    code, out = promote(layer, "sprint", "main")
    assert code == 75, out
    assert all(h.get("Authorization") == f"Bearer {TOKEN}" for h in fake.headers) and TOKEN not in out
    assert _files_with(layer / "agents" / open_id(layer), TOKEN) == []


def test_no_token_takes_the_ci_path_unauthenticated(make_layer, app_repo, tmp_path, monkeypatch):
    fake = FakeGitHubActions(rule=_green)
    layer, _marker = _setup(make_layer, app_repo, tmp_path, monkeypatch, fake)
    code, out = promote(layer, "sprint", "main")
    assert code == 75, out
    assert _source(layer)["path"] == "ci"
    assert len(fake.headers) == 2 and all("Authorization" not in h for h in fake.headers)


def test_checks_local_never_asks_the_forge(make_layer, app_repo, tmp_path, monkeypatch):
    fake = FakeGitHubActions(rule=_green)
    layer, marker = _setup(make_layer, app_repo, tmp_path, monkeypatch, fake)
    pinned = _pinned(app_repo)
    code, out = promote(layer, "sprint", "main", "--checks", "local")
    assert code == 75, out
    assert fake.calls == []
    assert [line for line in out.splitlines() if line.startswith("checks on ")] == [
        f"checks on {SPRINT} at {pinned[:7]}: test=0"]
    assert "forge CI" not in out
    assert _source(layer) == {"path": "local", "mode": "local", "commit": pinned}
    assert marker.exists() and "Check evidence" not in _summary(layer)


def test_dry_run_looks_the_ci_up_too(make_layer, app_repo, tmp_path, monkeypatch):
    fake = FakeGitHubActions(rule=_green)
    layer, marker = _setup(make_layer, app_repo, tmp_path, monkeypatch, fake)
    pinned, before = _pinned(app_repo), refs(app_repo)
    code, out = promote(layer, "sprint", "main", "--dry-run")
    assert code == 0, out
    assert "forge CI passed (run 101; 2 jobs); smoke: al check=0, test=0" in out
    assert fake.queried == [pinned] and not marker.exists() and refs(app_repo) == before


def test_env_default_and_saved_mode(make_layer, app_repo, tmp_path, monkeypatch):
    rule = {"runs": _red}
    fake = FakeGitHubActions(rule=lambda sha: rule["runs"](sha))
    layer, marker = _setup(make_layer, app_repo, tmp_path, monkeypatch, fake)
    monkeypatch.setenv("AL_PROMOTE_CHECKS", "nope")
    code, out = promote(layer, "sprint", "main")
    assert code == 1, out
    assert "AL_PROMOTE_CHECKS is 'nope'; it is one of ci-or-local, ci-required, local" in out
    assert not (layer / "agents" / "promotions" / "sprint-main.json").exists() and fake.calls == []

    monkeypatch.setenv("AL_PROMOTE_CHECKS", "ci-required")  # the environment is the default of a new promotion
    code, out = promote(layer, "sprint", "main")
    assert code == 1 and "promotion:ci-required" in out and "tools (3.12) (run 101)=failure" in out, out
    pid = open_id(layer)
    assert state_of(layer, pid)["definition"]["promotion"]["checks"] == "ci-required"
    assert not marker.exists()

    monkeypatch.delenv("AL_PROMOTE_CHECKS")  # continued without the option: the saved mode still refuses
    code, out = promote(layer, "sprint", "main")
    assert code == 1 and "promotion:ci-required" in out, out
    asked = len(fake.calls)

    code, out = promote(layer, "sprint", "main", "--checks", "local")  # an explicit option replaces the saved one
    assert code == 75, out
    assert len(fake.calls) == asked and marker.exists()
    assert state_of(layer, pid)["definition"]["promotion"]["checks"] == "local"
    assert state_of(layer, pid)["promotion"]["checks_source"]["mode"] == "local"

    monkeypatch.setenv("AL_PROMOTE_CHECKS", "ci-required")  # opened with local, continued without the option
    code, out = promote(layer, "sprint", "main")
    assert code == 75, out
    assert len(fake.calls) == asked
    assert state_of(layer, pid)["definition"]["promotion"]["checks"] == "local"


def test_closed_promotion_records_the_ci_path(make_layer, app_repo, tmp_path, monkeypatch):
    fake = FakeGitHubActions(rule=_green)
    layer, marker = _setup(make_layer, app_repo, tmp_path, monkeypatch, fake)
    pinned = _pinned(app_repo)
    code, out = promote(layer, "sprint", "main")
    assert code == 75, out  # the approval gate still waits
    pid = open_id(layer)
    assert decide(layer, "sprint", "main", "approve", "--by", "Ada Example")[0] == 0
    code, out = promote(layer, "sprint", "main")
    assert code == 0, out
    record = json.loads((layer / "promotions" / pid / "promotion.json").read_text(encoding="utf-8"))
    assert record["checks"] == {
        "path": "ci", "mode": "ci-or-local", "commit": pinned,
        "runs": [{"id": 101, "name": "CI", "event": "push", "conclusion": "success",
                  "url": "https://github.com/acme/webshop/actions/runs/101"}],
        "jobs": [{"name": "runtime", "conclusion": "success", "run": 101},
                 {"name": "tools (3.12)", "conclusion": "success", "run": 101}]}
    main = git(app_repo, "rev-parse", "refs/heads/main")
    assert pinned in git(app_repo, "rev-list", main).split()
    assert record["approvals"][0]["by"] == "Ada Example"
    assert fake.queried == [pinned] and not marker.exists()


def test_refused_change_reruns_the_local_checks(make_layer, app_repo, tmp_path, monkeypatch):
    fake = FakeGitHubActions(rule=_green)
    layer, marker = _setup(make_layer, app_repo, tmp_path, monkeypatch, fake)
    pinned = _pinned(app_repo)
    assert promote(layer, "sprint", "main")[0] == 75
    pid = open_id(layer)
    assert _source(layer)["path"] == "ci" and not marker.exists()
    assert decide(layer, "sprint", "main", "refuse", "ce000002", "--then", "revert", "--by", "Ada Example",
                  "--comment", "not this sprint")[0] == 0
    assert decide(layer, "sprint", "main", "approve", "--by", "Ada Example")[0] == 0
    code, out = promote(layer, "sprint", "main")
    assert code == 0, out
    assert marker.exists()  # the full form ran on the reverted head
    assert fake.queried == [pinned]  # the forge was not asked about the new commit
    record = json.loads((layer / "promotions" / pid / "promotion.json").read_text(encoding="utf-8"))
    source = state_of(layer, pid)["promotion"]["checks_source"]
    assert source["path"] == "local" and source["after"] == "revert of ce000002"
    change = next(c for c in state_of(layer, pid)["promotion"]["changes"] if c["id"] == "ce000002")
    assert source["commit"] != pinned and source["commit"] == change["revert"]
    assert record["checks"]["path"] == "local" and record["checks"]["after"] == "revert of ce000002"
    summary = (layer / "artefacts" / pid / "pack" / "summary.md").read_text(encoding="utf-8")
    assert f"Check evidence: local checks on `{source['commit'][:12]}` (after the revert of ce000002)." in summary
