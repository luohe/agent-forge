"""Controller-facing composition of Agent Session Management + Session Runtime.

The Console (Preview) and Web (Published) controllers depend only on this
service, not on the two facades separately. It owns the authorization scope
derivation (tenant + app + runtime role) and delegates management mutations to
the Catalog facade and runtime entry points to the session runtime facade.

The lifecycle gate between the two planes lives inside the runtime facade: the
service only forwards ``group_id``/``agent_id`` on send/execute_run so the gate
(which the runtime facade already invokes) knows where the first-message Catalog
row should land.
"""

from __future__ import annotations

from core.agent_sdk.application.session_management.contracts import (
    AgentSessionStatus,
    GroupFilter,
    SessionScope,
)
from core.agent_sdk.application.session_management.errors import SessionNotFound
from core.agent_sdk.application.session_management.facade import AgentSessionManagementFacade
from core.agent_sdk.application.session_runtime.errors import SessionRuntimeError
from core.agent_sdk.application.session_runtime.facade import AgentSessionRuntimeFacade


class AgentSessionService:
    def __init__(
        self,
        *,
        management: AgentSessionManagementFacade,
        runtime: AgentSessionRuntimeFacade,
    ) -> None:
        self._management = management
        self._runtime = runtime

    # ----------------------------------------------------------------- scope

    def scope_for(self, request) -> SessionScope:
        identity = self._runtime.resolve_identity(request)
        return SessionScope(
            tenant_id=identity.tenant_id,
            app_id=identity.app_id,
            runtime_role=identity.config_identity.role,
        )

    # ----------------------------------------------------------------- create

    def create(self, request) -> str:
        """Draft create: a pre-allocated session id, no Catalog row yet."""
        return self._management.create_session()

    def create_in_group(self, request, group_id: str) -> str:
        return self._management.create_session_in_group(self.scope_for(request), group_id)

    # ---------------------------------------------------- runtime entry points

    def send(self, request, session_id, runtime_input, *, group_id=None, agent_id=None):
        return self._runtime.send(
            request, session_id, runtime_input, group_id=group_id, agent_id=agent_id
        )

    def execute_run(self, request, session_id, runtime_input, *, group_id=None, agent_id=None):
        return self._runtime.execute_run(
            request, session_id, runtime_input, group_id=group_id, agent_id=agent_id
        )

    def subscribe_events(self, request, session_id):
        return self._runtime.subscribe_events(request, session_id)

    def stop(self, request, target, *, client_message_id):
        return self._runtime.stop(request, target, client_message_id=client_message_id)

    def resolve_interaction(self, request, session_id, request_id, decision):
        return self._runtime.resolve_interaction(request, session_id, request_id, decision)

    def set_permission_mode(self, request, session_id, mode, *, client_request_id):
        return self._runtime.set_permission_mode(
            request, session_id, mode, client_request_id=client_request_id
        )

    def set_model(self, request, session_id, model, *, client_request_id):
        return self._runtime.set_model(request, session_id, model, client_request_id=client_request_id)

    # ---------------------------------------------------------------- detail

    def get_detail(self, request, session_id) -> dict:
        """Catalog summary + transcript messages.

        A draft (or deleted) session has no Catalog row → ``session=None``; a
        runtime whose instance is unavailable yields an empty message list rather
        than a fault.
        """
        scope = self.scope_for(request)
        try:
            session = self._management.get_session(scope, session_id)
        except SessionNotFound:
            session = None
        try:
            messages = self._runtime.get_session(request, session_id).messages
        except SessionRuntimeError:
            messages = []
        return {"session_id": session_id, "session": session, "messages": messages}

    # ------------------------------------------------------------ catalog read

    def list_catalog(
        self,
        request,
        *,
        status: AgentSessionStatus = AgentSessionStatus.ACTIVE,
        query: str | None = None,
        group_filter: GroupFilter = GroupFilter.ALL,
        group_id: str | None = None,
        unread: bool | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ):
        return self._management.list_sessions(
            self.scope_for(request),
            status=status,
            query=query,
            group_filter=group_filter,
            group_id=group_id,
            unread=unread,
            limit=limit,
            cursor=cursor,
        )

    # --------------------------------------------------------- session edits

    def rename_session(self, request, session_id, title, expected_revision):
        return self._management.rename_session(
            self.scope_for(request), session_id, title, expected_revision, request.principal
        )

    def mark_read(self, request, session_id, expected_revision):
        return self._management.mark_read(self.scope_for(request), session_id, expected_revision, request.principal)

    def mark_unread(self, request, session_id, expected_revision):
        return self._management.mark_unread(self.scope_for(request), session_id, expected_revision, request.principal)

    def archive(self, request, session_id, expected_revision, *, auto: bool = False):
        return self._management.archive(
            self.scope_for(request), session_id, expected_revision, request.principal, auto=auto
        )

    def unarchive(self, request, session_id, expected_revision):
        return self._management.unarchive(self.scope_for(request), session_id, expected_revision, request.principal)

    def add_to_group(self, request, session_id, group_id, expected_revision):
        return self._management.add_to_group(
            self.scope_for(request), session_id, group_id, expected_revision, request.principal
        )

    def remove_from_group(self, request, session_id, expected_revision):
        return self._management.remove_from_group(
            self.scope_for(request), session_id, expected_revision, request.principal
        )

    def new_group_from_session(self, request, session_id, name, expected_revision):
        return self._management.new_group_from_session(
            self.scope_for(request), session_id, name, expected_revision, request.principal
        )

    def delete_session(self, request, session_id, expected_revision):
        return self._management.delete_session(
            self.scope_for(request), session_id, expected_revision, request.principal
        )

    def clear_archived(self, request):
        return self._management.clear_archived(self.scope_for(request), request.principal)

    # --------------------------------------------------------------- groups

    def list_groups(self, request):
        return self._management.list_groups(self.scope_for(request))

    def create_group(self, request, name):
        return self._management.create_group(self.scope_for(request), name, request.principal)

    def rename_group(self, request, group_id, name, expected_revision):
        return self._management.rename_group(
            self.scope_for(request), group_id, name, expected_revision, request.principal
        )

    def delete_group(self, request, group_id, expected_revision):
        return self._management.delete_group(self.scope_for(request), group_id, expected_revision)
