"""A delivery whose stage push was refused (kit/runtime delivery.py, #:pull-requests #f): the runtime leaves
the run handed over and not shipped, with the refusal as its handover reason; the dashboard's model shows
it that way and offers the integrate step. No network, no browser."""
from __future__ import annotations

import json

import dashboard as d
import fixtures
from test_model import model_for, summary

REFUSED = "a100000e"
ERROR = "To origin\n ! [rejected]        sprint/2026-s47 -> sprint/2026-s47 (fetch first)"
REASON = "ship-failed:delivery refused: the target moved (! [rejected]        sprint/2026-s47 -> sprint/2026-s47 (fetch first))"


def _write_run(layer) -> None:
    records = [fixtures.rec("build", "run", "passed", 0, 20, "Added the cart."),
               fixtures.rec("ship", "ship", "passed", 20, 30, "")]
    ship = {"action": "merge", "shipped": False, "target": "sprint/2026-s47", "commit": "c" * 40,
            "fallback": {"decided": "merge", "error": ERROR}, "reasons": [REASON], "handed_over": [REASON]}
    delivery = {"stage": "sprint", "branch": "sprint/2026-s47", "entry": "merge", "base": "b" * 40,
                "head": "c" * 40, "target": "sprint/2026-s47", "delivered": False,
                "pushed": {"remote": "origin", "branch": "sprint/2026-s47", "commit": "c" * 40, "ok": False,
                           "error": ERROR},
                "push_refused": {"why": "the target moved", "error": ERROR, "restored": "b" * 40,
                                 "next": f"al integrate LAYER {REFUSED}"}}
    state = fixtures.state(REFUSED, "zte", "Add a cart", "handed-over", 0, 30, records,
                           review={"verdict": {"success": True, "summary": "fine", "issues": []}},
                           ship=ship, delivery=delivery)
    fixtures.write(layer / "agents" / REFUSED / "state.json", json.dumps(state, indent=2))
    fixtures.write(layer / "agents" / REFUSED / "run.log", "=== ADW summary ===\nstatus:    handed-over\n")


def test_refused_delivery_is_handed_over_with_integrate_offered(fx):
    _write_run(fx["layer"])
    model = model_for(fx)
    found = summary(model, REFUSED)
    assert found["status"] == "handed-over"
    assert found["outcome"]["shipped"] is False
    assert found["outcome"]["handover"][0].startswith("ship-failed:delivery refused: the target moved")
    assert d.integrate_offer(model.layers["demo-shop"], found)["conflict"] is True
