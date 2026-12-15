"""A fake program a test writes and runs at once must not fail with "Text file busy" (ETXTBSY).

When the test process opens a file for writing, a child that another thread forks at that moment (a
dashboard server's workers start subprocesses in the background) holds a copy of the writable
descriptor until it execs, and the kernel refuses to exec the file meanwhile. `fork_during_writes`
makes that deterministic: every open for writing in this process starts a child that holds the
descriptor. tests/fake_exec.py's write_executable writes in a child process instead, so the test
process never holds such a descriptor; every test tree writes its executables with it."""
from __future__ import annotations

import ast
import builtins
import errno
import io
import os
import subprocess
from pathlib import Path

import pytest

import conftest
import fake_podman
import test_sandbox_clis
from fake_exec import write_executable

ROOT = Path(__file__).resolve().parents[2]
TREES = ("tests/tools", "kit/runtime/tests", "kit/dashboard/tests")
MARKER = "# a directory, never exec'd"
SCRIPT = "#!/bin/sh\necho ok\n"


@pytest.fixture
def fork_during_writes(monkeypatch):
    """Every open for writing in this process leaves a child holding the writable descriptor, as a fork
    from another thread during the write would until that child execs."""
    real_open = io.open
    children: list[subprocess.Popen] = []

    def opener(file, mode="r", *args, **kwargs):
        f = real_open(file, mode, *args, **kwargs)
        # a file opened by name; not an fd that subprocess wraps for a pipe (holding a pipe's write end
        # for 30 s would only keep a child's stdin open, which is not the race this models)
        if not isinstance(file, int) and any(c in mode for c in "wax+"):
            children.append(subprocess.Popen(["sleep", "30"], pass_fds=[f.fileno()]))
        return f

    monkeypatch.setattr(io, "open", opener)
    monkeypatch.setattr(builtins, "open", opener)
    yield children
    for child in children:
        child.kill()
        child.wait()


def _sh(command: str, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["sh", "-c", f"{command} || echo fallback"], capture_output=True, text=True,
                          env={**os.environ, **(env or {})}, timeout=60)


def test_a_script_written_in_this_process_is_busy_while_a_forked_child_holds_it(tmp_path, fork_during_writes):
    script = tmp_path / "busy"
    script.write_text(SCRIPT)
    script.chmod(0o755)
    assert fork_during_writes, "the write left a child holding the descriptor"
    with pytest.raises(OSError) as raised:
        subprocess.run([str(script)], capture_output=True, timeout=30)
    assert raised.value.errno == errno.ETXTBSY
    cp = _sh(str(script))
    assert cp.stdout.strip() == "fallback", cp.stderr


def _write_executable(tmp_path):
    return [str(write_executable(tmp_path / "prog", SCRIPT))], {}, "ok"


def _stub_bin(tmp_path):
    return [str(conftest.stub_bin(tmp_path, "prog", SCRIPT) / "prog")], {}, "ok"


def _fake_podman(tmp_path):
    (tmp_path / "bin").mkdir()
    return [str(fake_podman.install(tmp_path / "bin", tmp_path / "state")), "--version"], {}, "podman version 5.0.0-fake"


def _fake_curl(tmp_path):
    out = tmp_path / "out"
    return [str(test_sandbox_clis._fake_curl(tmp_path) / "curl"), "-o", str(out)], {"FAKE_CURL_BODY": "the body"}, out


@pytest.mark.parametrize("builder", [_write_executable, _stub_bin, _fake_podman, _fake_curl],
                         ids=["write_executable", "stub_bin", "fake_podman.install", "_fake_curl"])
def test_write_executable_runs_at_once_while_forks_hold_every_write(tmp_path, fork_during_writes, builder):
    argv, env, expected = builder(tmp_path)
    full_env = {**os.environ, **env}
    direct = subprocess.run(argv, capture_output=True, text=True, env=full_env, timeout=60)
    assert direct.returncode == 0, direct.stderr
    if isinstance(expected, Path):
        assert expected.read_text() == env["FAKE_CURL_BODY"]
        expected.unlink()
    else:
        assert direct.stdout.strip() == expected
    through_sh = _sh(" ".join(argv), env)
    assert "fallback" not in through_sh.stdout, through_sh.stderr
    if isinstance(expected, Path):
        assert expected.read_text() == env["FAKE_CURL_BODY"]
    else:
        assert through_sh.stdout.strip() == expected


def _exec_bit_chmods(path: Path) -> list[str]:
    source = path.read_text(encoding="utf-8")
    lines = source.splitlines()
    found = []
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "chmod"):
            continue
        modes = [k.value for k in node.keywords if k.arg == "mode"] or node.args[-1:]
        mode = modes[0] if modes else None
        if (isinstance(mode, ast.Constant) and isinstance(mode.value, int) and mode.value & 0o111
                and MARKER not in lines[node.lineno - 1]):
            found.append(f"{path.relative_to(ROOT)}:{node.lineno}: {lines[node.lineno - 1].strip()}")
    return found


def test_no_test_makes_a_file_executable_in_process():
    # this file is left out: its first test makes a file executable in-process on purpose, to show the race
    this = Path(__file__).resolve()
    found = [site for tree in TREES for path in sorted((ROOT / tree).rglob("*.py"))
             if path.resolve() != this for site in _exec_bit_chmods(path)]
    assert not found, ("write these with tests/fake_exec.py's write_executable (or mark a directory with "
                       f"`{MARKER}`):\n" + "\n".join(found))
