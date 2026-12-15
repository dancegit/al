"""The voice dock navigates the dashboard in a real Chromium: in General mode on #/now, typing "open the cart
feature run" lands on that run's page with the dock still open, the helper's navigation entry names the run
and the chip says what it sees; the next typed question is answered by the mock agent about that run; "go
back" and "home" switch the route; an ambiguous target shows its options as buttons and a click navigates.
The site of tests/page_context_fixtures.py plus the run a7c0ffee in charts; the fake speech engines; skipped
without Playwright or Chrome.

With AL_DASHBOARD_SHOTS=<directory> it saves voice-nav-run-1280.png and voice-nav-ambiguous-1280.png, and a
second copy to .al-proof/voice-part-b/ when the repository root has a .al-proof folder (a run's worktree)."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Iterator

import pytest

import page_context_fixtures as pf
import voice_fixtures
from test_browser_voice import pw, shots_dir, until  # noqa: F401 — `pw` is a fixture
from test_browser_voice_general import DOCK_PANEL, Dock, open_dock
from test_voice_navigation import CART_FEATURE, add_cart_runs
from test_voice_page_context import site  # noqa: F401 — `site` is a fixture

pytestmark = pytest.mark.browser

PROOF = Path(__file__).resolve().parents[3] / ".al-proof"   # the runtime creates it, git-ignored, in a run's worktree
NAV_RULES = [
    ("open the cart feature run", {"say": "", "tool": "navigate", "args": {"to": "the cart feature run"}}),
    ("what is this", {"say": f"This is run {CART_FEATURE}, the cart feature."}),
]


@pytest.fixture()
def dock(pw, site, monkeypatch) -> Iterator[Dock]:  # noqa: F811
    monkeypatch.delenv("AL_APP_ROOT", raising=False)
    add_cart_runs(site)
    voice_fixtures.helper_mock(site["charts"], NAV_RULES + pf.HELPER_RULES, pf.HELPER_DEFAULT)
    found = Dock(pw, site)
    try:
        yield found
    finally:
        found.close()
    problems = [e for e in found.errors if "favicon" not in e]
    assert not problems, problems


def shot(page: Any, name: str) -> None:
    directory = shots_dir()
    if directory:
        page.screenshot(path=str(directory / name))
        assert (directory / name).stat().st_size > 0
    if PROOF.is_dir():
        (PROOF / "voice-part-b").mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(PROOF / "voice-part-b" / name))


def say(page: Any, text: str) -> None:
    page.fill("#voice-dock .voice-text", text)
    page.click("#voice-dock .voice-send")


def chip(page: Any) -> str:
    return page.locator("#voice-dock .voice-page").inner_text()


def test_open_the_cart_feature_run_lands_on_the_run_page(dock):
    page = dock.open("/now")
    open_dock(page)
    assert page.input_value("select.voice-dock-layer") == "*"
    say(page, "open the cart feature run")
    until(page, f"location.hash === '#/run/charts/{CART_FEATURE}'", timeout=30000)
    page.wait_for_selector("#main .card", timeout=15000)
    page.wait_for_selector(DOCK_PANEL, timeout=10000)
    assert page.is_visible("#voice-dock")
    until(page, "!!document.querySelector('#voice-dock .voice-entry[data-kind=\"navigation\"]')", timeout=15000)
    entry = page.locator("#voice-dock .voice-entry[data-kind='navigation']").last.inner_text()
    assert CART_FEATURE in entry, entry
    until(page, f"document.querySelector('#voice-dock .voice-page').textContent === 'Sees: run {CART_FEATURE} of layer charts'")
    say(page, "what is this?")
    reply = f"This is run {CART_FEATURE}, the cart feature."
    until(page, f"[...document.querySelectorAll('#voice-dock .voice-entry.voice-helper')].some(e => e.textContent.includes({reply!r}))",
          timeout=30000)
    shot(page, "voice-nav-run-1280.png")


def test_go_back_and_home_switch_the_route(dock):
    page = dock.open("/layers")
    open_dock(page)
    say(page, f"open run {pf.STOPPED}")
    until(page, f"location.hash === '#/run/shopfront/{pf.STOPPED}'", timeout=30000)
    say(page, "go back")
    until(page, "location.hash === '#/layers'", timeout=30000)
    say(page, "home")
    until(page, "location.hash === '#/now'", timeout=30000)
    page.wait_for_selector(DOCK_PANEL, timeout=10000)


def test_go_back_on_the_first_entry_goes_home(dock):
    page = dock.open("/layers")
    open_dock(page)
    say(page, "go back")
    until(page, "location.hash === '#/now'", timeout=30000)
    assert page.url.startswith(dock.running.base)


def test_ambiguous_target_shows_the_options(dock):
    page = dock.open("/now")
    open_dock(page)
    say(page, "open the cart run")
    until(page, "document.querySelectorAll('#voice-dock .voice-option').length >= 2", timeout=30000)
    count = page.locator("#voice-dock .voice-option").count()
    assert 2 <= count <= 3
    shot(page, "voice-nav-ambiguous-1280.png")
    target = page.locator("#voice-dock .voice-option").first.get_attribute("data-value")
    page.locator("#voice-dock .voice-option").first.click()
    until(page, f"location.hash === {target!r}", timeout=30000)
