"""Default content-safety adapter for the no-policy gateway path."""

from core.agent_model_gateway.contracts import ContentSafetyContext, ContentSafetyDecision, ContentSafetyStage


class AllowAllContentSafety:
    """Preserve content while satisfying the replaceable safety port."""

    async def evaluate(
        self,
        *,
        stage: ContentSafetyStage,
        content: str,
        context: ContentSafetyContext,
    ) -> ContentSafetyDecision:
        del stage, context
        return ContentSafetyDecision(action="allow", content=content)
