"""The layer's agent switch: which agent CLI runs a claude-code agent's calls (claude, the default, or
grok), chosen by `--agent` > AL_AGENT > the local setting (agents/settings/agent.json) > the layer's
declaration, and the one resolver of an agent call (models.route / models.after_limit) that also
holds the usage-limit fallback Fable → Opus 5.5 → the layer's declared grok agent. A chosen grok call
is the end of the chain: a limit on it stops the step without a hop back to Claude. The runner tests
use a fake `grok` (and a fake `claude`) on PATH; git is real; the clock is the fake of test_usage.py."""
from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from adw_modules import agents, models
from adw_modules.errors import LayerError, StepFailed
from adw_modules.runner import main
from test_model_fallback import GROK, OPUS_STEP, STEPS, grok_cli, model_claude  # noqa: F401 — fixtures
from test_usage import ADW_ID, CLAUDE, DATA, WEEKLY_ISO, _events, _layer, _limits, _state, _write_status, clock  # noqa: F401
from fake_exec import write_executable

FABLE, OPUS = "claude-fable-5-2", "claude-opus-5-5"
STREAM = Path(__file__).parent / "data" / "grok-stream.jsonl"
ERROR_STREAM = Path(__file__).parent / "data" / "grok-stream-error.jsonl"
CODEX = {"id": "codex", "kind": "codex", "status": "stable", "sandbox": "workspace-write", "timeout": 20,
         "models": [{"tier": "base", "model": "gpt-5.4-mini", "effort": "default"},
                    {"tier": "heavy", "model": "gpt-5.4", "effort": "default"}]}
CUSTOM = {"id": "other", "kind": "custom", "status": "stable", "command": "true", "timeout": 20,
          "models": [{"tier": "base", "model": "m-base", "effort": "default"},
                     {"tier": "heavy", "model": "m-heavy", "effort": "default"}]}
MOCK = {"id": "mock", "kind": "mock", "scriptDir": "mock", "status": "stable", "timeout": 20}
FAKE_GROK_CLI = """#!/usr/bin/env python3
import os, sys
if "--help" in sys.argv[1:]:
    sys.stdout.write(os.environ.get("FAKE_GROK_HELP", "usage: grok [options]\\n"))
    sys.exit(0)
with open(os.environ.get("FAKE_GROK_ARGV", os.devnull), "a", encoding="utf-8") as log:
    log.write(" ".join(sys.argv[1:]) + "\\n")
text = open(os.environ["FAKE_GROK_TRANSCRIPT"], encoding="utf-8").read()
key = os.environ.get("XAI_API_KEY", "")
if os.environ.get("FAKE_GROK_ECHO_KEYS") == "1" and key:
    text = text.replace("grok says done", "grok says done " + key)
    sys.stderr.write("key " + key + "\\n")
sys.stdout.write(text)
sys.stdout.flush()
sys.stderr.write(os.environ.get("FAKE_GROK_STDERR", ""))
sys.stderr.flush()
sys.exit(int(os.environ.get("FAKE_GROK_EXIT", "0")))
"""


class FakeLayer:
    """The part of ir.Layer the resolver reads: the agents and the layer directory."""

    def __init__(self, layer_dir: Path, agents_: list[dict]) -> None:
        self.ir = {"agents": agents_}
        self.layer_dir = layer_dir

    def option(self, family: str, option_id: str) -> dict:
        for entry in self.ir["agents"]:
            if entry["id"] == option_id:
                return entry
        raise LayerError(f"no agent {option_id}")


@pytest.fixture(autouse=True)
def clean_agent_env(monkeypatch):
    for key in (models.ENV_AGENT, models.ENV_TIER, models.ENV_MODELS, models.ENV_MAX_COST, "XAI_API_KEY",
                "GROK_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    agents._grok_help.clear()
    yield
    agents._grok_help.clear()


def _over(**kw) -> dict:
    return models.overrides(kw.pop("model_set", None), kw.pop("models_", None), None, **kw)


# ------------------------------------------------------------------------------------ the setting and the resolver

def test_default_agent_is_claude_code(tmp_path):
    assert models.read_agent(tmp_path) == "claude-code"
    over = models.overrides(None, [], None, environ={})
    assert "agent" not in over and "agent" not in over["from"]
    layer = FakeLayer(tmp_path, [CLAUDE])
    for tier in ("base", "heavy"):
        routed = models.route(layer, CLAUDE, tier, "command", over)
        assert routed.kind == "claude-code" and routed.agent is CLAUDE
        assert routed.agent_from == "" and routed.fallback is None
        assert not routed.on_grok and not routed.chosen
        assert routed.choice == models.choose(CLAUDE, tier, "command", over)


def test_agent_file_round_trip_and_broken_file(tmp_path):
    path = models.write_agent(tmp_path, "grok")
    assert path == tmp_path / models.AGENT_FILE
    assert json.loads(path.read_text()) == {"agent": "grok", "version": 1}
    assert path.read_text() == models.render_agent("grok")
    assert models.read_agent(tmp_path) == "grok"
    models.write_agent(tmp_path, "claude-code")
    assert not path.exists() and models.read_agent(tmp_path) == "claude-code"
    path.parent.mkdir(parents=True, exist_ok=True)
    for broken in ("{not json", json.dumps({"agent": "gemini", "version": 1}), "[]"):
        path.write_text(broken)
        with pytest.raises(LayerError, match="agents/settings/agent.json"):
            models.read_agent(tmp_path)
    with pytest.raises(LayerError):
        models.write_agent(tmp_path, "gemini")


def test_layer_choice_grok_maps_base_and_heavy_through_the_one_table(tmp_path):
    models.write_agent(tmp_path, "grok")
    over = models.overrides(None, [], None, environ={}, agent_setting=models.read_agent(tmp_path))
    assert over["agent"] == "grok" and over["from"]["agent"] == "local setting"
    claude = {**CLAUDE, "models": [*CLAUDE["models"], {"tier": "fast", "model": "claude-haiku-5-5",
                                                        "effort": "default"}]}
    layer = FakeLayer(tmp_path, [claude])
    for tier in ("base", "heavy", "fast"):
        routed = models.route(layer, claude, tier, "command", over)
        assert routed.kind == "grok" and routed.agent["id"] == "grok"
        assert routed.agent_from == "local setting" and routed.chosen and routed.on_grok
        assert routed.fallback is None
        assert routed.choice.model == models.GROK_TIERS.get(tier, models.GROK_TIERS["heavy"])
    assert models.route(layer, claude, "base", "command", over).choice.model == "grok-4.7-build-fast"
    assert models.route(layer, claude, "heavy", "command", over).choice.model == "grok-4.7"
    assert not hasattr(models, "GROK_FALLBACK_MODEL")


def test_flag_env_and_local_precedence_for_the_agent():
    both = {models.ENV_AGENT: "grok"}
    over = models.overrides(None, [], None, environ=both, agent="claude-code", agent_setting="grok")
    assert over["agent"] == "claude-code" and over["from"]["agent"] == "--agent"
    over = models.overrides(None, [], None, environ=both, agent_setting="grok")
    assert over["agent"] == "grok" and over["from"]["agent"] == "AL_AGENT"
    over = models.overrides(None, [], None, environ={}, agent="grok")
    assert over["agent"] == "grok" and over["from"]["agent"] == "--agent"
    over = models.overrides(None, [], None, environ={}, agent_setting="grok")
    assert over["from"]["agent"] == "local setting"
    assert "agent" not in models.overrides(None, [], None, environ={}, agent_setting="claude-code")
    with pytest.raises(ValueError, match="--agent: expected one of claude-code, grok"):
        models.overrides(None, [], None, environ={}, agent="gemini")
    with pytest.raises(ValueError, match="AL_AGENT: expected one of claude-code, grok"):
        models.overrides(None, [], None, environ={models.ENV_AGENT: "gemini"})
    assert models.environment(models.overrides(None, [], None, environ=both))[models.ENV_AGENT] == "grok"
    assert models.ENV_AGENT not in models.environment(models.overrides(None, [], None, environ={}))


def test_flag_env_and_local_precedence_for_the_grok_model(tmp_path):
    grok_ = {**GROK, "models": [{"tier": "base", "model": "grok-test-base", "effort": "default"},
                                {"tier": "heavy", "model": "grok-test-heavy", "effort": "default"}]}

    def model(layer, **kw) -> str:
        over = models.overrides(None, kw.get("flag", []), None, environ=kw.get("environ", {}),
                                settings=kw.get("settings"), agent="grok")
        return models.route(layer, CLAUDE, "heavy", "command", over).choice.model

    declared, builtin = FakeLayer(tmp_path, [CLAUDE, grok_]), FakeLayer(tmp_path, [CLAUDE])
    everything = {"flag": ["heavy=grok-4.6"], "environ": {models.ENV_MODELS: "heavy=grok-4.5"},
                  "settings": {"heavy": "grok-4.4"}}
    assert model(declared, **everything) == "grok-4.6"
    assert model(declared, **{**everything, "flag": []}) == "grok-4.5"
    assert model(declared, settings={"heavy": "grok-4.4"}) == "grok-4.4"
    assert model(declared) == "grok-test-heavy"
    assert model(builtin) == models.GROK_TIERS["heavy"]
    assert model(declared, flag=["heavy=claude-fable-5-2"]) == "grok-test-heavy"
    assert model(builtin, flag=["heavy=claude-fable-5-2"]) == models.GROK_TIERS["heavy"]
    local = models.overrides(None, [], None, environ={}, settings={"heavy": "grok-4.4"}, agent="grok")
    assert models.route(builtin, CLAUDE, "heavy", "command", local).choice.model_from == "local"


def test_the_switch_applies_to_claude_code_agents_only(tmp_path):
    over = models.overrides(None, [], None, environ={}, agent="grok")
    layer = FakeLayer(tmp_path, [CLAUDE, CODEX, CUSTOM, MOCK])
    for agent in (CODEX, CUSTOM, MOCK):
        routed = models.route(layer, agent, "heavy", "command", over)
        assert routed.agent is agent and routed.kind == agent["kind"] and routed.agent_from == ""
        assert routed.choice == models.choose(agent, "heavy", "command", over)
    dry = models.route(layer, CLAUDE, "heavy", "command", over, dry_run=True)
    assert dry.kind == "mock" and dry.agent is CLAUDE and not dry.on_grok


def test_a_declared_grok_agent_is_the_grok_agent_of_the_switch(tmp_path):
    over = models.overrides(None, [], None, environ={}, agent_setting="grok")
    layer = FakeLayer(tmp_path, [CLAUDE, GROK])
    for tier, expected in (("base", "grok-test-base"), ("heavy", "grok-test-heavy")):
        routed = models.route(layer, CLAUDE, tier, "command", over)
        assert routed.agent is GROK and routed.kind == "custom"
        assert routed.choice.model == expected and routed.chosen


def test_after_limit_defines_every_hop(tmp_path):
    plain = models.overrides(None, [], None, environ={})
    with_grok, without = FakeLayer(tmp_path, [CLAUDE, GROK]), FakeLayer(tmp_path, [CLAUDE])
    fable = models.route(with_grok, CLAUDE, "heavy", "command", plain)
    assert fable.choice.model == FABLE
    assert models.after_limit(with_grok, fable, "limit:seven_day") == {"from": FABLE, "to": OPUS,
                                                                        "reason": "limit:seven_day"}
    opus = models.route(with_grok, CLAUDE, "base", "command", plain)
    assert opus.choice.model == OPUS
    hop = models.after_limit(with_grok, opus, "limit:seven_day", plain)
    assert hop == {"from": OPUS, "to": "grok-test-heavy", "reason": "limit:seven_day", "agent": "grok"}
    assert models.after_limit(without, opus, "limit:seven_day", plain) is None
    after_fable = models.route(with_grok, CLAUDE, "heavy", "command", plain,
                               fallback={"from": FABLE, "to": OPUS, "reason": "limit:seven_day"})
    assert models.after_limit(with_grok, after_fable, "limit:seven_day")["agent"] == "grok"
    chosen = models.route(without, CLAUDE, "heavy", "command", _over(agent="grok", environ={}))
    assert chosen.chosen and models.after_limit(without, chosen, "limit:provider") is None
    chosen_declared = models.route(with_grok, CLAUDE, "base", "command", _over(agent="grok", environ={}))
    assert models.after_limit(with_grok, chosen_declared, "limit:provider") is None
    fell = models.route(with_grok, CLAUDE, "base", "command", plain, fallback=hop)
    assert fell.agent_from == "fallback" and fell.agent is GROK and fell.choice.model == "grok-test-heavy"
    assert fell.choice.model_from == models.MODEL_FROM_FALLBACK and not fell.chosen and fell.on_grok
    assert models.after_limit(with_grok, fell, "limit:provider") is None


@pytest.mark.parametrize("limited", ["layer-run-usd", "max-cost"])
def test_after_limit_refuses_an_unpriced_fallback_under_a_cost_limit(tmp_path, limited):
    plain = models.overrides(None, [], None, environ={})
    layer = FakeLayer(tmp_path, [CLAUDE, GROK])
    if limited == "layer-run-usd":
        layer.ir["budget"] = {"runUsd": 1.0}
        over = plain
    else:
        over = models.overrides(None, [], "3", environ={})
    opus = models.route(layer, CLAUDE, "base", "command", over)
    assert opus.choice.model == OPUS
    assert models.after_limit(layer, opus, "limit:seven_day", over) is None
    assert "reports no cost" in models.refused_fallback(layer, opus, over)
    # the priced Fable → Opus 5.5 hop is kept under the limit
    fable = models.route(layer, CLAUDE, "heavy", "command", over)
    assert models.after_limit(layer, fable, "limit:seven_day", over) == {"from": FABLE, "to": OPUS,
                                                                       "reason": "limit:seven_day"}
    assert models.refused_fallback(layer, fable, over) == ""
    # without a cost limit the grok hop is given
    free = FakeLayer(tmp_path, [CLAUDE, GROK])
    hop = models.after_limit(free, models.route(free, CLAUDE, "base", "command", plain), "limit:seven_day", plain)
    assert hop is not None and hop["agent"] == "grok"
    assert models.refused_fallback(free, models.route(free, CLAUDE, "base", "command", plain), plain) == ""


# ------------------------------------------------------------------------------------ the grok runner

@pytest.fixture
def fake_grok(tmp_path, monkeypatch):
    """`grok` on PATH: `--help` prints $FAKE_GROK_HELP; otherwise it prints $FAKE_GROK_TRANSCRIPT, writes
    $FAKE_GROK_STDERR to stderr, appends its argv to $FAKE_GROK_ARGV and exits $FAKE_GROK_EXIT."""
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    exe = bindir / "grok"
    write_executable(exe, FAKE_GROK_CLI)
    if str(bindir) not in os.environ["PATH"].split(os.pathsep):
        monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    argv_log = tmp_path / "grok-argv.log"
    monkeypatch.setenv("FAKE_GROK_ARGV", str(argv_log))

    def use(transcript: Path = STREAM, exit_code: int = 0, stderr: str = "", help_text: str | None = None,
            echo: bool = False) -> None:
        monkeypatch.setenv("FAKE_GROK_TRANSCRIPT", str(transcript))
        monkeypatch.setenv("FAKE_GROK_EXIT", str(exit_code))
        monkeypatch.setenv("FAKE_GROK_STDERR", stderr)
        monkeypatch.setenv("FAKE_GROK_ECHO_KEYS", "1" if echo else "0")
        if help_text is not None:
            monkeypatch.setenv("FAKE_GROK_HELP", help_text)
        agents._grok_help.clear()
    use()
    use.calls = lambda: argv_log.read_text().splitlines() if argv_log.exists() else []
    return use


def test_grok_argv_leaves_off_flags_the_cli_does_not_list(tmp_path, fake_grok):
    layer = FakeLayer(tmp_path, [CLAUDE])
    agent = models.grok_agent(layer, CLAUDE)
    choice = models.grok_choice(agent, "heavy", "command", {})
    prompt = tmp_path / "prompt.md"
    fake_grok(help_text="usage: grok --model --prompt-file --max-turns\n")
    argv = agents.grok_argv(layer, agent, choice, prompt, tmp_path)
    assert "--add-dir" not in argv and "--no-memory" not in argv
    for flag, value in (("--model", "grok-4.7"), ("--prompt-file", str(prompt)),
                        ("--permission-mode", "acceptEdits"), ("--max-turns", str(CLAUDE["maxTurns"])),
                        ("--output-format", "streaming-messages-json"), ("--cwd", str(tmp_path))):
        assert argv[argv.index(flag) + 1] == value
    assert argv[0] == "grok"
    fake_grok(help_text="usage: grok --add-dir DIR --no-memory\n")
    safe = {**agent, "safeMode": True}
    argv = agents.grok_argv(layer, safe, choice, prompt, tmp_path)
    assert argv[argv.index("--add-dir") + 1] == str(tmp_path) and "--no-memory" in argv
    assert "--model" in argv and "--prompt-file" in argv and "--permission-mode" in argv and "--max-turns" in argv
    unsafe = {**agent, "safeMode": False}
    assert "--no-memory" not in agents.grok_argv(layer, unsafe, choice, prompt, tmp_path)


def _switch_layer(make_layer, steps_=None, agents_=None, budget_=None) -> Path:
    layer_dir = _layer(make_layer, agents=agents_ or [CLAUDE], steps_=steps_ or OPUS_STEP, budget_=budget_)
    models.write_agent(layer_dir, "grok")
    return layer_dir


def _record(data: dict, step: str) -> dict:
    return next(r for r in reversed(data["steps"]) if r["name"] == step)


def _fallbacks(layer_dir: Path, adw_id: str = ADW_ID) -> list[dict]:
    return [e for e in _events(layer_dir, adw_id) if e["type"] == "model.fallback"]


def test_a_chosen_grok_step_is_recorded_as_its_agent_without_a_fallback_note(make_layer, fake_grok):
    layer_dir = _switch_layer(make_layer)
    assert main("demo", layer_dir, ["x", "--adw-id", ADW_ID]) == 0
    data = _state(layer_dir)
    assert data["status"] == "passed"
    assert data["overrides"]["agent"] == "grok" and data["overrides"]["from"]["agent"] == "local setting"
    plan = _record(data, "plan")
    call = data["agent_calls"][0]
    assert len(data["agent_calls"]) == 1
    for record in (plan, call):
        assert record["agent"] == "grok" and record["agent_kind"] == "grok"
        assert record["model"] == models.GROK_TIERS["base"]
        assert record["agent_from"] == "local setting"
        assert "ranOnFallback" not in record
    assert not _fallbacks(layer_dir)
    assert (layer_dir / "agents" / ADW_ID / "plan" / "output.txt").read_text() == "grok says done"
    assert len(fake_grok.calls()) == 1


def test_a_fallback_step_is_distinguishable_from_a_chosen_one(make_layer, model_claude, grok_cli, fake_grok,
                                                              tmp_path):
    fell_dir = _layer(make_layer, agents=[CLAUDE, GROK], steps_=OPUS_STEP)
    model_claude("subscription.jsonl", 0, "subscription.jsonl", 0)
    model_claude.opus("subscription-rejected.jsonl", 1)
    assert main("demo", fell_dir, ["x", "--adw-id", ADW_ID]) == 0
    fell = _record(_state(fell_dir), "plan")
    assert fell["ranOnFallback"] == models.GROK_FALLBACK_NOTE and "agent_from" not in fell
    assert fell["agent"] == "grok"
    models.write_agent(fell_dir, "grok")
    assert main("demo", fell_dir, ["x", "--adw-id", "5ab5c0f4"]) == 0
    chosen = _record(_state(fell_dir, "5ab5c0f4"), "plan")
    assert chosen["agent"] == "grok" and chosen["agent_from"] == "local setting"
    assert "ranOnFallback" not in chosen
    assert chosen["model_from"] != models.MODEL_FROM_FALLBACK
    assert fell["model_from"] == models.MODEL_FROM_FALLBACK


def test_the_limit_fallback_still_applies_with_the_claude_code_choice(make_layer, model_claude, grok_cli):
    layer_dir = _layer(make_layer, agents=[CLAUDE, GROK], steps_=STEPS[:1] + STEPS[2:])
    assert not (layer_dir / models.AGENT_FILE).exists()
    model_claude("subscription-rejected.jsonl", 1, "subscription-rejected.jsonl", 1)
    assert main("demo", layer_dir, ["x", "--adw-id", ADW_ID]) == 0
    data = _state(layer_dir)
    assert [(c["agent"], c["model"]) for c in data["agent_calls"]] == [
        ("claude", FABLE), ("claude", OPUS), ("grok", "grok-test-heavy")]
    assert "agent" not in data["overrides"]
    assert all("agent_from" not in c for c in data["agent_calls"])


def test_a_limit_on_a_chosen_grok_call_stops_without_a_hop(make_layer, model_claude, fake_grok):
    model_claude("subscription.jsonl", 0, "subscription.jsonl", 0)   # a claude that would succeed, if called
    layer_dir = _switch_layer(make_layer)
    fake_grok(transcript=ERROR_STREAM, exit_code=1, stderr="429 Too Many Requests: rate limit reached")
    assert main("demo", layer_dir, ["x", "--adw-id", ADW_ID]) == 1
    data = _state(layer_dir)
    assert data["status"] == "failed"
    assert [(c["agent"], c["agent_kind"]) for c in data["agent_calls"]] == [("grok", "grok")]
    assert "ranOnFallback" not in _record(data, "plan")
    assert not _fallbacks(layer_dir)
    assert len(fake_grok.calls()) == 1
    assert "rate limit" in _record(data, "plan")["detail"]
    assert not (layer_dir / "agents" / ADW_ID / "plan" / f"raw.{OPUS}.jsonl").exists()


def test_grok_chosen_but_absent_is_a_clear_error(make_layer, monkeypatch, tmp_path):
    empty = tmp_path / "nogrok"
    empty.mkdir()
    for name in ("git", "env", "bash", "sh", "python3"):
        found = __import__("shutil").which(name)
        if found:
            (empty / name).symlink_to(found)
    monkeypatch.setenv("PATH", str(empty))
    layer_dir = _switch_layer(make_layer)
    assert main("demo", layer_dir, ["x", "--adw-id", ADW_ID]) == 1
    data = _state(layer_dir)
    detail = _record(data, "plan")["detail"]
    assert "grok CLI is not available" in detail and "claude-code" in detail
    assert data["agent_calls"] == []


def test_a_chosen_grok_call_is_not_stopped_by_the_claude_usage_threshold(make_layer, fake_grok, clock):
    # on-limit wait with a reset further away than the wait allows: a claude-code step would be handed
    # over before its call (test_usage.py); a run with on-limit stop is refused before it starts at all
    layer_dir = _switch_layer(make_layer, budget_=_limits(percent=90, on="wait", minutes=5))
    _write_status(layer_dir, {"seven_day": {"used": 0.95, "resets_at": WEEKLY_ISO}})
    assert main("demo", layer_dir, ["x", "--adw-id", ADW_ID]) == 0
    data = _state(layer_dir)
    assert data["status"] == "passed" and "stopped" not in data["usage"]
    assert [c["agent"] for c in data["agent_calls"]] == ["grok"]
    assert clock.slept == []


def test_no_grok_key_reaches_records_or_logs_of_a_chosen_call(make_layer, fake_grok, monkeypatch, tmp_path):
    secret = "xai-sentinel-chosen-5e19c2"
    monkeypatch.setenv("XAI_API_KEY", secret)
    monkeypatch.setattr(agents, "grok_env_file", lambda: tmp_path / "no-such-env")
    fake_grok(echo=True)
    layer_dir = _switch_layer(make_layer)
    assert main("demo", layer_dir, ["x", "--adw-id", ADW_ID]) == 0
    run = layer_dir / "agents" / ADW_ID
    names = ("state.json", "run.log", "events.jsonl", "raw.jsonl", "stderr.log", "output.txt")
    files = [p for p in run.rglob("*") if p.is_file() and p.name in names]
    assert {p.name for p in files} >= {"state.json", "events.jsonl", "raw.jsonl", "stderr.log", "output.txt"}
    for path in files:
        assert secret.encode() not in path.read_bytes(), path
    assert "<redacted>" in (run / "plan" / "stderr.log").read_text()
    assert "<redacted>" in (run / "plan" / "output.txt").read_text()


@pytest.mark.parametrize("limited", ["layer-run-usd", "max-cost-flag"])
def test_the_grok_switch_is_refused_under_a_cost_limit(make_layer, fake_grok, capsys, limited):
    # grok reports no cost: under a cost limit its calls would count as $0 and never stop the run
    if limited == "layer-run-usd":
        layer_dir = _switch_layer(make_layer, budget_=_limits(run=5.0))
        extra = []
    else:
        layer_dir = _switch_layer(make_layer)
        extra = ["--max-cost", "3"]
    assert main("demo", layer_dir, ["x", "--adw-id", ADW_ID, *extra]) == 2
    assert "reports no cost" in capsys.readouterr().err
    assert fake_grok.calls() == []
    state_file = layer_dir / "agents" / ADW_ID / "state.json"
    assert not state_file.exists() or not json.loads(state_file.read_text()).get("agent_calls")


def test_a_grok_call_is_recorded_as_cost_unknown(make_layer, fake_grok):
    from adw_modules import budget, state as state_module
    layer_dir = _switch_layer(make_layer)
    assert main("demo", layer_dir, ["x", "--adw-id", ADW_ID]) == 0
    data = _state(layer_dir)
    assert "grok (grok)" in data["cost"]["unreported"]
    assert [c["cost"] for c in data["agent_calls"]] == [None]
    assert "cost unknown" in budget.summary(state_module.load(layer_dir, ADW_ID))
