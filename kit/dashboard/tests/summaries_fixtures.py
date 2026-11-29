"""A run with documents and step artefacts for the dashboard's summary tests, and summaries in the format
the runtime writes (kit/runtime/adw_modules/summaries.py), written as code so every byte is reviewable:

  specs/chore-5e000001.md                 the plan (step plan-chore)
  agents/5e000001/classify/output.txt     an agent step's answer
  agents/5e000001/build/output.txt        an agent step's answer
  agents/5e000001/checks/lint.1.log       a check's only attempt
  agents/5e000001/checks/test.1.log       a check's first attempt (red)
  agents/5e000001/checks/test.2.log       … and its last (green): the one the step's summary is of
  agents/5e000001/checks/gate-test.log    the gate's own run of the check: never a step's artefact
  agents/5e000001/commit/output.txt       an agent step's answer
  agents/5e000001/review-1/output.txt     the verdicts of the two reviewers; the last by name is the
  agents/5e000001/review-2/output.txt       review step's artefact
  agents/5e000001/PR.md                   the pull request text (step ship)
  agents/5e000001/decision.md             a run document of no step

`write_summary` writes one cache record, agents/<id>/summaries/<sha256 of the file>.json; `enable` gives
the fixture layer the two files whose presence lets the dashboard make summaries (the tests replace the
call itself). Nothing here is real: invented names, invented paths, no run data copied.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import fixtures

NAME = "demo-shop"
RUN = "5e000001"
MODEL = "claude-opus-5-5"
RECORD_KEYS = {"version", "sha256", "path", "line", "summary", "truncated", "bytes", "model", "tier", "cost", "at"}

PLAN = f"specs/chore-{RUN}.md"
PR = f"agents/{RUN}/PR.md"
DECISION = f"agents/{RUN}/decision.md"
# step → the one file its summary is of (dashboard.step_artefacts)
ARTEFACTS = {"classify": f"agents/{RUN}/classify/output.txt", "plan-chore": PLAN,
             "build": f"agents/{RUN}/build/output.txt", "lint": f"agents/{RUN}/checks/lint.1.log",
             "test": f"agents/{RUN}/checks/test.2.log", "commit": f"agents/{RUN}/commit/output.txt",
             "review": f"agents/{RUN}/review-2/output.txt", "ship": PR}
RAN = list(ARTEFACTS)                     # the steps that ran, in the workflow's order

TEXTS = {
    PLAN: "# Chore: round the cart total\n\n## What is asked\nThe cart total shows three decimals for some "
          "currencies. Round it to the currency's own number of decimals.\n\n## Steps\n1. Add `round_total` to "
          "shop/cart.py.\n2. Test it with yen, euro and dinar.\n\n## Validation\n- `pytest -q`\n",
    ARTEFACTS["classify"]: '{"class":"chore"}\n',
    ARTEFACTS["build"]: "Added round_total to shop/cart.py and three tests to tests/test_cart.py. The suite "
                        "passes locally.\n",
    ARTEFACTS["lint"]: "$ ruff check .\nAll checks passed!\n",
    f"agents/{RUN}/checks/test.1.log": "$ pytest -q\nF..\n1 failed, 2 passed in 0.05s\n",
    ARTEFACTS["test"]: "$ pytest -q\n...\n3 passed in 0.04s\n",
    f"agents/{RUN}/checks/gate-test.log": "$ pytest -q\n...\n3 passed in 0.04s\n",
    ARTEFACTS["commit"]: "Committed as 1a2b3c4: round the cart total per currency.\n",
    f"agents/{RUN}/review-1/output.txt": '{"success": true, "issues": []}\n',
    ARTEFACTS["review"]: '{"success": true, "issues": [{"severity": "note", "text": "dinar has three decimals"}]}\n',
    PR: "# Round the cart total per currency\n\n## What changed\n- `round_total` in shop/cart.py\n- three tests\n\n"
        "## Why this stopped\nNothing stopped: both reviewers approved and the gate merged it.\n",
    DECISION: "# Decision\n\nThe stand-in was off for this run.\n",
}

LINES = {
    "classify": "Classified the request as a chore.",
    "plan-chore": "Plan to round the cart total to each currency's decimals; two steps, validated by pytest.",
    "build": "Added round_total and three tests; the suite passed locally.",
    "lint": "Lint passed with no findings.",
    "test": "The tests passed on the second attempt: 3 passed.",
    "commit": "Committed the change as 1a2b3c4.",
    "review": "The second reviewer approved, with one note about the dinar.",
    "ship": "Pull request text: both reviewers approved and the gate merged the change.",
}
SUMMARY = {
    "plan-chore": ["This is the plan of a chore: round the cart total per currency.",
                   "It asks for a function round_total in shop/cart.py and tests with yen, euro and dinar.",
                   "The plan is validated by running pytest.",
                   "It names nothing a person has to do."],
    "ship": ["This is the text of the pull request for rounding the cart total.",
             "It lists round_total in shop/cart.py and three tests as the change.",
             "Both reviewers approved and the gate merged it.",
             "Nothing is left for a person."],
}


def sha_of(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_summary(layer: Path, run_id: str, file: str, line: str, lines: list[str], *, model: str = MODEL,
                  truncated: bool = False, tier: str = "base", cost: float | None = 0.08) -> Path:
    """The cache record of `file` (a path relative to the layer) as the runtime writes it:
    agents/<run_id>/summaries/<sha256 of the file's bytes>.json."""
    layer = Path(layer)
    sha = sha_of(layer / file)
    record = {"version": 1, "sha256": sha, "path": file, "line": line, "summary": list(lines),
              "truncated": truncated, "bytes": (layer / file).stat().st_size, "model": model, "tier": tier,
              "cost": cost, "at": fixtures.iso(2000)}
    assert set(record) == RECORD_KEYS
    folder = layer / "agents" / run_id / "summaries"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder / f"{sha}.json"
    path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    path.chmod(0o600)
    return path


def run_state(run_id: str = RUN, *, status: str = "passed", start: float = 5000, pending: str = "",
              layer_dir: str = fixtures.LAYER_DIR) -> dict:
    """state.json of a zte run of class chore whose every step ran; with `pending`, that step and those
    after it have not started. `layer_dir` is the layer's path as the runtime recorded it."""
    steps, t = fixtures.plan_records(start, "chore")
    waiting = False
    for name, kind in (("lint", "check"), ("test", "check"), ("commit", "run"), ("review", "review"), ("ship", "ship")):
        waiting = waiting or name == pending
        if waiting:
            steps.append(fixtures.rec(name, kind, "pending", None, None, attempts=0))
            continue
        steps.append(fixtures.rec(name, kind, "passed", t, t + 20, attempts=2 if name == "test" else 1))
        t += 20
    plan = f"{layer_dir}/{PLAN}".replace(RUN, run_id)
    for record in steps:
        if record["name"] == "plan-chore":
            record["detail"] = plan
    return fixtures.state(run_id, "zte", "Round the cart total per currency", status, start,
                          None if status == "running" else t, steps, plan=plan, outputs={"plan-chore": plan},
                          worktree=f"{layer_dir}/trees/{run_id}",
                          checks={"lint": {"exit": 0}, "test": {"exit": 0}},
                          review={"verdict": {"success": True, "issues": []}},
                          ship={"action": "merge", "ship": True, "reasons": []})


def build_run(layer: Path, run_id: str = RUN, **state_options) -> dict[str, str]:
    """Write the run into a fixture layer (fixtures.build); returns ARTEFACTS for that run id."""
    layer = Path(layer)
    data = run_state(run_id, **state_options)
    started = {r["name"]: r for r in data["steps"] if r.get("started") and r["status"] != "skipped"}
    run = layer / "agents" / run_id
    fixtures.write(run / "state.json", json.dumps(data, indent=2))
    fixtures.write(run / "run.log", "[10:00:00] run start\n")
    for relative, text in TEXTS.items():
        relative = relative.replace(RUN, run_id)
        parts = relative.split("/")
        step = parts[2] if len(parts) == 4 and parts[3] == "output.txt" else ""
        if step in ("classify", "build", "commit") and step in started:
            fixtures.agent(run, step, 5000, 5010, fixtures.mock_raw(text.strip()), output=text)
        else:
            fixtures.write(layer / relative, text)
    return {step: path.replace(RUN, run_id) for step, path in ARTEFACTS.items()}


def summarise_all(layer: Path, run_id: str = RUN, *, model: str = MODEL) -> dict[str, Path]:
    """A cache record for every step artefact of the run (LINES; SUMMARY where there is one)."""
    out = {}
    for step, relative in ARTEFACTS.items():
        relative = relative.replace(RUN, run_id)
        lines = SUMMARY.get(step) or [LINES[step], "It says nothing a person has to do."]
        out[step] = write_summary(layer, run_id, relative, LINES[step], lines, model=model)
    return out


def enable(layer: Path) -> None:
    """The two files whose presence tells the dashboard that this layer can make summaries. They are
    placeholders: a test that uses them replaces Summaries.call."""
    layer = Path(layer)
    fixtures.write(layer / "adws" / "adw_modules" / "summaries.py", "# placeholder: the tests replace the call\n")
    fixtures.write(layer / "adws" / "dispatch.py", "# placeholder: the tests replace the call\n")
