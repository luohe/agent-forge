from __future__ import annotations

import logging

from models import App, EndUser

logger = logging.getLogger(__name__)


def emit_published_workspace_mutation(
    *,
    app: App,
    end_user: EndUser,
    operation: str,
    path: str,
    destination: str | None = None,
    recursive: bool | None = None,
    overwrite: bool | None = None,
    create_only: bool | None = None,
) -> None:
    logger.info(
        "audit: published.workspace.%s app_id=%s tenant_id=%s end_user_id=%s path=%s",
        operation,
        app.id,
        app.tenant_id,
        end_user.id,
        path,
        extra={
            "audit": True,
            "event": f"published.workspace.{operation}",
            "app_id": str(app.id),
            "tenant_id": str(app.tenant_id),
            "end_user_id": str(end_user.id),
            "actor_type": "end_user",
            "surface": "published",
            "path": path,
            "destination": destination,
            "recursive": recursive,
            "overwrite": overwrite,
            "create_only": create_only,
            "result": "success",
        },
    )
