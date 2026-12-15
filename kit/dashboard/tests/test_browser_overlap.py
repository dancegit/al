"""Real-browser test of a run waiting for another run that changes the same area (overlap_fixtures.py):
the Now card and the run page head say which run it waits for, why, and for how long, through the
existing `queued` rendering; the runs that hold an area show no queued badge.

    (cd kit/dashboard && rm -rf shots && AL_DASHBOARD_SHOTS=shots uv run --with pytest --with playwright \
        pytest -q -rA tests/test_browser_overlap.py)

Skipped without Playwright or Chrome (nothing is downloaded). It saves overlap-now.png and
overlap-run.png to $AL_DASHBOARD_SHOTS, and to .al-proof/overlap/ when the repository root has a
.al-proof folder (a run's worktree)."""
from __future__ import annotations

from pathlib import Path

import pytest

import overlap_fixtures
from conftest import start_server, stop_server
from overlap_fixtures import WAIT_TEXT

pytest.importorskip("playwright.sync_api")
from test_browser import browser, open_, until  # noqa: E402,F401 — fixtures; skips without Chrome
from test_browser_assign import tab  # noqa: E402,F401 — a page that fails the test on a console error
from test_browser_workspace import shot  # noqa: E402

pytestmark = pytest.mark.browser
PROOF = Path(__file__).resolve().parents[3] / ".al-proof"   # the runtime creates it, git-ignored, in a run's worktree


@pytest.fixture()
def osite(tmp_path: Path):
    paths = overlap_fixtures.build(tmp_path)
    running = start_server(["--layer", str(paths["layer"])])
    try:
        yield running
    finally:
        stop_server(running)


def text_of(page, selector: str) -> str:
    return " ".join(page.locator(selector).inner_text().split())


def proof_shot(page, name: str) -> None:
    shot(page, name)
    if PROOF.is_dir():   # a run's proof folder is collected in full: how this reaches the reviewers
        (PROOF / "overlap").mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(PROOF / "overlap" / name), full_page=False)
        assert (PROOF / "overlap" / name).stat().st_size > 0


def test_now_card_and_run_page_show_who_the_run_waits_for(osite, tab):
    page = tab(osite)
    card = ".run-card[data-key='tide-shop/2b3c4d5e']"
    open_(page, "/now")
    page.wait_for_selector(f"{card} .badge.queued")
    assert f"{WAIT_TEXT} for 6m" in text_of(page, f"{card} .action")
    for other in ("1a2b3c4d", "3c4d5e6f"):
        page.wait_for_selector(f".run-card[data-key='tide-shop/{other}']")
        assert page.locator(f".run-card[data-key='tide-shop/{other}'] .badge.queued").count() == 0
    proof_shot(page, "overlap-now.png")

    open_(page, "/run/tide-shop/2b3c4d5e")
    page.wait_for_selector(".badge.queued-head")
    assert WAIT_TEXT in text_of(page, ".badge.queued-head")
    proof_shot(page, "overlap-run.png")
