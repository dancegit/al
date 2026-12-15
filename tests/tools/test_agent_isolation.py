"""Every agent al starts runs without the account's personal settings, hooks, instructions and plugins, and
may write only inside the layer: the real `al author` and `al scout --into` run a fake `claude` program
(set through AL_CLAUDE) that records its argv and what its environment points at. AL_AGENT_PERSONAL=1
brings the personal setup back. The scout and author agents may read al's meta/ and the application
(`--add-dir`) and run a fixed list of read-only commands (al_tools.read_rules); their prompts say how."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import AL, LAYER_TEMPLATE, ROOT, sh, status

sys.path.insert(0, str(ROOT / "tools"))
import al_tools  # noqa: E402
from fake_exec import write_executable  # noqa: E402

DEFINITION = LAYER_TEMPLATE.format(root="../notes", placement="(layer sibling)")

FAKE_CLAUDE = '''#!{python}
"""A stand-in for the claude CLI: records argv and its configuration folder, prints one result event."""
import json, os, sys
RECORD = {record!r}
os.makedirs(RECORD, exist_ok=True)
prompt = sys.stdin.read()
config = os.environ.get("CLAUDE_CONFIG_DIR")
with open(os.path.join(RECORD, "argv.json"), "w") as handle:
    json.dump(sys.argv[1:], handle)
with open(os.path.join(RECORD, "env.json"), "w") as handle:
    json.dump({{"CLAUDE_CONFIG_DIR": config,
               "listing": sorted(os.listdir(config)) if config and os.path.isdir(config) else None}}, handle)
if "author-layer.md" in prompt:
    with open("agentic.rkt", "w") as handle:
        handle.write({definition!r})
print(json.dumps({{"type": "result", "subtype": "success", "result": "done"}}), flush=True)
'''


@pytest.fixture
def world(tmp_path: Path):
    """A fake claude, a fake home with a personal Claude Code setup, and the environment al runs in."""
    record = tmp_path / "record"
    fake = tmp_path / "bin" / "claude"
    fake.parent.mkdir()
    write_executable(fake, FAKE_CLAUDE.format(python=sys.executable, record=str(record), definition=DEFINITION))
    racket = al_tools.find("racket").path
    uv_cache = subprocess.run(["uv", "cache", "dir"], capture_output=True, text=True).stdout.strip()
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    (home / ".claude" / "settings.json").write_text(json.dumps(
        {"hooks": {"PreToolUse": [{"matcher": "Edit", "hooks": [{"type": "command", "command": "echo personal hook"}]}]}}))
    (home / ".claude" / "CLAUDE.md").write_text("# Personal instructions\n\n- Always answer in verse.\n")
    (home / ".claude" / ".credentials.json").write_text('{"claudeAiOauth": {}}\n')
    env = {k: v for k, v in os.environ.items() if k not in ("AL_APP_ROOT", "CLAUDE_CONFIG_DIR", "AL_AGENT_PERSONAL")}
    env.update(HOME=str(home), XDG_CONFIG_HOME=str(home / ".config"), AL_CLAUDE=str(fake), AL_RACKET=racket,
               **({"UV_CACHE_DIR": uv_cache} if uv_cache else {}))
    return {"record": record, "home": home, "env": env}


def run_al(world, *args, ok: bool = True):
    cp = sh([AL, *args], env=world["env"])
    if ok:
        assert cp.returncode == 0, f"al {' '.join(map(str, args))}: {cp.returncode}\n{cp.stdout}\n{cp.stderr}"
    return cp


def recorded(world) -> tuple[list[str], dict]:
    record = world["record"]
    return json.loads((record / "argv.json").read_text()), json.loads((record / "env.json").read_text())


def allowed(argv: list[str]) -> list[str]:
    return argv[argv.index("--allowedTools") + 1].split(",")


def denied(argv: list[str]) -> list[str]:
    return argv[argv.index("--disallowedTools") + 1].split(",")


def assert_isolated(world, argv: list[str], env: dict, layer: Path, dirs: list[str]) -> None:
    assert argv[argv.index("--setting-sources") + 1] == "project"
    assert "--strict-mcp-config" in argv
    opened = argv[argv.index("--add-dir") + 1:]
    assert opened[:len(dirs)] == dirs                                  # al's meta/ and the application, for reading
    assert opened[len(dirs)].startswith("--")                          # an option follows the variadic flag
    assert argv.count("--add-dir") == 1
    writes = [t for t in allowed(argv) if t.startswith(("Edit", "Write"))]
    assert sorted(writes) == sorted([f"Edit(/{layer.resolve()}/**)", f"Write(/{layer.resolve()}/**)"])
    config = env["CLAUDE_CONFIG_DIR"]
    assert config and Path(config) != world["home"] / ".claude"
    assert env["listing"] == [".credentials.json"]                     # no settings, hooks, CLAUDE.md or plugins
    assert not Path(config).exists()                                   # the clean folder is removed after the run


def test_author_agent_runs_without_personal_settings(app, world):
    run_al(world, "init", app)
    layer = app.with_name("notes.al")
    cp = run_al(world, "author", layer)
    assert "agentic.rkt compiles" in cp.stdout
    argv, env = recorded(world)
    assert_isolated(world, argv, env, layer, [str(ROOT / "meta"), str(app.resolve())])
    assert f"Bash({ROOT}/tools/al compile:*)" in allowed(argv)
    assert sorted(t for t in allowed(argv) if not t.startswith(("Edit", "Write"))) == sorted(
        ["Read", "Grep", "Glob", f"Bash({ROOT}/tools/al compile:*)", *al_tools.read_rules(app.resolve())])
    assert argv[argv.index("--permission-mode") + 1] == "default"
    assert denied(argv) == al_tools.read_denials()                     # the options that write or start a program
    assert argv.index("--disallowedTools") < argv.index("--allowedTools") and argv[-2] == "--allowedTools"
    assert status(app) == ""


def test_personal_setup_on_request(app, world):
    run_al(world, "init", app)
    layer = app.with_name("notes.al")
    (layer / "local.env").write_text("AL_AGENT_PERSONAL=1\n")
    run_al(world, "author", layer)
    argv, env = recorded(world)
    assert "--setting-sources" not in argv and env["CLAUDE_CONFIG_DIR"] is None
    writes = [t for t in allowed(argv) if t.startswith(("Edit", "Write"))]
    assert writes == [f"Edit(/{layer.resolve()}/**)", f"Write(/{layer.resolve()}/**)"]   # the write rules stay
    assert denied(argv) == al_tools.read_denials()                     # and so do the deny rules


def test_scout_agent_is_isolated_too(app, world):
    layer = app.with_name("notes.al")
    run_al(world, "init", app)
    run_al(world, "scout", app, "--into", layer, "--agent", "claude-code", "--timeout", "60")
    argv, env = recorded(world)
    assert_isolated(world, argv, env, layer, [str(ROOT / "meta"), str(app.resolve())])
    assert sorted(t for t in allowed(argv) if not t.startswith(("Edit", "Write"))) == sorted(
        ["Read", "Grep", "Glob", *al_tools.read_rules(app.resolve())])
    assert f"Bash(git -C {app.resolve()}:*)" not in allowed(argv)      # no blanket git rule: it allowed writing too
    assert denied(argv) == al_tools.read_denials()                     # the options that write or start a program
    assert argv.index("--disallowedTools") < argv.index("--allowedTools") and argv[-2] == "--allowedTools"
    assert status(app) == "" and "scout-" not in subprocess.run(
        ["git", "-C", str(app), "worktree", "list"], capture_output=True, text=True).stdout


def test_the_read_rules_are_the_read_only_commands_and_nothing_that_writes():
    rules = al_tools.read_rules(Path("/w/fern"))
    assert rules == [
        "Bash(git -C /w/fern status:*)", "Bash(git -C /w/fern ls-files:*)", "Bash(git -C /w/fern log:*)",
        "Bash(git -C /w/fern diff:*)", "Bash(git -C /w/fern rev-parse:*)", "Bash(git -C /w/fern show:*)",
        "Bash(git -C /w/fern remote get-url:*)",
        "Bash(git -C /w/fern remote)", "Bash(git -C /w/fern remote -v)",
        "Bash(git -C /w/fern symbolic-ref HEAD)", "Bash(git -C /w/fern symbolic-ref --short HEAD)",
        "Bash(cat:*)", "Bash(ls:*)", "Bash(head:*)", "Bash(tail:*)", "Bash(wc:*)", "Bash(rg:*)", "Bash(echo:*)"]
    assert al_tools.read_rules(None) == rules[11:]                     # without a codebase: no git rule at all

    def matches(rule: str, command: str) -> bool:
        """Whether the permission rule allows the command: `X:*` is a prefix of whole words, else exact."""
        body = rule.removeprefix("Bash(").removesuffix(")")
        if body.endswith(":*"):
            return command == body[:-2] or command.startswith(body[:-2] + " ")
        return command == body

    for writing in ("commit -m x", "push", "push origin main", "checkout main", "add .", "reset --hard",
                    "remote add evil https://example.org/x.git", "symbolic-ref HEAD refs/heads/other"):
        command = f"git -C /w/fern {writing}"
        assert not any(matches(rule, command) for rule in rules), command
    assert not any(re.search(r"git -C /w/fern (commit|push|checkout|add|reset|remote add|symbolic-ref HEAD refs)", rule)
                   for rule in rules)
    assert not any(rule.startswith("Bash(git -C /w/fern:") or rule.startswith("Bash(git:") for rule in rules)
    names = {rule.removeprefix("Bash(").split(":")[0].split(" ")[0] for rule in rules}
    assert names == {"git", "cat", "ls", "head", "tail", "wc", "rg", "echo"}
    assert not names & {"rm", "mv", "cp", "tee", "curl", "wget", "sh", "bash", "python", "python3"}
    for reading in ("status --short", "ls-files", "log -3 --format=%h", "remote -v", "remote get-url origin",
                    "symbolic-ref --short HEAD", "rev-parse --symbolic --branches --remotes"):
        assert any(matches(rule, f"git -C /w/fern {reading}") for rule in rules), reading


def test_the_read_only_commands_cannot_write_or_start_a_program():
    rules = al_tools.read_denials()
    assert rules == ["Bash(git *--ou*)", "Bash(rg *--pre*)", "Bash(rg *--hostname-bin*)"]

    def denies(rule: str, command: str) -> bool:
        """Whether the deny rule refuses the command: `*` stands for any text, anywhere in the rule."""
        body = rule.removeprefix("Bash(").removesuffix(")")
        return re.fullmatch(".*".join(re.escape(part) for part in body.split("*")), command, re.DOTALL) is not None

    for refused in ("git -C /w/fern log --output=/w/fern/x -1", "git -C /w/fern show --output /w/fern/x",
                    "git -C /w/fern diff HEAD~1 --output=/tmp/x", "rg --pre /w/fern.al/run.sh a .",
                    "rg a --pre=/w/fern.al/run.sh", "rg --hostname-bin /w/fern.al/run.sh a"):
        assert any(denies(rule, refused) for rule in rules), refused
    for reading in ("git -C /w/fern log --oneline -5", "git -C /w/fern log -3 --format=%h",
                    "git -C /w/fern diff --stat", "git -C /w/fern show HEAD:README.md",
                    "git -C /w/fern status --short", "rg -n needle src", "rg --files", "cat a", "echo done"):
        assert not any(denies(rule, reading) for rule in rules), reading
    assert all(rule.startswith(("Bash(git ", "Bash(rg ")) for rule in rules)   # nothing wider is refused


TOOL_RULE = ("- Tools: read files with the Read tool (Grep and Glob to search), run git only as `git -C <path> …`, and "
             "run one command per call. Never `cd` before git and never chain commands (`;`, `&&`, `|`): such a call "
             "is refused.")


def test_the_templates_pin_how_the_agent_reads_and_runs_git():
    for name in ("scout-codebase.md", "author-layer.md"):
        text = (ROOT / "meta" / "commands" / name).read_text(encoding="utf-8")
        assert TOOL_RULE in text.splitlines(), name
        assert text.split("## Instructions\n\n", 1)[1].splitlines()[0] == TOOL_RULE, name      # the first instruction
    scout = (ROOT / "meta" / "commands" / "scout-codebase.md").read_text(encoding="utf-8")
    assert "for-each-ref" not in scout                                  # not among the pre-allowed commands
    assert "`git -C APP_DIR rev-parse --symbolic --branches --remotes`" in scout
