"""The dashboard's Enable voice in a real Chromium: on a layer without voice the head shows "voice off" and
Enable voice, and the Voice settings card the same action; the confirm dialog lists what changes; Confirm
shows progress, then "voice is enabled", the layer's voice panel and the dock's picker listing the layer. The
open dock lists the layers without voice with the same action. A layer whose definition reaches its default
branch only by promotion says it takes effect with the next promotion, before and after (the started run is
recorded: dashboard.start_via_layer patched, nothing starts for real); a failing al is reported with the job.
The site of tests/voice_enable_fixtures.py; the fake speech engines; skipped without Playwright or Chrome.

With AL_DASHBOARD_SHOTS=<directory> it saves voice-enable-confirm-1280.png, voice-enable-progress-1280.png,
voice-enable-done-1280.png and voice-enable-promotion-1280.png, and a second copy to .al-proof/voice-part-b/ when the repository root has a
.al-proof folder (a run's worktree)."""
from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Any, Iterator

import pytest

import voice_enable_fixtures as vef
from conftest import start_server, stop_server
from test_browser import CHROME
from test_browser_voice import WIDTHS, pw, shots_dir, until  # noqa: F401 — `pw` is a fixture

pytestmark = pytest.mark.browser

PROOF = Path(__file__).resolve().parents[3] / ".al-proof"   # the runtime creates it, git-ignored, in a run's worktree
HEAD = "#main .run-head .voice-enable[data-layer='{key}']"
CARD = "#main .voice-settings .voice-enable[data-layer='{key}']"


class Site:
    """One test's dashboard over parcel-desk, charts and tide-table, and a Chromium page on it."""

    def __init__(self, pw: Any, site: dict[str, Any]) -> None:  # noqa: F811
        self.pw, self.site = pw, site
        self.running = None
        self.browser = None
        self.errors: list[str] = []

    def open(self, route: str) -> Any:
        self.running = start_server(vef.server_args(self.site))
        self.browser = self.pw.chromium.launch(executable_path=CHROME, headless=True, args=[
            "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"])
        context = self.browser.new_context(viewport=dict(zip(("width", "height"), WIDTHS[1280])))
        page = context.new_page()
        page.on("pageerror", lambda exc: self.errors.append(str(exc)))
        page.on("console", lambda msg: self.errors.append(msg.text)
                if msg.type == "error" and "Failed to load resource" not in msg.text else None)
        page.goto(f"{self.running.base}/#{route}")
        page.wait_for_selector("#conn.conn-live", timeout=15000)
        return page

    def close(self) -> None:
        with contextlib.suppress(Exception):
            if self.browser is not None:
                self.browser.close()
        if self.running is not None:
            stop_server(self.running)
            self.running.server.model.voice.stop_all()


@pytest.fixture()
def site(pw, tmp_path, monkeypatch) -> Iterator[Site]:  # noqa: F811
    for name in ("AL_APP_ROOT", "AL_VOICE_TOKEN", "AL_DASHBOARD_TOKEN", "FAKE_AL_FAIL", "FAKE_AL_HOLD"):
        monkeypatch.delenv(name, raising=False)
    found = Site(pw, vef.build(tmp_path / "site"))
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


def status_text(page: Any, key: str) -> str:
    return page.locator(f".voice-enable[data-layer='{key}'] .voice-enable-status").first.inner_text()


def test_enable_voice_from_the_layer_page(site, monkeypatch, tmp_path):
    release = tmp_path / "release-enable"
    monkeypatch.setenv("FAKE_AL_HOLD", str(release))
    page = site.open("/layer/parcel-desk")
    page.wait_for_selector(HEAD.format(key="parcel-desk"), timeout=15000)
    assert page.locator("#main .run-head .badge.voice-off").inner_text() == "voice off"
    assert page.locator(CARD.format(key="parcel-desk") + " .voice-enable-button").is_visible()
    page.click(HEAD.format(key="parcel-desk") + " .voice-enable-button")
    page.wait_for_selector("#overlay .voice-enable-confirm", timeout=10000)
    dialog = page.locator("#overlay .voice-enable-confirm").inner_text()
    assert "Enable voice for parcel-desk" in dialog and "al voice ws/parcel-desk.al enable" in dialog
    for name in ("agentic.rkt", "agentic-layer.json", "adws/voice", ".al-manifest.json", "never pushed"):
        assert name in dialog, name
    shot(page, "voice-enable-confirm-1280.png")
    page.click("#overlay [data-role='confirm']")
    until(page, "[...document.querySelectorAll(\".voice-enable[data-layer='parcel-desk'] .voice-enable-status\")]"
          ".some(e => e.textContent.startsWith('enabling voice… (job '))", timeout=15000)
    text = status_text(page, "parcel-desk")
    assert text.startswith("enabling voice… (job "), text
    link = page.locator(".voice-enable[data-layer='parcel-desk'] .voice-enable-status a").first.get_attribute("href")
    assert link.startswith("#/job/"), link
    assert link.removeprefix("#/job/") in text, (link, text)
    shot(page, "voice-enable-progress-1280.png")
    release.write_text("")
    until(page, "(() => { const b = [...document.querySelectorAll('#main .voice-settings .voice-settings-state .badge')]"
          ".map(e => e.textContent); return b.includes('declared') && b.includes('available'); })()", timeout=30000)
    page.wait_for_selector("#main .voice-host .voice-panel", timeout=30000)
    until(page, "!document.querySelector('#main .run-head .badge.voice-off')", timeout=15000)
    page.click("#voice-button")
    page.wait_for_selector("#voice-dock:not([hidden])", timeout=10000)
    until(page, "[...document.querySelectorAll('select.voice-dock-layer option')].some(o => o.value === 'parcel-desk')")
    shot(page, "voice-enable-done-1280.png")


def test_enable_voice_from_the_dock(site):
    page = site.open("/now")
    page.locator("#voice-button").wait_for(state="visible", timeout=10000)
    page.click("#voice-button")
    page.wait_for_selector("#voice-dock .voice-dock-enable", timeout=10000)
    summary = page.locator("#voice-dock .voice-dock-enable summary").inner_text()
    assert summary == "2 layers without voice", summary
    page.click("#voice-dock .voice-dock-enable summary")
    row = "#voice-dock .voice-dock-enable-row[data-layer='parcel-desk']"
    page.wait_for_selector(row + " .voice-enable-button", timeout=5000)
    page.click(row + " .voice-enable-button")
    page.wait_for_selector("#overlay .voice-enable-confirm[data-layer='parcel-desk']", timeout=10000)
    assert "al voice ws/parcel-desk.al enable" in page.locator("#overlay .voice-enable-confirm").inner_text()
    page.click("#overlay [data-role='cancel']")


def test_own_layer_dialog_says_next_promotion(site, monkeypatch):
    requests = vef.fake_start(monkeypatch)
    page = site.open("/layer/tide-table")
    page.wait_for_selector(HEAD.format(key="tide-table"), timeout=15000)
    page.click(HEAD.format(key="tide-table") + " .voice-enable-button")
    page.wait_for_selector("#overlay .voice-enable-notice", timeout=10000)
    assert "with the next promotion" in page.locator("#overlay .voice-enable-notice").inner_text()
    page.click("#overlay [data-role='confirm']")
    until(page, "[...document.querySelectorAll('.voice-enable-status')].some(e => e.textContent.includes('started'))",
          timeout=15000)
    text = status_text(page, "tide-table")
    assert "with the next promotion" in text, text
    link = page.locator(".voice-enable[data-layer='tide-table'] .voice-enable-status a").first.get_attribute("href")
    assert link.startswith("#/run/tide-table/")
    assert len(requests) == 1 and requests[0]["class"] == "chore"
    shot(page, "voice-enable-promotion-1280.png")


def test_failed_enable_shows_the_error(site, monkeypatch):
    monkeypatch.setenv("FAKE_AL_FAIL", "1")
    page = site.open("/layer/parcel-desk")
    page.wait_for_selector(HEAD.format(key="parcel-desk"), timeout=15000)
    page.click(HEAD.format(key="parcel-desk") + " .voice-enable-button")
    page.wait_for_selector("#overlay .voice-enable-confirm", timeout=10000)
    page.click("#overlay [data-role='confirm']")
    until(page, "[...document.querySelectorAll('.voice-enable-status.error')].some(e => e.textContent.includes('enabling voice failed'))",
          timeout=30000)
    text = status_text(page, "parcel-desk")
    assert text.startswith("enabling voice failed: ") and vef.FAIL_MESSAGE.removeprefix("al: ") in text, text
    assert page.locator(".voice-enable[data-layer='parcel-desk'] .voice-enable-status a").first.get_attribute(
        "href").startswith("#/job/")
