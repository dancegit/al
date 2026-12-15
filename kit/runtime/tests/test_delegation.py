"""The standing delegation (delegation.py): with `"delegate": true` in the stand-in's local setting and
mode `auto`, the stand-in decides the items under "Needs you" on the heavy tier, hands only the
reserved classes to the person as one question, approves only green checks or failures the target's
batch has too, turns a genuine defect into a `Bug:` run, never loops, and its sweep offers a stuck
item again after N minutes. Git is real, the agent is the mock (tests/data/standin), nothing is
spawned, the SMTP server is smtp_sink.py on 127.0.0.1."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import smtp_sink  # noqa: E402
from test_decide import ADW_ID, _mail_env, _state  # noqa: E402
from test_standin import (declared, decider, handed_over, item_for, log, run, set_ir, spawned,  # noqa: E402,F401
                          start_in_process, stopped_run, zero_touch)

from adw_modules import assign, approvable, batch, decide, delegation, ir, standin, state as state_module  # noqa: E402
from adw_modules.errors import LayerError  # noqa: E402
from adw_modules.state import ADWState  # noqa: E402

PROOF = Path(__file__).resolve().parents[3] / ".al-proof"   # a run's proof folder; outside a run nothing is written
FAILED = "FAILED tests/test_pay.py::test_band - AssertionError\nFAILED tests/test_pay.py::test_floor - KeyError\n"
IDS = ["tests/test_pay.py::test_band", "tests/test_pay.py::test_floor"]
OLD_RULES = """\
Prefer `ask-human` when you are unsure. Always choose `ask-human` for anything that needs a
credential, a secret, money or access you do not have, that touches a protected path, or that the
agents marked `REQUIRES HUMAN` as work only a person may do. You can never merge, deploy or approve
in the gate's place: every action here either sends the work round again, asks the gate again, or
leaves it with a person."""


@pytest.fixture(autouse=True)
def no_settings_of_the_person(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    for key in ("AL_NOTIFY_TO", "AL_NOTIFY_FROM", "AL_NOTIFY_SMTP_URL", "AL_DASHBOARD_URL", "ADW_FANOUT_PARENT",
                "AL_DECIDER", "AL_DECIDE_IMAP_URL", "AL_MODEL_SET", "AL_MODELS", "AL_MAX_COST"):
        monkeypatch.delenv(key, raising=False)


# ------------------------------------------------------------------------------------ helpers

def delegating(make_layer, tmp_path, may=("resume",), **fields) -> Path:
    """A run stopped at the check `test` in a layer whose stand-in is `auto`, with the delegation on."""
    layer_dir = stopped_run(make_layer, tmp_path, stand_in=declared("auto", may=list(may), **fields))
    decide.write_setting(layer_dir, delegate=True)
    return layer_dir


def another_run(layer_dir: Path, adw_id: str) -> None:
    os.environ["AL_DECIDER"] = "off"
    try:
        assert run(layer_dir, adw_id=adw_id) == 1
    finally:
        del os.environ["AL_DECIDER"]


def edit_state(layer_dir: Path, adw_id: str = ADW_ID, **fields) -> dict:
    path = layer_dir / "agents" / adw_id / "state.json"
    data = json.loads(path.read_text())
    data.update(fields)
    path.write_text(json.dumps(data, indent=2))
    return data


def failing_log(layer_dir: Path, adw_id: str = ADW_ID, text: str = FAILED) -> None:
    """The check `test` of the run failed with these pytest lines."""
    record = _state(layer_dir, adw_id)["checks"]["test"]
    (layer_dir / record["log"]).write_text(text, encoding="utf-8")


def tip(layer_dir: Path, branch: str = "main") -> str:
    app = ir.load(layer_dir).app_root
    return subprocess.run(["git", "-C", str(app), "rev-parse", f"refs/heads/{branch}"], capture_output=True, text=True,
                          check=True).stdout.strip()


def ledger_line(layer_dir: Path, head: str, failing=IDS, cmd: str = "test", exit_: int = 1) -> dict:
    """One line of agents/testing/batches.jsonl in the format of batch._line."""
    line = {"id": "ba7c0001", "branch": "main", "stage": "", "head": head, "since": "", "status": "red",
            "depth": "full", "checks": {cmd: {"exit": exit_, "log": "agents/ba7c0001/checks/test.log",
                                              "failing": list(failing)}},
            "delivered": [], "at": state_module.now(), "source": "batch"}
    path = layer_dir / batch.LEDGER
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(line) + "\n")
    return line


def age(layer_dir: Path, minutes: int) -> None:
    """Everything the stand-in and the runs wrote happened `minutes` earlier: state.json's ended and
    heartbeat, and every entry of the layer's log and of the runs' decisions.jsonl."""
    def shifted(stamp: str) -> str:
        when = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
        when = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
        return (when - timedelta(minutes=minutes)).isoformat()
    ended: dict[str, str] = {}                                  # a stop's fingerprint holds its run's `ended`
    for path in (layer_dir / "agents").glob("*/state.json"):
        data = json.loads(path.read_text())
        for key in ("ended", "heartbeat", "started"):
            if data.get(key):
                if key == "ended":
                    ended[f":{data[key]}:"] = f":{shifted(data[key])}:"
                data[key] = shifted(data[key])
        path.write_text(json.dumps(data, indent=2))
    for path in [layer_dir / standin.LOG_FILE, *(layer_dir / "agents").glob("*/decisions.jsonl")]:
        if not path.is_file():
            continue
        lines = []
        for raw in path.read_text().splitlines():
            entry = json.loads(raw)
            if entry.get("at"):
                entry["at"] = shifted(entry["at"])
            for old, new in ended.items():
                if isinstance(entry.get("stop"), str) and old in entry["stop"]:
                    entry["stop"] = entry["stop"].replace(old, new)
            lines.append(json.dumps(entry))
        path.write_text("\n".join(lines) + "\n")


def decide_calls(layer_dir: Path, adw_id: str = ADW_ID) -> int:
    return len([c for c in _state(layer_dir, adw_id)["agent_calls"] if c["step"] == "decide"])


def digest(directory: Path) -> str:
    found = hashlib.sha256()
    for path in sorted(p for p in directory.rglob("*") if p.is_file()):
        found.update(str(path.relative_to(directory)).encode() + b"\0" + path.read_bytes())
    return found.hexdigest()


def prompt_of(layer_dir: Path, adw_id: str = ADW_ID) -> str:
    return (layer_dir / "agents" / adw_id / "decide" / "prompt.md").read_text()


# ------------------------------------------------------------------------------------ the setting

def test_setting_without_delegation_is_the_file_of_before(tmp_path):
    path = decide.write_setting(tmp_path, mode="auto")
    assert path.read_bytes() == b'{\n  "mode": "auto",\n  "version": 1\n}\n'
    assert decide.read_setting(tmp_path) == {"mode": "auto", "may": None, "paused": False}
    assert decide.delegation_of(decide.read_setting(tmp_path)) == (False, decide.SWEEP_MINUTES) == (False, 30)
    decide.write_setting(tmp_path, delegate=True, sweep_minutes=45)
    assert json.loads(path.read_text()) == {"version": 1, "mode": "auto", "delegate": True, "sweep_minutes": 45}
    assert decide.delegation_of(decide.read_setting(tmp_path)) == (True, 45)
    decide.write_setting(tmp_path, delegate=False, sweep_minutes=None)
    assert path.read_bytes() == b'{\n  "mode": "auto",\n  "version": 1\n}\n'
    decide.write_setting(tmp_path, mode="", delegate=True)        # a delegation alone is a valid file
    assert decide.read_setting(tmp_path) == {"mode": "", "may": None, "paused": False, "delegate": True}
    decide.write_setting(tmp_path, delegate=False)                # nothing left: the file goes
    assert not path.exists()
    with pytest.raises(ValueError, match="5 to 1440"):
        decide.write_setting(tmp_path, sweep_minutes=2)
    path.parent.mkdir(parents=True, exist_ok=True)
    for text, why in (('{"version": 1, "mode": "auto", "delegate": "yes"}', '"delegate" must be true or false'),
                      ('{"version": 1, "mode": "auto", "sweep_minutes": 3}', '"sweep_minutes"'),
                      ('{"version": 1, "sweep_minutes": "30"}', '"sweep_minutes"')):
        path.write_text(text)
        with pytest.raises(LayerError, match=why) as caught:
            decide.read_setting(tmp_path)
        assert str(path) in str(caught.value) and "al decider LAYER --reset" in str(caught.value)


# ------------------------------------------------------------------------------------ the heavy tier

def test_the_heavy_tier_is_used_whatever_the_run_asked_for(make_layer, tmp_path, spawned):
    layer_dir = delegating(make_layer, tmp_path, modelSet="base")
    data = _state(layer_dir)
    edit_state(layer_dir, overrides={**(data.get("overrides") or {}), "tier": "base", "from": {"tier": "--model-set"}})
    layer = ir.load(layer_dir)
    assert standin.scope(layer)["model_set"] == "heavy"           # the declared base is ignored under delegation
    call = standin.call_overrides(layer, state_module.load(layer_dir, ADW_ID))
    assert call["tier"] == "" and _state(layer_dir)["overrides"]["tier"] == "base"
    decider(layer_dir, "resume")
    result = standin.consider(layer, item_for())
    assert result["status"] == "acted", result
    (record,) = [c for c in _state(layer_dir)["agent_calls"] if c["step"] == "decide"]
    assert (record["tier"], record["tier_from"]) == ("heavy", "stand-in")
    assert result["entry"]["tier"] == "heavy" and "model" in result["entry"]
    assert _state(layer_dir)["overrides"]["tier"] == "base", "the run's own overrides are restored"
    assert _state(layer_dir)["decision"]["tier"] == "heavy"
    # without the delegation the declared tier stays the stand-in's
    decide.write_setting(layer_dir, delegate=False)
    assert standin.scope(ir.load(layer_dir))["model_set"] == "base"


# ------------------------------------------------------------------------------------ decide and continue

def test_a_decided_item_resumes_its_run(make_layer, tmp_path, spawned):
    layer_dir = delegating(make_layer, tmp_path)
    decider(layer_dir, "resume")
    result = standin.consider(ir.load(layer_dir), item_for())
    assert (result["status"], result["action"]) == ("acted", "resume"), result
    assert spawned == [("resume", spawned[0][1])] and spawned[0][1][2:5] == ["--resume", "--adw-id", ADW_ID]
    entry = result["entry"]
    assert entry["delegated"] is True and entry["failures"] and entry["auto"] is True
    assert entry["offered"] == ["resume", "resume-with", "restart", "settle", "bugfix", "escalate"]
    run_file = [json.loads(line) for line in (layer_dir / "agents" / ADW_ID / "decisions.jsonl").read_text().splitlines()]
    assert any("EXPLANATION-MARKER" in line.get("why", "") for line in run_file)
    assert any("EXPLANATION-MARKER" in e.get("why", "") for e in log(layer_dir))
    decision = _state(layer_dir)["decision"]
    assert decision["status"] == "resuming" and "EXPLANATION-MARKER" in decision["explanation"]
    assert decision["checks"]["verdict"] == "unverified"         # no batch of the target: approve is not offered
    assert "## The checks against the target" in prompt_of(layer_dir) and "decide, do not ask" in prompt_of(layer_dir)


def test_a_reserved_item_escalates_notifies_and_is_not_decided(make_layer, tmp_path, spawned):
    sink = smtp_sink.Sink()
    try:
        layer_dir = delegating(make_layer, tmp_path)               # #:escalate-to is the dashboard only
        _mail_env(layer_dir, sink)
        decider(layer_dir, "resume")
        edit_state(layer_dir, budget={"stopped": {"limit": "run", "spent": 5.0}})
        calls = decide_calls(layer_dir)
        result = standin.consider(ir.load(layer_dir), item_for())
        assert (result["status"], result["reason"]) == ("escalated", "reserved: money"), result
        assert decide_calls(layer_dir) == calls, "a reserved item makes no model call"
        entry = result["entry"]
        assert (entry["status"], entry["reserved"], entry["delegated"], entry["auto"]) == ("escalated", "money", True, False)
        assert "\n" not in entry["question"] and 0 < len(entry["question"]) <= decide.QUESTION_MAX
        assert ADW_ID in entry["question"] and str(tmp_path) not in entry["question"]
        decision = _state(layer_dir)["decision"]
        assert (decision["status"], decision["reserved"], decision["question"]) == ("reserved", "money", entry["question"])
        (message,) = sink.messages
        text = message["data"].decode("utf-8", errors="replace")
        assert "reserved: money" in text and entry["question"][:40] in text
        assert spawned == []
        # a second look neither records nor notifies again, also from the sweep
        assert standin.consider(ir.load(layer_dir), item_for())["status"] == "seen"
        age(layer_dir, 120)
        assert standin.consider(ir.load(layer_dir), item_for(sweep=True))["status"] == "seen"
        assert len(sink.messages) == 1 and len([e for e in log(layer_dir) if e["type"] == "decision"]) == 1
    finally:
        sink.close()


def test_the_model_may_escalate_only_with_a_reserved_class(make_layer, tmp_path, spawned):
    layer_dir = delegating(make_layer, tmp_path)
    decider(layer_dir, "escalate-money")
    result = standin.consider(ir.load(layer_dir), item_for())
    assert (result["status"], result["reason"]) == ("escalated", "reserved: money"), result
    assert result["entry"]["question"] == "May the run buy the licence it needs?"
    assert result["entry"]["action"] == "escalate" and "EXPLANATION-MARKER" in result["entry"]["why"]
    assert _state(layer_dir)["decision"]["status"] == "reserved"
    another_run(layer_dir, "dec1de02")
    decider(layer_dir, "escalate-none")
    result = standin.consider(ir.load(layer_dir), item_for("dec1de02"))
    assert result["status"] == "failed"
    assert result["entry"]["reason"] == "the stand-in could not decide: I cannot tell what the run should do."
    assert "reserved" not in result["entry"] and spawned == []
    with pytest.raises(Exception, match="escalate needs reserved"):
        decide.validate({"action": "escalate", "summary": "x", "reserved": "taxes"}, [], allowed=("escalate",))
    with pytest.raises(Exception, match="one line"):
        decide.validate({"action": "escalate", "summary": "x", "reserved": "money", "question": ""}, [],
                        allowed=("escalate",))


def test_each_reserved_class_is_recognised_from_facts(make_layer, tmp_path, app_repo):
    layer = ir.load(stopped_run(make_layer, tmp_path))
    git = lambda *args: subprocess.run(["git", "-C", str(app_repo), *args], check=True, capture_output=True)  # noqa: E731
    git("checkout", "-q", "-b", "feat-live", "main")
    (app_repo / "live").mkdir()
    (app_repo / "live" / "strategy.py").write_text("SIZE = 1\n")
    git("add", "live/strategy.py")
    git("-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-q", "-m", "live")
    git("checkout", "-q", "main")

    def of(**fields) -> str:
        state = ADWState(adw_id="c1a55e01", adw="demo", prompt="Deploy the new sizing to live/ today.", status="failed")
        for key, value in fields.items():
            setattr(state, key, value)
        klass, question = delegation.reserved(layer, state, {"run": state.adw_id})
        assert (klass == "") == (question == ""), (klass, question)
        assert "\n" not in question and len(question) <= decide.QUESTION_MAX
        return klass
    asked = lambda text: {"outputs": {"build": f"Done.\n\nREQUIRES HUMAN: {text}\n"}}  # noqa: E731
    cases = {
        "live-trading": {"branch": "feat-live"},
        "money": {"budget": {"stopped": {"limit": "day"}}},
        "credentials": {"proof_plan": {"stopped": {"party": "approver", "approvals": ["secret:BROKER_TOTP"]}}},
        "promotion": {"promotion": {"from": "dev", "to": "main"}},
        "holdout": asked("evaluate the model on the holdout set before it goes on"),
        "gate-waiver": {"ship": {"reasons": ["review-rejected"]}},
        "delete-data": asked("drop the old customer table in production"),
        "protected-path": {"ship": {"reasons": ["protected-path:security/policy.py"]}},
        "irreversible": asked("publish the release notes to the mailing list"),
    }
    assert sorted(cases) == sorted(delegation.CLASS_IDS)
    for klass, fields in cases.items():
        assert of(**fields) == klass, klass
    assert of(usage={"stopped": {"window": "five_hour"}}) == "money"
    assert of(proof_plan={"stopped": {"approvals": ["edit:security/x.py"]}}) == "protected-path"
    # the request alone (it talks about deploys and live/) never makes an item reserved
    assert of() == ""
    assert delegation.reserved(layer, ADWState(adw_id="c1a55e02", adw="demo", prompt="p"), {},
                               approvable_record={"kind": "gate"})[0] == "protected-path"


# ------------------------------------------------------------------------------------ the sweep

def test_a_stuck_item_older_than_n_is_reoffered_by_the_sweep(make_layer, tmp_path, spawned):
    layer_dir = delegating(make_layer, tmp_path)
    layer = ir.load(layer_dir)
    assert _state(layer_dir)["ended"] < standin.scope(layer)["since"], "the item is from before the switch-on"
    decider(layer_dir, "bad")
    first = standin.consider(layer, item_for())
    assert first["status"] == "failed"
    state = state_module.load(layer_dir, ADW_ID)
    assert delegation.due(layer, state, 30).startswith("it stopped")
    assert standin.consider(layer, item_for(sweep=True))["status"] == "seen"
    assert delegation.sweep(layer)["considered"] == []            # not due before N minutes
    age(layer_dir, 31)
    swept = delegation.sweep(layer)
    assert [(c["run"], c["status"]) for c in swept["considered"]] == [(ADW_ID, "failed")], swept
    assert [e["via"] for e in log(layer_dir) if e["type"] == "decision"] == ["loop", "sweep"]
    assert delegation.sweep(layer)["considered"] == []            # the last look is younger than N again
    for _ in range(2):
        age(layer_dir, 31)
        assert len(delegation.sweep(layer)["considered"]) == 1
    age(layer_dir, 31)
    assert delegation.sweep(layer)["considered"] == []
    assert delegation.due(layer, state_module.load(layer_dir, ADW_ID), 30) == \
        f"the sweep offered this stop {delegation.SWEEP_MAX} times"
    assert len([e for e in log(layer_dir) if e.get("via") == "sweep"]) == delegation.SWEEP_MAX and spawned == []
    # a minute setting of its own
    decide.write_setting(layer_dir, sweep_minutes=240)
    assert delegation.sweep(ir.load(layer_dir), dry_run=True)["minutes"] == 240


# ------------------------------------------------------------------------------------ never loop

def test_an_identical_failure_set_is_not_restarted(make_layer, tmp_path, monkeypatch):
    layer_dir = delegating(make_layer, tmp_path, may=("restart", "settle"))
    decider(layer_dir, "restart")
    started = start_in_process(monkeypatch)                        # `ready` never appears: the new run stops the same way
    first = standin.consider(ir.load(layer_dir), item_for())
    assert (first["status"], first["action"]) == ("acted", "restart"), first
    new = started[-1][started[-1].index("--adw-id") + 1]
    assert first["entry"]["started"] == new
    layer = ir.load(layer_dir)
    state = state_module.load(layer_dir, new)
    assert delegation.failure_key(layer, state) == first["entry"]["failures"]
    assert delegation.looping(layer, state) == delegation.LOOPING
    decider(layer_dir, "resume")
    again = standin.consider(layer, item_for(new))
    assert again["status"] == "failed" and "action must be one of" in again["entry"]["reason"]
    assert not set(again["entry"]["offered"]) & set(delegation.REPEATS)
    prompt = prompt_of(layer_dir, new)
    assert not any(f"- `{action}`:" in prompt for action in delegation.REPEATS)
    with pytest.raises(assign.AssignError) as caught:
        assign.give(layer_dir, new, by="decider", spawn=lambda *a, **k: pytest.fail("nothing starts"))
    # the stand-in's restart is an attempt on the run it replaces: its one automatic attempt is spent
    assert caught.value.reason == "limit" and caught.value.message == (
        f"the stand-in gave run {ADW_ID}, which run {new} replaces, to an agent already; it stays with a person")
    assert [a["by"] for a in assign.read_record(layer, ADW_ID)["attempts"]] == ["decider"]
    assert len(started) == 1
    # a different failing id is a different failure set: it may be tried again
    failing_log(layer_dir, new, "FAILED tests/test_pay.py::test_other\n")
    assert delegation.looping(layer, state_module.load(layer_dir, new)) == ""


def test_the_per_run_limit_no_longer_ends_in_silence(make_layer, tmp_path, monkeypatch):
    layer_dir = delegating(make_layer, tmp_path, may=("restart", "settle"), maxActionsPerRun=1)
    decider(layer_dir, "restart")
    started = start_in_process(monkeypatch)
    assert standin.consider(ir.load(layer_dir), item_for())["status"] == "acted"
    new = started[-1][started[-1].index("--adw-id") + 1]
    failing_log(layer_dir, new, "FAILED tests/test_pay.py::test_other\n")   # not a loop: the limit alone holds
    layer = ir.load(layer_dir)
    assert delegation.looping(layer, state_module.load(layer_dir, new)) == ""
    assert standin.run_limit(layer, state_module.load(layer_dir, new), standin.scope(layer))
    decider(layer_dir, "settle")
    result = standin.consider(layer, item_for(new))
    assert result["entry"]["offered"] == ["settle", "bugfix", "escalate"]
    assert (result["status"], result["action"]) == ("acted", "settle"), result
    assert len(started) == 1


# ------------------------------------------------------------------------------------ the baseline

def test_a_baseline_only_failure_verified_on_the_target_is_approved(make_layer, tmp_path, spawned):
    layer_dir = delegating(make_layer, tmp_path)
    failing_log(layer_dir)
    ledger_line(layer_dir, tip(layer_dir), failing=[*IDS, "tests/test_other.py::test_x"])
    layer = ir.load(layer_dir)
    verdict = delegation.checks_verdict(layer, state_module.load(layer_dir, ADW_ID))
    assert (verdict["verdict"], verdict["batch"], verdict["checks"]["test"]["state"]) == ("baseline", "ba7c0001", "baseline")
    decider(layer_dir, "approve")
    result = standin.consider(layer, item_for())
    assert result["entry"]["offered"][0] == "approve"
    assert (result["status"], result["action"]) == ("acted", "approve"), result
    assert result["entry"]["outcome"] == "approved baseline:test; resuming from review"
    final = _state(layer_dir)
    (approval,) = [a for a in final["approvals"] if a["what"].startswith("baseline:")]
    assert (approval["what"], approval["who"], approval["via"]) == ("baseline:test", "stand-in", "stand-in")
    assert "also failing on main" in approval["note"] and "ba7c0001" in approval["note"]
    assert final["decision"]["from_step"] == "review" and final["decision"]["status"] == "resuming"
    (check,) = [s for s in final["steps"] if s["name"] == "test"]
    assert (check["status"], check["baseline"]) == ("skipped", True) and "baseline: also failing on main" in check["detail"]
    assert final["checks"]["test"]["exit"] != 0, "the check's record stays: the gate still sees the failure"
    assert [kind for kind, _argv in spawned] == ["resume"]
    assert "`approve`" in prompt_of(layer_dir) and "Verdict: baseline" in prompt_of(layer_dir)


def test_a_baseline_failure_that_is_not_verified_is_not_approved(make_layer, tmp_path, spawned, monkeypatch):
    layer_dir = delegating(make_layer, tmp_path)
    failing_log(layer_dir)
    (layer_dir / "adws").mkdir(exist_ok=True)
    (layer_dir / "adws" / "verify_batch.py").write_text("# the layer's batch script (not run here)\n")
    batches: list[list[str]] = []
    monkeypatch.setattr(batch, "_spawn", lambda argv, **kw: batches.append(list(argv)))
    decider(layer_dir, "approve")
    calls = decide_calls(layer_dir)
    result = standin.consider(ir.load(layer_dir), item_for())
    assert result["status"] == "skipped" and result["entry"]["baseline_run"], result
    assert result["reason"].startswith("the failures are being run on main at ")
    assert len(batches) == 1 and batches[0][1].endswith("verify_batch.py") and decide_calls(layer_dir) == calls
    assert standin.consider(ir.load(layer_dir), item_for())["status"] == "seen"
    age(layer_dir, 120)
    assert standin.consider(ir.load(layer_dir), item_for(sweep=True))["status"] == "seen", "the batch still runs"
    assert len(batches) == 1, "a batch start is requested once"
    # without a batch script: approve is not offered
    another_run(layer_dir, "dec1de02")
    failing_log(layer_dir, "dec1de02")
    (layer_dir / "adws" / "verify_batch.py").unlink()
    result = standin.consider(ir.load(layer_dir), item_for("dec1de02"))
    assert result["status"] == "failed" and "approve" not in result["entry"]["offered"]
    assert "action must be one of" in result["entry"]["reason"]
    # a line for an older head, or one more failing id than the line has: never approved
    layer = ir.load(layer_dir)
    state = state_module.load(layer_dir, "dec1de02")
    ledger_line(layer_dir, "0" * 40)
    assert standin.hard_limit(layer, state, "approve", {}) == standin.BASELINE
    ledger_line(layer_dir, tip(layer_dir), failing=IDS[:1])
    verdict = delegation.checks_verdict(layer, state)
    assert verdict["verdict"] == "new" and verdict["checks"]["test"]["new"] == IDS[1:]
    assert standin.hard_limit(layer, state, "approve", {}) == standin.BASELINE
    failing_log(layer_dir, "dec1de02", "the check failed without naming a test\n")
    assert delegation.checks_verdict(layer, state_module.load(layer_dir, "dec1de02"))["verdict"] == "unverified"
    assert [kind for kind, _argv in spawned] == [], "nothing resumes"


def test_a_handed_over_run_with_baseline_checks_is_shipped_by_approval(make_layer, tmp_path, app_repo, spawned):
    from test_standin import AUTO_REVIEW

    layer_dir = zero_touch(make_layer, tmp_path, app_repo, declared("auto", may=["resume"]))
    data = handed_over(layer_dir)
    log_path = layer_dir / data["checks"]["test"]["log"]
    log_path.write_text(FAILED)
    gate = {**(data["ship"].get("gate") or {}), "reasons": [*((data["ship"].get("gate") or {}).get("reasons") or []),
                                                             "check-failed:test"]}
    checks = {**data["checks"], "test": {**data["checks"]["test"], "exit": 1}}
    edit_state(layer_dir, checks=checks, ship={**data["ship"], "gate": gate})
    head = tip(layer_dir)
    ledger_line(layer_dir, head)
    layer = ir.load(layer_dir)
    before = approvable.derive(layer, ADW_ID)
    assert not before["waiting"], "without the approval: as before"
    state = state_module.load(layer_dir, ADW_ID)
    state.approvals.append({"what": "baseline:test", "who": "stand-in", "at": state_module.now(), "via": "stand-in"})
    state.save(layer_dir)
    record = approvable.derive(layer, ADW_ID)
    assert (record["waiting"], record["kind"]) == (True, "ship"), record
    assert {c["name"]: c["state"] for c in record["ship"]["checks"]}["test"] == "baseline"
    assert "check-failed:test" in record["ship"]["reasons"]
    assert any("baseline: also failing on" in line for line in approvable.lines(record))
    # the target moves: the ledger no longer proves it, the stop is not waiting
    app = ir.load(layer_dir).app_root
    moved = subprocess.run(["git", "-C", str(app), "commit-tree", f"{head}^{{tree}}", "-p", head, "-m", "moved"],
                           capture_output=True, text=True, check=True,
                           env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org",
                                "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.org"}).stdout.strip()
    subprocess.run(["git", "-C", str(app), "update-ref", "refs/heads/main", moved], check=True)
    assert not approvable.derive(ir.load(layer_dir), ADW_ID)["waiting"]
    assert AUTO_REVIEW["ship"] == "merge" and spawned == []


# ------------------------------------------------------------------------------------ bugfix, metrics, dry run

def test_bugfix_starts_a_bug_request_and_links_it(make_layer, tmp_path, spawned):
    layer_dir = delegating(make_layer, tmp_path)
    failing_log(layer_dir)
    decider(layer_dir, "bugfix")
    result = standin.consider(ir.load(layer_dir), item_for())
    assert (result["status"], result["action"]) == ("acted", "bugfix"), result
    (kind, argv), = spawned
    new = argv[argv.index("--adw-id") + 1]
    assert kind == "start" and "--replaces" not in argv
    assert result["entry"]["started"] == new and result["entry"]["outcome"] == f"bugfix run {new} started"
    request = (layer_dir / "agents" / new / "request.md").read_text()
    assert request.startswith("Bug: The pay band check fails because seed.py has no default band; add one.")
    assert f"run {ADW_ID}" in request and IDS[0] in request
    decision = _state(layer_dir)["decision"]
    assert decision["bugfix_run"] == new and decision["status"] == "applied"
    # while the bug run runs, the item is not offered again
    edit_state(layer_dir, new, status="running", heartbeat=state_module.now())
    age(layer_dir, 120)
    edit_state(layer_dir, new, heartbeat=state_module.now())
    assert delegation.due(ir.load(layer_dir), state_module.load(layer_dir, ADW_ID), 30) == \
        f"run {new} (the bugfix) is running"
    assert standin.consider(ir.load(layer_dir), item_for(sweep=True))["status"] == "seen"


def test_metrics_count_decided_escalated_failed_per_day(make_layer, tmp_path):
    layer_dir = stopped_run(make_layer, tmp_path, stand_in=declared("auto"))
    layer = ir.load(layer_dir)
    now = datetime.now().astimezone()
    today, yesterday = now.date().isoformat(), (now - timedelta(days=1)).date().isoformat()
    old = (now - timedelta(days=20)).isoformat()
    for at, status, more in ((now.isoformat(), "acted", {}), (now.isoformat(), "acted", {}),
                             (now.isoformat(), "escalated", {"reserved": "money"}),
                             (now.isoformat(), "escalated", {}), (now.isoformat(), "failed", {}),
                             ((now - timedelta(days=1)).isoformat(), "refused", {}),
                             ((now - timedelta(days=1)).isoformat(), "acted", {}),
                             ((now - timedelta(days=1)).isoformat(), "suggested", {}), (old, "acted", {})):
        standin.record(layer, {"type": "decision", "who": "stand-in", "run": ADW_ID, "status": status, "at": at, **more})
    standin.record(layer, {"type": "answer", "who": "person", "run": ADW_ID, "status": "acted"})
    view = standin.status(layer)
    assert view["metrics"] == [{"day": today, "decided": 2, "escalated": 1, "failed": 2},
                               {"day": yesterday, "decided": 1, "escalated": 0, "failed": 1}]
    assert view["delegate"] is False and view["sweep_minutes"] == 30
    assert set(view["reserved_classes"]) == set(delegation.CLASS_IDS)


def test_dry_run_sweep_lists_what_it_would_decide(make_layer, tmp_path, spawned, capsys):
    layer_dir = delegating(make_layer, tmp_path, may=("resume", "restart", "settle"))
    for adw_id in ("dec1de02", "dec1de03", "dec1de04"):
        another_run(layer_dir, adw_id)
    edit_state(layer_dir, ADW_ID, budget={"stopped": {"limit": "run"}})        # reserved
    failing_log(layer_dir, "dec1de02")                                          # baseline
    ledger_line(layer_dir, tip(layer_dir))
    layer = ir.load(layer_dir)
    key = delegation.failure_key(layer, state_module.load(layer_dir, "dec1de03"))
    standin.record(layer, {"type": "decision", "who": "stand-in", "via": "loop", "run": "dec1de03", "kind": "restart",
                           "action": "restart", "status": "acted", "failures": key, "stop": "earlier"})   # looping
    age(layer_dir, 90)
    before = digest(layer_dir / "agents")
    calls = sum(decide_calls(layer_dir, r) for r in (ADW_ID, "dec1de02", "dec1de03", "dec1de04"))
    result = delegation.sweep(ir.load(layer_dir), dry_run=True)
    rows = {row["run"]: row for row in result["rows"]}
    assert set(rows) == {ADW_ID, "dec1de02", "dec1de03", "dec1de04"}
    assert rows[ADW_ID]["would"] == "escalate reserved: money"
    assert rows["dec1de02"]["would"].startswith("ask the heavy model (actions: approve, ")
    assert rows["dec1de03"]["would"] == "ask the heavy model (actions: settle, bugfix, escalate)"
    assert rows["dec1de03"]["why"] == delegation.LOOPING
    assert rows["dec1de04"]["would"].startswith("ask the heavy model (actions: resume, ")
    assert "approve" not in rows["dec1de04"]["would"]
    assert all(row["tier"] == "heavy" and row["age_minutes"] >= 89 for row in rows.values())
    assert digest(layer_dir / "agents") == before, "a dry run writes nothing"
    assert sum(decide_calls(layer_dir, r) for r in (ADW_ID, "dec1de02", "dec1de03", "dec1de04")) == calls
    assert spawned == []
    capsys.readouterr()
    code = standin.main(layer_dir, ["sweep", "--dry-run"])
    printed = capsys.readouterr().out
    assert code == 0 and printed.startswith("delegation: on (sweep every 30 min, mode auto)")
    assert len(printed.strip().splitlines()) == 5 and "escalate reserved: money" in printed
    assert digest(layer_dir / "agents") == before and spawned == []
    if PROOF.is_dir():
        (PROOF / "standin").mkdir(parents=True, exist_ok=True)
        (PROOF / "standin" / "sweep-dry-run.txt").write_text(printed.replace(str(tmp_path), "<tmp>"), encoding="utf-8")


def test_without_delegation_nothing_changes(make_layer, tmp_path, spawned, monkeypatch):
    layer_dir = stopped_run(make_layer, tmp_path, stand_in=declared("auto", may=["resume", "restart"]))
    layer = ir.load(layer_dir)
    scope = standin.scope(layer)
    assert scope["delegate"] is False and "approve" not in scope["may"] and scope["may"] == ["resume", "restart"]
    assert list(standin.KINDS) == ["resume", "restart", "answer", "integrate", "settle", "land", "promote", "retry-job"]
    state = state_module.load(layer_dir, ADW_ID)
    adw = standin._adw_of(layer, state)
    name, offered = standin.situation(layer, state, item_for())
    now, _read = standin.render_prompt(layer, state, adw, item_for(), name, offered)
    old = standin.PROMPT.replace("{rules}", OLD_RULES).replace("{extra_fields}", "")
    monkeypatch.setattr(standin, "PROMPT", old)
    before, _read = standin.render_prompt(layer, state, adw, item_for(), name, offered)
    assert now == before and "decide, do not ask" not in now and "## The checks against the target" not in now
    swept = delegation.sweep(layer)
    assert swept["considered"] == [] and swept["message"] == "the delegation is off: nothing is swept"
    decider(layer_dir, "resume")
    result = standin.consider(layer, item_for())
    assert result["status"] == "acted" and "delegated" not in result["entry"] and "offered" not in result["entry"]
    assert "failures" not in result["entry"]
