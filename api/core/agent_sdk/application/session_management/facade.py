"""Session management use cases: Catalog + Group + delete orchestration.

The facade owns business state transitions (lifecycle, revision CAS, title
projection, delete recovery). It never touches SQL, the Node HTTP surface or the
Claude Transcript directly — those are adapters behind the ports. ``run_status``
is overlaid read-only from the runtime plane, never persisted and never used in
any decision.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import NoReturn
from uuid import uuid4

from core.agent_sdk.application.session_management.contracts import (
    AgentSessionGroup,
    AgentSessionGroupList,
    AgentSessionPage,
    AgentSessionStatus,
    AgentSessionSummary,
    ClearArchivedResult,
    GroupFilter,
    NewGroupFromSessionResult,
    RunStatus,
    SessionCursor,
    SessionScope,
    decode_session_cursor,
    derive_auto_title,
    encode_session_cursor,
    normalize_title,
)
from core.agent_sdk.application.session_management.errors import (
    ArchivedClearIncomplete,
    InvalidSessionCursor,
    InvalidSessionGroupName,
    InvalidSessionTitle,
    RuntimeUnavailable,
    SessionArchived,
    SessionBusy,
    SessionDeleteFailed,
    SessionDeletePending,
    SessionGroupNotFound,
    SessionGroupVersionConflict,
    SessionNotArchived,
    SessionNotFound,
    SessionVersionConflict,
)
from core.agent_sdk.application.session_management.ports import (
    NodeDeletePort,
    RunStatusPort,
    SessionCatalogRepository,
    SessionGroupRepository,
)
from core.agent_sdk.application.session_runtime.contracts import RuntimePrincipal

_DEFAULT_LIMIT = 50
_MAX_LIMIT = 100
_MAX_TITLE_LENGTH = 255
_MAX_GROUP_NAME_LENGTH = 100


class AgentSessionManagementFacade:
    def __init__(
        self,
        *,
        catalog: SessionCatalogRepository,
        groups: SessionGroupRepository,
        delete_node: NodeDeletePort | None = None,
        run_status: RunStatusPort | None = None,
        clock: Callable[[], datetime],
        cursor_secret: str | None = None,
    ) -> None:
        self._catalog = catalog
        self._groups = groups
        self._delete_node = delete_node
        self._run_status = run_status
        self._clock = clock
        self._cursor_secret = cursor_secret

    # ------------------------------------------------------------------ create

    def create_session(self) -> str:
        """Draft create: return a pre-allocated uuid4, no Catalog row, no SDK call.

        The Catalog row appears only when the first message is sent
        (:meth:`ensure_session_for_send`).
        """
        return str(uuid4())

    def create_session_in_group(self, scope: SessionScope, group_id: str) -> str:
        """Draft create scoped to a group; the group must exist in this scope."""
        if self._groups.get(scope, group_id) is None:
            raise SessionGroupNotFound()
        return str(uuid4())

    # ------------------------------------------------------------ send boundary

    def ensure_session_for_send(
        self,
        scope: SessionScope,
        principal: RuntimePrincipal,
        session_id: str,
        *,
        group_id: str | None = None,
        agent_id: str | None = None,
        first_message_text: str | None = None,
    ) -> AgentSessionSummary:
        """Lifecycle gate for a run entry point (no revision is carried).

        On the first message the Catalog row is inserted (active, revision=1)
        and its auto-title is derived from ``first_message_text``; a concurrent
        first message loses the unique-key race and proceeds on the winner's row.
        ``group_id``, when supplied, must already resolve in scope.
        """
        if group_id is not None and self._groups.get(scope, group_id) is None:
            raise SessionGroupNotFound()
        auto_title = derive_auto_title(first_message_text)
        row = self._catalog.ensure_first_message(
            scope,
            session_id,
            principal=principal,
            group_id=group_id,
            agent_id=agent_id,
            auto_title=auto_title,
            now=self._clock(),
        )
        if row.status == AgentSessionStatus.DELETING:
            raise SessionDeletePending()
        return row

    # -------------------------------------------------------------------- read

    def get_session(self, scope: SessionScope, session_id: str) -> AgentSessionSummary:
        row = self._get(scope, session_id)
        if row.status == AgentSessionStatus.DELETING:
            raise SessionDeletePending()
        return self._overlay_run_status(scope, [row])[0]

    def list_sessions(
        self,
        scope: SessionScope,
        *,
        status: AgentSessionStatus = AgentSessionStatus.ACTIVE,
        query: str | None = None,
        group_filter: GroupFilter = GroupFilter.ALL,
        group_id: str | None = None,
        unread: bool | None = None,
        limit: int = _DEFAULT_LIMIT,
        cursor: str | None = None,
    ) -> AgentSessionPage:
        limit = max(1, min(limit, _MAX_LIMIT))
        normalized_query = normalize_title(query) if (query is not None and query.strip()) else None

        after_activity: datetime | None = None
        after_id: str | None = None
        if cursor is not None:
            decoded = self._decode_cursor(
                cursor,
                scope=scope,
                status=status,
                query=normalized_query,
                group_filter=group_filter,
                group_id=group_id,
                unread=unread,
            )
            after_activity, after_id = decoded.last_activity_at, decoded.id

        rows = self._catalog.list_page(
            scope,
            lifecycle=status.value,
            limit=limit,
            query=normalized_query,
            group_filter=group_filter,
            group_id=group_id,
            unread=unread,
            after_activity=after_activity,
            after_id=after_id,
        )

        has_more = len(rows) > limit
        items = rows[:limit]
        items = self._overlay_run_status(scope, items)

        next_cursor: str | None = None
        if has_more and items:
            last = items[-1]
            next_cursor = encode_session_cursor(
                SessionCursor(
                    tenant_id=scope.tenant_id,
                    app_id=scope.app_id,
                    runtime_role=scope.runtime_role,
                    lifecycle=status,
                    query=normalized_query,
                    group_filter=group_filter,
                    group_id=group_id,
                    unread=unread,
                    last_activity_at=last.last_activity_at,
                    id=last.id,
                ),
                self._cursor_secret,
            )

        return AgentSessionPage(
            items=items,
            next_cursor=next_cursor,
            has_more=has_more,
            counts=self._catalog.counts(scope),
        )

    def sync_activity(
        self,
        scope: SessionScope,
        session_id: str,
        *,
        event_time: datetime,
        auto_title: str | None = None,
        transcript_status: str | None = None,
    ) -> AgentSessionSummary | None:
        """SDK-sync projection: existence, last-modified, auto title, transcript state.

        Never revives archived/deleting rows and never touches lifecycle,
        group_id, unread or custom_title.
        """
        return self._catalog.bump_activity(
            scope,
            session_id,
            event_time=event_time,
            auto_title=auto_title,
            transcript_status=transcript_status,
        )

    def sync_auto_title(
        self,
        scope: SessionScope,
        session_id: str,
        auto_title: str,
    ) -> AgentSessionSummary | None:
        """Title-only SDK-sync projection for the app-event T2 uplink.

        Unlike ``sync_activity`` this never bumps ``last_activity_at``, so a
        run-end title projection cannot reorder the session list.
        """
        return self._catalog.sync_auto_title(scope, session_id, auto_title)

    def mark_unread_after_run(
        self,
        scope: SessionScope,
        session_id: str,
    ) -> AgentSessionSummary | None:
        """Server-initiated unread flip after a successful run ends (no CAS).

        The runtime plane has no user actor or revision at this point, so this is
        a best-effort unguarded flip mirroring ``sync_activity``'s "never
        resurrects archived/deleting rows" rule.
        """
        return self._catalog.mark_unread(scope, session_id, now=self._clock())

    # ------------------------------------------------------------ session edits

    def rename_session(
        self,
        scope: SessionScope,
        session_id: str,
        title: str,
        expected_revision: int,
        principal: RuntimePrincipal,
    ) -> AgentSessionSummary:
        title = _validate_title(title)
        row = self._get(scope, session_id)
        self._require_active_for_management(row)
        self._check_session_revision(row, expected_revision)
        return self._catalog.update_cas(
            scope,
            session_id,
            expected_revision,
            principal=principal,
            now=self._clock(),
            changes={
                "custom_title": title,
                "effective_title": title,
                "normalized_effective_title": normalize_title(title),
            },
        ) or _conflict()

    def mark_read(
        self,
        scope: SessionScope,
        session_id: str,
        expected_revision: int,
        principal: RuntimePrincipal,
    ) -> AgentSessionSummary:
        return self._set_unread(scope, session_id, expected_revision, principal, unread=False)

    def mark_unread(
        self,
        scope: SessionScope,
        session_id: str,
        expected_revision: int,
        principal: RuntimePrincipal,
    ) -> AgentSessionSummary:
        return self._set_unread(scope, session_id, expected_revision, principal, unread=True)

    def archive(
        self,
        scope: SessionScope,
        session_id: str,
        expected_revision: int,
        principal: RuntimePrincipal,
        *,
        auto: bool = False,
    ) -> AgentSessionSummary:
        row = self._get(scope, session_id)
        if row.status == AgentSessionStatus.DELETING:
            raise SessionDeletePending()
        if row.status == AgentSessionStatus.ARCHIVED:
            return row
        self._check_session_revision(row, expected_revision)
        return self._catalog.update_cas(
            scope,
            session_id,
            expected_revision,
            principal=principal,
            now=self._clock(),
            changes={
                "lifecycle": AgentSessionStatus.ARCHIVED.value,
                "archived_at": self._clock(),
                "auto_archived": auto,
                "group_id": None,
            },
        ) or _conflict()

    def unarchive(
        self,
        scope: SessionScope,
        session_id: str,
        expected_revision: int,
        principal: RuntimePrincipal,
    ) -> AgentSessionSummary:
        row = self._get(scope, session_id)
        if row.status == AgentSessionStatus.DELETING:
            raise SessionDeletePending()
        if row.status == AgentSessionStatus.ACTIVE:
            return row
        self._check_session_revision(row, expected_revision)
        return self._catalog.update_cas(
            scope,
            session_id,
            expected_revision,
            principal=principal,
            now=self._clock(),
            changes={
                "lifecycle": AgentSessionStatus.ACTIVE.value,
                "archived_at": None,
                "auto_archived": None,
                "group_id": None,
            },
        ) or _conflict()

    def add_to_group(
        self,
        scope: SessionScope,
        session_id: str,
        group_id: str,
        expected_revision: int,
        principal: RuntimePrincipal,
    ) -> AgentSessionSummary:
        return self._set_group(scope, session_id, group_id, expected_revision, principal)

    def remove_from_group(
        self,
        scope: SessionScope,
        session_id: str,
        expected_revision: int,
        principal: RuntimePrincipal,
    ) -> AgentSessionSummary:
        return self._set_group(scope, session_id, None, expected_revision, principal)

    def new_group_from_session(
        self,
        scope: SessionScope,
        session_id: str,
        name: str,
        expected_revision: int,
        principal: RuntimePrincipal,
    ) -> NewGroupFromSessionResult:
        name = _validate_group_name(name)
        row = self._get(scope, session_id)
        self._require_active_for_management(row)
        self._check_session_revision(row, expected_revision)
        result = self._groups.create_group_and_move_session_cas(
            scope, session_id, expected_revision, name, principal=principal, now=self._clock()
        )
        if result is None:
            raise SessionVersionConflict()
        group, session = result
        return NewGroupFromSessionResult(group=group, session=session)

    # ------------------------------------------------------------------- delete

    def delete_session(
        self,
        scope: SessionScope,
        session_id: str,
        expected_revision: int,
        principal: RuntimePrincipal,
    ) -> None:
        row = self._get(scope, session_id)
        self._check_session_revision(row, expected_revision)
        if row.status == AgentSessionStatus.ACTIVE:
            raise SessionNotArchived()

        node = self._require_delete_node()
        verdict = node.delete(scope, session_id)
        if verdict == "busy":
            raise SessionBusy()

        now = self._clock()
        if verdict == "failed":
            if row.status == AgentSessionStatus.ARCHIVED:
                self._catalog.transition_to_deleting_cas(
                    scope,
                    session_id,
                    expected_revision,
                    principal=principal,
                    started_at=now,
                    last_error="transcript deletion failed on node",
                )
            raise SessionDeleteFailed()

        if row.status == AgentSessionStatus.ARCHIVED:
            if (
                self._catalog.transition_to_deleting_cas(
                    scope,
                    session_id,
                    expected_revision,
                    principal=principal,
                    started_at=now,
                )
                is None
            ):
                raise SessionVersionConflict()
        # already-deleting retry falls straight through to the row delete.
        self._catalog.delete_row(scope, session_id)

    def clear_archived(self, scope: SessionScope, principal: RuntimePrincipal) -> ClearArchivedResult:
        """Freeze archived rows into ``deleting`` before touching their transcripts.

        Freeze-first closes the unarchive race: a row that a concurrent
        unarchive/run moved back to ``active`` between ``list_archived`` and the
        delete step now misses the CAS (the freeze only matches ``archived``), so
        its transcript is left untouched. Frozen ids are handed to the Node, and
        only rows the Node confirmed are physically removed. Anything still
        ``deleting`` afterwards — busy, timed out, or not started — is put back
        on the archived list and the clear fails, so the same action can retry.
        """
        archived = self._catalog.list_archived(scope)
        if not archived:
            return ClearArchivedResult(deleted=0, skipped_running=0)
        node = self._require_delete_node()
        now = self._clock()
        frozen_ids: list[str] = []
        for session in archived:
            if (
                self._catalog.transition_to_deleting_cas(
                    scope,
                    session.id,
                    session.revision,
                    principal=principal,
                    started_at=now,
                )
                is not None
            ):
                frozen_ids.append(session.id)
        if not frozen_ids:
            return ClearArchivedResult(deleted=0, skipped_running=0)
        try:
            result = node.delete_many(scope, frozen_ids)
        except Exception:
            self._catalog.restore_deleting_to_archived(scope, frozen_ids, now=self._clock())
            raise
        deleted = self._catalog.delete_rows_deleting(scope, result.deleted)
        confirmed = set(result.deleted)
        pending = [session_id for session_id in frozen_ids if session_id not in confirmed]
        if pending:
            self._catalog.restore_deleting_to_archived(scope, pending, now=self._clock())
            raise ArchivedClearIncomplete()
        return ClearArchivedResult(deleted=deleted, skipped_running=0)

    # --------------------------------------------------------------- auto-archive

    def auto_archive_expired(self, scope: SessionScope, *, cutoff: datetime, limit: int = 100) -> int:
        """Archive active sessions idle since before ``cutoff``, one CAS per row.

        The guarded UPDATE re-checks both ``revision`` and
        ``last_activity_at < cutoff``, so a row that got a message between the
        candidate SELECT and this UPDATE misses the CAS and stays active (a
        ``last_activity_at`` bump does not raise ``revision``). Returns the
        number actually archived.
        """
        candidates = self._catalog.list_expired_active(scope, cutoff=cutoff, limit=limit)
        archived = 0
        now = self._clock()
        for candidate in candidates:
            updated = self._catalog.archive_expired_cas(
                scope,
                candidate.id,
                candidate.revision,
                cutoff=cutoff,
                now=now,
            )
            if updated is not None:
                archived += 1
        return archived

    # ------------------------------------------------------------------- groups

    def list_groups(self, scope: SessionScope) -> AgentSessionGroupList:
        return AgentSessionGroupList(items=self._groups.list(scope), counts=self._catalog.counts(scope))

    def create_group(
        self, scope: SessionScope, name: str, principal: RuntimePrincipal
    ) -> AgentSessionGroup:
        name = _validate_group_name(name)
        return self._groups.create(scope, name, principal=principal, now=self._clock())

    def rename_group(
        self,
        scope: SessionScope,
        group_id: str,
        name: str,
        expected_revision: int,
        principal: RuntimePrincipal,
    ) -> AgentSessionGroup:
        name = _validate_group_name(name)
        group = self._groups.get(scope, group_id)
        if group is None:
            raise SessionGroupNotFound()
        if group.revision != expected_revision:
            raise SessionGroupVersionConflict()
        return self._groups.rename_cas(
            scope, group_id, expected_revision, name, principal=principal, now=self._clock()
        ) or _group_conflict()

    def delete_group(
        self,
        scope: SessionScope,
        group_id: str,
        expected_revision: int,
    ) -> None:
        group = self._groups.get(scope, group_id)
        if group is None:
            raise SessionGroupNotFound()
        if group.revision != expected_revision:
            raise SessionGroupVersionConflict()
        if not self._groups.delete_group_clearing_members_cas(
            scope, group_id, expected_revision, now=self._clock()
        ):
            raise SessionGroupVersionConflict()

    # ----------------------------------------------------------------- internals

    def _get(self, scope: SessionScope, session_id: str) -> AgentSessionSummary:
        row = self._catalog.get(scope, session_id)
        if row is None:
            raise SessionNotFound()
        return row

    def _set_unread(
        self,
        scope: SessionScope,
        session_id: str,
        expected_revision: int,
        principal: RuntimePrincipal,
        *,
        unread: bool,
    ) -> AgentSessionSummary:
        row = self._get(scope, session_id)
        if row.status == AgentSessionStatus.DELETING:
            raise SessionDeletePending()
        self._check_session_revision(row, expected_revision)
        return self._catalog.update_cas(
            scope,
            session_id,
            expected_revision,
            principal=principal,
            now=self._clock(),
            changes={"unread": unread},
        ) or _conflict()

    def _set_group(
        self,
        scope: SessionScope,
        session_id: str,
        group_id: str | None,
        expected_revision: int,
        principal: RuntimePrincipal,
    ) -> AgentSessionSummary:
        row = self._get(scope, session_id)
        self._require_active_for_management(row)
        self._check_session_revision(row, expected_revision)
        if group_id is not None and self._groups.get(scope, group_id) is None:
            raise SessionGroupNotFound()
        return self._catalog.update_cas(
            scope,
            session_id,
            expected_revision,
            principal=principal,
            now=self._clock(),
            changes={"group_id": group_id},
        ) or _conflict()

    def _require_active_for_management(self, row: AgentSessionSummary) -> None:
        if row.status == AgentSessionStatus.DELETING:
            raise SessionDeletePending()
        if row.status == AgentSessionStatus.ARCHIVED:
            raise SessionArchived()

    def _require_delete_node(self) -> NodeDeletePort:
        if self._delete_node is None:
            raise RuntimeUnavailable("session deletion is not wired to a runtime node")
        return self._delete_node

    @staticmethod
    def _check_session_revision(row: AgentSessionSummary, expected_revision: int) -> None:
        if row.revision != expected_revision:
            raise SessionVersionConflict()

    def _decode_cursor(
        self,
        raw: str,
        *,
        scope: SessionScope,
        status: AgentSessionStatus,
        query: str | None,
        group_filter: GroupFilter,
        group_id: str | None,
        unread: bool | None,
    ) -> SessionCursor:
        try:
            decoded = decode_session_cursor(raw, self._cursor_secret)
        except ValueError as error:
            raise InvalidSessionCursor(str(error)) from error
        expected = SessionCursor(
            tenant_id=scope.tenant_id,
            app_id=scope.app_id,
            runtime_role=scope.runtime_role,
            lifecycle=status,
            query=query,
            group_filter=group_filter,
            group_id=group_id,
            unread=unread,
            last_activity_at=decoded.last_activity_at,
            id=decoded.id,
        )
        if not decoded.matches(expected):
            raise InvalidSessionCursor("cursor does not match the requested scope or filters")
        return decoded

    def _overlay_run_status(self, scope: SessionScope, items: list[AgentSessionSummary]) -> list[AgentSessionSummary]:
        if self._run_status is None or not items:
            return items
        try:
            statuses = self._run_status.run_statuses(scope, [item.id for item in items])
        except Exception:
            return items
        if not statuses:
            return items
        return [
            item.model_copy(update={"run_status": statuses.get(item.id, RunStatus.UNKNOWN)}) for item in items
        ]


def _validate_title(title: str) -> str:
    cleaned = title.strip()
    if not cleaned or len(cleaned) > _MAX_TITLE_LENGTH or _contains_control(cleaned):
        raise InvalidSessionTitle()
    return cleaned


def _validate_group_name(name: str) -> str:
    cleaned = name.strip()
    if not cleaned or len(cleaned) > _MAX_GROUP_NAME_LENGTH or _contains_control(cleaned):
        raise InvalidSessionGroupName()
    return cleaned


def _contains_control(value: str) -> bool:
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _conflict() -> NoReturn:
    raise SessionVersionConflict()


def _group_conflict() -> NoReturn:
    raise SessionGroupVersionConflict()
