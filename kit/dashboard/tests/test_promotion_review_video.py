"""The review video on the promotion card (HTTP, no browser): the run detail's `promotion.review_video`
(the video, its chapters, each scene with its assertions and what it was generated from, the commits
in no change, the reviewed mark), the video served with ranges from the promotion's own folder only,
path traversal and a hostile manifest refused, and "Mark reviewed" recorded through the layer's own
adws/promote.py behind the guard of every write."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from conftest import stop_server
from promotion_fixtures import NOT_IN_THE_OUTPUT, add_review_video, build_promotion_site
from test_promotion import headers, lines, post, serve, site  # noqa: F401 — `site` is a fixture


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return build_promotion_site(tmp_path_factory.mktemp("review-video"))


def card(site_, *flags: str) -> dict:
    running = serve(site_, *flags)
    try:
        return running.json(f"/api/run?layer=shop&run={site_['run']}")
    finally:
        stop_server(running)


def manifest_path(site_) -> Path:
    return site_["layer"] / "artefacts" / site_["run"] / "review-video" / "manifest.json"


def reviewed_body(**extra) -> dict:
    return {"layer": "shop", "action": "decide", "from": "sprint", "to": "main", "decision": "reviewed", "changes": [],
            "by": "Ada Example", **extra}


def test_card_has_the_video_chapters_scenes_and_notes(site):  # noqa: F811
    made = add_review_video(site)
    detail = card(site)
    video = detail["promotion"]["review_video"]
    assert video["video"] == f"artefacts/{site['run']}/review-video/review.webm" and video["sha256"] == made["sha256"]
    assert (video["status"], video["required"], video["reviewed"], video["refused"]) == ("passed", False, None, "")
    assert [(c["start"], c["title"], c["kind"]) for c in video["chapters"]] == [
        (0, "Add a cart", "browser"), (0.1, "Add search", "note"), (0.2, "Add login", "note")]
    cart, search, login = video["scenes"]
    assert (cart["name"], cart["kind"], cart["wanted"], cart["status"], cart["why"], cart["author"]) == (
        "0000c001", "browser", "browser", "recorded", "", "agent")
    assert cart["assertions"] == [{"that": "visible", "value": ".cart", "ok": True},
                                  {"that": "text", "value": "1 item", "ok": True}]
    # sources: what kind each is and a relative path, never the text of a hint or a checksum
    assert cart["sources"] == [{"what": "spec", "path": "specs/plan-0000c001.md"}, {"what": "hint", "path": ""},
                               {"what": "tests", "path": "tests/e2e/cart.spec.js"}, {"what": "diff", "path": "cart.py"}]
    assert (search["status"], search["kind"], search["wanted"], search["why"]) == ("note", "note", "terminal", NOT_IN_THE_OUTPUT)
    assert search["assertions"][1] == {"that": "output", "value": "3 found", "ok": False}
    assert (login["status"], login["wanted"], login["why"], login["author"]) == ("note", "note", "", "none")
    assert video["notes"] == [{"commit": "abc1234", "subject": "Merge the cart", "note": "no visual change"},
                              {"commit": "def5678", "subject": "Tidy the imports", "note": "no visual change"}]
    assert video["notes_total"] == 2
    node = next(n for n in detail["graph"]["nodes"] if n["step"] == "review-video")
    assert (node["type"], node["sub"]) == ("promote", "review video")
    assert str(site["root"]) not in json.dumps(video)


def test_without_a_review_video_the_card_is_as_before(site):  # noqa: F811
    detail = card(site)
    assert "review_video" not in detail["promotion"]
    assert not any(n["step"] == "review-video" for n in detail["graph"]["nodes"])
    # a step that could not build one (no bin/al, a sandbox): the card says why, and has no player
    state_path = site["layer"] / "agents" / site["run"] / "state.json"
    state = json.loads(state_path.read_text())
    state["promotion"]["review_video"] = {"required": True, "status": "unavailable", "video": "",
                                          "why": "this layer has no bin/al: run al gen"}
    state_path.write_text(json.dumps(state))
    video = card(site)["promotion"]["review_video"]
    assert (video["status"], video["video"], video["required"]) == ("unavailable", "", True)
    assert video["why"] == "this layer has no bin/al: run al gen" and video["scenes"] == [] and video["chapters"] == []


def test_video_is_served_with_ranges_from_the_promotion_s_folder(site):  # noqa: F811
    made = add_review_video(site)
    size = (site["layer"] / made["file"]).stat().st_size
    running = serve(site)
    try:
        status, head, body = running.get(f"/files/shop/{made['file']}")
        assert status == 200 and head["content-type"] == "video/webm" and len(body) == size
        assert head["accept-ranges"] == "bytes"
        status, head, part = running.get(f"/files/shop/{made['file']}", {"Range": "bytes=0-99"})
        assert status == 206 and head["content-range"] == f"bytes 0-99/{size}" and part == body[:100]
        status, head, _ = running.get(f"/files/shop/{made['dir']}/manifest.json")
        assert status == 200 and head["content-type"].startswith("application/json")
    finally:
        stop_server(running)


def test_path_traversal_is_refused(site, tmp_path):  # noqa: F811
    made = add_review_video(site)
    secret = tmp_path / "secret.mp4"
    secret.write_bytes(b"not for the page")
    os.symlink(secret, site["layer"] / made["dir"] / "leak.mp4")
    ir_text = (site["layer"] / "agentic-layer.json").read_bytes()
    base = f"/files/shop/{made['dir']}"
    running = serve(site)
    try:
        for path in (f"{base}/../../../agentic-layer.json", f"{base}/%2e%2e/%2e%2e/%2e%2e/agentic-layer.json",
                     f"{base}/..%2f..%2f..%2fagentic-layer.json", f"{base}//etc/passwd", f"{base}/..\\..\\..\\agentic-layer.json",
                     f"{base}/%5c..%5c..%5cagentic-layer.json", f"{base}/leak.mp4", "/files/shop//etc/passwd",
                     f"{base}/review.webm%00.md"):
            status, _head, body = running.get(path)
            assert status in (400, 403, 404), (path, status)
            assert b"not for the page" not in body and body != ir_text and b"root:" not in body, path
    finally:
        stop_server(running)


@pytest.mark.parametrize("name", ["../pack/index.html", "/etc/passwd", "sub/dir.mp4", "x.html", "leak.mp4"])
def test_a_manifest_naming_a_file_outside_the_folder_gives_no_player(site, tmp_path, name):  # noqa: F811
    made = add_review_video(site)
    folder = site["layer"] / made["dir"]
    (folder / "sub").mkdir()
    (folder / "sub" / "dir.mp4").write_bytes(b"x")
    (folder / "x.html").write_text("<script>alert(1)</script>")
    secret = tmp_path / "secret.mp4"
    secret.write_bytes(b"not for the page")
    os.symlink(secret, folder / "leak.mp4")
    data = json.loads(manifest_path(site).read_text())
    data["video"]["file"] = name
    data["scenes"][0]["sources"] = [{"what": "spec", "path": "/etc/passwd"}, {"what": "document", "path": "../../x.md"},
                                    {"what": "tests", "paths": ["tests/a.py", "../b.py", "/c.py"]}]
    manifest_path(site).write_text(json.dumps(data))
    video = card(site)["promotion"]["review_video"]
    assert video["video"] == "" and video["refused"] == "the manifest names a file outside the promotion's folder"
    assert video["status"] == "missing"
    assert video["scenes"][0]["sources"] == [{"what": "tests", "path": "tests/a.py"}]     # the others are dropped
    # a manifest that is not JSON: no player, no scenes
    manifest_path(site).write_text("{ not json")
    broken = card(site)["promotion"]["review_video"]
    assert (broken["status"], broken["video"], broken["scenes"]) == ("missing", "", [])


def test_mark_reviewed_goes_through_the_layer_script(site):  # noqa: F811
    made = add_review_video(site, required=True)
    before = card(site)["promotion"]["review_video"]
    assert before["required"] is True and before["reviewed"] is None
    running = serve(site)
    try:
        status, data = post(running, reviewed_body())
        assert status == 200, data
        assert data["status"] == "recorded" and data["promotion"] == site["run"]
        detail = running.json(f"/api/run?layer=shop&run={site['run']}")
    finally:
        stop_server(running)
    record = lines(site)[-1]
    assert (record["decision"], record["by"], record["kind"], record["scope"]) == ("reviewed", "Ada Example", "human",
                                                                                 ["review-video"])
    assert record["video"] == made["sha256"]                               # the mark is for exactly this file
    promotion = detail["promotion"]
    assert promotion["review_video"]["reviewed"] == {"by": "Ada Example", "at": record["at"]}
    assert all(c["status"] == "open" for c in promotion["changes"])        # the mark decides no change
    # a new recording: the mark was for the other file
    (site["layer"] / made["file"]).write_bytes(b"another recording")
    data = json.loads(manifest_path(site).read_text())
    data["video"]["sha256"] = "c" * 64
    manifest_path(site).write_text(json.dumps(data))
    assert card(site)["promotion"]["review_video"]["reviewed"] is None


REFUSALS = [
    ("with a change id", [], lambda r: post(r, reviewed_body(changes=["0000c001"])), 400),
    ("with then", [], lambda r: post(r, reviewed_body(then="revert")), 400),
    ("by with a newline", [], lambda r: post(r, reviewed_body(by="Ada\nExample")), 400),
    ("wrong origin", [], lambda r: post(r, reviewed_body(), Origin="http://evil.example"), 403),
    ("token in the query string", ["--token", "t0k"], lambda r: post(r, reviewed_body(), path="/api/promotion?token=t0k"), 401),
    ("--read-only", ["--read-only"], lambda r: post(r, reviewed_body()), 403),
]


@pytest.mark.parametrize("why, flags, call, code", REFUSALS, ids=[r[0] for r in REFUSALS])
def test_reviewed_refusals(site, why, flags, call, code):  # noqa: F811
    add_review_video(site, required=True)
    before = lines(site)
    running = serve(site, *flags)
    try:
        status, data = call(running)
    finally:
        stop_server(running)
    assert status == code, (why, data)
    assert lines(site) == before, why
    if why in ("with a change id", "with then"):
        assert data["error"] == "reviewed is for the review video: no changes, no then"
    assert card(site)["promotion"]["review_video"]["reviewed"] is None


def test_reviewed_without_a_video_is_refused_by_the_layer(site):  # noqa: F811
    running = serve(site)
    try:
        status, data = post(running, reviewed_body())
    finally:
        stop_server(running)
    assert status == 400 and "there is no review video to mark" in data["error"], data
    assert lines(site) == []
