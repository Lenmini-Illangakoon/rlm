"""v1.4 regressions: every provider request ends at the run's absolute deadline, nowhere else.

Loopback only (127.0.0.1); no external network. Durations are scaled: about one second stands in
for the run deadline. The key is synthetic, and the TLS certificate is made for these tests in a
temporary folder and thrown away. host_timer_expired False means only that the host's timer did
not fire; it never shows that the provider or OpenRouter ended a request.
"""

import dataclasses
import http.client
import json
import shutil
import socket
import ssl
import subprocess
import threading
import time
import types
import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from experiments.focused_benchmark import isolation, live, provider_transport
from experiments.focused_benchmark.accounting import AdmissionDenied, Ledger, ResourceStopped, price
from experiments.focused_benchmark.common import LOCAL, config, read_json, write_json
from experiments.focused_benchmark.evidence import host_events, request_diagnostics, request_line
from experiments.focused_benchmark.provider_transport import (
    NetworkTimeout,
    OpenRouterHTTP,
    exception_fields,
)
from experiments.focused_benchmark.runner import (
    dispatch,
    failure_status,
    run_isolated,
    run_plain,
    scan_exports,
    stop_class,
)

KEY = "synthetic-planted-key-0123456789abcdef"  # Planted in exception text; must never be kept.
DEADLINE = 1.0  # Stands in for the run deadline (1,800 s or 3,600 s).
SLACK = 1.0  # Scheduling allowance on a busy laptop; far below any wrong outcome tested here.
MINI = "openai/gpt-5-mini"
CAP = config()["proposed_limits"]["output_tokens"]  # v1.7: the one RLM output cap, 65,536.
R03 = "live-03-math-dag_first_easy_2-plain-a1-20261212T041150Z-cfd3aebd"
DIAGNOSTIC_FIELDS = {
    "ticket",
    "role",
    "run_remaining_seconds",
    "advisory_seconds",
    "dispatch_utc",
    "hard_deadline_seconds",
    "request_sent",
    "headers_received",
    "host_timer_expired",
    "host_timer",
    "headers_utc",
    "http_status",
    "failure_utc",
    "exception",
    "partial_bytes",
    "expected_more_bytes",
    "errno",
    "elapsed_seconds",
    "advisory_exceeded",
}


# Loopback servers


CHUNKED = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\n\r\n"


def chunk(data: bytes) -> bytes:
    return b"%x\r\n" % len(data) + data + b"\r\n"


def read_request(conn) -> None:
    data = b""
    while b"\r\n\r\n" not in data:
        part = conn.recv(65536)
        if not part:
            raise ConnectionError("client closed")
        data += part
    head, _, body = data.partition(b"\r\n\r\n")
    length = next(
        int(line.split(b":")[1])
        for line in head.split(b"\r\n")
        if line.lower().startswith(b"content-length")
    )
    while len(body) < length:
        body += conn.recv(65536)


def silent(conn, stop):
    stop.wait(10)


def trickle(conn, stop, seconds=10.0):
    """Chunked headers, then a newline every 0.1 s: a reply still being produced."""
    conn.sendall(CHUNKED)
    end = time.monotonic() + seconds
    while time.monotonic() < end and not stop.wait(0.1):
        conn.sendall(chunk(b"\n"))


def trickle_then_close(conn, stop):
    trickle(conn, stop, seconds=0.3)


def close_before_reply(conn, stop):
    pass


def bad_status_line(conn, stop):
    conn.sendall(b"GARBAGE\r\n\r\n")


def reply_after(seconds):
    def behaviour(conn, stop):
        stop.wait(seconds)
        body = json.dumps({"id": "gen-loopback", "choices": []}).encode()
        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(body) + body)

    return behaviour


class Loopback:
    """A local server that reads each request and then follows a script."""

    def __init__(self, behaviour, *, tls=None, handshake_delay=0.0):
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        self.behaviour, self.tls, self.handshake_delay = behaviour, tls, handshake_delay
        self.stop = threading.Event()
        self.connections = self.requests = 0
        threading.Thread(target=self.accept, daemon=True).start()

    def accept(self):
        while True:
            try:
                conn, _ = self.listener.accept()
            except OSError:
                return
            self.connections += 1
            threading.Thread(target=self.serve, args=(conn,), daemon=True).start()

    def serve(self, conn):
        try:
            if self.tls is not None:
                self.stop.wait(self.handshake_delay)
                conn = self.tls.wrap_socket(conn, server_side=True)
            read_request(conn)
            self.requests += 1
            self.behaviour(conn, self.stop)
        except OSError:
            pass  # The client ended the connection.
        finally:
            conn.close()

    def close(self):
        self.stop.set()
        self.listener.close()


class Client:
    """http.client with HTTPSConnection replaced; everything else (exceptions) is the real one."""

    def __init__(self, factory):
        self.HTTPSConnection = factory

    def __getattr__(self, name):
        return getattr(http.client, name)


def use_connection(monkeypatch, factory):
    monkeypatch.setattr(provider_transport, "http", types.SimpleNamespace(client=Client(factory)))


@pytest.fixture(scope="module")
def certificate(tmp_path_factory):
    openssl = shutil.which("openssl")
    assert openssl, "openssl is needed to make the throwaway loopback certificate"
    folder = tmp_path_factory.mktemp("tls")
    # Its own configuration, so no OpenSSL build depends on an installed openssl.cnf.
    (folder / "req.cnf").write_text(
        "[req]\ndistinguished_name = dn\nx509_extensions = v3\nprompt = no\n"
        "[dn]\nCN = 127.0.0.1\n"
        "[v3]\nsubjectKeyIdentifier = hash\nauthorityKeyIdentifier = keyid:always,issuer\n"
        "basicConstraints = critical,CA:TRUE\nsubjectAltName = IP:127.0.0.1\n",
        encoding="utf-8",
    )
    subprocess.run(
        [
            openssl,
            "req",
            "-x509",
            "-config",
            str(folder / "req.cnf"),
            "-newkey",
            "ec",
            "-pkeyopt",
            "ec_paramgen_curve:prime256v1",
            "-nodes",
            "-days",
            "1",
            "-keyout",
            str(folder / "key.pem"),
            "-out",
            str(folder / "cert.pem"),
        ],
        check=True,
        capture_output=True,
    )
    return folder


@pytest.fixture
def gates_open(monkeypatch):
    monkeypatch.setattr(
        OpenRouterHTTP,
        "authorize",
        lambda self: {"live_enabled": True, "approved_spending_usd": "18"},
    )


@pytest.fixture
def loopback(monkeypatch, certificate, gates_open):
    servers = []

    def start(behaviour, *, tls=False, handshake_delay=0.0):
        context = None
        if tls:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(certificate / "cert.pem", certificate / "key.pem")
        server = Loopback(behaviour, tls=context, handshake_delay=handshake_delay)
        servers.append(server)
        if tls:
            verified = ssl.create_default_context(cafile=str(certificate / "cert.pem"))

            def factory(host, timeout):
                assert host == "openrouter.ai" and timeout > 0
                return http.client.HTTPSConnection(
                    "127.0.0.1", server.port, timeout=timeout, context=verified
                )
        else:

            def factory(host, timeout):
                assert host == "openrouter.ai" and timeout > 0
                return http.client.HTTPConnection("127.0.0.1", server.port, timeout=timeout)

        use_connection(monkeypatch, factory)
        return server

    yield start
    for server in servers:
        server.close()


def timed(transport, *, seconds=DEADLINE, advisory=600, before=0.0):
    """One dispatch under a fresh run deadline: (reply or None, exception or None, trace)."""
    ledger = Ledger()
    ledger.start("run", seconds=seconds)
    time.sleep(before)  # Stands in for admission waits after the run started.
    trace = {"ticket": "request-00001", "role": "plain"}
    try:
        return dispatch(transport, {"model": "m"}, ledger, "run", trace, advisory), None, trace
    except Exception as exc:
        return None, exc, trace


def no_key_in(record) -> bool:
    text = json.dumps(record, default=str)
    return KEY not in text and "Bearer" not in text


# The R03 defect: a host time-out over TLS during a chunked reply


def test_tls_reply_cut_at_the_deadline_is_a_request_timeout(loopback):
    loopback(trickle, tls=True)
    _, exc, trace = timed(OpenRouterHTTP(lambda: KEY))
    assert isinstance(exc, ResourceStopped) and exc.reason == "request_timeout"
    assert exc.resources["original_exception"] == "IncompleteRead" == trace["exception"]
    assert (failure_status(exc), stop_class(exc.reason)) == ("resource_censored", "deadline")
    assert isinstance(exc.__cause__.__cause__, http.client.IncompleteRead)
    assert trace["host_timer_expired"] is True and trace["request_sent"] is True
    assert trace["headers_received"] is True and trace["http_status"] == 200
    assert isinstance(trace["partial_bytes"], int)
    assert DEADLINE - 0.05 <= trace["elapsed_seconds"] <= DEADLINE + SLACK
    assert set(trace) <= DIAGNOSTIC_FIELDS and no_key_in(trace)


def test_plain_http_cut_at_the_deadline_keeps_the_original_class(loopback):
    loopback(silent)
    _, exc, trace = timed(OpenRouterHTTP(lambda: KEY))
    assert isinstance(exc, ResourceStopped) and exc.reason == "request_timeout"
    assert trace["host_timer_expired"] is True and trace["headers_received"] is False
    assert exc.resources["original_exception"] == trace["exception"]
    assert DEADLINE - 0.05 <= trace["elapsed_seconds"] <= DEADLINE + SLACK


@pytest.mark.parametrize(
    "behaviour,tls",
    [
        (trickle_then_close, True),  # IncompleteRead without the host timer.
        (close_before_reply, True),
        (close_before_reply, False),
        (bad_status_line, False),
    ],
)
def test_failure_without_host_expiry_stays_infrastructure_failed(loopback, behaviour, tls):
    loopback(behaviour, tls=tls)
    _, exc, trace = timed(OpenRouterHTTP(lambda: KEY), seconds=10)
    assert isinstance(exc, (OSError, http.client.HTTPException))
    assert not isinstance(exc, TimeoutError)
    assert failure_status(exc) == "infrastructure_failed"
    assert stop_class(type(exc).__name__) == "infrastructure"
    # False: the host timer did not fire. It does not say who or what ended the request.
    assert trace["host_timer_expired"] is False and trace["exception"] == type(exc).__name__
    assert trace["request_sent"] is True and trace["elapsed_seconds"] < 5
    assert set(trace) <= DIAGNOSTIC_FIELDS and no_key_in(trace)


# The advisory (600 s in config) records and never cuts


@pytest.mark.parametrize("advisory,exceeded", [(0.1, True), (600, False)])
def test_a_full_reply_is_unchanged_and_the_advisory_only_records(loopback, advisory, exceeded):
    loopback(reply_after(0.4), tls=True)
    reply, exc, trace = timed(OpenRouterHTTP(lambda: KEY), seconds=10, advisory=advisory)
    assert exc is None and reply == {"id": "gen-loopback", "choices": [], "http_status": 200}
    assert trace["advisory_exceeded"] is exceeded and trace["advisory_seconds"] == advisory
    assert trace["elapsed_seconds"] >= 0.4 and trace["host_timer_expired"] is False
    assert trace["headers_received"] is True and "exception" not in trace


def test_the_advisory_is_600_seconds_for_every_domain():
    assert config()["request_advisory_seconds"] == {"pairs": 600, "math": 600, "cs": 600}


# Safeguard A: nothing before or around the request can extend the deadline


@pytest.mark.parametrize("slow", ["key", "authorisation"])
def test_slow_key_reading_or_authorisation_cannot_extend_the_deadline(loopback, monkeypatch, slow):
    loopback(silent)

    def held_key():
        if slow == "key":
            time.sleep(0.8)
        return KEY

    if slow == "authorisation":
        open_gates = OpenRouterHTTP.authorize
        monkeypatch.setattr(
            OpenRouterHTTP, "authorize", lambda self: (time.sleep(0.8), open_gates(self))[1]
        )
    _, exc, trace = timed(OpenRouterHTTP(held_key))
    assert isinstance(exc, ResourceStopped) and trace["host_timer_expired"] is True
    assert trace["hard_deadline_seconds"] <= DEADLINE - 0.7  # Only what was left, not a new timer.
    assert trace["elapsed_seconds"] <= DEADLINE + 0.5  # Not 0.8 + DEADLINE.


def test_a_key_read_after_the_deadline_sends_nothing(loopback):
    server = loopback(silent)
    _, exc, trace = timed(OpenRouterHTTP(lambda: (time.sleep(DEADLINE + 0.2), KEY)[1]))
    assert isinstance(exc, ResourceStopped) and exc.reason == "request_timeout"
    assert exc.resources["original_exception"] == "TimeoutError"
    assert trace["request_sent"] is False and trace["hard_deadline_seconds"] == 0
    assert server.connections == 0


def test_a_slow_tls_handshake_is_bounded_by_the_deadline(loopback):
    server = loopback(silent, tls=True, handshake_delay=5)
    _, exc, trace = timed(OpenRouterHTTP(lambda: KEY))
    assert isinstance(exc, ResourceStopped) and exc.reason == "request_timeout"
    assert trace["request_sent"] is False and server.requests == 0
    assert DEADLINE - 0.05 <= trace["elapsed_seconds"] <= DEADLINE + SLACK


class Scripted:
    """A stand-in for HTTPSConnection that fails in a set way; it opens no socket."""

    def __init__(self, error=None, *, at_deadline=False, connect_delay=0.0):
        self.error, self.at_deadline, self.connect_delay = error, at_deadline, connect_delay
        self.cut = threading.Event()
        self.sock = None
        self.sent = []

    def connect(self):
        time.sleep(self.connect_delay)  # No socket yet, so the host's abort cannot reach it.
        cut = self.cut

        class Socket:
            def shutdown(self, how):
                cut.set()

        self.sock = Socket()

    def request(self, *args, **kwargs):
        self.sent.append(args[:2])

    def getresponse(self):
        if self.at_deadline:
            assert self.cut.wait(10)
        raise self.error

    def close(self):
        pass


def scripted(monkeypatch, connection):
    def factory(host, timeout):
        assert host == "openrouter.ai" and timeout > 0
        return connection

    use_connection(monkeypatch, factory)
    return connection


def test_a_connection_completed_after_the_deadline_sends_nothing(monkeypatch, gates_open):
    connection = scripted(monkeypatch, Scripted(connect_delay=DEADLINE + 0.3))
    _, exc, trace = timed(OpenRouterHTTP(lambda: KEY))
    assert isinstance(exc, ResourceStopped) and exc.reason == "request_timeout"
    assert connection.sent == [] and trace["request_sent"] is False
    assert trace["host_timer_expired"] is True


def test_a_back_pressure_wait_near_the_deadline_leaves_only_the_time_left(loopback):
    loopback(silent)
    _, exc, trace = timed(OpenRouterHTTP(lambda: KEY), before=DEADLINE - 0.25)
    assert isinstance(exc, ResourceStopped) and trace["host_timer_expired"] is True
    assert trace["hard_deadline_seconds"] <= 0.3
    assert trace["elapsed_seconds"] <= 0.25 + 0.5


def test_nothing_is_sent_once_the_deadline_has_passed(loopback):
    server = loopback(silent)
    ledger = Ledger()
    ledger.start("run", seconds=0.1)
    time.sleep(0.2)
    with pytest.raises((AdmissionDenied, ResourceStopped), match="wall_clock"):
        ledger.admit("run", MINI, 100, 100)
    with pytest.raises(ResourceStopped, match="wall_clock"):
        dispatch(OpenRouterHTTP(lambda: KEY), {"model": "m"}, ledger, "run", {}, 600)
    assert server.connections == 0


def test_a_request_needs_a_deadline_and_the_connectivity_bound_still_holds(loopback):
    server = loopback(silent)
    with pytest.raises(ValueError, match="needs a deadline"):
        OpenRouterHTTP(lambda: KEY)({})
    assert server.connections == 0
    started = time.monotonic()
    with pytest.raises(TimeoutError):
        OpenRouterHTTP(lambda: KEY, timeout=0.5)({})  # The frozen connectivity check's own bound.
    assert time.monotonic() - started <= 0.5 + SLACK


# Safeguards B and D: classification, and no exception text in any record


ERRORS = {
    "IncompleteRead": lambda: http.client.IncompleteRead(b"partial " + KEY.encode(), 120),
    "RemoteDisconnected": lambda: http.client.RemoteDisconnected("closed " + KEY),
    "ConnectionAbortedError": lambda: ConnectionAbortedError(10053, "aborted Bearer " + KEY),
    "SSLEOFError": lambda: ssl.SSLEOFError(8, "EOF " + KEY),
    "BadStatusLine": lambda: http.client.BadStatusLine("Bearer " + KEY),
}


@pytest.mark.parametrize("expired", [True, False])
@pytest.mark.parametrize("name", sorted(ERRORS))
def test_classification_follows_the_host_timer_and_keeps_the_class(
    monkeypatch, gates_open, name, expired
):
    scripted(monkeypatch, Scripted(ERRORS[name](), at_deadline=expired))
    _, exc, trace = timed(OpenRouterHTTP(lambda: KEY))
    assert trace["exception"] == name
    # Decided once: the record and the decision agree.
    assert trace["host_timer_expired"] is expired is isinstance(exc, ResourceStopped)
    assert trace.get("host_timer") == ("abort_timer" if expired else None)
    if expired:
        assert (exc.reason, exc.resources["original_exception"]) == ("request_timeout", name)
        assert (failure_status(exc), stop_class(exc.reason)) == ("resource_censored", "deadline")
    else:
        assert type(exc).__name__ == name and failure_status(exc) == "infrastructure_failed"
    assert set(trace) <= DIAGNOSTIC_FIELDS and no_key_in(trace)


def test_the_socket_timeout_set_from_the_deadline_is_the_host_deadline(monkeypatch, gates_open):
    # Python's socket time-out has no errno; only the host sets one, from the run deadline.
    scripted(monkeypatch, Scripted(TimeoutError("timed out")))
    _, exc, trace = timed(OpenRouterHTTP(lambda: KEY))
    assert isinstance(exc, ResourceStopped) and exc.reason == "request_timeout"
    assert trace["host_timer_expired"] is True and trace["host_timer"] == "socket_timeout"
    assert exc.resources["original_exception"] == "TimeoutError"


def test_an_operating_system_timeout_before_the_deadline_is_infrastructure(monkeypatch, gates_open):
    # WinError 10060 (or ETIMEDOUT): a network time-out, not the host's deadline.
    scripted(monkeypatch, Scripted(TimeoutError(10060, "connection timed out " + KEY)))
    _, exc, trace = timed(OpenRouterHTTP(lambda: KEY))
    assert isinstance(exc, NetworkTimeout) and not isinstance(exc, TimeoutError)
    assert failure_status(exc) == "infrastructure_failed"
    assert stop_class(type(exc).__name__) == "infrastructure"
    assert trace["host_timer_expired"] is False and "host_timer" not in trace
    assert (trace["exception"], trace["errno"]) == ("TimeoutError", 10060)
    assert no_key_in(trace) and KEY not in str(exc)


def test_exception_fields_are_the_class_and_allow_listed_numbers():
    assert exception_fields(ERRORS["IncompleteRead"]()) == {
        "exception": "IncompleteRead",
        "partial_bytes": 8 + len(KEY),
        "expected_more_bytes": 120,
    }
    assert exception_fields(ERRORS["ConnectionAbortedError"]()) == {
        "exception": "ConnectionAbortedError",
        "errno": 10053,
    }
    assert exception_fields(ERRORS["BadStatusLine"]()) == {"exception": "BadStatusLine"}
    assert exception_fields(ValueError(KEY)) == {"exception": "ValueError"}


def fresh_credits():
    return {
        "source": "operator_verified_balance",
        "available_usd": "10",
        "verified_utc": datetime.now(UTC).isoformat(),
    }


def campaign_ledger(**limits):
    return Ledger(dataclasses.replace(live.campaign_limits(config()), **limits))


def all_records(folder):
    return {p.name: p.read_text(encoding="utf-8") for p in folder.rglob("*") if p.is_file()}


@pytest.mark.parametrize("name,expired", [("IncompleteRead", False), ("SSLEOFError", True)])
def test_a_planted_key_never_reaches_a_plain_run_record(monkeypatch, gates_open, name, expired):
    scripted(monkeypatch, Scripted(ERRORS[name](), at_deadline=expired))
    run_id = "offline-v14-plain-" + uuid.uuid4().hex
    task = {
        "domain": "math",
        "id": "synthetic",
        "context": "public synthetic fixture",
        "query": "q",
    }
    with pytest.raises((OSError, http.client.HTTPException)):
        run_plain(
            task,
            OpenRouterHTTP(lambda: KEY),
            ledger=campaign_ledger(seconds=DEADLINE),
            credits=fresh_credits(),
            run_id=run_id,
        )
    out = LOCAL / "runs" / run_id
    records = all_records(out)
    assert {"failure.json", "request-diagnostics.json", "run-admission.json"} <= set(records)
    assert not [n for n, text in records.items() if KEY in text or "Bearer" in text]
    assert scan_exports(out, synthetic_secrets=[KEY]) == []
    failure = read_json(out / "failure.json")
    assert failure["request"]["exception"] == name and failure["request"]["role"] == "plain"
    assert failure["status"] == ("resource_censored" if expired else "infrastructure_failed")
    assert failure["stop_class"] == ("deadline" if expired else "infrastructure")
    if expired:
        assert failure["resources"]["original_exception"] == name
    diagnostics = read_json(out / "request-diagnostics.json")
    assert diagnostics["host_timer_expired"] is expired
    assert diagnostics["accounting_state"] == "usage_unknown"
    assert set(diagnostics) <= DIAGNOSTIC_FIELDS | {"accounting_state"}
    assert request_diagnostics(host_events(out, "plain")) == [diagnostics]


# Safeguard E: the plain run's admission record holds its own limits


def test_plain_run_admission_records_the_run_limits_not_campaign_maxima(monkeypatch, gates_open):
    scripted(monkeypatch, Scripted(ERRORS["RemoteDisconnected"]()))
    run_id = "offline-v14-limits-" + uuid.uuid4().hex
    task = {
        "domain": "math",
        "id": "synthetic",
        "context": "public synthetic fixture",
        "query": "q",
    }
    with pytest.raises(http.client.RemoteDisconnected):
        run_plain(
            task,
            OpenRouterHTTP(lambda: KEY),
            ledger=campaign_ledger(),
            credits=fresh_credits(),
            run_id=run_id,
        )
    admission = read_json(LOCAL / "runs" / run_id / "run-admission.json")
    assert admission["limits"] == {
        "run_usd": "2",
        "requests": 64,
        "output_tokens": 125000,
        "seconds": 3600,
        "request_deadline": "the run's absolute deadline (v1.4; no per-request limit)",
        "request_advisory_seconds": 600,
    }
    campaign = admission["campaign_limits"]
    assert (campaign["run_usd"], campaign["requests"]) == ("4.50", 1200)  # Kept apart.


# Safeguard A for RLM runs: back-pressure, concurrent dispatch and drain


def worker(monkeypatch, tmp_path, prompts, *, exit_at_once=False):
    """A stand-in for the sandboxed worker: posts every prompt, then polls until stopped."""
    work = tmp_path / "work"
    (work / "inbox").mkdir(parents=True)
    (work / "outbox").mkdir()
    stage = {"work": str(work)}
    for name in ("build_stage", "prepare_work"):
        monkeypatch.setattr(isolation, name, lambda *a, **k: stage)
    monkeypatch.setattr(isolation, "verify_stage", lambda s: None)
    monkeypatch.setattr(isolation, "close_stage", lambda s: None)

    def launch(stage, request, *, timeout, poll):
        assert timeout <= DEADLINE
        for slot, prompt in enumerate(prompts):
            identifier = f"{slot:032x}"
            write_json(
                work / "inbox" / (identifier + ".json"),
                {
                    "request_id": identifier,
                    "model": MINI,
                    "prompt": prompt,
                    "sampling_args": {
                        "max_tokens": CAP,
                        "reasoning_effort": "medium",
                        "seed": 20261210,
                    },
                    "node": "n",
                    "action": "a",
                    "slot": slot,
                },
            )
        started = time.monotonic()
        poll()
        while not exit_at_once:
            assert time.monotonic() - started < 15
            time.sleep(0.01)
            poll()
        return {"exit_code": 0, "elapsed_seconds": 0.0, "response": None}

    monkeypatch.setattr(isolation, "launch", launch)


def rlm_run(ledger, *, concurrency, raises=None):
    run_id = "offline-v14-rlm-" + uuid.uuid4().hex
    request = {
        "run_id": run_id,
        "domain": "pairs",
        "context": "public fixture",
        "query": "fixture",
        "config": {**config(), "provider_concurrency": concurrency},
    }

    def go():
        transport = OpenRouterHTTP(lambda: KEY)
        run_isolated(request, transport, ledger=ledger, timeout=DEADLINE, credits=fresh_credits())

    if raises is None:
        go()
    else:
        with pytest.raises(raises):
            go()
    # How long after the run's absolute deadline everything (drain included) had ended.
    return LOCAL / "runs" / run_id, time.monotonic() - ledger.runs[run_id]["deadline"]


def test_a_request_waiting_on_back_pressure_is_never_sent_after_the_deadline(
    loopback, monkeypatch, tmp_path
):
    server = loopback(silent)
    worker(monkeypatch, tmp_path, ["q0", "q1"])
    one = price(MINI, 2539, CAP) * Decimal("1.05")
    ledger = campaign_ledger(run_usd=str(one * Decimal("1.5")))  # One reservation fits at once.
    out, late = rlm_run(ledger, concurrency=2, raises=ResourceStopped)
    assert late <= SLACK
    events = host_events(out, "rlm")
    assert [e["kind"] for e in events].count("dispatch") == 1 == server.requests
    assert any(e["kind"] == "admission_deferred" for e in events)
    failure = read_json(out / "failure.json")
    assert failure["reason"] in ("wall_clock", "request_timeout")
    assert (failure["status"], failure["stop_class"]) == ("resource_censored", "deadline")
    (diagnostic,) = request_diagnostics(events)
    assert diagnostic["host_timer_expired"] is True and diagnostic["role"] == "sub_call"
    assert diagnostic["elapsed_seconds"] <= DEADLINE + SLACK
    assert [t["state"] for t in failure["ledger"]["tickets"].values()] == ["usage_unknown"]


def test_concurrent_requests_and_the_drain_all_end_by_the_deadline(loopback, monkeypatch, tmp_path):
    server = loopback(silent)
    worker(monkeypatch, tmp_path, ["q0", "q1", "q2"], exit_at_once=True)
    out, late = rlm_run(campaign_ledger(), concurrency=3)  # The worker exits; drain settles.
    assert late <= SLACK and server.requests == 3
    events = host_events(out, "rlm")
    drained = [e for e in events if e["kind"] == "drained"]
    assert len(drained) == 3 and {e["error"] for e in drained} == {"request_timeout"}
    assert {e["state"] for e in drained} == {"usage_unknown"}
    rows = request_diagnostics(events)
    assert len(rows) == 3 and all(r["host_timer_expired"] for r in rows)
    assert all(r["elapsed_seconds"] <= DEADLINE + SLACK for r in rows)
    assert "longest request" in request_line({"diagnostics": rows, "request_advisory_seconds": 600})


def test_a_planted_key_never_reaches_an_rlm_run_record(monkeypatch, gates_open, tmp_path):
    scripted(monkeypatch, Scripted(ERRORS["IncompleteRead"]()))
    worker(monkeypatch, tmp_path, ["q0"])
    out, _ = rlm_run(campaign_ledger(), concurrency=1, raises=http.client.IncompleteRead)
    records = all_records(out)
    assert {"failure.json", "host.jsonl", "ledger.json"} <= set(records)
    assert not [n for n, text in records.items() if KEY in text or "Bearer" in text]
    assert scan_exports(out, synthetic_secrets=[KEY]) == []
    failure = read_json(out / "failure.json")
    assert (failure["status"], failure["reason"]) == ("infrastructure_failed", "IncompleteRead")
    (row,) = request_diagnostics(host_events(out, "rlm"))
    assert row["exception"] == "IncompleteRead" and row["host_timer_expired"] is False
    assert set(row) <= DIAGNOSTIC_FIELDS


# HF-02: one R03 retry, at v1.4 only, before run 4


def at_tag(monkeypatch, tag):
    """Run live.harness_fault_retry as though the stage tag were `tag` (v1.5 moved it on)."""
    cfg = config()
    monkeypatch.setattr(live, "config", lambda: {**cfg, "stage_tag": tag})


def r03_attempt(tmp_path, monkeypatch, *, reason="IncompleteRead", earlier_retry=False):
    at_tag(monkeypatch, "focused-benchmark-pilot-v1.4")
    monkeypatch.setattr(live, "LOCAL", tmp_path)
    write_json(tmp_path / "runs" / R03 / "failure.json", {"reason": reason})
    lock = tmp_path / "locks" / "03-math-dag_first_easy_2-plain-a1.json"
    write_json(
        lock, {"run_id": R03, "retry": {"reason": "harness_fault"} if earlier_retry else None}
    )
    return [lock], [{"run_id": R03, "dispatches": 1}]


def test_hf_02_permits_one_r03_retry_at_v1_4(tmp_path, monkeypatch):
    previous, history = r03_attempt(tmp_path, monkeypatch)
    record = live.harness_fault_retry(previous, history, "HF-02")
    assert (record["retry_of"], record["fault"], record["attempt"]) == (R03, "HF-02", 2)


@pytest.mark.parametrize(
    "change,match",
    [
        ({"stage_tag": "focused-benchmark-pilot-v1.3"}, "is fixed in focused-benchmark-pilot-v1.4"),
        ({"reason": "request_timeout"}, "stopped with request_timeout, not IncompleteRead"),
        ({"run_id": "another-run"}, "not a run HF-02 affected"),
        ({"earlier_retry": True}, "one harness-fault retry"),
    ],
)
def test_hf_02_refusals(tmp_path, monkeypatch, change, match):
    previous, history = r03_attempt(
        tmp_path,
        monkeypatch,
        reason=change.get("reason", "IncompleteRead"),
        earlier_retry=change.get("earlier_retry", False),
    )
    if "stage_tag" in change:
        at_tag(monkeypatch, change["stage_tag"])
    if "run_id" in change:
        history = [{"run_id": change["run_id"], "dispatches": 1}]
    with pytest.raises(PermissionError, match=match):
        live.harness_fault_retry(previous, history, "HF-02")


def test_hf_02_cannot_be_used_at_v1_5(tmp_path, monkeypatch):
    previous, history = r03_attempt(tmp_path, monkeypatch)
    at_tag(monkeypatch, config()["stage_tag"])
    with pytest.raises(PermissionError, match="is fixed in focused-benchmark-pilot-v1.4"):
        live.harness_fault_retry(previous, history, "HF-02")


def test_hf_01_is_unchanged_and_cannot_be_used_at_v1_4(tmp_path, monkeypatch):
    previous, history = r03_attempt(tmp_path, monkeypatch)
    assert config()["harness_faults"]["HF-01"]["fixed_in_tag"] == "focused-benchmark-pilot-v1.3"
    with pytest.raises(PermissionError, match="is fixed in focused-benchmark-pilot-v1.3"):
        live.harness_fault_retry(previous, history, "HF-01")


def test_r03_cannot_be_retried_once_run_4_has_started(tmp_path):
    for name in ("01-a1", "02-a1", "03-a1"):
        write_json(tmp_path / "locks" / f"{name}.json", {})
    live.require_sequence(3, tmp_path)  # Run 3 may be retried while run 4 has not started.
    write_json(tmp_path / "locks" / "04-a1.json", {})
    with pytest.raises(PermissionError, match="earlier runs are never repeated"):
        live.require_sequence(3, tmp_path)


def test_hf_02_keeps_defect_amendment_and_authorisation_apart():
    fault = config()["harness_faults"]["HF-02"]
    assert fault["description"].startswith("(a) Classification defect")
    assert fault["policy_amendment"].startswith("(b)")
    assert fault["retry_authorisation"].startswith("(c) The owner authorises ONE retry of R03")
    assert fault["attribution"] == "strongly_supported"
    assert "strongly supported as having ended" in fault["attribution_note"]
    assert "caused" not in json.dumps(fault)
    assert (fault["run_ids"], fault["reason"]) == ([R03], "IncompleteRead")
