from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.agent_sdk.application.session_runtime.contracts import RuntimePrincipal, RuntimeRequest, RuntimeRole
from core.agent_sdk.application.session_runtime.errors import PublishedRuntimeUnsupported, RuntimeTargetNotFound
from services.agent_runtime_resolver import RoleAwareRuntimeResolver


def _preview_request() -> RuntimeRequest:
    return RuntimeRequest(
        principal=RuntimePrincipal(tenant_id="tenant-a", actor_type="account", actor_id="account-a"),
        role=RuntimeRole.PREVIEW,
        requested_agent_id="agent-a",
    )


def _published_request() -> RuntimeRequest:
    return RuntimeRequest(
        principal=RuntimePrincipal(
            tenant_id="tenant-a",
            actor_type="end_user",
            actor_id="end-user-a",
            authenticated_app_id="app-a",
        ),
        role=RuntimeRole.PUBLISHED,
    )


def test_preview_resolves_agent_id_to_canonical_app_and_transitional_snapshot() -> None:
    agent = SimpleNamespace(id="agent-a", app_id="app-a", active_config_snapshot_id="snapshot-a")
    app = SimpleNamespace(id="app-a")
    snapshot = SimpleNamespace(
        id="snapshot-a",
        tenant_id="tenant-a",
        agent_id="agent-a",
        version=7,
        config_snapshot_dict={"model": {"name": "claude"}},
    )
    session = Mock()
    session.get.return_value = snapshot
    resolver = RoleAwareRuntimeResolver(
        session_factory=lambda: _SessionContext(session),
        resolve_preview=lambda **_: (agent, app),
        resolve_published=Mock(),
    )

    identity = resolver.resolve(_preview_request())

    assert identity.tenant_id == "tenant-a"
    assert identity.agent_id == "agent-a"
    assert identity.app_id == "app-a"
    assert identity.config_identity.role is RuntimeRole.PREVIEW
    assert identity.config_identity.source_kind == "active_snapshot"
    assert identity.config_identity.source_id == "snapshot-a"
    assert identity.config_identity.version == "7"
    assert identity.config_identity.transitional is True
    assert identity.config_identity.fingerprint


def test_preview_owner_mismatch_fails_before_snapshot_lookup() -> None:
    session = Mock()
    resolver = RoleAwareRuntimeResolver(
        session_factory=lambda: _SessionContext(session),
        resolve_preview=Mock(return_value=None),
        resolve_published=Mock(),
    )

    with pytest.raises(RuntimeTargetNotFound):
        resolver.resolve(_preview_request())

    session.get.assert_not_called()


def test_published_uses_authenticated_app_id_and_fails_closed() -> None:
    published = Mock(return_value=SimpleNamespace(id="agent-a", app_id="app-a"))
    resolver = RoleAwareRuntimeResolver(
        session_factory=lambda: _SessionContext(Mock()),
        resolve_preview=Mock(),
        resolve_published=published,
    )

    with pytest.raises(PublishedRuntimeUnsupported):
        resolver.resolve(_published_request())

    published.assert_called_once()
    assert published.call_args.kwargs["tenant_id"] == "tenant-a"
    assert published.call_args.kwargs["app_id"] == "app-a"


class _SessionContext:
    def __init__(self, session: Mock) -> None:
        self._session = session

    def __enter__(self) -> Mock:
        return self._session

    def __exit__(self, *_args) -> None:
        return None
