"""Selection of the tests a change concerns (adw_modules/selection.py): changed tests, the declared
path map, import graphs for Python, JavaScript/TypeScript, Go and Rust, the codebase's own selector,
their union and order, `#:test-root`, and filling `{tests}` / `{files}` / `{packages}`. Runs on the
tiny fixture repositories under tests/data/selection; no run, no agent."""
from __future__ import annotations

import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from adw_modules import selection
from adw_modules.ir import load

DATA = Path(__file__).resolve().parent / "data" / "selection"


def _repo(tmp_path: Path, language: str, into: str = "") -> Path:
    """A copy of one fixture repository (no git needed: selection reads the tree as it is)."""
    repo = tmp_path / "repo"
    shutil.copytree(DATA / language, repo / into if into else repo, ignore=shutil.ignore_patterns("conftest.py"),
                    dirs_exist_ok=True)
    return repo


def _cmd(**over) -> dict:
    return {"name": "unit", "run": "pytest -q", "covers": ["pkg", "tests"], "always": False, "reuse": True,
            "targeted": "pytest -q {tests}", **over}


def _layer(make_layer, repo: Path, cmd: dict):
    return load(make_layer({"codebase": {"root": str(repo), "commands": [cmd]}}))


def _select(make_layer, repo: Path, changed: list[str], **over) -> selection.Selection:
    cmd = _cmd(**over)
    return selection.select(_layer(make_layer, repo, cmd), cmd, changed, root=repo)


# ---------------------------------------------------------------- strategies

def test_changed_tests_always_first_and_within_covers(tmp_path, make_layer):
    repo = _repo(tmp_path, "python")
    (repo / "other").mkdir()
    (repo / "other" / "test_x.py").write_text("def test_x():\n    pass\n", encoding="utf-8")
    result = _select(make_layer, repo, ["other/test_x.py", "pkg/core.py", "tests/test_plugin.py"], select=["imports"])
    assert result.tests == ["tests/test_plugin.py", "tests/test_core.py", "tests/test_util.py"]
    assert result.by_strategy == {"changed-tests": 1, "imports": 2}
    assert result.unmapped == []
    assert selection.is_test("tests/test_core.py", None) and not selection.is_test("pkg/core.py", None)


def test_changed_test_that_was_deleted_is_not_selected(tmp_path, make_layer):
    repo = _repo(tmp_path, "python")
    result = _select(make_layer, repo, ["tests/test_gone.py"], select=["changed-tests"])
    assert result.tests == [] and result.unmapped == []


def test_path_map_name_and_dir(tmp_path, make_layer):
    repo = _repo(tmp_path, "python")
    (repo / "lib" / "deep" / "tests").mkdir(parents=True)
    (repo / "lib" / "deep" / "thing.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "lib" / "deep" / "tests" / "test_thing.py").write_text("def test_thing():\n    pass\n", encoding="utf-8")
    path_map = [{"source": "pkg/{name}.py", "tests": "tests/test_{name}.py"},
                {"source": "lib/{dir}/{name}.py", "tests": "lib/{dir}/tests/test_{name}.py"}]
    result = _select(make_layer, repo, ["lib/deep/thing.py", "pkg/plugin.py", "pkg/__init__.py"],
                     covers=[], select=["path-map"], pathMap=path_map)
    assert result.tests == ["lib/deep/tests/test_thing.py", "tests/test_plugin.py"]
    assert result.by_strategy == {"path-map": 2}
    assert result.unmapped == ["pkg/__init__.py"]  # tests/test___init__.py does not exist: nothing selected


def test_python_imports_transitive(tmp_path, make_layer):
    repo = _repo(tmp_path, "python")
    result = _select(make_layer, repo, ["pkg/core.py"], select=["imports"])
    assert result.tests == ["tests/test_core.py", "tests/test_util.py"]
    assert "tests/test_plugin.py" not in result.tests  # loaded by name only: the batch catches what this misses
    assert result.unmapped == []


def test_python_from_package_import_module(tmp_path, make_layer):
    repo = _repo(tmp_path, "python")
    (repo / "pkg" / "rel.py").write_text("from .core import total\n\nX = total([1])\n", encoding="utf-8")
    (repo / "tests" / "test_rel.py").write_text("from pkg.rel import X\n\n\ndef test_x():\n    assert X == 1\n",
                                                encoding="utf-8")
    assert _select(make_layer, repo, ["pkg/util.py"], select=["imports"]).tests == ["tests/test_util.py"]
    assert _select(make_layer, repo, ["pkg/core.py"], select=["imports"]).tests == [
        "tests/test_core.py", "tests/test_rel.py", "tests/test_util.py"]  # a relative import counts too



def test_python_file_loaders_and_sys_path_count_as_imports(tmp_path, make_layer):
    """A test that loads a tool by file path (spec_from_file_location) or after putting its
    directory on sys.path selects for a change to that tool; nothing is left unmapped."""
    repo = tmp_path / "repo"
    (repo / "tools").mkdir(parents=True)
    (repo / "tests" / "tools").mkdir(parents=True)
    (repo / "tools" / "al_gizmo.py").write_text("GIZMO = 1\n", encoding="utf-8")
    (repo / "tools" / "al_widget.py").write_text("WIDGET = 2\n", encoding="utf-8")
    (repo / "tests" / "tools" / "gizmo_host.py").write_text(
        "import importlib.util\nfrom pathlib import Path\n\nROOT = Path(__file__).resolve().parents[2]\n"
        "spec = importlib.util.spec_from_file_location(\"al_gizmo\", ROOT / \"tools\" / \"al_gizmo.py\")\n"
        "al_gizmo = importlib.util.module_from_spec(spec)\nspec.loader.exec_module(al_gizmo)\n", encoding="utf-8")
    (repo / "tests" / "tools" / "test_gizmo.py").write_text(
        "from gizmo_host import al_gizmo\n\n\ndef test_gizmo():\n    assert al_gizmo.GIZMO == 1\n", encoding="utf-8")
    (repo / "tests" / "tools" / "test_widget.py").write_text(
        "import sys\nfrom pathlib import Path\n\nROOT = Path(__file__).resolve().parents[2]\n"
        "sys.path.insert(0, str(ROOT / \"tools\"))\nimport al_widget  # noqa: E402\n\n\n"
        "def test_widget():\n    assert al_widget.WIDGET == 2\n", encoding="utf-8")
    (repo / "tests" / "tools" / "test_other.py").write_text("def test_other():\n    pass\n", encoding="utf-8")
    gizmo = _select(make_layer, repo, ["tools/al_gizmo.py"], covers=["tools", "tests"], select=["imports"])
    assert "tests/tools/test_gizmo.py" in gizmo.tests and "tests/tools/test_other.py" not in gizmo.tests
    assert gizmo.unmapped == []
    widget = _select(make_layer, repo, ["tools/al_widget.py"], covers=["tools", "tests"], select=["imports"])
    assert "tests/tools/test_widget.py" in widget.tests and "tests/tools/test_other.py" not in widget.tests
    assert widget.unmapped == []

def test_typescript_imports_relative_and_index(tmp_path, make_layer):
    repo = _repo(tmp_path, "typescript")
    (repo / "src" / "lib").mkdir()
    (repo / "src" / "lib" / "index.ts").write_text("export const one = 1;\n", encoding="utf-8")
    (repo / "test" / "lib.spec.ts").write_text("import { one } from '../src/lib';\n", encoding="utf-8")
    result = _select(make_layer, repo, ["src/a.ts"], covers=["src", "test"], select=["imports"])
    assert result.tests == ["src/a.test.ts", "test/b.spec.ts"]
    index = _select(make_layer, repo, ["src/lib/index.ts"], covers=["src", "test"], select=["imports"])
    assert index.tests == ["test/lib.spec.ts"]


def test_javascript_require(tmp_path, make_layer):
    repo = _repo(tmp_path, "typescript")
    result = _select(make_layer, repo, ["src/c.js"], covers=["src", "test"], select=["imports"])
    assert result.tests == ["src/c.test.js"]


def test_go_packages(tmp_path, make_layer):
    repo = _repo(tmp_path, "go")
    result = _select(make_layer, repo, ["cart/cart.go"], covers=[], select=["imports"], targeted="go test {packages}")
    assert result.packages == ["./cart", "./price"]
    assert result.tests == ["cart/cart_test.go", "price/price_test.go"]
    assert selection.fill("go test {packages}", result) == "go test ./cart ./price"
    only = _select(make_layer, repo, ["price/price.go"], covers=[], select=["imports"])
    assert only.packages == ["./price"] and only.unmapped == []


def test_rust_crates(tmp_path, make_layer):
    repo = _repo(tmp_path, "rust")
    result = _select(make_layer, repo, ["core/src/lib.rs"], covers=[], select=["imports"],
                     targeted="cargo test {packages}")
    assert result.packages == ["core", "app"]
    assert selection.fill("cargo test {packages}", result) == "cargo test -p core -p app"
    assert _select(make_layer, repo, ["app/src/main.rs"], covers=[], select=["imports"]).packages == ["app"]


def test_other_language_contributes_nothing(tmp_path, make_layer):
    repo = _repo(tmp_path, "python")
    (repo / "pkg" / "legacy.rb").write_text("puts 1\n", encoding="utf-8")
    result = _select(make_layer, repo, ["pkg/legacy.rb"], select=["changed-tests", "imports"])
    assert result.tests == [] and result.packages == []
    assert result.unmapped == ["pkg/legacy.rb"]


# ---------------------------------------------------------------- union, selector, test root, fill

def test_union_keeps_order_and_counts_new_per_strategy(tmp_path, make_layer):
    repo = _repo(tmp_path, "python")
    result = _select(make_layer, repo, ["pkg/core.py", "tests/test_util.py"],
                     select=["changed-tests", "path-map", "imports"],
                     pathMap=[{"source": "pkg/{name}.py", "tests": "tests/test_{name}.py"}])
    assert result.tests == ["tests/test_util.py", "tests/test_core.py"]  # imports found both again: counted once
    assert result.by_strategy == {"changed-tests": 1, "path-map": 1}


def test_learned_entries_are_always_added(tmp_path, make_layer):
    repo = _repo(tmp_path, "python")
    cmd = _cmd(select=["imports"])
    layer = _layer(make_layer, repo, cmd)
    from adw_modules import testing

    testing.learn(layer, "unit", ["pkg/plugin.py"], ["tests/test_plugin.py::test_plugin_by_name"], "b0000001")
    result = selection.select(layer, cmd, ["pkg/plugin.py"], root=repo)
    assert result.tests == ["tests/test_plugin.py::test_plugin_by_name"]
    assert result.by_strategy == {"learned": 1} and result.unmapped == []


def test_command_strategy_reads_lines_and_survives_failure(tmp_path, make_layer):
    repo = _repo(tmp_path, "python")
    script = ("printf '%s' \"$AL_CHANGED\" > seen.txt; printf '\\n%s' \"$AL_BASE\" >> seen.txt; "
              "printf 'tests/test_plugin.py\\n\\n'")
    cmd = _cmd(select=["command"], selectCmd=script)
    layer = _layer(make_layer, repo, cmd)
    result = selection.select(layer, cmd, ["pkg/plugin.py"], root=repo, base="abc123")
    assert result.tests == ["tests/test_plugin.py"] and result.by_strategy == {"command": 1}
    assert (repo / "seen.txt").read_text(encoding="utf-8") == "pkg/plugin.py\nabc123"
    failing = _cmd(select=["command"], selectCmd="echo broken >&2; exit 3")
    result = selection.select(_layer(make_layer, repo, failing), failing, ["pkg/plugin.py"], root=repo)
    assert result.tests == [] and result.unmapped == ["pkg/plugin.py"]
    assert any("select-cmd" in note and "exit 3" in note for note in result.notes)


def test_test_root_relativises_and_drops_outside(tmp_path, make_layer):
    repo = _repo(tmp_path, "python", into="app")
    (repo / "tools").mkdir()
    (repo / "tools" / "test_tool.py").write_text("def test_tool():\n    pass\n", encoding="utf-8")
    cmd = _cmd(covers=[], testRoot="app", select=["imports"], targeted="pytest -q {tests} --files {files}")
    result = selection.select(_layer(make_layer, repo, cmd), cmd, ["app/pkg/core.py", "tools/test_tool.py"], root=repo)
    assert result.tests == ["tests/test_core.py", "tests/test_util.py"]
    assert result.files == ["pkg/core.py"]
    assert any("tools/test_tool.py" in note and "test-root" in note for note in result.notes)


# ---------------------------------------------------------------- each check's own test root

_IMPORTER = ("import sys\nfrom pathlib import Path\n\nROOT = Path(__file__).resolve().parents[{up}]\n"
             "sys.path.insert(0, str(ROOT / \"kit\" / \"runtime\"))\n\nfrom adw_modules import core\n\n\n"
             "def test_core():\n    assert core.X == 1\n")


def _roots_repo(tmp_path: Path) -> Path:
    """Three test roots shaped like this layer's: tests/tools, kit/dashboard/tests, kit/runtime/tests."""
    repo = tmp_path / "repo"
    files = {"kit/runtime/adw_modules/__init__.py": "",
             "kit/runtime/adw_modules/core.py": "X = 1\n",
             "kit/runtime/tests/test_core.py": "from adw_modules import core\n\n\ndef test_core():\n    assert core.X == 1\n",
             "kit/dashboard/tests/test_x.py": _IMPORTER.format(up=3),
             "tests/tools/test_tool.py": _IMPORTER.format(up=2)}
    for relative, text in files.items():
        (repo / relative).parent.mkdir(parents=True, exist_ok=True)
        (repo / relative).write_text(text, encoding="utf-8")
    return repo


_ROOT_CMDS = [
    {"name": "tools", "run": "pytest tests/tools -q -n 4", "covers": ["tools", "tests/tools", "kit"], "always": False,
     "reuse": True, "targeted": "pytest -q {tests}", "select": ["changed-tests", "imports"]},
    {"name": "dashboard", "run": "(cd kit/dashboard && pytest -q tests)", "testRoot": "kit/dashboard",
     "covers": ["kit/dashboard", "kit/runtime"], "always": False, "reuse": True,
     "targeted": "(cd kit/dashboard && pytest -q {tests})", "select": ["changed-tests", "imports"]},
    {"name": "runtime", "run": "(cd kit/runtime && pytest -q)", "covers": ["kit/runtime"], "always": False,
     "reuse": True, "targeted": "(cd kit/runtime && pytest -q {tests})", "select": ["changed-tests", "imports"]},
]


def _check_step(cmd: str) -> dict:
    return {"name": cmd, "kind": "check", "cmd": cmd}


def _roots_layer(make_layer, repo: Path, checks: tuple[str, ...] = ("tools", "dashboard", "runtime"), *,
                 tests_paths: bool = True):
    codebase = {"root": str(repo), "commands": _ROOT_CMDS}
    if tests_paths:
        codebase["paths"] = {"protected": [], "tests": ["tests/tools", "kit/dashboard/tests", "kit/runtime/tests"]}
    return load(make_layer({"codebase": codebase,
                            "adws": [{"name": "demo", "steps": [_check_step(name) for name in checks]}]}))


def test_each_check_passes_only_tests_in_its_own_test_root(tmp_path, make_layer):
    repo = _roots_repo(tmp_path)
    layer = _roots_layer(make_layer, repo)
    changed = ["kit/dashboard/tests/test_x.py", "kit/runtime/adw_modules/core.py"]
    tools = selection.select(layer, layer.cmd("tools"), changed, root=repo)
    assert tools.tests == ["tests/tools/test_tool.py"]
    assert not any(test.startswith("kit/") for test in tools.tests)
    assert tools.routed == {"kit/dashboard/tests/test_x.py": "dashboard"}
    assert tools.unselected == [] and tools.unmapped == []
    dashboard = selection.select(layer, layer.cmd("dashboard"), changed, root=repo)
    assert "tests/test_x.py" in dashboard.tests


def test_changed_test_in_own_root_is_still_selected(tmp_path, make_layer):
    repo = _roots_repo(tmp_path)
    layer = _roots_layer(make_layer, repo)
    tools = selection.select(layer, layer.cmd("tools"), ["tests/tools/test_tool.py"], root=repo)
    assert tools.tests == ["tests/tools/test_tool.py"]
    assert tools.by_strategy == {"changed-tests": 1}


def test_changed_test_in_no_required_checks_root_is_unselected(tmp_path, make_layer):
    repo = _roots_repo(tmp_path)
    layer = _roots_layer(make_layer, repo, checks=("tools", "dashboard"))
    state = SimpleNamespace(adw="demo", adw_id="t", worktree=str(repo))
    path = "kit/runtime/tests/test_core.py"
    tools = selection.select(layer, layer.cmd("tools"), [path], root=repo, state=state)
    assert not any(test.startswith("kit/") for test in tools.tests)
    assert tools.unselected == [path] and tools.routed == {}
    assert any(path in note and "not selected" in note for note in tools.notes)


def test_own_test_dirs_come_from_the_command(tmp_path, make_layer):
    repo = _roots_repo(tmp_path)
    layer = _roots_layer(make_layer, repo)
    assert selection.own_test_dirs(layer.cmd("tools"), layer) == ["tests/tools"]
    assert selection.own_test_dirs(layer.cmd("dashboard"), layer) == ["kit/dashboard/tests"]  # `tests` after the cd
    assert selection.own_test_dirs(layer.cmd("runtime"), layer) == ["kit/runtime/tests"]
    bare = _roots_layer(make_layer, repo, tests_paths=False)
    assert selection.own_test_dirs(bare.cmd("tools"), bare) == []


def test_fill_quotes_paths():
    chosen = selection.Selection(tests=["tests/test a.py", "tests/b.py"], files=["src/x y.py"])
    assert selection.fill("pytest -q {tests}", chosen) == "pytest -q 'tests/test a.py' tests/b.py"
    assert selection.fill("lint {files}", chosen) == "lint 'src/x y.py'"
    assert selection.fill("go test {packages}", selection.Selection()) == "go test "


@pytest.mark.parametrize("path, expected", [
    ("tests/test_core.py", True), ("pkg/core_test.py", True), ("cart/cart_test.go", True),
    ("src/a.test.ts", True), ("test/b.spec.tsx", True), ("src/__tests__/x.js", True),
    ("core/tests/basic.rs", True), ("pkg/core.py", False), ("src/a.ts", False), ("core/src/lib.rs", False),
])
def test_is_test_patterns(path, expected):
    assert selection.is_test(path, None) is expected
