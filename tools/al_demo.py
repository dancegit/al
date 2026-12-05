"""`al demo LAYER --from FROM --to TO`: the demo video of a promotion, generated from what is promoted.

The layer's `(demo …)` clause is a recipe, written once: how the application is started on demo data,
which kind of change gets which kind of scene (`(show KIND #:paths … #:classes …)`), and which steps,
assertions and programs a scene may use. Nothing is written per feature. This module

  1. finds the commits FROM has and TO lacks and groups them into units: the runs (`[adw ID]`, or a
     run id in a merge subject that the layer knows) and the pull requests (`(#N)`); every other
     commit is listed as "no visual change";
  2. picks each unit's kind by the recipe's rules (first match wins; no rule: a note);
  3. gathers the unit's material: its spec, its document with the demo hint, its request, its tests,
     its screenshots, its diff;
  4. asks the demo-author (meta/commands/demo-author.md, run on the layer's own agent) for a scene
     script, validates it against the recipe, asks once more when it is not valid, and makes a note
     with the reason when it still is not; `--scripts DIR` takes fixed scripts instead;
  5. hands the scenes to the recorder (tools/showcase/review.py, a uv script: real Playwright video
     and real command output) and writes what describes the result:

    <out>/review.mp4      the review video: a title card, then per unit a card and its recording
    <out>/scenes/…        each scene's own files (ID.webm as recorded, ID.mp4, ID.txt)
    <out>/scripts/ID.json the scene script of each unit and who wrote it
    <out>/chapters.json   where each chapter starts
    <out>/chapters.md     the same as a table, why a scene is a note, and the commits in no unit
    <out>/manifest.json   everything above with checksums, each assertion's result and each scene's sources

<out> is --out DIR, else with --promotion ID the promotion's own folder
<artefacts>/<ID>/review-video (where the promotion step and the dashboard look), else
<artefacts>/review-video/<from>-<to>.

It only reads git: `git log`, `git rev-parse`, `git diff-tree`, `git show` and `git archive` of
FROM's head into a temporary folder (or --worktree DIR, a checkout that already holds FROM's work).
It moves no ref, creates no worktree and never pushes. A scene's commands run on this machine, in
that folder: only the programs of the recipe's #:programs, without a shell.

Standard library only; the recorder brings its own packages through uv.
"""
from __future__ import annotations

import contextlib
import hashlib
import importlib
import importlib.util
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

import al_tools   # tools/ is on sys.path when tools/al loads this module

ROOT = Path(__file__).resolve().parent.parent
RECORDER = ROOT / "tools" / "showcase" / "review.py"
AUTHOR_PROMPT = ROOT / "meta" / "commands" / "demo-author.md"
FOLDER = "review-video"                 # the promotion's folder under artefacts/<id>/ (reviewvideo.FOLDER)
NO_VISUAL_CHANGE = "no visual change"
NOTE_SENTENCE = "No visual change."
SUBJECT_NOT_SHOWN = "(subject not shown)"
DEFAULT_TIMEOUT = 1800
CHROME_NAMES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")
OURS = ("manifest.json", "chapters.json", "chapters.md", "review.mp4", "scenes", "scripts", "authors")
PROMOTION_ID = re.compile(r"^[0-9a-f]{8}$")
RUN_ID = re.compile(r"\b[0-9a-f]{8}\b")
ADW = re.compile(r"\[adw ([0-9a-f]{8})\]")
PR = re.compile(r"(?:\(#|pull request #)(\d+)\b")
CLASSES = ("chore", "bug", "feature", "patch")
CLASS_PREFIX = re.compile(r"^(feature|bug|chore|patch):\s*")
STEP = "demo-author"
COMMAND = {"name": STEP, "template": STEP, "output": "json", "modelSet": "base", "isHop": False}
BROWSER_STEPS = ("navigate", "click", "drag", "type", "key", "wait-for", "pause")
TERMINAL_STEPS = ("run",)
ALL_STEPS = BROWSER_STEPS + TERMINAL_STEPS
BROWSER_ASSERTIONS = ("visible", "text")
TERMINAL_ASSERTIONS = ("exit", "output")
SHELL_OPERATORS = (";", "|", "&", "&&", "||", ">", "<", ">>", "$(", "`")
SCRIPT_KEYS = ("kind", "shows", "note", "steps", "expect", "why")
STEP_KEYS = ("do", "selector", "text", "points", "seconds", "timeout", "exit", "caption")
EXPECT_KEYS = ("that", "selector", "text", "code")
MAX_STEPS = 40
MAX_DIFF = 200_000
MAX_HINT = 600
MAX_REQUEST = 400
MAX_FILES = 200
MAX_SCREENSHOTS = 12
LOOPBACK = ("127.0.0.1", "localhost")


class DemoError(Exception):
    """`al demo` cannot go on: `al demo: <reason>: <message>` and the exit code."""

    def __init__(self, reason: str, message: str, code: int = 1) -> None:
        self.reason, self.message, self.code = reason, message, code
        super().__init__(f"{reason}: {message}")


# ------------------------------------------------------------------------------------------ git (reading only)

def _git(app: Path, *args: str) -> str:
    cp = subprocess.run(al_tools.argv(["git", "-C", str(app), *args]), capture_output=True, text=True, errors="replace",
                        timeout=300)
    if cp.returncode != 0:
        raise DemoError("git", f"git {' '.join(args)} failed: {cp.stderr.strip() or cp.stdout.strip()}")
    return cp.stdout


def commits(app: Path, base: str, head: str) -> list[dict[str, Any]]:
    """The commits `head` has and `base` lacks, oldest first (a parent before its children):
    {sha, parents, subject, body}."""
    out = _git(Path(app), "log", "--topo-order", "--reverse", "--format=%H%x1f%P%x1f%s%x1f%b%x1e", f"{base}..{head}")
    found = []
    for record in out.split("\x1e"):
        record = record.strip("\n")
        if not record:
            continue
        sha, parents, subject, body = (record.split("\x1f") + ["", "", ""])[:4]
        found.append({"sha": sha.strip(), "parents": parents.split(), "subject": subject.strip(), "body": body.strip()})
    return found


def export_tree(app: Path, head: str, target: Path) -> None:
    """The tree of `head` unpacked into `target` (git archive piped to tar; no shell, no worktree)."""
    target.mkdir(parents=True, exist_ok=True)
    archive = subprocess.Popen(al_tools.argv(["git", "-C", str(app), "archive", "--format=tar", head]),
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    unpack = subprocess.run(["tar", "-x", "-C", str(target)], stdin=archive.stdout, capture_output=True)
    if archive.stdout:
        archive.stdout.close()
    error = archive.stderr.read().decode(errors="replace") if archive.stderr else ""
    if archive.wait() != 0 or unpack.returncode != 0:
        raise DemoError("git", f"git archive {head[:7]} failed: {error.strip() or unpack.stderr.decode(errors='replace').strip()}")


# ------------------------------------------------------------------------------------------ units

def _message(commit: Mapping[str, Any]) -> str:
    return f"{commit.get('subject', '')}\n{commit.get('body', '')}"


def _read(path: Path, limit: int = 2_000_000) -> str:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            return handle.read(limit)
    except OSError:
        return ""


def _newest(paths: list[Path]) -> Path | None:
    files = [p for p in paths if p.is_file()]
    return max(files, key=lambda p: (p.stat().st_mtime, p.name)) if files else None


def _spec(layer: Path, run: str) -> Path | None:
    return _newest(list((layer / "specs").glob(f"*-{run}-*.md"))) if (layer / "specs").is_dir() else None


def _document(layer: Path, run: str) -> Path | None:
    return _newest(list((layer / "docs").glob(f"*-{run}-*.md"))) if (layer / "docs").is_dir() else None


def _state(layer: Path, run: str) -> dict[str, Any]:
    try:
        data = json.loads((layer / "agents" / run / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _heading(text: str) -> str:
    """The `# ` title of a markdown text, without a `Feature:`-like label in front."""
    for line in text.splitlines():
        if line.startswith("# "):
            return re.sub(r"^(Feature|Bug|Chore|Patch|Fix)\s*:\s*", "", line[2:].strip(), flags=re.I)
    return ""


def _first_line(text: str) -> str:
    return next((" ".join(line.split()) for line in text.splitlines() if line.strip()), "")


PREAMBLE = re.compile(r"^\s*(?:[A-Z][A-Z-]+|(?i:bugfix|bug|fix|hotfix|feature|chore|patch))\s*\(")


def _without_preamble(text: str) -> str:
    """A request line or commit subject without a requester's provenance in front
    (`FEATURE (who, where): the request` gives `the request`); empty when the line was cut inside it."""
    found = PREAMBLE.match(text)
    if not found:
        return text
    depth = 0
    for at in range(found.end() - 1, len(text)):
        if text[at] == "(":
            depth += 1
        elif text[at] == ")":
            depth -= 1
            if depth == 0:
                return re.sub(r"^\s*[:—–-]*\s*", "", text[at + 1:]).strip()
    return ""


def cut(text: str, limit: int = 64) -> str:
    """One line of at most `limit` characters, cut at a word."""
    text = " ".join(str(text).split())
    if len(text) <= limit:
        return text
    head = text[:limit - 1]
    if " " in head[limit // 2:]:
        head = head[:head.rindex(" ")]
    return head.rstrip(" ,;:—-") + "…"


def _is_merge(commit: Mapping[str, Any]) -> bool:
    return len(commit.get("parents") or []) > 1


def units(app: Path, layer: Path, range_commits: list[Mapping[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(the runs and pull requests of the range, in the order they landed; the commits in no unit).

    A run id is any `[adw ID]`; or an 8-hex word of a message that the layer knows as a run (its
    folder agents/ID, a spec specs/*-ID-*.md) or that an `[adw ID]` commit of the range names. A
    commit belongs to the run its message names; a commit that names a pull request and no run
    belongs to `pr N`. A merge commit that names a run or a pull request also brings the commits it
    merged (`git rev-list M^1..M^2`) that are in the range and in no unit yet."""
    app, layer = Path(app), Path(layer)
    adw_ids = {m for c in range_commits for m in ADW.findall(_message(c))}
    known: dict[str, bool] = {}

    def is_run(word: str) -> bool:
        if word not in known:
            known[word] = (word in adw_ids or (layer / "agents" / word).is_dir() or _spec(layer, word) is not None)
        return known[word]

    def named(commit: Mapping[str, Any]) -> tuple[str, str] | None:
        message = _message(commit)
        tagged = ADW.findall(message)
        if tagged:
            return ("run", tagged[0])
        word = next((w for w in RUN_ID.findall(message) if is_run(w)), "")
        if word:
            return ("run", word)
        pr = PR.search(message)
        return ("pr", pr.group(1)) if pr else None

    in_range = {c["sha"]: c for c in range_commits}
    owner: dict[str, tuple[str, str]] = {}
    for c in range_commits:
        key = named(c)
        if key:
            owner[c["sha"]] = key
    for c in range_commits:                                   # a merge brings what it merged
        if c["sha"] in owner and _is_merge(c):
            merged = _git(app, "rev-list", f"{c['parents'][0]}..{c['parents'][1]}").split()
            for sha in merged:
                if sha in in_range and sha not in owner:
                    owner[sha] = owner[c["sha"]]
    grouped: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
    for c in range_commits:
        if c["sha"] in owner:
            grouped.setdefault(owner[c["sha"]], []).append(c)
    position = {c["sha"]: i for i, c in enumerate(range_commits)}
    found = []
    for (by, ref), members in sorted(grouped.items(), key=lambda kv: position[kv[1][-1]["sha"]]):
        plain = [c for c in members if not _is_merge(c)]
        files: set[str] = set()
        for c in plain:
            files.update(_git(app, "diff-tree", "--no-commit-id", "--name-only", "-r", c["sha"]).split("\n"))
        if not plain:
            for c in members:
                files.update(_git(app, "diff", "--name-only", c["parents"][0], c["sha"]).split("\n"))
        files.discard("")
        subject = (plain or members)[0]["subject"]
        said = CLASS_PREFIX.match(subject)
        klass, title = (said.group(1) if said else ""), ""
        if by == "run":
            state, spec, document = _state(layer, ref), _spec(layer, ref), _document(layer, ref)
            if state.get("klass") in CLASSES:
                klass = str(state["klass"])
            elif spec is not None and spec.name.split("-")[0] in CLASSES:
                klass = spec.name.split("-")[0]
            plans = [p for p in (layer / "specs").glob(f"*-{ref}-*.md") if not p.name.startswith("patch-")] \
                if (layer / "specs").is_dir() else []
            planned = _newest(plans) or spec                  # a run's newest spec is often a patch plan
            title = (_heading(_read(document)) if document else "") or (_heading(_read(planned)) if planned else "")
        title = title or _without_preamble(re.sub(r"\s*\(#\d+\)\s*$", "", CLASS_PREFIX.sub("", ADW.sub("", subject)).strip()))
        if not title and by == "run":
            title = _without_preamble(_first_line(_read(layer / "agents" / ref / "request.md")))
        title = title or (f"Change {ref}" if by == "run" else f"Change pr-{ref}")     # a raw subject is never a title
        found.append({"id": ref if by == "run" else f"pr-{ref}", "by": by, "ref": ref,
                      "commits": [c["sha"] for c in members], "title": cut(title), "klass": klass,
                      "files": sorted(files)})
    loose = [c for c in range_commits if c["sha"] not in owner
             and not (_is_merge(c) and c["subject"].startswith(("Merge branch", "merge ")))]
    return found, [dict(c) for c in loose]


def _words(unit: Mapping[str, Any]) -> str:
    return f"{unit.get('by', '?')} {unit.get('ref', '?')}"


# ------------------------------------------------------------------------------------------ kinds

_kit_matches: Callable[[str, list[str]], bool] | None = None


def _matches() -> Callable[[str, list[str]], bool]:
    """affected.matches of the kit's runtime (the layer's own copy is passed in by the command)."""
    global _kit_matches
    if _kit_matches is None:
        name = "_al_demo_kit_modules"
        folder = ROOT / "kit" / "runtime" / "adw_modules"
        spec = importlib.util.spec_from_file_location(name, folder / "__init__.py", submodule_search_locations=[str(folder)])
        if spec is None or spec.loader is None:
            raise DemoError("error", f"cannot load {folder}")
        package = importlib.util.module_from_spec(spec)
        sys.modules[name] = package
        spec.loader.exec_module(package)
        _kit_matches = importlib.import_module(f"{name}.affected").matches
    return _kit_matches


def kind_for(rules: list[Mapping[str, Any]], files: list[str], klass: str,
             matches: Callable[[str, list[str]], bool] | None = None) -> tuple[str, int | None]:
    """(the kind of scene a change gets, the index of the rule that says so): the rules in the order
    written, the first that matches wins. A rule matches when one of the changed paths matches one of
    its #:paths (none given: any path) and the class is one of its #:classes (none given: any). No
    rule matches: ("note", None)."""
    matches = matches or _matches()
    for index, rule in enumerate(rules):
        classes = list(rule.get("classes") or [])
        if classes and klass not in classes:
            continue
        paths = [str(p) for p in rule.get("paths") or []]
        if not paths or any(matches(f, paths) for f in files):
            return str(rule.get("kind") or "note"), index
    return "note", None


# ------------------------------------------------------------------------------------------ material

def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _is_test(path: str) -> bool:
    return any(re.search(r"test|e2e|spec", segment) for segment in path.lower().split("/"))


def hint_of(document: str) -> str:
    """The text under `## Demo hint` of a run's document, up to the next `## `; `none` or nothing: ""."""
    found = re.search(r"^## Demo hint[ \t]*\n(.*?)(?=^## |\Z)", document, re.M | re.S)
    text = found.group(1).strip() if found else ""
    if text.lower().rstrip(".") in ("", "none"):
        return ""
    return text[:MAX_HINT]


def _layer_file(layer: Path, path: Path) -> dict[str, str] | None:
    try:
        relative = path.resolve().relative_to(layer.resolve()).as_posix()
    except (OSError, ValueError):
        return None
    if not path.is_file():
        return None
    return {"path": relative, "sha256": _sha256(path)}


def material(layer: Path, app: Path, unit: Mapping[str, Any]) -> dict[str, Any]:
    """What a unit left for the demo-author: {spec, document: {path, sha256} | None, hint, request,
    files, tests, screenshots: [{path, sha256}], commits: [{commit, subject}]}. Paths of the layer's
    files are relative to the layer, changed paths to the repository; never absolute. A pull request
    has commits, files and tests only."""
    layer, app = Path(layer), Path(app)
    files = [str(f) for f in unit.get("files") or []][:MAX_FILES]
    listed = []
    for sha in unit.get("commits") or []:
        subject = _git(app, "show", "-s", "--format=%s", sha).strip()
        listed.append({"commit": sha[:7], "subject": subject})
    mat: dict[str, Any] = {"spec": None, "document": None, "hint": "", "request": "", "files": files,
                           "tests": [f for f in files if _is_test(f)], "screenshots": [], "commits": listed}
    if unit.get("by") != "run":
        return mat
    run = str(unit.get("ref") or "")
    spec, document = _spec(layer, run), _document(layer, run)
    mat["spec"] = _layer_file(layer, spec) if spec else None
    mat["document"] = _layer_file(layer, document) if document else None
    mat["hint"] = hint_of(_read(document)) if document else ""
    mat["request"] = _read(layer / "agents" / run / "request.md", MAX_REQUEST).strip()
    for item in _state(layer, run).get("artefacts") or []:
        if not (isinstance(item, dict) and item.get("type") in ("image", "video") and item.get("path")):
            continue
        path = Path(str(item["path"]))
        entry = _layer_file(layer, path if path.is_absolute() else layer / path)
        if entry and len(mat["screenshots"]) < MAX_SCREENSHOTS:
            mat["screenshots"].append(entry)
    return mat


def material_words(mat: Mapping[str, Any]) -> list[str]:
    """What the material holds, for the list line: spec, document, hint, 2 tests, 1 screenshot."""
    words = [name for name in ("spec", "document", "hint") if mat.get(name)]
    for name, word in (("tests", "test"), ("screenshots", "screenshot")):
        if mat.get(name):
            words.append(_plural(len(mat[name]), word))
    return words


def sources(mat: Mapping[str, Any], author: str) -> list[dict[str, Any]]:
    """The manifest's record of what a scene was generated from. A scene nobody authored (a note by
    the recipe, a pinned scene) names the diff only."""
    out: list[dict[str, Any]] = []
    if author in ("agent", "scripts"):
        for what in ("spec", "document"):
            if mat.get(what):
                out.append({"what": what, **mat[what]})
        if mat.get("hint"):
            out.append({"what": "hint", "text": _private(str(mat["hint"]))})
        if mat.get("request"):
            out.append({"what": "request", "text": _private(_without_preamble(_first_line(str(mat["request"])))[:200])})
        if mat.get("tests"):
            out.append({"what": "tests", "paths": list(mat["tests"])})
        if mat.get("screenshots"):
            out.append({"what": "screenshots", "paths": [s["path"] for s in mat["screenshots"]]})
    out.append({"what": "diff", "paths": list(mat.get("files") or [])[:50]})
    return out


NOT_SHOWN = "(holds private text and is not shown)"
_privacy: Any = None


def _private(text: str, fallback: str = NOT_SHOWN) -> str:
    """Free text for the manifest, the chapter list and the command's output: without this machine's
    home folder, and replaced as a whole by `fallback` when the showcase's privacy check
    (tools/showcase/privacy.py: a user name, a host name, the git identity, an address) still finds
    something in it."""
    global _privacy
    if _privacy is None:
        spec = importlib.util.spec_from_file_location("_al_demo_privacy", ROOT / "tools" / "showcase" / "privacy.py")
        if spec is None or spec.loader is None:
            raise DemoError("error", "cannot load tools/showcase/privacy.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _privacy = (module, module.forbidden_values())
    module, forbidden = _privacy
    home = str(Path.home())
    if len(home) > 1:
        text = text.replace(home, "~")
    try:
        module.check_private(text, forbidden)
    except module.PrivateText:
        return fallback
    return text


# ------------------------------------------------------------------------------------------ validation

def _one_line(value: Any, limit: int) -> bool:
    return isinstance(value, str) and len(value) <= limit and "\n" not in value and "\r" not in value


def _whole(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def validate(script: Any, recipe: Mapping[str, Any], kind: str) -> list[str]:
    """Why a scene script may not be recorded: one sentence per fault, [] when it is valid. The rules
    are the language's (the second semantic rule of (demo …)) plus the recipe's own #:steps,
    #:assertions and #:programs. `kind` is the kind the recipe gives the change; a script may also be
    a note (the author says there is nothing to show)."""
    if not isinstance(script, dict):
        return ["a scene script is one JSON object"]
    faults: list[str] = []
    unknown = [k for k in script if k not in SCRIPT_KEYS]
    if unknown:
        faults.append(f"unknown key {', '.join(map(str, unknown))}; a script has: {', '.join(SCRIPT_KEYS)}")
    own = script.get("kind")
    if own not in ("browser", "terminal", "note"):
        return faults + [f"kind must be one of browser, terminal, note (got {own!r})"]
    if own != "note" and own != kind:
        faults.append(f"this change gets a {kind} scene by the recipe's rules; a {own} script is not taken "
                      f"(write a {kind} script, or a note)")
    shows = script.get("shows")
    if not (isinstance(shows, str) and shows.strip()):
        faults.append("shows is missing: one line that says what the scene shows")
    elif not _one_line(shows, 64):
        faults.append(f"shows must be one line of at most 64 characters (got {len(shows)})")
    if "why" in script and not isinstance(script["why"], str):
        faults.append("why is a string")
    steps, expects = script.get("steps", []), script.get("expect", [])
    if not isinstance(steps, list) or not isinstance(expects, list):
        return faults + ["steps and expect are lists"]
    note = script.get("note", "")
    if own == "note":
        if steps or expects:
            faults.append("a note has neither steps nor assertions")
        if not (isinstance(note, str) and note.strip()):
            faults.append("a note needs note: one sentence that says what changed")
        elif not _one_line(note, 90):
            faults.append(f"note must be one line of at most 90 characters (got {len(note)})")
        return faults
    if note not in ("", None):
        faults.append("note is for a script of kind note")
    allowed_steps = [s for s in (BROWSER_STEPS if own == "browser" else TERMINAL_STEPS)]
    allowed_expects = BROWSER_ASSERTIONS if own == "browser" else TERMINAL_ASSERTIONS
    recipe_steps = list(recipe.get("steps") or [])
    recipe_assertions = list(recipe.get("assertions") or [])
    programs = [str(p) for p in recipe.get("programs") or []]
    if not steps:
        faults.append(f"a {own} scene needs at least one step")
    if len(steps) > MAX_STEPS:
        faults.append(f"a scene has at most {MAX_STEPS} steps (got {len(steps)})")
    for n, step in enumerate(steps, 1):
        where = f"step {n}"
        if not isinstance(step, dict):
            faults.append(f"{where}: a step is an object with \"do\"")
            continue
        do = step.get("do")
        where = f"step {n} ({do})"
        extra = [k for k in step if k not in STEP_KEYS]
        if extra:
            faults.append(f"{where}: unknown key {', '.join(map(str, extra))}; a step has: {', '.join(STEP_KEYS)}")
        if do not in ALL_STEPS:
            faults.append(f"unknown step {do}; steps are navigate, click, drag, type, key, wait-for, pause (browser) "
                          "and run (terminal)")
            continue
        if do not in allowed_steps:
            faults.append(f"{where}: is a step of a {'terminal' if do == 'run' else 'browser'} scene; this is a {own} scene")
            continue
        if do not in recipe_steps:
            faults.append(f"step {do} is not among the recipe's #:steps ({', '.join(recipe_steps)})")
            continue
        selector, text = step.get("selector", ""), step.get("text", "")
        if not isinstance(selector, str) or not isinstance(text, str):
            faults.append(f"{where}: selector and text are strings")
            continue
        caption = step.get("caption", "")
        if not _one_line(caption, 90):
            faults.append(f"{where}: a caption is one line of at most 90 characters")
        if do in ("click", "drag", "type") and not selector.strip():
            faults.append(f"{where}: needs a selector")
        if do == "key" and not text.strip():
            faults.append(f"{where}: needs the key name in text")
        if do == "navigate":
            parts = urllib.parse.urlsplit(text)
            if (parts.scheme or parts.netloc) and not (parts.scheme in ("http", "https") and parts.hostname in LOOPBACK):
                faults.append(f"{where}: navigate stays on the recipe's own host: give a path such as \"/#/page\" "
                              f"(got {text!r})")
        if do == "drag":
            points = step.get("points")
            good = isinstance(points, list) and all(
                isinstance(p, list) and len(p) == 2 and all(_whole(v) and v >= 0 for v in p) for p in points)
            if not good:
                faults.append(f"{where}: points are [X, Y] pairs of integers ≥ 0")
            elif len(points) < 2:
                faults.append(f"{where}: drag needs at least two [X, Y] points: where the mouse is pressed and where "
                              f"it is released (got {len(points)})")
        if do == "wait-for":
            given = [k for k in ("selector", "text") if step.get(k)]
            if len(given) != 1:
                faults.append(f"{where}: wait-for takes exactly one of selector and text")
            timeout = step.get("timeout", 15)
            if not (_whole(timeout) and 1 <= timeout <= 300):
                faults.append(f"{where}: timeout is 1–300 seconds")
        if do == "pause":
            seconds = step.get("seconds")
            if not (isinstance(seconds, (int, float)) and not isinstance(seconds, bool) and 0 < seconds <= 30):
                faults.append(f"{where}: pause is above 0 and at most 30 seconds")
        if do == "run":
            code = step.get("exit", 0)
            if not (_whole(code) and 0 <= code <= 255):
                faults.append(f"{where}: exit is 0–255")
            try:
                argv = shlex.split(text)
            except ValueError as exc:
                faults.append(f"{where}: the command cannot be split into words ({exc})")
                continue
            if not argv:
                faults.append(f"{where}: needs the command in text")
                continue
            operator = next((w for w in argv if w in SHELL_OPERATORS or "$(" in w or "`" in w), "")
            if operator:
                faults.append(f"{where}: a command is one program with its arguments, no shell operators (got {operator})")
            if argv[0] not in programs:
                faults.append(f"{argv[0]} is not one of the recipe's #:programs ({', '.join(programs) or 'none'})")
    if not expects:
        faults.append(f"a {own} scene needs at least one assertion ({' or '.join(allowed_expects)}), so the video "
                      "proves something")
    for n, e in enumerate(expects, 1):
        if not isinstance(e, dict):
            faults.append(f"assertion {n}: an assertion is an object with \"that\"")
            continue
        that = e.get("that")
        where = f"assertion {n} ({that})"
        extra = [k for k in e if k not in EXPECT_KEYS]
        if extra:
            faults.append(f"{where}: unknown key {', '.join(map(str, extra))}; an assertion has: {', '.join(EXPECT_KEYS)}")
        if that not in BROWSER_ASSERTIONS + TERMINAL_ASSERTIONS:
            faults.append(f"unknown assertion {that}; assertions are visible, text (browser) and exit, output (terminal)")
        elif that not in allowed_expects:
            faults.append(f"{where}: is an assertion of a {'browser' if that in BROWSER_ASSERTIONS else 'terminal'} "
                          f"scene; this is a {own} scene")
        elif that not in recipe_assertions:
            faults.append(f"assertion {that} is not among the recipe's #:assertions ({', '.join(recipe_assertions)})")
        elif that == "visible" and not (isinstance(e.get("selector"), str) and e["selector"].strip()):
            faults.append(f"{where}: needs a selector")
        elif that in ("text", "output") and not (isinstance(e.get("text"), str) and e["text"].strip()):
            faults.append(f"{where}: needs text")
        elif that == "exit" and not (_whole(e.get("code", 0)) and 0 <= e.get("code", 0) <= 255):
            faults.append(f"{where}: code is 0–255")
    return faults


def note(unit: Mapping[str, Any], sentence: str = "", why: str = "") -> dict[str, Any]:
    """The script of a note scene: a title card with one sentence, nothing recorded. A note that
    replaces a wanted recording (`why` and no sentence) says so on its card, `Not recorded: ` and the
    reason up to its first `: `; a note the recipe decides keeps its sentence."""
    if not sentence and why:
        sentence = "Not recorded: " + _first_line(why).split(": ")[0]
    return {"kind": "note", "shows": str(unit.get("title") or _words(unit)), "note": cut(sentence or NOTE_SENTENCE, 90),
            "why": why}


# ------------------------------------------------------------------------------------------ the demo-author

class ReadStack:
    """The environment of the demo-author's call: on this machine, read only, no sandbox (the
    stand-in's `_ReadStack`)."""
    env: dict[str, str] = {}
    read_only = True
    sandbox = None
    agent_inside = False

    @staticmethod
    def wrap_agent(argv: list[str]) -> list[str]:
        return argv


_RUNTIME: dict[str, dict[str, Any]] = {}


def runtime(helpers: Any, layer: Path) -> dict[str, Any]:
    """The layer's own runtime modules, imported once per layer (tools/al's loaders start a fresh
    import each time, and one generation of the modules must be used throughout)."""
    key = str(Path(layer).resolve())
    if key not in _RUNTIME:
        promotion = helpers.layer_promotion_module(Path(layer))
        modules = {name: importlib.import_module(f"adw_modules.{name}")
                   for name in ("agents", "state", "errors", "affected")}
        _RUNTIME.clear()
        _RUNTIME[key] = {**modules, "promotion": promotion, "ir": promotion.ir}
    return _RUNTIME[key]


def unit_diff(app: Path, unit: Mapping[str, Any]) -> str:
    """The unit's change as a patch: its non-merge commits, cut at MAX_DIFF bytes."""
    parts = []
    for sha in unit.get("commits") or []:
        if len(_git(app, "rev-list", "--parents", "-n", "1", sha).split()) > 2:
            continue
        parts.append(_git(app, "show", "--format=commit %h %s", "--stat", "--patch", sha))
    text = "\n".join(parts)
    data = text.encode("utf-8", errors="replace")
    if len(data) > MAX_DIFF:
        text = data[:MAX_DIFF].decode("utf-8", errors="ignore") + "\n… (the diff is cut here)\n"
    return text


def author_prompt(recipe: Mapping[str, Any], unit: Mapping[str, Any], kind: str, rule: Mapping[str, Any] | None,
                  mat: Mapping[str, Any], tree: Path, layer: Path, faults: tuple[str, ...] | list[str] = (),
                  diff: str = "", root: Path = ROOT) -> str:
    """The whole prompt of one demo-author call: the values of this unit, then demo-author.md in full.
    Repository files are named relative to `tree` (the agent's current directory); the layer's files
    (spec, document, screenshots) and the diff by their absolute path, which only the agent sees."""
    command = (root / "meta" / "commands" / "demo-author.md").read_text(encoding="utf-8")
    layer = Path(layer)

    def bullets(items: list[str], none: str = "(none)") -> str:
        return "\n".join(f"  - {item}" for item in items) if items else f"  - {none}"

    def at_layer(entry: Mapping[str, Any] | None) -> str:
        return str(layer / entry["path"]) if entry else "(none)"

    steps = [s for s in recipe.get("steps") or [] if (s == "run") == (kind == "terminal")]
    assertions = [a for a in recipe.get("assertions") or []
                  if a in (TERMINAL_ASSERTIONS if kind == "terminal" else BROWSER_ASSERTIONS)]
    lines = [
        "Follow the instructions of meta/commands/demo-author.md, given in full below, with these values:",
        "",
        f"- CHANGE = {_words(unit)} ({unit.get('klass') or 'class unknown'}): {unit.get('title', '')}",
        f"- KIND = {kind}",
        f"- RULE_HINT = {(rule or {}).get('hint') or '(none)'}",
        f"- TREE = {tree} (your current directory: the code that will be recorded)",
        f"- START = {recipe.get('start') or '(nothing is started)'}",
        f"- URL = {recipe.get('url') or '(none)'}",
        f"- FIXTURE = {recipe.get('fixture') or '(none)'}",
        f"- VIEWPORT = {' × '.join(str(v) for v in recipe.get('viewport') or [])}",
        f"- ALLOWED_STEPS = {', '.join(steps) or '(none)'}",
        f"- ALLOWED_ASSERTIONS = {', '.join(assertions) or '(none)'}",
        f"- PROGRAMS = {', '.join(recipe.get('programs') or []) or '(none)'}",
        "- FOCUS:",
        bullets([str(s) for s in recipe.get("focus") or []]),
        f"- DEMO_HINT = {mat.get('hint') or '(none)'}",
        f"- REQUEST = {_first_line(str(mat.get('request') or '')) or '(none)'}",
        f"- SPEC = {at_layer(mat.get('spec'))}",
        f"- DOCUMENT = {at_layer(mat.get('document'))}",
        f"- DIFF = {diff or '(none)'}",
        "- TESTS (changed with it, relative to TREE):",
        bullets([str(t) for t in mat.get("tests") or []]),
        "- SCREENSHOTS:",
        bullets([str(layer / s["path"]) for s in mat.get("screenshots") or []]),
        "- CHANGED_FILES (relative to TREE):",
        bullets([str(f) for f in (mat.get("files") or [])[:60]]),
        "- COMMITS:",
        bullets([f"{c['commit']} {c['subject']}" for c in mat.get("commits") or []]),
    ]
    if faults:
        lines += ["", "Your previous script was not valid. Write it again without these faults:",
                  bullets([str(f) for f in faults])]
    return "\n".join(lines) + f"\n\n--- meta/commands/demo-author.md ---\n\n{command}"


def _reason(exc: BaseException) -> str:
    text = str(getattr(exc, "reason", "") or exc) or type(exc).__name__
    return _private(_first_line(text))[:300]


def author(helpers: Any, layer: Path, loaded: Any, recipe: Mapping[str, Any], unit: Mapping[str, Any], kind: str,
           rule: Mapping[str, Any] | None, mat: Mapping[str, Any], tree: Path, where: Path) -> dict[str, Any]:
    """Ask the demo-author for the scene script of one unit: at most two attempts, each a call of the
    layer's own agent through agents.run_prompt (model tiers, budget, transcript, the mock agent).
    {script, by: "agent", attempts, model}; a script that is still not valid, or an agent that cannot
    be asked, gives a note with the reason."""
    modules = runtime(helpers, layer)
    agents, state_module, errors = modules["agents"], modules["state"], modules["errors"]
    adws = [a for a in loaded.ir.get("adws") or [] if isinstance(a, dict) and a.get("name")]
    if not adws:
        return {"script": note(unit, why="the demo-author could not be asked: the layer declares no workflow"),
                "by": "agent", "attempts": 0, "model": ""}
    run = str(unit["ref"]) if unit.get("by") == "run" else hashlib.sha1(str(unit["id"]).encode()).hexdigest()[:8]
    folder = Path(where) / str(unit["id"])
    folder.mkdir(parents=True, exist_ok=True)
    diff_path = folder / "diff.patch"
    diff_path.write_text(unit_diff(Path(loaded.app_root), unit), encoding="utf-8")
    run_dir = Path(layer) / "agents" / run
    had_run_dir = run_dir.exists()
    faults: list[str] = []
    model = ""
    try:
        for attempt in (1, 2):
            state = state_module.ADWState(adw_id=run, adw=str(adws[0]["name"]), source="demo", worktree=str(tree))
            prompt = author_prompt(recipe, unit, kind, rule, mat, Path(tree), Path(layer), faults, str(diff_path))
            try:
                with contextlib.redirect_stdout(sys.stderr):
                    output = agents.run_prompt(loaded, state, STEP, COMMAND, prompt, "base", ReadStack(),
                                               tier_from="demo", directory=folder / f"attempt-{attempt}")
            except errors.StepFailed as exc:
                if "JSON" not in str(exc.reason):           # an answer without a JSON object is an invalid script
                    return {"script": note(unit, why=f"the demo-author could not be asked: {_reason(exc)}"),
                            "by": "agent", "attempts": attempt, "model": model}
                faults = [f"the answer must end with one JSON object in a ```json block ({_reason(exc)})"]
                continue
            except (errors.LayerError, subprocess.TimeoutExpired, OSError) as exc:
                return {"script": note(unit, why=f"the demo-author could not be asked: {_reason(exc)}"),
                        "by": "agent", "attempts": attempt, "model": model}
            model = str((state.agent_calls[-1] if state.agent_calls else {}).get("model") or "")
            try:
                script = json.loads(output)
            except ValueError:
                script = None
            faults = validate(script, recipe, kind)
            if not faults:
                return {"script": script, "by": "agent", "attempts": attempt, "model": model}
        return {"script": note(unit, why=f"the demo-author's script was not valid: {faults[0]}"),
                "by": "agent", "attempts": 2, "model": model}
    finally:
        if not had_run_dir:                                   # a call without a run leaves nothing under agents/<id>
            for directory in (run_dir / "scratch", run_dir):
                with contextlib.suppress(OSError):
                    directory.rmdir()


def _from_scripts(directory: Path, unit: Mapping[str, Any], recipe: Mapping[str, Any], kind: str) -> dict[str, Any]:
    path = Path(directory) / f"{unit['id']}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError:
        return {"script": note(unit, why="no script for this run in --scripts"), "by": "scripts", "attempts": 0, "model": ""}
    except ValueError as exc:
        return {"script": note(unit, why=f"the script in --scripts is not JSON: {exc}"[:200]), "by": "scripts",
                "attempts": 0, "model": ""}
    wrapped = isinstance(data, dict) and isinstance(data.get("script"), dict)
    script = data["script"] if wrapped else data
    by = str(data.get("by") or "scripts") if wrapped else "scripts"
    if by not in ("agent", "scripts"):
        by = "scripts"
    attempts = int(data.get("attempts") or 0) if wrapped and isinstance(data.get("attempts"), int) else 0
    model = str(data.get("model") or "") if wrapped else ""
    faults = validate(script, recipe, kind)
    if faults:
        return {"script": note(unit, why=f"the script in --scripts was not valid: {faults[0]}"), "by": by,
                "attempts": attempts, "model": model}
    return {"script": script, "by": by, "attempts": attempts, "model": model}


def pinned_for(recipe: Mapping[str, Any], unit: Mapping[str, Any]) -> dict[str, Any] | None:
    for scene in recipe.get("scenes") or []:
        source = scene.get("source") or {}
        if source.get("by") == unit.get("by") and str(source.get("ref")) == str(unit.get("ref")):
            return scene
    return None


def generate(helpers: Any, layer: Path, loaded: Any, recipe: Mapping[str, Any], rows: list[Mapping[str, Any]],
             tree: Path, where: Path, scripts: Path | None = None,
             say: Callable[[str], None] | None = None) -> list[dict[str, Any]]:
    """One scene per unit of the plan (`rows`: a unit with its kind, rule, author and material), oldest
    first: {unit, script, by, attempts, model}. A pinned scene is taken as written; a unit of kind
    note, or one over the recipe's #:max-scenes, is a note nobody is asked for; `scripts` takes each
    script from DIR/<unit id>.json; else the demo-author writes it. A note that is answered for a
    unit that wanted a recording, with its reason (`why`), says that reason on its card."""
    rules = list(recipe.get("rules") or [])
    out = []
    for row in rows:
        unit, kind = row, str(row["kind"])
        rule = rules[row["rule"]] if isinstance(row.get("rule"), int) else None
        made: dict[str, Any]
        if row["author"] == "pinned":
            scene = pinned_for(recipe, unit) or {}
            made = {"script": {k: scene.get(k) for k in ("kind", "shows", "note", "steps", "expect")}, "by": "pinned",
                    "attempts": 0, "model": ""}
        elif row.get("over_limit"):
            made = {"script": note(unit, why=f"over the recipe's limit of {recipe.get('maxScenes')} recorded scenes"),
                    "by": "none", "attempts": 0, "model": ""}
        elif kind == "note":
            made = {"script": note(unit, str((rule or {}).get("hint") or "")), "by": "none", "attempts": 0, "model": ""}
        elif scripts is not None:
            made = _from_scripts(scripts, unit, recipe, kind)
        else:
            if say:
                say(f"demo-author: {_words(unit)} ({kind}) — {unit.get('title', '')}")
            made = author(helpers, layer, loaded, recipe, unit, kind, rule, row.get("material") or {}, tree, where)
        script = made["script"]
        if kind != "note" and script.get("kind") == "note" and str(script.get("why") or "").strip():
            made["script"] = {**script, "note": note(unit, why=str(script["why"]))["note"]}
        out.append({"unit": unit, **made})
    return out


# ------------------------------------------------------------------------------------------ the plan

def plan(layer: Path, ir: Mapping[str, Any], from_: str, to: str, promotion_id: str = "",
         load_promotion: Callable[[Path], Any] | None = None, scripts: bool = False,
         matches: Callable[[str, list[str]], bool] | None = None) -> dict[str, Any]:
    """What `al demo` would generate: the two branches (resolved by the layer's own promotion module,
    `load_promotion` being tools/al's layer_promotion_module), the commit range, its units with their
    kind, rule, author (agent | scripts | pinned | none) and material, and the commits in no unit as
    notes. With `promotion_id` the range is the open promotion's: its pinned head and the head TO had
    when it opened."""
    if load_promotion is None:
        raise DemoError("error", "plan needs the layer's promotion module")
    promotion = load_promotion(layer)
    loaded = promotion.ir.load(layer)
    promo = promotion.promotion_for(loaded, from_, to)
    app = Path(loaded.app_root)
    base = head = ""
    from_branch = to_branch = ""
    if promotion_id:
        if not PROMOTION_ID.match(promotion_id):
            raise DemoError("unknown-promotion-run", f"--promotion takes a promotion run's id (8 hexadecimal characters), got {promotion_id!r}")
        path = layer / "agents" / promotion_id / "state.json"
        try:
            info = json.loads(path.read_text()).get("promotion") or {}
        except (OSError, ValueError):
            info = {}
        if info.get("from") != from_ or info.get("to") != to:
            raise DemoError("unknown-promotion-run", f"run {promotion_id} is not a promotion {from_} -> {to} of this layer")
        from_branch, to_branch = str(info.get("from_branch") or ""), str(info.get("to_branch") or "")
        head, base = str(info.get("promoted") or info.get("pinned") or ""), str(info.get("to_head") or "")
    if not (base and head):
        from_branch, to_branch = promotion.resolve_branches(loaded, promo)
        head = _git(app, "rev-parse", "--verify", f"refs/heads/{from_branch}^{{commit}}").strip()
        base = _git(app, "rev-parse", "--verify", f"refs/heads/{to_branch}^{{commit}}").strip()
    recipe = ir.get("demo") or {}
    rules = [r for r in recipe.get("rules") or [] if isinstance(r, dict)]
    range_commits = commits(app, base, head)
    found, loose = units(app, layer, range_commits)
    rows = []
    for unit in found:
        pinned = pinned_for(recipe, unit)
        if pinned:
            kind, rule, who = str(pinned.get("kind")), None, "pinned"
        else:
            kind, rule = kind_for(rules, unit["files"], unit["klass"], matches)
            who = "none" if kind == "note" else "scripts" if scripts else "agent"
        rows.append({**unit, "kind": kind, "rule": rule, "author": who, "over_limit": False,
                     "material": material(layer, app, unit)})
    limit = int(recipe.get("maxScenes") or 12)
    recorded = [row for row in rows if row["kind"] != "note"]
    for row in recorded[:-limit] if len(recorded) > limit else []:        # the newest runs are kept
        if row["author"] != "pinned":
            row["over_limit"], row["author"] = True, "none"
    notes = [{"commit": c["sha"][:7], "subject": c["subject"], "note": NO_VISUAL_CHANGE} for c in loose]
    return {"layer": str(ir.get("name") or ""), "from": from_, "to": to, "from_branch": from_branch,
            "to_branch": to_branch, "base": base, "head": head, "commits": len(range_commits), "units": rows,
            "notes": notes, "required": bool(recipe.get("require"))}


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def notes_line(notes: list[Any]) -> str:
    return f"{_plural(len(notes), 'commit')} without a change: {NO_VISUAL_CHANGE}"


def head_line(p: Mapping[str, Any], left: str, right: str) -> str:
    return (f"demo: {left} -> {right}, {_plural(int(p['commits']), 'commit')}, {_plural(len(p['units']), 'change')}, "
            f"{_plural(len(p['notes']), 'commit')} without one")


def _label(unit: Mapping[str, Any]) -> str:
    return _words(unit)


def plan_lines(p: Mapping[str, Any]) -> list[str]:
    lines = [head_line(p, str(p["from"]), str(p["to"]))]
    for row in p["units"]:
        klass = f" ({row['klass']})" if row.get("klass") else ""
        kind = "note, over the recipe's limit" if row.get("over_limit") else row["kind"]
        pinned = ", pinned" if row.get("author") == "pinned" else ""
        words = material_words(row.get("material") or {})
        lines.append(f"{_label(row)}{klass}: {kind}{pinned} — {row['title']}" + (f" [{', '.join(words)}]" if words else ""))
    lines.append(notes_line(p["notes"]))
    return lines


# ------------------------------------------------------------------------------------------ chapters

def chapters(parts: list[Mapping[str, Any]], lead: float = 0.0) -> list[dict[str, Any]]:
    """One chapter per part of the video, in order: a part is {name, shows, kind, source,
    card_seconds, seconds, assertions}; the first chapter starts after the video's title card
    (`lead` seconds), each next one where the parts before it end (its own card first), rounded to a
    millisecond."""
    out, at = [], float(lead)
    for n, part in enumerate(parts, 1):
        length = float(part.get("card_seconds") or 0) + float(part.get("seconds") or 0)
        results = [a for a in part.get("assertions") or [] if isinstance(a, dict)]
        out.append({"n": n, "start": round(at, 3), "seconds": round(length, 3), "title": str(part.get("shows") or ""),
                    "scene": str(part.get("name") or ""), "kind": str(part.get("kind") or ""),
                    "source": dict(part.get("source") or {}),
                    "assertions": {"passed": sum(1 for a in results if a.get("ok")), "of": len(results)}})
        at += length
    return out


def clock(seconds: float) -> str:
    """m:ss, the whole second a time falls in."""
    whole = int(seconds)
    return f"{whole // 60}:{whole % 60:02d}"


def _cell(text: Any) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def chapters_md(chapter_list: list[Mapping[str, Any]], scene_notes: list[Mapping[str, Any]],
                loose: list[Mapping[str, Any]]) -> str:
    """The chapter list as a table, why each note scene is a note, then the commits in no unit."""
    lines = ["# Review video: chapters", "",
             "| # | Start | Chapter | Kind | Source | Assertions |", "|---|---|---|---|---|---|"]
    for c in chapter_list:
        results = c.get("assertions") or {}
        proved = f"{results.get('passed', 0)}/{results.get('of', 0)}" if results.get("of") else "–"
        source = c.get("source") or {}
        lines.append(f"| {c['n']} | {clock(float(c['start']))} | {_cell(c['title'])} | {_cell(c['kind'])} | "
                     f"{_cell(str(source.get('by', '?')) + ' ' + str(source.get('ref', '?')))} | {proved} |")
    lines += ["", "## Notes", ""]
    lines += [f"- `{n.get('by', '?')} {n.get('ref', '?')}` {n.get('title', '')} — {_first_line(str(n.get('why') or '')) or NOTE_SENTENCE}"
              for n in scene_notes] or ["- (every change of the range was recorded)"]
    lines += ["", "## No visual change", ""]
    lines += [f"- `{n['commit']}` {n['subject']}" for n in loose] or ["- (every commit of the range belongs to a change)"]
    return "\n".join(lines) + "\n"


PATH_KEYS = ("path", "paths", "file", "script", "chapters", "tree")


def _absolute(value: Any, key: str = "") -> str:
    """The first string of a manifest value that is an absolute path or holds the home folder, or ""."""
    home = str(Path.home())
    if isinstance(value, dict):
        return next((bad for k, v in value.items() if (bad := _absolute(v, str(k)))), "")
    if isinstance(value, list):
        return next((bad for v in value if (bad := _absolute(v, key))), "")
    if not isinstance(value, str):
        return ""
    if len(home) > 1 and home in value:
        return value
    if value.startswith("/") and (key in PATH_KEYS or (len(Path(value).parts) > 2 and os.path.exists(value))):
        return value
    return ""


def write_manifest(out: Path, data: Mapping[str, Any]) -> Path:
    """manifest.json in `out` (indent 2, sorted keys). No absolute path may be in it: a manifest that
    would hold one is not written."""
    bad = _absolute(data)
    if bad:
        raise DemoError("manifest", "the manifest would hold a path of this machine and is not written "
                                    f"(a value of {len(bad)} characters starting {_private(bad)[:12]!r})")
    text = json.dumps(data, indent=2, sort_keys=True) + "\n"
    path = Path(out) / "manifest.json"
    path.write_text(text)
    return path


# ------------------------------------------------------------------------------------------ the command

def _chrome() -> str:
    explicit = os.environ.get("AL_DASHBOARD_CHROME")
    if explicit:
        return explicit if Path(explicit).exists() else ""
    return next((found for found in (shutil.which(name) for name in CHROME_NAMES) if found), "")


def _need_tools(helpers: Any, layer: Path, browser: bool) -> None:
    """uv, ffmpeg and ffprobe always; Chrome or Chromium when a browser scene is recorded. Exit 4."""
    tools = helpers.tools_module()
    try:
        tools.need(["uv"], layer)
    except tools.ToolMissing as exc:
        raise DemoError("missing-tool", " ".join(exc.sentences), 4) from exc
    for name in ("ffmpeg", "ffprobe"):
        if not shutil.which(name):
            raise DemoError("missing-tool", f"{name} is not on PATH; install ffmpeg (it brings ffprobe): the recorder "
                                            "encodes and measures the video with it", 4)
    if browser and not _chrome():
        raise DemoError("missing-tool", "Chrome or Chromium is not on PATH (looked for " + ", ".join(CHROME_NAMES)
                        + "); install one or set AL_DASHBOARD_CHROME=/path/to/chrome: a browser scene is recorded in it", 4)


def _out_dir(a: Any, layer: Path, ir: Mapping[str, Any]) -> Path:
    if a.out:
        return Path(a.out).expanduser().resolve()
    storage = ir.get("storage") if isinstance(ir.get("storage"), dict) else {}
    relative = storage.get("dir") if storage.get("kind", "local") == "local" else storage.get("localDir")
    root = layer / str(relative or "artefacts")
    if a.promotion:
        return root / a.promotion / FOLDER
    return root / FOLDER / f"{a.from_}-{a.to}"


def _empty(out: Path) -> None:
    """Empty the output folder. A folder that holds something else than an earlier review video is
    left alone: the command says so instead of deleting it."""
    if out.exists():
        if not out.is_dir():
            raise DemoError("bad-out", f"{out} is not a folder", 2)
        names = [p.name for p in out.iterdir()]
        foreign = [n for n in names if n not in OURS]
        if foreign:
            raise DemoError("bad-out", f"{out} holds files that are not a review video ({', '.join(sorted(foreign)[:3])}"
                                       f"{', …' if len(foreign) > 3 else ''}); give an empty folder", 2)
        for name in names:
            path = out / name
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()
    out.mkdir(parents=True, exist_ok=True)


def _shown(path: Path, layer: Path) -> str:
    """The path as printed: relative to the layer, else to the current folder, else as it is."""
    for base in (layer, Path.cwd()):
        try:
            return path.resolve().relative_to(base.resolve()).as_posix()
        except ValueError:
            continue
    return str(path)


def _timeout() -> float:
    try:
        return max(1.0, float(os.environ.get("AL_DEMO_TIMEOUT") or DEFAULT_TIMEOUT))
    except ValueError:
        return float(DEFAULT_TIMEOUT)


def _record(helpers: Any, layer: Path, job: Mapping[str, Any], scratch: Path) -> dict[str, Any]:
    """Run the recorder on `job`; its result.json. The recorder's own lines go to stderr."""
    job_path = scratch / "job.json"
    job_path.write_text(json.dumps(job, indent=2))
    argv = helpers.tools_module().argv(["uv", "run", "--quiet", str(RECORDER), str(job_path)], layer)
    try:
        cp = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace",
                            timeout=_timeout())
    except subprocess.TimeoutExpired as exc:
        raise DemoError("recorder-failed", f"the recorder did not finish within {int(_timeout())} s "
                                           "(AL_DEMO_TIMEOUT sets the limit)") from exc
    result_path = scratch / "result.json"
    if cp.returncode != 0 or not result_path.is_file():
        tail = "\n".join((cp.stderr or cp.stdout or "").strip().splitlines()[-12:])
        raise DemoError("recorder-failed", f"tools/showcase/review.py exited {cp.returncode}\n{tail}")
    return json.loads(result_path.read_text())


def cli(a: Any, helpers: Any) -> int:
    """The body of `al demo`. `helpers` is tools/al itself (layer_promotion_module, tools_module).
    0: the video was written (a scene that could not be recorded is a note in it), or the range holds
    no change; 1: the command could not do its work (`al demo: <reason>: <message>`); 2: bad use;
    4: a tool is missing."""
    layer = Path(a.layer).resolve()
    try:
        return _cli(a, helpers, layer)
    except DemoError as exc:
        print(f"al demo: {exc.reason}: {exc.message}", file=sys.stderr)
        return exc.code


def _scene_job(scene: Mapping[str, Any], recipe: Mapping[str, Any]) -> dict[str, Any]:
    """What the recorder gets for one scene: the script, the unit's id as its name, the recipe's launch."""
    script = scene["script"]
    return {"name": scene["unit"]["id"], "kind": script.get("kind"), "shows": script.get("shows") or "",
            "note": script.get("note") or "", "steps": list(script.get("steps") or []),
            "expect": list(script.get("expect") or []), "fixture": recipe.get("fixture") or "",
            "start": recipe.get("start") or "", "url": recipe.get("url") or "",
            "viewport": list(recipe.get("viewport") or []), "readyTimeout": recipe.get("readyTimeout") or 60,
            "programs": list(recipe.get("programs") or [])}


def _cli(a: Any, helpers: Any, layer: Path) -> int:
    ir_path = layer / "agentic-layer.json"
    if not ir_path.is_file():
        raise DemoError("not-generated", f"{layer} is not a generated layer: run `al gen {layer}` first")
    ir = json.loads(ir_path.read_text())
    recipe = ir.get("demo")
    if not isinstance(recipe, dict):
        raise DemoError("no-demo", "the layer declares no (demo …) clause")
    if "rules" not in recipe:
        raise DemoError("not-generated", f"{layer} was generated before the demo recipe: run `al gen {layer}`")
    scripts_arg = getattr(a, "scripts", None) or os.environ.get("AL_DEMO_SCRIPTS") or ""
    scripts = Path(scripts_arg).expanduser().resolve() if scripts_arg else None
    if scripts is not None and not scripts.is_dir():
        raise DemoError("bad-scripts", f"--scripts {scripts_arg} is not a folder", 2)
    modules = runtime(helpers, layer)
    promotion = modules["promotion"]
    try:
        p = plan(layer, ir, a.from_, a.to, a.promotion or "", load_promotion=lambda _layer: promotion,
                 scripts=scripts is not None, matches=modules["affected"].matches)
    except promotion.PromotionError as exc:
        raise DemoError(exc.reason, exc.message) from exc
    except DemoError:
        raise
    except Exception as exc:  # the layer's LayerError (a broken IR, a missing branch): its own words
        if type(exc).__name__ != "LayerError":
            raise
        raise DemoError("error", str(exc)) from exc
    if a.list:
        print(json.dumps(p, sort_keys=True) if a.json else "\n".join(plan_lines(p)))
        return 0

    rows = p["units"]
    # a browser is needed for what will be recorded in one: known now for an authored or pinned scene,
    # and after the scripts are read for --scripts
    _need_tools(helpers, layer, any(row["kind"] == "browser" and row["author"] in ("agent", "pinned") for row in rows))
    out = _out_dir(a, layer, ir)
    _empty(out)
    loaded = promotion.ir.load(layer)
    app = Path(loaded.app_root)
    where = (layer / "agents" / a.promotion / "demo-author") if a.promotion else out / "authors"
    scratch = Path(tempfile.mkdtemp(prefix="al-demo-"))
    result: dict[str, Any] = {}
    scenes: list[dict[str, Any]] = []
    try:
        if a.worktree:
            tree, tree_kind = Path(a.worktree).expanduser().resolve(), "given"
            if not tree.is_dir():
                raise DemoError("bad-worktree", f"--worktree {a.worktree} is not a folder", 2)
        else:
            tree, tree_kind = scratch / "tree", "export"
            export_tree(app, p["head"], tree)
        scenes = generate(helpers, layer, loaded, recipe, rows, tree, where, scripts,
                          say=lambda line: print(line, file=sys.stderr, flush=True))
        _need_tools(helpers, layer, any(scene["script"].get("kind") == "browser" for scene in scenes))
        (out / "scripts").mkdir(exist_ok=True)
        for scene in scenes:
            unit = scene["unit"]
            (out / "scripts" / f"{unit['id']}.json").write_text(json.dumps(
                {"script": scene["script"], "by": scene["by"], "attempts": scene["attempts"], "model": scene["model"],
                 "unit": {"id": unit["id"], "by": unit["by"], "ref": unit["ref"], "title": _private(unit["title"]),
                          "klass": unit["klass"], "commits": [c[:7] for c in unit["commits"]], "files": unit["files"]}},
                indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
        if scenes:
            job = {"layer": p["layer"], "tree": str(tree), "out": str(out),
                   "title": f"{p['layer']}: {p['from']} → {p['to']}",
                   "subtitle": f"{_plural(len(rows), 'change')}, {_plural(int(p['commits']), 'commit')}",
                   "scenes": [_scene_job(scene, recipe) for scene in scenes],
                   "subjects": [n["subject"] for n in p["notes"]]}
            result = _record(helpers, layer, job, scratch)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)

    recorded = {str(s.get("name")): s for s in result.get("scenes") or [] if isinstance(s, dict)}
    subjects = list(result.get("subjects") or [])
    notes = [{**n, "subject": subjects[i] if i < len(subjects) else (n["subject"] if not scenes else SUBJECT_NOT_SHOWN)}
             for i, n in enumerate(p["notes"])]
    video = result.get("video") if isinstance(result.get("video"), dict) else None
    if scenes and not video:
        raise DemoError("recorder-failed", "the recorder wrote no video")
    title_seconds = float(result.get("title_seconds") or 0)
    scene_rows, parts = [], []
    for scene in scenes:
        unit, script = scene["unit"], scene["script"]
        got = recorded.get(unit["id"], {})
        is_recorded = got.get("status") == "passed" and script.get("kind") != "note"
        why = "" if is_recorded else _private(str(script.get("why") or "") if script.get("kind") == "note"
                                              else str(got.get("why") or "the scene was not recorded"))
        title = _private(str(got.get("shows") or script.get("shows") or unit["title"]), f"Change {unit['id']}")
        row = {"name": unit["id"], "by": unit["by"], "ref": unit["ref"], "title": title, "klass": unit["klass"],
               "kind": script.get("kind") if is_recorded else "note", "wanted": unit["kind"], "rule": unit["rule"],
               "status": "recorded" if is_recorded else "note", "why": why,
               "author": {"by": scene["by"], "attempts": scene["attempts"], "model": scene["model"]},
               "sources": sources(unit.get("material") or {}, scene["by"]),
               "commits": [c[:7] for c in unit["commits"]], "start": None,
               "card_seconds": float(got.get("card_seconds") or 0),
               "seconds": float(got.get("seconds") or 0) if is_recorded else 0,
               "file": str(got.get("file") or "") if is_recorded else "",
               "sha256": str(got.get("sha256") or "") if is_recorded else "",
               "script": f"scripts/{unit['id']}.json", "assertions": list(got.get("assertions") or []),
               "note": str(got.get("note") or script.get("note") or "") if not is_recorded else ""}
        scene_rows.append(row)
        parts.append({"name": row["name"], "shows": row["title"], "kind": row["kind"],
                      "source": {"by": unit["by"], "ref": unit["ref"]}, "card_seconds": row["card_seconds"],
                      "seconds": row["seconds"], "assertions": row["assertions"] if is_recorded else []})
    chapter_list = chapters(parts, lead=title_seconds)
    for row, chapter in zip(scene_rows, chapter_list):
        row["start"] = chapter["start"]
    (out / "chapters.json").write_text(json.dumps(
        {"video": video["file"] if video else "", "seconds": video["seconds"] if video else 0,
         "title_seconds": title_seconds, "chapters": chapter_list}, indent=2, sort_keys=True) + "\n")
    scene_notes = [{"by": r["by"], "ref": r["ref"], "title": r["title"], "why": r["why"] or r["note"]}
                   for r in scene_rows if r["status"] == "note"]
    (out / "chapters.md").write_text(chapters_md(chapter_list, scene_notes, notes))
    status = "passed" if video else "empty"
    manifest = {"version": 2, "layer": p["layer"], "from": p["from"], "to": p["to"], "from_branch": p["from_branch"],
                "to_branch": p["to_branch"], "promotion": a.promotion or "", "tree": tree_kind,
                "range": {"base": p["base"], "head": p["head"], "commits": p["commits"]}, "status": status,
                "video": video, "title_seconds": title_seconds, "scenes": scene_rows, "notes": notes,
                "chapters": "chapters.json", "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    write_manifest(out, manifest)

    print(head_line(p, p["from_branch"], p["to_branch"]))
    for row in scene_rows:
        label = f"{row['by']} {row['ref']}"
        if row["status"] == "recorded":
            print(f"{label} ({row['kind']}): recorded, {row['card_seconds'] + row['seconds']:.1f} s — {row['title']}")
        elif row["why"] and row["wanted"] != "note":
            print(f"{label} ({row['wanted']}): NOT RECORDED — {_first_line(row['why'])}; shown as a note")
        else:
            print(f"{label}: note — {row['note'] or NOTE_SENTENCE}")
    if notes:
        print(notes_line(notes))
    if video:
        print(f"video: {_shown(out / video['file'], layer)} ({video['seconds']:.1f} s, sha256 {video['sha256'][:12]}…)")
    else:
        print("video: none (the range holds no run and no pull request)")
    print(f"chapters: {_shown(out / 'chapters.md', layer)}")
    if a.json:
        print(json.dumps({**manifest, "dir": _shown(out, layer)}, sort_keys=True))
    return 0
