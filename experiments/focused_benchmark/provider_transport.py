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
            result = json.loads(raw)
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
