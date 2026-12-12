"""Prepared host HTTP transport. Closed gates are checked before obtaining a key."""

import http.client
import json
import time
from datetime import UTC, datetime
from decimal import Decimal
from threading import Event, Timer

from .common import config


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


def exception_fields(exc: BaseException) -> dict:
    """The exception class and allow-listed numbers only. The exception text is never kept: it
    may hold response fragments, headers or URLs."""
    fields = {"exception": type(exc).__name__}
    if isinstance(exc, http.client.IncompleteRead):
        fields["partial_bytes"] = len(exc.partial)
        if isinstance(exc.expected, int):
            fields["expected_more_bytes"] = exc.expected
    if isinstance(exc, OSError) and isinstance(exc.errno, int):
        fields["errno"] = exc.errno
    return fields


class NetworkTimeout(ConnectionError):
    """An operating-system or network time-out (it has an errno) while the host's own bounds had
    not fired: not the run deadline, so it is never recorded as request_timeout."""


class OpenRouterHTTP:
    def __init__(self, key_supplier, *, timeout=None):
        # timeout: an optional extra bound in seconds (the frozen connectivity check uses 60).
        # Benchmark requests have none: the run's absolute deadline bounds them (v1.4).
        self.key_supplier = key_supplier
        self.timeout = timeout

    def authorize(self):
        cfg = config()
        if cfg["live_enabled"] is not True or Decimal(cfg["approved_spending_usd"]) <= 0:
            raise PermissionError("Live execution and spending have not been approved")
        return cfg

    def check_key(self) -> int:
        """Free key-information request (GET /api/v1/key); no model call, no cost.

        Returns the HTTP status only. The body (account details) is read and discarded.
        """
        self.authorize()
        key = self.key_supplier()
        if not isinstance(key, str) or not key:
            raise ValueError("Host credential supplier returned no key")
        connection = http.client.HTTPSConnection("openrouter.ai", timeout=30)
        try:
            connection.request("GET", "/api/v1/key", headers={"Authorization": "Bearer " + key})
            response = connection.getresponse()
            response.read(1024 * 1024)
            return response.status
        finally:
            connection.close()

    def model_endpoints(self, model: str) -> bytes:
        """Free public endpoint listing (GET /api/v1/models/<model>/endpoints); no key is sent."""
        self.authorize()
        connection = http.client.HTTPSConnection("openrouter.ai", timeout=30)
        try:
            connection.request("GET", f"/api/v1/models/{model}/endpoints")
            response = connection.getresponse()
            raw = response.read(4 * 1024 * 1024)
            if response.status != 200:
                raise PermissionError(
                    f"Endpoint listing for {model} failed (HTTP {response.status})"
                )
            return raw
        finally:
            connection.close()

    def __call__(self, body, *, deadline=None, clock=time.monotonic, trace=None):
        """One chat completion, ended by the host at `deadline`, an absolute `clock()` value
        (the run deadline). `trace` receives host-side timing and allow-listed failure fields;
        never the key, headers or response text."""
        self.authorize()
        # No environment or credential-file discovery. The future approved host
        # entry point must explicitly supply the key, never the restricted worker.
        key = self.key_supplier()
        if not isinstance(key, str) or not key:
            raise ValueError("Host credential supplier returned no key")
        if deadline is None and self.timeout is None:
            raise ValueError("A provider request needs a deadline")
        if self.timeout is not None:
            own = clock() + self.timeout
            deadline = own if deadline is None else min(deadline, own)
        trace = {} if trace is None else trace
        # Measured from the absolute deadline when the timer starts, so authorisation and key
        # reading cannot extend it; the socket timeout bounds connection setup the same way.
        seconds = deadline - clock()
        trace.update(
            dispatch_utc=utc_now(),
            hard_deadline_seconds=round(max(seconds, 0), 3),
            request_sent=False,
            headers_received=False,
            host_timer_expired=False,
        )
        if seconds <= 0:
            raise TimeoutError("Provider deadline expired before dispatch")
        connection = http.client.HTTPSConnection("openrouter.ai", timeout=seconds)
        expired = Event()

        def abort():
            expired.set()
            if connection.sock is not None:
                try:
                    connection.sock.shutdown(2)
                except OSError:
                    pass  # The socket may already have closed.

        timer = Timer(seconds, abort)
        timer.daemon = True
        timer.start()
        try:
            connection.connect()
            if expired.is_set():
                raise TimeoutError("Provider deadline expired before dispatch")
            trace["request_sent"] = True
            connection.request(
                "POST",
                "/api/v1/chat/completions",
                body=json.dumps(body, ensure_ascii=False).encode(),
                headers={
                    "Authorization": "Bearer " + key,
                    "Content-Type": "application/json",
                    "X-OpenRouter-Metadata": "enabled",
                },
            )
            response = connection.getresponse()
            trace.update(headers_received=True, headers_utc=utc_now(), http_status=response.status)
            raw = response.read(64 * 1024 * 1024 + 1)
            if len(raw) > 64 * 1024 * 1024:
                raise ValueError("Provider response exceeds capture limit")
            if expired.is_set():
                raise TimeoutError("Provider request deadline exceeded")
            try:
                result = json.loads(raw)
            except ValueError:
                # A gateway page, not a provider reply: keep the status, drop the body.
                result = {"error": {"message": "Reply was not JSON", "bytes": len(raw)}}
            if not isinstance(result, dict):
                result = {"error": {"message": "Reply was not a JSON object"}}
            result["http_status"] = response.status
            # Transport headers and key are deliberately excluded from records.
            return result
        except (OSError, http.client.HTTPException) as exc:
            # Decided once, so the record and the decision agree. The host bounds a request two
            # ways, both set from the run deadline: the abort timer, and the socket's own timeout
            # (a TimeoutError without an errno), whichever fires first. After either, any socket
            # or HTTP error is the host ending the request at the deadline (over TLS it can
            # surface as IncompleteRead). host_timer_expired False means only that neither
            # fired; it does not show what ended the request (provider, gateway, network and
            # local socket are all possible).
            if expired.is_set():
                host = "abort_timer"
            elif isinstance(exc, TimeoutError) and exc.errno is None:
                host = "socket_timeout"
            else:
                host = None
            trace.update(
                failure_utc=utc_now(), host_timer_expired=host is not None, **exception_fields(exc)
            )
            if host is not None:
                trace["host_timer"] = host
                raise TimeoutError("Provider request deadline exceeded") from exc
            if isinstance(exc, TimeoutError):
                raise NetworkTimeout(exc.errno, "Network time-out before the run deadline") from exc
            raise
        finally:
            timer.cancel()
            connection.close()
