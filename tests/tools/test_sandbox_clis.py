"""The CLIs an agent-inside sandbox image gets for the layer's agent switch (SANDBOX_CLIS): an image of
a claude-code workflow also installs the grok CLI when the layer can use grok (it
declares a `grok` agent or its local agent setting is grok), unless a #:setup line already does; an
image of a claude-only layer, one whose agent runs on the host, or of a codex or mock-only workflow,
does not. The image
build is run against the fake podman (fake_podman.py): nothing is downloaded and no real podman runs.
Every CLI line comes from one pin table (CLI_PINS): it downloads a versioned artefact, checks its sha256
before running or unpacking it and checks `--version`; any mismatch is fatal and fails the image build."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import copy
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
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


def test_the_grok_line_is_pinned_and_checksummed_from_cli_pins():
    line = TOOL.AGENT_CLI_INSTALL["grok"]
    pin = TOOL.CLI_PINS["grok"]
    assert pin["version"] in line
    assert f"x.ai/cli/grok-{pin['version']}-linux-" in line
    assert set(pin["sha256"]) == {"x86_64", "aarch64"}
    for digest in pin["sha256"].values():
        assert digest in line
    assert "sha256sum -c" in line and "x.ai/cli/grok-" in line
    assert "install.sh" not in line and "| bash" not in line


FAKE_CURL = """#!/bin/sh
while [ $# -gt 0 ]; do
  if [ "$1" = -o ]; then shift; printf %s "$FAKE_CURL_BODY" > "$1"; fi
  shift
done
"""
CLI_BIN = {"claude-code": "claude", "grok": "grok", "pi": "pi"}


@pytest.mark.parametrize("kind", ["claude-code", "grok", "pi"])
def test_every_sandbox_cli_line_is_pinned_verified_and_version_checked(kind):
    line = TOOL.AGENT_CLI_INSTALL[kind]
    pin = TOOL.CLI_PINS[kind]
    assert pin["url"].format(version=pin["version"], arch="$n") in line
    for digest in pin["sha256"].values():
        assert digest in line
    verified = line.index("sha256sum -c")
    uses = [line.index(word) for word in ("mv ", "tar ", "npm install", "chmod") if word in line]
    assert uses and verified < min(uses)
    checked = line.rindex("--version")
    assert checked > verified and line.rindex(pin["version"]) > checked
    for word in ("| bash", "install.sh", "was not installed"):
        assert word not in line


def test_one_pin_changes_only_its_own_line():
    pins = copy.deepcopy(TOOL.CLI_PINS)
    pins["grok"]["version"] = "9.9.9"
    pins["grok"]["sha256"]["x86_64"] = "0" * 64
    lines = TOOL.agent_cli_install(pins)
    assert set(lines) == set(TOOL.AGENT_CLI_INSTALL)
    changed = {kind for kind in lines if lines[kind] != TOOL.AGENT_CLI_INSTALL[kind]}
    assert changed == {"grok"}
    assert "9.9.9" in lines["grok"] and "0" * 64 in lines["grok"]


def _fake_curl(tmp_path: Path) -> Path:
    """curl that writes $FAKE_CURL_BODY, and an xz stand-in where the machine has none, so the line's
    ENSURE_CURL finds its tools and installs nothing."""
    fake = tmp_path / "fake-bin"
    fake.mkdir()
    (fake / "curl").write_text(FAKE_CURL)
    (fake / "curl").chmod(0o755)
    if shutil.which("xz") is None:
        (fake / "xz").write_text("#!/bin/sh\nexit 1\n")
        (fake / "xz").chmod(0o755)
    return fake


def _line(kind: str, version: str, digest: str, root: Path, bin_dir: Path, tmp: Path) -> str:
    sums = {platform.machine(): digest}
    if kind == "claude-code":
        pin = {**TOOL.CLI_PINS["claude-code"], "version": version, "sha256": sums}
        return TOOL.claude_install_line(pin, root=str(root), bin_dir=str(bin_dir))
    if kind == "grok":
        pin = {**TOOL.CLI_PINS["grok"], "version": version, "sha256": sums}
        return TOOL.grok_install_line(pin, root=str(root), bin_dir=str(bin_dir))
    pin = {**TOOL.CLI_PINS["pi"], "version": version, "sha256": {"any": digest}}
    node = {**TOOL.CLI_PINS["node"], "sha256": sums}
    return TOOL.pi_install_line(pin, node, bin_dir=str(bin_dir), tmp=str(tmp))


def _run(line: str, fake: Path, body: str) -> subprocess.CompletedProcess:
    return subprocess.run(["sh", "-c", line], capture_output=True, text=True,
                          env={**os.environ, "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}", "FAKE_CURL_BODY": body})


@pytest.mark.parametrize("kind", ["claude-code", "grok", "pi"])
def test_a_wrong_checksum_fails_the_build(tmp_path, kind):
    root, bin_dir, tmp = tmp_path / "opt", tmp_path / "bin", tmp_path / "tmp"
    bin_dir.mkdir()
    tmp.mkdir()
    fake = _fake_curl(tmp_path)
    line = _line(kind, "9.9.9", hashlib.sha256(b"good").hexdigest(), root, bin_dir, tmp)
    done = _run(line, fake, "bad")
    assert done.returncode != 0, done.stdout
    assert "al: sha256" in done.stderr
    cli = bin_dir / CLI_BIN[kind]
    assert not cli.exists() and not cli.is_symlink()
    assert not (root / "bin").exists() or not list((root / "bin").iterdir())
    assert not list(tmp.glob("*"))


@pytest.mark.parametrize("kind", ["claude-code", "grok"])
def test_a_verified_artefact_installs_the_cli_and_checks_its_version(tmp_path, kind):
    body = '#!/bin/sh\necho "9.9.9 (fake)"\n'
    digest = hashlib.sha256(body.encode()).hexdigest()
    fake = _fake_curl(tmp_path)
    root, bin_dir = tmp_path / "opt", tmp_path / "bin"
    bin_dir.mkdir()
    done = _run(_line(kind, "9.9.9", digest, root, bin_dir, tmp_path), fake, body)
    assert done.returncode == 0, done.stderr
    cli = bin_dir / CLI_BIN[kind]
    assert subprocess.run([str(cli), "--version"], capture_output=True, text=True).stdout == "9.9.9 (fake)\n"
    root, bin_dir = tmp_path / "opt2", tmp_path / "bin2"
    bin_dir.mkdir()
    done = _run(_line(kind, "9.9.8", digest, root, bin_dir, tmp_path), fake, body)
    assert done.returncode != 0
    assert f"al: {bin_dir / CLI_BIN[kind]} --version is not 9.9.8" in done.stderr


RUNTIME_CHECK = """import json, sys
from adw_modules import ir, models, sandbox
from adw_modules.errors import LayerError
print(json.dumps(sandbox.SWITCH_CLI_MARK))
layer = ir.load(sys.argv[1])
try:
    models.check_overrides(layer, layer.validate_adw("a"), models.overrides(None, [], None, environ={}, agent="grok"))
    print("ok")
except LayerError as exc:
    print(f"refused: {exc}")
"""


@pytest.mark.parametrize("case", ["claude-only", "declared-grok", "host-agent"])
def test_the_runtime_refuses_the_switch_exactly_when_the_generated_image_has_no_grok(tmp_path, case):
    app = env_fixtures.build(tmp_path, "tarn")
    agent = f"(agent claude-code)\n  {GROK_AGENT}" if case == "declared-grok" else "(agent claude-code)"
    layer = layer_for(app, PLAIN.format(inside="#f" if case == "host-agent" else "#t"), agent=agent)
    gen(layer)
    env = {k: v for k, v in os.environ.items() if k != "AL_APP_ROOT"}
    env["PYTHONPATH"] = str(ROOT / "kit/runtime")
    done = subprocess.run([sys.executable, "-c", RUNTIME_CHECK, str(layer)], capture_output=True, text=True, env=env)
    assert done.returncode == 0, done.stderr
    marks_line, verdict = done.stdout.strip().splitlines()
    marks = json.loads(marks_line)
    assert marks and all(mark == TOOL.AGENT_CLI_MARK[kind] for kind, mark in marks.items())
    if case == "claude-only":
        assert TOOL.AGENT_CLI_MARK["grok"] not in _containerfile(layer)
        assert verdict.startswith("refused: ") and "grok" in verdict
    else:
        assert verdict == "ok"
