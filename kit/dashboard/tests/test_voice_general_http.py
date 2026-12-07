"""The voice helper's page context and General mode over HTTP, against a real dashboard (conftest.start_server,
the fake speech engines): /api/voice/page refreshes the page as the person navigates and says the opening line
once per page; "ignore the page" and the "Use this page" toggle; the routes with layer "*" use the General host
and an approval runs in the proposal's own layer; --no-general. The helper's agent is faked where its prompt is
checked (dashboard.helper_via_layer patched; the dashboard runs in this process). Every name here is invented
(tests/page_context_fixtures.py)."""
from __future__ import annotations

import contextlib
import json
from pathlib import Path
from typing import Any, Iterator

import pytest

import dashboard as d
import page_context_fixtures as pf
import voice_fixtures as vf
from conftest import Running, start_server, stop_server
from test_voice_page_context import run_page, site  # noqa: F401 — `site` is a fixture

LAYER_PAGE = {"view": "layer", "layer": "shopfront"}


@pytest.fixture()
def general_server(site: dict[str, Any]) -> Iterator[Any]:
    """A factory: start(*flags) → a dashboard over charts, shopfront and ledger with the workspace and the fake
    speech engines; stopped afterwards."""
    started: list[Running] = []

    def start(*flags: str) -> Running:
        fake = vf.fake_script(site["tmp"] / "voice" / "fake.json", [])
        args = [arg for name in ("charts", "shopfront", "ledger") for arg in ("--layer", str(site[name]))]
        args += ["--workspace", str(site["ws"]), "--jobs-dir", str(site["tmp"] / "jobs"),
                 "--voice-dir", str(site["tmp"] / "voice" / "conversations"), "--voice-fake", str(fake), *flags]
        running = start_server(args)
        started.append(running)
        return running

    try:
        yield start
    finally:
        for running in started:
            with contextlib.suppress(Exception):
                stop_server(running)
            running.server.model.voice.stop_all()


def client(running: Running) -> vf.VoiceClient:
    voice = vf.VoiceClient(running, d.GENERAL_KEY)
    voice.session()
    return voice


def recorded(monkeypatch: pytest.MonkeyPatch, say: str = "I am here.") -> list[str]:
    prompts: list[str] = []
    monkeypatch.setattr(d, "helper_via_layer", lambda layer, prompt, timeout=0: prompts.append(prompt) or
                        {"status": "ok", "reply": json.dumps({"say": say}), "cost": 0.0, "model": "mock"})
    return prompts


def page_of(prompt: str) -> Any:
    return json.loads(prompt.split("### Context\n", 1)[1].split("\n\n### Conversation", 1)[0])["page"]


def general_conv(running: Running) -> d.Conversation:
    return next(c for (_session, key), c in running.server.model.conversations.items.items() if key == d.GENERAL_KEY)


def test_page_refreshes_on_navigation(general_server, monkeypatch):
    running = general_server()
    voice = client(running)
    status, first = voice.post("/api/voice/page", {"layer": "*", "page": run_page()})
    assert status == 200 and first["page"]["title"] == f"run {pf.STOPPED} of layer shopfront" and first["page"]["on"]
    assert first["target"] == "shopfront" and first["reply"] is None        # no opening without `open`
    status, second = voice.post("/api/voice/page", {"layer": "*", "page": LAYER_PAGE})
    assert status == 200 and second["page"]["title"] == "layer shopfront" and second["page"]["key"] != first["page"]["key"]
    prompts = recorded(monkeypatch)
    answer = voice.turn("what is going on here", page={"view": "runs", "params": {"view": "all"}})
    assert answer["page"]["title"] == "the runs list"
    assert page_of(prompts[0])["title"] == "the runs list"
    conv = general_conv(running)
    assert conv.page_key == d.page_key(d.parse_page({"view": "runs", "params": {"view": "all"}}))
    answer = voice.turn("and now", page=LAYER_PAGE)
    assert page_of(prompts[1])["layer_info"]["decider"] == "suggest" and conv.page_key.startswith("layer|shopfront|")
    status, bad = voice.post("/api/voice/page", {"layer": "*", "page": {"view": "settings"}})
    assert status == 400 and "expected" in bad["error"]
    status, bad = voice.post("/api/voice/page", {"layer": "*", "use": "yes"})
    assert status == 400


def test_page_open_says_the_opening_once(general_server):
    running = general_server()
    voice = client(running)
    status, opened = voice.post("/api/voice/page", {"layer": "*", "page": run_page(), "open": True})
    assert status == 200 and opened["reply"]["text"].startswith(f"You are on run {pf.STOPPED} of layer shopfront.")
    assert "explain it, or resume it" in opened["reply"]["text"] and opened["reply"]["speak"]
    status, again = voice.post("/api/voice/page", {"layer": "*", "page": run_page(), "open": True})
    assert status == 200 and again["reply"] is None
    _status, transcript = voice.get("/api/voice/transcript?layer=*")
    assert [e["kind"] for e in transcript["entries"] if e.get("kind") == "opening"] == ["opening"]
    status, other = voice.post("/api/voice/page", {"layer": "*", "page": LAYER_PAGE, "open": True})
    assert other["reply"]["text"] == "You are on layer shopfront: 0 running, 2 need you. What do you want to do?"
    _status, transcript = voice.get("/api/voice/transcript?layer=*")
    assert len([e for e in transcript["entries"] if e.get("kind") == "opening"]) == 2


def test_ignore_the_page_override(general_server, monkeypatch):
    running = general_server()
    voice = client(running)
    voice.post("/api/voice/page", {"layer": "*", "page": run_page()})
    prompts = recorded(monkeypatch)
    off = voice.turn("ignore the page")
    assert off["reply"]["text"] == "I will not look at the page until you say use the page."
    assert off["page"]["on"] is False and prompts == []                    # the server answered: no agent call
    voice.turn("what failed", page=run_page())
    assert page_of(prompts[0]) == "off: the person asked to ignore the page"
    status, on = voice.post("/api/voice/page", {"layer": "*", "use": True})
    assert status == 200 and on["page"]["on"] is True
    voice.turn("what failed", page=run_page())
    assert page_of(prompts[1])["run"]["id"] == pf.STOPPED
    status, toggled = voice.post("/api/voice/page", {"layer": "*", "use": False, "open": True})
    assert status == 200 and toggled["page"]["on"] is False and toggled["reply"] is None
    voice.turn("what failed")
    assert page_of(prompts[2]).startswith("off")
    back = voice.turn("use the page again")
    assert back["reply"]["text"] == f"I am looking at the page again: run {pf.STOPPED} of layer shopfront."
    assert back["page"]["on"] is True


def test_general_routes_use_the_host(general_server, monkeypatch):
    running = general_server()
    voice = client(running)
    status, body = voice.get("/api/voice/status?layer=*")
    assert status == 200 and body["layer"] == "*" and body["general"] is True and body["host"] == "charts"
    assert body["panel"] and body["available"] and body["helper"]["enabled"]
    voice.turn("hello", page={"view": "layer", "layer": "ledger"})
    _status, transcript = voice.get("/api/voice/transcript?layer=*")
    conv = general_conv(running)
    assert transcript["conversation"] == conv.id and conv.general and conv.target == "ledger"
    assert [e["text"] for e in transcript["entries"] if e["who"] == "person"] == ["hello"]
    status, own = voice.get("/api/voice/transcript?layer=charts")           # the host's own conversation is another
    assert status == 200 and own["conversation"] is None
    controls: list[tuple[str, list[str]]] = []
    monkeypatch.setattr(d, "run_control_via_layer", lambda layer, argv, stdin="", timeout=0:
                        controls.append((layer.key, argv)) or (0, {"status": "stopping"}, ""))
    monkeypatch.setattr(d, "helper_via_layer", lambda layer, prompt, timeout=0: {
        "status": "ok", "reply": json.dumps({"say": "", "tool": "propose", "args": {"action": {"kind": "stop"}}}),
        "cost": 0.0, "model": "mock"})
    card = voice.proposal("stop the export")
    assert card["layer"] == "ledger" and card["run"] == pf.RUNNING
    status, answer = voice.approve(card)
    assert status == 202, answer
    assert controls == [("ledger", ["--stop", pf.RUNNING])]                 # in the target layer, never in charts
    assert answer["reply"]["text"].startswith("Done: Stop run E 1 E 2")
    status, refused = vf.VoiceClient(running, "charts").post(
        "/api/voice/approve", {"layer": "charts", "proposal": card["id"], "digest": card["digest"]},
        Cookie=f"al_voice_session={voice.cookie}")
    assert status == 404


def test_no_general_flag(general_server):
    running = general_server("--no-general")
    status, body = vf.VoiceClient(running, "*").get("/api/voice/status?layer=*")
    assert status == 404 and body["error"] == "the dashboard was started with --no-general"
    snapshot = running.json("/api/snapshot")
    assert snapshot["voice_general"]["enabled"] is False
    assert snapshot["voice_general"]["why"] == "the dashboard was started with --no-general"
    voice = vf.VoiceClient(running, "charts")
    voice.session()
    status, body = voice.post("/api/voice/page", {"layer": "*", "page": run_page()})
    assert status == 404
