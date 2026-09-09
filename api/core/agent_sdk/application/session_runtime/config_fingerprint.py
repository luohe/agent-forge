"""The one canonical config fingerprint used across the runtime boundary.

Drift-refresh compares the fingerprint an instance *applied* (written back by the
provisioning path) against the one the resolver *desires* for the current
request. Those two values are computed on independent code paths, so they must
call the same function or a one-byte divergence would make ``applied != desired``
permanently true and rebuild the container on every request.

This is inner-layer, side-effect free (no DB, no SDK, no Docker), so both the
request resolver and the provisioning task can depend on it without leaking any
outer detail inward.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any


def config_fingerprint(config: dict[str, Any]) -> str:
    """Return a stable SHA-256 over a config dict, independent of key order."""
    payload = json.dumps(config, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(payload).hexdigest()
