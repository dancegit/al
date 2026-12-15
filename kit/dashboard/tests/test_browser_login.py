"""Real-browser test of the optional password login: the dashboard sends a browser without a session to
/login; a wrong password is refused there with no cookie; the right one opens the dashboard (the run
list, the Log out button) with an HttpOnly, SameSite=Strict session cookie; Log out ends it.

    uv run --with pytest --with playwright pytest kit/dashboard/tests/test_browser_login.py

Skipped without Playwright or Chrome (nothing is downloaded). It saves login-page.png and login-runs.png
to the test's tmp_path, with AL_DASHBOARD_SHOTS=<directory> there too, and to .al-proof/login/ when the
repository root has a .al-proof folder (a run's worktree). The password is made at run time."""
from __future__ import annotations

import os
import secrets
from pathlib import Path

import pytest

pytest.importorskip("playwright.sync_api")
from test_browser import browser, until  # noqa: E402,F401 — fixtures; skips without Chrome

import fixtures  # noqa: E402
from conftest import start_server, stop_server  # noqa: E402

pytestmark = pytest.mark.browser

PROOF = Path(__file__).resolve().parents[3] / ".al-proof"   # the runtime creates it, git-ignored, in a run's worktree
SESSION = "al_dashboard_session"


@pytest.fixture()
def login_site(tmp_path: Path, monkeypatch):
    for name in ("AL_DASHBOARD_PASSWORD", "AL_DASHBOARD_PASSWORD_FILE", "AL_DASHBOARD_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    root = tmp_path / "fx"
    fixtures.build(root)
    password = secrets.token_urlsafe(24)
    file = tmp_path / "dashboard.pw"
    file.write_text(password + "\n", encoding="utf-8")
    file.chmod(0o600)
    running = start_server(["--layer", str(root / "demo-shop.al"), "--password-file", str(file)])
    try:
        yield running, password
    finally:
        stop_server(running)


def _shot(page, tmp_path: Path, name: str, password: str) -> None:
    assert password not in page.content()
    assert str(Path.home()) not in page.evaluate("document.body.innerText")
    page.screenshot(path=str(tmp_path / name), full_page=False)
    directory = os.environ.get("AL_DASHBOARD_SHOTS")
    if directory:
        Path(directory).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(directory) / name), full_page=False)
        assert (Path(directory) / name).stat().st_size > 0, f"{name} was not written to AL_DASHBOARD_SHOTS"
    if PROOF.is_dir():   # a run's proof folder is collected in full: how this reaches the reviewers
        (PROOF / "login").mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(PROOF / "login" / name), full_page=False)
        assert (PROOF / "login" / name).stat().st_size > 0


def _session_cookie(context) -> dict | None:
    return next((c for c in context.cookies() if c["name"] == SESSION), None)


def test_log_in_see_the_run_list_log_out(browser, login_site, tmp_path):
    running, password = login_site
    base = running.base
    context = browser.new_context(viewport={"width": 1280, "height": 800})
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    try:
        # 1. no session: the dashboard sends the browser to the login page
        page.goto(base + "/")
        assert page.url.endswith("/login"), page.url
        page.wait_for_selector("#login-password", state="visible")
        _shot(page, tmp_path, "login-page.png", password)

        # 2. a wrong password is refused, no session cookie
        page.fill("#login-password", secrets.token_urlsafe(24))
        page.click("#login-submit")
        page.wait_for_selector("#login-error", state="visible")
        assert page.inner_text("#login-error").strip() == "wrong password"
        assert page.url.endswith("/login")
        assert _session_cookie(context) is None

        # 3. the right one opens the dashboard
        page.fill("#login-password", password)
        page.click("#login-submit")
        page.wait_for_selector("#conn.conn-live", timeout=10000)
        cookie = _session_cookie(context)
        assert cookie is not None and cookie["httpOnly"] is True and cookie["sameSite"] == "Strict"
        page.goto(base + "/#/runs?view=all")   # the list opens on "Needs you"; a1000001 is under all
        page.wait_for_selector("tbody tr[data-key='demo-shop/a1000001']", timeout=10000)
        page.wait_for_selector("#logout-button", state="visible")
        _shot(page, tmp_path, "login-runs.png", password)

        # 4. Log out ends the session
        page.click("#logout-button")
        page.wait_for_url("**/login", timeout=10000)
        assert page.url.endswith("/login")
        assert _session_cookie(context) is None
        assert page.request.get(base + "/api/snapshot").status == 401

        # 5. no unexpected errors; the password is in no console message
        assert not [e for e in errors if "favicon" not in e and "401" not in e], errors
        assert not any(password in e for e in errors)
    finally:
        context.close()
