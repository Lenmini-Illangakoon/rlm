"""Offline verification guard. OS isolation remains a separate requirement."""

import sys
from pathlib import Path


def install() -> None:
    import dotenv

    dotenv.load_dotenv = lambda *args, **kwargs: False

    def audit(event, args):
        if event in {"socket.connect", "socket.bind"}:
            address = args[1]
            if not isinstance(address, tuple) or address[0] != "127.0.0.1":
                raise PermissionError("Offline verification: external networking denied")
        if event == "socket.getaddrinfo" and args[0] not in {"127.0.0.1", None}:
            raise PermissionError("Offline verification: external DNS denied")
        if event == "open" and isinstance(args[0], (str, bytes)):
            name = str(args[0]).replace("\\", "/").lower()
            base = Path(name).name
            if (
                base == ".env"
                or base.startswith(".env.")
                or any(p in name for p in ("/.aws/", "/.ssh/", "/.codex/auth", "/credentials"))
            ):
                raise PermissionError("Offline verification: credential-file discovery denied")

    sys.addaudithook(audit)
