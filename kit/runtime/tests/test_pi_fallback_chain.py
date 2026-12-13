"""Per-tier model chains for the pi agent: a tier may name an ordered list of pi models; a pi call that
pi or its provider refuses (429, 402, 5xx, 401/403, an unreachable provider, a local server that does
not come up) is retried once on the next model of the chain, recorded as the Claude limit fallback is
(`ranOnFallback`, a `model.fallback` event, a known reset in agents/model-limits.json). A task failure
never hops, the chain is walked once, and a chain on an agent that does not run on pi is refused at
start. Git is real; pi is a fake `pi` on PATH that answers by `--model`. The clock is the fake of
test_usage.py."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
from pathlib import Path

import pytest

from adw_modules import models, pi_stream, usage
from adw_modules.runner import main
from fake_exec import write_executable
from test_usage import ADW_ID, CLAUDE, WEEKLY_ISO, WEEKLY_RESET, _events, _layer, _state, clock  # noqa: F401 — clock is autouse

M1, M2, M3 = "fake-hosted/m1", "fake-local/m2", "fake-local/m3"
STEPS = [{"name": "plan", "kind": "run", "command": "plan", "modelSet": "inherit"},   # plan: heavy
         {"name": "review", "kind": "review"}, {"name": "ship", "kind": "ship"}]
KEY = "sk-test-not-a-real-key"
FAKE_PI = """#!/usr/bin/env python3
import json, os, sys
argv = sys.argv[1:]
model = argv[argv.index("--model") + 1] if "--model" in argv else ""
open(os.environ["FAKE_PI_LOG"], "a", encoding="utf-8").write(model + "\\n")
kind = json.loads(os.environ.get("FAKE_PI_ANSWERS", "{}")).get(model, "ok")
usage = {"input": 10, "output": 5}
def emit(event):
    print(json.dumps(event), flush=True)
emit({"type": "session", "id": "s-1", "cwd": os.getcwd()})
if kind == "ok":
    emit({"type": "message_end", "message": {"role": "assistant", "content": [{"type": "text", "text": "done"}],
                                              "usage": usage}})
    emit({"type": "agent_end"})
    sys.exit(0)
if kind == "task-fail":
    emit({"type": "message_end", "message": {"role": "assistant", "usage": usage, "content": [
        {"type": "toolCall", "id": "c1", "name": "bash", "arguments": {"command": "true"}}]}})
    emit({"type": "agent_end"})
    sys.exit(0)
if kind == "429":
    error = ("429 Too Many Requests: rate limit exceeded; X-RateLimit-Reset: " + os.environ.get("FAKE_PI_RESET_MS", "")
             + "; key " + os.environ.get("OPENROUTER_API_KEY", ""))
else:
    error = "503 Service Unavailable"
emit({"type": "message_end", "message": {"role": "assistant", "content": [], "errorMessage": error}})
emit({"type": "agent_end"})
sys.exit(1)
"""


@pytest.fixture
def fake_pi(tmp_path, monkeypatch):
    """`pi` on PATH: logs each `--model` to $FAKE_PI_LOG and answers by $FAKE_PI_ANSWERS ({model: kind})."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    write_executable(bindir / "pi", FAKE_PI)
    log = tmp_path / "pi-models.log"
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_PI_LOG", str(log))
    monkeypatch.setenv("FAKE_PI_RESET_MS", str(WEEKLY_RESET * 1000))
    for key in (models.PI_ENV_MODEL, "AL_PI_PROGRAM", models.ENV_MODELS, models.ENV_AGENT, "OPENROUTER_API_KEY"):
        monkeypatch.delenv(key, raising=False)

    def use(answers: dict[str, str]) -> None:
        monkeypatch.setenv("FAKE_PI_ANSWERS", json.dumps(answers))

    def called() -> list[str]:
        return log.read_text(encoding="utf-8").split() if log.exists() else []
    use.called = called
    return use


def _run(layer_dir: Path, chain: str, adw_id: str = ADW_ID) -> int:
    return main("demo", layer_dir, ["x", "--adw-id", adw_id, "--agent", "pi", "--model", f"heavy={chain}"])


def _record(data: dict, step: str = "plan") -> dict:
    return next(r for r in reversed(data["steps"]) if r["name"] == step)


def _calls(data: dict) -> list[str]:
    return [c["model"] for c in data["agent_calls"]]


def _fallbacks(layer_dir: Path, adw_id: str = ADW_ID) -> list[dict]:
    return [e for e in _events(layer_dir, adw_id) if e["type"] == "model.fallback"]


def _limits_file(layer_dir: Path) -> Path:
    return layer_dir / "agents" / usage.MODEL_LIMITS_NAME


# ------------------------------------------------------------------------------------ the refusal classifier

@pytest.mark.parametrize("text, code", [
    ("429 Too Many Requests", "limit:rate"), ("402 Payment Required", "limit:quota"),
    ("insufficient credits", "limit:quota"), ("503 Service Unavailable", "provider:overloaded"),
    ("model overloaded", "provider:overloaded"), ("401 Unauthorized", "provider:auth"),
    ("403 Forbidden", "provider:auth"), ("fetch failed", "provider:unreachable"),
    ("connect ECONNREFUSED 127.0.0.1:8081", "provider:unreachable")])
def test_refusals_are_classified_from_the_error_text(text, code):
    assert pi_stream.refusal(text) == code


def test_a_task_error_text_is_not_a_refusal():
    for text in ("400 maximum context length exceeded", "used 512 tokens", "tool bash failed", ""):
        assert pi_stream.refusal(text) == ""
    result = pi_stream.Translator().result(0)
    assert result["is_error"] is True and "refusal" not in result
    t = pi_stream.Translator()
    list(t.feed({"type": "message_end", "message": {"role": "assistant", "content": [],
                                                    "errorMessage": "429 Too Many Requests"}}))
    assert t.result(1)["refusal"] == {"reason": "limit:rate", "until": None}


def test_a_reset_time_is_read_from_retry_after_and_the_ratelimit_reset():
    now = 1795000000.0
    expected = dt.datetime.fromtimestamp(now + 120, dt.timezone.utc).isoformat()
    assert pi_stream.reset_until("retry-after: 120", now=now) == expected
    assert pi_stream.reset_until('"X-RateLimit-Reset":"1795096800000"') == "2026-11-19T14:00:00+00:00"
    assert pi_stream.reset_until("429 Too Many Requests") is None


def test_a_local_server_that_does_not_come_up_is_a_refusal(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(pi_stream, "LOCAL_SERVERS", {"fake-local": ("http://127.0.0.1:9/health", "fake-unit")})
    marker = tmp_path / "pi-ran"
    never = tmp_path / "never-pi"
    write_executable(never, f"#!/bin/sh\ntouch {marker}\nexit 1\n")
    started = []
    monkeypatch.setattr(pi_stream.subprocess, "run", lambda *a, **k: started.append(a))
    monkeypatch.setenv("AL_PI_SERVER_WAIT", "0")
    prompt = tmp_path / "prompt.md"
    prompt.write_text("do it", encoding="utf-8")
    assert pi_stream.main(["--model", "fake-local/m", "--prompt-file", str(prompt), "--pi", str(never)]) == 1
    printed = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    (result,) = printed
    assert result["type"] == "result" and result["is_error"] is True
    assert result["refusal"] == {"reason": "provider:local-server", "until": None}
    assert "fake-unit" in result["result"]
    assert started and not marker.exists()


# ------------------------------------------------------------------------------------ runs with a chain

def test_a_429_on_the_first_model_is_retried_once_on_the_next_and_recorded(make_layer, fake_pi):
    layer_dir = _layer(make_layer, agents=[CLAUDE], steps_=STEPS)
    fake_pi({M1: "429", M2: "ok"})
    assert _run(layer_dir, f"{M1},{M2}") == 0
    data = _state(layer_dir)
    assert data["status"] == "passed"
    assert _calls(data) == [M1, M2] and fake_pi.called() == [M1, M2]
    plan = _record(data)
    assert plan["ranOnFallback"] == {"from": M1, "to": M2, "reason": "limit:rate"}
    assert plan["model"] == M2 and plan["model_from"] == models.MODEL_FROM_FALLBACK
    assert data["agent_calls"][1]["ranOnFallback"] == plan["ranOnFallback"]
    seen = _fallbacks(layer_dir)
    assert len(seen) == 1 and (seen[0]["from"], seen[0]["to"], seen[0]["reason"]) == (M1, M2, "limit:rate")
    kept = json.loads(_limits_file(layer_dir).read_text())["models"]
    assert kept[M1]["until"] == WEEKLY_ISO and kept[M1]["reason"] == "limit:rate"
    assert not (layer_dir / models.SETTINGS_FILE).exists()
    assert (layer_dir / "agents" / ADW_ID / "plan" / "raw.fake-hosted_m1.jsonl").is_file()


def test_the_chain_is_walked_once(make_layer, fake_pi):
    layer_dir = _layer(make_layer, agents=[CLAUDE], steps_=STEPS)
    fake_pi({M1: "503", M2: "503", M3: "503"})
    assert _run(layer_dir, f"{M1},{M2},{M3}") == 1
    data = _state(layer_dir)
    assert data["status"] == "failed"
    assert _calls(data) == [M1, M2, M3] and fake_pi.called() == [M1, M2, M3]
    assert [(e["from"], e["to"]) for e in _fallbacks(layer_dir)] == [(M1, M2), (M2, M3)]
    assert not _limits_file(layer_dir).exists()


def test_an_ordinary_task_failure_does_not_fall_back(make_layer, fake_pi):
    layer_dir = _layer(make_layer, agents=[CLAUDE], steps_=STEPS)
    fake_pi({M1: "task-fail", M2: "ok"})
    assert _run(layer_dir, f"{M1},{M2}") == 1
    data = _state(layer_dir)
    assert _calls(data) == [M1] and fake_pi.called() == [M1]
    assert "ranOnFallback" not in _record(data)
    assert not _fallbacks(layer_dir)


def test_a_remembered_reset_skips_the_first_model(make_layer, fake_pi, clock):
    layer_dir = _layer(make_layer, agents=[CLAUDE], steps_=STEPS)
    fake_pi({M1: "ok", M2: "ok"})
    until = dt.datetime.fromtimestamp(clock.t + 3600, dt.timezone.utc).isoformat()
    usage.remember(layer_dir, M1, until, "limit:rate", "older", "plan")
    assert _run(layer_dir, f"{M1},{M2}") == 0
    data = _state(layer_dir)
    assert _calls(data) == [M2] and fake_pi.called() == [M2]
    assert _record(data)["ranOnFallback"] == {"from": M1, "to": M2, "reason": "limit:rate"}
    (seen,) = _fallbacks(layer_dir)
    assert seen["until"] == until
    clock.t += 7200
    assert _run(layer_dir, f"{M1},{M2}", "5ab5c002") == 0
    assert _calls(_state(layer_dir, "5ab5c002")) == [M1]


def test_a_chain_on_a_claude_code_agent_is_refused(make_layer, fake_pi, capsys):
    layer_dir = _layer(make_layer, agents=[CLAUDE], steps_=STEPS)
    assert main("demo", layer_dir, ["x", "--adw-id", ADW_ID, "--model", "heavy=a/x,b/y"]) == 2
    err = capsys.readouterr().err
    assert "falls back only on the pi agent" in err and "agent `claude`" in err
    state = layer_dir / "agents" / ADW_ID / "state.json"
    assert not state.exists() or not _state(layer_dir)["agent_calls"]
    assert fake_pi.called() == []


def test_keys_and_provider_text_stay_out_of_the_records(make_layer, fake_pi, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)
    layer_dir = _layer(make_layer, agents=[CLAUDE], steps_=STEPS)
    fake_pi({M1: "429", M2: "ok"})
    assert _run(layer_dir, f"{M1},{M2}") == 0
    run_dir = layer_dir / "agents" / ADW_ID
    files = [p for p in run_dir.rglob("*") if p.is_file() and (
        p.name in ("state.json", "events.jsonl", "stderr.log", "output.txt")
        or (p.name.startswith("raw") and p.suffix == ".jsonl"))]
    assert any(p.name == "raw.fake-hosted_m1.jsonl" for p in files)
    for path in files:
        assert KEY not in path.read_text(encoding="utf-8", errors="replace"), path
    assert set(_record(_state(layer_dir))["ranOnFallback"]) == {"from", "to", "reason"}


def test_next_in_chain_never_loops():
    over = {"models": {"heavy": M1}, "chains": {"heavy": [M1, M2]}, "models_from": {"heavy": "--model"}}
    agent = {"id": "pi", "kind": "pi"}

    def routed(model: str, kind: str = "pi") -> models.Route:
        return models.Route(agent, kind, models.Choice("heavy", "command", model, "override", "default"), "", None)
    assert models.next_in_chain(routed(M1), "heavy", "limit:rate", over) == {"from": M1, "to": M2,
                                                                              "reason": "limit:rate"}
    assert models.next_in_chain(routed(M2), "heavy", "limit:rate", over) is None
    assert models.next_in_chain(routed(M1, "claude-code"), "heavy", "limit:rate", over) is None
    assert models.next_in_chain(routed("other/x"), "heavy", "limit:rate", over) is None


# ------------------------------------------------------------------------------------ reset times that do not fit

@pytest.mark.parametrize("text, until", [
    ("x-ratelimit-reset: 1795096800", WEEKLY_ISO),
    ("x-ratelimit-reset: 999999999999", "2001-09-09T01:46:39.999000+00:00"),
    ("x-ratelimit-reset: 1795096800000", WEEKLY_ISO),
    ("x-ratelimit-reset: -1795096800", None), ("retry-after: -5", None),
    ("x-ratelimit-reset: abcdefghijkl", None), ("retry-after: soon", None), ("", None)])
def test_reset_until_never_raises(text, until):
    assert pi_stream.reset_until(text) == until


def test_a_retry_after_http_date_is_remembered_as_its_time():
    assert pi_stream.reset_until("Retry-After: Thu, 19 Nov 2026 14:00:00 GMT") == WEEKLY_ISO
    assert pi_stream.reset_until("Retry-After: Thu, 32 Foo 2026 14:00:00 GMT") is None


def test_a_12_digit_reset_ends_with_a_refusal_result():
    t = pi_stream.Translator()
    list(t.feed({"type": "message_end", "message": {"role": "assistant", "content": [],
                                                    "errorMessage": "rate limited, x-ratelimit-reset: 999999999999"}}))
    result = t.result(1)
    assert result["type"] == "result" and result["is_error"] is True
    assert result["refusal"] == {"reason": "limit:rate", "until": "2001-09-09T01:46:39.999000+00:00"}


def test_a_12_digit_reset_still_moves_along_the_chain(make_layer, fake_pi, monkeypatch):
    layer_dir = _layer(make_layer, agents=[CLAUDE], steps_=STEPS)
    monkeypatch.setenv("FAKE_PI_RESET_MS", "999999999999")
    fake_pi({M1: "429", M2: "ok"})
    assert _run(layer_dir, f"{M1},{M2}") == 0
    data = _state(layer_dir)
    assert fake_pi.called() == [M1, M2]
    assert _record(data)["ranOnFallback"] == {"from": M1, "to": M2, "reason": "limit:rate"}


# ------------------------------------------------------------------------------------ a retry skips held models

def _hold(layer_dir: Path, clock, *held: str) -> None:
    until = dt.datetime.fromtimestamp(clock.t + 3600, dt.timezone.utc).isoformat()
    for model in held:
        usage.remember(layer_dir, model, until, "limit:rate", "older", "plan")


def test_a_retry_skips_a_model_remembered_as_limited(make_layer, fake_pi, clock):
    layer_dir = _layer(make_layer, agents=[CLAUDE], steps_=STEPS)
    _hold(layer_dir, clock, M2)
    fake_pi({M1: "429", M2: "ok", M3: "ok"})
    assert _run(layer_dir, f"{M1},{M2},{M3}") == 0
    data = _state(layer_dir)
    assert fake_pi.called() == [M1, M3] and _calls(data) == [M1, M3]
    (seen,) = _fallbacks(layer_dir)
    assert (seen["from"], seen["to"]) == (M1, M3)
    assert _record(data)["ranOnFallback"] == {"from": M1, "to": M3, "reason": "limit:rate"}


def test_a_retry_with_every_remaining_model_limited_fails_the_step(make_layer, fake_pi, clock):
    layer_dir = _layer(make_layer, agents=[CLAUDE], steps_=STEPS)
    _hold(layer_dir, clock, M2, M3)
    fake_pi({M1: "429", M2: "ok", M3: "ok"})
    assert _run(layer_dir, f"{M1},{M2},{M3}") == 1
    data = _state(layer_dir)
    assert data["status"] == "failed"
    assert fake_pi.called() == [M1]
    assert not _fallbacks(layer_dir)
    record = _record(data)
    assert "ranOnFallback" not in record
    assert _run(layer_dir, M1, "5ab5c003") == 1
    alone = _record(_state(layer_dir, "5ab5c003"))

    def same(detail: str, adw_id: str) -> str:   # the run's id and duration are its own
        return re.sub(r'"duration_ms": \d+', '"duration_ms": 0', detail.replace(adw_id, "ADW"))
    assert same(record["detail"], ADW_ID) == same(alone["detail"], "5ab5c003")
    assert record["status"] == alone["status"] == "failed"


def test_next_in_chain_skips_remembered_models():
    over = {"models": {"heavy": M1}, "chains": {"heavy": [M1, M2, M3]}, "models_from": {"heavy": "--model"}}
    routed = models.Route({"id": "pi", "kind": "pi"}, "pi",
                          models.Choice("heavy", "command", M1, "override", "default"), "", None)
    assert models.next_in_chain(routed, "heavy", "limit:rate", over,
                                remembered=lambda m: {"until": "x"} if m == M2 else None)["to"] == M3
    assert models.next_in_chain(routed, "heavy", "limit:rate", over,
                                remembered=lambda m: {"until": "x"} if m in (M2, M3) else None) is None
    assert models.next_in_chain(routed, "heavy", "limit:rate", over, remembered=None)["to"] == M2
