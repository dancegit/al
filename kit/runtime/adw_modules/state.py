from __future__ import annotations

import fcntl
import json
import os
import re
import secrets
import socket
import sys
import tempfile
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .errors import LayerError

HEARTBEAT_SECONDS = 5.0   # state.json's heartbeat is refreshed this often while the run is alive
_SAVE_LOCK = threading.RLock()  # the heartbeat thread and the run never interleave a save
# steps a resume does not run again; a rejected review returned normally and its verdict stays in state.review
FINISHED_STEP_STATUSES = ("passed", "rejected")
RUN_LOCK = "run.lock"     # agents/<id>/run.lock: flock held by the run's process for its life
HOLD_WAIT = 2.0           # a reader's brief probe of run.lock never makes hold_run() refuse


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class ADWState:
    adw_id: str
    adw: str
    prompt: str = ""
    source: str = "manual"
    klass: str = "chore"
    class_fixed: bool = False
    class_from: str = ""  # why the class is fixed without --class or a source: "" | "request-label"
    dry_run: bool = False
    model_set: str = ""
    branch: str = ""
    worktree: str = ""
    ports: list[int] = field(default_factory=list)
    plan: str = ""
    outputs: dict[str, str] = field(default_factory=dict)
    steps: list[dict[str, Any]] = field(default_factory=list)
    checks: dict[str, dict[str, Any]] = field(default_factory=dict)
    scripts: dict[str, dict[str, Any]] = field(default_factory=dict)  # (script …) steps: {cmd, args, exit, log}
    artefacts: list[dict[str, Any]] = field(default_factory=list)
    review: dict[str, Any] = field(default_factory=dict)
    ship: dict[str, Any] = field(default_factory=dict)
    fanout: dict[str, dict[str, Any]] = field(default_factory=dict)  # (fan-out NAME …) → candidates, picked, pick
    status: str = "running"
    started: str = field(default_factory=now)
    ended: str = ""
    # liveness: the process running the run, and when it was last seen alive (see Heartbeat)
    pid: int = 0
    host: str = ""
    heartbeat: str = ""
    fanout_parent: dict[str, Any] = field(default_factory=dict)  # {run, step, index} of a fan-out candidate
    # --model-set / --model / --max-cost / --agent and their environment variables: {tier, models, max_cost, from};
    # `agent` ("grok") and `from.agent` (--agent, AL_AGENT, local setting) when the layer's agent switch is set
    overrides: dict[str, Any] = field(default_factory=dict)
    # {tier: {model, source}} of the ADW's agent, decided when the run started (local settings read then)
    models: dict[str, Any] = field(default_factory=dict)
    # every agent call: {step, owner, agent, agent_kind, tier, tier_from, model, model_from, effort, status, cost, billing,
    # ranOnFallback: {from, to, reason[, agent]} when it ran on the fallback model after a usage limit (see
    # agents.run_prompt; `agent` for the Grok hop)}. The step record's ranOnFallback is that dict, or the
    # string "grok (opus usage limit)" (models.GROK_FALLBACK_NOTE) for the Grok hop.
    # agent_from: --agent, AL_AGENT or local setting when the layer's agent switch sent the call to grok
    # (models.route); such a call has no ranOnFallback. The step record carries it too.
    # bashLimit: {maxMs, defaultMs, maxFrom, defaultFrom} of a claude-code call (bashlimit.resolve); the step
    # record carries the last one
    agent_calls: list[dict[str, Any]] = field(default_factory=list)
    # what the agent calls cost: {total, calls, unreported: ["id (kind)" of agents that report no cost],
    # billing: subscription | api-key | mixed (when a transcript said so), api_equivalent: dollars of subscription calls}
    cost: dict[str, Any] = field(default_factory=dict)
    # spending limits of this run: {limits: {run, step, day, run_from}, stopped: {limit, spent, of, step, reason}}
    budget: dict[str, Any] = field(default_factory=dict)
    # subscription usage seen by this run: {billing, windows: {name: {window, status, used, resets_at, at, step}}, stopped: {window, cause, status, used, percent, resets_at, step, reason, model}, waits: [{step, window, seconds, until}]}
    usage: dict[str, Any] = field(default_factory=dict)
    # notifications already attempted by this run: {notifier id: [event, …]}; at most one attempt per notifier and event, also over --resume
    notified: dict[str, list[str]] = field(default_factory=dict)
    # the synthetic ADW of a single-command run (launch.single_command_adw), so a reader can draw it
    # without the compiled layer knowing it; empty for every run of a declared workflow
    definition: dict[str, Any] = field(default_factory=dict)
    # where the run delivers when the layer declares stages (delivery.record + delivered/target, or
    # {stage, branch, refused}); empty, and then left out of state.json, for a layer without stages
    delivery: dict[str, Any] = field(default_factory=dict)
    # the sandbox image this run uses (al-<layer>:<recipe hash>), recorded by the preflight; "" without podman
    image: str = ""
    # a promotion run (promotion.py): {from, to, from_branch, to_branch, pinned, to_head, method, approval,
    # approvers, changes, decisions_file, …}; empty, and then left out of state.json, for every other run
    promotion: dict[str, Any] = field(default_factory=dict)
    # the run this one starts again (`--replaces OLD`, "Start again", or a same-source retry after a
    # failure); the old run then reads as "replaced by" this one. "", and then left out of state.json
    replaces: str = ""
    # the default-branch commit the run's worktree started from (recorded when a run starts, never on
    # --resume); the dashboard counts the run's own commits past it. "", and then left out of state.json
    start_base: str = ""
    # the stand-in decider's last decision (decide.py): {mode, action, from_step, summary, explanation,
    # instructions, code, status, rounds, answers: [{kind, text, via, at}]}; empty, and then left out of
    # state.json, for a run the decider never looked at
    decision: dict[str, Any] = field(default_factory=dict)
    # every check result and decision of the run, in order (affected.record): {check, step, phase:
    # check | recheck | gate, outcome: passed | failed | not-affected | reused, tree, definition, exit,
    # log, why, paths, paths_total, from: {step, phase, log} | null, at}; left out of state.json while empty
    check_results: list[dict[str, Any]] = field(default_factory=list)
    # the work of a workflow without a ship step, kept before teardown (keep.py): {changed, workflow_ships,
    # branch, commit, committed, files, count, left_uncommitted, artefacts, too_large, skipped, diff} or
    # {changed: None, error}; empty, and then left out of state.json, for every other run
    kept: dict[str, Any] = field(default_factory=dict)
    # an integration run (integrate.py): {run, branch, tip, target, target_head, base, workflow, by, clean,
    # conflicts: [{file, generated, regenerate, touched_by}], report: {resolved, regenerated, undecidable},
    # seen_before, brief, approval: {required, by, at}, result, why, stopped}; empty, and then left out of
    # state.json, for every other run
    integration: dict[str, Any] = field(default_factory=dict)
    # the run's own `--decider MODE` (off, suggest, auto); "", and then left out of state.json, for a run
    # started without the flag: the layer's mode applies
    decider: str = ""
    # the run's testing depth (testing.py): {requested (--testing), depth, source, escalation: {tree: [reasons]},
    # escalated: {cmd: [reasons]}, batch_started}; empty, and then left out of state.json, for a run of a
    # layer without (testing …) that asked for nothing
    testing: dict[str, Any] = field(default_factory=dict)
    # a batch run (batch.py): {branch, stage, head, since, delivered, commits, owners, checks, status,
    # culprit, culprits, fix_run, revert, skipped}; empty, and then left out of state.json, for every other run
    batch: dict[str, Any] = field(default_factory=dict)
    # the plan's Proof plan table and what became of it (proofplan.py, evidence.py, convergence.py,
    # freshen.py): {"plan", "table": "parsed"|"absent"|"invalid", "rows": [...], "stopped": {...},
    # "pack": {...}, "gaps": [...], "rounds": [...], "debt": [...], "freshen": {...}, "summary": {...}};
    # empty, and then left out of state.json, for a run whose plan has no table
    proof_plan: dict[str, Any] = field(default_factory=dict)
    # decisions a person took for this run (approvals.py): [{"what", "who", "at", "via"}]; empty, and
    # then left out of state.json, for a run nobody approved anything for
    approvals: list[dict[str, Any]] = field(default_factory=list)
    # a run that executes (or executed) on another host of a (placement …): {host, phase: remote | gate,
    # base, branch, pushed: {sha, step, at}, delivered: {sha, branch, at, step}, lost: {at, reason},
    # last_seen, restart_of, storage, status}; empty, and then left out of state.json, for every run
    # that stays on the machine that holds the layer
    remote: dict[str, Any] = field(default_factory=dict)
    # the delivery request after a hands-off cycle (delivery_request.py): {kind: run | promotion, source,
    # target, from, to, medium: forge | file, number, url, path, state, action, title, updated_at, skipped,
    # none, note, error}; empty, and then left out of state.json, for a run that has none
    delivery_request: dict[str, Any] = field(default_factory=dict)
    # the privacy gate before a push or a forge write (privacy.py): {status: passed | refused | error |
    # skipped, summary, scans: [{step, what, status, commits, patterns, findings: [{detector, rule, where}],
    # error | why, at}]}; never matched text or a pattern. Empty, and then left out of state.json, for a
    # run that pushed nowhere
    privacy: dict[str, Any] = field(default_factory=dict)
    # runs that change the same area or hot file (overlap.py, templates/areas.json): {estimate: {areas,
    # hot, paths}, areas: [NAME], hot: [PATH], paths: [PATH] (at most 50), queued: ISO, waiting: {for:
    # RUN, reason, since: ISO, text}, waited: [{for, reason, seconds}], claimed: ISO, override: {who,
    # via: start | al overlap, at}, refresh: {branch, behind, head, merged, note}}; empty, and then left
    # out of state.json, for a run of a layer that declares no areas or hot files
    overlap: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[0-9a-fA-F]{8}", self.adw_id):
            raise LayerError("adw_id must contain exactly 8 hexadecimal characters")

    def step_record(self, name: str, kind: str) -> dict[str, Any]:
        """Return the mutable record of step `name`, creating a pending one on first use."""
        for record in self.steps:
            if record.get("name") == name:
                return record
        record = {"name": name, "kind": kind, "status": "pending", "attempts": 0,
                  "started": "", "ended": "", "detail": ""}
        self.steps.append(record)
        return record

    @property
    def finished_steps(self) -> set[str]:
        return {str(step["name"]) for step in self.steps if step.get("status") in FINISHED_STEP_STATUSES}

    def mark_alive(self) -> None:
        self.pid, self.host, self.heartbeat = os.getpid(), socket.gethostname(), now()

    def save(self, layer_dir: Path) -> Path:
        target = run_dir(layer_dir, self.adw_id) / "state.json"
        with _SAVE_LOCK:
            target.parent.mkdir(parents=True, exist_ok=True)
            data = asdict(self)
            if not data.get("delivery"):
                data.pop("delivery", None)  # a layer without stages writes the state.json of before
            if not data.get("promotion"):
                data.pop("promotion", None)  # only a promotion run has one
            if not data.get("class_from"):
                data.pop("class_from", None)  # only a run whose class came from a request label has one
            if not data.get("replaces"):
                data.pop("replaces", None)  # only a run that starts another again has one
            if not data.get("start_base"):
                data.pop("start_base", None)  # a run started before the start base was recorded
            if not data.get("decision"):
                data.pop("decision", None)  # so does a run the decider never looked at
            if not data.get("check_results"):
                data.pop("check_results", None)  # a run without a check writes the state.json of before
            if not data.get("kept"):
                data.pop("kept", None)  # only a run of a workflow without a ship step has one
            if not data.get("integration"):
                data.pop("integration", None)  # only an integration run has one
            if not data.get("decider"):
                data.pop("decider", None)  # only a run started with --decider has one
            if not data.get("testing"):
                data.pop("testing", None)  # a layer without (testing …) writes the state.json of before
            if not data.get("batch"):
                data.pop("batch", None)  # only a batch run has one
            if not data.get("proof_plan"):
                data.pop("proof_plan", None)  # only a run whose plan has a Proof plan table has one
            if not data.get("approvals"):
                data.pop("approvals", None)  # only a run somebody approved something for has one
            if not data.get("remote"):
                data.pop("remote", None)  # only a run placed on another host has one
            if not data.get("delivery_request"):
                data.pop("delivery_request", None)  # only a hands-off cycle with something to deliver has one
            if not data.get("privacy"):
                data.pop("privacy", None)  # only a run whose push or forge write was scanned has one
            if not data.get("overlap"):
                data.pop("overlap", None)  # only a run of a layer that declares areas or hot files has one
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=target.parent, delete=False) as handle:
                json.dump(data, handle, indent=2, sort_keys=True)
                handle.write("\n")
                temporary = Path(handle.name)
            temporary.replace(target)
        return target


class Heartbeat:
    """Refreshes state.heartbeat (and saves state.json) every HEARTBEAT_SECONDS from one daemon
    thread, so a reader can tell a run that is still working from one whose process died. The
    thread only writes what is in memory, under the same lock as every other save; a save that
    races with the run changing its state is skipped and retried on the next beat."""

    def __init__(self, state: "ADWState", layer_dir: Path) -> None:
        self.state, self.layer_dir = state, Path(layer_dir)
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self._loop, name=f"heartbeat-{state.adw_id}", daemon=True)

    def start(self) -> "Heartbeat":
        self.state.mark_alive()
        self.thread.start()
        return self

    def _loop(self) -> None:
        while not self.stopped.wait(HEARTBEAT_SECONDS):
            try:
                with _SAVE_LOCK:
                    if self.stopped.is_set():
                        return
                    self.state.heartbeat = now()
                    self.state.save(self.layer_dir)
            except (OSError, RuntimeError, TypeError, ValueError):
                continue  # e.g. the run mutated a dict while it was serialised: the next beat saves

    def stop(self) -> None:
        with _SAVE_LOCK:
            self.stopped.set()
        if self.thread.is_alive() and self.thread is not threading.current_thread():
            self.thread.join(timeout=5)


def run_dir(layer_dir: Path, adw_id: str) -> Path:
    return Path(layer_dir) / "agents" / adw_id


def new_adw_id() -> str:
    return secrets.token_hex(4)


def load(layer_dir: Path, adw_id: str) -> ADWState:
    path = run_dir(layer_dir, adw_id) / "state.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return ADWState(**data)
    except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
        raise LayerError(f"Cannot load state for {adw_id}: {exc}") from exc


class RunHeld(Exception):
    """Another live process holds the run's lock; `holder` is its {"pid", "host"}."""

    def __init__(self, holder: dict) -> None:
        self.holder = holder
        super().__init__(f"run is held by process {holder.get('pid')} on {holder.get('host')}")


class RunLock:
    """The run's exclusive flock on agents/<id>/run.lock; release() is idempotent."""

    def __init__(self, fd: int, path: Path) -> None:
        self.fd, self.path = fd, path

    def release(self) -> None:
        fd, self.fd = self.fd, None
        if fd is None:
            return
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            os.close(fd)


def _read_holder(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict):
        return {"pid": 0, "host": ""}
    data.setdefault("pid", 0)
    data.setdefault("host", "")
    return data


def hold_run(layer_dir: Path, adw_id: str) -> RunLock:
    """Take the run's lock for this process, or raise RunHeld naming the live holder. A dead
    holder's flock went with its process, so the lock is taken over. The fd is not inheritable,
    so no child (an agent, conmon) keeps the run alive after this process is gone."""
    path = run_dir(layer_dir, adw_id) / RUN_LOCK
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    deadline = time.monotonic() + HOLD_WAIT
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            if time.monotonic() >= deadline:
                os.close(fd)
                raise RunHeld(_read_holder(path)) from None
            time.sleep(0.05)
        except OSError:
            os.close(fd)
            raise
    data = json.dumps({"pid": os.getpid(), "host": socket.gethostname(), "at": now()}).encode("utf-8")
    os.ftruncate(fd, 0)
    os.pwrite(fd, data + b"\n", 0)
    return RunLock(fd, path)


def run_holder(layer_dir: Path, adw_id: str) -> dict | None:
    """The {"pid", "host"} of the live process holding the run, or None when no process does."""
    path = run_dir(layer_dir, adw_id) / RUN_LOCK
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return None
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return _read_holder(path)
        except OSError:
            return None
        fcntl.flock(fd, fcntl.LOCK_UN)
        return None
    finally:
        os.close(fd)


# seconds without a state.json update before a run with no live process is called vanished; well
# above HEARTBEAT_SECONDS and a launch's start-up
VANISHED_GRACE = 600.0
VANISHED = "process vanished (no run.lock holder)"


def _quiet_for(path: Path, data: dict) -> float:
    """Seconds since the later of state.json's mtime and its heartbeat (when parseable)."""
    latest = path.stat().st_mtime
    try:
        beat = datetime.fromisoformat(str(data.get("heartbeat") or ""))
        if beat.tzinfo is None:
            beat = beat.replace(tzinfo=timezone.utc)
        latest = max(latest, beat.timestamp())
    except ValueError:
        pass
    return time.time() - latest


def _pid_gone(pid: int) -> bool | None:
    """True when no process has the pid (or it is a zombie), False when one does, None when unknown."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    except OSError:
        return None
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        return stat.rsplit(")", 1)[1].split()[0] == "Z"
    except (OSError, IndexError):
        return False


def _read_running(path: Path) -> dict | None:
    """state.json as a dict when it says running, else None."""
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("status") != "running":
        return None
    return data


def _vanish_check(path: Path, data: dict, grace: float) -> str:
    """Checks 2 and 3 of mark_vanished: "" when they pass, else "unknown"."""
    if _quiet_for(path, data) < grace:
        return "unknown"
    remote = data.get("remote")
    if isinstance(remote, dict) and remote.get("phase") == "remote":
        return "unknown"  # the run executes on another host
    if not data.get("host") or data.get("host") != socket.gethostname():
        return "unknown"  # another host's run, or one whose owner cannot be told
    return ""


def _recorded_pids(layer_dir: Path, adw_id: str, data: dict) -> list[int] | None:
    """The run's pid and its lease pid in agents/.ports.json; None when the lease table is unreadable."""
    pids = [data.get("pid")]
    table = Path(layer_dir) / "agents" / ".ports.json"
    if table.exists():
        try:
            leases = json.loads(table.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(leases, dict):
            return None
        lease = leases.get(adw_id)
        if isinstance(lease, dict):  # a list is the older format, without a pid
            pids.append(lease.get("pid"))
    return [int(pid) for pid in pids if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0]


def mark_vanished(layer_dir: Path, adw_id: str, grace: float = VANISHED_GRACE) -> str:
    """End the record of a run whose process has vanished: "dead" (marked failed just now), "alive",
    "unknown", or "" (no state, or not running). Only "dead" writes anything: the run is dead only
    when its state says running, has not been updated for `grace` seconds, is this host's and not
    executing remotely, no recorded pid is alive, and run.lock can be taken here; under that lock
    the state is read and checked again before the failed step, `ended`, and a run.end event with
    the reason are written. Never raises."""
    try:
        if not re.fullmatch(r"[0-9a-fA-F]{8}", str(adw_id or "")):
            return ""
        directory = run_dir(layer_dir, adw_id)
        path = directory / "state.json"
        data = _read_running(path)
        if data is None:
            return ""
        verdict = _vanish_check(path, data, grace)
        if verdict:
            return verdict
        pids = _recorded_pids(layer_dir, adw_id, data)
        if pids is None:
            return "unknown"
        gone = [_pid_gone(pid) for pid in pids]
        if False in gone:
            return "alive"
        if None in gone:
            return "unknown"
        try:
            fd = os.open(directory / RUN_LOCK, os.O_RDWR | os.O_CREAT, 0o644)
        except OSError:
            return "unknown"
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return "alive"  # a process holds it, or another reader is marking it right now
            except OSError:
                return "unknown"
            data = _read_running(path)
            if data is None:
                return ""
            verdict = _vanish_check(path, data, grace)
            if verdict:
                return verdict
            state = ADWState(**data)
            at = now()
            running = [record for record in state.steps if record.get("status") == "running"]
            name = ""
            if running:
                record = running[-1]
                name = str(record.get("name") or "")
                record.update(status="failed", ended=at, detail=f"{name}: {VANISHED}")
            state.status, state.ended = "failed", at
            state.save(layer_dir)
            from . import events
            events.Recorder(events.path_for(layer_dir, adw_id)).emit(
                "run.end", {"status": "failed", "exit": None, "step": name, "reason": VANISHED, "at": at})
            print(f"[adw {adw_id}] marked failed: {VANISHED} (step {name})", file=sys.stderr, flush=True)
            return "dead"
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
            os.close(fd)
    except (OSError, ValueError, TypeError, LayerError):
        return "unknown"
