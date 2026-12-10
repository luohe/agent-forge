"""Orchestrate reconcile_skills for one app/runtime_role against a live instance."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey, RuntimeRole
from core.skill_package import storage as package_storage
from core.skill_package.reconcile import (
    ReconcileResult,
    desired_packages_from_config,
    reconcile_resolved_skills,
    resolve_skill_packages,
)
from core.skill_package.workspace_adapter import NodeSkillWorkspace
from models.agent_app_instance import AppInstanceStatus

logger = logging.getLogger(__name__)

_PROVISIONED = frozenset({AppInstanceStatus.READY, AppInstanceStatus.RUNNING, AppInstanceStatus.STOPPED})


def reconcile_skills_for_app(
    *,
    app_id: str,
    tenant_id: str,
    runtime_role: RuntimeRole,
    session_factory: Callable[[], Any],
    get_instance: Callable[..., Any],
    client_factory: Callable[[str], Any],
) -> ReconcileResult | None:
    """Load desired config + live instance, then materialize package skills.

    Returns None when there is no provisioned instance or no desired config.
    Failures inside individual skills are recorded on ReconcileResult.failed and
    do not raise — reconcile must not block container readiness.

    DB/session work finishes before Node workspace I/O so the connection is not
    held across network calls. Zip bytes still load lazily only for skills that
    need install/replace.
    """
    instance = get_instance(app_id, runtime_role=runtime_role, tenant_id=tenant_id)
    if instance is None or instance.status not in _PROVISIONED:
        return None
    if not instance.node_id or not instance.instance_id:
        return None

    with session_factory() as session:
        desired_config = _load_desired(session, app_id=app_id, tenant_id=tenant_id, runtime_role=runtime_role)
        if desired_config is None:
            return None
        packages = desired_packages_from_config(desired_config.config)
        try:
            resolved, missing = resolve_skill_packages(session, tenant_id=tenant_id, desired=packages)
        except Exception:
            logger.exception(
                "reconcile_skills package resolve failed for app %s role %s",
                app_id,
                runtime_role.value,
            )
            return ReconcileResult(installed=[], skipped=[], removed=[], failed=["*"])

    try:
        client = client_factory(instance.node_id)
        workspace = NodeSkillWorkspace(
            client,
            key=RuntimeInstanceKey(app_id=app_id, role=runtime_role),
            instance_id=instance.instance_id,
            generation=instance.generation,
        )
        result = reconcile_resolved_skills(
            workspace=workspace,
            resolved=resolved,
            load_package=package_storage.load_package,
        )
    except Exception:
        logger.exception(
            "reconcile_skills failed for app %s role %s",
            app_id,
            runtime_role.value,
        )
        return ReconcileResult(installed=[], skipped=[], removed=[], failed=["*"])

    if missing:
        failed = list(result.failed)
        failed.extend(missing)
        result = ReconcileResult(
            installed=result.installed,
            skipped=result.skipped,
            removed=result.removed,
            failed=failed,
        )

    if result.failed:
        logger.warning(
            "reconcile_skills partial failure app=%s role=%s failed=%s",
            app_id,
            runtime_role.value,
            result.failed,
        )
    else:
        logger.info(
            "reconcile_skills app=%s role=%s installed=%s skipped=%s removed=%s",
            app_id,
            runtime_role.value,
            result.installed,
            result.skipped,
            result.removed,
        )
    return result


def _load_desired(session: Any, *, app_id: str, tenant_id: str, runtime_role: RuntimeRole):
    from sqlalchemy import select

    from models import App
    from services.agent_runtime_resolver import load_desired_config

    app = session.scalar(select(App).where(App.id == app_id, App.tenant_id == tenant_id))
    if app is None:
        return None
    agent = app.agent_app_binding_with_session(session=session)
    if agent is None:
        return None
    return load_desired_config(session, tenant_id=tenant_id, agent=agent, runtime_role=runtime_role)
