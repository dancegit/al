"""`al demo LAYER --from FROM --to TO`: the demo video of a promotion, generated from what is promoted.

The layer's (demo …) clause is a recipe; no scene is written anywhere in these tests' layers. The
fixture `promoted` is an application with three unrelated runs on `dev` (a page, a command line tool,
a library fix), a pull request and a plain commit.

The first tests need racket and git only: the compiler's sentence through `al compile` and `al check`,
the units of a commit range, the kind each gets by the recipe, a unit's material, the validation of a
scene script, what `--list` says, the demo-author through the mock agent, the chapter arithmetic, the
sentences when the command cannot start, and that it only reads git. The others record for real
through the recorder (tools/showcase/review.py, started by `al demo` with uv as tools/al's own scripts
are) from fixed scripts (`--scripts`): a page served from 127.0.0.1 in the host's Chrome or Chromium
with a mouse drag, a command run for real, the join with its title card. They skip with the reason
when ffmpeg, ffprobe or a browser is missing. No test calls a model, nothing is downloaded by the
tests and nothing but 127.0.0.1 is opened.
"""
from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import AL, LAYER_TEMPLATE, ROOT, al, commit, git, sh

sys.path.insert(0, str(ROOT / "tools"))
import al_demo  # noqa: E402
from fake_exec import write_executable  # noqa: E402

PAGE = Path(__file__).resolve().parent / "data" / "demo" / "page.html"
STAGES = ('  (stage dev #:branch "dev" #:from main)\n'
          '  (stage main #:branch "main" #:accepts () #:agents-may-merge #f)\n')
RECIPE = """  (demo{require}
    #:start "python3 -m http.server {{port}} --bind 127.0.0.1 --directory web"
    #:url "http://127.0.0.1:{{port}}/"
    #:programs ("python3")
    #:focus ("The pad is the only page; its test is tests/e2e/pad.spec.js.")
    (show browser #:paths ("web/**") #:hint "Show the drag on the pad.")
    (show terminal #:paths ("cli/**"))
    (show note #:paths ("docs/**")))
"""
PAD_SCRIPT = {"kind": "browser", "shows": "Draw on the pad",
              "steps": [{"do": "navigate", "text": "/"},
                        {"do": "drag", "selector": "#pad", "points": [[40, 40], [200, 120], [420, 60]],
                         "caption": "Drag across the pad"},
                        {"do": "wait-for", "text": "drawn"},
                        {"do": "pause", "seconds": 1}],
              "expect": [{"that": "visible", "selector": "#out.done"}, {"that": "text", "text": "drawn"}]}
TOOL_SCRIPT = {"kind": "terminal", "shows": "The tool says its version",
               "steps": [{"do": "run", "text": "python3 cli/tool.py --version", "caption": "The new flag"}],
               "expect": [{"that": "exit", "code": 0}, {"that": "output", "text": "tool 1.2"}]}
HINT = "Interaction: drag on #pad.\nWhere: the page at /.\nResult: \"drawn N points\" appears under the pad."


def recipe(require: str = "") -> str:
    return RECIPE.format(require=require)


def layer_text(demo: str, placement: str = "(layer sibling)") -> str:
    """The test layer with the stages dev and main and the recipe `demo` (may be empty)."""
    text = LAYER_TEMPLATE.format(root="../notes", placement=placement + "\n" + STAGES.rstrip("\n"))
    head, _sep, _tail = text.rpartition(")")        # the demo clause goes last, inside (agentic-layer …)
    return head.rstrip("\n") + ("\n" + demo.rstrip("\n") if demo else "") + ")\n"


def build_app(tmp_path: Path) -> Path:
    """An application with `main` and `dev`. On dev, which main lacks (6 commits):

      feature: draw on the pad [adw 0000aaaa]        web/index.html (the pad), two more pages, tests/e2e/pad.spec.js
      chore: the version flag                        cli/tool.py, on a branch merged with
      Merge run 0000bbbb (version flag) into dev       a merge commit that names the run
      bug: cache per key [adw 0000cccc]              lib/cache.py
      docs: typo                                     docs/readme.md; its body quotes a commit hash
      Fix the footer (#7)                            footer.txt
    """
    app = tmp_path / "notes"
    app.mkdir()
    git(app, "init", "-q", "-b", "main")
    (app / "app.py").write_text("NOTES = []\n")
    write_executable(app / "test.sh", "#!/bin/sh\npython3 -c 'import app'\n")
    (app / ".gitignore").write_text("__pycache__/\n")
    commit(app, "the app")
    git(app, "checkout", "-q", "-b", "dev")
    (app / "web").mkdir()
    shutil.copyfile(PAGE, app / "web" / "index.html")
    (app / "web" / "throws.html").write_text(
        "<!doctype html><title>t</title><link rel='icon' href='data:,'><h1>Broken</h1>"
        "<script>throw new Error('boom on load')</script>\n")
    (app / "web" / "private.html").write_text(
        "<!doctype html><title>t</title><link rel='icon' href='data:,'><h1>Paths</h1>"
        "<p>drawn in /home/someone/x</p><p id='out' class='done'>drawn</p><canvas id='pad' width='600' height='300'></canvas>\n")
    (app / "tests" / "e2e").mkdir(parents=True)
    (app / "tests" / "e2e" / "pad.spec.js").write_text("// drag on #pad, then #out.done says: drawn N points\n")
    commit(app, "feature: draw on the pad [adw 0000aaaa]")
    git(app, "checkout", "-q", "-b", "run-bbbb")
    (app / "cli").mkdir()
    (app / "cli" / "tool.py").write_text("import sys\nif '--version' in sys.argv:\n    print('tool 1.2')\n")
    commit(app, "chore: the version flag")
    git(app, "checkout", "-q", "dev")
    git(app, "-c", "user.name=t", "-c", "user.email=t@t", "merge", "--no-ff", "-q", "-m",
        "Merge run 0000bbbb (version flag) into dev", "run-bbbb")
    git(app, "branch", "-q", "-D", "run-bbbb")
    (app / "lib").mkdir()
    (app / "lib" / "cache.py").write_text("CACHE = {}\n")
    commit(app, "bug: cache per key [adw 0000cccc]")
    (app / "docs").mkdir()
    (app / "docs" / "readme.md").write_text("# Notes\n")
    git(app, "add", "-A")
    git(app, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "docs: typo", "-m",
        "The word was wrong since 1234abcd.")
    (app / "footer.txt").write_text("footer\n")
    commit(app, "Fix the footer (#7)")
    git(app, "checkout", "-q", "-b", "work", "main")     # neither stage branch is checked out
    return app


def leave_material(layer: Path) -> None:
    """What the runs left in the layer: everything for 0000aaaa, a bare run folder for 0000bbbb,
    nothing for 0000cccc."""
    (layer / "specs").mkdir(exist_ok=True)
    (layer / "specs" / "feature-0000aaaa-draw-on-the-pad.md").write_text(
        "# Feature: draw on the pad\n\n## Checkable results\n\n- A drag on the pad draws a line and says how many points.\n")
    (layer / "docs").mkdir(exist_ok=True)
    (layer / "docs" / "feature-0000aaaa-draw-on-the-pad.md").write_text(
        f"# Draw on the pad\n\n## Overview\nA sketch pad.\n\n## Demo hint\n{HINT}\n\n## Proof / Artefacts\n- none\n")
    run = layer / "agents" / "0000aaaa"
    run.mkdir(parents=True, exist_ok=True)
    (layer / "artefacts" / "0000aaaa").mkdir(parents=True, exist_ok=True)
    (layer / "artefacts" / "0000aaaa" / "pad.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (run / "state.json").write_text(json.dumps({"adw_id": "0000aaaa", "klass": "feature", "artefacts": [
        {"type": "image", "path": "artefacts/0000aaaa/pad.png", "step": "test"},
        {"type": "log", "path": "artefacts/0000aaaa/test.log", "step": "test"}]}))
    (run / "request.md").write_text("Let people draw on the pad\n\nWith the mouse.\n")
    other = layer / "agents" / "0000bbbb"
    other.mkdir(parents=True, exist_ok=True)
    (other / "state.json").write_text(json.dumps({"adw_id": "0000bbbb", "klass": "chore"}))


def make_layer(tmp_path: Path, demo: str | None = None, app: Path | None = None,
               placement: str = "(layer sibling)") -> tuple[Path, Path]:
    app = app or build_app(tmp_path)
    layer = tmp_path / "notes.al"
    layer.mkdir(exist_ok=True)
    (layer / "agentic.rkt").write_text(layer_text(recipe() if demo is None else demo, placement))
    al("gen", layer)
    leave_material(layer)
    return app, layer


def write_scripts(tmp_path: Path, **scripts: dict) -> Path:
    """tmp_path/scripts with one fixed scene script per run: by default the pad (0000aaaa) and the tool
    (0000bbbb); a keyword `r0000aaaa={…}` replaces one, `r0000aaaa=None` leaves it out."""
    directory = tmp_path / "scripts"
    directory.mkdir(exist_ok=True)
    chosen = {"0000aaaa": PAD_SCRIPT, "0000bbbb": TOOL_SCRIPT, **{k.lstrip("r"): v for k, v in scripts.items()}}
    for run, script in chosen.items():
        if script is not None:
            (directory / f"{run}.json").write_text(json.dumps(script))
    return directory


@pytest.fixture
def promoted(tmp_path: Path) -> tuple[Path, Path, Path]:
    """(the application, its generated layer with the recipe, the folder of fixed scripts)."""
    app, layer = make_layer(tmp_path)
    return app, layer, write_scripts(tmp_path)


def tool():
    """tools/al loaded as a module (it has no .py suffix): what `al demo` hands to al_demo.cli."""
    loader = importlib.machinery.SourceFileLoader("al_tool_for_demo", str(AL))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = module
    loader.exec_module(module)
    return module


def recipe_of(layer: Path) -> dict:
    return json.loads((layer / "agentic-layer.json").read_text())["demo"]


def refs(app: Path) -> tuple[str, str]:
    return (git(app, "for-each-ref", "--format=%(refname) %(objectname)"), git(app, "worktree", "list", "--porcelain"))


def need_video_tools() -> None:
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            pytest.skip(f"{tool} is not on PATH: the recorder encodes and measures the video with it")


def chrome() -> str:
    """The rule of tools/showcase/browser_clips.chrome_path."""
    explicit = os.environ.get("AL_DASHBOARD_CHROME")
    if explicit:
        return explicit if Path(explicit).exists() else ""
    return next((found for found in (shutil.which(n) for n in al_demo.CHROME_NAMES) if found), "")


def need_browser() -> None:
    need_video_tools()
    if not chrome():
        pytest.skip("no Chrome or Chromium on PATH (set AL_DASHBOARD_CHROME): a browser scene is recorded in it")


def probe(path: Path) -> dict[str, str]:
    cp = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames", "-show_entries",
                         "stream=codec_name,width,height,nb_read_frames:format=duration", "-of",
                         "default=noprint_wrappers=1", str(path)], capture_output=True, text=True, check=True)
    return dict(line.split("=", 1) for line in cp.stdout.splitlines() if "=" in line)


def frame_png(video: Path, at: float, target: Path) -> bytes:
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{at:.3f}", "-i", str(video), "-frames:v", "1", "-update", "1",
                    str(target)], check=True, capture_output=True)
    return target.read_bytes()


def record(layer: Path, out: Path, *extra: str, ok: bool = True) -> tuple[subprocess.CompletedProcess, dict]:
    cp = al("demo", layer, "--from", "dev", "--to", "main", "--out", out, "--json", *extra, ok=False, timeout=900)
    if ok:
        assert cp.returncode == 0, cp.stdout + cp.stderr
    manifest = json.loads((out / "manifest.json").read_text()) if (out / "manifest.json").is_file() else {}
    return cp, manifest


# ------------------------------------------------------------------------------------------ racket and git only

UNKNOWN_STEP = "expected one of: navigate, click, drag, type, key, wait-for, pause, run, got fly"


def test_al_compile_rejects_a_bad_recipe_with_a_sentence(tmp_path):
    bad = recipe().replace('#:programs ("python3")', '#:programs ("python3") #:steps (navigate fly)')
    layer = tmp_path / "bad.al"
    layer.mkdir()
    (layer / "agentic.rkt").write_text(layer_text(bad))
    cp = al("compile", layer, ok=False)
    assert cp.returncode != 0
    assert UNKNOWN_STEP in cp.stdout + cp.stderr, cp.stdout + cp.stderr
    assert "(demo …) #:steps" in cp.stdout + cp.stderr
    # a layer that was generated, then got a bad rule: `al check` reports the compiler's sentence
    _app, good = make_layer(tmp_path)
    (good / "agentic.rkt").write_text(layer_text(recipe().replace("(show terminal", "(show film")))
    checked = al("check", good, ok=False)
    assert checked.returncode != 0
    assert "(demo …) rule 2 (show film …) #:kind: expected one of: browser, terminal, note, got film" in (
        checked.stdout + checked.stderr), checked.stdout + checked.stderr


def test_units_are_the_runs_and_pull_requests_of_the_range(promoted):
    app, layer, _scripts = promoted
    found = al_demo.commits(app, "main", "dev")
    assert len(found) == 6 and all(re.fullmatch(r"[0-9a-f]{40}", c["sha"]) for c in found)
    assert found[0]["subject"] == "feature: draw on the pad [adw 0000aaaa]"      # oldest first
    by_subject = {c["subject"]: c["sha"] for c in found}
    units, loose = al_demo.units(app, layer, found)
    assert [(u["by"], u["ref"], u["id"]) for u in units] == [
        ("run", "0000aaaa", "0000aaaa"), ("run", "0000bbbb", "0000bbbb"), ("run", "0000cccc", "0000cccc"),
        ("pr", "7", "pr-7")]                                                     # in the order they landed
    pad, flag, cache, footer = units
    assert pad["commits"] == [by_subject["feature: draw on the pad [adw 0000aaaa]"]]
    # the merge commit names the run and brings the commit it merged, which names nothing
    assert set(flag["commits"]) == {by_subject["Merge run 0000bbbb (version flag) into dev"],
                                    by_subject["chore: the version flag"]}
    assert flag["files"] == ["cli/tool.py"] and cache["files"] == ["lib/cache.py"] and footer["files"] == ["footer.txt"]
    assert pad["files"] == ["tests/e2e/pad.spec.js", "web/index.html", "web/private.html", "web/throws.html"]
    assert [u["klass"] for u in units] == ["feature", "chore", "bug", ""]        # state, state, the subject, none
    assert [u["title"] for u in units] == ["Draw on the pad", "the version flag", "cache per key", "Fix the footer"]
    # `docs: typo` is in no unit, and the commit hash its body quotes (8 hex characters) is no run
    assert [c["subject"] for c in loose] == ["docs: typo"]
    assert "1234abcd" not in {u["ref"] for u in units}
    covered = [sha for u in units for sha in u["commits"]] + [c["sha"] for c in loose]
    assert sorted(covered) == sorted(c["sha"] for c in found)
    # without the layer's record of run 0000bbbb, its hand-written merge subject alone makes no unit
    shutil.rmtree(layer / "agents" / "0000bbbb")
    fewer, more_loose = al_demo.units(app, layer, found)
    assert [u["id"] for u in fewer] == ["0000aaaa", "0000cccc", "pr-7"]
    assert "chore: the version flag" in [c["subject"] for c in more_loose]
    assert al_demo.cut("word " * 30) == ("word " * 12).strip() + "…" and len(al_demo.cut("x" * 100)) == 64


def test_kind_follows_the_recipe_rules_first_match_wins(promoted):
    _app, layer, _scripts = promoted
    rules = recipe_of(layer)["rules"]
    assert [r["kind"] for r in rules] == ["browser", "terminal", "note"]
    assert al_demo.kind_for(rules, ["tests/e2e/pad.spec.js", "web/index.html"], "feature") == ("browser", 0)
    assert al_demo.kind_for(rules, ["cli/tool.py"], "chore") == ("terminal", 1)
    assert al_demo.kind_for(rules, ["docs/readme.md"], "") == ("note", 2)
    assert al_demo.kind_for(rules, ["lib/cache.py"], "bug") == ("note", None)             # no rule: a note
    assert al_demo.kind_for(rules, ["cli/tool.py", "web/index.html"], "feature") == ("browser", 0)   # the first rule wins
    assert al_demo.kind_for(list(reversed(rules)), ["docs/a.md", "web/index.html"], "feature") == ("note", 0)
    bugs_only = [{"kind": "terminal", "paths": ["lib/**"], "classes": ["bug"], "hint": ""},
                 {"kind": "browser", "paths": [], "classes": ["feature"], "hint": ""}]
    assert al_demo.kind_for(bugs_only, ["lib/cache.py"], "bug") == ("terminal", 0)
    assert al_demo.kind_for(bugs_only, ["lib/cache.py"], "feature") == ("browser", 1)     # no #:paths: any path
    assert al_demo.kind_for(bugs_only, ["lib/cache.py"], "chore") == ("note", None)
    assert al_demo.kind_for([], ["web/index.html"], "feature") == ("note", None)


def test_material_is_what_the_run_left(promoted):
    app, layer, _scripts = promoted
    units, _loose = al_demo.units(app, layer, al_demo.commits(app, "main", "dev"))
    pad, _flag, cache, footer = units
    mat = al_demo.material(layer, app, pad)
    spec = layer / "specs" / "feature-0000aaaa-draw-on-the-pad.md"
    assert mat["spec"] == {"path": "specs/feature-0000aaaa-draw-on-the-pad.md",
                           "sha256": hashlib.sha256(spec.read_bytes()).hexdigest()}
    assert mat["document"]["path"] == "docs/feature-0000aaaa-draw-on-the-pad.md"
    assert mat["hint"] == HINT
    assert mat["request"].splitlines()[0] == "Let people draw on the pad"
    assert mat["files"] == pad["files"] and mat["tests"] == ["tests/e2e/pad.spec.js"]
    assert [s["path"] for s in mat["screenshots"]] == ["artefacts/0000aaaa/pad.png"]     # the image, not the log
    assert [c["subject"] for c in mat["commits"]] == ["feature: draw on the pad [adw 0000aaaa]"]
    assert all(len(c["commit"]) == 7 for c in mat["commits"])
    assert al_demo.material_words(mat) == ["spec", "document", "hint", "1 test", "1 screenshot"]
    bare = al_demo.material(layer, app, cache)                              # a run that left nothing
    assert bare == {"spec": None, "document": None, "hint": "", "request": "", "files": ["lib/cache.py"], "tests": [],
                    "screenshots": [], "commits": bare["commits"]} and len(bare["commits"]) == 1
    assert al_demo.material(layer, app, footer)["spec"] is None             # a pull request: commits and files
    for found in (mat, bare):
        text = json.dumps(found)
        assert str(layer) not in text and str(app) not in text and '"/' not in text      # no absolute path
    assert al_demo.hint_of("# T\n\n## Demo hint\nnone\n\n## Proof\n") == ""
    assert al_demo.hint_of("# T\n\n## Demo hint\n\n## Proof\n") == "" and al_demo.hint_of("# T\n") == ""
    assert len(al_demo.hint_of("## Demo hint\n" + "x" * 2000)) == 600
    sources = al_demo.sources(mat, "agent")
    assert [s["what"] for s in sources] == ["spec", "document", "hint", "request", "tests", "screenshots", "diff"]
    assert [s["what"] for s in al_demo.sources(bare, "none")] == ["diff"]


def test_script_validation_names_each_fault(promoted):
    _app, layer, _scripts = promoted
    rec = recipe_of(layer)

    def faults(change: dict, base: dict = PAD_SCRIPT, kind: str = "browser", recipe: dict = rec) -> str:
        return " | ".join(al_demo.validate({**base, **change}, recipe, kind))

    assert al_demo.validate(PAD_SCRIPT, rec, "browser") == []
    assert al_demo.validate(TOOL_SCRIPT, rec, "terminal") == []
    a_note = {"kind": "note", "shows": "Cache per key", "note": "A fix in the library: nothing changes on screen."}
    assert al_demo.validate(a_note, rec, "browser") == [] and al_demo.validate(a_note, rec, "terminal") == []
    assert ("unknown step fly; steps are navigate, click, drag, type, key, wait-for, pause (browser) and run (terminal)"
            in faults({"steps": [{"do": "fly", "text": "x"}]}))
    fewer = {**rec, "steps": ["navigate", "wait-for"]}
    assert "step drag is not among the recipe's #:steps (navigate, wait-for)" in faults({}, recipe=fewer)
    assert "a browser scene needs at least one assertion (visible or text)" in faults({"expect": []})
    assert "assertion text is not among the recipe's #:assertions (visible)" in faults({}, recipe={**rec, "assertions": ["visible"]})
    assert "sh is not one of the recipe's #:programs (python3)" in faults(
        {"steps": [{"do": "run", "text": "sh -c 'touch x'"}]}, TOOL_SCRIPT, "terminal")
    for operator, command in ((";", "python3 a.py ; python3 b.py"), ("|", "python3 a.py | python3 b.py"),
                              ("$(id)", "python3 a.py $(id)")):
        assert f"no shell operators (got {operator})" in faults({"steps": [{"do": "run", "text": command}]},
                                                                TOOL_SCRIPT, "terminal")
    assert "the command cannot be split into words" in faults({"steps": [{"do": "run", "text": "python3 'x"}]},
                                                              TOOL_SCRIPT, "terminal")
    for target in ("http://example.org/x", "//example.org/x", "file:///etc/passwd"):
        assert "navigate stays on the recipe's own host" in faults({"steps": [{"do": "navigate", "text": target}]}), target
    assert faults({"steps": [{"do": "navigate", "text": "http://127.0.0.1:{port}/#/x"}, {"do": "navigate", "text": "/#/y"}]}) == ""
    assert "drag needs at least two [X, Y] points" in faults({"steps": [{"do": "drag", "selector": "#pad", "points": [[1, 2]]}]})
    assert "points are [X, Y] pairs of integers ≥ 0" in faults(
        {"steps": [{"do": "drag", "selector": "#pad", "points": [[1, 2], [-1, 3]]}]})
    assert "wait-for takes exactly one of selector and text" in faults(
        {"steps": [{"do": "wait-for", "selector": "a", "text": "b"}]})
    assert "pause is above 0 and at most 30 seconds" in faults({"steps": [{"do": "pause", "seconds": 31}]})
    assert "a caption is one line of at most 90 characters" in faults(
        {"steps": [{"do": "click", "selector": "a", "caption": "x" * 91}]})
    assert "shows must be one line of at most 64 characters (got 65)" in faults({"shows": "x" * 65})
    assert "shows is missing" in faults({"shows": ""})
    assert "this change gets a browser scene by the recipe's rules; a terminal script is not taken" in faults(
        {}, TOOL_SCRIPT, "browser")
    assert "unknown key frames; a script has: kind, shows, note, steps, expect, why" in faults({"frames": 3})
    assert "step 1 (click): unknown key button" in faults({"steps": [{"do": "click", "selector": "a", "button": "right"}]})
    assert "assertion 1 (text): unknown key regex" in faults({"expect": [{"that": "text", "text": "a", "regex": True}]})
    assert "is an assertion of a terminal scene; this is a browser scene" in faults({"expect": [{"that": "exit", "code": 0}]})
    assert "a note has neither steps nor assertions" in faults({"kind": "note", "note": "n"})
    assert "note must be one line of at most 90 characters" in faults({"note": "x" * 91}, a_note)
    assert "kind must be one of browser, terminal, note" in faults({"kind": "film"})
    assert al_demo.validate([PAD_SCRIPT], rec, "browser") == ["a scene script is one JSON object"]


def test_list_shows_what_would_be_generated_and_asks_no_one(promoted):
    app, layer, _scripts = promoted
    before = sorted(p.name for p in (layer / "agents").iterdir())
    cp = al("demo", layer, "--from", "dev", "--to", "main", "--list", "--json")
    plan = json.loads(cp.stdout)
    assert plan["commits"] == 6 and plan["from_branch"] == "dev" and plan["to_branch"] == "main"
    assert plan["required"] is False
    assert [(u["id"], u["kind"], u["author"], u["rule"]) for u in plan["units"]] == [
        ("0000aaaa", "browser", "agent", 0), ("0000bbbb", "terminal", "agent", 1), ("0000cccc", "note", "none", None),
        ("pr-7", "note", "none", None)]
    assert plan["units"][0]["material"]["hint"] == HINT
    assert plan["units"][0]["material"]["spec"]["path"] == "specs/feature-0000aaaa-draw-on-the-pad.md"
    assert plan["notes"] == [{"commit": plan["notes"][0]["commit"], "subject": "docs: typo", "note": "no visual change"}]
    range_commits = [c["sha"] for c in al_demo.commits(app, "main", "dev")]
    in_units = [sha for u in plan["units"] for sha in u["commits"]]
    in_notes = [next(sha for sha in range_commits if sha.startswith(n["commit"])) for n in plan["notes"]]
    assert sorted(in_units + in_notes) == sorted(range_commits)           # every commit, in exactly one place
    assert not set(in_units) & set(in_notes)
    text = al("demo", layer, "--from", "dev", "--to", "main", "--list").stdout.splitlines()
    assert text == [
        "demo: dev -> main, 6 commits, 4 changes, 1 commit without one",
        "run 0000aaaa (feature): browser — Draw on the pad [spec, document, hint, 1 test, 1 screenshot]",
        "run 0000bbbb (chore): terminal — the version flag",
        "run 0000cccc (bug): note — cache per key",
        "pr 7: note — Fix the footer",
        "1 commit without a change: no visual change"]
    # nothing was written and no agent ran
    assert not (layer / "artefacts" / "review-video").exists()
    assert sorted(p.name for p in (layer / "agents").iterdir()) == before
    assert not (layer / "agents" / "0000cccc").exists()
    # a recipe that records at most one scene: the newest run keeps it, the older becomes a note that says so
    (layer / "agentic.rkt").write_text(layer_text(recipe().replace('#:programs ("python3")',
                                                                   '#:programs ("python3") #:max-scenes 1')))
    al("gen", layer)
    limited = al("demo", layer, "--from", "dev", "--to", "main", "--list").stdout.splitlines()
    assert limited[1].startswith("run 0000aaaa (feature): note, over the recipe's limit — Draw on the pad")
    assert limited[2] == "run 0000bbbb (chore): terminal — the version flag"


def mock_layer(tmp_path: Path) -> tuple[Path, Path]:
    """The promoted layer with the mock agent as its only agent (as tests/tools/conftest.py declares it)."""
    return make_layer(tmp_path, placement="(layer sibling)\n  (agent mock #:id mock)")


def ask(tmp_path: Path, app: Path, layer: Path, answer: dict) -> dict:
    (layer / "mock").mkdir(exist_ok=True)
    (layer / "mock" / "demo-author.json").write_text(json.dumps({"output": "```json\n" + json.dumps(answer) + "\n```"}))
    helpers = tool()
    modules = al_demo.runtime(helpers, layer)
    loaded = modules["ir"].load(layer)
    rec = recipe_of(layer)
    units, _loose = al_demo.units(app, layer, al_demo.commits(app, "main", "dev"))
    pad = units[0]
    return al_demo.author(helpers, layer, loaded, rec, pad, "browser", rec["rules"][0], al_demo.material(layer, app, pad),
                          app, tmp_path / "authors")


@pytest.fixture
def layer_runtime_in_process():
    """`al_demo.author` imports the layer's own runtime (adw_modules) into this process, as `al demo`
    does in its own. Afterwards nothing of it is left for the tests that follow in this worker."""
    path = list(sys.path)
    yield
    al_demo._RUNTIME.clear()
    for name in [n for n in sys.modules if n == "adw_modules" or n.startswith("adw_modules.")]:
        del sys.modules[name]             # the next test that wants a runtime imports its own
    sys.path[:] = path


def test_the_author_is_asked_once_per_recorded_unit_and_invalid_is_asked_again_once(tmp_path, layer_runtime_in_process):
    app, layer = mock_layer(tmp_path)
    before = git(app, "status", "--porcelain", "--untracked-files=all")
    bad = {**PAD_SCRIPT, "steps": [{"do": "fly", "text": "/"}]}
    made = ask(tmp_path, app, layer, bad)
    folder = tmp_path / "authors" / "0000aaaa"
    assert sorted(p.name for p in folder.iterdir()) == ["attempt-1", "attempt-2", "diff.patch"]
    first, second = (folder / "attempt-1" / "prompt.md").read_text(), (folder / "attempt-2" / "prompt.md").read_text()
    for prompt in (first, second):
        assert "Interaction: drag on #pad." in prompt                                    # the run's demo hint
        assert str(layer / "specs" / "feature-0000aaaa-draw-on-the-pad.md") in prompt    # a path the agent can open
        assert "The pad is the only page; its test is tests/e2e/pad.spec.js." in prompt  # the recipe's #:focus
        assert "- RULE_HINT = Show the drag on the pad." in prompt and "- KIND = browser" in prompt
        assert "- ALLOWED_STEPS = navigate, click, drag, type, key, wait-for, pause" in prompt
        assert str(folder / "diff.patch") in prompt and "# Demo Author" in prompt
    assert "web/index.html" in (folder / "diff.patch").read_text()
    fault = "unknown step fly; steps are navigate, click, drag, type, key, wait-for, pause (browser) and run (terminal)"
    assert fault not in first and "Your previous script was not valid" not in first
    assert "Your previous script was not valid" in second and fault in second            # the validator's sentence
    assert made["by"] == "agent" and made["attempts"] == 2
    assert made["script"]["kind"] == "note" and made["script"]["shows"] == "Draw on the pad"
    assert made["script"]["why"].startswith("the demo-author's script was not valid: " + fault)
    assert made["script"]["note"] == "Not recorded: the demo-author's script was not valid"
    # a valid answer: one attempt, the script as written
    shutil.rmtree(tmp_path / "authors")
    good = ask(tmp_path, app, layer, PAD_SCRIPT)
    assert good["script"] == PAD_SCRIPT and good["by"] == "agent" and good["attempts"] == 1
    assert sorted(p.name for p in folder.iterdir()) == ["attempt-1", "diff.patch"]
    assert git(app, "status", "--porcelain", "--untracked-files=all") == before          # the author only read


def test_a_note_that_replaces_a_recording_says_why_on_its_card(promoted, tmp_path):
    app, layer, _scripts = promoted
    pad_unit = al_demo.units(app, layer, al_demo.commits(app, "main", "dev"))[0][0]
    # a script that is not valid: the card says so, the fault itself stays in `why`
    bad = write_scripts(tmp_path, r0000aaaa={**PAD_SCRIPT, "steps": [{"do": "fly", "text": "/"}]})
    made = al_demo._from_scripts(bad, pad_unit, recipe_of(layer), "browser")
    assert al_demo._scene_job({"unit": pad_unit, **made}, recipe_of(layer))["note"] == \
        "Not recorded: the script in --scripts was not valid"
    assert "unknown step fly" in made["script"]["why"]
    # a unit over the recipe's limit of recorded scenes
    rows = [{**pad_unit, "kind": "browser", "rule": 0, "author": "none", "over_limit": True, "material": {}}]
    rec = {**recipe_of(layer), "maxScenes": 1}
    scenes = al_demo.generate(None, layer, None, rec, rows, tmp_path, tmp_path / "authors")
    assert al_demo._scene_job(scenes[0], rec)["note"] == "Not recorded: over the recipe's limit of 1 recorded scenes"
    assert scenes[0]["script"]["why"] == "over the recipe's limit of 1 recorded scenes"
    # a note answered instead of a wanted recording, with its reason: the card says the reason
    answered = {"kind": "note", "shows": "The pad", "note": "The pad draws faster.", "why": "the demo data holds no drawing"}
    rows = [{**pad_unit, "kind": "browser", "rule": 0, "author": "agent", "material": {}}]
    for script in (answered, {k: v for k, v in answered.items() if k != "why"}):
        scene = al_demo.generate(None, layer, None, recipe_of(layer), rows, tmp_path, tmp_path / "authors",
                                 write_scripts(tmp_path, r0000aaaa=script))[0]
        assert scene["script"]["note"] == ("Not recorded: the demo data holds no drawing" if "why" in script
                                           else "The pad draws faster.")
        assert scene["script"]["shows"] == "The pad" and scene["script"].get("why", "") == script.get("why", "")
    # a note the recipe decides keeps its own sentence
    assert al_demo.note(pad_unit)["note"] == "No visual change."
    assert al_demo.note(pad_unit, "Only the cache changed.")["note"] == "Only the cache changed."


def test_chapters_start_after_the_title_card():
    parts = [{"name": "0000aaaa", "shows": "Draw on the pad", "kind": "browser", "source": {"by": "run", "ref": "0000aaaa"},
              "card_seconds": 3.0, "seconds": 7.3334, "assertions": [{"ok": True}, {"ok": True}]},
             {"name": "pr-7", "shows": "A fix | piped", "kind": "note", "source": {"by": "pr", "ref": "7"},
              "card_seconds": 5.0, "seconds": 0, "assertions": []},
             {"name": "0000bbbb", "shows": "Export", "kind": "terminal", "source": {"by": "run", "ref": "0000bbbb"},
              "card_seconds": 3.0, "seconds": 61.2, "assertions": [{"ok": True}]}]
    chapters = al_demo.chapters(parts, lead=4.0)
    assert [c["start"] for c in chapters] == [4.0, 14.333, 19.333]
    assert [c["n"] for c in chapters] == [1, 2, 3] and [c["scene"] for c in chapters] == ["0000aaaa", "pr-7", "0000bbbb"]
    assert chapters[2]["seconds"] == 64.2
    assert [c["start"] for c in al_demo.chapters(parts)] == [0, 10.333, 15.333]
    scene_notes = [{"by": "pr", "ref": "7", "title": "A fix | piped", "why": "assertion failed: (text \"x\") is not on the page"}]
    loose = [{"commit": "abc1234", "subject": "Reword the readme", "note": "no visual change"}]
    md = al_demo.chapters_md(chapters, scene_notes, loose).splitlines()
    table = md.index("| # | Start | Chapter | Kind | Source | Assertions |")
    assert md[table + 1] == "|---|---|---|---|---|---|"
    assert md[table + 2] == "| 1 | 0:04 | Draw on the pad | browser | run 0000aaaa | 2/2 |"
    assert md[table + 3] == "| 2 | 0:14 | A fix \\| piped | note | pr 7 | – |"
    assert md[table + 4] == "| 3 | 0:19 | Export | terminal | run 0000bbbb | 1/1 |"
    assert md[table + 5] == ""                                            # the table ends at a blank line
    notes, plain = md.index("## Notes"), md.index("## No visual change")
    assert table < notes < plain
    assert md[notes + 2] == "- `pr 7` A fix | piped — assertion failed: (text \"x\") is not on the page"
    assert md[plain + 2] == "- `abc1234` Reword the readme"
    assert al_demo.clock(75.9) == "1:15" and al_demo.clock(600) == "10:00"


def test_al_demo_without_a_demo_clause_says_so(tmp_path):
    app, layer = make_layer(tmp_path, demo="")
    cp = al("demo", layer, "--from", "dev", "--to", "main", ok=False)
    assert cp.returncode == 1
    assert cp.stderr.strip().splitlines()[-1] == "al demo: no-demo: the layer declares no (demo …) clause"
    (layer / "agentic.rkt").write_text(layer_text(recipe()))
    al("gen", layer)
    unknown = al("demo", layer, "--from", "main", "--to", "dev", ok=False)
    assert unknown.returncode == 1
    assert unknown.stderr.strip().splitlines()[-1] == ("al demo: unknown-promotion: no promotion main -> dev; the "
                                                       "layer's promotions: dev -> main")
    assert al("demo", layer, "--from", "dev", ok=False).returncode == 2            # --to is required
    missing = al("demo", layer, "--from", "dev", "--to", "main", "--scripts", app / "nowhere", ok=False)
    assert missing.returncode == 2 and "al demo: bad-scripts:" in missing.stderr


def test_al_demo_moves_no_ref_and_leaves_no_worktree(promoted, tmp_path):
    app, layer, _scripts = promoted
    before = refs(app)
    al("demo", layer, "--from", "dev", "--to", "main", "--list")
    assert refs(app) == before
    assert git(app, "status", "--porcelain", "--untracked-files=all") == ""
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        pytest.skip("ffmpeg or ffprobe is not on PATH: the part that records did not run (the --list part passed)")
    empty = tmp_path / "no-scripts"                 # no script for any run: every scene is a note, no browser is needed
    empty.mkdir()
    cp, manifest = record(layer, tmp_path / "out", "--scripts", empty)
    assert manifest["status"] == "passed" and manifest["tree"] == "export", cp.stdout + cp.stderr
    assert [s["status"] for s in manifest["scenes"]] == ["note"] * 4
    assert manifest["scenes"][0]["why"] == "no script for this run in --scripts"
    assert (tmp_path / "out" / "review.mp4").is_file()
    assert refs(app) == before
    assert git(app, "status", "--porcelain", "--untracked-files=all") == ""
    assert git(app, "symbolic-ref", "HEAD") == "refs/heads/work"


# ------------------------------------------------------------------------------------------ real video

def test_three_unrelated_runs_give_one_video_with_no_scene_written_by_hand(promoted, tmp_path):
    need_browser()
    _app, layer, scripts = promoted
    out = tmp_path / "out"
    cp, manifest = record(layer, out, "--scripts", scripts)
    video = out / "review.mp4"
    assert video.is_file(), cp.stdout + cp.stderr
    info = probe(video)
    assert float(info["duration"]) > 0 and int(info["nb_read_frames"]) > 0
    assert (info["width"], info["height"], info["codec_name"]) == ("1280", "720", "h264")
    assert (out / "scenes" / "0000aaaa.webm").stat().st_size > 0          # the raw Playwright video of the drag
    assert (out / "scenes" / "0000aaaa.mp4").is_file() and (out / "scenes" / "0000bbbb.mp4").is_file()
    assert (out / "scenes" / "0000bbbb.txt").read_text().startswith("~/work $ python3 cli/tool.py --version\ntool 1.2")
    assert manifest["version"] == 2 and manifest["status"] == "passed"
    pad, flag, cache, footer = manifest["scenes"]
    assert [(s["name"], s["by"], s["ref"]) for s in manifest["scenes"]] == [
        ("0000aaaa", "run", "0000aaaa"), ("0000bbbb", "run", "0000bbbb"), ("0000cccc", "run", "0000cccc"), ("pr-7", "pr", "7")]
    assert (pad["status"], pad["kind"], pad["wanted"], pad["rule"], pad["klass"]) == ("recorded", "browser", "browser", 0, "feature")
    assert pad["assertions"] == [{"that": "visible", "value": "#out.done", "ok": True},
                                 {"that": "text", "value": "drawn", "ok": True}]
    assert pad["seconds"] > 3 and pad["card_seconds"] == pytest.approx(3, abs=0.1) and pad["title"] == "Draw on the pad"
    assert pad["file"] == "scenes/0000aaaa.mp4" and pad["script"] == "scripts/0000aaaa.json" and pad["why"] == ""
    assert (flag["status"], flag["kind"], flag["wanted"], flag["rule"]) == ("recorded", "terminal", "terminal", 1)
    assert flag["assertions"] == [{"that": "exit", "value": 0, "ok": True}, {"that": "output", "value": "tool 1.2", "ok": True}]
    assert (cache["status"], cache["kind"], cache["wanted"], cache["rule"], cache["why"]) == ("note", "note", "note", None, "")
    assert (footer["status"], footer["kind"], footer["title"]) == ("note", "note", "Fix the footer")
    # each scene's sources name what its material held
    assert [s["what"] for s in pad["sources"]] == ["spec", "document", "hint", "request", "tests", "screenshots", "diff"]
    by_what = {s["what"]: s for s in pad["sources"]}
    assert by_what["spec"]["path"] == "specs/feature-0000aaaa-draw-on-the-pad.md" and len(by_what["spec"]["sha256"]) == 64
    assert by_what["hint"]["text"] == HINT and by_what["tests"]["paths"] == ["tests/e2e/pad.spec.js"]
    assert by_what["screenshots"]["paths"] == ["artefacts/0000aaaa/pad.png"]
    assert [s["what"] for s in flag["sources"]] == ["diff"] and flag["sources"][0]["paths"] == ["cli/tool.py"]
    assert [s["what"] for s in cache["sources"]] == ["diff"]
    assert [s["author"]["by"] for s in manifest["scenes"]] == ["scripts", "scripts", "none", "none"]
    assert len(pad["commits"]) == 1 and len(flag["commits"]) == 2 and all(len(c) == 7 for c in flag["commits"])
    # nothing was written by hand: the layer holds a recipe and no scene; the scripts are kept beside the video
    assert "(scene" not in (layer / "agentic.rkt").read_text()
    assert recipe_of(layer)["scenes"] == []
    kept = json.loads((out / "scripts" / "0000aaaa.json").read_text())
    assert kept["script"] == PAD_SCRIPT and kept["by"] == "scripts" and kept["unit"]["ref"] == "0000aaaa"
    assert json.loads((out / "scripts" / "0000cccc.json").read_text())["script"]["kind"] == "note"
    assert manifest["video"]["sha256"] == hashlib.sha256(video.read_bytes()).hexdigest()
    assert manifest["video"]["bytes"] == video.stat().st_size
    assert manifest["video"]["frames"] == int(info["nb_read_frames"])
    assert (manifest["video"]["width"], manifest["video"]["height"]) == (1280, 720)
    assert manifest["range"]["commits"] == 6 and [n["subject"] for n in manifest["notes"]] == ["docs: typo"]
    text = (out / "manifest.json").read_text()
    assert str(tmp_path) not in text and str(Path.home()) not in text    # no absolute path in the manifest
    chapters = json.loads((out / "chapters.json").read_text())["chapters"]
    assert [c["scene"] for c in chapters] == ["0000aaaa", "0000bbbb", "0000cccc", "pr-7"]
    assert [c["kind"] for c in chapters] == ["browser", "terminal", "note", "note"]
    md = (out / "chapters.md").read_text()
    assert len(re.findall(r"^\| \d+ \|", md, re.M)) == 4
    assert "- `" + manifest["notes"][0]["commit"] + "` docs: typo" in md.split("## No visual change")[1]
    assert "`run 0000cccc` cache per key — No visual change." in md.split("## Notes")[1]
    lines = cp.stdout.splitlines()
    assert lines[0] == "demo: dev -> main, 6 commits, 4 changes, 1 commit without one"
    assert re.fullmatch(r"run 0000aaaa \(browser\): recorded, \d+\.\d s — Draw on the pad", lines[1]), lines[1]
    assert re.fullmatch(r"run 0000bbbb \(terminal\): recorded, \d+\.\d s — The tool says its version", lines[2]), lines[2]
    assert lines[3] == "run 0000cccc: note — No visual change." and lines[4] == "pr 7: note — No visual change."
    assert lines[5] == "1 commit without a change: no visual change"
    assert re.fullmatch(r"video: .*review\.mp4 \(\d+\.\d s, sha256 [0-9a-f]{12}…\)", lines[6]), lines[6]
    assert json.loads(lines[-1])["status"] == "passed"                   # --json: the manifest as the last line


def test_a_requester_preamble_never_becomes_a_title(tmp_path):
    app, layer = make_layer(tmp_path)
    git(app, "checkout", "-q", "dev")
    (app / "lib" / "draw.py").write_text("DRAW = 1\n")
    commit(app, "feature: FEATURE (Ada Example, Chat 123, via the OTHER layer): draw on the pad [adw 0000dddd]")
    (app / "lib" / "fix.py").write_text("FIX = 1\n")
    commit(app, "bug: BUGFIX (Ada, Chat 1, 2026-01-01, via the OTHER… (stopped at build; needs a human) [adw 0000eeee]")
    (app / "lib" / "tidy.py").write_text("TIDY = 1\n")
    commit(app, "chore: CHORE (Ada, Chat 2, via the OTHER… [adw 0000ffff]")
    (app / "lib" / "sort.py").write_text("SORT = 1\n")
    commit(app, "feature: FEATURE (Ada, Chat 3, via the OTHER… [adw 0000abab]")
    git(app, "checkout", "-q", "work")
    for run, request in (("0000dddd", "FEATURE (Ada Example, Chat 123, via the OTHER layer): draw on the pad\n\nWith the mouse.\n"),
                         ("0000eeee", "BUGFIX (Ada, Chat 1, 2026-01-01, via the OTHER repo): fix the cache\n")):
        (layer / "agents" / run).mkdir(parents=True)
        (layer / "agents" / run / "request.md").write_text(request)
    plan_spec, patch_spec = layer / "specs" / "feature-0000abab-sort-the-notes.md", layer / "specs" / "patch-0000abab-fix-a-typo.md"
    plan_spec.write_text("# Feature: sort the notes\n")
    patch_spec.write_text("# Patch: fix a typo\n")
    later = plan_spec.stat().st_mtime + 100
    os.utime(patch_spec, (later, later))                   # the run's newest spec is a patch plan
    units, _loose = al_demo.units(app, layer, al_demo.commits(app, "main", "dev"))
    titles = {u["id"]: u["title"] for u in units}
    wanted = {"0000dddd": "draw on the pad", "0000eeee": "fix the cache", "0000ffff": "Change 0000ffff",
              "0000abab": "sort the notes"}
    assert titles == {"0000aaaa": "Draw on the pad", "0000bbbb": "the version flag", "0000cccc": "cache per key",
                      "pr-7": "Fix the footer", **wanted}
    assert al_demo._without_preamble("Fix the footer") == "Fix the footer"
    assert al_demo._without_preamble("Show (and set) the limit") == "Show (and set) the limit"
    assert al_demo._without_preamble("PATCH (a (b) c) — x") == "x"
    assert al_demo._without_preamble("FEATURE (Ada, Chat") == ""
    # recorded with no script for any run: every scene is a card, and no card or kept text holds the preamble
    need_video_tools()
    out = tmp_path / "out"
    _cp, manifest = record(layer, out, "--scripts", write_scripts(tmp_path, r0000aaaa=None, r0000bbbb=None))
    texts = [out / "manifest.json", out / "chapters.md", out / "chapters.json", *sorted((out / "scripts").glob("*.json"))]
    assert len(texts) == 3 + 8
    for path in texts:
        text = path.read_text()
        for word in ("Ada", "Chat 1", "Chat 123", "OTHER", "FEATURE (", "BUGFIX (", "CHORE ("):
            assert word not in text, (path.name, word)
    scenes = {s["name"]: s for s in manifest["scenes"]}
    chapters = {c["scene"]: c for c in json.loads((out / "chapters.json").read_text())["chapters"]}
    assert {run: scenes[run]["title"] for run in wanted} == wanted
    assert {run: chapters[run]["title"] for run in wanted} == wanted
    # a note that replaces a wanted recording says why on its card; a note the recipe decides does not
    pad, cache = scenes["0000aaaa"], scenes["0000cccc"]
    assert (pad["status"], pad["wanted"]) == ("note", "browser")
    assert pad["note"] == "Not recorded: no script for this run in --scripts" and pad["why"] == "no script for this run in --scripts"
    assert (cache["wanted"], cache["note"]) == ("note", "No visual change.")


def test_a_failed_assertion_records_nothing_and_becomes_a_note(promoted, tmp_path):
    need_browser()
    _app, layer, _scripts = promoted
    wrong = {**PAD_SCRIPT, "expect": [{"that": "visible", "selector": "#out.done"}, {"that": "text", "text": "never there"}]}
    out = tmp_path / "out"
    cp, manifest = record(layer, out, "--scripts", write_scripts(tmp_path, r0000aaaa=wrong))
    assert cp.returncode == 0                                              # the video is made; the scene is a note in it
    line = next(l for l in cp.stdout.splitlines() if l.startswith("run 0000aaaa"))
    assert line.startswith("run 0000aaaa (browser): NOT RECORDED — assertion failed: ") and line.endswith("; shown as a note")
    assert not list(out.glob("scenes/0000aaaa.*"))                         # nothing of the scene is kept
    scene = manifest["scenes"][0]
    assert (scene["status"], scene["kind"], scene["wanted"]) == ("note", "note", "browser")
    assert scene["why"].startswith("assertion failed") and "never there" in scene["why"]
    assert scene["assertions"] == [{"that": "visible", "value": "#out.done", "ok": True},
                                   {"that": "text", "value": "never there", "ok": False}]
    assert scene["file"] == "" and scene["seconds"] == 0 and scene["note"].startswith("Not recorded: assertion failed")
    assert manifest["status"] == "passed" and (out / "review.mp4").is_file() and float(probe(out / "review.mp4")["duration"]) > 0
    chapters = json.loads((out / "chapters.json").read_text())["chapters"]
    assert (chapters[0]["scene"], chapters[0]["kind"]) == ("0000aaaa", "note")
    assert manifest["scenes"][1]["status"] == "recorded"                   # the other run is still recorded
    assert "`run 0000aaaa` Draw on the pad — assertion failed" in (out / "chapters.md").read_text()


@pytest.mark.parametrize("page, why", [("throws.html", "the page reported errors"), ("private.html", "a home folder")])
def test_a_page_error_or_private_text_becomes_a_note(promoted, tmp_path, page, why):
    need_browser()
    _app, layer, _scripts = promoted
    word = "drawn" if page == "private.html" else "Broken"
    script = {"kind": "browser", "shows": "Open another page",
              "steps": [{"do": "navigate", "text": f"/{page}"}, {"do": "wait-for", "text": word}],
              "expect": [{"that": "text", "text": word}]}
    out = tmp_path / "out"
    cp, manifest = record(layer, out, "--scripts", write_scripts(tmp_path, r0000aaaa=script, r0000bbbb=None))
    scene = manifest["scenes"][0]
    assert scene["status"] == "note" and why in scene["why"], scene
    assert "/home/someone" not in json.dumps(manifest)                    # what was met is named, never quoted
    assert f"run 0000aaaa (browser): NOT RECORDED — {scene['why'].splitlines()[0]}; shown as a note" in cp.stdout
    assert not list(out.glob("scenes/0000aaaa.*")) and (out / "review.mp4").is_file()


def test_a_program_outside_the_recipe_is_never_run(promoted, tmp_path):
    need_video_tools()
    _app, layer, _scripts = promoted
    mark = tmp_path / "ran"
    outside = {**TOOL_SCRIPT, "steps": [{"do": "run", "text": f"sh -c 'touch {mark}'"}], "expect": [{"that": "exit", "code": 0}]}
    out = tmp_path / "out"
    cp, manifest = record(layer, out, "--scripts", write_scripts(tmp_path, r0000aaaa=None, r0000bbbb=outside))
    scene = manifest["scenes"][1]
    assert (scene["name"], scene["status"], scene["wanted"]) == ("0000bbbb", "note", "terminal")
    assert scene["why"] == ("the script in --scripts was not valid: sh is not one of the recipe's #:programs (python3)")
    assert "run 0000bbbb (terminal): NOT RECORDED — the script in --scripts was not valid: sh is not one of" in cp.stdout
    assert not mark.exists()
    # the recorder checks again, whatever it is handed: the scene fails before anything is started
    job = tmp_path / "job" / "job.json"
    job.parent.mkdir()
    (tmp_path / "tree").mkdir()
    job.write_text(json.dumps({"layer": "notes", "tree": str(tmp_path / "tree"), "out": str(tmp_path / "direct"),
                               "title": "notes: dev → main", "subtitle": "1 change, 1 commit", "subjects": [],
                               "scenes": [{"name": "0000bbbb", "kind": "terminal", "shows": "A command",
                                           "steps": [{"do": "run", "text": f"sh -c 'touch {mark}'"}],
                                           "expect": [{"that": "exit", "code": 0}], "programs": ["python3"]}]}))
    ran = sh(["uv", "run", "--quiet", ROOT / "tools" / "showcase" / "review.py", job],
             env={k: v for k, v in os.environ.items() if k != "AL_APP_ROOT"})
    assert ran.returncode == 0, ran.stdout + ran.stderr
    result = json.loads((job.parent / "result.json").read_text())
    assert result["scenes"][0]["status"] == "failed"
    assert result["scenes"][0]["why"] == "`sh` is not one of the recipe's #:programs"
    assert result["scenes"][0]["note"] == "Not recorded: `sh` is not one of the recipe's #:programs"
    assert not mark.exists() and result["video"]["seconds"] > 0             # a title card and the note


def test_join_has_a_title_card_and_chapter_times_match_the_clips(promoted, tmp_path):
    need_browser()
    _app, layer, scripts = promoted
    out = tmp_path / "out"
    cp, manifest = record(layer, out, "--scripts", scripts)
    assert manifest["status"] == "passed", cp.stdout + cp.stderr
    listed = json.loads((out / "chapters.json").read_text())
    chapters, scenes = listed["chapters"], manifest["scenes"]
    lead = manifest["title_seconds"]
    assert lead == pytest.approx(3, abs=0.1) and listed["title_seconds"] == lead
    assert chapters[0]["start"] == pytest.approx(lead, abs=0.001)          # the first chapter starts after the title card
    for n, (chapter, scene) in enumerate(zip(chapters, scenes)):
        assert scene["start"] == chapter["start"]
        if scene["status"] == "recorded":
            clip = float(probe(out / "scenes" / f"{scene['name']}.mp4")["duration"])
            assert scene["seconds"] == pytest.approx(clip, abs=0.1)
        else:
            assert scene["seconds"] == 0 and scene["card_seconds"] == pytest.approx(5, abs=0.1)
        if n + 1 < len(chapters):
            assert chapters[n + 1]["start"] == pytest.approx(chapter["start"] + scene["card_seconds"] + scene["seconds"], abs=0.1)
    video = out / "review.mp4"
    total = lead + sum(s["card_seconds"] + s["seconds"] for s in scenes)
    assert float(probe(video)["duration"]) == pytest.approx(total, abs=0.2)
    assert manifest["video"]["seconds"] == pytest.approx(total, abs=0.2)
    # the video opens with its title card; each chapter opens with its own card, which differs from the clip after it
    opening = frame_png(video, 0.5, tmp_path / "title.png")
    assert opening[:8] == b"\x89PNG\r\n\x1a\n" and opening[16:24] == (1280).to_bytes(4, "big") + (720).to_bytes(4, "big")
    for n, (chapter, scene) in enumerate(zip(chapters, scenes)):
        card = frame_png(video, chapter["start"] + 0.5, tmp_path / f"card-{n}.png")
        assert card != opening
        if scene["status"] == "recorded":
            after = frame_png(video, chapter["start"] + scene["card_seconds"] + 0.5, tmp_path / f"clip-{n}.png")
            assert after != card
    md = (out / "chapters.md").read_text().splitlines()
    rows = [line for line in md if re.match(r"^\| \d+ \|", line)]
    assert len(rows) == 4
    for row, chapter in zip(rows, chapters):
        assert row.split("|")[2].strip() == al_demo.clock(chapter["start"])
        assert chapter["title"] in row
    assert rows[0].endswith("| browser | run 0000aaaa | 2/2 |") and rows[1].endswith("| terminal | run 0000bbbb | 2/2 |")
    assert rows[2].endswith("| note | run 0000cccc | – |") and rows[3].endswith("| note | pr 7 | – |")


# ------------------------------------------------------------------------------------------ in a promotion

def deliver(layer: Path, app: Path, adw_id: str, name: str, prompt: str) -> None:
    """One run of the generated `change` workflow (mock agent) delivered into dev, its pull request merged
    by a person: the merge commit names the run."""
    (layer / "mock" / "change").mkdir(parents=True, exist_ok=True)
    (layer / "mock" / "change" / "build.json").write_text(json.dumps({"files": {name: f"{name.upper()} = 1\n"}}))
    run = sh(["uv", "run", "--quiet", layer / "adws" / "adw_change.py", prompt, "--class", "feature",
              "--adw-id", adw_id, "--dry-run"], cwd=layer)
    assert run.returncode == 0, run.stdout + run.stderr
    state = json.loads((layer / "agents" / adw_id / "state.json").read_text())
    assert state["delivery"]["branch"] == "dev", state["delivery"]
    tree = app.parent / f"merge-{adw_id}"
    git(app, "worktree", "add", "-q", str(tree), "dev")
    git(tree, "-c", "user.name=Ada Example", "-c", "user.email=ada@example.org", "merge", "--no-ff", "-q", "-m",
        f"Merge run {adw_id}", state["ship"]["commit"])
    git(app, "worktree", "remove", str(tree))


@pytest.mark.parametrize("require", ["", " #:require #t"], ids=["advisory", "required"])
def test_al_promote_builds_and_links_the_review_video(tmp_path, require):
    need_video_tools()
    app, layer = make_layer(tmp_path, recipe(require))
    # the promotion step's `bin/al demo` takes the scripts from here: no model is asked, and with a script
    # for the tool only, no browser is needed (the pad's run becomes a note that says so)
    scripts = write_scripts(tmp_path, r0000aaaa=None)
    env = {"AL_DEMO_SCRIPTS": str(scripts)}
    deliver(layer, app, "0000dddd", "basket.py", "Add a basket")
    main = git(app, "rev-parse", "refs/heads/main")
    first = al("promote", layer, "dev", "main", ok=False, timeout=900, env=env)
    assert first.returncode == 75, first.stdout + first.stderr
    pid = json.loads((layer / "agents" / "promotions" / "dev-main.json").read_text())["id"]
    video = f"artefacts/{pid}/review-video/review.mp4"
    assert re.search(rf"^review video: {re.escape(video)} \(1 scene recorded, 4 notes, \d+\.\d s; "
                     r"1 commit without a change\)$", first.stdout, re.M), first.stdout + first.stderr
    assert (layer / video).is_file() and float(probe(layer / video)["duration"]) > 0
    manifest = json.loads((layer / "artefacts" / pid / "review-video" / "manifest.json").read_text())
    assert manifest["promotion"] == pid and manifest["status"] == "passed" and manifest["version"] == 2
    assert [(s["name"], s["status"]) for s in manifest["scenes"]] == [
        ("0000aaaa", "note"), ("0000bbbb", "recorded"), ("0000cccc", "note"), ("pr-7", "note"), ("0000dddd", "note")]
    state = json.loads((layer / "agents" / pid / "state.json").read_text())
    assert manifest["range"]["head"] == state["promotion"]["promoted"]      # the promotion's pinned range
    assert manifest["range"]["base"] == state["promotion"]["to_head"] == main
    assert not (layer / "artefacts" / pid / "review-video" / "authors").exists()
    approval = (layer / "promotions" / pid / "approval.md").read_text()
    assert "## Review video" in approval and video in approval
    assert re.search(r"^\| 2 \| 0:\d\d \| The tool says its version \| terminal \| run 0000bbbb \| 2/2 \|$", approval, re.M), approval
    assert "Shown as a note, not recorded: `0000aaaa` — no script for this run in --scripts." in approval
    assert git(app, "rev-parse", "refs/heads/main") == main
    if not require:
        assert "Advisory." in approval
        assert "waiting: 1 human approval missing" in first.stdout and "review video" not in first.stdout.split("waiting:")[1]
        approved = al("decide", layer, "dev", "main", "approve", "--by", "Ada Example")
        assert "ready: run `al promote LAYER dev main` to continue" in approved.stdout
    else:
        assert "Required: the promotion merges only after a person marks it reviewed" in approval
        assert f"review: al decide LAYER dev main reviewed --by NAME   (after watching {video})" in first.stdout
        approved = al("decide", layer, "dev", "main", "approve", "--by", "Ada Example")
        assert "waiting: review video not marked reviewed" in approved.stdout     # the note scene does not block; the mark does
        waits = al("promote", layer, "dev", "main", ok=False, timeout=900, env=env)
        assert waits.returncode == 75 and "waiting: review video not marked reviewed" in waits.stdout, waits.stdout
        assert git(app, "rev-parse", "refs/heads/main") == main             # main did not move before the mark
        marked = al("decide", layer, "dev", "main", "reviewed", "--by", "Ada Example")
        assert "ready: run `al promote LAYER dev main` to continue" in marked.stdout, marked.stdout
        line = json.loads((layer / "promotions" / pid / "acceptance.jsonl").read_text().splitlines()[-1])
        assert line["decision"] == "reviewed" and line["video"] == manifest["video"]["sha256"]
    done = al("promote", layer, "dev", "main", timeout=900, env=env)
    assert re.search(r"^merged: dev into main by merge at [0-9a-f]{7}$", done.stdout, re.M), done.stdout
    assert git(app, "rev-parse", "refs/heads/main") != main
    assert git(app, "show", "refs/heads/main:basket.py") == "BASKET.PY = 1"
    record_ = json.loads((layer / "promotions" / pid / "promotion.json").read_text())
    assert record_["review_video"]["video"] == video and record_["review_video"]["required"] is bool(require)
    assert (record_["review_video"]["reviewed"] or {}).get("by") == ("Ada Example" if require else None)
    sign_off = (layer / "promotions" / pid / "sign-off.md").read_text()
    assert "## Review video" in sign_off and video in sign_off


# ------------------------------------------------------------------------------------------ the proof recording

PROOF = ROOT / ".al-proof" / "demo-review"      # a run's proof folder (git-ignored); the build step records into it


def test_proof_review_video_of_this_repository():
    """Verifies the review video of al's own integration → main that the build step recorded with the
    real demo-author (`tools/al demo agentic --from integration --to main --worktree . --out
    .al-proof/demo-review`); it records nothing itself and calls no model."""
    if not (PROOF / "manifest.json").is_file():
        pytest.skip(f"no recording in {PROOF.relative_to(ROOT)}: it is made in a run's build step, with the layer's agent")
    if not shutil.which("ffprobe"):
        pytest.skip("ffprobe is not on PATH: the recorded video is measured with it")
    manifest = json.loads((PROOF / "manifest.json").read_text())
    assert (manifest["version"], manifest["status"], manifest["from"], manifest["to"]) == (2, "passed", "integration", "main")
    scenes = manifest["scenes"]
    recorded = [s for s in scenes if s["status"] == "recorded"]
    assert len(recorded) >= 2, [(s["name"], s["status"], s["why"]) for s in scenes]
    assert any(s["kind"] == "browser" for s in recorded)
    for scene in recorded:
        assert scene["author"]["by"] == "agent" and scene["author"]["model"], scene["name"]     # written by the demo-author
        assert scene["sources"], scene["name"]
        assert scene["assertions"] and all(a["ok"] for a in scene["assertions"]), scene["name"]
        assert (PROOF / scene["file"]).is_file() and (PROOF / scene["script"]).is_file()
        assert hashlib.sha256((PROOF / scene["file"]).read_bytes()).hexdigest() == scene["sha256"]
    assert not any(s["author"]["by"] == "pinned" for s in scenes)                               # none by hand
    assert "(scene" not in (ROOT / "agentic" / "agentic.rkt").read_text()
    assert all(s["status"] == "recorded" or s["kind"] == "note" for s in scenes)
    # every run and pull request of the recorded range is a scene (when the range's commits are still here)
    base, head = manifest["range"]["base"], manifest["range"]["head"]
    known = sh(["git", "-C", ROOT, "cat-file", "-e", f"{head}^{{commit}}"]).returncode == 0 and \
        sh(["git", "-C", ROOT, "cat-file", "-e", f"{base}^{{commit}}"]).returncode == 0
    if known:
        range_commits = al_demo.commits(ROOT, base, head)
        assert len(range_commits) == manifest["range"]["commits"]
        tagged = {m for c in range_commits for m in al_demo.ADW.findall(c["subject"] + "\n" + c["body"])}
        assert tagged <= {s["name"] for s in scenes}, sorted(tagged - {s["name"] for s in scenes})
        in_scenes = {c for s in scenes for c in s["commits"]}
        in_notes = {n["commit"] for n in manifest["notes"]}
        assert not in_scenes & in_notes
    video = PROOF / "review.mp4"
    info = probe(video)
    assert float(info["duration"]) > 0 and int(info["nb_read_frames"]) > 0
    assert (info["width"], info["height"]) == ("1280", "720")
    assert hashlib.sha256(video.read_bytes()).hexdigest() == manifest["video"]["sha256"]
    chapters = json.loads((PROOF / "chapters.json").read_text())["chapters"]
    assert [c["scene"] for c in chapters] == [s["name"] for s in scenes]
    md = (PROOF / "chapters.md").read_text()
    assert len(re.findall(r"^\| \d+ \|", md, re.M)) == len(scenes)                              # one row per scene
    # every text that describes the video passes the showcase's privacy check
    sys.path.insert(0, str(ROOT / "tools" / "showcase"))
    import privacy
    forbidden = privacy.forbidden_values()
    for path in (PROOF / "manifest.json", PROOF / "chapters.md", *sorted((PROOF / "scenes").glob("*.txt"))):
        privacy.check_private(path.read_text(), forbidden)
    assert not (PROOF / "authors").exists()                 # the agent's transcripts hold this machine's paths
    # no title is a request's preamble (`LABEL (who, where…`), and a note that replaces a recording says why
    preamble = re.compile(r"^\s*[A-Z][A-Z-]+\s*\(")
    kept = [json.loads(p.read_text()) for p in sorted((PROOF / "scripts").glob("*.json"))]
    shown = [s["title"] for s in scenes] + [c["title"] for c in chapters] + \
        [str((k.get("unit") or {}).get("title") or "") for k in kept] + [str((k.get("script") or {}).get("shows") or "") for k in kept]
    assert not [t for t in shown if preamble.match(t)]
    for scene in scenes:
        if scene["status"] == "note" and scene["wanted"] != "note" and scene["why"]:
            assert scene["note"].startswith("Not recorded"), (scene["name"], scene["note"])
