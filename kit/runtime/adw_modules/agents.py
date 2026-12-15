from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from . import bashlimit, budget, discipline, events, gitsafe, localenv, models, slots, storage, usage
from .errors import LayerError, StepFailed
from .templates import render

CLASSES = ("chore", "bug", "feature", "patch")
SEVERITIES = ("blocker", "tech_debt", "skippable")
ISSUE_KINDS = ("fixable", "needs-environment", "needs-declaration", "needs-person")  # convergence.KINDS
GIT_TIMEOUT = 120
_STRIPPED_ENV = {"CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"}
_MOCK_KEYS = {"output", "files", "raw_files", "layer_files", "delete", "commit", "cost", "fail", "events"}
_FENCED_JSON = re.compile(r"```json\s*(.*?)```", re.IGNORECASE | re.DOTALL)


# ---------------------------------------------------------------- variables

def template_variables(layer: Any, state: Any) -> dict[str, str]:
    """The ${name} variables shared by command/hop templates and mock scripts."""
    return {
        "adw_id": state.adw_id,
        "layer_dir": str(layer.layer_dir),
        "specs_dir": str(Path(layer.layer_dir) / "specs" / state.adw_id),
        "worktree": str(work_dir(layer, state)),
        "artefacts_dir": str(storage.artefacts_root(layer) / state.adw_id),
        "branch": state.branch,
        "default_branch": layer.default_branch,
        "class": state.klass,
        "prompt": state.prompt,
        "plan": state.plan,
        "workflow_steps": discipline.workflow_steps(layer, state),
        "scratch_dir": str(discipline.scratch_dir(layer, state)),
        "approvals": ", ".join(str(item.get("what")) for item in getattr(state, "approvals", None) or []) or "none",
        "proof_dir": ".al-proof",
    }


def work_dir(layer: Any, state: Any) -> Path:
    """The worktree of the run, or the app root for host-only stacks."""
    return Path(state.worktree).resolve() if state.worktree else Path(layer.app_root)


def step_dir(layer: Any, state: Any, step_name: str) -> Path:
    path = Path(layer.layer_dir) / "agents" / state.adw_id / step_name
    path.mkdir(parents=True, exist_ok=True)
    return path


# ---------------------------------------------------------------- subprocess agents

def _kill_group(process: subprocess.Popen[str]) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        return  # already exited between the timeout and the kill


def _reap(process: subprocess.Popen[Any]) -> None:
    """Collect a killed child without letting a second signal or a slow exit mask the first error."""
    try:
        process.wait(timeout=10)
    except BaseException:  # noqa: BLE001 — best effort; the caller re-raises what stopped it
        pass


LEFTOVER_GRACE_SECONDS = 30.0
GRACE_ENV = "AL_AGENT_GRACE_SECONDS"
CALL_TAG_ENV = "AL_AGENT_CALL"   # every process of one agent call carries it, also one that called setsid


def grace_seconds() -> float:
    """How long an agent CLI may run on after its final `result` event (AL_AGENT_GRACE_SECONDS, default 30)."""
    try:
        value = float(os.environ.get(GRACE_ENV, ""))
    except ValueError:
        return LEFTOVER_GRACE_SECONDS
    return value if value >= 0 and value == value and value != float("inf") else LEFTOVER_GRACE_SECONDS


def _feed_stdin(process: subprocess.Popen[str], text: str) -> None:
    """Write the prompt and close stdin from a thread, so a prompt larger than the pipe never blocks the wait."""
    def feed() -> None:
        stdin = process.stdin
        if stdin is None:
            return
        try:
            stdin.write(text)
        except (BrokenPipeError, OSError):
            pass
        try:
            stdin.close()
        except (BrokenPipeError, OSError):
            pass
    threading.Thread(target=feed, name="al-agent-stdin", daemon=True).start()


def _has_result(chunk: bytes) -> bool:
    for line in chunk.splitlines():
        if b'"result"' not in line:
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("type") == "result":
            return True
    return False


def _cmdline(pid: int) -> str:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return ""
    return raw.replace(b"\0", b" ").decode("utf-8", errors="replace").strip()[:200]


def _host_leftovers(process: subprocess.Popen[Any], tag: str) -> list[int]:
    """Pids on this machine that carry the call's tag or are in the CLI's process group, minus the CLI."""
    marker = f"{CALL_TAG_ENV}={tag}".encode()
    found: list[int] = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == process.pid or pid == os.getpid():
            continue
        try:
            stat = (entry / "stat").read_text(encoding="utf-8", errors="replace")
            group = int(stat[stat.rindex(")") + 2:].split()[2])
        except (OSError, ValueError, IndexError):
            continue
        hit = group == process.pid
        if not hit and tag:
            try:
                hit = marker in (entry / "environ").read_bytes().split(b"\0")
            except OSError:
                hit = False
        if hit:
            found.append(pid)
    return found


_CONTAINER_SWEEP = (
    "for d in /proc/[0-9]*; do p=${d#/proc/}; [ \"$p\" = \"$$\" ] && continue; "
    "if tr '\\0' '\\n' < \"$d/environ\" 2>/dev/null | grep -qx '%s'; then "
    "c=$(tr '\\0' ' ' < \"$d/cmdline\" 2>/dev/null | cut -c1-200); "
    "printf '%%s\\t%%s\\n' \"$p\" \"$c\"; kill -KILL \"$p\" 2>/dev/null; fi; done; true"
)


def _stop_leftovers(process: subprocess.Popen[Any], tag: str, env_stack: Any) -> list[dict[str, Any]]:
    """Stop every process of an agent call: in the run's container (by tag), on the host (by tag and by
    process group), then the CLI and its group. → one {pid, command, where} per process stopped."""
    stopped: list[dict[str, Any]] = []
    if tag and getattr(env_stack, "agent_inside", False):
        try:
            done = subprocess.run(env_stack.wrap(_CONTAINER_SWEEP % f"{CALL_TAG_ENV}={tag}"), capture_output=True,
                                  text=True, timeout=30, check=False)
            for line in done.stdout.splitlines():
                pid, _, command = line.partition("\t")
                if pid.strip().isdigit():
                    stopped.append({"pid": int(pid), "command": command.strip()[:200], "where": "container"})
        except Exception as exc:  # noqa: BLE001 — stopping leftovers never fails a finished step
            print(f"[agent] could not stop leftover commands in the container: {exc}", file=sys.stderr, flush=True)
    for pid in _host_leftovers(process, tag):
        command = _cmdline(pid)
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            continue
        stopped.append({"pid": pid, "command": command, "where": "host"})
    _kill_group(process)
    return stopped


def _run_process(argv: list[str], *, cwd: Path, env: dict[str, str], stdin_text: str,
                 timeout: int, step: str, raw_path: Path, result_tag: str = "", env_stack: Any = None) -> str:
    """Run an agent CLI in its own process group, streaming stdout to raw_path; returns stdout.

    With `result_tag` (a stream-json CLI whose processes carry that tag), the call also ends when the
    CLI has written its final `result` event and has not exited a grace period later: the runtime then
    stops it and whatever it left running, and records `agent.leftovers`."""
    stderr_path = raw_path.with_name("stderr.log")
    leftovers = False
    with raw_path.open("w", encoding="utf-8") as raw, stderr_path.open("w", encoding="utf-8") as err:
        try:
            process = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=raw,
                                       stderr=err, text=True, start_new_session=True)
        except OSError as exc:
            raise StepFailed(step, f"could not start agent {argv[0]!r}: {exc}") from exc
        try:
            _feed_stdin(process, stdin_text)
            deadline = time.monotonic() + max(1, timeout)
            grace = grace_seconds()
            offset, pending, finished_at = 0, b"", None
            while True:
                try:
                    process.wait(timeout=0.2)
                    break
                except subprocess.TimeoutExpired:
                    pass
                now = time.monotonic()
                if now >= deadline:
                    _kill_group(process)
                    process.wait(timeout=30)
                    raise StepFailed(step, f"agent timed out after {timeout}s (process group killed)")
                if not result_tag:
                    continue
                if finished_at is None:
                    try:
                        with raw_path.open("rb") as handle:
                            handle.seek(offset)
                            chunk = handle.read()
                    except OSError:
                        chunk = b""
                    offset += len(chunk)
                    complete, _, pending = (pending + chunk).rpartition(b"\n")
                    if complete and _has_result(complete):
                        finished_at = now
                elif now - finished_at >= grace:
                    stopped = _stop_leftovers(process, result_tag, env_stack)
                    _reap(process)
                    events.emit("agent.leftovers", step=step, grace=grace, stopped=stopped)
                    leftovers = True
                    break
        except BaseException:  # the run was stopped (RunStopped) or interrupted: never leave the agent running
            _kill_group(process)
            _reap(process)
            raise
    stdout = raw_path.read_text(encoding="utf-8", errors="replace")
    if not leftovers and process.returncode != 0:   # a CLI we stopped after a finished turn is not a failure
        detail = (stderr_path.read_text(encoding="utf-8", errors="replace") or stdout)[-1000:]
        raise StepFailed(step, f"agent exited {process.returncode}: {detail.strip()}")
    return stdout


def parse_stream_json_result(stdout: str, step: str, who: str = "claude-code") -> str:
    """Final text of a `claude -p --output-format stream-json` run (or of `grok --output-format
    streaming-messages-json`, the same shape): the last result event. `who` names the CLI in errors."""
    last: dict[str, Any] | None = None
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue  # stream-json may interleave partial/non-JSON diagnostics; only result events matter
        if isinstance(event, dict) and event.get("type") == "result":
            last = event
    if last is None:
        raise StepFailed(step, f"{who} output had no result event")
    if last.get("is_error") is True:
        raise StepFailed(step, f"{who} reported is_error: {str(last.get('result', ''))[:500]}")
    result = last.get("result")
    if not isinstance(result, str):
        raise StepFailed(step, f"{who} result event has no string result")
    return result


# A transient API error of the agent CLI (the final result event's `api_error`) is retried in the call
# path: first by resuming the session, then by running the step again. tools/al_tools.py holds the same
# values for scout and author (a tools test keeps the two equal).
TRANSIENT_API_ERRORS = ("connection_failed",)
TRANSIENT_RETRIES = 2
TRANSIENT_BACKOFF = (5.0, 20.0)   # seconds before the first and the second retry
RETRY_ENV = "AL_AGENT_RETRY_SECONDS"
RESUME_PROMPT = ("The connection to the API was lost while you were working on this task. Continue from where "
                 "you stopped and finish it exactly as first instructed. Do not start over.")


def retry_seconds(n: int) -> float:
    """The pause before retry `n` (1-based): TRANSIENT_BACKOFF, or AL_AGENT_RETRY_SECONDS (a number >= 0)
    for every pause."""
    try:
        value = float(os.environ.get(RETRY_ENV, ""))
    except ValueError:
        value = -1.0
    if value >= 0 and value != float("inf"):
        return value
    return TRANSIENT_BACKOFF[min(max(n, 1), len(TRANSIENT_BACKOFF)) - 1]


def last_result(raw_path: Path) -> dict[str, Any] | None:
    """The last `result` event of a stream-json transcript, or None."""
    try:
        with raw_path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            handle.seek(max(0, handle.tell() - 262144))
            lines = handle.read().splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        if b'"result"' not in line:
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("type") == "result":
            return event
    return None


def transient_api_error(event: Any) -> str:
    """The `api_error` of a result event that is retried (one of TRANSIENT_API_ERRORS on an `is_error`
    result), else ""."""
    if isinstance(event, dict) and event.get("is_error") is True and event.get("api_error") in TRANSIENT_API_ERRORS:
        return str(event["api_error"])
    return ""


ISOLATED_ENV = "AL_AGENT_ISOLATED"   # "1" (set by `al improve`): no personal settings, hooks, CLAUDE.md or plugins
ISOLATED_ARGV = ["--setting-sources", "project", "--strict-mcp-config"]
CREDENTIALS = ".credentials.json"


def isolated() -> bool:
    return os.environ.get(ISOLATED_ENV) == "1"


def clean_config_dir(directory: Path) -> Path:
    """`directory`/claude-config: an empty Claude Code configuration folder that holds only a link to the
    account's credentials file (when there is one), so the CLI logs in but reads no personal setup."""
    config = Path(directory) / "claude-config"
    if config.is_symlink() or config.is_file():
        config.unlink()
    elif config.is_dir():
        shutil.rmtree(config)
    config.mkdir(parents=True)
    credentials = Path.home() / ".claude" / CREDENTIALS
    if credentials.is_file():
        (config / CREDENTIALS).symlink_to(credentials)
    return config


def _claude_env(env_stack: Any, step_directory: Path | None = None,
                bash_limit: dict[str, Any] | None = None, keep: bool = False) -> dict[str, str]:
    """The environment of a `claude` process. `bash_limit` (bashlimit.resolve) sets BASH_MAX_TIMEOUT_MS
    and, where a default applies, BASH_DEFAULT_TIMEOUT_MS: the Bash tool's time limit for this call.
    `keep` (a resumed call) reuses an existing isolated configuration folder, because a fresh one
    would not hold the session to resume."""
    env = {key: value for key, value in os.environ.items() if key not in _STRIPPED_ENV}
    env.update(env_stack.env)
    env.update(bashlimit.env(bash_limit))
    if isolated() and step_directory is not None:
        config = Path(step_directory) / "claude-config"
        env["CLAUDE_CONFIG_DIR"] = str(config if keep and config.is_dir() and not config.is_symlink()
                                       else clean_config_dir(step_directory))
    return env


LOGIN_REFUSED = ("authentication_error", "OAuth token revoked", '"api_error_status":401')
LOGIN_RETRY_SECONDS = 15.0     # the shortest pause before another attempt
LOGIN_ATTEMPTS = 4
LOGIN_WAIT_SECONDS = 900.0     # how long to wait for the machine's login to be renewed before trying anyway


def _login_stamp() -> tuple[float, int] | None:
    """(mtime, size) of the agent CLI's credential file on this machine, None without one."""
    try:
        info = (Path.home() / ".claude" / CREDENTIALS).stat()
    except OSError:
        return None
    return info.st_mtime, info.st_size


def _wait_for_new_login(before: tuple[float, int] | None) -> float | None:
    """Wait until the credential file differs from `before` (it was renewed), at least
    LOGIN_RETRY_SECONDS and at most LOGIN_WAIT_SECONDS. → seconds waited, or None when it never changed."""
    started = time.monotonic()
    time.sleep(LOGIN_RETRY_SECONDS)
    while time.monotonic() - started < LOGIN_WAIT_SECONDS:
        if _login_stamp() != before:
            return time.monotonic() - started
        time.sleep(min(10.0, max(LOGIN_RETRY_SECONDS, 0.01)))
    return None


# An agent that runs inside the run's container has no git configuration; its own `git commit` gets the
# identity the host-side commits use. Environment variables are used (not GIT_CONFIG_*) because they
# win over any `user.*` configuration, so the commit always carries this identity.
SANDBOX_IDENTITY = ("GIT_AUTHOR_NAME=adw", "GIT_AUTHOR_EMAIL=adw@localhost",
                    "GIT_COMMITTER_NAME=adw", "GIT_COMMITTER_EMAIL=adw@localhost")


def agent_argv(env_stack: Any, argv: list[str]) -> list[str]:
    """`argv` of an agent, with SANDBOX_IDENTITY in front when the agent runs inside the container.
    A host agent and an unsandboxed run keep their argv and their own identity."""
    if getattr(env_stack, "agent_inside", False):
        return ["env", *SANDBOX_IDENTITY, *argv]
    return list(argv)


def claude_argv(layer: Any, agent: dict[str, Any], choice: models.Choice, cap: float | None,
                resume: str = "") -> list[str]:
    """The `claude -p` command line. --effort and --max-budget-usd are the CLI's own flags. With
    AL_AGENT_ISOLATED=1 the account's settings, hooks and MCP servers are not loaded. `resume` is the
    session id a retried call continues (`--resume`)."""
    argv = ["claude", "-p", "--output-format", "stream-json", "--verbose"]
    if choice.model:
        argv += ["--model", choice.model]
    if choice.effort and choice.effort != "default":
        argv += ["--effort", choice.effort]
    if cap is not None:
        argv += ["--max-budget-usd", f"{max(cap, 0.0001):.4f}"]
    argv += ["--permission-mode", str(agent["permissionMode"]),
             "--max-turns", str(agent["maxTurns"]), "--add-dir", str(layer.layer_dir)]
    if agent.get("allowedTools"):
        argv += ["--allowedTools", ",".join(agent["allowedTools"])]
    if agent.get("safeMode"):
        argv.append("--safe-mode")
    if isolated():
        argv += ISOLATED_ARGV
    if resume:
        argv += ["--resume", resume]
    return argv


def _run_claude(layer: Any, agent: dict[str, Any], prompt: str, choice: models.Choice, cwd: Path,
                env_stack: Any, step: str, raw_path: Path, cap: float | None = None,
                bash_limit: dict[str, Any] | None = None, resume: str = "") -> str:
    # The prompt goes in on stdin: templates start with `---` front matter, which the CLI would
    # parse as an option, and long prompts would hit the argv size limit.
    tag = f"{step}-{uuid.uuid4().hex[:12]}"
    # `env` reaches the CLI on the host, under nix and inside the container alike. The Bash time limit
    # is repeated here (it is in the subprocess environment too) because an agent inside the container
    # or under a pure nix shell does not inherit the subprocess environment.
    argv = ["env", f"{CALL_TAG_ENV}={tag}", "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1",
            *(f"{key}={value}" for key, value in bashlimit.env(bash_limit).items()),
            *claude_argv(layer, agent, choice, cap, resume)]
    for attempt in range(1, LOGIN_ATTEMPTS + 1):
        login_before = _login_stamp()
        try:
            stdout = _run_process(env_stack.wrap_agent(agent_argv(env_stack, argv)), cwd=cwd,
                                  env=_claude_env(env_stack, raw_path.parent, bash_limit,
                                                  **({"keep": True} if resume else {})),
                                  stdin_text=prompt,
                                  timeout=int(agent["timeout"]), step=step, raw_path=raw_path,
                                  result_tag=tag, env_stack=env_stack)
            return parse_stream_json_result(stdout, step)
        except StepFailed as exc:
            # The login was revoked while this call ran: the work is not wrong, the login is stale.
            # The machine's own login is renewed only when something on it next asks for one, which has
            # been seen to take ten minutes. So wait for the login on this machine to change, then try
            # again; give up after LOGIN_ATTEMPTS with the reason in plain words.
            if not any(mark in str(exc) for mark in LOGIN_REFUSED):
                raise
            if attempt == LOGIN_ATTEMPTS:
                raise StepFailed(step, f"the agent's login was refused {LOGIN_ATTEMPTS} times (authentication error): "
                                       "log in again on this machine with the agent CLI, then resume the run") from exc
            waited = _wait_for_new_login(login_before)
            print(f"[agent] {step}: the agent's login was refused; "
                  + (f"the login on this machine was renewed after {waited:.0f}s, trying again" if waited is not None
                     else f"no renewed login after {LOGIN_WAIT_SECONDS:.0f}s, trying again anyway"), flush=True)
    raise AssertionError("unreachable")


def codex_argv(agent: dict[str, Any], choice: models.Choice, cwd: Path,
               writable_dirs: tuple[Path, ...] = (), answer_file: Path | None = None) -> list[str]:
    """`codex exec`: it has no flag for reasoning effort, so effort goes through its config
    override `-c model_reasoning_effort=…`; it has no budget cap and reports no cost."""
    argv = ["codex", "exec"]
    if choice.model:
        argv += ["--model", choice.model]
    if choice.effort and choice.effort != "default":
        argv += ["-c", f"model_reasoning_effort={choice.effort}"]
    argv += ["--sandbox", str(agent["sandbox"]), "--cd", str(cwd)]
    if agent["sandbox"] == "workspace-write":
        for directory in writable_dirs:
            if not directory.resolve().is_relative_to(cwd.resolve()):
                argv += ["--add-dir", str(directory)]
    # --json streams one JSON event per line to stdout (the run's raw.jsonl); the final answer
    # goes to a file, never into the stream, so the step's output is exactly the agent's answer.
    if answer_file is not None:
        argv += ["--output-last-message", str(answer_file)]
    return argv + ["--json", "-"]


def _run_codex(agent: dict[str, Any], prompt: str, choice: models.Choice, cwd: Path, env_stack: Any,
               step: str, raw_path: Path) -> str:
    writable_dirs = ()
    if agent["sandbox"] == "workspace-write" and not getattr(env_stack, "read_only", False):
        writable_dirs = getattr(env_stack, "writable_dirs", ())
        for directory in writable_dirs:
            directory.mkdir(parents=True, exist_ok=True)
    answer_file = raw_path.with_name("codex-last-message")
    answer_file.parent.mkdir(parents=True, exist_ok=True)
    answer_file.unlink(missing_ok=True)
    argv = codex_argv(agent, choice, cwd, writable_dirs, answer_file)
    _run_process(env_stack.wrap_agent(agent_argv(env_stack, argv)), cwd=cwd,
                 env=env_stack.process_env(), stdin_text=prompt, timeout=int(agent["timeout"]), step=step,
                 raw_path=raw_path)
    try:
        return answer_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        raise StepFailed(step, "codex wrote no final answer (the stream is in raw.jsonl)")
    finally:
        answer_file.unlink(missing_ok=True)


def _run_custom(agent: dict[str, Any], prompt: str, choice: models.Choice, cwd: Path, env_stack: Any,
                step: str, raw_path: Path) -> str:
    template = str(agent.get("command") or "")
    if not template:
        raise LayerError(f"custom agent {agent.get('id')!r} has an empty command")
    shell_command = template.replace("{model}", choice.model).replace("{cwd}", str(cwd))
    return _run_process(env_stack.wrap_agent(agent_argv(env_stack, ["bash", "-c", shell_command])), cwd=cwd,
                        env=env_stack.process_env(), stdin_text=prompt, timeout=int(agent["timeout"]),
                        step=step, raw_path=raw_path)


# ---------------------------------------------------------------- the grok CLI (the layer's agent switch)

_grok_help: dict[str, str] = {}


def grok_help(env_stack: Any = None) -> str:
    """`grok --help` (stdout and stderr) where the call runs: inside the run's container when the agent
    runs there, else on this machine. "" when the CLI is missing or fails; cached per place."""
    inside = bool(getattr(env_stack, "agent_inside", False))
    key = f"container:{id(env_stack)}" if inside else "host"
    if key not in _grok_help:
        argv = env_stack.wrap_agent(["grok", "--help"]) if inside else ["grok", "--help"]
        try:
            done = subprocess.run(argv, capture_output=True, text=True, timeout=60 if inside else 15, check=False)
            _grok_help[key] = f"{done.stdout or ''}\n{done.stderr or ''}" if done.returncode == 0 else ""
        except (OSError, subprocess.TimeoutExpired):
            _grok_help[key] = ""
    return _grok_help[key]


def grok_supports(flag: str, env_stack: Any = None) -> bool:
    """True when the installed grok CLI lists `flag` (older CLIs lack `--add-dir` and `--no-memory`)."""
    return flag in grok_help(env_stack)


def require_grok(env_stack: Any, step: str, agent_from: str) -> None:
    """A clear step error when the grok CLI the agent switch chose is not where the call runs. A
    sandboxed agent is never moved to the host."""
    if grok_help(env_stack):
        return
    if getattr(env_stack, "agent_inside", False):
        where, install = ("in the run's container", "install it and rebuild the sandbox image with `al gen` "
                          "and a new run")
    else:
        where, install = "on this machine", "install it"
    raise StepFailed(step, f"the agent of this layer is set to grok ({agent_from}), but the grok CLI is not "
                           f"available {where}: {install}, or set the agent back to claude-code on the "
                           "dashboard's Models panel")


def grok_argv(layer: Any, agent: dict[str, Any], choice: models.Choice, prompt_path: Path, cwd: Path,
              env_stack: Any = None) -> list[str]:
    """Headless `grok` that prints Claude Code stream-json. The prompt is a file (a template's `---`
    front matter must not be read as an option). Flags the installed CLI does not list are left off."""
    argv = ["grok", "--output-format", "streaming-messages-json", "--verbatim", "--cwd", str(cwd),
            "--permission-mode", str(agent["permissionMode"]), "--max-turns", str(agent["maxTurns"]),
            "--prompt-file", str(prompt_path)]
    if choice.model:
        argv += ["--model", choice.model]
    if choice.effort and choice.effort != "default":
        argv += ["--effort", choice.effort]
    if grok_supports("--add-dir", env_stack):
        argv += ["--add-dir", str(layer.layer_dir)]
    if (agent.get("safeMode") or isolated()) and grok_supports("--no-memory", env_stack):
        argv.append("--no-memory")
    return argv


def _run_grok(layer: Any, agent: dict[str, Any], choice: models.Choice, cwd: Path, env_stack: Any,
              step: str, raw_path: Path) -> str:
    tag = f"{step}-{uuid.uuid4().hex[:12]}"
    # GROK_MEMORY is on the argv, not only in the environment: an agent inside the container does not
    # inherit the subprocess environment
    argv = ["env", f"{CALL_TAG_ENV}={tag}", *(["GROK_MEMORY=0"] if agent.get("safeMode") or isolated() else []),
            *grok_argv(layer, agent, choice, raw_path.parent / "prompt.md", cwd, env_stack)]
    env = {key: value for key, value in os.environ.items() if key not in _STRIPPED_ENV}
    env.update(env_stack.env)
    stdout = _run_process(env_stack.wrap_agent(agent_argv(env_stack, argv)), cwd=cwd, env=env, stdin_text="",
                          timeout=int(agent["timeout"]), step=step, raw_path=raw_path, result_tag=tag,
                          env_stack=env_stack)
    return parse_stream_json_result(stdout, step, who="grok")


# ---------------------------------------------------------------- the pi CLI (the layer's agent switch)

PI_STREAM = Path(__file__).with_name("pi_stream.py")   # runs `pi --mode json`, prints Claude stream-json


def require_pi(env_stack: Any, step: str, agent_from: str) -> None:
    """A clear step error when the pi CLI the agent switch chose is not where the call runs: inside the
    run's container (the image installs it, tools/al CLI_PINS["pi"]) or on the host."""
    if bool(getattr(env_stack, "agent_inside", False)):
        try:
            done = subprocess.run(env_stack.wrap_agent(["pi", "--version"]), capture_output=True, text=True,
                                  timeout=60, check=False)
            ok = done.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            ok = False
        if not ok:
            raise StepFailed(step, f"the agent of this layer is set to pi ({agent_from}), but the pi CLI is not in "
                                   "the run's container: run `al gen` so the image installs it (it needs network "
                                   "while it builds), or switch the agent back in the dashboard's Models panel")
        return
    if not shutil.which(os.environ.get("AL_PI_PROGRAM", "pi")):
        raise StepFailed(step, f"the agent of this layer is set to pi ({agent_from}), but the pi CLI is not "
                               "installed on this host (npm i -g @earendil-works/pi-coding-agent), or switch "
                               "the agent back in the dashboard's Models panel")


def pi_argv(agent: dict[str, Any], choice: models.Choice, prompt_path: Path, cwd: Path) -> list[str]:
    """`python3 pi_stream.py …`: headless pi translated to Claude Code stream-json. The prompt is a file."""
    argv = [sys.executable, str(PI_STREAM), "--cwd", str(cwd), "--prompt-file", str(prompt_path)]
    if choice.model:
        argv += ["--model", choice.model]
    effort = choice.effort if choice.effort and choice.effort != "default" else os.environ.get("AL_PI_THINKING", "low")
    argv += ["--thinking", effort]
    if agent.get("safeMode") or isolated():
        argv.append("--isolated")
    return argv


def _run_pi(layer: Any, agent: dict[str, Any], choice: models.Choice, cwd: Path, env_stack: Any,
            step: str, raw_path: Path) -> str:
    tag = f"{step}-{uuid.uuid4().hex[:12]}"
    argv = ["env", f"{CALL_TAG_ENV}={tag}", *pi_argv(agent, choice, raw_path.parent / "prompt.md", cwd)]
    if getattr(env_stack, "agent_inside", False):
        # the translator stays on the host (it needs only Python); pi itself runs in the run's container,
        # as the run's sandbox identity, with the call tag so a stop reaches it there too
        inner = env_stack.wrap_agent(agent_argv(env_stack, ["env", f"{CALL_TAG_ENV}={tag}", "pi"]))
        argv += ["--pi-argv", json.dumps(inner)]
    env = {key: value for key, value in os.environ.items() if key not in _STRIPPED_ENV}
    env.update(env_stack.env)
    stdout = _run_process(argv, cwd=cwd, env=env, stdin_text="", timeout=int(agent["timeout"]), step=step,
                          raw_path=raw_path, result_tag=tag, env_stack=env_stack)
    return parse_stream_json_result(stdout, step, who="pi")


# ---------------------------------------------------------------- mock agent

def find_mock_script(layer: Any, state: Any, agent: dict[str, Any], step_name: str) -> Path | None:
    directory = Path(layer.layer_dir) / str(agent.get("scriptDir") or "mock")
    for candidate in (directory / state.adw / f"{step_name}.json", directory / f"{step_name}.json"):
        if candidate.is_file():
            return candidate
    return None


def _load_mock_script(script: Path, step: str) -> dict[str, Any]:
    try:
        data = json.loads(script.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise StepFailed(step, f"invalid mock script {script}: {exc}") from exc
    if not isinstance(data, dict):
        raise StepFailed(step, f"mock script {script} must be a JSON object")
    unknown = set(data) - _MOCK_KEYS
    if unknown:
        raise StepFailed(step, f"mock script {script} has unknown keys {sorted(unknown)}")
    if not isinstance(data.get("output", ""), str):
        raise StepFailed(step, "mock output must be a string")
    for key in ("files", "raw_files", "layer_files"):
        mapping = data.get(key, {})
        if not isinstance(mapping, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in mapping.items()):
            raise StepFailed(step, f"mock {key} must map relative paths to string content")
    delete = data.get("delete", [])
    if not isinstance(delete, list) or not all(isinstance(item, str) for item in delete):
        raise StepFailed(step, "mock delete must be a list of relative paths")
    if not isinstance(data.get("commit", False), bool):
        raise StepFailed(step, "mock commit must be a boolean")
    cost = data.get("cost")
    if cost is not None and (isinstance(cost, bool) or not isinstance(cost, (int, float)) or cost < 0):
        raise StepFailed(step, "mock cost must be a number of US dollars >= 0")
    if not isinstance(data.get("fail", ""), str):
        raise StepFailed(step, "mock fail must be a string (the failure reason)")
    replay = data.get("events", [])
    if not isinstance(replay, list) or not all(isinstance(item, dict) for item in replay):
        raise StepFailed(step, "mock events must be a list of JSON objects (stream-json events)")
    return data


def _inside(root: Path, relative: str, step: str) -> Path:
    root = root.resolve()
    target = (root / relative).resolve()
    if not target.is_relative_to(root) or target == root:
        raise StepFailed(step, f"mock path {relative!r} escapes {root}")
    return target


def _write_files(root: Path, files: dict[str, str], variables: dict[str, str], args: list[str], step: str,
                 verbatim: bool = False) -> None:
    for relative, content in files.items():
        target = _inside(root, relative, step)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content if verbatim else render(content, variables, args), encoding="utf-8")


def _delete_paths(root: Path, paths: list[str], step: str) -> None:
    for relative in paths:
        target = _inside(root, relative, step)
        if target.is_dir():
            shutil.rmtree(target)
        elif target.exists():
            target.unlink()


def _git(worktree: Path, args: list[str], step: str) -> None:
    result = subprocess.run(["git", "-C", str(worktree), "-c", "user.name=adw", "-c", "user.email=adw@localhost", *args],
                            capture_output=True, text=True, timeout=GIT_TIMEOUT, check=False)
    if result.returncode != 0:
        raise StepFailed(step, f"git {' '.join(args)} failed: {(result.stderr or result.stdout).strip()}")


@contextmanager
def _host_agent_guard(env_stack: Any) -> Iterator[None]:
    """An agent that runs on the HOST in a sandboxed run's worktree runs its own git there and
    trusts the worktree's `.git` file, which code in the container can rewrite. So before the
    agent starts, the git metadata is verified, and the container stays frozen until it is done."""
    sandbox = getattr(env_stack, "sandbox", None)
    if sandbox is None or getattr(env_stack, "agent_inside", False):
        yield
        return
    with gitsafe.session(sandbox):
        yield


def _commit_all(worktree: Path, step: str, env_stack: Any = None) -> None:
    sandbox = getattr(env_stack, "sandbox", None)
    if sandbox is not None:                      # sandboxed run: never trust the worktree's .git file
        gitsafe.run(sandbox, ["add", "-A"], step)
        if gitsafe.run(sandbox, ["status", "--porcelain"], step).stdout.strip():
            gitsafe.run(sandbox, ["-c", "user.name=adw", "-c", "user.email=adw@localhost", "commit", "-m", f"adw: {step}"], step)
        return
    _git(worktree, ["add", "-A"], step)
    status = subprocess.run(["git", "-C", str(worktree), "status", "--porcelain"], capture_output=True,
                            text=True, timeout=GIT_TIMEOUT, check=True)
    if status.stdout.strip():
        _git(worktree, ["commit", "-m", f"adw: {step}"], step)


def _synthesise(layer: Any, state: Any, step: str, command: dict[str, Any]) -> str:
    output = command.get("output")
    template = command.get("template")
    if output == "path":
        plan = Path(layer.layer_dir) / "specs" / state.adw_id / f"plan-{state.adw_id}-{step}.md"
        plan.parent.mkdir(parents=True, exist_ok=True)
        plan.write_text(f"# Plan ({step})\n\nMock plan for adw {state.adw_id}.\n\n## Task\n\n{state.prompt}\n",
                        encoding="utf-8")
        return str(plan)
    if output == "json" and template == "classify":
        return json.dumps({"class": "chore", "adw": "", "model_set": "base", "slug": "mock-task"})
    if output == "json" and template == "review":
        return json.dumps({"success": True, "summary": "mock review: no issues", "issues": []})
    if output == "json" and template == "decide":
        return json.dumps({"action": "ask-human", "summary": "mock decider: no decision", "explanation": "mock",
                           "instructions": "", "from_step": ""})
    if template == "resolve-conflicts":
        # a dry run without a mock script resolves nothing: markers that remain then fail the step
        report = json.dumps({"resolved": [], "regenerated": [], "undecidable": []})
        return f"mock: {step}: nothing resolved\n\n```json\n{report}\n```\n"
    return f"mock: {step} ok"


def _run_mock(layer: Any, state: Any, agent: dict[str, Any], step: str, command: dict[str, Any],
              args: list[str], raw_path: Path, env_stack: Any = None) -> str:
    script = find_mock_script(layer, state, agent, step)
    if script is None:
        output = _synthesise(layer, state, step, command)
        raw_path.write_text(json.dumps({"synthesised": True, "output": output}) + "\n", encoding="utf-8")
        return output
    data = _load_mock_script(script, step)
    lines = [json.dumps({"script": str(script), **{k: v for k, v in data.items() if k != "events"}})]
    # scripted stream-json events (e.g. the CLI's init and rate_limit_event lines) go in as they are
    lines += [json.dumps(event) for event in data.get("events", [])]
    if data.get("cost") is not None:
        # a scripted cost is reported the way Claude Code reports it: in a final `result` event
        lines.append(json.dumps({"type": "result", "subtype": "success", "is_error": False,
                                 "total_cost_usd": data["cost"], "num_turns": 1, "result": data.get("output", "")}))
    raw_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    variables = template_variables(layer, state)
    worktree = work_dir(layer, state)
    _write_files(worktree, data.get("files", {}), variables, args, step)
    _write_files(worktree, data.get("raw_files", {}), {}, [], step, verbatim=True)  # e.g. a template: no ${…} rendering
    _write_files(Path(layer.layer_dir), data.get("layer_files", {}), variables, args, step)
    _delete_paths(worktree, data.get("delete", []), step)
    if data.get("commit"):
        _commit_all(worktree, step, env_stack)
    if data.get("fail"):
        raise StepFailed(step, str(data["fail"]))
    return render(data.get("output", f"mock: {step} ok"), variables, args)


# ---------------------------------------------------------------- output handling

def extract_json(output: str, step: str) -> dict[str, Any]:
    """The JSON object of an agent's answer: the last ```json fenced block; when that does not parse,
    the text from the last ```json to the last fence (a string inside the object may itself contain
    a code fence, which ends the short match too early); else the outermost {...} of the output."""
    blocks = _FENCED_JSON.findall(output)
    candidates: list[str] = [blocks[-1].strip()] if blocks else []
    opening = max(output.rfind("```json"), output.rfind("```JSON"))
    closing = output.rfind("```")
    if 0 <= opening < closing:
        candidates.append(output[opening + len("```json"):closing].strip())
    candidates.append(output[output.find("{"): output.rfind("}") + 1])
    candidates = [candidate for candidate in dict.fromkeys(candidates) if candidate]
    if not candidates:
        raise StepFailed(step, "agent output contains no JSON object")
    first_error: json.JSONDecodeError | None = None
    value: Any = None
    for candidate in candidates:
        try:
            value = json.loads(candidate, strict=False)   # strict=False: a raw line break inside a string is accepted
            first_error = None
            break
        except json.JSONDecodeError as exc:
            first_error = first_error or exc
    if first_error is not None:
        exc = first_error
        raise StepFailed(step, f"agent output JSON is invalid: {exc}") from exc
    if not isinstance(value, dict):
        raise StepFailed(step, "agent output JSON must be an object")
    return value


def validate_review_verdict(obj: dict[str, Any], step: str) -> None:
    if not isinstance(obj.get("success"), bool):
        raise StepFailed(step, "review JSON requires boolean 'success'")
    if not isinstance(obj.get("summary"), str):
        raise StepFailed(step, "review JSON requires string 'summary'")
    issues = obj.get("issues")
    if not isinstance(issues, list):
        raise StepFailed(step, "review JSON requires list 'issues'")
    for issue in issues:
        if not isinstance(issue, dict) or issue.get("severity") not in SEVERITIES:
            raise StepFailed(step, f"review issue needs severity in {SEVERITIES}: {issue!r}")
        if not isinstance(issue.get("description"), str) or not isinstance(issue.get("resolution"), str):
            raise StepFailed(step, f"review issue needs string description and resolution: {issue!r}")
        if "criterion" in issue and not isinstance(issue["criterion"], str):
            raise StepFailed(step, f"review issue criterion must be a string: {issue!r}")
        if "kind" in issue and issue["kind"] not in ISSUE_KINDS:
            raise StepFailed(step, f"review issue kind must be one of {ISSUE_KINDS}: {issue!r}")


def _validate_json(obj: dict[str, Any], template: str, step: str) -> None:
    if template == "classify" and obj.get("class") not in CLASSES:
        raise StepFailed(step, f"classify JSON requires 'class' in {CLASSES}, got {obj.get('class')!r}")
    if template == "review":
        validate_review_verdict(obj, step)


def _resolve_path_output(layer: Any, state: Any, output: str, step: str) -> str:
    last = next((line.strip() for line in reversed(output.splitlines()) if line.strip()), "")
    if not last:
        raise StepFailed(step, "path output is empty")
    for base in (Path(layer.layer_dir), work_dir(layer, state)):
        candidate = (base / last).resolve()
        if candidate.is_file():
            return str(candidate)
    raise StepFailed(step, f"path output does not name an existing file: {last!r}")


def process_output(layer: Any, state: Any, command: dict[str, Any], output: str, step: str) -> str:
    kind = command.get("output", "text")
    if kind == "json":
        obj = extract_json(output, step)
        _validate_json(obj, str(command.get("template", "")), step)
        return json.dumps(obj, separators=(",", ":"))
    if kind == "path":
        return _resolve_path_output(layer, state, output, step)
    if kind == "text":
        return output
    raise LayerError(f"command {command.get('name')!r} has unknown output type {kind!r}")


# ---------------------------------------------------------------- entry point

def _render_prompt(layer: Any, state: Any, command_name: str, command: dict[str, Any], args: list[str]) -> str:
    folder = "hops" if command["isHop"] else "commands"
    path = Path(layer.layer_dir) / folder / f"{command_name}.md"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise StepFailed(command_name, f"cannot read template {path}: {exc}") from exc
    return render(text, template_variables(layer, state), args)


NO_BACKGROUND_RULE = """## This step ends when your turn ends

Nothing runs after your final message, and no later turn reads what a background command prints. \
Run every command in the foreground with a timeout; never start one in the background (`&`, `nohup`, \
`run_in_background`). Leave long test suites to the run's own checks, which run after you. Commands \
still running when you finish are stopped.
"""
# The rule of a prompt that carries the "Long commands" section (build, test and check prompts): the
# one background command that section describes is allowed, everything else stays as above.
LONG_COMMAND_HEADING = "## Long commands"
LONG_COMMAND_RULE = """## This step ends when your turn ends

Nothing runs after your final message, and no later turn reads what a background command prints. \
Run every command in the foreground, except a long suite started and waited for as "Long commands" \
below says; never use `run_in_background`. Commands still running when you finish are stopped.
"""
# Added (after rendering, so no ${…} variables) to a step that may commit when the agent runs inside
# the run's container: what git shows there is the sandbox's design, not a defect of the run.
SANDBOXED_COMMIT_NOTE = """## Committing in this sandbox

This run is sandboxed. All of the following is expected; none of it is a problem to fix or to report:

- HEAD is detached and the run's branch does not exist here yet. "The branch you are on" means this \
detached HEAD: commit on it.
- The shared repository (its refs and `packed-refs`) is read-only here, and new objects go to this \
run's own object store. After this step the host checks the commit, imports it and creates the run's \
branch when the run ships.
- `git commit` may print `error: Unable to create '…/packed-refs.lock': Read-only file system`. git \
prints it while clearing a leftover marker after the commit is made; the commit is complete. Confirm \
with `git log -1`.
- The identity `adw <adw@localhost>` is already set. Do not set a name or an email and do not pass \
`--author`.
- Never run `git branch`, `git switch -c`, `git checkout -b` or `git update-ref`, and do not try to \
make anything writable.

In your report give the commit hash and subject and say that the host creates the run's branch at \
ship. Do not list anything above as a warning.
"""
_FRONT_MATTER = re.compile(r"^---\n.*?\n---\n", re.DOTALL)


def with_rules(prompt: str, note: str = "") -> str:
    """`prompt` with the rule right after its front matter, or at its start without one: LONG_COMMAND_RULE
    when a line of the prompt is LONG_COMMAND_HEADING (it carries the "Long commands" section, so the
    two never contradict), else NO_BACKGROUND_RULE; a non-empty `note` (SANDBOXED_COMMIT_NOTE) follows
    the rule."""
    match = _FRONT_MATTER.match(prompt)
    at = match.end() if match else 0
    extra = note + "\n" if note else ""
    rule = LONG_COMMAND_RULE if LONG_COMMAND_HEADING in prompt.splitlines() else NO_BACKGROUND_RULE
    return prompt[:at] + rule + "\n" + extra + prompt[at:]


# ---------------------------------------------------------------- Grok keys (the agent switch and the limit fallback)

GROK_KEY_NAMES = ("XAI_API_KEY", "GROK_API_KEY")
REDACTED = "<redacted>"


def grok_env_file() -> Path:
    return Path.home() / ".claude" / ".env"


def grok_secrets() -> tuple[str, ...]:
    """The non-empty values of the Grok key names, from the environment and from ~/.claude/.env.
    Only used to redact them; never stored and never put into os.environ."""
    found = [os.environ.get(name, "") for name in GROK_KEY_NAMES]
    try:
        values = localenv.parse(grok_env_file().read_text(encoding="utf-8", errors="replace"))[0]
    except (OSError, ValueError):
        values = {}
    found += [values.get(name, "") for name in GROK_KEY_NAMES]
    return tuple(sorted({v for v in found if v}, key=len, reverse=True))


# the key names of the hosted providers a pi model chain may call; their values are redacted from a pi call's
# error, raw.jsonl, stderr.log and output.txt (a provider's error text may echo the key)
PI_SECRET_ENV = ("OPENROUTER_API_KEY",)


def pi_secrets() -> tuple[str, ...]:
    """The non-empty values of PI_SECRET_ENV in the environment; only used to redact them."""
    return tuple(sorted({v for v in (os.environ.get(name, "") for name in PI_SECRET_ENV) if v}, key=len, reverse=True))


def pi_refusal(raw_path: Path) -> dict[str, Any] | None:
    """The `refusal` pi_stream put on a pi call's result event ({"reason", "until"}), or None: the call
    was refused by pi or its provider, not failed by the task."""
    refused = (last_result(raw_path) or {}).get("refusal")
    return refused if isinstance(refused, dict) and isinstance(refused.get("reason"), str) else None


def _raw_name(model: str) -> str:
    """The file name a refused call's transcript is kept under: raw.<model>.jsonl, file-safe."""
    return "raw." + re.sub(r"[^A-Za-z0-9._-]", "_", model) + ".jsonl"


def _scrub(text: str, secrets: tuple[str, ...]) -> str:
    for secret in secrets:
        text = text.replace(secret, REDACTED)
    return text


def _scrub_files(paths: list[Path], secrets: tuple[str, ...]) -> None:
    """Rewrite each existing file that holds a secret with the secret redacted; never raises."""
    if not secrets:
        return
    for path in paths:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
            if any(secret in text for secret in secrets):
                path.write_text(_scrub(text, secrets), encoding="utf-8")
        except OSError:
            pass


def run_agent(layer: Any, state: Any, step_name: str, command_name: str, args: list[str],
              model_set: str, env_stack: Any, agent_id: str = "", tier_from: str = "command") -> str:
    """Render the command/hop, run it on the ADW's agent (mock when dry-run) and return the processed output.

    `model_set` is the tier the call asks for and `tier_from` why (step / request / command); the
    run's overrides may replace both (see models.py). Spending limits are checked before and after
    the call (see budget.py), and so is what the CLI says about subscription usage (see usage.py)."""
    command = layer.command(command_name)
    prompt = _render_prompt(layer, state, command_name, command, args)
    return run_prompt(layer, state, step_name, command, prompt, model_set, env_stack, agent_id, tier_from, args)


def run_prompt(layer: Any, state: Any, step_name: str, command: dict[str, Any], prompt: str, model_set: str,
               env_stack: Any, agent_id: str = "", tier_from: str = "command", args: list[str] | None = None,
               directory: Path | None = None, fallback: dict[str, str] | None = None,
               retry: dict[str, Any] | None = None) -> str:
    """Run an already rendered `prompt` on the ADW's agent (mock when dry-run) and return the
    processed output. `command` gives the output type and the template (a declared command, or one
    the runtime holds itself, such as the decider's: see decide.py). Budget, usage, events and the
    transcript are exactly those of run_agent. `directory` is where prompt.md, raw.jsonl and
    output.txt go (default: the step's directory in the run), for a call that has no run.

    Which agent, kind, tier and model the call runs on is models.route: the declared agent, or the
    grok agent when the layer's agent switch (--agent, AL_AGENT, agents/settings/agent.json) chose it
    for a claude-code agent, or the target of a limit fallback. A call the CLI refuses at a usage or
    rate limit is retried once on what models.after_limit names (`fallback` is set on that retry):
    Fable → Opus 5.5 (models.FALLBACK_MODELS; a known reset time is remembered with usage.remember,
    so later calls go straight to the fallback until then), Opus 5.5 → the layer's declared `grok`
    agent on its strongest tier (models.LIMIT_FALLBACK_AGENTS). A grok call, chosen or fallback, has
    no further hop: a limit or any error on it stops the step. The values of the Grok keys are
    redacted from a grok call's error, raw.jsonl, stderr.log and output.txt before anything is
    recorded, and so are those of PI_SECRET_ENV from a pi call's.

    A pi call whose tier has a model chain (models.chain_of) that pi or its provider refused (the
    `refusal` pi_stream puts on the result: a 429, 402, 5xx, 401/403, an unreachable provider or a
    local server that did not come up) is retried once on the next model of the chain
    (models.next_in_chain), recorded as the Claude hop is; a known reset is remembered. The retry
    skips models remembered as limited; when every remaining model is, the step stops as on the last
    model. It never hops on a task failure, and a refusal on the chain's last model stops the step.

    A Claude Code call whose final result names a transient API error (TRANSIENT_API_ERRORS: a lost
    connection) is retried, at most TRANSIENT_RETRIES times, after a pause (TRANSIENT_BACKOFF, or
    AL_AGENT_RETRY_SECONDS): first by resuming its session with RESUME_PROMPT (`--resume`), and when
    the resume ends without a usable result, by running the step again from its prompt. `retry` is
    set on such a call (`{"n": retries so far, "session": the session to resume or ""}`). Each attempt
    is a recorded agent call whose cost is counted, its transcript is kept as raw.retry-<n>.jsonl, and
    an `agent.retry` event says what was done. A limit refusal, a budget stop, an agent of another
    kind and every other error are never retried this way."""
    args = list(args or [])
    as_given = prompt  # the retry on the fallback gets the prompt before with_rules, so the rules are added once
    if directory is None:
        directory = step_dir(layer, state, step_name)
    else:
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
    # a step that may commit, run by an agent inside the container, is told what the sandbox looks like
    note = SANDBOXED_COMMIT_NOTE if getattr(env_stack, "agent_inside", False) and (
        command.get("template") == "commit" or bool(command.get("mayCommit", False))) else ""
    prompt = with_rules(prompt, note)  # prompt.md and the agent's stdin are the same text
    retries = int((retry or {}).get("n") or 0)
    session = str((retry or {}).get("session") or "")
    if session:
        prompt = with_rules(RESUME_PROMPT)   # a resumed session has the step's prompt already; prompt.md keeps it
    else:
        (directory / "prompt.md").write_text(prompt, encoding="utf-8")
    raw_path = directory / "raw.jsonl"
    # A step may name its own agent (`#:agent`), e.g. a cheaper model for a commit step or a
    # different vendor for an independent look; otherwise the ADW's agent runs it.
    declared = layer.option("agents", agent_id or layer.adw(state.adw)["agent"])
    route = models.route(layer, declared, model_set, tier_from, state.overrides, dry_run=state.dry_run,
                         fallback=fallback, remembered=lambda model: usage.remembered(layer.layer_dir, model))
    agent, kind, choice, fallback = route.agent, route.kind, route.choice, route.fallback
    grok_hop = route.agent_from == "fallback"
    if kind == "grok":
        require_grok(env_stack, step_name, route.agent_from)   # before anything is recorded
    if kind == "pi":
        require_pi(env_stack, step_name, route.agent_from)     # before anything is recorded
    used = {"agent": str(agent["id"]), "agent_kind": kind, "model": "" if state.dry_run else choice.model}
    why = {"tier": choice.tier, "tier_from": choice.tier_from, "model_from": choice.model_from,
           "effort": choice.effort}
    if route.chosen:
        why["agent_from"] = route.agent_from   # the layer's agent switch sent this call to grok
    owner = next((r for r in reversed(state.steps) if r.get("status") == "running"), None)
    if owner is not None:
        if not route.chosen:
            owner.pop("agent_from", None)
        owner.update(used, **why)  # the step record names the agent, the tier and the model actually used
    ran_on = {"from": fallback["from"], "to": fallback["to"], "reason": fallback["reason"]} if fallback else None
    if ran_on and grok_hop:
        ran_on["agent"] = str(fallback["agent"])
    if owner is not None and ran_on:
        owner["ranOnFallback"] = models.GROK_FALLBACK_NOTE if grok_hop else dict(ran_on)
    span = {"step": step_name, "owner": str(owner.get("name")) if owner else "", **used, "model_set": choice.tier, **why}
    if not route.chosen:   # a call the agent switch sent to grok does not use the Claude subscription
        usage.before_call(layer, state, step_name)  # stops or waits at the layer's subscription usage threshold
    cap = budget.before_call(layer, state, step_name)  # raises when today's limit is reached: no call starts
    state.budget["cap_from"] = budget.cap_source(state, layer) if cap is not None else ""
    call = {"step": step_name, "owner": span["owner"], **used, **why, "status": "running", "cost": None}
    if ran_on:
        call["ranOnFallback"] = dict(ran_on)
    # The Bash time limit of a Claude Code call: the owning step's, the layer's, the environment's or
    # the built-in default (see bashlimit.py). The step record carries the last call's.
    limit = None
    if kind == "claude-code":
        declared = None
        if owner is not None:
            try:
                declared = next((s for s in layer.adw(state.adw).get("steps", [])
                                 if isinstance(s, dict) and s.get("name") == owner.get("name")), None)
            except LayerError:
                declared = None
        limit = bashlimit.resolve(agent, declared, command, str(owner.get("kind") or "") if owner else "",
                                  {**os.environ, **getattr(env_stack, "env", {})})
        if owner is not None:
            owner["bashLimit"] = dict(limit)
        call["bashLimit"] = dict(limit)
    state.agent_calls.append(call)
    if ran_on:
        events.say(f"[adw {state.adw_id}] step {step_name}: running on the fallback model {ran_on['to']} "
                   f"({ran_on['from']}: {ran_on['reason']})", "model.fallback", step=step_name,
                   **{"from": ran_on["from"], "to": ran_on["to"]}, reason=ran_on["reason"],
                   until=fallback.get("until") if fallback else None,
                   **({"agent": ran_on["agent"]} if "agent" in ran_on else {}))
    events.emit("agent.start", **span)
    started = time.monotonic()
    try:
        result = _call_agent(layer, state, agent, kind, step_name, command, prompt, args, choice, env_stack,
                             raw_path, directory, cap, bash_limit=limit, resume=session)
    except BaseException as exc:
        error = str(exc)
        secrets = (grok_secrets() if route.on_grok else ()) + (pi_secrets() if kind == "pi" else ())
        if secrets:
            _scrub_files([raw_path, raw_path.with_name("stderr.log"), directory / "output.txt"], secrets)
            error = _scrub(error, secrets)
        totals = transcript_totals(raw_path)
        found = _record_usage(layer, state, step_name, span["owner"], raw_path, kind)
        call.update(status="failed", cost=totals.get("cost"), billing=found["billing"])
        events.emit("agent.end", **span, status="failed", seconds=round(time.monotonic() - started, 3),
                    error=error[:500], billing=found["billing"], **totals)
        if isinstance(exc, (StepFailed, LayerError)):
            hit = usage.rejection(found)
            limit = f"limit:{hit['window']}" if hit else ("limit:provider" if usage.provider_limit(str(exc)) else "")
            if (type(exc) is StepFailed and kind == "claude-code" and not limit and hit is None
                    and retries < TRANSIENT_RETRIES):
                ended = last_result(raw_path)
                reason = transient_api_error(ended)
                if reason or (session and (ended is None or ended.get("is_error") is True)):
                    # the API connection was lost (or the session it was lost in could not be resumed): the
                    # work is not wrong. Resume the session, else run the step again; the call is still counted
                    budget.add_cost(state, agent, totals.get("cost"), found["billing"])
                    again = str((ended or {}).get("session_id") or "") if reason else ""
                    try:
                        raw_path.replace(raw_path.with_name(f"raw.retry-{retries + 1}.jsonl"))  # keep the transcript
                    except OSError:
                        pass  # the transcript is gone or cannot be moved; the retry writes its own
                    wait = retry_seconds(retries + 1)
                    events.say(f"[adw {state.adw_id}] step {step_name}: the API connection was lost "
                               f"({reason or 'the session could not be resumed'}); retry {retries + 1} of "
                               f"{TRANSIENT_RETRIES} in {wait:g}s, "
                               + ("resuming the session" if again else "running the step again"), "agent.retry",
                               step=step_name, attempt=retries + 1, of=TRANSIENT_RETRIES,
                               reason=reason or "resume-failed", mode="resume" if again else "rerun", wait=wait)
                    time.sleep(wait)
                    return run_prompt(layer, state, step_name, command, as_given, model_set, env_stack, agent_id,
                                      tier_from, args, directory, fallback=fallback,
                                      retry={"n": retries + 1, "session": again})
            refused_by = pi_refusal(raw_path) if kind == "pi" else None
            if refused_by:
                # pi or its provider refused the call (not the task failing): retry it once on the next
                # model of the tier's chain; a reset time the provider named is remembered
                if refused_by.get("until") and not state.dry_run:
                    usage.remember(layer.layer_dir, choice.model, str(refused_by["until"]), refused_by["reason"],
                                   state.adw_id, step_name)
                hop = models.next_in_chain(route, model_set, refused_by["reason"], state.overrides,
                                           remembered=lambda model: usage.remembered(layer.layer_dir, model))
                if hop:
                    budget.add_cost(state, agent, totals.get("cost"), found["billing"])
                    try:
                        raw_path.replace(raw_path.with_name(_raw_name(choice.model)))  # keep the refused transcript
                    except OSError:
                        pass  # the transcript is gone or cannot be moved; the retry writes its own
                    return run_prompt(layer, state, step_name, command, as_given, model_set, env_stack, agent_id,
                                      tier_from, args, directory, fallback=hop)
            hop = models.after_limit(layer, route, limit, state.overrides) if limit else None
            if limit and not hop:
                # the grok hop is refused under a cost limit (grok reports no cost): the step stops at
                # the Opus limit as it would with no grok agent, and its record says why
                refused = models.refused_fallback(layer, route, state.overrides)
                if refused:
                    if owner is not None:
                        owner["fallbackRefused"] = refused
                    call["fallbackRefused"] = refused
                    print(f"[adw {state.adw_id}] step {step_name}: {refused}", flush=True)
            if hop:
                # the model this call was routed to refused it at a limit: retry it once on what the
                # resolver names (Fable → Opus 5.5, Opus 5.5 → the layer's declared grok agent, the
                # owner's exception to the Opus 5.5 floor); the refused call is still
                # counted, and a reset time is remembered for a model hop only
                budget.add_cost(state, agent, totals.get("cost"), found["billing"])
                if "agent" not in hop and hit and hit.get("resets_at"):
                    usage.remember(layer.layer_dir, choice.model, str(hit["resets_at"]), limit, state.adw_id,
                                   step_name)
                try:
                    raw_path.replace(raw_path.with_name(_raw_name(choice.model)))  # keep the refused transcript
                except OSError:
                    pass  # the transcript is gone or cannot be moved; the retry writes its own
                return run_prompt(layer, state, step_name, command, as_given, model_set, env_stack, agent_id,
                                  tier_from, args, directory, fallback=hop)
            if hit is not None:
                # the CLI refused the call or cut it off at a subscription limit: that, not the
                # agent error it ended with, is the reason a person needs to see
                budget.add_cost(state, agent, totals.get("cost"), found["billing"])
                stop = usage.reached(state, step_name, hit)
                if choice.model and not state.dry_run:
                    state.usage["stopped"]["model"] = choice.model
                raise stop from exc
            # a call stopped by the CLI's own budget cap, or one that went over a limit and then
            # failed, is a budget stop: that is the reason a person needs to see
            budget.after_call(state, step_name, agent, totals.get("cost"), failed=True,
                              native_stop=_stopped_by_cap(raw_path, cap), billing=found["billing"])
        if type(exc) is StepFailed and error != str(exc):   # a RunStopped keeps its type
            raise StepFailed(exc.step, _scrub(exc.reason, secrets)) from None
        raise
    secrets = (grok_secrets() if route.on_grok else ()) + (pi_secrets() if kind == "pi" else ())
    if secrets:
        _scrub_files([raw_path, raw_path.with_name("stderr.log"), directory / "output.txt"], secrets)
        result = _scrub(result, secrets)
    totals = transcript_totals(raw_path)
    found = _record_usage(layer, state, step_name, span["owner"], raw_path, kind)
    call.update(status="passed", cost=totals.get("cost"), billing=found["billing"])
    events.emit("agent.end", **span, status="passed", seconds=round(time.monotonic() - started, 3),
                billing=found["billing"], **totals)
    budget.after_call(state, step_name, agent, totals.get("cost"), billing=found["billing"])
    return result


def _record_usage(layer: Any, state: Any, step_name: str, owner: str, raw_path: Path, kind: str) -> dict[str, Any]:
    """usage.record of a call; a grok transcript is not a Claude subscription report and is not read."""
    if kind in ("grok", "pi"):
        return {"billing": "", "api_key_source": None, "reports": []}
    return usage.record(layer, state, step_name, owner, raw_path)


def _stopped_by_cap(raw_path: Path, cap: float | None) -> bool:
    """True when the agent's final result event says the CLI's own budget cap ended the call."""
    if cap is None:
        return False
    subtype = str(transcript_totals(raw_path).get("subtype") or "")
    return "budget" in subtype.lower()


def transcript_totals(raw_path: Path) -> dict[str, Any]:
    """cost / turns / duration_ms from the last `result` event of a stream-json transcript (if any)."""
    totals: dict[str, Any] = {}
    event = last_result(raw_path)
    if event is not None:
        for key, name in (("total_cost_usd", "cost"), ("num_turns", "turns"), ("duration_ms", "duration_ms")):
            if isinstance(event.get(key), (int, float)) and not isinstance(event.get(key), bool):
                totals[name] = event[key]
        if isinstance(event.get("subtype"), str) and event.get("subtype") != "success":
            totals["subtype"] = event["subtype"]
    return totals


def _call_agent(layer: Any, state: Any, agent: dict[str, Any], kind: str, step_name: str, command: dict[str, Any],
                prompt: str, args: list[str], choice: models.Choice, env_stack: Any, raw_path: Path, directory: Path,
                cap: float | None = None, bash_limit: dict[str, Any] | None = None, resume: str = "") -> str:
    cwd = work_dir(layer, state)
    if kind == "mock":
        output = _run_mock(layer, state, agent, step_name, command, args, raw_path, env_stack)
    elif kind == "claude-code":
        with slots.slot(layer, "agents", f"adw {state.adw_id} step {step_name}"), _host_agent_guard(env_stack):
            output = _run_claude(layer, agent, prompt, choice, cwd, env_stack, step_name, raw_path, cap,
                                 bash_limit, resume=resume)
    elif kind == "codex":
        with slots.slot(layer, "agents", f"adw {state.adw_id} step {step_name}"), _host_agent_guard(env_stack):
            output = _run_codex(agent, prompt, choice, cwd, env_stack, step_name, raw_path)
    elif kind == "custom":
        with slots.slot(layer, "agents", f"adw {state.adw_id} step {step_name}"), _host_agent_guard(env_stack):
            output = _run_custom(agent, prompt, choice, cwd, env_stack, step_name, raw_path)
    elif kind == "grok":
        with slots.slot(layer, "agents", f"adw {state.adw_id} step {step_name}"), _host_agent_guard(env_stack):
            output = _run_grok(layer, agent, choice, cwd, env_stack, step_name, raw_path)
    elif kind == "pi":
        with slots.slot(layer, "agents", f"adw {state.adw_id} step {step_name}"):
            output = _run_pi(layer, agent, choice, cwd, env_stack, step_name, raw_path)
    else:
        raise LayerError(f"Unknown agent kind: {kind!r}")
    result = process_output(layer, state, command, output, step_name)
    (directory / "output.txt").write_text(result, encoding="utf-8")
    return result
