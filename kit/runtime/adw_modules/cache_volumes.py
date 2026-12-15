"""Shared cache volumes (`#:caches`): owned by the run user without a chown on every start, and bounded.

Why no `:U`. Each cache is one named volume, `al-cache-<name>`, shared by every run of every
layer on the host. Podman's `:U` mount option chowns a volume recursively on every container
start, whether or not its ownership is already right. A uv cache of a million files takes minutes
to walk, longer than the container start timeout, and every other podman command waits behind it
on podman's lock. So the ownership is checked here instead, once per process: the volume's top
directory only (one stat, never a walk). When it is not owned by the host user (uid 0 in the
rootless namespace, which `--userns=keep-id` maps to the run user), it is fixed once with
`podman unshare chown -R 0:0`; a plain host `chown` cannot reach sub-uids.

Bounded. Nothing else ever removes from these volumes, so the uv cache is pruned
(`uv cache prune`, by the host's uv) when it passes `AL_CACHE_MAX_GB` (default 20, `0` = never),
at most once a day (a stamp file in the volume), and only when no run holds uv's cache lock. A
prune never fails a run.

Standard library only.
"""
from __future__ import annotations

import fcntl
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Callable

from .errors import StepFailed

MAX_BYTES_DEFAULT = 20 * 1024 ** 3
PRUNE_EVERY_SECONDS = 24 * 3600
STAMP = ".al-prune-checked"

_owned: set[str] = set()


def volume(name: str) -> str:
    return f"al-cache-{name}"


def _inspect(name: str) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(["podman", "volume", "inspect", "--format", "{{.Mountpoint}}", volume(name)],
                              capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None


def mountpoint(name: str) -> Path | None:
    """The host directory of the volume al-cache-<name>, created when missing; None when podman fails."""
    result = _inspect(name)
    if result is None:
        return None
    if result.returncode:
        try:
            subprocess.run(["podman", "volume", "create", volume(name)], capture_output=True, text=True,
                           timeout=60, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return None
        result = _inspect(name)
        if result is None or result.returncode:
            return None
    path = (result.stdout or "").strip()
    return Path(path) if path else None


def _owner(path: Path) -> int:
    return os.stat(path).st_uid


def ensure_owned(name: str, say: Callable[[str], object] = print) -> None:
    """The volume's top directory is owned by the host user; fixed once (recursively) when not.
    Memoized per process. Raises StepFailed("preflight", …) when the fix fails."""
    if name in _owned:
        return
    path = mountpoint(name)
    if path is None:
        return   # podman itself fails: the container start reports that
    try:
        owner = _owner(path)
    except OSError:
        return
    if owner != os.getuid():
        say(f"cache volume {volume(name)} is not owned by the run user: fixing it once "
            f"(podman unshare chown -R 0:0 {path})")
        try:
            result = subprocess.run(["podman", "unshare", "chown", "-R", "0:0", str(path)],
                                    capture_output=True, text=True, timeout=None, check=False)
        except OSError as exc:
            raise StepFailed("preflight", f"cache volume {volume(name)}: chown failed: {exc}") from exc
        if result.returncode:
            raise StepFailed("preflight", f"cache volume {volume(name)}: chown failed: "
                                          f"{(result.stderr or '').strip() or f'exit {result.returncode}'}")
    _owned.add(name)


def cap_bytes() -> int:
    """AL_CACHE_MAX_GB as bytes (a float; 0 turns pruning off; an invalid value gives the default)."""
    raw = os.environ.get("AL_CACHE_MAX_GB", "").strip()
    if not raw:
        return MAX_BYTES_DEFAULT
    try:
        value = float(raw)
    except ValueError:
        return MAX_BYTES_DEFAULT
    if value < 0 or value != value:
        return MAX_BYTES_DEFAULT
    return int(value * 1024 ** 3)


def prune_uv(say: Callable[[str], object] = print) -> str:
    """Prune the uv cache volume when it is over the cap, at most daily, when no run holds its lock.
    Returns what it did: off, no uv, recent, under cap, locked, pruned or failed: …. Never raises."""
    try:
        return _prune_uv(say)
    except Exception as exc:   # a failed prune never fails a run
        return f"failed: {exc}"


def _prune_uv(say: Callable[[str], object]) -> str:
    cap = cap_bytes()
    if cap <= 0:
        return "off"
    uv = shutil.which("uv")
    if not uv:
        return "no uv"
    path = mountpoint("uv")
    if path is None:
        return "failed: no volume al-cache-uv"
    stamp = path / STAMP
    try:
        if time.time() - stamp.stat().st_mtime < PRUNE_EVERY_SECONDS:
            return "recent"
    except FileNotFoundError:
        pass
    stamp.touch()
    try:
        du = subprocess.run(["du", "-sb", str(path)], capture_output=True, text=True, timeout=120, check=False)
    except subprocess.TimeoutExpired:
        return "failed: du timed out"
    try:
        size = int((du.stdout or "").split()[0])   # a file du cannot read still leaves a total
    except (IndexError, ValueError):
        return f"failed: du: {(du.stderr or '').strip() or 'no output'}"
    if size <= cap:
        return "under cap"
    with open(path / ".lock", "a+") as handle:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            say("uv cache in use by another run: prune skipped")
            return "locked"
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    try:
        result = subprocess.run(["uv", "cache", "prune", "--cache-dir", str(path)], capture_output=True, text=True,
                                timeout=600, check=False)
    except subprocess.TimeoutExpired:
        return "failed: uv cache prune timed out"
    if result.returncode:
        return f"failed: uv cache prune: {(result.stderr or '').strip() or f'exit {result.returncode}'}"
    return "pruned"
