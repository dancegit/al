"""The standing delegation on the page, in a real browser: the Needs you list with a reserved item and
its question and a decided item with its rationale, the run page's Decisions card with the action,
the rationale and the link to the run the stand-in started, and the Stand-in panel's delegation line,
switch and table of decisions per day. Playwright drives the host's Chrome (nothing is downloaded);
skipped without one.

    uv run --with pytest --with playwright pytest kit/dashboard/tests/test_browser_delegation.py

With AL_DASHBOARD_SHOTS=<directory> the tests save delegation-needs-you.png, delegation-run-page.png
and delegation-panel.png there. Everything on the page is synthetic."""
from __future__ import annotations

import json

import pytest

import delegation_fixtures as df
import standin_fixtures as sf
from test_browser import browser, open_, until  # noqa: F401 — the module's browser fixture; skips without Chrome
from test_browser_standin import bare, opened, panel, shot  # noqa: F401 — the stand-in tests' page and layer

pytestmark = pytest.mark.browser


def test_needs_you_and_run_page_show_the_stand_ins_decisions(opened, bare):  # noqa: F811
    df.site(bare)
    hostile = f"{df.WHY} {sf.HOSTILE}"
    df.decided(bare, why=hostile, entry_id="d0000005")            # its rationale carries markup: it stays text
    page, _running = opened("--no-stand-in")
    open_(page, "/runs")
    group = page.locator("tr.group-row")                         # the three stopped at the same check: one group
    group.wait_for(timeout=10000)
    group.locator("button.toggle").click()
    until(page, f"document.querySelector('tr[data-key=\"bare/{df.RESERVED}\"] .standin-reserved') !== null")
    reserved = page.locator(f'tr[data-key="bare/{df.RESERVED}"] td.reason')
    assert reserved.locator(".badge.reserved").inner_text() == "reserved: money"
    assert df.QUESTION in reserved.inner_text()
    decided = page.locator(f'tr[data-key="bare/{df.DECIDED}"] td.reason')
    text = decided.inner_text()
    assert "stand-in: bugfix" in text and "acted" in text and df.WHY in text
    assert page.evaluate("window.__pwned === undefined") and page.locator("td.reason img").count() == 0
    shot(page, "delegation-needs-you.png")
    open_(page, f"/run/bare/{df.DECIDED}")
    card = page.locator(".decisions-card")
    card.wait_for(timeout=10000)
    row = card.locator("tbody tr").last
    text = row.inner_text()
    for needle in ("stand-in", "automatic", "bugfix", "acted", "A genuine defect: start a bug run.", df.WHY,
                   "heavy · claude-opus-5-5", f"run {df.STARTED}"):
        assert needle in text, needle
    link = row.locator("a.started")
    assert link.get_attribute("href") == f"#/run/bare/{df.STARTED}"
    assert sf.HOSTILE in text and card.locator("img").count() == 0 and page.evaluate("window.__pwned === undefined")
    shot(page, "delegation-run-page.png")
    link.click()
    until(page, f"location.hash === '#/run/bare/{df.STARTED}'")
    open_(page, f"/run/bare/{df.RESERVED}")
    card = page.locator(".decisions-card")
    card.wait_for(timeout=10000)
    assert card.locator(".badge.reserved").inner_text() == "reserved: money" and df.QUESTION in card.inner_text()


def test_panel_shows_delegation_and_metrics(opened, bare):  # noqa: F811
    df.site(bare)
    page, _running = opened("--no-stand-in")
    open_(page, "/now")
    box = panel(page)
    box.wait_for(timeout=10000)
    block = box.locator(".standin-delegation")
    assert block.get_attribute("data-delegate") == "on"
    assert block.locator(".delegation-text").inner_text() == "Delegation: on · sweep every 30 min"
    assert block.locator("input.delegate-switch").is_checked() and block.locator("input.delegate-switch").is_enabled()
    assert "reserved for you: live-trading, money, credentials" in block.inner_text()
    rows = block.locator(".delegation-metrics tbody tr")
    assert rows.count() == 1
    cells = [rows.nth(0).locator("td").nth(i).inner_text() for i in range(4)]
    assert cells[1:] == ["1", "1", "1"] and len(cells[0]) == 10
    assert [block.locator("th").nth(i).text_content() for i in range(4)] == ["day", "Decided", "Escalated", "Failed"]
    shot(page, "delegation-panel.png")
    block.locator("input.delegate-switch").uncheck()
    until(page, "document.querySelector('.standin-panel[data-layer=\"bare\"] .standin-delegation').dataset.delegate === 'off'")
    assert "delegate" not in json.loads((bare / "agents" / "settings" / "decider.json").read_text())
    assert panel(page).locator(".delegation-text").inner_text() == "Delegation: off"
