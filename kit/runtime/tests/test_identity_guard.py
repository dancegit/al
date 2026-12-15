"""The identity guard at every place a run pushes: a commit whose author or committer email is outside
the allowlist is refused before the push runs, naming the commit and the field and never the email.
Git is real; every push is recorded by a double, so no test pushes."""
from __future__ import annotations

import ast
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from adw_modules import delivery, gitsafe, identity_guard, privacy, promotion, ship
from adw_modules import state as state_module
from adw_modules.errors import LayerError, StepFailed

RUN = "5ca70002"
OUTSIDE = "someone@personal.example.com"
NOREPLY = "12345+fixture@users.noreply.github.com"
PRIVACY = Path(privacy.__file__)


@pytest.fixture(autouse=True)
def fixture_push_identities():
    """Overrides conftest's test-only allowlist: the shipped identity_guard.DEFAULT applies here."""


def _git(repo: Path, *args: str, env: dict[str, str] | None = None) -> str:
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=30,
                            env={**os.environ, **(env or {})})
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def _commit(repo: Path, name: str, author: str, committer: str) -> str:
    """A commit with exactly these emails (the environment overrides any ambient GIT_*_EMAIL)."""
    (repo / f"{name}.txt").write_text(f"{name}\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", name, env={"GIT_AUTHOR_NAME": "Fixture", "GIT_AUTHOR_EMAIL": author,
                                                "GIT_COMMITTER_NAME": "Fixture", "GIT_COMMITTER_EMAIL": committer})
    return _git(repo, "rev-parse", "HEAD")


def _app(tmp_path: Path) -> Path:
    """An application whose `main` the remote `origin` holds, recorded as after a fetch."""
    app = tmp_path / "app"
    app.mkdir()
    _git(app, "init", "-q", "-b", "main")
    _commit(app, "initial", "adw@localhost", "adw@localhost")
    _git(app, "remote", "add", "origin", str(tmp_path / "origin.git"))
    _git(app, "update-ref", "refs/remotes/origin/main", "refs/heads/main")
    return app


def _layer(app: Path, tmp_path: Path, **forge) -> SimpleNamespace:
    return SimpleNamespace(ir={"forge": {"kind": "none", "remote": "origin", **forge}}, app_root=app,
                           layer_dir=tmp_path / "layer", default_branch="main")


def _state() -> state_module.ADWState:
    return state_module.ADWState(adw_id=RUN, adw="demo")


def _completed(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args, 0, "", "")


def _push_at(site: str, app: Path, tmp_path: Path, monkeypatch, layer=None) -> list[list[str]]:
    """Run the push of `site` for the commits on `sprint` (stage) or for its head (the others); returns
    the pushes that were reached."""
    layer = layer or _layer(app, tmp_path)
    state = _state()
    pushes: list[list[str]] = []
    head = _git(app, "rev-parse", "refs/heads/sprint")

    def app_git(args, step, check=False):
        if "push" in args:
            pushes.append(list(args))
            return _completed(args)
        result = subprocess.run(["git", "-C", str(app), *args], capture_output=True, text=True, timeout=30)
        if check:
            assert result.returncode == 0, result.stderr
        return result

    if site == "stage":
        real = delivery._git

        def recording(repo, args, **kwargs):
            if args[:1] == ["push"]:
                pushes.append(list(args))
                return _completed(args)
            return real(repo, args, **kwargs)

        monkeypatch.setattr(delivery, "_git", recording)
        state.delivery = {"branch": "sprint", "head": head}
        delivery._push_stage(layer, state, "origin")
        return pushes
    run = SimpleNamespace(layer=layer, state=state, p=state.promotion, promo={}, pid=RUN, dry=False, sandbox=None,
                          say=print, app_git=app_git, git=app_git)
    if site == "sandboxed":
        run.sandbox = object()
        monkeypatch.setattr(gitsafe, "import_objects", lambda sb, commit, step: _git(app, "rev-parse", commit))
        monkeypatch.setattr(gitsafe, "run_app", lambda sb, args, step, check=True: pushes.append(list(args)) or _completed(args))
        promotion._publish_ref(run, "main", head, "", "publish")
    elif site == "promotion":
        promotion._publish_ref(run, "main", head, "", "publish")
    elif site == "tag":
        monkeypatch.setattr(promotion, "_filled_tag", lambda run, version: "v1.2.3")
        state.promotion["result"] = head
        promotion._tag(run)
    else:
        raise AssertionError(site)
    return pushes


SITES = ("stage", "sandboxed", "promotion", "tag")


@pytest.mark.parametrize("site", SITES)
@pytest.mark.parametrize("field", ("author", "committer"))
def test_outside_identity_is_refused_at_every_push_site(field, site, tmp_path, monkeypatch):
    app = _app(tmp_path)
    _git(app, "checkout", "-q", "-b", "sprint")
    emails = {"author": "adw@localhost", "committer": "adw@localhost", field: OUTSIDE}
    commit = _commit(app, "personal", emails["author"], emails["committer"])
    pushes: list[list[str]] = []
    with pytest.raises(StepFailed) as raised:
        pushes = _push_at(site, app, tmp_path, monkeypatch)
    assert raised.value.step == "identity-guard"
    reason = raised.value.reason
    assert f"commit {commit[:12]} has" in reason and f"{field} email" in reason and "outside the allowlist" in reason
    other = "committer" if field == "author" else "author"
    assert f"{other} email" not in reason
    assert OUTSIDE not in str(raised.value) and "example.com" not in str(raised.value)
    assert pushes == []
    if site == "tag":
        assert _git(app, "tag", "--list") == "v1.2.3", "the tag was made; only its push was refused"


@pytest.mark.parametrize("site", SITES)
def test_allowed_identities_pass_at_every_push_site(site, tmp_path, monkeypatch):
    app = _app(tmp_path)
    _git(app, "checkout", "-q", "-b", "sprint")
    _commit(app, "one", "adw@localhost", NOREPLY)
    _commit(app, "two", "noreply@github.com", "adw@localhost")
    _commit(app, "three", NOREPLY, "noreply@github.com")
    pushes = _push_at(site, app, tmp_path, monkeypatch)
    assert len(pushes) == 1 and "push" in pushes[0]


def test_commits_already_on_the_remote_pass(tmp_path, monkeypatch):
    app = _app(tmp_path)
    _commit(app, "public", OUTSIDE, OUTSIDE)
    _git(app, "update-ref", "refs/remotes/origin/main", "refs/heads/main")     # the remote already holds it
    _git(app, "branch", "sprint", "main")
    assert identity_guard.check_push(app, "origin", ["refs/heads/sprint:refs/heads/sprint"]) == 0
    assert identity_guard.check_push(app, "origin", ["+refs/heads/main:refs/heads/main"]) == 0
    assert len(_push_at("stage", app, tmp_path, monkeypatch)) == 1


def test_a_commit_list_that_fails_refuses_the_push(tmp_path, monkeypatch):
    app = _app(tmp_path)
    with pytest.raises(StepFailed) as raised:
        identity_guard.check_push(app, "origin", ["refs/heads/missing:refs/heads/missing"])
    assert raised.value.step == "identity-guard"
    assert raised.value.reason == "refused: the commits the push adds could not be listed"

    def broken(*args, **kwargs):
        raise OSError("no git")

    monkeypatch.setattr(identity_guard.subprocess, "Popen", broken)
    with pytest.raises(StepFailed) as raised:
        identity_guard.check_push(app, "origin", ["refs/heads/main:refs/heads/main"])
    assert raised.value.reason == "refused: the commits the push adds could not be listed"


def test_a_layer_allowlist_is_respected(tmp_path, monkeypatch):
    app = _app(tmp_path)
    _git(app, "checkout", "-q", "-b", "sprint")
    allowed = _commit(app, "fixture", "fixture@example.com", "fixture@example.com")
    layer = _layer(app, tmp_path, pushIdentities=["^fixture@example\\.com$"])
    privacy.before_push(layer, _state(), "ship", repo=app, remote="origin", commit=allowed, name="sprint")

    refused = _commit(app, "al", "adw@localhost", "adw@localhost")    # a default, but not in this layer's list
    with pytest.raises(StepFailed) as raised:
        privacy.before_push(layer, _state(), "ship", repo=app, remote="origin", commit=refused, name="sprint")
    assert raised.value.step == "identity-guard" and f"commit {refused[:12]} has an author email" in raised.value.reason

    invalid = _layer(app, tmp_path, pushIdentities=["("])
    with pytest.raises(StepFailed) as raised:
        privacy.before_push(invalid, _state(), "ship", repo=app, remote="origin", commit=allowed, name="sprint")
    assert raised.value.reason == "refused: push-identities entry 1 is not a valid regular expression"

    # cycle_start's path: before_push(…, fail=LayerError) raises the caller's error for this refusal too
    with pytest.raises(LayerError) as raised_layer:
        privacy.before_push(layer, None, "cycle", repo=app, remote="origin", commit=refused, name="sprint",
                            fail=LayerError)
    assert str(raised_layer.value).startswith("identity-guard: refused: commit ")


def test_handoff_keeps_the_identity_refusal(tmp_path, monkeypatch):
    app = _app(tmp_path)
    _git(app, "checkout", "-q", "-b", "feature")
    _commit(app, "personal", OUTSIDE, "adw@localhost")
    layer = _layer(app, tmp_path)
    state = _state()
    state.worktree, state.branch = str(app), "feature"
    monkeypatch.setattr(ship, "commit_pending", lambda *args, **kwargs: "")
    monkeypatch.setattr(ship, "_title", lambda *args, **kwargs: "bug: a title")
    monkeypatch.setattr(ship, "handoff_body", lambda *args, **kwargs: "body")
    monkeypatch.setattr(delivery, "_never_commit", lambda *args: [])
    adw = {"steps": [{"name": "build", "kind": "agent"}, {"name": "ship", "kind": "ship"}]}
    env_stack = SimpleNamespace(read_only=False, sandbox=None)
    assert privacy.before_handoff(layer, state, adw, env_stack, StepFailed("build", "it broke")) is False
    skipped = state.ship["handoff_skipped"]
    assert skipped.startswith("identity-guard: refused") and "author email outside the allowlist" in skipped
    assert OUTSIDE not in skipped


def test_every_push_gate_runs_the_identity_guard():
    tree = ast.parse(PRIVACY.read_text(encoding="utf-8"))
    functions = {node.name: node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
    for name in ("before_push", "_gate_run"):
        calls = {node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
                 for node in ast.walk(functions[name]) if isinstance(node, ast.Call)}
        assert "check_push" in calls, f"privacy.{name} does not run the identity guard"
