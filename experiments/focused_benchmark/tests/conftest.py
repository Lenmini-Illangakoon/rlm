"""Shared fixtures. The closed configuration keeps closed-gate checks after Stage 1 approval."""

import pytest

from experiments.focused_benchmark.common import config


@pytest.fixture
def closed_config(monkeypatch):
    from experiments.focused_benchmark import provider_transport

    closed = {**config(), "live_enabled": False, "approved_spending_usd": "0"}
    monkeypatch.setattr(provider_transport, "config", lambda: closed)
    return closed
