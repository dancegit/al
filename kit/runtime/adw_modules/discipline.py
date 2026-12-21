"""Step discipline: each step does its own job, and the runtime checks that it did.

Every agent prompt opens with a "Your step" block (`${workflow_steps}`, `${scratch_dir}`): which
step this is in its workflow, what the later steps do, and so what this step must leave undone.
The runtime does not trust the prompt. Around every `run` step that may not commit, `watched`
records the worktree's HEAD, the repository's branches and tags, the main checkout's status and
the entries at the top of the layer directory, and compares them after the step. A difference
fails the step as a step-discipline violation (not a test failure); what can be undone safely is
undone (HEAD reset with the changes kept, stray layer entries moved into the run's scratch
directory) and the rest is left for a person. A ref another session moves in its own worktree, or
creates at a commit another checkout made or that existed before the step, is recorded under `not_judged`, never as a violation.
Around a step that may commit (the `commit` template, or a command with #:may-commit #t),
`ignore_tool_state` first gives a top-level tool state directory (`.android/`) its own `*`
`.gitignore` so it is never staged, and afterwards `clean_after_commit` restores what the commit left uncommitted under the layer directory and
protected paths, so the worktree equals the commit.

Standard library only. The protected modules are used, never changed: `gitsafe.run` /
`gitsafe.run_app` for a sandboxed run's git, plain `git -C` otherwise.
"""
from __future__ import annotations

import contextlib
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

from . import events
from . import gitsafe
from .errors import LayerError, StepFailed

GIT_TIMEOUT = 120
_HEX8 = re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{8}(?![0-9a-fA-F])")
_PLACEHOLDER = re.compile(r"\{[^}]*\}")
# The per-user state tools write when their home is the worktree (the JVM's user.home under podman's
# keep-id: Gradle and the Android plugin write debug.keystore and analytics.settings): never committed.
TOOL_STATE_DIRS = (".android",)


# ---------------------------------------------------------------- what a step is

def may_commit(layer: Any, command_name: str) -> bool:
    """True for a command (not a hop) whose template is `commit` or that declares #:may-commit #t.
    An IR compiled before the field existed has no `mayCommit`: only the commit template may."""
    try:
        command = layer.command(command_name)
    except LayerError:
        return False
    if command.get("isHop"):
        return False
    return command.get("template") == "commit" or bool(command.get("mayCommit", False))


def scratch_dir(layer: Any, state: Any) -> Path:
    """agents/<run id>/scratch: where a step's notes, scratch files and helper scripts go."""
    path = Path(layer.layer_dir) / "agents" / state.adw_id / "scratch"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _running(state: Any) -> str:
    """The step running now (the rule of steps.running_step; not imported, to avoid a cycle)."""
    return next((str(r.get("name")) for r in reversed(state.steps) if r.get("status") == "running"), "")


def _phrase(layer: Any, step: dict[str, Any]) -> str:
    kind, name = str(step.get("kind") or ""), str(step.get("name") or "")
    if kind == "run":
        if may_commit(layer, str(step.get("command") or "")):
            return f"`{name}` commits"
        return f"`{name}` is another agent step on this worktree"
    return {"script": f"`{name}` runs a script", "review": f"`{name}` judges", "ship": f"`{name}` delivers",
            "fan-out": f"`{name}` races candidate runs"}.get(kind, f"`{name}` runs")


def workflow_steps(layer: Any, state: Any) -> str:
    """The ${workflow_steps} text: the workflow's steps with this one marked, and what follows it."""
    from .launch import COMMAND_PREFIX   # launch imports agents, which imports this module

    adw_name = str(getattr(state, "adw", "") or "")
    if adw_name.startswith(COMMAND_PREFIX):
        name = adw_name[len(COMMAND_PREFIX):]
        return (f"This is a single-command run: `{name}` is its only step. Nothing after it checks, commits or "
                "ships the work; a person takes the worktree as it is.")
    try:
        adw = layer.adw(adw_name)
    except (LayerError, AttributeError):
        return ""
    klass = str(getattr(state, "klass", "") or "")
    listed = [s for s in adw.get("steps") or []
              if isinstance(s, dict) and str(s.get("when") or "always") in ("always", f"class-{klass}")]
    current = _running(state)
    names = [str(s.get("name")) for s in listed]
    shown = [f"**{n} (this step)**" if n == current else n for n in names]
    line1 = f"Workflow `{adw_name}` (class {klass}): " + " → ".join(shown)
    after = listed[names.index(current) + 1:] if current in names else []
    phrases: list[str] = []
    checks = [s for s in after if s.get("kind") == "check"]
    for step in after:
        if step.get("kind") == "check":
            if step is checks[0]:
                suites = list(dict.fromkeys(str(s.get("cmd") or s.get("name")) for s in checks))
                phrases.append(f"the checks run the suites ({', '.join(suites)})")
            continue
        phrases.append(_phrase(layer, step))
    line2 = ("After you: " + "; ".join(phrases) + "." if phrases
             else "After you: nothing; the run ends and a person takes the worktree as it is.")
    return f"{line1}\n\n{line2}"


def run_state_entries(layer: Any) -> set[str]:
    """Top-level names of the layer's run state (mirrors Generator.gitignore() in tools/al)."""
    ir = layer.ir
    names = {"agents", "artefacts", "specs", "docs", "trees", "experts", ".al-improve"}
    for option in ir.get("environments") or []:
        if isinstance(option, dict) and option.get("kind") == "worktree":
            names.add(str(option.get("dir") or "trees"))
    storage = ir.get("storage") or {}
    if isinstance(storage, dict):
        names.add(str(storage.get("localDir") or storage.get("dir") or "artefacts"))
    for option in ir.get("promptInputs") or []:
        if not isinstance(option, dict):
            continue
        if option.get("kind") == "tasklist" and option.get("path"):
            names.add(str(option["path"]).strip("/").split("/")[0])
        if option.get("kind") == "spec-file" and option.get("dir"):
            names.add(str(option["dir"]).strip("/").split("/")[0])
    return {name.strip("/") for name in names if name}


# ---------------------------------------------------------------- git, sandboxed or not

def _sandbox(env_stack: Any) -> Any:
    return getattr(env_stack, "sandbox", None)


def _git_work(layer: Any, state: Any, env_stack: Any, args: list[str], step: str,
              check: bool = False) -> subprocess.CompletedProcess[str]:
    """git in the run's worktree: through gitsafe when sandboxed, else `git -C <worktree>`."""
    sb = _sandbox(env_stack)
    if sb is not None:
        return gitsafe.run(sb, args, step, check=check)
    from .agents import work_dir

    return _git_plain(work_dir(layer, state), args, step, check)


def _git_app(layer: Any, env_stack: Any, args: list[str], step: str) -> subprocess.CompletedProcess[str]:
    sb = _sandbox(env_stack)
    if sb is not None:
        return gitsafe.run_app(sb, args, step, check=False)
    return _git_plain(Path(layer.app_root), args, step, False)


def _git_plain(where: Path, args: list[str], step: str, check: bool) -> subprocess.CompletedProcess[str]:
    try:
        result = subprocess.run(["git", "-C", str(where), *args], capture_output=True, text=True,
                                timeout=GIT_TIMEOUT, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        if check:
            raise StepFailed(step, f"git {' '.join(args)} failed: {exc}") from exc
        return subprocess.CompletedProcess(args, 1, "", str(exc))
    if check and result.returncode != 0:
        raise StepFailed(step, f"git {' '.join(args)} failed: {(result.stderr or result.stdout).strip()}")
    return result


# ---------------------------------------------------------------- before and after

@dataclass
class Snapshot:
    head: str = ""
    head_ref: str = ""                       # symbolic ref of HEAD, "" when detached
    refs: dict[str, str] = field(default_factory=dict)
    main_status: list[str] = field(default_factory=list)
    layer_entries: set[str] = field(default_factory=set)
    elsewhere: set[str] = field(default_factory=set)   # branches checked out in worktrees of the repository
    head_log: set[str] = field(default_factory=set)    # the commits in the run worktree's HEAD reflog
    known: set[str] = field(default_factory=set)       # what every ref pointed at, remote-tracking refs included


def _under(path: str, prefix: str) -> bool:
    prefix = prefix.strip("/")
    return bool(prefix) and (path == prefix or path.startswith(prefix + "/"))


def _status_path(line: str) -> str:
    path = line[3:]
    if " -> " in path:
        path = path.split(" -> ", 1)[1]
    return path.strip('"')


def snapshot(layer: Any, state: Any, env_stack: Any, step: str = "") -> Snapshot:
    snap = Snapshot()
    head = _git_work(layer, state, env_stack, ["rev-parse", "HEAD"], step)
    snap.head = head.stdout.strip() if head.returncode == 0 else ""
    ref = _git_work(layer, state, env_stack, ["symbolic-ref", "-q", "HEAD"], step)
    snap.head_ref = ref.stdout.strip() if ref.returncode == 0 else ""
    refs = _git_app(layer, env_stack, ["for-each-ref", "--format=%(refname) %(objectname)", "refs/heads", "refs/tags",
                                        "refs/remotes"], step)
    for line in refs.stdout.splitlines() if refs.returncode == 0 else []:
        name, _, sha = line.partition(" ")
        if name:
            snap.known.add(sha.strip())
            if not name.startswith("refs/remotes/"):   # remote-tracking refs are never compared, only known
                snap.refs[name] = sha.strip()
    trees = _git_app(layer, env_stack, ["worktree", "list", "--porcelain"], step)
    if trees.returncode == 0:
        snap.elsewhere = {line[len("branch "):].strip() for line in trees.stdout.splitlines()
                          if line.startswith("branch ")}
        snap.elsewhere.discard(snap.head_ref)   # the run's own worktree is not another one
    log = _git_work(layer, state, env_stack, ["reflog", "show", "--format=%H", "HEAD"], step)
    if log.returncode == 0:
        snap.head_log = set(log.stdout.split())
    if not getattr(env_stack, "agent_inside", False):
        status = _git_plain(Path(layer.app_root), ["status", "--porcelain=v1", "-b", "--untracked-files=normal"],
                            step, False)
        in_repo = str(getattr(layer, "in_repo_dir", "") or "")
        snap.main_status = [line for line in status.stdout.splitlines()
                            if line and not (in_repo and not line.startswith("##") and _under(_status_path(line), in_repo))]
    with contextlib.suppress(OSError):
        snap.layer_entries = {p.name for p in Path(layer.layer_dir).iterdir()}
    return snap


def _short(sha: str) -> str:
    return sha[:7] if sha else "(none)"


def _ignored_ref(layer: Any, state: Any, ref: str) -> bool:
    """Refs other runs move while this step runs: other runs' branches (an 8-hex token that is not
    this run's id), the default branch, al/ship/* and every declared stage branch (skipped unless
    the run's own commit landed on them)."""
    if any(token.lower() != state.adw_id.lower() for token in _HEX8.findall(ref)):
        return True
    if not ref.startswith("refs/heads/"):
        return False
    branch = ref[len("refs/heads/"):]
    if branch in (layer.default_branch, getattr(layer, "codebase_default_branch", "")) or branch.startswith("al/ship/"):
        return True
    for stage in layer.ir.get("stages") or []:
        pattern = str((stage or {}).get("branch") or "")
        if pattern and re.fullmatch(".+".join(re.escape(part) for part in _PLACEHOLDER.split(pattern)), branch):
            return True
    return False


def _is_ancestor(layer: Any, state: Any, env_stack: Any, older: str, newer: str, step: str) -> bool:
    if not older or not newer:
        return False
    return _git_work(layer, state, env_stack, ["merge-base", "--is-ancestor", older, newer], step).returncode == 0


_CHECKOUT_OPS = ("commit", "merge", "pull", "rebase", "cherry-pick", "revert", "am")


_CREATED_FROM = "branch: Created from "
_OBJECT_ID = re.compile(r"[0-9a-fA-F]{4,64}")


def _made_in_a_checkout(layer: Any, env_stack: Any, step: str) -> tuple[set[str], set[tuple[str, str]]]:
    """Read from the repository's reflogs, in one git call: the commits some checkout of the
    repository produced (those whose reflog message starts with one of _CHECKOUT_OPS), and the
    (ref, commit) pairs of branches created from a named start point (`branch: Created from
    origin/main`, from the ref's own reflog). `reset: …`, `checkout: …`, the empty message of
    `update-ref` and a branch created from a bare object id are deliberately not counted, because a
    step can write those for a commit it made without owning a checkout. Both empty when the
    reflogs cannot be read (the ref is then judged)."""
    log = _git_app(layer, env_stack, ["log", "-g", "--all", "--format=%H %gD %gs"], step)
    made: set[str] = set()
    branched: set[tuple[str, str]] = set()
    if log.returncode != 0:
        return made, branched
    for line in log.stdout.splitlines():
        sha, _, rest = line.partition(" ")
        selector, _, message = rest.partition(" ")
        words = message.split()
        if sha and words and words[0].rstrip(":") in _CHECKOUT_OPS:
            made.add(sha)
        elif sha and message.startswith(_CREATED_FROM) and not _OBJECT_ID.fullmatch(message[len(_CREATED_FROM):].strip()):
            branched.add((selector.partition("@{")[0], sha))
    return made, branched


def _not_known_before(layer: Any, env_stack: Any, before: Snapshot, commits: set[str], step: str) -> set[str]:
    """Those of `commits` that no ref reached before the step (one git call). All of them when git
    cannot tell (the ref is then judged)."""
    tips = sorted(before.known | ({before.head} if before.head else set()))
    result = _git_app(layer, env_stack, ["rev-list", *sorted(commits), "--not", *tips], step)
    if result.returncode != 0:
        return set(commits)
    return commits & set(result.stdout.split())


def compare(layer: Any, state: Any, step_name: str, before: Snapshot, after: Snapshot,
            env_stack: Any = None, notes: list[str] | None = None) -> list[dict[str, str]]:
    """The violations of step `step_name`: [{kind, text}] (empty when it stayed in its step).
    `notes`, when given, collects the ref changes that were not judged, as text."""
    violations: list[dict[str, str]] = []
    if after.head != before.head:
        if _is_ancestor(layer, state, env_stack, before.head, after.head, step_name):
            violations.append({"kind": "committed", "text": f"the {step_name} step committed: HEAD moved from "
                                                            f"{_short(before.head)} to {_short(after.head)}"})
        else:
            violations.append({"kind": "head-moved", "text": f"the {step_name} step moved HEAD from "
                                                             f"{_short(before.head)} to {_short(after.head)}"})
    if after.head_ref != before.head_ref:
        violations.append({"kind": "head-moved", "text": f"the {step_name} step switched from "
                                                         f"{before.head_ref or '(detached)'} to {after.head_ref or '(detached)'}"})
    own = f"refs/heads/{state.branch}" if getattr(state, "branch", "") else ""
    made = after.head_log - before.head_log - {before.head}   # commits this worktree's HEAD visited in the step
    elsewhere = before.elsewhere | after.elsewhere
    in_a_checkout: set[str] | None = None   # read from the reflogs on first use, at most once
    branched: set[tuple[str, str]] = set()  # (ref, commit) of branches created from a named start point
    unknown: set[str] | None = None         # the new commits no ref reached before the step; one git call, on first use
    changed = {after.refs[r] for r in after.refs if before.refs.get(r) != after.refs[r]}
    for ref in sorted(set(before.refs) | set(after.refs)):
        old, new = before.refs.get(ref), after.refs.get(ref)
        if old == new:
            continue
        mine = bool(new) and new in made
        if _ignored_ref(layer, state, ref) and not mine:
            continue
        if ref == own and new == after.head:
            continue  # the run's own branch followed HEAD: reported as `committed`
        # The repository is shared: people and other sessions create, move and delete branches while
        # this step runs. A ref that is not the run's own branch is judged when the run's worktree
        # made the commit it now points at, or when the step created it outside every other worktree
        # on top of the run's HEAD. A branch that existed before the step, or that is checked out in
        # another worktree, is another session's and is only noted. A new ref whose commit a reflog
        # says was made by a commit, merge, pull, rebase, cherry-pick, revert or am, and which the
        # run's HEAD reflog does not contain, was made in another checkout and is only noted. So is a
        # new ref at a commit that existed before the step (a ref pointed at it or reached it,
        # remote-tracking refs included: a fetched commit), and a branch whose own reflog says it was
        # created from a named start point: the run's worktree never visited that commit (`mine`).
        if ref != own and not mine:
            grew = bool(new and new != before.head
                        and _is_ancestor(layer, state, env_stack, before.head, new, step_name))
            outside = ref in elsewhere or (old is not None and ref.startswith("refs/heads/"))
            if grew and not outside:
                outside = new in before.known
            if grew and not outside:
                if in_a_checkout is None:
                    in_a_checkout, branched = _made_in_a_checkout(layer, env_stack, step_name)
                outside = new in in_a_checkout or (ref, new) in branched
            if grew and not outside:
                if unknown is None:
                    unknown = _not_known_before(layer, env_stack, before, changed - before.known, step_name)
                outside = new not in unknown
            if not grew or outside:
                if notes is not None:
                    if old is None:
                        notes.append(f"ref {ref} was created at {_short(new or '')} during the step by something "
                                     "outside this run; not judged")
                    elif new is None:
                        notes.append(f"ref {ref} was deleted during the step by something outside this run; "
                                     "not judged")
                    else:
                        notes.append(f"ref {ref} moved from {_short(old)} to {_short(new)} during the step by "
                                     "something outside this run; not judged")
                continue
        if old is None:
            violations.append({"kind": "ref-created", "text": f"the {step_name} step created ref {ref} at {_short(new or '')}"})
        elif new is None:
            violations.append({"kind": "ref-deleted", "text": f"the {step_name} step deleted ref {ref}"})
        else:
            violations.append({"kind": "ref-moved", "text": f"the {step_name} step moved ref {ref} from "
                                                            f"{_short(old)} to {_short(new)}"})
    if after.main_status != before.main_status:
        new_lines = [line for line in after.main_status if line not in before.main_status]
        gone = [line for line in before.main_status if line not in after.main_status]
        parts = ([f"new: {', '.join(new_lines)}"] if new_lines else []) + ([f"vanished: {', '.join(gone)}"] if gone else [])
        violations.append({"kind": "main-checkout-changed",
                           "text": f"the {step_name} step changed the main checkout ({'; '.join(parts)})"})
    for name in sorted(after.layer_entries - before.layer_entries - run_state_entries(layer)):
        violations.append({"kind": "layer-entry", "text": f"the {step_name} step left {name} at the top of the layer directory"})
    return violations


def restore(layer: Any, state: Any, env_stack: Any, step_name: str, before: Snapshot,
            violations: list[dict[str, str]], after: Snapshot | None = None) -> tuple[list[str], list[str]]:
    """Undo what can be undone safely. Returns (restored, not_restored)."""
    restored: list[str] = []
    not_restored: list[str] = []
    kinds = {v["kind"] for v in violations}
    if kinds & {"committed", "head-moved"}:
        if not getattr(state, "worktree", ""):
            not_restored.append("HEAD: the main checkout is never touched")
        elif not before.head:
            not_restored.append("HEAD: its value before the step is unknown")
        else:
            sandboxed = _sandbox(env_stack) is not None
            ok = True
            if after is not None and after.head_ref != before.head_ref and before.head_ref and not sandboxed:
                ok = _git_work(layer, state, env_stack, ["symbolic-ref", "HEAD", before.head_ref], step_name).returncode == 0
            if ok:
                ok = _git_work(layer, state, env_stack, ["reset", "-q", before.head], step_name).returncode == 0
            if ok:
                restored.append(f"HEAD reset to {_short(before.head)}; the changes stay in the worktree, uncommitted")
            else:
                not_restored.append(f"HEAD: could not reset it to {_short(before.head)}")
    entries = [v["text"].split(" left ", 1)[1].rsplit(" at the top of the layer directory", 1)[0]
               for v in violations if v["kind"] == "layer-entry"]
    if entries:
        stray = scratch_dir(layer, state) / "stray"
        stray.mkdir(parents=True, exist_ok=True)
        for name in entries:
            source = Path(layer.layer_dir) / name
            if not source.exists() and not source.is_symlink():
                continue
            target, n = stray / name, 1
            while target.exists() or target.is_symlink():
                n += 1
                target = stray / f"{name}.{n}"
            try:
                shutil.move(str(source), str(target))
            except OSError as exc:
                not_restored.append(f"{name}: could not move it ({exc})")
                continue
            restored.append(f"moved {name} to agents/{state.adw_id}/scratch/stray/{target.name}")
    for violation in violations:
        if violation["kind"].startswith("ref-"):
            ref = violation["text"].split(" ref ", 1)[1].split(" ", 1)[0]
            not_restored.append(f"ref {ref}: left for a person")
    if "main-checkout-changed" in kinds:
        not_restored.append("main checkout: left for a person")
    return restored, not_restored


def _record(before: Snapshot, after: Snapshot, violations: list[dict[str, str]], restored: list[str],
            not_restored: list[str], not_judged: list[str]) -> dict[str, Any]:
    return {"ok": not violations, "head_before": before.head, "head_after": after.head,
            "branch_before": before.head_ref, "branch_after": after.head_ref,
            "refs": {"created": sorted(set(after.refs) - set(before.refs)),
                     "moved": sorted(r for r in set(after.refs) & set(before.refs) if after.refs[r] != before.refs[r]),
                     "deleted": sorted(set(before.refs) - set(after.refs))},
            "main_checkout": [line for line in after.main_status if line not in before.main_status],
            "layer_entries": sorted(after.layer_entries - before.layer_entries),
            "violations": [v["kind"] for v in violations], "texts": [v["text"] for v in violations],
            "restored": restored, "not_restored": not_restored, "not_judged": not_judged}


def _write_ignore(directory: int) -> None:
    """`*` into `.gitignore` under an open directory, never through a symlink."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW
    try:
        fd = os.open(".gitignore", flags, 0o644, dir_fd=directory)
    except OSError:
        os.unlink(".gitignore", dir_fd=directory)   # a symlink (or another entry) is replaced, never followed
        fd = os.open(".gitignore", flags | os.O_EXCL, 0o644, dir_fd=directory)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write("*\n")


def ignore_tool_state(work: Path) -> list[str]:
    """Give each top-level TOOL_STATE_DIRS directory of the worktree its own `*` `.gitignore`, as
    `.al-proof/` has; returns the names written. The worktree is untrusted: a symlinked directory or
    `.gitignore` is never followed, and nothing raises."""
    written: list[str] = []
    for name in TOOL_STATE_DIRS:
        with contextlib.suppress(OSError):
            directory = os.open(Path(work) / name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                _write_ignore(directory)
            finally:
                os.close(directory)
            written.append(name)
    return written


@contextlib.contextmanager
def watched(layer: Any, state: Any, step: dict[str, Any], env_stack: Any) -> Iterator[None]:
    """Check a `run` step: a step that may commit is cleaned up after; every other one is compared."""
    name = str(step.get("name"))
    if may_commit(layer, str(step.get("command") or "")):
        from .agents import work_dir

        ignore_tool_state(Path(work_dir(layer, state)))
        yield
        clean_after_commit(layer, state, name, env_stack)
        return
    before = snapshot(layer, state, env_stack, name)
    raised: BaseException | None = None
    try:
        yield
    except StepFailed as exc:
        raised = exc
    try:
        after = snapshot(layer, state, env_stack, name)
    except StepFailed:
        if raised is not None:
            raise raised   # e.g. the worktree's git metadata was tampered with: the step's own failure comes first
        raise
    notes: list[str] = []
    violations = compare(layer, state, name, before, after, env_stack, notes)
    restored, not_restored = restore(layer, state, env_stack, name, before, violations, after) if violations else ([], [])
    record = _record(before, after, violations, restored, not_restored, notes)
    state.step_record(name, "run")["discipline"] = record
    state.save(layer.layer_dir)
    events.emit("step.discipline", step=name, **record)
    for note in notes:
        print(f"[adw {state.adw_id}] step {name}: {note}")
    if raised is not None:
        raise raised
    if violations:
        texts = "; ".join(v["text"] for v in violations)
        raise StepFailed(name, f"step-discipline: {texts}. This is a step-discipline violation, not a test failure. "
                               f"Restored: {'; '.join(restored) or 'nothing'}. "
                               f"Not restored: {'; '.join(not_restored) or 'nothing'}.")


# ---------------------------------------------------------------- after the commit step

def _porcelain_z(text: str) -> list[tuple[str, str, str]]:
    """(XY, path, old path of a rename) from `status --porcelain=v1 -z`."""
    parts = text.split("\0")
    entries: list[tuple[str, str, str]] = []
    i = 0
    while i < len(parts):
        item = parts[i]
        i += 1
        if len(item) < 4:
            continue
        xy, path, old = item[:2], item[3:], ""
        if xy[0] in "RC":
            old = parts[i] if i < len(parts) else ""
            i += 1
        entries.append((xy, path, old))
    return entries


def clean_after_commit(layer: Any, state: Any, step_name: str, env_stack: Any) -> dict[str, Any]:
    """Restore what the commit step left uncommitted under the in-repo layer directory (unless the
    ADW changes the layer), so a regenerated layer does not count as the run's change."""
    from .review import is_protected

    prefixes: list[str] = []
    in_repo = str(getattr(layer, "in_repo_dir", "") or "")
    try:
        changes_layer = layer.changes_layer(state.adw)
    except (LayerError, AttributeError):
        changes_layer = False
    if in_repo and not changes_layer:
        prefixes.append(in_repo)
    # Only the layer's own generated files are put back. A change an agent made under a protected path
    # of the codebase is left where it is: the gate must see it and hand the run to a person. Putting
    # it back would drop the change silently and let the rest ship without anyone knowing.
    copied = set()
    for option in layer.ir.get("environments") or []:
        if isinstance(option, dict) and option.get("kind") == "worktree":
            copied |= {str(p).strip("/") for p in option.get("copyFiles") or []}
    status = _git_work(layer, state, env_stack, ["status", "--porcelain=v1", "-z", "--untracked-files=all"], step_name)
    entries = _porcelain_z(status.stdout) if status.returncode == 0 else []
    from .agents import work_dir

    work = work_dir(layer, state)
    saved = scratch_dir(layer, state) / "left-out"
    restored: list[str] = []
    still: list[str] = []
    todo: list[tuple[str, bool]] = []      # (path, added)
    for xy, path, old in entries:
        todo.append((path, xy == "??" or xy[0] in "AR" or xy[0] == "C"))
        if old:
            todo.append((old, False))
    for path, added in todo:
        if path.strip("/") in copied:
            continue
        if not prefixes or not is_protected(path, prefixes):
            still.append(path)
            continue
        source = work / path
        if source.is_file():
            target = saved / path
            target.parent.mkdir(parents=True, exist_ok=True)
            with contextlib.suppress(OSError):
                shutil.copy2(source, target)
        if added:
            ok = _git_work(layer, state, env_stack, ["rm", "-q", "--cached", "--ignore-unmatch", "--", path],
                           step_name).returncode == 0
            with contextlib.suppress(OSError):
                if source.is_dir() and not source.is_symlink():
                    shutil.rmtree(source)
                elif source.exists() or source.is_symlink():
                    source.unlink()
        else:
            ok = _git_work(layer, state, env_stack, ["restore", "--source=HEAD", "--staged", "--worktree", "--", path],
                           step_name).returncode == 0
        (restored if ok else still).append(path)
    record = {"restored": restored, "saved_to": f"agents/{state.adw_id}/scratch/left-out", "still_uncommitted": still}
    state.step_record(step_name, "run")["left_out"] = record
    state.save(layer.layer_dir)
    events.emit("step.discipline", step=step_name, ok=True, left_out_restored=restored)
    if restored:
        print(f"[adw {state.adw_id}] step {step_name}: restored {len(restored)} uncommitted path(s) the commit "
              f"left out: {', '.join(restored)}")
    return record
