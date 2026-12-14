"""Deterministic digests for JSON specs, input dependencies and provider requests."""

import hashlib
import json


def content_hash(value: object) -> str:
    canonical = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def input_hash(
    recipe_version_hash: str,
    row_inputs: dict,
    upstream_hashes: dict[str, str],
    model_id: str | None,
    params: dict | None = None,
) -> str:
    """Callers supply only the fields and named dependencies read by this recipe."""
    return content_hash(
        {
            "recipe": recipe_version_hash,
            "inputs": row_inputs,
            "upstream": upstream_hashes,
            "model": model_id,
            **({"params": params} if params else {}),
        }
    )


def request_hash(provider: str, endpoint: str, normalized_params: dict) -> str:
    return content_hash([provider, endpoint, normalized_params])
