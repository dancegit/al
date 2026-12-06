"""Real-browser test for duplicate starts (fixtures.py plus two failed runs of one request in demo-shop):
Needs you marks the older run "duplicate of NEWER" and lists it right after the newer one, and the newer
run's page says who started it ("started by", from agents/starts.json).

Skipped without Playwright or Chrome (nothing is downloaded). With AL_DASHBOARD_SHOTS=<directory> it
saves runs-duplicate-of.png (Needs you) and run-started-by.png (the run page) there."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

import fixtures
from conftest import start_server, stop_server

pytest.importorskip("playwright.sync_api")
from test_browser import browser, open_, until  # noqa: E402,F401 — fixtures; skips without Chrome

pytestmark = pytest.mark.browser
OLDER, NEWER = "e0000001", "e0000002"
TEXT = "Show the cart total with tax"


def _failed(layer: Path, run_id: str, start: float) -> None:
    run = layer / "agents" / run_id
    records = [fixtures.rec("classify", "run", "failed", start, start + 20, "classify: the agent returned nothing")]
    fixtures.write(run / "state.json", json.dumps(fixtures.state(run_id, "zte", TEXT, "failed", start, start + 21,
                                                                 records), indent=2), start + 21)
    fixtures.write(run / "request.md", TEXT + "\n", start)
    fixtures.write(run / "run.log", f"[adw {run_id}] zte start: class=chore dry_run=False\n", start + 21)


@pytest.fixture()
def site(tmp_path: Path):
    root = tmp_path / "fx"
    fixtures.build(root)
    layer = root / "demo-shop.al"
    _failed(layer, OLDER, 20000)
    _failed(layer, NEWER, 24000)   # over 30 minutes later: not one failure group, two rows
    fixtures.write(layer / "agents" / "starts.json", json.dumps({"version": 1, "starts": {
        "key-dup-000002": {"run_id": NEWER, "target": "workflow:zte", "prompt_sha": "", "at": 1790000000.0,
                           "issue": None, "by": "dashboard", "who": "", "via": "start"}}}))
    running = start_server(["--layer", str(layer)])
    try:
        yield running, layer
    finally:
        stop_server(running)


@pytest.fixture()
def page(browser, site):
    running, _layer = site
    context = browser.new_context(viewport={"width": 1280, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    page.base = running.base  # type: ignore[attr-defined]
    yield page
    context.close()
    assert not [e for e in errors if "favicon" not in e], errors


def _shot(page, name: str) -> None:
    directory = os.environ.get("AL_DASHBOARD_SHOTS")
    if directory:
        Path(directory).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(directory) / name), full_page=True)


def test_needs_you_marks_the_duplicate_and_the_run_page_shows_who_started_it(page):
    open_(page, "/runs")
    older = f"#main tbody tr[data-key='demo-shop/{OLDER}']"
    page.wait_for_selector(f"{older} .badge.duplicate-of")
    assert page.inner_text(f"{older} .badge.duplicate-of").strip() == f"duplicate of {NEWER}"
    assert page.locator(f"#main tbody tr[data-key='demo-shop/{NEWER}'] .badge.duplicate-of").count() == 0
    keys = page.evaluate("[...document.querySelectorAll('#main tbody tr[data-key]')].map((r) => r.dataset.key)")
    assert keys.index(f"demo-shop/{OLDER}") == keys.index(f"demo-shop/{NEWER}") + 1, keys
    _shot(page, "runs-duplicate-of.png")
    open_(page, f"/run/demo-shop/{NEWER}")
    page.wait_for_selector("dl.kv dt:text-is('started by')")
    facts = page.evaluate("""Object.fromEntries([...document.querySelectorAll('dl.kv > dt')]
        .map((dt) => [dt.innerText.trim(), dt.nextElementSibling.innerText.replace(/\\s+/g, ' ').trim()]))""")
    assert facts["started by"] == "dashboard via start"
    until(page, "document.querySelector('.run-head') !== null")
    _shot(page, "run-started-by.png")
