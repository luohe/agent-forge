from __future__ import annotations

import asyncio

import pytest

from core.agent_model_gateway.contracts import ContentSafetyStage
from core.agent_model_gateway.guardrails import AllowAllContentSafety


@pytest.mark.parametrize("stage", list(ContentSafetyStage))
def test_allow_all_guardrail_preserves_content(stage: ContentSafetyStage) -> None:
    guardrail = AllowAllContentSafety()

    decision = asyncio.run(guardrail.evaluate(stage=stage, content="hello", context={"app_id": "app-1"}))

    assert decision.action == "allow"
    assert decision.content == "hello"
    assert decision.reason is None
    assert decision.rule_id is None
    assert decision.audit_id is None
