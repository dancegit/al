"""The voice dock's General mode and page context in a real Chromium: on a run's page the dock opens in General
(the picker's "*"), its chip says what the helper sees, and the helper's opening names the run and why it
stopped; the first typed question is answered about that run (the charts layer's mock helper, through its own
launcher); the chip follows navigation, and unticking "Use this page" makes the helper ignore it. The three
layers, the workspace and the runs of tests/page_context_fixtures.py; the fake speech engines; skipped without
Playwright or Chrome.

With AL_DASHBOARD_SHOTS=<directory> it saves voice-general-run-1280.png and voice-general-page-off-1280.png:
the whole page with the dock open."""
from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Any, Iterator

import pytest

import page_context_fixtures as pf
import voice_fixtures
from conftest import start_server, stop_server
from test_browser import CHROME
from test_browser_voice import WIDTHS, pw, shots_dir, until  # noqa: F401 — `pw` is a fixture
from test_voice_page_context import site  # noqa: F401 — `site` is a fixture

pytestmark = pytest.mark.browser

DOCK_PANEL = "#voice-dock .voice-panel[data-session='ready']"


class Dock:
    """One test's dashboard over charts, shopfront and ledger, and a Chromium page on it."""

    def __init__(self, pw: Any, site: dict[str, Any]) -> None:  # noqa: F811
        self.pw, self.site = pw, site
        self.running = None
        self.browser = None
        self.page = None
        self.errors: list[str] = []

    def open(self, route: str) -> Any:
        fake = voice_fixtures.fake_script(self.site["tmp"] / "voice" / "fake.json", [])
        args = [arg for name in ("charts", "shopfront", "ledger") for arg in ("--layer", str(self.site[name]))]
        self.running = start_server([*args, "--workspace", str(self.site["ws"]), "--jobs-dir", str(self.site["tmp"] / "jobs"),
                                     "--voice-dir", str(self.site["tmp"] / "voice" / "conversations"),
                                     "--voice-fake", str(fake)])
        self.browser = self.pw.chromium.launch(executable_path=CHROME, headless=True, args=[
            "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
            "--autoplay-policy=no-user-gesture-required"])
        context = self.browser.new_context(viewport=dict(zip(("width", "height"), WIDTHS[1280])))
        page = context.new_page()
        page.on("pageerror", lambda exc: self.errors.append(str(exc)))
        page.on("console", lambda msg: self.errors.append(msg.text)
                if msg.type == "error" and "Failed to load resource" not in msg.text else None)
        self.page = page
        page.goto(f"{self.running.base}/#{route}")
        page.wait_for_selector("#conn.conn-live", timeout=15000)
        page.locator("#voice-button").wait_for(state="visible", timeout=10000)
        return page

    def close(self) -> None:
        with contextlib.suppress(Exception):
            if self.browser is not None:
                self.browser.close()
        if self.running is not None:
            stop_server(self.running)
            self.running.server.model.voice.stop_all()


@pytest.fixture()
def dock(pw, site) -> Iterator[Dock]:  # noqa: F811
    d = Dock(pw, site)
    try:
        yield d
    finally:
        d.close()
    problems = [e for e in d.errors if "favicon" not in e]
    assert not problems, problems


def open_dock(page: Any) -> None:
    page.click("#voice-button")
    page.wait_for_selector("#voice-dock:not([hidden])", timeout=10000)
    page.wait_for_selector(DOCK_PANEL, timeout=15000)


def goto(page: Any, route: str) -> None:
    page.evaluate(f"location.hash = '#{route}'")
    until(page, f"location.hash === '#{route}' && document.getElementById('main').childElementCount > 0")


def chip(page: Any) -> str:
    return page.locator("#voice-dock .voice-page").inner_text()


def page_shot(page: Any, name: str) -> None:
    directory = shots_dir()
    if directory:
        page.screenshot(path=str(directory / name))


def test_general_dock_on_a_run_page_opens_with_the_run(dock):
    page = dock.open(f"/run/shopfront/{pf.STOPPED}")
    page.wait_for_selector("#main .card", timeout=15000)
    open_dock(page)
    assert page.input_value("select.voice-dock-layer") == "*"
    assert page.get_attribute("#voice-dock", "data-layer") == "*"
    options = page.evaluate("[...document.querySelectorAll('select.voice-dock-layer option')].map(o => [o.value, o.text])")
    assert options == [["*", "General"], ["charts", "charts"]]                 # General first, then the voiced layer
    until(page, "document.querySelector('#voice-dock .voice-page').textContent.includes('Sees: run')")
    assert chip(page) == f"Sees: run {pf.STOPPED} of layer shopfront"
    assert page.get_attribute("#voice-dock .voice-panel", "data-page") == "on"
    until(page, f"document.querySelector('#voice-dock .voice-caption-helper').textContent.includes('{pf.STOPPED}')",
          timeout=15000)
    caption = page.locator("#voice-dock .voice-caption-helper").inner_text()
    assert pf.STOP_DETAIL in caption and "explain it, or resume it" in caption, caption
    page.fill("#voice-dock .voice-text", "what's wrong here and how do we fix it?")
    page.click("#voice-dock .voice-send")
    reply = "Run c4f1a2b3 stopped at test-ts: tests/test_basket.py::test_gift_wrap_total fails."   # the mock's answer
    until(page, f"document.querySelector('#voice-dock .voice-caption-helper').textContent === {reply!r}", timeout=30000)
    until(page, f"[...document.querySelectorAll('#voice-dock .voice-entry.voice-helper')].some(e => e.textContent.includes({reply!r}))")
    page_shot(page, "voice-general-run-1280.png")


def test_page_chip_follows_navigation_and_the_toggle(dock):
    page = dock.open(f"/run/shopfront/{pf.STOPPED}")
    page.wait_for_selector("#main .card", timeout=15000)
    open_dock(page)
    until(page, "document.querySelector('#voice-dock .voice-page').textContent.includes('Sees: run')")
    page.evaluate("window.__dockPanel = document.querySelector('#voice-dock .voice-panel')")
    goto(page, "/layer/ledger")
    until(page, "document.querySelector('#voice-dock .voice-page').textContent === 'Sees: layer ledger'")
    assert page.evaluate("window.__dockPanel.isConnected")                       # the same panel, told about the page
    until(page, "document.querySelector('#voice-dock .voice-caption-helper').textContent.includes('You are on layer ledger')")
    page.uncheck("#voice-dock .voice-page-use")
    until(page, "document.querySelector('#voice-dock .voice-page').textContent === 'Page ignored'")
    assert page.get_attribute("#voice-dock .voice-panel", "data-page") == "off"
    conv = next(c for (_session, key), c in dock.running.server.model.conversations.items.items() if key == "*")
    assert conv.page_on is False and conv.target == "ledger"
    page_shot(page, "voice-general-page-off-1280.png")
