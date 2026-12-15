"""`al check` verifies the environment a codebase cmd pins (cmdenv): its interpreter directory, its
host tool and the layer's untracked agents/settings/toolchain.json."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import subprocess
import sys

from conftest import AL, KIT

# tools/al has no .py suffix: loaded by its path under another name, so main() never runs
_loader = importlib.machinery.SourceFileLoader("al_tools_command_env", str(AL))
_spec = importlib.util.spec_from_loader("al_tools_command_env", _loader)
al_tools = importlib.util.module_from_spec(_spec)
_loader.exec_module(al_tools)


def _ir(**cmd):
    return {"codebase": {"commands": [{"name": "test", "run": "pytest -q", **cmd}]}}


def test_al_check_rejects_a_missing_interpreter(tmp_path):
    problems = al_tools.command_env_problems(_ir(interpreter="/nonexistent/bin"), tmp_path)
    assert len(problems) == 1
    assert "cmd test" in problems[0] and "/nonexistent/bin" in problems[0]


def test_al_check_accepts_an_existing_interpreter(tmp_path):
    assert al_tools.command_env_problems(_ir(interpreter=str(tmp_path)), tmp_path) == []
    assert al_tools.command_env_problems(_ir(), tmp_path) == []


def test_a_relative_interpreter_resolves_against_the_app(tmp_path):
    (tmp_path / ".venv" / "bin").mkdir(parents=True)
    assert al_tools.command_env_problems(_ir(interpreter=".venv/bin"), tmp_path) == []
    (problem,) = al_tools.command_env_problems(_ir(interpreter=".venv/bin"), tmp_path / "elsewhere")
    assert ".venv/bin" in problem


def test_an_invalid_umask_and_workers_max_are_rejected(tmp_path):
    problems = al_tools.command_env_problems(_ir(umask="999", workersMax=1), tmp_path)
    assert len(problems) == 2
    assert any("#:umask 999" in p for p in problems) and any("#:workers-max 1" in p for p in problems)


def _toolchain(layer, tools) -> None:
    path = layer / "agents" / "settings" / "toolchain.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"tools": tools}))


def test_al_check_rejects_an_unknown_host_tool_form(tmp_path):
    (problem,) = al_tools.command_env_problems(_ir(hostTool="Bad Name"), tmp_path)
    assert "host-tool" in problem
    (problem,) = al_tools.command_env_problems(_ir(interpreter={"host-tool": "py"}), tmp_path)
    assert "#:interpreter" in problem


def test_al_check_rejects_a_bad_umask(tmp_path):
    (problem,) = al_tools.command_env_problems(_ir(umask="88"), tmp_path)
    assert "#:umask 88" in problem


def test_al_check_rejects_workers_max_below_two(tmp_path):
    (problem,) = al_tools.command_env_problems(_ir(workersMax=1), tmp_path)
    assert "#:workers-max 1" in problem


def test_al_check_accepts_an_unconfigured_host_tool(tmp_path):
    assert al_tools.command_env_problems(_ir(hostTool="py"), tmp_path, layer=tmp_path / "layer") == []


def test_al_check_rejects_a_configured_missing_host_tool_directory(tmp_path):
    layer = tmp_path / "layer"
    _toolchain(layer, {"py": str(tmp_path / "gone")})
    (problem,) = al_tools.command_env_problems(_ir(hostTool="py"), tmp_path, layer=layer)
    assert "host tool py" in problem
    (tmp_path / "gone").mkdir()
    assert al_tools.command_env_problems(_ir(hostTool="py"), tmp_path, layer=layer) == []


def test_a_committed_toolchain_setting_is_a_problem(tmp_path):
    layer = tmp_path / "layer"
    _toolchain(layer, {"py": "/path/to/python/bin"})
    git = ["git", "-C", str(layer), "-c", "user.name=Test", "-c", "user.email=test@example.org"]
    subprocess.run(["git", "init", "-q", str(layer)], check=True)
    subprocess.run([*git, "add", "-f", "agents/settings/toolchain.json"], check=True)
    subprocess.run([*git, "commit", "-qm", "toolchain"], check=True)
    problems = al_tools.tracked_settings(layer, {"layer": {"kind": "sibling"}}, tmp_path / "app")
    assert any("agents/settings/toolchain.json" in p for p in problems)


def test_dashboard_and_runtime_agree_on_toolchain_json(tmp_path):
    for path in (KIT / "dashboard", KIT / "runtime"):
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))
    import dashboard
    from adw_modules import cmdenv

    tools = {"b": "/2", "a": "/1"}
    dashboard.write_toolchain_setting(tmp_path, tools)
    assert (tmp_path / "agents/settings/toolchain.json").read_text() == cmdenv.render_tools(tools)
    assert cmdenv.read_tools(tmp_path) == dashboard.read_toolchain_setting(tmp_path)
