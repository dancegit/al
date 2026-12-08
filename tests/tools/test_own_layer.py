"""al's own layer (agentic/, in-repo, committed with the repository): its declared stand-in, what
`al explain` says about it, and that the committed generated layer equals its definition."""
from __future__ import annotations

import json
import re

from conftest import ROOT, SANDBOX_GIT, al

LAYER = ROOT / "agentic"


def assert_declared_stand_in(s: dict) -> None:
    assert s["kind"] == "auto"
    assert s["may"] == ["resume", "restart", "answer", "integrate", "settle", "retry-job"]
    assert "land" not in s["may"] and "promote" not in s["may"] and s["never"] == []
    assert s["maxActionsPerRun"] == 2 and s["maxPerHour"] == 12
    assert s["escalateTo"] == ["dashboard"]
    assert s["modelSet"] == "base" and s["systemd"] is False          # owner request (model economy): base tier


def test_own_layer_declares_its_stand_in() -> None:
    ir = json.loads(al("compile", LAYER).stdout)
    assert_declared_stand_in(ir["standIn"])
    assert_declared_stand_in(json.loads((LAYER / "agentic-layer.json").read_text())["standIn"])


def test_al_explain_of_own_layer_says_what_its_stand_in_may_do_alone() -> None:
    out = al("explain", LAYER).stdout
    flat = " ".join(out.split())
    assert "Who stands in for a person" in out
    assert ("A stand-in (auto) reads what a person would read when a run needs one. Alone it may: "
            "resume, restart, answer, integrate, settle and retry-job. It only proposes: land and "
            "promote. It never touches: nothing. At most 2 actions per run and 12 per hour; after "
            "that, and whenever it is unsure, the item goes to a person (the dashboard's Needs you "
            "list).") in flat


def test_committed_own_layer_equals_its_definition() -> None:
    compiled = al("compile", LAYER).stdout
    assert compiled == (LAYER / "agentic-layer.json").read_text(), \
        "agentic/agentic-layer.json is stale; regenerate it: tools/al gen agentic"
    # `al check` reads git status of this repository itself: inside a run its objects are in the
    # run's own store (SANDBOX_GIT); outside a run SANDBOX_GIT is empty.
    cp = al("check", LAYER, ok=False, env=SANDBOX_GIT)
    assert cp.returncode == 0 and cp.stdout.strip().endswith("check: ok"), cp.stdout


def test_own_sandbox_image_carries_gitleaks() -> None:
    """The runs the suites start inside al's sandbox push through the privacy gate, which needs
    gitleaks: the image installs a pinned release (8.19 or newer: the first with `gitleaks git` and
    `gitleaks stdin`) and verifies its sha256 before it is unpacked."""
    ir = json.loads(al("compile", LAYER).stdout)
    [sandbox] = [env for env in ir["environments"] if env["id"] == "sandbox"]
    lines = [line for line in sandbox["setup"] if "gitleaks" in line]
    assert len(lines) == 1, sandbox["setup"]
    [line] = lines
    version = re.search(r"releases/download/v(\d+)\.(\d+)\.(\d+)/gitleaks_\1\.\2\.\3_linux_x64\.tar\.gz", line)
    assert version, line
    assert (int(version.group(1)), int(version.group(2))) >= (8, 19), "gitleaks git / gitleaks stdin need 8.19"
    archive = f"gitleaks_{version.group(1)}.{version.group(2)}.{version.group(3)}_linux_x64.tar.gz"
    assert re.search(rf"echo '[0-9a-f]{{64}}  {re.escape(archive)}' \| sha256sum -c -", line), "the archive is verified"
    assert line.index("sha256sum -c") < line.index("tar -x"), "verified before it is unpacked"
    assert "-C /usr/local/bin gitleaks" in line
    assert line in (LAYER / "env" / "Containerfile").read_text(), "the generated image recipe carries the line"


def test_own_layer_requires_the_podman_suites_on_the_host() -> None:
    """al's zte runs the podman suites on this machine for every runtime change, forbids their
    "podman is not installed" skip, and its zero-touch gate cannot pass without them."""
    ir = json.loads(al("compile", LAYER).stdout)
    cmd = next(c for c in ir["codebase"]["commands"] if c["name"] == "test-podman")
    for suite in ("tests/test_sandbox_podman.py", "tests/test_isolation_podman.py", "tests/test_nested_engine.py"):
        assert suite in cmd["run"]
    assert "-rs" in cmd["run"].split()
    assert "kit/runtime" in cmd["covers"]
    zte = next(a for a in ir["adws"] if a["name"] == "zte")
    check = next(s for s in zte["steps"] if s["kind"] == "check" and s.get("cmd") == "test-podman")
    environment = next(e for e in ir["environments"] if e["id"] == check["in"])
    assert environment["kind"] == "nix-devshell"
    assert check["forbidSkipReason"] == "podman is not installed"
    zero_touch = next(r for r in ir["reviews"] if r["id"] == "zero-touch")
    assert "test-podman" in zero_touch["requireChecks"]


def test_own_layer_runs_the_dashboard_suite_on_parallel_workers() -> None:
    """Both dashboard checks of al's own layer run the suite on six workers, whole files per worker
    (a file's browser and module fixtures stay on one worker). The proof command keeps its
    screenshots, Playwright and timeout; the no-browser command stays without Playwright."""
    layer = json.loads((LAYER / "agentic-layer.json").read_text())
    commands = {c["name"]: c for c in layer["codebase"]["commands"]}
    for name in ("test-dashboard", "test-dashboard-proof"):
        run = commands[name]["run"]
        assert "--with pytest-xdist" in run, (name, run)
        assert run.endswith("pytest -q tests -n 6 --dist loadfile)"), (name, run)
    proof = commands["test-dashboard-proof"]
    assert proof["run"].startswith("(cd kit/dashboard && rm -rf shots && AL_DASHBOARD_SHOTS=shots "
                                   "uv run --with pytest --with playwright")
    assert proof["timeout"] == 2400
    assert "playwright" not in commands["test-dashboard"]["run"]


def test_own_layer_declares_a_demo_recipe_and_no_scene() -> None:
    """al's own demo video is generated: the layer holds the recipe (how the demo site starts, which
    paths get which kind of scene) and not one hand-written scene; the video is advisory."""
    ir = json.loads(al("compile", LAYER).stdout)
    demo = ir["demo"]
    assert demo["require"] is False
    assert [r["kind"] for r in demo["rules"]] == ["browser", "terminal", "note"]
    assert demo["scenes"] == [] and "(scene" not in (LAYER / "agentic.rkt").read_text()
    assert demo["programs"] == ["tools/al", "racket"] and demo["maxScenes"] == 8
    assert "tools/showcase/demo_site.py" in demo["start"] and "{port}" in demo["url"]
    promotion = next(p for p in ir["promotions"] if (p["from"], p["to"]) == ("integration", "main"))
    assert promotion["reviewVideo"] == "advisory"
    assert json.loads((LAYER / "agentic-layer.json").read_text())["demo"] == demo
    assert (ROOT / "tools" / "showcase" / "demo_site.py").is_file()       # what the recipe's #:start runs


def test_own_layer_sends_batch_fix_runs_to_zte() -> None:
    assert json.loads((LAYER / "agentic-layer.json").read_text())["testing"]["fixAdw"] == "zte"
    assert json.loads(al("compile", LAYER).stdout)["testing"]["fixAdw"] == "zte"
