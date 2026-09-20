"""Resolve the current model from the trusted physical runtime identity."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.agent_sdk.application.session_runtime.config_fingerprint import config_fingerprint
from core.agent_sdk.application.session_runtime.contracts import RuntimeRole
from core.agent_sdk.node.model_proxy.contracts import RuntimeModel, RuntimePhysicalIdentity
from core.agent_sdk.node.model_proxy.errors import RuntimeModelUnavailableError
from core.agent_sdk.node.model_proxy.provider_capabilities import canonical_plugin_id, canonical_provider
from models.agent import APP_BACKED_AGENT_SOURCES, Agent, AgentConfigSnapshot, AgentScope, AgentStatus
from models.agent_app_instance import AgentAppInstance, AppInstanceStatus, Node, NodeStatus
from models.enums import AppStatus
from models.model import App, AppMode

_SERVICEABLE = (AppInstanceStatus.READY, AppInstanceStatus.RUNNING)


class CurrentRuntimeModelResolver:
    """Perform one bounded SQL JOIN and rebuild all model authority from storage."""

    def __init__(
        self,
        *,
        session_factory: Callable[[], AbstractContextManager[Session]],
        max_concurrency: int = 16,
        fingerprint: Callable[[dict[str, Any]], str] = config_fingerprint,
    ) -> None:
        self._session_factory = session_factory
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._fingerprint = fingerprint

    async def resolve(self, identity: RuntimePhysicalIdentity) -> RuntimeModel:
        async with self._semaphore:
            return await asyncio.to_thread(self._resolve_sync, identity)

    def _resolve_sync(self, identity: RuntimePhysicalIdentity) -> RuntimeModel:
        conditions = (
            AgentAppInstance.id == identity.instance_id,
            AgentAppInstance.app_id == identity.app_id,
            AgentAppInstance.node_id == identity.node_id,
            AgentAppInstance.runtime_role == identity.runtime_role.value,
            AgentAppInstance.generation == identity.generation,
            AgentAppInstance.status.in_(_SERVICEABLE),
            Node.node_id == AgentAppInstance.node_id,
            Node.status == NodeStatus.ONLINE,
            App.id == AgentAppInstance.app_id,
            App.tenant_id == AgentAppInstance.tenant_id,
            App.mode == AppMode.AGENT,
            App.status == AppStatus.NORMAL,
            Agent.app_id == App.id,
            Agent.tenant_id == App.tenant_id,
            Agent.scope == AgentScope.ROSTER,
            Agent.source.in_(APP_BACKED_AGENT_SOURCES),
            Agent.status == AgentStatus.ACTIVE,
            Agent.active_config_has_model.is_(True),
            AgentConfigSnapshot.id == Agent.active_config_snapshot_id,
            AgentConfigSnapshot.tenant_id == Agent.tenant_id,
            AgentConfigSnapshot.agent_id == Agent.id,
        )
        statement = (
            select(AgentAppInstance, Agent, AgentConfigSnapshot)
            .join(Node, Node.node_id == AgentAppInstance.node_id)
            .join(App, App.id == AgentAppInstance.app_id)
            .join(Agent, (Agent.app_id == App.id) & (Agent.tenant_id == App.tenant_id))
            .join(AgentConfigSnapshot, AgentConfigSnapshot.id == Agent.active_config_snapshot_id)
            .where(*conditions)
        )
        if identity.runtime_role is RuntimeRole.PUBLISHED:
            statement = statement.where(Agent.active_config_is_published.is_(True))

        with self._session_factory() as session:
            row = session.execute(statement).one_or_none()
            if row is None:
                raise RuntimeModelUnavailableError("runtime owner chain is not current")
            instance, agent, snapshot = row
            fingerprint = self._fingerprint(snapshot.config_snapshot_dict)
            if (
                instance.applied_config_source_kind != "active_snapshot"
                or instance.applied_config_source_id != snapshot.id
                or instance.applied_config_fingerprint != fingerprint
            ):
                raise RuntimeModelUnavailableError("runtime configuration is stale")
            model = snapshot.config_snapshot.model
            ref = model.credential_ref if model is not None else None
            if model is None or ref is None or not ref.id or not ref.type:
                raise RuntimeModelUnavailableError("active snapshot has no explicit credential_ref")
            provider = canonical_provider(ref.provider or model.model_provider)
            if provider != canonical_provider(model.model_provider):
                raise RuntimeModelUnavailableError("credential_ref provider does not match model provider")
            try:
                plugin_id = canonical_plugin_id(provider)
            except ValueError as error:
                raise RuntimeModelUnavailableError("active snapshot has an invalid canonical provider") from error
            return RuntimeModel(
                tenant_id=instance.tenant_id,
                app_id=instance.app_id,
                agent_id=agent.id,
                runtime_role=RuntimeRole(instance.runtime_role),
                instance_id=instance.id,
                generation=instance.generation,
                snapshot_id=snapshot.id,
                snapshot_fingerprint=fingerprint,
                provider=provider,
                model=model.model.strip(),
                credential_type=ref.type.strip(),
                credential_ref=ref.id.strip(),
                plugin_id=plugin_id,
            )
