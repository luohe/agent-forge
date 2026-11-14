"""Scheduled maintenance passes for the Agent Session Catalog.

Both passes are OFF by default (driven by Celery Beat via the ``schedule/``
entrypoints) and never touch the Workspace, the Node runtime plane beyond the
delete port, or the Claude Transcript:

* ``auto_archive_expired_sessions`` — archive ACTIVE sessions idle past the
  configured window (default 14 days). The management facade owns the CAS /
  revision handling and skips any row a concurrent run has since touched, so a
  stale candidate is dropped rather than force-archived.

* ``retry_deleting_sessions`` — re-attempt the physical (Node + Catalog) delete
  for rows stranded in the DELETING consistency state (a Node transcript delete
  that failed after the row transitioned). ``facade.delete_session`` already
  treats DELETING as a retry path; it is invoked with a synthetic service
  principal because there is no user actor in the background. Busy / failed /
  conflict rows are skipped for the next tick — the row stays DELETING.
"""

from __future__ import annotations

import logging
from datetime import timedelta

from celery import shared_task
from sqlalchemy import select

from configs import dify_config
from core.db.session_factory import session_factory
from libs.datetime_utils import naive_utc_now

logger = logging.getLogger(__name__)


@shared_task(queue="retention")
def auto_archive_expired_sessions() -> int:
    """Archive idle ACTIVE sessions across every scope in one bounded pass."""
    from core.agent_sdk.application.session_management.contracts import SessionScope
    from models.agent_session import AgentSession, SessionLifecycle
    from services.agent_session_management_composition import build_agent_session_management_facade

    idle_days = int(dify_config.AGENT_SESSION_AUTO_ARCHIVE_IDLE_DAYS)
    batch_size = int(dify_config.AGENT_SESSION_AUTO_ARCHIVE_BATCH_SIZE)
    cutoff = naive_utc_now() - timedelta(days=idle_days)

    # Enumerate only the scopes that actually have an expired candidate, so the
    # facade (one transaction per scope) is never invoked on an empty scope.
    with session_factory.create_session() as session:
        scope_rows = session.execute(
            select(
                AgentSession.tenant_id,
                AgentSession.app_id,
                AgentSession.runtime_role,
            )
            .where(
                AgentSession.lifecycle == SessionLifecycle.ACTIVE,
                AgentSession.last_activity_at < cutoff,
            )
            .distinct()
        ).all()

    facade = build_agent_session_management_facade()
    total = 0
    for tenant_id, app_id, runtime_role in scope_rows:
        scope = SessionScope(
            tenant_id=str(tenant_id),
            app_id=str(app_id),
            runtime_role=runtime_role,
        )
        total += facade.auto_archive_expired(scope, cutoff=cutoff, limit=batch_size)

    logger.info("agent session auto-archive: archived=%d across %d scopes", total, len(scope_rows))
    return total


@shared_task(queue="retention")
def retry_deleting_sessions() -> int:
    """Re-attempt physical delete for DELETING rows; returns the number deleted."""
    from core.agent_sdk.application.session_management.contracts import SessionScope
    from core.agent_sdk.application.session_management.errors import SessionManagementError
    from core.agent_sdk.application.session_runtime.contracts import RuntimePrincipal
    from models.agent_session import AgentSession, SessionLifecycle
    from services.agent_runtime_composition import build_node_delete_port
    from services.agent_session_management_composition import build_agent_session_management_facade

    with session_factory.create_session() as session:
        rows = session.scalars(
            select(AgentSession).where(AgentSession.lifecycle == SessionLifecycle.DELETING)
        ).all()

    if not rows:
        return 0

    facade = build_agent_session_management_facade(delete_node=build_node_delete_port())
    deleted = 0
    skipped = 0
    for row in rows:
        scope = SessionScope(
            tenant_id=str(row.tenant_id),
            app_id=str(row.app_id),
            runtime_role=row.runtime_role,
        )
        principal = RuntimePrincipal(
            tenant_id=str(row.tenant_id),
            actor_type="service_end_user",
            actor_id="system",
        )
        try:
            facade.delete_session(scope, row.id, row.revision, principal)
            deleted += 1
        except SessionManagementError:
            # Busy / failed / version-conflict / already-gone: leave DELETING for
            # the next tick rather than failing the whole pass.
            skipped += 1

    logger.info("agent session deleting-retry: retried=%d deleted=%d skipped=%d", len(rows), deleted, skipped)
    return deleted
