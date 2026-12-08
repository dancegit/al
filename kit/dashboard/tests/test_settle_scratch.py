"""release_scratch (the large directory copies under agents/<id>/scratch that a settled run gives back)
and POST /api/settle with and without keep_scratch, on the scenario of settle_fixtures."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

import dashboard as d
import settle_fixtures as sf
from conftest import start_server, stop_server
from test_start import post

RUN = sf.OPEN[0]
MB = 1 << 20
GOES = ["full", "main-abc123"]


@pytest.fixture(scope="module")
def scenario_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("settle-scratch") / "s"
    sf.build_scenario(root)
    return root


@pytest.fixture()
def scenario(tmp_path: Path, scenario_root: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    monkeypatch.delenv("AL_APP_ROOT", raising=False)
    root = tmp_path / "s"
    shutil.copytree(scenario_root, root, symlinks=True)
    return {"root": root, "repo": root / "orchard", "layer": root / "orchard.al"}


def sparse(path: Path, size: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as fh:
        fh.truncate(size)


def make_scratch(scenario: dict[str, Path], run: str = RUN) -> Path:
    layer, repo, outside = scenario["layer"], scenario["repo"], scenario["root"] / "outside"
    scratch = layer / "agents" / run / "scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    sparse(outside / "huge.bin", 200 * MB)
    sparse(scratch / "full" / "big.bin", 150 * MB)
    (scratch / "full" / "link").symlink_to(outside)
    (scratch / "notes.md").write_text("what I tried\n")
    (scratch / "keep").mkdir()
    (scratch / "keep" / "changes.diff").write_text("--- a\n+++ b\n")
    (scratch / "small").mkdir()
    (scratch / "small" / "a.txt").write_text("x" * 1024)
    (scratch / "big-link").symlink_to(outside)
    subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "--detach", str(scratch / "wt"), "main"],
                   check=True, capture_output=True)
    sparse(scratch / "wt" / "src" / "untracked.bin", 150 * MB)
    (scratch / "clone" / ".git").mkdir(parents=True)
    (scratch / "clone" / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    sparse(scratch / "clone" / "src" / "big.bin", 150 * MB)
    (scratch / "main-abc123").mkdir()
    (scratch / "main-abc123" / ".git").write_text(f"gitdir: {scenario['root'] / 'gone' / '.git' / 'worktrees' / 'x'}\n")
    sparse(scratch / "main-abc123" / "big.bin", 150 * MB)
    return scratch


def everything_there(scratch: Path, outside: Path) -> None:
    for name in ("notes.md", "keep/changes.diff", "small/a.txt", "wt", "clone", *GOES):
        assert (scratch / name).exists(), name
    assert (scratch / "big-link").is_symlink()
    assert (outside / "huge.bin").stat().st_size == 200 * MB


# ---------------------------------------------------------------- the model

def test_release_scratch_dry_run_lists_and_removes_nothing(scenario):
    scratch = make_scratch(scenario)
    result = d.release_scratch(scenario["layer"], RUN, scenario["repo"], dry_run=True)
    assert [r["name"] for r in result["removed"]] == GOES
    assert result["bytes"] >= 300 * MB and result["error"] == ""
    everything_there(scratch, scenario["root"] / "outside")
    assert not (scratch / "REMOVED.json").exists()
    assert d.scratch_lines(result, RUN, dry_run=True)[0].startswith("would remove 2 scratch copies (")


def test_release_scratch_removes_the_copies_and_says_what_it_kept(scenario):
    scratch = make_scratch(scenario)
    result = d.release_scratch(scenario["layer"], RUN, scenario["repo"], by="test")
    assert [r["name"] for r in result["removed"]] == GOES
    for name in GOES:
        assert not (scratch / name).exists()
    kept = {k["name"]: k["why"] for k in result["kept"]}
    assert set(kept) == {"wt", "clone"}
    assert "registered git worktree" in kept["wt"]
    assert "contains a .git directory" in kept["clone"]
    assert all(k["bytes"] >= 150 * MB for k in result["kept"])
    assert all(item["name"] != "big-link" for item in result["removed"] + result["kept"])
    assert (scratch / "big-link").is_symlink() and (scenario["root"] / "outside" / "huge.bin").is_file()
    assert (scratch / "notes.md").is_file() and (scratch / "keep" / "changes.diff").is_file()
    record = json.loads((scratch / "REMOVED.json").read_text())
    assert record["version"] == 1 and [r["name"] for r in record["removed"]] == GOES
    assert all(r["by"] == "test" and r["at"] for r in record["removed"])


def test_scratch_measure_goes_on_past_a_git_directory(tmp_path):
    (tmp_path / "c" / ".git").mkdir(parents=True)
    (tmp_path / "c" / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    sparse(tmp_path / "c" / "src" / "big.bin", 150 * MB)
    size, files, why = d._scratch_measure(tmp_path / "c", (tmp_path / "c").lstat().st_dev)
    assert size >= 150 * MB and files >= 1
    assert why.startswith("contains a .git directory")
    assert size == 150 * MB         # .git/HEAD is not counted


def test_release_scratch_refuses_a_bad_run_id(scenario):
    assert d.release_scratch(scenario["layer"], "../x")["error"] == "not a run id"


def test_release_scratch_bad_setting_removes_nothing(scenario):
    scratch = make_scratch(scenario)
    setting = scenario["layer"] / d.SCRATCH_SETTING_FILE
    setting.parent.mkdir(parents=True, exist_ok=True)
    for text in ("{not json", json.dumps({"version": 1, "maxDirMB": 0}), json.dumps({"version": 1, "maxDirMB": "x"})):
        setting.write_text(text)
        result = d.release_scratch(scenario["layer"], RUN, scenario["repo"])
        assert result["error"].startswith(d.SCRATCH_SETTING_FILE) and not result["removed"]
        everything_there(scratch, scenario["root"] / "outside")
    assert not (scratch / "REMOVED.json").exists()


# ---------------------------------------------------------------- POST /api/settle

def settle_body(**changes) -> dict:
    return {"layer": "orchard", "run": RUN, "as": "abandoned", "note": "the orchard plan changed", "who": "Ada",
            **changes}


def test_settle_removes_the_scratch_copies(scenario):
    scratch = make_scratch(scenario)
    running = start_server(["--layer", str(scenario["layer"])])
    try:
        status, data = post(running, settle_body(), "/api/settle")
    finally:
        stop_server(running)
    assert status == 200, data
    assert [r["name"] for r in data["scratch"]["removed"]] == GOES
    assert not (scratch / "full").exists() and (scratch / "REMOVED.json").is_file()
    assert (scratch / "notes.md").is_file()


def test_settle_keep_scratch_keeps_everything(scenario):
    scratch = make_scratch(scenario)
    running = start_server(["--layer", str(scenario["layer"])])
    try:
        status, data = post(running, settle_body(keep_scratch=True), "/api/settle")
    finally:
        stop_server(running)
    assert status == 200, data      # keep_scratch is a known key, not 400
    assert data["scratch"] is None
    everything_there(scratch, scenario["root"] / "outside")
    assert not (scratch / "REMOVED.json").exists()
