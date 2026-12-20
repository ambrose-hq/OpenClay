"""Credentials are bound to both their workspace and destination."""

import json
import logging

import httpx
from cryptography.fernet import InvalidToken

from shared.credentials import CredentialError, cipher


def safe_request_log(record):
    # httpx logs the whole outbound URL at INFO. Slack URLs include the secret.
    return not any(
        isinstance(arg, httpx.URL) and arg.host == "hooks.slack.com"
        for arg in record.args or ()
    )


logging.getLogger("httpx").addFilter(safe_request_log)


def encrypt(wid, provider, secret):
    return cipher().encrypt(json.dumps([wid, provider, secret]).encode())


def decrypt(row):
    try:
        wid, provider, secret = json.loads(cipher().decrypt(row.ciphertext))
        if (wid, provider) != (row.workspace_id, row.provider):
            raise InvalidToken
        return secret
    except (ValueError, InvalidToken, TypeError):
        raise CredentialError("Unable to read integration credential") from None
