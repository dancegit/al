"""Shared cache volumes are owned right without a chown on every start, and the uv cache is bounded
(adw_modules/cache_volumes.py).

podman is faked: a recorder in place of cache_volumes.subprocess.run that answers `volume inspect`
with a temporary directory as the volume's mountpoint. du and flock are real."""
from __future__ import annotations

import fcntl
import os
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from adw_modules import cache_volumes
from adw_modules.errors import StepFailed


class _FakePodman:
    def __init__(self, mountpoint: Path, chown_error: str = "", on_chown=None) -> None:
        self.mountpoint, self.chown_error, self.on_chown = mountpoint, chown_error, on_chown
        self.calls: list[list[str]] = []
        self.real = subprocess.run

    def __call__(self, argv, **kwargs):
        self.calls.append(list(argv))
        if argv[:3] == ["podman", "volume", "inspect"]:
            return SimpleNamespace(returncode=0, stdout=f"{self.mountpoint}\n", stderr="")
        if argv[:3] == ["podman", "unshare", "chown"]:
            if self.chown_error:
                return SimpleNamespace(returncode=1, stdout="", stderr=self.chown_error)
            if self.on_chown:
                self.on_chown()
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if argv[:3] == ["uv", "cache", "prune"]:
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return self.real(argv, **kwargs)

    def chowns(self) -> list[list[str]]:
        return [call for call in self.calls if call[:3] == ["podman", "unshare", "chown"]]

    def prunes(self) -> list[list[str]]:
        return [call for call in self.calls if call[:3] == ["uv", "cache", "prune"]]


@pytest.fixture
def volume(tmp_path: Path, monkeypatch) -> tuple[Path, _FakePodman]:
    monkeypatch.setattr(cache_volumes, "_owned", set())
    monkeypatch.delenv("AL_CACHE_MAX_GB", raising=False)
    mountpoint = tmp_path / "al-cache-demo" / "_data"
    mountpoint.mkdir(parents=True)
    fake = _FakePodman(mountpoint)
    monkeypatch.setattr(cache_volumes.subprocess, "run", fake)
    monkeypatch.setattr(cache_volumes.shutil, "which", lambda name: f"/usr/bin/{name}")
    return mountpoint, fake


def test_a_volume_of_the_right_owner_is_never_chowned(volume) -> None:
    mountpoint, fake = volume
    for index in range(20_000):
        (mountpoint / f"f{index}").touch()
    started = time.monotonic()
    cache_volumes.ensure_owned("demo", say=lambda text: None)
    assert time.monotonic() - started < 1
    assert fake.chowns() == []
    assert [call for call in fake.calls if call[:3] == ["podman", "volume", "inspect"]] == [
        ["podman", "volume", "inspect", "--format", "{{.Mountpoint}}", "al-cache-demo"]]


def test_a_volume_of_the_wrong_owner_is_chowned_once(volume, monkeypatch) -> None:
    mountpoint, fake = volume
    owner = {"uid": os.getuid() + 1}
    fake.on_chown = lambda: owner.update(uid=os.getuid())
    monkeypatch.setattr(cache_volumes, "_owner", lambda path: owner["uid"])
    said: list[str] = []
    cache_volumes.ensure_owned("demo", say=said.append)
    assert fake.chowns() == [["podman", "unshare", "chown", "-R", "0:0", str(mountpoint)]]
    assert said and "al-cache-demo" in said[0] and "fixing it once" in said[0]
    cache_volumes._owned.clear()
    cache_volumes.ensure_owned("demo", say=said.append)
    assert len(fake.chowns()) == 1


def test_a_failed_chown_names_the_volume_and_keeps_stderr(volume, monkeypatch) -> None:
    mountpoint, fake = volume
    fake.chown_error = "e" * 999 + "!"
    monkeypatch.setattr(cache_volumes, "_owner", lambda path: os.getuid() + 1)
    with pytest.raises(StepFailed) as raised:
        cache_volumes.ensure_owned("demo", say=lambda text: None)
    assert raised.value.step == "preflight"
    assert "al-cache-demo" in raised.value.reason and fake.chown_error in raised.value.reason


def test_prune_skips_while_another_run_holds_the_lock(volume, monkeypatch) -> None:
    mountpoint, fake = volume
    (mountpoint / "blob").write_bytes(b"x" * 10_000)
    monkeypatch.setenv("AL_CACHE_MAX_GB", "0.000001")
    said: list[str] = []
    with open(mountpoint / ".lock", "a+") as holder:
        fcntl.flock(holder.fileno(), fcntl.LOCK_EX)
        assert cache_volumes.prune_uv(say=said.append) == "locked"
        fcntl.flock(holder.fileno(), fcntl.LOCK_UN)
    assert fake.prunes() == [] and said == ["uv cache in use by another run: prune skipped"]
    (mountpoint / cache_volumes.STAMP).unlink()
    assert cache_volumes.prune_uv(say=said.append) == "pruned"
    assert fake.prunes() == [["uv", "cache", "prune", "--cache-dir", str(mountpoint)]]


def test_prune_waits_a_day_and_respects_the_cap(volume, monkeypatch) -> None:
    mountpoint, fake = volume
    stamp = mountpoint / cache_volumes.STAMP
    stamp.touch()
    assert cache_volumes.prune_uv() == "recent"
    old = time.time() - 2 * 24 * 3600
    os.utime(stamp, (old, old))
    assert cache_volumes.prune_uv() == "under cap"
    assert time.time() - stamp.stat().st_mtime < 60   # checked: the next look is a day away
    monkeypatch.setenv("AL_CACHE_MAX_GB", "0")
    os.utime(stamp, (old, old))
    assert cache_volumes.prune_uv() == "off"
    assert fake.prunes() == []


def test_the_cap_reads_al_cache_max_gb(monkeypatch) -> None:
    monkeypatch.setenv("AL_CACHE_MAX_GB", "1.5")
    assert cache_volumes.cap_bytes() == int(1.5 * 1024 ** 3)
    monkeypatch.setenv("AL_CACHE_MAX_GB", "lots")
    assert cache_volumes.cap_bytes() == cache_volumes.MAX_BYTES_DEFAULT
