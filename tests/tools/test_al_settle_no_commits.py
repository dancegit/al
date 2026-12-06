"""`al settle LAYER RUN --as landed` for a run that made no commits of its own is refused (exit 3, the
same reason as the dashboard's), `--allow-no-commits` is a person's override the settlement records,
and a run whose own commits were merged is landed as before. The scenario is
kit/dashboard/tests/settle_fixtures.py with add_no_commit_runs (an invented orchard)."""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

from conftest import KIT, al

sys.path.insert(0, str(KIT / "dashboard" / "tests"))
import settle_fixtures as sf  # noqa: E402

NO_COMMITS_WHY = "this run made no commits; settle it as abandoned or superseded?"


@pytest.fixture(scope="module")
def scenario_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("al-settle-no-commits") / "s"
    sf.add_no_commit_runs(sf.build_scenario(root))
    return root


@pytest.fixture()
def layer(tmp_path: Path, scenario_root: Path) -> Path:
    root = tmp_path / "s"
    shutil.copytree(scenario_root, root, symlinks=True)
    return root / "orchard.al"


def settlement(layer: Path, run: str) -> Path:
    return layer / "agents" / run / "settlement.json"


def test_al_settle_as_landed_refused_without_commits(layer):
    cp = al("settle", layer, sf.NO_COMMITS_REFLOG, "--as", "landed", "--who", "Ada", ok=False)
    assert cp.returncode == 3, cp.stdout + cp.stderr
    assert NO_COMMITS_WHY in cp.stderr
    assert not settlement(layer, sf.NO_COMMITS_REFLOG).exists()


def test_al_settle_allow_no_commits_records_the_override(layer):
    cp = al("settle", layer, sf.NO_COMMITS_REFLOG, "--as", "landed", "--who", "Ada", "--allow-no-commits")
    assert f"settled {sf.NO_COMMITS_REFLOG} as landed" in cp.stdout
    record = json.loads(settlement(layer, sf.NO_COMMITS_REFLOG).read_text())
    assert record["as"] == "landed" and record["no_commits"] is True
    assert record["override"] == "landed with no commits" and record["via"] == "cli"


def test_al_settle_landed_for_merged_run_as_today(layer):
    cp = al("settle", layer, sf.MERGED[0], "--as", "landed", "--who", "Ada")
    assert f"settled {sf.MERGED[0]} as landed" in cp.stdout
    record = json.loads(settlement(layer, sf.MERGED[0]).read_text())
    assert "no_commits" not in record and "override" not in record
