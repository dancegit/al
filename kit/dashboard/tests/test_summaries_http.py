"""GET /api/summaries on a real server, through a real layer launcher (tests/start_layer.py: the runtime's own
adws/dispatch.py --summarise and adw_modules/summaries.py) with the mock agent answering from mock/summary.json:
a summary is made lazily and in the background, cached by the content's hash, made again when the content
changes; a model error leaves the run and the document readable; nothing is sent to the forge and no summary
text is written outside agents/<id>/summaries/; --read-only and --no-summaries make no call."""
from __future__ import annotations

import json
import time
import urllib.parse
from pathlib import Path
from typing import Iterator

import pytest

import summaries_fixtures as sf
from conftest import Running, start_server, stop_server

RUN = sf.RUN
URL = f"/api/summaries?layer=notes&run={RUN}"
MOCK_LINE = "A mock summary line about the heliotrope cart."
MOCK_SUMMARY = ["The mock read the document.", "It decided nothing; the heliotrope cart stays."]
REWRITTEN_LINE = "The rewritten pull request text was read by the mock."
RULES = {"rules": [{"when": "rewritten for the saffron test",
                    "reply": {"line": REWRITTEN_LINE, "summary": ["It was rewritten.", "Saffron is named."]}}],
         "default": {"line": MOCK_LINE, "summary": MOCK_SUMMARY}}


@pytest.fixture()
def layer(start_site: dict[str, Path]) -> Path:
    """The runnable layer `notes` with the fixture run in it and the mock's summary rules."""
    layer = start_site["notes"].resolve()
    sf.build_run(layer, layer_dir=str(layer))
    (layer / "mock" / "summary.json").write_text(json.dumps(RULES), encoding="utf-8")
    return layer


def serve(layer: Path, *flags: str) -> Running:
    return start_server(["--layer", str(layer), *flags])


@pytest.fixture()
def server(layer: Path) -> Iterator[Running]:
    running = serve(layer)
    try:
        yield running
    finally:
        stop_server(running)


def calls(layer: Path) -> list[dict]:
    log = layer / "agents" / RUN / "summaries" / "calls.jsonl"
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


def states(seen: dict) -> list[str]:
    return [entry["state"] for entry in [*seen["steps"].values(), *seen["documents"].values()]]


def settled(running: Running, url: str = URL, timeout: float = 60) -> dict:
    """The answer once nothing is pending."""
    deadline = time.monotonic() + timeout
    while True:
        seen = running.json(url)
        if "pending" not in states(seen):
            return seen
        assert time.monotonic() < deadline, seen
        time.sleep(0.1)


def test_lazy_generation_through_the_layer_then_a_cache_hit(server, layer):
    started = time.monotonic()
    first = server.json(URL)
    assert time.monotonic() - started < 2.0
    assert first["off"] == "" and list(first["steps"]) == sf.RAN
    assert {step: entry["path"] for step, entry in first["steps"].items()} == sf.ARTEFACTS
    assert [entry["state"] for entry in first["steps"].values()] == ["pending"] * len(sf.RAN)   # at once, not made yet
    assert first["documents"][sf.PLAN] == {"state": "pending"} and first["documents"][sf.DECISION] == {"state": "none"}
    seen = settled(server)
    for step in sf.RAN:
        assert seen["steps"][step] == {"path": sf.ARTEFACTS[step], "state": "ready", "line": MOCK_LINE,
                                       "summary": MOCK_SUMMARY, "truncated": False, "model": "mock"}, step
    assert seen["documents"][sf.PR]["line"] == MOCK_LINE
    made = calls(layer)
    assert len(made) == len(sf.ARTEFACTS) and {c["status"] for c in made} == {"ok"}       # one call per artefact
    assert {c["sha256"] for c in made} == {sf.sha_of(layer / path) for path in sf.ARTEFACTS.values()}
    for _ in range(2):                                                                    # cache hits: no further call
        assert "pending" not in states(server.json(URL))
    assert settled(server, URL + "&path=" + urllib.parse.quote(sf.PLAN, safe="")) == seen
    time.sleep(0.3)
    assert len(calls(layer)) == len(sf.ARTEFACTS)
    # the record the runtime wrote is the record the dashboard tests' fixtures write: the formats cannot drift
    folder = layer / "agents" / RUN / "summaries"
    assert sorted(p.name for p in folder.iterdir()) == sorted(
        ["calls.jsonl", *(f"{sf.sha_of(layer / path)}.json" for path in sf.ARTEFACTS.values())])
    record_path = folder / f"{sf.sha_of(layer / sf.PR)}.json"
    written = json.loads(record_path.read_text(encoding="utf-8"))
    assert record_path.stat().st_mode & 0o777 == 0o600 and folder.stat().st_mode & 0o777 == 0o700
    assert sf.write_summary(layer, RUN, sf.PR, MOCK_LINE, MOCK_SUMMARY, model="mock", cost=None) == record_path
    fixture = json.loads(record_path.read_text(encoding="utf-8"))
    assert set(written) == set(fixture) == sf.RECORD_KEYS
    assert {k: v for k, v in written.items() if k != "at"} == {k: v for k, v in fixture.items() if k != "at"}
    # a document that is no step's artefact is summarised when it is opened
    opened = settled(server, URL + "&path=" + urllib.parse.quote(sf.DECISION, safe=""))
    assert opened["documents"][sf.DECISION]["state"] == "ready" and len(calls(layer)) == len(sf.ARTEFACTS) + 1


def test_content_change_generates_again(server, layer):
    settled(server)
    before = len(calls(layer))
    old = layer / "agents" / RUN / "summaries" / f"{sf.sha_of(layer / sf.PR)}.json"
    (layer / sf.PR).write_text("# Round the cart total\n\nThis text was rewritten for the saffron test.\n")
    seen = settled(server)
    assert seen["steps"]["ship"]["line"] == REWRITTEN_LINE and seen["documents"][sf.PR]["line"] == REWRITTEN_LINE
    assert seen["steps"]["build"]["line"] == MOCK_LINE
    settled(server)
    made = calls(layer)
    assert len(made) == before + 1 and made[-1]["sha256"] == sf.sha_of(layer / sf.PR)   # exactly one more call
    assert old.is_file() and old.name != f"{made[-1]['sha256']}.json"                    # the old record is just not shown


def test_model_error_leaves_the_run_and_the_document_readable(server, layer):
    (layer / "mock" / "summary.json").unlink()
    assert "pending" in states(server.json(URL))
    seen = settled(server)
    for step in sf.RAN:
        entry = seen["steps"][step]
        assert entry["state"] == "failed" and entry["note"].startswith("no summary: ") and "has no script" in entry["note"]
    assert not list((layer / "agents" / RUN / "summaries").glob("*.json"))
    detail = server.json(f"/api/run?layer=notes&run={RUN}")
    assert detail["summary"]["id"] == RUN and sf.PR in [e["path"] for e in detail["documents"]]
    document = server.json(f"/api/doc?layer=notes&run={RUN}&path=" + urllib.parse.quote(sf.PR, safe=""))
    assert document["text"] == (layer / sf.PR).read_text() and document["viewable"] is True
    failed = len(calls(layer))
    assert settled(server) == seen and len(calls(layer)) == failed            # not tried again at once


def test_nothing_leaves_the_host(server, layer, start_site, fake_forgejo):
    seen = settled(server, URL + "&path=" + urllib.parse.quote(sf.PR, safe=""))
    assert seen["steps"]["ship"]["state"] == "ready"
    server.json(f"/api/run?layer=notes&run={RUN}")
    assert fake_forgejo.requests == []
    folder = layer / "agents" / RUN / "summaries"
    assert MOCK_LINE in (folder / f"{sf.sha_of(layer / sf.PR)}.json").read_text()
    script = layer / "mock" / "summary.json"                 # the mock's own rules: where the answer comes from
    leaked = []
    for path in start_site["app"].parent.rglob("*"):
        if not path.is_file() or path.is_symlink() or folder in path.parents or path == script:
            continue
        data = path.read_bytes()
        if MOCK_LINE.encode() in data or MOCK_SUMMARY[0].encode() in data:
            leaked.append(str(path))
    assert leaked == []
    log = (folder / "calls.jsonl").read_text()
    assert MOCK_LINE not in log and "heliotrope" not in log and "Round the cart total" not in log


def test_read_only_and_no_summaries_make_no_call(layer):
    for flag in ("--read-only", "--no-summaries"):
        running = serve(layer, flag)
        try:
            seen = running.json(URL + "&path=" + urllib.parse.quote(sf.PR, safe=""))
            assert seen["off"] == f"the dashboard was started with {flag}"
            assert set(states(seen)) == {"off"}
            assert seen["steps"]["ship"]["note"] == f"no summary: the dashboard was started with {flag}"
            time.sleep(0.5)
            assert set(states(running.json(URL))) == {"off"}
        finally:
            stop_server(running)
        assert not (layer / "agents" / RUN / "summaries").exists()
    # a cached summary is still shown
    sf.write_summary(layer, RUN, sf.PR, "A cached line.", ["A cached summary."])
    running = serve(layer, "--no-summaries")
    try:
        assert running.json(URL)["steps"]["ship"]["line"] == "A cached line."
    finally:
        stop_server(running)
    assert not (layer / "agents" / RUN / "summaries" / "calls.jsonl").exists()


def test_unknown_run_is_404_and_an_unlisted_path_is_not_summarised(server, layer):
    for url in ("/api/summaries?layer=notes&run=ffffffff", f"/api/summaries?layer=nope&run={RUN}",
                "/api/summaries?layer=notes&run=..%2F..", "/api/summaries?layer=notes", "/api/summaries"):
        status, _headers, body = server.get(url)
        assert status == 404 and json.loads(body) == {"error": "no such run"}, url
    assert server.get(URL, method="POST")[0] in (403, 404, 405)
    assert not (layer / "agents" / RUN / "summaries").exists()
    (layer / "agents" / RUN / "notes.txt").write_text("a listed run document\n")
    (layer / "agents" / RUN / "build" / "prompt.md").write_text("# an unlisted file of the run\n")
    unlisted = [f"agents/{RUN}/state.json", f"agents/{RUN}/build/prompt.md", "agentic-layer.json",
                "../../../etc/passwd", "/etc/passwd", f"agents/{RUN}/missing.md", "mock/summary.json"]
    for path in unlisted:
        seen = server.json(URL + "&path=" + urllib.parse.quote(path, safe=""))
        assert path not in seen["documents"] and path not in [e["path"] for e in seen["steps"].values()], path
    seen = settled(server)
    assert seen["documents"][f"agents/{RUN}/notes.txt"] == {"state": "none"}       # listed, never opened
    made = {c["sha256"] for c in calls(layer)}
    assert made == {sf.sha_of(layer / path) for path in sf.ARTEFACTS.values()}
    assert sf.sha_of(layer / "agents" / RUN / "state.json") not in made


def test_summaries_need_the_token(layer):
    running = serve(layer, "--token", "t0k", "--no-summaries")
    try:
        assert running.get(URL)[0] == 401
        assert running.get(URL + "&token=t0k")[0] == 200
    finally:
        stop_server(running)
