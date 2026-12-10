"""A check's command runs with the environment its cmd pins (cmdenv), and in a sparse worktree a
test whose declared data is not materialised is deferred to forge CI (testing.defer_missing_data)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from adw_modules import cmdenv, events, ir, state, steps, testing
from adw_modules.envs import build
from adw_modules.errors import LayerError
from adw_modules.steps import plan_for, run_check
from fake_exec import write_executable

STEP = {"name": "test", "cmd": "test"}


def _git(app: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(app), "-c", "user.name=Test", "-c", "user.email=test@example.org", *args],
                   check=True, capture_output=True, text=True, timeout=30)


def setup(make_layer, cmd: dict, adw_id: str = "c0de0001"):
    layer_dir = make_layer({
        "codebase": {"commands": [{"name": "test", "timeout": 30, **cmd}]},
        "adws": [{"name": "demo", "agent": "mock-agent", "environment": ["worktree"], "steps": []}],
        "environments": [{"id": "worktree", "kind": "worktree", "portsPerRun": 0}],
    })
    layer = ir.load(layer_dir)
    run_state = state.ADWState(adw_id, "demo", prompt="check it")
    env = build(layer, run_state, ["worktree"])
    env.setup()
    return layer, run_state, env


def _check(layer, run_state, env):
    with events.recording(layer.layer_dir, run_state.adw_id):
        code = run_check(layer, run_state, dict(STEP), env)
    record = run_state.checks["test"]
    log = (Path(layer.layer_dir) / record["log"]).read_text()
    path = events.path_for(layer.layer_dir, run_state.adw_id)
    (end, *_) = [e for e in map(json.loads, path.read_text().splitlines()[::-1]) if e["type"] == "check.end"]
    return code, record, log, end


def test_check_gets_the_declared_interpreter(make_layer, tmp_path):
    stub = tmp_path / "interp"
    stub.mkdir()
    write_executable(stub / "python3", "#!/bin/sh\necho STUB\n")
    layer, run_state, env = setup(make_layer, {"run": "python3 -c 'import sys;print(sys.executable)'",
                                               "interpreter": str(stub)})
    code, record, log, end = _check(layer, run_state, env)
    assert code == 0 and "STUB" in log
    assert end["env"]["interpreter"] == str(stub)
    assert record["env"]["interpreter"] == str(stub)
    assert record["cmd"] == "python3 -c 'import sys;print(sys.executable)'"  # the layer's line, not the prefix

    venv = tmp_path / "venv" / "bin"
    venv.mkdir(parents=True)
    (venv / "python3").symlink_to(sys.executable)
    layer, run_state, env = setup(make_layer, {"run": "python3 -c 'import sys;print(sys.executable)'",
                                               "interpreter": str(venv)}, adw_id="c0de0002")
    code, record, log, _end = _check(layer, run_state, env)
    assert code == 0
    assert log.strip().splitlines()[-1].startswith(str(venv))


def test_umask_is_applied_and_defaults_to_022(make_layer):
    previous = os.umask(0o002)
    try:
        layer, run_state, env = setup(make_layer, {"run": "rm -f made; touch made && stat -c %a made"})
        code, record, log, end = _check(layer, run_state, env)
        assert code == 0 and log.strip().splitlines()[-1] == "644"
        assert record["env"]["umask"] == "022" and end["env"]["umask"] == "022"

        layer, run_state, env = setup(make_layer, {"run": "rm -f made; touch made && stat -c %a made",
                                                   "umask": "077"}, adw_id="c0de0003")
        code, record, log, _end = _check(layer, run_state, env)
        assert code == 0 and log.strip().splitlines()[-1] == "600"
        assert record["env"]["umask"] == "077"
    finally:
        os.umask(previous)


def test_workers_follow_load_with_floor_and_max(make_layer, monkeypatch):
    assert cmdenv.workers(8, 18, 39.4) == 2
    assert cmdenv.workers(8, 18, 3.2) == 8
    assert cmdenv.workers(8, 18, 12.0) == 6
    monkeypatch.setattr(cmdenv, "_cpus", lambda: 18)
    monkeypatch.setattr(cmdenv, "_load1", lambda: 12.0)
    layer, run_state, env = setup(make_layer, {"run": "echo n=${workers}", "workersMax": 8})
    code, record, log, end = _check(layer, run_state, env)
    assert code == 0 and "n=6" in log
    assert record["env"]["workers"] == 6 and record["env"]["load1"] == 12.0 and record["env"]["cpus"] == 18
    assert end["env"]["workers"] == 6
    assert record["cmd"] == "echo n=${workers}"


SPARSE_CMD = {"run": "echo ran {excluded}", "exclude": "--ignore={test}",
              "dataPaths": [{"tests": "tests/test_big.py", "needs": ["data/big"]}]}


@pytest.fixture
def data_app(app_repo):
    (app_repo / "data" / "big").mkdir(parents=True)
    (app_repo / "data" / "big" / "f.bin").write_bytes(b"\0" * 16)
    (app_repo / "tests").mkdir()
    (app_repo / "tests" / "test_big.py").write_text("def test_big():\n    pass\n")
    (app_repo / "tests" / "test_small.py").write_text("def test_small():\n    pass\n")
    _git(app_repo, "add", "data", "tests")
    _git(app_repo, "commit", "-m", "data and tests")
    return app_repo


def _sparse(run_state) -> None:
    worktree = Path(run_state.worktree)
    subprocess.run(["git", "-C", str(worktree), "update-index", "--skip-worktree", "data/big/f.bin"],
                   check=True, capture_output=True, text=True, timeout=30)
    (worktree / "data" / "big" / "f.bin").unlink()
    (worktree / "data" / "big").rmdir()


def test_sparse_missing_data_defers_exactly_that_test(make_layer, data_app, monkeypatch):
    monkeypatch.setattr(testing, "ci_gate", lambda layer, state: "")
    layer, run_state, env = setup(make_layer, SPARSE_CMD)
    _sparse(run_state)
    plan = plan_for(layer, run_state, env, dict(STEP), "check")
    assert plan.depth == testing.DEFERRED
    assert plan.command["run"] == "echo ran --ignore=tests/test_big.py"
    assert "data/big" in plan.why and "tests/test_big.py" in plan.why
    code, record, log, end = _check(layer, run_state, env)
    assert code == 0
    assert record["deferred"] == [{"test": "tests/test_big.py", "missing": ["data/big"]}]
    assert end["deferred"] == record["deferred"]
    assert "--ignore=tests/test_big.py" in log and "test_small" not in log


def test_present_data_runs_the_test(make_layer, data_app, monkeypatch):
    monkeypatch.setattr(testing, "ci_gate", lambda layer, state: "")
    layer, run_state, env = setup(make_layer, SPARSE_CMD)
    plan = plan_for(layer, run_state, env, dict(STEP), "check")
    assert plan.depth == "full"
    assert plan.command["run"] == "echo ran "
    assert "deferredData" not in plan.command


def test_missing_data_without_ci_gate_is_not_deferred(make_layer, data_app, monkeypatch):
    reason = "no promotion declares #:checks ci-required"
    monkeypatch.setattr(testing, "ci_gate", lambda layer, state: reason)
    layer, run_state, env = setup(make_layer, SPARSE_CMD)
    _sparse(run_state)
    plan = plan_for(layer, run_state, env, dict(STEP), "check")
    assert plan.depth == "full"
    assert plan.command["run"] == "echo ran "
    assert "data/big" in plan.why and reason in plan.why


def test_no_declaration_runs_as_today(make_layer, data_app, monkeypatch):
    monkeypatch.setattr(testing, "ci_gate", lambda layer, state: "")
    layer, run_state, env = setup(make_layer, {"run": "echo ran"})
    _sparse(run_state)
    plan = plan_for(layer, run_state, env, dict(STEP), "check")
    assert plan.depth == "full"
    assert plan.command["run"] == "echo ran"


def _toolchain(layer, text: str) -> Path:
    settings = Path(layer.layer_dir) / "agents" / "settings"
    settings.mkdir(parents=True, exist_ok=True)
    path = settings / "toolchain.json"
    path.write_text(text)
    return path


def _events(layer, run_state) -> list[dict]:
    path = events.path_for(layer.layer_dir, run_state.adw_id)
    return [json.loads(line) for line in path.read_text().splitlines()] if path.is_file() else []


def test_host_tool_directory_is_first_on_path(make_layer, tmp_path):
    tool = tmp_path / "tool"
    tool.mkdir()
    write_executable(tool / "python3", "#!/bin/sh\necho STUB\n")
    run = "printf 'first=%s\\n' \"${PATH%%:*}\"; python3"
    layer, run_state, env = setup(make_layer, {"run": run, "hostTool": "py"})
    _toolchain(layer, json.dumps({"tools": {"py": str(tool)}}))
    code, record, log, end = _check(layer, run_state, env)
    assert code == 0
    assert f"first={tool}" in log and "STUB" in log
    for facts in (end["env"], record["env"]):
        assert facts["interpreter"] == str(tool)
        assert facts["host_tool"] == "py"
        assert "host_tool_note" not in facts
    assert record["cmd"] == run  # the layer's line, not the prefix


def test_unconfigured_host_tool_keeps_path_and_says_so(make_layer):
    layer, run_state, env = setup(make_layer, {"run": "true", "hostTool": "py"})
    command = {"name": "test", "hostTool": "py"}
    assert cmdenv.apply(command, "x", layer_dir=layer.layer_dir)[0] == "umask 022; x"
    _toolchain(layer, json.dumps({"tools": {"go": "/usr/bin"}}))
    line, facts = cmdenv.apply(command, "x", layer_dir=layer.layer_dir)
    assert line == "umask 022; x"
    assert "host tool py not configured" in cmdenv.text(facts)
    (Path(layer.layer_dir) / cmdenv.TOOLCHAIN_FILE).unlink()
    code, record, log, end = _check(layer, run_state, env)
    assert code == 0
    assert end["env"]["interpreter"] == ""
    assert end["env"]["host_tool_note"] == "host tool py not configured"


def _refused(layer, run_state, env, *needles: str) -> None:
    with events.recording(layer.layer_dir, run_state.adw_id):
        with pytest.raises(LayerError) as raised:
            run_check(layer, run_state, dict(STEP), env)
    for needle in needles:
        assert needle in str(raised.value)
    assert not [e for e in _events(layer, run_state) if e["type"] == "check.start"]


def test_missing_host_tool_directory_fails_the_check(make_layer, tmp_path):
    layer, run_state, env = setup(make_layer, {"run": "true", "hostTool": "py"})
    gone = tmp_path / "gone"
    _toolchain(layer, json.dumps({"tools": {"py": str(gone)}}))
    _refused(layer, run_state, env, "py", str(gone), "agents/settings/toolchain.json")


@pytest.mark.skipif(os.geteuid() == 0, reason="root can enter any directory")
def test_not_executable_host_tool_directory_fails_the_check(make_layer, tmp_path):
    layer, run_state, env = setup(make_layer, {"run": "true", "hostTool": "py"})
    closed = tmp_path / "closed"
    closed.mkdir()
    closed.chmod(0o600)
    try:
        _toolchain(layer, json.dumps({"tools": {"py": str(closed)}}))
        _refused(layer, run_state, env, "py", str(closed), "agents/settings/toolchain.json")
    finally:
        closed.chmod(0o700)  # a directory, never exec'd


def test_broken_toolchain_file_is_not_read_without_host_tool(make_layer):
    layer, run_state, env = setup(make_layer, {"run": "echo plain"})
    path = _toolchain(layer, "not json")
    assert cmdenv.apply({"name": "test"}, "echo plain", layer_dir=layer.layer_dir)[0] == "umask 022; echo plain"
    code, record, log, end = _check(layer, run_state, env)
    assert code == 0 and "plain" in log
    assert "host_tool" not in end["env"]

    layer, run_state, env = setup(make_layer, {"run": "true", "hostTool": "py"}, adw_id="c0de0004")
    assert (Path(layer.layer_dir) / cmdenv.TOOLCHAIN_FILE) == path
    _refused(layer, run_state, env, str(path))


def test_read_tools_accepts_only_absolute_directories(tmp_path):
    assert cmdenv.read_tools(tmp_path) == {}
    path = tmp_path / cmdenv.TOOLCHAIN_FILE
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"tools": {"py": "/x"}}))
    assert cmdenv.read_tools(tmp_path) == {"py": "/x"}
    for bad in ({"tools": {"py": "x/bin"}}, {"tools": {"Bad Name": "/x"}}, {"tools": ["py"]},
                {"tools": {"py": 3}}, ["tools"]):
        path.write_text(json.dumps(bad))
        with pytest.raises(LayerError) as raised:
            cmdenv.read_tools(tmp_path)
        assert str(path) in str(raised.value)
    text = cmdenv.render_tools({"b": "/2", "a": "/1"})
    assert text.endswith("\n") and text.index('"a"') < text.index('"b"')
    path.write_text(text)
    assert cmdenv.read_tools(tmp_path) == {"a": "/1", "b": "/2"}
