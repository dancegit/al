"""`al runs LAYER` and `al settle LAYER RUN`: the dashboard's runs list on the command line.

The list opens on what needs someone (open hand-overs, waiting runs, failures nothing replaces),
each with a one-line reason and the next action; --view running|landed|settled|all shows the others
with what landed or settled them. The work is the dashboard's own (kit/dashboard/dashboard.py,
loaded by tools/al dashboard_kit_module()): RunModel builds the summaries, Landing checks read-only
whether a handed-over run's work is on its target branch (git, never a fetch), and attention() puts
every run in a bucket. --forge also asks the layer's forge whether a run's pull request is merged,
through the layer's own runtime (adw_modules/forge.py); without it no network is used.

`al settle` writes agents/<id>/settlement.json (--as shipped: shipped to a pull request or a branch,
not merged yet; --by is the pull request's URL or the commit, and the run is listed as landed once
git shows it) and removes the run's worktree (trees/<id>; the branch,
agents/<id> and artefacts/<id> stay): exit 0 written, 2 bad use, 3 refused (the run is running, --by
names neither a run nor a commit, or --as landed for a run that made no commits of its own past its
start base, unless a person passes --allow-no-commits, which the settlement records), 4 no such run. A worktree that cannot be removed is said, not an error.

Settle and prune also remove the large directory copies under agents/<id>/scratch/ (an agent's copy
of the tree or a baseline checkout: each directory over 100 MB, or maxDirMB of
agents/settings/scratch.json) and list them in agents/<id>/scratch/REMOVED.json; the small files,
keep/, stray/, left-out/ and live worktrees stay (dashboard.py release_scratch). `al settle
--keep-scratch` keeps them.

`al runs LAYER prune --landed --older-than DAYS [--dry-run]` removes what finished runs leave behind,
for runs in the landed or settled bucket that ended more than DAYS ago: the worktree, the podman
container (only with podman on PATH) and the local branch. It never deletes the target branch, a
stage branch, the default branch, a branch checked out in another worktree or the branch of a run
settled as shipped that has not landed (the head of its pull request), and it keeps
agents/<id> and artefacts/<id>; what it removed is noted in the run's settlement under "pruned".
A run pruned earlier is looked at again for its scratch copies only.

`al status LAYER [--json]` lists the live runs, oldest first: the step each is in and what it does,
which run it waits for when it waits after planning for a run that changes the same area or hot file
(templates/areas.json, the runtime's overlap.py), and the area or hot file a run is changing.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

VIEWS = ("needs-you", "running", "landed", "settled", "all")
SECONDS_PER_DAY = 86400
AL: Any = None   # the tools/al module (set by main): dashboard_kit_module, app_root_of, git, AlError
SHOWN = ""       # the layer as the person typed it, for the commands the list suggests


def kit() -> Any:
    return AL.dashboard_kit_module()


def _load(layer_dir: Path) -> Any:
    """The layer as the dashboard sees it (a dashboard.Layer); AlError when it is not a compiled layer."""
    d = kit()
    if not (layer_dir / d.LAYER_FILE).is_file():
        raise AL.AlError(f"{layer_dir} has no {d.LAYER_FILE}: run `al gen {layer_dir}` first")
    layer = d.load_layer(layer_dir, set())
    if layer is None:
        raise AL.AlError(f"cannot read {layer_dir / d.LAYER_FILE}")
    return layer


def summaries(layer: Any) -> list[dict[str, Any]]:
    d = kit()
    aggs = d.AggCache()
    out = []
    for entry in sorted((layer.path / "agents").iterdir()) if (layer.path / "agents").is_dir() else []:
        if entry.is_dir() and d.RUN_ID.match(entry.name):
            out.append(d.RunModel(layer, entry.name, aggs).summary())
    return out


def _forge_pr_state(layer_dir: Path) -> Callable[[dict[str, Any], Any], dict[str, Any]] | None:
    """pr_state(row, number) through the layer's own runtime (its forge client and credentials)."""
    if not (layer_dir / "adws/adw_modules/forge.py").is_file():
        raise AL.AlError(f"{layer_dir} is not a generated layer: run `al gen {layer_dir}` first")
    for name in [n for n in sys.modules if n == "adw_modules" or n.startswith("adw_modules.")]:
        del sys.modules[name]   # another layer's runtime may have been imported before
    sys.path.insert(0, str(layer_dir / "adws"))
    try:
        from adw_modules import forge, ir as ir_module
    except ImportError as exc:
        raise AL.AlError(f"cannot import the layer runtime from {layer_dir / 'adws'}: {exc}") from exc
    client = forge.get_client(ir_module.load(layer_dir))
    if not hasattr(client, "pr_state"):
        raise AL.AlError(f"{layer_dir} was generated before `al runs --forge`: run `al gen {layer_dir}`")

    def ask(_row: dict[str, Any], number: Any) -> dict[str, Any]:
        try:
            return dict(client.pr_state(int(number)))
        except Exception as exc:  # noqa: BLE001 — the forge is optional: the local result stands
            return {"state": "unknown", "error": str(exc)[:200]}
    return ask


def rows_of(layer: Any, forge: bool = False) -> list[dict[str, Any]]:
    """Every run of the layer with its attention (bucket, reason, next, landing, …), newest first."""
    d = kit()
    runs = summaries(layer)
    ask = _forge_pr_state(layer.path) if forge else None
    attention, _pending = d.layer_attention(layer, runs, d.Landing(), limit=None, pr_state=ask)
    rows = [{**run, **attention.get(run["key"], {})} for run in runs]
    return sorted(rows, key=lambda r: (-(r.get("started") or 0), r["id"]))


def needs_you(layer_dir: Path, al: Any) -> list[str]:
    """Ids of the layer's runs under Needs you, oldest first: what `al assign LAYER --all` considers.
    `al` is the tools/al module, as in main()."""
    global AL
    AL = al
    return [str(row["id"]) for row in reversed(rows_of(_load(layer_dir))) if row.get("bucket") == "needs-you"]


# ---------------------------------------------------------------- the list

def _day(epoch: Any) -> str:
    return datetime.fromtimestamp(float(epoch), timezone.utc).strftime("%Y-%m-%d") if isinstance(epoch, (int, float)) else ""


def _clip(text: str, width: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= width else text[: width - 1] + "…"


def why(row: dict[str, Any]) -> str:
    """What the row says after its title: the reason, or what landed or settled the run."""
    landing = row.get("landing") or {}
    if row.get("bucket") == "landed" and row.get("landed_by"):   # settled by an integration run (al integrate)
        return f"landed by {row['landed_by']} (integration)"
    if row.get("bucket") == "landed" and landing.get("state") == "landed":
        when = _day(landing.get("at"))
        return f"landed in {landing.get('commit') or '?'} ({landing.get('how')}) on {landing.get('target')}" + \
            (f", {when}" if when else "")
    return str(row.get("reason") or "")


def next_action(layer_dir: Path, row: dict[str, Any]) -> str:
    """The next action, as a command where there is one."""
    layer_dir = SHOWN or layer_dir
    # a batch run (kit workflow verify-batch) is not a request: `al batch` runs the full suites again, and
    # it is never given to an agent (the dashboard's attention() words it; no `al assign`)
    acts_on = row.get("acts_on") if isinstance(row.get("acts_on"), dict) else {}
    if acts_on.get("kind") == "batch" and str(row.get("next") or "").startswith("run the full suites again"):
        stage = str(acts_on.get("stage") or "")
        return (f"al batch {layer_dir} run" + (f" --stage {stage}" if stage else "")
                + f"; or: al settle {layer_dir} {row['id']} --as …")
    # the dashboard's words for `al assign` (alone when the row has no other next action)
    nxt = str(row.get("next") or "").removesuffix(", or Give to an agent").removesuffix("Give to an agent")
    # every run that needs you can be given to an agent: al assign shows the plan first (--preview)
    assign = f"; or: al assign {layer_dir} {row['id']}" if row.get("bucket") == "needs-you" else ""
    if nxt == "Start again":
        adw = str(row.get("adw") or "")
        target = f"/{adw}" if adw else "/NAME"   # a single-command run's adw is command:NAME, which al run takes too
        return (f"al run {layer_dir} {target} --replaces {row['id']} < {layer_dir}/agents/{row['id']}/request.md"
                + assign)
    if nxt.endswith("or `al integrate`, or `al settle`"):
        nxt = nxt.replace("`al integrate`", f"al integrate {layer_dir} {row['id']}")
    if nxt.endswith("or `al settle`"):
        return nxt.replace("`al settle`", f"al settle {layer_dir} {row['id']} --as …") + assign
    return nxt + assign if nxt else assign.removeprefix("; or: ")


def format_row(row: dict[str, Any], layer_dir: Path | None = None) -> str:
    """One line: id, status, workflow, request, why; then `→ next` when something is to be done."""
    line = f"{row['id']}  {str(row.get('status') or ''):<11}  {_clip(row.get('adw') or '', 14):<14}  " \
           f"{_clip(row.get('title') or row.get('problem') or '', 38):<38}  {why(row)}"
    nxt = next_action(layer_dir, row) if layer_dir is not None else str(row.get("next") or "")
    return line + (f"\n          → {nxt}" if nxt and row.get("bucket") == "needs-you" else "")


def header(rows: list[dict[str, Any]], view: str) -> str:
    count = {bucket: sum(1 for r in rows if r.get("bucket") == bucket) for bucket in ("needs-you", "running", "landed", "settled")}
    rest = f"{count['running']} running, {count['landed']} landed, {count['settled']} settled"
    if view == "needs-you":
        return f"{count['needs-you']} need you ({rest}; --view all for every run)"
    shown = len(rows) if view == "all" else sum(1 for r in rows if r.get("bucket") == view)
    return f"{shown} {view if view != 'all' else 'runs'} ({count['needs-you']} need you, {rest})"


def list_runs(layer_dir: Path, view: str = "needs-you", as_json: bool = False, forge: bool = False) -> int:
    layer = _load(layer_dir)
    rows = rows_of(layer, forge)
    chosen = rows if view == "all" else [r for r in rows if r.get("bucket") == view]
    if as_json:
        keep = ("id", "status", "adw", "title", "started", "ended", "branch", "target_branch", "replaces", "bucket",
                "reason", "next", "landing", "settled", "replaced_by", "superseded_by", "group", "integration",
                "landed_by", "overlap", "queued")
        print(json.dumps([{k: r.get(k) for k in keep} for r in chosen], indent=1, sort_keys=True))
        return 0
    print(header(rows, view))
    shown: set[str] = set()
    for row in chosen:
        group = row.get("group") if view == "needs-you" else None
        if group:
            if group["id"] in shown:
                continue
            shown.add(group["id"])
            print(f"{group['count']} runs: {group['step']}, same reason")
            print(f"          {' '.join(group['runs'])}")
            print(f"          {_clip(group.get('reason') or '', 100)}")
            shown_dir = SHOWN or layer_dir
            print(f"          → start each again: al run {shown_dir} /{row.get('adw')} --replaces ID "
                  f"< {shown_dir}/agents/ID/request.md")
            continue
        print(format_row(row, layer_dir))
    for line in kit().review_policy_lines(layer.review_policy_view()):   # the ship-without-review limits, on this machine
        print(f"limit: {line}")
    return 0


# ---------------------------------------------------------------- status

def _for(since: Any) -> str:
    """` for 6 min` since an epoch, or ""."""
    if not isinstance(since, (int, float)):
        return ""
    seconds = max(0, int(time.time() - since))
    return f" for {seconds} s" if seconds < 60 else f" for {round(seconds / 60)} min"


def _changing(overlap: Any) -> str:
    """` · changing area storefront` for a run that has claimed its areas and hot files, else ""."""
    if not isinstance(overlap, dict) or not overlap.get("claimed"):
        return ""
    parts = []
    if overlap.get("areas"):
        parts.append(f"area{'s' if len(overlap['areas']) > 1 else ''} {', '.join(overlap['areas'])}")
    if overlap.get("hot"):
        parts.append(f"hot file{'s' if len(overlap['hot']) > 1 else ''} {', '.join(overlap['hot'])}")
    return f" · changing {', '.join(parts)}" if parts else ""


def status(layer_dir: Path, as_json: bool = False) -> int:
    """The live runs of the layer, oldest first: step, action, whom a run waits for."""
    rows = [r for r in rows_of(_load(layer_dir)) if r.get("bucket") == "running"]
    rows.sort(key=lambda r: (r.get("started") or 0, r["id"]))
    if as_json:
        print(json.dumps([{"id": r["id"], "status": r.get("status"), "adw": r.get("adw"), "title": r.get("title"),
                           "started": r.get("started"), "step": (r.get("current") or {}).get("step") or "",
                           "action": ((r.get("queued") or {}).get("text") or (r.get("current") or {}).get("action")
                                      or ""), "overlap": r.get("overlap")} for r in rows], indent=1, sort_keys=True))
        return 0
    if not rows:
        print("0 running")
        return 0
    waiting = sum(1 for r in rows if (r.get("queued") or {}).get("pool") == "overlap")
    print(f"{len(rows)} running ({waiting} waiting for another run)")
    for row in rows:
        current, queued = row.get("current") or {}, row.get("queued") or {}
        action = (str(queued.get("text") or "") + _for(queued.get("since"))) if queued else str(current.get("action") or "")
        step = str(current.get("step") or queued.get("step") or "")
        print(f"{row['id']}  {_clip(row.get('adw') or '', 14):<14}  {_clip(row.get('title') or '', 38):<38}  "
              f"▶ {step + ': ' if step else ''}{action}{_changing(row.get('overlap'))}")
    return 0


# ---------------------------------------------------------------- settle

def settle(layer_dir: Path, run: str, as_: str, by: str = "", note: str = "", who: str = "",
           allow_no_commits: bool = False, keep_scratch: bool = False) -> int:
    d = kit()
    layer = _load(layer_dir)
    if not d.RUN_ID.match(run or "") or not (layer.path / "agents" / run / "state.json").is_file():
        print(f"al settle: {layer.name} has no run {run}", file=sys.stderr)
        return 4
    repo = d.app_repo(layer.path, layer.ir)
    if not who:
        who = (AL.git(repo, "config", "user.name") if repo is not None and repo.is_dir() else "") or "al settle"
    status = str(d.RunModel(layer, run, d.AggCache()).summary().get("status") or "unknown")
    try:
        record = d.write_settlement(layer.path, run, as_=as_, by=by or "", note=note or "", who=who, via="cli",
                                    status=status, repo=repo, allow_no_commits=allow_no_commits)
    except d.SettleError as exc:
        print(f"al settle: {exc}", file=sys.stderr)
        return {"running": 3, "by": 3, "no-commits": 3, "missing": 4}.get(exc.kind, 2)
    print(f"settled {run} as {record['as']}" + (f" ({record['by']})" if record["by"] else "")
          + f" by {record['who']}: agents/{run}/{d.SETTLEMENT_FILE}")
    try:
        removed, why = d.release_worktree(layer.path, layer.ir, run, repo)
    except OSError as exc:
        removed, why = "", str(exc)
    if removed:
        print(f"removed worktree {removed} (agents/{run} is kept)")
    elif why:
        print(f"kept worktree {worktree_dir(layer)}/{run}: {why}")
    if not keep_scratch:
        try:   # settling never fails because of scratch
            result = d.release_scratch(layer.path, run, repo, by="al settle")
        except OSError as exc:
            result = {"removed": [], "kept": [], "bytes": 0, "files": 0, "error": str(exc)}
        for line in d.scratch_lines(result, run):
            print(line)
    return 0


# ---------------------------------------------------------------- prune

def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    run = AL.run   # tools/al's funnel: git is the one tools/al_tools.py finds
    return run(["git", "-C", str(repo), *args], check=False)


def worktree_dir(layer: Any) -> str:
    for env in layer.ir.get("environments") or []:
        if isinstance(env, dict) and env.get("kind") == "worktree" and env.get("dir"):
            return str(env["dir"])
    return "trees"


def protected_branch(layer: Any, row: dict[str, Any], name: str) -> str:
    """Why `name` must not be deleted ("" when it may)."""
    codebase = layer.ir.get("codebase") if isinstance(layer.ir.get("codebase"), dict) else {}
    if name in {str(codebase.get("defaultBranch") or "main"), "main", "master"}:
        return "the default branch"
    if name == str(row.get("target_branch") or ""):
        return "the run's target branch"
    for stage in layer.ir.get("stages") or []:
        pattern = str((stage or {}).get("branch") or "") if isinstance(stage, dict) else ""
        if pattern and re.fullmatch(re.sub(r"\\\{[^}]*\\\}", ".+", re.escape(pattern)), name):
            return "a stage branch"
    return ""


def checked_out(repo: Path, branch: str, except_path: Path | None) -> str:
    """The worktree (other than `except_path`) that has `branch` checked out, else ""."""
    listed = _git(repo, "worktree", "list", "--porcelain")
    path = ""
    for line in listed.stdout.splitlines():
        if line.startswith("worktree "):
            path = line[len("worktree "):]
        elif line == f"branch refs/heads/{branch}":
            if except_path is None or Path(path).resolve() != except_path.resolve():
                return path
    return ""


def prune(layer_dir: Path, older_than_days: float, dry_run: bool = False) -> int:
    d = kit()
    layer = _load(layer_dir)
    repo = d.app_repo(layer.path, layer.ir)
    if repo is None or not (repo / ".git").exists():
        raise AL.AlError(f"no application repository for {layer.name}: {repo}")
    limit = time.time() - older_than_days * SECONDS_PER_DAY
    podman = shutil.which("podman")
    verb = "would remove" if dry_run else "removed"
    pruned = 0
    for row in rows_of(layer):
        if row.get("bucket") not in ("landed", "settled") or not row.get("ended") or row["ended"] > limit:
            continue
        already = (row.get("settled") or {}).get("pruned")
        already = already if isinstance(already, dict) else None   # pruned earlier: its scratch only
        if (row.get("settled") or {}).get("as") == "shipped" and row.get("bucket") != "landed":
            continue                                   # its branch is the head of a pull request not merged yet
        did: dict[str, Any] = {"at": d.utc_stamp(), "branch": "", "tip": "", "worktree": "", "container": ""}
        lines: list[str] = []
        tree = layer.path / worktree_dir(layer) / row["id"]
        if not already and tree.exists():
            if not dry_run:
                done = _git(repo, "worktree", "remove", "--force", str(tree))
                if done.returncode != 0:
                    lines.append(f"{row['id']}: kept worktree {tree.relative_to(layer.path)}: {done.stderr.strip()[:200]}")
                    tree = None
            if tree is not None:
                did["worktree"] = str(tree.relative_to(layer.path))
                lines.append(f"{verb} worktree {did['worktree']}")
        container = f"al-{layer.name}-{row['id']}"
        if not already and podman and subprocess.run([podman, "container", "exists", container], capture_output=True,
                                     timeout=30, check=False).returncode == 0:
            if dry_run or subprocess.run([podman, "rm", "-f", container], capture_output=True, timeout=60,
                                         check=False).returncode == 0:
                did["container"] = container
                lines.append(f"{verb} container {container}")
        branch = str(row.get("branch") or "")
        tip = _git(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}").stdout.strip() if branch else ""
        if not already and tip:
            keep = protected_branch(layer, row, branch) or (
                f"checked out in {checked_out(repo, branch, layer.path / worktree_dir(layer) / row['id'])}"
                if checked_out(repo, branch, layer.path / worktree_dir(layer) / row["id"]) else "")
            if keep:
                lines.append(f"{row['id']}: kept branch {branch} ({keep})")
            elif dry_run or _git(repo, "branch", "-D", branch).returncode == 0:
                did.update(branch=branch, tip=tip)
                lines.append(f"{verb} branch {branch} (was {tip[:7]})")
        try:
            scratch = d.release_scratch(layer.path, row["id"], repo, dry_run=dry_run, by="al runs prune")
        except OSError as exc:
            scratch = {"removed": [], "kept": [], "bytes": 0, "files": 0, "error": str(exc)}
        lines.extend(d.scratch_lines(scratch, row["id"], dry_run))
        if scratch["removed"]:
            did["scratch"] = {"dirs": [r["name"] for r in scratch["removed"]], "bytes": scratch["bytes"]}
        if not (did["worktree"] or did["container"] or did["branch"] or did.get("scratch")):
            for line in lines:
                print(line)
            continue
        pruned += 1
        print(f"{row['id']}  {row['bucket']}: {why(row)}")
        for line in lines:
            print(f"  {line}")
        if not dry_run:
            d.add_pruned(layer.path, row["id"], {**already, "scratch": did["scratch"]} if already else did,
                         row.get("landing"))
    if not dry_run and pruned:
        _git(repo, "worktree", "prune")
    print(f"{'would prune' if dry_run else 'pruned'} {pruned} run{'' if pruned == 1 else 's'}; "
          f"agents/<id> and artefacts/<id> are kept")
    return 0


# ---------------------------------------------------------------- tools/al

def main(a: Any, al: Any) -> int:
    global AL, SHOWN
    AL, SHOWN = al, str(a.layer)
    layer_dir = a.layer.resolve()
    if a.cmd == "status":
        return status(layer_dir, a.json)
    if a.cmd == "settle":
        return settle(layer_dir, a.run, a.as_, a.by or "", a.note or "", a.who or "",
                      allow_no_commits=bool(getattr(a, "allow_no_commits", False)),
                      keep_scratch=bool(getattr(a, "keep_scratch", False)))
    if a.action == "prune":
        if not a.landed or a.older_than is None:
            print("usage: al runs LAYER prune --landed --older-than DAYS [--dry-run]", file=sys.stderr)
            return 2
        return prune(layer_dir, a.older_than, a.dry_run)
    return list_runs(layer_dir, a.view, a.json, a.forge)
