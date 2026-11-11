"""Release the app-level node binding when an App is deleted.

``app_was_deleted`` fires before the app row delete commits, so the binding row
is still present; deleting it here releases the node's app slot. Best-effort:
a leftover binding only over-counts the quota, never breaks routing.
"""

import logging

from core.db.session_factory import session_factory
from events.app_event import app_was_deleted
from models.model import AppMode
from services.agent_app_node_binding_service import AgentAppNodeBindingService

logger = logging.getLogger(__name__)


@app_was_deleted.connect
def handle(sender, **kwargs) -> None:
    app = sender
    if getattr(app, "mode", None) != AppMode.AGENT:
        return
    try:
        with session_factory.create_session() as session:
            AgentAppNodeBindingService(session).delete_binding(str(app.id))
            session.commit()
    except Exception:
        logger.exception("Failed to release agent node binding for app %s", getattr(app, "id", None))
