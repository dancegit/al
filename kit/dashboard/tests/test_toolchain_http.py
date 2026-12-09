"""The Toolchain card's server side on a real server (tests/toolchain_fixtures.py): the snapshot and the
layer carry the view; POST /api/toolchain sets and resets one entry of the layer's untracked
agents/settings/toolchain.json behind every write guard, and refuses anything else."""
from __future__ import annotations

from pathlib import Path
from typing import Iterator

import pytest

import dashboard as d
import toolchain_fixtures as tf
from conftest import Running, start_server, stop_server
from test_model_settings import post

PATH = "/api/toolchain"


@pytest.fixture()
def site(tmp_path: Path) -> dict:
    return tf.build_toolchain_site(tmp_path / "site")


@pytest.fixture()
def server(site) -> Iterator[Running]:
    running = start_server(["--layer", str(site["layer"])])
    try:
        yield running
    finally:
        stop_server(running)


@pytest.fixture()
def tool(tmp_path: Path) -> str:
    directory = tmp_path / "tool"
    directory.mkdir()
    return str(directory)


def setting(site: dict) -> Path:
    return site["layer"] / d.TOOLCHAIN_FILE


def nothing_written(site: dict) -> bool:
    return not setting(site).exists() and not list(setting(site).parent.glob(".toolchain.*"))


def test_snapshot_and_layer_carry_the_toolchain(server, site):
    for view in (server.json("/api/snapshot")["layers"][0]["toolchain"],
                 server.json(f"/api/layer?layer={tf.NAME}")["layer"]["toolchain"]):
        assert view["used"] == [{"cmd": "test", "tool": "py", "configured": False}]
        assert view["tools"] == [] and view["writable"] is True


def test_set_and_reset_an_entry(server, site, tool):
    status, data = post(server, {"layer": tf.NAME, "name": "py", "dir": tool}, path=PATH)
    assert status == 200 and data["ok"] is True
    assert data["toolchain"]["tools"][0]["state"] == "ok"
    assert data["toolchain"]["used"] == [{"cmd": "test", "tool": "py", "configured": True}]
    assert setting(site).read_text() == d.render_toolchain({"py": tool})
    status, data = post(server, {"layer": tf.NAME, "name": "py", "reset": True}, path=PATH)
    assert status == 200 and data["ok"] is True and data["toolchain"]["tools"] == []
    assert nothing_written(site)


@pytest.mark.parametrize("body", [
    {"layer": tf.NAME, "name": "py", "dir": "/x", "extra": 1},
    {"layer": tf.NAME, "name": "py", "dir": "relative/bin"},
    {"layer": tf.NAME, "name": "Bad Name", "dir": "/x"},
    {"layer": tf.NAME, "name": "py", "dir": "/x", "reset": True},
    {"layer": tf.NAME, "name": "py", "dir": 3},
])
def test_invalid_entries_are_400(server, site, body):
    status, data = post(server, body, path=PATH)
    assert status == 400 and data["error"]
    assert nothing_written(site)


def test_unknown_layer_is_404(server, site):
    assert post(server, {"layer": "nope", "name": "py", "dir": "/x"}, path=PATH)[0] == 404
    assert nothing_written(site)


def test_write_guard_and_read_only_refuse(server, site, tool):
    body = {"layer": tf.NAME, "name": "py", "dir": tool}
    assert post(server, body, path=PATH, X_AL_Dashboard=None)[0] == 403
    assert post(server, body, path=PATH, Origin="http://evil.example")[0] == 403
    running = start_server(["--layer", str(site["layer"]), "--token", "t0k"])
    try:
        assert post(running, body, path=f"{PATH}?token=t0k")[0] == 401
    finally:
        stop_server(running)
    running = start_server(["--layer", str(site["layer"]), "--read-only"])
    try:
        status, data = post(running, body, path=PATH)
        assert status == 403 and data["error"] == "the dashboard was started with --read-only"
    finally:
        stop_server(running)
    assert nothing_written(site)


def test_get_is_405(server, site):
    assert server.get(PATH)[0] == 405
