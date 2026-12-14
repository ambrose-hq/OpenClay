"""Generate the local Compose key once, before starting the API."""

import os
from pathlib import Path

from cryptography.fernet import Fernet

from shared.credentials import CredentialError, cipher


def initialize():
    if not os.getenv("OPENCLAY_ENCRYPTION_KEY") and os.getenv("OPENCLAY_KEY_FILE"):
        path = Path(os.environ["OPENCLAY_KEY_FILE"])
        try:
            fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(fd, "wb") as output:
                output.write(Fernet.generate_key())
    try:
        cipher()
    except CredentialError as exc:
        raise SystemExit(str(exc)) from None


if __name__ == "__main__":
    initialize()
