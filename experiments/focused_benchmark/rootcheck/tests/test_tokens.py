"""The pinned tokenizer: verified first, loaded offline, never fetched or estimated (P0 §7, §8)."""

import hashlib
import json
import os
from dataclasses import replace

import pytest
import tiktoken
import tiktoken.load
from made_up_trace import POLICY

from experiments.focused_benchmark.rootcheck import tokens
from experiments.focused_benchmark.rootcheck.models import CheckStatus
from experiments.focused_benchmark.rootcheck.tokens import TokenizerUnavailableError, load_counter
from experiments.focused_benchmark.rootcheck.trace_reader import TraceReader

SETTINGS = POLICY.tokenizer


@pytest.fixture(autouse=True)
def fetches(monkeypatch):
    """Records every attempt to fetch a file. None may happen."""
    found = []

    def fetch(location):
        found.append(location)
        raise AssertionError("a download was tried")

    monkeypatch.setattr(tiktoken.load, "read_file", fetch)
    yield found
    assert found == []


def private_reader(work_dir, content, expected=None):
    """A reader whose manifest lists one made-up cache file."""
    path = f"{SETTINGS.cache_directory}/{SETTINGS.cache_file}"
    if content is not None:
        file = work_dir.joinpath(*path.split("/"))
        file.parent.mkdir(parents=True)
        file.write_bytes(content)
    digest = expected or hashlib.sha256(content or b"").hexdigest()
    entry = {"id": "tokenizer", "kind": "tokenizer", "path": path, "sha256": digest}
    manifest = work_dir / "manifest.json"
    manifest.write_text(json.dumps({"inputs": [entry]}), encoding="utf-8")
    return TraceReader(work_dir, manifest)


def test_counts_with_the_configured_encoding_and_restores_the_environment(monkeypatch):
    monkeypatch.setenv(tokens.CACHE_VARIABLE, "before")
    fetch = tiktoken.load.read_file
    count = load_counter(SETTINGS)
    assert (os.environ[tokens.CACHE_VARIABLE], tiktoken.load.read_file) == ("before", fetch)
    text = "One made-up sentence, with `code[0]` and ünïcode."
    assert count(text) == len(tiktoken.get_encoding(SETTINGS.encoding).encode(text))
    assert (count(""), count(f"{text} {text}") > count(text)) == (0, True)
    monkeypatch.delenv(tokens.CACHE_VARIABLE)
    load_counter(SETTINGS)
    assert tokens.CACHE_VARIABLE not in os.environ


def test_text_that_looks_like_a_control_token_is_counted_as_text():
    assert load_counter(SETTINGS)("<|endoftext|>") > 1


def test_a_changed_cache_file_is_blocked_and_left_alone(work_dir):
    reader = private_reader(work_dir, b"changed", expected="0" * 64)
    with pytest.raises(TokenizerUnavailableError) as error:
        load_counter(SETTINGS, reader)
    assert error.value.status is CheckStatus.BLOCKED
    file = work_dir / SETTINGS.cache_directory / SETTINGS.cache_file
    assert file.read_bytes() == b"changed"


def test_a_missing_cache_file_is_blocked(work_dir):
    with pytest.raises(TokenizerUnavailableError) as error:
        load_counter(SETTINGS, private_reader(work_dir, None))
    assert error.value.status is CheckStatus.BLOCKED


@pytest.mark.parametrize("field", ["version", "cache_file"])
def test_another_version_or_file_than_configured_is_blocked(field):
    with pytest.raises(TokenizerUnavailableError):
        load_counter(replace(SETTINGS, **{field: "0" * 40}))


def test_an_encoding_that_is_not_cached_is_refused_and_not_fetched():
    other = next(n for n in tiktoken.list_encoding_names() if n.startswith("cl"))
    with pytest.raises(TokenizerUnavailableError, match="refused to fetch"):
        load_counter(replace(SETTINGS, encoding=other))
