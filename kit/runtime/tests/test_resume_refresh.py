"""A resumed run first brings its delivery base in (freshen.on_resume), before the step it restarts.

Whole runs of the workflow `demo` of assign_fixtures through runner.main (mock agent, real git,
temporary repositories, invented names only): the check `test` passes only when `gate.txt` says
`fixed`; the run stops there while `main` says `broken`, then the fix lands on `main`."""
from __future__ import annotations

import contextlib
import io
from pathlib import Path
from typing import Any

from adw_modules import events, runner
from assign_fixtures import BUILD_FILES, RUN, assign_layer, assign_main, login_run, reviewers, run_demo, script
from integrate_fixtures import commit_on, events_of, git, state_of


def _stopped_at_gate(make_layer, app_repo: Path) -> Path:
    """The run stopped at the check `test`: `main`'s gate.txt says broken. Its hand-off committed shelf.py."""
    commit_on(app_repo, "main", {"gate.txt": "broken\n"}, "chore: add the gate")
    layer = assign_layer(make_layer, app_repo, test_run="grep -q fixed gate.txt")
    script(layer, "build", raw_files={"shelf.py": "SHELF = 2\n"})
    code, out = run_demo(layer)
    assert code == 1 and state_of(layer, RUN)["status"] == "failed", out
    return layer


def _resume(layer: Path) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = runner.main("demo", layer, ["--resume", "--adw-id", RUN, "--decider", "off"])
    return code, out.getvalue()


def _step(state: dict[str, Any], name: str) -> dict[str, Any]:
    return [record for record in state["steps"] if record["name"] == name][-1]


def _refreshed(layer: Path) -> list[dict[str, Any]]:
    return [event for event in events_of(layer, RUN) if event["type"] == "base_refreshed"]


def test_resume_merges_a_moved_base_before_the_failed_step(make_layer, app_repo):
    layer = _stopped_at_gate(make_layer, app_repo)
    before_fix = git(app_repo, "rev-parse", "main")
    fixed = commit_on(app_repo, "main", {"gate.txt": "fixed\n"}, "fix: the gate")
    reviewers(layer)
    code, out = _resume(layer)
    state = state_of(layer, RUN)
    assert state["status"] in ("passed", "handed-over"), out
    assert _step(state, "test")["status"] == "passed", out
    branch = state["branch"]   # shipped by merge into main (the branch itself is then deleted)
    assert git(app_repo, "show", "main:gate.txt") == "fixed"
    message = f"merge main into {branch} [adw {RUN}]"
    merges = git(app_repo, "log", "--merges", "--format=%an%x09%s", "main").splitlines()
    assert f"adw\t{message}" in merges, merges
    [event] = _refreshed(layer)
    assert event["base"] == "main" and event["commits"] == 1, event
    assert event["new"] == fixed and event["old"] == before_fix, event
    after = events_of(layer, RUN)
    at = after.index(event)
    assert any(e["type"] == "step.start" and e.get("step") == "test" for e in after[at + 1:]), "test restarts after"
    assert "base_refreshed" in events.TYPES


def test_resume_with_a_conflicting_base_hands_over_and_changes_nothing(make_layer, app_repo):
    layer = _stopped_at_gate(make_layer, app_repo)
    commit_on(app_repo, "main", {"shelf.py": "SHELF = 3\n", "gate.txt": "fixed\n"}, "fix: the gate and the shelf")
    state = state_of(layer, RUN)
    branch, tree = state["branch"], Path(state["worktree"])
    head = git(app_repo, "rev-parse", branch)
    attempts = _step(state, "test").get("attempts")
    code, out = _resume(layer)
    state = state_of(layer, RUN)
    assert code == 1 and state["status"] == "failed", out
    assert state["ship"]["stopped_at"] == "refresh-base", state["ship"]
    assert "the run's branch conflicts with main in shelf.py; merge by hand, then resume" in out, out
    assert git(app_repo, "rev-parse", branch) == head
    assert git(tree, "rev-parse", "HEAD") == head
    assert git(tree, "rev-parse", "-q", "--verify", "MERGE_HEAD", check=False) == ""
    assert git(tree, "status", "--porcelain") == ""
    assert _step(state, "test").get("attempts") == attempts, "the failed check is not restarted"
    assert _refreshed(layer) == []


def test_resume_up_to_date_merges_nothing(make_layer, app_repo):
    layer = _stopped_at_gate(make_layer, app_repo)
    branch = state_of(layer, RUN)["branch"]
    head = git(app_repo, "rev-parse", branch)
    code, out = _resume(layer)
    state = state_of(layer, RUN)
    assert git(app_repo, "rev-parse", branch) == head
    assert git(app_repo, "log", "--merges", "--format=%H", branch) == ""
    assert _refreshed(layer) == []
    assert code == 1 and _step(state, "test")["status"] == "failed", out


def test_resume_merge_is_not_charged_to_the_restarted_step(make_layer, app_repo):
    layer, _ = login_run(make_layer, app_repo)
    commit_on(app_repo, "main", {"door.txt": "a door\n"}, "chore: add a door")
    script(layer, "build", raw_files=dict(BUILD_FILES))
    reviewers(layer)
    code, out = _resume(layer)
    state = state_of(layer, RUN)
    [event] = _refreshed(layer)
    branch = state["branch"]
    message = f"merge main into {branch} [adw {RUN}]"
    [merge] = [line.split("\t")[0] for line in git(app_repo, "log", "--merges", "--format=%H\t%s", "main").splitlines()
               if line.endswith(message)]
    discipline = _step(state, "build")["discipline"]
    assert discipline["ok"] is True and discipline["violations"] == [], (discipline, out)
    assert discipline["head_before"] == merge, discipline
    assert event["commits"] == 1


def test_a_resume_given_by_assign_refreshes_the_base(make_layer, app_repo):
    layer = _stopped_at_gate(make_layer, app_repo)
    commit_on(app_repo, "main", {"gate.txt": "fixed\n"}, "fix: the gate")
    reviewers(layer)
    code, out = assign_main(layer, "give", RUN)
    state = state_of(layer, RUN)
    assert code == 0, out
    assert _step(state, "test")["status"] == "passed", out
    assert len(_refreshed(layer)) == 1
