"""The review video on the promotion card in a real Chrome (promotion_fixtures.add_review_video): the
player loads the video from the promotion's own folder, a chapter link seeks, the scene list shows
each scene's assertions, why a scene is a note and what it was generated from, the commits in no
change are listed, and with the gate on "Mark reviewed" records who watched it. Titles are text,
never markup. Skipped without Playwright or Chrome (nothing is downloaded). With
AL_DASHBOARD_SHOTS=<directory> it saves promotion-review-video.png and
promotion-review-video-reviewed.png there, and a second time under .al-proof/review-video/ when the
repository has a .al-proof folder (a run's proof folder; outside a run nothing is written there).
Everything on the page is synthetic: the mock agent, a temporary application, invented names."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from conftest import start_server, stop_server
from promotion_fixtures import NOT_IN_THE_OUTPUT, add_review_video, build_promotion_site
from test_browser import CHROME, browser, open_, until, playwright_api  # noqa: F401 — fixtures and skips

pytestmark = pytest.mark.browser

PROOF = Path(__file__).resolve().parents[3] / ".al-proof"   # the runtime creates it, git-ignored, in a run's worktree
MARKUP = "<img src=x onerror=alert(1)>"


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
            (PROOF / "review-video").mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(PROOF / "review-video" / name), full_page=True)


@pytest.fixture()
def vpage(browser, tmp_path, request):  # noqa: F811
    """(the page, the site, what add_review_video made). `@pytest.mark.parametrize("vpage", [{...}],
    indirect=True)` passes `required` and `markup` (a chapter and scene title that looks like markup)."""
    options = getattr(request, "param", {})
    site = build_promotion_site(tmp_path / "site")
    made = add_review_video(site, required=bool(options.get("required")))
    if options.get("markup"):
        folder = site["layer"] / made["dir"]
        chapters = json.loads((folder / "chapters.json").read_text())
        chapters["chapters"][0]["title"] = MARKUP
        (folder / "chapters.json").write_text(json.dumps(chapters))
        manifest = json.loads((folder / "manifest.json").read_text())
        manifest["scenes"][0]["title"] = MARKUP
        manifest["scenes"][1]["why"] = MARKUP
        manifest["notes"][0]["subject"] = MARKUP
        (folder / "manifest.json").write_text(json.dumps(manifest))
    running = start_server(["--layer", str(site["layer"])])
    context = browser.new_context(viewport={"width": 1280, "height": 1000})
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("console", lambda msg: errors.append(f"{msg.text} {(msg.location or {}).get('url', '')}")
            if msg.type == "error" else None)
    page.base = running.base  # type: ignore[attr-defined]
    try:
        yield page, site, made
    finally:
        context.close()
        stop_server(running)
    assert not [e for e in errors if "favicon" not in e], errors


def test_player_chapters_and_scene_list(vpage):
    page, site, made = vpage
    open_(page, f"/run/shop/{site['run']}")
    page.wait_for_selector(".review-video-player")
    panel = page.locator(".promotion-card .review-video")
    assert panel.locator("h3").inner_text() == "Review video"
    source = page.get_attribute(".review-video-player", "src")
    assert source == f"/files/shop/artefacts/{site['run']}/review-video/review.webm"
    assert page.get_attribute(".review-video-player", "controls") is not None
    until(page, "document.querySelector('.review-video-player').readyState >= 1")       # the video's metadata loaded
    assert page.evaluate("document.querySelector('.review-video-player').videoWidth") > 0
    chapters = panel.locator(".review-video-chapters .chapter")
    assert chapters.count() == 3
    assert [chapters.nth(i).get_attribute("data-start") for i in range(3)] == ["0", "0.1", "0.2"]
    assert "0:00" in chapters.nth(0).inner_text() and "Add a cart" in chapters.nth(0).inner_text()
    # a chapter link seeks (and then plays on, so the time it sought to is noted when the seek starts)
    assert page.evaluate("document.querySelector('.review-video-player').currentTime") == 0
    page.evaluate("""() => { const v = document.querySelector('.review-video-player');
                             v.addEventListener('seeking', () => { window.__soughtTo = v.currentTime; }); }""")
    chapters.nth(1).click()
    until(page, "window.__soughtTo !== undefined")
    wanted = page.evaluate("Math.min(0.1, document.querySelector('.review-video-player').duration || 0.1)")
    assert abs(page.evaluate("window.__soughtTo") - wanted) <= 0.1
    rows = panel.locator(".review-video-scenes > li")
    assert rows.count() == 3
    cart, search, login = (rows.nth(i).inner_text() for i in range(3))
    assert "✓ recorded" in cart and "Add a cart" in cart and "browser" in cart
    assert "✓ visible .cart" in cart and "✓ text 1 item" in cart
    assert "generated from: spec, hint, tests" in cart and "by: demo-author" in cart
    assert "note" in search and "✓ recorded" not in search and NOT_IN_THE_OUTPUT in search
    assert "terminal → note" in search and "✗ output 3 found" in search
    assert "note" in login and "No visual change." in login and "by:" not in login
    assert rows.nth(0).get_attribute("data-scene") == "0000c001"
    notes = panel.locator("details.review-video-notes")
    assert notes.locator("summary").inner_text() == "2 commits without a change: no visual change"
    notes.locator("summary").click()
    assert "abc1234 Merge the cart" in notes.inner_text() and "def5678 Tidy the imports" in notes.inner_text()
    assert panel.locator(".review-video-mark").inner_text() == "advisory"
    assert panel.locator("button.review-video-reviewed").is_enabled()
    shot(page, "promotion-review-video.png")


@pytest.mark.parametrize("vpage", [{"required": True}], indirect=True)
def test_required_shows_the_gate_and_mark_reviewed_records_who(vpage):
    page, site, made = vpage
    open_(page, f"/run/shop/{site['run']}")
    page.wait_for_selector(".review-video-player")
    mark = ".promotion-card .review-video .review-video-mark"
    assert page.inner_text(mark) == "required: not reviewed yet"
    page.fill(".promotion-by", "Ada Example")
    page.click("button:has-text('Mark reviewed')")
    until(page, f"(document.querySelector({json.dumps(mark)}) || {{}}).textContent === 'reviewed by Ada Example'")
    lines = (site["layer"] / "promotions" / site["run"] / "acceptance.jsonl").read_text().splitlines()
    record = json.loads(lines[-1])
    assert (record["decision"], record["by"], record["video"]) == ("reviewed", "Ada Example", made["sha256"])
    assert page.locator(".promotion-change .badge.ok").count() == 0          # the mark accepted no change
    assert "Ada Example reviewed review-video" in page.inner_text(".promotion-decisions")
    shot(page, "promotion-review-video-reviewed.png")


@pytest.mark.parametrize("vpage", [{"markup": True}], indirect=True)
def test_titles_are_text_never_markup(vpage):
    page, site, _made = vpage
    open_(page, f"/run/shop/{site['run']}")
    page.wait_for_selector(".review-video-player")
    panel = page.locator(".promotion-card .review-video")
    assert MARKUP in panel.locator(".review-video-chapters .chapter").nth(0).inner_text()
    assert MARKUP in panel.locator(".review-video-scenes > li").nth(0).inner_text()
    assert MARKUP in panel.locator(".review-video-scenes > li").nth(1).inner_text()
    panel.locator("details.review-video-notes summary").click()
    assert MARKUP in panel.locator("details.review-video-notes").inner_text()
    assert panel.locator("img").count() == 0 and panel.locator("script").count() == 0
    assert page.evaluate("window.alert.toString().includes('native code')")
