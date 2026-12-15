"""A check that runs pytest inside a run's podman container: /tmp there is the container's overlay on
the host disk, so the check's one podman call carries PYTEST_ADDOPTS with pytest's own retention
settings (keep the newest base temp, and in it only failing tests' tmp_path). Host checks are
unchanged. podman is faked; nothing here starts a container."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from adw_modules import checkenv, cmdenv, envs, steps
from adw_modules.ir import load
from adw_modules.state import ADWState

ADW_ID = "c4ec0002"


def _podman(id_: str, **extra) -> dict:
    return {"id": id_, "kind": "podman", "agentInside": False, "baseImage": "debian:stable-slim", "cpus": "1",
            "memory": "1g", "network": "slirp", "packages": [], "setup": [], "status": "stable", "scope": "run",
            "caches": [], "credentials": [], "publish": [], "services": [], **extra}


WT = {"id": "wt", "kind": "worktree", "dir": "trees", "copyFiles": [], "portBase": 24990, "portsPerRun": 0,
      "keep": "never", "status": "stable"}


def _check(name: str, cmd: str, in_: str = "") -> dict:
    return {"name": name, "kind": "check", "cmd": cmd, "resolve": "", "retries": 0, "collect": [], "in": in_,
            "maxSkipped": -1, "forbidSkipReason": ""}


def _layer(make_layer, environment=("wt", "box")) -> Path:
    return make_layer({
        "environments": [WT, _podman("box"), _podman("engine", nestedEngine=True)],
        "services": [],
        "agents": [{"id": "mock", "kind": "mock", "scriptDir": "mock", "status": "stable", "timeout": 20}],
        "commands": [{"name": "review", "template": "review", "modelSet": "base", "output": "json"}],
        "codebase": {"commands": [{"name": "test", "run": "pytest -q", "timeout": 10},
                                  {"name": "engine-test", "run": "pytest -q", "timeout": 10}]},
        "reviews": [{"id": "policy", "kind": "auto", "status": "stable", "command": "review", "reviewers": 1,
                     "maxRetries": 0, "artefacts": [], "allowedClasses": ["chore"], "blockProtectedPaths": True,
                     "maxDiffLines": 100, "requireChecks": ["test"], "ship": "merge"}],
        "forge": {"id": "none", "kind": "none", "status": "stable", "remote": ""},
        "adws": [{"name": "demo", "agent": "mock", "review": "policy", "environment": list(environment),
                  "classes": ["chore"], "steps": [
                      _check("test", "test"), _check("engine-test", "engine-test", "engine"),
                      {"name": "review", "kind": "review"}, {"name": "ship", "kind": "ship"}]}]})


@pytest.fixture
def fake_podman(monkeypatch) -> list[list[str]]:
    calls: list[list[str]] = []
    real = subprocess.run

    def run(argv, **kwargs):
        if not argv or argv[0] != "podman":
            return real(argv, **kwargs)
        calls.append(list(argv[1:]))
        return SimpleNamespace(returncode=0, stdout="", stderr="")
    monkeypatch.setattr(subprocess, "run", run)
    return calls


@pytest.fixture(autouse=True)
def _forget_open_stacks():
    checkenv._open.clear()
    yield
    checkenv._open.clear()


def _run(layer_dir: Path, tmp_path: Path):
    layer = load(layer_dir)
    worktree = tmp_path / "wt-run"
    worktree.mkdir(exist_ok=True)
    state = ADWState(adw_id=ADW_ID, adw="demo", worktree=str(worktree))
    primary = envs.build(layer, state, layer.adw("demo")["environment"])
    primary.cwd = worktree
    return layer, state, primary


def _step(layer, name: str) -> dict:
    return next(step for step in layer.adw("demo")["steps"] if step["name"] == name)


def _record_commands(monkeypatch) -> list[tuple[list[str], dict[str, str]]]:
    seen: list[tuple[list[str], dict[str, str]]] = []

    def run_command(argv, cwd, env, timeout, log_path=None):
        seen.append((list(argv), dict(env)))
        Path(log_path).write_text("1 passed in 0.01s\n")
        return 0, "1 passed in 0.01s\n"
    monkeypatch.setattr(steps, "run_command", run_command)
    return seen


def _addopts(argv: list[str]) -> str | None:
    for flag, value in zip(argv, argv[1:]):
        if flag == "-e" and value.startswith("PYTEST_ADDOPTS="):
            return value.split("=", 1)[1]
    return None


def _container_addopts(make_layer, tmp_path, monkeypatch) -> str | None:
    layer, state, primary = _run(_layer(make_layer), tmp_path)
    seen = _record_commands(monkeypatch)
    steps.run_check(layer, state, _step(layer, "test"), primary)
    return _addopts(seen[-1][0])


def test_container_check_passes_pytest_retention(make_layer, tmp_path, fake_podman, monkeypatch):
    layer, state, primary = _run(_layer(make_layer), tmp_path)
    seen = _record_commands(monkeypatch)
    flag = f"PYTEST_ADDOPTS={cmdenv.CONTAINER_PYTEST_ADDOPTS}"

    steps.run_check(layer, state, _step(layer, "test"), primary)
    argv = seen[-1][0]
    assert argv[:2] == ["podman", "exec"]
    assert ["-e", flag] in [argv[i:i + 2] for i in range(len(argv) - 1)]
    assert argv[-1] == "umask 022; pytest -q"
    assert "PYTEST_ADDOPTS" not in primary.env

    log_dir = Path(layer.layer_dir) / "agents" / ADW_ID / "checks"
    log_dir.mkdir(parents=True, exist_ok=True)
    assert steps.run_logged(layer, state, primary, layer.cmd("engine-test"), log_dir / "gate-engine-test.log",
                            "gate", "gate") == 0
    argv = seen[-1][0]
    assert argv[:3] == ["podman", "run", "--rm"] and "al.check-env=engine" in argv
    assert ["-e", flag] in [argv[i:i + 2] for i in range(len(argv) - 1)]
    assert argv[-1] == "umask 022; pytest -q"
    assert "PYTEST_ADDOPTS" not in primary.env


PROJECT = '''
def test_pass(tmp_path):
    (tmp_path / "big").write_text("x" * 1000)


def test_fail(tmp_path):
    (tmp_path / "evidence").write_text("look here")
    assert False
'''


def _pytest_twice(project: Path, temp: Path, addopts: str | None) -> list[Path]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST_")}
    env["TMPDIR"] = str(temp)
    if addopts is not None:
        env["PYTEST_ADDOPTS"] = addopts
    for _ in range(2):
        done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=project,
                              env=env, capture_output=True, text=True, timeout=120)
        assert done.returncode == 1, done.stdout + done.stderr   # one test fails on purpose
    return sorted(temp.glob("pytest-of-*/pytest-[0-9]*"))


def test_two_check_runs_keep_one_base_temp_and_the_failed_tmp_path(make_layer, tmp_path, fake_podman, monkeypatch):
    addopts = _container_addopts(make_layer, tmp_path, monkeypatch)
    assert addopts, "a container check carries no PYTEST_ADDOPTS"
    project = tmp_path / "project"
    project.mkdir()
    (project / "test_sample.py").write_text(PROJECT)

    bases = _pytest_twice(project, _mkdir(tmp_path / "tmp"), addopts)
    assert len(bases) == 1, bases
    evidence = list(bases[0].glob("test_fail[0-9]*/evidence"))
    assert len(evidence) == 1 and evidence[0].read_text() == "look here"
    assert not list(bases[0].glob("test_pass[0-9]*"))

    # the bug: without the variable pytest keeps every base temp (up to three) with every tmp_path
    assert len(_pytest_twice(project, _mkdir(tmp_path / "tmp-default"), None)) == 2


def _mkdir(path: Path) -> Path:
    path.mkdir()
    return path


def test_host_check_is_unchanged(make_layer, tmp_path, monkeypatch):
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    layer, state, primary = _run(_layer(make_layer, environment=("wt",)), tmp_path)
    seen = _record_commands(monkeypatch)
    steps.run_check(layer, state, _step(layer, "test"), primary)
    argv, env = seen[-1]
    assert argv == ["bash", "-c", "umask 022; pytest -q"]
    assert "PYTEST_ADDOPTS" not in env
