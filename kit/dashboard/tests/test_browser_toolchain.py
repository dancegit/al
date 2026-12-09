"""The layer page's Toolchain card in a real Chrome (tests/toolchain_fixtures.py): cmd `test` uses host
tool `py`, first not configured; the form sets its directory on this machine (the layer's untracked
agents/settings/toolchain.json) and Reset removes it again. Skipped without Playwright or Chrome (nothing
is downloaded). With AL_DASHBOARD_SHOTS=<directory> it saves toolchain-unset.png (the card before) and
toolchain-set.png (the card with the directory) there, and a second time under .al-proof/toolchain/ when
the repository has a .al-proof folder (a run's proof folder; outside a run nothing is written there).
Everything on the page is synthetic: the directory is the test's temporary directory."""
from __future__ import annotations

import os
import re
import shutil
import tempfile
from pathlib import Path

import pytest

import dashboard as d
import toolchain_fixtures as tf
from conftest import start_server, stop_server
from test_browser import CHROME, browser, open_, until, playwright_api  # noqa: F401 — fixtures and skips

pytestmark = pytest.mark.browser

PROOF = Path(__file__).resolve().parents[3] / ".al-proof"   # the runtime creates it, git-ignored, in a run's worktree
ROW = ".toolchain-panel tr[data-tool='py']"


def personal_path_in(text: str) -> bool:
    """True when text holds the home directory or a path with the user name as a segment or part of one
    (e.g. /home/USER/…, /tmp/pytest-of-USER/…)."""
    user = os.environ.get("USER") or ""
    if str(Path.home()) in text:
        return True
    if not user:
        return False
    word = re.compile(rf"(?:^|[-_.]){re.escape(user)}(?:$|[-_.])")
    return any(word.search(segment)
               for token in text.split() if "/" in token
               for segment in token.split("/"))


def no_personal_paths(page) -> None:
    assert not personal_path_in(page.evaluate("document.body.innerText"))


def shot(page, name: str) -> None:
    directory = os.environ.get("AL_DASHBOARD_SHOTS")
    if directory:
        no_personal_paths(page)
        Path(directory).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(directory) / name), full_page=True)
        if PROOF.is_dir():   # a run's proof folder is collected in full: how these reach the reviewers
            (PROOF / "toolchain").mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(PROOF / "toolchain" / name), full_page=True)


@pytest.fixture()
def tpage(browser, tmp_path):  # noqa: F811
    site = tf.build_toolchain_site(tmp_path / "site")
    running = start_server(["--layer", str(site["layer"])])
    context = browser.new_context(viewport={"width": 1280, "height": 1000})
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("console", lambda msg: errors.append(f"{msg.text} {(msg.location or {}).get('url', '')}")
            if msg.type == "error" else None)
    page.base = running.base  # type: ignore[attr-defined]
    try:
        yield page, site
    finally:
        context.close()
        stop_server(running)
    assert not [e for e in errors if "favicon" not in e], errors


def test_toolchain_card_sets_and_resets_an_entry(tpage, tmp_path):
    page, site = tpage
    setting = site["layer"] / d.TOOLCHAIN_FILE
    tool = Path(tempfile.mkdtemp(prefix="al-tool-", dir="/tmp"))
    try:
        open_(page, f"/layer/{tf.NAME}")
        page.wait_for_selector(ROW)
        card = page.locator(".toolchain-panel")
        assert "Toolchain" in card.inner_text()
        text = page.locator(ROW).inner_text()
        assert "py" in text and "not configured" in text and "test" in text
        assert page.locator(f"{ROW} button.toolchain-reset").count() == 0
        no_personal_paths(page)
        card.scroll_into_view_if_needed()
        shot(page, "toolchain-unset.png")

        apply = page.locator(".toolchain-panel button.toolchain-apply")
        assert apply.is_disabled()
        page.fill(".toolchain-panel input.toolchain-name", "py")
        page.fill(".toolchain-panel input.toolchain-dir", "relative/bin")
        assert apply.is_disabled()                     # a directory of this machine is absolute
        page.fill(".toolchain-panel input.toolchain-dir", str(tool))
        assert apply.is_enabled()
        apply.click()
        until(page, f"""(document.querySelector("{ROW} .toolchain-state") || {{}}).textContent === 'ok'""")
        assert str(tool) in page.locator(ROW).inner_text()
        assert d.read_toolchain_setting(site["layer"]) == {"py": str(tool)}
        no_personal_paths(page)
        page.locator(".toolchain-panel").scroll_into_view_if_needed()
        shot(page, "toolchain-set.png")

        page.click(f"{ROW} button.toolchain-reset")
        until(page, f"""(document.querySelector("{ROW} .toolchain-dir") || {{}}).textContent === 'not configured'""")
        assert not setting.exists()
    finally:
        shutil.rmtree(tool, ignore_errors=True)


def test_personal_path_check_catches_pytest_user_directory(monkeypatch):
    monkeypatch.setenv("USER", "someone")
    assert personal_path_in("py /tmp/pytest-of-someone/pytest-17/popen-gw0/x/tool ok")
    assert personal_path_in("/home/someone/bin")
    assert not personal_path_in("py /tmp/al-tool-ab12cd/ ok agents/settings/toolchain.json")
