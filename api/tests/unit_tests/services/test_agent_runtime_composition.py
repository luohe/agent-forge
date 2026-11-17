"""Composition wiring: the system-triggered session service shares the console
first-message Catalog projection (trigger-session-catalog-visibility Phase 1)."""

from __future__ import annotations

from unittest.mock import Mock, patch

from services.agent_runtime_composition import build_system_triggered_session_service


def test_trigger_service_runtime_facade_carries_session_gate() -> None:
    facade = Mock(name="runtime_facade")
    gate = Mock(name="session_lifecycle_gate")
    with (
        patch(
            "services.agent_runtime_composition.build_agent_session_runtime_facade",
            return_value=facade,
        ) as facade_builder,
        patch(
            "services.agent_session_management_composition.build_session_lifecycle_gate",
            return_value=gate,
        ),
        patch("services.system_triggered_session_service.SystemTriggeredSessionService") as service_cls,
    ):
        service = build_system_triggered_session_service()

    facade_builder.assert_called_once_with(session_gate=gate)
    service_cls.assert_called_once()
    assert service is service_cls.return_value
    assert service_cls.call_args.kwargs["facade"] is facade
