"""The Toolchain view of a layer (tests/toolchain_fixtures.py): this machine's tool directories from
agents/settings/toolchain.json with their state, the cmds that use a host tool, a broken file as an
error, and the reader and writer that mirror kit/runtime/adw_modules/cmdenv.py."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

import dashboard as d
import toolchain_fixtures as tf


def view_of(site: dict, read_only: bool = False) -> dict:
    layer = d.load_layer(site["layer"], set())
    assert layer is not None
    return layer.toolchain_view(read_only)


def test_view_lists_tools_and_the_cmds_that_use_them(tmp_path: Path) -> None:
    tool = tmp_path / "tool"
    tool.mkdir()
    view = view_of(tf.build_toolchain_site(tmp_path / "site", tools={tf.TOOL: str(tool)}))
    assert view["tools"] == [{"name": "py", "dir": str(tool), "shown": str(tool), "state": "ok"}]
    assert view["used"] == [{"cmd": "test", "tool": "py", "configured": True}]
    assert view["writable"] is True and view["error"] == ""
    unset = view_of(tf.build_toolchain_site(tmp_path / "unset"))
    assert unset["tools"] == [] and unset["used"] == [{"cmd": "test", "tool": "py", "configured": False}]
    assert view_of(tf.build_toolchain_site(tmp_path / "ro"), read_only=True)["writable"] is False


def test_view_marks_a_missing_directory(tmp_path: Path) -> None:
    view = view_of(tf.build_toolchain_site(tmp_path / "site", tools={tf.TOOL: str(tmp_path / "gone")}))
    assert view["tools"][0]["state"] == "missing"
    if os.geteuid() == 0:
        pytest.skip("root can enter any directory")
    closed = tmp_path / "closed"
    closed.mkdir()
    closed.chmod(0o600)
    try:
        view = view_of(tf.build_toolchain_site(tmp_path / "closed-site", tools={tf.TOOL: str(closed)}))
        assert view["tools"][0]["state"] == "not executable"
    finally:
        closed.chmod(0o700)  # a directory, never exec'd


def test_view_shortens_the_home_directory(tmp_path: Path, monkeypatch) -> None:
    tool = tmp_path / "home" / "bin"
    tool.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    view = view_of(tf.build_toolchain_site(tmp_path / "site", tools={tf.TOOL: str(tool)}))
    assert view["tools"][0]["shown"] == "~/bin"
    assert view["tools"][0]["dir"] == str(tool)


def test_broken_file_is_an_error_not_used(tmp_path: Path) -> None:
    site = tf.build_toolchain_site(tmp_path / "site")
    path = site["layer"] / d.TOOLCHAIN_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("not json")
    view = view_of(site)
    assert "agents/settings/toolchain.json" in view["error"]
    assert view["tools"] == []
    assert view["used"] == [{"cmd": "test", "tool": "py", "configured": False}]


def test_write_then_reset_removes_the_file(tmp_path: Path) -> None:
    d.write_toolchain_setting(tmp_path, {"py": "/path/to/python/bin"})
    path = tmp_path / d.TOOLCHAIN_FILE
    assert d.read_toolchain_setting(tmp_path) == {"py": "/path/to/python/bin"}
    d.write_toolchain_setting(tmp_path, {})
    assert not path.exists()
    assert not list(path.parent.glob(".toolchain.*.tmp"))
    d.check_tool_entry("py", "/path/to/python/bin")
    for name, directory in (("py", "relative/bin"), ("Bad Name", "/x"), ("py", "/x\n/y"),
                            ("py", "/" + "x" * 1024)):
        with pytest.raises(ValueError):
            d.check_tool_entry(name, directory)
