"""Transitional Preview ownership adapter for the shared session boundary."""

from __future__ import annotations

from uuid import uuid4

from core.agent_sdk.application.session_runtime.contracts import (
    OwnedSession,
    ResolvedRuntimeIdentity,
    RuntimePrincipal,
)


class PreviewAppScopedSessionOwnership:
    """Preserve current app-scoped Preview visibility until durable ownership lands."""

    def create(self, identity: ResolvedRuntimeIdentity, principal: RuntimePrincipal) -> OwnedSession:
        return OwnedSession(session_id=str(uuid4()))

    def require(
        self,
        identity: ResolvedRuntimeIdentity,
        principal: RuntimePrincipal,
        session_id: str,
    ) -> OwnedSession:
        return OwnedSession(session_id=session_id)

    def list(self, identity: ResolvedRuntimeIdentity, principal: RuntimePrincipal) -> list[OwnedSession]:
        return []
