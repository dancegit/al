"""`al gen --check`: drift between a generated layer and the current kit. Real git, the real compiler;
invented names only."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

from conftest import ROOT, al, sh, status

STALE = "  stale            "


def al_copy(tmp_path: Path) -> Path:
    """A private copy of the al tool and its kit: a kit change there leaves the real one alone.
    Returns the copy's tools/al, whose ROOT is the copy."""
    copy = tmp_path / "al-copy"
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "shots", "shots-proof", ".venv", "node_modules")
    for name in ("tools", "kit", "racket", "schemas"):
        shutil.copytree(ROOT / name, copy / name, ignore=ignore, symlinks=True)
    (copy / "docs").mkdir()
    shutil.copy2(ROOT / "docs" / "AL-DSL.llms.txt", copy / "docs" / "AL-DSL.llms.txt")
    return copy / "tools" / "al"


def run_copy(tool: Path, *args) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k != "AL_APP_ROOT"}
    env["AL_SANDBOX_OFFLINE"] = "1"
    return sh([tool, *args], env=env)


def change_kit(tool: Path) -> None:
    promotion = tool.parent.parent / "kit" / "runtime" / "adw_modules" / "promotion.py"
    promotion.write_text(promotion.read_text() + "\n# invented kit change: frobnicate the ledger\n")


def stale_lines(out: str) -> list[str]:
    return [line for line in out.splitlines() if line.startswith(STALE)]


def test_gen_check_names_the_file_a_kit_change_left_stale(in_repo: Path, tmp_path: Path) -> None:
    tool = al_copy(tmp_path)
    cp = run_copy(tool, "gen", in_repo)
    assert cp.returncode == 0, cp.stdout + cp.stderr
    cp = run_copy(tool, "gen", in_repo, "--check")
    assert cp.returncode == 0, cp.stdout + cp.stderr
    change_kit(tool)
    recorded = {rel: (in_repo / rel).read_bytes() for rel in (".al-manifest.json", "adws/adw_modules/promotion.py")}
    cp = run_copy(tool, "gen", in_repo, "--check")
    assert cp.returncode == 1, cp.stdout + cp.stderr
    assert stale_lines(cp.stdout) == [STALE + "adws/adw_modules/promotion.py", STALE + ".al-manifest.json"], cp.stdout
    assert "differ from what" in cp.stdout
    for rel, before in recorded.items():
        assert (in_repo / rel).read_bytes() == before, f"al gen --check wrote {rel}"


def test_gen_check_passes_after_al_gen(in_repo: Path, tmp_path: Path) -> None:
    tool = al_copy(tmp_path)
    change_kit(tool)
    cp = run_copy(tool, "gen", in_repo)
    assert cp.returncode == 0, cp.stdout + cp.stderr
    cp = run_copy(tool, "gen", in_repo, "--check")
    assert cp.returncode == 0 and "are current" in cp.stdout, cp.stdout + cp.stderr
    changed = [line.strip() for line in status(in_repo.parent).splitlines()]   # `status` strips the first line
    assert "M agentic/adws/adw_modules/promotion.py" in changed, changed
    assert "M agentic/.al-manifest.json" in changed, changed


def test_gen_check_ignores_declared_hand_edits(in_repo: Path) -> None:
    al("eject", in_repo, "command", "plan")
    template = in_repo / "templates" / "commands" / "plan-chore.md"
    template.write_text(template.read_text() + "\nAlways name the ledger.\n")
    al("gen", in_repo)
    expertise = in_repo / "experts" / "storage" / "expertise.yaml"
    expertise.write_text(expertise.read_text() + "\n# invented: the ledger lives in app.py\n")
    tasks = in_repo / "tasks.md"
    if tasks.is_file():
        tasks.write_text(tasks.read_text() + "\n- [ ] invented: frobnicate the ledger\n")
    cp = al("gen", in_repo, "--check", ok=False)
    assert cp.returncode == 0, cp.stdout + cp.stderr
    for name in ("commands/plan.md", "expertise.yaml", "tasks.md"):
        assert name not in cp.stdout, cp.stdout


def test_gen_check_reports_an_undeclared_hand_edit(in_repo: Path) -> None:
    plan = in_repo / "commands" / "plan.md"
    plan.write_text(plan.read_text() + "\nInvented: always frobnicate the ledger.\n")
    before = plan.read_bytes()
    cp = al("gen", in_repo, "--check", ok=False)
    assert cp.returncode == 1, cp.stdout + cp.stderr
    [line] = [line for line in cp.stdout.splitlines() if "edited by hand   commands/plan.md" in line]
    assert "al eject" in line, line
    assert STALE + "commands/plan.md" not in cp.stdout.splitlines(), cp.stdout
    assert plan.read_bytes() == before


def test_gen_check_excludes_the_other_modes(in_repo: Path) -> None:
    for other in ("--list-edits", "--discard-edits"):
        cp = al("gen", in_repo, "--check", other, ok=False)
        assert cp.returncode != 0 and "exclude each other" in cp.stderr, cp.stdout + cp.stderr
    assert status(in_repo.parent) == ""


def test_gen_check_reports_a_stale_manifest(in_repo: Path) -> None:
    manifest = in_repo / ".al-manifest.json"
    original = manifest.read_bytes()
    data = json.loads(original)
    dropped = dict(data, files=dict(list(data["files"].items())[1:]))
    changed = dict(data, files=dict(data["files"], **{next(iter(data["files"])): "0" * 64}))
    for broken in (dropped, changed):
        manifest.write_text(json.dumps(broken, indent=1) + "\n")
        before = manifest.read_bytes()
        cp = al("gen", in_repo, "--check", ok=False)
        assert cp.returncode == 1, cp.stdout + cp.stderr
        assert stale_lines(cp.stdout) == [STALE + ".al-manifest.json"], cp.stdout
        assert manifest.read_bytes() == before, "al gen --check wrote .al-manifest.json"
        manifest.write_bytes(original)
    manifest.write_text(json.dumps(dropped, indent=1) + "\n")
    al("gen", in_repo)
    cp = al("gen", in_repo, "--check", ok=False)
    assert cp.returncode == 0 and "are current" in cp.stdout, cp.stdout + cp.stderr
    assert status(in_repo.parent) == ""


def test_gen_check_reports_an_edited_template_not_regenerated(in_repo: Path) -> None:
    al("eject", in_repo, "command", "plan")
    al("gen", in_repo)
    cp = al("gen", in_repo, "--check", ok=False)
    assert cp.returncode == 0, cp.stdout + cp.stderr
    template = in_repo / "templates" / "commands" / "plan-chore.md"
    template.write_text(template.read_text() + "\nAlways name the ledger.\n")
    cp = al("gen", in_repo, "--check", ok=False)
    assert cp.returncode == 1, cp.stdout + cp.stderr
    assert STALE + "commands/plan.md" in cp.stdout.splitlines(), cp.stdout
    assert "edited by hand   commands/plan.md" not in cp.stdout, cp.stdout
    al("gen", in_repo)
    cp = al("gen", in_repo, "--check", ok=False)
    assert cp.returncode == 0, cp.stdout + cp.stderr
