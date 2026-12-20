"""Codex gets only the current run's output directories, on the host and in podman."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from adw_modules import agents, envs, ir, models, state, steps
from test_envs import _fake_podman

CODEX = {"id": "codex", "kind": "codex", "sandbox": "workspace-write", "timeout": 120,
         "modelBase": "gpt-6-astra", "modelHeavy": "gpt-6-astra", "status": "stable"}
CHOICE = models.Choice("base", "command", "gpt-6-astra", "agent", "high")


def _stack(make_layer, monkeypatch, podman=False):
    definitions = [{"id": "wt", "kind": "worktree", "portsPerRun": 0}]
    if podman:
        definitions += [{"id": "box", "kind": "podman", "agentInside": True,
                         "credentials": [], "network": "none", "memory": "1g", "cpus": "1"}]
        _fake_podman(monkeypatch)
    layer = ir.load(make_layer({
        "agents": [CODEX], "environments": definitions,
        "adws": [{"name": "demo", "agent": "codex", "environment": [d["id"] for d in definitions]}],
        "commands": [{"name": "plan", "template": "plan", "modelSet": "base", "output": "path"}],
    }))
    run = state.ADWState("a1b2c3d4", "demo", prompt="test")
    stack = envs.EnvStack(layer, run, definitions)
    stack.setup()
    return layer, run, stack


def _roots(argv):
    return {Path(argv[i + 1]).resolve() for i, arg in enumerate(argv) if arg in ("--cd", "--add-dir")}


def _assert_roots(layer, run, stack, argv):
    expected = {layer.layer_dir / name / run.adw_id for name in ("specs", "agents", "artefacts")}
    assert _roots(argv) == {stack.cwd, *expected}
    forbidden = [layer.layer_dir, layer.layer_dir / "specs", layer.layer_dir / "docs",
                 layer.layer_dir / "experts", layer.layer_dir / "specs" / "eeeeffff",
                 layer.layer_dir / "agents" / "eeeeffff", layer.layer_dir / "artefacts" / "eeeeffff",
                 layer.app_root, layer.app_root / ".git"]
    for path in forbidden:
        assert not any(path.is_relative_to(root) for root in _roots(argv)), path
    assert argv[-1] == "-"


@pytest.mark.parametrize("podman", [False, True], ids=["host", "podman"])
def test_plan_output_and_codex_roots_are_per_run(make_layer, monkeypatch, podman):
    layer, run, stack = _stack(make_layer, monkeypatch, podman)
    specs = layer.layer_dir / "specs" / run.adw_id
    assert specs.is_dir()
    plan = specs / "plan.md"
    (layer.layer_dir / "commands" / "plan.md").write_text("Write ${specs_dir}/plan.md")
    sibling = layer.layer_dir / "specs" / "eeeeffff" / "plan.md"
    sibling.parent.mkdir(parents=True)
    sibling.write_text("sibling plan")
    argv = agents.codex_argv(CODEX, CHOICE, stack.cwd, stack.writable_dirs)
    _assert_roots(layer, run, stack, argv)
    seen = []

    def process(actual, **kwargs):
        inner = actual[actual.index("codex"):]
        _assert_roots(layer, run, stack, inner)
        assert str(plan) in kwargs["stdin_text"]
        assert all(path.is_dir() for path in stack.writable_dirs)
        assert "PATH" in kwargs["env"]
        if podman:
            assert actual[:3] == ["podman", "exec", "-i"]
        plan.write_text("# Plan\n")
        Path(actual[actual.index("--output-last-message") + 1]).write_text(str(plan))
        seen.append(actual)
        return str(plan)

    monkeypatch.setattr(agents, "_run_process", process)
    steps.run_run(layer, run, {"name": "plan", "command": "plan", "args": []}, stack)
    assert seen and run.plan == run.outputs["plan"] == str(plan)
    assert (layer.layer_dir / "agents" / run.adw_id / "plan" / "output.txt").read_text().strip() == str(plan)
    assert sibling.read_text() == "sibling plan"


@pytest.mark.parametrize("sandbox", ["read-only", "danger-full-access"])
def test_other_codex_sandboxes_get_no_extra_roots(tmp_path, sandbox):
    argv = agents.codex_argv({**CODEX, "sandbox": sandbox}, CHOICE, tmp_path / "workspace",
                             (tmp_path / "outputs",))
    assert "--add-dir" not in argv


def test_codex_without_external_outputs_keeps_argv(tmp_path):
    expected = ["codex", "exec", "--model", "gpt-6-astra", "-c", "model_reasoning_effort=high",
                "--sandbox", "workspace-write", "--cd", str(tmp_path), "--json", "-"]
    assert agents.codex_argv(CODEX, CHOICE, tmp_path) == expected
    assert agents.codex_argv(CODEX, CHOICE, tmp_path, (tmp_path / "outputs",)) == expected


@pytest.mark.skipif(os.environ.get("AL_CODEX_REAL") != "1", reason="set AL_CODEX_REAL=1 for the signed-in Codex write probe")
def test_live_codex_writes_own_specs(make_layer, monkeypatch):
    layer, run, stack = _stack(make_layer, monkeypatch)
    plan = layer.layer_dir / "specs" / run.adw_id / "probe.md"
    for directory in stack.writable_dirs:
        directory.mkdir(parents=True, exist_ok=True)
    argv = agents.codex_argv(CODEX, CHOICE, stack.cwd, stack.writable_dirs)
    _assert_roots(layer, run, stack, argv)
    result = subprocess.run(argv, input=f"Write exactly OK followed by a newline to {plan}. "
                            "Do not change any other files. Reply with the path only.\n",
                            cwd=stack.cwd, env=stack.process_env(), capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
    assert plan.read_text() == "OK\n", result.stdout + result.stderr
