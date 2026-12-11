"""Runs that change the same area or hot file of a layer run one after another (step `overlap`).

Several runs that change one large file conflict when the second delivers; the resolve round and the
checks that run again cost more than the parallel start saved. So a run whose plan names a declared
area or hot file that another live run has claimed waits after planning, before build, and builds on
the target branch the other run delivered into.

The layer declares its areas and hot files in the committed layer file `templates/areas.json` (layer
source, like templates/integrate.json; `al gen` never writes it):

    {"version": 1, "serialize": true, "areas": {"dashboard": ["kit/dashboard/**"]}, "hot": ["tools/al"]}

`serialize` (default true) switches the waiting on or off; an area is a name ([a-z][a-z0-9-]*) and its
path patterns (`dir/**`: the folder and everything under it; a plain path: that file or folder; else
an fnmatch glob); `hot` lists single paths or patterns. Without the file nothing is declared and every
run starts and runs as before. A broken file never stops or delays a run: it is named once and the run
runs as without it.

What a run records in state.json (`overlap`; left out while empty):

    {estimate: {areas, hot, paths}       what the request text names (at start)
     areas: [NAME], hot: [PATH], paths   what the plan names (after planning; at most MAX_PATHS paths)
     queued: ISO                         when it asked for its turn
     waiting: {for: RUN, reason, since: ISO, text}   while it waits ("waiting for RUN (same area: NAME)")
     waited: [{for, reason, seconds}]    whom it waited for, and how long
     claimed: ISO                        since when it changes its areas (it blocks later runs)
     override: {who, via: start | al overlap, at}    --parallel, or `al overlap LAYER RUN --go`
     refresh: {branch, behind, head, merged, note}}  the target brought in before build (freshen.refresh_base)

Who waits for whom: a live run (state says running and its process holds agents/<id>/run.lock) that
has claimed a shared area or hot file blocks, oldest claim first; then a live run that asked earlier
(`queued`; equal stamps: the smaller run id) and shares something. A run still planning never blocks.
Every decision is taken under agents/.overlap.lock, so two runs never both claim and no two waiters
block each other. A waiting run gives its `runs` slot back (slots.released) and takes one again after.

Events: `overlap.wait` {for, reason, areas, hot} each time the run starts waiting for another run;
`overlap.go` {waited, runs, override, merged, behind} when it continues. The override file
agents/<id>/overlap-go.json ({who, via, at}) lets a waiting run go at its next look.
"""
from __future__ import annotations

import argparse
import copy
import fnmatch
import json
import os
import re
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import events, slots, state as state_module
from .errors import LayerError

SETTINGS_FILE = Path("templates") / "areas.json"
SETTINGS_SHOWN = SETTINGS_FILE.as_posix()
DEFAULTS: dict[str, Any] = {"version": 1, "serialize": True, "areas": {}, "hot": []}
LOCK_FILE = Path("agents") / ".overlap.lock"
GO_FILE = "overlap-go.json"     # in agents/<id>/
POLL_SECONDS = 2.0
MAX_PATHS = 50
WHO_MAX = 80
STEP = "overlap"

AREA_NAME = re.compile(r"[a-z][a-z0-9-]{0,39}")
RUN_ID = re.compile(r"[0-9a-f]{8}")
_TOKEN = re.compile(r"`[^`\n]+`|\S+")
_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:")
_EXTENSION = re.compile(r"\.[A-Za-z0-9]{1,8}$")
_EDGES = "`'\"()[]{}<>*"
_TRAILING = ".,:;)"


# ---------------------------------------------------------------- settings

def _error(what: str) -> LayerError:
    return LayerError(f"{SETTINGS_SHOWN}: {what}; fix it or remove it")


def check_settings(data: Any) -> dict[str, Any]:
    """The settings of a parsed file, defaults filled in; LayerError naming the file otherwise."""
    if not isinstance(data, dict):
        raise _error("expected a JSON object")
    unknown = sorted(set(data) - set(DEFAULTS))
    if unknown:
        raise _error(f"unknown key {', '.join(unknown)} (known: {', '.join(DEFAULTS)})")
    out = copy.deepcopy(DEFAULTS)
    out.update(copy.deepcopy(data))
    if out["version"] != 1 or isinstance(out["version"], bool):
        raise _error(f'"version" must be 1, got {out["version"]!r}')
    if not isinstance(out["serialize"], bool):
        raise _error(f'"serialize" must be true or false, got {out["serialize"]!r}')
    areas = out["areas"]
    if not isinstance(areas, dict):
        raise _error('"areas" must be an object {"NAME": ["PATTERN", …]}')
    for name, patterns in areas.items():
        if not AREA_NAME.fullmatch(str(name)):
            raise _error(f"area name {name!r} must match [a-z][a-z0-9-]* (at most 40 characters)")
        if (not isinstance(patterns, list) or not patterns
                or not all(isinstance(item, str) and item.strip() for item in patterns)):
            raise _error(f'area "{name}" must be a list of non-empty path patterns')
    hot = out["hot"]
    if not isinstance(hot, list) or not all(isinstance(item, str) and item.strip() for item in hot):
        raise _error('"hot" must be a list of non-empty path patterns')
    return out


def settings(layer_dir: Path) -> dict[str, Any]:
    """templates/areas.json of the layer; the defaults when there is none. A broken file raises
    LayerError naming it."""
    path = Path(layer_dir) / SETTINGS_FILE
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return copy.deepcopy(DEFAULTS)
    except OSError as exc:
        raise _error(f"cannot read it ({exc.strerror})") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise _error(f"not JSON ({exc.msg})") from exc
    return check_settings(data)


def usable(layer_dir: Path) -> tuple[dict[str, Any], str]:
    """(settings, "") or, for a broken file, (the defaults, the problem): a run then runs as without it."""
    try:
        return settings(layer_dir), ""
    except LayerError as exc:
        return copy.deepcopy(DEFAULTS), str(exc)


def _declares(data: dict[str, Any]) -> bool:
    return bool(data.get("areas") or data.get("hot"))


# ---------------------------------------------------------------- paths, areas and hot files

def matches(path: str, pattern: str) -> bool:
    """`dir/**`: dir itself or anything under it; a plain path: itself or anything under it; else a glob."""
    path = path.strip().removeprefix("./").strip("/")
    pattern = pattern.strip().removeprefix("./")
    if pattern.endswith("/**"):
        prefix = pattern[:-3].strip("/")
        return path == prefix or path.startswith(prefix + "/")
    if not any(char in pattern for char in "*?["):
        plain = pattern.strip("/")
        return path == plain or path.startswith(plain + "/")
    return fnmatch.fnmatchcase(path, pattern)


def _clean(token: str) -> str:
    previous = None
    while previous != token:
        previous = token
        token = token.strip(_EDGES).rstrip(_TRAILING)
    return token


def named_paths(text: str) -> list[str]:
    """The path-like tokens of a markdown text, in order, without duplicates, at most MAX_PATHS."""
    found: list[str] = []
    for match in _TOKEN.finditer(str(text or "")):
        token = _clean(match.group(0))
        if (not token or any(char.isspace() for char in token) or token[0] in "-/~"
                or _SCHEME.match(token) or ".." in token.split("/")):
            continue
        if "/" not in token and not _EXTENSION.search(token):
            continue
        token = token.removeprefix("./")
        if token and token not in found:
            found.append(token)
            if len(found) >= MAX_PATHS:
                break
    return found


def keys(data: dict[str, Any], paths: list[str]) -> dict[str, Any]:
    """{areas: names of the areas any path falls in, hot: hot patterns any path matches, paths: those paths}."""
    areas = sorted(name for name, patterns in (data.get("areas") or {}).items()
                   if any(matches(path, pattern) for path in paths for pattern in patterns))
    hot = sorted(pattern for pattern in data.get("hot") or [] if any(matches(path, pattern) for path in paths))
    patterns = [p for name in areas for p in data["areas"][name]] + hot
    return {"areas": areas, "hot": hot,
            "paths": [path for path in paths if any(matches(path, pattern) for pattern in patterns)]}


def of_plan(layer: Any, state: Any) -> dict[str, Any]:
    from . import proofplan

    return keys(usable(layer.layer_dir)[0], named_paths(proofplan.plan_text(state, layer)))


def of_request(layer_dir: Path, prompt: str) -> dict[str, Any]:
    return keys(usable(layer_dir)[0], named_paths(prompt))


def _has_keys(record: dict[str, Any]) -> bool:
    return bool(record.get("areas") or record.get("hot"))


def reason(mine: dict[str, Any], theirs: dict[str, Any]) -> str:
    areas = sorted(set(mine.get("areas") or []) & set(theirs.get("areas") or []))
    if areas:
        return f"same area: {areas[0]}"
    hot = sorted(set(mine.get("hot") or []) & set(theirs.get("hot") or []))
    return f"same hot file: {hot[0]}" if hot else ""


def wait_text(run_id: str, why: str) -> str:
    return f"waiting for {run_id} ({why})"


def _what(record: dict[str, Any]) -> str:
    """`area storefront, hot file shop/static/app.js`."""
    parts = []
    if record.get("areas"):
        parts.append(f"area{'s' if len(record['areas']) > 1 else ''} {', '.join(record['areas'])}")
    if record.get("hot"):
        parts.append(f"hot file{'s' if len(record['hot']) > 1 else ''} {', '.join(record['hot'])}")
    return ", ".join(parts)


# ---------------------------------------------------------------- who blocks whom

def live_runs(layer_dir: Path, but: str) -> list[dict[str, Any]]:
    """The other runs that are running, have an overlap record and whose process holds run.lock."""
    out: list[dict[str, Any]] = []
    try:
        paths = sorted((Path(layer_dir) / "agents").glob("*/state.json"))
    except OSError:
        return out
    for path in paths:
        run_id = path.parent.name
        if run_id == but or not RUN_ID.fullmatch(run_id):
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or data.get("status") != "running" or not isinstance(data.get("overlap"), dict):
            continue
        try:
            if state_module.run_holder(Path(layer_dir), run_id) is None:
                continue
        except OSError:
            continue
        out.append({"id": run_id, "overlap": data["overlap"]})
    return out


def blockers(layer_dir: Path, run_id: str, mine: dict[str, Any], queued: str) -> list[dict[str, Any]]:
    """The live runs this one waits for, in order: claimed runs that share an area or hot file (oldest
    claim first), then runs that asked earlier (`queued`, ties: the smaller id) and share one."""
    claimed: list[tuple[str, str, str]] = []
    earlier: list[tuple[str, str, str]] = []
    for run in live_runs(layer_dir, run_id):
        record = run["overlap"]
        why = reason(mine, record)
        if not why:
            continue
        if record.get("claimed"):
            claimed.append((str(record["claimed"]), run["id"], why))
        elif queued and record.get("queued") and (str(record["queued"]), run["id"]) < (queued, run_id):
            earlier.append((str(record["queued"]), run["id"], why))
    return [{"id": other, "reason": why} for _, other, why in sorted(claimed) + sorted(earlier)]


# ---------------------------------------------------------------- at start

def at_start(layer: Any, state: Any) -> None:
    """The estimate from the request, once when a run starts; says when the run is expected to wait."""
    data, problem = usable(layer.layer_dir)
    if problem:
        print(f"[adw {state.adw_id}] overlap: {problem}: runs are not put in a row", flush=True)
        return
    if not data["serialize"] or not _declares(data):
        return
    estimate = keys(data, named_paths(state.prompt))
    if not _has_keys(estimate):
        return
    state.overlap["estimate"] = estimate
    state.save(layer.layer_dir)
    found = blockers(Path(layer.layer_dir), state.adw_id, estimate, "")
    if not found:
        return
    other = next((run for run in live_runs(Path(layer.layer_dir), state.adw_id) if run["id"] == found[0]["id"]),
                 None)
    if other is None:
        return   # the blocker has ended since: no wait to announce (the gate after planning decides again)
    areas = sorted(set(estimate["areas"]) & set(other["overlap"].get("areas") or []))
    named = f"area {areas[0]}" if areas else \
        f"hot file {sorted(set(estimate['hot']) & set(other['overlap'].get('hot') or []))[0]}"
    print(f"[adw {state.adw_id}] overlap: the request names {named}; run {found[0]['id']} is changing it: "
          "this run will wait after planning", flush=True)


def start_note(layer: Any, prompt: str) -> str:
    """For launch.start, before the run exists: whom the request is expected to wait for, or ""."""
    try:
        data, problem = usable(layer.layer_dir)
        if problem or not data["serialize"] or not _declares(data):
            return ""
        estimate = keys(data, named_paths(prompt))
        if not _has_keys(estimate):
            return ""
        found = blockers(Path(layer.layer_dir), "", estimate, "")
        return f"it will wait after planning for run {found[0]['id']} ({found[0]['reason']})" if found else ""
    except Exception:  # noqa: BLE001 — a note is never worth refusing a start for
        return ""


# ---------------------------------------------------------------- the override

def _go_path(layer_dir: Path, run_id: str) -> Path:
    return state_module.run_dir(Path(layer_dir), run_id) / GO_FILE


def go(layer_dir: Path, run_id: str, who: str, via: str = "al overlap") -> dict[str, Any]:
    """Let run `run_id` go at its next look, whatever it waits for (agents/<id>/overlap-go.json)."""
    if not RUN_ID.fullmatch(str(run_id or "")):
        raise LayerError("a run id is 8 hexadecimal characters")
    if not (state_module.run_dir(Path(layer_dir), run_id) / "state.json").is_file():
        raise LayerError(f"the layer has no run {run_id}")
    record = {"who": str(who or "")[:WHO_MAX], "via": via, "at": state_module.now()}
    path = _go_path(layer_dir, run_id)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".overlap-go.", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as fh:
            json.dump(record, fh)
            fh.write("\n")
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return record


def went(layer_dir: Path, run_id: str) -> dict[str, Any] | None:
    try:
        data = json.loads(_go_path(layer_dir, run_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


# ---------------------------------------------------------------- the decision and the wait

def _seconds_since(stamp: str) -> int:
    try:
        when = datetime.fromisoformat(str(stamp))
    except ValueError:
        return 0
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0, int(round((datetime.now(timezone.utc) - when).total_seconds())))


def _close_waiting(record: dict[str, Any]) -> None:
    waiting = record.pop("waiting", None)
    if isinstance(waiting, dict) and waiting.get("for"):
        record.setdefault("waited", []).append({"for": waiting["for"], "reason": waiting.get("reason", ""),
                                                "seconds": _seconds_since(waiting.get("since", ""))})


def _first_blocker(layer_dir: Path, state: Any) -> dict[str, Any] | None:
    """Under the lock: None when the run may go (and then it has claimed), else whom it waits for."""
    record = state.overlap
    override = went(layer_dir, state.adw_id)
    if override is not None:
        record["override"] = override
    found = [] if record.get("override") else blockers(layer_dir, state.adw_id, record, str(record.get("queued") or ""))
    if found:
        return found[0]
    _close_waiting(record)
    record["claimed"] = state_module.now()
    state.save(layer_dir)
    return None


def gate(layer: Any, state: Any, adw: dict[str, Any], env_stack: Any) -> dict[str, Any] | None:
    """After planning, before build: claim the plan's areas and hot files, or name the run to wait for
    ({id, reason}; the caller runs wait() as the recorded step `overlap`). None when the run goes on."""
    from . import selfrun

    del env_stack
    if selfrun.active() or state.fanout_parent:
        return None
    if any(item.get("kind") in ("integrate", "promote", "batch") for item in adw.get("steps") or []):
        return None
    if state.overlap.get("claimed"):
        return None
    data, problem = usable(layer.layer_dir)
    if problem or not data["serialize"] or not _declares(data):
        return None
    mine = keys(data, named_paths(_plan_text(layer, state)))
    if not _has_keys(mine):
        return None
    layer_dir = Path(layer.layer_dir)
    state.overlap.update(areas=mine["areas"], hot=mine["hot"], paths=mine["paths"][:MAX_PATHS],
                         queued=state_module.now())
    state.save(layer_dir)
    with slots.file_lock(layer_dir / LOCK_FILE):
        return _first_blocker(layer_dir, state)


def _plan_text(layer: Any, state: Any) -> str:
    from . import proofplan

    return proofplan.plan_text(state, layer)


def _refresh_words(refresh: dict[str, Any]) -> str:
    if refresh.get("merged"):
        count = int(refresh.get("behind") or 0)
        return f"base refreshed: {count} commit{'' if count == 1 else 's'} of {refresh.get('branch')}"
    if refresh.get("note"):
        return str(refresh["note"])
    return f"base already up to date with {refresh.get('branch')}"


def wait(layer: Any, state: Any, env_stack: Any) -> dict[str, Any]:
    """The step `overlap`: wait, without a `runs` slot, until no live run blocks this one (or a person
    lets it go), then bring the target branch into the worktree (freshen.refresh_base)."""
    from . import freshen

    layer_dir = Path(layer.layer_dir)
    record = state.overlap
    started = time.monotonic()
    finished = False
    try:
        with slots.released(layer, "runs", f"adw {state.adw_id}"):
            while True:
                with slots.file_lock(layer_dir / LOCK_FILE):
                    found = _first_blocker(layer_dir, state)
                    if found is None:
                        break
                    if (record.get("waiting") or {}).get("for") != found["id"]:
                        _close_waiting(record)
                        text = wait_text(found["id"], found["reason"])
                        record["waiting"] = {"for": found["id"], "reason": found["reason"],
                                             "since": state_module.now(), "text": text}
                        events.say(f"[adw {state.adw_id}] {text}", "overlap.wait",
                                   **{"for": found["id"], "reason": found["reason"],
                                      "areas": record.get("areas") or [], "hot": record.get("hot") or []})
                        state.save(layer_dir)
                time.sleep(POLL_SECONDS)
        _close_waiting(record)
        record["refresh"] = freshen.refresh_base(layer, state, env_stack, STEP)
        state.save(layer_dir)
        seconds = int(round(time.monotonic() - started))
        runs = list(dict.fromkeys(str(item.get("for")) for item in record.get("waited") or []))
        refresh = record["refresh"]
        events.say(f"[adw {state.adw_id}] overlap: waited {seconds} s for {', '.join(runs) or 'nobody'}; "
                   f"{_refresh_words(refresh)}", "overlap.go", waited=seconds, runs=runs,
                   override=bool(record.get("override")), merged=bool(refresh.get("merged")),
                   behind=int(refresh.get("behind") or 0))
        finished = True
        return record
    finally:
        if not finished:   # stopped or failed while waiting: no later run queues behind a run that is gone
            record.pop("waiting", None)
            record.pop("queued", None)
            try:
                state.save(layer_dir)
            except OSError:
                pass


def _duration(seconds: int) -> str:
    return f"{seconds} s" if seconds < 60 else f"{round(seconds / 60)} min"


def summary_line(state: Any) -> str:
    """The run summary's `overlap:` line; "" for a run that touched no declared area or hot file."""
    record = getattr(state, "overlap", None) or {}
    if not _has_keys(record):
        return ""
    parts = [_what(record)]
    override = record.get("override") or {}
    by = f"override by {override.get('who') or '?'}" if override else ""
    waited = record.get("waited") or []
    if waited:
        seconds = sum(int(item.get("seconds") or 0) for item in waited)
        whom = ", ".join(f"{item.get('for')} ({item.get('reason')})" for item in waited)
        parts.append(f"waited {_duration(seconds)} for {whom}" + (f" until the {by}" if by else ""))
        if record.get("refresh"):
            parts.append(_refresh_words(record["refresh"]))
    elif record.get("claimed"):
        parts.append("did not wait" + (f" ({by})" if by else ""))
    elif record.get("waiting"):
        parts.append(str(record["waiting"].get("text") or "waiting"))
    return "; ".join(parts)


# ---------------------------------------------------------------- al overlap

def settings_lines(data: dict[str, Any], problem: str = "") -> list[str]:
    lines = [f"serialize: {'on' if data.get('serialize') else 'off'} ({SETTINGS_SHOWN})"
             + ("" if data.get("serialize") else ": runs that change the same files are not put in a row")]
    areas = data.get("areas") or {}
    lines += [f"area {name}: {', '.join(patterns)}" for name, patterns in areas.items()] or ["areas: none declared"]
    lines.append(f"hot: {', '.join(data['hot'])}" if data.get("hot") else "hot: none declared")
    if problem:
        lines.append(f"problem: {problem}: runs are not put in a row")
    return lines


def _run_line(run: dict[str, Any]) -> str:
    record = run["overlap"]
    if isinstance(record.get("waiting"), dict):
        return f"{run['id']}  {record['waiting'].get('text')}"
    if record.get("claimed") and _has_keys(record):
        return f"{run['id']}  changing {_what(record)}"
    return ""


def main(layer_dir: Path, argv: list[str]) -> int:
    """`show [--json]` (default) or `go RUN [--who NAME]`; exit 0, 2 bad use, 3 not waiting, 4 unknown run."""
    parser = argparse.ArgumentParser(prog="overlap")
    sub = parser.add_subparsers(dest="cmd")
    show = sub.add_parser("show")
    show.add_argument("--json", action="store_true")
    let = sub.add_parser("go")
    let.add_argument("run")
    let.add_argument("--who", default="")
    try:
        args = parser.parse_args(argv or ["show"])
    except SystemExit as exc:
        return 2 if exc.code else 0
    layer_dir = Path(layer_dir)
    if args.cmd == "go":
        if not RUN_ID.fullmatch(args.run):
            print("usage: al overlap LAYER RUN --go [--who NAME] (RUN: 8 hexadecimal characters)", file=sys.stderr)
            return 2
        path = state_module.run_dir(layer_dir, args.run) / "state.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            print(f"the layer has no run {args.run}", file=sys.stderr)
            return 4
        except (OSError, ValueError) as exc:
            print(f"run {args.run}: state.json cannot be read: {exc}", file=sys.stderr)
            return 4
        record = data.get("overlap") if isinstance(data, dict) else None
        if not (isinstance(data, dict) and data.get("status") == "running" and isinstance(record, dict)
                and isinstance(record.get("waiting"), dict)):
            print(f"run {args.run} is not waiting for another run", file=sys.stderr)
            return 3
        done = go(layer_dir, args.run, args.who)
        print(f"run {args.run} no longer waits (override by {done['who'] or '?'})")
        return 0
    data, problem = usable(layer_dir)
    runs = [run for run in live_runs(layer_dir, "") if _run_line(run)]
    if getattr(args, "json", False):
        print(json.dumps({"settings": data, "problem": problem, "file": SETTINGS_SHOWN,
                          "runs": [{"id": run["id"], "overlap": run["overlap"]} for run in runs]}, indent=2))
        return 0
    for line in settings_lines(data, problem):
        print(line)
    for run in runs:
        print(_run_line(run))
    return 0
