"""One user-authorized connectivity session; never imports benchmark data or runners."""

import getpass
import json
import re
import sys
import warnings
from datetime import UTC, datetime
from decimal import Decimal

from .accounting import RATES, Ledger, Limits
from .common import LOCAL, ROOT, read_json, sha, write_json
from .provider_transport import OpenRouterHTTP

FOLDER = LOCAL / "connectivity-20261210"
MODELS = ("openai/gpt-5", "openai/gpt-5-mini", "openai/gpt-5.2")
PROMPT = [{"role": "user", "content": "Reply with exactly CONNECTIVITY_OK."}]
CONFIG_HASH = "aac9c4e35f5b3bccf0e9897c439dd5169a123a6da1543a7fb7cd734d498f57a3"


def body_for(model):
    incoming, outgoing = RATES[model]
    return {
        "model": model,
        "messages": PROMPT,
        "max_completion_tokens": 1024,
        "reasoning_effort": "high" if model == "openai/gpt-5.2" else "medium",
        "seed": 20261210,
        "provider": {
            "only": ["openai"],
            "allow_fallbacks": False,
            "require_parameters": True,
            "max_price": {"prompt": float(incoming), "completion": float(outgoing), "request": 0},
        },
    }


def validate_entry(key):
    if (
        not key
        or any(not 33 <= ord(c) <= 126 for c in key)
        or any(c in key for c in ('"', "'"))
        or key.lower().startswith("bearer")
    ):
        raise ValueError("Malformed credential entry refused")


class ConnectivityHTTP(OpenRouterHTTP):
    """The prepared host transport, restricted to three literal one-shot bodies."""

    def __init__(self, supplier):
        super().__init__(supplier, timeout=60)
        self.attempted = set()

    def authorize(self):
        cfg = read_json(ROOT / "config.json")
        if (
            cfg["live_enabled"] is not False
            or cfg["approved_spending_usd"] != "0"
            or sha((ROOT / "config.json").read_bytes()) != CONFIG_HASH
        ):
            raise PermissionError("Benchmark settings changed")
        # Deliberately provides no benchmark live_enabled or approved_spending_usd.
        # This does not authorize benchmark runner dispatch.
        return {"scope": "connectivity-only", "ceiling_usd": "0.50"}

    def __call__(self, body):
        model = body.get("model")
        if model not in MODELS or body != body_for(model) or model in self.attempted:
            raise PermissionError("Only one literal connectivity request per approved model")
        self.authorize()
        self.attempted.add(model)  # Consume before any network operation; no retry.
        return super().__call__(body)


def validate_response(response, model):
    def require(ok, label):
        if not ok:
            raise ValueError(label)

    require(
        response.get("http_status") == 200 and "error" not in response, "http_or_provider_error"
    )
    require(response.get("provider") == "OpenAI", "provider_identity")
    pattern = re.escape(model) + r"(?:-\d{4}-\d{2}-\d{2})?"
    require(
        isinstance(response.get("model"), str) and re.fullmatch(pattern, response["model"]),
        "served_model_identity",
    )
    metadata = response.get("openrouter_metadata") or {}
    require(
        metadata.get("requested") == model and metadata.get("attempt") == 1,
        "route_request_or_attempt",
    )
    require(metadata.get("is_byok") is False, "byok_not_allowed")
    selected = [
        r for r in metadata.get("endpoints", {}).get("available", []) if r.get("selected") is True
    ]
    require(
        len(selected) == 1 and selected[0].get("provider") == "OpenAI", "selected_provider_identity"
    )
    require(
        isinstance(selected[0].get("model"), str)
        and (
            re.fullmatch(pattern, selected[0]["model"])
            # Exact OpenRouter catalogue identity; not a general date-format relaxation.
            or model == "openai/gpt-5.2"
            and selected[0]["model"] == "openai/gpt-5.2-20251211"
        ),
        "selected_model_identity",
    )
    require(response.get("service_tier") in (None, "default"), "service_tier")
    choices = response.get("choices", [])
    require(len(choices) == 1, "choice_count")
    choice = choices[0]
    require(choice.get("finish_reason") == "stop", "finish_reason")
    content = choice.get("message", {}).get("content")
    require(isinstance(content, str) and content.strip() == "CONNECTIVITY_OK", "literal_response")
    usage = response["usage"]
    require(usage.get("is_byok") is False, "usage_byok")
    require(
        type(usage.get("total_tokens")) is int
        and usage["total_tokens"] == usage["prompt_tokens"] + usage["completion_tokens"],
        "total_usage",
    )
    require(
        not usage.get("server_tool_use_details") and not usage.get("deferred_tools_details"),
        "extra_service_usage",
    )
    return {
        "status": "passed",
        "provider": response["provider"],
        "requested_model": model,
        "served_model": response["model"],
        "selected_endpoint_model": selected[0]["model"],
        "service_tier": response.get("service_tier"),
        "finish_reason": choice["finish_reason"],
        "native_finish_reason": choice.get("native_finish_reason"),
        "usage": usage,
        "parameter_compatibility": "Request accepted with require_parameters=true; application and seed determinism are not independently proven by one request.",
    }


def execute(transport, key, directory, *, ledger=None):
    ledger = (
        ledger
        if ledger is not None
        else Ledger(
            Limits(run_usd="0.16", campaign_usd="0.50", requests=1, tokens=10000, seconds=90)
        )
    )
    report = {
        "scope": "connectivity-only",
        "authorized_ceiling_usd": "0.50",
        "started_utc": datetime.now(UTC).isoformat(),
        "models": [],
        "benchmark_execution_enabled": False,
        "automatic_retries": False,
        "remaining_account_balance": None,
        "source_hashes": {
            name: sha((ROOT / name).read_bytes())
            for name in ("connectivity.py", "provider_transport.py", "accounting.py", "config.json")
        },
    }

    def safe_write(path, value):
        encoded = json.dumps(value, ensure_ascii=False)
        if key in encoded or re.search(
            r"(?i)sk-or-v1-[A-Za-z0-9]{16,}|Bearer\s+[A-Za-z0-9._-]{16,}", encoded
        ):
            raise PermissionError("Secret-like response rejected before persistence")
        write_json(path, value)

    try:
        for model in MODELS:
            transport.authorize()
            run_id = "connectivity-" + model.split("/")[1]
            body = body_for(model)
            ledger.start(run_id)
            # Literal input is tiny; 4096 is conservative framing/token headroom.
            ticket = ledger.admit(run_id, model, 4096, 1024, estimated_input=4096)
            item = {
                "requested_model": model,
                "request": body,
                "ticket": ticket,
                "status": "admitted",
            }
            report["models"].append(item)
            safe_write(directory / "report.json", report)
            safe_write(directory / "ledger.json", ledger.snapshot())
            try:
                response = transport(body)
                safe_write(directory / (run_id + "-response.json"), response)
                item["http_status"] = response.get("http_status")
                if "usage" not in response:
                    error = response.get("error") or {}
                    item["provider_error"] = {
                        k: error[k] for k in ("code", "message") if k in error
                    }
                ledger.reconcile(ticket, response)
                item.update(validate_response(response, model))
            except BaseException:
                if ledger.tickets[ticket]["state"] != "reconciled":
                    ledger.unknown(ticket, "connectivity_failure_unresolved_usage")
                item["status"] = "stopped"
                raise
        report["status"] = "completed"
    except BaseException as exc:
        report["status"] = "stopped"
        report["failure_type"] = type(exc).__name__
        # Only local validation labels are safe, never arbitrary transport exception text.
        if type(exc) is ValueError and str(exc) in {
            "http_or_provider_error",
            "provider_identity",
            "served_model_identity",
            "route_request_or_attempt",
            "byok_not_allowed",
            "selected_provider_identity",
            "selected_model_identity",
            "service_tier",
            "choice_count",
            "finish_reason",
            "literal_response",
            "usage_byok",
            "total_usage",
            "extra_service_usage",
        }:
            report["failure_check"] = str(exc)
    finally:
        report["ledger"] = ledger.snapshot()
        report["reported_spend_usd"] = str(
            sum((r["spent"] for r in ledger.tickets.values()), Decimal(0))
        )
        report["unresolved_exposure_usd"] = str(
            ledger.exposure() - sum((r["spent"] for r in ledger.tickets.values()), Decimal(0))
        )
        report["ended_utc"] = datetime.now(UTC).isoformat()
        safe_write(directory / "report.json", report)
        safe_write(directory / "ledger.json", ledger.snapshot())
    return report


def main():
    FOLDER.mkdir(parents=True, exist_ok=True)
    key = ""
    transport = None
    status = {
        "status": "preparing",
        "credential_received": False,
        "credential_source": "local_hidden_console",
        "secret_written_to_disk": False,
    }
    try:
        if not sys.stdin.isatty():
            raise RuntimeError("Local interactive console required")
        with (FOLDER / "entry.lock").open("x", encoding="utf-8") as stream:
            stream.write("One connectivity session only; no automatic replay.")
        ConnectivityHTTP(lambda: "").authorize()
        status["status"] = "waiting_for_hidden_entry"
        write_json(FOLDER / "handoff.json", status)
        print("RootCheck connectivity ONLY: GPT-5, GPT-5-mini, GPT-5.2; at most USD 0.50.")
        print("No benchmarks, retries, substitutions or fallbacks. Key stays in host memory.")
        warnings.simplefilter("error", getpass.GetPassWarning)
        key = getpass.getpass("OpenRouter API key (hidden; Enter submits): ")
        validate_entry(key)
        status.update(status="executing_connectivity", credential_received=True)
        write_json(FOLDER / "handoff.json", status)
        transport = ConnectivityHTTP(lambda: key)
        report = execute(transport, key, FOLDER)
        status["status"] = report["status"]
        print("Connectivity session finished. Safe evidence is ready for review.")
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
