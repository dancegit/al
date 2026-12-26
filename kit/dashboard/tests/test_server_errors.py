"""Dropped HTTP connections and the dashboard's reporting of unexpected request errors."""
from __future__ import annotations

import errno
import http.client
import io
import socket
import struct
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

import dashboard as d


def test_client_resets_are_quiet(server, monkeypatch, capsys):
    monkeypatch.delenv("AL_DASHBOARD_LOG", raising=False)
    handled = threading.Event()
    handle_error = server.server.handle_error

    def observe(request, address):
        handle_error(request, address)
        handled.set()   # wait for the worker before checking stderr

    monkeypatch.setattr(server.server, "handle_error", observe)
    refused = threading.Event()
    reset = threading.Event()
    send_error = d.Handler._error

    def refuse(handler, status, message):
        if status == 403:
            refused.set()
            reset.wait(5)   # make the reset land before the write, even on a fast server
        send_error(handler, status, message)

    monkeypatch.setattr(d.Handler, "_error", refuse)
    bad_host = b"GET / HTTP/1.1\r\nHost: evil.example\r\n\r\n"
    for data in (b"", b"GET / HTTP/1.1\r\nHost: local", bad_host):
        handled.clear()
        with socket.create_connection(("127.0.0.1", server.port), timeout=5) as client:
            # Start on an accepted keep-alive connection so the reset cannot race accept().
            client.sendall(b"GET /healthz HTTP/1.1\r\nHost: localhost\r\n\r\n")
            with http.client.HTTPResponse(client) as response:
                response.begin()
                assert response.read() == b"ok\n"
            client.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            client.sendall(data)
            if data == bad_host:
                assert refused.wait(5)
        if data == bad_host:
            reset.set()
        assert handled.wait(5), data
    status, _, body = server.get("/healthz")
    assert (status, body) == (200, b"ok\n")
    assert capsys.readouterr().err == ""


@pytest.fixture()
def errors(monkeypatch):
    # Exercise the server's exception hook without opening a socket.
    monkeypatch.setattr(d.ThreadingHTTPServer, "__init__", lambda *args: None)
    return d.DashboardServer(("127.0.0.1", 0), None, None, d.STATIC_DIR, clock=lambda: 0.0)


def _fail(exc, other_line):
    if other_line:
        raise exc
    raise exc


def _report(server, exc, other_line=False):
    try:
        _fail(exc, other_line)
    except Exception:
        server.handle_error(b"GET /?token=private HTTP/1.1\r\nAuthorization: secret", ("192.0.2.1", 1234))


def test_disconnects_and_timeouts_are_quiet(errors, capsys):
    for exc in (BrokenPipeError(), ConnectionResetError(), ConnectionAbortedError(),
                TimeoutError(errno.ETIMEDOUT, "timed out")):
        _report(errors, exc)
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("kind", [ConnectionRefusedError, ConnectionError, TimeoutError])
def test_other_connection_failures_are_reported(errors, capsys, kind):
    _report(errors, kind("outbound"))
    _report(errors, kind("repeat"))
    err = capsys.readouterr().err
    assert err.count("Traceback") == 1
    assert f"{kind.__name__}: outbound" in err
    errors.clock = lambda: d.REQUEST_ERROR_WINDOW
    _report(errors, kind("again"))
    assert "1 suppressed" in capsys.readouterr().err


def test_full_traceback_once_per_type_and_raising_line(errors, capsys):
    _report(errors, ValueError("first"))
    err = capsys.readouterr().err
    assert "[dashboard] ValueError" in err.splitlines()[0]
    assert "Traceback (most recent call last)" in err and "in _report" in err and "in _fail" in err
    assert "ValueError: first" in err
    assert "192.0.2.1" not in err and "token" not in err and "secret" not in err
    _report(errors, ValueError("changed message"))
    assert capsys.readouterr().err == ""
    _report(errors, ValueError("elsewhere"), other_line=True)
    _report(errors, OSError("disk full"))
    err = capsys.readouterr().err
    assert "ValueError: elsewhere" in err and "OSError: disk full" in err


def test_repeats_count_from_last_traceback(errors, capsys):
    _report(errors, RuntimeError("first"))
    capsys.readouterr()
    errors.clock = lambda: 599.9
    for i in range(3):
        _report(errors, RuntimeError(str(i)))
    assert capsys.readouterr().err == ""
    errors.clock = lambda: 600
    _report(errors, RuntimeError("again"))
    err = capsys.readouterr().err
    assert "3 suppressed" in err and "Traceback" in err and "RuntimeError: again" in err
    _report(errors, RuntimeError("repeat"))
    assert capsys.readouterr().err == ""
    errors.clock = lambda: 1200
    _report(errors, RuntimeError("next"))
    assert "1 suppressed" in capsys.readouterr().err


def test_oldest_error_is_forgotten(errors, monkeypatch, capsys):
    monkeypatch.setattr(d, "REQUEST_ERRORS_MAX", 2)
    for kind in (ValueError, KeyError, ValueError, RuntimeError):
        _report(errors, kind())
    capsys.readouterr()
    _report(errors, KeyError())
    assert capsys.readouterr().err == ""
    _report(errors, ValueError())
    assert "[dashboard] ValueError" in capsys.readouterr().err


def test_simultaneous_errors_print_once_and_count_every_repeat(errors, capsys):
    start = threading.Barrier(12, timeout=5)

    def report(i):
        start.wait()
        _report(errors, RuntimeError(str(i)))

    with ThreadPoolExecutor(max_workers=12) as pool:
        list(pool.map(report, range(12)))
    assert capsys.readouterr().err.count("Traceback") == 1
    errors.clock = lambda: 600
    _report(errors, RuntimeError("again"))
    assert "11 suppressed" in capsys.readouterr().err


def test_failed_clock_still_reports_original_error(errors, capsys):
    def broken_clock():
        raise RuntimeError("no clock")

    errors.clock = broken_clock
    _report(errors, ValueError("bad value"))
    err = capsys.readouterr().err
    assert "[dashboard] ValueError" in err and "ValueError: bad value" in err and "no clock" not in err


def test_failed_stderr_does_not_raise_or_hide_next_error(errors, monkeypatch, capsys):
    closed = io.StringIO()
    closed.close()
    with monkeypatch.context() as patch:
        patch.setattr(sys, "stderr", closed)
        _report(errors, RuntimeError("first"))
    _report(errors, RuntimeError("again"))
    assert "RuntimeError: again" in capsys.readouterr().err
