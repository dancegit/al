"""Real-browser test of the settle dialog for a run that made no commits of its own: "Check if it has
landed" says "this run made no commits; settle it as abandoned or superseded?", disables `landed`
and selects `abandoned`. The scenario is settle_fixtures with add_no_commit_runs.

    uv run --with pytest --with playwright pytest kit/dashboard/tests/test_browser_settle_no_commits.py

Skipped without Playwright or Chrome (nothing is downloaded). With AL_DASHBOARD_SHOTS=<directory> the
test saves run-settle-no-commits-1280.png there."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

import dashboard as d
import settle_fixtures as sf
from conftest import start_server, stop_server

pytest.importorskip("playwright.sync_api")
from test_browser import browser, open_, until  # noqa: E402,F401 — fixtures; skips without Chrome
from test_browser_workspace import shot  # noqa: E402

pytestmark = pytest.mark.browser


@pytest.fixture(scope="module")
def scenario_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("settle-no-commits-browser") / "s"
    sf.add_no_commit_runs(sf.build_scenario(root))
    return root


@pytest.fixture()
def scenario(tmp_path: Path, scenario_root: Path, monkeypatch: pytest.MonkeyPatch):
    for name in ("AL_APP_ROOT", "AL_MODEL_SET", "AL_MODELS", "AL_MAX_COST", "AL_DASHBOARD_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    root = tmp_path / "s"
    shutil.copytree(scenario_root, root, symlinks=True)
    running = start_server(["--layer", str(root / "orchard.al")])
    try:
        yield running, root / "orchard.al"
    finally:
        stop_server(running)


def test_settle_dialog_says_no_commits_and_offers_abandoned_or_superseded(scenario, browser):
    running, layer = scenario
    context = browser.new_context(viewport={"width": 1280, "height": 800})
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    page.base = running.base  # type: ignore[attr-defined]
    try:
        open_(page, f"/run/orchard/{sf.NO_COMMITS_REFLOG}")
        page.wait_for_selector(".settle-card")
        page.click(".settle-card button.settle-check-landed")
        page.wait_for_selector(".settle-card .evidence-no-commits")
        assert page.inner_text(".settle-card .evidence-no-commits").strip() == d.NO_COMMITS_WHY
        assert "this run made no commits; settle it as abandoned or superseded?" in page.inner_text(".settle-card")
        options = page.evaluate("""Object.fromEntries([...document.querySelectorAll('.settle-card select.settle-as option')]
            .map((o) => [o.value, o.disabled]))""")
        assert options["landed"] is True
        assert options["superseded"] is False and options["abandoned"] is False
        until(page, "document.querySelector('.settle-card select.settle-as').value === 'abandoned'")
        assert page.inner_text(".settle-card button.settle-go").strip() == "Settle"
        shot(page, "run-settle-no-commits-1280.png")
        assert not (layer / "agents" / sf.NO_COMMITS_REFLOG / d.SETTLEMENT_FILE).exists()   # it only read
    finally:
        context.close()
    assert not [e for e in errors if "favicon" not in e], errors
