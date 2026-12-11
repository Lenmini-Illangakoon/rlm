"""Prepared host HTTP transport. Closed gates are checked before obtaining a key."""

import http.client
import json
from decimal import Decimal
from threading import Event, Timer

from .common import config


class OpenRouterHTTP:
    def __init__(self, key_supplier, *, timeout=600):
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

    def __call__(self, body, *, timeout=None):
        self.authorize()
        # No environment or credential-file discovery. The future approved host
        # entry point must explicitly supply the key, never the restricted worker.
        key = self.key_supplier()
        if not isinstance(key, str) or not key:
            raise ValueError("Host credential supplier returned no key")
        seconds = min(self.timeout, self.timeout if timeout is None else timeout)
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

        deadline = Timer(seconds, abort)
        deadline.daemon = True
        deadline.start()
        try:
            connection.connect()
            if expired.is_set():
                raise TimeoutError("Provider deadline expired before dispatch")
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
        except OSError:
            if expired.is_set():
                raise TimeoutError("Provider request deadline exceeded") from None
            raise
        finally:
            deadline.cancel()
            connection.close()
