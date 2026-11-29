"""The summaries of a run's documents and steps in a real Chrome (tests/summaries_fixtures.py): the labelled
block above a viewed document with its link to the full text, one line per step under the timeline, the
step panel's summary, the same at a phone's width, the note when there is no summary, and summary text that
is never markup. The summaries shown are cache records the fixtures write in the runtime's format; the
fixture layer has no launcher, so no model is involved.

    uv run --with pytest --with playwright pytest kit/dashboard/tests/test_browser_summaries.py

Skipped without Playwright or Chrome (nothing is downloaded). With AL_DASHBOARD_SHOTS=<directory> it saves
summaries-run-1280.png, summaries-run-390.png, summaries-document-1280.png and summaries-document-390.png
there, and a second time under .al-proof/summaries/ when the repository has a .al-proof folder (a run's
proof folder; outside a run nothing is written there). Everything on the page is synthetic."""
from __future__ import annotations

import os
import urllib.parse
from pathlib import Path

import pytest

import summaries_fixtures as sf

pytest.importorskip("playwright.sync_api")
from test_browser import browser, open_, page, site, until  # noqa: E402,F401 — fixtures; skips without Chrome

pytestmark = pytest.mark.browser

PROOF = Path(__file__).resolve().parents[3] / ".al-proof"   # the runtime creates it, git-ignored, in a run's worktree
RUN_ROUTE = f"/run/{sf.NAME}/{sf.RUN}"
OFF_NOTE = "no summary: this layer was generated before summaries: run `al gen demo-shop`"
INSIDE = ("([sel, width]) => [...document.querySelectorAll(sel)].every((el) => { const r = el.getBoundingClientRect(); "
          "return r.width > 0 && r.left >= 0 && r.right <= width + 0.5; })")


def doc_route(path: str) -> str:
    return f"{RUN_ROUTE}/documents?path=" + urllib.parse.quote(path, safe="")


def shot(page, name: str) -> None:
    directory = os.environ.get("AL_DASHBOARD_SHOTS")
    if directory:
        text = page.evaluate("document.body.innerText")
        assert str(Path.home()) not in text
        Path(directory).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(directory) / name), full_page=True)
        if PROOF.is_dir():   # a run's proof folder is collected in full: how these reach the reviewers
            (PROOF / "summaries").mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(PROOF / "summaries" / name), full_page=True)


@pytest.fixture()
def layer(site) -> Path:
    """The fixture layer with the summaries' run in it (no summary yet)."""
    _running, agents = site
    sf.build_run(agents.parent)
    return agents.parent


@pytest.fixture()
def tab(browser, site):  # noqa: F811
    """tab(width, height): one more page on the same server, as in test_browser_assign.py."""
    running, _agents = site
    pages = []

    def make(width: int = 1280, height: int = 800):
        context = browser.new_context(viewport={"width": width, "height": height})
        made = context.new_page()
        errors: list[str] = []
        made.on("pageerror", lambda exc: errors.append(str(exc)))
        made.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
        made.base = running.base  # type: ignore[attr-defined]
        made.errors = errors  # type: ignore[attr-defined]
        pages.append((context, made))
        return made

    yield make
    for context, made in pages:
        context.close()
        assert not [e for e in made.errors if "favicon" not in e], made.errors


def test_document_has_a_labelled_summary_and_a_link_to_the_full_text(page, layer):  # noqa: F811
    sf.summarise_all(layer)
    open_(page, doc_route(sf.PLAN))
    block = page.locator(".doc-view [data-role='summary'][data-state='ready']")
    block.wait_for()
    assert block.locator(".summary-label").inner_text().strip().lower() == "summary"
    assert page.evaluate("document.querySelector('.summary-label').textContent") == "Summary"
    by = block.locator(".summary-by").inner_text()
    assert sf.MODEL in by and "the full text is the source" in by
    assert block.locator(".summary-lines li").all_inner_texts() == sf.SUMMARY["plan-chore"]
    # above the document, which is all there
    assert page.evaluate("""() => { const s = document.querySelector(".doc-view [data-role='summary']");
        const b = document.querySelector('.doc-view .doc-body');
        return !!(s.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING)
          && s.getBoundingClientRect().bottom <= b.getBoundingClientRect().top; }""")
    assert page.locator(".doc-view .doc-body .md h1").inner_text() == "Chore: round the cart total"
    assert "Round it to the currency's own number of decimals." in page.locator(".doc-view .doc-body").inner_text()
    assert page.locator(".doc-view [data-role='summary-note']").count() == 0
    shot(page, "summaries-document-1280.png")
    # the link brings the full text into view
    page.set_viewport_size({"width": 1280, "height": 260})
    page.evaluate("window.scrollTo(0, 0)")
    link = block.locator("[data-role='summary-full']")
    assert "full text" in link.inner_text()
    link.click()
    until(page, "(() => { const r = document.querySelector('.doc-view .doc-body').getBoundingClientRect(); "
                "return r.top >= 0 && r.top < 200; })()")
    assert sf.PLAN in urllib.parse.unquote(page.url)                    # still the same document
    # another document of the run has its own summary
    page.set_viewport_size({"width": 1280, "height": 800})
    open_(page, doc_route(sf.PR))
    until(page, "document.querySelector(\".doc-view [data-role='summary'] .summary-lines li\")?.textContent === "
                + repr(sf.SUMMARY["ship"][0]))


def test_timeline_has_one_line_per_step(page, layer):  # noqa: F811
    sf.summarise_all(layer)
    open_(page, RUN_ROUTE)
    page.wait_for_selector("[data-role='timeline-lines'] li[data-step]")
    until(page, f"document.querySelectorAll(\"[data-role='timeline-lines'] li[data-state='ready']\").length === {len(sf.RAN)}")
    items = page.locator("[data-role='timeline-lines'] li[data-step]")
    assert items.evaluate_all("els => els.map(e => e.dataset.step)") == sf.RAN          # the steps that ran, in order
    assert items.locator(".tl-line-step").all_inner_texts() == sf.RAN
    assert items.locator(".tl-line-text").all_inner_texts() == [sf.LINES[step] for step in sf.RAN]
    # under the bars and above the totals, in the Timeline card
    assert page.evaluate("""() => { const card = document.querySelector("[data-role='timeline-lines']").closest('.card');
        const y = (sel) => card.querySelector(sel).getBoundingClientRect();
        return card.querySelector('h2').textContent === 'Timeline' && y('.tl-wrap').bottom <= y('.tl-lines').top
          && y('.tl-lines').bottom <= y('.totals').top; }""")
    assert page.locator(".tl-summaries [data-role='summary-note']").count() == 0
    shot(page, "summaries-run-1280.png")
    # the step's name opens the step, whose panel shows the step's summary
    page.locator("[data-role='timeline-lines'] li[data-step='plan-chore'] a.tl-line-step").click()
    block = page.locator(".step-panel [data-role='summary'][data-state='ready']")
    block.wait_for()
    assert page.locator(".step-panel .step-head h3").inner_text() == "plan-chore"
    assert block.locator(".summary-lines li").all_inner_texts() == sf.SUMMARY["plan-chore"]
    assert sf.MODEL in block.locator(".summary-by").inner_text()
    block.locator("[data-role='summary-full']").click()                                  # its artefact is a document
    page.locator(".doc-view .doc-body .md h1").wait_for()
    assert sf.PLAN in urllib.parse.unquote(page.url)
    # a check's summary is of its last log, which is no listed document: the link stays on the step
    open_(page, f"{RUN_ROUTE}/step/test")
    block = page.locator(".step-panel [data-role='summary'][data-state='ready']")
    block.wait_for()
    assert block.locator(".summary-lines li").first.inner_text() == sf.LINES["test"]
    assert block.locator("[data-role='summary-full']").inner_text() == "full log below"
    block.locator("[data-role='summary-full']").click()
    assert "/step/test" in page.url


def test_phone_width_keeps_summaries_and_lines_inside_the_screen(tab, layer):
    sf.summarise_all(layer)
    long = ("A deliberately long line without a useful break: " + "pneumonoultramicroscopic" * 6 + " and "
            + "https://example.invalid/" + "a" * 120)
    sf.write_summary(layer, sf.RUN, sf.ARTEFACTS["build"], long, [long, "A short second sentence."])
    phone = tab(390, 844)
    open_(phone, RUN_ROUTE)
    until(phone, f"document.querySelectorAll(\"[data-role='timeline-lines'] li[data-state='ready']\").length === {len(sf.RAN)}")
    assert phone.evaluate(INSIDE, [".tl-lines li", 390]) and phone.evaluate(INSIDE, [".tl-lines li > *", 390])
    assert phone.locator(".tl-lines li").count() == len(sf.RAN)
    # the step name is on its own line above its sentence
    assert phone.evaluate("""() => [...document.querySelectorAll('.tl-lines li')].every((li) =>
        li.querySelector('.tl-line-step').getBoundingClientRect().bottom <= li.querySelector('.tl-line-text').getBoundingClientRect().top + 0.5)""")
    assert phone.evaluate("document.documentElement.scrollWidth <= 390")
    shot(phone, "summaries-run-390.png")
    open_(phone, f"{RUN_ROUTE}/step/build")
    phone.locator(".step-panel [data-role='summary'][data-state='ready']").wait_for()
    assert phone.evaluate(INSIDE, [".summary", 390]) and phone.evaluate(INSIDE, [".summary-lines li", 390])
    open_(phone, doc_route(sf.PLAN))
    phone.locator(".doc-view [data-role='summary'][data-state='ready']").wait_for()
    assert phone.evaluate(INSIDE, [".summary", 390]) and phone.evaluate(INSIDE, [".summary *", 390])
    assert phone.locator(".doc-view .summary-lines li").count() == len(sf.SUMMARY["plan-chore"])
    shot(phone, "summaries-document-390.png")
    # and at the desktop's width the name and the sentence share a line
    wide = tab(1280, 800)
    open_(wide, RUN_ROUTE)
    wide.wait_for_selector("[data-role='timeline-lines'] li[data-state='ready']")
    assert wide.evaluate("""() => { const li = document.querySelector(".tl-lines li[data-step='lint']");
        return Math.abs(li.querySelector('.tl-line-step').getBoundingClientRect().top - li.querySelector('.tl-line-text').getBoundingClientRect().top) < 6; }""")
    assert wide.evaluate(INSIDE, [".tl-lines li", 1280])


def test_without_a_summary_the_document_shows_with_a_note(page, layer):  # noqa: F811
    open_(page, doc_route(sf.PLAN))
    note = page.locator(".doc-view [data-role='summary-note']")
    note.wait_for()
    assert note.inner_text() == OFF_NOTE and note.inner_text().startswith("no summary:")
    assert page.locator(".doc-view .doc-body .md h1").inner_text() == "Chore: round the cart total"      # the full text
    assert "Round it to the currency's own number of decimals." in page.locator(".doc-view .doc-body").inner_text()
    assert page.locator("[data-state='ready']").count() == 0 and page.locator("[data-role='summary']").count() == 0
    assert page.evaluate("""() => { const n = document.querySelector(".doc-view [data-role='summary-note']");
        return n.getBoundingClientRect().bottom <= document.querySelector('.doc-view .doc-body').getBoundingClientRect().top; }""")
    # the run page: every step has its line, none has a sentence, and one note says why
    open_(page, RUN_ROUTE)
    page.wait_for_selector(".tl-summaries [data-role='summary-note']")
    assert page.locator(".tl-summaries [data-role='summary-note']").all_inner_texts() == [OFF_NOTE]
    assert page.locator("[data-role='timeline-lines'] li[data-step]").count() == len(sf.RAN)
    assert set(page.locator("[data-role='timeline-lines'] .tl-line-text").all_inner_texts()) == {"—"}
    open_(page, f"{RUN_ROUTE}/step/build")
    page.locator(".step-panel [data-role='summary-note']").wait_for()
    assert page.locator(".step-panel [data-role='summary-note']").inner_text() == OFF_NOTE
    assert page.locator("[data-state='ready']").count() == 0
    assert page.errors == []
    # a run of the same layer from before this feature is shown as it was, with the same small note
    open_(page, "/run/demo-shop/a1000002/documents?path=" + urllib.parse.quote("agents/a1000002/PR.md", safe=""))
    page.locator(".doc-view [data-role='summary-note']").wait_for()
    assert page.locator(".doc-view .doc-body").inner_text().strip() != ""
    assert page.errors == []


def test_summary_text_is_never_markup(page, layer):  # noqa: F811
    hostile_line = "<b>bold</b> <script>window.__pwned = 1</script> <img src=x onerror=\"window.__pwned = 2\">"
    hostile = [hostile_line, "<a href=\"javascript:window.__pwned = 3\">click</a>", "&lt;i&gt; stays as written"]
    sf.write_summary(layer, sf.RUN, sf.PLAN, hostile_line, hostile, model="<i>model</i>")
    open_(page, doc_route(sf.PLAN))
    block = page.locator(".doc-view [data-role='summary'][data-state='ready']")
    block.wait_for()
    assert page.evaluate("[...document.querySelectorAll('.doc-view .summary-lines li')].map((li) => li.textContent)") == hostile
    assert "<i>model</i>" in block.locator(".summary-by").inner_text()
    assert page.evaluate("document.querySelectorAll('.summary b, .summary script, .summary img, .summary i, "
                         ".summary-lines a').length") == 0
    open_(page, RUN_ROUTE)
    until(page, "document.querySelector(\"[data-role='timeline-lines'] li[data-step='plan-chore'][data-state='ready']\") !== null")
    line = page.locator("[data-role='timeline-lines'] li[data-step='plan-chore'] .tl-line-text")
    assert line.evaluate("el => el.textContent") == hostile_line and line.evaluate("el => el.children.length") == 0
    open_(page, f"{RUN_ROUTE}/step/plan-chore")
    page.locator(".step-panel [data-role='summary'][data-state='ready']").wait_for()
    assert page.evaluate("document.querySelectorAll('.step-panel .summary b, .step-panel .summary script, "
                         ".step-panel .summary img').length") == 0
    assert page.evaluate("window.__pwned") is None
    assert page.errors == []
