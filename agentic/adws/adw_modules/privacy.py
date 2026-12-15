"""The privacy gate (`privacy-scan`): nothing leaves this machine before it was scanned.

A run pushes branches and tags and writes pull requests, issues and comments by itself. Before each
of those, this module scans exactly what is about to leave: the commits a push adds (their messages,
the lines they add, the names of the files they touch) and the texts that go with it (the branch or
tag name, the title, the commit subject, the body). Two detectors:

    gitleaks       secrets (`gitleaks git` over the commits, `gitleaks stdin` over the texts), with the
                   allow-list `.gitleaks.toml` of the application's main checkout, never the run's
                   worktree: a run cannot allow its own findings
    the denylist   a file outside every repository (AL_PRIVATE_DENYLIST, else
                   ~/.config/al/private-denylist.txt): one case-insensitive regular expression per
                   line, `#` comments

Fail closed: a finding, a missing gitleaks, an unreadable denylist or any scanner error refuses the
push or the write (`StepFailed(<step>, "privacy-scan: refused: …")`). The gate is off only for a layer
that declares `(forge … #:visibility private)`, and that is recorded as skipped.

Redaction by construction: nothing here returns, prints, logs or stores matched text, a matched line,
a pattern, gitleaks' output or the denylist's path. A denylist finding is `denylist line N` and a
location; a gitleaks finding is its rule id and a location. A file path that itself matches a pattern
is replaced by fixed words, and branch and tag names are never printed.

ship.py is protected, so its pushes are gated from its callers (`before_ship` in steps.py,
`before_handoff` in runner.py) and what it posts is scanned in the forge client (`guard`, installed by
forge.get_client). Every other push calls `before_push` right before it.

Every push is also checked by `identity_guard.check_push`, called from `before_push` and `_gate_run`:
it refuses a push that would add a commit whose author or committer email is outside the layer's
push-identities (`forge.pushIdentities`, else identity_guard.DEFAULT), whatever the forge's visibility.

Standard library only.
"""
from __future__ import annotations

import contextlib
import inspect
import json
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from . import events, gitsafe, identity_guard
from .errors import StepFailed

GATE = "privacy-scan"
DENYLIST_ENV = "AL_PRIVATE_DENYLIST"
DENYLIST_DEFAULT = "~/.config/al/private-denylist.txt"
GITLEAKS_ENV = "AL_GITLEAKS"
TITLE_MAX = 60
SHOWN = 10       # findings shown in one summary
TIMEOUT = 300
PRIVATE_FILE = "<a file with a private name>"
PRIVATE_WHY = "the forge is declared private (#:visibility private)"

Git = Callable[[list[str]], Any]
Patterns = list[tuple[int, "re.Pattern[str]"]]


class ScanError(Exception):
    """A scanner problem; its message is fixed text written in this module."""


# ---------------------------------------------------------------- the title sanitiser

_ROUND = re.compile(r"\([^()]*\)")
_SQUARE = re.compile(r"\[[^\[\]]*\]")
_CHAT_WORD = r"(?:msg|message|chat|thread|telegram|slack|signal|whatsapp|discord)"
_DROPPED = (
    re.compile(r"https?://\S+", re.IGNORECASE),
    re.compile(r"<[^<>]*>"),
    re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),
    re.compile(r"(?<!\w)@[\w-]+"),
    re.compile(rf"\b{_CHAT_WORD}(?:[\s_-]+{_CHAT_WORD})*(?:[\s_-]*id)?[\s:#=_-]*\d[\w-]*", re.IGNORECASE),
    re.compile(r"\d{6,}"),
)
_EDGES = " \t-–—:,;"


def sanitise_title(text: str, limit: int = TITLE_MAX) -> str:
    """A title fit for public history, from the first non-empty line of `text`: without `(…)` and `[…]`
    groups (attributions), URLs, `<…>` groups, addresses, @names, chat references and long digit runs,
    at most `limit` characters (cut at a word boundary, with an ellipsis). "" when nothing is left."""
    line = next((item.strip() for item in str(text).splitlines() if item.strip()), "")
    while True:
        shorter = _SQUARE.sub(" ", _ROUND.sub(" ", line))
        if shorter == line:
            break
        line = shorter
    opening = min((at for at in (line.find("("), line.find("[")) if at >= 0), default=-1)
    if opening >= 0:
        line = line[:opening]   # an opening bracket without its closing one: the rest goes
    for pattern in _DROPPED:
        line = pattern.sub(" ", line)
    line = " ".join(line.split()).replace(" :", ":").strip(_EDGES)
    if len(line) > limit:
        cut = line[:limit - 1]
        if line[limit - 1] != " " and " " in cut[limit // 2:]:  # a word boundary, unless the last word is huge
            cut = cut[:cut.rfind(" ")]
        line = cut.rstrip() + "…"
    return line


# ---------------------------------------------------------------- the denylist

def load_denylist(env: Mapping[str, str] = os.environ) -> Patterns:
    """(line number, compiled pattern) of every pattern in the denylist file. ScanError when the file
    cannot be read or a line is not a valid pattern (named by its number only)."""
    path = Path(str(env.get(DENYLIST_ENV) or "")) if env.get(DENYLIST_ENV) else _default_denylist(env)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError, ValueError):
        raise ScanError(f"the private denylist cannot be read: set {DENYLIST_ENV} or write {DENYLIST_DEFAULT}") from None
    patterns: Patterns = []
    for number, line in enumerate(lines, start=1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            patterns.append((number, re.compile(line, re.IGNORECASE)))
        except (re.error, RecursionError, OverflowError):
            raise ScanError(f"denylist line {number} is not a valid pattern") from None
    return patterns


def _default_denylist(env: Mapping[str, str]) -> Path:
    home = str(env.get("HOME") or "")
    return Path(home) / DENYLIST_DEFAULT[2:] if home else Path(os.path.expanduser(DENYLIST_DEFAULT))


def _rule(number: int) -> str:
    return f"denylist line {number}"


def _matches(patterns: Patterns, text: str) -> list[int]:
    return [number for number, pattern in patterns if pattern.search(text)]


def _short(commit: str) -> str:
    return commit[:12]


def _program(argv: list[str], *, cwd: Path | None = None, env: Mapping[str, str] | None = None,
             stdin: bytes | None = None, capture: bool = False) -> tuple[int, bytes]:
    """(exit code, stdout when captured) of one program; its stderr is discarded. Started with Popen
    itself, so the gate runs the real program wherever a caller's `subprocess.run` is replaced."""
    with subprocess.Popen(argv, cwd=cwd, env=None if env is None else dict(env),
                          stdin=subprocess.DEVNULL if stdin is None else subprocess.PIPE,
                          stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL) as process:
        try:
            output, _ = process.communicate(stdin, timeout=TIMEOUT)
        except BaseException:
            process.kill()
            raise
    return process.returncode, output or b""


def _default_git(repo: Path, git_env: Mapping[str, str] | None) -> Git:
    def run(args: list[str]) -> subprocess.CompletedProcess[str]:
        code, output = _program(["git", *gitsafe.HARDENING, "-c", "core.quotePath=false", "-C", str(repo), *args],
                                env=git_env, capture=True)
        # bytes, decoded leniently: a file in another encoding must not stop the scan
        return subprocess.CompletedProcess(args, code, output.decode("utf-8", "replace"), "")
    return run


def _listed(git: Git, args: list[str]) -> str:
    try:
        done = git(args)
    except (OSError, subprocess.SubprocessError, StepFailed):
        raise ScanError("git could not list what is pushed") from None
    if getattr(done, "returncode", 1) != 0:
        raise ScanError("git could not list what is pushed")
    return str(done.stdout or "")


_HUNK = re.compile(r"^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def _path_of(line: str, prefix: str) -> str:
    path = line[len(prefix):].rstrip("\t")
    if len(path) >= 2 and path.startswith('"') and path.endswith('"'):
        path = path[1:-1]
    return path[2:] if path.startswith("b/") else path


def _scan_commits(git: Git, rev_args: list[str], patterns: Patterns) -> tuple[list[str], list[dict[str, str]]]:
    """(the commits, the denylist findings in their messages, added lines and file names)."""
    commits = _listed(git, ["rev-list", *rev_args]).split()
    findings: list[dict[str, str]] = []
    if not commits or not patterns:
        return commits, findings

    def found(number: int, where: str) -> None:
        findings.append({"detector": "denylist", "rule": _rule(number), "where": where})

    for entry in _listed(git, ["log", "--format=%H%x1f%B%x1e", *rev_args]).split("\x1e"):
        commit, separator, message = entry.strip("\n").partition("\x1f")
        if not separator:
            continue
        for line in message.splitlines():
            for number in _matches(patterns, line):
                found(number, f"message of commit {_short(commit)}")
    patch = _listed(git, ["log", "-p", "-U0", "--no-color", "--no-ext-diff", "--no-textconv", "--format=%x1e%H",
                          *rev_args])
    for entry in patch.split("\x1e"):
        commit, _, diff = entry.partition("\n")
        commit = commit.strip()
        if not commit:
            continue
        shown, line_number, added, removed = "", 0, 0, 0

        def file_named(path: str) -> str:
            numbers = _matches(patterns, path)
            for number in numbers:
                found(number, f"a file name (commit {_short(commit)})")
            return PRIVATE_FILE if numbers else path

        for line in diff.split("\n"):
            if added or removed:                       # inside a hunk: exactly the lines its header counted
                if line.startswith("+") and added:
                    for number in _matches(patterns, line[1:]):
                        found(number, f"{shown}:{line_number} (commit {_short(commit)})")
                    line_number += 1
                    added -= 1
                    continue
                if line.startswith("-") and removed:
                    removed -= 1
                    continue
                if line.startswith("\\"):              # "\ No newline at end of file"
                    continue
                added = removed = 0
            hunk = _HUNK.match(line)
            if hunk:
                removed = int(hunk.group(1)) if hunk.group(1) is not None else 1
                line_number = int(hunk.group(2))
                added = int(hunk.group(3)) if hunk.group(3) is not None else 1
            elif line.startswith("+++ ") and line[4:].rstrip("\t") != "/dev/null":
                shown = file_named(_path_of(line, "+++ "))
            elif line.startswith(("rename to ", "copy to ")):
                shown = file_named(_path_of(line, line[:line.index(" to ") + 4]))
    return commits, findings


def _scan_texts(texts: Mapping[str, str], patterns: Patterns) -> list[dict[str, str]]:
    return [{"detector": "denylist", "rule": _rule(number), "where": label}
            for label, text in texts.items() for line in text.splitlines() for number in _matches(patterns, line)]


# ---------------------------------------------------------------- gitleaks

def _gitleaks(env: Mapping[str, str]) -> str:
    named = str(env.get(GITLEAKS_ENV) or "")
    found = shutil.which(named or "gitleaks", path=env.get("PATH"))
    if not found:
        raise ScanError(f"gitleaks is not installed: install it or set {GITLEAKS_ENV}")
    return found


def _run_gitleaks(argv: list[str], *, cwd: Path | None, env: Mapping[str, str] | None, stdin: str | None) -> list[Any] | None:
    """The report rows of one gitleaks call ([] without a finding, None for a report that cannot be
    read). gitleaks' own output is discarded: it is never shown, logged or stored."""
    with tempfile.TemporaryDirectory(prefix="al-privacy-") as directory:
        report = Path(directory) / "report.json"
        argv = [str(report) if item == _REPORT else item for item in argv]
        try:
            code, _ = _program(argv, cwd=cwd, env=env, stdin=None if stdin is None else stdin.encode("utf-8", "replace"))
        except (OSError, subprocess.SubprocessError):
            raise ScanError("gitleaks did not finish") from None
        if code == 0:
            return []
        if code != 1:
            raise ScanError(f"gitleaks failed (exit {code})")
        try:
            rows = json.loads(report.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return rows if isinstance(rows, list) and rows else None


_REPORT = "\0report"   # replaced by the temporary report file of the call
_RULE_CHARS = re.compile(r"[^\w.:-]+")
_UNREADABLE = {"detector": "gitleaks", "rule": "unreadable report", "where": "gitleaks"}


def _rule_id(row: Any) -> str:
    return _RULE_CHARS.sub("-", str(row.get("RuleID") or "unnamed rule"))[:80] if isinstance(row, dict) else "unnamed rule"


def _config(config_root: Path | None) -> list[str]:
    allowlist = Path(config_root) / ".gitleaks.toml" if config_root else None
    return ["--config", str(allowlist)] if allowlist is not None and allowlist.is_file() else []


def _gitleaks_commits(exe: str, repo: Path, rev_args: list[str], config: list[str], git_env: Mapping[str, str] | None,
                      patterns: Patterns) -> list[dict[str, str]]:
    rows = _run_gitleaks([exe, "git", "--log-opts=" + " ".join(rev_args), "--redact", "--no-banner", "--exit-code", "1",
                          "--report-format", "json", "--report-path", _REPORT, *config, str(repo)],
                         cwd=repo, env=git_env, stdin=None)
    if rows is None:
        return [dict(_UNREADABLE)]
    findings = []
    for row in rows:
        if not isinstance(row, dict):
            findings.append(dict(_UNREADABLE))
            continue
        path = str(row.get("File") or "a file")
        path = PRIVATE_FILE if _matches(patterns, path) else path
        commit = str(row.get("Commit") or "")
        where = f"{path}:{row.get('StartLine') if isinstance(row.get('StartLine'), int) else '?'}"
        findings.append({"detector": "gitleaks", "rule": _rule_id(row),
                         "where": f"{where} (commit {_short(commit)})" if re.fullmatch(r"[0-9a-fA-F]{7,64}", commit) else where})
    return findings


def _gitleaks_texts(exe: str, texts: Mapping[str, str], config: list[str]) -> list[dict[str, str]]:
    lines: list[str] = []
    starts: list[tuple[int, str]] = []   # (the line number of a text's heading, its label)
    for label, text in texts.items():
        starts.append((len(lines) + 1, label))
        lines += [f"=== {label} ===", *text.splitlines()]
    rows = _run_gitleaks([exe, "stdin", "--redact", "--no-banner", "--exit-code", "1", "--report-format", "json",
                          "--report-path", _REPORT, *config], cwd=None, env=None, stdin="\n".join(lines) + "\n")
    if rows is None:
        return [dict(_UNREADABLE)]
    findings = []
    for row in rows:
        at = row.get("StartLine") if isinstance(row, dict) else None
        label = "text"
        if isinstance(at, int) and not isinstance(at, bool):
            label = next((name for start, name in reversed(starts) if start <= max(at, 1)), "text")
        findings.append({"detector": "gitleaks", "rule": _rule_id(row), "where": label})
    return findings


# ---------------------------------------------------------------- the scan and its summary

def _natural(text: str) -> list[Any]:
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", text)]


def _unique(findings: list[dict[str, str]]) -> list[dict[str, str]]:
    kept = {(item["rule"], item["where"]): item for item in reversed(findings)}
    return [kept[key] for key in sorted(kept, key=lambda key: (_natural(key[0]), _natural(key[1])))]


def scan(repo: Path, *, rev_args: list[str] | None = None, texts: Mapping[str, str] | None = None,
         config_root: Path | None = None, git: Git | None = None, git_env: Mapping[str, str] | None = None,
         env: Mapping[str, str] = os.environ) -> dict[str, Any]:
    """Scan the commits `git rev-list <rev_args>` names and the `texts` ({label: text}). Never raises:
    {"status": "passed" | "refused" | "error", "commits", "patterns", "findings": [{"detector", "rule",
    "where"}], "error"}. The denylist and gitleaks are found first, so a missing one refuses even
    when there is nothing to scan."""
    result: dict[str, Any] = {"status": "error", "commits": 0, "patterns": 0, "findings": [], "error": ""}
    try:
        patterns = load_denylist(env)
        result["patterns"] = len(patterns)
        exe = _gitleaks(env)
        config = _config(config_root)
        findings: list[dict[str, str]] = []
        if rev_args:
            commits, findings = _scan_commits(git or _default_git(Path(repo), git_env), list(rev_args), patterns)
            result["commits"] = len(commits)
            if commits:
                findings += _gitleaks_commits(exe, Path(repo), list(rev_args), config, git_env, patterns)
        given = {str(label): str(text) for label, text in (texts or {}).items() if text and str(text).strip()}
        if given:
            findings += _scan_texts(given, patterns)
            findings += _gitleaks_texts(exe, given, config)
        result["findings"] = _unique(findings)
        result["status"] = "refused" if result["findings"] else "passed"
    except ScanError as exc:
        result.update(status="error", findings=[], error=str(exc))
    except Exception as exc:  # noqa: BLE001 — fail closed, and never with the exception's own text
        result.update(status="error", findings=[], error=f"the scan failed ({type(exc).__name__})")
    return result


def summary(result: Mapping[str, Any]) -> str:
    """The one line a person reads: passed with its counts, the redacted findings, the error, or skipped."""
    status = result.get("status")
    if status == "passed":
        return f"{GATE}: passed (gitleaks {result.get('commits', 0)} commits, denylist {result.get('patterns', 0)} patterns)"
    if status == "skipped":
        return f"{GATE}: skipped ({result.get('why', '')})"
    if status == "refused":
        findings = list(result.get("findings") or [])
        shown = "; ".join(f"{item['rule']} at {item['where']}" for item in findings[:SHOWN])
        return f"{GATE}: refused: {shown}" + (f" and {len(findings) - SHOWN} more" if len(findings) > SHOWN else "")
    return f"{GATE}: refused: {result.get('error') or 'the scan failed'}"


# ---------------------------------------------------------------- the gate

def visibility(layer: Any) -> str:
    return str((layer.ir.get("forge") or {}).get("visibility") or "public")


def has_destination(layer: Any) -> bool:
    """Whether anything of this layer leaves the machine through its forge or its #:remote."""
    forge = layer.ir.get("forge") or {}
    return forge.get("kind") in ("github", "forgejo") or bool(forge.get("remote"))


def _app_root(layer: Any) -> Path | None:
    """The application's main checkout (where the allow-list is read), when the layer has one."""
    root = getattr(layer, "app_root", None)
    return Path(root) if root else None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def gate(layer: Any, state: Any, step: str, *, repo: Path, rev_args: list[str] | None = None,
         texts: Mapping[str, str] | None = None, what: str = "", git: Git | None = None,
         git_env: Mapping[str, str] | None = None, fail: Callable[[str], BaseException] | None = None) -> dict[str, Any]:
    """Scan, record, and refuse: raises `fail(summary)` (else StepFailed(step, summary)) unless the scan
    passed or the layer's forge is declared private. The record is state.privacy and one privacy.scan
    event; `what` says what was about to leave (never a name)."""
    if visibility(layer) == "private":
        result: dict[str, Any] = {"status": "skipped", "why": PRIVATE_WHY}
    else:
        result = scan(repo, rev_args=rev_args, texts=texts, config_root=_app_root(layer), git=git, git_env=git_env)
    line = summary(result)
    status = str(result["status"])
    if state is not None:
        record = {"step": step, "what": what, "status": status, "commits": int(result.get("commits") or 0),
                  "patterns": int(result.get("patterns") or 0), "findings": list(result.get("findings") or []),
                  **({"why": result["why"]} if status == "skipped" else {"error": str(result.get("error") or "")}),
                  "at": _now()}
        earlier = list((getattr(state, "privacy", None) or {}).get("scans") or [])
        state.privacy = {"status": status, "summary": line, "scans": [*earlier, record]}
        state.save(layer.layer_dir)
    events.say(f"[adw {state.adw_id}] {line}" if state is not None else line, "privacy.scan", step=step, what=what,
               status=status, commits=int(result.get("commits") or 0), patterns=int(result.get("patterns") or 0),
               findings=list(result.get("findings") or []))
    if status in ("refused", "error"):
        raise fail(line) if fail is not None else StepFailed(step, line)
    return result


def before_push(layer: Any, state: Any, step: str, *, repo: Path, remote: str, commit: str, name: str,
                label: str = "branch name", base: str = "", texts: Mapping[str, str] | None = None,
                fail: Callable[[str], BaseException] | None = None) -> dict[str, Any]:
    """The gate for one `git push` of `commit` as `name`: the commits after `base` when it is known,
    else those the remote's tracking refs do not hold (stale tracking refs make the scan larger,
    never smaller), plus the name and the `texts` that go with the push. The identity guard runs
    first, whatever the forge's visibility."""
    refspec = f"{commit}:{'refs/tags/' if label == 'tag name' else 'refs/heads/'}{name}"
    try:
        identity_guard.check_push(Path(repo), remote, [refspec], allow=identity_guard.allowlist(layer), base=base)
    except StepFailed as exc:
        if fail is not None:
            raise fail(str(exc)) from None
        raise
    rev_args = [f"{base}..{commit}"] if base else [commit, "--not", f"--remotes={remote}" if remote else "--remotes"]
    return gate(layer, state, step, repo=Path(repo), rev_args=rev_args, texts={label: name, **dict(texts or {})},
                what=f"push of {label}", fail=fail)


# ---------------------------------------------------------------- around ship.py (protected)

def _sandbox_env(sandbox: Any) -> dict[str, str]:
    """gitsafe's pinned worktree environment plus its hardening options as environment configuration,
    for a program that runs git by itself (gitleaks)."""
    env = gitsafe.worktree_env(sandbox)
    options = [gitsafe.HARDENING[index + 1] for index in range(0, len(gitsafe.HARDENING), 2)]
    env["GIT_CONFIG_COUNT"] = str(len(options))
    for index, option in enumerate(options):
        key, _, value = option.partition("=")
        env[f"GIT_CONFIG_KEY_{index}"] = key
        env[f"GIT_CONFIG_VALUE_{index}"] = value
    return env


def _gate_run(layer: Any, state: Any, step: str, sandbox: Any, texts: Mapping[str, str], what: str) -> dict[str, Any]:
    """The gate over the run's commits (default branch..HEAD of its worktree) and `texts`."""
    worktree = Path(state.worktree)
    base = f"refs/heads/{layer.default_branch}"
    git_env = _sandbox_env(sandbox) if sandbox is not None else None
    git = _default_git(worktree, git_env)
    # the two refs ship.py pushes: the run's branch (_push_branch) and the default branch (_merge_via_remote)
    identity_guard.check_push(worktree, "origin", [f"HEAD:refs/heads/{state.branch}", f"HEAD:refs/heads/{layer.default_branch}"],
                              allow=identity_guard.allowlist(layer), git_env=git_env)
    result = gate(layer, state, step, repo=worktree, rev_args=[f"{base}..HEAD"], texts=texts, what=what,
                  git=git, git_env=git_env)
    if result["status"] == "passed" and not result["commits"]:
        # a scan that saw no commit is only right when the run has none: HEAD is contained in the base
        contained = git(["merge-base", "--is-ancestor", "HEAD", base])
        if contained.returncode != 0:
            line = f"{GATE}: refused: the scan saw none of the run's commits"
            state.privacy.update(status="error", summary=line)
            state.save(layer.layer_dir)
            raise StepFailed(step, line)
    return result


def before_ship(layer: Any, state: Any, step: Mapping[str, Any], env_stack: Any) -> None:
    """Called right before ship.ship: commits what is pending exactly as ship would, then scans what
    ship is about to push and post (the commits, the branch name, the title, the commit subject and the
    PR body as ship writes it). A layer that pushes nowhere is not gated: nothing leaves."""
    if not has_destination(layer) or env_stack.read_only or not state.worktree:
        return
    from . import delivery, ship

    sandbox = getattr(env_stack, "sandbox", None)
    with gitsafe.session(sandbox) if sandbox is not None else contextlib.nullcontext():
        ship.commit_pending(Path(state.worktree), state, delivery._never_commit(layer, state), sandbox)
        _gate_run(layer, state, str(step["name"]), sandbox, {
            "branch name": state.branch, "PR title": ship._title(state, layer),
            "commit subject": f"{ship._title(state)} [adw {state.adw_id}]",
            "PR body": ship.pr_body(layer, state, str(step.get("message") or ""))}, "ship")


def before_handoff(layer: Any, state: Any, adw: Mapping[str, Any], env_stack: Any, failure: BaseException) -> bool:
    """Called right before ship.handoff; never raises. True: the handoff may go on (it was scanned and
    passed, or it decides by itself that nothing is handed over). False: the scan refused, nothing is
    pushed and no pull request is opened; state.ship["handoff_skipped"] says why."""
    try:
        from . import delivery, ship

        if not any(item.get("kind") == "ship" for item in adw.get("steps", [])):
            return True
        step, kind, reason = ship.stopped_at(state, adw, failure)
        if kind == "ship":
            return True
        if (isinstance(failure, StepFailed) and failure.step == gitsafe.INTEGRITY) or reason.startswith(f"{gitsafe.INTEGRITY}:"):
            return True
        if env_stack.read_only or not state.worktree or not Path(state.worktree).is_dir():
            return True
        if not has_destination(layer):
            return True
        sandbox = getattr(env_stack, "sandbox", None)
        subject = f"{ship._title(state)} (stopped at {step}; needs a human) [adw {state.adw_id}]"
        with gitsafe.session(sandbox) if sandbox is not None else contextlib.nullcontext():
            ship.commit_pending(Path(state.worktree), state, delivery._never_commit(layer, state), sandbox, message=subject)
            _gate_run(layer, state, "handoff", sandbox, {
                "branch name": state.branch, "PR title": f"{ship.HANDOFF_TITLE} {ship._title(state, layer)}",
                "commit subject": subject, "PR body": ship.handoff_body(layer, state, step, kind, reason)}, "handoff")
        return True
    except StepFailed as exc:
        if exc.step == gitsafe.INTEGRITY:
            # a tampered sandbox: nothing was scanned and nothing is handed over; the record is the
            # integrity failure itself, as when the handoff meets it
            with contextlib.suppress(Exception):
                state.ship["handoff_error"] = str(exc)[:2000]
            refused = f"{GATE}: refused: {gitsafe.INTEGRITY} failure, the worktree is left for inspection"
        elif exc.step == identity_guard.STEP:
            refused = f"{exc.step}: {exc.reason}"
        else:
            refused = exc.reason if exc.reason.startswith(f"{GATE}: refused") else f"{GATE}: refused: the scan failed (StepFailed)"
    except Exception as exc:  # noqa: BLE001 — fail closed: a handoff that was not scanned does not happen
        refused = f"{GATE}: refused: the scan failed ({type(exc).__name__})"
    with contextlib.suppress(Exception):
        state.ship["handoff_skipped"] = refused
    return False


# ---------------------------------------------------------------- the forge client

GUARDED = {
    "create_pr": {"branch": "branch name", "title": "PR title", "body": "PR body"},
    "update_pr": {"title": "PR title", "body": "PR body"},
    "create_issue": {"title": "issue title", "body": "issue body"},
    "comment": {"body": "comment"},
    "edit_comment": {"body": "comment"},
}


def guard(client: Any, layer: Any, error: Callable[[str], BaseException]) -> Any:
    """The client with its text-writing methods (GUARDED) scanning their text first: a refusal raises
    `error(summary)` (forge.ForgeError) and the original method is not called. Unchanged for a `none`
    forge and for a forge declared private."""
    if getattr(client, "kind", "none") == "none" or visibility(layer) == "private":
        return client
    for name, labels in GUARDED.items():
        original = getattr(client, name, None)
        if callable(original):
            setattr(client, name, _guarded(original, name, labels, layer, error))
    return client


def _guarded(original: Callable[..., Any], name: str, labels: Mapping[str, str], layer: Any,
             error: Callable[[str], BaseException]) -> Callable[..., Any]:
    signature = inspect.signature(original)

    def scanned(*args: Any, **kwargs: Any) -> Any:
        given = signature.bind(*args, **kwargs).arguments   # a wrong call fails here as it would in the method
        texts = {label: str(given[parameter]) for parameter, label in labels.items() if given.get(parameter)}
        gate(layer, None, "forge", repo=_app_root(layer) or Path("."), texts=texts, what=name, fail=error)
        return original(*args, **kwargs)

    scanned.__name__ = name
    scanned.__doc__ = original.__doc__
    return scanned
