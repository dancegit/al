"""A per-run agent switch (--agent / AL_AGENT) to a CLI the sandbox image does not install is refused at
start: the workflow's agent runs inside its podman environment, and env/Containerfile (the recipe the image
is built from) has no install line for that CLI. The run exits 2 before anything starts. A layer whose image
installs the CLI, host runs and the layer's local agent setting are not refused."""
from __future__ import annotations

import json

import pytest

from adw_modules import ir, models
from adw_modules.runner import main
from test_agent_switch import clean_agent_env, fake_grok  # noqa: F401 — fixtures
from test_grok_mount import _podman_environments
from test_model_fallback import GROK, OPUS_STEP
from test_usage import ADW_ID, CLAUDE, _layer

GROK_INSTALL = "RUN curl -fsSL https://x.ai/cli/grok-1.0.0-linux-x86_64 -o /usr/local/bin/grok\n"


def _claude_only(make_layer):
    return _layer(_podman_environments(make_layer), agents=[CLAUDE], steps_=OPUS_STEP)


def _check(layer_dir, **kw) -> None:
    loaded = ir.load(layer_dir)
    models.check_overrides(loaded, loaded.validate_adw("demo"), models.overrides(None, [], None, **kw))


@pytest.mark.parametrize("how", ["flag", "env"])
def test_a_per_run_grok_switch_on_a_claude_only_agent_inside_layer_is_refused_at_start(
        make_layer, fake_grok, capsys, monkeypatch, how):
    layer_dir = _claude_only(make_layer)
    assert (layer_dir / "env" / "Containerfile").read_text() == "FROM debian\n"
    extra = []
    if how == "flag":
        extra = ["--agent", "grok"]
    else:
        monkeypatch.setenv("AL_AGENT", "grok")
    assert main("demo", layer_dir, ["x", "--adw-id", ADW_ID, *extra]) == 2
    err = capsys.readouterr().err
    assert "grok" in err and "#:id grok" in err and "al gen" in err
    assert ("--agent grok" if how == "flag" else "AL_AGENT grok") in err
    assert not (layer_dir / "trees" / ADW_ID).exists()
    state_file = layer_dir / "agents" / ADW_ID / "state.json"
    assert not state_file.exists() or not json.loads(state_file.read_text()).get("agent_calls")
    assert fake_grok.calls() == []


def test_a_layer_whose_image_installs_grok_accepts_the_switch(make_layer):
    layer_dir = _layer(_podman_environments(make_layer), agents=[CLAUDE, GROK], steps_=OPUS_STEP)
    # what `al gen` writes for a layer that declares a grok agent
    (layer_dir / "env" / "Containerfile").write_text("FROM debian\n" + GROK_INSTALL, encoding="utf-8")
    _check(layer_dir, environ={}, agent="grok")


def _host_layer(make_layer, case: str):
    if case == "worktree-only":
        layer_dir = _layer(make_layer, agents=[CLAUDE], steps_=OPUS_STEP)
        (layer_dir / "env").mkdir(exist_ok=True)
        (layer_dir / "env" / "Containerfile").write_text("FROM debian\n", encoding="utf-8")
        return layer_dir

    def on_host(ir_: dict):
        ir_ = {**ir_, "environments": [{**e, "agentInside": False} if e.get("kind") == "podman" else e
                                       for e in ir_["environments"]]}
        return make_layer(ir_)

    return _layer(_podman_environments(on_host), agents=[CLAUDE], steps_=OPUS_STEP)


@pytest.mark.parametrize("case", ["worktree-only", "agent-on-host"])
def test_host_runs_are_unchanged(make_layer, case):
    layer_dir = _host_layer(make_layer, case)
    if case == "agent-on-host":
        option = next(e for e in ir.load(layer_dir).ir["environments"] if e.get("kind") == "podman")
        assert option["agentInside"] is False
        assert (layer_dir / "env" / "Containerfile").read_text() == "FROM debian\n"
    _check(layer_dir, environ={}, agent="grok")
    _check(layer_dir, environ={"AL_AGENT": "grok"})


def test_the_local_setting_is_not_refused(make_layer):
    layer_dir = _claude_only(make_layer)
    models.write_agent(layer_dir, "grok")
    _check(layer_dir, environ={}, agent_setting="grok")
