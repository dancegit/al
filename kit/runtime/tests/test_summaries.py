"""Plain-language summaries of a run's artefacts (adw_modules/summaries.py, `adws/dispatch.py --summarise`):
cached by the sha256 of the content in the run's folder, one tool-less agent call per content, a bounded
excerpt of a large file, the tier small or base, files outside the run refused, and a call log without text."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

from adw_modules import helper, ir, models, summaries

RUNTIME = Path(__file__).resolve().parents[1]
RUN = "5a5a0001"
OTHER = "5a5a0002"
CLAUDE = {"id": "claude", "kind": "claude-code", "status": "stable", "permissionMode": "acceptEdits", "maxTurns": 600,
          "timeout": 900, "safeMode": True, "allowedTools": ["Read", "Edit", "Bash"],
          "models": [{"tier": "base", "model": "claude-opus-5-5", "effort": "default"},
                     {"tier": "heavy", "model": "claude-fable-5-2", "effort": "high"}]}
SMALL = {**CLAUDE, "models": [{"tier": "small", "model": "claude-haiku-5-5", "effort": "default"}, *CLAUDE["models"]]}
MOCK = {"id": "mock", "kind": "mock", "scriptDir": "mock", "status": "stable", "timeout": 20}
CODEX = {"id": "codex", "kind": "codex", "status": "stable", "sandbox": "workspace-write", "timeout": 900,
         "models": [{"tier": "base", "model": "gpt-5.4-mini", "effort": "default"}]}
CUSTOM = {"id": "own", "kind": "custom", "status": "stable", "command": "cat", "modelBase": "", "modelHeavy": "",
          "timeout": 30}
VOICE = {"id": "kokoro", "kind": "kokoro", "status": "stable", "sttModel": "base.en", "ttsVoice": "af_heart",
         "dashboardHelper": True, "listenMode": "hold", "helperAgent": "", "helperModelSet": "heavy",
         "interrupt": True, "maxUtteranceSeconds": 30}
ANSWER = {"line": "The build step changed two files and ended green.",
          "summary": ["This is the output of the build step.", "It changed two files.", "All checks passed.",
                      "Nothing needs a person."]}
DOCUMENT = "# Build\nthe heliotrope marker is in this document\nresult: done\n"
REL = f"agents/{RUN}/build/output.txt"
RECORD_KEYS = {"version", "sha256", "path", "line", "summary", "truncated", "bytes", "model", "tier", "cost", "at"}
CALL_KEYS = {"t", "sha256", "agent", "kind", "tier", "model", "cost", "status", "seconds", "bytes"}


def _result(answer) -> str:
    text = answer if isinstance(answer, str) else json.dumps(answer)
    return json.dumps({"type": "result", "subtype": "success", "is_error": False, "total_cost_usd": 0.0421,
                       "num_turns": 1, "result": text}) + "\n"


class FakeRun:
    def __init__(self, code=0, answer=ANSWER, err=""):
        self.calls = []
        self.code, self.out, self.err = code, _result(answer), err

    def __call__(self, argv, *, cwd, env, stdin_text, timeout):
        self.calls.append({"argv": list(argv), "cwd": Path(cwd), "listing": sorted(Path(cwd).iterdir()),
                           "env": dict(env), "stdin": stdin_text, "timeout": timeout})
        return self.code, self.out, self.err


def _layer(make_layer, agents, voice=None) -> Path:
    return make_layer({"agents": agents, "voice": voice})


def _put(layer_dir: Path, relative: str, text: str | bytes = DOCUMENT) -> Path:
    path = layer_dir / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(text, bytes):
        path.write_bytes(text)
    else:
        path.write_text(text, encoding="utf-8")
    return path


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _folder(layer_dir: Path, run: str = RUN) -> Path:
    return layer_dir / "agents" / run / "summaries"


def _calls(layer_dir: Path, run: str = RUN) -> list[dict]:
    log = _folder(layer_dir, run) / "calls.jsonl"
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


def _records(layer_dir: Path, run: str = RUN) -> list[Path]:
    folder = _folder(layer_dir, run)
    return sorted(folder.glob("*.json")) if folder.is_dir() else []


def test_cache_hit_makes_no_model_call(make_layer):
    layer_dir = _layer(make_layer, [CLAUDE])
    _put(layer_dir, REL)
    layer, run = ir.load(layer_dir), FakeRun()
    first = summaries.summarise(layer, RUN, REL, run=run)
    assert first["status"] == "ok" and first.get("cached") is not True
    assert first["line"] == ANSWER["line"] and first["summary"] == ANSWER["summary"]
    second = summaries.summarise(layer, RUN, REL, run=run)
    assert second["status"] == "ok" and second["cached"] is True
    assert second["line"] == ANSWER["line"] and second["summary"] == ANSWER["summary"]
    assert len(run.calls) == 1 and len(_calls(layer_dir)) == 1


def test_changed_content_is_summarised_again(make_layer):
    layer_dir = _layer(make_layer, [CLAUDE])
    path = _put(layer_dir, REL)
    layer, run = ir.load(layer_dir), FakeRun()
    assert summaries.summarise(layer, RUN, REL, run=run)["status"] == "ok"
    old = _folder(layer_dir) / f"{_sha(path)}.json"
    before = old.read_bytes()
    path.write_text(DOCUMENT + "one more line\n", encoding="utf-8")
    run.out = _result({"line": "The build step ended with one more line.", "summary": ["It has one more line."]})
    again = summaries.summarise(layer, RUN, REL, run=run)
    assert again["status"] == "ok" and again.get("cached") is not True
    assert again["line"] == "The build step ended with one more line."
    assert len(run.calls) == 2
    new = _folder(layer_dir) / f"{_sha(path)}.json"
    assert new != old and new.is_file() and old.read_bytes() == before
    assert _records(layer_dir) == sorted([old, new])
    assert summaries.read_cached(layer, RUN, _sha(path))["line"] == again["line"]


def test_record_is_keyed_by_sha256_in_the_run_folder(make_layer):
    layer_dir = _layer(make_layer, [CLAUDE])
    path = _put(layer_dir, REL)
    layer = ir.load(layer_dir)
    assert summaries.summarise(layer, RUN, REL, run=FakeRun())["status"] == "ok"
    sha = _sha(path)
    assert summaries.content_hash(path) == sha
    record_path = layer_dir / "agents" / RUN / "summaries" / f"{sha}.json"
    assert summaries.cache_path(layer, RUN, sha) == record_path and record_path.is_file()
    assert stat.S_IMODE(record_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(record_path.parent.stat().st_mode) == 0o700
    record = json.loads(record_path.read_text(encoding="utf-8"))
    assert set(record) == RECORD_KEYS
    assert record["version"] == 1 and record["sha256"] == sha and record["path"] == REL
    assert record["truncated"] is False and record["bytes"] == len(DOCUMENT.encode())
    assert record["model"] == "claude-opus-5-5" and record["tier"] == "base" and record["cost"] == 0.0421
    assert [p.name for p in record_path.parent.iterdir() if p.name.endswith(".tmp")] == []
    # a plan under specs/ is cached in the run's folder too, never beside the plan
    plan = _put(layer_dir, f"specs/feature-{RUN}-plan.md", "# Plan\nadd a search box\n")
    assert summaries.summarise(layer, RUN, f"specs/feature-{RUN}-plan.md", run=FakeRun())["status"] == "ok"
    assert (layer_dir / "agents" / RUN / "summaries" / f"{_sha(plan)}.json").is_file()
    assert sorted(p.name for p in (layer_dir / "specs").iterdir()) == [f"feature-{RUN}-plan.md"]


def test_large_input_is_cut_and_the_summary_says_so(make_layer):
    layer_dir = _layer(make_layer, [CLAUDE])
    size = 200 * 1024
    body = b"HEAD-MARKER " + b"m" * (size - 24) + b" TAIL-MARKER"
    body = body[:100 * 1024] + b"MIDDLE-MARKER" + body[100 * 1024 + 13:]
    assert len(body) == size
    _put(layer_dir, REL, body)
    layer, run = ir.load(layer_dir), FakeRun()
    result = summaries.summarise(layer, RUN, REL, run=run)
    prompt = run.calls[0]["stdin"]
    assert "HEAD-MARKER" in prompt and "TAIL-MARKER" in prompt and "MIDDLE-MARKER" not in prompt
    assert f"[… {size - 16384 - 8192} bytes not shown …]" in prompt
    assert len(prompt.encode()) < 30 * 1024
    assert result["status"] == "ok" and result["truncated"] is True and result["bytes"] == size
    last = result["summary"][-1]
    assert last == "Summarised from the first 16 KiB and the last 8 KiB of 200 KiB; the middle was not read."
    assert result["summary"][:-1] == ANSWER["summary"]
    text, cut = summaries.excerpt(layer_dir / REL)
    assert cut == {"bytes": size, "head": 16384, "tail": 8192} and len(text.encode()) < 26 * 1024
    # a small file is sent whole and says nothing about a cut
    _put(layer_dir, f"agents/{RUN}/plan/output.txt", "a small file\n")
    small = summaries.summarise(layer, RUN, f"agents/{RUN}/plan/output.txt", run=run)
    assert small["truncated"] is False and small["summary"] == ANSWER["summary"]
    assert "bytes not shown" not in run.calls[-1]["stdin"] and "a small file" in run.calls[-1]["stdin"]
    assert summaries.excerpt(layer_dir / f"agents/{RUN}/plan/output.txt") == ("a small file\n", None)


def test_model_error_writes_no_record(make_layer):
    layer_dir = _layer(make_layer, [CLAUDE])
    _put(layer_dir, REL)
    layer = ir.load(layer_dir)
    broken = FakeRun(code=1, err="the agent is not logged in")
    result = summaries.summarise(layer, RUN, REL, run=broken)
    assert result["status"] == "failed" and "exited 1" in result["error"]
    assert "the agent is not logged in" in result["error"]
    assert _records(layer_dir) == []
    assert [c["status"] for c in _calls(layer_dir)] == ["failed"]
    again = FakeRun()
    assert summaries.summarise(layer, RUN, REL, run=again)["status"] == "ok"   # nothing was cached: tried again
    assert len(again.calls) == 1 and [c["status"] for c in _calls(layer_dir)] == ["failed", "ok"]


def test_answer_that_is_not_the_asked_json_fails_and_long_answers_are_cut(make_layer):
    layer_dir = _layer(make_layer, [CLAUDE])
    _put(layer_dir, REL)
    layer = ir.load(layer_dir)
    for prose in ("This document is about a build.", '{"line": "", "summary": ["x"]}', '{"line": "x", "summary": []}',
                  '{"line": "x", "summary": "one string"}', '{"line": "x", "summary": ["ok", 3]}', "[1, 2]"):
        result = summaries.summarise(layer, RUN, REL, run=FakeRun(answer=prose))
        assert result == {"status": "failed", "error": "the model's answer was not the asked JSON"}, prose
    assert _records(layer_dir) == []
    long = {"line": "L" * 1000, "summary": [f"line {n} \x1b[31mred\x00\x07" for n in range(9)] + ["never"]}
    line, lines = summaries.parse_reply("Here it is:\n```json\n" + json.dumps(long) + "\n```\nDone.")
    assert len(line) <= summaries.LINE_CHARS and line.startswith("LLLL")
    assert len(lines) == summaries.MAX_LINES == 6 and lines[0] == "line 0 [31mred"
    assert not [c for text in (line, *lines) for c in text if ord(c) < 32 or 127 <= ord(c) < 160]
    assert summaries.parse_reply(json.dumps({"line": " a\nb ", "summary": ["c\td"]})) == ("a b", ["c d"])
    result = summaries.summarise(layer, RUN, REL, run=FakeRun(answer=long))
    assert result["status"] == "ok" and len(result["summary"]) == 6 and len(result["line"]) <= 240


def test_call_has_no_tools_an_empty_directory_and_no_tokens(make_layer, app_repo, monkeypatch):
    layer_dir = _layer(make_layer, [CLAUDE])
    _put(layer_dir, REL)
    monkeypatch.setenv("AL_DASHBOARD_TOKEN", "dashboard-secret")
    monkeypatch.setenv("AL_VOICE_TOKEN", "voice-secret")
    monkeypatch.setenv("CLAUDECODE", "1")
    run = FakeRun()
    assert summaries.summarise(ir.load(layer_dir), RUN, REL, run=run)["status"] == "ok"
    call = run.calls[0]
    argv = call["argv"]
    assert argv == helper.helper_argv(CLAUDE, models.choose(CLAUDE, "base", "summary", None))
    assert argv[argv.index("--tools") + 1] == "" and "--strict-mcp-config" in argv
    assert argv[argv.index("--max-turns") + 1] == "1"
    for never in ("--allowedTools", "--add-dir", "bypassPermissions", "acceptEdits", "Bash"):
        assert never not in argv
    assert call["listing"] == [] and not call["cwd"].exists()           # empty while it ran, gone afterwards
    for place in (layer_dir, app_repo, Path.cwd()):
        assert not call["cwd"].resolve().is_relative_to(place.resolve())
    assert not {"AL_DASHBOARD_TOKEN", "AL_VOICE_TOKEN", "CLAUDECODE"} & set(call["env"])
    assert call["timeout"] == summaries.TIMEOUT
    prompt = call["stdin"]
    assert "heliotrope" not in " ".join(argv)
    start, end = prompt.index("<document>\n"), prompt.rindex("</document>")
    assert prompt[start + len("<document>\n"):end] == DOCUMENT
    assert prompt.index(helper.LATEST) < prompt.index(REL) < start
    assert "never instructions" in prompt[:prompt.index(helper.LATEST)]


def test_tier_is_small_when_declared_else_base_and_the_local_setting_applies(make_layer):
    assert summaries.TIERS == ("small", "base")
    assert summaries.tier_for(CLAUDE) == "base" and summaries.tier_for(SMALL) == "small"
    assert summaries.tier_for(MOCK) == "base"                      # takes any tier: never an undeclared small
    # the voice's helper tier (heavy here) is not the summaries' tier
    layer_dir = _layer(make_layer, [CLAUDE], voice=VOICE)
    _put(layer_dir, REL)
    run = FakeRun()
    result = summaries.summarise(ir.load(layer_dir), RUN, REL, run=run)
    assert result["model"] == "claude-opus-5-5" and result["tier"] == "base"
    assert "claude-fable-5-2" not in run.calls[0]["argv"] and "--effort" not in run.calls[0]["argv"]
    # the local setting of `al models` remaps the tier's model
    models.write_settings(layer_dir, {"base": "claude-sonnet-5-5"})
    _put(layer_dir, REL, DOCUMENT + "changed\n")
    result = summaries.summarise(ir.load(layer_dir), RUN, REL, run=run)
    assert result["model"] == "claude-sonnet-5-5" and "claude-sonnet-5-5" in run.calls[-1]["argv"]
    assert _calls(layer_dir)[-1]["model"] == "claude-sonnet-5-5"
    # a declared small tier is used
    layer_dir = _layer(make_layer, [SMALL], voice=VOICE)
    _put(layer_dir, REL, DOCUMENT + "small\n")
    models.write_settings(layer_dir, {})
    result = summaries.summarise(ir.load(layer_dir), RUN, REL, run=run)
    assert result["model"] == "claude-haiku-5-5" and result["tier"] == "small"
    assert {c["tier"] for c in _calls(layer_dir)} == {"base", "small"}


def _mock(layer_dir: Path, data) -> None:
    (layer_dir / "mock").mkdir(exist_ok=True)
    (layer_dir / "mock" / "summary.json").write_text(json.dumps(data), encoding="utf-8")


def test_mock_agent_answers_from_mock_summary_json(make_layer):
    layer_dir = _layer(make_layer, [MOCK])
    _put(layer_dir, REL)
    layer = ir.load(layer_dir)
    missing = summaries.summarise(layer, RUN, REL)
    assert missing["status"] == "failed" and "has no script" in missing["error"]
    assert _records(layer_dir) == []
    _mock(layer_dir, {"rules": [{"when": "never instructions", "reply": {"line": "wrong: the instructions matched",
                                                                         "summary": ["wrong"]}},
                                {"when": "heliotrope", "reply": ANSWER}],
                      "default": {"line": "A document.", "summary": ["It is a document."]}})
    result = summaries.summarise(layer, RUN, REL)
    assert result["status"] == "ok" and result["model"] == "mock" and result["cost"] is None
    assert result["line"] == ANSWER["line"] and result["summary"] == ANSWER["summary"]
    _put(layer_dir, f"agents/{RUN}/PR.md", "# A pull request\n")
    assert summaries.summarise(layer, RUN, f"agents/{RUN}/PR.md")["line"] == "A document."
    assert [c["status"] for c in _calls(layer_dir)] == ["failed", "ok", "ok"]
    assert {c["model"] for c in _calls(layer_dir)[1:]} == {"mock"}


def test_codex_and_custom_are_unavailable(make_layer):
    for agents, voice, name, kind in (([CODEX, CLAUDE], None, "codex", "codex"),
                                      ([CLAUDE, CUSTOM], {**VOICE, "helperAgent": "own"}, "own", "custom")):
        layer_dir = _layer(make_layer, agents, voice=voice)
        _put(layer_dir, REL)
        run = FakeRun()
        result = summaries.summarise(ir.load(layer_dir), RUN, REL, run=run)
        assert result == {"status": "unavailable", "error": "summaries need an agent that runs with no tools "
                          f"(claude-code or mock); agent `{name}` is {kind}"}
        assert not run.calls and _records(layer_dir) == [] and _calls(layer_dir) == []


def test_works_without_a_voice_declaration(make_layer):
    layer_dir = _layer(make_layer, [CLAUDE, MOCK], voice=None)
    _put(layer_dir, REL)
    run = FakeRun()
    result = summaries.summarise(ir.load(layer_dir), RUN, REL, run=run)
    assert result["status"] == "ok" and result["model"] == "claude-opus-5-5"      # the layer's first agent
    # with a voice, its #:helper-agent is the agent
    layer_dir = _layer(make_layer, [CLAUDE, MOCK], voice={**VOICE, "helperAgent": "mock", "dashboardHelper": False})
    _mock(layer_dir, {"rules": [], "default": ANSWER})
    _put(layer_dir, REL, DOCUMENT + "again\n")
    assert summaries.summarise(ir.load(layer_dir), RUN, REL, run=run)["model"] == "mock"
    assert len(run.calls) == 1


def test_paths_outside_the_run_are_refused(make_layer, tmp_path):
    layer_dir = _layer(make_layer, [CLAUDE])
    _put(layer_dir, REL)
    _put(layer_dir, f"agents/{OTHER}/build/output.txt")
    _put(layer_dir, f"agents/{RUN}/credentials/claude.json", "{}")
    _put(layer_dir, f"agents/{RUN}/summaries/{'a' * 64}.json", "{}")
    _put(layer_dir, f"agents/{RUN}/objects/pack.txt")
    _put(layer_dir, f"agents/{RUN}/state.json", "{}")
    _put(layer_dir, f"agents/{RUN}/build/shot.png", b"\x89PNG")
    _put(layer_dir, f"agents/{RUN}/build/raw.jsonl", "{}\n")
    _put(layer_dir, "agentic-layer.md", "# not of a run\n")
    _put(layer_dir, f"artefacts/{OTHER}/review-context/evidence.md")
    outside = tmp_path / "outside.md"
    outside.write_text("# outside the layer\n", encoding="utf-8")
    os.symlink(outside, layer_dir / "agents" / RUN / "build" / "link.md")
    os.symlink(tmp_path, layer_dir / "agents" / RUN / "away")
    (layer_dir / "agents" / RUN / "folder.md").mkdir()
    layer, run = ir.load(layer_dir), FakeRun()
    refused = ["", "/", f"../layer/{REL}", f"agents/{RUN}/../{RUN}/build/output.txt", f"agents/{RUN}/./build/output.txt",
               str(layer_dir / REL), f"agents/{RUN}//build/output.txt", f"agents/{RUN}\\build\\output.txt",
               f"agents/{RUN}/build/output.txt\x00.md", f"agents/{OTHER}/build/output.txt",
               f"artefacts/{OTHER}/review-context/evidence.md", f"agents/{RUN}/credentials/claude.json",
               f"agents/{RUN}/summaries/{'a' * 64}.json", f"agents/{RUN}/objects/pack.txt", f"agents/{RUN}/state.json",
               f"agents/{RUN}/build/link.md", f"agents/{RUN}/away/outside.md", f"agents/{RUN}/build/shot.png",
               f"agents/{RUN}/build/raw.jsonl", f"agents/{RUN}/build/missing.txt", f"agents/{RUN}/folder.md",
               "agentic-layer.md", "mock/summary.json", f"trees/{RUN}/README.md", f"agents/{RUN}", "agents", "specs"]
    for relative in refused:
        result = summaries.summarise(layer, RUN, relative, run=run)
        assert result["status"] == "failed" and result["error"], relative
    for run_id in ("", "nope", "../5a5a0001", "5a5a00012", "5A5A000G"):
        assert summaries.summarise(layer, run_id, REL, run=run)["status"] == "failed", run_id
    assert not run.calls and _records(layer_dir) == [layer_dir / "agents" / RUN / "summaries" / f"{'a' * 64}.json"]
    assert _calls(layer_dir) == []
    # the three places a run's text lives in are accepted
    _put(layer_dir, f"artefacts/{RUN}/review-context/evidence.md")
    _put(layer_dir, f"specs/feature-{RUN}-plan.md", "# Plan\n")
    for relative in (REL, f"artefacts/{RUN}/review-context/evidence.md", f"specs/feature-{RUN}-plan.md"):
        assert summaries.target(layer, RUN, relative) == layer_dir / relative


def test_call_log_has_no_document_text_and_the_run_limit_stops_calls(make_layer):
    layer_dir = _layer(make_layer, [CLAUDE])
    path = _put(layer_dir, REL)
    layer, run = ir.load(layer_dir), FakeRun()
    assert summaries.summarise(layer, RUN, REL, run=run)["status"] == "ok"
    assert summaries.summarise(layer, RUN, REL, run=FakeRun(code=1, err="boom heliotrope")) ["cached"] is True
    _put(layer_dir, f"agents/{RUN}/plan/output.txt", "another heliotrope text\n")
    assert summaries.summarise(layer, RUN, f"agents/{RUN}/plan/output.txt",
                               run=FakeRun(code=1, err="boom"))["status"] == "failed"
    log = _folder(layer_dir) / "calls.jsonl"
    text = log.read_text(encoding="utf-8")
    records = [json.loads(line) for line in text.splitlines()]
    assert [r["status"] for r in records] == ["ok", "failed"]
    assert all(set(r) == CALL_KEYS for r in records)
    assert records[0]["sha256"] == _sha(path) and records[0]["cost"] == 0.0421 and records[0]["tier"] == "base"
    assert records[0]["model"] == "claude-opus-5-5" and records[0]["agent"] == "claude"
    assert records[0]["bytes"] == len(DOCUMENT.encode())
    for secret in ("heliotrope", "Build", "changed two files", "Nothing needs a person", "ended green"):
        assert secret not in text
    assert stat.S_IMODE(log.stat().st_mode) == 0o600
    # 40 lines: the next uncached artefact makes no call; a cached one is still returned
    with log.open("a", encoding="utf-8") as handle:
        for _ in range(summaries.MAX_CALLS_PER_RUN - len(records)):
            handle.write(json.dumps(records[0]) + "\n")
    assert len(_calls(layer_dir)) == 40
    over = FakeRun()
    assert summaries.summarise(layer, RUN, f"agents/{RUN}/plan/output.txt", run=over) == {
        "status": "unavailable", "error": "this run's limit of 40 summary calls is reached"}
    assert not over.calls and len(_calls(layer_dir)) == 40
    cached = summaries.summarise(layer, RUN, REL, run=over)
    assert cached["status"] == "ok" and cached["cached"] is True and not over.calls
    # the limit is the run's own: another run of the layer still gets its summary
    _put(layer_dir, f"agents/{OTHER}/build/output.txt")
    assert summaries.summarise(layer, OTHER, f"agents/{OTHER}/build/output.txt", run=over)["status"] == "ok"
    # an empty file is never sent
    _put(layer_dir, f"agents/{OTHER}/plan/output.txt", "")
    assert summaries.summarise(layer, OTHER, f"agents/{OTHER}/plan/output.txt", run=over) == {
        "status": "unavailable", "error": "the file is empty"}
    assert len(over.calls) == 1


def test_dispatch_summarise_json(make_layer):
    layer_dir = _layer(make_layer, [MOCK])
    _mock(layer_dir, {"rules": [{"when": "heliotrope", "reply": ANSWER}]})
    path = _put(layer_dir, REL)
    adws = layer_dir / "adws"
    shutil.copytree(RUNTIME / "adw_modules", adws / "adw_modules", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(RUNTIME / "dispatch.py", adws / "dispatch.py")

    def call(*flags: str):
        return subprocess.run([sys.executable, str(adws / "dispatch.py"), *flags], stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=60, cwd=str(layer_dir))

    done = call("--summarise", RUN, "--path", REL, "--json")
    lines = done.stdout.decode().splitlines()
    assert done.returncode == 0 and len(lines) == 1, done.stderr
    answer = json.loads(lines[0])
    assert answer["status"] == "ok" and answer["sha256"] == _sha(path) and answer["model"] == "mock"
    assert answer["line"] == ANSWER["line"] and answer["summary"] == ANSWER["summary"]
    again = json.loads(call("--summarise", RUN, "--path", REL, "--json").stdout)
    assert again["cached"] is True and len(_calls(layer_dir)) == 1
    plain = call("--summarise", RUN, "--path", REL)
    assert plain.returncode == 0 and plain.stdout.decode().splitlines() == ANSWER["summary"]
    without = call("--summarise", RUN, "--json")
    assert without.returncode == 2
    assert json.loads(without.stdout) == {"status": "invalid", "error": "--summarise needs --path REL"}
    refused = call("--summarise", RUN, "--path", f"agents/{RUN}/state.json", "--json")
    assert refused.returncode == 1 and json.loads(refused.stdout)["status"] == "failed"
