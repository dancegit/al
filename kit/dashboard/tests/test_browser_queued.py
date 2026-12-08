"""Real-browser tests of a step waiting for a slot and a run in its freshen and recheck phase
(queued_fixtures.py): the Now card with its "queued" badge, the run page head and the step view say
which slot, who holds it and for how long; the recheck line names each check, and the review step
says it has not started.

    (cd kit/dashboard && rm -rf shots && AL_DASHBOARD_SHOTS=shots uv run --with pytest --with playwright \
        pytest -q -rA tests/test_browser_queued.py)

Skipped without Playwright or Chrome (nothing is downloaded). It saves queued-now.png, queued-run.png,
queued-step.png, recheck-run.png and recheck-review-step.png to $AL_DASHBOARD_SHOTS."""
from __future__ import annotations

from pathlib import Path

import pytest

import queued_fixtures
from conftest import start_server, stop_server
from queued_fixtures import AGENT_TEXT

pytest.importorskip("playwright.sync_api")
from test_browser import browser, open_, until  # noqa: E402,F401 — fixtures; skips without Chrome
from test_browser_assign import tab  # noqa: E402,F401 — a page that fails the test on a console error
from test_browser_workspace import shot  # noqa: E402

pytestmark = pytest.mark.browser
RECHECK_START = ("re-running checks after freshen: test-compiler ✓, test-runtime running, "
                 "test-dashboard waiting for a check slot (")


@pytest.fixture()
def qsite(tmp_path: Path):
    paths = queued_fixtures.build(tmp_path)
    running = start_server(["--layer", str(paths["layer"])])
    try:
        yield running
    finally:
        stop_server(running)


def text_of(page, selector: str) -> str:
    return " ".join(page.locator(selector).inner_text().split())


def test_running_list_run_page_and_step_view_show_the_wait(qsite, tab):
    page = tab(qsite)
    card = ".run-card[data-key='queue-shop/3d4e5f60']"
    open_(page, "/now")
    page.wait_for_selector(f"{card} .badge.queued")
    assert f"{AGENT_TEXT} for 6m" in text_of(page, f"{card} .action")
    assert page.locator(f"{card} .badge.queued").inner_text().strip() == "queued"
    assert page.locator(".run-card[data-key='queue-shop/4e5f6071'] .badge.queued").count() == 0
    shot(page, "queued-now.png")

    open_(page, "/run/queue-shop/3d4e5f60")
    page.wait_for_selector(".badge.queued-head")
    assert f"{AGENT_TEXT} for 6m" in text_of(page, ".badge.queued-head")
    shot(page, "queued-run.png")

    open_(page, "/run/queue-shop/3d4e5f60/step/build")
    page.wait_for_selector(".step-queued")
    assert f"{AGENT_TEXT} for 6m" in text_of(page, ".step-queued")
    before = page.locator(".step-queued b.num").inner_text()
    until(page, f"document.querySelector('.step-queued b.num').textContent !== {before!r}", timeout=5000)   # it ticks
    shot(page, "queued-step.png")


def test_recheck_phase_shows_on_the_card_run_page_and_review_step(qsite, tab):
    page = tab(qsite)
    card = ".run-card[data-key='queue-shop/6f708192']"
    open_(page, "/now")
    page.wait_for_selector(f"{card} .queued-text")
    action = text_of(page, f"{card} .action")
    assert action.startswith(RECHECK_START) and " for 4m" in action
    assert page.locator(f"{card} .badge.queued").count() == 0
    freshen = text_of(page, ".run-card[data-key='queue-shop/7081920a'] .action")
    assert freshen.startswith("merging 3 new integration commits for 5m")

    open_(page, "/run/queue-shop/6f708192")
    page.wait_for_selector(".badge.phase-head")
    head = text_of(page, ".badge.phase-head")
    assert head.startswith(RECHECK_START) and " for 4m" in head
    shot(page, "recheck-run.png")

    open_(page, "/run/queue-shop/6f708192/step/review")
    page.wait_for_selector(".step-note")
    assert page.locator(".step-note").inner_text().strip() == "not started: rechecking first"
    shot(page, "recheck-review-step.png")
