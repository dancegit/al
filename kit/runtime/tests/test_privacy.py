"""The privacy gate (adw_modules/privacy.py): both detectors, fail closed, redaction, the sanitiser.
Every repository, denylist and gitleaks here is temporary; the words are invented."""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

import privacy_fixtures
from adw_modules import privacy
from adw_modules.errors import StepFailed
from adw_modules.state import ADWState

WORD = "zorblat"
OTHER = "quuxmere"
PATTERN = r"zorb[l1]at"


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.org", *args],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def _commit(repo: Path, files: dict[str, str], message: str) -> str:
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    _commit(path, {"README.md": "hello\n"}, "base")
    _git(path, "branch", "base")
    return path


@pytest.fixture
def deny(tmp_path: Path, monkeypatch) -> Path:
    path = privacy_fixtures.denylist(tmp_path / "deny", "# words that never leave", PATTERN, OTHER)
    monkeypatch.setenv("AL_PRIVATE_DENYLIST", str(path))
    return path


def _layer(tmp_path: Path, repo: Path, forge: dict | None = None) -> SimpleNamespace:
    layer_dir = tmp_path / "layer"
    layer_dir.mkdir(exist_ok=True)
    return SimpleNamespace(ir={"forge": forge or {"id": "none", "kind": "none", "remote": "origin"}},
                           app_root=repo, layer_dir=layer_dir, default_branch="main")


def _nowhere(capsys, *values, words=(WORD, PATTERN)) -> None:
    """None of `words` is in the values (as JSON) or in what was printed."""
    out = capsys.readouterr()
    shown = out.out + out.err + "".join(json.dumps(value, default=str) for value in values)
    for word in words:
        assert word not in shown, f"{word!r} leaked"


def test_denylist_match_in_a_diff_line_names_file_line_and_denylist_line_never_the_text(repo, deny, capsys):
    head = _commit(repo, {"src/app.py": f"import os\n\nNAME = '{WORD}'\n"}, "add the app")
    result = privacy.scan(repo, rev_args=["base..HEAD"])
    assert result["status"] == "refused" and result["commits"] == 1 and result["patterns"] == 2
    [found] = result["findings"]
    assert found == {"detector": "denylist", "rule": "denylist line 2", "where": f"src/app.py:3 (commit {head[:12]})"}
    assert privacy.summary(result) == f"privacy-scan: refused: denylist line 2 at src/app.py:3 (commit {head[:12]})"
    _nowhere(capsys, result, privacy.summary(result))


def test_commit_message_match_is_refused(repo, deny, capsys):
    head = _commit(repo, {"a.txt": "fine\n"}, f"tidy up\n\nasked for by {WORD.upper()} last week")
    result = privacy.scan(repo, rev_args=["base..HEAD"])
    assert result["status"] == "refused"
    assert [item["where"] for item in result["findings"]] == [f"message of commit {head[:12]}"]
    assert re.fullmatch(r"message of commit [0-9a-f]{12}", result["findings"][0]["where"])
    _nowhere(capsys, result, privacy.summary(result), words=(WORD, WORD.upper(), PATTERN))


def test_branch_name_match_is_refused(repo, deny, capsys):
    result = privacy.scan(repo, texts={"branch name": f"feature/1234abcd-{WORD}-report"})
    assert result["status"] == "refused"
    assert result["findings"] == [{"detector": "denylist", "rule": "denylist line 2", "where": "branch name"}]
    _nowhere(capsys, result, privacy.summary(result))


def test_pr_body_match_is_refused(repo, deny, capsys):
    body = f"## Summary\n\nA change.\n\nSee the note from {OTHER}.\n"
    result = privacy.scan(repo, texts={"PR title": "chore: a change", "PR body": body})
    assert result["status"] == "refused"
    assert result["findings"] == [{"detector": "denylist", "rule": "denylist line 3", "where": "PR body"}]
    _nowhere(capsys, result, privacy.summary(result), words=(OTHER,))


def test_a_private_file_name_is_not_printed(repo, deny, capsys):
    head = _commit(repo, {f"notes/{WORD}-plan.md": f"line one\nabout {OTHER}\n"}, "add notes")
    result = privacy.scan(repo, rev_args=["base..HEAD"])
    assert result["status"] == "refused"
    assert sorted(item["where"] for item in result["findings"]) == [
        f"<a file with a private name>:2 (commit {head[:12]})", f"a file name (commit {head[:12]})"]
    _nowhere(capsys, result, privacy.summary(result), words=(WORD, OTHER, "plan.md", "notes/"))


def test_gitleaks_finding_is_refused_and_redacted(repo, deny, tmp_path, monkeypatch, capsys):
    head = _commit(repo, {"config.py": "KEY = 'invented'\n"}, "add config")
    row = privacy_fixtures.finding("generic-api-key", "config.py", 1, head, Match="KEY = REDACTED",
                                   Author="A. Person", Email="person@example.org", Description="an invented rule")
    monkeypatch.setenv("AL_GITLEAKS", str(privacy_fixtures.fake_gitleaks(tmp_path / "bin", [row])))
    result = privacy.scan(repo, rev_args=["base..HEAD"])
    assert result["status"] == "refused"
    assert result["findings"] == [{"detector": "gitleaks", "rule": "generic-api-key",
                                   "where": f"config.py:1 (commit {head[:12]})"}]
    _nowhere(capsys, result, privacy.summary(result), words=("REDACTED", "A. Person", "person@", "invented rule"))


def test_gitleaks_gets_the_allowlist_of_the_application_checkout(repo, deny, tmp_path, monkeypatch):
    app = tmp_path / "app"
    app.mkdir()
    (app / ".gitleaks.toml").write_text("title = 'invented'\n", encoding="utf-8")
    worktree_copy = repo / ".gitleaks.toml"   # a run's own copy must never be the one that is used
    worktree_copy.write_text("title = 'the run wrote this'\n", encoding="utf-8")
    _commit(repo, {"tests/fixture.py": "TOKEN = 'invented-fixture-value'\n"}, "add a fixture")
    record = tmp_path / "argv.jsonl"
    monkeypatch.setenv("AL_GITLEAKS", str(privacy_fixtures.fake_gitleaks(tmp_path / "bin", record=record)))
    result = privacy.scan(repo, rev_args=["base..HEAD"], config_root=app)
    assert result["status"] == "passed", result
    [argv] = [json.loads(line) for line in record.read_text().splitlines()]
    assert argv[0] == "git" and "--redact" in argv and "--log-opts=base..HEAD" in argv
    assert argv[argv.index("--config") + 1] == str(app / ".gitleaks.toml")
    assert argv[-1] == str(repo)
    # without the file in the application, no --config is passed (gitleaks' own defaults apply)
    record.unlink()
    assert privacy.scan(repo, rev_args=["base..HEAD"], config_root=tmp_path / "elsewhere")["status"] == "passed"
    assert "--config" not in json.loads(record.read_text().splitlines()[0])


def test_no_gitleaks_binary_is_refused(repo, deny, tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("AL_GITLEAKS")
    monkeypatch.setenv("PATH", "")
    result = privacy.scan(repo, texts={"branch name": "feature/fine"})
    assert result["status"] == "error" and result["error"] == "gitleaks is not installed: install it or set AL_GITLEAKS"
    state = ADWState(adw_id="1234abcd", adw="demo")
    with pytest.raises(StepFailed) as raised:
        privacy.gate(_layer(tmp_path, repo), state, "ship", repo=repo, texts={"branch name": "feature/fine"}, what="ship")
    assert raised.value.step == "ship"
    assert raised.value.reason.startswith("privacy-scan: refused: gitleaks is not installed")
    assert state.privacy["status"] == "error" and state.privacy["scans"][-1]["step"] == "ship"
    # a named program that does not exist is refused the same way
    monkeypatch.setenv("AL_GITLEAKS", str(tmp_path / "no-such-gitleaks"))
    assert privacy.scan(repo, texts={"branch name": "feature/fine"})["status"] == "error"


def test_no_denylist_file_is_refused(repo, tmp_path, monkeypatch, capsys):
    missing = tmp_path / "nowhere" / "list.txt"
    monkeypatch.setenv("AL_PRIVATE_DENYLIST", str(missing))
    named = privacy.scan(repo, texts={"branch name": "feature/fine"})
    home = tmp_path / "empty-home"
    home.mkdir()
    monkeypatch.delenv("AL_PRIVATE_DENYLIST")
    monkeypatch.setenv("HOME", str(home))
    default = privacy.scan(repo, texts={"branch name": "feature/fine"})
    for result in (named, default):
        assert result["status"] == "error"
        assert result["error"] == ("the private denylist cannot be read: set AL_PRIVATE_DENYLIST or write "
                                   "~/.config/al/private-denylist.txt")
        assert privacy.summary(result).startswith("privacy-scan: refused: the private denylist cannot be read")
    _nowhere(capsys, named, default, words=(str(missing), str(home), str(tmp_path)))


def test_invalid_denylist_line_is_refused_without_the_pattern(repo, tmp_path, monkeypatch, capsys):
    broken = "zorb(lat"
    monkeypatch.setenv("AL_PRIVATE_DENYLIST", str(privacy_fixtures.denylist(tmp_path / "bad", broken, OTHER)))
    result = privacy.scan(repo, texts={"branch name": "feature/fine"})
    assert result["status"] == "error" and result["error"] == "denylist line 1 is not a valid pattern"
    _nowhere(capsys, result, privacy.summary(result), words=(broken, "unterminated", "missing )"))


def test_gitleaks_error_exit_is_refused(repo, deny, tmp_path, monkeypatch, capsys):
    _commit(repo, {"a.txt": "fine\n"}, "a commit")
    noise = "invented scanner output"
    monkeypatch.setenv("AL_GITLEAKS", str(privacy_fixtures.fake_gitleaks(tmp_path / "bin", exit_code=2, output=noise)))
    result = privacy.scan(repo, rev_args=["base..HEAD"])
    assert result["status"] == "error" and result["error"] == "gitleaks failed (exit 2)"
    assert privacy.summary(result) == "privacy-scan: refused: gitleaks failed (exit 2)"
    _nowhere(capsys, result, words=(noise,))


def test_passed_summary_counts_commits_and_patterns(repo, tmp_path, monkeypatch):
    monkeypatch.setenv("AL_PRIVATE_DENYLIST", str(privacy_fixtures.denylist(
        tmp_path / "three", PATTERN, "", "# a comment", OTHER, "wibblefrotz")))
    _commit(repo, {"a.txt": "one\n"}, "first")
    _commit(repo, {"b.txt": "two\n"}, "second")
    result = privacy.scan(repo, rev_args=["base..HEAD"], texts={"branch name": "feature/fine", "PR body": ""})
    assert result == {"status": "passed", "commits": 2, "patterns": 3, "findings": [], "error": ""}
    assert privacy.summary(result) == "privacy-scan: passed (gitleaks 2 commits, denylist 3 patterns)"


def test_refused_summary_shows_ten_findings_and_counts_the_rest(repo, deny):
    _commit(repo, {"many.txt": "".join(f"{WORD} {n}\n" for n in range(13))}, "many lines")
    result = privacy.scan(repo, rev_args=["base..HEAD"])
    assert len(result["findings"]) == 13
    line = privacy.summary(result)
    assert line.count("denylist line 2 at many.txt:") == 10 and line.endswith(" and 3 more")


def test_private_forge_skips_the_gate_and_records_skipped(repo, tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("AL_GITLEAKS")
    monkeypatch.setenv("PATH", "")
    monkeypatch.setenv("AL_PRIVATE_DENYLIST", str(tmp_path / "missing.txt"))
    layer = _layer(tmp_path, repo, {"id": "github", "kind": "github", "visibility": "private"})
    state = ADWState(adw_id="1234abcd", adw="demo")
    result = privacy.gate(layer, state, "ship", repo=repo, texts={"branch name": f"feature/{WORD}"}, what="ship")
    assert result["status"] == "skipped"
    line = "privacy-scan: skipped (the forge is declared private (#:visibility private))"
    assert privacy.summary(result) == line
    assert state.privacy["status"] == "skipped" and state.privacy["summary"] == line
    assert [scan["status"] for scan in state.privacy["scans"]] == ["skipped"]
    saved = json.loads((layer.layer_dir / "agents/1234abcd/state.json").read_text())
    assert saved["privacy"]["summary"] == line
    assert f"[adw 1234abcd] {line}" in capsys.readouterr().out
    assert privacy.visibility(_layer(tmp_path, repo)) == "public"


def test_state_without_a_scan_has_no_privacy_key(tmp_path):
    state = ADWState(adw_id="1234abcd", adw="demo")
    assert "privacy" not in json.loads(state.save(tmp_path).read_text())


def test_before_push_scans_what_the_remote_does_not_hold(repo, deny, tmp_path, capsys):
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True, capture_output=True)
    _git(repo, "remote", "add", "origin", str(bare))
    _commit(repo, {"old.txt": f"{WORD} was here before\n"}, "already on the remote")
    _git(repo, "push", "-q", "origin", "main")
    _git(repo, "fetch", "-q", "origin")
    _commit(repo, {"new.txt": "fine\n"}, "new work")
    layer, state = _layer(tmp_path, repo), ADWState(adw_id="1234abcd", adw="demo")
    passed = privacy.before_push(layer, state, "ship", repo=repo, remote="origin", commit="refs/heads/main", name="main")
    assert passed["status"] == "passed" and passed["commits"] == 1    # only the commit the remote lacks
    with pytest.raises(StepFailed) as raised:
        privacy.before_push(layer, state, "tag", repo=repo, remote="origin", commit="refs/heads/main",
                            name=f"v1-{WORD}", label="tag name")
    assert raised.value.reason == "privacy-scan: refused: denylist line 2 at tag name"
    assert [scan["what"] for scan in state.privacy["scans"]] == ["push of branch name", "push of tag name"]
    _nowhere(capsys, state.privacy)


@pytest.mark.parametrize("title, expected", [
    ("FEATURE (owner request): add a gate", "FEATURE: add a gate"),
    ("[from the owner] Add a gate", "Add a gate"),
    ("Add a gate (asked in msg 4821 by someone", "Add a gate"),
    ("Add a gate, see msg 4821 and thread #77123", "Add a gate, see and"),
    ("Add a gate, Telegram message id 99x1", "Add a gate"),
    ("Add a gate https://chat.example.org/c/12345 now", "Add a gate now"),
    ("Add a gate for @someone <someone@example.org>", "Add a gate for"),
    ("Add a gate, mail person@example.org about it", "Add a gate, mail about it"),
    ("Add a gate 20261115093045", "Add a gate"),
    ("\n\n  Add a gate before every push  \nsecond line", "Add a gate before every push"),
    ("Add a gate before every push", "Add a gate before every push"),
    ("BUG: totals are wrong for 12 workers", "BUG: totals are wrong for 12 workers"),
    ("(only an attribution)", ""),
    ("", ""),
])
def test_sanitiser_drops_parenthesised_attributions_and_chat_references(title, expected):
    assert privacy.sanitise_title(title) == expected


def test_sanitiser_keeps_the_title_short():
    title = " ".join(["gate"] * 40)
    assert len(title) >= 199
    short = privacy.sanitise_title(title)
    assert len(short) <= 60 and short.endswith("…")
    assert short[:-1] == " ".join(["gate"] * short.count("gate")), "cut at a word boundary"
    assert len(privacy.sanitise_title(title, 30)) <= 30
    assert privacy.sanitise_title("x" * 200) == "x" * 59 + "…"   # one huge word is cut where the room ends
