"""The privacy gate in the forge client: every pull request, issue and comment is scanned before it
is posted, whichever module asks for the client. `gh` is a recording stand-in; the words are invented."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import privacy_fixtures
from adw_modules import forge, launch

WORD = "quuxmere"
GITHUB = {"id": "github", "kind": "github", "host": "github.com", "repo": "acme/shop",
          "tokenEnv": "GITHUB_TOKEN", "botMarker": "[ADW-BOT]", "status": "stable"}


@pytest.fixture
def gh(tmp_path: Path, monkeypatch) -> Path:
    """A `gh` first on PATH that appends its arguments to the returned file and answers with a URL."""
    record = tmp_path / "gh.jsonl"
    program = tmp_path / "bin" / "gh"
    program.parent.mkdir()
    program.write_text(f"#!{sys.executable}\nimport json, sys\nsys.stdin.read() if not sys.stdin.isatty() else None\n"
                       f"open({str(record)!r}, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
                       "print('[]' if sys.argv[1:3] == ['pr', 'list'] else 'https://github.com/acme/shop/pull/7')\n",
                       encoding="utf-8")
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{program.parent}{os.pathsep}{os.environ['PATH']}")
    return record


def _calls(record: Path) -> list[list[str]]:
    return [json.loads(line) for line in record.read_text().splitlines()] if record.exists() else []


def _client(tmp_path: Path, monkeypatch, option: dict, *patterns: str):
    monkeypatch.setenv("AL_PRIVATE_DENYLIST", str(privacy_fixtures.denylist(tmp_path / "deny", *patterns)))
    (tmp_path / "app").mkdir(exist_ok=True)
    layer = SimpleNamespace(ir={"forge": option}, layer_dir=tmp_path, app_root=tmp_path / "app")
    return forge.get_client(layer, env={**os.environ, "GITHUB_TOKEN": "invented-token"})


def test_forge_client_refuses_a_pr_body_match(tmp_path, monkeypatch, gh, capsys):
    client = _client(tmp_path, monkeypatch, GITHUB, "wibblefrotz", WORD)
    with pytest.raises(forge.ForgeError) as raised:
        client.create_pr("feature/1234abcd-a-gate", "main", "feature: a gate", f"## Summary\n\nAsked by {WORD}.\n")
    assert str(raised.value) == "privacy-scan: refused: denylist line 2 at PR body"
    with pytest.raises(forge.ForgeError, match="privacy-scan: refused: denylist line 2 at PR title"):
        client.update_pr(7, title=f"feature: {WORD}", body="fine")
    with pytest.raises(forge.ForgeError, match="privacy-scan: refused: denylist line 2 at branch name"):
        client.create_pr(f"feature/1234abcd-{WORD}", "main", "feature: a gate", "fine")
    assert _calls(gh) == [], "gh was never called"
    out = capsys.readouterr()
    assert WORD not in out.out + out.err
    client.create_pr("feature/1234abcd-a-gate", "main", "feature: a gate", "## Summary\n\nA gate.\n")
    assert [call[:2] for call in _calls(gh)] == [["pr", "list"], ["pr", "create"]], "a clean pull request goes through"


def test_forge_client_refuses_a_comment_and_an_issue_match(tmp_path, monkeypatch, gh):
    client = _client(tmp_path, monkeypatch, GITHUB, WORD)
    with pytest.raises(forge.ForgeError, match="^privacy-scan: refused: denylist line 1 at comment$"):
        client.comment(5, f"see what {WORD.upper()} wrote")
    with pytest.raises(forge.ForgeError, match="^privacy-scan: refused: denylist line 1 at issue title$"):
        client.create_issue(f"Ask {WORD}", "a body", ["chore"])
    with pytest.raises(forge.ForgeError, match="^privacy-scan: refused: denylist line 1 at issue body$"):
        client.create_issue("A title", f"from {WORD}")
    assert _calls(gh) == []
    client.comment(5, "a clean comment")
    client.create_issue("A title", "a body")
    assert [call[:2] for call in _calls(gh)] == [["issue", "comment"], ["issue", "create"]]


def test_forge_client_fails_closed_without_the_scanners(tmp_path, monkeypatch, gh):
    client = _client(tmp_path, monkeypatch, GITHUB, WORD)
    monkeypatch.setenv("AL_GITLEAKS", str(tmp_path / "no-gitleaks-here"))
    with pytest.raises(forge.ForgeError, match="^privacy-scan: refused: gitleaks is not installed"):
        client.comment(5, "a clean comment")
    assert _calls(gh) == []


def test_forge_client_of_a_private_forge_is_not_guarded(tmp_path, monkeypatch, gh):
    client = _client(tmp_path, monkeypatch, {**GITHUB, "visibility": "private"}, WORD)
    monkeypatch.setenv("AL_GITLEAKS", str(tmp_path / "no-gitleaks-here"))
    monkeypatch.setenv("AL_PRIVATE_DENYLIST", str(tmp_path / "no-denylist-here.txt"))
    client.comment(5, f"see what {WORD} wrote")
    client.create_pr("feature/1234abcd-a-gate", "main", "feature: a gate", f"Asked by {WORD}.")
    assert [call[:2] for call in _calls(gh)] == [["issue", "comment"], ["pr", "list"], ["pr", "create"]]


def test_none_forge_is_not_guarded(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch, {"id": "none", "kind": "none", "remote": ""}, WORD)
    monkeypatch.setenv("AL_GITLEAKS", str(tmp_path / "no-gitleaks-here"))
    assert client.comment(1, f"about {WORD}") is None   # the none forge writes nowhere


def test_issue_title_is_sanitised():
    request = "FEATURE (owner request, msg 4821): add a gate before every push\n\nThe details follow."
    assert launch.issue_title(request) == "FEATURE: add a gate before every push"
    assert launch.issue_title("Fix the totals [from thread #77123] https://chat.example.org/t/9") == "Fix the totals"
    assert launch.issue_title("(only an attribution)") == "work request"
    assert launch.issue_title("") == "work request"
    long = launch.issue_title("Add " + "a very long request " * 12)
    assert len(long) <= launch.TITLE_CHARS and long.endswith("…")
