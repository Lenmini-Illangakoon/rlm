"""Run approved offline checks. No live flag or credential loader exists."""

import contextlib
import io
import json
import os
import sys
import uuid


def main() -> int:
    from .common import LOCAL, REPO, ROOT, sha, write_json
    from .guard import install

    os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    os.environ["FOCUSED_SYNTHETIC_SECRET"] = "synthetic-not-a-real-key"
    install()
    import pytest

    directory = LOCAL / "verification" / uuid.uuid4().hex
    directory.mkdir(parents=True)
    stream = io.StringIO()
    args = [
        "-q",
        "-p",
        "no:cacheprovider",
        "--basetemp=" + str(directory / "tmp"),
        "--junitxml=" + str(directory / "tests.xml"),
        str(ROOT / "tests"),
        str(REPO / "tests/test_types.py"),
        str(REPO / "tests/test_parsing.py"),
        str(REPO / "tests/test_local_repl.py") + "::TestLocalREPLBasic",
    ]
    with contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
        code = int(pytest.main(args))
    (directory / "tests.txt").write_text(stream.getvalue(), encoding="utf-8")
    write_json(
        directory / "summary.json",
        {
            "exit_code": code,
            "test_args": args,
            "python": sys.version,
            "network": "external connections denied by audit guard",
            "dotenv": "disabled before RLM import",
            "provider": "scripted fake only",
            "config_sha256": sha((ROOT / "config.json").read_bytes()),
            "source_hashes": {
                p.relative_to(ROOT).as_posix(): sha(p.read_bytes())
                for p in ROOT.rglob("*.py")
                if ".local" not in p.parts and "__pycache__" not in p.parts
            },
        },
    )
    print(stream.getvalue())
    print(json.dumps({"verification_directory": str(directory), "exit_code": code}))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
