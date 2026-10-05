"""Plugin trigger binding service.

Binds an existing plugin ``TriggerSubscription`` (a third-party event source,
owned tenant-side) to an agent via an ``AppTrigger`` row with ``trigger_type=PLUGIN``
and ``source_id=subscription.id``. One subscription broadcasts to many agents: each
bound agent is an independent ``AppTrigger`` row, which ``get_subscriber_triggers``
resolves when an event arrives.

Unlike schedule/webhook, the plugin source row already exists (the subscription is
created in the workspace trigger-provider surface). Binding only writes the
``AppTrigger`` row; unbinding deletes it. The ``prompt`` is the editable template
stored on ``AppTrigger.prompt`` and rendered with ``{{event.xxx}}`` at dispatch time.
"""

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from models.enums import AppTriggerStatus, AppTriggerType
from models.trigger import AppTrigger, TriggerSubscription
from services.trigger.app_trigger_service import AppTriggerService

logger = logging.getLogger(__name__)


class PluginTriggerService:
    """Service for binding plugin subscriptions to agents as PLUGIN AppTriggers."""

    @classmethod
    def _resolve_subscription(
        cls, tenant_id: str, subscription_id: str, session: Session
    ) -> TriggerSubscription:
        """Resolve a tenant-owned subscription, or raise ``ValueError`` when absent.

        The subscription is the binding target: an agent is bound to an event source,
        not created from it. Ownership stays tenant-scoped; the caller owns the
        transaction and commits.
        """
        subscription = session.scalar(
            select(TriggerSubscription).where(
                TriggerSubscription.tenant_id == tenant_id,
                TriggerSubscription.id == subscription_id,
            )
        )
        if subscription is None:
            raise ValueError(f"Subscription not found: {subscription_id}")
        return subscription

    @classmethod
    def bind_subscription(
        cls,
        *,
        tenant_id: str,
        app_id: str,
        subscription_id: str,
        prompt: str,
        title: str = "",
        event_name: str | None = None,
        session: Session,
    ) -> AppTrigger:
        """Bind a tenant-owned subscription to an agent as a ``PLUGIN`` AppTrigger row.

        Writes one ``AppTrigger`` row (``trigger_type=PLUGIN``, ``source_id=subscription.id``,
        ``provider_name=subscription.provider_id``) per agent binding. The caller owns
        the transaction; the row is flushed (not committed).

        ``prompt`` is the mandatory editable template rendered with ``{{event.xxx}}``
        placeholders on dispatch. ``title`` is the user-authored trigger title; when
        empty it falls back to the subscription name (mirroring schedule/webhook).

        ``event_name`` scopes the binding to a single subscription event; ``None``
        (default) listens to every event of the subscription.

        Raises:
            ValueError: If the subscription is not tenant-owned.
        """
        subscription = cls._resolve_subscription(tenant_id, subscription_id, session)

        trigger = AppTriggerService.create_trigger(
            tenant_id=tenant_id,
            app_id=app_id,
            trigger_type=AppTriggerType.PLUGIN,
            title=(title or "").strip() or subscription.name,
            source_id=subscription.id,
            provider_name=subscription.provider_id,
            status=AppTriggerStatus.ENABLED,
            session=session,
        )
        trigger.prompt = prompt.strip()
        trigger.event_name = (event_name or "").strip() or None
        session.flush()
        return trigger

    @classmethod
    def update_binding(
        cls,
        *,
        tenant_id: str,
        app_id: str,
        trigger_id: str,
        prompt: str | None,
        title: str | None,
        event_name: str | None = None,
        session: Session,
    ) -> AppTrigger:
        """Update a bound agent's prompt/title/event_name, scoped to tenant + app.

        ``prompt``/``title`` are optional partial updates (None leaves the field
        unchanged). ``event_name`` defaults to None (unchanged); pass an empty string
        to clear it back to "listen to every event". All fields live on the
        ``AppTrigger`` row alone — the subscription itself is unchanged.

        Raises:
            ValueError: If no PLUGIN binding for the agent is found under tenant.
        """
        trigger = session.scalar(
            select(AppTrigger).where(
                AppTrigger.tenant_id == tenant_id,
                AppTrigger.app_id == app_id,
                AppTrigger.id == trigger_id,
                AppTrigger.trigger_type == AppTriggerType.PLUGIN,
            )
        )
        if trigger is None:
            raise ValueError(f"Plugin binding not found: {trigger_id}")

        if prompt is not None:
            trigger.prompt = prompt.strip()
        if title is not None:
            trigger.title = title.strip() or trigger.title
        if event_name is not None:
            trigger.event_name = (event_name or "").strip() or None

        session.flush()
        return trigger

    @classmethod
    def unbind_subscription(
        cls,
        *,
        tenant_id: str,
        app_id: str,
        trigger_id: str,
        session: Session,
    ) -> bool:
        """Delete an agent binding (AppTrigger row) while leaving the subscription intact.

        Unbinding only removes the ``AppTrigger`` row; the tenant-owned subscription
        lives on in the trigger-provider surface and can be re-bound to this or other
        agents. The caller owns the transaction and commits.

        Returns:
            True if the binding was found and deleted, False otherwise.
        """
        trigger = session.scalar(
            select(AppTrigger).where(
                AppTrigger.tenant_id == tenant_id,
                AppTrigger.app_id == app_id,
                AppTrigger.id == trigger_id,
                AppTrigger.trigger_type == AppTriggerType.PLUGIN,
            )
        )
        if trigger is None:
            return False

        session.delete(trigger)
        session.flush()
        return True