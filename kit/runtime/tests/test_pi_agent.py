"""The pi agent: the layer's agent switch can send a claude-code agent's calls to the `pi` coding agent
CLI (any model pi knows; by default a local Qwen4 on llama.cpp). pi_stream.py translates pi's
`--mode json` events into Claude Code stream-json so every transcript reader works unchanged."""
from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from adw_modules import agents, models, pi_stream
from adw_modules.errors import StepFailed

STREAM = Path(__file__).parent / "data" / "pi-stream.jsonl"
CLAUDE_AGENT = {"id": "claude", "kind": "claude-code", "status": "stable", "timeout": 600,
                "models": [{"tier": "base", "model": "claude-opus-5-5", "effort": "default"},
                           {"tier": "heavy", "model": "claude-opus-5-5", "effort": "default"}]}


class _Layer:
    def option(self, kind, ident):
        from adw_modules.errors import LayerError
        raise LayerError(f"no {kind} {ident}")


def test_translation_gives_claude_stream_json():
    events = list(pi_stream.translate_lines(STREAM.read_text().splitlines(), model="qwen4-local/qwen4-35b-a3b"))
    kinds = [e["type"] for e in events]
    assert kinds == ["system", "assistant", "user", "assistant", "result"]
    assert events[0]["subtype"] == "init" and events[0]["session_id"] == "11111111-2222-3333-4444-555555555555"
    tool_use = events[1]["message"]["content"][0]
    assert tool_use == {"type": "tool_use", "id": "call-1", "name": "Read", "input": {"path": "a.txt"}}
    assert events[2]["message"]["content"][0]["tool_use_id"] == "call-1"
    result = events[-1]
    assert result["is_error"] is False and result["result"] == "HELLO" and result["num_turns"] == 2
    assert result["usage"]["input_tokens"] == 110 and result["total_cost_usd"] == 0.0


def test_translated_stream_is_read_by_the_runtime_parser():
    text = "\n".join(json.dumps(e) for e in pi_stream.translate_lines(STREAM.read_text().splitlines()))
    assert agents.parse_stream_json_result(text, "build", who="pi") == "HELLO"


def test_run_without_an_answer_is_an_error():
    t = pi_stream.Translator()
    result = t.result(1, "boom: model server unreachable")
    assert result["is_error"] is True and "unreachable" in result["result"]


def test_pi_is_an_agent_choice_and_routes_to_the_builtin_pi_agent(monkeypatch):
    monkeypatch.delenv(models.PI_ENV_MODEL, raising=False)
    assert "pi" in models.AGENT_CHOICES
    over = {"agent": "pi", "from": {"agent": "--agent"}}
    route = models.route(_Layer(), dict(CLAUDE_AGENT), "base", "request", over)
    assert route.kind == "pi" and route.agent["id"] == "pi" and route.agent_from == "--agent"
    assert route.choice.model == models.PI_TIERS["base"]
    assert route.agent["timeout"] == 600   # the limits of the agent it stands in for


def test_pi_model_override(monkeypatch):
    agent = models.pi_agent(_Layer(), dict(CLAUDE_AGENT))
    over = {"models": {"base": "ollama/qwen3.8-27b-laptop:latest"}, "models_from": {"base": "local setting"}}
    choice = models.pi_choice(agent, "base", "request", over)
    assert choice.model == "ollama/qwen3.8-27b-laptop:latest" and choice.model_from == "local"
    over = {"models": {"base": "claude-sonnet-5-5"}}   # a Claude id is not a pi model: ignored
    assert models.pi_choice(agent, "base", "request", over).model == models.PI_TIERS["base"]
    monkeypatch.setenv(models.PI_ENV_MODEL, "qwen4-local/other")
    assert models.pi_choice(agent, "base", "request", {}).model == "qwen4-local/other"


def test_pi_argv_runs_the_translator_with_a_prompt_file(tmp_path, monkeypatch):
    monkeypatch.delenv("AL_PI_THINKING", raising=False)
    choice = models.Choice("base", "request", "qwen4-local/qwen4-35b-a3b", "agent", "default")
    argv = agents.pi_argv({"safeMode": True}, choice, tmp_path / "prompt.md", tmp_path)
    assert argv[1] == str(agents.PI_STREAM) and agents.PI_STREAM.is_file()
    assert ["--model", "qwen4-local/qwen4-35b-a3b"] == argv[argv.index("--model"):argv.index("--model") + 2]
    assert "--isolated" in argv and argv[argv.index("--thinking") + 1] == "low"


def test_require_pi_refuses_a_container_agent_and_a_missing_cli(monkeypatch):
    with pytest.raises(StepFailed, match="inside a container"):
        agents.require_pi(SimpleNamespace(agent_inside=True), "build", "--agent")
    monkeypatch.setenv("AL_PI_PROGRAM", "definitely-not-a-pi-binary")
    with pytest.raises(StepFailed, match="not installed"):
        agents.require_pi(SimpleNamespace(agent_inside=False), "build", "--agent")


def test_local_server_check_ignores_other_providers(monkeypatch):
    called = []
    monkeypatch.setattr(pi_stream.subprocess, "run", lambda *a, **k: called.append(a))
    pi_stream.ensure_local_server("openrouter/some-model")
    pi_stream.ensure_local_server("")
    assert called == []
