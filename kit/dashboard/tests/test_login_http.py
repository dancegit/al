"""HTTP tests of the optional password login on real sockets: without a password nothing changes; with
one every route needs the `al_dashboard_session` cookie except the login page and its two static
files; the cookie's flags, expiry, forgery, logout, the Origin check on login and logout, the per-client
limit on wrong passwords, --token and --read-only beside it, and that the password reaches no log,
response, server attribute or file. Every password is made at run time."""
from __future__ import annotations

import json
import os
import re
import secrets
import time
from pathlib import Path

import pytest

import dashboard as d
from conftest import SSEReader, start_server, stop_server

STATIC = Path(d.__file__).resolve().parent / "static"


@pytest.fixture(autouse=True)
def _no_password_in_the_environment(monkeypatch):
    for name in (d.PASSWORD_ENV, d.PASSWORD_FILE_ENV, "AL_DASHBOARD_TOKEN"):
        monkeypatch.delenv(name, raising=False)


def _secret() -> str:
    return secrets.token_urlsafe(24)


def _site(fx, tmp_path: Path, *extra: str):
    password = _secret()
    file = tmp_path / "dashboard.pw"
    file.write_text(password + "\n", encoding="utf-8")
    file.chmod(0o600)
    running = start_server(["--layer", str(fx["layer"]), "--password-file", str(file), *extra])
    return running, password


def _post(running, path: str, body, cookie: str = "", origin: str | None = None,
          headers: dict[str, str] | None = None):
    sent = {"Content-Type": "application/json", "X-AL-Dashboard": "1"}
    origin = running.base if origin is None else origin
    if origin:
        sent["Origin"] = origin
    if cookie:
        sent["Cookie"] = cookie
    sent.update(headers or {})
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    return running.get(path, sent, method="POST", body=raw)


def _login(running, password: str, **kw):
    return _post(running, "/api/login", {"password": password}, **kw)


def _session(headers: dict[str, str]) -> str:
    found = re.search(r"(al_dashboard_session=[^;]*)", headers.get("set-cookie", ""))
    assert found, headers
    return found.group(1)


def _sid(cookie: str) -> str:
    return cookie.partition("=")[2]


def _err(body: bytes) -> str:
    return json.loads(body)["error"]


def _https(running) -> str:
    return f"https://127.0.0.1:{running.port}"


# ------------------------------------------------------------------------------ without a password

def test_without_a_password_pages_load_without_a_session(server):
    for path in ("/", "/api/snapshot", "/static/app.js", "/healthz"):
        status, headers, _ = server.get(path)
        assert status == 200, path
        assert "set-cookie" not in headers, path
    assert server.json("/api/session") == {"login": False}
    assert server.get("/login")[0] == 404
    assert _post(server, "/api/login", {"password": _secret()})[0] == 404
    assert _post(server, "/api/logout", {})[0] == 404
    status, _, body = _post(server, "/api/models", {"layer": "demo-shop", "tier": "base", "model": "claude-opus-5-5"},
                            origin=_https(server))
    assert status == 403 and _err(body) == "cross-origin request refused"


# ------------------------------------------------------------------------------ with a password

def test_with_a_password_every_route_needs_a_session(fx, tmp_path):
    running, _password = _site(fx, tmp_path)
    try:
        for path in ("/", "/index.html"):
            status, headers, _ = running.get(path)
            assert status == 303 and headers["location"] == "/login", path
        for path in ("/api/snapshot", "/api/events", "/api/run?layer=demo-shop&run=a1000001", "/api/session",
                     "/files/demo-shop/agentic-layer.json", "/static/app.js", "/static/index.html",
                     "/static/login.html", "/healthz", "/no/such/path"):
            status, _, body = running.get(path)
            assert (status, json.loads(body)) == (401, {"error": "login required"}), path
        for path in ("/api/models", "/api/voice/approve"):
            status, _, body = _post(running, path, {"layer": "demo-shop"})
            assert (status, _err(body)) == (401, "login required"), path
        for path in ("/login", "/static/login.js", "/static/app.css"):
            assert running.get(path)[0] == 200, path
        status, headers, _ = running.get("/login")
        assert headers["content-type"].startswith("text/html")
        assert "script-src 'self'" in headers["content-security-policy"]
    finally:
        stop_server(running)


def test_wrong_password_is_refused_and_sets_no_session(fx, tmp_path):
    running, _password = _site(fx, tmp_path)
    try:
        status, headers, body = _login(running, _secret())
        assert (status, json.loads(body)) == (401, {"error": "wrong password"})
        assert "set-cookie" not in headers
        assert running.get("/api/snapshot")[0] == 401
    finally:
        stop_server(running)


def test_right_password_sets_the_session_cookie_with_its_flags(fx, tmp_path):
    running, password = _site(fx, tmp_path)
    try:
        status, headers, body = _login(running, password)
        assert (status, json.loads(body)) == (200, {"ok": True})
        cookie = _session(headers)
        assert d.SESSION_RX.match(_sid(cookie))
        flags = [part.strip() for part in headers["set-cookie"].split(";")]
        assert {"HttpOnly", "SameSite=Strict", "Path=/", "Max-Age=43200"} <= set(flags)
        assert "Secure" not in flags
        with_cookie = {"Cookie": cookie}
        assert running.get("/", with_cookie)[0] == 200
        assert running.get("/api/snapshot", with_cookie)[0] == 200
        status, _, body = running.get("/api/session", with_cookie)
        assert (status, json.loads(body)) == (200, {"login": True})
        status, headers, _ = running.get("/login", with_cookie)
        assert status == 303 and headers["location"] == "/"
        assert _session(_login(running, password)[1]) != cookie
    finally:
        stop_server(running)


def test_cookie_is_secure_when_the_page_is_served_over_tls(fx, tmp_path):
    running, password = _site(fx, tmp_path)
    try:
        status, headers, _ = _login(running, password, origin=_https(running))
        assert status == 200
        assert "Secure" in [part.strip() for part in headers["set-cookie"].split(";")]
        cookie = _session(headers)
        status, _, body = _post(running, "/api/models", {"layer": "demo-shop", "tier": "base", "model": "claude-opus-5-5"},
                                cookie=cookie, origin=_https(running))
        assert not (status == 403 and _err(body) == "cross-origin request refused"), (status, body)
    finally:
        stop_server(running)


def test_expired_session_is_refused(fx, tmp_path):
    running, password = _site(fx, tmp_path)
    try:
        cookie = _session(_login(running, password)[1])
        assert running.get("/api/snapshot", {"Cookie": cookie})[0] == 200
        running.server.login.clock = lambda: time.time() + d.SESSION_TTL + 1
        assert running.get("/api/snapshot", {"Cookie": cookie})[0] == 401
        status, headers, _ = running.get("/", {"Cookie": cookie})
        assert status == 303 and headers["location"] == "/login"
    finally:
        stop_server(running)


def test_forged_session_is_refused(fx, tmp_path):
    running, password = _site(fx, tmp_path)
    other = None
    try:
        sid = _sid(_session(_login(running, password)[1]))
        changed = sid[:-1] + ("A" if sid[-1] != "A" else "B")
        file = tmp_path / "dashboard.pw"
        other = start_server(["--layer", str(fx["layer"]), "--password-file", str(file)])
        foreign = _sid(_session(_login(other, password)[1]))
        for value in (secrets.token_urlsafe(32), changed, "", "../x", foreign):
            status, _, body = running.get("/api/snapshot", {"Cookie": f"al_dashboard_session={value}"})
            assert (status, _err(body)) == (401, "login required"), value
        assert running.get("/api/snapshot", {"Cookie": f"al_dashboard_session={sid}"})[0] == 200
    finally:
        stop_server(running)
        if other is not None:
            stop_server(other)


def test_logout_ends_the_session(fx, tmp_path):
    running, password = _site(fx, tmp_path)
    try:
        cookie = _session(_login(running, password)[1])
        status, headers, body = _post(running, "/api/logout", {}, cookie=cookie)
        assert (status, json.loads(body)) == (200, {"ok": True})
        assert headers["set-cookie"].startswith("al_dashboard_session=;")
        assert "Max-Age=0" in headers["set-cookie"]
        assert running.get("/api/snapshot", {"Cookie": cookie})[0] == 401
        assert _post(running, "/api/logout", {})[0] == 200
    finally:
        stop_server(running)


def test_origin_mismatch_on_post_is_403_with_a_password(fx, tmp_path):
    running, password = _site(fx, tmp_path)
    try:
        cookie = _session(_login(running, password)[1])
        body = {"layer": "demo-shop", "tier": "base", "model": "claude-opus-5-5"}
        for origin in ("http://evil.example", ""):
            status, _, answer = _post(running, "/api/models", body, cookie=cookie, origin=origin)
            assert (status, _err(answer)) == (403, "cross-origin request refused"), origin
        status, headers, answer = _login(running, password, origin="http://evil.example")
        assert (status, _err(answer)) == (403, "cross-origin request refused")
        assert "set-cookie" not in headers
        status, _, answer = _post(running, "/api/logout", {}, cookie=cookie, origin="http://evil.example")
        assert (status, _err(answer)) == (403, "cross-origin request refused")
        assert running.get("/api/snapshot", {"Cookie": cookie})[0] == 200
    finally:
        stop_server(running)


def test_login_is_rate_limited_per_client(fx, tmp_path):
    running, password = _site(fx, tmp_path)
    try:
        for _ in range(d.LOGIN_MAX_FAILS):
            assert _login(running, _secret())[0] == 401
        status, headers, _ = _login(running, password)
        assert status == 429
        assert 1 <= int(headers["retry-after"]) <= 60
        assert "set-cookie" not in headers
        login = running.server.login
        login.clock = lambda: time.time() + d.LOGIN_WINDOW + 1
        status, headers, _ = _login(running, password)
        assert status == 200 and "set-cookie" in headers
    finally:
        stop_server(running)


def test_login_takes_exactly_a_password(fx, tmp_path):
    running, password = _site(fx, tmp_path)
    try:
        marker = _secret()
        bad = [b"not json " + marker.encode(), json.dumps([marker]).encode(),
               json.dumps({"password": marker, "other": marker}).encode(), json.dumps({"password": 1234}).encode(),
               json.dumps({"other": marker}).encode()]
        for raw in bad:
            status, _, body = _post(running, "/api/login", raw)
            assert status == 400, raw
            assert marker.encode() not in body
        status, _, body = _post(running, "/api/login", {"password": marker + "x" * 1100})
        assert status == 413 and marker.encode() not in body
        status, _, body = _post(running, "/api/login", f"password={marker}".encode(),
                                headers={"Content-Type": "application/x-www-form-urlencoded"})
        assert status == 415 and marker.encode() not in body
        status, _, body = running.get("/api/login", {"Content-Type": "application/json", "Origin": running.base},
                                      method="POST", body=json.dumps({"password": marker}).encode())
        assert status == 403 and marker.encode() not in body
        cookie = _session(_login(running, password)[1])
        for path in ("/api/login", "/api/logout"):
            status, _, body = running.get(path, {"Cookie": cookie})
            assert (status, _err(body)) == (405, "POST only"), path
    finally:
        stop_server(running)


# ------------------------------------------------------------------------------ beside --token and --read-only

def test_token_and_password_both_apply(fx, tmp_path):
    token = _secret()
    running, password = _site(fx, tmp_path, "--token", token)
    try:
        status, _, body = running.get("/login")
        assert (status, _err(body)) == (401, "token required")
        status, headers, _ = running.get(f"/login?token={token}")
        assert status == 200 and headers["set-cookie"].startswith("al_dashboard_token=")
        status, headers, _ = running.get(f"/?token={token}")
        assert status == 303 and headers["location"] == "/login"
        assert headers["set-cookie"].startswith("al_dashboard_token=")
        status, _, body = running.get("/api/snapshot", {"Authorization": f"Bearer {token}"})
        assert (status, _err(body)) == (401, "login required")
        token_cookie = f"al_dashboard_token={token}"
        status, headers, _ = _login(running, password, cookie=token_cookie)
        assert status == 200
        session = _session(headers)
        assert running.get("/api/snapshot", {"Cookie": f"{token_cookie}; {session}"})[0] == 200
        status, _, body = running.get("/api/snapshot", {"Cookie": session})
        assert (status, _err(body)) == (401, "token required")
    finally:
        stop_server(running)


def test_read_only_allows_login_and_still_refuses_writes(fx, tmp_path):
    running, password = _site(fx, tmp_path, "--read-only")
    try:
        status, headers, _ = _login(running, password)
        assert status == 200
        cookie = _session(headers)
        status, _, body = _post(running, "/api/models", {"layer": "demo-shop", "tier": "base", "model": "claude-opus-5-5"},
                                cookie=cookie)
        assert (status, _err(body)) == (403, "the dashboard was started with --read-only")
        assert _post(running, "/api/logout", {}, cookie=cookie)[0] == 200
    finally:
        stop_server(running)


# ------------------------------------------------------------------------------ no leak

def test_password_never_appears_in_logs_or_responses(fx, tmp_path, monkeypatch, capfd):
    monkeypatch.setenv("AL_DASHBOARD_LOG", "1")
    running, password = _site(fx, tmp_path)
    seen: list[str] = []

    def keep(answer) -> None:
        status, headers, body = answer
        seen.append(f"{status} {json.dumps(headers)} {body.decode('utf-8', 'replace')}")

    try:
        keep(running.get("/"))
        keep(running.get("/login"))
        keep(running.get("/static/login.js"))
        keep(running.get("/api/snapshot"))
        keep(_login(running, _secret()))
        keep(_post(running, "/api/login", {"secret": password}))
        answer = _login(running, password)
        keep(answer)
        cookie = _session(answer[1])
        keep(running.get("/api/snapshot", {"Cookie": cookie}))
        keep(running.get("/api/session", {"Cookie": cookie}))
        reader = SSEReader(running.port, "/api/events", headers={"Cookie": cookie})
        try:
            data, _ = reader.wait_for("snapshot")
            seen.append(data)
        finally:
            reader.close()
        keep(running.get("/api/layer?layer=demo-shop", {"Cookie": cookie}))
        keep(_post(running, "/api/logout", {}, cookie=cookie))
        for text in seen:
            assert password not in text
        captured = capfd.readouterr()
        assert "/api/login" in captured.err + captured.out   # the request log was on
        assert password not in captured.out and password not in captured.err
        assert password not in repr(vars(running.server))
        secret = password.encode()
        for path in tmp_path.rglob("*"):
            if path.is_file() and not path.is_symlink() and path != tmp_path / "dashboard.pw":
                assert secret not in path.read_bytes(), path
    finally:
        stop_server(running)


def test_login_page_scripts_never_parse_data_as_html():
    script = (STATIC / "login.js").read_text(encoding="utf-8")
    for needle in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert needle not in script, needle
    page = (STATIC / "login.html").read_text(encoding="utf-8")
    inputs = re.findall(r"<input\b[^>]*>", page)
    assert any('type="password"' in tag and 'autocomplete="current-password"' in tag for tag in inputs)
    for match in re.finditer(r"<script\b([^>]*)>(.*?)</script>", page, re.S):
        assert "src=" in match.group(1) and not match.group(2).strip()
    assert "style=" not in page
    assert "value=" not in page
    assert os.path.getsize(STATIC / "login.html") > 0
