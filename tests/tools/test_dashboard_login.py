"""The dashboard's optional password login as `al` shows it: `al dashboard --password-file` passes the
file's path on (never its content), is refused with --podman and --remote, both --help texts name it,
the dashboard README and the guide document it, and the generated layer carries the login page."""
from __future__ import annotations

import json
import secrets
import subprocess
import sys
from pathlib import Path

from conftest import KIT, ROOT, al


def _password_file(tmp_path: Path) -> tuple[Path, str]:
    password = secrets.token_urlsafe(24)
    file = tmp_path / "dashboard.pw"
    file.write_text(password + "\n", encoding="utf-8")
    file.chmod(0o600)
    return file, password


def test_al_dashboard_passes_the_password_file_on(tmp_path) -> None:
    file, password = _password_file(tmp_path)
    watched = tmp_path / "code"
    watched.mkdir()
    cp = al("dashboard", watched, "--password-file", file, env={"AL_DASHBOARD_DRY_RUN": "1"})
    argv = json.loads(cp.stdout)["argv"]
    at = argv.index("--password-file")
    assert argv[at + 1] == str(file.resolve())
    assert password not in cp.stdout and password not in cp.stderr
    cp = al("dashboard", watched, env={"AL_DASHBOARD_DRY_RUN": "1"})
    assert "--password-file" not in json.loads(cp.stdout)["argv"]


def test_al_dashboard_refuses_the_password_file_with_podman_or_remote(tmp_path) -> None:
    file, password = _password_file(tmp_path)
    watched = tmp_path / "code"
    watched.mkdir()
    for extra in (["--podman"], ["--remote", "host.invalid"]):
        cp = al("dashboard", watched, *extra, "--password-file", file, ok=False, env={"AL_DASHBOARD_DRY_RUN": "1"})
        assert cp.returncode != 0, extra
        assert "--password-file" in cp.stdout + cp.stderr, extra
        assert password not in cp.stdout + cp.stderr


def test_help_texts_name_the_password_option() -> None:
    texts = [al("dashboard", "--help").stdout,
             subprocess.run([sys.executable, str(KIT / "dashboard" / "dashboard.py"), "--help"],
                            capture_output=True, text=True, check=True).stdout]
    for text in texts:
        for needle in ("--password-file", "AL_DASHBOARD_PASSWORD", "--token", "--read-only"):
            assert needle in text, needle
    usage = al("--help").stdout
    line = next(row for row in usage.splitlines() if row.strip().startswith("al dashboard [LAYER_OR_DIR"))
    assert "--password-file" in line


def test_readme_and_guide_document_the_login() -> None:
    readme = (KIT / "dashboard" / "README.md").read_text(encoding="utf-8")
    heading = "## Access: token, password, read-only"
    assert heading in readme
    section = readme.split(heading, 1)[1].split("\n## ", 1)[0]
    for needle in ("--password-file", "AL_DASHBOARD_PASSWORD", "AL_DASHBOARD_PASSWORD_FILE", "al_dashboard_session",
                   "HttpOnly", "SameSite=Strict", "Secure", "chmod 600", "POST /api/login", "POST /api/logout",
                   "--token", "--read-only", "Origin"):
        assert needle in section, needle
    assert "--password-file" in (ROOT / "docs" / "GUIDE.md").read_text(encoding="utf-8")


def test_generated_layer_carries_the_login_page() -> None:
    for name in ("static/login.html", "static/login.js"):
        generated = ROOT / "agentic" / "adws" / "dashboard" / name
        assert generated.is_file(), name
        assert generated.read_bytes() == (KIT / "dashboard" / name).read_bytes(), name
