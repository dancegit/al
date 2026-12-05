"""The Bash time limit of an agent step: how it is resolved (step, layer, environment, built-in
default), that it reaches the `claude` process in its environment and in its argv, and that the
step record says which value applied. No network and no real model: `claude` is a script on PATH."""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from adw_modules import agents, bashlimit  # noqa: E402
from adw_modules.agents import run_agent  # noqa: E402
from test_agents import CLAUDE_AGENT, _fake_claude, setup_run  # noqa: E402

LONG = {"maxMs": 2700000, "defaultMs": 600000, "maxFrom": "built-in default", "defaultFrom": "built-in default"}
OTHER = {"maxMs": 1200000, "defaultMs": None, "maxFrom": "built-in default", "defaultFrom": ""}
RESULT = '{"type":"result","subtype":"success","result":"done","is_error":false}'


# ---------------------------------------------------------------- resolution

@pytest.mark.parametrize("template", ["build", "implement", "test", "resolve-test", "e2e-test", "run-plan",
                                      "plan-build-improve"])
def test_builtin_defaults_by_step_class(template) -> None:
    assert bashlimit.resolve({}, None, {"template": template}, "run", {}) == LONG


@pytest.mark.parametrize("template", ["plan-feature", "review", "commit", "classify", "custom"])
def test_builtin_defaults_by_step_class_for_other_steps(template) -> None:
    assert bashlimit.resolve({}, None, {"template": template}, "run", {}) == OTHER


def test_builtin_defaults_by_step_class_for_a_check() -> None:
    assert bashlimit.resolve({}, None, {"template": "custom"}, "check", {}) == LONG
    assert bashlimit.step_class({"template": "custom"}, "check") == "long"
    assert bashlimit.step_class({"template": "custom"}, "run") == "other"
    assert bashlimit.step_class({}, "") == "other"


def test_layer_values_replace_the_defaults() -> None:
    agent = {"bashTimeoutMin": 60, "bashDefaultTimeoutMin": 15}
    for template in ("implement", "plan-feature"):
        assert bashlimit.resolve(agent, None, {"template": template}, "run", {}) == {
            "maxMs": 3600000, "defaultMs": 900000, "maxFrom": "layer", "defaultFrom": "layer"}
    assert bashlimit.resolve({"bashTimeoutMin": 30, "bashDefaultTimeoutMin": None}, None, {"template": "build"},
                             "run", {}) == {"maxMs": 1800000, "defaultMs": 600000, "maxFrom": "layer",
                                            "defaultFrom": "built-in default"}


def test_a_step_override_wins_over_the_layer() -> None:
    step = {"bashTimeoutMin": 90, "bashDefaultTimeoutMin": None}
    assert bashlimit.resolve({"bashTimeoutMin": 60, "bashDefaultTimeoutMin": 15}, step, {"template": "implement"},
                             "run", {}) == {"maxMs": 5400000, "defaultMs": 900000, "maxFrom": "step",
                                            "defaultFrom": "layer"}
    assert bashlimit.resolve({"bashTimeoutMin": 60}, step, {"template": "implement"}, "run", {}) == {
        "maxMs": 5400000, "defaultMs": 600000, "maxFrom": "step", "defaultFrom": "built-in default"}
    assert bashlimit.resolve({"bashDefaultTimeoutMin": 15}, {"bashDefaultTimeoutMin": 5}, {"template": "review"},
                             "run", {}) == {"maxMs": 1200000, "defaultMs": 300000, "maxFrom": "built-in default",
                                            "defaultFrom": "step"}


def test_an_environment_value_wins_only_when_nothing_is_declared() -> None:
    environ = {"BASH_MAX_TIMEOUT_MS": "7200000", "BASH_DEFAULT_TIMEOUT_MS": "300000"}
    assert bashlimit.resolve({}, None, {"template": "implement"}, "run", environ) == {
        "maxMs": 7200000, "defaultMs": 300000, "maxFrom": "environment", "defaultFrom": "environment"}
    assert bashlimit.resolve({"bashTimeoutMin": 60}, None, {"template": "implement"}, "run", environ) == {
        "maxMs": 3600000, "defaultMs": 300000, "maxFrom": "layer", "defaultFrom": "environment"}
    for bad in ("0", "-1", "abc", ""):
        ignored = {"BASH_MAX_TIMEOUT_MS": bad, "BASH_DEFAULT_TIMEOUT_MS": bad}
        assert bashlimit.resolve({}, None, {"template": "implement"}, "run", ignored) == LONG, bad
        assert bashlimit.resolve({}, None, {"template": "review"}, "run", ignored) == OTHER, bad


def test_declared_values_that_are_no_positive_integer_do_not_count() -> None:
    for bad in (True, 0, -3, "45", 2.5, None):
        agent = {"bashTimeoutMin": bad, "bashDefaultTimeoutMin": bad}
        assert bashlimit.resolve(agent, dict(agent), {"template": "implement"}, "run", {}) == LONG, bad


def test_default_never_exceeds_max() -> None:
    assert bashlimit.resolve({}, {"bashTimeoutMin": 5}, {"template": "build"}, "run", {}) == {
        "maxMs": 300000, "defaultMs": 300000, "maxFrom": "step", "defaultFrom": "built-in default"}
    assert bashlimit.resolve({"bashTimeoutMin": 10, "bashDefaultTimeoutMin": 30}, None, {"template": "review"},
                             "run", {})["defaultMs"] == 600000


def test_env_names_and_milliseconds() -> None:
    assert bashlimit.env(LONG) == {"BASH_MAX_TIMEOUT_MS": "2700000", "BASH_DEFAULT_TIMEOUT_MS": "600000"}
    assert bashlimit.env(OTHER) == {"BASH_MAX_TIMEOUT_MS": "1200000"}
    assert bashlimit.env(None) == {}
    assert (bashlimit.MAX_ENV, bashlimit.DEFAULT_ENV) == ("BASH_MAX_TIMEOUT_MS", "BASH_DEFAULT_TIMEOUT_MS")


def test_claude_env_carries_the_limit(monkeypatch) -> None:
    monkeypatch.delenv("BASH_MAX_TIMEOUT_MS", raising=False)
    monkeypatch.delenv("BASH_DEFAULT_TIMEOUT_MS", raising=False)
    env = agents._claude_env(SimpleNamespace(env={}), None, LONG)
    assert env["BASH_MAX_TIMEOUT_MS"] == "2700000" and env["BASH_DEFAULT_TIMEOUT_MS"] == "600000"
    bare = agents._claude_env(SimpleNamespace(env={}))
    assert "BASH_MAX_TIMEOUT_MS" not in bare and "BASH_DEFAULT_TIMEOUT_MS" not in bare


# ---------------------------------------------------------------- end to end: the fake CLI's environment

def _layer(make_layer, monkeypatch, tmp_path, agent=None, steps=None, extra_agents=()):
    """A layer with a claude-code agent, a build command (template implement), a plan command
    (template plan-chore), a resolve command and an ADW whose steps name them; `claude` writes its
    environment to env.txt and prints a result."""
    monkeypatch.delenv("BASH_MAX_TIMEOUT_MS", raising=False)
    monkeypatch.delenv("BASH_DEFAULT_TIMEOUT_MS", raising=False)
    seen = tmp_path / "env.txt"
    _fake_claude(tmp_path, monkeypatch, f"env > {seen}\ncat > /dev/null\nprintf '%s\\n' '{RESULT}'\n")
    layer, run_state, env = setup_run(make_layer, {
        "agents": [{**CLAUDE_AGENT, **(agent or {})}, *extra_agents],
        "commands": [
            {"name": "build", "template": "implement", "modelSet": "base", "output": "text"},
            {"name": "plan", "template": "plan-chore", "modelSet": "base", "output": "text"},
            {"name": "fix", "template": "custom", "modelSet": "base", "output": "text"},
        ],
        "adws": [{"name": "demo", "agent": "mock-agent", "environment": ["worktree"],
                  "steps": steps or [{"kind": "run", "name": "build", "command": "build"},
                                     {"kind": "run", "name": "plan", "command": "plan"}]}],
    })
    return layer, run_state, env, seen


def _call(layer, run_state, env, seen, owner, kind, command, step_name=None) -> list[str]:
    """One agent call owned by the running step record `owner`; → the lines of the CLI's environment."""
    for record in run_state.steps:
        record["status"] = "passed"
    run_state.steps.append({"name": owner, "kind": kind, "status": "running"})
    seen.unlink(missing_ok=True)
    assert run_agent(layer, run_state, step_name or owner, command, [], "base", env) == "done"
    return seen.read_text().splitlines()


def _bash_lines(lines: list[str]) -> list[str]:
    return sorted(line for line in lines if line.startswith("BASH_") and "TIMEOUT" in line)


def test_the_agent_gets_the_builtin_defaults(make_layer, monkeypatch, tmp_path) -> None:
    layer, run_state, env, seen = _layer(make_layer, monkeypatch, tmp_path)
    lines = _call(layer, run_state, env, seen, "build", "run", "build")
    assert _bash_lines(lines) == ["BASH_DEFAULT_TIMEOUT_MS=600000", "BASH_MAX_TIMEOUT_MS=2700000"]
    assert "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1" in lines
    assert run_state.steps[-1]["bashLimit"] == LONG
    assert run_state.agent_calls[-1]["bashLimit"] == LONG
    lines = _call(layer, run_state, env, seen, "plan", "run", "plan")
    assert _bash_lines(lines) == ["BASH_MAX_TIMEOUT_MS=1200000"]
    assert run_state.steps[-1]["bashLimit"] == OTHER
    assert run_state.agent_calls[-1]["bashLimit"] == OTHER
    assert run_state.agent_calls[0]["bashLimit"] == LONG           # every call keeps its own


def test_an_environment_value_reaches_the_agent_when_nothing_is_declared(make_layer, monkeypatch, tmp_path) -> None:
    layer, run_state, env, seen = _layer(make_layer, monkeypatch, tmp_path)
    monkeypatch.setenv("BASH_MAX_TIMEOUT_MS", "7200000")
    lines = _call(layer, run_state, env, seen, "build", "run", "build")
    assert _bash_lines(lines) == ["BASH_DEFAULT_TIMEOUT_MS=600000", "BASH_MAX_TIMEOUT_MS=7200000"]
    assert run_state.steps[-1]["bashLimit"] == {**LONG, "maxMs": 7200000, "maxFrom": "environment"}


def test_the_agent_gets_the_layer_values(make_layer, monkeypatch, tmp_path) -> None:
    layer, run_state, env, seen = _layer(make_layer, monkeypatch, tmp_path,
                                         agent={"bashTimeoutMin": 60, "bashDefaultTimeoutMin": 15})
    expected = {"maxMs": 3600000, "defaultMs": 900000, "maxFrom": "layer", "defaultFrom": "layer"}
    for step in ("build", "plan"):
        lines = _call(layer, run_state, env, seen, step, "run", step)
        assert _bash_lines(lines) == ["BASH_DEFAULT_TIMEOUT_MS=900000", "BASH_MAX_TIMEOUT_MS=3600000"], step
        assert run_state.steps[-1]["bashLimit"] == expected, step
        assert run_state.agent_calls[-1]["bashLimit"] == expected, step


def test_the_agent_gets_the_step_override(make_layer, monkeypatch, tmp_path) -> None:
    steps = [{"kind": "run", "name": "build", "command": "build", "bashTimeoutMin": 90, "bashDefaultTimeoutMin": None},
             {"kind": "run", "name": "plan", "command": "plan", "bashTimeoutMin": None, "bashDefaultTimeoutMin": None}]
    layer, run_state, env, seen = _layer(make_layer, monkeypatch, tmp_path, steps=steps)
    lines = _call(layer, run_state, env, seen, "build", "run", "build")
    assert _bash_lines(lines) == ["BASH_DEFAULT_TIMEOUT_MS=600000", "BASH_MAX_TIMEOUT_MS=5400000"]
    assert run_state.steps[-1]["bashLimit"] == {"maxMs": 5400000, "defaultMs": 600000, "maxFrom": "step",
                                                "defaultFrom": "built-in default"}
    lines = _call(layer, run_state, env, seen, "plan", "run", "plan")
    assert _bash_lines(lines) == ["BASH_MAX_TIMEOUT_MS=1200000"]
    assert run_state.steps[-1]["bashLimit"] == OTHER


def test_a_check_s_resolve_agent_gets_the_check_values(make_layer, monkeypatch, tmp_path) -> None:
    steps = [{"kind": "check", "name": "t", "cmd": "test", "resolve": "fix", "bashTimeoutMin": 30,
              "bashDefaultTimeoutMin": None}]
    layer, run_state, env, seen = _layer(make_layer, monkeypatch, tmp_path, steps=steps)
    lines = _call(layer, run_state, env, seen, "t", "check", "fix", step_name="t-resolve-1")
    assert _bash_lines(lines) == ["BASH_DEFAULT_TIMEOUT_MS=600000", "BASH_MAX_TIMEOUT_MS=1800000"]
    expected = {"maxMs": 1800000, "defaultMs": 600000, "maxFrom": "step", "defaultFrom": "built-in default"}
    assert run_state.steps[-1]["bashLimit"] == expected
    assert run_state.agent_calls[-1]["step"] == "t-resolve-1"
    assert run_state.agent_calls[-1]["bashLimit"] == expected


def test_the_limit_is_in_the_agent_s_argv(make_layer, monkeypatch, tmp_path) -> None:
    layer, run_state, env, _seen = _layer(make_layer, monkeypatch, tmp_path)
    captured: dict = {}

    def fake_process(argv, **kwargs):
        captured["argv"], captured["env"] = list(argv), dict(kwargs["env"])
        return RESULT + "\n"

    monkeypatch.setattr(agents, "_run_process", fake_process)
    run_state.steps.append({"name": "build", "kind": "run", "status": "running"})
    assert run_agent(layer, run_state, "build", "build", [], "base", env) == "done"
    argv = captured["argv"]
    assert argv[0] == "env"
    prefix = argv[1:argv.index("claude")]
    assert "BASH_MAX_TIMEOUT_MS=2700000" in prefix                 # what reaches an agent inside the container
    assert "BASH_DEFAULT_TIMEOUT_MS=600000" in prefix
    assert "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1" in prefix
    assert all("=" in item for item in prefix)
    assert captured["env"]["BASH_MAX_TIMEOUT_MS"] == "2700000"
    assert captured["env"]["BASH_DEFAULT_TIMEOUT_MS"] == "600000"


def test_a_step_without_a_default_has_none_in_its_argv(make_layer, monkeypatch, tmp_path) -> None:
    layer, run_state, env, _seen = _layer(make_layer, monkeypatch, tmp_path)
    captured: dict = {}
    monkeypatch.setattr(agents, "_run_process",
                        lambda argv, **kwargs: captured.update(argv=list(argv)) or RESULT + "\n")
    run_state.steps.append({"name": "plan", "kind": "run", "status": "running"})
    assert run_agent(layer, run_state, "plan", "plan", [], "base", env) == "done"
    prefix = captured["argv"][1:captured["argv"].index("claude")]
    assert "BASH_MAX_TIMEOUT_MS=1200000" in prefix
    assert not [item for item in prefix if item.startswith("BASH_DEFAULT_TIMEOUT_MS")]


def test_a_dry_run_and_other_agents_record_no_limit(make_layer, monkeypatch, tmp_path) -> None:
    custom_seen = tmp_path / "custom-env.txt"
    custom = {"id": "other", "kind": "custom", "status": "stable", "command": f"env > {custom_seen}; cat",
              "modelBase": "", "modelHeavy": "", "timeout": 30}
    layer, run_state, env, seen = _layer(make_layer, monkeypatch, tmp_path, extra_agents=(custom,))
    run_state.steps.append({"name": "build", "kind": "run", "status": "running"})
    run_agent(layer, run_state, "build", "build", [], "base", env, agent_id="other")
    assert _bash_lines(custom_seen.read_text().splitlines()) == []
    assert "bashLimit" not in run_state.steps[-1]
    assert "bashLimit" not in run_state.agent_calls[-1]

    run_state.dry_run = True
    run_agent(layer, run_state, "build", "build", [], "base", env)
    assert "bashLimit" not in run_state.steps[-1]
    assert "bashLimit" not in run_state.agent_calls[-1]
    assert not seen.exists()                                       # the mock ran, not the CLI


# ---------------------------------------------------------------- the rule on the prompt

def test_long_command_prompts_get_the_long_rule() -> None:
    long_prompt = "# x\n\n## Long commands\n\nRun a long suite in the background.\n"
    assert agents.with_rules(long_prompt).startswith(agents.LONG_COMMAND_RULE)
    assert agents.with_rules(long_prompt).endswith(long_prompt)
    assert agents.with_rules("# x\n").startswith(agents.NO_BACKGROUND_RULE)
    assert agents.with_rules("# x\nsee the ## Long commands section\n").startswith(agents.NO_BACKGROUND_RULE)
    with_front = "---\ndescription: d\n---\n# x\n\n## Long commands\n"
    assert agents.with_rules(with_front).startswith("---\ndescription: d\n---\n" + agents.LONG_COMMAND_RULE)
    for rule in (agents.LONG_COMMAND_RULE, agents.NO_BACKGROUND_RULE):
        assert rule.startswith("## This step ends when your turn ends\n")
        assert "Commands still running when you finish are stopped" in rule
    assert "Long commands" in agents.LONG_COMMAND_RULE
    assert "never start one in the background" not in agents.LONG_COMMAND_RULE
    assert "never start one in the background" in agents.NO_BACKGROUND_RULE
    assert agents.LONG_COMMAND_HEADING == "## Long commands"
