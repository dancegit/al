from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

RUNTIME = Path(__file__).resolve().parents[1]
if str(RUNTIME) not in sys.path:
    sys.path.insert(0, str(RUNTIME))
if str(RUNTIME.parents[1] / "tests") not in sys.path:   # tests/fake_exec.py; appended, so nothing in tests/ shadows a module
    sys.path.append(str(RUNTIME.parents[1] / "tests"))

from fake_exec import write_executable  # noqa: E402


@pytest.fixture
def app_repo(tmp_path: Path) -> Path:
    app = tmp_path / "app"
    app.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(app)], check=True, capture_output=True, text=True, timeout=30)
    (app / "app.py").write_text("print('hello')\n", encoding="utf-8")
    test_script = app / "test.sh"
    write_executable(test_script, "#!/bin/sh\nexit 0\n")
    subprocess.run(["git", "-C", str(app), "add", "app.py", "test.sh"], check=True, capture_output=True, text=True, timeout=30)
    subprocess.run(["git", "-C", str(app), "-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-m", "initial"], check=True, capture_output=True, text=True, timeout=30)
    return app


@pytest.fixture
def make_layer(tmp_path: Path, app_repo: Path):
    def factory(ir_overrides: dict[str, Any] | None = None) -> Path:
        layer = tmp_path / "layer"
        layer.mkdir(exist_ok=True)
        base: dict[str, Any] = {
            "schemaVersion": "agentic-layer-v1", "name": "test-layer", "description": "test",
            "codebase": {"root": str(app_repo), "defaultBranch": "main", "paths": {"protected": []}, "commands": []},
            "agents": [{"id": "mock-agent", "kind": "mock", "scriptDir": "mock", "status": "stable", "timeout": 30}],
            "environments": [{"id": "worktree", "kind": "worktree", "dir": "trees", "copyFiles": [], "portBase": 19000, "portsPerRun": 2, "keep": "never", "status": "stable"}],
            "reviews": [{"id": "auto", "kind": "auto", "status": "stable", "artefacts": [], "command": "review", "reviewers": 1, "maxRetries": 0, "allowedClasses": ["chore"], "blockProtectedPaths": True, "maxDiffLines": 100, "requireChecks": [], "ship": "pr", "deployCmd": ""}],
            "storage": {"id": "local", "kind": "local", "status": "stable", "dir": "artefacts"},
            "voice": None,
            "commands": [{"name": "review", "template": "review", "modelSet": "base", "output": "json", "description": "", "file": "", "focus": [], "fabric": [], "relevant": [], "validation": []}],
            "hops": [], "artefacts": [], "adws": [],
        }
        def merge(target: dict[str, Any], updates: dict[str, Any]) -> dict[str, Any]:
            for key, value in updates.items():
                if isinstance(value, dict) and isinstance(target.get(key), dict):
                    merge(target[key], value)
                else:
                    target[key] = copy.deepcopy(value)
            return target
        ir = merge(base, ir_overrides or {})
        (layer / "agentic-layer.json").write_text(json.dumps(ir, indent=2), encoding="utf-8")
        for name in {item["name"] for item in ir.get("commands", [])}:
            (layer / "commands").mkdir(exist_ok=True)
            (layer / "commands" / f"{name}.md").write_text(f"# {name}\n$ARGUMENTS\n", encoding="utf-8")
        for name in {item["name"] for item in ir.get("hops", [])}:
            (layer / "hops").mkdir(exist_ok=True)
            (layer / "hops" / f"{name}.md").write_text(f"# {name}\n$ARGUMENTS\n", encoding="utf-8")
        return layer
    return factory


@pytest.fixture(autouse=True)
def forge_ci_offline(monkeypatch):
    """No test asks a real forge for workflow runs: a promotion on a GitHub forge behaves as "CI missing"
    and runs its local checks. test_promotion_ci_evidence.py overrides this with its own double."""
    from adw_modules import forge

    def offline(self, sha):
        raise forge.ForgeError("no forge CI lookup in this test")

    monkeypatch.setattr(forge.GitHubForge, "workflow_runs", offline)


@pytest.fixture(autouse=True)
def privacy_gate_passes(monkeypatch, tmp_path_factory):
    """The privacy gate (adw_modules/privacy.py) runs in every test that pushes, with a gitleaks stand-in
    that finds nothing and a temporary denylist whose one pattern matches nothing. The privacy tests set
    their own values over these; no test reads a person's own denylist."""
    import privacy_fixtures

    directory = tmp_path_factory.mktemp("privacy")
    monkeypatch.setenv("AL_GITLEAKS", str(privacy_fixtures.fake_gitleaks(directory)))
    monkeypatch.setenv("AL_PRIVATE_DENYLIST", str(privacy_fixtures.denylist(directory, privacy_fixtures.NEVER_MATCHES)))


@pytest.fixture(autouse=True)
def fixture_push_identities(monkeypatch):
    """The identity guard (adw_modules/identity_guard.py) runs before every push; this is the test-only
    allowlist (identity_guard.DEFAULT replaced, no environment variable) that accepts the fixture
    identities the tests commit with: `…@example.org`/`…@example.com`, `…@localhost`, `t@t`.
    test_identity_guard.py overrides this fixture so the shipped defaults apply there."""
    from adw_modules import identity_guard

    monkeypatch.setattr(identity_guard, "DEFAULT", (
        r"^[^@\s]+@([A-Za-z0-9-]+\.)*example(\.(com|org|invalid))?$",
        r"^[^@\s]+@localhost$",
        r"^[a-z]@[a-z]$",
    ))


@pytest.fixture(scope="session", autouse=True)
def _al_labelled_podman():
    """Every image and container this session's tests make is labelled al.test (a podman shim first on
    PATH) and removed when the session ends; leftovers older than six hours go when it starts."""
    from adw_modules import diskuse
    with diskuse.labelled_session() as session:
        yield session


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    config.addinivalue_line("markers", "podman: needs a working rootless podman and a local base image")
    config.addinivalue_line("markers", "voice: the real speech engines (runs only with AL_VOICE_REAL=1 and the models set up)")
    config.addinivalue_line("markers", "slow: takes tens of seconds")
    # Every skip prints its reason (as -rs would), so a log says why a test did not run.
    if "s" not in (config.option.reportchars or ""):
        config.option.reportchars = (config.option.reportchars or "") + "s"


# A run's sandbox points git at the run's own object store through environment variables. Tests build
# their own repositories, so those variables must not reach them: clear them once, before any test.
import os as _os
for _name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
              "GIT_COMMON_DIR", "GIT_NAMESPACE", "GIT_QUARANTINE_PATH", "GIT_CEILING_DIRECTORIES"):
    _os.environ.pop(_name, None)
