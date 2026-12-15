"""The review video of a promotion (adw_modules/reviewvideo.py and the `review-video` step of
promotion.py): present only when the layer declares (demo …), linked from the summary, the approval
item, the sign-off and the record; advisory by default; with reviewVideo "required" the promotion
waits until a person marks the current video reviewed.

The recorder is replaced: a fake `bin/al` (a shell script in the layer) writes a manifest and a few
bytes as review.mp4 into artefacts/<id>/review-video/ and records its arguments. No ffmpeg, no
browser, no model, no network."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
from pathlib import Path

import pytest

from adw_modules import ir, promotion, registry, reviewvideo
from promotion_fixtures import SPRINT, decide, deliver, events_of, git, open_id, promote, refs, sprint_layer, state_of
from fake_exec import write_executable

DEMO = {"require": False, "fixture": "", "start": "", "url": "", "readyTimeout": 60, "viewport": [1280, 720],
        "steps": ["navigate", "click", "drag", "type", "key", "wait-for", "pause", "run"],
        "assertions": ["visible", "text", "exit", "output"], "programs": [], "maxScenes": 12, "focus": [],
        "rules": [{"kind": "note", "paths": [], "classes": [], "hint": ""}], "scenes": []}
NOT_ON_THE_PAGE = "assertion failed: (text \"Cart\") is not on the page"
CHAPTERS_MD = ("# Review video: chapters\n\n| # | Start | Chapter | Kind | Source | Assertions |\n|---|---|---|---|---|---|\n"
               "| 1 | 0:00 | Add a cart | browser | run a1000001 | 2/2 |\n| 2 | 0:12 | Add search | note | pr 7 | – |\n\n"
               "## No visual change\n\n- `abc1234` Merge the cart\n- `def5678` Tidy\n")


def manifest(content: bytes | None = b"video-one", status: str = "passed", degraded: bool = False) -> dict:
    """What `al demo` writes (version 2): two recorded scenes; with `degraded` a third the recipe wanted
    recorded, whose assertion failed and which is a note in the video with the reason."""
    def scene(name: str, kind: str, title: str, **more) -> dict:
        return {"name": name, "by": "run", "ref": name, "title": title, "kind": kind, "wanted": kind, "status": "recorded",
                "why": "", "assertions": [], "author": {"by": "agent", "attempts": 1, "model": "m"}, **more}

    scenes = [scene("a1000001", "browser", "Add a cart", assertions=[{"that": "visible", "value": ".cart", "ok": True}]),
              scene("a1000002", "terminal", "Add search", assertions=[{"that": "exit", "value": 0, "ok": True}])]
    if degraded:
        scenes.append(scene("a1000003", "note", "Show the total", wanted="browser", status="note", why=NOT_ON_THE_PAGE,
                            assertions=[{"that": "text", "value": "Cart", "ok": False}]))
    video = None if content is None else {"file": "review.mp4", "sha256": hashlib.sha256(content).hexdigest(),
                                          "bytes": len(content), "seconds": 15.25, "frames": 229, "width": 1280,
                                          "height": 720}
    return {"version": 2, "status": status, "video": video, "title_seconds": 3.0, "scenes": scenes,
            "chapters": "chapters.json",
            "notes": [{"commit": "abc1234", "subject": "Merge the cart", "note": "no visual change"},
                      {"commit": "def5678", "subject": "Tidy", "note": "no visual change"}]}


def write_video(layer: Path, pid: str, content: bytes | None = b"video-one", status: str = "passed",
                degraded: bool = False) -> str:
    """What `al demo … --promotion ID` leaves in the promotion's folder; the video's sha256."""
    folder = layer / "artefacts" / pid / "review-video"
    folder.mkdir(parents=True, exist_ok=True)
    data = manifest(content, status, degraded)
    (folder / "manifest.json").write_text(json.dumps(data, indent=2, sort_keys=True))
    (folder / "chapters.md").write_text(CHAPTERS_MD)
    if content is None:
        (folder / "review.mp4").unlink(missing_ok=True)
    else:
        (folder / "review.mp4").write_bytes(content)
    return data["video"]["sha256"] if data["video"] else ""


def fake_al(layer: Path, content: bytes | None = b"video-one", status: str = "passed", code: int = 0,
            degraded: bool = False) -> Path:
    """LAYER/bin/al as a shell script: appends its arguments to LAYER/fake-al.argv, writes the files of
    `write_video` into artefacts/<the --promotion id>/review-video/ and exits `code`."""
    tool = layer / "bin" / "al"
    tool.parent.mkdir(exist_ok=True)
    payload = layer / "fake-al"
    payload.mkdir(exist_ok=True)
    (payload / "manifest.json").write_text(json.dumps(manifest(content, status, degraded), indent=2, sort_keys=True))
    (payload / "chapters.md").write_text(CHAPTERS_MD)
    if content is not None:
        (payload / "review.mp4").write_bytes(content)
    write_executable(tool, f"""#!/bin/sh
printf '%s\\n' "$*" >> "{layer}/fake-al.argv"
id=""; previous=""
for a in "$@"; do
  [ "$previous" = "--promotion" ] && id="$a"
  previous="$a"
done
target="{layer}/artefacts/$id/review-video"
mkdir -p "$target"
cp "{payload}"/* "$target"/
{'echo "al demo: a scene failed" >&2' if code else ''}
exit {code}
""")
    return tool


def video_layer(make_layer, app_repo: Path, need: str = "advisory") -> Path:
    layer = sprint_layer(make_layer, app_repo, promotion={"reviewVideo": need},
                         extra={"demo": {**DEMO, "require": need == "required"}})
    deliver(layer, app_repo, "a1000001", {"cart.py": "CART = 1\n"}, prompt="Add a cart", criteria=["The cart holds items"])
    return layer


def status_json(layer: Path) -> dict:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        assert promotion.main(layer, ["status", "sprint", "main", "--json"]) == 0
    return json.loads(out.getvalue().strip().splitlines()[-1])


def test_without_a_demo_the_steps_are_as_before(make_layer, app_repo):
    layer = sprint_layer(make_layer, app_repo)
    promo = ir.load(layer).ir["promotions"][0]
    before = ["open", "checks", "pack", "request", "approval", "version", "merge", "tag", "close"]
    assert promotion.promotion_steps(promo) == before
    with_video = promotion.promotion_steps({**promo, "reviewVideo": "advisory"})
    assert with_video == ["open", "checks", "review-video", "pack", "request", "approval", "version", "merge", "tag", "close"]
    no_checks = promotion.promotion_steps({**promo, "reviewVideo": "required", "requires": ["acceptance"]})
    assert no_checks[:3] == ["open", "review-video", "pack"]
    assert registry.PROMOTION_STEPS == promotion.STEPS
    for variant in (promo, {**promo, "reviewVideo": "advisory"}, {**promo, "reviewVideo": "required", "requires": []}):
        assert registry.promotion_steps(variant) == promotion.promotion_steps(variant)
    assert "reviewed" in promotion.DECISIONS
    # a promotion of a layer without a demo runs exactly its old steps
    deliver(layer, app_repo, "a1000001", {"cart.py": "CART = 1\n"}, prompt="Add a cart", criteria=["The cart holds items"])
    code, out = promote(layer, "sprint", "main")
    assert code == 75 and "review video" not in out, out
    pid = open_id(layer)
    assert [s["name"] for s in state_of(layer, pid)["steps"]] == before[:5]     # up to the approval it waits at
    assert "review_video" not in state_of(layer, pid)["promotion"]
    assert "## Review video" not in (layer / "artefacts" / pid / "pack" / "summary.md").read_text()
    assert "review_video" not in promotion._status_words(ir.load(layer), promo, pid)


def test_the_video_is_linked_from_the_summary_the_approval_item_and_the_record(make_layer, app_repo):
    layer = video_layer(make_layer, app_repo)
    fake_al(layer)
    sha = hashlib.sha256(b"video-one").hexdigest()
    code, out = promote(layer, "sprint", "main")
    assert code == 75, out
    pid = open_id(layer)
    path = f"artefacts/{pid}/review-video/review.mp4"
    assert f"review video: {path} (2 scenes recorded, 0 notes, 15.2 s; 2 commits without a change)" in out, out
    state = state_of(layer, pid)
    video = state["promotion"]["review_video"]
    assert (video["status"], video["video"], video["sha256"], video["required"]) == ("passed", path, sha, False)
    assert video["seconds"] == 15.2 and video["scenes"] == 2 and video["notes"] == 2
    assert [s["name"] for s in state["steps"]][:4] == ["open", "checks", "review-video", "pack"]
    assert next(s for s in state["steps"] if s["name"] == "review-video")["status"] == "passed"
    for name in ("pack/summary.md",):
        text = (layer / "artefacts" / pid / name).read_text()
        assert "## Review video" in text and f"`{path}`" in text and "Advisory." in text
        assert "| # | Start | Chapter | Kind | Source | Assertions |" in text
        assert "| 1 | 0:00 | Add a cart | browser | run a1000001 | 2/2 |" in text
        assert f"- 2 commits without a change: no visual change (listed in `artefacts/{pid}/review-video/chapters.md`)" in text
        assert f"sha256 `{sha[:12]}`" in text
    approval = (layer / "promotions" / pid / "approval.md").read_text()
    assert "## Review video" in approval and path in approval and "Advisory" in approval
    assert "| 2 | 0:12 | Add search | note | pr 7 | – |" in approval
    listed = {a["path"]: a for a in state["artefacts"] if a.get("step") == "review-video"}
    assert set(listed) == {path, f"artefacts/{pid}/review-video/chapters.md", f"artefacts/{pid}/review-video/manifest.json"}
    assert listed[path]["type"] == "video" and listed[path]["sha256"] == sha and listed[path]["id"] == "review-video"
    event = next(e for e in events_of(layer, pid) if e["type"] == "promotion.review-video")
    assert (event["status"], event["required"], event["scenes"], event["seconds"]) == ("passed", False, 2, 15.2)
    code, out = decide(layer, "sprint", "main", "approve", "--by", "Ada Example")
    assert code == 0 and "ready: run `al promote LAYER sprint main` to continue" in out, out
    code, out = promote(layer, "sprint", "main")
    assert code == 0, out
    record = json.loads((layer / "promotions" / pid / "promotion.json").read_text())
    assert record["review_video"] == {"video": path, "sha256": sha, "status": "passed", "required": False,
                                      "reviewed": None}
    sign_off = (layer / "promotions" / pid / "sign-off.md").read_text()
    assert "## Review video" in sign_off and path in sign_off and "- not reviewed" in sign_off


@pytest.mark.parametrize("tool", ["a scene is a note", "absent"])
def test_advisory_is_the_default_and_never_blocks(make_layer, app_repo, tool):
    layer = video_layer(make_layer, app_repo)
    if tool == "a scene is a note":
        fake_al(layer, degraded=True)
    code, out = promote(layer, "sprint", "main")
    assert code == 75, out
    pid = open_id(layer)
    path = f"artefacts/{pid}/review-video/review.mp4"
    if tool == "a scene is a note":
        assert f"review video: {path} (2 scenes recorded, 1 note, 15.2 s; 2 commits without a change)" in out, out
        assert f"shown as a note, not recorded: a1000003 — {NOT_ON_THE_PAGE}" in out, out
    else:
        assert "review video: not built — this layer has no bin/al: run al gen" in out, out
    assert "the promotion requires a reviewed video" not in out
    state = state_of(layer, pid)
    assert next(s for s in state["steps"] if s["name"] == "review-video")["status"] == "passed"
    video = state["promotion"]["review_video"]
    summary = (layer / "artefacts" / pid / "pack" / "summary.md").read_text()
    assert "## Review video" in summary and "Advisory." in summary
    if tool == "a scene is a note":
        assert (video["status"], video["scenes"], video["note_scenes"]) == ("passed", 2, 1)
        assert video["degraded"] == [{"name": "a1000003", "why": NOT_ON_THE_PAGE}] and "failed" not in video
        assert f"Shown as a note, not recorded: `a1000003` — {NOT_ON_THE_PAGE}." in summary
        assert "2 scenes recorded, 1 note" in summary and "Not built" not in summary
    else:
        assert video["status"] == "unavailable" and "Not built: " in summary
    assert "waiting: 1 human approval missing; 1 change undecided" in out      # the video is not part of the wait
    code, out = decide(layer, "sprint", "main", "approve", "--by", "Ada Example")
    assert code == 0 and "ready: run `al promote LAYER sprint main` to continue" in out, out
    code, out = promote(layer, "sprint", "main")
    assert code == 0, out
    assert git(app_repo, "show", "refs/heads/main:cart.py") == "CART = 1"


def test_required_blocks_until_a_person_marks_it_reviewed(make_layer, app_repo):
    layer = video_layer(make_layer, app_repo, "required")
    fake_al(layer)
    sha = hashlib.sha256(b"video-one").hexdigest()
    main_before = git(app_repo, "rev-parse", "refs/heads/main")
    code, out = promote(layer, "sprint", "main")
    assert code == 75, out
    pid = open_id(layer)
    path = f"artefacts/{pid}/review-video/review.mp4"
    assert "waiting: 1 human approval missing; 1 change undecided; review video not marked reviewed" in out, out
    assert f"review: al decide LAYER sprint main reviewed --by NAME   (after watching {path})" in out
    summary = (layer / "artefacts" / pid / "pack" / "summary.md").read_text()
    assert ("Required: the promotion merges only after a person marks it reviewed "
            "(`al decide LAYER sprint main reviewed --by NAME`).") in summary
    code, out = decide(layer, "sprint", "main", "approve", "--by", "Ada Example")
    assert code == 0 and "waiting: review video not marked reviewed" in out, out
    code, out = promote(layer, "sprint", "main")
    assert code == 75 and "waiting: review video not marked reviewed" in out, out
    assert git(app_repo, "rev-parse", "refs/heads/main") == main_before
    assert status_json(layer)["ready"] is False
    code, out = decide(layer, "sprint", "main", "reviewed", "--by", "Ada Example")
    assert code == 0, out
    assert "recorded: Ada Example revieweds review-video" in out and "ready: run `al promote LAYER sprint main`" in out
    lines = [json.loads(line) for line in (layer / "promotions" / pid / "acceptance.jsonl").read_text().splitlines()]
    mark = lines[-1]
    assert (mark["decision"], mark["scope"], mark["by"], mark["kind"], mark["video"]) == \
        ("reviewed", ["review-video"], "Ada Example", "human", sha)
    assert mark["at"] and mark["then"] == ""
    status = status_json(layer)
    assert status["ready"] is True and status["why"] == "approved"
    assert status["review_video"] == {"required": True, "status": "passed", "reviewed_by": "Ada Example",
                                      "reviewed_at": mark["at"]}
    assert status["approved_by"] == ["Ada Example"]                     # the mark is not an approval
    code, out = promote(layer, "sprint", "main")
    assert code == 0, out
    assert git(app_repo, "show", "refs/heads/main:cart.py") == "CART = 1"
    sign_off = (layer / "promotions" / pid / "sign-off.md").read_text()
    assert "## Review video" in sign_off and f"- reviewed by Ada Example, {mark['at']}" in sign_off
    assert sign_off.index("## Review video") < sign_off.index("## Every decision, in order")
    record = json.loads((layer / "promotions" / pid / "promotion.json").read_text())
    assert record["review_video"]["required"] is True
    assert record["review_video"]["reviewed"] == {"by": "Ada Example", "at": mark["at"]}
    assert [a["by"] for a in record["approvals"]] == ["Ada Example"]


def test_required_without_a_video_waits_and_a_note_scene_does_not_block(make_layer, app_repo):
    layer = video_layer(make_layer, app_repo, "required")       # no bin/al: nothing is built
    code, out = promote(layer, "sprint", "main")
    assert code == 75, out
    pid = open_id(layer)
    assert "review video: not built — this layer has no bin/al: run al gen" in out
    assert f"the promotion requires a reviewed video: al demo LAYER --from sprint --to main --promotion {pid}" in out
    assert "review video missing (this layer has no bin/al: run al gen)" in out
    code, out = decide(layer, "sprint", "main", "approve", "--by", "Ada Example")
    assert code == 0 and "waiting: review video missing" in out, out
    code, out = decide(layer, "sprint", "main", "reviewed", "--by", "Ada Example")
    assert code == 1 and "invalid-decision" in out and "there is no review video to mark" in out, out
    code, out = promote(layer, "sprint", "main")
    assert code == 75 and "waiting: review video missing" in out, out
    # a manifest without a video (the command was stopped): still missing, and nothing to mark
    write_video(layer, pid, content=None, status="passed")
    code, out = promote(layer, "sprint", "main")
    assert code == 75 and "waiting: review video missing" in out, out
    code, out = decide(layer, "sprint", "main", "reviewed", "--by", "Ada Example")
    assert code == 1 and "there is no review video to mark" in out, out
    # a person records it: one scene could not be recorded and is a note in the video. That does not
    # block; only the mark is missing (the folder is read on every `al promote`)
    write_video(layer, pid, degraded=True)
    info = reviewvideo.status(ir.load(layer), pid, True)
    assert (info["status"], info["scenes"], info["note_scenes"]) == ("passed", 2, 1)
    assert info["degraded"] == [{"name": "a1000003", "why": NOT_ON_THE_PAGE}]
    assert reviewvideo.gate(info, []) == ["review video not marked reviewed"]
    code, out = promote(layer, "sprint", "main")
    assert code == 75 and "\nwaiting: review video not marked reviewed\n" in out, out      # nothing else is waited for
    assert "failed scene" not in out and "review video missing" not in out, out
    assert decide(layer, "sprint", "main", "reviewed", "--by", "Ada Example")[0] == 0
    code, out = promote(layer, "sprint", "main")
    assert code == 0, out


def test_a_mark_for_an_older_video_does_not_count(make_layer, app_repo):
    layer = video_layer(make_layer, app_repo, "required")
    fake_al(layer)
    assert promote(layer, "sprint", "main")[0] == 75
    pid = open_id(layer)
    assert decide(layer, "sprint", "main", "approve", "--by", "Ada Example")[0] == 0
    assert decide(layer, "sprint", "main", "reviewed", "--by", "Ada Example")[0] == 0
    assert status_json(layer)["ready"] is True
    new = write_video(layer, pid, content=b"video-two")              # recorded again: another file
    status = status_json(layer)
    assert status["ready"] is False and status["why"] == "review video not marked reviewed"
    assert status["review_video"]["reviewed_by"] == ""
    code, out = promote(layer, "sprint", "main")
    assert code == 75 and "waiting: review video not marked reviewed" in out, out
    assert decide(layer, "sprint", "main", "reviewed", "--by", "Ada Example")[0] == 0
    lines = [json.loads(line) for line in (layer / "promotions" / pid / "acceptance.jsonl").read_text().splitlines()]
    assert [d["video"] for d in lines if d["decision"] == "reviewed"] == [hashlib.sha256(b"video-one").hexdigest(), new]
    assert status_json(layer)["ready"] is True


def test_reviewed_takes_no_change_and_is_a_person_s(make_layer, app_repo):
    layer = video_layer(make_layer, app_repo, "required")
    fake_al(layer)
    assert promote(layer, "sprint", "main")[0] == 75
    pid = open_id(layer)
    code, out = decide(layer, "sprint", "main", "reviewed", "a1000001", "--by", "Ada Example")
    assert code == 1 and "invalid-decision" in out and "reviewed is for the review video; it takes no change" in out, out
    code, out = decide(layer, "sprint", "main", "reviewed", "0000c001", "--by", "Ada Example")
    assert code == 1 and "invalid-decision" in out, out
    loaded = ir.load(layer)
    for kind in ("agent", "forge"):
        with pytest.raises(promotion.PromotionError) as error:
            promotion.record_decision(loaded, pid, "reviewer-1", "reviewed", ["all"], kind=kind)
        assert error.value.reason == "invalid-decision" and "person" in error.value.message
    with pytest.raises(promotion.PromotionError) as error:
        promotion.record_decision(loaded, pid, "Ada Example", "reviewed", ["all"], then="revert")
    assert error.value.reason == "invalid-decision"
    assert not (layer / "promotions" / pid / "acceptance.jsonl").exists()
    # the mark covers no change and is no approval
    record = promotion.record_decision(loaded, pid, "Ada Example", "reviewed", ["review-video"])
    assert record["scope"] == ["review-video"]
    status = status_json(layer)
    assert status["undecided"] == ["a1000001"] and status["approved_by"] == [] and status["ready"] is False


def test_the_step_never_moves_a_branch(make_layer, app_repo, monkeypatch):
    layer = video_layer(make_layer, app_repo)
    fake_al(layer)
    seen = {}
    step = promotion.ACTIONS["review-video"]

    def watched(run):
        seen["before"] = (refs(app_repo), git(app_repo, "worktree", "list", "--porcelain"))
        step(run)
        seen["after"] = (refs(app_repo), git(app_repo, "worktree", "list", "--porcelain"))

    monkeypatch.setitem(promotion.ACTIONS, "review-video", watched)
    stages = [git(app_repo, "rev-parse", f"refs/heads/{branch}") for branch in ("main", SPRINT)]
    code, out = promote(layer, "sprint", "main")
    assert code == 75, out
    pid = open_id(layer)
    assert seen["before"] == seen["after"]                    # no ref moved, no worktree added or removed
    assert [git(app_repo, "rev-parse", f"refs/heads/{branch}") for branch in ("main", SPRINT)] == stages
    assert (layer / "fake-al.argv").read_text().splitlines() == [
        f"demo {layer} --from sprint --to main --promotion {pid} --json"]
    assert state_of(layer, pid)["promotion"]["from_branch"] == SPRINT


def test_a_sandboxed_promotion_does_not_record_and_says_how(make_layer, app_repo):
    layer = video_layer(make_layer, app_repo)
    fake_al(layer)
    info = reviewvideo.build(ir.load(layer), "0a0b0c0d", "sprint", "main", sandbox=object())
    assert info["status"] == "unavailable" and info["video"] == ""
    assert info["why"] == ("the promotion runs in a sandbox; record on this machine: "
                           "al demo LAYER --from sprint --to main --promotion 0a0b0c0d")
    assert not (layer / "fake-al.argv").exists()
    assert not (layer / "artefacts" / "0a0b0c0d").exists()
    # required: the gate says it is missing and why
    assert reviewvideo.gate({**info, "required": True}, []) == [
        "review video missing (the promotion runs in a sandbox; record on this machine: "
        "al demo LAYER --from sprint --to main --promotion 0a0b0c0d)"]
    assert reviewvideo.gate(info, []) == []


def test_dry_run_records_nothing(make_layer, app_repo):
    layer = video_layer(make_layer, app_repo, "required")
    fake_al(layer)
    before = refs(app_repo)
    code, out = promote(layer, "sprint", "main", "--dry-run")
    assert code == 0, out
    assert "review video: dry run, not recorded" in out
    assert not (layer / "fake-al.argv").exists()
    assert not list((layer / "artefacts").glob("*/review-video"))
    assert refs(app_repo) == before


def test_status_reads_only_the_promotion_s_own_folder(make_layer, app_repo, tmp_path):
    layer = video_layer(make_layer, app_repo)
    loaded = ir.load(layer)
    pid = "0a0b0c0d"
    assert reviewvideo.folder(loaded, pid) == layer / "artefacts" / pid / "review-video"
    assert reviewvideo.status(loaded, pid)["status"] == "missing"
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"elsewhere")
    for name in ("../pack/index.html", str(outside), "sub/dir.mp4", "x.html", ""):
        write_video(layer, pid)
        path = layer / "artefacts" / pid / "review-video" / "manifest.json"
        data = json.loads(path.read_text())
        data["video"]["file"] = name
        path.write_text(json.dumps(data))
        info = reviewvideo.status(loaded, pid, required=True)
        assert info["status"] == "missing" and info["video"] == "", name
        assert reviewvideo.gate(info, []) == ["review video missing"]
    folder = layer / "artefacts" / pid / "review-video"
    write_video(layer, pid)
    (folder / "review.mp4").unlink()
    (folder / "review.mp4").symlink_to(outside)                           # a link out of the folder is no video
    assert reviewvideo.status(loaded, pid)["status"] == "missing"
    (folder / "manifest.json").write_text("not json")
    assert reviewvideo.status(loaded, pid)["status"] == "missing"
