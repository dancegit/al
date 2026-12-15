"""Unit tests of the optional password login: where the password comes from (a file or
AL_DASHBOARD_PASSWORD, never both), that it is kept only as an HMAC and compared in constant time,
the in-memory sessions and their expiry, the per-client limit on wrong passwords, and the Origin/Host
comparison. No sockets; every password is made at run time."""
from __future__ import annotations

import os
import secrets
from pathlib import Path

import pytest

import dashboard as d


def _secret() -> str:
    return secrets.token_urlsafe(24)


def _file(tmp_path: Path, text: str, mode: int = 0o600, name: str = "dashboard.pw") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    path.chmod(mode)
    return path


@pytest.fixture(autouse=True)
def _no_password_in_the_environment(monkeypatch):
    monkeypatch.delenv(d.PASSWORD_ENV, raising=False)
    monkeypatch.delenv(d.PASSWORD_FILE_ENV, raising=False)


class Clock:
    def __init__(self, now: float = 1_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


# ------------------------------------------------------------------------------ the sources

def test_no_password_configured_gives_none():
    assert d.read_dashboard_password({}, None) is None
    assert d.parse_args(["--layer", "."]).login is None


def test_password_file_is_read_and_its_line_end_dropped(tmp_path):
    pw = _secret()
    path = _file(tmp_path, pw + "\n")
    text = d.read_dashboard_password({}, str(path))
    assert text == pw
    assert d.Login(text).check(pw)
    crlf = _file(tmp_path, pw + "\r\n", name="crlf.pw")
    assert d.read_dashboard_password({}, str(crlf)) == pw


def test_group_or_world_readable_file_warns_without_the_password(tmp_path, capsys):
    pw = _secret()
    path = _file(tmp_path, pw + "\n", mode=0o644)
    assert d.read_dashboard_password({}, str(path)) == pw
    err = capsys.readouterr().err
    assert str(path) in err and "0644" in err and "chmod 600" in err
    assert pw not in err
    path.chmod(0o600)
    assert d.read_dashboard_password({}, str(path)) == pw
    assert capsys.readouterr().err == ""


def test_missing_empty_or_multiline_password_is_refused_without_echo(tmp_path):
    pw, other = _secret(), _secret()
    directory = tmp_path / "a-directory"
    directory.mkdir()
    cases = [
        (tmp_path / "missing.pw", None),
        (directory, None),
        (_file(tmp_path, "", name="empty.pw"), None),
        (_file(tmp_path, f"{pw}\n{other}\n", name="two.pw"), pw),
        (_file(tmp_path, f"{pw}\x00{other}", name="nul.pw"), pw),
    ]
    for path, content in cases:
        with pytest.raises(ValueError) as caught:
            d.read_dashboard_password({}, str(path))
        message = str(caught.value)
        assert str(path) in message, message
        if content:
            assert content not in message and other not in message
    with pytest.raises(ValueError) as caught:
        d.read_dashboard_password({d.PASSWORD_ENV: f"{pw}\n{other}"}, None)
    message = str(caught.value)
    assert d.PASSWORD_ENV in message and pw not in message and other not in message


def test_environment_password_is_read_and_removed_from_the_environment(monkeypatch):
    pw = _secret()
    environ = {d.PASSWORD_ENV: pw}
    assert d.read_dashboard_password(environ, None) == pw
    assert d.PASSWORD_ENV not in environ
    monkeypatch.setenv("AL_DASHBOARD_PASSWORD", pw)
    args = d.parse_args(["--layer", "."])
    assert args.login is not None and args.login.check(pw)
    assert "AL_DASHBOARD_PASSWORD" not in os.environ


def test_both_sources_are_refused(tmp_path, monkeypatch, capsys):
    pw = _secret()
    path = _file(tmp_path, pw + "\n")
    with pytest.raises(ValueError):
        d.read_dashboard_password({d.PASSWORD_ENV: pw}, str(path))
    monkeypatch.setenv(d.PASSWORD_ENV, pw)
    with pytest.raises(SystemExit):
        d.parse_args(["--layer", ".", "--password-file", str(path)])
    captured = capsys.readouterr()
    assert pw not in captured.err and pw not in captured.out


def test_parsed_arguments_do_not_hold_the_password(tmp_path):
    pw = _secret()
    args = d.parse_args(["--layer", ".", "--password-file", str(_file(tmp_path, pw + "\n"))])
    assert args.login is not None and args.login.check(pw)
    assert pw not in repr(vars(args))
    assert pw not in repr(vars(args.login))


def test_non_loopback_bind_accepts_a_password(tmp_path):
    path = _file(tmp_path, _secret() + "\n")
    args = d.parse_args(["--layer", ".", "--bind", "0.0.0.0", "--password-file", str(path)])
    assert args.bind == "0.0.0.0" and args.login is not None
    with pytest.raises(SystemExit):
        d.parse_args(["--layer", ".", "--bind", "0.0.0.0"])


# ------------------------------------------------------------------------------ the check

def test_password_is_compared_in_constant_time(monkeypatch):
    pw, other = _secret(), _secret()
    login = d.Login(pw)
    real = d.hmac.compare_digest
    calls: list[tuple] = []

    def spy(a, b):
        calls.append((a, b))
        return real(a, b)

    monkeypatch.setattr(d.hmac, "compare_digest", spy)
    assert login.check(pw) is True
    assert login.check(other) is False
    assert login.check("") is False
    assert len(calls) == 3
    for a, b in calls:
        assert isinstance(a, bytes) and isinstance(b, bytes)
        assert len(a) == len(b)
        assert a != pw.encode() and b != pw.encode()


# ------------------------------------------------------------------------------ sessions and limits

def test_sessions_expire_and_are_capped():
    clock = Clock()
    login = d.Login(_secret())
    login.clock = clock
    sid = login.open()
    assert d.SESSION_RX.match(sid)
    assert login.valid(sid)
    clock.now += d.SESSION_TTL
    assert not login.valid(sid)
    assert sid not in login._sessions
    sid = login.open()
    assert login.valid(sid)
    login.close(sid)
    assert not login.valid(sid)
    for bad in (secrets.token_urlsafe(32), "", "../x", "a" * 42, sid[:-1] + "!"):
        assert not login.valid(bad)
    first = login.open()
    for _ in range(d.SESSION_MAX):
        clock.now += 0.001
        login.open()
    assert not login.valid(first)
    assert len(login._sessions) <= d.SESSION_MAX


def test_failed_logins_are_limited_per_client():
    clock = Clock()
    login = d.Login(_secret())
    login.clock = clock
    for _ in range(d.LOGIN_MAX_FAILS):
        assert login.blocked("a") == 0
        login.failed("a")
    assert login.blocked("a") > 0
    assert login.blocked("b") == 0
    clock.now += d.LOGIN_WINDOW
    assert login.blocked("a") == 0
    for _ in range(d.LOGIN_MAX_FAILS):
        login.failed("a")
    assert login.blocked("a") > 0
    login.cleared("a")
    assert login.blocked("a") == 0


# ------------------------------------------------------------------------------ origin

def test_origin_matches_host():
    assert d.origin_matches_host("http://127.0.0.1:8765", "127.0.0.1:8765") == "http"
    assert d.origin_matches_host("https://dash.test", "dash.test") == "https"
    for origin, host in [
        ("http://127.0.0.1:8766", "127.0.0.1:8765"),
        ("http://other.test", "dash.test"),
        ("http://dash.test.evil.test", "dash.test"),
        ("null", "dash.test"),
        (None, "dash.test"),
        ("", "dash.test"),
        ("http://", ""),
        ("http://dash.test", ""),
        ("http://dash.test", None),
        ("http://dash.test/", "dash.test"),
        ("http://dash.test/path", "dash.test"),
    ]:
        assert d.origin_matches_host(origin, host) == "", (origin, host)
