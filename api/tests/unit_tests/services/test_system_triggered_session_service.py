from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.agent_sdk.application.session_runtime.contracts import RuntimeRole
from models.account import AccountStatus, TenantAccountRole
from services.system_triggered_session_service import (
    TriggerContext,
    TriggerRunResult,
    _resolve_tenant_owner,
    _system_runtime_request,
)


def _account(status: AccountStatus = AccountStatus.ACTIVE):
    return SimpleNamespace(id="account-1", status=status)


def _app() -> SimpleNamespace:
    return SimpleNamespace(id="app-1", tenant_id="tenant-1")


def _join(role: TenantAccountRole) -> SimpleNamespace:
    return SimpleNamespace(role=role, account_id="account-1", tenant_id="tenant-1")


class TestTriggerContext:
    def test_trigger_context_defaults_new_session(self):
        ctx = TriggerContext(trigger_type="schedule", text="", metadata={}, timeout=60.0)
        assert ctx.session_id is None

    def test_trigger_context_can_reuse_session(self):
        ctx = TriggerContext(
            trigger_type="schedule", text="hello", metadata={}, session_id="session-9", timeout=60.0
        )
        assert ctx.session_id == "session-9"
        assert ctx.text == "hello"


class TestTriggerRunResult:
    def test_run_result_required_fields(self):
        result = TriggerRunResult(
            session_id="session-1", run_id="run-1", status="succeeded", answer="ok", elapsed_time=1.5
        )
        assert result.session_id == "session-1"
        assert result.run_id == "run-1"
        assert result.error is None


class TestSystemRuntimeRequest:
    def test_constructs_account_principal_published(self):
        request = _system_runtime_request(_app(), _account())

        assert request.role == RuntimeRole.PUBLISHED
        assert request.principal.actor_type == "account"
        assert request.principal.actor_id == "account-1"
        assert request.principal.authenticated_app_id == "app-1"
        assert request.principal.tenant_id == "tenant-1"

    @pytest.mark.parametrize(
        "status",
        [AccountStatus.PENDING, AccountStatus.UNINITIALIZED, AccountStatus.BANNED, AccountStatus.CLOSED],
    )
    def test_non_active_account_raises_principal_unavailable(self, status):
        from services.agent_service_api_service import AgentServiceRunError

        with pytest.raises(AgentServiceRunError) as exc_info:
            _system_runtime_request(_app(), _account(status))
        assert exc_info.value.code == "principal_unavailable"


class TestResolveTenantOwner:
    def test_resolves_owner_from_tenant_account_join(self):
        session = Mock()
        join = _join(TenantAccountRole.OWNER)
        session.scalar.return_value = join
        account = SimpleNamespace(id="owner-1", status=AccountStatus.ACTIVE)

        session.get.return_value = account

        # _resolve_tenant_owner 返回 owner account，此处用 get 模拟二次取 account
        result = _resolve_tenant_owner(session, "tenant-1")

        assert result.id == "owner-1"

    def test_no_owner_raises_principal_unavailable(self):
        from services.agent_service_api_service import AgentServiceRunError

        session = Mock()
        session.scalar.return_value = None

        with pytest.raises(AgentServiceRunError) as exc_info:
            _resolve_tenant_owner(session, "tenant-1")
        assert exc_info.value.code == "principal_unavailable"

    def test_owner_account_missing_raises_principal_unavailable(self):
        from services.agent_service_api_service import AgentServiceRunError

        session = Mock()
        session.scalar.return_value = _join(TenantAccountRole.OWNER)
        session.get.return_value = None  # account 不存在

        with pytest.raises(AgentServiceRunError) as exc_info:
            _resolve_tenant_owner(session, "tenant-1")
        assert exc_info.value.code == "principal_unavailable"