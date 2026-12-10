"""An agent that commits inside the run's container: it has the fixed identity, the one error line git
prints there is harmless, the host publishes the commit, and the prompt says that all of this is expected."""
from __future__ import annotations

import contextlib
import dataclasses
import os
import re
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from adw_modules import agents, envs, gitsafe, steps
from adw_modules.agents import run_agent
from adw_modules.ir import load
from adw_modules.state import ADWState

ADW_ID = "5a5a00c1"
ADW = "adw <adw@localhost>"
IDENTITY_FORMAT = "--format=%an <%ae>|%cn <%ce>"
NOTE_HEADING = "## Committing in this sandbox"
RULE_HEADING = "## This step ends when your turn ends"
IDENTITY_VARIABLES = ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL")
INSIDE = SimpleNamespace(agent_inside=True)

needs_file_modes = pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file modes: the read-only shared "
                                                                 ".git cannot be imitated")


@pytest.fixture
def sandbox(make_layer, monkeypatch, tmp_path):
    """A sandboxed run as the host sets it up (podman faked): worktree, admin dir, quarantine."""
    layer = load(make_layer({"environments": [
        {"id": "wt", "kind": "worktree", "dir": "trees", "copyFiles": [], "portBase": 24700, "portsPerRun": 0,
         "keep": "always", "status": "stable"},
        {"id": "box", "kind": "podman", "agentInside": False, "baseImage": "debian", "cpus": "2", "memory": "4g",
         "network": "none", "packages": [], "setup": [], "status": "stable", "scope": "run", "caches": [],
         "credentials": []}]}))
    real_run = envs.subprocess.run
    monkeypatch.setattr(envs.subprocess, "run", lambda argv, **kw: SimpleNamespace(returncode=0, stdout="", stderr="")
                        if argv[0] == "podman" else real_run(argv, **kw))
    state = ADWState(ADW_ID, "test", prompt="sandboxed commit", klass="bug")
    stack = envs.build(layer, state, ["wt", "box"])
    stack.setup()
    sb = stack.sandbox
    gitsafe.run(sb, ["status", "--porcelain"], "test")            # untampered: fine
    home = tmp_path / "container-home"
    home.mkdir()
    sb.test_home = home
    return sb, stack


def container_env(sb) -> dict[str, str]:
    """What git sees in the container: the quarantine variables and no identity anywhere."""
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    env.update(GIT_OBJECT_DIRECTORY=str(sb.quarantine), GIT_ALTERNATE_OBJECT_DIRECTORIES=str(sb.app_git / "objects"),
               GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", HOME=str(sb.test_home), LC_ALL="C")
    return env


@contextlib.contextmanager
def read_only_common(sb):
    """The shared .git as the container mounts it: itself, packed-refs and config read-only; refs,
    logs, the admin dir and the quarantine stay writable."""
    app = sb.app_git.parent
    subprocess.run(["git", "-C", str(app), "pack-refs", "--all"], check=True, capture_output=True, text=True,
                   timeout=30)
    paths = [sb.app_git, sb.app_git / "packed-refs", sb.app_git / "config"]
    modes = {path: path.stat().st_mode for path in paths}
    try:
        for path, mode in modes.items():
            path.chmod(mode & ~0o222)
        yield
    finally:
        for path, mode in modes.items():
            path.chmod(mode)


def git(sb, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=sb.worktree, env=env or container_env(sb), capture_output=True,
                          text=True, timeout=60, check=False)


def stage(sb, name: str = "fix.txt") -> None:
    (sb.worktree / name).write_text(f"{name}\n", encoding="utf-8")
    added = git(sb, "add", name)
    assert added.returncode == 0, added.stderr


def agent_commit(sb, name: str = "fix.txt") -> subprocess.CompletedProcess:
    """`git commit` the way an agent inside the container runs it: through agents.agent_argv."""
    stage(sb, name)
    return subprocess.run([*agents.agent_argv(INSIDE, ["git", "commit", "-m", "bug: x"])], cwd=sb.worktree,
                          env=container_env(sb), capture_output=True, text=True, timeout=60, check=False)


def error_lines(stderr: str) -> list[str]:
    return [line for line in stderr.splitlines() if line.startswith(("error:", "fatal:"))]


@needs_file_modes
def test_agent_style_commit_in_the_sandbox_succeeds_first_time_as_adw(sandbox):
    sb, _stack = sandbox
    with read_only_common(sb):
        # the setup has no identity of its own: the same commit without agent_argv is refused
        stage(sb, "bare.txt")
        bare = git(sb, "commit", "-m", "bug: x")
        assert bare.returncode != 0
        assert "Please tell me who you are" in bare.stderr or "unable to auto-detect" in bare.stderr
        before = git(sb, "rev-parse", "HEAD").stdout.strip()

        done = agent_commit(sb)
        assert done.returncode == 0, done.stderr
        for refusal in ("Please tell me who you are", "unable to auto-detect", "fatal:"):
            assert refusal not in done.stderr
        assert git(sb, "rev-parse", "HEAD").stdout.strip() != before
        assert git(sb, "log", "-1", IDENTITY_FORMAT).stdout.strip() == f"{ADW}|{ADW}"
        assert re.fullmatch(r"[0-9a-f]{40}([0-9a-f]{24})?", (sb.admin / "HEAD").read_text().strip())  # still detached
    gitsafe.verify(sb)


@needs_file_modes
def test_the_packed_refs_lock_line_comes_from_the_auto_merge_cleanup_and_is_harmless(sandbox):
    sb, _stack = sandbox
    with read_only_common(sb):
        before = git(sb, "rev-parse", "HEAD").stdout.strip()
        done = agent_commit(sb)
        printed = error_lines(done.stderr)
        assert all("packed-refs.lock" in line for line in printed), printed   # none at all with an older git
        assert done.returncode == 0, done.stderr
        head = git(sb, "rev-parse", "HEAD").stdout.strip()
        assert head and head != before
        assert git(sb, "cat-file", "-e", head).returncode == 0
        assert (sb.quarantine / head[:2] / head[2:]).is_file()               # in the run's own object store
        # the same deletion alone: this is what git commit does after it has moved HEAD
        deletion = git(sb, "update-ref", "-d", "--no-deref", "AUTO_MERGE")
        if printed:
            assert deletion.returncode != 0
            assert any("packed-refs.lock" in line for line in deletion.stderr.splitlines()), deletion.stderr
    assert "packed-refs.lock" in agents.SANDBOXED_COMMIT_NOTE


@needs_file_modes
def test_host_publishes_the_sandboxed_commit_on_the_run_branch_with_identity_unchanged(sandbox):
    sb, _stack = sandbox
    with read_only_common(sb):
        done = agent_commit(sb)
        assert done.returncode == 0, done.stderr
        head = git(sb, "rev-parse", "HEAD").stdout.strip()
    branch = f"bug/{ADW_ID}-sandboxed-commit"
    assert envs.publish_run_branch(sb, branch, ADW_ID, "ship") == head
    app = str(sb.app_git.parent)

    def in_app(*args: str) -> str:
        return subprocess.run(["git", "-C", app, *args], capture_output=True, text=True, timeout=60,
                              check=True).stdout.strip()

    assert in_app("rev-parse", f"refs/heads/{branch}") == head
    assert in_app("log", "-1", IDENTITY_FORMAT, branch) == f"{ADW}|{ADW}"


def test_only_an_agent_inside_the_container_gets_the_identity(make_layer, monkeypatch):
    assert agents.SANDBOX_IDENTITY == ("GIT_AUTHOR_NAME=adw", "GIT_AUTHOR_EMAIL=adw@localhost",
                                       "GIT_COMMITTER_NAME=adw", "GIT_COMMITTER_EMAIL=adw@localhost")
    assert agents.agent_argv(INSIDE, ["x", "y"]) == ["env", *agents.SANDBOX_IDENTITY, "x", "y"]
    assert agents.agent_argv(SimpleNamespace(agent_inside=False), ["x", "y"]) == ["x", "y"]
    assert agents.agent_argv(object(), ["x", "y"]) == ["x", "y"]

    # through the real call path: a custom agent that prints the identity it was started with
    for name in IDENTITY_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    show = ('cat > /dev/null; '
            'printf %s "$GIT_AUTHOR_NAME <$GIT_AUTHOR_EMAIL> $GIT_COMMITTER_NAME <$GIT_COMMITTER_EMAIL>"')
    layer = load(make_layer({
        "commands": [{"name": "text", "template": "text", "modelSet": "base", "output": "text"}],
        "agents": [{"id": "mock-agent", "kind": "custom", "status": "stable", "command": show, "modelBase": "",
                    "modelHeavy": "", "timeout": 30}],
        "adws": [{"name": "demo", "agent": "mock-agent", "environment": ["worktree"]}],
        "environments": [{"id": "worktree", "kind": "worktree", "portsPerRun": 0}]}))
    run_state = ADWState("a1b2c3d4", "demo", prompt="Add feature")
    stack = envs.build(layer, run_state, ["worktree"])
    stack.setup()
    assert run_agent(layer, run_state, "text", "text", [], "base", stack) == " <>  <>"   # unsandboxed: unchanged
    monkeypatch.setattr(envs.EnvStack, "agent_inside", property(lambda self: True))
    monkeypatch.setattr(envs.EnvStack, "wrap_agent", lambda self, argv: list(argv))
    assert run_agent(layer, run_state, "inside", "text", [], "base", stack) == f"{ADW} {ADW}"


def test_commit_prompt_explains_the_sandbox_only_for_an_agent_inside_the_container(make_layer, monkeypatch):
    layer = load(make_layer({
        "commands": [{"name": "commit", "template": "commit", "modelSet": "base", "output": "text"},
                     {"name": "land", "template": "land", "modelSet": "base", "output": "text", "mayCommit": True},
                     {"name": "text", "template": "text", "modelSet": "base", "output": "text"}],
        "adws": [{"name": "demo", "agent": "mock-agent", "environment": ["worktree"]}],
        "environments": [{"id": "worktree", "kind": "worktree", "portsPerRun": 0}]}))
    run_state = ADWState("a1b2c3d4", "demo", prompt="Add feature")
    stack = envs.build(layer, run_state, ["worktree"])
    stack.setup()
    run_state.dry_run = True
    names = ("commit", "land", "text")

    def written(step: str) -> str:
        return (layer.layer_dir / "agents" / run_state.adw_id / step / "prompt.md").read_text(encoding="utf-8")

    # unsandboxed: byte for byte what it was
    for name in names:
        run_agent(layer, run_state, name, name, [], "base", stack)
        rendered = agents._render_prompt(layer, run_state, name, layer.command(name), [])
        assert written(name) == agents.with_rules(rendered), name
        assert written(name) == agents.NO_BACKGROUND_RULE + "\n" + rendered, name
        assert NOTE_HEADING not in written(name), name

    monkeypatch.setattr(envs.EnvStack, "agent_inside", property(lambda self: True))
    for name in names:
        run_agent(layer, run_state, f"{name}-inside", name, [], "base", stack)
    for name in ("commit", "land"):
        prompt = written(f"{name}-inside")
        assert prompt.count(NOTE_HEADING) == 1, name
        assert prompt.index(RULE_HEADING) < prompt.index(NOTE_HEADING) < prompt.index(f"# {name}\n"), name
        for told in ("packed-refs.lock", "detached", "creates the run's branch", "git update-ref", "checkout -b",
                     ADW):
            assert told in prompt, (name, told)
        rendered = agents._render_prompt(layer, run_state, name, layer.command(name), [])
        assert prompt == agents.NO_BACKGROUND_RULE + "\n" + agents.SANDBOXED_COMMIT_NOTE + "\n" + rendered, name
    assert NOTE_HEADING not in written("text-inside")
    assert written("text-inside") == written("text")


def host_env() -> dict[str, str]:
    """Host git in the app: no GIT_* variable (the suite may itself run inside a sandboxed run)."""
    return {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}


def host_git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(cwd), *args], env=host_env(), capture_output=True, text=True,
                          timeout=60, check=False)


def bare_remote_ahead(app: Path, where: Path) -> Path:
    """A bare clone of the app with one more commit on main."""
    bare = where / "remote.git"
    assert host_git(where, "clone", "-q", "--bare", str(app), str(bare)).returncode == 0
    tree = host_git(bare, "rev-parse", "main^{tree}").stdout.strip()
    made = subprocess.run(["git", "-C", str(bare), "-c", "user.name=t", "-c", "user.email=t@t", "commit-tree", tree,
                           "-p", "main", "-m", "upstream"], env=host_env(), capture_output=True, text=True,
                          timeout=60, check=True).stdout.strip()
    assert host_git(bare, "update-ref", "refs/heads/main", made).returncode == 0
    return bare


BUILD = {"name": "build", "kind": "script"}


def test_a_sandboxed_step_that_commits_leaves_the_host_repository_connected(sandbox, monkeypatch, tmp_path):
    sb, stack = sandbox
    app = sb.app_git.parent
    bare = bare_remote_ahead(app, tmp_path)
    base = git(sb, "rev-parse", "HEAD").stdout.strip()

    def committing(layer, state, adw, step, env_stack):
        done = agent_commit(sb)
        assert done.returncode == 0, done.stderr

    monkeypatch.setattr(steps, "_execute_step", committing)
    steps.run_step(stack.layer, stack.state, {"steps": [BUILD]}, BUILD, stack)

    head = git(sb, "rev-parse", "HEAD").stdout.strip()
    assert head and head != base
    assert host_git(app, "cat-file", "-e", head).returncode == 0
    fetched = host_git(app, "fetch", str(bare), "main")
    assert fetched.returncode == 0, fetched.stderr
    checked = host_git(app, "fsck", "--connectivity-only")
    assert checked.returncode == 0, checked.stdout + checked.stderr
    gitsafe.verify(sb)
    assert git(sb, "cat-file", "-e", head).returncode == 0
    assert (sb.quarantine / head[:2] / head[2:]).is_file()                       # still in the quarantine too
    assert re.fullmatch(r"[0-9a-f]{40}([0-9a-f]{24})?", (sb.admin / "HEAD").read_text().strip())  # still detached


def test_import_after_a_step_runs_only_for_new_commits_through_gitsafe(sandbox, monkeypatch):
    sb, stack = sandbox
    real_import = gitsafe.import_objects
    calls: list[str] = []

    def spy(sandbox_, commit, step):
        calls.append(commit)
        return real_import(sandbox_, commit, step)

    monkeypatch.setattr(gitsafe, "import_objects", spy)

    def committing(layer, state, adw, step, env_stack):
        done = agent_commit(sb)
        assert done.returncode == 0, done.stderr

    monkeypatch.setattr(steps, "_execute_step", committing)
    steps.run_step(stack.layer, stack.state, {"steps": [BUILD]}, BUILD, stack)
    head = git(sb, "rev-parse", "HEAD").stdout.strip()
    assert calls == [head]

    monkeypatch.setattr(steps, "_execute_step", lambda layer, state, adw, step, env_stack: None)
    idle = {"name": "test", "kind": "script"}
    steps.run_step(stack.layer, stack.state, {"steps": [BUILD, idle]}, idle, stack)
    assert calls == [head]


def test_an_unsandboxed_step_never_imports(make_layer, monkeypatch):
    layer = load(make_layer())
    run_state = ADWState("a1b2c3d4", "demo", prompt="plain run", klass="bug")
    stack = envs.build(layer, run_state, ["worktree"])
    stack.setup()
    assert stack.sandbox is None

    def refuse(*args, **kwargs):
        raise AssertionError("gitsafe used for an unsandboxed run")

    for name in ("run", "run_app", "import_objects"):
        monkeypatch.setattr(gitsafe, name, refuse)

    def committing(layer_, state, adw, step, env_stack):
        tree = Path(env_stack.cwd)
        (tree / "plain.txt").write_text("plain\n", encoding="utf-8")
        for args in (["add", "plain.txt"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "plain"]):
            done = host_git(tree, *args)
            assert done.returncode == 0, done.stderr

    monkeypatch.setattr(steps, "_execute_step", committing)
    steps.run_step(layer, run_state, {"steps": [BUILD]}, BUILD, stack)
    assert run_state.step_record("build", "script").get("status") == "passed"


def connected(app: Path, where: Path) -> tuple[subprocess.CompletedProcess, subprocess.CompletedProcess]:
    """Host `git fetch` of a remote one commit ahead and `git fsck --connectivity-only`, in the app."""
    where.mkdir(parents=True, exist_ok=True)
    bare = bare_remote_ahead(app, where)
    return host_git(app, "fetch", str(bare), "main"), host_git(app, "fsck", "--connectivity-only")


def merge_in_sandbox(sb) -> str:
    """A merge commit made through gitsafe in the run's worktree, as freshen's or deliver's merge is:
    it lands only in the quarantine. Returns the new HEAD."""
    app = sb.app_git.parent
    blob = subprocess.run(["git", "-C", str(app), "hash-object", "-w", "--stdin"], input="side\n", env=host_env(),
                          capture_output=True, text=True, timeout=60, check=True).stdout.strip()
    base_tree = host_git(app, "rev-parse", "main^{tree}").stdout.strip()
    listing = host_git(app, "ls-tree", base_tree).stdout
    tree = subprocess.run(["git", "-C", str(app), "mktree"], input=f"{listing}100644 blob {blob}\tside-change.txt\n",
                          env=host_env(), capture_output=True, text=True, timeout=60, check=True).stdout.strip()
    side = subprocess.run(["git", "-C", str(app), "-c", "user.name=t", "-c", "user.email=t@t", "commit-tree", tree,
                           "-p", "main", "-m", "side change"], env=host_env(), capture_output=True, text=True,
                          timeout=60, check=True).stdout.strip()
    assert host_git(app, "update-ref", "refs/heads/side-change", side).returncode == 0
    gitsafe.run(sb, ["-c", "user.name=adw", "-c", "user.email=adw@localhost", "merge", "--no-ff", "-m",
                     "merge side-change", "refs/heads/side-change"], "test")
    head = git(sb, "rev-parse", "HEAD").stdout.strip()
    assert git(sb, "rev-parse", "HEAD^2").stdout.strip() == side
    return head


def assert_connected(results: tuple[subprocess.CompletedProcess, subprocess.CompletedProcess]) -> None:
    fetched, checked = results
    assert fetched.returncode == 0, fetched.stderr
    assert checked.returncode == 0, checked.stdout + checked.stderr


def test_a_freshen_merge_is_imported_before_the_next_step_runs(sandbox, monkeypatch, tmp_path):
    from adw_modules import evidence, freshen, proofplan

    sb, stack = sandbox
    app = sb.app_git.parent
    review = {"name": "review", "kind": "review"}
    merged: list[str] = []
    seen: list[tuple] = []
    monkeypatch.setattr(steps, "_review_kind", lambda layer, adw: "auto")
    monkeypatch.setattr(freshen, "behind", lambda layer, state, stack_: 1)
    monkeypatch.setattr(freshen, "run", lambda layer, state, adw, stack_, when: merged.append(merge_in_sandbox(sb)))
    monkeypatch.setattr(proofplan, "has_table", lambda state: False)
    monkeypatch.setattr(evidence, "prepare_context", lambda *args, **kwargs: None)
    monkeypatch.setattr(steps, "_execute_step",
                        lambda layer, state, adw, step, env_stack: seen.append(connected(app, tmp_path / "during")))

    steps.run_step(stack.layer, stack.state, {"steps": [review]}, review, stack)

    assert len(merged) == 1 and len(seen) == 1
    assert_connected(seen[0])
    assert host_git(app, "cat-file", "-e", merged[0]).returncode == 0
    assert stack.state.step_record("freshen-review", "freshen").get("status") == "passed"


def test_a_deliver_merge_that_hands_the_run_to_a_person_leaves_the_host_repository_connected(sandbox, monkeypatch,
                                                                                            tmp_path):
    from adw_modules import delivery
    from adw_modules.errors import StepFailed

    sb, stack = sandbox
    app = sb.app_git.parent
    # the layer is frozen: the run's stack carries one with a delivery target
    stack.layer = dataclasses.replace(stack.layer, delivery={"stage": "integration", "branch": "main"})
    reason = "delivery:conflict: handed to a person"
    merged: list[str] = []

    def before_ship(layer, state, adw, step, env_stack):
        merged.append(merge_in_sandbox(sb))
        raise StepFailed("deliver", reason)

    monkeypatch.setattr(delivery, "before_ship", before_ship)
    ship = {"name": "ship", "kind": "ship"}
    with pytest.raises(StepFailed) as raised:
        steps.run_step(stack.layer, stack.state, {"steps": [ship]}, ship, stack)
    assert raised.value.reason == reason

    assert_connected(connected(app, tmp_path / "after"))
    assert host_git(app, "cat-file", "-e", merged[0]).returncode == 0
    record = stack.state.step_record("deliver", "deliver")
    assert record.get("status") == "failed"
    assert reason in record.get("detail", "")
    assert re.fullmatch(r"[0-9a-f]{40}([0-9a-f]{24})?", (sb.admin / "HEAD").read_text().strip())  # still detached
    gitsafe.verify(sb)


def test_a_step_that_commits_then_fails_leaves_the_host_repository_connected(sandbox, monkeypatch, tmp_path):
    from adw_modules.errors import StepFailed

    sb, stack = sandbox
    app = sb.app_git.parent
    reason = "agent failed after committing"

    def committing_then_failing(layer, state, adw, step, env_stack):
        done = agent_commit(sb)
        assert done.returncode == 0, done.stderr
        raise StepFailed("build", reason)

    monkeypatch.setattr(steps, "_execute_step", committing_then_failing)
    with pytest.raises(StepFailed) as raised:
        steps.run_step(stack.layer, stack.state, {"steps": [BUILD]}, BUILD, stack)
    assert raised.value.reason == reason
    record = stack.state.step_record("build", "script")
    assert record.get("status") == "failed"
    assert reason in record.get("detail", "")

    head = git(sb, "rev-parse", "HEAD").stdout.strip()
    assert host_git(app, "cat-file", "-e", head).returncode == 0
    assert_connected(connected(app, tmp_path / "after"))


def test_a_failed_import_after_a_failed_step_does_not_hide_the_step_error(sandbox, monkeypatch):
    from adw_modules.errors import StepFailed

    sb, stack = sandbox

    def committing_then_failing(layer, state, adw, step, env_stack):
        done = agent_commit(sb)
        assert done.returncode == 0, done.stderr
        raise StepFailed("build", "original")

    def broken_import(sandbox_, commit, step):
        raise StepFailed("build", "import broke")

    monkeypatch.setattr(steps, "_execute_step", committing_then_failing)
    monkeypatch.setattr(gitsafe, "import_objects", broken_import)
    with pytest.raises(StepFailed) as raised:
        steps.run_step(stack.layer, stack.state, {"steps": [BUILD]}, BUILD, stack)
    assert raised.value.reason == "original"
    record = stack.state.step_record("build", "script")
    assert record.get("status") == "failed"
    assert "original" in record.get("detail", "")
    assert "import broke" not in record.get("detail", "")


def test_removing_a_run_leaves_no_alternate_and_no_unreachable_head(sandbox, monkeypatch, tmp_path):
    sb, stack = sandbox
    app = sb.app_git.parent

    def committing(layer, state, adw, step, env_stack):
        done = agent_commit(sb)
        assert done.returncode == 0, done.stderr

    monkeypatch.setattr(steps, "_execute_step", committing)
    steps.run_step(stack.layer, stack.state, {"steps": [BUILD]}, BUILD, stack)
    head = git(sb, "rev-parse", "HEAD").stdout.strip()
    worktree, admin, quarantine = Path(sb.worktree), Path(sb.admin), Path(sb.quarantine)

    branch = f"bug/{ADW_ID}-sandboxed-commit"
    stack.state.branch = branch
    stack.worktree_option["keep"] = "never"
    stack.teardown(success=True)

    assert not worktree.exists()
    assert not admin.exists()
    assert not quarantine.exists()
    assert not (sb.app_git / "objects" / "info" / "alternates").exists()
    listed = host_git(app, "worktree", "list", "--porcelain").stdout
    assert str(worktree) not in listed
    assert_connected(connected(app, tmp_path / "after"))
    assert host_git(app, "rev-parse", f"refs/heads/{branch}").stdout.strip() == head
