"""Provision an App container instance after an AGENT app is created."""

import logging

from events.app_event import app_was_created
from models.model import AppMode
from tasks.create_agent_app_instance_task import create_agent_app_instance_task

logger = logging.getLogger(__name__)


@app_was_created.connect
def handle(sender, **kwargs) -> None:
    """Kick off async instance provisioning; never block or fail app creation."""
    app = sender
    if app.mode != AppMode.AGENT:
        return

    try:
        create_agent_app_instance_task.delay(app.id)
    except Exception:
        logger.exception("Failed to queue agent app instance provisioning for app %s", app.id)
