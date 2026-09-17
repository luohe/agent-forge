"""Persistence adapter that reconstructs the current runtime identity."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.agent_model_gateway.contracts import RuntimeModelIdentity, RuntimeRole, RuntimeType
from core.agent_model_gateway.errors import RuntimeIdentityStale
from core.agent_sdk.application.session_runtime.config_fingerprint import config_fingerprint
from models.agent import APP_BACKED_AGENT_SOURCES, Agent, AgentConfigSnapshot, AgentScope, AgentStatus
from models.agent_app_instance import AgentAppInstance, AppInstanceStatus
from models.enums import AppStatus
from models.model import App, AppMode

_SERVICEABLE_INSTANCE_STATUSES = (AppInstanceStatus.READY, AppInstanceStatus.RUNNING, AppInstanceStatus.STOPPED)


class TrustedCurrentIdentityResolver:
    """Resolve identity exclusively from the persisted owner chain and current snapshot."""

    def __init__(
        self,
        *,
        session_factory: Callable[[], AbstractContextManager[Session]],
        logical_model_id: str,
        fingerprint: Callable[[dict[str, Any]], str] = config_fingerprint,
    ) -> None:
        self._session_factory = session_factory
        self._logical_model_id = logical_model_id
        self._fingerprint = fingerprint

    def resolve(self, token_identity: RuntimeModelIdentity) -> RuntimeModelIdentity:
        """Use token fields only as lookup constraints; rebuild every returned field from storage."""
        current_conditions = [
            AgentAppInstance.id == token_identity.instance_id,
            AgentAppInstance.tenant_id == token_identity.tenant_id,
            AgentAppInstance.app_id == token_identity.app_id,
            AgentAppInstance.runtime_role == token_identity.runtime_role.value,
            AgentAppInstance.generation == token_identity.generation,
            AgentAppInstance.status.in_(_SERVICEABLE_INSTANCE_STATUSES),
            App.id == token_identity.app_id,
            App.tenant_id == token_identity.tenant_id,
            App.mode == AppMode.AGENT,
            App.status == AppStatus.NORMAL,
            Agent.id == token_identity.agent_id,
            Agent.tenant_id == token_identity.tenant_id,
            Agent.app_id == token_identity.app_id,
            Agent.scope == AgentScope.ROSTER,
            Agent.source.in_(APP_BACKED_AGENT_SOURCES),
            Agent.status == AgentStatus.ACTIVE,
            Agent.active_config_has_model.is_(True),
            AgentConfigSnapshot.id == Agent.active_config_snapshot_id,
            AgentConfigSnapshot.tenant_id == token_identity.tenant_id,
            AgentConfigSnapshot.agent_id == token_identity.agent_id,
        ]
        if token_identity.runtime_role is RuntimeRole.PUBLISHED:
            current_conditions.append(Agent.active_config_is_published.is_(True))

        statement = (
            select(AgentAppInstance, App, Agent, AgentConfigSnapshot)
            .join(App, App.id == AgentAppInstance.app_id)
            .join(
                Agent,
                (Agent.app_id == AgentAppInstance.app_id) & (Agent.tenant_id == AgentAppInstance.tenant_id),
            )
            .join(
                AgentConfigSnapshot,
                (AgentConfigSnapshot.id == Agent.active_config_snapshot_id)
                & (AgentConfigSnapshot.tenant_id == Agent.tenant_id)
                & (AgentConfigSnapshot.agent_id == Agent.id),
            )
            .where(*current_conditions)
        )
        with self._session_factory() as session:
            row = session.execute(statement).one_or_none()
            if row is None:
                raise RuntimeIdentityStale("runtime owner chain is not current")
            instance, _app, agent, snapshot = row
            return RuntimeModelIdentity(
                tenant_id=instance.tenant_id,
                app_id=instance.app_id,
                agent_id=agent.id,
                runtime_type=RuntimeType.CLAUDE,
                runtime_role=RuntimeRole(instance.runtime_role),
                instance_id=instance.id,
                generation=instance.generation,
                logical_models=(self._logical_model_id,),
                policy_version=snapshot.version,
                config_source_id=snapshot.id,
                config_fingerprint=self._fingerprint(snapshot.config_snapshot_dict),
            )
