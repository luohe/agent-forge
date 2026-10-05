"""
AppTrigger management service.

Handles AppTrigger model CRUD operations and status management.
This service centralizes all AppTrigger-related business logic.
"""

import logging

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from extensions.ext_database import db
from models.enums import AppTriggerStatus, AppTriggerType
from models.trigger import AppTrigger

logger = logging.getLogger(__name__)


class AppTriggerService:
    """Service for managing AppTrigger lifecycle and status."""

    @staticmethod
    def list_triggers(tenant_id: str, app_id: str) -> list[AppTrigger]:
        """List all triggers bound to one app within a tenant."""
        with sessionmaker(bind=db.engine)() as session:
            triggers = session.scalars(
                select(AppTrigger)
                .where(
                    AppTrigger.tenant_id == tenant_id,
                    AppTrigger.app_id == app_id,
                )
                .order_by(AppTrigger.created_at, AppTrigger.id)
            ).all()
            return list(triggers)

    @staticmethod
    def get_trigger(tenant_id: str, trigger_id: str) -> AppTrigger | None:
        """Fetch a single trigger scoped to its tenant."""
        with sessionmaker(bind=db.engine)() as session:
            return session.scalar(
                select(AppTrigger).where(
                    AppTrigger.tenant_id == tenant_id,
                    AppTrigger.id == trigger_id,
                )
            )

    @staticmethod
    def create_trigger(
        *,
        tenant_id: str,
        app_id: str,
        trigger_type: AppTriggerType,
        title: str,
        source_id: str | None = None,
        provider_name: str = "",
        status: AppTriggerStatus = AppTriggerStatus.ENABLED,
        session: Session,
    ) -> AppTrigger:
        """Create the enable/disable status row backing one trigger source.

        ``trigger_type`` carries the distinguishing literal (``AppTriggerType.WEBHOOK``/
        ``AppTriggerType.SCHEDULE``); the ``TRIGGER_*`` enum members stay stubbed empty.
        ``source_id`` points at the owning source row (schedule plan / webhook trigger /
        plugin trigger), so each source gets an independent status row.

        The caller owns the transaction: the row is flushed (not committed) so it can
        be committed together with its owning source row.
        """
        trigger = AppTrigger(
            tenant_id=tenant_id,
            app_id=app_id,
            trigger_type=trigger_type,
            title=title,
            source_id=source_id,
            provider_name=provider_name,
            status=status,
        )
        session.add(trigger)
        session.flush()
        return trigger

    @staticmethod
    def update_status(tenant_id: str, trigger_id: str, status: AppTriggerStatus) -> AppTrigger | None:
        """Flip a single trigger's enable/disable state, scoped to its tenant."""
        with sessionmaker(bind=db.engine).begin() as session:
            trigger = session.scalar(
                select(AppTrigger).where(
                    AppTrigger.tenant_id == tenant_id,
                    AppTrigger.id == trigger_id,
                )
            )
            if not trigger:
                return None
            trigger.status = status
            session.flush()
            return trigger

    @staticmethod
    def delete_trigger(tenant_id: str, trigger_id: str) -> bool:
        """Delete a trigger status row, scoped to its tenant."""
        with sessionmaker(bind=db.engine).begin() as session:
            trigger = session.scalar(
                select(AppTrigger).where(
                    AppTrigger.tenant_id == tenant_id,
                    AppTrigger.id == trigger_id,
                )
            )
            if not trigger:
                return False
            session.delete(trigger)
            return True

    @staticmethod
    def mark_tenant_triggers_rate_limited(tenant_id: str) -> None:
        """
        Mark all enabled triggers for a tenant as rate limited due to quota exceeded.

        This method is called when a tenant's quota is exhausted. It updates all
        enabled triggers to RATE_LIMITED status to prevent further executions until
        quota is restored.

        Args:
            tenant_id: Tenant ID whose triggers should be marked as rate limited

        """
        try:
            with sessionmaker(bind=db.engine).begin() as session:
                session.execute(
                    update(AppTrigger)
                    .where(AppTrigger.tenant_id == tenant_id, AppTrigger.status == AppTriggerStatus.ENABLED)
                    .values(status=AppTriggerStatus.RATE_LIMITED)
                )
                logger.info("Marked all enabled triggers as rate limited for tenant %s", tenant_id)
        except Exception:
            logger.exception("Failed to mark all enabled triggers as rate limited for tenant %s", tenant_id)
