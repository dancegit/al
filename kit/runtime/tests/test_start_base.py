"""A new run records `start_base`: the default-branch commit its worktree started from, so the
dashboard can count the run's own commits past it (a run with none is never settled as landed)."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from adw_modules import runner


def _layer(make_layer) -> Path:
    return make_layer({
        "agents": [{"id": "mock", "kind": "mock", "scriptDir": "mock", "status": "stable", "timeout": 20}],
        "commands": [{"name": "plan", "template": "plan", "modelSet": "base", "output": "path"},
                     {"name": "review", "template": "review", "modelSet": "base", "output": "json"}],
        "environments": [{"id": "worktree", "kind": "worktree", "dir": "trees", "copyFiles": [],
                          "portBase": 26500, "portsPerRun": 0, "keep": "never", "status": "stable"}],
        "forge": {"id": "none", "kind": "none", "status": "stable", "remote": ""},
        "promptInputs": [{"id": "cli", "kind": "cli", "status": "stable", "allowStdin": False}],
        "adws": [{"name": "demo", "agent": "mock", "review": "auto", "environment": ["worktree"],
                  "input": ["cli"], "classes": ["chore"], "trigger": [],
                  "steps": [{"name": "plan", "kind": "run", "command": "plan"}]}],
    })


def test_a_new_run_records_its_start_base(make_layer, app_repo):
    layer_dir = _layer(make_layer)
    main = subprocess.run(["git", "-C", str(app_repo), "rev-parse", "refs/heads/main"], capture_output=True,
                          text=True, check=True, timeout=30).stdout.strip()
    assert runner.main("demo", layer_dir, ["tidy the readme", "--adw-id", "5ba5e001"]) == 0
    state = json.loads((layer_dir / "agents" / "5ba5e001" / "state.json").read_text(encoding="utf-8"))
    assert state["status"] == "passed"
    assert state["start_base"] == main
