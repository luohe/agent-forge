"""Policy-owned ports for Agent Model Gateway infrastructure adapters."""

from __future__ import annotations

from typing import Protocol

from core.agent_model_gateway.contracts import (
    ContentSafetyContext,
    ContentSafetyDecision,
    ContentSafetyStage,
    RuntimeModelIdentity,
    RuntimeTokenClaims,
)


class RuntimeTokenIssuer(Protocol):
    """Issue a short-lived credential for one trusted runtime identity."""

    def issue_access_token(self, identity: RuntimeModelIdentity) -> str: ...


class RuntimeTokenVerifier(Protocol):
    """Verify and normalize a scoped runtime credential."""

    def verify_access_token(self, token: str) -> RuntimeTokenClaims: ...


class ContentSafetyPort(Protocol):
    """Evaluate content without coupling policy to a moderation vendor."""

    async def evaluate(
        self,
        *,
        stage: ContentSafetyStage,
        content: str,
        context: ContentSafetyContext,
    ) -> ContentSafetyDecision: ...
