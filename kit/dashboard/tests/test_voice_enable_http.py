"""POST /api/voice/enable against a real dashboard (conftest.start_server, the fake speech engines, a fake al
that does what `al voice LAYER enable` does): the preview, the confirmation and its job, the layer reporting
voice afterwards; a failure reported; the single-use nonce; the guarded write; and, for a layer whose
definition reaches its default branch only by promotion, a run of its shipping workflow (dashboard.start_via_layer
recorded: nothing starts for real) that says it takes effect with the next promotion. Every name here is
invented (tests/voice_enable_fixtures.py)."""
from __future__ import annotations

import contextlib
import json
import subprocess
import time
from pathlib import Path
from typing import Any, Iterator

import pytest

import dashboard as d
import voice_enable_fixtures as vef
from conftest import Running, start_server, stop_server


@pytest.fixture()
def site(tmp_path, monkeypatch) -> dict[str, Any]:
    for name in ("AL_APP_ROOT", "AL_VOICE_TOKEN", "AL_DASHBOARD_TOKEN", "FAKE_AL_FAIL"):
        monkeypatch.delenv(name, raising=False)
    return vef.build(tmp_path / "site")


@pytest.fixture()
def serve(site) -> Iterator[Any]:
    started: list[Running] = []

    def start(*flags: str) -> Running:
        running = start_server(vef.server_args(site, *flags))
        started.append(running)
        return running

    try:
        yield start
    finally:
        for running in started:
            with contextlib.suppress(Exception):
                stop_server(running)
            running.server.model.voice.stop_all()


def headers(running: Running, **changes: str | None) -> dict[str, str]:
    out = {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{running.port}",
           "Host": f"127.0.0.1:{running.port}", "X-AL-Dashboard": "1"}
    for key, value in changes.items():
        key = key.replace("_", "-")
        if value is None:
            out.pop(key, None)
        else:
            out[key] = value
    return out


def post(running: Running, body: Any, **changes: str | None) -> tuple[int, dict]:
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    status, _headers, data = running.get("/api/voice/enable", headers(running, **changes), method="POST", body=raw)
    return status, json.loads(data) if data else {}


def wait_job(running: Running, job_id: str, timeout: float = 60) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        found = running.json(f"/api/job?id={job_id}")
        if found["status"] != "running":
            return found
        time.sleep(0.1)
    raise AssertionError(f"job {job_id} still running")


def wait_layer(running: Running, key: str, until, timeout: float = 20) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        found = running.json(f"/api/layer?layer={key}")
        if until(found["layer"]):
            return found["layer"]
        time.sleep(0.2)
    raise AssertionError(f"layer {key} never got there: {running.json(f'/api/layer?layer={key}')['layer'].get('voice')}")


def tree(path: Path) -> dict[str, bytes]:
    return {str(p.relative_to(path)): p.read_bytes() for p in sorted(path.rglob("*")) if p.is_file()
            and not {".git", "__pycache__"} & set(p.relative_to(path).parts)}


def test_confirm_step_then_the_layer_reports_voice(site, serve):
    running = serve()
    before = tree(site["parcel-desk"])
    status, preview = post(running, {"layer": "parcel-desk"})
    assert status == 200 and preview["preview"] is True and preview["nonce"], preview
    assert preview["mode"] == "direct" and preview["layer"] == "parcel-desk"
    assert preview["commands"] == ["al voice ws/parcel-desk.al enable"]   # the layer shown relative to the workspace
    for name in ("agentic.rkt", "agentic-layer.json", "adws/voice", ".al-manifest.json"):
        assert any(w.endswith(name) for w in preview["writes"]), (name, preview["writes"])
    assert tree(site["parcel-desk"]) == before and vef.calls(site["al"]) == []
    status, started = post(running, {"layer": "parcel-desk", "confirm": preview["nonce"]})
    assert status == 202 and started["job"], started
    finished = wait_job(running, started["job"])
    assert finished["status"] == "passed", finished
    assert ["voice", str(site["parcel-desk"].resolve()), "enable"] in vef.calls(site["al"])
    layer = wait_layer(running, "parcel-desk", lambda found: (found.get("voice") or {}).get("declared"))
    assert layer["voice"]["declared"] is True and layer["voice"]["available"] is True
    assert layer["voice"]["enable"] is None
    model = running.server.model
    conv = model.conversations.get("s" * 32, d.GENERAL_KEY)
    rows = {row["layer"]: row for row in d.run_helper_tool(model, conv, "layers", {})["layers"]}
    assert rows["parcel-desk"]["voice"] is True


def test_confirmation_is_needed_and_single_use(serve):
    running = serve()
    status, body = post(running, {"layer": "parcel-desk", "confirm": "made-up-nonce"})
    assert status == 409 and "preview the action again" in body["error"]
    _status, preview = post(running, {"layer": "parcel-desk"})
    status, first = post(running, {"layer": "parcel-desk", "confirm": preview["nonce"]})
    assert status == 202, first
    wait_job(running, first["job"])
    status, again = post(running, {"layer": "parcel-desk", "confirm": preview["nonce"]})
    assert status == 409, again


def test_failed_enable_reports_the_error(site, serve, monkeypatch):
    monkeypatch.setenv("FAKE_AL_FAIL", "1")
    running = serve()
    _status, preview = post(running, {"layer": "parcel-desk"})
    status, started = post(running, {"layer": "parcel-desk", "confirm": preview["nonce"]})
    assert status == 202, started
    finished = wait_job(running, started["job"])
    assert finished["status"] == "failed"
    assert vef.FAIL_MESSAGE in json.dumps(finished), finished
    assert running.json("/api/layer?layer=parcel-desk")["layer"]["voice"]["declared"] is False
    assert not (site["parcel-desk"] / "adws" / "voice").exists()


def test_own_layer_case_starts_a_run_and_says_next_promotion(site, serve, monkeypatch):
    requests = vef.fake_start(monkeypatch)
    running = serve()
    app = site["tide-table-app"]
    status_before = subprocess.run(["git", "-C", str(app), "status", "--porcelain"], capture_output=True, text=True).stdout
    before = tree(site["tide-table"])
    status, preview = post(running, {"layer": "tide-table"})
    assert status == 200 and preview["mode"] == "promotion" and preview["workflow"] == "ship-it", preview
    assert "with the next promotion" in preview["notice"]
    assert preview["commands"][0].startswith("start /ship-it (class chore): Chore: enable the voice helper")
    status, started = post(running, {"layer": "tide-table", "confirm": preview["nonce"]})
    assert status == 202 and started["run_id"] and "with the next promotion" in started["notice"], started
    assert started["mode"] == "promotion"
    request = requests[0]
    assert request["prompt"] == d.VOICE_ENABLE_REQUEST.format(dir="agentic")
    assert request["class"] == "chore" and request["target"] == {"kind": "workflow", "name": "ship-it"}
    assert request["confirm_ships"] is True
    _status, second_preview = post(running, {"layer": "tide-table"})
    status, second = post(running, {"layer": "tide-table", "confirm": second_preview["nonce"]})
    assert status == 202 and second["run_id"] == started["run_id"] and second["existing"] is True
    assert requests[1]["request_key"] == request["request_key"]
    assert tree(site["tide-table"]) == before
    assert subprocess.run(["git", "-C", str(app), "status", "--porcelain"], capture_output=True,
                          text=True).stdout == status_before
    assert vef.calls(site["al"]) == []


def test_enable_is_a_guarded_write(serve):
    running = serve()
    status, _body = post(running, {"layer": "parcel-desk"}, X_AL_Dashboard=None)
    assert status == 403
    status, _body = post(running, {"layer": "nobody"})
    assert status == 404
    status, body = post(running, {"layer": "charts"})
    assert status == 409 and body["error"] == "this layer already has voice"
    for bad in ({"layer": "parcel-desk", "extra": 1}, {"layer": 3}, {"layer": "parcel-desk", "confirm": 7}, [1]):
        status, body = post(running, bad)
        assert status == 400 and "expected" in body["error"], bad
    read_only = serve("--read-only")
    status, body = post(read_only, {"layer": "parcel-desk"})
    assert status == 403 and "--read-only" in body["error"]
