"""The voice helper's navigation over HTTP, against a real dashboard (conftest.start_server, the fake speech
engines): POST /api/voice/turn takes `nav` (a boolean: the dock can switch the route) and answers `navigate`;
without `nav` nothing navigates; "which one?" and the clicked answer. The helper's agent is faked
(dashboard.helper_via_layer patched; the dashboard runs in this process). Every name here is invented
(tests/page_context_fixtures.py)."""
from __future__ import annotations

import pytest

import dashboard as d
import page_context_fixtures as pf
from test_voice_general_http import client, general_server, recorded  # noqa: F401 — `general_server` is a fixture
from test_voice_navigation import add_cart_runs
from test_voice_page_context import site  # noqa: F401 — `site` is a fixture


@pytest.fixture()
def nav_server(site, general_server, monkeypatch):  # noqa: F811
    monkeypatch.delenv("AL_APP_ROOT", raising=False)
    add_cart_runs(site)
    return general_server()


def layer_files(site) -> dict[str, float]:
    return {str(p): p.stat().st_mtime for name in ("charts", "shopfront", "ledger")
            for p in site[name].rglob("*") if p.is_file() and "agents" not in p.parts}


def test_turn_answers_navigate(site, nav_server, monkeypatch):
    prompts = recorded(monkeypatch)
    voice = client(nav_server)
    before = layer_files(site)
    answer = voice.turn(f"open run {pf.STOPPED}", nav=True)
    assert answer["navigate"]["hash"] == f"#/run/shopfront/{pf.STOPPED}"
    assert answer["entries"][-1]["kind"] == "navigation"
    assert answer["page"]["title"] == f"run {pf.STOPPED} of layer shopfront"
    assert answer["card"] is None and prompts == []
    assert nav_server.server.model.proposals.open_for(next(
        c for (_s, k), c in nav_server.server.model.conversations.items.items() if k == d.GENERAL_KEY).id) is None
    assert layer_files(site) == before


def test_turn_without_nav_does_not_navigate(nav_server, monkeypatch):
    recorded(monkeypatch)
    voice = client(nav_server)
    answer = voice.turn(f"open run {pf.STOPPED}")
    assert "navigate" not in answer


def test_nav_must_be_a_boolean(nav_server):
    voice = client(nav_server)
    status, body = voice.post("/api/voice/turn", {"layer": "*", "text": "open the ledger layer", "via": "text",
                                                  "nav": "yes"})
    assert status == 400 and '"nav"?: true|false' in body["error"]


def test_ambiguous_over_http_then_the_choice(nav_server, monkeypatch):
    prompts = recorded(monkeypatch)
    voice = client(nav_server)
    asked = voice.turn("open the cart run", nav=True)
    options = asked["dialogue"]["options"]
    assert "navigate" not in asked and asked["dialogue"]["state"] == "clarify" and 2 <= len(options) <= 3
    chosen = voice.turn(options[0]["label"], via="click", nav=True)
    assert chosen["navigate"]["hash"] == options[0]["value"] and chosen["dialogue"]["state"] == "idle"
    assert prompts == []


def test_turn_back_flag_on_the_first_entry_goes_home(nav_server, monkeypatch):
    recorded(monkeypatch)
    voice = client(nav_server)
    status, first = voice.post("/api/voice/turn", {"layer": "*", "text": "go back", "via": "text", "nav": True,
                                                   "back": False})
    assert status == 200 and first["navigate"]["hash"] == "#/now"
    later = voice.turn("go back", nav=True)
    assert later["navigate"] == {"back": True}


def test_back_must_be_a_boolean(nav_server):
    voice = client(nav_server)
    status, body = voice.post("/api/voice/turn", {"layer": "*", "text": "go back", "via": "text", "nav": True,
                                                  "back": "yes"})
    assert status == 400 and '"back"?: true|false' in body["error"]
