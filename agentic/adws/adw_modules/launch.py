"""The one way to start work in a layer from outside it: the dashboard's "Start work" panel (through
`adws/dispatch.py --start`) and `al run LAYER /NAME …` both call `start()`.

A start names a target: a workflow the compiled layer declares, or one command or hop of it (a
*single-command run*: one `run` step of that command in the layer's normal environment, recorded
like any run and never shipping; see single_command_adw). `start()`:

  1. checks the request key, the target against the compiled layer, the class and the tier overrides;
  2. returns the run of a request key it has seen before instead of starting a second one;
  3. asks for a confirmation when the same request started less than DUPLICATE_SECONDS ago, or when
     the workflow ships (merges or deploys) without a person, and refuses a request that has a run
     already (request_guard: the same target and request.md text, found by a scan of agents/*/state.json)
     unless `again`: a fresh start is refused while any run of the request exists (it names the newest
     attempt to start again instead); a start-again (`replaces`) only of the newest attempt, and only
     while no other run of the request is open (running, waiting, handed-over) or landed;
  4. refuses when the layer's day limit or usage threshold is reached;
  5. optionally logs the request as a forge issue: "trigger" leaves the start to the layer's own
     issue trigger, "start" opens the issue with a claim marker so no trigger starts it again;
  6. reserves the run id, writes the prompt to agents/<id>/request.md (never onto a command line),
     records the request key in agents/starts.json and launches the layer's own script.

agents/starts.json: {"version": 1, "starts": {REQUEST_KEY: {run_id, target, prompt_sha, at, issue, by:
cli | dashboard | assign | decider | batch (BYS), who (the person or actor, at most 80 characters), via
(which action, e.g. "al run", "start", "start-again", "assign give --by decider"), again: true only
when the request guard was overridden}}}; entries older than LEDGER_DAYS are dropped.

A start may name the run it starts again (`replaces`, "Start again" on the dashboard, `al run
--replaces`): that run must exist and be the newest attempt of its request, neither open nor landed,
a recent duplicate of it needs no confirmation, and the new run
records `replaces` (in its skeleton state and through the runner's --replaces), so the old run reads
as replaced by the new one.

Steps 1-6 hold agents/.starts.lock, so two starts with one key (a double click, a retried request)
start one run. The launched process is detached (its own session) unless the caller attaches.

The run controls the dashboard uses too (`adws/dispatch.py --resume ID [--answer]` / `--stop ID`):
`resume()` continues a waiting, failed or handed-over run (detached, exactly as `start()` launches),
optionally with a person's answer to a waiting run in agents/<id>/answer.md (ADW_ANSWER_FILE of its
script steps); `stop()` sends SIGTERM to a running run's process group on this host, and the runner
ends it `failed`, "stopped by a person" (runner._on_term).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import signal
import socket
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Iterable

from . import budget, inputs, integrate, ir, models, registry, slots, state as state_module
from . import testing as testing_module
from .agents import CLASSES
from .errors import LayerError

DUPLICATE_SECONDS = 300            # the same target and prompt again within this window asks first
LEDGER_DAYS = 2                    # request keys are remembered this long
KEY_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
RUN_ID_RE = re.compile(r"^[0-9a-f]{8}$")
LEDGER = Path("agents") / "starts.json"
LEDGER_LOCK = Path("agents") / ".starts.lock"
REQUEST_FILE = "request.md"
LAUNCH_LOG = "launch.log"
COMMAND_PREFIX = "command:"
SLASH_RE = re.compile(r"^\s*/(\S+)(?:\s+(.*))?$", re.DOTALL)   # /NAME, then the prompt
ISSUE_MODES = ("none", "start", "trigger")
DECIDER_MODES = ("off", "suggest", "auto")   # decide.MODES: the stand-in's mode for one run (--decider)
TITLE_CHARS = 80
EXIT = {"started": 0, "issue-created": 0, "error": 1, "invalid": 2, "refused": 3, "duplicate": 3,
        "confirm-duplicate": 4, "confirm-ships": 4, "resumed": 0, "stopping": 0}
BYS = ("cli", "dashboard", "assign", "decider", "batch")   # who starts: the ledger's `by`
OPEN = ("running", "waiting", "handed-over")               # a run of a request that is still under way
WHO_CHARS = 80
RUN_ID_RE = re.compile(r"^[0-9a-fA-F]{8}$")
ANSWER_FILE = "answer.md"          # steps.ANSWER_FILE: a person's answer to a waiting run
MAX_ANSWER = 8 * 1024              # bytes of UTF-8
RESUMABLE = ("waiting", "failed", "handed-over")


@dataclass(frozen=True)
class Target:
    kind: str          # workflow | command
    name: str
    prompt: str = ""

    @property
    def label(self) -> str:
        return f"{self.kind} {self.name}"

    @property
    def adw(self) -> str:
        """The ADW the run records: the workflow, or command:NAME for a single-command run."""
        return self.name if self.kind == "workflow" else COMMAND_PREFIX + self.name


# ---------------------------------------------------------------- what can be started

def layer_registry(layer: Any) -> dict[str, Any]:
    """What this layer can run (registry.build): its workflows, the kit's, its commands."""
    return registry.build(layer.ir, getattr(layer, "layer_dir", None))


def catalog_names(layer: Any) -> tuple[list[str], list[str]]:
    """(workflow names, command and hop names) of the compiled layer, in declaration order."""
    reg = layer_registry(layer)
    return [e["name"] for e in registry.declared(reg)], [e["name"] for e in registry.commands(reg)]


def _kit_names(reg: dict[str, Any]) -> list[str]:
    return [f"{e['name']} (kit)" for e in registry.kit(reg)]


def resolve_target(layer: Any, text: str, kind: str | None = None) -> Target:
    """`/NAME rest…` → the workflow NAME when the layer declares one, else its command or hop NAME;
    `/command:NAME rest…` is always the command. `kind` (workflow | command) forces one of the two.
    A kit workflow (integrate, a promotion, improve, the decider) is not started here: the error
    says which command starts it."""
    match = SLASH_RE.match(text or "")
    if not match:
        raise LayerError("start with /NAME (a workflow, command or hop of the layer), e.g. /plan-chore tidy the readme")
    head, rest = match.group(1), (match.group(2) or "").strip()
    reg = layer_registry(layer)
    workflows = [e["name"] for e in registry.declared(reg)]
    commands = [e["name"] for e in registry.commands(reg)]
    forced = head.startswith(COMMAND_PREFIX)
    if forced:
        head, kind = head[len(COMMAND_PREFIX):], "command"
    if kind not in (None, "workflow", "command"):
        raise LayerError(f"unknown kind {kind!r}: workflow or command")
    if kind in (None, "workflow") and head in workflows:
        return Target("workflow", head, rest)
    if kind in (None, "command") and head in commands:
        return Target("command", head, rest)
    answer = "" if forced else registry.start_answer(reg, head)
    if answer:
        raise LayerError(answer)
    known = ", ".join(registry.known_names(reg)) or "(none)"
    what = {"workflow": "workflow", "command": "command or hop"}.get(kind or "", "workflow or command")
    raise LayerError(f"no {what} named {head or '(empty)'}; known: {known}")


def single_command_adw(layer: Any, name: str) -> dict[str, Any]:
    """The ADW of a single-command run of `name`: one `run` step of that command or hop with the
    prompt, in the environment, agent and review option of the layer's first workflow (the default
    dispatch.py uses as well). It has no review and no ship step, so it can never ship."""
    layer.command(name)   # LayerError when the layer has no such command or hop
    adws = [a for a in layer.ir.get("adws") or [] if isinstance(a, dict)]
    if not adws:
        raise LayerError("the layer declares no workflow, so there is no environment to run a single command in")
    synthetic = COMMAND_PREFIX + name
    if any(a.get("name") == synthetic for a in adws):
        raise LayerError(f"the layer declares a workflow named {synthetic}; rename it to start /{name} as one command")
    first = adws[0]
    declared = {str(o.get("id")) for o in layer.ir.get("promptInputs") or [] if isinstance(o, dict)}
    return {"name": synthetic, "description": f"single command /{name}", "agent": first.get("agent"),
            "review": first.get("review"), "environment": list(first.get("environment") or []),
            "input": [i for i in ["cli"] if i in declared], "classes": [], "trigger": [], "changes": "codebase",
            "steps": [{"kind": "run", "name": name, "command": name, "args": ["$prompt"], "modelSet": "inherit",
                       "agent": "", "retries": 0, "when": "always"}]}


def run_command(layer_dir: Path, name: str, argv: list[str] | None = None) -> int:
    """Run one command in the foreground as a recorded run (what a detached single-command start executes)."""
    from . import runner  # the runner imports most of the runtime; only a run needs it

    layer = ir.load(Path(layer_dir))
    definition = single_command_adw(layer, name)
    return runner.main(adw=definition["name"], layer_dir=Path(layer_dir), argv=list(argv or []), definition=definition)


def ships_unattended(layer: Any, adw: dict[str, Any]) -> str:
    """"merge" / "deploy" when the workflow ships without a person (an auto review and a ship step), else ""."""
    if not any(isinstance(s, dict) and s.get("kind") == "ship" for s in adw.get("steps") or []):
        return ""
    try:
        review = layer.option("reviews", adw.get("review"))
    except LayerError:
        return ""
    if review.get("kind") == "auto" and review.get("ship") in ("merge", "deploy"):
        return str(review["ship"])
    return ""


def trigger_started(layer: Any, adw: dict[str, Any]) -> bool:
    """True when a cron or webhook trigger of the layer starts this workflow."""
    kinds = {str(t.get("id")): str(t.get("kind")) for t in layer.ir.get("triggers") or [] if isinstance(t, dict)}
    return any(kinds.get(str(t)) in ("cron", "webhook") for t in adw.get("trigger") or [])


# ---------------------------------------------------------------- the request-key ledger

def _ledger_lock(layer: Any):
    return slots.file_lock(Path(layer.layer_dir) / LEDGER_LOCK)


def _load_ledger(layer: Any) -> dict[str, dict[str, Any]]:
    try:
        data = json.loads((Path(layer.layer_dir) / LEDGER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    starts = data.get("starts") if isinstance(data, dict) else None
    return {str(k): v for k, v in (starts or {}).items() if isinstance(v, dict)}


def _save_ledger(layer: Any, starts: dict[str, dict[str, Any]], now: float | None = None) -> None:
    now = time.time() if now is None else now
    keep = {k: v for k, v in starts.items() if now - float(v.get("at") or 0) < LEDGER_DAYS * 86400}
    path = Path(layer.layer_dir) / LEDGER
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False, prefix=".starts.") as handle:
        json.dump({"version": 1, "starts": keep}, handle, indent=2, sort_keys=True)
        handle.write("\n")
    os.replace(handle.name, path)


def prompt_sha(prompt: str) -> str:
    return hashlib.sha256(prompt.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- the request guard

def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def request_text(layer_dir: Path, run_id: str, state: Any) -> str:
    """The request a run was started with: agents/<id>/request.md, else the state's prompt (both
    stripped). request.md is the original; state.prompt can carry an appended "## Given to an agent"
    or "## Decision" section. `state` is the state.json dict or an ADWState."""
    try:
        text = (state_module.run_dir(layer_dir, run_id) / REQUEST_FILE).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        text = ""
    if text:
        return text
    prompt = state.get("prompt") if isinstance(state, dict) else getattr(state, "prompt", "")
    return str(prompt or "").strip()


def request_runs(layer: Any, adw: str, digest: str) -> list[dict[str, Any]]:
    """Every run of the layer with this ADW (Target.adw) and request (prompt_sha of request_text), as
    {run_id, status, started, replaces, settled_as, settled_by}, sorted by started, then run id. A
    scan of agents/*/state.json, not the ledger: the ledger forgets after LEDGER_DAYS and never sees
    a trigger-started run. Runs whose state cannot be read are skipped. A run whose state says
    running but whose process is gone reads as `died`."""
    layer_dir = Path(layer.layer_dir)
    found: list[dict[str, Any]] = []
    for path in sorted((layer_dir / "agents").glob("*/state.json")):
        run_id = path.parent.name
        state = _read_json(path)
        if not isinstance(state, dict) or str(state.get("adw") or "") != adw:
            continue
        if prompt_sha(request_text(layer_dir, run_id, state)) != digest:
            continue
        found.append(_run_item(layer_dir, run_id, state))
    return sorted(found, key=lambda r: (r["started"], r["run_id"]))


def _run_item(layer_dir: Path, run_id: str, state: dict[str, Any]) -> dict[str, Any]:
    settlement = _read_json(state_module.run_dir(layer_dir, run_id) / "settlement.json")
    settlement = settlement if isinstance(settlement, dict) else {}
    status = str(state.get("status") or "")
    if status == "running" and not integrate.is_running(SimpleNamespace(layer_dir=layer_dir), run_id):
        status = "died"
    return {"run_id": run_id, "status": status, "started": str(state.get("started") or ""),
            "replaces": str(state.get("replaces") or ""), "settled_as": str(settlement.get("as") or ""),
            "settled_by": str(settlement.get("by") or "")}


def _standing(item: dict[str, Any]) -> str:
    """landed | open | superseded | abandoned | failed (or the status itself) of a request_runs item."""
    settled = item.get("settled_as") or ""
    if settled in ("landed", "shipped") or item.get("status") == "passed":
        return "landed"
    if settled:
        return settled
    if item.get("status") in OPEN:
        return "open"
    if item.get("status") in ("failed", "died", "lost"):
        return "failed"
    return str(item.get("status") or "")


def _describe(item: dict[str, Any]) -> str:
    """`run a0000001 (handed-over, settled landed by abc1234)`."""
    words = str(item.get("status") or "unknown")
    if item.get("settled_as"):
        words += f", settled {item['settled_as']}" + (f" by {item['settled_by']}" if item.get("settled_by") else "")
    return f"run {item['run_id']} ({words})"


def request_guard(layer: Any, target_adw: str, digest: str, replaces: str = "") -> dict[str, Any] | None:
    """None when a start of this request may go on, else {"previous", "newest", "message"}. A run of
    the request (other than `replaces`) that is open or landed refuses; a start-again (`replaces`) of
    a run that is not the newest attempt refuses; a fresh start (no `replaces`) of a request that has
    any run refuses and points at starting its newest attempt again."""
    runs = request_runs(layer, target_adw, digest)
    others = [r for r in runs if r["run_id"] != replaces]
    if not others:
        return None
    newest = max(others, key=lambda r: (r["started"], r["run_id"]))
    held = [r for r in others if _standing(r) in ("open", "landed")]
    if held:
        first = held[0]
        return {"previous": first["run_id"], "newest": newest["run_id"],
                "message": f"the same request has {_describe(first)}"}
    if replaces:
        replaced = next((r for r in runs if r["run_id"] == replaces), None)
        since = replaced["started"] if replaced else ""
        newer = [r for r in others if r["replaces"] == replaces or (since and r["started"] > since)]
        if newer:
            last = max(newer, key=lambda r: (r["started"], r["run_id"]))
            return {"previous": replaces, "newest": last["run_id"],
                    "message": (f"run {replaces} is not the newest attempt of this request: "
                                f"start run {last['run_id']} again instead")}
        return None
    return {"previous": newest["run_id"], "newest": newest["run_id"],
            "message": (f"the same request has {_describe(newest)}: start run {newest['run_id']} again instead "
                        f"(Start again, or `al run … --replaces {newest['run_id']}`)")}


def _clip(text: Any) -> str:
    return "".join(c for c in str(text or "") if c.isprintable())[:WHO_CHARS]


# ---------------------------------------------------------------- start

def _spawn(argv: list[str], **popen: Any) -> subprocess.Popen:
    return subprocess.Popen(argv, **popen)


def issue_title(prompt: str) -> str:
    from . import privacy  # the title is public: attributions, chat references and addresses are dropped

    line = next((x.strip() for x in prompt.splitlines() if x.strip()), "work request")
    return privacy.sanitise_title(line, TITLE_CHARS) or "work request"


def _result(status: str, **fields: Any) -> dict[str, Any]:
    return {"status": status, **fields}


def _check(layer: Any, target: Target, prompt: str, request_key: str, klass: str | None, model_set: str | None,
           model_list: list[str], issue: str, decider: str = "") -> tuple[dict[str, Any], dict[str, Any]]:
    """(the ADW to run, the overrides) or LayerError / ValueError with the reason."""
    if not isinstance(request_key, str) or not KEY_RE.fullmatch(request_key):
        raise ValueError("request key: 8 to 64 letters, digits, - or _")
    reg = layer_registry(layer)
    workflows = [e["name"] for e in registry.declared(reg)]
    commands = [e["name"] for e in registry.commands(reg)]
    if target.kind == "workflow":
        if target.name not in workflows:
            answer = registry.start_answer(reg, target.name)
            if answer:
                raise LayerError(answer)
            raise LayerError(f"no workflow named {target.name}; known: "
                             f"{', '.join([*workflows, *_kit_names(reg)]) or '(none)'}")
        adw = layer.validate_adw(target.name)
    elif target.kind == "command":
        if target.name not in commands:
            raise LayerError(f"no command or hop named {target.name}; known: {', '.join(commands) or '(none)'}")
        adw = single_command_adw(layer, target.name)
    else:
        raise ValueError(f"unknown kind {target.kind!r}: workflow or command")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("a prompt is required")
    if klass is not None and klass not in CLASSES:
        raise ValueError(f"unknown class {klass!r}; one of {', '.join(CLASSES)}")
    if issue not in ISSUE_MODES:
        raise ValueError(f"issue: one of {', '.join(ISSUE_MODES)}")
    if decider and decider not in DECIDER_MODES:
        raise ValueError(f"decider: one of {', '.join(DECIDER_MODES)}")
    if issue != "none" and str((layer.ir.get("forge") or {}).get("kind") or "none") == "none":
        raise ValueError("the layer has no forge (forge none): the request cannot be logged as an issue")
    if issue == "trigger":
        if target.kind != "workflow":
            raise ValueError("a trigger starts workflows only: start a single command now, without an issue")
        if inputs.issue_input_for(layer.ir, target.name) is None or not trigger_started(layer, adw):
            raise ValueError(f"no cron or webhook trigger starts {target.name} from an issue; start it now instead")
    over = models.overrides(model_set, model_list, None)
    for model in over["models"].values():
        models.check_model_id(model)
    models.check_overrides(layer, adw, over)
    return adw, over


def start(layer: Any, target: Target, prompt: str, *, request_key: str, klass: str | None = None,
          model_set: str | None = None, models: Iterable[str] = (), issue: str = "none",
          confirm_duplicate: bool = False, confirm_ships: bool = False, dry_run: bool = False,
          detach: bool = True, spawn: Callable[..., Any] = _spawn, forge: Any = None,
          replaces: str = "", decider: str = "", testing: str | None = None, approvals: Iterable[str] = (),
          approved_by: str = "", on: str | None = None, by: str = "cli", who: str = "", via: str = "",
          again: bool = False, parallel: bool = False) -> dict[str, Any]:
    """Start `target` with `prompt` once per `request_key`; see the module docstring. `models` are
    TIER=MODEL_ID strings; `replaces` is the run this one starts again; `decider` is the stand-in's
    mode for this run (`--decider MODE`), "" for the layer's; `testing` the depth of this run's checks
    (light|standard|heavy or smoke|targeted|full; None = the layer's); `approvals` are decisions a person
    pre-approves for a workflow run (approvals.py), given by `approved_by`. Returns {"status": started | issue-created | confirm-duplicate |
    confirm-ships | duplicate | refused | invalid | error, …}; EXIT maps the status to an exit code. `on` names
    the host of the layer's (placement …) the run executes on; without it the scheduler picks one.
    `by` (BYS), `who` and `via` say who started it and how (recorded in agents/starts.json); `again`
    overrides the request guard (and the DUPLICATE_SECONDS window) and is recorded too. `parallel`
    (`al run --parallel`) lets the run go at once where it would wait after planning for another run
    that changes the same area or hot file (overlap.py); without it the result's `queued` note (and
    `overlap`) says whom the request is expected to wait for."""
    model_list = [str(m) for m in models]
    layer_dir = Path(layer.layer_dir)
    shown = {"kind": target.kind, "name": target.name}
    base = {"layer": layer.name, "target": shown}
    if by not in BYS:
        return _result("invalid", error=f"by: one of {', '.join(BYS)}", **base)
    who, via, again = _clip(who), _clip(via), bool(again)
    actor = {"by": by, "who": who, "via": via, **({"again": True} if again else {})}
    try:
        adw, over = _check(layer, target, prompt, request_key, klass, model_set or None, model_list, issue,
                           str(decider or ""))
        if on is not None:
            hosts = [str(h) for h in (layer.ir.get("placement") or {}).get("hosts") or []]
            if not hosts:
                raise ValueError("--on needs a layer that declares (placement auto #:hosts (…))")
            if on not in hosts:
                raise ValueError(f"{on} is not a host of the layer's (placement …); hosts: {', '.join(hosts)}")
            if issue == "trigger":
                raise ValueError("a trigger starts the run: the scheduler picks its host, --on does not apply")
            if target.kind != "workflow":
                raise ValueError("--on applies to a workflow; a single command runs on the home machine")
    except (LayerError, ValueError) as exc:
        return _result("invalid", error=str(exc), **base)
    if testing is not None and str(testing) not in (*testing_module.LEVELS, *testing_module.DEPTHS):
        return _result("invalid", error=f"testing: one of {', '.join((*testing_module.LEVELS, *testing_module.DEPTHS))}",
                       **base)
    from . import approvals as approvals_module

    try:
        approval_list = [approvals_module.parse(str(item)) for item in approvals]
    except ValueError as exc:
        return _result("invalid", error=f"approve: {exc}", **base)
    if approval_list and target.kind != "workflow":
        return _result("invalid", error="approve: only a workflow run takes approvals", **base)
    replaces = str(replaces or "")
    if replaces and not RUN_ID_RE.fullmatch(replaces):
        return _result("invalid", error="replaces: a run id of 8 hexadecimal characters", **base)
    if replaces and not (state_module.run_dir(layer_dir, replaces) / "state.json").is_file():
        return _result("invalid", error=f"replaces: the layer has no run {replaces}", **base)
    prompt = prompt.strip()
    digest, label = prompt_sha(prompt), f"{target.kind}:{target.name}"
    with _ledger_lock(layer):
        starts = _load_ledger(layer)
        seen = starts.get(request_key)
        if seen:
            status = "started" if seen.get("run_id") else "issue-created"
            return _result(status, run_id=seen.get("run_id") or "", issue=seen.get("issue"), existing=True,
                           queued="", **base)
        now = time.time()
        if not (confirm_duplicate or again):
            recent = [v for v in starts.values() if v.get("target") == label and v.get("prompt_sha") == digest
                      and now - float(v.get("at") or 0) < DUPLICATE_SECONDS
                      and not (replaces and v.get("run_id") == replaces)]   # starting that run again is the point
            if recent:
                last = max(recent, key=lambda v: float(v.get("at") or 0))
                ago = int(now - float(last.get("at") or 0))
                what = f"run {last['run_id']}" if last.get("run_id") else "an issue for the trigger"
                return _result("confirm-duplicate", previous=last.get("run_id") or "", message=(
                    f"the same request to {target.label} started {what} {ago} s ago"), **base)
        if not again:
            refusal = request_guard(layer, target.adw, digest, replaces)
            if refusal:
                return _result("duplicate", previous=refusal["previous"], newest=refusal["newest"],
                               message=refusal["message"], **base)
            if replaces:
                state = _read_json(state_module.run_dir(layer_dir, replaces) / "state.json")
                own = _run_item(layer_dir, replaces, state if isinstance(state, dict) else {})
                standing = _standing(own)
                if standing in ("open", "landed"):
                    return _result("duplicate", previous=replaces, newest=replaces,
                                   message=f"{_describe(own)} is {standing}: it is not started again", **base)
        ships = ships_unattended(layer, adw) if target.kind == "workflow" else ""
        if ships and not confirm_ships:
            verb = "merges" if ships == "merge" else "deploys"
            return _result("confirm-ships", ships=ships, message=(
                f"{target.name} {verb} without a person when every gate passes"), **base)
        refused = budget.refuse_start(layer, budget.limits(layer, over))
        if refused:
            return _result("refused", message=refused, **base)
        option = inputs.issue_input_for(layer.ir, target.name) if target.kind == "workflow" else None
        client = None
        if issue != "none":
            from . import forge as forge_mod

            client = forge or forge_mod.get_client(layer)
        if issue == "trigger":
            keyword = str(option.get("keyword") or "adw")
            labels = [*(option.get("labels") or []), *([klass] if klass else [])]
            try:
                created = client.create_issue(issue_title(prompt), f"{prompt}\n\n{keyword}: {target.name}", labels)
            except Exception as exc:  # the forge's own failure (ForgeError, HTTP): nothing was started
                return _result("error", error=f"creating the issue failed: {exc}", **base)
            starts[request_key] = {"run_id": "", "target": label, "prompt_sha": digest, "at": now, "issue": created,
                                **actor}
            _save_ledger(layer, starts, now)
            return _result("issue-created", run_id="", issue=created, existing=False, queued="",
                           message="the layer's trigger will start it", **base)
        run_id = state_module.new_adw_id()
        while state_module.run_dir(layer_dir, run_id).exists():
            run_id = state_module.new_adw_id()
        run = state_module.run_dir(layer_dir, run_id)
        run.mkdir(parents=True)
        request = run / REQUEST_FILE
        handle = os.open(request, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(handle, "w", encoding="utf-8") as fh:
            fh.write(prompt + "\n")
        created = None
        if issue == "start":
            try:
                created = client.create_issue(issue_title(prompt), f"{prompt}\n\n{inputs.claim_marker(run_id)}",
                                              [klass] if klass else [])
            except Exception as exc:  # nothing starts without the issue the person asked for
                request.unlink(missing_ok=True)
                run.rmdir()
                return _result("error", error=f"creating the issue failed: {exc}", **base)
        starts[request_key] = {"run_id": run_id, "target": label, "prompt_sha": digest, "at": now, "issue": created,
                                **actor}
        _save_ledger(layer, starts, now)
        # what a reader sees until the run writes its own state: running, without a process to
        # check, so a launch that never comes up shows as died (and launch.log says why)
        skeleton = state_module.ADWState(adw_id=run_id, adw=target.adw, prompt=prompt, source="cli",
                                         dry_run=dry_run, definition=adw if target.kind == "command" else {},
                                         replaces=replaces)
        skeleton.host, skeleton.heartbeat = "", state_module.now()
        skeleton.save(layer_dir)
    if target.kind == "workflow":
        source = f"{option['id']}:{created['number']}" if option and created and created.get("number") else None
        argv = inputs.adw_argv(layer_dir, target.name, source) + ["--adw-id", run_id]
        if source is None:
            argv += ["--prompt-file", str(request)]
    else:
        argv = ["uv", "run", "--quiet", str(layer_dir / "adws" / "dispatch.py"), "--command", target.name,
                "--adw-id", run_id, "--prompt-file", str(request)]
    argv += ["--class", klass] if klass else []
    argv += ["--model-set", model_set] if model_set else []
    argv += ["--testing", str(testing)] if testing else []
    for item in model_list:
        argv += ["--model", item]
    argv += ["--dry-run"] if dry_run else []
    argv += ["--replaces", replaces] if replaces else []
    argv += ["--decider", str(decider)] if decider else []
    for item in approval_list:
        argv += ["--approve", item]
    argv += ["--approved-by", str(approved_by)] if approval_list and approved_by else []
    argv += ["--on", on] if on is not None else []
    argv += ["--parallel"] if parallel else []
    limits = slots.limits(layer)
    # only a run that stays on this machine waits for one of its run slots
    stays = (target.kind != "workflow" or
             (on == "home" if on is not None else not isinstance(layer.ir.get("placement"), dict)))
    queued = (f"all {max(1, limits['runs'])} run slots are in use; it waits up to {limits['wait']} s"
              if stays and slots.free_slots(layer, "runs") == 0 else "")
    from . import overlap

    waits = "" if parallel or target.kind != "workflow" else overlap.start_note(layer, prompt)
    queued = "; ".join(part for part in (queued, waits) if part)
    result = _result("started", run_id=run_id, issue=created, queued=queued, existing=False, overlap=waits, **base)
    if detach:
        with (run / LAUNCH_LOG).open("ab") as log:
            try:
                spawn(argv, cwd=str(layer_dir), stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                      start_new_session=True)
            except OSError as exc:
                log.write(f"could not start {argv[0]}: {exc}\n".encode("utf-8"))
                return _result("error", error=f"could not start {argv[0]}: {exc}", run_id=run_id, **base)
        return result
    try:
        process = spawn(argv, cwd=str(layer_dir))
    except OSError as exc:
        return _result("error", error=f"could not start {argv[0]}: {exc}", run_id=run_id, **base)
    while True:
        try:
            result["exit"] = int(process.wait())
            return result
        except KeyboardInterrupt:   # the run shares the terminal and got the interrupt too: wait for it to end
            continue


# ---------------------------------------------------------------- run controls

def _alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True   # someone else's process with that pid: alive, and not ours to signal
    return True


def _load_run(layer: Any, run_id: str) -> tuple[Any, str]:
    """(the run's state, "") or (None, why not)."""
    if not isinstance(run_id, str) or not RUN_ID_RE.fullmatch(run_id):
        return None, "a run id is 8 hexadecimal characters"
    if not (state_module.run_dir(layer.layer_dir, run_id) / "state.json").is_file():
        return None, f"no run {run_id} in this layer"
    try:
        return state_module.load(layer.layer_dir, run_id), ""
    except LayerError as exc:
        return None, str(exc)


def resume_argv(layer_dir: Path, state: Any) -> list[str]:
    """How a run continues: its workflow's script, `dispatch.py --command NAME` for a single-command
    run, or `promote.py run FROM TO` for a promotion run; always `--resume --adw-id ID`."""
    promotion = (state.definition or {}).get("promotion")
    if isinstance(promotion, dict) and promotion.get("from"):
        argv = ["uv", "run", "--quiet", str(Path(layer_dir) / "adws" / "promote.py"), "run",
                str(promotion["from"]), str(promotion.get("to") or "")]
    elif str(state.adw).startswith(COMMAND_PREFIX):
        argv = ["uv", "run", "--quiet", str(Path(layer_dir) / "adws" / "dispatch.py"), "--command",
                str(state.adw)[len(COMMAND_PREFIX):]]
    else:
        argv = inputs.adw_argv(Path(layer_dir), str(state.adw), None)
    return argv + ["--resume", "--adw-id", state.adw_id]


def _write_answer(path: Path, answer: str) -> None:
    """agents/<id>/answer.md, readable by its owner only, replaced atomically."""
    temporary = path.with_name(f".{path.name}.{os.getpid()}")
    handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(handle, "w", encoding="utf-8") as fh:
        fh.write(answer.rstrip("\n") + "\n")
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)


def resume(layer: Any, run_id: str, answer: str | None = None, spawn: Callable[..., Any] = _spawn) -> dict[str, Any]:
    """Continue run `run_id` (waiting, failed or handed-over, and no process of it alive) detached, as
    start() launches; with `answer` (a waiting run only, at most MAX_ANSWER bytes) the person's answer
    is written to agents/<id>/answer.md first. → {"status": resumed | invalid | refused | error, …}."""
    base = {"layer": layer.name, "run_id": run_id}
    with _ledger_lock(layer):   # two resumes of one run (a double click) launch it once
        state_module.mark_vanished(layer.layer_dir, run_id)   # a run whose process vanished resumes as failed
        state, why = _load_run(layer, run_id)
        if state is None:
            return _result("invalid", error=why, **base)
        held = state_module.run_holder(layer.layer_dir, run_id)
        if held:   # a live process owns the run (its own decide step, a resume under way)
            return _result("refused", error=f"run {run_id} is held by process {held.get('pid')} on "
                                            f"{held.get('host')}; it is left to that process",
                           holder_pid=held.get("pid"), **base)
        here = state.host in ("", socket.gethostname())
        if state.status == "running" or (here and state.status in RESUMABLE and _alive(int(state.pid or 0))):
            return _result("refused", error=f"run {run_id} is running", **base)
        if state.status not in RESUMABLE:
            return _result("invalid", error=f"run {run_id} is {state.status}; only a waiting, failed or "
                                            "handed-over run can be resumed", **base)
        run = state_module.run_dir(layer.layer_dir, run_id)
        if answer is not None:
            if state.status != "waiting":
                return _result("invalid", error=f"run {run_id} is {state.status}; only a waiting run takes an answer",
                               **base)
            if not isinstance(answer, str) or not answer.strip():
                return _result("invalid", error="the answer is empty", **base)
            if len(answer.encode("utf-8")) > MAX_ANSWER:
                return _result("invalid", error=f"the answer is over {MAX_ANSWER} bytes", **base)
            _write_answer(run / ANSWER_FILE, answer)
        argv = resume_argv(Path(layer.layer_dir), state)
        with (run / LAUNCH_LOG).open("ab") as log:
            try:
                process = spawn(argv, cwd=str(layer.layer_dir), stdin=subprocess.DEVNULL, stdout=log,
                                stderr=subprocess.STDOUT, start_new_session=True)
            except OSError as exc:
                log.write(f"could not start {argv[0]}: {exc}\n".encode("utf-8"))
                return _result("error", error=f"could not start {argv[0]}: {exc}", **base)
        # until the resumed run writes its own state: running, owned by the launched process, so a
        # second resume is refused and a reader sees it started (a launch that never comes up shows
        # as died, and launch.log says why)
        state.status, state.ended = "running", ""
        state.pid, state.host, state.heartbeat = int(getattr(process, "pid", 0) or 0), socket.gethostname(), \
            state_module.now()
        state.save(layer.layer_dir)
    return _result("resumed", answered=answer is not None, **base)


def stop(layer: Any, run_id: str) -> dict[str, Any]:
    """SIGTERM to the process group of run `run_id` when it is running on this host and its process is
    alive; the runner ends it `failed`, "stopped by a person". → {"status": stopping | invalid, …}."""
    base = {"layer": layer.name, "run_id": run_id}
    state, why = _load_run(layer, run_id)
    if state is None:
        return _result("invalid", error=why, **base)
    pid = int(state.pid or 0)
    if state.status != "running" or state.host != socket.gethostname() or not _alive(pid):
        return _result("invalid", error="not running here", **base)
    try:
        group = os.getpgid(pid)
        if group == os.getpgrp():   # never this process's own group (a run attached to our terminal)
            os.kill(pid, signal.SIGTERM)
        else:
            os.killpg(group, signal.SIGTERM)
    except (ProcessLookupError, PermissionError) as exc:
        return _result("invalid", error=f"not running here ({exc.strerror or exc})", **base)
    return _result("stopping", pid=pid, **base)
