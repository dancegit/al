"""The model fallback chain Fable -> Opus 5.5 -> Grok: an agent call routed to Fable that the CLI
refuses at a usage or rate limit is retried once on Opus 5.5 (models.FALLBACK_MODELS), the step
records `ranOnFallback`, a `model.fallback` event is written, and a known reset time is remembered
in agents/model-limits.json (never in agents/settings/models.json) so later calls skip Fable until
then. An Opus 5.5 call refused at a limit (the original route or the Fable fallback) is retried once
on the layer's declared `grok` agent (models.LIMIT_FALLBACK_AGENTS) on its strongest
tier, recorded as `ranOnFallback: "grok (opus usage limit)"`; without a grok agent, or on a limit
of the Grok call, the run stops as before, without a loop; an ordinary error on any hop fails as
before. Git is real; the agents are a fake `claude` on PATH whose answer depends on `--model` and a
fake `fake-grok` CLI. The clock is the fake of test_usage.py."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from adw_modules import agents, decide, ir, models, usage
from adw_modules import state as state_module
from adw_modules.runner import main
from test_usage import ADW_ID, CLAUDE, DATA, WEEKLY_RESET, _events, _layer, _limits, _state, clock  # noqa: F401 — clock is autouse

FABLE, OPUS = "claude-fable-5-2", "claude-opus-5-5"
STEPS = [{"name": "plan", "kind": "run", "command": "plan", "modelSet": "inherit"},          # plan: heavy
         {"name": "build", "kind": "run", "command": "build", "modelSet": "heavy"},
         {"name": "review", "kind": "review"}, {"name": "ship", "kind": "ship"}]
GROK_TIERS = [{"tier": "base", "model": "grok-test-base", "effort": "default"},
              {"tier": "heavy", "model": "grok-test-heavy", "effort": "default"}]
GROK = {"id": "grok", "kind": "custom", "status": "stable", "command": "fake-grok --model {model}",
        "models": GROK_TIERS, "timeout": 20}
GROK_MODEL = "grok-test-heavy"
# the `build` command's base tier is claude-opus-5-5 in TIERS: this step is routed to Opus directly
OPUS_STEP = [{"name": "plan", "kind": "run", "command": "build", "modelSet": "base"}] + STEPS[2:]
FAKE = """#!/usr/bin/env python3
import os, sys
sys.stdin.read()
argv = sys.argv[1:]
model = argv[argv.index("--model") + 1] if "--model" in argv else ""
if model == "claude-fable-5-2":
    key = "FABLE"
elif model == "claude-opus-5-5" and os.environ.get("FAKE_OPUS_TRANSCRIPT"):
    key = "OPUS"
else:
    key = "OTHER"
sys.stdout.write(open(os.environ["FAKE_" + key + "_TRANSCRIPT"], encoding="utf-8").read())
sys.stdout.flush()
sys.stderr.write(os.environ.get("FAKE_" + key + "_STDERR", ""))
sys.stderr.flush()
sys.exit(int(os.environ.get("FAKE_" + key + "_EXIT", "0")))
"""
FAKE_GROK = """#!/usr/bin/env python3
import os, sys
sys.stdin.read()
out = os.environ.get("FAKE_GROK_OUTPUT", "grok done")
err = os.environ.get("FAKE_GROK_STDERR", "")
if os.environ.get("FAKE_GROK_ECHO_KEYS") == "1":
    keys = os.environ.get("XAI_API_KEY", "")
    path = os.environ.get("FAKE_GROK_ENV_FILE", "")
    if path:
        for line in open(path, encoding="utf-8").read().splitlines():
            if line.startswith("GROK_API_KEY="):
                keys += " " + line.partition("=")[2]
    out += " " + keys + "\\n"
    err += " " + keys + "\\n"
sys.stdout.write(out)
sys.stdout.flush()
sys.stderr.write(err)
sys.stderr.flush()
sys.exit(int(os.environ.get("FAKE_GROK_EXIT", "0")))
"""


@pytest.fixture
def model_claude(tmp_path, monkeypatch):
    """A `claude` on PATH that answers by `--model`: $FAKE_FABLE_* for Fable, $FAKE_OTHER_* otherwise."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    exe = bindir / "claude"
    exe.write_text(FAKE, encoding="utf-8")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")

    def use(fable: str | Path, fable_exit: int, other: str | Path, other_exit: int, fable_stderr: str = "") -> None:
        monkeypatch.setenv("FAKE_FABLE_TRANSCRIPT", str(DATA / fable))
        monkeypatch.setenv("FAKE_FABLE_EXIT", str(fable_exit))
        monkeypatch.setenv("FAKE_FABLE_STDERR", fable_stderr)
        monkeypatch.setenv("FAKE_OTHER_TRANSCRIPT", str(DATA / other))
        monkeypatch.setenv("FAKE_OTHER_EXIT", str(other_exit))

    def use_opus(transcript: str | Path, exit_code: int, stderr: str = "") -> None:
        """Opus answers with its own transcript ($FAKE_OPUS_*) instead of $FAKE_OTHER_*."""
        monkeypatch.setenv("FAKE_OPUS_TRANSCRIPT", str(DATA / transcript))
        monkeypatch.setenv("FAKE_OPUS_EXIT", str(exit_code))
        monkeypatch.setenv("FAKE_OPUS_STDERR", stderr)
    use.opus = use_opus
    return use


@pytest.fixture
def grok_cli(tmp_path, monkeypatch):
    """`fake-grok` on PATH: writes $FAKE_GROK_OUTPUT / $FAKE_GROK_STDERR, exits $FAKE_GROK_EXIT."""
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    exe = bindir / "fake-grok"
    exe.write_text(FAKE_GROK, encoding="utf-8")
    exe.chmod(0o755)
    if str(bindir) not in os.environ["PATH"].split(os.pathsep):
        monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")

    def use(exit_code: int = 0, stderr: str = "", output: str = "grok done", echo: bool = False) -> None:
        monkeypatch.setenv("FAKE_GROK_EXIT", str(exit_code))
        monkeypatch.setenv("FAKE_GROK_STDERR", stderr)
        monkeypatch.setenv("FAKE_GROK_OUTPUT", output)
        monkeypatch.setenv("FAKE_GROK_ECHO_KEYS", "1" if echo else "0")
    use()
    return use


def _calls(data: dict, step: str | None = None) -> list[str]:
    return [c["model"] for c in data["agent_calls"] if step is None or c["step"] == step]


def _agents(data: dict, step: str | None = None) -> list[tuple[str, str]]:
    return [(c["agent"], c["model"]) for c in data["agent_calls"] if step is None or c["step"] == step]


def _record(data: dict, step: str) -> dict:
    return next(r for r in reversed(data["steps"]) if r["name"] == step)


def _fallbacks(layer_dir: Path, adw_id: str = ADW_ID) -> list[dict]:
    return [e for e in _events(layer_dir, adw_id) if e["type"] == "model.fallback"]


def _limits_file(layer_dir: Path) -> Path:
    return layer_dir / "agents" / usage.MODEL_LIMITS_NAME


def test_a_fable_limit_is_retried_once_on_opus_and_recorded(make_layer, model_claude):
    layer_dir = _layer(make_layer, agents=[CLAUDE], steps_=STEPS[:1] + STEPS[2:])
    model_claude("subscription-rejected.jsonl", 1, "subscription.jsonl", 0)
    assert main("demo", layer_dir, ["x", "--adw-id", ADW_ID]) == 0
    data = _state(layer_dir)
    assert data["status"] == "passed"
    assert _calls(data, "plan") == [FABLE, OPUS]
    plan = _record(data, "plan")
    assert plan["ranOnFallback"] == {"from": FABLE, "to": OPUS, "reason": "limit:seven_day"}
    assert plan["model"] == OPUS and plan["model_from"] == models.MODEL_FROM_FALLBACK
    assert data["agent_calls"][1]["ranOnFallback"] == plan["ranOnFallback"]
    assert "ranOnFallback" not in data["agent_calls"][0]
    assert "stopped" not in data["usage"]
    seen = _fallbacks(layer_dir)
    assert len(seen) == 1 and seen[0]["step"] == "plan"
    assert (seen[0]["from"], seen[0]["to"], seen[0]["reason"]) == (FABLE, OPUS, "limit:seven_day")
    assert (layer_dir / "agents" / ADW_ID / "plan" / f"raw.{FABLE}.jsonl").is_file()


def test_a_provider_usage_limit_message_on_fable_falls_back(make_layer, model_claude, tmp_path):
    lines = [json.loads(line) for line in (DATA / "subscription.jsonl").read_text().splitlines() if line.strip()]
    kept = []
    for line in lines:
        if line.get("type") == "rate_limit_event":
            continue
        if line.get("type") == "result":
            line = {**line, "subtype": "error_during_execution", "is_error": True,
                    "result": "Claude AI usage limit reached"}
        kept.append(line)
    provider = tmp_path / "provider-limit.jsonl"
    provider.write_text("".join(json.dumps(line) + "\n" for line in kept), encoding="utf-8")
    layer_dir = _layer(make_layer, agents=[CLAUDE], steps_=STEPS[:1] + STEPS[2:])
    model_claude(provider, 1, "subscription.jsonl", 0, fable_stderr="Claude AI usage limit reached\n")
    assert main("demo", layer_dir, ["x", "--adw-id", ADW_ID]) == 0
    data = _state(layer_dir)
    assert _calls(data, "plan") == [FABLE, OPUS]
    assert _record(data, "plan")["ranOnFallback"]["reason"] == "limit:provider"
    assert not _limits_file(layer_dir).exists()            # no reset time is known: nothing is remembered


def test_a_non_limit_error_on_fable_fails_as_before(make_layer, model_claude, grok_cli):
    layer_dir = _layer(make_layer, agents=[CLAUDE, GROK], steps_=STEPS[:1] + STEPS[2:])
    model_claude("subscription.jsonl", 1, "subscription.jsonl", 0)
    assert main("demo", layer_dir, ["x", "--adw-id", ADW_ID]) == 1
    data = _state(layer_dir)
    assert data["status"] == "failed"
    assert _calls(data) and set(_calls(data)) == {FABLE}
    assert all(agent == "claude" for agent, _ in _agents(data))   # no grok call either
    assert "ranOnFallback" not in _record(data, "plan")
    assert not _fallbacks(layer_dir)


def test_an_opus_limit_is_retried_once_on_grok_and_recorded(make_layer, model_claude, grok_cli):
    layer_dir = _layer(make_layer, agents=[CLAUDE, GROK], steps_=OPUS_STEP)
    model_claude("subscription.jsonl", 0, "subscription.jsonl", 0)
    model_claude.opus("subscription-rejected.jsonl", 1)
    assert main("demo", layer_dir, ["x", "--adw-id", ADW_ID]) == 0
    data = _state(layer_dir)
    assert data["status"] == "passed"
    assert _agents(data, "plan") == [("claude", OPUS), ("grok", GROK_MODEL)]
    plan = _record(data, "plan")
    assert plan["ranOnFallback"] == "grok (opus usage limit)" == models.GROK_FALLBACK_NOTE
    assert plan["agent"] == "grok" and plan["model"] == GROK_MODEL
    assert plan["model_from"] == models.MODEL_FROM_FALLBACK
    assert data["agent_calls"][1]["ranOnFallback"] == {"from": OPUS, "to": GROK_MODEL, "reason": "limit:seven_day",
                                                       "agent": "grok"}
    assert "ranOnFallback" not in data["agent_calls"][0]
    seen = _fallbacks(layer_dir)
    assert len(seen) == 1 and seen[0]["to"] == GROK_MODEL and seen[0]["agent"] == "grok"
    assert (seen[0]["from"], seen[0]["reason"]) == (OPUS, "limit:seven_day")
    assert (layer_dir / "agents" / ADW_ID / "plan" / f"raw.{OPUS}.jsonl").is_file()
    assert "stopped" not in data["usage"]


def test_an_opus_limit_after_the_fable_fallback_goes_on_to_grok(make_layer, model_claude, grok_cli):
    # The project owner's explicit decision: an Opus limit now goes on to Grok instead of
    # stopping; this replaces the [fable, opus] assertion of 3cf3a2a9, it does not weaken it — the stop
    # without a loop is kept below for a layer without a grok agent and for a Grok limit.
    layer_dir = _layer(make_layer, agents=[CLAUDE, GROK], steps_=STEPS[:1] + STEPS[2:])
    model_claude("subscription-rejected.jsonl", 1, "subscription-rejected.jsonl", 1)
    assert main("demo", layer_dir, ["x", "--adw-id", ADW_ID]) == 0
    data = _state(layer_dir)
    assert data["status"] == "passed"
    assert _agents(data) == [("claude", FABLE), ("claude", OPUS), ("grok", GROK_MODEL)]
    seen = _fallbacks(layer_dir)
    assert [(e["from"], e["to"]) for e in seen] == [(FABLE, OPUS), (OPUS, GROK_MODEL)]
    assert _record(data, "plan")["ranOnFallback"] == "grok (opus usage limit)"


@pytest.mark.parametrize("limited", ["layer-run-usd", "max-cost-flag"])
def test_an_opus_limit_under_a_cost_limit_stops_without_grok(make_layer, model_claude, grok_cli, tmp_path, limited):
    # grok reports no cost: under a cost limit the Opus limit is not retried on it (models.refused_fallback)
    layer_dir = _layer(make_layer, agents=[CLAUDE, GROK], steps_=OPUS_STEP,
                       budget_=_limits(run=100.0) if limited == "layer-run-usd" else None)
    model_claude("subscription.jsonl", 0, "subscription.jsonl", 0)
    model_claude.opus("subscription-rejected.jsonl", 1)
    marker = tmp_path / "grok-was-called"
    exe = tmp_path / "bin" / "fake-grok"
    exe.write_text(f"#!/bin/sh\ntouch {marker}\nexit 0\n", encoding="utf-8")
    exe.chmod(0o755)
    flags = ["--max-cost", "3"] if limited == "max-cost-flag" else []
    assert main("demo", layer_dir, ["x", "--adw-id", ADW_ID, *flags]) == 1
    data = _state(layer_dir)
    assert _agents(data) == [("claude", OPUS)]
    assert not marker.exists()
    plan = _record(data, "plan")
    assert "reports no cost" in plan["fallbackRefused"]
    assert "reports no cost" in data["agent_calls"][0]["fallbackRefused"]
    assert "ranOnFallback" not in plan
    assert data["usage"]["stopped"]["model"] == OPUS
    assert _fallbacks(layer_dir) == []


def test_without_a_grok_agent_an_opus_limit_stops_as_before(make_layer, model_claude):
    layer_dir = _layer(make_layer, agents=[CLAUDE], steps_=STEPS[:1] + STEPS[2:])
    model_claude("subscription-rejected.jsonl", 1, "subscription-rejected.jsonl", 1)
    assert main("demo", layer_dir, ["x", "--adw-id", ADW_ID]) == 1
    data = _state(layer_dir)
    assert data["status"] == "failed"
    assert _calls(data) == [FABLE, OPUS]
    assert data["usage"]["stopped"]["model"] == OPUS
    assert not usage.on_fallback(data["usage"], data["steps"])
    layer = ir.load(layer_dir)
    loaded = state_module.load(layer_dir, ADW_ID)
    assert "subscription usage limit" in decide.eligible(layer, loaded, layer.adw("demo"), mode="auto")


def test_a_grok_limit_stops_without_a_further_hop(make_layer, model_claude, grok_cli):
    layer_dir = _layer(make_layer, agents=[CLAUDE, GROK], steps_=STEPS[:1] + STEPS[2:])
    model_claude("subscription-rejected.jsonl", 1, "subscription-rejected.jsonl", 1)
    grok_cli(exit_code=1, stderr="Error: 429 Too Many Requests: rate limit reached")
    assert main("demo", layer_dir, ["x", "--adw-id", ADW_ID]) == 1
    data = _state(layer_dir)
    assert data["status"] == "failed"
    calls = _agents(data)
    assert len(calls) == 3 and calls[-1] == ("grok", GROK_MODEL)
    assert [agent for agent, _ in calls].count("grok") == 1
    assert "rate limit" in _record(data, "plan")["detail"]
    assert len(_fallbacks(layer_dir)) == 2


def test_a_non_limit_error_on_opus_fails_as_before(make_layer, model_claude, grok_cli):
    layer_dir = _layer(make_layer, agents=[CLAUDE, GROK], steps_=OPUS_STEP)
    model_claude("subscription.jsonl", 0, "subscription.jsonl", 0)
    model_claude.opus("subscription.jsonl", 1)
    assert main("demo", layer_dir, ["x", "--adw-id", ADW_ID]) == 1
    data = _state(layer_dir)
    assert data["status"] == "failed"
    assert _agents(data) and set(_agents(data)) == {("claude", OPUS)}
    assert "ranOnFallback" not in _record(data, "plan")
    assert not _fallbacks(layer_dir)


def test_a_non_limit_error_on_grok_fails_as_before(make_layer, model_claude, grok_cli):
    layer_dir = _layer(make_layer, agents=[CLAUDE, GROK], steps_=OPUS_STEP)
    model_claude("subscription.jsonl", 0, "subscription.jsonl", 0)
    model_claude.opus("subscription-rejected.jsonl", 1)
    grok_cli(exit_code=2, stderr="boom")
    assert main("demo", layer_dir, ["x", "--adw-id", ADW_ID]) == 1
    data = _state(layer_dir)
    assert data["status"] == "failed"
    assert "agent exited 2" in _record(data, "plan")["detail"]
    calls = _agents(data)
    assert [agent for agent, _ in calls].count("grok") == 1 and calls[-1] == ("grok", GROK_MODEL)


def test_normal_routing_never_selects_grok(make_layer, model_claude, grok_cli):
    layer_dir = _layer(make_layer, agents=[CLAUDE, GROK], steps_=STEPS)
    model_claude("subscription.jsonl", 0, "subscription.jsonl", 0)
    assert main("demo", layer_dir, ["x", "--adw-id", ADW_ID]) == 0
    data = _state(layer_dir)
    assert data["agent_calls"] and all(c["agent"] != "grok" for c in data["agent_calls"])
    assert not _fallbacks(layer_dir)
    # the Opus 5.5 floor: normal fallbacks only ever go to Opus 5.5; Grok is reached from a limit only
    assert set(models.FALLBACK_MODELS.values()) == {"claude-opus-5-5"}
    assert "grok" not in models.FALLBACK_MODELS.values()
    assert models.LIMIT_FALLBACK_AGENTS == {"claude-opus-5-5": "grok"}


def test_no_key_reaches_the_records_or_logs(make_layer, model_claude, grok_cli, tmp_path, monkeypatch, capsys):
    env_secret, file_secret = "xai-sentinel-env-7f3a91", "xai-sentinel-file-c42d08"
    monkeypatch.setenv("XAI_API_KEY", env_secret)
    home_env = tmp_path / "home-env"
    home_env.write_text(f"GROK_API_KEY={file_secret}\n", encoding="utf-8")
    monkeypatch.setattr(agents, "grok_env_file", lambda: home_env)
    monkeypatch.setenv("FAKE_GROK_ENV_FILE", str(home_env))
    layer_dir = _layer(make_layer, agents=[CLAUDE, GROK], steps_=OPUS_STEP)
    model_claude("subscription.jsonl", 0, "subscription.jsonl", 0)
    model_claude.opus("subscription-rejected.jsonl", 1)
    grok_cli(exit_code=1, stderr="Error: 429 Too Many Requests: rate limit reached", echo=True)
    assert main("demo", layer_dir, ["x", "--adw-id", ADW_ID]) == 1
    grok_cli(echo=True)
    assert main("demo", layer_dir, ["x", "--adw-id", "5ab5c0f3"]) == 0
    printed = capsys.readouterr()
    assert env_secret not in printed.out + printed.err and file_secret not in printed.out + printed.err
    files = [p for p in (layer_dir / "agents").rglob("*") if p.is_file()]
    assert any(p.name == "state.json" for p in files) and any(p.name == "stderr.log" for p in files)
    for path in files:
        data = path.read_bytes()
        assert env_secret.encode() not in data and file_secret.encode() not in data, path
    for adw_id in (ADW_ID, "5ab5c0f3"):
        state = _state(layer_dir, adw_id)
        assert all("command" not in c and "env" not in c for c in state["agent_calls"])
        assert "<redacted>" in (layer_dir / "agents" / adw_id / "plan" / "stderr.log").read_text()


def test_the_reset_time_is_remembered_for_the_next_step(make_layer, model_claude, clock):
    layer_dir = _layer(make_layer, agents=[CLAUDE], steps_=STEPS)
    model_claude("subscription-rejected.jsonl", 1, "subscription.jsonl", 0)
    assert main("demo", layer_dir, ["x", "--adw-id", ADW_ID]) == 0
    data = _state(layer_dir)
    assert _calls(data) == [FABLE, OPUS, OPUS]
    assert _record(data, "build")["ranOnFallback"]["reason"] == "limit:seven_day"
    held = json.loads(_limits_file(layer_dir).read_text())
    assert held["version"] == 1
    assert held["models"][FABLE]["until"] == "2026-11-19T14:00:00+00:00"
    assert held["models"][FABLE]["reason"] == "limit:seven_day"
    assert (held["models"][FABLE]["run"], held["models"][FABLE]["step"]) == (ADW_ID, "plan")
    assert not (layer_dir / models.SETTINGS_FILE).exists()
    # after the reset Fable is used again
    clock.t = WEEKLY_RESET + 60
    model_claude("subscription.jsonl", 0, "subscription.jsonl", 0)
    assert main("demo", layer_dir, ["x", "--adw-id", "5ab5c0f2"]) == 0
    again = _state(layer_dir, "5ab5c0f2")
    assert _calls(again) == [FABLE, FABLE]
    assert not _fallbacks(layer_dir, "5ab5c0f2")
