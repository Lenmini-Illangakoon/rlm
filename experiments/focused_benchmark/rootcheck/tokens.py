"""Counts the tokens of the complete feedback message (Step 8, P0 §7 and §8).
The pinned tokenizer is loaded offline after its cache file is verified. It is never
downloaded or refreshed, and no estimate replaces it.
"""

import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import tiktoken
import tiktoken.load

from .models import CheckStatus, TokenizerSettings
from .trace_reader import InputError, TraceReader

INPUT_ID = "tokenizer"
CACHE_VARIABLE = "TIKTOKEN_CACHE_DIR"
CountTokens = Callable[[str], int]


class TokenizerUnavailableError(InputError):
    """The pinned tokenizer cannot be used, so no message can be counted or proposed."""

    status = CheckStatus.BLOCKED


def refuse_download(location: str) -> bytes:
    raise TokenizerUnavailableError(f"refused to fetch {location}")


@contextmanager
def offline(directory: Path) -> Iterator[None]:
    """Point tiktoken at the verified cache, with its download function switched off."""
    before, fetch = os.environ.get(CACHE_VARIABLE), tiktoken.load.read_file
    os.environ[CACHE_VARIABLE] = str(directory)
    tiktoken.load.read_file = refuse_download
    try:
        yield
    finally:
        tiktoken.load.read_file = fetch
        if before is None:
            del os.environ[CACHE_VARIABLE]
        else:
            os.environ[CACHE_VARIABLE] = before


def load_counter(settings: TokenizerSettings, reader: TraceReader | None = None) -> CountTokens:
    """Verify the version and the cache file, then return a function that counts tokens."""
    if tiktoken.__version__ != settings.version:
        raise TokenizerUnavailableError(
            f"{settings.package} {settings.version} is required, found {tiktoken.__version__}"
        )
    try:
        # The digest comes first, because tiktoken deletes a file that does not match.
        directory = (reader or TraceReader()).tokenizer_directory(INPUT_ID)
    except InputError as error:
        raise TokenizerUnavailableError(str(error)) from error
    if not (directory / settings.cache_file).is_file():
        raise TokenizerUnavailableError("the verified file is not the configured one")
    with offline(directory):
        encoding = tiktoken.get_encoding(settings.encoding)

    def count(text: str) -> int:
        return len(encoding.encode(text, disallowed_special=()))

    return count
