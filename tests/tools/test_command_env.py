"""`al check` verifies the environment a codebase cmd pins (cmdenv): its interpreter directory."""
from __future__ import annotations

import importlib.machinery
import importlib.util

from conftest import AL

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
