"""The Bash time limit of an agent step.

Claude Code's Bash tool stops a foreground call at a time limit, which two environment variables of
the CLI set, both in milliseconds:

- BASH_MAX_TIMEOUT_MS: the longest limit a call may ask for (the CLI's own value: 600000, 10 min);
- BASH_DEFAULT_TIMEOUT_MS: the limit of a call that names none (the CLI's own value: 120000, 2 min).

A step's `claude` process is started with al's environment and, isolated, a clean configuration
folder, so no settings.json can raise them: al sets them per agent call. Each value is resolved on
its own, first match wins: the step (`#:bash-timeout-min` / `#:bash-default-timeout-min` on a run or
check step), the layer (the same keywords on the claude-code agent), a value already in the
environment of the call, the built-in default (BUILTIN). A default longer than the maximum is cut to
the maximum, so the two variables always agree. Standard library only.
"""
from __future__ import annotations

from typing import Any, Mapping

MAX_ENV = "BASH_MAX_TIMEOUT_MS"
DEFAULT_ENV = "BASH_DEFAULT_TIMEOUT_MS"
# templates of build, test and check steps: their agents run whole suites
LONG_TEMPLATES = frozenset({"build", "implement", "test", "resolve-test", "e2e-test", "run-plan",
                            "plan-build-improve"})
BUILTIN = {"long": (45, 10), "other": (20, None)}  # minutes: (maximum, default); None = the CLI's own
STEP, LAYER, ENVIRONMENT, BUILTIN_DEFAULT = "step", "layer", "environment", "built-in default"
_MS_PER_MINUTE = 60000


def step_class(command: Mapping[str, Any], owner_kind: str) -> str:
    """"long" for a build, test or check step (by the command's template, or a check step owns the
    call), else "other"."""
    if owner_kind == "check" or str(command.get("template") or "") in LONG_TEMPLATES:
        return "long"
    return "other"


def _declared(holder: Mapping[str, Any] | None, key: str) -> int | None:
    """The minutes `holder` declares under `key`: an int (not a bool) greater than 0, else None."""
    value = holder.get(key) if holder else None
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return None


def _from_environment(environ: Mapping[str, str], name: str) -> int | None:
    """The positive integer in environ[name] (milliseconds), None when it is missing or anything else."""
    try:
        value = int(str(environ.get(name, "")).strip())
    except ValueError:
        return None
    return value if value > 0 else None


def _one(agent: Mapping[str, Any] | None, step: Mapping[str, Any] | None, key: str, name: str,
         environ: Mapping[str, str], builtin: int | None) -> tuple[int | None, str]:
    """(milliseconds, source) of one value; (None, "") when nothing sets it."""
    for holder, source in ((step, STEP), (agent, LAYER)):
        minutes = _declared(holder, key)
        if minutes is not None:
            return minutes * _MS_PER_MINUTE, source
    found = _from_environment(environ, name)
    if found is not None:
        return found, ENVIRONMENT
    if builtin is not None:
        return builtin * _MS_PER_MINUTE, BUILTIN_DEFAULT
    return None, ""


def resolve(agent: Mapping[str, Any] | None, step: Mapping[str, Any] | None, command: Mapping[str, Any],
            owner_kind: str, environ: Mapping[str, str]) -> dict[str, Any]:
    """The Bash limit of one claude-code call: {maxMs, defaultMs (None when there is none), maxFrom,
    defaultFrom ("" when there is none)}. `agent` is the layer's agent, `step` the IR step that owns
    the call (None without one), `owner_kind` that step's kind, `environ` the environment of the call."""
    builtin_max, builtin_default = BUILTIN[step_class(command, owner_kind)]
    max_ms, max_from = _one(agent, step, "bashTimeoutMin", MAX_ENV, environ, builtin_max)
    default_ms, default_from = _one(agent, step, "bashDefaultTimeoutMin", DEFAULT_ENV, environ, builtin_default)
    if default_ms is not None and max_ms is not None and default_ms > max_ms:
        default_ms = max_ms
    return {"maxMs": max_ms, "defaultMs": default_ms, "maxFrom": max_from, "defaultFrom": default_from}


def env(limit: Mapping[str, Any] | None) -> dict[str, str]:
    """The environment variables of `limit` (resolve's result); {} for None."""
    if not limit:
        return {}
    variables = {MAX_ENV: str(limit["maxMs"])}
    if limit.get("defaultMs") is not None:
        variables[DEFAULT_ENV] = str(limit["defaultMs"])
    return variables
