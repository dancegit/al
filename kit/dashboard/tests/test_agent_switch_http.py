"""POST /api/models {"layer", "agent", "confirm": true}: the dashboard's write of the layer's agent
switch (agents/settings/agent.json), in the runtime's format, only with a confirmation and behind
every guard of the model write."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import dashboard as d
from conftest import stop_server
from test_model_settings import _start, models_server, post, view  # noqa: F401 — models_server is a fixture

RUNTIME = Path(__file__).resolve().parents[2] / "runtime"


def agent_file(fx: dict[str, Path]) -> Path:
    return fx["layer"] / d.AGENT_FILE


def _runtime_bytes(tmp_path: Path) -> str:
    sys.path.insert(0, str(RUNTIME))
    try:
        from adw_modules import models
    finally:
        sys.path.remove(str(RUNTIME))
    return models.write_agent(tmp_path, "grok").read_text()


def test_post_agent_needs_a_confirm(models_server, fx) -> None:
    status, data = post(models_server, {"layer": "demo-shop", "agent": "grok"})
    assert status == 409 and data["error"].startswith("confirm required")
    status, data = post(models_server, {"layer": "demo-shop", "agent": "grok", "confirm": False})
    assert status == 409 and "confirm required" in data["error"]
    assert not agent_file(fx).exists()


def test_post_agent_writes_and_resets_the_setting(models_server, fx, tmp_path) -> None:
    status, data = post(models_server, {"layer": "demo-shop", "agent": "grok", "confirm": True})
    assert status == 200 and data["ok"] is True
    assert data["note"] == "saved; agent steps of runs started from now on use grok"
    assert data["models"]["agent"] == "grok" and data["models"]["agent_source"] == "local setting"
    assert agent_file(fx).read_text() == d.render_agent("grok") == _runtime_bytes(tmp_path)
    assert view(models_server)["agent"] == "grok"
    assert not list(agent_file(fx).parent.glob(".agent.*"))
    status, data = post(models_server, {"layer": "demo-shop", "agent": "claude-code", "confirm": True})
    assert status == 200 and data["models"]["agent"] == "claude-code"
    assert not agent_file(fx).exists() and view(models_server)["agent"] == "claude-code"


def test_post_agent_is_behind_every_guard(models_server, fx) -> None:
    status, data = post(models_server, {"layer": "demo-shop", "agent": "gemini", "confirm": True})
    assert status == 400 and "agent is one of claude-code, grok" in data["error"]
    status, _ = post(models_server, {"layer": "demo-shop", "agent": "grok", "confirm": True, "tier": "heavy"})
    assert status == 400
    status, data = post(models_server, {"layer": "nope", "agent": "grok", "confirm": True})
    assert status == 404 and data["error"] == "unknown layer"
    status, data = post(models_server, {"layer": "demo-shop", "agent": "grok", "confirm": True}, X_AL_Dashboard=None)
    assert status == 403 and data["error"] == "missing X-AL-Dashboard header"
    status, _ = post(models_server, {"layer": "demo-shop", "agent": "grok", "confirm": True}, Origin=None)
    assert status == 403
    assert not agent_file(fx).exists()
    # the existing tier forms still work
    assert post(models_server, {"layer": "demo-shop", "tier": "heavy", "model": "claude-fable-5-2"})[0] == 200
    assert post(models_server, {"layer": "demo-shop", "tier": None, "reset": True})[0] == 200
    running = _start(fx, "--read-only")
    try:
        status, data = post(running, {"layer": "demo-shop", "agent": "grok", "confirm": True})
        assert status in (403, 409) and data["error"] == "the dashboard was started with --read-only"
        assert not agent_file(fx).exists()
    finally:
        stop_server(running)
