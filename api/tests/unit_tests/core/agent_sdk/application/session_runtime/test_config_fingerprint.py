"""C6 端1a: the config fingerprint is one inner-layer function.

Drift refresh compares the fingerprint an instance *applied* against the one the
resolver *desires*. Those two numbers are produced on two independent paths
(provisioning Celery task vs. request resolver), so if their algorithms ever
diverge by a byte, ``applied != desired`` becomes permanently true and the
instance rebuilds on every request. This pins them to a single shared function.
"""

from __future__ import annotations

import hashlib
import json


def test_config_fingerprint_matches_resolver_algorithm_byte_for_byte() -> None:
    from core.agent_sdk.application.session_runtime.config_fingerprint import config_fingerprint

    config = {"z": 1, "a": {"c": [3, 2, 1], "b": "föö"}, "m": None}
    expected = hashlib.sha256(
        json.dumps(config, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()

    assert config_fingerprint(config) == expected


def test_config_fingerprint_is_key_order_independent() -> None:
    from core.agent_sdk.application.session_runtime.config_fingerprint import config_fingerprint

    assert config_fingerprint({"a": 1, "b": 2}) == config_fingerprint({"b": 2, "a": 1})


def test_resolver_reuses_the_shared_inner_fingerprint() -> None:
    # The resolver must not keep its own private copy of the algorithm; the whole
    # point of C6 is one source of truth for the fingerprint.
    from core.agent_sdk.application.session_runtime import config_fingerprint as shared
    from services import agent_runtime_resolver

    assert agent_runtime_resolver._config_fingerprint is shared.config_fingerprint
