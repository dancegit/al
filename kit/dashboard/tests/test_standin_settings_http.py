"""The stand-in's allowed actions and limits over POST /api/decider (the Stand-in panel's writes):
`may` holds any kind that is not in the layer's #:never, also one beyond its #:may; `per_run` and
`per_hour` are whole numbers within the bounds of a declaration; null is the declaration again.
Everything is stored in agents/settings/decider.json by the layer's own `adws/standin.py set`,
survives a restart of the dashboard, and stands behind the same write guards as the mode. Real
layers (start_layer), no browser."""
from __future__ import annotations

import json
from pathlib import Path

import standin_fixtures as sf
from conftest import stop_server
from standin_fixtures import post
from test_standin_http import notes, serve, setting  # noqa: F401 — `notes` is the fixture

PATH = "/api/decider"


def stored(site: dict[str, Path]) -> dict:
    return json.loads(setting(site).read_text())


def test_may_accepts_a_kind_beyond_the_declaration_and_persists_it(notes):  # noqa: F811
    sf.declare(notes["bare"], "auto", may=["resume"], never=["promote"])
    running = serve(notes)
    try:
        before = sf.standin_of(running, "bare")
        assert (before["may"], before["beyond"], before["may_source"]) == (["resume"], [], "layer")
        status, data = post(running, {"layer": "bare", "may": ["resume", "land"]}, path=PATH)
        assert status == 200 and data["ok"] is True, data
        view = data["standin"]
        assert (view["may"], view["beyond"], view["may_source"]) == (["resume", "land"], ["land"], "local setting")
        assert view["offered"] == ["resume"] and "land" not in view["suggests"] and view["never"] == ["promote"]
        assert stored(notes) == {"version": 1, "may": ["land", "resume"]}
        assert sf.standin_of(running, "bare")["may"] == ["resume", "land"]
    finally:
        stop_server(running)
    running = serve(notes)                                         # a restart: the file is what counts
    try:
        view = sf.standin_of(running, "bare")
        assert (view["may"], view["beyond"], view["may_source"]) == (["resume", "land"], ["land"], "local setting")
        status, data = post(running, {"layer": "bare", "may": None}, path=PATH)
        assert status == 200, data
        assert (data["standin"]["may"], data["standin"]["beyond"], data["standin"]["may_source"]) == (["resume"], [], "layer")
        assert not setting(notes).exists()
    finally:
        stop_server(running)


def test_may_refuses_a_never_kind(notes):  # noqa: F811
    sf.declare(notes["bare"], "auto", may=["resume"], never=["promote"])
    running = serve(notes)
    try:
        assert post(running, {"layer": "bare", "may": ["resume", "settle"]}, path=PATH)[0] == 200
        before = setting(notes).read_bytes()
        for kinds in (["promote"], ["resume", "promote"]):
            status, data = post(running, {"layer": "bare", "may": kinds}, path=PATH)
            assert status == 400 and data["error"] == "promote is in the layer's (stand-in … #:never)", data
        assert setting(notes).read_bytes() == before
        view = sf.standin_of(running, "bare")
        assert "promote" not in view["may"] and "promote" not in view["suggests"]
    finally:
        stop_server(running)


def test_limits_are_set_persisted_and_reloaded(notes):  # noqa: F811
    sf.declare(notes["bare"], "auto", may=["resume"], maxActionsPerRun=3, maxPerHour=12)
    running = serve(notes)
    try:
        before = sf.standin_of(running, "bare")
        assert (before["per_run"], before["per_run_source"], before["per_hour"], before["per_hour_source"]) == (
            3, "layer", 12, "layer")
        assert before["bounds"] == {"per_run": [1, 20], "per_hour": [1, 1000]}
        status, data = post(running, {"layer": "bare", "per_run": 5}, path=PATH)
        assert status == 200 and (data["standin"]["per_run"], data["standin"]["per_run_source"]) == (5, "local setting"), data
        status, data = post(running, {"layer": "bare", "per_hour": 30}, path=PATH)
        assert status == 200 and (data["standin"]["per_hour"], data["standin"]["per_hour_source"]) == (30, "local setting"), data
        assert data["standin"]["declared_limits"] == {"per_run": 3, "per_hour": 12}
        assert stored(notes) == {"version": 1, "per_run": 5, "per_hour": 30}
        assert (data["standin"]["mode"], data["standin"]["source"]) == ("auto", "layer")   # the limits set no mode
    finally:
        stop_server(running)
    running = serve(notes)
    try:
        view = sf.standin_of(running, "bare")
        assert (view["per_run"], view["per_run_source"], view["per_hour"], view["per_hour_source"]) == (
            5, "local setting", 30, "local setting")
        status, data = post(running, {"layer": "bare", "per_run": None}, path=PATH)
        assert status == 200 and (data["standin"]["per_run"], data["standin"]["per_run_source"]) == (3, "layer"), data
        assert stored(notes) == {"version": 1, "per_hour": 30}
        status, data = post(running, {"layer": "bare", "per_hour": None}, path=PATH)
        assert status == 200 and (data["standin"]["per_hour"], data["standin"]["per_hour_source"]) == (12, "layer"), data
        assert not setting(notes).exists()
    finally:
        stop_server(running)


def test_limits_refuse_out_of_bounds_and_non_integers(notes):  # noqa: F811
    running = serve(notes)
    try:
        for bad in (0, 21, -1, 2.5, "3", True, [3]):
            status, data = post(running, {"layer": "bare", "per_run": bad}, path=PATH)
            assert status == 400 and data["error"] == "per_run: a whole number from 1 to 20", (bad, data)
        for bad in (0, 1001, "12"):
            status, data = post(running, {"layer": "bare", "per_hour": bad}, path=PATH)
            assert status == 400 and data["error"] == "per_hour: a whole number from 1 to 1000", (bad, data)
        for body in ({"layer": "bare", "per_run": 3, "per_hour": 30}, {"layer": "bare", "per_day": 3},
                     {"layer": "bare", "per_run": 3, "mode": "auto"}):
            status, data = post(running, body, path=PATH)
            assert status == 400 and data["error"].startswith('expected {"layer", "mode"'), (body, data)
        assert not setting(notes).exists()
        assert post(running, {"layer": "bare", "per_run": 1}, path=PATH)[0] == 200       # the bounds themselves are in
        assert post(running, {"layer": "bare", "per_run": 20}, path=PATH)[0] == 200
        assert post(running, {"layer": "bare", "per_hour": 1000}, path=PATH)[0] == 200
        assert stored(notes) == {"version": 1, "per_run": 20, "per_hour": 1000}
    finally:
        stop_server(running)


def test_limit_writes_pass_the_same_guards(notes):  # noqa: F811
    body = {"layer": "bare", "per_run": 3}
    running = serve(notes)
    try:   # as test_decider_endpoint_needs_every_guard for a mode
        assert post(running, body, path=PATH, X_AL_Dashboard=None)[0] == 403            # no custom header
        assert post(running, body, path=PATH, Origin="http://evil.example")[0] == 403
        assert post(running, body, path=PATH, Origin=None)[0] == 403
        assert post(running, body, path=PATH, Host="evil.example")[0] == 403
        assert post(running, body, path=PATH, Content_Type="application/x-www-form-urlencoded")[0] == 415
        assert post(running, {**body, "pad": "x" * 5000}, path=PATH)[0] == 413
        assert post(running, {"layer": "nope", "per_run": 3}, path=PATH)[0] == 404
        status, data = post(running, {"layer": "old", "per_run": 3}, path=PATH)
        assert status == 409 and data["error"].startswith("generated before the stand-in: run `al gen ")
        assert not setting(notes).exists()
    finally:
        stop_server(running)
    running = serve(notes, "--token", "t0k")
    try:   # a token server: the token in the URL is not accepted for a write
        assert post(running, body, path=PATH + "?token=t0k")[0] == 401
        assert not setting(notes).exists()
        assert post(running, body, path=PATH, Cookie="al_dashboard_token=t0k")[0] == 200
        assert stored(notes) == {"version": 1, "per_run": 3}
    finally:
        stop_server(running)
    setting(notes).unlink()
    running = serve(notes, "--read-only")
    try:   # as test_decider_endpoint_is_off_under_read_only
        for refused in (body, {"layer": "bare", "per_hour": 30}, {"layer": "bare", "may": ["resume", "land"]}):
            status, data = post(running, refused, path=PATH)
            assert status == 403 and data["error"] == "the dashboard was started with --read-only", refused
        assert not setting(notes).exists()
    finally:
        stop_server(running)
