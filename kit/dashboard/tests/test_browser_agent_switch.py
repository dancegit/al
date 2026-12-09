"""Real-browser test of the layer's agent switch: the Models panel's agent row switches the CLI of the
layer's claude-code agents only after a confirmation, and the step page names the agent a step ran on,
telling a step the switch sent to grok (a neutral line) from one that reached grok by the usage-limit
fallback (the warning note).

    uv run --with pytest --with playwright pytest kit/dashboard/tests/test_browser_agent_switch.py

Skipped without Playwright or Chrome (nothing is downloaded). It saves models-agent-switch.png,
step-agent-chosen.png and layer-agent.png to the test's tmp_path, with AL_DASHBOARD_SHOTS=<directory> there too, and to
.al-proof/agent-switch/ when the repository root has a .al-proof folder (a run's worktree)."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

pytest.importorskip("playwright.sync_api")
from test_browser import browser, open_, page, site, until  # noqa: E402,F401 — fixtures; skips without Chrome
from test_agent_switch_model import _chosen_run  # noqa: E402
from test_fallback_model import GROK_NOTE, _run  # noqa: E402

pytestmark = pytest.mark.browser

RUNTIME = Path(__file__).resolve().parents[2] / "runtime"
PROOF = Path(__file__).resolve().parents[3] / ".al-proof"   # the runtime creates it, git-ignored, in a run's worktree
ROW = ".models-panel[data-layer='demo-shop'] .tier-row"
CHOSEN_TEXT = "agent grok (grok), model grok-4.7; the layer's chosen agent (local setting)"


def _shot(page, tmp_path: Path, name: str) -> None:
    text = page.evaluate("document.body.innerText")
    assert str(Path.home()) not in text
    page.screenshot(path=str(tmp_path / name), full_page=False)
    directory = os.environ.get("AL_DASHBOARD_SHOTS")
    if directory:
        Path(directory).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(directory) / name), full_page=False)
        assert (Path(directory) / name).stat().st_size > 0, f"{name} was not written to AL_DASHBOARD_SHOTS"
    if PROOF.is_dir():   # a run's proof folder is collected in full: how this reaches the reviewers
        (PROOF / "agent-switch").mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(PROOF / "agent-switch" / name), full_page=False)
        assert (PROOF / "agent-switch" / name).stat().st_size > 0


def test_the_models_panel_switches_the_agent_after_a_confirm(page, site, tmp_path):
    _running, agents = site
    setting = agents / "settings" / "agent.json"
    open_(page, "/now")
    row = page.locator(f"{ROW}[data-tier='agent']")
    row.wait_for()
    assert row.locator(".current").inner_text() == "claude-code"
    assert row.locator(".source").inner_text() == "default"
    row.locator("select").select_option("grok")
    row.locator("button.apply").click()
    page.wait_for_selector(".start-confirm button.confirm-go")
    assert "agent steps on grok" in page.inner_text(".start-confirm h3")
    assert page.inner_text(".start-confirm button.confirm-go").strip() == "Switch"
    page.click(".start-confirm button.confirm-cancel")
    until(page, "document.getElementById('overlay').hidden")
    assert not setting.exists()
    row.locator("select").select_option("grok")
    row.locator("button.apply").click()
    page.wait_for_selector(".start-confirm button.confirm-go")
    page.click(".start-confirm button.confirm-go")
    until(page, f"[...document.querySelectorAll(\"{ROW}[data-tier='agent'] .current\")]"
                ".some(e => e.textContent === 'grok')")
    assert row.locator(".source").inner_text() == "local setting"
    until(page, f"[...document.querySelectorAll(\"{ROW}[data-tier='heavy'] .grok-model\")]"
                ".some(e => e.textContent === '→ grok-4.7')")
    assert page.locator(f"{ROW}[data-tier='base'] .grok-model").inner_text() == "→ grok-4.7-build-fast"
    assert json.loads(setting.read_text()) == {"agent": "grok", "version": 1}
    note = page.locator(".models-panel[data-layer='demo-shop'] .model-note")
    assert "use grok" in note.inner_text()
    page.locator(".models-panel[data-layer='demo-shop']").scroll_into_view_if_needed()
    _shot(page, tmp_path, "models-agent-switch.png")
    assert (tmp_path / "models-agent-switch.png").stat().st_size > 0


def test_the_step_page_shows_the_chosen_agent_and_no_fallback_note(page, site, tmp_path):
    _running, agents = site
    _run(agents.parent, GROK_NOTE, rid="fa11b0c4")
    open_(page, "/run/demo-shop/fa11b0c4/step/build")
    until(page, "!!document.querySelector('.step-panel .fallback')")
    assert "warn" in page.locator(".step-panel .fallback").get_attribute("class")
    used = page.locator(".step-panel .agent-used")
    assert used.count() == 1 and "chosen" not in used.get_attribute("class")
    _chosen_run(agents.parent, rid="c0ffee02")
    open_(page, "/run/demo-shop/c0ffee02/step/build")
    until(page, "!!document.querySelector('.step-panel .agent-used.chosen')")
    line = page.locator(".step-panel .agent-used.chosen")
    assert line.is_visible() and line.inner_text() == CHOSEN_TEXT
    assert "warn" not in line.get_attribute("class")
    assert line.get_attribute("title") == "chosen by: local setting"
    assert line.evaluate("el => el.children.length") == 0          # text, never markup
    assert page.locator(".step-panel .fallback").count() == 0
    _shot(page, tmp_path, "step-agent-chosen.png")
    assert (tmp_path / "step-agent-chosen.png").stat().st_size > 0


def test_the_layer_page_shows_the_agent(page, site, tmp_path):
    _running, agents = site
    open_(page, "/layer/demo-shop")
    until(page, "!!document.querySelector('.layer-agent')")
    assert page.inner_text(".layer-agent") == "agent claude-code (default)"
    sys.path.insert(0, str(RUNTIME))
    try:
        from adw_modules import models
    finally:
        sys.path.remove(str(RUNTIME))
    models.write_agent(agents.parent, "grok")   # the demo-shop layer that site serves
    open_(page, "/layer/demo-shop")
    until(page, "[...document.querySelectorAll('.layer-agent')].some(e => e.textContent === 'agent grok (local setting)')")
    badge = page.locator(".layer-agent")
    assert badge.inner_text() == "agent grok (local setting)"
    assert badge.evaluate("el => el.children.length") == 0          # text, never markup
    _shot(page, tmp_path, "layer-agent.png")
    assert (tmp_path / "layer-agent.png").stat().st_size > 0
