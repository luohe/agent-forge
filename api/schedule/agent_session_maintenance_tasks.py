"""Celery Beat entrypoints for Agent Session Catalog maintenance.

The beat process only publishes; the shared tasks in
``tasks.agent_session_maintenance_tasks`` do the work on the worker. Keeping the
entrypoint thin means a schedule change never requires touching the maintenance
logic (and vice versa).
"""

from __future__ import annotations

import app
from tasks.agent_session_maintenance_tasks import (
    auto_archive_expired_sessions,
    retry_deleting_sessions,
)


@app.celery.task(queue="retention")
def auto_archive_sessions_schedule() -> None:
    auto_archive_expired_sessions.delay()


@app.celery.task(queue="retention")
def retry_deleting_sessions_schedule() -> None:
    retry_deleting_sessions.delay()
