"""The environment one codebase command runs with: pinned by the layer, never inherited from al.

A check, the gate's re-run, an evidence command and the deploy command run their cmd's line
through `bash -c` (checkenv / envs). Before this module the child got al's own umask and PATH, so
a check that asserts file modes or shells out to `python3` depended on the host. The cmd's IR may
declare (absent means today's behaviour, except the umask, which defaults to 022):

- `interpreter`: a directory, absolute or relative to the worktree root, prepended to PATH;
- `hostTool`: a NAME (from `#:interpreter (host-tool NAME)`) looked up in the layer's untracked
  `agents/settings/toolchain.json` (`{"tools": {NAME: "/abs/dir"}}`) at execution: a configured
  directory goes first on PATH once it is checked to exist and be executable (else the check
  fails), an unconfigured NAME keeps the inherited PATH and says "host tool NAME not configured";
  the file is read only for a cmd with `hostTool`;
- `env`: a list of `{"name", "value"}` (the toolchain env-var shape), each exported;
- `umask`: an octal string, default `"022"`;
- `workersMax`: an integer, default 0; above 0 the literal `${workers}` in the run line becomes
  `max(2, min(workersMax, cpus - ceil(load1)))`, sized to this host's load when the command starts;
- `dataPaths` and `exclude`: read by testing.defer_missing_data, not here.

The environment is a shell prefix inside the `bash -c` line, so it holds on the host, in a
nix devshell and in podman alike. It is applied at execution only: the plan's `run` (and so the
cmd's affected definition) never carries the prefix or the worker count.

Standard library only.
"""
from __future__ import annotations

import contextlib
import json
import math
import os
import re
import shlex
from pathlib import Path
from typing import Any

from .errors import LayerError

DEFAULT_UMASK = "022"
WORKERS_FLOOR = 2
# The layer's host-local tool directories, never committed (al check flags a tracked one).
TOOLCHAIN_FILE = Path("agents") / "settings" / "toolchain.json"
TOOL_NAME = re.compile(r"[a-z0-9][a-z0-9._-]*")
# In a run container /tmp is on the host disk (the container's overlay), so pytest keeps only its
# newest base temp there, and in it only the failing tests' tmp_path.
CONTAINER_PYTEST_ADDOPTS = "-o tmp_path_retention_count=1 -o tmp_path_retention_policy=failed"


@contextlib.contextmanager
def container_pytest_temp(stack: Any):
    """While a check command is wrapped for a podman stack, put CONTAINER_PYTEST_ADDOPTS (before
    any PYTEST_ADDOPTS the stack already carries) in `stack.env`, so it becomes a `-e` flag of that
    one podman call. It is set only for the one wrap: the agent's own calls and the host's podman
    process never see it. Host and nix stacks are left untouched."""
    if not getattr(stack, "podman_option", None):
        yield
        return
    saved = stack.env.get("PYTEST_ADDOPTS")
    stack.env["PYTEST_ADDOPTS"] = CONTAINER_PYTEST_ADDOPTS + (f" {saved}" if saved else "")
    try:
        yield
    finally:
        if saved is None:
            stack.env.pop("PYTEST_ADDOPTS", None)
        else:
            stack.env["PYTEST_ADDOPTS"] = saved


def render_tools(tools: dict[str, str]) -> str:
    """The one format of toolchain.json; the dashboard writes it byte for byte alike."""
    return json.dumps({"tools": dict(sorted(tools.items()))}, indent=2, sort_keys=True) + "\n"


def read_tools(layer_dir: Path | str) -> dict[str, str]:
    """{NAME: DIR} from the layer's toolchain.json; {} without the file."""
    path = Path(layer_dir) / TOOLCHAIN_FILE
    if not path.exists():
        return {}
    problem = LayerError(f"{path}: expected {{\"tools\": {{NAME: \"/abs/dir\"}}}}; fix or remove it")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        raise problem from None
    tools = data.get("tools") if isinstance(data, dict) else None
    if not isinstance(tools, dict):
        raise problem
    for name, directory in tools.items():
        if not (isinstance(name, str) and TOOL_NAME.fullmatch(name)
                and isinstance(directory, str) and os.path.isabs(directory)):
            raise problem
    return dict(tools)


def _cpus() -> int:
    try:
        return len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        return os.cpu_count() or 1


def _load1() -> float:
    try:
        return float(os.getloadavg()[0])
    except OSError:
        return 0.0


def workers(max_: int, cpus: int, load1: float) -> int:
    """The worker count a command gets: what the host has free, at least 2, at most `max_`."""
    return max(WORKERS_FLOOR, min(int(max_), int(cpus) - math.ceil(float(load1))))


def _env_entries(command: dict[str, Any]) -> list[dict[str, Any]]:
    return [entry for entry in command.get("env") or [] if isinstance(entry, dict) and entry.get("name")]


def facts(command: dict[str, Any], layer_dir: Path | str | None = None) -> dict[str, Any]:
    """What the command's environment is: recorded in check.end, the check record and the run log.

    A `hostTool` is resolved from the layer's toolchain.json, read only then (and only with
    `layer_dir`); a configured directory that is missing or not executable raises LayerError."""
    result: dict[str, Any] = {"umask": str(command.get("umask") or DEFAULT_UMASK),
                              "interpreter": str(command.get("interpreter") or ""),
                              "env": [str(entry["name"]) for entry in _env_entries(command)]}
    tool = str(command.get("hostTool") or "")
    if tool:
        result["host_tool"] = tool
        tools = read_tools(layer_dir) if layer_dir is not None else {}
        directory = tools.get(tool)
        if directory is None:
            result["host_tool_note"] = f"host tool {tool} not configured"
        elif os.path.isdir(directory) and os.access(directory, os.X_OK):
            result["interpreter"] = directory
        else:
            raise LayerError(f"cmd {command.get('name', '?')}: host tool {tool}: {directory} "
                             f"(agents/settings/toolchain.json) does not exist or is not an executable "
                             f"directory; fix or remove the entry")
    most = int(command.get("workersMax") or 0)
    if most > 0:
        cpus, load1 = _cpus(), _load1()
        result.update({"workers": workers(most, cpus, load1), "workers_max": most, "cpus": cpus,
                       "load1": round(load1, 2)})
    return result


def prefix(command: dict[str, Any], facts: dict[str, Any]) -> str:
    """The shell prefix that pins the environment: `umask U; export PATH=…; export NAME=…; `."""
    umask = str(facts.get("umask") or DEFAULT_UMASK)
    if not re.fullmatch(r"0?[0-7]{3}", umask):
        raise LayerError(f"cmd {command.get('name', '?')}: #:umask {umask!r} is not an octal umask like 022")
    parts = [f"umask {umask}; "]
    interpreter = str(facts.get("interpreter") or "")
    if interpreter:
        directory = shlex.quote(interpreter) if os.path.isabs(interpreter) else '"$PWD"/' + shlex.quote(interpreter)
        parts.append(f'export PATH={directory}:"$PATH"; ')
    for entry in _env_entries(command):
        name = str(entry["name"])
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise LayerError(f"cmd {command.get('name', '?')}: env name {name!r} is not a shell variable name")
        parts.append(f"export {name}={shlex.quote(str(entry.get('value') or ''))}; ")
    return "".join(parts)


def apply(command: dict[str, Any], line: str,
          layer_dir: Path | str | None = None) -> tuple[str, dict[str, Any]]:
    """(the line to run, its facts): the prefix, and `${workers}` filled when workers are declared."""
    found = facts(command, layer_dir)
    if "workers" in found:
        line = str(line).replace("${workers}", str(found["workers"]))
    return prefix(command, found) + str(line), found


def text(facts: dict[str, Any]) -> str:
    """One line for the run log."""
    tool = facts.get("host_tool")
    if tool and facts.get("interpreter"):
        interpreter = f"interpreter {facts['interpreter']} (host tool {tool})"
    elif tool:
        interpreter = f"interpreter (inherited PATH; host tool {tool} not configured)"
    else:
        interpreter = f"interpreter {facts.get('interpreter') or '(inherited PATH)'}"
    parts = [f"umask {facts.get('umask') or DEFAULT_UMASK}", interpreter]
    if facts.get("env"):
        parts.append("env " + " ".join(str(name) for name in facts["env"]))
    if "workers" in facts:
        parts.append(f"workers {facts['workers']} (max {facts['workers_max']}, {facts['cpus']} cpus, "
                     f"load {float(facts['load1']):.2f})")
    return "environment: " + ", ".join(parts)
