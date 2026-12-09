"""The grok CLI prints the Claude Code stream-json shape with `--output-format streaming-messages-json`:
its final text is the last result event, read by the same parser as claude's, with errors naming grok.
The samples (data/grok-stream*.jsonl) hold no key, token, home path or account name."""
from __future__ import annotations

from pathlib import Path

import pytest

from adw_modules import agents
from adw_modules.errors import StepFailed

DATA = Path(__file__).parent / "data"


def test_grok_stream_result_is_the_last_result_event():
    stdout = (DATA / "grok-stream.jsonl").read_text(encoding="utf-8")
    assert "not JSON" in stdout
    assert agents.parse_stream_json_result(stdout, "build", who="grok") == "grok says done"


def test_grok_stream_error_result_fails_naming_grok():
    stdout = (DATA / "grok-stream-error.jsonl").read_text(encoding="utf-8")
    with pytest.raises(StepFailed) as raised:
        agents.parse_stream_json_result(stdout, "build", who="grok")
    assert raised.value.reason.startswith("grok reported is_error")
    assert "rate limit reached" in raised.value.reason


def test_grok_stream_without_result_fails_naming_grok():
    lines = (DATA / "grok-stream.jsonl").read_text(encoding="utf-8").splitlines()
    without = "\n".join(line for line in lines if '"type": "result"' not in line)
    with pytest.raises(StepFailed) as raised:
        agents.parse_stream_json_result(without, "build", who="grok")
    assert raised.value.reason == "grok output had no result event"
    totals = agents.transcript_totals(DATA / "grok-stream.jsonl")
    assert totals["turns"] == 2 and totals["duration_ms"] == 1200
