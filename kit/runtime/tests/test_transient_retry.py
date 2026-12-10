"""A transient API error of the agent CLI is retried in the call path: a Claude Code call whose final
result says `is_error` with `api_error: "connection_failed"` ("API Error: Connection lost mid-response")
is retried at most twice (agents.TRANSIENT_RETRIES), first by resuming its session (`--resume`, the
resume prompt on stdin), and by running the step again when the resume ends without a usable result.
Each attempt is a recorded agent call, each retry an `agent.retry` event, and the transcript of a failed
attempt is kept as raw.retry-<n>.jsonl. A limit refusal and an ordinary error are never retried.

Git is real; the agent is a fake `claude` on PATH that counts its calls, records each argv and stdin and
answers from a script. No pause is slept (AL_AGENT_RETRY_SECONDS=0). The clock is the fake of test_usage.py."""
from __future__ import annotations

import inspect
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from adw_modules import agents
from adw_modules.runner import main
from test_usage import ADW_ID, CLAUDE, DATA, _events, _layer, _state, clock  # noqa: F401 — clock is autouse
from fake_exec import write_executable

SESSION = "00000000-0000-4000-8000-00000000c0de"
# the `build` command's base tier is claude-opus-5-5: a model without a model fallback, and no grok agent
STEPS = [{"name": "plan", "kind": "run", "command": "build", "modelSet": "base"},
         {"name": "review", "kind": "review"}, {"name": "ship", "kind": "ship"}]
LOST = {"type": "result", "subtype": "error_during_execution", "is_error": True, "api_error": "connection_failed",
        "result": "API Error: Connection lost mid-response", "session_id": SESSION, "total_cost_usd": 0.25,
        "num_turns": 3, "duration_ms": 900}
DONE = {"type": "result", "subtype": "success", "is_error": False, "result": "done", "session_id": SESSION,
        "total_cost_usd": 0.5, "num_turns": 1, "duration_ms": 1200}
NOT_FOUND = {"type": "result", "subtype": "error_during_execution", "is_error": True,
             "result": f"No conversation found with session ID: {SESSION}", "session_id": "other"}
ORDINARY = {"type": "result", "subtype": "error_during_execution", "is_error": True,
            "result": "the tool failed", "session_id": SESSION}
FAKE = """#!/usr/bin/env python3
import json, os, sys
folder = os.environ["FAKE_CLAUDE_DIR"]
stdin = sys.stdin.read()
n = len([name for name in os.listdir(folder) if name.startswith("call-")]) + 1
with open(os.path.join(folder, "call-%d.json" % n), "w", encoding="utf-8") as handle:
    json.dump({"argv": sys.argv[1:], "stdin": stdin}, handle)
script = json.load(open(os.path.join(folder, "script.json"), encoding="utf-8"))
answer = script[min(n, len(script)) - 1]
sys.stdout.write(answer["out"])
sys.stdout.flush()
sys.exit(answer["exit"])
"""


@pytest.fixture
def scripted_claude(tmp_path, monkeypatch):
    """A `claude` on PATH that answers call N with the Nth entry of the script (the last one from then
    on); `calls()` → what each call got: [{"argv", "stdin"}]."""
    bindir, folder = tmp_path / "bin", tmp_path / "fake-claude"
    bindir.mkdir()
    folder.mkdir()
    exe = bindir / "claude"
    write_executable(exe, FAKE)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_CLAUDE_DIR", str(folder))
    monkeypatch.setenv(agents.RETRY_ENV, "0")

    def use(*answers: dict | str) -> None:
        """Each answer: a result event (exit 1 when it says is_error, else 0), or a fixture file name with
        its exit code as `(name, code)`."""
        script = []
        for answer in answers:
            if isinstance(answer, dict):
                script.append({"out": json.dumps(answer) + "\n", "exit": 1 if answer.get("is_error") else 0})
            else:
                name, code = answer
                script.append({"out": (DATA / name).read_text(encoding="utf-8"), "exit": code})
        (folder / "script.json").write_text(json.dumps(script), encoding="utf-8")

    def calls() -> list[dict]:
        found = sorted(folder.glob("call-*.json"), key=lambda p: int(p.stem.split("-")[1]))
        return [json.loads(p.read_text(encoding="utf-8")) for p in found]
    use.calls = calls
    return use


def _retries(layer_dir: Path) -> list[dict]:
    return [e for e in _events(layer_dir) if e["type"] == "agent.retry"]


def _resumes(call: dict) -> str:
    argv = call["argv"]
    return argv[argv.index("--resume") + 1] if "--resume" in argv else ""


def _plan_calls(data: dict) -> list[str]:
    return [c["status"] for c in data["agent_calls"] if c["step"] == "plan"]


def test_a_lost_connection_is_retried_by_resuming_and_recorded(make_layer, scripted_claude, capsys):
    layer_dir = _layer(make_layer, agents=[CLAUDE], steps_=STEPS)
    scripted_claude(LOST, DONE)
    assert main("demo", layer_dir, ["x", "--adw-id", ADW_ID]) == 0
    data = _state(layer_dir)
    assert data["status"] == "passed"
    assert _plan_calls(data) == ["failed", "passed"]
    seen = _retries(layer_dir)
    assert len(seen) == 1
    assert (seen[0]["step"], seen[0]["attempt"], seen[0]["of"], seen[0]["reason"], seen[0]["mode"]) == (
        "plan", 1, 2, "connection_failed", "resume")
    first, second = scripted_claude.calls()
    assert _resumes(first) == "" and _resumes(second) == SESSION
    assert second["stdin"] == agents.with_rules(agents.RESUME_PROMPT)
    assert second["stdin"].startswith(agents.NO_BACKGROUND_RULE)
    assert second["stdin"].rstrip().endswith(agents.RESUME_PROMPT)
    step = layer_dir / "agents" / ADW_ID / "plan"
    assert json.loads((step / "raw.retry-1.jsonl").read_text().splitlines()[-1])["api_error"] == "connection_failed"
    prompt = (step / "prompt.md").read_text(encoding="utf-8")
    assert prompt == first["stdin"] and agents.RESUME_PROMPT not in prompt      # prompt.md keeps the step's prompt
    assert "the API connection was lost (connection_failed); retry 1 of 2 in 0s, resuming the session" in capsys.readouterr().out
    assert data["agent_calls"][0]["cost"] == 0.25 and data["agent_calls"][1]["cost"] == 0.5   # both attempts are counted


def test_a_resume_that_fails_runs_the_step_again(make_layer, scripted_claude):
    layer_dir = _layer(make_layer, agents=[CLAUDE], steps_=STEPS)
    scripted_claude(LOST, NOT_FOUND, DONE)
    assert main("demo", layer_dir, ["x", "--adw-id", ADW_ID]) == 0
    data = _state(layer_dir)
    assert data["status"] == "passed"
    assert _plan_calls(data) == ["failed", "failed", "passed"]
    first, second, third = scripted_claude.calls()
    assert _resumes(second) == SESSION
    assert _resumes(third) == "" and third["stdin"] == first["stdin"]           # the original prompt, from the start
    assert [(e["attempt"], e["mode"], e["reason"]) for e in _retries(layer_dir)] == [
        (1, "resume", "connection_failed"), (2, "rerun", "resume-failed")]
    step = layer_dir / "agents" / ADW_ID / "plan"
    assert (step / "raw.retry-1.jsonl").is_file() and (step / "raw.retry-2.jsonl").is_file()


def test_a_lost_connection_is_given_up_after_two_retries(make_layer, scripted_claude, capsys):
    layer_dir = _layer(make_layer, agents=[CLAUDE], steps_=STEPS)
    scripted_claude(LOST)
    assert main("demo", layer_dir, ["x", "--adw-id", ADW_ID]) == 1
    data = _state(layer_dir)
    assert data["status"] == "failed"
    plan = next(r for r in reversed(data["steps"]) if r["name"] == "plan")
    assert plan["status"] == "failed" and "Connection lost" in json.dumps(plan)   # the reason a person sees
    assert "Connection lost" in capsys.readouterr().out
    assert len(scripted_claude.calls()) == 3 == agents.TRANSIENT_RETRIES + 1
    assert _plan_calls(data) == ["failed", "failed", "failed"]
    assert [(e["attempt"], e["mode"]) for e in _retries(layer_dir)] == [(1, "resume"), (2, "resume")]


def test_a_limit_refusal_is_not_retried(make_layer, scripted_claude):
    layer_dir = _layer(make_layer, agents=[CLAUDE], steps_=STEPS)
    scripted_claude(("subscription-rejected.jsonl", 1))
    assert main("demo", layer_dir, ["x", "--adw-id", ADW_ID]) == 1
    data = _state(layer_dir)
    assert data["status"] == "failed"
    assert len(scripted_claude.calls()) == 1 and _retries(layer_dir) == []
    stopped = data["usage"]["stopped"]                                          # stopped at the limit, as before
    assert (stopped["window"], stopped["cause"], stopped["step"]) == ("seven_day", "reached", "plan")
    stop = next(e for e in _events(layer_dir) if e["type"] == "limit.stop")
    assert (stop["cause"], stop["window"]) == ("reached", "seven_day")


def test_an_ordinary_error_is_not_retried(make_layer, scripted_claude):
    layer_dir = _layer(make_layer, agents=[CLAUDE], steps_=STEPS)
    scripted_claude(ORDINARY)
    assert main("demo", layer_dir, ["x", "--adw-id", ADW_ID]) == 1
    data = _state(layer_dir)
    assert data["status"] == "failed"
    assert len(scripted_claude.calls()) == 1 and _retries(layer_dir) == []
    assert _plan_calls(data) == ["failed"]


def test_an_isolated_resume_keeps_the_configuration_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("AL_AGENT_ISOLATED", "1")
    step = tmp_path / "step"
    step.mkdir()
    stack = SimpleNamespace(env={})
    config = Path(agents._claude_env(stack, step)["CLAUDE_CONFIG_DIR"])
    marker = config / "projects" / "session.jsonl"
    marker.parent.mkdir()
    marker.write_text("{}\n")
    kept = agents._claude_env(stack, step, keep=True)                            # a resume: the session is still there
    assert Path(kept["CLAUDE_CONFIG_DIR"]) == config and marker.is_file()
    again = agents._claude_env(stack, step, keep=False)                          # any other call: clean again
    assert Path(again["CLAUDE_CONFIG_DIR"]) == config and not marker.exists()
    fresh = tmp_path / "other"
    fresh.mkdir()
    made = Path(agents._claude_env(stack, fresh, keep=True)["CLAUDE_CONFIG_DIR"])  # nothing to keep: a clean one is made
    assert made.is_dir() and made == fresh / "claude-config"


def test_a_resumed_call_keeps_the_bash_limit(tmp_path, monkeypatch):
    monkeypatch.setenv("AL_AGENT_ISOLATED", "1")
    monkeypatch.delenv("BASH_MAX_TIMEOUT_MS", raising=False)
    monkeypatch.delenv("BASH_DEFAULT_TIMEOUT_MS", raising=False)
    step = tmp_path / "step"
    step.mkdir()
    stack = SimpleNamespace(env={})
    config = agents._claude_env(stack, step)["CLAUDE_CONFIG_DIR"]
    limit = {"maxMs": 2700000, "defaultMs": 600000, "maxFrom": "built-in default", "defaultFrom": "built-in default"}
    env = agents._claude_env(stack, step, limit, keep=True)                      # a resume under a Bash time limit
    assert env["CLAUDE_CONFIG_DIR"] == config
    assert env["BASH_MAX_TIMEOUT_MS"] == "2700000" and env["BASH_DEFAULT_TIMEOUT_MS"] == "600000"
    for call in (agents._run_claude, agents._call_agent):
        assert {"bash_limit", "resume"} <= set(inspect.signature(call).parameters), call.__name__


def test_the_classifier_names_only_a_transient_error_of_an_error_result():
    assert agents.transient_api_error(LOST) == "connection_failed"
    assert agents.transient_api_error({**LOST, "is_error": False}) == ""
    assert agents.transient_api_error({**LOST, "api_error": "overloaded"}) == ""
    assert agents.transient_api_error(ORDINARY) == "" and agents.transient_api_error(None) == ""
    assert "--resume" not in agents.claude_argv(SimpleNamespace(layer_dir="/l"), CLAUDE, SimpleNamespace(
        model="m", effort="default"), None)
    assert agents.claude_argv(SimpleNamespace(layer_dir="/l"), CLAUDE, SimpleNamespace(
        model="m", effort="default"), None, resume="abc")[-2:] == ["--resume", "abc"]
