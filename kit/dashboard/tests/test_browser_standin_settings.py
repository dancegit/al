"""The Stand-in panel's allowed actions and limits in a real Chrome: every kind that is not in the
layer's #:never can be ticked (one beyond the declaration is marked "beyond the layer's declaration
(local setting)"), the two limits are number fields that save when left and show again after a
reload, each value says where it comes from and can be reset; on a desktop and on a phone.
Playwright drives the host's Chrome (nothing is downloaded); skipped without one.

    uv run --with pytest --with playwright pytest kit/dashboard/tests/test_browser_standin_settings.py

With AL_DASHBOARD_SHOTS=<directory> the tests save standin-scope-desktop.png,
standin-limits-saved-desktop.png, standin-scope-phone.png and standin-limits-saved-phone.png there,
and a second time under .al-proof/standin-settings/ when the repository has a .al-proof folder (a
run's proof folder; outside a run nothing is written there). Everything on the page is synthetic."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

import standin_fixtures as sf
from conftest import start_server, stop_server
from test_browser import browser, open_, until  # noqa: F401 — the module's browser fixture; skips without Chrome
from test_browser_standin import bare, panel  # noqa: F401 — `bare` is the fixture

pytestmark = pytest.mark.browser

PROOF = Path(__file__).resolve().parents[3] / ".al-proof"   # the runtime creates it in a run's worktree
BEYOND = "beyond the layer's declaration (local setting)"
PANEL = "document.querySelector('.standin-panel[data-layer=\"bare\"]')"


def no_personal_paths(page) -> None:
    text = page.evaluate("document.body.innerText")
    assert str(Path.home()) not in text and f"/{os.environ.get('USER', chr(0))}/" not in text


def shot(page, name: str) -> None:
    directory = os.environ.get("AL_DASHBOARD_SHOTS")
    if directory:
        no_personal_paths(page)
        Path(directory).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(directory) / name), full_page=True)
        if PROOF.is_dir():   # a run's proof folder is collected in full: how these reach the reviewers
            (PROOF / "standin-settings").mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(PROOF / "standin-settings" / name), full_page=True)


def stored(layer: Path) -> dict:
    path = layer / "agents" / "settings" / "decider.json"
    return json.loads(path.read_text()) if path.exists() else {}


@pytest.fixture()
def opened(browser, bare):  # noqa: F811
    """open(width, height) → (page, running): a dashboard over the layer `bare` and a page of that
    size that fails the test on any script error."""
    started: list = []
    errors: list[str] = []

    def start(width: int = 1280, height: int = 1000):
        running = start_server(["--layer", str(bare)])
        context = browser.new_context(viewport={"width": width, "height": height})
        page = context.new_page()
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
        page.base = running.base  # type: ignore[attr-defined]
        started.append((context, running))
        return page, running

    try:
        yield start
    finally:
        for context, running in started:
            context.close()
            stop_server(running)
    assert not [e for e in errors if "favicon" not in e], errors


def test_every_kind_but_never_can_be_ticked(opened, bare):  # noqa: F811
    sf.declare(bare, "auto", may=["resume"], never=["promote"])
    page, _running = opened()
    open_(page, "/now")
    box = panel(page)
    box.wait_for(timeout=10000)
    kinds = box.locator(".kind-row")
    names = [kinds.nth(i).get_attribute("data-kind") for i in range(kinds.count())]
    assert names == ["resume", "restart", "answer", "integrate", "settle", "land", "retry-job"]   # no row for promote
    for kind in names:
        field = box.locator(f'.kind-row[data-kind="{kind}"] input')
        assert field.is_enabled() and field.is_checked() == (kind == "resume"), kind
        row = box.locator(f'.kind-row[data-kind="{kind}"]')
        assert row.locator(".beyond-note").count() == (0 if kind == "resume" else 1), kind
    assert "never (neither taken nor proposed): promote" in box.inner_text()
    assert box.locator(".scope-source").inner_text().strip() == "from: layer declaration"
    assert box.locator("button.reset-may").count() == 0
    # ticking a kind beyond the declaration writes the local list
    box.locator('.kind-row[data-kind="land"] input').check()
    until(page, f"{PANEL}.querySelector('.scope-source').textContent.includes('from: local setting')"
                f" && {PANEL}.querySelector('.kind-row[data-kind=\"land\"] input').checked")
    assert stored(bare)["may"] == ["land", "resume"]
    row = panel(page).locator('.kind-row[data-kind="land"]')
    assert row.locator(".beyond-note").inner_text() == BEYOND and row.get_attribute("title") == BEYOND
    assert "beyond" in row.get_attribute("class").split()
    assert "alone it may: resume, land" in panel(page).locator(".standin-note").inner_text()
    assert panel(page).locator('.kind-row[data-kind="resume"] .beyond-note').count() == 0
    shot(page, "standin-scope-desktop.png")
    # after a reload the box is still ticked
    page.reload()
    page.wait_for_selector("#conn.conn-live", timeout=10000)
    panel(page).wait_for(timeout=10000)
    assert panel(page).locator('.kind-row[data-kind="land"] input').is_checked()
    # Reset to the declaration
    panel(page).locator("button.reset-may").click()
    until(page, f"{PANEL}.querySelector('.scope-source').textContent.includes('from: layer declaration')")
    assert "may" not in stored(bare)
    assert not panel(page).locator('.kind-row[data-kind="land"] input').is_checked()
    assert panel(page).locator('.kind-row[data-kind="resume"] input').is_checked()
    assert panel(page).locator("button.reset-may").count() == 0


def test_limit_inputs_save_and_survive_a_reload(opened, bare):  # noqa: F811
    sf.declare(bare, "auto", may=["resume"], maxActionsPerRun=3, maxPerHour=12)
    page, _running = opened()
    open_(page, "/now")
    box = panel(page)
    box.wait_for(timeout=10000)
    per_run, per_hour = box.locator("input.limit-per-run"), box.locator("input.limit-per-hour")
    assert (per_run.input_value(), per_hour.input_value()) == ("3", "12")
    assert per_run.is_enabled() and per_hour.is_enabled()
    assert (per_run.get_attribute("min"), per_run.get_attribute("max")) == ("1", "20")
    assert (per_hour.get_attribute("min"), per_hour.get_attribute("max")) == ("1", "1000")
    sources = box.locator(".limit-source")
    assert [sources.nth(i).inner_text() for i in range(2)] == ["layer declaration", "layer declaration"]
    hint = box.locator(".limits-hint").inner_text()
    assert "per run: a whole number from 1 to 20" in hint and "per hour: from 1 to 1000" in hint
    assert "After the limit the item goes to you." in hint
    per_run.fill("5")
    per_run.press("Tab")
    until(page, f"{PANEL}.querySelector('.limit-source[data-limit=\"per_run\"]').textContent === 'local setting (declared: 3)'")
    assert stored(bare) == {"version": 1, "per_run": 5}
    assert "at most 5 actions per run" in panel(page).locator(".standin-note").inner_text()
    per_hour = panel(page).locator("input.limit-per-hour")
    per_hour.fill("30")
    per_hour.press("Tab")
    until(page, f"{PANEL}.querySelector('.limit-source[data-limit=\"per_hour\"]').textContent === 'local setting (declared: 12)'")
    assert stored(bare) == {"version": 1, "per_run": 5, "per_hour": 30}
    # a reload: the saved values, where they come from, and the line above
    page.reload()
    page.wait_for_selector("#conn.conn-live", timeout=10000)
    box = panel(page)
    box.wait_for(timeout=10000)
    assert (box.locator("input.limit-per-run").input_value(), box.locator("input.limit-per-hour").input_value()) == ("5", "30")
    assert box.locator(".limits-text").inner_text() == "at most 5 actions per run · 30 per hour"
    assert box.locator('.limit-source[data-limit="per_run"]').inner_text() == "local setting (declared: 3)"
    assert box.locator('.limit-source[data-limit="per_hour"]').inner_text() == "local setting (declared: 12)"
    shot(page, "standin-limits-saved-desktop.png")
    # a value out of the bounds is refused in the page: an error note, the old value, nothing written
    field = box.locator("input.limit-per-run")
    field.fill("99")
    field.press("Tab")
    until(page, f"{PANEL}.querySelector('.standin-note').textContent === 'per run: a whole number from 1 to 20'")
    assert "error" in panel(page).locator(".standin-note").get_attribute("class").split()
    assert panel(page).locator("input.limit-per-run").input_value() == "5"
    assert stored(bare) == {"version": 1, "per_run": 5, "per_hour": 30}
    # Reset: the declaration again
    panel(page).locator("button.reset-per-run").click()
    until(page, f"{PANEL}.querySelector('.limit-source[data-limit=\"per_run\"]').textContent === 'layer declaration'")
    assert stored(bare) == {"version": 1, "per_hour": 30}
    assert panel(page).locator("input.limit-per-run").input_value() == "3"
    assert panel(page).locator("button.reset-per-run").count() == 0 and panel(page).locator("button.reset-per-hour").count() == 1


def test_a_limit_being_typed_survives_new_data(opened, bare):  # noqa: F811
    """The panel is built again when the layer's stand-in data changes. A number a person is typing
    must stay in its field, with the focus, and is sent when they leave the field."""
    sf.declare(bare, "auto", may=["resume"], maxActionsPerRun=3, maxPerHour=12)
    page, running = opened()
    open_(page, "/now")
    panel(page).wait_for(timeout=10000)
    field = panel(page).locator("input.limit-per-hour")
    field.click()
    field.fill("4")                                                # typed, not yet left
    page.evaluate(f"{PANEL}.dataset.old = '1'")                    # marks the block that is about to be replaced
    assert sf.post(running, {"layer": "bare", "per_run": 7}, path="/api/decider")[0] == 200    # new data arrives
    until(page, f"{PANEL}.dataset.old !== '1' && {PANEL}.querySelector('input.limit-per-run').value === '7'")
    assert panel(page).locator("input.limit-per-hour").input_value() == "4"
    assert page.evaluate("document.activeElement.className") == "limit-per-hour"
    assert stored(bare) == {"version": 1, "per_run": 7}
    page.keyboard.type("0")                                        # goes on typing: 40
    page.keyboard.press("Tab")
    until(page, f"{PANEL}.querySelector('.limit-source[data-limit=\"per_hour\"]').textContent === 'local setting (declared: 12)'")
    assert stored(bare) == {"version": 1, "per_run": 7, "per_hour": 40}


def test_the_panel_on_a_phone(opened, bare):  # noqa: F811
    sf.declare(bare, "auto", may=["resume"], never=["promote"], maxActionsPerRun=3, maxPerHour=12)
    path = bare / "agents" / "settings" / "decider.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": 1, "may": ["land", "resume"], "per_run": 5, "per_hour": 30}))
    page, _running = opened(390, 844)
    open_(page, "/now")
    panel(page).wait_for(timeout=10000)
    page.reload()
    page.wait_for_selector("#conn.conn-live", timeout=10000)
    box = panel(page)
    box.wait_for(timeout=10000)
    kinds = box.locator(".kind-row input")
    assert kinds.count() == 7 and all(kinds.nth(i).is_enabled() for i in range(7))
    assert box.locator('.kind-row[data-kind="land"] input').is_checked()
    assert box.locator('.kind-row[data-kind="land"] .beyond-note').inner_text() == BEYOND
    assert (box.locator("input.limit-per-run").input_value(), box.locator("input.limit-per-hour").input_value()) == ("5", "30")
    assert box.locator(".limits-text").inner_text() == "at most 5 actions per run · 30 per hour"
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    assert page.evaluate(f"{PANEL}.scrollWidth <= {PANEL}.clientWidth")
    box.locator(".standin-scope").scroll_into_view_if_needed()
    shot(page, "standin-scope-phone.png")
    # a limit changed on the phone is saved and shows after a reload
    field = box.locator("input.limit-per-run")
    field.fill("6")
    field.press("Tab")
    until(page, f"{PANEL}.querySelector('.limits-text').textContent.startsWith('at most 6 actions per run')")
    assert stored(bare)["per_run"] == 6
    page.reload()
    page.wait_for_selector("#conn.conn-live", timeout=10000)
    panel(page).wait_for(timeout=10000)
    assert panel(page).locator("input.limit-per-run").input_value() == "6"
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    panel(page).locator(".limit-inputs").scroll_into_view_if_needed()
    shot(page, "standin-limits-saved-phone.png")
