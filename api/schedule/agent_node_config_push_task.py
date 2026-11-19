"""Celery Beat entrypoint for Agent Node self-config push retry.

The beat process only publishes; the shared task in
``tasks.agent_node_config_push_task`` does the work on the worker.
"""

from __future__ import annotations

import app
from tasks.agent_node_config_push_task import retry_dirty_node_configs


@app.celery.task(queue="agent_app")
def retry_dirty_node_configs_schedule() -> None:
    retry_dirty_node_configs.delay()
