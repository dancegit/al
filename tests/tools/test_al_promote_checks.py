"""`al promote --checks MODE` on a generated layer without a forge: the option reaches the promotion run,
`local` prints and records what a promotion always did, and `ci-required` refuses with the reason (a
layer without a forge has no CI run to show). The mocked-forge tests of the CI path itself are
kit/runtime/tests/test_promotion_ci_evidence.py."""
from __future__ import annotations

import json
import re

from conftest import al, git

from test_al_promote import _sprint_with_three


def _refs(app) -> str:
    return git(app, "for-each-ref", "--format=%(refname) %(objectname)", "refs/heads", "refs/tags")


def test_al_promote_checks_local_is_todays_output(app):
    layer, sprint = _sprint_with_three(app)
    first = al("promote", layer, "sprint", "main", "--checks", "local", ok=False)
    assert first.returncode == 75, first.stdout + first.stderr
    assert re.search(rf"^checks on {re.escape(sprint)} at [0-9a-f]{{7}}: test=0$", first.stdout, re.M), first.stdout
    assert "forge CI" not in first.stdout
    pid = json.loads((layer / "agents" / "promotions" / "sprint-main.json").read_text())["id"]
    state = json.loads((layer / "agents" / pid / "state.json").read_text())
    source = state["promotion"]["checks_source"]
    assert source == {"path": "local", "mode": "local", "commit": state["promotion"]["pinned"]}
    assert state["definition"]["promotion"]["checks"] == "local"
    assert "Check evidence" not in (layer / "artefacts" / pid / "pack" / "summary.md").read_text()
    usage = al("promote", "--help").stdout
    assert "--checks" in usage and "--ci-jobs" in usage and "ci-required" in usage
    assert "[--checks MODE] [--ci-jobs A,B]" in al("--help").stdout


def test_al_promote_ci_required_refuses_without_forge_ci(app):
    layer, sprint = _sprint_with_three(app)
    before = _refs(app)
    sha = git(app, "rev-parse", f"refs/heads/{sprint}")
    refused = al("promote", layer, "sprint", "main", "--checks", "ci-required", ok=False)
    assert refused.returncode == 1, refused.stdout + refused.stderr
    out = refused.stdout
    assert (f"promotion:ci-required: the promotion requires a green forge CI on {sha[:12]} ({sprint}): "
            "no workflow run reported (the layer declares no forge); no local check was run") in out
    assert not re.search(r"^checks on ", out, re.M)
    pid = json.loads((layer / "agents" / "promotions" / "sprint-main.json").read_text())["id"]
    # no branch or tag moved; the only new ref is the promotion run's own work branch, at the stage head
    after = [line for line in _refs(app).splitlines() if not line.startswith(f"refs/heads/chore/{pid}-")]
    assert after == before.splitlines()
    state = json.loads((layer / "agents" / pid / "state.json").read_text())
    assert state["promotion"]["checks_source"]["path"] == "none"
    assert "promotion:ci-required" in state["promotion"]["stopped"]["reason"]
    # the same promotion continues with the local checks once a person says so
    again = al("promote", layer, "sprint", "main", "--checks", "ci-or-local", ok=False)
    assert again.returncode == 75, again.stdout + again.stderr
    assert re.search(rf"^checks on {re.escape(sprint)} at [0-9a-f]{{7}}: test=0$", again.stdout, re.M), again.stdout
