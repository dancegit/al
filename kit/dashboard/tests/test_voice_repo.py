"""The voice helper's repository: the page's selection, else the layer's own repository (its codebase root
in the workspace), else none with a reason; a spoken name fuzzy-matched over the workspace and confirmed,
two equally likely names read back. The helper never asks the person to select a repository. The helper's
agent is faked (helper_via_layer patched). Every name here is invented."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import dashboard as d
import start_layer
import workspace_fixtures

S = "s" * 32
NEVER = ("none selected", "select one", "Repos view", "not saved")
RULE = "Never ask the person to select a repository"


@pytest.fixture()
def site(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> d.Model:
    """A workspace of four repositories; the layer mailnotifierapp on mail-notifier-app, and the layer
    orphan whose codebase is outside the workspace."""
    for name in ("AL_APP_ROOT", "AL_VOICE_TOKEN", "AL_VOICE_NET_LOG"):
        monkeypatch.delenv(name, raising=False)
    ws_dir = tmp_path / "ws"
    for name in ("mail-notifier-app", "cart-service", "billing-api", "billing-app"):
        workspace_fixtures.make_repo(ws_dir, name, {"README.md": f"# {name}\n"})
    layers = tmp_path / "layers"
    mail = start_layer.build_layer(layers, "mailnotifierapp", ws_dir / "mail-notifier-app", None,
                                   port_base=28850, voice=True)
    orphan = start_layer.build_layer(layers, "orphan", start_layer.build_app(tmp_path / "elsewhere"), None,
                                     port_base=28900, voice=True)
    ws = d.Workspace([ws_dir], 1, None)
    ws.refresh()
    model = d.Model([mail, orphan], [], workspace=ws, voice_dir=tmp_path / "voice")
    model.discover()
    model.tick()
    return model


def _all(model: d.Model, conv: d.Conversation, job_action: dict[str, Any]) -> tuple[str, dict[str, Any], tuple]:
    layer = model.layers[conv.layer]
    return (d.helper_context(model, conv)["repository"], d.run_helper_tool(model, conv, "repo_state", {}),
            d.validate_action(model, layer, conv, job_action))


def test_layer_repository_without_selection(site):
    model = site
    conv = model.conversations.get(S, "mailnotifierapp")   # the dock opens it with no repository
    context, state, job = _all(model, conv, {"kind": "job", "action": "scout"})
    assert context == "mail-notifier-app"
    assert state["repo"]["key"] == "mail-notifier-app"
    assert job == ({"kind": "job", "repo": "mail-notifier-app", "action": "scout"}, "")
    prompt = d.helper_prompt(conv, [], d.helper_context(model, conv))
    assert "none selected" not in prompt and "select one on the Repos view" not in prompt


def test_codebase_outside_the_workspace_says_why(site):
    model = site
    conv = model.conversations.get(S, "orphan")
    context, state, job = _all(model, conv, {"kind": "job", "action": "scout"})
    assert context == "(none: this layer's codebase is not in the workspace)"
    assert state == {"layer": "orphan", "repo": None, "reason": "this layer's codebase is not in the workspace"}
    assert job[0] is None
    assert "this layer's codebase is not in the workspace" in job[1] and "select" not in job[1]


def test_page_repository_wins_and_a_later_selection_reaches_the_conversation(site):
    model = site
    conv = model.conversations.get(S, "mailnotifierapp", "cart-service")
    context, state, job = _all(model, conv, {"kind": "job", "action": "check"})
    assert context == "cart-service" and state["repo"]["key"] == "cart-service"
    assert job == ({"kind": "job", "repo": "cart-service", "action": "check"}, "")
    again = model.conversations.get(S, "mailnotifierapp", "billing-api")   # the next turn of an open dock
    assert again is conv
    context, state, job = _all(model, conv, {"kind": "job", "action": "check"})
    assert context == "billing-api" and state["repo"]["key"] == "billing-api"
    assert job == ({"kind": "job", "repo": "billing-api", "action": "check"}, "")


def test_misheard_repository_is_confirmed_not_refused(site, monkeypatch):
    model = site
    conv = model.conversations.get(S, "mailnotifierapp")
    replies = iter([
        {"say": "Let me look.", "tool": "repo_state", "args": {"name": "mail notifier app"}},
        {"say": "It is mail-notifier-app."},
        {"say": "Let me check.", "tool": "repo_state", "args": {"name": "Male notifier app"}},
        {"say": "You mean mail-notifier-app?"},
    ])
    prompts: list[str] = []
    results: list[dict[str, Any]] = []
    real_tool = d.run_helper_tool

    def fake(layer, prompt, timeout=d.HELPER_TIMEOUT):
        prompts.append(prompt)
        return {"status": "ok", "reply": json.dumps(next(replies)), "cost": 0.0, "model": "mock"}

    def spy(model_, conv_, name, args):
        result = real_tool(model_, conv_, name, args)
        results.append(result)
        return result

    monkeypatch.setattr(d, "helper_via_layer", fake)
    monkeypatch.setattr(d, "run_helper_tool", spy)
    d.helper_turn(model, conv, "What can you tell me about the mail notifier app repo?")
    d.helper_turn(model, conv, "I selected the Male notifier app.")
    assert len(results) == 2 and len(prompts) == 4
    assert results[0]["repo"]["key"] == "mail-notifier-app" and "confirm" not in results[0]
    assert results[1]["repo"]["key"] == "mail-notifier-app"
    assert results[1]["confirm"] == "You mean mail-notifier-app?"
    for prompt in prompts:
        assert not [text for text in NEVER if text in prompt], prompt
        assert RULE in prompt


def test_two_equally_likely_repositories_are_read_back(site):
    model = site
    conv = model.conversations.get(S, "mailnotifierapp")
    state = d.run_helper_tool(model, conv, "repo_state", {"name": "billing ap"})
    assert state["repo"] is None
    assert state["candidates"] == ["billing-api", "billing-app"]
    assert state["ask"] == "Do you mean billing-api or billing-app?"
    command, error = d.validate_action(model, model.layers["mailnotifierapp"], conv,
                                       {"kind": "job", "action": "check", "repo": "billing ap"})
    assert command is None and "which repository: billing-api or billing-app? ask the person" in error
