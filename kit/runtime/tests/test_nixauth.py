"""nixauth: a GitHub token reaches Nix through NIX_CONFIG, never argv; off switch; existing tokens kept."""
from __future__ import annotations

import subprocess

import pytest

from adw_modules import images, nixauth

TOKEN = "ghp_" + "a" * 36


@pytest.fixture(autouse=True)
def _fresh_cache():
    nixauth._gh_cache = nixauth._UNSET
    yield
    nixauth._gh_cache = nixauth._UNSET


def no_gh(_name):
    return None


def test_env_token_goes_to_nix_config_as_extra_access_tokens() -> None:
    env = nixauth.nix_env({"GITHUB_TOKEN": TOKEN, "PATH": "/bin"}, which=no_gh)
    assert env["NIX_CONFIG"] == f"extra-access-tokens = github.com={TOKEN}"
    assert env["PATH"] == "/bin"


def test_existing_nix_config_is_kept_and_extended() -> None:
    env = nixauth.nix_env({"GH_TOKEN": TOKEN, "NIX_CONFIG": "max-jobs = 4"}, which=no_gh)
    assert env["NIX_CONFIG"] == f"max-jobs = 4\nextra-access-tokens = github.com={TOKEN}"


def test_person_configured_tokens_win() -> None:
    assert nixauth.nix_env({"GITHUB_TOKEN": TOKEN, "NIX_CONFIG": "access-tokens = github.com=mine"},
                           which=no_gh) is None


def test_off_switch_and_no_token() -> None:
    assert nixauth.nix_env({"GITHUB_TOKEN": TOKEN, "AL_NIX_GITHUB_TOKEN": "off"}, which=no_gh) is None
    assert nixauth.nix_env({}, which=no_gh) is None


def test_gh_cli_token_is_used_once_and_junk_ignored() -> None:
    calls = []

    def run(argv, **_kw):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout=TOKEN + "\n", stderr="")

    which = lambda name: "/usr/bin/gh" if name == "gh" else None
    assert nixauth.github_token({}, run=run, which=which) == TOKEN
    assert nixauth.github_token({}, run=run, which=which) == TOKEN
    assert calls == [["gh", "auth", "token", "--hostname", "github.com"]]
    nixauth._gh_cache = nixauth._UNSET
    bad = lambda argv, **_kw: subprocess.CompletedProcess(argv, 0, stdout="not a token!\n", stderr="")
    assert nixauth.github_token({}, run=bad, which=which) == ""


def test_images_passes_token_in_env_not_argv(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", TOKEN)
    monkeypatch.delenv("NIX_CONFIG", raising=False)
    env_dir = tmp_path / "env"
    env_dir.mkdir()
    seen = {}

    def run(argv, **kw):
        seen["argv"], seen["env"] = [str(a) for a in argv], kw.get("env")
        (env_dir / "flake.lock").write_text("{}")
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    images.lock(env_dir, way="container", run=run)
    assert TOKEN not in " ".join(seen["argv"])
    assert ["-e", "NIX_CONFIG"] == seen["argv"][seen["argv"].index("-e"):seen["argv"].index("-e") + 2]
    assert seen["env"]["NIX_CONFIG"].endswith(f"github.com={TOKEN}")
