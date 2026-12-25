"""Offline controls and a private scratch folder shared by every RootCheck test."""

import shutil
import sys
import tempfile
from pathlib import Path

import pytest

from experiments.focused_benchmark.rootcheck.trace_reader import BENCHMARK_DIR

OUTPUT_DIR = BENCHMARK_DIR / ".local" / "rootcheck"
NETWORK_EVENTS = {
    "socket.bind",
    "socket.connect",
    "socket.getaddrinfo",
    "socket.gethostbyname",
    "socket.sendto",
}


def block_network(event: str, args: tuple) -> None:
    if event in NETWORK_EVENTS:
        raise RuntimeError(f"network blocked: {event}")


def pytest_configure() -> None:
    sys.addaudithook(block_network)  # cannot be removed for the life of the process


@pytest.fixture
def work_dir():
    OUTPUT_DIR.mkdir(exist_ok=True)
    path = Path(tempfile.mkdtemp(prefix="test-", dir=OUTPUT_DIR))
    yield path
    shutil.rmtree(path)  # removes a link itself, never its target
