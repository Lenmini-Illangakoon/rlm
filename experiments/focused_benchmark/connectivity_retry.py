"""Explicitly authorized retry: authenticate first, retain prior unresolved exposure."""

import getpass
import http.client
import json
import sys
import warnings
from decimal import Decimal

from .accounting import Ledger, Limits
from .common import LOCAL, ROOT, read_json, sha, write_json
from .connectivity import CONFIG_HASH, ConnectivityHTTP, execute, validate_entry

PRIOR = LOCAL / "connectivity-20261210"
FOLDER = LOCAL / "connectivity-20261210-retry-1"


def carried_ledger():
    prior = read_json(PRIOR / "ledger.json")
    ledger = Ledger(
        Limits(run_usd="0.16", campaign_usd="0.50", requests=1, tokens=10000, seconds=90)
    )
    for ticket, record in prior["tickets"].items():
        row = dict(record)
        row["run_id"] = "prior-" + row["run_id"]
        row["reserved"] = Decimal(row["reserved"])
        row["spent"] = Decimal(row["spent"])
        ledger.tickets["prior-" + ticket] = row
    if ledger.exposure() != Decimal("0.0161280"):
        raise PermissionError("Prior exposure changed; review required")
    # User explicitly permits this new attempt while the prior ticket remains held.
    # No prior usage is reconciled, released or reclassified here.
    return ledger


class AuthenticatedConnectivityHTTP(ConnectivityHTTP):
    def __init__(self, supplier):
        super().__init__(supplier)
        self.authentication_attempted = False
        self.authenticated = False

    def key_information(self):
        self.authorize()
        if self.authentication_attempted:
            raise PermissionError("No automatic authentication retry")
        self.authentication_attempted = True
        key = self.key_supplier()
        connection = http.client.HTTPSConnection("openrouter.ai", timeout=30)
        try:
            connection.request("GET", "/api/v1/key", headers={"Authorization": "Bearer " + key})
            response = connection.getresponse()
            raw = response.read(1024 * 1024 + 1)
            result = {
                "http_status": response.status,
                "endpoint": "/api/v1/key",
                "inference_request": False,
                "authenticated": False,
            }
            if response.status != 200 or len(raw) > 1024 * 1024:
                return result  # Never export arbitrary authentication bodies.
            payload = json.loads(raw)
            data = payload.get("data")
            if not isinstance(data, dict) or "error" in payload:
                return result
            for name in (
                "usage",
                "usage_daily",
                "usage_weekly",
                "usage_monthly",
                "limit",
                "limit_remaining",
                "byok_usage",
            ):
                value = data.get(name)
                if value is not None:
                    number = Decimal(str(value))
                    if not number.is_finite() or number < 0:
                        raise ValueError("Invalid key-information accounting field")
                    result[name] = str(number)
                else:
                    result[name] = None
            if type(data.get("is_free_tier")) is bool:
                result["is_free_tier"] = data["is_free_tier"]
            # Key labels/hashes/user identifiers and the raw response are excluded.
            self.authenticated = True
            result["authenticated"] = True
            return result
        finally:
            connection.close()

    def __call__(self, body):
        if not self.authenticated:
            raise PermissionError("Authentication must succeed before inference")
        return super().__call__(body)


def main():
    FOLDER.mkdir(parents=True, exist_ok=True)
    key = ""
    transport = None
    status = {
        "status": "preparing",
        "credential_received": False,
        "credential_source": "local_hidden_console",
        "secret_written_to_disk": False,
        "cumulative_ceiling_usd": "0.50",
        "prior_unresolved_exposure_usd": "0.0161280",
    }
    try:
        if not sys.stdin.isatty():
            raise RuntimeError("Local interactive console required")
        with (FOLDER / "entry.lock").open("x", encoding="utf-8") as stream:
            stream.write("One user-authorized retry; authenticate before inference.")
        if sha((ROOT / "config.json").read_bytes()) != CONFIG_HASH:
            raise PermissionError("Benchmark configuration changed")
        ledger = carried_ledger()
        write_json(FOLDER / "ledger.json", ledger.snapshot())
        status["status"] = "waiting_for_hidden_entry"
        write_json(FOLDER / "handoff.json", status)
        print("RootCheck connectivity retry ONLY. Benchmarks remain disabled.")
        print("Authenticate via GET /api/v1/key first, then at most one probe per model.")
        print("Cumulative USD 0.50 cap includes the prior unresolved USD 0.016128.")
        print("Paste your existing key only here; hidden input is never saved.")
        warnings.simplefilter("error", getpass.GetPassWarning)
        key = getpass.getpass("OpenRouter API key (hidden; Enter submits): ")
        validate_entry(key)
        status.update(status="checking_authentication", credential_received=True)
        write_json(FOLDER / "handoff.json", status)
        transport = AuthenticatedConnectivityHTTP(lambda: key)
        auth = transport.key_information()
        # auth contains only known endpoint/status/boolean/numeric fields, never a label or key.
        write_json(FOLDER / "authentication.json", auth)
        if not auth["authenticated"]:
            raise PermissionError("Authentication failed; no inference dispatch")
        status["status"] = "executing_connectivity"
        write_json(FOLDER / "handoff.json", status)
        report = execute(transport, key, FOLDER, ledger=ledger)
        status["status"] = report["status"]
        print("Connectivity verification ended. Safe evidence is ready for review.")
    except BaseException as exc:
        status.update(status="stopped", failure_type=type(exc).__name__)
        print("Stopped. No automatic retry. No credential details were recorded.")
    finally:
        if transport is not None:
            transport.key_supplier = lambda: ""
        key = ""
        write_json(FOLDER / "handoff.json", status)


if __name__ == "__main__":
    main()
