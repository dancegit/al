"""The grok login in an agent-inside run's container: `~/.grok/auth.json` read-only over a writable
tmpfs `~/.grok`, and `XAI_API_KEY` / `GROK_API_KEY` forwarded by name only (`-e NAME`), so a key
value never enters podman's argv or the run's records."""
from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from adw_modules import envs, sandbox
from adw_modules.ir import load
from adw_modules.runner import main
from adw_modules.state import ADWState
from test_agent_switch import ADW_ID, _switch_layer, fake_grok  # noqa: F401 — fake_grok is a fixture
from fake_exec import write_executable

SENTINEL = "xai-sentinel-mount-7c1f"


def _state(prompt: str = "Fix the important issue today") -> ADWState:
    # the run's switch chose grok: only such a run, or one whose layer declares a grok agent, gets grok
    return ADWState("1234abcd", "test", prompt=prompt, klass="bug", overrides={"agent": "grok"})


def _podman_layer(make_layer, **podman):
    option = {"id": "box", "kind": "podman", "agentInside": False, "baseImage": "debian", "cpus": "2", "memory": "4g",
              "network": "none", "packages": [], "setup": [], "status": "stable", "scope": "run", "caches": [],
              "credentials": [], **podman}
    return load(make_layer({"environments": [
        {"id": "wt", "kind": "worktree", "dir": "trees", "copyFiles": [], "portBase": 24100, "portsPerRun": 0,
         "keep": "always", "status": "stable"}, option]}))


def _fake_podman(monkeypatch):
    calls = []
    real_run = envs.subprocess.run
    def fake_run(argv, **kwargs):
        if argv[0] != "podman":
            return real_run(argv, **kwargs)
        calls.append(argv)
        return SimpleNamespace(returncode=0, stderr="", stdout="")
    monkeypatch.setattr(envs.subprocess, "run", fake_run)
    return calls


def _home(tmp_path: Path, monkeypatch, login: bool) -> Path:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    if login:
        (home / ".grok").mkdir(exist_ok=True)
        (home / ".grok" / "auth.json").write_text(json.dumps({"login": "file"}), encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    return home


def _adjacent(argv: list[str], first: str, second: str) -> bool:
    return any(argv[i] == first and argv[i + 1] == second for i in range(len(argv) - 1))


def test_grok_login_and_key_names_reach_the_agent_inside_argv(make_layer, monkeypatch, tmp_path) -> None:
    layer = _podman_layer(make_layer, agentInside=True, credentials=["claude"])
    calls = _fake_podman(monkeypatch)
    _home(tmp_path, monkeypatch, login=True)
    monkeypatch.setenv("XAI_API_KEY", SENTINEL)
    monkeypatch.delenv("GROK_API_KEY", raising=False)
    stack = envs.build(layer, _state(), ["wt", "box"])
    stack.setup()
    argv = stack.wrap_agent(["grok", "-p", "hi"])
    assert _adjacent(argv, "-e", "XAI_API_KEY")
    assert not any(SENTINEL in arg for call in [*calls, argv] for arg in call)
    assert "GROK_API_KEY" not in argv
    start = next(call for call in calls if call[:3] == ["podman", "run", "-d"])
    copy = layer.layer_dir / "agents" / "1234abcd" / "credentials" / "grok.json"
    tmpfs = start.index(f"type=tmpfs,destination={envs.CONTAINER_HOME}/.grok,tmpfs-mode=0700,tmpfs-size=1g,U=true")
    assert start[tmpfs - 1] == "--mount"
    assert not any("1777" in start[i + 1] for i, arg in enumerate(start[:-1])
                   if (arg == "--tmpfs" and start[i + 1].startswith(f"{envs.CONTAINER_HOME}/."))
                   or (arg == "--mount" and f"destination={envs.CONTAINER_HOME}/." in start[i + 1]))
    assert tmpfs < start.index(f"{copy}:{envs.CONTAINER_HOME}/.grok/auth.json:ro")
    stack.teardown(success=True)


def test_without_a_grok_login_only_the_key_name_is_forwarded(make_layer, monkeypatch, tmp_path) -> None:
    layer = _podman_layer(make_layer, agentInside=True, credentials=["claude"])
    calls = _fake_podman(monkeypatch)
    _home(tmp_path, monkeypatch, login=False)
    monkeypatch.setenv("XAI_API_KEY", SENTINEL)
    monkeypatch.delenv("GROK_API_KEY", raising=False)
    stack = envs.build(layer, _state(), ["wt", "box"])
    stack.setup()
    argv = stack.wrap_agent(["grok", "-p", "hi"])
    assert _adjacent(argv, "-e", "XAI_API_KEY")
    start = next(call for call in calls if call[:3] == ["podman", "run", "-d"])
    assert not any("/.grok" in arg for arg in start)
    assert not any(".grok" in start[i + 1] for i, arg in enumerate(start[:-1]) if arg in ("--tmpfs", "--mount"))
    assert not any(SENTINEL in arg for call in [*calls, argv] for arg in call)
    stack.teardown(success=True)


def _under_home(start: list[str]) -> list[int]:
    """Indices in a `podman run` argv of every mount whose destination is below CONTAINER_HOME."""
    below = f"{envs.CONTAINER_HOME}/"
    return [i + 1 for i, arg in enumerate(start[:-1])
            if (arg == "--tmpfs" and start[i + 1].startswith(below))
            or (arg == "--mount" and f"destination={below}" in start[i + 1])
            or (arg == "-v" and start[i + 1].split(":")[1].startswith(below))]


@pytest.mark.parametrize("login", ["grok", "claude"])
def test_a_mounted_login_gives_the_home_a_writable_tmpfs_of_its_own(make_layer, monkeypatch, tmp_path,
                                                                    login) -> None:
    layer = _podman_layer(make_layer, agentInside=True, credentials=["claude"])
    calls = _fake_podman(monkeypatch)
    home = _home(tmp_path, monkeypatch, login=login == "grok")
    if login == "claude":
        (home / ".claude").mkdir()
        (home / ".claude" / ".credentials.json").write_text(json.dumps({"login": "file"}), encoding="utf-8")
    stack = envs.build(layer, _state(), ["wt", "box"])
    stack.setup()
    stack.wrap_agent(["grok", "-p", "hi"])
    start = next(call for call in calls if call[:3] == ["podman", "run", "-d"])
    spec = f"{envs.CONTAINER_HOME}:rw,mode=1777,size={envs.DEFAULT_TMP_SIZE}"
    assert spec in start
    tmpfs = start.index(spec)
    assert start[tmpfs - 1] == "--tmpfs"
    below = _under_home(start)
    assert below and all(tmpfs < index for index in below)
    stack.teardown(success=True)

    # without a login, HOME stays on the container's /tmp: no tmpfs at CONTAINER_HOME itself
    calls.clear()
    bare = tmp_path / "bare-home"
    bare.mkdir()
    monkeypatch.setenv("HOME", str(bare))
    stack = envs.build(layer, ADWState("5678abcd", "test", prompt="no login here", klass="bug"), ["wt", "box"])
    stack.setup()
    stack.wrap_agent(["grok", "-p", "hi"])
    start = next(call for call in calls if call[:3] == ["podman", "run", "-d"])
    assert not any(start[i + 1].split(":")[0] == envs.CONTAINER_HOME
                   for i, arg in enumerate(start[:-1]) if arg == "--tmpfs")
    stack.teardown(success=True)


FAKE_PODMAN = """#!/usr/bin/env python3
import os, sys
with open(os.environ["FAKE_PODMAN_ARGV"], "a", encoding="utf-8") as log:
    log.write(" ".join(sys.argv[1:]) + "\\n")
args = sys.argv[1:]
if args[:1] == ["exec"]:
    rest = args[1:]
    for i, arg in enumerate(rest):
        if arg.startswith("al-"):
            rest = rest[i + 1:]
            break
    init = os.environ.get("FAKE_PODMAN_INIT", "/proc/1/comm")   # the container's process 1, not the host's
    rest = [arg.replace("/proc/1/comm", init) for arg in rest]
    os.execvp(rest[0], rest)
sys.exit(0)
"""


def _podman_environments(make_layer):
    """make_layer, with the run in a worktree plus an agent-inside podman environment."""
    box = {"id": "box", "kind": "podman", "agentInside": True, "baseImage": "debian", "cpus": "2", "memory": "4g",
           "network": "none", "packages": [], "setup": [], "status": "stable", "scope": "run", "caches": [],
           "credentials": ["claude"]}

    def factory(ir: dict) -> Path:
        ir = {**ir, "environments": [*ir["environments"], box],
              "adws": [{**adw, "environment": [*adw["environment"], "box"]} for adw in ir["adws"]]}
        layer_dir = make_layer(ir)
        (layer_dir / "env").mkdir(exist_ok=True)   # the run checks the sandbox image's source exists
        (layer_dir / "env" / "Containerfile").write_text("FROM debian\n", encoding="utf-8")
        return layer_dir
    return factory


def test_no_grok_key_value_in_records_of_a_chosen_grok_agent_inside_run(make_layer, fake_grok, monkeypatch,
                                                                         tmp_path) -> None:
    bindir = tmp_path / "podman-bin"
    bindir.mkdir()
    write_executable(bindir / "podman", FAKE_PODMAN)
    # the fake podman runs the sandbox preflight's `claude --version` on this host: give the "image" its
    # own agent CLI so the test does not depend on the host having one (CI runners have none)
    write_executable(bindir / "claude", "#!/bin/sh\necho '1.0.0 (Claude Code)'\n")
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    podman_log = tmp_path / "podman-argv.log"
    monkeypatch.setenv("FAKE_PODMAN_ARGV", str(podman_log))
    # the fake container's process 1 is an init, whatever the host's is: treat every host like one
    # whose process 1 (systemd, say) is not an init, and give the container an init of its own
    try:
        host_init = Path("/proc/1/comm").read_text(encoding="utf-8").strip()
    except OSError:
        host_init = ""
    monkeypatch.setattr(sandbox, "INIT_NAMES", tuple(name for name in sandbox.INIT_NAMES if name != host_init))
    init_comm = tmp_path / "init-comm"
    init_comm.write_text(sandbox.INIT_NAMES[0] + "\n", encoding="utf-8")
    monkeypatch.setenv("FAKE_PODMAN_INIT", str(init_comm))
    home = _home(tmp_path, monkeypatch, login=True)
    (home / ".claude").mkdir()   # the preflight asks for the declared claude login
    (home / ".claude" / ".credentials.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("XAI_API_KEY", SENTINEL)
    monkeypatch.delenv("GROK_API_KEY", raising=False)
    layer_dir = _switch_layer(_podman_environments(make_layer))
    assert main("demo", layer_dir, ["x", "--adw-id", ADW_ID]) == 0
    run = layer_dir / "agents" / ADW_ID
    assert (run / "state.json").is_file() and (run / "events.jsonl").is_file()
    for name in ("run.log", "state.json", "events.jsonl"):
        if (run / name).exists():
            assert SENTINEL not in (run / name).read_text(), name
    recorded = podman_log.read_text()
    assert SENTINEL not in recorded
    assert "-e XAI_API_KEY " in recorded
    assert len(fake_grok.calls()) >= 1


def test_credential_copies_are_deleted_at_teardown_and_host_logins_kept(make_layer, fake_grok, monkeypatch,
                                                                        tmp_path) -> None:
    bindir = tmp_path / "podman-bin"
    bindir.mkdir()
    write_executable(bindir / "podman", FAKE_PODMAN)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    podman_log = tmp_path / "podman-argv.log"
    monkeypatch.setenv("FAKE_PODMAN_ARGV", str(podman_log))
    try:
        host_init = Path("/proc/1/comm").read_text(encoding="utf-8").strip()
    except OSError:
        host_init = ""
    monkeypatch.setattr(sandbox, "INIT_NAMES", tuple(name for name in sandbox.INIT_NAMES if name != host_init))
    init_comm = tmp_path / "init-comm"
    init_comm.write_text(sandbox.INIT_NAMES[0] + "\n", encoding="utf-8")
    monkeypatch.setenv("FAKE_PODMAN_INIT", str(init_comm))
    home = _home(tmp_path, monkeypatch, login=True)
    (home / ".claude").mkdir()
    (home / ".claude" / ".credentials.json").write_text(json.dumps({"login": "claude"}), encoding="utf-8")
    host_files = {path: path.read_bytes()
                  for path in (home / ".grok" / "auth.json", home / ".claude" / ".credentials.json")}
    monkeypatch.setenv("XAI_API_KEY", SENTINEL)
    monkeypatch.delenv("GROK_API_KEY", raising=False)
    layer_dir = _switch_layer(_podman_environments(make_layer))
    assert main("demo", layer_dir, ["x", "--adw-id", ADW_ID]) == 0
    copies = layer_dir / "agents" / ADW_ID / "credentials"
    recorded = podman_log.read_text()
    # both copies were mounted into the container during the run
    assert f"{copies / 'grok.json'}:{envs.CONTAINER_HOME}/.grok/auth.json:ro" in recorded
    assert f"{copies / 'claude.json'}:{envs.CONTAINER_HOME}/.claude/.credentials.json:ro" in recorded
    # and are gone when it ended, while the host's own logins are untouched
    assert not copies.exists() or not any(copies.iterdir())
    for path, data in host_files.items():
        assert path.is_file() and path.read_bytes() == data, path
    assert (layer_dir / "agents" / ADW_ID / "state.json").is_file()


GROK_DECLARED = {"id": "grok", "kind": "custom", "command": "true", "status": "stable",
                 "models": [{"tier": "base", "model": "grok-x", "effort": "default"}]}


def test_a_claude_only_run_gets_no_grok_login_or_key(make_layer, monkeypatch, tmp_path) -> None:
    layer = _podman_layer(make_layer, agentInside=True, credentials=["claude"])
    calls = _fake_podman(monkeypatch)
    _home(tmp_path, monkeypatch, login=True)
    monkeypatch.setenv("XAI_API_KEY", SENTINEL)
    monkeypatch.delenv("GROK_API_KEY", raising=False)
    state = ADWState("1234abcd", "test", prompt="claude only", klass="bug")   # no switch
    stack = envs.build(layer, state, ["wt", "box"])
    stack.setup()
    argv = stack.wrap_agent(["claude", "-p", "hi"])
    start = next(call for call in calls if call[:3] == ["podman", "run", "-d"])
    assert not any(".grok" in arg for arg in start)
    assert not any("XAI_API_KEY" in arg or SENTINEL in arg for call in [*calls, argv] for arg in call)
    assert not (layer.layer_dir / "agents" / "1234abcd" / "credentials" / "grok.json").exists()
    stack.teardown(success=True)

    # the same claude-only stack, in a layer that declares a grok agent (the limit fallback), gets it
    calls.clear()
    box = {"id": "box", "kind": "podman", "agentInside": True, "baseImage": "debian", "cpus": "2", "memory": "4g",
           "network": "none", "packages": [], "setup": [], "status": "stable", "scope": "run", "caches": [],
           "credentials": ["claude"]}
    declared = load(make_layer({
        "agents": [{"id": "mock-agent", "kind": "mock", "scriptDir": "mock", "status": "stable", "timeout": 30},
                   GROK_DECLARED],
        "environments": [{"id": "wt", "kind": "worktree", "dir": "trees", "copyFiles": [], "portBase": 24100,
                          "portsPerRun": 0, "keep": "always", "status": "stable"}, box]}))
    stack = envs.build(declared, ADWState("5678abcd", "test", prompt="declared grok", klass="bug"), ["wt", "box"])
    stack.setup()
    stack.wrap_agent(["claude", "-p", "hi"])
    start = next(call for call in calls if call[:3] == ["podman", "run", "-d"])
    assert any(arg.endswith(f"{envs.CONTAINER_HOME}/.grok/auth.json:ro") for arg in start)
    stack.teardown(success=True)


def test_the_claude_login_folder_is_a_writable_tmpfs(make_layer, monkeypatch, tmp_path) -> None:
    layer = _podman_layer(make_layer, agentInside=True, credentials=["claude"])
    calls = _fake_podman(monkeypatch)
    home = _home(tmp_path, monkeypatch, login=False)
    (home / ".claude").mkdir()
    (home / ".claude" / ".credentials.json").write_text(json.dumps({"login": "file"}), encoding="utf-8")
    stack = envs.build(layer, ADWState("1234abcd", "test", prompt="claude login", klass="bug"), ["wt", "box"])
    stack.setup()
    stack.wrap_agent(["claude", "-p", "hi"])
    start = next(call for call in calls if call[:3] == ["podman", "run", "-d"])
    spec = f"type=tmpfs,destination={envs.CONTAINER_HOME}/.claude,tmpfs-mode=0700,tmpfs-size=1g,U=true"
    tmpfs = start.index(spec)
    assert start[tmpfs - 1] == "--mount"
    assert not any("1777" in start[i + 1] for i, arg in enumerate(start[:-1])
                   if (arg == "--tmpfs" and start[i + 1].startswith(f"{envs.CONTAINER_HOME}/."))
                   or (arg == "--mount" and f"destination={envs.CONTAINER_HOME}/." in start[i + 1]))
    mount = next(i for i, arg in enumerate(start) if arg.endswith(f":{envs.CONTAINER_HOME}/.claude/.credentials.json:ro"))
    assert start[mount - 1] == "-v" and tmpfs < mount
    stack.teardown(success=True)


def test_pi_run_forwards_the_openrouter_key_by_name_only(make_layer, tmp_path, monkeypatch):
    """pi with a hosted provider (openrouter/…): its key reaches the container as `-e OPENROUTER_API_KEY`,
    never its value in podman's argv; the model registry is still mounted read-only."""
    secret = "sk-or-sentinel-pi-4d2e"
    layer = _podman_layer(make_layer, agentInside=True, credentials=["claude"])
    calls = _fake_podman(monkeypatch)
    home = _home(tmp_path, monkeypatch, login=False)
    (home / ".pi" / "agent").mkdir(parents=True)
    (home / ".pi" / "agent" / "models.json").write_text(json.dumps({"providers": {}}), encoding="utf-8")
    monkeypatch.setenv("OPENROUTER_API_KEY", secret)
    state = ADWState("1234abcd", "test", prompt="Fix the important issue today", klass="bug",
                     overrides={"agent": "pi"})
    stack = envs.build(layer, state, ["wt", "box"])
    stack.setup()
    argv = stack.wrap_agent(["pi", "-p", "hi"])
    assert _adjacent(argv, "-e", "OPENROUTER_API_KEY")
    assert not any(secret in arg for call in [*calls, argv] for arg in call)
    start = next(call for call in calls if call[:3] == ["podman", "run", "-d"])
    assert any(arg.endswith(f":{envs.CONTAINER_HOME}/.pi/agent/models.json:ro") for arg in start)
    stack.teardown(success=True)


def test_pi_run_without_an_openrouter_key_forwards_nothing(make_layer, tmp_path, monkeypatch):
    layer = _podman_layer(make_layer, agentInside=True, credentials=["claude"])
    _fake_podman(monkeypatch)
    _home(tmp_path, monkeypatch, login=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    state = ADWState("1234abcd", "test", prompt="Fix the important issue today", klass="bug",
                     overrides={"agent": "pi"})
    stack = envs.build(layer, state, ["wt", "box"])
    stack.setup()
    argv = stack.wrap_agent(["pi", "-p", "hi"])
    assert "OPENROUTER_API_KEY" not in argv
    stack.teardown(success=True)
