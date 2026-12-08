"""`al settle` and `al runs LAYER prune` remove the large directory copies under agents/<id>/scratch
(an agent's copy of the tree, a baseline checkout) and list them in scratch/REMOVED.json; they keep the
small files, al's own keep/, symlinks and their targets, live worktrees and directories holding a .git
directory. On the scenario of kit/dashboard/tests/settle_fixtures.py."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from conftest import KIT, al

sys.path.insert(0, str(KIT / "dashboard" / "tests"))
import settle_fixtures as sf  # noqa: E402

MB = 1 << 20


@pytest.fixture(scope="module")
def scenario_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("al-settle-scratch") / "s"
    sf.build_scenario(root)
    return root


@pytest.fixture()
def scenario(tmp_path: Path, scenario_root: Path) -> dict[str, Path]:
    root = tmp_path / "s"
    shutil.copytree(scenario_root, root, symlinks=True)
    return {"root": root, "repo": root / "orchard", "layer": root / "orchard.al"}


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout.strip()


def sparse(path: Path, size: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as fh:
        fh.truncate(size)


def make_scratch(layer: Path, repo: Path, run: str, outside: Path) -> dict[str, Path]:
    """agents/<run>/scratch with two copies that go (full, main-abc123) and everything that stays."""
    scratch = layer / "agents" / run / "scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    sparse(outside / "huge.bin", 200 * MB)
    sparse(scratch / "full" / "big.bin", 150 * MB)
    (scratch / "full" / "link").symlink_to(outside)
    (scratch / "notes.md").write_text("what I tried\n")
    (scratch / "run-notes.log").write_text("step 1\n")
    (scratch / "keep").mkdir()
    (scratch / "keep" / "changes.diff").write_text("--- a\n+++ b\n")
    (scratch / "small").mkdir()
    (scratch / "small" / "a.txt").write_text("x" * 1024)
    (scratch / "big-link").symlink_to(outside)
    git(repo, "worktree", "add", "-q", "--detach", str(scratch / "wt"), "main")
    sparse(scratch / "wt" / "src" / "untracked.bin", 150 * MB)
    (scratch / "clone" / ".git").mkdir(parents=True)
    (scratch / "clone" / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    sparse(scratch / "clone" / "src" / "big.bin", 150 * MB)
    (scratch / "main-abc123").mkdir()
    (scratch / "main-abc123" / ".git").write_text(f"gitdir: {outside.parent / 'gone' / '.git' / 'worktrees' / 'x'}\n")
    sparse(scratch / "main-abc123" / "big.bin", 150 * MB)
    return {"scratch": scratch, "outside": outside}


STAYS = ["notes.md", "run-notes.log", "keep/changes.diff", "small/a.txt", "wt", "clone"]
GOES = ["full", "main-abc123"]


def all_there(where: dict[str, Path]) -> None:
    scratch = where["scratch"]
    for name in STAYS + GOES:
        assert (scratch / name).exists(), name
    assert (scratch / "big-link").is_symlink()
    assert (where["outside"] / "huge.bin").stat().st_size == 200 * MB


def test_settle_removes_large_scratch_copies_and_records_them(scenario):
    layer, run = scenario["layer"], sf.OPEN[0]
    where = make_scratch(layer, scenario["repo"], run, scenario["root"] / "outside")
    scratch = where["scratch"]
    cp = al("settle", layer, run, "--as", "abandoned", "--who", "Ada")
    assert cp.returncode == 0
    for name in GOES:
        assert not (scratch / name).exists(), name
    record = json.loads((scratch / "REMOVED.json").read_text())
    assert sorted(r["name"] for r in record["removed"]) == GOES
    for item in record["removed"]:
        assert item["bytes"] >= 150 * MB and item["files"] >= 1 and item["by"] == "al settle" and item["at"]
    for name in STAYS:
        assert (scratch / name).exists(), name
    assert (scratch / "big-link").is_symlink()
    assert (where["outside"] / "huge.bin").stat().st_size == 200 * MB
    assert sorted(k["name"] for k in record["kept"]) == ["clone", "wt"]
    assert len(re.findall(r"^removed 2 scratch copies \(", cp.stdout, re.MULTILINE)) == 1, cp.stdout
    assert f"listed in agents/{run}/scratch/REMOVED.json" in cp.stdout
    assert f"kept agents/{run}/scratch/wt (" in cp.stdout
    assert f"kept agents/{run}/scratch/clone (" in cp.stdout
    for name in ("state.json", "settlement.json"):
        assert (layer / "agents" / run / name).is_file()


def test_settle_keep_scratch_keeps_everything(scenario):
    layer, run = scenario["layer"], sf.OPEN[0]
    where = make_scratch(layer, scenario["repo"], run, scenario["root"] / "outside")
    cp = al("settle", layer, run, "--as", "abandoned", "--who", "Ada", "--keep-scratch")
    all_there(where)
    assert not (where["scratch"] / "REMOVED.json").exists()
    assert "scratch" not in cp.stdout


def test_settle_threshold_is_per_layer(scenario):
    layer, run = scenario["layer"], sf.OPEN[0]
    where = make_scratch(layer, scenario["repo"], run, scenario["root"] / "outside")
    setting = layer / "agents" / "settings" / "scratch.json"
    setting.parent.mkdir(parents=True, exist_ok=True)
    setting.write_text(json.dumps({"version": 1, "maxDirMB": 500}))
    al("settle", layer, run, "--as", "abandoned", "--who", "Ada")
    all_there(where)
    assert not (where["scratch"] / "REMOVED.json").exists()


def test_prune_dry_run_lists_scratch_and_removes_nothing(scenario):
    layer, run = scenario["layer"], sf.MERGED[0]
    where = make_scratch(layer, scenario["repo"], run, scenario["root"] / "outside")
    cp = al("runs", layer, "prune", "--landed", "--older-than", "1", "--dry-run")
    line = next((x for x in cp.stdout.splitlines() if "would remove 2 scratch copies (" in x), "")
    assert line, cp.stdout
    assert re.search(r"\(\d+\.\d MB, \d+ files\)", line) and "full" in line and "main-abc123" in line
    assert f"agents/{run}/scratch" in line
    all_there(where)
    assert not (where["scratch"] / "REMOVED.json").exists()


def test_prune_removes_scratch_of_runs_settled_earlier(scenario):
    layer, repo, run = scenario["layer"], scenario["repo"], sf.OPEN[0]
    al("settle", layer, run, "--as", "abandoned", "--who", "Ada", "--keep-scratch")
    state = json.loads((layer / "agents" / run / "state.json").read_text())
    ended = datetime.fromisoformat(state["ended"].replace("Z", "+00:00"))
    assert datetime.now(timezone.utc) - ended > timedelta(days=1)   # the fixture's runs ended days ago
    al("runs", layer, "prune", "--landed", "--older-than", "1")
    first = json.loads((layer / "agents" / run / "settlement.json").read_text())["pruned"]
    assert first["branch"] == f"al/{run}"
    where = make_scratch(layer, repo, run, scenario["root"] / "outside")
    cp = al("runs", layer, "prune", "--landed", "--older-than", "1")
    assert "removed 2 scratch copies (" in cp.stdout, cp.stdout
    assert not (where["scratch"] / "full").exists()
    assert (where["scratch"] / "REMOVED.json").is_file()
    pruned = json.loads((layer / "agents" / run / "settlement.json").read_text())["pruned"]
    assert pruned["branch"] == first["branch"] and pruned["tip"] == first["tip"]
    assert sorted(pruned["scratch"]["dirs"]) == GOES and pruned["scratch"]["bytes"] >= 300 * MB


def test_running_run_scratch_is_untouched(scenario):
    layer, run = scenario["layer"], sf.RESTARTS[0]
    where = make_scratch(layer, scenario["repo"], run, scenario["root"] / "outside")
    cp = al("settle", layer, run, "--as", "abandoned", "--who", "Ada", ok=False)
    assert cp.returncode == 3
    al("runs", layer, "prune", "--landed", "--older-than", "0")
    all_there(where)
    assert not (where["scratch"] / "REMOVED.json").exists()
