"""Composition root for the Agent Session Management facade.

Wires the SQLAlchemy Catalog/Group adapters and the (optional) runtime-plane
collaborators. The Node delete client and run-status projection are supplied by
the runtime wiring (see ``agent_runtime_composition``) and default to unset here
so the facade can be built for tests or read-only paths without them.
"""

from __future__ import annotations

from core.agent_sdk.adapters.sqlalchemy_agent_session_catalog import SQLAlchemyAgentSessionCatalog
from core.agent_sdk.adapters.sqlalchemy_agent_session_groups import SQLAlchemyAgentSessionGroups
from core.agent_sdk.application.session_management.contracts import SessionScope
from core.agent_sdk.application.session_management.facade import AgentSessionManagementFacade
from core.agent_sdk.application.session_management.ports import NodeDeletePort, RunStatusPort
from core.agent_sdk.application.session_runtime.contracts import ResolvedRuntimeIdentity
from core.db.session_factory import session_factory
from libs.datetime_utils import naive_utc_now


def _cursor_secret() -> str:
    from configs import dify_config

    return dify_config.SECRET_KEY


def build_agent_session_management_facade(
    *,
    delete_node: NodeDeletePort | None = None,
    run_status: RunStatusPort | None = None,
) -> AgentSessionManagementFacade:
    return AgentSessionManagementFacade(
        catalog=SQLAlchemyAgentSessionCatalog(session_factory.create_session),
        groups=SQLAlchemyAgentSessionGroups(session_factory.create_session),
        delete_node=delete_node,
        run_status=run_status,
        clock=naive_utc_now,
        cursor_secret=_cursor_secret(),
    )


class _ManagementSessionLifecycleGate:
    """Adapts the management facade to the runtime facade's ``SessionLifecycleGate``.

    ``ensure_send`` projects a run entry point to the Catalog (first-message row
    insert, ``deleting`` refusal); ``sync_activity`` projects durable activity
    back (last_activity_at, transcript state). Scope is derived from the trusted
    runtime identity's tenant/app/runtime-role.
    """

    def __init__(self, management: AgentSessionManagementFacade) -> None:
        self._management = management

    @staticmethod
    def _scope(identity: ResolvedRuntimeIdentity) -> SessionScope:
        return SessionScope(
            tenant_id=identity.tenant_id,
            app_id=identity.app_id,
            runtime_role=identity.config_identity.role,
        )

    def ensure_send(
        self, identity, principal, session_id, *, group_id=None, agent_id=None, first_message_text=None
    ) -> None:
        self._management.ensure_session_for_send(
            self._scope(identity),
            principal,
            session_id,
            group_id=group_id,
            agent_id=agent_id,
            first_message_text=first_message_text,
        )

    def sync_activity(self, identity, session_id, *, event_time, auto_title=None, transcript_status=None) -> None:
        self._management.sync_activity(
            self._scope(identity),
            session_id,
            event_time=event_time,
            auto_title=auto_title,
            transcript_status=transcript_status,
        )

    def mark_unread(self, identity, session_id) -> None:
        self._management.mark_unread_after_run(self._scope(identity), session_id)


def build_session_lifecycle_gate(management_facade: AgentSessionManagementFacade | None = None):
    if management_facade is None:
        management_facade = build_agent_session_management_facade()
    return _ManagementSessionLifecycleGate(management_facade)


def build_agent_session_service():
    """Compose the controller-facing service: management facade + runtime facade.

    The management facade is wired with the real Node delete/run-status adapters
    and its lifecycle gate is injected into the runtime facade, so send/activity
    projection lands in the Catalog without the controllers knowing either facade.
    """
    from services.agent_runtime_composition import (
        build_agent_session_runtime_facade,
        build_node_delete_port,
        build_run_status_port,
    )
    from services.agent_session_service import AgentSessionService

    management = build_agent_session_management_facade(
        delete_node=build_node_delete_port(),
        run_status=build_run_status_port(),
    )
    runtime = build_agent_session_runtime_facade(session_gate=_ManagementSessionLifecycleGate(management))
    return AgentSessionService(management=management, runtime=runtime)
