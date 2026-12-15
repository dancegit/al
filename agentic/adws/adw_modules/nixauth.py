"""GitHub authentication for the Nix calls al makes (flake lock, flake update, build).

Nix resolves `github:` flake inputs through the GitHub API. Without a token GitHub allows 60 requests
an hour per IP address, so on a shared address (a mobile network, a VPN, CI) `nix flake lock` fails
with `HTTP error 403 … API rate limit exceeded`. When the person running al has a GitHub token, al
hands it to Nix as `extra-access-tokens = github.com=<token>` in NIX_CONFIG: in the environment of the
nix process only, never on a command line (where `ps` would show it) and never in a file.

The token comes from GITHUB_TOKEN, else GH_TOKEN, else `gh auth token` when the gh CLI is logged in.
Nothing is added when NIX_CONFIG already sets access tokens, or when AL_NIX_GITHUB_TOKEN is `off`.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from typing import Any, Callable, Mapping

TOKEN_ENVS = ("GITHUB_TOKEN", "GH_TOKEN")
OFF_ENV = "AL_NIX_GITHUB_TOKEN"            # off / 0 / no / false: never hand Nix a GitHub token
TOKEN_RX = re.compile(r"^[A-Za-z0-9_.\-]{20,255}$")   # gh/PAT tokens; anything else is ignored
_UNSET = object()
_gh_cache: Any = _UNSET                     # one `gh auth token` per process


def github_token(environ: Mapping[str, str] | None = None, run: Callable[..., Any] = subprocess.run,
                 which: Callable[[str], str | None] = shutil.which) -> str:
    """The GitHub token Nix may use, or "" (none, or switched off)."""
    global _gh_cache
    env = os.environ if environ is None else environ
    if env.get(OFF_ENV, "").strip().lower() in ("off", "0", "no", "false"):
        return ""
    for name in TOKEN_ENVS:
        value = env.get(name, "").strip()
        if TOKEN_RX.match(value):
            return value
    if _gh_cache is _UNSET:
        _gh_cache = ""
        if which("gh"):
            try:
                cp = run(["gh", "auth", "token", "--hostname", "github.com"], capture_output=True, text=True,
                         timeout=10, check=False)
                token = (cp.stdout or "").strip()
                if cp.returncode == 0 and TOKEN_RX.match(token):
                    _gh_cache = token
            except (OSError, subprocess.TimeoutExpired):
                pass
    return _gh_cache


def nix_env(environ: Mapping[str, str] | None = None, run: Callable[..., Any] = subprocess.run,
            which: Callable[[str], str | None] = shutil.which) -> dict[str, str] | None:
    """The environment for a nix process: this one plus the GitHub token in NIX_CONFIG; None when there
    is nothing to add (the process then inherits the environment unchanged)."""
    env = dict(os.environ if environ is None else environ)
    current = env.get("NIX_CONFIG", "")
    if "access-tokens" in current:
        return None                         # the person configured tokens themselves
    token = github_token(env, run, which)
    if not token:
        return None
    env["NIX_CONFIG"] = (current.rstrip("\n") + "\n" if current.strip() else "") + \
        f"extra-access-tokens = github.com={token}"
    return env
