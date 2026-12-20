import re
from urllib.parse import urlsplit


def normalize_domain(value: str) -> str:
    value = value.strip()
    try:
        parts = urlsplit(value if "://" in value else "//" + value)
        if any(c in value for c in "\r\n\t"):
            raise ValueError
        if parts.scheme not in ("", "http", "https") or parts.username is not None:
            raise ValueError
        # Accessing port also validates malformed and out-of-range ports.
        _ = parts.port
        host = (
            (parts.hostname or "").encode("idna").decode().lower().removeprefix("www.")
        )
        host = host.removesuffix(".")
        labels = host.split(".")
        if (
            len(host) > 253
            or len(labels) < 2
            or labels[-1].isdigit()
            or any(
                not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                for label in labels
            )
        ):
            raise ValueError
        return host
    except ValueError:
        raise ValueError("invalid domain") from None
