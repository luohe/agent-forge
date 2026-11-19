"""Celery Beat entrypoint for the app-deletion runtime drain.

Beat only publishes; the shared task in ``tasks.agent_app_deletion_cleanup_task``
does the bounded drain on the worker.
"""

from __future__ import annotations

import app
from tasks.agent_app_deletion_cleanup_task import reconcile_deleting_app_instances_task


@app.celery.task(queue="app_deletion")
def reconcile_deleting_app_instances_schedule() -> None:
    reconcile_deleting_app_instances_task.delay()
