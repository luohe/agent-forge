from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from extensions.ext_database import db
from models.enums import AppTriggerStatus, AppTriggerType
from models.trigger import AppTrigger


class TriggerSubscriptionOperatorService:
    @classmethod
    def get_subscriber_triggers(
        cls, tenant_id: str, subscription_id: str, event_name: str | None = None
    ) -> list[AppTrigger]:
        """
        Get the AppTrigger rows (one per agent binding) for a subscription.

        Plugin trigger bound agents are carried on ``AppTrigger`` (``trigger_type``
        ``PLUGIN`` + ``source_id`` == subscription id). Each row is an independent
        agent binding, so one subscription broadcasts to every bound agent.

        ``event_name`` scopes the lookup to bindings matching the incoming event.
        A binding with ``event_name`` NULL listens to every event of the subscription
        (default/legacy semantics); a non-NULL binding only fires for the named event.
        When ``event_name`` is None, all enabled bindings are returned.
        """
        conditions = [
            AppTrigger.tenant_id == tenant_id,
            AppTrigger.trigger_type == AppTriggerType.PLUGIN,
            AppTrigger.source_id == subscription_id,
            AppTrigger.status == AppTriggerStatus.ENABLED,
        ]
        if event_name is not None:
            conditions.append(
                or_(AppTrigger.event_name.is_(None), AppTrigger.event_name == event_name)
            )

        with Session(db.engine, expire_on_commit=False) as session:
            subscribers = session.scalars(select(AppTrigger).where(*conditions)).all()
            return list(subscribers)

    @classmethod
    def delete_plugin_trigger_by_subscription(cls, tenant_id: str, subscription_id: str, *, session: Session) -> None:
        """Delete every agent binding for a subscription within an existing session.

        Falls back to silently returning when no binding exists. Ownership stays
        tenant-scoped: only ``AppTrigger`` rows for this tenant whose ``source_id``
        is the deleted subscription are removed.
        """
        session.execute(
            delete(AppTrigger)
            .where(
                AppTrigger.tenant_id == tenant_id,
                AppTrigger.trigger_type == AppTriggerType.PLUGIN,
                AppTrigger.source_id == subscription_id,
            )
            .execution_options(synchronize_session=False)
        )