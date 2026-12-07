"""The voice helper's page context: what the person sees, built by the server from its own model (never the
DOM), redacted and capped; the opening line it words about a page; and the first agent turn's prompt that
carries it. The helper's agent is faked (helper_via_layer patched) with the charts layer's mock rules.
Every name here is invented (tests/page_context_fixtures.py)."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

import dashboard as d
import page_context_fixtures as pf

S = "s" * 32


@pytest.fixture()
def site(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    for name in ("AL_APP_ROOT", "AL_VOICE_TOKEN", "AL_VOICE_NET_LOG", "AL_DASHBOARD_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AL_VOICE_CACHE", str(tmp_path / "cache" / "voice"))
    monkeypatch.setenv("AL_KOKORO_CACHE", str(tmp_path / "cache" / "kokoro"))
    built = pf.build(tmp_path / "site")
    pf.stopped_run(built["shopfront"])
    pf.waiting_run(built["shopfront"])
    pf.running_run(built["ledger"])
    return {**built, "tmp": tmp_path}


def model_of(site: dict[str, Any]) -> d.Model:
    return pf.model_for(site, site["tmp"])


def page(view: str, **fields: Any) -> dict[str, Any]:
    return {"view": view, **fields}


def context(model: d.Model, **fields: Any) -> dict[str, Any]:
    parsed = d.parse_page(page(**fields), model.layers)
    assert parsed is not None, fields
    return d.page_context(model, parsed)


def run_page(step: str = "") -> dict[str, Any]:
    return page("run", layer="shopfront", run=pf.STOPPED, step=step)


def test_run_page_context_is_complete(site):
    model = model_of(site)
    ctx = d.page_context(model, d.parse_page(run_page(), model.layers))
    assert ctx["title"] == f"run {pf.STOPPED} of layer shopfront"
    assert ctx["run"]["id"] == pf.STOPPED and ctx["run"]["title"] == pf.TITLE and ctx["run"]["status"] == "failed"
    assert ctx["run"]["workflow"] == "plan-build"
    assert ctx["step"] == {"name": "test-ts", "status": "failed", "kind": "check"}
    assert ctx["stop_reason"] == pf.STOP_DETAIL                       # verbatim
    assert ctx["attempts"] == 2
    assert ctx["failing_tests"] == pf.TESTS
    excerpt = ctx["excerpt"].splitlines()
    assert len(excerpt) <= d.EXCERPT_LINES and len(ctx["excerpt"]) <= d.EXCERPT_CHARS
    assert any(line.startswith(f"FAILED {pf.TESTS[0]}") for line in excerpt)
    assert any("assert 1000 == 1250" in line for line in excerpt)
    assert pf.PASSING_LINE not in ctx["excerpt"]
    assert len(json.dumps(ctx)) <= d.PAGE_CONTEXT_CAP and "truncated" not in ctx


def test_step_page_context_names_that_step(site):
    model = model_of(site)
    ctx = d.page_context(model, d.parse_page(run_page("test-ts"), model.layers))
    assert ctx["page"]["step"] == "test-ts"
    assert ctx["step"]["name"] == "test-ts" and ctx["stop_reason"] == pf.STOP_DETAIL and ctx["attempts"] == 2
    assert ctx["failing_tests"] == pf.TESTS
    plan = d.page_context(model, d.parse_page(run_page("plan"), model.layers))
    assert plan["step"] == {"name": "plan", "status": "passed", "kind": "run"}
    assert "failing_tests" not in plan and "excerpt" not in plan
    assert plan["run"]["status"] == "failed"


def test_layer_page_context(site):
    model = model_of(site)
    ctx = context(model, view="layer", layer="shopfront")
    info = ctx["layer_info"]
    assert info["key"] == "shopfront" and info["repository"] == "shopfront-app"
    assert info["running"] == 0 and info["needs_you"] == 2
    assert info["decider"] == "suggest"
    ledger = context(model, view="layer", layer="ledger")["layer_info"]
    assert ledger["running"] == 1 and ledger["repository"].startswith("(none:")


def test_runs_list_context_filter_and_selected_row(site):
    model = model_of(site)
    ctx = context(model, view="runs", layer="shopfront",
                  params={"view": "all", "layer": "shopfront", "status": "failed"}, selected=f"shopfront/{pf.STOPPED}")
    assert ctx["filter"] == {"view": "all", "layer": "shopfront", "status": "failed"}
    assert [(r["run"], r["layer"], r["status"]) for r in ctx["rows"]] == [(pf.STOPPED, "shopfront", "failed")]
    assert ctx["selected"]["run"] == pf.STOPPED and ctx["selected"]["title"] == pf.TITLE
    every = context(model, view="runs", params={"view": "all"})
    assert {r["run"] for r in every["rows"]} == {pf.STOPPED, pf.WAITING, pf.RUNNING}
    assert "selected" not in every


def test_needs_you_context_lists_items(site):
    model = model_of(site)
    ctx = context(model, view="runs")
    assert ctx["title"] == "Needs you"
    items = {item["run"]: item for item in ctx["items"]}
    assert set(items) == {pf.STOPPED, pf.WAITING}                       # the running run is not under Needs you
    assert items[pf.WAITING]["reason"] == "waiting at build" and items[pf.WAITING]["next"]
    assert "rows" not in ctx


def test_context_size_cap_keeps_most_relevant_fields(site):
    log = "".join(f"FAILED tests/test_many.py::test_case_{n} - assert {n} == {n + 1}\n" for n in range(5000))
    pf.stopped_run(site["shopfront"], log=log)
    model = model_of(site)
    huge = "x" * (1024 * 1024)
    ctx = d.page_context(model, d.parse_page({**run_page(), "selection": huge}, model.layers))
    text = json.dumps(ctx, ensure_ascii=False, separators=(",", ":"))
    assert len(text) <= d.PAGE_CONTEXT_CAP, len(text)
    for name in ("page", "run", "step", "stop_reason", "failing_tests"):
        assert name in ctx, name
    assert ctx["run"]["id"] == pf.STOPPED and ctx["stop_reason"] == pf.STOP_DETAIL
    assert ctx["failing_tests"][0] == "tests/test_many.py::test_case_0"
    assert ctx["truncated"] and set(ctx["truncated"]) <= set(d.PAGE_PRIORITY) | {"failing_total"}
    # the cap itself, on any context: never drops what is kept, cuts a stop reason that is too long
    capped = d.cap_context({"page": {"view": "run"}, "title": "t", "run": {"id": "x"}, "step": {"name": "s"},
                            "stop_reason": "r" * 9000, "excerpt": "line\n" * 400, "selection": "y" * 3000}, 1000)
    assert len(json.dumps(capped, ensure_ascii=False, separators=(",", ":"))) <= 1000
    assert {"page", "title", "run", "step", "stop_reason"} <= set(capped)
    assert "stop_reason" in capped["truncated"] and "selection" in capped["truncated"]


def test_redaction_leaves_no_token_or_credential_strings(site, monkeypatch):
    monkeypatch.setenv("AL_DASHBOARD_TOKEN", pf.DASHBOARD_SECRET)
    pf.stopped_run(site["shopfront"], log=pf.TEST_LOG + f"Error: cannot read {pf.SSH_PATH} with {pf.FAKE_TOKEN}\n",
                   outside=True)
    model = model_of(site)
    openai = "OPENAI_API_KEY=sk-" + "q1w2e3r4" * 4
    ctx = d.page_context(model, d.parse_page({**run_page(), "selection": f"see {openai} and {pf.SSH_PATH}"},
                                             model.layers))
    text = json.dumps(ctx, ensure_ascii=False)
    for planted in (pf.FAKE_TOKEN, pf.DASHBOARD_SECRET, openai, "q1w2e3r4q1w2", pf.SSH_PATH, "id_ed25519"):
        assert planted not in text, planted
    assert d.REDACTED in text
    for pattern in d.SECRET_PATTERNS:
        assert not pattern.search(text), pattern.pattern
    assert not d.CREDENTIAL_PATH_RX.search(text.replace(d.REDACTED, ""))
    assert "test_outside" not in text and ctx["failing_tests"] == pf.TESTS   # the log outside the layer is ignored
    assert d.redact_text("Authorization: Bearer abcdefghijklmnop") == d.REDACTED
    assert d.redact_text("key at /home/someone/.aws/credentials") == f"key at {d.REDACTED}"


def test_malformed_page_is_ignored(site, monkeypatch):
    model = model_of(site)
    for bad in ({"view": "settings"}, {"view": "run", "layer": "shopfront", "run": "../etc"},
                {"view": "runs", "params": {f"k{n}": "v" for n in range(21)}}, {"view": "runs", "params": {"q": "x" * 201}},
                {"view": "layer", "layer": "nobody"}, {"view": "run", "run": 12345678}, "run", None,
                {"view": "now", "script": "alert(1)"}):
        assert d.parse_page(bad, model.layers) is None, bad
    conv = model.conversations.get(S, d.GENERAL_KEY)
    prompts: list[str] = []
    monkeypatch.setattr(d, "helper_via_layer", lambda layer, prompt, timeout=0: prompts.append(prompt) or
                        {"status": "ok", "reply": '{"say": "I am here."}'})
    turn = d.helper_turn(model, conv, "hello", page={"view": "settings"})
    assert turn["reply"]["text"] == "I am here." and conv.page is None
    assert d.helper_context(model, conv)["page"] == "none"


def test_opening_line_names_run_step_and_failing_test(site):
    model = model_of(site)
    line = d.opening_line(d.page_context(model, d.parse_page(run_page(), model.layers)))
    assert line.startswith(f"You are on run {pf.STOPPED} of layer shopfront. It is failed, stopped at test-ts: ")
    for part in (pf.STOPPED, "test-ts", pf.TESTS[0], "and 1 more", "explain it, or resume it"):
        assert part in line, (part, line)
    running = d.opening_line(context(model, view="run", layer="ledger", run=pf.RUNNING))
    assert running == f"You are on run {pf.RUNNING} of layer ledger. It is running at build. What do you want to know?"
    assert d.opening_line(context(model, view="runs")) == "You are on Needs you: 2 runs. Which one shall we look at?"
    assert d.opening_line(context(model, view="layer", layer="shopfront")) == \
        "You are on layer shopfront: 0 running, 2 need you. What do you want to do?"
    assert d.opening_line(context(model, view="now")) == "You are on the Now page. What do you want to know?"


def mock_reply(layer: Path, prompt: str) -> str:
    """The charts layer's mock helper: its first rule whose regex matches the prompt's latest text."""
    rules = json.loads((layer / "mock" / "helper.json").read_text())
    latest = prompt.rsplit("### Latest\n", 1)[1]
    for rule in rules["rules"]:
        if re.search(rule["when"], latest, re.I):
            return json.dumps(rule["reply"])
    return json.dumps(rules["default"])


def test_first_agent_turn_carries_the_page(site, monkeypatch):
    model = model_of(site)
    conv = model.conversations.get(S, d.GENERAL_KEY)
    prompts: list[str] = []
    hosts: list[str] = []

    def fake(layer, prompt, timeout=d.HELPER_TIMEOUT):
        prompts.append(prompt)
        hosts.append(layer.key)
        return {"status": "ok", "reply": mock_reply(layer.path, prompt), "cost": 0.0, "model": "mock"}

    monkeypatch.setattr(d, "helper_via_layer", fake)
    turn = d.helper_turn(model, conv, "what's wrong here and how do we fix it?", page=run_page())
    assert hosts == ["charts"] and len(prompts) == 1
    prompt = prompts[0]
    assert "General mode" in prompt and d.GENERAL_RULES in prompt
    found = json.loads(prompt.split("### Context\n", 1)[1].split("\n\n### Conversation", 1)[0])
    assert found["mode"] == "general" and found["layer"] == "shopfront" and found["repository"] == "shopfront-app"
    assert found["page"]["failing_tests"] == pf.TESTS and found["page"]["stop_reason"] == pf.STOP_DETAIL
    assert "assert 1000 == 1250" in found["page"]["excerpt"]
    said = turn["reply"]["text"]
    for part in (pf.STOPPED, "test-ts", "test_gift_wrap_total"):
        assert part in said, said
