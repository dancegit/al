"""The standing delegation: the stand-in decides the items under "Needs you" instead of leaving them.

A person switches it on per layer and machine in the stand-in's local file
agents/settings/decider.json (`"delegate": true`, optional `"sweep_minutes": N`, default 30;
`al decider LAYER --delegate on`, the dashboard's Stand-in panel). It is local on purpose: it is one
person's delegation, while the declared scope `(stand-in … #:may (…))` is the vocabulary's. With
the delegation off nothing here changes what the stand-in does; `looping` is the one rule that holds
for the Automatic switch (assign.give) in every case: an identical failure set is never started again
automatically.

With mode `auto` and the delegation on (standin._consider):

- every call runs on tier `heavy` with the layer's current local model for it (standin.call_overrides);
- a reserved item (`reserved`: CLASSES, from facts first, then from what the agents asked a person)
  is never decided: it goes to the person as one question (standin._reserve, notify.send_reserved);
- the run's failing checks are compared with the target branch (`checks_verdict`): `baseline` when
  every failing test also fails in the batch ledger line (kit workflow verify-batch) of the target at
  its current tip; `unverified` starts that batch once (`start_baseline`) and the item waits;
- the model chooses among the situation's actions plus `approve` (only on green or baseline checks),
  `bugfix` (a new run whose request starts with `Bug:`) and `escalate` (a reserved class and a
  question; class `none` is recorded as failed);
- it never loops (`looping`, REPEATS): the same failure set as before the last automatic attempt,
  or the per-run limit, removes the actions that would only try again;
- the run's own decide step steps aside, and `sweep` (the dashboard's loop, the cron trigger,
  `adws/standin.py sweep`) offers stuck runs again after `sweep_minutes`, at most SWEEP_MAX times
  per stop (`due`); `--dry-run` lists what it would do without a model call and writes nothing.

Standard library only.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

KINDS = ("approve", "bugfix")         # never in standin.KINDS, which mirrors the vocabulary
REPEATS = ("resume", "resume-with", "restart", "answer", "integrate", "land")
SWEEP_MAX = 3
GIT_TIMEOUT = 10
SNIPPET_MAX = 120
APPROVE_KINDS = ("proof", "decision", "integration", "ship")
LOOPING = "the same failures as before the last automatic attempt"

_LIVE = (r"\blive[- ]trading\b|\bdeploy(?:s|ed|ing|ment|ments)?\b|(?:^|[\s`'\"(/])live(?:\.d)?/|\blive-release\b"
         r"|\brisk[- ](?:change|limit|parameter|setting)s?\b|\bkill[- ]?switch(?:es)?\b")
CLASSES: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("live-trading", "live trading, deploys, live/ and live.d/, live-release, risk changes, kill switches",
     re.compile(_LIVE, re.I)),
    ("money", "money or spending",
     re.compile(r"\bmoney\b|\bspend(?:ing)?\b|\bbudget\b|\bpayments?\b|\binvoices?\b|\bbilling\b|\bpurchase\b", re.I)),
    ("credentials", "credentials, secrets, TOTP",
     re.compile(r"\bcredentials?\b|\bsecrets?\b|\btotp\b|\bpasswords?\b|\bapi[- ]keys?\b|\baccess tokens?\b", re.I)),
    ("promotion", "a promotion", re.compile(r"\bpromot(?:e|es|ed|ion|ions)\b", re.I)),
    ("holdout", "holdout data or forward looks",
     re.compile(r"\bhold-?outs?\b|\bforward[- ]look(?:s|ing)?\b|\bout-of-sample\b", re.I)),
    ("gate-waiver", "setting the gate or a review aside",
     re.compile(r"\bwaive[rd]?\b|\bbypass(?:es|ing)? the (?:gate|review)\b|\bskip(?:ping)? the (?:gate|review)\b"
                r"|\boverrid(?:e|ing) the (?:gate|review)\b", re.I)),
    ("delete-data", "deleting data",
     re.compile(r"\b(?:delete|drop|purge|wipe|truncate)s?\b.{0,40}\b(?:data|tables?|databases?|records|rows|buckets?)\b",
                re.I)),
    ("protected-path", "protected security paths", re.compile(r"\bprotected[- ]paths?\b", re.I)),
    ("irreversible", "irreversible or outward-facing actions",
     re.compile(r"\birreversibl[ey]\b|\bcannot be undone\b|\boutward-facing\b|\bpublish(?:es|ing)?\b"
                r"|\bsend (?:an? )?e-?mails? to\b|\bannounce\b", re.I)),
)
CLASS_IDS = tuple(klass for klass, _words, _pattern in CLASSES)
QUESTIONS = {
    "live-trading": "it touches live trading or a deploy",
    "money": "it needs money or a spending decision",
    "credentials": "it needs a credential or a secret",
    "promotion": "it is a promotion",
    "holdout": "it touches holdout data or a forward look",
    "gate-waiver": "it would need the gate or a rejected review set aside",
    "delete-data": "it would delete data",
    "protected-path": "it touches a protected security path",
    "irreversible": "it is irreversible or outward-facing",
}


def _get(state: Any, key: str) -> Any:
    return state.get(key) if isinstance(state, Mapping) else getattr(state, key, None)


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _parse(stamp: Any) -> datetime | None:
    try:
        when = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def _git(root: Any, args: list[str]) -> str:
    """git's stdout in `root`, "" when it fails; never raises."""
    try:
        done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=GIT_TIMEOUT,
                              check=False)
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout if done.returncode == 0 else ""


def _gate_reasons(state: Any) -> list[str]:
    ship = _dict(_get(state, "ship"))
    return list(dict.fromkeys(str(r) for r in [*_list(_dict(ship.get("gate")).get("reasons")),
                                               *_list(ship.get("reasons")), *_list(ship.get("handed_over"))]))


# ---------------------------------------------------------------- reserved classes

def words(klass: str) -> str:
    return next((text for found, text, _pattern in CLASSES if found == klass), klass)


def _open_approvals(state: Any) -> list[str]:
    from . import approvals

    stopped = _dict(_dict(_get(state, "proof_plan")).get("stopped"))
    given = type("Given", (), {"approvals": _list(_get(state, "approvals"))})()
    return [str(token) for token in _list(stopped.get("approvals")) if approvals.covered(given, str(token)) is None]


def changed_paths(layer: Any, state: Any) -> list[str]:
    """The files the run's branch changes against its target (`git diff --name-only TARGET...BRANCH`)."""
    branch = str(_get(state, "branch") or "")
    if not branch:
        return []
    target = str(_dict(_get(state, "delivery")).get("branch") or layer.default_branch)
    return [line for line in _git(layer.app_root, ["diff", "--name-only", f"{target}...{branch}", "--"]).splitlines()
            if line.strip()]


def asked_lines(layer: Any, state: Any) -> list[str]:
    """What the agents addressed to a person: the REQUIRES HUMAN paragraphs of the plan and the
    agents' reports (as decide._asks reads them), and the open decisions of assign.decisions."""
    from . import ship

    texts: list[str] = []
    plan = str(_get(state, "plan") or "")
    if plan:
        path = Path(plan) if Path(plan).is_absolute() else Path(layer.layer_dir) / plan
        with contextlib.suppress(OSError):
            texts.append(path.read_text(encoding="utf-8", errors="replace"))
    for _name, output in _dict(_get(state, "outputs")).items():
        if isinstance(output, str) and output.strip() != plan.strip():
            texts.append(output)
    found: list[str] = []
    for text in texts:
        for item in ship.human_requests(text):
            found.append(" ".join(item.split()))
    with contextlib.suppress(Exception):     # a reader that cannot plan still reads the asks
        from . import assign, integrate

        run = str(_get(state, "adw_id") or "")
        data = integrate._state(layer, run) if run else {}
        for decision in assign.decisions(layer, data) if data else []:
            if not decision.get("approved"):
                found.append(str(decision.get("text") or ""))
    return list(dict.fromkeys(line for line in found if line))


def question_for(layer: Any, state: Any, klass: str, line: str = "") -> str:
    """One line: a fixed sentence per class, the run id and at most SNIPPET_MAX characters of `line`."""
    from . import decide, standin

    run = str(_get(state, "adw_id") or "?")
    text = f"Run {run}: {QUESTIONS.get(klass, klass)}; may it go on?"
    snippet = " ".join(str(line or "").split())[:SNIPPET_MAX]
    if snippet:
        text += f" ({snippet})"
    text = standin._clean(layer, state if not isinstance(state, Mapping) else None, text, decide.QUESTION_MAX)
    return " ".join(text.split())


def reserved(layer: Any, state: Any, item: Mapping[str, Any] | None = None,
             approvable_record: Mapping[str, Any] | None = None) -> tuple[str, str]:
    """(class, one-line question) when the item belongs to a person, else ("", ""). Facts first,
    then what the agents asked a person; a request text alone never makes an item reserved."""
    def hit(klass: str, line: str = "") -> tuple[str, str]:
        return klass, question_for(layer, state, klass, line)

    if _dict(_get(state, "budget")).get("stopped"):
        return hit("money", "a spending limit stopped the run")
    if _dict(_get(state, "usage")).get("stopped"):
        return hit("money", "a subscription usage limit stopped the run")
    if _get(state, "promotion"):
        return hit("promotion")
    reasons = _gate_reasons(state)
    open_ = _open_approvals(state)
    record = approvable_record if approvable_record is not None else {}
    protected = next((r for r in reasons if r.startswith("protected-path:")), "")
    edit = next((t for t in open_ if t.startswith("edit:")), "")
    if protected or edit or record.get("kind") in ("protected-paths", "gate"):
        return hit("protected-path", protected or edit)
    secret = next((t for t in open_ if t.startswith("secret:")), "")
    if secret:
        return hit("credentials", secret.split(":", 1)[0])
    live = dict((klass, pattern) for klass, _w, pattern in CLASSES)["live-trading"]
    path = next((p for p in changed_paths(layer, state) if live.search(p) or live.search("/" + p)), "")
    if path:
        return hit("live-trading", path)
    waiver = next((r for r in reasons if r == "review-rejected" or r.startswith("review-failed")), "")
    if waiver:
        return hit("gate-waiver", waiver)
    for line in asked_lines(layer, state):
        for klass, _words, pattern in CLASSES:
            if pattern.search(line):
                return hit(klass, line)
    return "", ""


# ---------------------------------------------------------------- failure sets

def stopped_for(state: Any, job: Mapping[str, Any] | None = None) -> str:
    """Why the item stopped, with numbers (an attempt, a log's name, a duration) as `#`: the same
    reason with other numbers is the same reason."""
    from . import decide

    text = str(job.get("reason") or "") if job is not None else decide._stop_reason(state)
    return re.sub(r"\d+", "#", text)[:300]


def _step_cmds(layer: Any, state: Any) -> dict[str, str]:
    try:
        definition = _get(state, "definition")
        adw = dict(definition) if definition else layer.adw(str(_get(state, "adw")))
    except Exception:  # noqa: BLE001 — a run without a known workflow names its checks by their records
        adw = {}
    return {str(s.get("name")): str(s.get("cmd") or s.get("name")) for s in adw.get("steps") or []
            if isinstance(s, dict) and s.get("kind") == "check"}


def _log_text(layer: Any, relative: Any) -> str:
    if not relative:
        return ""
    path = Path(str(relative))
    path = path if path.is_absolute() else Path(layer.layer_dir) / path
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def failing_checks(layer: Any, state: Any) -> dict[str, dict[str, Any]]:
    """{check: {"cmd", "failing": [test id…]}} per check of the run with a non-zero exit, and per
    check a gate reason says failed (`check-failed:NAME`, `require-check-failed:NAME`)."""
    from . import skips

    cmds = _step_cmds(layer, state)
    found: dict[str, dict[str, Any]] = {}
    for name, record in _dict(_get(state, "checks")).items():
        if not isinstance(record, dict) or int(record.get("exit") or 0) == 0:
            continue
        found[str(name)] = {"cmd": cmds.get(str(name), str(name)),
                            "failing": skips.failing_tests(_log_text(layer, record.get("log")))}
    results = [r for r in _list(_get(state, "check_results")) if isinstance(r, dict)]
    for reason in _gate_reasons(state):
        if not reason.startswith(("check-failed:", "require-check-failed:")):
            continue
        name = reason.split(":", 1)[1].split(":", 1)[0].strip()
        if not name or name in found:
            continue
        last = next((r for r in reversed(results) if str(r.get("check") or r.get("step") or "") == name), {})
        found[name] = {"cmd": cmds.get(name, name), "failing": skips.failing_tests(_log_text(layer, last.get("log")))}
    return found


def failure_key(layer: Any, state: Any) -> str:
    """12 hexadecimal characters that name the run's failure set: the sorted (check, failing…)
    pairs, or, when no check failed, why it stopped (`stopped_for`)."""
    checks = failing_checks(layer, state)
    if checks:
        basis = json.dumps(sorted((name, sorted(data["failing"])) for name, data in checks.items()))
    else:
        basis = stopped_for(state)
    return hashlib.sha1(basis.encode("utf-8")).hexdigest()[:12]


# ---------------------------------------------------------------- the checks against the target

def target_tip(layer: Any, state: Any) -> tuple[str, str]:
    """(the run's target branch, its commit now); "" for a tip git does not know. Never raises."""
    target = str(_dict(_get(state, "delivery")).get("branch") or layer.default_branch)
    return target, _git(layer.app_root, ["rev-parse", "--verify", "--quiet", f"refs/heads/{target}"]).strip()


def checks_verdict(layer: Any, state: Any) -> dict[str, Any]:
    """{"verdict": green | baseline | unverified | new, "target", "tip", "batch", "checks": {name:
    {"cmd", "state": baseline | new | unverified, "failing", "new"}}, "why"}. A failing check is
    `baseline` only when the newest ledger line of the target at its tip fails its command too and
    names every failing test of the run; a check without recognisable test ids is `unverified`."""
    from . import batch

    failing = failing_checks(layer, state)
    target, tip = target_tip(layer, state)
    out: dict[str, Any] = {"verdict": "green", "target": target, "tip": tip, "batch": "", "checks": {}, "why": ""}
    gate_red = any(r.startswith(("check-failed:", "require-check-failed:")) for r in _gate_reasons(state))
    if not failing and not gate_red:
        out["why"] = "every check passed"
        return out
    line = None
    if tip:
        with contextlib.suppress(Exception):
            line = next((entry for entry in reversed(batch.ledger(layer))
                         if str(entry.get("branch") or "") == target and str(entry.get("head") or "") == tip), None)
    out["batch"] = str((line or {}).get("id") or "")
    for name, data in failing.items():
        ids = [str(i) for i in data["failing"]]
        row: dict[str, Any] = {"cmd": data["cmd"], "state": "unverified", "failing": ids, "new": []}
        if line is not None:
            checks = _dict(line.get("checks"))
            entry = checks.get(data["cmd"]) if isinstance(checks.get(data["cmd"]), dict) else checks.get(
                f"batch-{data['cmd']}")
            if isinstance(entry, dict) and ids:
                known = {str(i) for i in _list(entry.get("failing"))} if int(entry.get("exit") or 0) != 0 else set()
                row["new"] = [i for i in ids if i not in known]
                row["state"] = "new" if row["new"] else "baseline"
        out["checks"][name] = row
    states = [row["state"] for row in out["checks"].values()]
    if not states:                             # a gate reason without a check record: nothing to compare
        out["verdict"], out["why"] = "unverified", "a check failed at the gate and its failures are not known"
    elif "new" in states:
        out["verdict"] = "new"
        out["why"] = "the run fails tests the target does not: " + ", ".join(
            i for row in out["checks"].values() for i in row["new"])[:300]
    elif "unverified" in states:
        out["verdict"] = "unverified"
        out["why"] = (f"no batch of {target} at {tip[:7] or '?'} to compare with" if line is None else
                      "a failing check names no test, or the batch did not run its command")
    else:
        out["verdict"] = "baseline"
        out["why"] = f"every failing test also fails on {target} at {tip[:7]} (batch {out['batch']})"
    return out


def checks_text(verdict: Mapping[str, Any]) -> str:
    """The prompt's section "## The checks against the target"."""
    lines = [f"Verdict: {verdict.get('verdict')} ({verdict.get('why') or '-'})",
             f"Target: {verdict.get('target') or '?'} at {str(verdict.get('tip') or '?')[:12]}; "
             f"batch: {verdict.get('batch') or 'none'}"]
    for name, row in _dict(verdict.get("checks")).items():
        ids = list(row.get("failing") or [])
        lines.append(f"- `{name}` ({row.get('cmd')}): {row.get('state')}; failing: "
                     + (", ".join(ids[:20]) + (f" and {len(ids) - 20} more" if len(ids) > 20 else "") if ids else "none named"))
    return "\n".join(lines)


def start_baseline(layer: Any, target: str, spawn: Any = None) -> str:
    """The id of the running batch of `target`, or of one started now (detached); "" when the layer
    has no adws/verify_batch.py, the branch is not one a batch proves, or nothing started."""
    from . import batch

    with contextlib.suppress(Exception):
        running = batch.running(layer, target)
        if running:
            return running
    layer_dir = Path(layer.layer_dir)
    if not (layer_dir / "adws" / "verify_batch.py").is_file():
        return ""
    try:
        stage = next((name for branch, name in batch.targets(layer) if branch == target), None)
    except Exception:  # noqa: BLE001 — a layer whose stages cannot be read proves its default branch only
        stage = None
    if stage is None:
        if target != str(getattr(layer, "codebase_default_branch", layer.default_branch)):
            return ""
        stage = ""
    printed = io.StringIO()
    try:
        with contextlib.redirect_stdout(printed):
            batch.run(layer_dir, stage or None, detach=True, as_json=True, spawn=spawn)
    except Exception:  # noqa: BLE001 — a batch that does not start leaves the item unverified
        return ""
    for line in reversed(printed.getvalue().splitlines()):
        with contextlib.suppress(ValueError):
            data = json.loads(line)
            if isinstance(data, dict) and data.get("status") == "started":
                return str(data.get("run_id") or "")
    return ""


# ---------------------------------------------------------------- loops

def looping(layer: Any, state: Any) -> str:
    """"" or why the stop must not be tried again automatically: its failure set is one an earlier
    automatic attempt (an acted stand-in entry in REPEATS, an Automatic-switch attempt) was meant to
    cure. A later `bugfix` whose run passed forgets them."""
    from . import assign, standin, state as state_module

    seen: list[tuple[datetime, str, str]] = []
    far = datetime.min.replace(tzinfo=timezone.utc)
    for entry in standin.history(layer, state):
        if entry.get("who") != "stand-in" or entry.get("status") != "acted":
            continue
        at = _parse(entry.get("at")) or far
        if entry.get("action") in REPEATS and entry.get("failures"):
            seen.append((at, "try", str(entry["failures"])))
        elif entry.get("action") == "bugfix" and entry.get("started"):
            with contextlib.suppress(Exception):
                if state_module.load(layer.layer_dir, str(entry["started"])).status == "passed":
                    seen.append((at, "forget", ""))
    for run in standin._chain(layer, state):
        with contextlib.suppress(Exception):
            for attempt in assign.read_record(layer, run)["attempts"]:
                if attempt.get("by") == "decider" and attempt.get("failures"):
                    seen.append((_parse(attempt.get("at")) or far, "try", str(attempt["failures"])))
    tried: set[str] = set()
    for _at, what, key in sorted(seen, key=lambda item: item[0]):
        if what == "forget":
            tried.clear()
        else:
            tried.add(key)
    return LOOPING if tried and failure_key(layer, state) in tried else ""


# ---------------------------------------------------------------- the sweep

def _minutes_since(stamp: Any, now: datetime) -> float | None:
    when = _parse(stamp)
    return None if when is None else (now - when).total_seconds() / 60


def due(layer: Any, state: Any, minutes: int, now: datetime | None = None) -> str:
    """"" when the sweep may offer the run now, else why not."""
    from . import standin, state as state_module

    now = now or datetime.now(timezone.utc)
    age = _minutes_since(state.ended or state.heartbeat, now)
    if age is None or age < minutes:
        return f"it stopped {0 if age is None else int(age)} min ago (the sweep waits {minutes} min)"
    if state_module.run_holder(layer.layer_dir, state.adw_id):
        return "a live process holds the run"
    decision = _dict(state.decision)
    if decision.get("status") == "resuming":
        return "a resume of the run was started"
    if str(state.decider or "") == "off":
        return "the run was started with --decider off"
    stop = standin.fingerprint(state)
    mine = [e for e in standin.entries(layer, run=state.adw_id)
            if e.get("who") == "stand-in" and e.get("type") == "decision" and e.get("stop") == stop]
    if any(e.get("reserved") for e in mine) or (decision.get("status") == "reserved"
                                                and decision.get("stop") in (None, stop)):
        return "reserved for a person"
    waits = [("the baseline batch", str(decision.get("baseline_run") or "")),
             ("the bugfix", str(decision.get("bugfix_run") or "")),
             *(("the baseline batch", str(e.get("baseline_run") or "")) for e in mine),
             *(("the bugfix", str(e.get("started") or "")) for e in mine if e.get("action") == "bugfix")]
    for what, run in dict.fromkeys(waits):
        if run and standin.RUN_ID.fullmatch(run):
            with contextlib.suppress(Exception):
                if state_module.load(layer.layer_dir, run).status == "running":
                    return f"run {run} ({what}) is running"
    if len([e for e in mine if e.get("via") == "sweep"]) >= SWEEP_MAX:
        return f"the sweep offered this stop {SWEEP_MAX} times"
    if mine:
        last = _minutes_since(mine[-1].get("at"), now)
        if last is not None and last < minutes:
            return f"the stand-in looked at it {int(last)} min ago"
    return ""


def _call_model(layer: Any, state: Any, tier: str) -> str:
    from . import models, standin

    try:
        agent = layer.option("agents", layer.adw(state.adw)["agent"])
        return models.choose(agent, tier, "stand-in", standin.call_overrides(layer, state, tier)).model
    except Exception:  # noqa: BLE001 — a listing names what it can
        return ""


def _dry_row(layer: Any, state: Any, scope_: Mapping[str, Any], minutes: int, now: datetime) -> dict[str, Any]:
    from . import standin

    age = _minutes_since(state.ended or state.heartbeat, now)
    tier = "heavy"
    row = {"run": state.adw_id, "age_minutes": None if age is None else int(age), "would": "", "why": "",
           "tier": tier, "model": _call_model(layer, state, tier)}
    item = {"run": state.adw_id}
    klass, question = reserved(layer, state, item)
    if klass:
        row.update(would=f"escalate reserved: {klass}", why=question)
        return row
    not_ok = due(layer, state, minutes, now)
    try:
        adw = standin._adw_of(layer, state)
        why = standin.not_eligible(layer, state, adw, item)
    except Exception as exc:  # noqa: BLE001 — a run whose workflow is gone is listed with the reason
        why = str(exc)
    if not_ok or why:
        row.update(would=f"nothing: {not_ok or why}", why=not_ok or why)
        return row
    verdict = checks_verdict(layer, state)
    if verdict["verdict"] == "unverified" and (Path(layer.layer_dir) / "adws" / "verify_batch.py").is_file():
        row.update(would=f"verify the baseline on {verdict['target']}", why=verdict["why"])
        return row
    name, offered = standin.situation(layer, state, item)
    offered = standin.offered_in_scope(offered, dict(scope_))
    loop = looping(layer, state)
    at_limit = bool(standin.run_limit(layer, state, dict(scope_)))
    actions = standin.delegated_offer(layer, state, name, offered, verdict, bool(loop or at_limit))
    row.update(would=f"ask the heavy model (actions: {', '.join(actions)})",
               why=loop or verdict["why"])
    return row


def sweep(layer: Any, *, dry_run: bool = False, limit: int = 1, via: str = "sweep",
          now: datetime | None = None) -> dict[str, Any]:
    """Offer the layer's stuck runs to the stand-in again, oldest first: the first `limit` that are
    `due`. A dry run lists one row per run ({run, age_minutes, would, why, tier, model}) and writes
    nothing, starts nothing and calls no model. With the delegation off or a mode other than
    `auto`, a real sweep does nothing and says so."""
    from . import assign, decide, standin, state as state_module

    layer = standin._load(layer)
    delegate, minutes = decide.delegation_of(decide.read_setting(Path(layer.layer_dir)))
    scope_ = standin.scope(layer)
    now = now or datetime.now(timezone.utc)
    out: dict[str, Any] = {"status": "swept", "delegate": delegate, "minutes": minutes, "mode": scope_["mode"]}
    active = delegate and scope_["mode"] == "auto"
    if not dry_run and not active:
        out.update(considered=[], due=0, message="the delegation is off: nothing is swept" if not delegate else
                   f"the stand-in's mode is {scope_['mode']}, not auto: nothing is swept")
        return out
    rows: list[dict[str, Any]] = []
    considered: list[dict[str, Any]] = []
    more = 0
    for run in assign.stopped_runs(layer):
        try:
            state = state_module.load(layer.layer_dir, run)
        except Exception:  # noqa: BLE001 — a state that cannot be read is not swept
            continue
        if dry_run:
            rows.append(_dry_row(layer, state, scope_, minutes, now))
            continue
        if due(layer, state, minutes, now):
            continue
        if len(considered) >= max(0, int(limit)):
            more += 1
            continue
        result = standin.consider(layer, {"run": run, "sweep": True}, via=via)
        considered.append({"run": run, "status": result["status"], "action": result.get("action") or "",
                           "reason": str(result.get("reason") or "")[:300]})
    if dry_run:
        out.update(dry_run=True, rows=rows)
    else:
        out.update(considered=considered, due=more)
    return out


def dry_lines(result: Mapping[str, Any]) -> list[str]:
    """The text of `standin.py sweep --dry-run`: one line per row."""
    head = (f"delegation: {'on' if result.get('delegate') else 'off'} (sweep every {result.get('minutes')} min, "
            f"mode {result.get('mode')})")
    rows = [f"{row['run']}  {row['age_minutes'] if row['age_minutes'] is not None else '?'} min  {row['would']}"
            + (f"  [{row['tier']} {row['model']}]" if row.get("model") else f"  [{row['tier']}]")
            for row in result.get("rows") or []]
    return [head, *(rows or ["nothing waits"])]
