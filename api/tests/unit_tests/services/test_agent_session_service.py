"""Controller-facing AgentSessionService tests (scope + forwarding + detail)."""

from __future__ import annotations

from unittest.mock import Mock

from core.agent_sdk.application.session_management.contracts import (
    AgentSessionStatus,
    GroupFilter,
    SessionScope,
)
from core.agent_sdk.application.session_management.errors import SessionNotFound
from core.agent_sdk.application.session_runtime.contracts import (
    ConfigIdentity,
    ResolvedRuntimeIdentity,
    RuntimePrincipal,
    RuntimeRequest,
    RuntimeRole,
    SessionDetail,
)
from core.agent_sdk.application.session_runtime.errors import SessionRuntimeError
from services.agent_session_service import AgentSessionService


def _identity() -> ResolvedRuntimeIdentity:
    return ResolvedRuntimeIdentity(
        tenant_id="t",
        app_id="app-a",
        agent_id="agent-a",
        config_identity=ConfigIdentity(
            role=RuntimeRole.PREVIEW, source_kind="draft", source_id="", version="", fingerprint="f"
        ),
    )


def _scope() -> SessionScope:
    return SessionScope(tenant_id="t", app_id="app-a", runtime_role=RuntimeRole.PREVIEW)


def _request() -> RuntimeRequest:
    return RuntimeRequest(
        principal=RuntimePrincipal(tenant_id="t", actor_type="account", actor_id="a"),
        role=RuntimeRole.PREVIEW,
        requested_agent_id="agent-a",
    )


def _service():
    management = Mock()
    runtime = Mock()
    runtime.resolve_identity.return_value = _identity()
    return AgentSessionService(management=management, runtime=runtime), management, runtime


def test_scope_for_derives_from_identity() -> None:
    service, _, _ = _service()
    assert service.scope_for(_request()) == _scope()


def test_get_detail_draft_returns_none_session() -> None:
    service, management, runtime = _service()
    management.get_session.side_effect = SessionNotFound()
    runtime.get_session.return_value = SessionDetail(
        session_id="s",
        instance_status="ready",
        messages=[{"role": "user", "content": "hi"}],
        config_identity=_identity().config_identity,
    )

    detail = service.get_detail(_request(), "s")

    assert detail["session"] is None
    assert detail["messages"] == [{"role": "user", "content": "hi"}]


def test_get_detail_runtime_error_returns_empty_messages() -> None:
    service, management, runtime = _service()
    management.get_session.side_effect = SessionNotFound()
    runtime.get_session.side_effect = SessionRuntimeError("boom")

    detail = service.get_detail(_request(), "s")

    assert detail["session"] is None
    assert detail["messages"] == []


def test_list_catalog_forwards_scope_and_defaults() -> None:
    service, management, _ = _service()
    page = Mock()
    management.list_sessions.return_value = page

    assert service.list_catalog(_request()) is page

    args, kwargs = management.list_sessions.call_args
    assert args[0] == _scope()
    assert kwargs["status"] == AgentSessionStatus.ACTIVE
    assert kwargs["group_filter"] == GroupFilter.ALL


def test_delete_session_forwards_principal_and_revision() -> None:
    service, management, _ = _service()

    service.delete_session(_request(), "s", 3)

    management.delete_session.assert_called_once_with(_scope(), "s", 3, _request().principal)


def test_send_forwards_group_and_agent() -> None:
    service, _, runtime = _service()
    runtime_input = Mock()

    service.send(_request(), "s", runtime_input, group_id="g-1", agent_id="agent-a")

    runtime.send.assert_called_once_with(_request(), "s", runtime_input, group_id="g-1", agent_id="agent-a")
