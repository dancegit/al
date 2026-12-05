"""Real-browser test of the step page's Bash limit note: a build step whose record carries the limit
its agent ran with says so on its step page, as text.

    uv run --with pytest --with playwright pytest kit/dashboard/tests/test_browser_bash_limit.py

Skipped without Playwright or Chrome (nothing is downloaded). It saves step-bash-limit.png to the
test's tmp_path, with AL_DASHBOARD_SHOTS=<directory> there too, and to .al-proof/bash-limit/ when the
repository root has a .al-proof folder (a run's worktree)."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

pytest.importorskip("playwright.sync_api")
from test_browser import browser, open_, page, site, until  # noqa: E402,F401 — fixtures; skips without Chrome
from test_bash_limit_model import BUILTIN, TEXT, _run  # noqa: E402

pytestmark = pytest.mark.browser

PROOF = Path(__file__).resolve().parents[3] / ".al-proof"   # the runtime creates it, git-ignored, in a run's worktree


def _shot(page, tmp_path: Path, name: str) -> None:
    text = page.evaluate("document.body.innerText")
    assert str(Path.home()) not in text
    page.screenshot(path=str(tmp_path / name), full_page=False)
    directory = os.environ.get("AL_DASHBOARD_SHOTS")
    if directory:
        Path(directory).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(directory) / name), full_page=False)
    if PROOF.is_dir():   # a run's proof folder is collected in full: how this reaches the reviewers
        (PROOF / "bash-limit").mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(PROOF / "bash-limit" / name), full_page=False)


def test_the_step_page_shows_the_bash_limit(page, site, tmp_path):
    _running, agents = site
    _run(agents.parent, BUILTIN, rid="ba5411a2")
    open_(page, "/run/demo-shop/ba5411a2/step/build")
    until(page, "!!document.querySelector('.step-panel .bash-limit')")
    note = page.locator(".step-panel .bash-limit")
    assert note.count() == 1
    assert note.is_visible()
    assert note.inner_text() == TEXT
    assert note.evaluate("el => el.children.length") == 0          # text, never markup
    _shot(page, tmp_path, "step-bash-limit.png")
    assert (tmp_path / "step-bash-limit.png").stat().st_size > 0
