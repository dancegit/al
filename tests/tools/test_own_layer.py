"""al's own layer (agentic/, in-repo, committed with the repository): its declared stand-in, what
`al explain` says about it, and that the committed generated layer equals its definition and that
regenerating it from the current kit changes nothing."""
from __future__ import annotations

import dataclasses
import json
import re
import sys
from types import SimpleNamespace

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
    cp = al("gen", LAYER, "--check", ok=False, env=SANDBOX_GIT)
    assert cp.returncode == 0, "agentic/ is stale: run tools/al gen agentic and include the result\n" + cp.stdout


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


def test_own_sandbox_image_installs_pinned_agent_clis() -> None:
    """al's own image installs claude from the kit's pin table (tools/al CLI_PINS): a sha256-checked,
    versioned artefact, never an unverified script piped to bash."""
    import importlib.machinery
    import importlib.util

    loader = importlib.machinery.SourceFileLoader("al_tool_own", str(ROOT / "tools/al"))
    spec = importlib.util.spec_from_loader("al_tool_own", loader)
    tool = importlib.util.module_from_spec(spec)
    loader.exec_module(tool)
    text = (LAYER / "env" / "Containerfile").read_text()
    assert "| bash" not in text
    assert text.count(f"RUN {tool.AGENT_CLI_INSTALL['claude-code']}\n") == 1
    data = json.loads((LAYER / "agentic-layer.json").read_text())
    [sandbox] = [env for env in data["environments"] if env["id"] == "sandbox"]
    assert not [line for line in sandbox["setup"] if "install.sh" in line], sandbox["setup"]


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


def test_own_layer_proves_python_proof_provider_tests_only_in_the_host_check() -> None:
    """`test-python-proof-provider` is the only declared check for its test file: `test-runtime`
    excludes it, the provider check runs on the host engine with the proof-tools interpreter and
    logs each test (`-rA`), and the zero-touch gate requires it and forbids its skip."""
    ir = json.loads(al("compile", LAYER).stdout)
    commands = {c["name"]: c for c in ir["codebase"]["commands"]}
    provider = commands["test-python-proof-provider"]
    assert provider["hostTool"] == "proof-tools"
    assert "AL_PROOF_REAL_TOOLS=1" in provider["run"]
    assert " -rA " in provider["run"] and "tests/test_python_proof_provider.py" in provider["run"]
    assert "--ignore=tests/test_python_proof_provider.py" in commands["test-runtime"]["run"]
    zte = next(a for a in ir["adws"] if a["name"] == "zte")
    check = next(s for s in zte["steps"] if s["kind"] == "check" and s.get("cmd") == "test-python-proof-provider")
    environment = next(e for e in ir["environments"] if e["id"] == check["in"])
    assert environment["kind"] == "nix-devshell"
    assert check["forbidSkipReason"] == "proof tools are not configured"
    zero_touch = next(r for r in ir["reviews"] if r["id"] == "zero-touch")
    assert "test-python-proof-provider" in zero_touch["requireChecks"]


def test_own_dashboard_sandbox_image_installs_ripgrep() -> None:
    """The zte sandbox image carries `rg` for the agents' searches."""
    containerfile = (LAYER / "env" / "Containerfile").read_text()
    assert "ripgrep" in containerfile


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


# ---------------------------------------------------------------- targeted testing of al's own layer

def _runtime():
    """The runtime's selection and depth planning, imported from kit/runtime in this process."""
    if str(ROOT / "kit" / "runtime") not in sys.path:
        sys.path.insert(0, str(ROOT / "kit" / "runtime"))
    from adw_modules import affected, ir, selection, testing
    return affected, ir, selection, testing


def _own_layer(tmp_path):
    """The committed IR, with its layer directory in tmp_path: no learned map, batch or local
    setting of a real machine is read."""
    _, ir, _, _ = _runtime()
    return dataclasses.replace(ir.load(LAYER), layer_dir=tmp_path)


def _plan(tmp_path, monkeypatch, name: str, changed: list[str]):
    affected, _, _, testing = _runtime()
    layer = _own_layer(tmp_path)
    monkeypatch.setattr(affected, "changed", lambda *args, **kwargs: list(changed))
    monkeypatch.setattr(testing, "_numstat", lambda *args, **kwargs: "")
    state = SimpleNamespace(adw_id="0wn0001a", adw="zte", klass="bug", worktree=str(ROOT), testing={})
    return testing.plan_check(layer, state, SimpleNamespace(sandbox=None),
                              {"name": name, "cmd": name, "depth": "targeted"}, "check", "base", "tree")


def _select(tmp_path, name: str, changed: list[str]):
    _, _, selection, _ = _runtime()
    layer = _own_layer(tmp_path)
    return selection.select(layer, layer.cmd(name), changed, root=ROOT)


def test_own_layer_selects_dashboard_tests_for_a_static_change(tmp_path, monkeypatch) -> None:
    changed = ["kit/dashboard/static/app.js"]
    proof = _plan(tmp_path, monkeypatch, "test-dashboard-proof", changed)
    assert proof.depth == "targeted", proof.why
    run = proof.command["run"]
    assert "tests/test_server.py" in run and "tests/test_browser.py" in run
    assert not run.endswith("pytest -q tests -n 6 --dist loadfile)")
    tools = _plan(tmp_path, monkeypatch, "test-tools", changed)
    assert tools.depth == "targeted", tools.why
    assert sorted(tools.selection.tests) == ["tests/tools/test_dashboard_e2e.py", "tests/tools/test_dashboard_gen.py"]
    assert " tests/tools " not in tools.command["run"] + " "


def test_own_layer_selects_tools_tests_that_load_a_changed_tool(tmp_path, monkeypatch) -> None:
    chosen = _select(tmp_path, "test-tools", ["tools/al_deploy.py"])
    assert {"tests/tools/test_deploy.py", "tests/tools/test_provision.py", "tests/tools/test_hosts_cli.py",
            "tests/tools/test_dashboard_remote.py"} <= set(chosen.tests), chosen.tests
    assert chosen.unmapped == []
    plan = _plan(tmp_path, monkeypatch, "test-tools", ["tools/al_deploy.py"])
    assert plan.depth == "targeted", plan.why


def test_own_layer_unmappable_change_runs_full_and_says_why(tmp_path, monkeypatch) -> None:
    plan = _plan(tmp_path, monkeypatch, "test-tools", ["tools/al"])
    assert plan.depth == "full"
    assert plan.why == "escalated: unmapped path tools/al: no selection strategy maps it to a test"


def test_own_layer_sends_batch_fix_runs_to_zte() -> None:
    assert json.loads((LAYER / "agentic-layer.json").read_text())["testing"]["fixAdw"] == "zte"
    assert json.loads(al("compile", LAYER).stdout)["testing"]["fixAdw"] == "zte"
