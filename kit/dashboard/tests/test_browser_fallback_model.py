"""Real-browser test of the step page's fallback note: a build step whose agent call ran on Opus 5.5
after a Fable usage limit says so on its step page, and so does one that went on to Grok after an
Opus 5.5 limit.

    uv run --with pytest --with playwright pytest kit/dashboard/tests/test_browser_fallback_model.py

Skipped without Playwright or Chrome (nothing is downloaded). It saves step-fallback-model.png and step-fallback-grok.png to
the test's tmp_path and, with AL_DASHBOARD_SHOTS=<directory>, there too."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

pytest.importorskip("playwright.sync_api")
from test_browser import browser, open_, page, site, until  # noqa: E402,F401 — fixtures; skips without Chrome
from test_fallback_model import FALLBACK, GROK_NOTE, _run  # noqa: E402

pytestmark = pytest.mark.browser


def _shot(page, tmp_path: Path, name: str) -> None:
    page.screenshot(path=str(tmp_path / name), full_page=False)
    directory = os.environ.get("AL_DASHBOARD_SHOTS")
    if directory:
        Path(directory).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(directory) / name), full_page=False)


def test_the_step_page_shows_the_fallback_note(page, site, tmp_path):
    _running, agents = site
    _run(agents.parent, FALLBACK, rid="fa11b0c2")
    open_(page, "/run/demo-shop/fa11b0c2/step/build")
    until(page, "!!document.querySelector('.step-panel .fallback')")
    note = page.locator(".step-panel .fallback")
    assert note.is_visible()
    assert "warn" in note.get_attribute("class")
    assert note.inner_text() == "ran on fallback model Opus 5.5 (Fable usage limit)"
    assert note.get_attribute("title") == "limit:seven_day"
    _shot(page, tmp_path, "step-fallback-model.png")


def test_the_step_page_shows_the_grok_note(page, site, tmp_path):
    _running, agents = site
    _run(agents.parent, GROK_NOTE, rid="fa11b0c3")
    open_(page, "/run/demo-shop/fa11b0c3/step/build")
    until(page, "!!document.querySelector('.step-panel .fallback')")
    note = page.locator(".step-panel .fallback")
    assert note.is_visible()
    assert "warn" in note.get_attribute("class")
    assert note.inner_text() == "ran on fallback model grok (opus usage limit)"
    _shot(page, tmp_path, "step-fallback-grok.png")
