"""Helpers for the standing delegation's dashboard tests (kit/runtime/adw_modules/delegation.py): a
layer whose stand-in delegates, with a decided, a reserved and a failed item written by hand in the
runtime's format (standin.record, state.decision), built on standin_fixtures."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import dashboard as d
import standin_fixtures as sf

DECIDED, RESERVED, FAILED, STARTED = "de1e9a01", "de1e9a02", "de1e9a03", "de1e9a04"
QUESTION = f"Run {RESERVED}: it needs money or a spending decision; may it go on? (a spending limit stopped the run)"
WHY = "The check failed on a timeout of the site, not on the change: run it again."


def delegate(layer: Path, on: bool = True, minutes: int | None = None, mode: str = "auto") -> None:
    """The stand-in's local setting with the delegation on (what `al decider LAYER --delegate on` writes)."""
    data: dict[str, Any] = {"version": 1, "mode": mode}
    if on:
        data["delegate"] = True
    if minutes is not None:
        data["sweep_minutes"] = minutes
    path = layer / d.DECIDER_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")


def stop_of(layer: Path, run_id: str) -> str:
    return d.run_fingerprint(sf.state_of(layer, run_id))


def decided(layer: Path, run_id: str = DECIDED, started: str = STARTED, why: str = WHY,
            entry_id: str = "d0000001") -> None:
    """A run the stand-in decided under the delegation: a bugfix run it started is linked."""
    sf.write_run(layer, run_id, ended=sf.ago(600), prompt="Add the opening hours to the orchard page.")
    sf.write_run(layer, started, status="passed", ship={}, ended=sf.ago(60), prompt="Bug: the site check times out.")
    sf.record(layer, sf.entry(run_id, id=entry_id, at=sf.ago(300), mode="auto", kind="bugfix", action="bugfix",
                              status="acted", auto=True, why=why, summary="A genuine defect: start a bug run.",
                              outcome=f"bugfix run {started} started", started=started, tier="heavy",
                              model="claude-opus-5-5", delegated=True, failures="0a1b2c3d4e5f", stop=stop_of(layer, run_id)))


def reserved(layer: Path, run_id: str = RESERVED, question: str = QUESTION) -> None:
    """A run the delegation handed to the person: class money, one question."""
    sf.write_run(layer, run_id, ended=sf.ago(900), budget={"stopped": {"limit": "run"}},
                 prompt="Buy a licence for the map tiles of the orchard page.")
    path = layer / "agents" / run_id / "state.json"
    state = json.loads(path.read_text())
    state["decision"] = {"mode": "auto", "by": "stand-in", "status": "reserved", "reserved": "money", "question": question,
                         "summary": question, "at": sf.ago(200)}
    path.write_text(json.dumps(state, indent=1))
    sf.record(layer, sf.entry(run_id, id="d0000002", at=sf.ago(200), mode="auto", kind="", action="", status="escalated",
                              reserved="money", question=question, reason="reserved for a person: money",
                              delegated=True, stop=stop_of(layer, run_id)))


def failed(layer: Path, run_id: str = FAILED) -> None:
    """A run whose delegated look failed (the model could not decide)."""
    sf.write_run(layer, run_id, ended=sf.ago(1200), prompt="Rename the orchard's fruit list.")
    sf.record(layer, sf.entry(run_id, id="d0000003", at=sf.ago(100), mode="auto", kind="", action="escalate",
                              status="failed", reason="the stand-in could not decide: nothing in the log says why.",
                              tier="heavy", model="claude-opus-5-5", delegated=True, stop=stop_of(layer, run_id)))


def site(layer: Path) -> None:
    """The delegating layer with one decided, one reserved and one failed item."""
    delegate(layer)
    decided(layer)
    reserved(layer)
    failed(layer)


def fake_script(layer: Path) -> Path:
    """Put a wrapper in front of the layer's adws/standin.py: it logs its arguments (one JSON list per
    line in agents/standin-argv.jsonl), answers `sweep` itself and runs the real script for the rest."""
    script = layer / "adws" / "standin.py"
    real = layer / "adws" / "standin_real.py"
    if not real.exists():
        real.write_text(script.read_text())
    log = layer / "agents" / "standin-argv.jsonl"
    script.write_text(f'''import json, runpy, sys
from pathlib import Path
log = Path({str(log)!r})
log.parent.mkdir(parents=True, exist_ok=True)
with log.open("a") as handle:
    handle.write(json.dumps(sys.argv[1:]) + "\\n")
if sys.argv[1:2] == ["sweep"]:
    print(json.dumps({{"status": "swept", "delegate": True, "minutes": 30, "considered": [], "due": 0}}))
    sys.exit(0)
sys.argv[0] = {str(real)!r}
runpy.run_path({str(real)!r}, run_name="__main__")
''')
    return log


def argvs(log: Path) -> list[list[str]]:
    return [json.loads(line) for line in log.read_text().splitlines()] if log.is_file() else []
