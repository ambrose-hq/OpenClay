"""Keep credentials out of recipes, cache identities and public responses."""

import os
from pathlib import Path
from typing import Literal, get_args

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select
from sqlalchemy.orm import Session

from shared.models import ProviderKey

ModelProvider = Literal["openai", "anthropic", "adaption"]
DEFAULT_MODEL = "gpt-6-luna"
Reader = Literal["firecrawl", "zenrows"]
Provider = Literal[
    ModelProvider,
    "serper",
    "youcom",
    "pdl",
    "apollo",
    "hunter",
    "reoon",
    "fullenrich",
    Reader,
]

SEARCHERS = ("serper", "youcom")
READERS = get_args(Reader)  # Backup page readers, in the order to try them.


class CredentialError(Exception):
    why = None  # As on ProviderError.

    def __init__(self, message, why=None):
        super().__init__(message)
        self.why = why


def cipher() -> Fernet:
    try:
        return Fernet(
            os.getenv("OPENCLAY_ENCRYPTION_KEY")
            or Path(os.environ["OPENCLAY_KEY_FILE"]).read_bytes().strip()
        )
    except (KeyError, ValueError, OSError):
        raise CredentialError(
            "Set OPENCLAY_ENCRYPTION_KEY to a valid Fernet key"
        ) from None


def seal(provider: str, key: str) -> bytes:
    return cipher().encrypt(f"{provider}:{key}".encode())


def reveal(row: ProviderKey) -> str:
    try:
        provider, _, key = cipher().decrypt(row.ciphertext).decode().partition(":")
        if provider != row.provider or not key:
            raise InvalidToken
        return key
    except (InvalidToken, UnicodeError):
        raise CredentialError("Unable to decrypt stored credential") from None


def credential(db: Session, provider: str) -> ProviderKey | None:
    return db.scalar(select(ProviderKey).filter_by(provider=provider))
