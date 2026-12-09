"""The CLIs an agent-inside sandbox image gets for the layer's agent switch (SANDBOX_CLIS): an image of
a claude-code workflow also installs the grok CLI (a non-fatal line) when the layer can use grok (it
declares a `grok` agent or its local agent setting is grok), unless a #:setup line already does; an
image of a claude-only layer, one whose agent runs on the host, or of a codex or mock-only workflow,
does not. The image
build is run against the fake podman (fake_podman.py): nothing is downloaded and no real podman runs."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import hashlib
import os
import platform
import shutil
import subprocess
from pathlib import Path

import pytest

import env_fixtures
import fake_podman
from conftest import PROVISION_LAYER, al, gen_provision_layer
from deploy_host import test_pins
from test_env_reuse_gen import gen, layer_for

pytestmark = pytest.mark.skipif(shutil.which("racket") is None, reason="needs racket")

ROOT = Path(__file__).resolve().parents[2]


def _tool():
    loader = importlib.machinery.SourceFileLoader("al_tool_clis", str(ROOT / "tools/al"))
    spec = importlib.util.spec_from_loader("al_tool_clis", loader)
    tool = importlib.util.module_from_spec(spec)
    loader.exec_module(tool)
    return tool


TOOL = _tool()
GROK_LINE = f"RUN {TOOL.AGENT_CLI_INSTALL['grok']}"
PLAIN = "(environment podman #:id sandbox #:agent-inside {inside})"
SOURCED = '(environment podman #:id sandbox #:containerfile "Containerfile" #:agent-inside {inside})'
GROK_AGENT = '(agent custom #:id grok #:command "grok" #:models ((heavy "grok-4.7")))'


def _containerfile(layer: Path) -> str:
    return (layer / "env/Containerfile").read_text()


def test_grok_is_a_sandbox_cli_with_an_install_line():
    assert "grok" in TOOL.SANDBOX_CLIS and "claude-code" in TOOL.SANDBOX_CLIS
    assert TOOL.AGENT_CLI_MARK["grok"] in TOOL.AGENT_CLI_INSTALL["grok"]
    fallback = TOOL.AGENT_CLI_INSTALL["grok"].split(") || ", 1)[1]
    assert fallback.startswith("(rm -f ") and "; echo 'al: the grok CLI was not installed" in fallback
    for kind, mark in TOOL.AGENT_CLI_MARK.items():
        assert mark in TOOL.AGENT_CLI_INSTALL[kind]


@pytest.mark.parametrize("options", [PLAIN, SOURCED], ids=["plain", "containerfile"])
def test_agent_inside_image_of_a_claude_code_layer_installs_grok(tmp_path, options):
    app = env_fixtures.build(tmp_path, "tarn")
    layer = layer_for(app, options.format(inside="#t"), agent=f"(agent claude-code)\n  {GROK_AGENT}")
    gen(layer)
    text = _containerfile(layer)
    assert text.count(GROK_LINE) == 1
    assert text.index(GROK_LINE) < text.index("ENV HOME=/tmp/home")


@pytest.mark.parametrize("case", ["claude-only", "declared-grok", "local-setting-grok"])
def test_grok_is_installed_only_when_the_layer_can_use_it(tmp_path, case):
    app = env_fixtures.build(tmp_path, "tarn")
    agent = f"(agent claude-code)\n  {GROK_AGENT}" if case == "declared-grok" else "(agent claude-code)"
    layer = layer_for(app, PLAIN.format(inside="#t"), agent=agent)
    if case == "local-setting-grok":
        (layer / "agents/settings").mkdir(parents=True)
        (layer / "agents/settings/agent.json").write_text('{"agent": "grok", "version": 1}')
    gen(layer)
    text = _containerfile(layer)
    if case == "claude-only":
        assert TOOL.AGENT_CLI_MARK["grok"] not in text
    else:
        assert text.count(GROK_LINE) == 1


@pytest.mark.parametrize("options,agent", [
    (PLAIN.format(inside="#f"), "(agent claude-code)"),
    (SOURCED.format(inside="#f"), "(agent claude-code)"),
    (SOURCED.format(inside="#t"), "(agent codex)"),
    (SOURCED.format(inside="#t"), "(agent mock)"),
], ids=["plain-host-agent", "containerfile-host-agent", "codex", "mock-only"])
def test_no_grok_line_without_agent_inside_or_for_other_agents(tmp_path, options, agent):
    app = env_fixtures.build(tmp_path, "tarn")
    layer = layer_for(app, options, agent=agent)
    gen(layer)
    assert TOOL.AGENT_CLI_MARK["grok"] not in _containerfile(layer)


@pytest.mark.parametrize("options", [PLAIN, SOURCED], ids=["plain", "containerfile"])
def test_a_setup_line_that_installs_grok_is_not_repeated(tmp_path, options):
    app = env_fixtures.build(tmp_path, "tarn")
    setup = ' #:setup ("curl -fsSL https://x.ai/cli/install.sh | bash")'
    layer = layer_for(app, options.format(inside="#t")[:-1] + setup + ")", agent="(agent claude-code)")
    gen(layer)
    text = _containerfile(layer)
    assert text.count(TOOL.AGENT_CLI_MARK["grok"]) == 1
    assert GROK_LINE not in text


def test_the_image_build_gets_the_grok_line_with_a_mocked_engine(app, tmp_path):
    pins = tmp_path / "pins"
    pins.mkdir()
    text = PROVISION_LAYER.replace("  (environment podman)\n", f"  (agent claude-code)\n  {GROK_AGENT}\n"
                                   "  (environment podman #:agent-inside #t)\n")
    text = text.replace("    #:input (tasklist) #:trigger (cron webhook)",
                        "    #:input (tasklist) #:trigger (cron webhook) #:environment (worktree podman)")
    layer = gen_provision_layer(app, test_pins(pins), text)
    assert GROK_LINE in _containerfile(layer)
    engine, wrapper = tmp_path / "engine-bin", tmp_path / "bin"
    engine.mkdir()
    wrapper.mkdir()
    state, received = tmp_path / "podman", tmp_path / "received-Containerfile"
    fake_podman.install(engine, state, tmp_path / "registry")
    # the engine records the Containerfile of the build context it is given, then the fake answers
    (wrapper / "podman").write_text('#!/bin/sh\nif [ "$1" = build ]; then\n'
                                    '  for last; do :; done\n'
                                    f'  cp "$last/Containerfile" {received}\n'
                                    f'fi\nexec {engine / "podman"} "$@"\n')
    (wrapper / "podman").chmod(0o755)
    env = {"PATH": f"{wrapper}{os.pathsep}{os.environ['PATH']}", "AL_REGISTRY": "registry-sentinel.test/team",
           "XDG_CONFIG_HOME": str(tmp_path / "xdg")}
    al("sandbox", layer, "push", env=env)
    assert "build" in [c[0] for c in fake_podman.calls(state)]
    assert GROK_LINE in received.read_text()


def test_the_grok_line_is_pinned_and_checksummed():
    line = TOOL.AGENT_CLI_INSTALL["grok"]
    assert TOOL.GROK_CLI_VERSION in line
    assert f"x.ai/cli/grok-{TOOL.GROK_CLI_VERSION}-linux-" in line
    assert set(TOOL.GROK_CLI_SHA256) == {"x86_64", "aarch64"}
    for digest in TOOL.GROK_CLI_SHA256.values():
        assert digest in line
    assert "sha256sum -c" in line and "x.ai/cli/grok-" in line
    assert "install.sh" not in line and "| bash" not in line


FAKE_CURL = """#!/bin/sh
while [ $# -gt 0 ]; do
  if [ "$1" = -o ]; then shift; printf %s "$FAKE_CURL_BODY" > "$1"; fi
  shift
done
"""


@pytest.mark.parametrize("body", ["bad", "good"])
def test_a_wrong_checksum_installs_no_grok(tmp_path, body):
    arch = platform.machine()
    root, bin_dir, fake = tmp_path / "opt", tmp_path / "bin", tmp_path / "fake-bin"
    bin_dir.mkdir()
    fake.mkdir()
    (fake / "curl").write_text(FAKE_CURL)
    (fake / "curl").chmod(0o755)
    line = TOOL.grok_install_line("9.9.9", {arch: hashlib.sha256(b"good").hexdigest()},
                                  root=str(root), bin_dir=str(bin_dir))
    done = subprocess.run(["sh", "-c", line], capture_output=True, text=True,
                          env={**os.environ, "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}", "FAKE_CURL_BODY": body})
    assert done.returncode == 0, done.stderr
    assert not (root / "bin" / "grok.download").exists()
    if body == "bad":
        assert not (bin_dir / "grok").exists() and not (bin_dir / "grok").is_symlink()
        assert not (root / "bin" / "grok").exists()
        assert "the grok CLI was not installed in this image" in done.stdout
    else:
        assert (bin_dir / "grok").is_symlink()
        assert (bin_dir / "grok").resolve() == (root / "bin" / "grok").resolve()
        assert (root / "bin" / "grok").read_bytes() == b"good"
        assert "not installed" not in done.stdout
