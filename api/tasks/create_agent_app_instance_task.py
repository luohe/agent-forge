"""create_agent_app_instance_task — async provisioning of an App container instance.

An AGENT app's container instance is provisioned off the request path: the
``app_was_created`` signal fires this task, so creating the app never blocks on a
node being online (contract: create is non-blocking). The Preview surface also
enqueues this task lazily when it finds no serviceable instance (cold path).

The task runs in a Celery worker — a plain synchronous process, not the Console's
gevent stack nor the Node Agent's asyncio loop — so it can drive the sync
``AgentAppInstanceService.create_instance`` (pick node → persist row → Node ensure)
directly. ``create_instance`` is idempotent, so a duplicate signal or a retry is
safe. ``NoAvailableNode`` is swallowed (not retried): with no online node the app
simply stays instance-less until a later lazy trigger, rather than failing loudly.

Tenant boundary (api-tenant-boundary): the ``tenant_id`` is re-derived from the
trusted ``apps`` row by ``app_id``, never taken from the task payload.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from models.agent_config_entities import AgentSoulConfig
    from services.agent_app_instance_service import AppliedConfigIdentity, RuntimeLifecycleOperation

import click
from celery import shared_task

from core.agent_sdk.application.session_runtime.contracts import RuntimeRole

logger = logging.getLogger(__name__)


def _coerce_runtime_role(runtime_role: str | None):
    """Map a task-payload role string to a RuntimeRole, defaulting to preview.

    The default is the rolling-deploy shim: an in-flight app-only payload enqueued
    before this change carries no role, and an unrecognized value must never crash
    a worker — both degrade to ``preview`` (the only surface provisioned today), so
    a published provision is only ever reached by an explicit, recognized role.
    """
    from core.agent_sdk.application.session_runtime.contracts import RuntimeRole

    if runtime_role is None:
        return RuntimeRole.PREVIEW
    try:
        return RuntimeRole(runtime_role)
    except ValueError:
        logger.warning("unrecognized runtime_role %r in task payload, defaulting to preview", runtime_role)
        return RuntimeRole.PREVIEW


@shared_task(queue="agent_app", bind=True, max_retries=3)
def create_agent_app_instance_task(self, app_id: str, runtime_role: str | None = None) -> None:
    """Provision (idempotently) the container instance bound to an AGENT app."""
    from services.agent_node_scheduler import NoAvailableNode

    role = _coerce_runtime_role(runtime_role)
    started_at = time.perf_counter()
    tenant_id = _resolve_tenant_id(app_id)
    if tenant_id is None:
        # App was deleted between signal and execution — nothing to provision.
        logger.info("create_agent_app_instance_task: app %s no longer exists, skipping", app_id)
        return

    if _app_in_maintenance(app_id):
        logger.info("create_agent_app_instance_task: app %s node is offline, skipping provision", app_id)
        return

    service = build_provisioning_instance_service()
    try:
        service.create_instance(app_id=app_id, tenant_id=tenant_id, runtime_role=role)
    except NoAvailableNode:
        # Non-blocking by design: no online node right now. A later lazy trigger
        # (Preview surface) will retry when a node is available. Do not retry.
        logger.info("create_agent_app_instance_task: no available node for app %s, deferring", app_id)
        return

    _reconcile_skills_after_lifecycle(service, app_id=app_id, tenant_id=tenant_id, runtime_role=role)

    elapsed = time.perf_counter() - started_at
    logger.info(
        click.style(f"Agent app instance provisioned: {app_id} role: {role.value} latency: {elapsed:.3f}s", fg="green")
    )


def _resolve_tenant_id(app_id: str) -> str | None:
    """Re-derive the owning tenant from the trusted apps row (never trust payload)."""
    from sqlalchemy import select

    from core.db.session_factory import session_factory
    from models import App

    with session_factory.create_session() as session:
        return session.scalar(select(App.tenant_id).where(App.id == app_id))


def _app_in_maintenance(app_id: str) -> bool:
    """Recheck node state when a queued task runs, not only when it was enqueued."""
    from core.db.session_factory import session_factory
    from services.agent_runtime_availability import get_app_runtime_availability

    with session_factory.create_session() as session:
        return get_app_runtime_availability(session, app_id)["reason"] == "node_maintenance"


def _load_desired_config(app_id: str, tenant_id: str, runtime_role: RuntimeRole):
    """Load the config this role's container should run, or None.

    Published containers read the runnable snapshot. Preview containers read the
    shared draft, falling back to the snapshot only when no draft exists yet.
    """
    from sqlalchemy import select

    from core.db.session_factory import session_factory
    from models import App
    from services.agent_runtime_resolver import load_desired_config

    with session_factory.create_session() as session:
        app = session.scalar(select(App).where(App.id == app_id, App.tenant_id == tenant_id))
        if app is None:
            return None
        agent = app.agent_app_binding_with_session(session=session)
        if agent is None:
            return None
        return load_desired_config(session, tenant_id=tenant_id, agent=agent, runtime_role=runtime_role)


@dataclass(frozen=True, slots=True)
class ResolvedProvisioningConfig:
    """Runtime env and applied identity derived from one role's desired config."""

    runtime_env: dict[str, str] | None
    applied_config: AppliedConfigIdentity | None


def _attach_dify_tools(
    runtime_env: dict[str, str],
    app_id: str,
    tenant_id: str,
    config: object,
) -> dict[str, str]:
    """Resolve the configured Dify tools into descriptors and bolt them into launch config.

    Resolution needs the DB (``get_agent_tool_runtime``) so it cannot live in the
    side-effect-free ``config_injection`` translators; it is done here, in the Worker
    that already holds ``app_id``/``tenant_id`` and a live DB session. Descriptor
    resolution degrades per-tool (skips failures), so an empty/failed set simply
    leaves the launch config without a ``dify_tools`` field — no tool injection.
    """
    import dataclasses

    from core.agent_sdk.adapters.dify_tool_bridge import resolve_dify_tool_descriptors
    from core.agent_sdk.config_injection import attach_dify_tool_descriptors

    tools = getattr(config, "tools", None)
    dify_tools = getattr(tools, "dify_tools", None) if tools is not None else None
    if not dify_tools:
        return runtime_env

    descriptors = resolve_dify_tool_descriptors(
        tenant_id=tenant_id,
        app_id=app_id,
        dify_tools=dify_tools,
    )
    descriptor_dicts = [dataclasses.asdict(d) for d in descriptors]
    return attach_dify_tool_descriptors(runtime_env, descriptor_dicts)


def _attach_knowledge_tools(
    runtime_env: dict[str, str],
    app_id: str,
    tenant_id: str,
    config: AgentSoulConfig,
) -> dict[str, str]:
    """Map ``knowledge.sets`` into runtime knowledge payloads and bolt them into launch config.

    Unlike ``_attach_dify_tools``, the mapping is pure (``build_knowledge_layer_config`` +
    ``split_knowledge_runtime`` never touch the DB), so this is a straight serializer call:
    split the lossless layer into ``knowledge_tools`` + ``eager_knowledge_queries`` and merge
    both into ``AGENT_RUNNER_LAUNCH_CONFIG``. ``app_id``/``tenant_id`` are accepted for the
    symmetric call-site shape; the Node re-derives tenant from the trusted ``apps`` row at
    execution time rather than trusting a forwarded value.
    """
    from core.agent_sdk.adapters.knowledge_bridge import (
        build_knowledge_layer_config,
        split_knowledge_runtime,
    )
    from core.agent_sdk.config_injection import attach_knowledge_runtime

    layer = build_knowledge_layer_config(config)
    knowledge_tools, eager_knowledge_queries = split_knowledge_runtime(layer)
    return attach_knowledge_runtime(
        runtime_env,
        knowledge_tools=knowledge_tools,
        eager_knowledge_queries=eager_knowledge_queries,
    )


_REBUILD_LOCK_TTL_SECONDS = 120


def _rebuild_lock_key(app_id: str, runtime_role: str) -> str:
    return f"agent_app_instance_rebuild:{app_id}:{runtime_role}"


def queue_agent_app_instance_refresh(app_id: str, runtime_role: str) -> bool:
    """Enqueue one rebuild for this app and role.

    Parallel session, workspace, and event requests all observe the same stale
    fingerprint before the worker claims a generation. Without this slot each of
    them calls ``delay``, and the worker runs every task to a new container.
    """
    from extensions.ext_redis import redis_client

    key = _rebuild_lock_key(app_id, runtime_role)
    if not redis_client.set(key, "1", nx=True, ex=_REBUILD_LOCK_TTL_SECONDS):
        logger.info("agent app rebuild already queued for %s/%s", app_id, runtime_role)
        return False
    try:
        refresh_agent_app_instance_config_task.delay(app_id, runtime_role)
    except Exception:
        redis_client.delete(key)
        raise
    return True


def release_agent_app_instance_refresh(app_id: str, runtime_role: str) -> None:
    """Drop the single-flight slot so a later config change can rebuild again."""
    from extensions.ext_redis import redis_client

    redis_client.delete(_rebuild_lock_key(app_id, runtime_role))


def resolve_desired_config_fingerprint(
    *, app_id: str, tenant_id: str, runtime_role: RuntimeRole = RuntimeRole.PREVIEW
) -> str | None:
    """Fingerprint of the role's desired config, without building container env.

    Drift no-op compares this with the fingerprint the live instance already
    applied. Loading the config here must not warm embeddings or talk to the
    plugin daemon; that work belongs to the rebuild that actually runs.
    """
    from core.agent_sdk.application.session_runtime.config_fingerprint import config_fingerprint

    desired = _load_desired_config(app_id, tenant_id, runtime_role)
    if desired is None:
        return None
    return config_fingerprint(desired.config_dict)


def resolve_provisioning_config(
    *, app_id: str, tenant_id: str, runtime_role: RuntimeRole = RuntimeRole.PREVIEW
) -> ResolvedProvisioningConfig:
    """Resolve env and applied identity atomically from the role's desired config."""
    from core.agent_sdk.application.session_runtime.config_fingerprint import config_fingerprint
    from core.agent_sdk.config_injection import build_runtime_env
    from services.agent_app_instance_service import AppliedConfigIdentity

    desired = _load_desired_config(app_id, tenant_id, runtime_role)
    if desired is None:
        return ResolvedProvisioningConfig(runtime_env=None, applied_config=None)
    config = desired.config
    from core.rag.embedding.query_embedding_warmup import warm_app_user_query_embeddings

    warm_app_user_query_embeddings(app_id)
    runtime_env = None
    if config.model is not None and config.model.model:
        runtime_env = build_runtime_env(config=config)
        runtime_env = _attach_dify_tools(runtime_env, app_id, tenant_id, config)
        runtime_env = _attach_knowledge_tools(runtime_env, app_id, tenant_id, config)
    else:
        logger.info("resolve_provisioning_config: app %s has no runnable config, bare ensure", app_id)
    return ResolvedProvisioningConfig(
        runtime_env=runtime_env,
        applied_config=AppliedConfigIdentity(
            source_kind=desired.source_kind,
            source_id=desired.source_id,
            fingerprint=config_fingerprint(desired.config_dict),
        ),
    )


def resolve_runtime_env(*, app_id: str, tenant_id: str) -> dict[str, str] | None:
    """Compatibility query backed by the atomic provisioning resolver."""
    return resolve_provisioning_config(app_id=app_id, tenant_id=tenant_id).runtime_env


def resolve_applied_config(*, app_id: str, tenant_id: str):
    """Compatibility query backed by the atomic provisioning resolver."""
    return resolve_provisioning_config(app_id=app_id, tenant_id=tenant_id).applied_config


def _make_node_ensure(*, client_factory):
    """Build the node_ensure closure: resolve config → env, ensure, return applied id.

    The owning tenant is re-derived from the trusted apps row by ``app_id`` inside
    the closure (never trust an ambient value — api-tenant-boundary), so config
    resolution is scoped to the app's real tenant. Config resolution runs outside
    any DB write txn and must never raise past here — a resolution failure degrades
    to a bare ensure so a half-provisioned app still comes up.

    Returns the :class:`AppliedConfigIdentity` actually injected (or ``None`` for a
    bare ensure / stale operation) so the service can write it back onto the
    instance row — the "applied" side of the drift comparison. The fingerprint is
    resolved from config existence, not from ``runtime_env``, so a credential-less
    bare ensure still records the fingerprint and does not loop (see
    :func:`resolve_applied_config`).
    """

    def node_ensure(operation: RuntimeLifecycleOperation) -> AppliedConfigIdentity | None:
        if not operation.is_current():
            return None
        tenant_id = _resolve_tenant_id(operation.key.app_id)
        resolved = (
            resolve_provisioning_config(
                app_id=operation.key.app_id, tenant_id=tenant_id, runtime_role=operation.key.role
            )
            if tenant_id
            else ResolvedProvisioningConfig(runtime_env=None, applied_config=None)
        )
        if not operation.is_current():
            return None
        client = client_factory(operation.node_id)
        client.ensure(
            operation.key,
            instance_id=operation.instance_id,
            generation=operation.generation,
            runtime_env=resolved.runtime_env,
        )
        return resolved.applied_config

    return node_ensure


def _make_node_recreate(*, client_factory):
    """Build the node_recreate closure: tear down the App's container on its node,
    keeping its persistent data dir.

    The node hosting the App is re-derived from the trusted ``agent_app_instances``
    row by ``app_id`` (never an ambient value), then the Node Agent's **recreate**
    is driven so the next ensure rebuilds the container with fresh config env while
    the bind-mounted data dir (workspace + claude/session transcripts) survives. A
    missing instance row means there is nothing to tear down (no-op).

    Must NOT use ``destroy`` here: that is the app-deletion path and would rmtree
    the persistent data dir, wiping session history on every config save.
    """

    def node_recreate(operation) -> None:
        if not operation.is_current():
            return
        client = client_factory(operation.node_id)
        if not operation.is_current():
            return
        client.recreate(
            operation.key,
            instance_id=operation.instance_id,
            generation=operation.generation,
        )

    return node_recreate


def _node_client_factory(node_id: str):
    """Resolve a NodeAgentClient for ``node_id`` from the trusted ``nodes`` row."""
    from configs import dify_config
    from core.agent_sdk.adapters.node_agent_client import NodeAgentClient
    from core.agent_sdk.adapters.node_http_transport import NodeHttpTransport
    from core.db.session_factory import session_factory
    from models import Node

    with session_factory.create_session() as session:
        node = session.get(Node, node_id)
        internal_url = node.internal_url if node is not None else None
    if not internal_url:
        internal_url = getattr(dify_config, "AGENT_NODE_INTERNAL_URL", None)
    if not internal_url:
        raise RuntimeError(f"node {node_id} has no reachable internal_url")
    return NodeAgentClient(transport=NodeHttpTransport(), node_url=internal_url)


def _reconcile_skills_after_lifecycle(service, *, app_id: str, tenant_id: str, runtime_role) -> None:
    """Materialize installed package skills via Node workspace API (阶段 3b).

    Must not raise into the provisioning/refresh task — skill failures are logged
    inside reconcile_skills_for_app.
    """
    from core.db.session_factory import session_factory
    from core.skill_package.reconcile_runner import reconcile_skills_for_app

    try:
        reconcile_skills_for_app(
            app_id=app_id,
            tenant_id=tenant_id,
            runtime_role=runtime_role,
            session_factory=session_factory.create_session,
            get_instance=service.get_instance,
            client_factory=_node_client_factory,
        )
    except Exception:
        logger.exception("reconcile_skills_after_lifecycle crashed for app %s", app_id)


def build_provisioning_instance_service():
    """Assemble an AgentAppInstanceService able to provision (scheduler + node ensure).

    Unlike the Preview surface's read-only service, this one carries a
    ``PgNodeScheduler`` (pick an online node from the ``nodes`` table) and a
    ``node_ensure`` closure that performs the Node Agent cold-start call. The
    closure resolves the picked node's ``internal_url`` from the trusted ``nodes``
    row, resolves the bound Agent's config into the per-agent container env, and
    drives the sync ``NodeAgentClient.ensure`` — no asyncio here. A ``node_destroy``
    closure enables ``refresh_config`` to rebuild a container after a config save.
    """
    from configs import dify_config
    from core.agent_sdk.adapters.redis_node_instance_index import RedisNodeInstanceIndex
    from core.agent_sdk.adapters.redis_runtime_state import RedisRuntimeState
    from core.db.session_factory import session_factory
    from extensions.ext_redis import redis_client
    from services.agent_app_instance_service import AgentAppInstanceService
    from services.agent_node_scheduler import PgNodeScheduler

    client_factory = _node_client_factory

    return AgentAppInstanceService(
        session_factory=session_factory.create_session,
        redis_state=RedisRuntimeState(redis_client),
        runtime=None,
        scheduler=PgNodeScheduler(session_factory=session_factory.create_session),
        node_ensure=_make_node_ensure(client_factory=client_factory),
        node_recreate=_make_node_recreate(client_factory=client_factory),
        # local_data_path is now node-derived on the wire; the console still writes
        # the same formula ({apps_root}/{runtime_role}/{app_id}) into the durable
        # row for observability/troubleshooting only — it is never sent to the node.
        apps_root=dify_config.AGENT_NODE_APPS_ROOT,
        desired_fingerprint=lambda refresh_app_id, refresh_tenant_id, runtime_role: resolve_desired_config_fingerprint(
            app_id=refresh_app_id, tenant_id=refresh_tenant_id, runtime_role=runtime_role
        ),
        node_index=RedisNodeInstanceIndex(redis_client),
    )


@shared_task(queue="agent_app", bind=True, max_retries=3)
def refresh_agent_app_instance_config_task(self, app_id: str, runtime_role: str | None = None) -> None:
    """Rebuild an AGENT app's container so a newly-saved config snapshot applies.

    Fired off the request path when ``save_composer`` activates a new snapshot: the
    running container keeps the env it was built with, so it must be rebuilt to pick
    up the new persona/model/tools. Runs in a Celery worker (sync), so it drives the
    sync ``AgentAppInstanceService.refresh_config`` directly. ``refresh_config`` is a
    no-op when the app has no instance yet (a later cold-start reads the latest
    snapshot anyway). ``NoAvailableNode`` is swallowed (not retried), mirroring the
    provisioning task's non-blocking policy.

    Tenant boundary (api-tenant-boundary): ``tenant_id`` is re-derived from the
    trusted ``apps`` row by ``app_id`` and a deleted app short-circuits to a skip.
    The role is scoped explicitly so a rebuild only ever rebuilds its own surface;
    a legacy app-only payload degrades to the preview role (rolling-deploy shim).
    """
    from services.agent_node_scheduler import NoAvailableNode

    role = _coerce_runtime_role(runtime_role)
    try:
        tenant_id = _resolve_tenant_id(app_id)
        if tenant_id is None:
            # App was deleted between save and execution — nothing to rebuild.
            logger.info("refresh_agent_app_instance_config_task: app %s no longer exists, skipping", app_id)
            return

        if _app_in_maintenance(app_id):
            logger.info("refresh_agent_app_instance_config_task: app %s node is offline, skipping rebuild", app_id)
            return

        service = build_provisioning_instance_service()
        try:
            # Fingerprint early-return still leaves a live instance — reconcile must run
            # even when recreate is skipped (决策 13).
            service.refresh_config(app_id=app_id, tenant_id=tenant_id, runtime_role=role)
            _reconcile_skills_after_lifecycle(service, app_id=app_id, tenant_id=tenant_id, runtime_role=role)
        except NoAvailableNode:
            # Non-blocking: no online node right now. A later lazy trigger rebuilds.
            logger.info("refresh_agent_app_instance_config_task: no available node for app %s, deferring", app_id)
            return
    finally:
        release_agent_app_instance_refresh(app_id, role.value)
