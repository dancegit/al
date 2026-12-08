"""The environment one codebase command runs with: pinned by the layer, never inherited from al.

A check, the gate's re-run, an evidence command and the deploy command run their cmd's line
through `bash -c` (checkenv / envs). Before this module the child got al's own umask and PATH, so
a check that asserts file modes or shells out to `python3` depended on the host. The cmd's IR may
declare (absent means today's behaviour, except the umask, which defaults to 022):

- `interpreter`: a directory, absolute or relative to the worktree root, prepended to PATH;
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

import math
import os
import re
import shlex
from typing import Any

from .errors import LayerError

DEFAULT_UMASK = "022"
WORKERS_FLOOR = 2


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


def facts(command: dict[str, Any]) -> dict[str, Any]:
    """What the command's environment is: recorded in check.end, the check record and the run log."""
    result: dict[str, Any] = {"umask": str(command.get("umask") or DEFAULT_UMASK),
                              "interpreter": str(command.get("interpreter") or ""),
                              "env": [str(entry["name"]) for entry in _env_entries(command)]}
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


def apply(command: dict[str, Any], line: str) -> tuple[str, dict[str, Any]]:
    """(the line to run, its facts): the prefix, and `${workers}` filled when workers are declared."""
    found = facts(command)
    if "workers" in found:
        line = str(line).replace("${workers}", str(found["workers"]))
    return prefix(command, found) + str(line), found


def text(facts: dict[str, Any]) -> str:
    """One line for the run log."""
    parts = [f"umask {facts.get('umask') or DEFAULT_UMASK}",
             f"interpreter {facts.get('interpreter') or '(inherited PATH)'}"]
    if facts.get("env"):
        parts.append("env " + " ".join(str(name) for name in facts["env"]))
    if "workers" in facts:
        parts.append(f"workers {facts['workers']} (max {facts['workers_max']}, {facts['cpus']} cpus, "
                     f"load {float(facts['load1']):.2f})")
    return "environment: " + ", ".join(parts)
