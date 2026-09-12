"""Redis-backed takeover registry for HITL approval authority (决策 4).

The takeover holder of a session is the principal that most recently sent a
message on it; only that principal may answer the session's interactions or
issue runtime control (set model / permission mode). This is an
activity-follows gate — "谁在跟 Agent 对话,谁审批" — NOT user-level session
isolation: any principal able to send to the session can take it over (the
Published 已知边界 recorded in the ADR).

State is volatile and shared across control-plane processes, so it lives in
Redis with a TTL rather than a PG table (no migration, reversible). The Console
API is a gevent sync stack (G-5), so this uses the injected SYNC redis client,
unlike the async ``RedisRuntimeState``. Reads degrade to "not holder" on Redis
failure so a backend blip surfaces as "authority transferred" (safe-closed),
never as a false grant.
"""

from __future__ import annotations

import logging

from redis.exceptions import RedisError

from core.agent_sdk.application.session_runtime.contracts import ResolvedRuntimeIdentity, RuntimePrincipal
from extensions.redis_names import serialize_redis_name

logger = logging.getLogger(__name__)

# A takeover holder ages out after this long with no send, so an abandoned
# session does not pin authority forever; the next sender re-establishes it. A
# HITL answer normally follows its send within this window.
TAKEOVER_TTL_SECONDS = 3600


def _principal_token(principal: RuntimePrincipal) -> str:
    """An opaque, comparison-only holder token (actor kind + id).

    Not a display name and not the raw tenant chain — just enough to compare
    "is this the same participant" and to echo as ``takeover_principal`` for the
    front-end's own is-me check.
    """
    return f"{principal.actor_type}:{principal.actor_id}"


class RedisTakeoverRegistry:
    """Tracks and checks the current takeover holder per (app, role, session)."""

    def __init__(self, redis) -> None:
        self._redis = redis

    def _key(self, identity: ResolvedRuntimeIdentity, session_id: str) -> str:
        # Scope the key by the full runtime identity so two roles / apps that
        # happen to share a session id can never read each other's holder.
        role = identity.config_identity.role
        raw = f"agent_takeover:{identity.tenant_id}:{identity.app_id}:{role}:{session_id}"
        return serialize_redis_name(raw)

    def record(self, identity: ResolvedRuntimeIdentity, principal: RuntimePrincipal, session_id: str) -> None:
        try:
            self._redis.set(self._key(identity, session_id), _principal_token(principal), ex=TAKEOVER_TTL_SECONDS)
        except RedisError:
            # A failed record must not fail the send it rides behind; the holder
            # simply is not updated (the previous holder, or none, stands).
            logger.warning("takeover record failed for session %s", session_id, exc_info=True)

    def is_holder(self, identity: ResolvedRuntimeIdentity, principal: RuntimePrincipal, session_id: str) -> bool:
        try:
            current = self._redis.get(self._key(identity, session_id))
        except RedisError:
            logger.warning("takeover read failed for session %s", session_id, exc_info=True)
            return False
        if current is None:
            return False
        if isinstance(current, bytes):
            current = current.decode("utf-8", errors="ignore")
        return current == _principal_token(principal)
