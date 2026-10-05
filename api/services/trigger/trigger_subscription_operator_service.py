from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from extensions.ext_database import db
from models.enums import AppTriggerStatus, AppTriggerType
from models.trigger import AppTrigger


class TriggerSubscriptionOperatorService:
    @classmethod
    def get_subscriber_triggers(cls, tenant_id: str, subscription_id: str) -> list[AppTrigger]:
        """
        Get the AppTrigger rows (one per agent binding) for a subscription.

        Plugin trigger bound agents are carried on ``AppTrigger`` (``trigger_type``
        ``PLUGIN`` + ``source_id`` == subscription id). Each row is an independent
        agent binding, so one subscription broadcasts to every bound agent. The
        ``event_name`` is not part of the lookup: it is resolved at runtime from the
        subscription's own source row.
        """
        with Session(db.engine, expire_on_commit=False) as session:
            subscribers = session.scalars(
                select(AppTrigger).where(
                    AppTrigger.tenant_id == tenant_id,
                    AppTrigger.trigger_type == AppTriggerType.PLUGIN,
                    AppTrigger.source_id == subscription_id,
                    AppTrigger.status == AppTriggerStatus.ENABLED,
                )
            ).all()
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