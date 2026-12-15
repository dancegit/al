"""Real-browser test of a tier's model chain (a list of pi models): in the Models panel a person types
several comma-separated ids into a tier's custom field, the panel shows them as `a → b → c`, the local
setting holds the list, and Reset brings the tier back to one id.

    uv run --with pytest --with playwright pytest kit/dashboard/tests/test_browser_model_chain.py

Skipped without Playwright or Chrome (nothing is downloaded). It saves models-chain.png to the test's
tmp_path, with AL_DASHBOARD_SHOTS=<directory> there too, and to .al-proof/model-chain/ when the
repository root has a .al-proof folder (a run's worktree)."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

pytest.importorskip("playwright.sync_api")
from test_browser import browser, open_, page, site, until  # noqa: E402,F401 — fixtures; skips without Chrome

pytestmark = pytest.mark.browser

PROOF = Path(__file__).resolve().parents[3] / ".al-proof"   # the runtime creates it, git-ignored, in a run's worktree
ROW = ".models-panel[data-layer='demo-shop'] .tier-row"
CHAIN = ["openrouter/meta/muse-ember-1.1:free", "inkling2-local/inkling-2-mini", "qwen4-local/qwen4-35b-a3b"]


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
        (PROOF / "model-chain").mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(PROOF / "model-chain" / name), full_page=False)
        assert (PROOF / "model-chain" / name).stat().st_size > 0


def test_the_models_panel_shows_and_edits_a_chain(page, site, tmp_path):
    _running, agents = site
    switch = agents / "settings" / "agent.json"
    switch.parent.mkdir(parents=True, exist_ok=True)
    switch.write_text(json.dumps({"agent": "pi", "version": 1}, indent=2, sort_keys=True) + "\n")
    setting = agents / "settings" / "models.json"
    open_(page, "/now")
    heavy = f"{ROW}[data-tier='heavy']"
    until(page, f"[...document.querySelectorAll(\"{ROW}[data-tier='agent'] .current\")].some(e => e.textContent === 'pi')")
    row = page.locator(heavy)
    row.locator("select").select_option("")
    row.locator("input").fill(",".join(CHAIN))
    row.locator("button.apply").click()
    joined = " → ".join(CHAIN)
    until(page, f"[...document.querySelectorAll(\"{heavy} .current\")].some(e => e.textContent === {json.dumps(joined)})")
    assert json.loads(setting.read_text())["models"]["heavy"] == CHAIN
    row = page.locator(heavy)
    assert row.locator("input").input_value() == ",".join(CHAIN)
    assert row.locator(".source").inner_text() == "local setting"
    page.locator(".models-panel[data-layer='demo-shop']").scroll_into_view_if_needed()
    _shot(page, tmp_path, "models-chain.png")
    assert (tmp_path / "models-chain.png").stat().st_size > 0
    row.locator("button.reset").click()
    until(page, f"[...document.querySelectorAll(\"{heavy} .current\")].some(e => !e.textContent.includes('→'))")
    current = page.locator(f"{heavy} .current").inner_text()
    assert "→" not in current and current
    assert not setting.exists() or "heavy" not in json.loads(setting.read_text())["models"]
