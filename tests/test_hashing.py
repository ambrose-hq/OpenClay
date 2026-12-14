import hashlib

import pytest

from shared.hashing import content_hash, input_hash, request_hash


def test_canonical_json():
    expected = hashlib.sha256(b'{"a":{"x":2,"y":1},"b":3}').hexdigest()
    assert content_hash({"b": 3, "a": {"y": 1, "x": 2}}) == expected
    assert request_hash("p", "/", {"a": 1, "b": 2}) == request_hash(
        "p", "/", {"b": 2, "a": 1}
    )
    with pytest.raises(ValueError):
        content_hash(float("nan"))


@pytest.mark.parametrize(
    "change",
    [
        {"recipe_version_hash": "v2"},
        {"row_inputs": {"domain": "other.org", "country": "US"}},
        {"upstream_hashes": {"size": "b"}},
        {"model_id": "other"},
    ],
)
def test_input_hash_tracks_each_dependency(change):
    args = {
        "recipe_version_hash": "v1",
        "row_inputs": {"country": "US", "domain": "a.org"},
        "upstream_hashes": {"size": "a"},
        "model_id": "m",
    }
    digest = input_hash(**args)
    assert digest == input_hash(
        "v1", {"domain": "a.org", "country": "US"}, {"size": "a"}, "m"
    )
    assert digest != input_hash(**(args | change))


def test_column_params_affect_hash():
    assert input_hash("v", {}, {}, None, {"limit": 1}) != input_hash(
        "v", {}, {}, None, {"limit": 2}
    )
