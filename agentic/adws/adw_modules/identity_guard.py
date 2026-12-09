"""The identity guard (`identity-guard`): no push adds a commit with an identity outside the allowlist.

Before every push to a remote, the commits that push would add are listed (`<new> --not <the remote's
known value of that ref>`, else `<new> --not --remotes=<remote>`) and the author and committer email of
each must fully match one pattern of the allowlist: the layer's `forge.pushIdentities`, else `DEFAULT`
(GitHub's noreply addresses, al's own `adw@localhost` and GitHub's `noreply@github.com`).

Fail closed: an email outside the allowlist, a commit list that cannot be computed, an empty allowlist
or an entry that is not a valid regular expression refuses the push (`StepFailed("identity-guard",
"refused: …")`). Only what a push would add is checked: history already on the remote is neither
rewritten nor blocked.

Never echoes an email: a refusal names the commit (12 characters) and the field, nothing else, and
nothing here prints, logs or records an identity.

Called from privacy.before_push and privacy._gate_run, the two gates every push passes through.

Standard library only.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from . import gitsafe
from .errors import StepFailed

STEP = "identity-guard"
DEFAULT = (
    r"^[0-9]+\+[A-Za-z0-9-]+@users\.noreply\.github\.com$",
    r"^adw@localhost$",
    r"^noreply@github\.com$",
)
SHOWN = 10       # misses shown in one refusal
TIMEOUT = 300
_UNLISTED = "refused: the commits the push adds could not be listed"
_FIELDS = ("author", "committer")


def allowlist(layer: Any) -> list[str]:
    """The layer's `forge.pushIdentities`, else the shipped defaults (read at call time)."""
    forge = (getattr(layer, "ir", None) or {}).get("forge") or {}
    return list(forge.get("pushIdentities") or DEFAULT)


def _compiled(allow: Sequence[str]) -> list[re.Pattern[str]]:
    if not allow:
        raise StepFailed(STEP, "refused: the allowlist is empty")
    patterns = []
    for number, entry in enumerate(allow, start=1):
        try:
            if not isinstance(entry, str):
                raise TypeError
            patterns.append(re.compile(entry))
        except (re.error, TypeError, RecursionError, OverflowError):
            raise StepFailed(STEP, f"refused: push-identities entry {number} is not a valid regular expression") from None
    return patterns


def _git(app: Path, args: list[str], git_env: Mapping[str, str] | None) -> tuple[int, str]:
    """(exit code, stdout) of one git command; started with Popen itself, as privacy._program is, so a
    caller's replaced `subprocess.run` does not change what is checked."""
    with subprocess.Popen(["git", *gitsafe.HARDENING, "-C", str(app), *args],
                          env=None if git_env is None else dict(git_env), stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
        try:
            output, _ = process.communicate(timeout=TIMEOUT)
        except BaseException:
            process.kill()
            raise
    return process.returncode, (output or b"").decode("utf-8", "replace")


def _old_value(app: Path, remote: str, dst: str, base: str, git_env: Mapping[str, str] | None) -> str:
    """What the remote is known to hold at `dst`: `base` when given, else its tracking ref when it
    resolves to a commit, else "" (unknown)."""
    if base:
        return base
    if remote and dst.startswith("refs/heads/"):
        tracking = f"refs/remotes/{remote}/{dst[len('refs/heads/'):]}"
        code, _ = _git(app, ["rev-parse", "--verify", "-q", f"{tracking}^{{commit}}"], git_env)
        if code == 0:
            return tracking
    return ""


def check_push(app: Path, remote: str, refspecs: Iterable[str], *, allow: Sequence[str] | None = None,
               base: str = "", git_env: Mapping[str, str] | None = None) -> int:
    """Refuse (StepFailed(STEP, …)) a push of `refspecs` to `remote` from `app` that would add a commit
    whose author or committer email is outside `allow` (else DEFAULT). Returns how many commits were
    checked."""
    if remote == ".":
        return 0  # a push into the same repository sends nothing anywhere
    patterns = _compiled(list(allow) if allow is not None else list(DEFAULT))
    misses: list[str] = []
    checked = 0
    try:
        for refspec in refspecs:
            src, _, dst = refspec[1:].partition(":") if refspec.startswith("+") else refspec.partition(":")
            if not src:
                continue  # a deletion adds nothing
            old = _old_value(app, remote, dst or src, base, git_env)
            if old:
                exclude = [old]
            else:
                exclude = [f"--remotes={remote}" if remote else "--remotes"]
            code, output = _git(app, ["log", "--format=%H%x1f%ae%x1f%ce", src, "--not", *exclude], git_env)
            if code != 0:
                raise StepFailed(STEP, _UNLISTED)
            for line in output.splitlines():
                if not line:
                    continue
                fields = line.split("\x1f")
                if len(fields) != 3 or not re.fullmatch(r"[0-9a-f]{40,64}", fields[0]):
                    raise StepFailed(STEP, _UNLISTED)
                checked += 1
                for field, email in zip(_FIELDS, fields[1:]):
                    if not any(pattern.fullmatch(email) for pattern in patterns):
                        article = "an" if field == "author" else "a"
                        misses.append(f"commit {fields[0][:12]} has {article} {field} email outside the allowlist")
    except (OSError, subprocess.SubprocessError):
        raise StepFailed(STEP, _UNLISTED) from None
    if misses:
        more = len(misses) - SHOWN
        raise StepFailed(STEP, "refused: " + "; ".join(misses[:SHOWN]) + (f" and {more} more" if more > 0 else ""))
    return checked
