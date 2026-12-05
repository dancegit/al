"""The review video of a promotion: where it is, what state it is in, who marked it reviewed.

A layer with a `(demo …)` clause gets a promotion step `review-video` (promotion.py): it asks the al
tool for `al demo LAYER --from FROM --to TO --promotion ID`, which generates a scene per run or pull
request among the stage's commits (by the layer's recipe), records them and writes

    <artefacts>/<promotion id>/review-video/review.mp4, chapters.json, chapters.md, manifest.json

This module reads that folder (`status`), starts the recording (`build`) and answers the gate of a
promotion whose video is required (`gate`): the video exists and a person recorded `reviewed` for
exactly this file (`reviewed`: the decision carries the video's sha256, so a mark for an older
recording does not count). A scene that could not be recorded is a note in the video with the
reason (`degraded`); it does not fail the video and does not block.

The recording itself is not the runtime's: it runs Chrome and ffmpeg on the machine that holds the
layer. A promotion whose workflow is sandboxed does not record; `build` says which command a person
runs instead, and `status` reads the folder again on every `al promote`.

Standard library only.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Iterable, Mapping

from . import storage

FOLDER = "review-video"
SCOPE = "review-video"               # the scope of a `reviewed` decision in acceptance.jsonl
VIDEO_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\.(mp4|webm)$")
MANIFEST = "manifest.json"
CHAPTERS_MD = "chapters.md"
DEFAULT_TIMEOUT = 1800
MAX_MANIFEST = 2_000_000


def folder(layer: Any, promotion_id: str) -> Path:
    return storage.artefacts_root(layer) / promotion_id / FOLDER


def _relative(layer: Any, path: Path) -> str:
    try:
        return path.relative_to(Path(layer.layer_dir)).as_posix()
    except ValueError:
        return path.as_posix()


def _blank(layer: Any, promotion_id: str, required: bool, status: str, why: str) -> dict[str, Any]:
    return {"required": bool(required), "status": status, "why": why, "dir": _relative(layer, folder(layer, promotion_id)),
            "video": "", "sha256": "", "seconds": 0.0, "scenes": 0, "note_scenes": 0, "degraded": [], "notes": 0,
            "chapters_md": "", "manifest": ""}


def status(layer: Any, promotion_id: str, required: bool = False) -> dict[str, Any]:
    """What the promotion's folder holds: {required, status (passed | empty | missing), why, dir,
    video, sha256, seconds, scenes (how many were recorded), note_scenes (how many are notes),
    degraded ([{name, why}]: scenes the recipe wanted recorded that became a note), notes (commits
    in no change), chapters_md, manifest}; paths relative to the layer. A manifest that names a video
    outside the folder, or one that is not there, counts as missing."""
    directory = folder(layer, promotion_id)
    path = directory / MANIFEST
    shown = _relative(layer, directory)
    try:
        if path.stat().st_size > MAX_MANIFEST:
            return _blank(layer, promotion_id, required, "missing", f"{shown}/{MANIFEST} is too large to be a manifest")
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError:
        return _blank(layer, promotion_id, required, "missing", f"no {MANIFEST} in {shown}")
    except ValueError:
        return _blank(layer, promotion_id, required, "missing", f"{shown}/{MANIFEST} is not JSON")
    if not isinstance(data, dict):
        return _blank(layer, promotion_id, required, "missing", f"{shown}/{MANIFEST} is not a manifest")
    info = _blank(layer, promotion_id, required, "missing", "")
    info["manifest"] = _relative(layer, path)
    scenes = [s for s in data.get("scenes") or [] if isinstance(s, dict)]
    info["scenes"] = sum(1 for s in scenes if s.get("status") == "recorded")
    info["note_scenes"] = sum(1 for s in scenes if s.get("status") == "note")
    info["degraded"] = [{"name": str(s.get("name") or "?"), "why": str(s.get("why") or "")[:600]}
                        for s in scenes if s.get("status") == "note" and str(s.get("why") or "").strip()
                        and s.get("wanted") != "note"]
    info["notes"] = len([n for n in data.get("notes") or [] if isinstance(n, dict)])
    if (directory / CHAPTERS_MD).is_file():
        info["chapters_md"] = _relative(layer, directory / CHAPTERS_MD)
    declared = str(data.get("status") or "")
    video = data.get("video") if isinstance(data.get("video"), dict) else None
    if video:
        name = str(video.get("file") or "")
        target = directory / name
        if not VIDEO_NAME.match(name) or target.is_symlink() or not target.is_file():
            info["why"] = f"the manifest names a video that is not a file of {shown}"
            return info
        info["video"] = _relative(layer, target)
        info["sha256"] = str(video.get("sha256") or "")
        try:
            info["seconds"] = round(float(video.get("seconds") or 0), 1)
        except (TypeError, ValueError):
            info["seconds"] = 0.0
    if declared == "empty":
        info["status"], info["why"] = "empty", "the range holds no run and no pull request"
    elif declared == "passed" and info["video"] and info["sha256"]:
        info["status"] = "passed"
    else:
        info["why"] = "the manifest names no video"
    return info


def command(layer: Any, promotion_id: str, from_: str, to: str) -> str:
    del layer
    return f"al demo LAYER --from {from_} --to {to} --promotion {promotion_id}"


def _timeout() -> float:
    try:
        return max(1.0, float(os.environ.get("AL_DEMO_TIMEOUT") or DEFAULT_TIMEOUT))
    except ValueError:
        return float(DEFAULT_TIMEOUT)


def build(layer: Any, promotion_id: str, from_: str, to: str, *, sandbox: Any = None,
          timeout: float | None = None) -> dict[str, Any]:
    """Record the promotion's review video with the layer's own `bin/al demo …` and return `status`.
    It never raises for a recording problem: a sandboxed promotion, a layer without bin/al, a tool
    that is missing or a timeout give {"status": "unavailable", "why": …}."""
    def unavailable(why: str) -> dict[str, Any]:
        return _blank(layer, promotion_id, False, "unavailable", why)

    if sandbox is not None:
        return unavailable("the promotion runs in a sandbox; record on this machine: "
                           + command(layer, promotion_id, from_, to))
    tool = Path(layer.layer_dir) / "bin" / "al"
    if not (tool.is_file() and os.access(tool, os.X_OK)):
        return unavailable("this layer has no bin/al: run al gen")
    limit = float(timeout) if timeout else _timeout() + 120
    argv = [str(tool), "demo", str(layer.layer_dir), "--from", from_, "--to", to, "--promotion", promotion_id, "--json"]
    try:
        done = subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=limit, check=False,
                              stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return unavailable(f"al demo did not finish within {int(limit)} s")
    except OSError as exc:
        return unavailable(f"bin/al could not be started: {exc.strerror or exc}")
    if done.returncode not in (0, 1):
        lines = [line.strip() for line in (done.stderr or "").splitlines() if line.strip()]
        return unavailable(lines[-1][:400] if lines else f"al demo exited {done.returncode}")
    info = status(layer, promotion_id)
    if info["status"] == "missing" and done.returncode == 1:
        lines = [line.strip() for line in (done.stderr or "").splitlines() if line.strip()]
        return unavailable(lines[-1][:400] if lines else "al demo exited 1 and wrote no manifest")
    return info


def reviewed(decisions: Iterable[Mapping[str, Any]], sha256: str) -> dict[str, Any] | None:
    """The latest decision `reviewed` a person recorded for exactly this video, or None."""
    if not sha256:
        return None
    found = None
    for d in decisions:
        if d.get("decision") == "reviewed" and d.get("kind") == "human" and d.get("video") == sha256:
            found = dict(d)
    return found


def gate(info: Mapping[str, Any], decisions: Iterable[Mapping[str, Any]]) -> list[str]:
    """Why a promotion whose video is required is not ready yet; empty when it is, or when the video
    is advisory."""
    if not info.get("required"):
        return []
    state = str(info.get("status") or "missing")
    if state != "passed":
        why = str(info.get("why") or "").strip()
        return ["review video missing" + (f" ({why})" if why and state != "missing" else "")]
    if reviewed(decisions, str(info.get("sha256") or "")) is None:
        return ["review video not marked reviewed"]
    return []
