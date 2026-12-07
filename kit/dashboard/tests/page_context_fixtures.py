"""Invented layers and runs for the voice helper's page context and its General mode, standard library only.

  build(root)                  a workspace with the repositories shopfront-app and charts-app and three layers:
                               charts (with `(voice kokoro)` and the mock helper: the General host), shopfront
                               (no voice; its stand-in in `suggest` mode) and ledger (no voice)
  stopped_run(layer, run_id)   a run that stopped at its check test-ts (exit 1, 2 attempts), with a log naming two
                               failing tests and planting a fake token, a secret variable and a credential path
  waiting_run, running_run     a run that waits for a person (Needs you) and one that is running
  model_for(site, ...)         a Model over the three layers, read once

Every name here is invented."""
from __future__ import annotations

import json
import os
import socket
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import start_layer
import voice_fixtures
import workspace_fixtures

STOPPED = "c4f1a2b3"
WAITING = "d5e6f7a8"
RUNNING = "e1e2e3e4"
TITLE = "Add a gift-wrap option to the basket"
STOP_DETAIL = "check test-ts failed (exit 1): 2 failed, 14 passed"
TESTS = ["tests/test_basket.py::test_gift_wrap_total", "tests/test_basket.py::test_empty_basket_note"]
FAKE_TOKEN = "ghp_" + "Zx9" * 12                       # a GitHub token's shape, invented
DASHBOARD_SECRET = "dash-board-secret-0123456789"       # the AL_DASHBOARD_TOKEN value a test sets
SSH_PATH = "~/.ssh/id_ed25519"
PASSING_LINE = "PASSED tests/test_basket.py::test_add_item"
ENDED = "2026-11-20T10:00:00+00:00"

HELPER_RULES: list[tuple[str, Any]] = [
    ("what.?s wrong", {"say": "Run c4f1a2b3 stopped at test-ts: tests/test_basket.py::test_gift_wrap_total fails."}),
    ("resume", {"say": "", "tool": "propose", "args": {"action": {"kind": "resume"}}}),
    ("which runs|list", {"say": "", "tool": "list_runs", "args": {}}),
]
HELPER_DEFAULT = {"say": "I am here."}

TEST_LOG = f"""============================= test session starts ==============================
collected 16 items

{PASSING_LINE}
PASSED tests/test_basket.py::test_remove_item
PASSED tests/test_checkout.py::test_total
=================================== FAILURES ===================================
__________________________ test_gift_wrap_total ___________________________

    def test_gift_wrap_total():
        basket = Basket(gift_wrap=True)
>       assert basket.total() == 1250
E       assert 1000 == 1250
E        +  where 1000 = total()

tests/test_basket.py:41: AssertionError
__________________________ test_empty_basket_note ___________________________
    def test_empty_basket_note():
>       assert note(Basket()) == "Your basket is empty"
E       AssertionError: assert '' == 'Your basket is empty'

tests/test_basket.py:58: AssertionError
------------------------------ captured setup ------------------------------
using token {FAKE_TOKEN} for the fixture registry
AL_DASHBOARD_TOKEN={DASHBOARD_SECRET}
reading the deploy key {SSH_PATH}
=========================== short test summary info ============================
FAILED {TESTS[0]} - assert 1000 == 1250
FAILED {TESTS[1]} - AssertionError: assert '' == 'Your basket is empty'
========================= 2 failed, 14 passed in 0.42s =========================
"""


def _with_test_ts(ir: dict[str, Any]) -> None:
    """plan-build gains the check test-ts (between plan and build) and the command it runs."""
    ir["codebase"]["commands"].append({"name": "test-ts", "run": "true", "timeout": 30})
    for adw in ir["adws"]:
        if adw["name"] == "plan-build":
            adw["steps"].insert(1, {"name": "test-ts", "kind": "check", "cmd": "test-ts", "retries": 1, "collect": []})


def build(root: Path) -> dict[str, Path]:
    """root/ws (shopfront-app, charts-app) and root/layers (charts, shopfront, ledger); ledger's codebase is
    outside the workspace. → {"ws", "charts", "shopfront", "ledger", "shopfront-app", "charts-app"}."""
    root = Path(root)
    ws = root / "ws"
    shop_app = workspace_fixtures.make_repo(ws, "shopfront-app", {"README.md": "# shopfront-app\n"})
    charts_app = workspace_fixtures.make_repo(ws, "charts-app", {"README.md": "# charts-app\n"})
    ledger_app = start_layer.build_app(root / "elsewhere")
    layers = root / "layers"
    charts = start_layer.build_layer(layers, "charts", charts_app, None, port_base=29100, voice=True,
                                     change=_with_test_ts)
    voice_fixtures.helper_mock(charts, HELPER_RULES, HELPER_DEFAULT)
    shopfront = start_layer.build_layer(layers, "shopfront", shop_app, None, port_base=29150, change=_with_test_ts)
    ledger = start_layer.build_layer(layers, "ledger", ledger_app, None, port_base=29200, change=_with_test_ts)
    decider = shopfront / "agents" / "settings" / "decider.json"
    decider.parent.mkdir(parents=True, exist_ok=True)
    decider.write_text(json.dumps({"version": 1, "mode": "suggest"}))
    return {"ws": ws, "charts": charts, "shopfront": shopfront, "ledger": ledger, "shopfront-app": shop_app,
            "charts-app": charts_app}


def stopped_run(layer: Path, run_id: str = STOPPED, log: str = TEST_LOG, outside: bool = False) -> Path:
    """A plan-build run that stopped at its check test-ts (exit 1, 2 attempts). `outside`: the check's
    recorded log is a path out of the layer (../../outside.log), which the page context must ignore; the
    log in agents/<run>/checks/ is then still found."""
    checks = Path(layer) / "agents" / run_id / "checks"
    checks.mkdir(parents=True, exist_ok=True)
    (checks / "test-ts.log").write_text(log)
    recorded = "../../outside.log" if outside else f"agents/{run_id}/checks/test-ts.log"
    if outside:
        (Path(layer).parent / "outside.log").write_text("FAILED tests/test_secret.py::test_outside - leaked\n")
    voice_fixtures.state_json(
        layer, run_id, adw="plan-build", prompt=f"{TITLE}\n\nThe basket offers gift wrap for 2.50.", status="failed",
        klass="feature", host=socket.gethostname(), started="2026-11-20T09:00:00+00:00", ended=ENDED,
        steps=[{"name": "plan", "kind": "run", "status": "passed", "started": "2026-11-20T09:00:00+00:00",
                "ended": "2026-11-20T09:10:00+00:00", "detail": "plan written"},
               {"name": "test-ts", "kind": "check", "status": "failed", "started": "2026-11-20T09:10:00+00:00",
                "ended": "2026-11-20T09:20:00+00:00", "detail": STOP_DETAIL, "attempts": 2}],
        checks={"test-ts": {"cmd": "pytest -q", "exit": 1, "log": recorded}})
    return Path(layer) / "agents" / run_id


def waiting_run(layer: Path, run_id: str = WAITING) -> Path:
    """A plan-build run that waits for a person at its step build (Needs you)."""
    voice_fixtures.state_json(
        layer, run_id, adw="plan-build", prompt="Show the delivery date on the order page", status="waiting",
        host=socket.gethostname(), started="2026-11-21T09:00:00+00:00", ended="2026-11-21T09:30:00+00:00",
        steps=[{"name": "plan", "kind": "run", "status": "passed", "started": "2026-11-21T09:00:00+00:00",
                "ended": "2026-11-21T09:10:00+00:00"},
               {"name": "build", "kind": "run", "status": "waiting", "started": "2026-11-21T09:10:00+00:00",
                "ended": "2026-11-21T09:30:00+00:00", "detail": "waiting for an answer: which carrier?"}])
    return Path(layer) / "agents" / run_id


def model_for(site: dict[str, Path], tmp: Path, fake: bool = True, **flags: Any) -> Any:
    """A Model over charts, shopfront and ledger with the workspace, read once. `fake`: the fake speech
    engines (--voice-fake), so charts' voice counts as available."""
    import dashboard as d
    ws = d.Workspace([site["ws"]], 1, None)
    ws.refresh()
    script = voice_fixtures.fake_script(Path(tmp) / "voice-fake.json", []) if fake else None
    model = d.Model([site["charts"], site["shopfront"], site["ledger"]], [], workspace=ws,
                    voice_dir=Path(tmp) / "voice", voice_fake=script, **flags)
    model.discover()
    model.tick()
    return model


def running_run(layer: Path, run_id: str = RUNNING) -> Path:
    """A plan-build run at its step build, held by this (live) process."""
    stamp = datetime.now(timezone.utc).isoformat()
    voice_fixtures.state_json(
        layer, run_id, adw="plan-build", prompt="Export the ledger as CSV", status="running",
        host=socket.gethostname(), pid=os.getpid(), heartbeat=stamp, started=stamp,
        steps=[{"name": "plan", "kind": "run", "status": "passed", "started": stamp, "ended": stamp},
               {"name": "build", "kind": "run", "status": "running", "started": stamp}])
    return Path(layer) / "agents" / run_id
