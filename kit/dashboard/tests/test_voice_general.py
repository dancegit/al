"""The voice helper's General mode: one conversation (layer key "*") that sees every watched layer, borrowing
the host's speech and helper agent. The host and when General is off; the layers tool and runs across
layers; the target layer resolved from the page, from speech, and asked about when unsure; actions under the
target layer's own rules, behind the person's yes, also for a layer without (voice …); its repository; and
redacted tool results. The helper's agent is faked (helper_via_layer patched). Every name here is invented
(tests/page_context_fixtures.py)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import dashboard as d
import page_context_fixtures as pf
import start_layer
from test_voice_page_context import mock_reply, run_page, site  # noqa: F401 — `site` is a fixture

S = "s" * 32
NEVER = ("no repository selected", "none selected", "select one")


def general(site: dict[str, Any], **flags: Any) -> tuple[d.Model, d.Conversation]:
    model = pf.model_for(site, site["tmp"], **flags)
    return model, model.conversations.get(S, d.GENERAL_KEY)


def agent(monkeypatch: pytest.MonkeyPatch, *replies: dict[str, Any] | None) -> list[str]:
    """The helper's agent: each call answers the next of `replies`, or (None, or when they run out) the
    charts layer's mock rules. → the prompts it was given."""
    queue = list(replies)
    prompts: list[str] = []

    def fake(layer, prompt, timeout=d.HELPER_TIMEOUT):
        prompts.append(prompt)
        reply = queue.pop(0) if queue else None
        text = json.dumps(reply) if reply is not None else mock_reply(layer.path, prompt)
        return {"status": "ok", "reply": text, "cost": 0.0, "model": "mock"}

    monkeypatch.setattr(d, "helper_via_layer", fake)
    return prompts


def context_of(prompt: str) -> dict[str, Any]:
    return json.loads(prompt.split("### Context\n", 1)[1].split("\n\n### Conversation", 1)[0])


def test_general_status_host_and_off(site, tmp_path):
    model, _conv = general(site)
    status = d.general_status(model)
    assert status["enabled"] is True and status["host"] == "charts" and status["why"] == ""
    assert status["layers"] == ["charts", "ledger", "shopfront"]
    assert model.snapshot()["voice_general"]["host"] == "charts"
    off = d.general_status(pf.model_for(site, site["tmp"], no_general=True))
    assert off["enabled"] is False and off["why"] == "the dashboard was started with --no-general"
    quiet = d.general_status(pf.model_for(site, site["tmp"], no_voice=True))
    assert quiet["enabled"] is False and "--no-voice" in quiet["why"]
    none = d.Model([site["shopfront"], site["ledger"]], [], voice_dir=tmp_path / "v2", voice_fake=tmp_path / "fake.json")
    none.discover()
    status = d.general_status(none)
    assert status["enabled"] is False and status["host"] == ""
    assert status["why"].startswith("no layer has its voice models set up: run `al voice NAME setup`")
    conv = none.conversations.get(S, d.GENERAL_KEY)
    assert d.helper_host(none, conv) is None
    assert d.helper_turn(none, conv, "hello")["reply"]["text"] == "General needs a layer with its voice set up."


def test_general_sees_every_layer(site):
    model, conv = general(site)
    layers = {row["layer"]: row for row in d.run_helper_tool(model, conv, "layers", {})["layers"]}
    assert list(layers) == ["charts", "ledger", "shopfront"]
    assert layers["shopfront"]["repository"] == "shopfront-app" and layers["charts"]["repository"] == "charts-app"
    assert layers["ledger"]["repository"].startswith("(none:")
    assert (layers["shopfront"]["needs_you"], layers["shopfront"]["running"]) == (2, 0)
    assert layers["ledger"]["running"] == 1
    assert layers["shopfront"]["decider"] == "suggest" and layers["ledger"]["decider"] == "off"
    assert layers["charts"]["voice"] is True and layers["ledger"]["voice"] is False
    runs = d.run_helper_tool(model, conv, "list_runs", {"limit": 10})
    assert {(r["layer"], r["run"]) for r in runs["runs"]} == {
        ("shopfront", pf.STOPPED), ("shopfront", pf.WAITING), ("ledger", pf.RUNNING)}
    needs = d.run_helper_tool(model, conv, "needs_you", {})
    assert {(r["layer"], r["run"]) for r in needs["runs"]} == {("shopfront", pf.STOPPED), ("shopfront", pf.WAITING)}
    only = d.run_helper_tool(model, conv, "list_runs", {"layer": "ledger"})
    assert [r["run"] for r in only["runs"]] == [pf.RUNNING]
    assert d.run_helper_tool(model, conv, "list_runs", {"layer": "attic"})["error"].startswith("no such layer: attic")
    # a run id found in two layers: the agent is told to ask which
    pf.stopped_run(site["ledger"], pf.STOPPED)
    answer = d.run_helper_tool(model, conv, "run_summary", {"run": pf.STOPPED})
    assert answer == {"error": f"run {pf.STOPPED} is in layers ledger and shopfront: ask which"}
    named = d.run_helper_tool(model, conv, "run_summary", {"run": pf.STOPPED, "layer": "shopfront"})
    assert named["layer"] == "shopfront" and named["status"] == "failed"


def test_layer_resolved_from_the_page(site):
    model, conv = general(site)
    conv.set_page(model, run_page())
    assert conv.target == "shopfront" and conv.target_by == "page"
    answer = d.run_helper_tool(model, conv, "run_summary", {"run": pf.STOPPED})
    assert answer["layer"] == "shopfront" and answer["failed_step"] == "test-ts"
    assert d.run_helper_tool(model, conv, "startables", {})["workflows"]
    assert d.helper_context(model, conv)["layer"] == "shopfront"


def test_layer_resolved_from_speech(site, monkeypatch):
    model, conv = general(site)
    conv.set_page(model, {"view": "layer", "layer": "shopfront"})
    assert conv.target == "shopfront"
    prompts = agent(monkeypatch, {"say": "The ledger layer has one run going."})
    d.helper_turn(model, conv, "how is the ledger layer doing")
    assert (conv.target, conv.target_by) == ("ledger", "speech")
    assert context_of(prompts[0])["layer"] == "ledger"
    assert d.said_layers(model, "the shop front and the charts") == ["shopfront", "charts"]
    assert d.said_layers(model, "how are the ledgr layer runs") == ["ledger"]     # misheard, before "layer"
    assert d.said_layers(model, "what is running") == []


def test_ambiguous_layer_is_asked(site, monkeypatch):
    model, conv = general(site)
    prompts = agent(monkeypatch, {"say": "Shopfront has two runs that need you."})
    asked = d.helper_turn(model, conv, "compare the charts and the shopfront runs")
    assert asked["reply"]["text"] == "Which layer: charts or shopfront?"
    assert asked["dialogue"]["state"] == "clarify" and asked["dialogue"]["slot"] == "layer"
    assert [o["value"] for o in asked["dialogue"]["options"]] == ["charts", "shopfront"]
    assert prompts == []                                                   # no agent call
    answered = d.helper_turn(model, conv, "shopfront")
    assert conv.target == "shopfront" and len(prompts) == 1
    assert prompts[0].rsplit("### Latest\n", 1)[1] == "compare the charts and the shopfront runs"
    assert answered["reply"]["text"] == "Shopfront has two runs that need you." and answered["dialogue"]["state"] == "idle"
    # no page and no layer named: an action asks which layer, with every layer
    fresh = model.conversations.get("t" * 32, d.GENERAL_KEY)
    agent(monkeypatch, {"say": "", "tool": "propose", "args": {"action": {"kind": "resume"}}})
    turn = d.helper_turn(model, fresh, "resume it")
    assert turn["reply"]["text"] == "Which layer: charts, ledger or shopfront?"
    assert [o["value"] for o in turn["dialogue"]["options"]] == ["charts", "ledger", "shopfront"]
    assert turn["card"] is None and model.proposals.open_for(fresh.id) is None


def test_general_action_follows_the_layers_rules(site, monkeypatch):
    model, conv = general(site)
    controls: list[Any] = []
    executed: list[Any] = []
    monkeypatch.setattr(d, "run_control_via_layer", lambda *a, **k: controls.append(a) or (0, {"status": "resumed"}, ""))
    monkeypatch.setattr(d, "execute_proposal", lambda *a, **k: executed.append(a) or (202, {}))
    assert model.standin_view(model.layers["shopfront"])["mode"] == "suggest"
    agent(monkeypatch)                                                     # the charts mock: "resume" proposes
    conv.set_page(model, run_page())
    turn = d.helper_turn(model, conv, "resume it")
    card = turn["card"]
    assert turn["reply"]["text"].startswith("In layer shopfront: Resume run C 4 F 1.")
    assert card["layer"] == "shopfront" and card["run"] == pf.STOPPED and card["state"] == "proposed"
    proposal = model.proposals.get(card["id"])
    assert proposal.layer == "shopfront" and proposal.state == "proposed"
    assert controls == [] and executed == []
    assert model.proposals.approve(proposal.id, S, proposal.digest, 1.0, model, model.layers["shopfront"]) == (
        409, "not confirmed: answer yes first")
    yes = d.helper_turn(model, conv, "yes")
    assert yes["card"]["state"] == "confirmed" and yes["dialogue"]["decision"] == "yes"
    assert controls == [] and executed == []                               # the yes alone runs nothing


def test_general_works_for_a_layer_without_voice(site, monkeypatch):
    model, conv = general(site)
    assert d.voice_status(model.layers["ledger"], model)["declared"] is False
    runs = d.run_helper_tool(model, conv, "list_runs", {"layer": "ledger"})
    assert [r["run"] for r in runs["runs"]] == [pf.RUNNING]
    agent(monkeypatch, {"say": "", "tool": "propose", "args": {"action": {"kind": "stop"}, "layer": "ledger"}})
    turn = d.helper_turn(model, conv, "stop the export")
    card = turn["card"]
    assert card is not None and card["layer"] == "ledger" and card["kind"] == "stop" and card["run"] == pf.RUNNING
    assert model.proposals.get(card["id"]).layer == "ledger"
    assert turn["reply"]["text"].startswith("In layer ledger: Stop run E 1 E 2.")
    assert conv.target == "ledger"


def test_general_repository_is_the_layers_own(site, monkeypatch):
    model, conv = general(site)
    conv.target = "shopfront"
    context = d.helper_context(model, conv)
    assert context["repository"] == "shopfront-app" and context["actions"]["resume"] == "approvable"
    state = d.run_helper_tool(model, conv, "repo_state", {})
    assert state["layer"] == "shopfront" and state["repo"]["key"] == "shopfront-app"
    prompts = agent(monkeypatch, {"say": "Let me look.", "tool": "repo_state", "args": {}},
                    {"say": "shopfront-app is clean."})
    turn = d.helper_turn(model, conv, "how is its repository")
    for text in [*prompts, turn["reply"]["text"], json.dumps(context)]:
        assert not [never for never in NEVER if never in text], text


def test_general_tool_results_are_redacted_and_capped(site, monkeypatch):
    run_dir = site["shopfront"] / "agents" / pf.STOPPED
    (run_dir / "notes.md").write_text(f"# Notes\n\nThe registry token is {pf.FAKE_TOKEN}.\n" + "filler line\n" * 2000)
    model, conv = general(site)
    conv.target = "shopfront"
    doc = d.run_helper_tool(model, conv, "run_documents", {"run": pf.STOPPED, "name": "notes.md"})
    assert pf.FAKE_TOKEN not in doc["text"] and d.REDACTED in doc["text"]
    prompts = agent(monkeypatch, {"say": "", "tool": "run_documents", "args": {"run": pf.STOPPED, "name": "notes.md"}},
                    {"say": "", "tool": "list_runs", "args": {"limit": 10}}, {"say": "Done."})
    d.helper_turn(model, conv, "read me the notes")
    last = prompts[-1]
    assert pf.FAKE_TOKEN not in last and d.REDACTED in last
    results = last.split("### Tool results\n", 1)[1].split("\n\n### ", 1)[0].splitlines()
    assert len(results) == 2 and all(len(line) <= 6000 for line in results)


def test_per_layer_conversation_refuses_another_layer(site):
    model = pf.model_for(site, site["tmp"])
    conv = model.conversations.get(S, "charts")
    answer = d.run_helper_tool(model, conv, "list_runs", {"layer": "shopfront"})
    assert answer == {"error": "this conversation is with layer charts; the General mode sees every layer"}
    assert d.run_helper_tool(model, conv, "list_runs", {"layer": "charts"}) == {"total": 0, "runs": []}
    assert "layers" in d.HELPER_TOOLS and d.run_helper_tool(model, conv, "layers", {})["total"] == 3
    assert d.run_helper_tool(model, conv, "layers", {"layer": "charts"})["error"] == "layers takes no arguments; not layer"
