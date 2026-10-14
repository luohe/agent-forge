from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.agent_sdk.application.session_runtime.contracts import RuntimePrincipal, RuntimeRequest, RuntimeRole
from core.agent_sdk.application.session_runtime.errors import (
    AgentNotPublished,
    RuntimeTargetNotFound,
)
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
    # No shared draft yet: preview falls back to the active snapshot.
    agent = SimpleNamespace(id="agent-a", app_id="app-a", active_config_snapshot_id="snapshot-a")
    app = SimpleNamespace(id="app-a")
    snapshot = SimpleNamespace(
        id="snapshot-a",
        tenant_id="tenant-a",
        agent_id="agent-a",
        version=7,
        config_snapshot={"model": {"name": "claude"}},
        config_snapshot_dict={"model": {"name": "claude"}},
    )
    session = Mock()
    session.scalar.return_value = None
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


def test_preview_resolves_shared_draft_as_config_identity() -> None:
    agent = SimpleNamespace(id="agent-a", app_id="app-a", active_config_snapshot_id="snapshot-a")
    app = SimpleNamespace(id="app-a")
    draft = SimpleNamespace(
        id="draft-a",
        tenant_id="tenant-a",
        agent_id="agent-a",
        config_snapshot={"model": {"name": "claude"}},
        config_snapshot_dict={"prompt": {"system": "draft"}},
    )
    session = Mock()
    session.scalar.return_value = draft
    resolver = RoleAwareRuntimeResolver(
        session_factory=lambda: _SessionContext(session),
        resolve_preview=lambda **_: (agent, app),
        resolve_published=Mock(),
    )

    identity = resolver.resolve(_preview_request())

    assert identity.config_identity.source_kind == "draft"
    assert identity.config_identity.source_id == "draft-a"
    assert identity.config_identity.transitional is True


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


def test_published_uses_authenticated_app_id_and_resolves_frozen_snapshot() -> None:
    # A published agent (active_config_is_published=True + active snapshot) resolves
    # to a frozen, non-transitional ConfigIdentity keyed by the current snapshot.
    agent = SimpleNamespace(
        id="agent-a",
        app_id="app-a",
        active_config_has_model=True,
        active_config_is_published=False,
        active_config_snapshot_id="snapshot-a",
    )
    snapshot = SimpleNamespace(
        id="snapshot-a",
        tenant_id="tenant-a",
        agent_id="agent-a",
        version=3,
        config_snapshot=SimpleNamespace(),
        config_snapshot_dict={"model": {"name": "claude"}},
    )
    session = Mock()
    session.get.return_value = snapshot
    published = Mock(return_value=agent)
    resolver = RoleAwareRuntimeResolver(
        session_factory=lambda: _SessionContext(session),
        resolve_preview=Mock(),
        resolve_published=published,
    )

    identity = resolver.resolve(_published_request())

    assert published.call_args.kwargs["tenant_id"] == "tenant-a"
    assert published.call_args.kwargs["app_id"] == "app-a"
    assert identity.tenant_id == "tenant-a"
    assert identity.app_id == "app-a"
    assert identity.agent_id == "agent-a"
    assert identity.config_identity.role is RuntimeRole.PUBLISHED
    assert identity.config_identity.source_kind == "frozen_snapshot"
    assert identity.config_identity.source_id == "snapshot-a"
    assert identity.config_identity.version == "3"
    assert identity.config_identity.transitional is False
    assert identity.config_identity.fingerprint


def test_published_fingerprint_matches_shared_config_fingerprint() -> None:
    # published must fingerprint with the SAME shared function as preview/C6, so a
    # drift check compares like for like across the roles.
    from core.agent_sdk.application.session_runtime.config_fingerprint import config_fingerprint

    config = {"model": {"name": "claude"}, "prompt": {"system": "hi"}}
    agent = SimpleNamespace(
        id="agent-a",
        app_id="app-a",
        active_config_has_model=True,
        active_config_is_published=True,
        active_config_snapshot_id="snapshot-a",
    )
    snapshot = SimpleNamespace(
        id="snapshot-a",
        tenant_id="tenant-a",
        agent_id="agent-a",
        version=3,
        config_snapshot=config,
        config_snapshot_dict=config,
    )
    session = Mock()
    session.get.return_value = snapshot
    resolver = RoleAwareRuntimeResolver(
        session_factory=lambda: _SessionContext(session),
        resolve_preview=Mock(),
        resolve_published=Mock(return_value=agent),
    )

    identity = resolver.resolve(_published_request())

    assert identity.config_identity.fingerprint == config_fingerprint(config)


def test_published_unpublished_agent_fails_closed() -> None:
    # Never published: no runnable snapshot. The dirty flag is not the gate.
    agent = SimpleNamespace(
        id="agent-a",
        app_id="app-a",
        active_config_has_model=False,
        active_config_is_published=False,
        active_config_snapshot_id="snapshot-a",
    )
    session = Mock()
    resolver = RoleAwareRuntimeResolver(
        session_factory=lambda: _SessionContext(session),
        resolve_preview=Mock(),
        resolve_published=Mock(return_value=agent),
    )

    with pytest.raises(AgentNotPublished):
        resolver.resolve(_published_request())

    session.get.assert_not_called()


def test_published_agent_without_snapshot_id_fails_closed() -> None:
    agent = SimpleNamespace(
        id="agent-a",
        app_id="app-a",
        active_config_is_published=True,
        active_config_snapshot_id=None,
    )
    session = Mock()
    resolver = RoleAwareRuntimeResolver(
        session_factory=lambda: _SessionContext(session),
        resolve_preview=Mock(),
        resolve_published=Mock(return_value=agent),
    )

    with pytest.raises(AgentNotPublished):
        resolver.resolve(_published_request())

    session.get.assert_not_called()


def test_published_unknown_app_fails_closed_without_leaking_existence() -> None:
    # An unknown/unauthorized app resolves to no agent → fail closed. The snapshot
    # lookup must never run, so existence is not probed.
    session = Mock()
    resolver = RoleAwareRuntimeResolver(
        session_factory=lambda: _SessionContext(session),
        resolve_preview=Mock(),
        resolve_published=Mock(return_value=None),
    )

    with pytest.raises(RuntimeTargetNotFound):
        resolver.resolve(_published_request())

    session.get.assert_not_called()


def test_published_snapshot_tenant_mismatch_fails_closed() -> None:
    # A snapshot row whose tenant/agent does not match the resolved owner chain is
    # a data-integrity fault: fail closed rather than serve a cross-tenant config.
    agent = SimpleNamespace(
        id="agent-a",
        app_id="app-a",
        active_config_has_model=True,
        active_config_is_published=True,
        active_config_snapshot_id="snapshot-a",
    )
    snapshot = SimpleNamespace(
        id="snapshot-a",
        tenant_id="tenant-b",  # different tenant
        agent_id="agent-a",
        version=3,
        config_snapshot_dict={"model": {"name": "claude"}},
    )
    session = Mock()
    session.get.return_value = snapshot
    resolver = RoleAwareRuntimeResolver(
        session_factory=lambda: _SessionContext(session),
        resolve_preview=Mock(),
        resolve_published=Mock(return_value=agent),
    )

    with pytest.raises(RuntimeTargetNotFound):
        resolver.resolve(_published_request())


class _SessionContext:
    def __init__(self, session: Mock) -> None:
        self._session = session

    def __enter__(self) -> Mock:
        return self._session

    def __exit__(self, *_args) -> None:
        return None
