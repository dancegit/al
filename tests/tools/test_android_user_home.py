"""Every image al generates points the Android tools' per-user state (`ANDROID_USER_HOME`) into the
container's own home, never the worktree: under podman's keep-id the JVM's `user.home` is the
worktree, so Gradle and the Android plugin would write `debug.keystore` and `analytics.settings` into
`<worktree>/.android/`. A value the layer, the dev container or the base image sets wins. Needs Racket."""
from __future__ import annotations

import re
import shutil

import pytest

import env_fixtures
from conftest import KIT, ROOT
from test_env_reuse_gen import gen, layer_for

pytestmark = pytest.mark.skipif(shutil.which("racket") is None, reason="needs racket")

DEFAULT = "ENV ANDROID_USER_HOME=${ANDROID_USER_HOME:-/tmp/home/.android}"


def test_debian_containerfile_sets_android_user_home_outside_the_worktree(tmp_path):
    app = env_fixtures.build(tmp_path, "tarn")
    layer = layer_for(app, "(environment podman #:id box #:agent-inside #f)")
    gen(layer)
    lines = (layer / "env/Containerfile").read_text().splitlines()
    assert DEFAULT in lines
    assert lines.index(DEFAULT) == lines.index("ENV HOME=/tmp/home") + 1
    value = DEFAULT.split(":-", 1)[1].rstrip("}")
    assert value.startswith("/tmp/home/")
    for place in ("/work", str(layer), str(app)):
        assert not value.startswith(place)


def test_sourced_containerfile_sets_android_user_home(tmp_path):
    app = env_fixtures.build(tmp_path, "tarn")
    layer = layer_for(app, '(environment podman #:id sandbox #:containerfile "Containerfile" #:agent-inside #f)', name="tarn")
    gen(layer)
    lines = (layer / "env/Containerfile").read_text().splitlines()
    assert lines.index(DEFAULT) == lines.index("ENV HOME=/tmp/home") + 1
    assert "ANDROID_USER_HOME (/tmp/home/.android unless set)" in (layer / "env/SOURCE.md").read_text()


def test_a_dev_container_value_wins(tmp_path):
    dc = ('{ "image": "docker.io/library/python:3.12-slim",\n'
          '  "containerEnv": { "ANDROID_USER_HOME": "/opt/android-home" } }\n')
    app = env_fixtures.build(tmp_path, "quill", {".devcontainer/devcontainer.json": dc})
    layer = layer_for(app, '(environment podman #:id sandbox #:devcontainer ".devcontainer/devcontainer.json" #:agent-inside #f)')
    gen(layer)
    lines = (layer / "env/Containerfile").read_text().splitlines()
    own = 'ENV ANDROID_USER_HOME="/opt/android-home"'
    assert own in lines and DEFAULT in lines
    assert lines.index(own) < lines.index(DEFAULT)   # the default uses :-, so the earlier value stays


def test_toolchain_image_env_defaults_and_the_layer_value_wins(tmp_path):
    features = (KIT / "toolchain" / "features.nix").read_text()
    image = features[features.index("  image = {"):]
    image = image[:image.index("};") + 2]
    assert re.search(r'envFor = names: \{ ANDROID_USER_HOME = "/tmp/home/\.android"; \} // ', image), image
    app = env_fixtures.build(tmp_path, "tarn")
    layer = layer_for(app, '(toolchain nix #:id dev #:packages ("git") #:env (("ANDROID_USER_HOME" "/tmp/elsewhere")))\n'
                           "  (environment podman #:id box #:toolchain dev #:agent-inside #f)")
    gen(layer)
    toolchain = (layer / "env/toolchain-dev.nix").read_text()
    variables = toolchain[toolchain.index("variables = {"):]
    variables = variables[:variables.index("};")]
    assert 'ANDROID_USER_HOME = "/tmp/elsewhere";' in variables
    assert "imageEnv = features.image.envFor names // variables;" in toolchain


def test_guide_documents_android_user_home():
    guide = (ROOT / "docs" / "GUIDE.md").read_text()
    assert "ANDROID_USER_HOME" in guide and ".android/" in guide
    assert DEFAULT in guide
