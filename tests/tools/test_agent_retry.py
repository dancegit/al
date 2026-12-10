"""A lost API connection does not fail `al scout --into` or `al author`: when the agent CLI's final result
says `is_error` with `api_error: "connection_failed"`, the step is retried at most twice
(al_tools.TRANSIENT_RETRIES), by resuming the session (`--resume`, the resume prompt on stdin). A limit
refusal is never retried. The real commands run a fake `claude` (set through AL_CLAUDE) that counts its
calls, records each argv and stdin and answers from a script; no pause is slept (AL_AGENT_RETRY_SECONDS=0).
tools/al_tools.py and the runtime (kit/runtime/adw_modules/agents.py) name the same transient errors."""
from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import AL, KIT, LAYER_TEMPLATE, ROOT, sh, status

sys.path.insert(0, str(ROOT / "tools"))
import al_tools  # noqa: E402
from fake_exec import write_executable  # noqa: E402

DEFINITION = LAYER_TEMPLATE.format(root="../notes", placement="(layer sibling)")
SESSION = "00000000-0000-4000-8000-00000000c0de"
LOST = {"type": "result", "subtype": "error_during_execution", "is_error": True, "api_error": "connection_failed",
        "result": "API Error: Connection lost mid-response", "session_id": SESSION}
DONE = {"type": "result", "subtype": "success", "is_error": False, "result": "done", "session_id": SESSION}
LIMIT = {"type": "result", "subtype": "success", "is_error": True,
         "result": "You've hit your limit · resets 3pm", "session_id": SESSION}

FAKE_CLAUDE = '''#!{python}
"""A stand-in for the claude CLI: counts its calls, records argv and stdin, answers from a script."""
import json, os, sys
RECORD = {record!r}
os.makedirs(RECORD, exist_ok=True)
prompt = sys.stdin.read()
n = len([name for name in os.listdir(RECORD) if name.startswith("call-")]) + 1
with open(os.path.join(RECORD, "call-%d.json" % n), "w") as handle:
    json.dump({{"argv": sys.argv[1:], "stdin": prompt}}, handle)
script = json.load(open(os.path.join(RECORD, "script.json")))
answer = script[min(n, len(script)) - 1]
if not answer.get("is_error") and "author-layer.md" in prompt:
    with open("agentic.rkt", "w") as handle:
        handle.write({definition!r})
print(json.dumps(answer), flush=True)
sys.exit(1 if answer.get("is_error") else 0)
'''


@pytest.fixture
def world(tmp_path: Path):
    """A scripted fake claude and the environment al runs in; `use(*results)` sets what each call answers."""
    record = tmp_path / "record"
    record.mkdir()
    fake = tmp_path / "bin" / "claude"
    fake.parent.mkdir()
    write_executable(fake, FAKE_CLAUDE.format(python=sys.executable, record=str(record), definition=DEFINITION))
    racket = al_tools.find("racket").path
    uv_cache = subprocess.run(["uv", "cache", "dir"], capture_output=True, text=True).stdout.strip()
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    env = {k: v for k, v in os.environ.items() if k not in ("AL_APP_ROOT", "CLAUDE_CONFIG_DIR", "AL_AGENT_PERSONAL")}
    env.update(HOME=str(home), XDG_CONFIG_HOME=str(home / ".config"), AL_CLAUDE=str(fake), AL_RACKET=racket,
               AL_AGENT_RETRY_SECONDS="0", **({"UV_CACHE_DIR": uv_cache} if uv_cache else {}))

    def use(*results: dict) -> None:
        (record / "script.json").write_text(json.dumps(list(results)))

    def calls() -> list[dict]:
        found = sorted(record.glob("call-*.json"), key=lambda p: int(p.stem.split("-")[1]))
        return [json.loads(p.read_text()) for p in found]
    return {"env": env, "use": use, "calls": calls}


def run_al(world, *args):
    return sh([AL, *args], env=world["env"])


def test_scout_retries_a_lost_connection_by_resuming(app, world):
    layer = app.with_name("notes.al")
    world["use"](DONE)
    assert run_al(world, "init", app).returncode == 0
    world["use"](LOST, DONE)
    cp = run_al(world, "scout", app, "--into", layer, "--agent", "claude-code", "--timeout", "60")
    assert cp.returncode == 0, f"{cp.stdout}\n{cp.stderr}"
    assert "retry 1 of 2: the API connection was lost (connection_failed); resuming the session in 0s" in cp.stdout
    assert "retry 2 of 2" not in cp.stdout
    first, second = world["calls"]()
    assert "--resume" not in first["argv"] and "scout-codebase.md" in first["stdin"]
    assert second["argv"][-2:] == ["--resume", SESSION]
    assert second["argv"][:-2] == first["argv"]                         # the same isolation, the same rules
    assert second["stdin"] == al_tools.RESUME_PROMPT
    assert status(app) == ""


def test_scout_retries_in_a_dashboard_job_too(app, world):
    layer = app.with_name("notes.al")
    world["use"](DONE)
    assert run_al(world, "init", app).returncode == 0
    world["use"](LOST, DONE)
    cp = run_al(world, "scout", app, "--into", layer, "--agent", "claude-code", "--timeout", "60", "--raw")
    assert cp.returncode == 0, f"{cp.stdout}\n{cp.stderr}"
    assert "retry 1 of 2: the API connection was lost (connection_failed); resuming the session in 0s" in cp.stdout.splitlines()
    assert len(world["calls"]()) == 2


def test_author_gives_up_after_two_retries(app, world):
    layer = app.with_name("notes.al")
    world["use"](DONE)
    assert run_al(world, "init", app).returncode == 0
    world["use"](LOST)
    cp = run_al(world, "author", layer)
    assert cp.returncode != 0
    assert "retry 1 of 2" in cp.stdout and "retry 2 of 2" in cp.stdout and "retry 3" not in cp.stdout
    calls = world["calls"]()
    assert len(calls) == 3
    assert "author-layer.md" in calls[0]["stdin"]
    assert [c["argv"][-2:] == ["--resume", SESSION] for c in calls] == [False, True, True]
    assert "the agent exited 1" in cp.stdout + cp.stderr
    assert not (layer / "agentic.rkt").exists()


def test_author_runs_the_step_again_when_the_session_cannot_be_resumed(app, world):
    layer = app.with_name("notes.al")
    world["use"](DONE)
    assert run_al(world, "init", app).returncode == 0
    gone = {"type": "result", "subtype": "error_during_execution", "is_error": True,
            "result": f"No conversation found with session ID: {SESSION}"}
    world["use"](LOST, gone, DONE)
    cp = run_al(world, "author", layer)
    assert cp.returncode == 0, f"{cp.stdout}\n{cp.stderr}"
    assert "retry 2 of 2: the session could not be resumed; running the step again" in cp.stdout
    first, second, third = world["calls"]()
    assert second["argv"][-2:] == ["--resume", SESSION]
    assert third["argv"] == first["argv"] and third["stdin"] == first["stdin"]
    assert "agentic.rkt compiles" in cp.stdout


def test_a_limit_refusal_is_not_retried(app, world):
    layer = app.with_name("notes.al")
    world["use"](DONE)
    assert run_al(world, "init", app).returncode == 0
    world["use"](LIMIT)
    cp = run_al(world, "author", layer)
    assert cp.returncode != 0
    assert len(world["calls"]()) == 1
    assert "retry" not in cp.stdout and "retry" not in cp.stderr


def test_tools_and_runtime_name_the_same_transient_errors():
    tree = ast.parse((KIT / "runtime" / "adw_modules" / "agents.py").read_text(encoding="utf-8"))
    runtime = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            if name in ("TRANSIENT_API_ERRORS", "TRANSIENT_RETRIES", "TRANSIENT_BACKOFF", "RESUME_PROMPT", "RETRY_ENV"):
                runtime[name] = ast.literal_eval(node.value)
    assert runtime == {"TRANSIENT_API_ERRORS": al_tools.TRANSIENT_API_ERRORS, "TRANSIENT_RETRIES": al_tools.TRANSIENT_RETRIES,
                       "TRANSIENT_BACKOFF": al_tools.TRANSIENT_BACKOFF, "RESUME_PROMPT": al_tools.RESUME_PROMPT,
                       "RETRY_ENV": al_tools.RETRY_ENV}
    assert runtime["TRANSIENT_API_ERRORS"] == ("connection_failed",) and runtime["TRANSIENT_RETRIES"] == 2
