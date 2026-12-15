"""The voice helper navigates the dashboard (no HTTP): the server-recognised intents ("open / show / go to X",
"go back", "home"), the resolver over the model's own data (run ids and prefixes, titles and request text,
layers, repositories, the fixed views), "which one?" when several places match, the `navigate` tool for free
speech, the destination's opening in the same reply, and that navigation needs no yes while a change of state
still does. The helper's agent is faked (helper_via_layer patched). Every name here is invented
(tests/page_context_fixtures.py)."""
from __future__ import annotations

import socket
import threading
import time
from pathlib import Path
from typing import Any

import pytest

import dashboard as d
import page_context_fixtures as pf
import voice_fixtures
from test_voice_general import agent, context_of, general
from test_voice_page_context import site  # noqa: F401 — `site` is a fixture

CART_FEATURE = "a7c0ffee"
CART_TOTALS = "b8c0ffee"
CART_BADGE = "c9c0ffee"
EVIDENCE_DETAIL = "evidence: the proof plan's row C2 has no log"


def cart_feature_run(layer: Path) -> None:
    """charts' passed feature run "Add a cart feature to the checkout"."""
    voice_fixtures.state_json(
        layer, CART_FEATURE, adw="plan-build", prompt="Add a cart feature to the checkout", status="passed",
        klass="feature", host=socket.gethostname(), started="2026-11-22T09:00:00+00:00", ended="2026-11-22T09:30:00+00:00",
        steps=[{"name": "plan", "kind": "run", "status": "passed", "started": "2026-11-22T09:00:00+00:00",
                "ended": "2026-11-22T09:30:00+00:00"}])


def add_cart_runs(site: dict[str, Any]) -> None:
    """a7c0ffee in charts (passed feature), b8c0ffee (failed at evidence) and c9c0ffee (passed) in shopfront."""
    cart_feature_run(site["charts"])
    voice_fixtures.state_json(
        site["shopfront"], CART_TOTALS, adw="plan-build", prompt="Cart totals round to cents", status="failed",
        host=socket.gethostname(), started="2026-11-22T10:00:00+00:00", ended="2026-11-22T10:30:00+00:00",
        steps=[{"name": "plan", "kind": "run", "status": "passed", "started": "2026-11-22T10:00:00+00:00",
                "ended": "2026-11-22T10:10:00+00:00"},
               {"name": "evidence", "kind": "run", "status": "failed", "started": "2026-11-22T10:10:00+00:00",
                "ended": "2026-11-22T10:30:00+00:00", "detail": EVIDENCE_DETAIL}])
    voice_fixtures.state_json(
        site["shopfront"], CART_BADGE, adw="plan-build", prompt="Cart badge shows the item count", status="passed",
        host=socket.gethostname(), started="2026-11-22T11:00:00+00:00", ended="2026-11-22T11:30:00+00:00",
        steps=[{"name": "plan", "kind": "run", "status": "passed", "started": "2026-11-22T11:00:00+00:00",
                "ended": "2026-11-22T11:30:00+00:00"}])


@pytest.fixture()
def nav_site(site, monkeypatch):  # noqa: F811 — `site` is the fixture imported above
    monkeypatch.delenv("AL_APP_ROOT", raising=False)
    add_cart_runs(site)
    return site


def resolved(model: d.Model, conv: d.Conversation, target: str) -> dict[str, Any]:
    return d.resolve_nav(model, conv, target)


def hash_of(found: dict[str, Any]) -> str:
    assert found["match"] is not None, found
    return found["match"]["hash"]


def test_intent_words():
    for said, target in (("open the shopfront layer", "the shopfront layer"), ("show me run c4f1", "run c4f1"),
                         ("go to needs you", "needs you"), ("take me to the repos page", "the repos page")):
        assert d.nav_intent(said) == {"kind": "open", "target": target}, said
    for said in ("go back", "back please", "Go back."):
        assert d.nav_intent(said) == {"kind": "back"}, said
    for said in ("home", "go home", "go to the start page"):
        assert d.nav_intent(said) == {"kind": "home"}, said
    for said in ("what is running?", "resume it", "open it", ""):
        assert d.nav_intent(said) is None, said


def test_exact_run_id_resolves(nav_site):
    model, conv = general(nav_site)
    assert hash_of(resolved(model, conv, f"run {pf.STOPPED}")) == f"#/run/shopfront/{pf.STOPPED}"
    pf.stopped_run(nav_site["ledger"], pf.STOPPED)                  # the same id in two layers
    model, conv = general(nav_site)
    two = resolved(model, conv, f"run {pf.STOPPED}")
    assert two["match"] is None
    assert {c["hash"] for c in two["candidates"]} == {f"#/run/shopfront/{pf.STOPPED}", f"#/run/ledger/{pf.STOPPED}"}
    conv.target = "ledger"
    assert hash_of(resolved(model, conv, f"run {pf.STOPPED}")) == f"#/run/ledger/{pf.STOPPED}"


def test_run_id_prefix_resolves(nav_site):
    model, conv = general(nav_site)
    for said in ("run c4f1", "run c 4 f 1"):
        assert hash_of(resolved(model, conv, said)) == f"#/run/shopfront/{pf.STOPPED}", said
    pf.waiting_run(nav_site["ledger"], "cafe0001")
    pf.waiting_run(nav_site["ledger"], "cafe0002")
    model, conv = general(nav_site)
    shared = resolved(model, conv, "run cafe")
    assert shared["match"] is None
    assert {c["id"] for c in shared["candidates"]} == {"cafe0001", "cafe0002"}


def test_fuzzy_title_match_resolves(nav_site):
    model, conv = general(nav_site)
    assert hash_of(resolved(model, conv, "the gift wrapp option run")) == f"#/run/shopfront/{pf.STOPPED}"
    assert hash_of(resolved(model, conv, "the cart feature run")) == f"#/run/charts/{CART_FEATURE}"


def test_layer_repository_and_view_names_resolve(nav_site):
    model, conv = general(nav_site)
    assert hash_of(resolved(model, conv, "the shopfront layer")) == "#/layer/shopfront"
    assert hash_of(resolved(model, conv, "shopfront app repository")) == "#/repo/shopfront-app"
    assert hash_of(resolved(model, conv, "needs you")) == "#/runs?view=needs-you"
    assert hash_of(resolved(model, conv, "layers")) == "#/layers"
    assert d.nav_page("#/runs?view=needs-you") == {"view": "runs", "layer": "", "run": "", "repo": "",
                                                   "params": {"view": "needs-you"}}
    assert d.nav_hash("run", "shop front", "c4f1a2b3") == "#/run/shop%20front/c4f1a2b3"


def test_mention_of_a_failed_step_resolves(nav_site):
    model, conv = general(nav_site)
    assert hash_of(resolved(model, conv, "the run that failed at evidence")) == f"#/run/shopfront/{CART_TOTALS}"


def test_ambiguous_target_reads_back_two_or_three(nav_site, monkeypatch):
    model, conv = general(nav_site)
    prompts = agent(monkeypatch)
    asked = d.helper_turn(model, conv, "open the cart run", nav=True)
    assert "navigate" not in asked and prompts == []
    entry = asked["entries"][-1]
    assert entry["who"] == "helper" and entry["kind"] == "question" and entry["text"].startswith("Which one: ")
    options = [o["value"] for o in asked["dialogue"]["options"]]
    assert 2 <= len(options) <= 3 and asked["dialogue"]["state"] == "clarify"
    assert set(options) <= {f"#/run/charts/{CART_FEATURE}", f"#/run/shopfront/{CART_TOTALS}",
                            f"#/run/shopfront/{CART_BADGE}"}
    for option in asked["dialogue"]["options"]:
        assert option["label"] in entry["text"]
    chosen = d.helper_turn(model, conv, "the second one", nav=True)
    assert chosen["navigate"]["hash"] == options[1] and chosen["dialogue"]["state"] == "idle"
    assert chosen["entries"][-1]["kind"] == "navigation" and model.proposals.open_for(conv.id) is None
    # an unclear answer asks again; the third cancels with nothing navigated
    d.helper_turn(model, conv, "open the cart run", nav=True)
    again = d.helper_turn(model, conv, "bananas", nav=True)
    assert "navigate" not in again and again["dialogue"]["state"] == "clarify"
    assert again["reply"]["text"].startswith(d.AGAIN_SAY)
    d.helper_turn(model, conv, "pineapples", nav=True)
    gone = d.helper_turn(model, conv, "kiwis", nav=True)
    assert "navigate" not in gone and gone["dialogue"]["state"] == "idle"
    assert gone["reply"]["text"] == d.UNCLEAR_SAY and prompts == []


def test_no_match_goes_to_the_agent(nav_site, monkeypatch):
    model, conv = general(nav_site)
    prompts = agent(monkeypatch, {"say": "It stopped at a check."})
    turn = d.helper_turn(model, conv, "show me why it failed", nav=True)
    assert len(prompts) == 1 and "navigate" not in turn
    assert turn["reply"]["text"] == "It stopped at a check."


def test_back_and_home(nav_site, monkeypatch):
    model, conv = general(nav_site)
    prompts = agent(monkeypatch)
    back = d.helper_turn(model, conv, "go back", nav=True)
    assert back["navigate"] == {"back": True} and back["reply"]["text"] == "Going back."
    home = d.helper_turn(model, conv, "home", nav=True)
    assert home["navigate"] == {"hash": "#/now", "title": "the Now page"}
    assert home["reply"]["text"].startswith("Opening the Now page")
    assert prompts == []


def test_route_switches_and_the_helper_addresses_the_new_page(nav_site, monkeypatch):
    model, conv = general(nav_site)
    prompts = agent(monkeypatch, {"say": "It failed at test-ts."})
    turn = d.helper_turn(model, conv, f"open run {pf.STOPPED}", nav=True)
    assert turn["navigate"] == {"hash": f"#/run/shopfront/{pf.STOPPED}", "title": f"run {pf.STOPPED} of layer shopfront"}
    assert conv.page["page"] == {"view": "run", "layer": "shopfront", "run": pf.STOPPED}
    said = turn["reply"]["text"]
    assert said.startswith(f"Opening run {pf.STOPPED} of layer shopfront"), said
    assert "test-ts" in said and pf.TESTS[0] in said
    assert conv.opened_on == conv.page_key and conv.target == "shopfront"
    d.helper_turn(model, conv, "what about it", nav=True)
    assert len(prompts) == 1 and context_of(prompts[0])["page"]["run"]["id"] == pf.STOPPED
    # with the page ignored: where it goes, and the page is left as it was
    model, conv = general(nav_site)
    agent(monkeypatch)
    d.helper_turn(model, conv, "ignore the page", nav=True)
    before = conv.page
    quiet = d.helper_turn(model, conv, f"open run {pf.STOPPED}", nav=True)
    assert quiet["reply"]["text"] == f"Opening run {pf.STOPPED} of layer shopfront."
    assert quiet["navigate"]["hash"] == f"#/run/shopfront/{pf.STOPPED}" and conv.page is before


def test_navigation_needs_no_yes_but_a_state_change_still_does(nav_site, monkeypatch):
    model, conv = general(nav_site)
    agent(monkeypatch)                                       # the charts mock: "resume" proposes
    turn = d.helper_turn(model, conv, f"open run {pf.STOPPED}", nav=True)
    assert turn["navigate"] and turn["card"] is None
    assert model.proposals.open_for(conv.id) is None and conv.dialogue.state == "idle"
    resume = d.helper_turn(model, conv, "resume it", nav=True)
    card = resume["card"]
    assert card is not None and card["run"] == pf.STOPPED and card["state"] == "proposed"
    assert resume["dialogue"]["state"] == "confirm" and "navigate" not in resume
    assert model.proposals.get(card["id"]).state == "proposed"
    yes = d.helper_turn(model, conv, "yes", nav=True)
    assert yes["card"]["state"] == "confirmed"


def test_navigate_tool(nav_site, monkeypatch):
    model, conv = general(nav_site)
    call = {"say": "Let me open it.", "tool": "navigate", "args": {"to": "the cart feature run"}}
    agent(monkeypatch, call)
    turn = d.helper_turn(model, conv, "could you bring the cart feature thing on screen", nav=True)
    assert turn["navigate"]["hash"] == f"#/run/charts/{CART_FEATURE}"
    assert turn["reply"]["text"].startswith(f"Opening run {CART_FEATURE} of layer charts")
    assert turn["entries"][-1]["kind"] == "navigation"
    # not from the dock: the dock error, nothing navigates
    model, conv = general(nav_site)
    prompts = agent(monkeypatch, call, {"say": "Open the dock to move around."})
    plain = d.helper_turn(model, conv, "could you bring the cart feature thing on screen")
    assert "navigate" not in plain and "the voice dock" in prompts[1]
    conv.can_navigate = True
    unknown = d.run_helper_tool(model, conv, "navigate", {"to": "the zebra stable"})
    assert unknown["error"].startswith("I found no run, layer or repository")
    assert "error" in d.run_helper_tool(model, conv, "navigate", {"to": 42})
    assert "error" in d.run_helper_tool(model, conv, "navigate", {"to": "x", "layer": "charts"})


def test_nothing_navigates_while_something_is_asked(nav_site, monkeypatch):
    model, conv = general(nav_site)
    agent(monkeypatch)
    d.helper_turn(model, conv, f"open run {pf.STOPPED}", nav=True)
    assert d.helper_turn(model, conv, "resume it", nav=True)["dialogue"]["state"] == "confirm"
    back = d.helper_turn(model, conv, "go back", nav=True)
    assert "navigate" not in back
    assert back["dialogue"]["state"] == "confirm" and back["reply"]["text"].startswith(d.AGAIN_SAY)


def test_searched_text_is_capped_and_redacted(nav_site, monkeypatch):
    late = "zanzibarquest"
    voice_fixtures.state_json(
        nav_site["ledger"], "deadbeef", adw="plan-build", prompt=f"Rotate the {pf.FAKE_TOKEN} cart key\n\n"
        + "filler " * 3000 + late, status="passed", host=socket.gethostname(),
        started="2026-11-23T09:00:00+00:00", ended="2026-11-23T09:30:00+00:00", steps=[])
    model, conv = general(nav_site)
    every = d.nav_candidates(model)
    run = next(c for c in every if c.get("id") == "deadbeef")
    assert pf.FAKE_TOKEN not in run["label"] and pf.FAKE_TOKEN not in run["title"]
    assert late not in run["words"]
    assert resolved(model, conv, late)["match"] is None
    agent(monkeypatch)
    asked = d.helper_turn(model, conv, "open the cart run", nav=True)
    text = asked["reply"]["text"] + " ".join(o["label"] for o in asked["dialogue"]["options"])
    assert pf.FAKE_TOKEN not in text
    for c in every:
        assert pf.FAKE_TOKEN not in c["label"] and pf.FAKE_TOKEN not in c["title"]
    # more than NAV_RUNS runs: only the newest are searched
    with model.lock:
        for n in range(d.NAV_RUNS + 5):
            run_id = f"{n:08x}"
            model.summaries[f"ledger/{run_id}"] = {"key": f"ledger/{run_id}", "id": run_id, "layer": "ledger",
                                                   "title": f"filler run {n}", "status": "passed", "started": 10_000 + n}
        model.summaries["ledger/0fff0fff"] = {"key": "ledger/0fff0fff", "id": "0fff0fff", "layer": "ledger",
                                              "title": "Oldest quokka run", "status": "passed", "started": 1}
    runs = [c for c in d.nav_candidates(model) if c["kind"] == "run"]
    assert len(runs) == d.NAV_RUNS and "0fff0fff" not in {c["id"] for c in runs}
    assert resolved(model, conv, "the quokka run")["match"] is None


def test_action_requests_are_not_navigation(nav_site, monkeypatch):
    for said in ("open a pull request for run c4f1", "switch to run c4f1 and resume it",
                 "show me run c4f1 and approve it", "go to run c4f1 and merge it"):
        assert d.nav_intent(said) is None, said
        model, conv = general(nav_site)
        prompts = agent(monkeypatch, {"say": "I can propose that."})
        turn = d.helper_turn(model, conv, said, nav=True)
        assert "navigate" not in turn, said
        assert len(prompts) == 1, said
        assert turn["card"] is None and model.proposals.open_for(conv.id) is None, said
    model, conv = general(nav_site)
    prompts = agent(monkeypatch)
    still = d.helper_turn(model, conv, "open run c4f1", nav=True)
    assert still["navigate"]["hash"] == f"#/run/shopfront/{pf.STOPPED}" and prompts == []


def test_navigate_tool_answers_only_candidate_hashes(nav_site, monkeypatch):
    model, conv = general(nav_site)
    conv.can_navigate = True
    for to in (f"https://evil.example/run/shopfront/{pf.STOPPED}", "#/run/ghost/deadbeef",
               f"/run/shopfront/{pf.STOPPED}", "javascript:alert(1)"):
        answer = d.run_helper_tool(model, conv, "navigate", {"to": to})
        assert "error" in answer and "navigate" not in answer, (to, answer)
    exact = d.run_helper_tool(model, conv, "navigate", {"to": f"#/run/shopfront/{pf.STOPPED}"})
    assert exact["navigate"]["hash"] == f"#/run/shopfront/{pf.STOPPED}"
    hashes = {c["hash"] for c in d.nav_candidates(model)}
    for to in ("the cart feature run", "layers", "run c4f1"):
        model, conv = general(nav_site)
        conv.can_navigate = True
        answer = d.run_helper_tool(model, conv, "navigate", {"to": to})
        go = answer["navigate"]
        assert go["hash"].startswith("#/") and go["hash"] in hashes, (to, go)
    model, conv = general(nav_site)
    agent(monkeypatch, {"say": "Opening it.", "tool": "navigate",
                        "args": {"to": f"https://evil.example/run/shopfront/{pf.STOPPED}"}})
    turn = d.helper_turn(model, conv, "could you bring that thing on screen", nav=True)
    assert "navigate" not in turn


def test_can_navigate_is_set_under_the_lock(nav_site, monkeypatch):
    model, conv = general(nav_site)
    agent(monkeypatch)
    held, release = threading.Event(), threading.Event()

    def hold() -> None:
        with conv.lock:
            held.set()
            release.wait(10)

    holder = threading.Thread(target=hold)
    holder.start()
    assert held.wait(10)
    turn = threading.Thread(target=d.helper_turn, args=(model, conv, "go back"), kwargs={"nav": True})
    turn.start()
    time.sleep(0.3)
    assert conv.can_navigate is False
    release.set()
    holder.join(10)
    turn.join(10)
    assert conv.can_navigate is True


def test_back_on_the_first_entry_goes_home(nav_site, monkeypatch):
    model, conv = general(nav_site)
    prompts = agent(monkeypatch)
    first = d.helper_turn(model, conv, "go back", nav=True, back=False)
    assert first["navigate"] == {"hash": "#/now", "title": "the Now page"}
    assert first["reply"]["text"].startswith("Opening the Now page")
    assert prompts == []
    model, conv = general(nav_site)
    agent(monkeypatch, {"say": "Going back.", "tool": "navigate", "args": {"to": "back"}})
    tool = d.helper_turn(model, conv, "I want the previous page", nav=True, back=False)
    assert tool["navigate"] == {"hash": "#/now", "title": "the Now page"}
    model, conv = general(nav_site)
    agent(monkeypatch)
    later = d.helper_turn(model, conv, "go back", nav=True, back=True)
    assert later["navigate"] == {"back": True}
